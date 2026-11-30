mod api;
mod auth;
mod bridge;
mod monitor;
mod store;

use std::{env, path::Path};

use axum::middleware;
use http::{HeaderValue, Method, header};
use sqlx::postgres::PgPoolOptions;
use tower_http::cors::CorsLayer;

#[derive(Clone)]
pub struct AppState {
    pub pool: sqlx::PgPool,
    pub monitor: monitor::MonitorManager,
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let repository_env = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("Rust backend lives under the repository root")
        .join(".env");
    let _ = dotenvy::from_path(repository_env);
    let _ = dotenvy::dotenv();
    let database_url = env::var("DATABASE_URL")
        .map_err(|_| "DATABASE_URL is missing; configure it in the repository root .env")?;
    let pool = PgPoolOptions::new()
        .max_connections(10)
        .connect(&database_url)
        .await
        .map_err(|_| "PostgreSQL connection failed. Check DATABASE_URL in .env.")?;
    store::initialize_schema(&pool).await?;
    sqlx::query("DELETE FROM tracker_auth_sessions WHERE expires_at <= NOW()")
        .execute(&pool)
        .await?;

    let allowed_origins = env::var("FRONTEND_ORIGINS")
        .unwrap_or_else(|_| "http://localhost:4200,http://127.0.0.1:4200".to_owned())
        .split(',')
        .map(str::trim)
        .filter(|origin| !origin.is_empty())
        .map(str::to_owned)
        .collect::<Vec<_>>();
    let state = AppState {
        pool: pool.clone(),
        monitor: monitor::MonitorManager::new(pool.clone()),
    };

    let origins = allowed_origins
        .iter()
        .filter_map(|origin| HeaderValue::from_str(origin).ok())
        .collect::<Vec<_>>();
    let cors = CorsLayer::new()
        .allow_origin(origins)
        .allow_credentials(true)
        .allow_methods([
            Method::GET,
            Method::POST,
            Method::PATCH,
            Method::DELETE,
            Method::OPTIONS,
        ])
        .allow_headers([header::CONTENT_TYPE]);
    let app = api::router()
        .layer(middleware::from_fn_with_state(
            allowed_origins,
            api::validate_origin,
        ))
        .layer(cors)
        .with_state(state.clone());

    let bridge = bridge::router(state.monitor.clone());
    let bridge_port = env::var("BROWSER_BRIDGE_PORT")
        .unwrap_or_else(|_| "8765".to_owned())
        .parse::<u16>()
        .map_err(|_| "BROWSER_BRIDGE_PORT must be a valid port number")?;
    let bridge_listener = tokio::net::TcpListener::bind(("127.0.0.1", bridge_port)).await?;
    tokio::spawn(async move {
        if let Err(error) = axum::serve(bridge_listener, bridge).await {
            eprintln!("Browser bridge stopped: {error}");
        }
    });

    let address = env::var("API_ADDRESS").unwrap_or_else(|_| "127.0.0.1:8000".to_owned());
    let listener = tokio::net::TcpListener::bind(&address).await?;
    println!("Rust API listening on http://{address}");
    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal())
        .await?;
    state.monitor.shutdown().await;
    Ok(())
}

async fn shutdown_signal() {
    let _ = tokio::signal::ctrl_c().await;
}
