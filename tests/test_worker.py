import threading
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import desktop_app


class FakeConnection:
    def __init__(self):
        self.closed = False
        self.commits = 0

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


class FakeDatabase:
    def __init__(self, connection):
        self.connection = connection
        self.app_usage = []
        self.samples = []

    def initialize(self):
        pass

    def upsert_device(self, _device):
        pass

    def interrupt_open_sessions(self, _device_id):
        pass

    def start_session(self, _device_id):
        return "session-1"

    def end_session(self, _device_id, _session_id):
        pass

    def add_event(self, *_values, **_named):
        pass

    def add_app_usage(self, *values):
        self.app_usage.append(values)

    def add_system_sample(self, *values):
        self.samples.append(values)

    def daily_summary(self, _device_id, _usage_day):
        return {
            "total_app_seconds": 1,
            "apps": [("editor.exe", 1)],
            "latest_sample": None,
            "network_sent_bytes": 0,
            "network_received_bytes": 0,
            "website_visits": 0,
            "open_tasks": 0,
        }

    def app_usage_today(self, _device_id, _usage_day):
        return [("editor.exe", 1)]

    def website_usage_today(self, _device_id, _usage_day):
        return []

    def recent_sessions(self, _device_id):
        return []

    def recent_events(self, _device_id):
        return []

    def list_tasks(self, _device_id):
        return []


class MonitoringWorkerTests(unittest.TestCase):
    def test_tracks_active_app_and_closes_database_on_stop(self):
        connection = FakeConnection()
        database = FakeDatabase(connection)
        received_status = threading.Event()
        sample = {
            "sampled_at": datetime.now(timezone.utc),
            "cpu_percent": 12,
            "memory_percent": 40,
            "memory_used_bytes": 400,
            "memory_total_bytes": 1000,
            "battery_percent": 80,
            "battery_plugged": True,
            "disk_used_bytes": 700,
            "disk_total_bytes": 1500,
            "network_sent_total": 100,
            "network_received_total": 200,
        }

        def on_update(event):
            if event["type"] == "status":
                received_status.set()

        with (
            patch.object(desktop_app, "connect_database", return_value=connection),
            patch.object(desktop_app, "TrackerDatabase", return_value=database),
            patch.object(desktop_app, "device_details", return_value={"device_id": "test-device"}),
            patch.object(desktop_app, "foreground_application", return_value="editor.exe"),
            patch.object(desktop_app, "sample_system_metrics", return_value=sample),
            patch.object(desktop_app, "POLL_SECONDS", 0.01),
            patch.object(desktop_app, "APP_USAGE_FLUSH_SECONDS", 0.02),
            patch.object(desktop_app, "SYSTEM_SAMPLE_SECONDS", 0.02),
            patch.object(desktop_app, "VIEW_REFRESH_SECONDS", 0.02),
        ):
            worker = desktop_app.MonitoringWorker("postgresql://test", on_update)
            worker.start()
            self.assertTrue(received_status.wait(1))
            time.sleep(0.06)
            worker.stop()
            worker.join(1)

        self.assertFalse(worker.is_alive())
        self.assertTrue(connection.closed)
        self.assertTrue(database.app_usage)
        self.assertTrue(database.samples)


if __name__ == "__main__":
    unittest.main()
