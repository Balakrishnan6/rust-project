import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from api_database import (
    TrackerStore,
    connect_database,
    initialize_schema,
)
from app_config import cookie_secure, frontend_origins, get_database_url
from auth_security import hash_password, hash_session_token, new_session_token, verify_password
from browser_bridge import BrowserBridge
from monitor_service import MonitorManager


SESSION_COOKIE = "tracker_session"
SESSION_DAYS = 7
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DUMMY_PASSWORD_HASH = hash_password("constant-time-login-check")
monitor_manager = MonitorManager()
browser_bridge = None

app = FastAPI(title="Laptop Usage Tracker API", version="1.0.0")
allowed_origins = frontend_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)


class RegisterRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class RoleRequest(BaseModel):
    role: str


class TaskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)


class TaskStatusRequest(BaseModel):
    status: str


@contextmanager
def store_connection():
    connection = connect_database()
    try:
        yield TrackerStore(connection)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@app.middleware("http")
async def validate_browser_origin(request: Request, call_next):
    if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
        origin = request.headers.get("origin")
        if origin not in allowed_origins:
            return Response(status_code=403, content="Untrusted request origin")
    return await call_next(request)


@app.on_event("startup")
def startup():
    global browser_bridge
    database_url = get_database_url()
    connection = connect_database(database_url)
    try:
        initialize_schema(connection)
        connection.execute("DELETE FROM tracker_auth_sessions WHERE expires_at <= NOW()")
        connection.commit()
    finally:
        connection.close()
    browser_bridge = BrowserBridge(monitor_manager.add_domain)
    browser_bridge.start()


@app.on_event("shutdown")
def shutdown():
    global browser_bridge
    if browser_bridge:
        browser_bridge.close()
        browser_bridge = None
    monitor_manager.close()


def current_user(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status_code=401, detail="Please sign in")
    with store_connection() as store:
        user = store.user_for_session(hash_session_token(token))
    if user is None:
        raise HTTPException(status_code=401, detail="Session expired; please sign in again")
    return user


def require_admin(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access is required")
    return user


def _validate_email(email):
    normalized = email.strip().lower()
    if len(normalized) > 254 or not EMAIL_PATTERN.fullmatch(normalized):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    return normalized


def _set_login_cookie(response, user_id):
    token = new_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    with store_connection() as store:
        store.create_auth_session(user_id, hash_session_token(token), expires_at)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_DAYS * 24 * 60 * 60,
        httponly=True,
        secure=cookie_secure(),
        samesite="strict",
        path="/api",
    )


@app.get("/api/health")
def health():
    return {"ok": True}


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterRequest, response: Response):
    email = _validate_email(body.email)
    display_name = body.display_name.strip()
    if not display_name:
        raise HTTPException(status_code=422, detail="Display name is required")
    with store_connection() as store:
        try:
            user = store.register_user(email, display_name, hash_password(body.password))
        except psycopg.errors.UniqueViolation as error:
            raise HTTPException(
                status_code=409, detail="An account with this email already exists"
            ) from error
    _set_login_cookie(response, user["id"])
    return {"user": user, "message": "First account is Admin; later accounts start as User"}


@app.post("/api/auth/login")
def login(body: LoginRequest, response: Response):
    email = _validate_email(body.email)
    with store_connection() as store:
        row = store.find_user_by_email(email)
    valid_password = verify_password(
        body.password, row[3] if row is not None else DUMMY_PASSWORD_HASH
    )
    if row is None or not valid_password:
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    user = {"id": row[0], "email": row[1], "display_name": row[2], "role": row[4]}
    _set_login_cookie(response, user["id"])
    return {"user": user}


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response, user=Depends(current_user)):
    token = request.cookies.get(SESSION_COOKIE)
    monitor_manager.stop(user["id"])
    with store_connection() as store:
        store.delete_auth_session(hash_session_token(token))
    response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="strict")
    response.status_code = 204
    return response


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return {"user": user}


@app.get("/api/admin/users")
def list_users(_admin=Depends(require_admin)):
    with store_connection() as store:
        return {"users": store.list_users()}


@app.patch("/api/admin/users/{user_id}/role")
def change_user_role(user_id: int, body: RoleRequest, _admin=Depends(require_admin)):
    if body.role not in {"admin", "user"}:
        raise HTTPException(status_code=422, detail="Role must be admin or user")
    with store_connection() as store:
        try:
            user = store.update_user_role(user_id, body.role)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return {"user": user}


@app.get("/api/dashboard")
def dashboard(user=Depends(current_user)):
    with store_connection() as store:
        data = store.dashboard(user["id"])
    sample = data["latest_sample"]
    latest_sample = None
    if sample is not None:
        latest_sample = {
            "cpu_percent": sample[0],
            "memory_percent": sample[1],
            "memory_used_bytes": sample[2],
            "memory_total_bytes": sample[3],
            "battery_percent": sample[4],
            "battery_plugged": sample[5],
            "disk_used_bytes": sample[6],
            "disk_total_bytes": sample[7],
        }
    return {
        "total_app_seconds": data["total_app_seconds"],
        "website_visits": data["website_visits"],
        "open_tasks": data["open_tasks"],
        "latest_sample": latest_sample,
        "network_sent_bytes": data["network_sent_bytes"],
        "network_received_bytes": data["network_received_bytes"],
        "top_apps": data["apps"],
        "weekly_app_usage": data["weekly_app_usage"],
    }


@app.get("/api/apps")
def apps(user=Depends(current_user)):
    with store_connection() as store:
        rows = store.apps(user["id"])
    return {"apps": [{"name": row[0], "duration_seconds": row[1]} for row in rows]}


@app.get("/api/websites")
def websites(user=Depends(current_user)):
    with store_connection() as store:
        rows = store.websites(user["id"])
    return {
        "websites": [
            {"domain": row[0], "visits": row[1], "last_seen": row[2]} for row in rows
        ]
    }


@app.get("/api/sessions")
def sessions(user=Depends(current_user)):
    with store_connection() as store:
        rows = store.sessions(user)
    result = []
    for row in rows:
        item = {
            "session_id": row[0],
            "started_at": row[1],
            "ended_at": row[2],
            "status": row[3],
            "duration_seconds": row[4],
        }
        if user["role"] == "admin":
            item.update({"email": row[5], "display_name": row[6]})
        result.append(item)
    return {"sessions": result}


@app.get("/api/events")
def events(user=Depends(current_user)):
    with store_connection() as store:
        rows = store.events(user["id"])
    return {
        "events": [
            {"occurred_at": row[0], "event_type": row[1], "subject": row[2]}
            for row in rows
        ]
    }


@app.get("/api/tasks")
def tasks(user=Depends(current_user)):
    with store_connection() as store:
        rows = store.tasks(user["id"])
    return {
        "tasks": [
            {
                "id": row[0], "title": row[1], "description": row[2],
                "status": row[3], "created_at": row[4],
            }
            for row in rows
        ]
    }


@app.post("/api/tasks", status_code=201)
def create_task(body: TaskRequest, user=Depends(current_user)):
    with store_connection() as store:
        try:
            row = store.create_task(user["id"], body.title, body.description)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "task": {
            "id": row[0], "title": row[1], "description": row[2],
            "status": row[3], "created_at": row[4],
        }
    }


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: int, body: TaskStatusRequest, user=Depends(current_user)):
    with store_connection() as store:
        try:
            row = store.update_task(user["id"], task_id, body.status)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"updated": True}


@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, user=Depends(current_user)):
    with store_connection() as store:
        row = store.delete_task(user["id"], task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return Response(status_code=204)


@app.post("/api/tracking/start")
def start_tracking(user=Depends(current_user)):
    try:
        state = monitor_manager.start(user["id"], get_database_url())
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return state


@app.post("/api/tracking/stop")
def stop_tracking(user=Depends(current_user)):
    monitor_manager.stop(user["id"])
    return {"active": False}


@app.get("/api/tracking/status")
def tracking_status(user=Depends(current_user)):
    return monitor_manager.status(user["id"])


@app.post("/api/tracking/heartbeat")
def tracking_heartbeat(user=Depends(current_user)):
    return monitor_manager.heartbeat(user["id"])
