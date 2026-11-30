import unittest
from datetime import date, timedelta

from api_database import TrackerStore


class FakeConnection:
    def __init__(self, *, first_user=False, role="admin", admin_count=1):
        self.statements = []
        self.first_user = first_user
        self.role = role
        self.admin_count = admin_count
        self.last_statement = ""
        self.last_params = None

    def execute(self, statement, params=None):
        self.last_statement = statement
        self.last_params = params
        self.statements.append((statement, params))
        return self

    def fetchone(self):
        if "NOT EXISTS" in self.last_statement:
            return (self.first_user,)
        if "INSERT INTO tracker_users" in self.last_statement:
            return (1, self.last_params[0], self.last_params[1], self.last_params[3], None)
        if "SELECT role FROM tracker_users" in self.last_statement:
            return (self.role,)
        if "SELECT COUNT(*) FROM tracker_users" in self.last_statement:
            return (self.admin_count,)
        return None

    def fetchall(self):
        return []


class TrackerStoreTests(unittest.TestCase):
    def test_weekly_app_usage_returns_seven_days(self):
        connection = FakeConnection()
        result = TrackerStore(connection).weekly_app_usage(29)
        statement, params = connection.statements[-1]
        today = date.today()
        self.assertEqual(len(result), 7)
        self.assertIn("GROUP BY usage_day", statement)
        self.assertEqual(params, (29, today - timedelta(days=6), today))

    def test_first_registration_is_admin_and_later_registration_is_user(self):
        for is_first, expected_role in ((True, "admin"), (False, "user")):
            connection = FakeConnection(first_user=is_first)
            user = TrackerStore(connection).register_user(
                "person@example.com", "Person", "stored-hash"
            )
            insert = next(
                params
                for statement, params in connection.statements
                if "INSERT INTO tracker_users" in statement
            )
            self.assertEqual(insert[3], expected_role)
            self.assertEqual(user["role"], expected_role)
            self.assertNotIn("stored-hash", str(user))

    def test_regular_user_session_query_is_scoped_to_its_owner(self):
        connection = FakeConnection()
        TrackerStore(connection).sessions({"id": 29, "role": "user"})
        statement, params = connection.statements[-1]
        self.assertIn("WHERE user_id = %s", statement)
        self.assertEqual(params, (29, 100))
        self.assertNotIn("JOIN tracker_users", statement)

    def test_admin_session_query_can_include_all_accounts(self):
        connection = FakeConnection()
        TrackerStore(connection).sessions({"id": 29, "role": "admin"})
        statement, params = connection.statements[-1]
        self.assertIn("JOIN tracker_users", statement)
        self.assertNotIn("WHERE s.user_id", statement)
        self.assertEqual(params, (100,))

    def test_user_task_query_is_scoped_to_its_owner(self):
        connection = FakeConnection()
        TrackerStore(connection).tasks(29)
        statement, params = connection.statements[-1]
        self.assertIn("WHERE user_id = %s", statement)
        self.assertEqual(params, (29,))

    def test_last_admin_cannot_be_demoted(self):
        connection = FakeConnection(role="admin", admin_count=1)
        with self.assertRaisesRegex(ValueError, "At least one Admin"):
            TrackerStore(connection).update_user_role(1, "user")
        self.assertFalse(
            any("UPDATE tracker_users SET role" in statement for statement, _ in connection.statements)
        )


if __name__ == "__main__":
    unittest.main()
