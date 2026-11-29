import queue
import threading
import time
from datetime import date

from api_database import TrackerStore, connect_database
from monitor import device_details, foreground_application, sample_system_metrics


POLL_SECONDS = 2
APP_USAGE_FLUSH_SECONDS = 15
SYSTEM_SAMPLE_SECONDS = 60
HEARTBEAT_TIMEOUT_SECONDS = 120


class _MonitorWorker(threading.Thread):
    def __init__(self, user_id, database_url):
        super().__init__(name="usage-monitor-{}".format(user_id), daemon=True)
        self.user_id = user_id
        self.database_url = database_url
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.commands = queue.Queue()
        self.session_id = None
        self.device_id = None
        self.active_app = None
        self.metrics = None
        self.error = None
        self.last_heartbeat = time.monotonic()
        self.heartbeat_lock = threading.Lock()

    def stop(self):
        self.stop_event.set()

    def add_domain(self, domain):
        if not self.ready.is_set() or self.stop_event.is_set():
            return False
        self.commands.put(domain)
        return True

    def heartbeat(self):
        with self.heartbeat_lock:
            self.last_heartbeat = time.monotonic()

    def heartbeat_expired(self):
        with self.heartbeat_lock:
            return time.monotonic() - self.last_heartbeat >= HEARTBEAT_TIMEOUT_SECONDS

    def run(self):
        try:
            self._run_monitor()
        except Exception as error:
            self.error = error
            self.ready.set()

    def _run_monitor(self):
        connection = connect_database(self.database_url)
        try:
            store = TrackerStore(connection)
            device = device_details()
            self.device_id = device["device_id"]
            store.upsert_device(self.user_id, device)
            self.session_id = store.start_session(self.user_id, self.device_id)
            connection.commit()
            self.heartbeat()
            self.ready.set()

            pending_usage = {}
            previous_app = None
            previous_tick = time.monotonic()
            last_flush = previous_tick
            last_sample = 0.0
            previous_network = None
            sent_since_sample = 0
            received_since_sample = 0
            end_status = "completed"

            try:
                while not self.stop_event.is_set():
                    if self.heartbeat_expired():
                        self.stop_event.set()
                        break
                    now = time.monotonic()
                    app_name = foreground_application()
                    elapsed = max(0.0, min(now - previous_tick, POLL_SECONDS * 1.5))
                    if previous_app and elapsed:
                        pending_usage[previous_app] = pending_usage.get(previous_app, 0.0) + elapsed
                    if app_name and app_name != previous_app:
                        store.add_event(
                            self.user_id, self.device_id, self.session_id,
                            "app_changed", app_name=app_name,
                        )
                    self.active_app = app_name
                    previous_app = app_name
                    previous_tick = now

                    self.metrics = sample_system_metrics()
                    counters = (
                        self.metrics["network_sent_total"],
                        self.metrics["network_received_total"],
                    )
                    if previous_network is not None:
                        sent_since_sample += max(0, counters[0] - previous_network[0])
                        received_since_sample += max(0, counters[1] - previous_network[1])
                    previous_network = counters

                    while True:
                        try:
                            domain = self.commands.get_nowait()
                        except queue.Empty:
                            break
                        store.add_event(
                            self.user_id, self.device_id, self.session_id,
                            "website_visit", domain=domain,
                        )

                    if now - last_flush >= APP_USAGE_FLUSH_SECONDS:
                        for name, duration in pending_usage.items():
                            store.add_app_usage(
                                self.user_id, self.device_id, date.today(), name, duration
                            )
                        pending_usage.clear()
                        last_flush = now
                        connection.commit()

                    if now - last_sample >= SYSTEM_SAMPLE_SECONDS:
                        store.add_system_sample(
                            self.user_id,
                            self.device_id,
                            self.metrics,
                            sent_since_sample,
                            received_since_sample,
                            date.today(),
                        )
                        sent_since_sample = 0
                        received_since_sample = 0
                        last_sample = now
                        connection.commit()
                    self.stop_event.wait(POLL_SECONDS)
            except Exception:
                end_status = "interrupted"
                connection.rollback()
                raise
            finally:
                if end_status == "completed":
                    final_elapsed = max(
                        0.0, min(time.monotonic() - previous_tick, POLL_SECONDS * 1.5)
                    )
                    if previous_app and final_elapsed:
                        pending_usage[previous_app] = (
                            pending_usage.get(previous_app, 0.0) + final_elapsed
                        )
                    for name, duration in pending_usage.items():
                        store.add_app_usage(
                            self.user_id, self.device_id, date.today(), name, duration
                        )
                store.end_session(
                    self.user_id, self.device_id, self.session_id, end_status
                )
                connection.commit()
        finally:
            connection.close()


class MonitorManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._worker = None

    def start(self, user_id, database_url):
        existing_worker = None
        with self._lock:
            if self._worker and self._worker.is_alive():
                if self._worker.user_id != user_id:
                    raise RuntimeError("Another account is already tracking on this device")
                existing_worker = self._worker
            else:
                worker = _MonitorWorker(user_id, database_url)
                self._worker = worker
                worker.start()
        if existing_worker:
            return self.status(user_id)
        if not worker.ready.wait(8):
            worker.stop()
            raise RuntimeError("Windows monitoring did not start in time")
        if worker.error:
            raise RuntimeError("Windows monitoring could not start") from worker.error
        return self.status(user_id)

    def stop(self, user_id):
        with self._lock:
            worker = self._worker
            if worker is None or worker.user_id != user_id:
                return False
            worker.stop()
        worker.join(timeout=8)
        if worker.is_alive():
            raise RuntimeError("Windows monitoring did not stop in time")
        with self._lock:
            if self._worker is worker:
                self._worker = None
        return True

    def add_domain(self, domain):
        with self._lock:
            worker = self._worker
            return bool(worker and worker.add_domain(domain))

    def heartbeat(self, user_id):
        with self._lock:
            worker = self._worker
            if not worker or worker.user_id != user_id or not worker.is_alive():
                return {"active": False, "session_id": None, "active_app": None, "metrics": None}
            worker.heartbeat()
        return self.status(user_id)

    def status(self, user_id):
        with self._lock:
            worker = self._worker
            if not worker or worker.user_id != user_id:
                return {"active": False, "session_id": None, "active_app": None, "metrics": None}
            if not worker.is_alive():
                return {
                    "active": False,
                    "session_id": worker.session_id,
                    "active_app": None,
                    "metrics": worker.metrics,
                    "error": "Monitoring stopped unexpectedly" if worker.error else None,
                }
            return {
                "active": worker.ready.is_set() and worker.error is None,
                "session_id": worker.session_id,
                "active_app": worker.active_app,
                "metrics": worker.metrics,
                "error": None,
            }

    def close(self):
        with self._lock:
            worker = self._worker
            if worker is None:
                return
            worker.stop()
        worker.join(timeout=8)
