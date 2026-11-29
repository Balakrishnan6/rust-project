import os
import unittest
from datetime import date
from unittest.mock import patch

from database import SCHEMA_STATEMENTS, TrackerDatabase, get_database_url


class FakeConnection:
    def __init__(self):
        self.statements = []
        self.commit_count = 0

    def execute(self, statement, params=None):
        self.statements.append((statement, params))
        return self

    def fetchone(self):
        return (42,)

    def fetchall(self):
        return []

    def commit(self):
        self.commit_count += 1


class DatabaseTests(unittest.TestCase):
    def test_requires_postgresql_connection_string(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "TRACKER_DATABASE_URL"):
                get_database_url()

    def test_initializes_schema_and_upserts_usage_with_parameters(self):
        connection = FakeConnection()
        database = TrackerDatabase(connection)

        database.initialize()
        database.add_app_usage("device-1", date(2026, 11, 29), "editor.exe", 12.5)

        self.assertEqual(len(connection.statements), len(SCHEMA_STATEMENTS) + 1)
        self.assertEqual(connection.commit_count, 1)
        usage_sql, params = connection.statements[-1]
        self.assertIn("ON CONFLICT (device_id, usage_day, app_name)", usage_sql)
        self.assertEqual(params, ("device-1", date(2026, 11, 29), "editor.exe", 12.5))

    def test_rejects_empty_app_or_nonpositive_duration(self):
        database = TrackerDatabase(FakeConnection())
        with self.assertRaises(ValueError):
            database.add_app_usage("device-1", date.today(), "", 4)
        with self.assertRaises(ValueError):
            database.add_app_usage("device-1", date.today(), "editor.exe", 0)

    def test_creates_session_events_and_todo_rows(self):
        connection = FakeConnection()
        database = TrackerDatabase(connection)

        session_id = database.start_session("device-1")
        task_id = database.create_task("device-1", "Review notes", "Finish the draft")
        database.update_task_status("device-1", task_id, "done")
        database.end_session("device-1", session_id)

        self.assertTrue(session_id)
        self.assertEqual(task_id, 42)
        statements = [statement for statement, _params in connection.statements]
        self.assertTrue(any("INSERT INTO sessions" in statement for statement in statements))
        self.assertEqual(
            sum("INSERT INTO activity_events" in statement for statement in statements), 2
        )
        self.assertTrue(any("INSERT INTO tasks" in statement for statement in statements))
        self.assertTrue(any("UPDATE tasks" in statement for statement in statements))

    def test_website_event_cannot_store_a_url_path(self):
        database = TrackerDatabase(FakeConnection())
        with self.assertRaisesRegex(ValueError, "domain only"):
            database.add_event(
                "device-1",
                "session-1",
                "website_visit",
                domain="example.com/private",
            )


if __name__ == "__main__":
    unittest.main()
