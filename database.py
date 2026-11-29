import os
import uuid
from datetime import date

from app_config import get_database_url as get_app_database_url

SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS devices (
        device_id TEXT PRIMARY KEY,
        hostname TEXT NOT NULL,
        os_name TEXT NOT NULL,
        os_release TEXT NOT NULL,
        os_version TEXT NOT NULL,
        processor TEXT NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_usage (
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
        usage_day DATE NOT NULL,
        app_name TEXT NOT NULL,
        duration_seconds DOUBLE PRECISION NOT NULL CHECK (duration_seconds >= 0),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (device_id, usage_day, app_name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        ended_at TIMESTAMPTZ,
        status TEXT NOT NULL CHECK (status IN ('active', 'completed', 'interrupted'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS system_samples (
        id BIGSERIAL PRIMARY KEY,
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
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
        network_received_bytes BIGINT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS system_samples_device_day_idx
    ON system_samples (device_id, sampled_on, sampled_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS activity_events (
        id BIGSERIAL PRIMARY KEY,
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        event_day DATE NOT NULL,
        event_type TEXT NOT NULL,
        app_name TEXT,
        domain TEXT,
        details TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS activity_events_device_time_idx
    ON activity_events (device_id, event_day, occurred_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id BIGSERIAL PRIMARY KEY,
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
        title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
        description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'done')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        completed_at TIMESTAMPTZ
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS tasks_device_status_idx
    ON tasks (device_id, status, updated_at DESC)
    """,
)


def get_database_url():
    try:
        return get_app_database_url()
    except RuntimeError as error:
        legacy_url = os.environ.get("TRACKER_DATABASE_URL", "").strip()
        if legacy_url:
            return legacy_url
        raise RuntimeError("Set DATABASE_URL in the root .env file to connect PostgreSQL.") from error


def connect_database(database_url=None):
    url = database_url or get_database_url()
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError("PostgreSQL driver is missing. Run: python -m pip install -r requirements.txt") from error

    try:
        return psycopg.connect(url, connect_timeout=5)
    except psycopg.Error:
        raise RuntimeError("PostgreSQL connection failed. Check DATABASE_URL in .env.") from None


class TrackerDatabase:
    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        for statement in SCHEMA_STATEMENTS:
            self.connection.execute(statement)
        self.connection.commit()

    def interrupt_open_sessions(self, device_id):
        cursor = self.connection.execute(
            """
            UPDATE sessions
            SET ended_at = NOW(), status = 'interrupted'
            WHERE device_id = %s AND status = 'active'
            RETURNING session_id
            """,
            (device_id,),
        )
        for (session_id,) in cursor.fetchall():
            self.add_event(device_id, session_id, "session_interrupted")

    def start_session(self, device_id):
        session_id = uuid.uuid4().hex
        self.connection.execute(
            """
            INSERT INTO sessions (session_id, device_id, status)
            VALUES (%s, %s, 'active')
            """,
            (session_id, device_id),
        )
        self.add_event(device_id, session_id, "session_started")
        return session_id

    def end_session(self, device_id, session_id):
        self.connection.execute(
            """
            UPDATE sessions
            SET ended_at = NOW(), status = 'completed'
            WHERE session_id = %s AND device_id = %s AND status = 'active'
            """,
            (session_id, device_id),
        )
        self.add_event(device_id, session_id, "session_ended")

    def add_event(self, device_id, session_id, event_type, app_name=None, domain=None):
        if event_type == "website_visit":
            if not domain or any(character in domain for character in "/\\?#@"):
                raise ValueError("Website events must contain a domain only")
        self.connection.execute(
            """
            INSERT INTO activity_events (
                device_id, session_id, event_day, event_type, app_name, domain
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (device_id, session_id, date.today(), event_type, app_name, domain),
        )

    def upsert_device(self, device):
        self.connection.execute(
            """
            INSERT INTO devices (device_id, hostname, os_name, os_release, os_version, processor)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (device_id) DO UPDATE SET
                hostname = EXCLUDED.hostname,
                os_name = EXCLUDED.os_name,
                os_release = EXCLUDED.os_release,
                os_version = EXCLUDED.os_version,
                processor = EXCLUDED.processor,
                updated_at = NOW()
            """,
            (
                device["device_id"],
                device["hostname"],
                device["os_name"],
                device["os_release"],
                device["os_version"],
                device["processor"],
            ),
        )

    def add_app_usage(self, device_id, usage_day, app_name, duration_seconds):
        if not app_name or duration_seconds <= 0:
            raise ValueError("App name and a positive duration are required")
        self.connection.execute(
            """
            INSERT INTO app_usage (device_id, usage_day, app_name, duration_seconds)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (device_id, usage_day, app_name) DO UPDATE SET
                duration_seconds = app_usage.duration_seconds + EXCLUDED.duration_seconds,
                updated_at = NOW()
            """,
            (device_id, usage_day, app_name, duration_seconds),
        )

    def add_system_sample(self, device_id, sample, sent_bytes, received_bytes, sampled_on):
        self.connection.execute(
            """
            INSERT INTO system_samples (
                device_id, sampled_at, sampled_on, cpu_percent, memory_percent,
                memory_used_bytes, memory_total_bytes, battery_percent, battery_plugged,
                disk_used_bytes, disk_total_bytes, network_sent_bytes, network_received_bytes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                device_id,
                sample["sampled_at"],
                sampled_on,
                sample["cpu_percent"],
                sample["memory_percent"],
                sample["memory_used_bytes"],
                sample["memory_total_bytes"],
                sample["battery_percent"],
                sample["battery_plugged"],
                sample["disk_used_bytes"],
                sample["disk_total_bytes"],
                sent_bytes,
                received_bytes,
            ),
        )

    def daily_summary(self, device_id, usage_day):
        totals = self.connection.execute(
            """
            SELECT COALESCE(SUM(duration_seconds), 0)
            FROM app_usage
            WHERE device_id = %s AND usage_day = %s
            """,
            (device_id, usage_day),
        ).fetchone()
        apps = self.connection.execute(
            """
            SELECT app_name, duration_seconds
            FROM app_usage
            WHERE device_id = %s AND usage_day = %s
            ORDER BY duration_seconds DESC
            LIMIT 20
            """,
            (device_id, usage_day),
        ).fetchall()
        latest = self.connection.execute(
            """
            SELECT cpu_percent, memory_percent, memory_used_bytes, memory_total_bytes,
                   battery_percent, battery_plugged, disk_used_bytes, disk_total_bytes
            FROM system_samples
            WHERE device_id = %s
            ORDER BY sampled_at DESC
            LIMIT 1
            """,
            (device_id,),
        ).fetchone()
        network = self.connection.execute(
            """
            SELECT COALESCE(SUM(network_sent_bytes), 0),
                   COALESCE(SUM(network_received_bytes), 0)
            FROM system_samples
            WHERE device_id = %s AND sampled_on = %s
            """,
            (device_id, usage_day),
        ).fetchone()
        website_count = self.connection.execute(
            """
            SELECT COUNT(*)
            FROM activity_events
            WHERE device_id = %s AND event_type = 'website_visit'
              AND event_day = %s
            """,
            (device_id, usage_day),
        ).fetchone()
        open_tasks = self.connection.execute(
            """
            SELECT COUNT(*)
            FROM tasks
            WHERE device_id = %s AND status != 'done'
            """,
            (device_id,),
        ).fetchone()
        return {
            "total_app_seconds": totals[0],
            "apps": apps,
            "latest_sample": latest,
            "network_sent_bytes": network[0],
            "network_received_bytes": network[1],
            "website_visits": website_count[0],
            "open_tasks": open_tasks[0],
        }

    def app_usage_today(self, device_id, usage_day):
        return self.connection.execute(
            """
            SELECT app_name, duration_seconds
            FROM app_usage
            WHERE device_id = %s AND usage_day = %s
            ORDER BY duration_seconds DESC
            """,
            (device_id, usage_day),
        ).fetchall()

    def website_usage_today(self, device_id, usage_day):
        return self.connection.execute(
            """
            SELECT domain, COUNT(*), MAX(occurred_at)
            FROM activity_events
            WHERE device_id = %s AND event_type = 'website_visit'
              AND event_day = %s
            GROUP BY domain
            ORDER BY COUNT(*) DESC, MAX(occurred_at) DESC
            """,
            (device_id, usage_day),
        ).fetchall()

    def recent_sessions(self, device_id):
        return self.connection.execute(
            """
            SELECT session_id, started_at, ended_at, status,
                   EXTRACT(EPOCH FROM (COALESCE(ended_at, NOW()) - started_at))::BIGINT
            FROM sessions
            WHERE device_id = %s
            ORDER BY started_at DESC
            LIMIT 100
            """,
            (device_id,),
        ).fetchall()

    def recent_events(self, device_id):
        return self.connection.execute(
            """
            SELECT occurred_at, event_type, COALESCE(app_name, domain, '')
            FROM activity_events
            WHERE device_id = %s
            ORDER BY occurred_at DESC
            LIMIT 200
            """,
            (device_id,),
        ).fetchall()

    def list_tasks(self, device_id):
        return self.connection.execute(
            """
            SELECT id, title, description, status, created_at
            FROM tasks
            WHERE device_id = %s
            ORDER BY CASE status WHEN 'todo' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,
                     updated_at DESC
            LIMIT 200
            """,
            (device_id,),
        ).fetchall()

    def create_task(self, device_id, title, description=""):
        title = title.strip() if isinstance(title, str) else ""
        if not title or len(title) > 160:
            raise ValueError("Task title must be between 1 and 160 characters")
        if not isinstance(description, str) or len(description) > 2000:
            raise ValueError("Task details must be text no longer than 2000 characters")
        cursor = self.connection.execute(
            """
            INSERT INTO tasks (device_id, title, description)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (device_id, title, description.strip()),
        )
        return cursor.fetchone()[0]

    def update_task_status(self, device_id, task_id, status):
        if status not in {"todo", "in_progress", "done"}:
            raise ValueError("Invalid task status")
        self.connection.execute(
            """
            UPDATE tasks
            SET status = %s,
                updated_at = NOW(),
                completed_at = CASE WHEN %s = 'done' THEN NOW() ELSE NULL END
            WHERE id = %s AND device_id = %s
            """,
            (status, status, task_id, device_id),
        )

    def delete_task(self, device_id, task_id):
        self.connection.execute(
            "DELETE FROM tasks WHERE id = %s AND device_id = %s",
            (task_id, device_id),
        )
