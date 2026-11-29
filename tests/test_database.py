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


if __name__ == "__main__":
    unittest.main()
