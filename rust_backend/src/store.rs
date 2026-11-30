use chrono::{DateTime, Local, NaiveDate, Utc};
use serde::Serialize;
use sqlx::{Row, postgres::PgPool};

use crate::auth;

const SCHEMA: &[&str] = &[
    "CREATE TABLE IF NOT EXISTS tracker_users (id BIGSERIAL PRIMARY KEY, email TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('admin', 'user')), created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
    "CREATE TABLE IF NOT EXISTS tracker_auth_sessions (token_hash TEXT PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE, expires_at TIMESTAMPTZ NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
    "CREATE INDEX IF NOT EXISTS tracker_auth_sessions_expiry_idx ON tracker_auth_sessions (expires_at)",
    "CREATE TABLE IF NOT EXISTS tracker_devices (user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE, device_id TEXT NOT NULL, hostname TEXT NOT NULL, os_name TEXT NOT NULL, os_release TEXT NOT NULL, os_version TEXT NOT NULL, processor TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (user_id, device_id))",
    "CREATE TABLE IF NOT EXISTS tracker_sessions (session_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE, device_id TEXT NOT NULL, started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), ended_at TIMESTAMPTZ, status TEXT NOT NULL CHECK (status IN ('active', 'completed', 'interrupted')), UNIQUE (user_id, session_id, device_id), FOREIGN KEY (user_id, device_id) REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS tracker_sessions_user_time_idx ON tracker_sessions (user_id, started_at DESC)",
    "CREATE TABLE IF NOT EXISTS tracker_app_usage (user_id BIGINT NOT NULL, device_id TEXT NOT NULL, usage_day DATE NOT NULL, app_name TEXT NOT NULL, duration_seconds DOUBLE PRECISION NOT NULL CHECK (duration_seconds >= 0), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (user_id, device_id, usage_day, app_name), FOREIGN KEY (user_id, device_id) REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE)",
    "CREATE TABLE IF NOT EXISTS tracker_system_samples (id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, device_id TEXT NOT NULL, sampled_at TIMESTAMPTZ NOT NULL, sampled_on DATE NOT NULL, cpu_percent REAL NOT NULL, memory_percent REAL NOT NULL, memory_used_bytes BIGINT NOT NULL, memory_total_bytes BIGINT NOT NULL, battery_percent REAL, battery_plugged BOOLEAN, disk_used_bytes BIGINT NOT NULL, disk_total_bytes BIGINT NOT NULL, network_sent_bytes BIGINT NOT NULL, network_received_bytes BIGINT NOT NULL, FOREIGN KEY (user_id, device_id) REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS tracker_system_samples_user_day_idx ON tracker_system_samples (user_id, sampled_on, sampled_at DESC)",
    "CREATE TABLE IF NOT EXISTS tracker_activity_events (id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, device_id TEXT NOT NULL, session_id TEXT NOT NULL, occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), event_day DATE NOT NULL, event_type TEXT NOT NULL, app_name TEXT, domain TEXT, FOREIGN KEY (user_id, session_id, device_id) REFERENCES tracker_sessions(user_id, session_id, device_id) ON DELETE CASCADE, FOREIGN KEY (user_id, device_id) REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE)",
    "CREATE INDEX IF NOT EXISTS tracker_events_user_time_idx ON tracker_activity_events (user_id, event_day, occurred_at DESC)",
    "CREATE TABLE IF NOT EXISTS tracker_tasks (id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE, title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160), description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'done')), created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), completed_at TIMESTAMPTZ)",
    "CREATE INDEX IF NOT EXISTS tracker_tasks_user_status_idx ON tracker_tasks (user_id, status, updated_at DESC)",
];

pub async fn initialize_schema(pool: &PgPool) -> Result<(), sqlx::Error> {
    for statement in SCHEMA {
        sqlx::query(statement).execute(pool).await?;
    }
    Ok(())
}

#[derive(Clone, Debug, Serialize)]
pub struct User {
    pub id: i64,
    pub email: String,
    pub display_name: String,
    pub role: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub created_at: Option<DateTime<Utc>>,
}

pub async fn register_user(
    pool: &PgPool,
    email: &str,
    display_name: &str,
    password_hash: &str,
) -> Result<User, sqlx::Error> {
    let mut tx = pool.begin().await?;
    sqlx::query("SELECT pg_advisory_xact_lock(684231947)")
        .execute(&mut *tx)
        .await?;
    let first = sqlx::query_scalar::<_, bool>("SELECT NOT EXISTS (SELECT 1 FROM tracker_users)")
        .fetch_one(&mut *tx)
        .await?;
    let role = if first { "admin" } else { "user" };
    let row = sqlx::query("INSERT INTO tracker_users (email, display_name, password_hash, role) VALUES ($1, $2, $3, $4) RETURNING id, email, display_name, role, created_at")
        .bind(email)
        .bind(display_name)
        .bind(password_hash)
        .bind(role)
        .fetch_one(&mut *tx)
        .await?;
    tx.commit().await?;
    Ok(user_from_row(&row, true))
}

pub async fn find_user_credentials(
    pool: &PgPool,
    email: &str,
) -> Result<Option<(User, String)>, sqlx::Error> {
    let row = sqlx::query("SELECT id, email, display_name, role, created_at, password_hash FROM tracker_users WHERE email = $1")
        .bind(email)
        .fetch_optional(pool)
        .await?;
    Ok(row.map(|row| {
        let user = user_from_row(&row, true);
        let hash: String = row.get("password_hash");
        (user, hash)
    }))
}

pub async fn create_session(
    pool: &PgPool,
    user_id: i64,
    token_hash: &str,
) -> Result<(), sqlx::Error> {
    sqlx::query("INSERT INTO tracker_auth_sessions (token_hash, user_id, expires_at) VALUES ($1, $2, NOW() + INTERVAL '7 days')")
        .bind(token_hash)
        .bind(user_id)
        .execute(pool)
        .await?;
    Ok(())
}

pub async fn user_for_session(
    pool: &PgPool,
    token_hash: &str,
) -> Result<Option<User>, sqlx::Error> {
    let row = sqlx::query("SELECT u.id, u.email, u.display_name, u.role, u.created_at FROM tracker_auth_sessions s JOIN tracker_users u ON u.id = s.user_id WHERE s.token_hash = $1 AND s.expires_at > NOW()")
        .bind(token_hash)
        .fetch_optional(pool)
        .await?;
    Ok(row.map(|row| user_from_row(&row, true)))
}

pub async fn delete_session(pool: &PgPool, token_hash: &str) -> Result<(), sqlx::Error> {
    sqlx::query("DELETE FROM tracker_auth_sessions WHERE token_hash = $1")
        .bind(token_hash)
        .execute(pool)
        .await?;
    Ok(())
}

pub async fn list_users(pool: &PgPool) -> Result<Vec<User>, sqlx::Error> {
    let rows = sqlx::query("SELECT id, email, display_name, role, created_at FROM tracker_users ORDER BY created_at, id")
        .fetch_all(pool)
        .await?;
    Ok(rows.iter().map(|row| user_from_row(row, true)).collect())
}

pub async fn change_role(
    pool: &PgPool,
    user_id: i64,
    role: &str,
) -> Result<Option<User>, RoleError> {
    if role != "admin" && role != "user" {
        return Err(RoleError::Invalid);
    }
    let mut tx = pool.begin().await.map_err(RoleError::Database)?;
    sqlx::query("SELECT pg_advisory_xact_lock(684231947)")
        .execute(&mut *tx)
        .await
        .map_err(RoleError::Database)?;
    let current =
        sqlx::query_scalar::<_, String>("SELECT role FROM tracker_users WHERE id = $1 FOR UPDATE")
            .bind(user_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(RoleError::Database)?;
    let Some(current) = current else {
        tx.commit().await.map_err(RoleError::Database)?;
        return Ok(None);
    };
    if current == "admin" && role == "user" {
        let admins =
            sqlx::query_scalar::<_, i64>("SELECT COUNT(*) FROM tracker_users WHERE role = 'admin'")
                .fetch_one(&mut *tx)
                .await
                .map_err(RoleError::Database)?;
        if admins <= 1 {
            return Err(RoleError::LastAdmin);
        }
    }
    let row = sqlx::query("UPDATE tracker_users SET role = $1 WHERE id = $2 RETURNING id, email, display_name, role, created_at")
        .bind(role)
        .bind(user_id)
        .fetch_one(&mut *tx)
        .await
        .map_err(RoleError::Database)?;
    tx.commit().await.map_err(RoleError::Database)?;
    Ok(Some(user_from_row(&row, true)))
}

#[derive(Debug)]
pub enum RoleError {
    Invalid,
    LastAdmin,
    Database(sqlx::Error),
}

#[derive(Serialize)]
pub struct Dashboard {
    pub total_app_seconds: f64,
    pub website_visits: i64,
    pub open_tasks: i64,
    pub latest_sample: Option<SystemSample>,
    pub network_sent_bytes: i64,
    pub network_received_bytes: i64,
    pub top_apps: Vec<AppUsage>,
    pub weekly_app_usage: Vec<DailyUsage>,
}

#[derive(Serialize)]
pub struct SystemSample {
    pub cpu_percent: f32,
    pub memory_percent: f32,
    pub memory_used_bytes: i64,
    pub memory_total_bytes: i64,
    pub battery_percent: Option<f32>,
    pub battery_plugged: Option<bool>,
    pub disk_used_bytes: i64,
    pub disk_total_bytes: i64,
}

#[derive(Clone, Serialize)]
pub struct AppUsage {
    pub name: String,
    pub duration_seconds: f64,
}

#[derive(Serialize)]
pub struct DailyUsage {
    pub day: NaiveDate,
    pub duration_seconds: f64,
}

#[derive(Serialize)]
pub struct Website {
    pub domain: String,
    pub visits: i64,
    pub last_seen: DateTime<Utc>,
}

#[derive(Serialize)]
pub struct Session {
    pub session_id: String,
    pub started_at: DateTime<Utc>,
    pub ended_at: Option<DateTime<Utc>>,
    pub status: String,
    pub duration_seconds: i64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub email: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub display_name: Option<String>,
}

#[derive(Serialize)]
pub struct ActivityEvent {
    pub occurred_at: DateTime<Utc>,
    pub event_type: String,
    pub subject: String,
}

#[derive(Clone, Serialize)]
pub struct Task {
    pub id: i64,
    pub title: String,
    pub description: String,
    pub status: String,
    pub created_at: DateTime<Utc>,
}

pub async fn dashboard(pool: &PgPool, user_id: i64) -> Result<Dashboard, sqlx::Error> {
    let today = Local::now().date_naive();
    let total_app_seconds = sqlx::query_scalar::<_, Option<f64>>(
        "SELECT SUM(duration_seconds) FROM tracker_app_usage WHERE user_id = $1 AND usage_day = $2",
    )
    .bind(user_id)
    .bind(today)
    .fetch_one(pool)
    .await?
    .unwrap_or(0.0);
    let website_visits = sqlx::query_scalar::<_, i64>(
        "SELECT COUNT(*) FROM tracker_activity_events WHERE user_id = $1 AND event_type = 'website_visit' AND event_day = $2",
    )
    .bind(user_id)
    .bind(today)
    .fetch_one(pool)
    .await?;
    let open_tasks = sqlx::query_scalar::<_, i64>(
        "SELECT COUNT(*) FROM tracker_tasks WHERE user_id = $1 AND status != 'done'",
    )
    .bind(user_id)
    .fetch_one(pool)
    .await?;
    let sample = sqlx::query("SELECT cpu_percent, memory_percent, memory_used_bytes, memory_total_bytes, battery_percent, battery_plugged, disk_used_bytes, disk_total_bytes FROM tracker_system_samples WHERE user_id = $1 ORDER BY sampled_at DESC LIMIT 1")
        .bind(user_id)
        .fetch_optional(pool)
        .await?
        .map(|r| SystemSample {
            cpu_percent: r.get("cpu_percent"),
            memory_percent: r.get("memory_percent"),
            memory_used_bytes: r.get("memory_used_bytes"),
            memory_total_bytes: r.get("memory_total_bytes"),
            battery_percent: r.get("battery_percent"),
            battery_plugged: r.get("battery_plugged"),
            disk_used_bytes: r.get("disk_used_bytes"),
            disk_total_bytes: r.get("disk_total_bytes"),
        });
    let network = sqlx::query("SELECT COALESCE(SUM(network_sent_bytes),0) AS sent, COALESCE(SUM(network_received_bytes),0) AS received FROM tracker_system_samples WHERE user_id = $1 AND sampled_on = $2")
        .bind(user_id)
        .bind(today)
        .fetch_one(pool)
        .await?;
    Ok(Dashboard {
        total_app_seconds,
        website_visits,
        open_tasks,
        latest_sample: sample,
        network_sent_bytes: network.get("sent"),
        network_received_bytes: network.get("received"),
        top_apps: apps(pool, user_id).await?.into_iter().take(5).collect(),
        weekly_app_usage: weekly_app_usage(pool, user_id).await?,
    })
}

pub async fn apps(pool: &PgPool, user_id: i64) -> Result<Vec<AppUsage>, sqlx::Error> {
    let rows = sqlx::query("SELECT app_name, duration_seconds FROM tracker_app_usage WHERE user_id = $1 AND usage_day = $2 ORDER BY duration_seconds DESC LIMIT 100")
        .bind(user_id)
        .bind(Local::now().date_naive())
        .fetch_all(pool)
        .await?;
    Ok(rows
        .iter()
        .map(|row| AppUsage {
            name: row.get("app_name"),
            duration_seconds: row.get("duration_seconds"),
        })
        .collect())
}

pub async fn weekly_app_usage(pool: &PgPool, user_id: i64) -> Result<Vec<DailyUsage>, sqlx::Error> {
    let rows = sqlx::query("SELECT days.day::date AS day, COALESCE(SUM(a.duration_seconds),0) AS duration_seconds FROM generate_series($2::date - 6, $2::date, INTERVAL '1 day') AS days(day) LEFT JOIN tracker_app_usage a ON a.usage_day = days.day::date AND a.user_id = $1 GROUP BY days.day ORDER BY days.day")
        .bind(user_id)
        .bind(Local::now().date_naive())
        .fetch_all(pool)
        .await?;
    Ok(rows
        .iter()
        .map(|row| DailyUsage {
            day: row.get("day"),
            duration_seconds: row.get("duration_seconds"),
        })
        .collect())
}

pub async fn websites(pool: &PgPool, user_id: i64) -> Result<Vec<Website>, sqlx::Error> {
    let rows = sqlx::query("SELECT domain, COUNT(*) AS visits, MAX(occurred_at) AS last_seen FROM tracker_activity_events WHERE user_id = $1 AND event_type = 'website_visit' AND event_day = $2 GROUP BY domain ORDER BY COUNT(*) DESC, MAX(occurred_at) DESC")
        .bind(user_id)
        .bind(Local::now().date_naive())
        .fetch_all(pool)
        .await?;
    Ok(rows
        .iter()
        .map(|row| Website {
            domain: row.get("domain"),
            visits: row.get("visits"),
            last_seen: row.get("last_seen"),
        })
        .collect())
}

pub async fn sessions(pool: &PgPool, user: &User) -> Result<Vec<Session>, sqlx::Error> {
    if user.role == "admin" {
        let rows = sqlx::query("SELECT s.session_id, s.started_at, s.ended_at, s.status, EXTRACT(EPOCH FROM (COALESCE(s.ended_at,NOW()) - s.started_at))::BIGINT AS duration_seconds, u.email, u.display_name FROM tracker_sessions s JOIN tracker_users u ON u.id = s.user_id ORDER BY s.started_at DESC LIMIT 100")
            .fetch_all(pool)
            .await?;
        Ok(rows.iter().map(|r| session_from_row(r, true)).collect())
    } else {
        let rows = sqlx::query("SELECT session_id, started_at, ended_at, status, EXTRACT(EPOCH FROM (COALESCE(ended_at,NOW()) - started_at))::BIGINT AS duration_seconds FROM tracker_sessions WHERE user_id = $1 ORDER BY started_at DESC LIMIT 100")
            .bind(user.id)
            .fetch_all(pool)
            .await?;
        Ok(rows.iter().map(|r| session_from_row(r, false)).collect())
    }
}

pub async fn events(pool: &PgPool, user_id: i64) -> Result<Vec<ActivityEvent>, sqlx::Error> {
    let rows = sqlx::query("SELECT occurred_at, event_type, COALESCE(app_name,domain,'') AS subject FROM tracker_activity_events WHERE user_id = $1 ORDER BY occurred_at DESC LIMIT 200")
        .bind(user_id)
        .fetch_all(pool)
        .await?;
    Ok(rows
        .iter()
        .map(|r| ActivityEvent {
            occurred_at: r.get("occurred_at"),
            event_type: r.get("event_type"),
            subject: r.get("subject"),
        })
        .collect())
}

pub async fn tasks(pool: &PgPool, user_id: i64) -> Result<Vec<Task>, sqlx::Error> {
    let rows = sqlx::query("SELECT id, title, description, status, created_at FROM tracker_tasks WHERE user_id = $1 ORDER BY CASE status WHEN 'todo' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END, created_at DESC")
        .bind(user_id)
        .fetch_all(pool)
        .await?;
    Ok(rows.iter().map(task_from_row).collect())
}

pub async fn create_task(
    pool: &PgPool,
    user_id: i64,
    title: &str,
    description: &str,
) -> Result<Task, sqlx::Error> {
    let row = sqlx::query("INSERT INTO tracker_tasks (user_id, title, description) VALUES ($1, $2, $3) RETURNING id,title,description,status,created_at")
        .bind(user_id)
        .bind(title)
        .bind(description)
        .fetch_one(pool)
        .await?;
    Ok(task_from_row(&row))
}

pub async fn update_task(
    pool: &PgPool,
    user_id: i64,
    task_id: i64,
    status: &str,
) -> Result<bool, sqlx::Error> {
    let result = sqlx::query("UPDATE tracker_tasks SET status = $1, updated_at = NOW(), completed_at = CASE WHEN $1 = 'done' THEN NOW() ELSE NULL END WHERE id = $2 AND user_id = $3")
        .bind(status)
        .bind(task_id)
        .bind(user_id)
        .execute(pool)
        .await?;
    Ok(result.rows_affected() > 0)
}

pub async fn delete_task(pool: &PgPool, user_id: i64, task_id: i64) -> Result<bool, sqlx::Error> {
    let result = sqlx::query("DELETE FROM tracker_tasks WHERE id = $1 AND user_id = $2")
        .bind(task_id)
        .bind(user_id)
        .execute(pool)
        .await?;
    Ok(result.rows_affected() > 0)
}

fn user_from_row(row: &sqlx::postgres::PgRow, include_created: bool) -> User {
    User {
        id: row.get("id"),
        email: row.get("email"),
        display_name: row.get("display_name"),
        role: row.get("role"),
        created_at: if include_created {
            row.try_get("created_at").ok()
        } else {
            None
        },
    }
}

fn session_from_row(row: &sqlx::postgres::PgRow, include_owner: bool) -> Session {
    Session {
        session_id: row.get("session_id"),
        started_at: row.get("started_at"),
        ended_at: row.get("ended_at"),
        status: row.get("status"),
        duration_seconds: row.get("duration_seconds"),
        email: if include_owner {
            row.try_get("email").ok()
        } else {
            None
        },
        display_name: if include_owner {
            row.try_get("display_name").ok()
        } else {
            None
        },
    }
}

fn task_from_row(row: &sqlx::postgres::PgRow) -> Task {
    Task {
        id: row.get("id"),
        title: row.get("title"),
        description: row.get("description"),
        status: row.get("status"),
        created_at: row.get("created_at"),
    }
}

pub fn hash_token(token: &str) -> String {
    auth::hash_token(token)
}
