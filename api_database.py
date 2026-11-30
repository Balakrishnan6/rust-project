import uuid
from datetime import date, timedelta

import psycopg

from app_config import get_database_url


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS tracker_users (
        id BIGSERIAL PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        display_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_auth_sessions (
        token_hash TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE,
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS tracker_auth_sessions_expiry_idx
    ON tracker_auth_sessions (expires_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_devices (
        user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE,
        device_id TEXT NOT NULL,
        hostname TEXT NOT NULL,
        os_name TEXT NOT NULL,
        os_release TEXT NOT NULL,
        os_version TEXT NOT NULL,
        processor TEXT NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, device_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_sessions (
        session_id TEXT PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE,
        device_id TEXT NOT NULL,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        ended_at TIMESTAMPTZ,
        status TEXT NOT NULL CHECK (status IN ('active', 'completed', 'interrupted')),
        UNIQUE (user_id, session_id, device_id),
        FOREIGN KEY (user_id, device_id)
            REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS tracker_sessions_user_time_idx
    ON tracker_sessions (user_id, started_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_app_usage (
        user_id BIGINT NOT NULL,
        device_id TEXT NOT NULL,
        usage_day DATE NOT NULL,
        app_name TEXT NOT NULL,
        duration_seconds DOUBLE PRECISION NOT NULL CHECK (duration_seconds >= 0),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, device_id, usage_day, app_name),
        FOREIGN KEY (user_id, device_id)
            REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_system_samples (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL,
        device_id TEXT NOT NULL,
        sampled_at TIMESTAMPTZ NOT NULL,
        sampled_on DATE NOT NULL,
        cpu_percent REAL NOT NULL,
        memory_percent REAL NOT NULL,
        memory_used_bytes BIGINT NOT NULL,
        memory_total_bytes BIGINT NOT NULL,
        battery_percent REAL,
        battery_plugged BOOLEAN,
        disk_used_bytes BIGINT NOT NULL,
        disk_total_bytes BIGINT NOT NULL,
        network_sent_bytes BIGINT NOT NULL,
        network_received_bytes BIGINT NOT NULL,
        FOREIGN KEY (user_id, device_id)
            REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS tracker_system_samples_user_day_idx
    ON tracker_system_samples (user_id, sampled_on, sampled_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_activity_events (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL,
        device_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        event_day DATE NOT NULL,
        event_type TEXT NOT NULL,
        app_name TEXT,
        domain TEXT,
        FOREIGN KEY (user_id, session_id, device_id)
            REFERENCES tracker_sessions(user_id, session_id, device_id) ON DELETE CASCADE,
        FOREIGN KEY (user_id, device_id)
            REFERENCES tracker_devices(user_id, device_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS tracker_events_user_time_idx
    ON tracker_activity_events (user_id, event_day, occurred_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS tracker_tasks (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES tracker_users(id) ON DELETE CASCADE,
        title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
        description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'todo'
            CHECK (status IN ('todo', 'in_progress', 'done')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        completed_at TIMESTAMPTZ
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS tracker_tasks_user_status_idx
    ON tracker_tasks (user_id, status, updated_at DESC)
    """,
)

MANAGED_TABLES = (
    "tracker_auth_sessions",
    "tracker_activity_events",
    "tracker_app_usage",
    "tracker_system_samples",
    "tracker_tasks",
    "tracker_sessions",
    "tracker_devices",
    "tracker_users",
    "activity_events",
    "app_usage",
    "system_samples",
    "tasks",
    "sessions",
    "devices",
)


def connect_database(database_url=None):
    url = database_url or get_database_url()
    try:
        return psycopg.connect(url, connect_timeout=5)
    except psycopg.Error:
        raise RuntimeError("PostgreSQL connection failed. Check DATABASE_URL in .env.") from None


def initialize_schema(connection):
    for statement in SCHEMA_STATEMENTS:
        connection.execute(statement)
    connection.commit()


def reset_managed_schema(connection, expected_database):
    actual_database = connection.execute("SELECT current_database()").fetchone()[0]
    if actual_database != expected_database:
        raise RuntimeError(
            "Refusing reset: connected to {!r}, expected {!r}.".format(
                actual_database, expected_database
            )
        )
    for table in MANAGED_TABLES:
        connection.execute("DROP TABLE IF EXISTS {} RESTRICT".format(table))
    connection.commit()
    initialize_schema(connection)


class TrackerStore:
    def __init__(self, connection):
        self.connection = connection

    def register_user(self, email, display_name, password_hash):
        self.connection.execute("SELECT pg_advisory_xact_lock(684231947)")
        is_first_user = self.connection.execute(
            "SELECT NOT EXISTS (SELECT 1 FROM tracker_users)"
        ).fetchone()[0]
        role = "admin" if is_first_user else "user"
        row = self.connection.execute(
            """
            INSERT INTO tracker_users (email, display_name, password_hash, role)
            VALUES (%s, %s, %s, %s)
            RETURNING id, email, display_name, role, created_at
            """,
            (email, display_name, password_hash, role),
        ).fetchone()
        return _user_dict(row)

    def find_user_by_email(self, email):
        row = self.connection.execute(
            """
            SELECT id, email, display_name, password_hash, role
            FROM tracker_users WHERE email = %s
            """,
            (email,),
        ).fetchone()
        return row

    def create_auth_session(self, user_id, token_hash, expires_at):
        self.connection.execute(
            """
            INSERT INTO tracker_auth_sessions (token_hash, user_id, expires_at)
            VALUES (%s, %s, %s)
            """,
            (token_hash, user_id, expires_at),
        )

    def user_for_session(self, token_hash):
        row = self.connection.execute(
            """
            SELECT u.id, u.email, u.display_name, u.role
            FROM tracker_auth_sessions AS s
            JOIN tracker_users AS u ON u.id = s.user_id
            WHERE s.token_hash = %s AND s.expires_at > NOW()
            """,
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        return _user_dict(row)

    def delete_auth_session(self, token_hash):
        self.connection.execute(
            "DELETE FROM tracker_auth_sessions WHERE token_hash = %s",
            (token_hash,),
        )

    def list_users(self):
        rows = self.connection.execute(
            """
            SELECT id, email, display_name, role, created_at
            FROM tracker_users ORDER BY created_at, id
            """
        ).fetchall()
        return [_user_dict(row) for row in rows]

    def update_user_role(self, user_id, role):
        if role not in {"admin", "user"}:
            raise ValueError("Role must be admin or user")
        self.connection.execute("SELECT pg_advisory_xact_lock(684231947)")
        current = self.connection.execute(
            "SELECT role FROM tracker_users WHERE id = %s FOR UPDATE",
            (user_id,),
        ).fetchone()
        if current is None:
            return None
        if current[0] == "admin" and role == "user":
            admin_count = self.connection.execute(
                "SELECT COUNT(*) FROM tracker_users WHERE role = 'admin'"
            ).fetchone()[0]
            if admin_count <= 1:
                raise ValueError("At least one Admin account must remain")
        row = self.connection.execute(
            """
            UPDATE tracker_users SET role = %s WHERE id = %s
            RETURNING id, email, display_name, role, created_at
            """,
            (role, user_id),
        ).fetchone()
        return _user_dict(row)

    def upsert_device(self, user_id, device):
        self.connection.execute(
            """
            INSERT INTO tracker_devices
                (user_id, device_id, hostname, os_name, os_release, os_version, processor)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id, device_id) DO UPDATE SET
                hostname = EXCLUDED.hostname,
                os_name = EXCLUDED.os_name,
                os_release = EXCLUDED.os_release,
                os_version = EXCLUDED.os_version,
                processor = EXCLUDED.processor,
                updated_at = NOW()
            """,
            (
                user_id,
                device["device_id"],
                device["hostname"],
                device["os_name"],
                device["os_release"],
                device["os_version"],
                device["processor"],
            ),
        )

    def start_session(self, user_id, device_id):
        self.connection.execute(
            """
            UPDATE tracker_sessions SET ended_at = NOW(), status = 'interrupted'
            WHERE user_id = %s AND device_id = %s AND status = 'active'
            """,
            (user_id, device_id),
        )
        session_id = uuid.uuid4().hex
        self.connection.execute(
            """
            INSERT INTO tracker_sessions (session_id, user_id, device_id, status)
            VALUES (%s, %s, %s, 'active')
            """,
            (session_id, user_id, device_id),
        )
        self.add_event(user_id, device_id, session_id, "session_started")
        return session_id

    def end_session(self, user_id, device_id, session_id, status="completed"):
        if status not in {"completed", "interrupted"}:
            raise ValueError("Invalid session end status")
        self.connection.execute(
            """
            UPDATE tracker_sessions
            SET ended_at = NOW(), status = %s
            WHERE session_id = %s AND user_id = %s AND device_id = %s AND status = 'active'
            """,
            (status, session_id, user_id, device_id),
        )
        self.add_event(user_id, device_id, session_id, "session_ended")

    def add_event(self, user_id, device_id, session_id, event_type, app_name=None, domain=None):
        if event_type == "website_visit":
            if not domain or any(character in domain for character in "/\\?#@"):
                raise ValueError("Website events must contain a domain only")
        self.connection.execute(
            """
            INSERT INTO tracker_activity_events
                (user_id, device_id, session_id, event_day, event_type, app_name, domain)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (user_id, device_id, session_id, date.today(), event_type, app_name, domain),
        )

    def add_app_usage(self, user_id, device_id, usage_day, app_name, duration_seconds):
        if not app_name or duration_seconds <= 0:
            raise ValueError("App name and a positive duration are required")
        self.connection.execute(
            """
            INSERT INTO tracker_app_usage
                (user_id, device_id, usage_day, app_name, duration_seconds)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (user_id, device_id, usage_day, app_name) DO UPDATE SET
                duration_seconds = tracker_app_usage.duration_seconds + EXCLUDED.duration_seconds,
                updated_at = NOW()
            """,
            (user_id, device_id, usage_day, app_name, duration_seconds),
        )

    def add_system_sample(self, user_id, device_id, sample, sent_bytes, received_bytes, sampled_on):
        self.connection.execute(
            """
            INSERT INTO tracker_system_samples (
                user_id, device_id, sampled_at, sampled_on, cpu_percent, memory_percent,
                memory_used_bytes, memory_total_bytes, battery_percent, battery_plugged,
                disk_used_bytes, disk_total_bytes, network_sent_bytes, network_received_bytes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                user_id, device_id, sample["sampled_at"], sampled_on,
                sample["cpu_percent"], sample["memory_percent"], sample["memory_used_bytes"],
                sample["memory_total_bytes"], sample["battery_percent"], sample["battery_plugged"],
                sample["disk_used_bytes"], sample["disk_total_bytes"], sent_bytes, received_bytes,
            ),
        )

    def dashboard(self, user_id):
        today = date.today()
        summary = self.connection.execute(
            """
            SELECT COALESCE(SUM(duration_seconds), 0)
            FROM tracker_app_usage WHERE user_id = %s AND usage_day = %s
            """,
            (user_id, today),
        ).fetchone()[0]
        visits = self.connection.execute(
            """
            SELECT COUNT(*) FROM tracker_activity_events
            WHERE user_id = %s AND event_type = 'website_visit' AND event_day = %s
            """,
            (user_id, today),
        ).fetchone()[0]
        open_tasks = self.connection.execute(
            "SELECT COUNT(*) FROM tracker_tasks WHERE user_id = %s AND status != 'done'",
            (user_id,),
        ).fetchone()[0]
        latest = self.connection.execute(
            """
            SELECT cpu_percent, memory_percent, memory_used_bytes, memory_total_bytes,
                   battery_percent, battery_plugged, disk_used_bytes, disk_total_bytes
            FROM tracker_system_samples
            WHERE user_id = %s ORDER BY sampled_at DESC LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        network = self.connection.execute(
            """
            SELECT COALESCE(SUM(network_sent_bytes), 0),
                   COALESCE(SUM(network_received_bytes), 0)
            FROM tracker_system_samples WHERE user_id = %s AND sampled_on = %s
            """,
            (user_id, today),
        ).fetchone()
        apps = self.apps(user_id)
        return {
            "total_app_seconds": summary,
            "website_visits": visits,
            "open_tasks": open_tasks,
            "latest_sample": latest,
            "network_sent_bytes": network[0],
            "network_received_bytes": network[1],
            "apps": apps[:5],
            "weekly_app_usage": self.weekly_app_usage(user_id),
        }

    def weekly_app_usage(self, user_id):
        today = date.today()
        start_day = today - timedelta(days=6)
        rows = self.connection.execute(
            """
            SELECT usage_day, COALESCE(SUM(duration_seconds), 0)
            FROM tracker_app_usage
            WHERE user_id = %s AND usage_day BETWEEN %s AND %s
            GROUP BY usage_day
            ORDER BY usage_day
            """,
            (user_id, start_day, today),
        ).fetchall()
        totals = {row[0]: row[1] for row in rows}
        return [
            {
                "day": (start_day + timedelta(days=index)).isoformat(),
                "duration_seconds": totals.get(
                    start_day + timedelta(days=index),
                    0,
                ),
            }
            for index in range(7)
        ]

    def apps(self, user_id):
        return self.connection.execute(
            """
            SELECT app_name, duration_seconds FROM tracker_app_usage
            WHERE user_id = %s AND usage_day = %s
            ORDER BY duration_seconds DESC LIMIT 100
            """,
            (user_id, date.today()),
        ).fetchall()

    def websites(self, user_id):
        return self.connection.execute(
            """
            SELECT domain, COUNT(*), MAX(occurred_at)
            FROM tracker_activity_events
            WHERE user_id = %s AND event_type = 'website_visit' AND event_day = %s
            GROUP BY domain ORDER BY COUNT(*) DESC, MAX(occurred_at) DESC
            """,
            (user_id, date.today()),
        ).fetchall()

    def sessions(self, user, limit=100):
        if user["role"] == "admin":
            rows = self.connection.execute(
                """
                SELECT s.session_id, s.started_at, s.ended_at, s.status,
                       EXTRACT(EPOCH FROM (COALESCE(s.ended_at, NOW()) - s.started_at))::BIGINT,
                       u.email, u.display_name
                FROM tracker_sessions AS s
                JOIN tracker_users AS u ON u.id = s.user_id
                ORDER BY s.started_at DESC LIMIT %s
                """,
                (limit,),
            ).fetchall()
        else:
            rows = self.connection.execute(
                """
                SELECT session_id, started_at, ended_at, status,
                       EXTRACT(EPOCH FROM (COALESCE(ended_at, NOW()) - started_at))::BIGINT
                FROM tracker_sessions
                WHERE user_id = %s ORDER BY started_at DESC LIMIT %s
                """,
                (user["id"], limit),
            ).fetchall()
        return rows

    def events(self, user_id):
        return self.connection.execute(
            """
            SELECT occurred_at, event_type, COALESCE(app_name, domain, '')
            FROM tracker_activity_events WHERE user_id = %s
            ORDER BY occurred_at DESC LIMIT 200
            """,
            (user_id,),
        ).fetchall()

    def tasks(self, user_id):
        return self.connection.execute(
            """
            SELECT id, title, description, status, created_at
            FROM tracker_tasks WHERE user_id = %s
            ORDER BY CASE status WHEN 'todo' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,
                     updated_at DESC LIMIT 200
            """,
            (user_id,),
        ).fetchall()

    def create_task(self, user_id, title, description=""):
        title = title.strip() if isinstance(title, str) else ""
        if not title or len(title) > 160:
            raise ValueError("Task title must be between 1 and 160 characters")
        if not isinstance(description, str) or len(description) > 2000:
            raise ValueError("Task details must be text no longer than 2000 characters")
        row = self.connection.execute(
            """
            INSERT INTO tracker_tasks (user_id, title, description)
            VALUES (%s, %s, %s) RETURNING id, title, description, status, created_at
            """,
            (user_id, title, description.strip()),
        ).fetchone()
        return row

    def update_task(self, user_id, task_id, status):
        if status not in {"todo", "in_progress", "done"}:
            raise ValueError("Invalid task status")
        return self.connection.execute(
            """
            UPDATE tracker_tasks
            SET status = %s, updated_at = NOW(),
                completed_at = CASE WHEN %s = 'done' THEN NOW() ELSE NULL END
            WHERE id = %s AND user_id = %s
            RETURNING id
            """,
            (status, status, task_id, user_id),
        ).fetchone()

    def delete_task(self, user_id, task_id):
        return self.connection.execute(
            "DELETE FROM tracker_tasks WHERE id = %s AND user_id = %s RETURNING id",
            (task_id, user_id),
        ).fetchone()


def _user_dict(row):
    if row is None:
        return None
    return {
        "id": row[0],
        "email": row[1],
        "display_name": row[2],
        "role": row[3],
        **({"created_at": row[4]} if len(row) > 4 else {}),
    }
