import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server


class TrackerApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_file = Path(self.temp_dir.name) / "tasks.json"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), server.TrackerHandler)
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base_url = "http://127.0.0.1:{}".format(self.server.server_address[1])
        self.data_file_patch = patch.object(server, "DATA_FILE", self.data_file)
        self.data_file_patch.start()

    def tearDown(self):
        self.data_file_patch.stop()
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join()
        self.temp_dir.cleanup()

    def send_json(self, method, path, payload=None):
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urlopen(request)
        except HTTPError as error:
            try:
                return error.code, json.loads(error.read().decode("utf-8"))
            finally:
                error.close()
        with response:
            content = response.read()
            return response.status, json.loads(content.decode("utf-8")) if content else None

    def test_create_update_and_delete_task_persisted_as_json(self):
        status, created = self.send_json(
            "POST",
            "/api/tasks",
            {
                "title": "Build dashboard",
                "description": "First iteration",
                "estimated_hours": 4,
                "completed_hours": 1.5,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["title"], "Build dashboard")
        self.assertTrue(self.data_file.exists())
        self.assertEqual(json.loads(self.data_file.read_text(encoding="utf-8"))[0]["id"], created["id"])

        status, updated = self.send_json(
            "PATCH", "/api/tasks/{}".format(created["id"]), {"status": "Done"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "Done")

        status, _ = self.send_json("DELETE", "/api/tasks/{}".format(created["id"]))
        self.assertEqual(status, 204)
        status, tasks = self.send_json("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(tasks, [])

    def test_rejects_invalid_task_fields_and_unknown_task(self):
        status, error = self.send_json("POST", "/api/tasks", {"title": "   "})
        self.assertEqual(status, 400)
        self.assertIn("Title is required", error["error"])

        status, error = self.send_json("POST", "/api/tasks", {"title": "Review", "estimated_hours": -1})
        self.assertEqual(status, 400)
        self.assertIn("non-negative", error["error"])

        status, error = self.send_json("POST", "/api/tasks", {"title": "Review", "status": []})
        self.assertEqual(status, 400)
        self.assertIn("Status must be", error["error"])

        status, error = self.send_json("PATCH", "/api/tasks/missing", {"status": "Done"})
        self.assertEqual(status, 404)
        self.assertIn("Task not found", error["error"])

    def test_serves_frontend(self):
        with urlopen(self.base_url + "/") as response:
            html = response.read().decode("utf-8")
        self.assertEqual(response.status, 200)
        self.assertIn("Make progress visible.", html)


if __name__ == "__main__":
    unittest.main()
