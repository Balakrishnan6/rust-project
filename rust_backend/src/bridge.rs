use std::net::IpAddr;

use crate::monitor::MonitorManager;
use axum::{
    Json, Router,
    body::Bytes,
    extract::State,
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::{IntoResponse, Response},
    routing::post,
};
use serde::Deserialize;
use serde_json::json;

const MAX_BODY_BYTES: usize = 2048;

pub fn router(monitor: MonitorManager) -> Router {
    Router::new()
        .route("/events/domain", post(record_domain).options(preflight))
        .layer(axum::extract::DefaultBodyLimit::max(MAX_BODY_BYTES))
        .with_state(monitor)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DomainRequest {
    domain: String,
}

async fn preflight(headers: HeaderMap) -> Response {
    let Some(origin) = trusted_origin(&headers) else {
        return (
            StatusCode::FORBIDDEN,
            Json(json!({"error":"Browser extension origin is required"})),
        )
            .into_response();
    };
    let mut response = StatusCode::NO_CONTENT.into_response();
    add_cors_headers(response.headers_mut(), origin);
    response.headers_mut().insert(
        header::ACCESS_CONTROL_ALLOW_METHODS,
        HeaderValue::from_static("POST, OPTIONS"),
    );
    response.headers_mut().insert(
        header::ACCESS_CONTROL_ALLOW_HEADERS,
        HeaderValue::from_static("Content-Type"),
    );
    response
}

async fn record_domain(
    State(monitor): State<MonitorManager>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let origin = trusted_origin(&headers);
    let Some(origin) = origin else {
        return (
            StatusCode::FORBIDDEN,
            Json(json!({"error":"Browser extension origin is required"})),
        )
            .into_response();
    };
    let payload: DomainRequest = match serde_json::from_slice(&body) {
        Ok(payload) => payload,
        Err(_) => {
            return bridge_json(
                StatusCode::BAD_REQUEST,
                json!({"error":"Send a JSON object containing only a valid domain"}),
                origin,
            );
        }
    };
    let domain = match validate_domain(&payload.domain) {
        Ok(domain) => domain,
        Err(_) => {
            return bridge_json(
                StatusCode::BAD_REQUEST,
                json!({"error":"Send a JSON object containing only a valid domain"}),
                origin,
            );
        }
    };
    if !monitor.submit_domain(domain).await {
        return bridge_json(
            StatusCode::CONFLICT,
            json!({"error":"No active tracking session"}),
            origin,
        );
    }
    bridge_json(StatusCode::ACCEPTED, json!({"accepted":true}), origin)
}

fn trusted_origin(headers: &HeaderMap) -> Option<&str> {
    headers
        .get(header::ORIGIN)
        .and_then(|value| value.to_str().ok())
        .filter(|origin| {
            origin.starts_with("chrome-extension://") || origin.starts_with("moz-extension://")
        })
}

fn add_cors_headers(headers: &mut HeaderMap, origin: &str) {
    if let Ok(value) = HeaderValue::from_str(origin) {
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, value);
    }
    headers.insert(header::VARY, HeaderValue::from_static("Origin"));
}

fn bridge_json(status: StatusCode, body: serde_json::Value, origin: &str) -> Response {
    let mut response = (status, Json(body)).into_response();
    add_cors_headers(response.headers_mut(), origin);
    response
}

fn validate_domain(value: &str) -> Result<String, ()> {
    if value.is_empty()
        || value.len() > 253
        || value.chars().any(|character| "/\\?#@:".contains(character))
    {
        return Err(());
    }
    let ascii = idna::domain_to_ascii(value.trim_end_matches('.'))
        .map_err(|_| ())?
        .to_ascii_lowercase();
    if ascii.parse::<IpAddr>().is_ok() {
        return Ok(ascii);
    }
    if ascii.len() > 253 {
        return Err(());
    }
    for label in ascii.split('.') {
        if label.is_empty()
            || label.len() > 63
            || label.starts_with('-')
            || label.ends_with('-')
            || !label
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-')
        {
            return Err(());
        }
    }
    if !ascii.contains('.') {
        return Err(());
    }
    Ok(ascii)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_and_normalizes_domain_only() {
        assert_eq!(
            validate_domain("EXAMPLE.COM.").unwrap(),
            "example.com"
        );
        assert_eq!(validate_domain("münich.example").unwrap(), "xn--mnich-kva.example");
        assert_eq!(validate_domain("127.0.0.1").unwrap(), "127.0.0.1");
    }

    #[test]
    fn rejects_urls_and_single_label_hosts() {
        assert!(validate_domain("https://example.com/path").is_err());
        assert!(validate_domain("example").is_err());
        assert!(validate_domain("bad..example").is_err());
    }
}
