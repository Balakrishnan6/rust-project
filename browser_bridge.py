import ipaddress
import json
import re
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


HOST = "127.0.0.1"
PORT = 8765
MAX_REQUEST_SIZE = 2048
DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def validate_domain(value):
    if not isinstance(value, str) or not value or len(value) > 253:
        raise ValueError("A valid website domain is required")
    if any(character in value for character in "/\\?#@:"):
        raise ValueError("Only a website domain may be recorded")
    try:
        domain = value.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise ValueError("Website domain is invalid") from error
    try:
        ipaddress.ip_address(domain)
        return domain
    except ValueError:
        pass
    labels = domain.split(".")
    if len(labels) < 2 or any(not DOMAIN_LABEL.fullmatch(label) for label in labels):
        raise ValueError("Website domain is invalid")
    return domain


class _BrowserEventHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, on_domain_event, **kwargs):
        self.on_domain_event = on_domain_event
        super().__init__(*args, **kwargs)

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        if not self._trusted_origin(origin):
            self._send_json(403, {"error": "Browser extension origin is required"})
            return
        self.send_response(204)
        self._send_cors_headers(origin)
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        if not self._trusted_origin(origin):
            self._send_json(403, {"error": "Browser extension origin is required"})
            return
        if self.path != "/events/domain":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_SIZE:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or set(payload) != {"domain"}:
                raise ValueError
            domain = validate_domain(payload["domain"])
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "Send a JSON object containing only a valid domain"})
            return

        if not self.on_domain_event(domain):
            self._send_json(409, {"error": "No active tracking session"})
            return
        self._send_json(202, {"accepted": True})

    @staticmethod
    def _trusted_origin(origin):
        return origin.startswith("chrome-extension://") or origin.startswith("moz-extension://")

    def _send_cors_headers(self, origin):
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        origin = self.headers.get("Origin", "")
        if self._trusted_origin(origin):
            self._send_cors_headers(origin)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        pass


class BrowserBridge:
    def __init__(self, on_domain_event, host=HOST, port=PORT):
        handler = partial(_BrowserEventHandler, on_domain_event=on_domain_event)
        self.server = ThreadingHTTPServer((host, port), handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name="browser-event-bridge", daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
