import threading
import unittest
from unittest.mock import patch

from monitor_service import MonitorManager


class FakeWorker:
    created = 0

    def __init__(self, user_id, _database_url):
        type(self).created += 1
        self.user_id = user_id
        self.session_id = "session-{}".format(user_id)
        self.active_app = "editor.exe"
        self.metrics = None
        self.error = None
        self.ready = threading.Event()
        self.alive = False

    def start(self):
        self.alive = True
        self.ready.set()

    def is_alive(self):
        return self.alive


class MonitorManagerTests(unittest.TestCase):
    def test_start_is_idempotent_for_the_current_user(self):
        manager = MonitorManager()
        FakeWorker.created = 0

        with patch("monitor_service._MonitorWorker", FakeWorker):
            first = manager.start(7, "postgresql://test")
            second = manager.start(7, "postgresql://test")

        self.assertTrue(first["active"])
        self.assertTrue(second["active"])
        self.assertEqual(FakeWorker.created, 1)

    def test_another_user_cannot_take_over_the_active_device_monitor(self):
        manager = MonitorManager()

        with patch("monitor_service._MonitorWorker", FakeWorker):
            manager.start(7, "postgresql://test")
            with self.assertRaisesRegex(RuntimeError, "Another account"):
                manager.start(8, "postgresql://test")


if __name__ == "__main__":
    unittest.main()
