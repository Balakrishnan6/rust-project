import json
import math
import os
import tempfile
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
DATA_FILE = ROOT / "data" / "tasks.json"
STATUSES = {"Todo", "In progress", "Done"}
MAX_BODY_SIZE = 1_000_000


def read_tasks(file_path=None):
    path = Path(file_path) if file_path is not None else DATA_FILE
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as file:
        tasks = json.load(file)
    if not isinstance(tasks, list):
        raise ValueError("Task data must be a JSON array")
    return tasks


def write_tasks(tasks, file_path=None):
    path = Path(file_path) if file_path is not None else DATA_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            json.dump(tasks, file, indent=2)
            file.write("\n")
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def validate_task_fields(payload, creating=False):
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")

    fields = {}
    if creating or "title" in payload:
        title = payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Title is required")
        fields["title"] = title.strip()

    if creating or "description" in payload:
        description = payload.get("description", "")
        if not isinstance(description, str):
            raise ValueError("Description must be text")
        fields["description"] = description.strip()

    if creating or "status" in payload:
        status = payload.get("status", "Todo")
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError("Status must be Todo, In progress, or Done")
        fields["status"] = status

    for field in ("estimated_hours", "completed_hours"):
        if creating or field in payload:
            value = payload.get(field, 0)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("{} must be a number".format(field.replace("_", " ").capitalize()))
            try:
                is_finite = math.isfinite(value)
            except OverflowError:
                is_finite = False
            if not is_finite or value < 0:
                raise ValueError("{} must be a finite non-negative number".format(
                    field.replace("_", " ").capitalize()
                ))
            fields[field] = value
    return fields


class TrackerHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/tasks":
            try:
                self._send_json(200, read_tasks())
            except (OSError, ValueError, json.JSONDecodeError):
                self._send_json(500, {"error": "Could not read task data"})
            return

        files = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
        }
        asset = files.get(path)
        if asset is None:
            self._send_json(404, {"error": "Not found"})
            return
        file_path = WEB_ROOT / asset[0]
        try:
            body = file_path.read_bytes()
        except OSError:
            self._send_json(500, {"error": "Could not read application file"})
            return
        self.send_response(200)
        self.send_header("Content-Type", asset[1])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/api/tasks":
            self._send_json(404, {"error": "Not found"})
            return
        payload = self._read_json_body()
        if payload is None:
            return
        try:
            task = {"id": uuid.uuid4().hex}
            task.update(validate_task_fields(payload, creating=True))
            tasks = read_tasks()
            tasks.insert(0, task)
            write_tasks(tasks)
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        except (OSError, json.JSONDecodeError):
            self._send_json(500, {"error": "Could not save task"})
            return
        self._send_json(201, task)

    def do_PATCH(self):
        task_id = self._task_id_from_path()
        if task_id is None:
            self._send_json(404, {"error": "Not found"})
            return
        payload = self._read_json_body()
        if payload is None:
            return
        try:
            updates = validate_task_fields(payload)
            if not updates:
                raise ValueError("Provide at least one task field to update")
            tasks = read_tasks()
            task = next((item for item in tasks if item.get("id") == task_id), None)
            if task is None:
                self._send_json(404, {"error": "Task not found"})
                return
            task.update(updates)
            write_tasks(tasks)
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        except (OSError, json.JSONDecodeError):
            self._send_json(500, {"error": "Could not update task"})
            return
        self._send_json(200, task)

    def do_DELETE(self):
        task_id = self._task_id_from_path()
        if task_id is None:
            self._send_json(404, {"error": "Not found"})
            return
        try:
            tasks = read_tasks()
            remaining = [task for task in tasks if task.get("id") != task_id]
            if len(remaining) == len(tasks):
                self._send_json(404, {"error": "Task not found"})
                return
            write_tasks(remaining)
        except (OSError, ValueError, json.JSONDecodeError):
            self._send_json(500, {"error": "Could not delete task"})
            return
        self.send_response(204)
        self.end_headers()

    def _task_id_from_path(self):
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) != 3 or parts[:2] != ["api", "tasks"] or not parts[2]:
            return None
        return unquote(parts[2])

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY_SIZE:
                raise ValueError("Request body is missing or too large")
            payload = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Request body must contain valid JSON"})
            return None
        return payload

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string, *args):
        print("{} - {}".format(self.address_string(), format_string % args))


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), TrackerHandler)
    print("Work Tracker running at http://{}:{}".format(host, port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Work Tracker")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
