use std::{env, sync::LazyLock};

use axum::{
    Json, Router,
    body::Body,
    extract::{Path, Request, State},
    http::{HeaderMap, HeaderValue, StatusCode, header},
    middleware::Next,
    response::{IntoResponse, Response},
    routing::{get, patch, post},
};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::{AppState, auth, store};

static EMAIL_PATTERN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[^@\s]+@[^@\s]+\.[^@\s]+$").expect("email regex"));
const SESSION_COOKIE: &str = "tracker_session";

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/api/health", get(health))
        .route("/api/auth/register", post(register))
        .route("/api/auth/login", post(login))
        .route("/api/auth/logout", post(logout))
        .route("/api/auth/me", get(me))
        .route("/api/admin/users", get(list_users))
        .route("/api/admin/users/{user_id}/role", patch(change_role))
        .route("/api/dashboard", get(dashboard))
        .route("/api/apps", get(apps))
        .route("/api/websites", get(websites))
        .route("/api/sessions", get(sessions))
        .route("/api/events", get(events))
        .route("/api/tasks", get(tasks).post(create_task))
        .route(
            "/api/tasks/{task_id}",
            patch(update_task).delete(delete_task),
        )
        .route("/api/tracking/start", post(start_tracking))
        .route("/api/tracking/stop", post(stop_tracking))
        .route("/api/tracking/status", get(tracking_status))
        .route("/api/tracking/heartbeat", post(tracking_heartbeat))
}

pub async fn validate_origin(
    State(allowed_origins): State<Vec<String>>,
    request: Request<Body>,
    next: Next,
) -> Response {
    if matches!(
        request.method().as_str(),
        "POST" | "PATCH" | "PUT" | "DELETE"
    ) {
        let origin = request
            .headers()
            .get(header::ORIGIN)
            .and_then(|value| value.to_str().ok());
        if origin.is_none_or(|value| !allowed_origins.iter().any(|allowed| allowed == value)) {
            return (StatusCode::FORBIDDEN, "Untrusted request origin").into_response();
        }
    }
    next.run(request).await
}

#[derive(Debug)]
struct ApiError {
    status: StatusCode,
    detail: String,
}

impl ApiError {
    fn new(status: StatusCode, detail: impl Into<String>) -> Self {
        Self {
            status,
            detail: detail.into(),
        }
    }

    fn internal() -> Self {
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, "Internal server error")
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.status, Json(json!({ "detail": self.detail }))).into_response()
    }
}

impl From<sqlx::Error> for ApiError {
    fn from(error: sqlx::Error) -> Self {
        if let sqlx::Error::Database(database_error) = &error {
            if database_error.code().as_deref() == Some("23505") {
                return Self::new(
                    StatusCode::CONFLICT,
                    "An account with this email already exists",
                );
            }
        }
        eprintln!("Database operation failed: {error}");
        Self::internal()
    }
}

#[derive(Deserialize)]
struct RegisterRequest {
    display_name: String,
    email: String,
    password: String,
}

#[derive(Deserialize)]
struct LoginRequest {
    email: String,
    password: String,
}

#[derive(Deserialize)]
struct RoleRequest {
    role: String,
}

#[derive(Deserialize)]
struct TaskRequest {
    title: String,
    #[serde(default)]
    description: String,
}

#[derive(Deserialize)]
struct TaskStatusRequest {
    status: String,
}

#[derive(Serialize)]
struct UserResponse {
    user: store::User,
}

async fn health() -> Json<Value> {
    Json(json!({ "ok": true }))
}

async fn register(
    State(state): State<AppState>,
    Json(body): Json<RegisterRequest>,
) -> Result<Response, ApiError> {
    if !(3..=254).contains(&body.email.chars().count()) {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Enter a valid email address",
        ));
    }
    let email = validate_email(&body.email)?;
    let display_name = body.display_name.trim();
    if display_name.is_empty()
        || body.display_name.chars().count() > 80
        || display_name.chars().count() > 80
    {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Display name is required and must be at most 80 characters",
        ));
    }
    if body.password.chars().count() < 10 || body.password.chars().count() > 128 {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Password must be between 10 and 128 characters",
        ));
    }
    let user = store::register_user(
        &state.pool,
        &email,
        display_name,
        &auth::hash_password(&body.password),
    )
    .await
    .map_err(ApiError::from)?;
    let token = auth::new_session_token();
    store::create_session(&state.pool, user.id, &auth::hash_token(&token))
        .await
        .map_err(ApiError::from)?;
    let secure = env::var("COOKIE_SECURE")
        .unwrap_or_else(|_| "false".to_owned())
        .eq_ignore_ascii_case("true");
    let cookie = format!(
        "{SESSION_COOKIE}={token}; Max-Age=604800; Path=/api; HttpOnly; SameSite=Strict{}",
        if secure { "; Secure" } else { "" }
    );
    let mut response = (
        StatusCode::CREATED,
        Json(json!({
            "user": user,
            "message": "First account is Admin; later accounts start as User"
        })),
    )
        .into_response();
    response.headers_mut().insert(
        header::SET_COOKIE,
        HeaderValue::from_str(&cookie).map_err(|_| ApiError::internal())?,
    );
    Ok(response)
}

async fn login(
    State(state): State<AppState>,
    Json(body): Json<LoginRequest>,
) -> Result<Response, ApiError> {
    let email = validate_email(&body.email)?;
    if body.password.is_empty() || body.password.chars().count() > 128 {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Password must be between 1 and 128 characters",
        ));
    }
    let credentials = store::find_user_credentials(&state.pool, &email)
        .await
        .map_err(ApiError::from)?;
    let (user, valid) = match credentials {
        Some((user, encoded)) => {
            let valid = auth::verify_password(&body.password, &encoded);
            (Some(user), valid)
        }
        None => {
            let dummy = auth::hash_password("constant-time-login-check");
            let _ = auth::verify_password(&body.password, &dummy);
            (None, false)
        }
    };
    if !valid {
        return Err(ApiError::new(
            StatusCode::UNAUTHORIZED,
            "Email or password is incorrect",
        ));
    }
    let user = user.expect("verified user credentials exist");
    let token = auth::new_session_token();
    store::create_session(&state.pool, user.id, &auth::hash_token(&token))
        .await
        .map_err(ApiError::from)?;
    let secure = env::var("COOKIE_SECURE")
        .unwrap_or_else(|_| "false".to_owned())
        .eq_ignore_ascii_case("true");
    let cookie = format!(
        "{SESSION_COOKIE}={token}; Max-Age=604800; Path=/api; HttpOnly; SameSite=Strict{}",
        if secure { "; Secure" } else { "" }
    );
    let mut response = Json(UserResponse { user }).into_response();
    response.headers_mut().insert(
        header::SET_COOKIE,
        HeaderValue::from_str(&cookie).map_err(|_| ApiError::internal())?,
    );
    Ok(response)
}

async fn logout(State(state): State<AppState>, headers: HeaderMap) -> Result<Response, ApiError> {
    let (user, token) = authenticated_user(&state, &headers).await?;
    state
        .monitor
        .stop(user.id)
        .await
        .map_err(|error| ApiError::new(StatusCode::CONFLICT, error))?;
    store::delete_session(&state.pool, &auth::hash_token(&token))
        .await
        .map_err(ApiError::from)?;
    let mut response = StatusCode::NO_CONTENT.into_response();
    response.headers_mut().insert(
        header::SET_COOKIE,
        HeaderValue::from_static(
            "tracker_session=; Max-Age=0; Path=/api; HttpOnly; SameSite=Strict",
        ),
    );
    Ok(response)
}

async fn me(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<UserResponse>, ApiError> {
    let (user, _) = authenticated_user(&state, &headers).await?;
    Ok(Json(UserResponse { user }))
}

async fn list_users(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_admin(&state, &headers).await?;
    let users = store::list_users(&state.pool)
        .await
        .map_err(ApiError::from)?;
    let _ = user;
    Ok(Json(json!({ "users": users })))
}

async fn change_role(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(user_id): Path<i64>,
    Json(body): Json<RoleRequest>,
) -> Result<Json<Value>, ApiError> {
    require_admin(&state, &headers).await?;
    match store::change_role(&state.pool, user_id, &body.role).await {
        Ok(Some(user)) => Ok(Json(json!({ "user": user }))),
        Ok(None) => Err(ApiError::new(StatusCode::NOT_FOUND, "User not found")),
        Err(store::RoleError::Invalid) => Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Role must be admin or user",
        )),
        Err(store::RoleError::LastAdmin) => Err(ApiError::new(
            StatusCode::CONFLICT,
            "At least one Admin account must remain",
        )),
        Err(store::RoleError::Database(error)) => Err(ApiError::from(error)),
    }
}

async fn dashboard(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<store::Dashboard>, ApiError> {
    let user = require_user(&state, &headers).await?;
    Ok(Json(
        store::dashboard(&state.pool, user.id)
            .await
            .map_err(ApiError::from)?,
    ))
}

async fn apps(State(state): State<AppState>, headers: HeaderMap) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    let apps = store::apps(&state.pool, user.id)
        .await
        .map_err(ApiError::from)?;
    Ok(Json(json!({ "apps": apps })))
}

async fn websites(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    let websites = store::websites(&state.pool, user.id)
        .await
        .map_err(ApiError::from)?;
    Ok(Json(json!({ "websites": websites })))
}

async fn sessions(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    let sessions = store::sessions(&state.pool, &user)
        .await
        .map_err(ApiError::from)?;
    Ok(Json(json!({ "sessions": sessions })))
}

async fn events(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    let events = store::events(&state.pool, user.id)
        .await
        .map_err(ApiError::from)?;
    Ok(Json(json!({ "events": events })))
}

async fn tasks(State(state): State<AppState>, headers: HeaderMap) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    let tasks = store::tasks(&state.pool, user.id)
        .await
        .map_err(ApiError::from)?;
    Ok(Json(json!({ "tasks": tasks })))
}

async fn create_task(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(body): Json<TaskRequest>,
) -> Result<Response, ApiError> {
    let user = require_user(&state, &headers).await?;
    let title = body.title.trim();
    if title.is_empty() || title.chars().count() > 160 || body.description.chars().count() > 2000 {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Task title and description are invalid",
        ));
    }
    let task = store::create_task(&state.pool, user.id, title, &body.description)
        .await
        .map_err(ApiError::from)?;
    Ok((StatusCode::CREATED, Json(json!({ "task": task }))).into_response())
}

async fn update_task(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(task_id): Path<i64>,
    Json(body): Json<TaskStatusRequest>,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    if !["todo", "in_progress", "done"].contains(&body.status.as_str()) {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Task status is invalid",
        ));
    }
    if !store::update_task(&state.pool, user.id, task_id, &body.status)
        .await
        .map_err(ApiError::from)?
    {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Task not found"));
    }
    Ok(Json(json!({ "updated": true })))
}

async fn delete_task(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(task_id): Path<i64>,
) -> Result<StatusCode, ApiError> {
    let user = require_user(&state, &headers).await?;
    if !store::delete_task(&state.pool, user.id, task_id)
        .await
        .map_err(ApiError::from)?
    {
        return Err(ApiError::new(StatusCode::NOT_FOUND, "Task not found"));
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn start_tracking(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    state
        .monitor
        .start(user.id)
        .await
        .map(Json)
        .map_err(|error| ApiError::new(StatusCode::CONFLICT, error))
}

async fn stop_tracking(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    state
        .monitor
        .stop(user.id)
        .await
        .map_err(|error| ApiError::new(StatusCode::CONFLICT, error))?;
    Ok(Json(json!({ "active": false })))
}

async fn tracking_status(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    Ok(Json(state.monitor.status(user.id).await))
}

async fn tracking_heartbeat(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>, ApiError> {
    let user = require_user(&state, &headers).await?;
    Ok(Json(state.monitor.heartbeat(user.id).await))
}

async fn authenticated_user(
    state: &AppState,
    headers: &HeaderMap,
) -> Result<(store::User, String), ApiError> {
    let cookies = headers
        .get(header::COOKIE)
        .and_then(|value| value.to_str().ok())
        .unwrap_or_default();
    let token = cookies
        .split(';')
        .filter_map(|cookie| cookie.trim().split_once('='))
        .find_map(|(name, value)| (name == SESSION_COOKIE).then_some(value.to_owned()))
        .ok_or_else(|| ApiError::new(StatusCode::UNAUTHORIZED, "Please sign in"))?;
    let user = store::user_for_session(&state.pool, &auth::hash_token(&token))
        .await
        .map_err(ApiError::from)?
        .ok_or_else(|| {
            ApiError::new(
                StatusCode::UNAUTHORIZED,
                "Session expired; please sign in again",
            )
        })?;
    Ok((user, token))
}

async fn require_user(state: &AppState, headers: &HeaderMap) -> Result<store::User, ApiError> {
    authenticated_user(state, headers)
        .await
        .map(|(user, _)| user)
}

async fn require_admin(state: &AppState, headers: &HeaderMap) -> Result<store::User, ApiError> {
    let user = require_user(state, headers).await?;
    if user.role != "admin" {
        return Err(ApiError::new(
            StatusCode::FORBIDDEN,
            "Admin access is required",
        ));
    }
    Ok(user)
}

fn validate_email(email: &str) -> Result<String, ApiError> {
    let normalized = email.trim().to_lowercase();
    if normalized.len() > 254 || !EMAIL_PATTERN.is_match(&normalized) {
        return Err(ApiError::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Enter a valid email address",
        ));
    }
    Ok(normalized)
}
