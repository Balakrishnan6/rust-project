import os
import threading
import time
import tkinter as tk
from datetime import date
from tkinter import ttk

from database import TrackerDatabase, connect_database, get_database_url
from monitor import device_details, foreground_application, sample_system_metrics


POLL_SECONDS = 2
APP_USAGE_FLUSH_SECONDS = 15
SYSTEM_SAMPLE_SECONDS = 60
SUMMARY_REFRESH_SECONDS = 15


def format_duration(seconds):
    total = max(0, int(seconds or 0))
    hours, remainder = divmod(total, 3600)
    minutes, _ = divmod(remainder, 60)
    if hours:
        return "{}h {:02d}m".format(hours, minutes)
    return "{}m".format(minutes)


def format_bytes(value):
    units = ("B", "KB", "MB", "GB", "TB")
    amount = float(value or 0)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return "{:.1f} {}".format(amount, unit)
        amount /= 1024
    return "0 B"


class MonitoringWorker(threading.Thread):
    def __init__(self, database_url, on_update):
        super().__init__(name="usage-monitor", daemon=True)
        self.database_url = database_url
        self.on_update = on_update
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def _notify(self, event):
        self.on_update(event)

    def run(self):
        try:
            self._run_monitor()
        except Exception as error:
            self._notify({"type": "error", "message": str(error)})

    def _run_monitor(self):
        connection = connect_database(self.database_url)
        try:
            self._monitor_connection(connection)
        finally:
            connection.close()

    def _monitor_connection(self, connection):
        database = TrackerDatabase(connection)
        database.initialize()
        device = device_details()
        database.upsert_device(device)
        connection.commit()
        self._notify({"type": "status", "message": "Connected to PostgreSQL · tracking while app is open"})

        device_id = device["device_id"]
        pending_usage = {}
        previous_app = None
        previous_tick = time.monotonic()
        last_usage_flush = previous_tick
        last_sample_at = 0.0
        last_summary_at = 0.0
        previous_network = None
        sent_since_sample = 0
        received_since_sample = 0
        latest_metrics = None
        latest_summary = None

        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                app_name = foreground_application()
                elapsed = max(0.0, min(now - previous_tick, POLL_SECONDS * 1.5))
                if previous_app and elapsed:
                    pending_usage[previous_app] = pending_usage.get(previous_app, 0.0) + elapsed
                previous_app = app_name
                previous_tick = now

                latest_metrics = sample_system_metrics()
                counters = (
                    latest_metrics["network_sent_total"],
                    latest_metrics["network_received_total"],
                )
                if previous_network is not None:
                    sent_since_sample += max(0, counters[0] - previous_network[0])
                    received_since_sample += max(0, counters[1] - previous_network[1])
                previous_network = counters

                if now - last_usage_flush >= APP_USAGE_FLUSH_SECONDS:
                    for name, duration in pending_usage.items():
                        database.add_app_usage(device_id, date.today(), name, duration)
                    pending_usage.clear()
                    last_usage_flush = now

                if now - last_sample_at >= SYSTEM_SAMPLE_SECONDS:
                    database.add_system_sample(
                        device_id,
                        latest_metrics,
                        sent_since_sample,
                        received_since_sample,
                        date.today(),
                    )
                    sent_since_sample = 0
                    received_since_sample = 0
                    last_sample_at = now

                if now - last_usage_flush < POLL_SECONDS and now - last_summary_at >= SUMMARY_REFRESH_SECONDS:
                    connection.commit()
                    latest_summary = database.daily_summary(device_id, date.today())
                    last_summary_at = now

                self._notify({
                    "type": "update",
                    "active_app": app_name,
                    "metrics": latest_metrics,
                    "summary": latest_summary,
                    "device": device,
                })
                self.stop_event.wait(POLL_SECONDS)
        finally:
            final_elapsed = max(0.0, min(time.monotonic() - previous_tick, POLL_SECONDS * 1.5))
            if previous_app and final_elapsed:
                pending_usage[previous_app] = pending_usage.get(previous_app, 0.0) + final_elapsed
            for name, duration in pending_usage.items():
                database.add_app_usage(device_id, date.today(), name, duration)
            if latest_metrics is not None:
                database.add_system_sample(
                    device_id,
                    latest_metrics,
                    sent_since_sample,
                    received_since_sample,
                    date.today(),
                )
            connection.commit()


class LaptopUsageApp:
    def __init__(self, root):
        self.root = root
        self.worker = None
        self.root.title("Laptop Usage Tracker")
        self.root.geometry("940x690")
        self.root.minsize(760, 580)
        self.root.configure(bg="#f4f6fb")
        self._configure_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.start_monitoring()

    def _configure_styles(self):
        style = ttk.Style()
        style.configure("Treeview", rowheight=29, font=("Segoe UI", 10), borderwidth=0)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TButton", font=("Segoe UI", 9), padding=(12, 7))

    def _build_ui(self):
        shell = tk.Frame(self.root, bg="#f4f6fb", padx=28, pady=22)
        shell.pack(fill="both", expand=True)

        header = tk.Frame(shell, bg="#f4f6fb")
        header.pack(fill="x")
        tk.Label(
            header, text="Laptop Usage", bg="#f4f6fb", fg="#20283a",
            font=("Segoe UI", 23, "bold"),
        ).pack(side="left")
        self.status_label = tk.Label(
            header, text="Connecting…", bg="#f4f6fb", fg="#788196",
            font=("Segoe UI", 9),
        )
        self.status_label.pack(side="right", pady=(8, 0))
        self.device_label = tk.Label(
            shell, text="Tracking starts only while this app is open.",
            bg="#f4f6fb", fg="#788196", font=("Segoe UI", 10),
        )
        self.device_label.pack(anchor="w", pady=(2, 17))

        cards = tk.Frame(shell, bg="#f4f6fb")
        cards.pack(fill="x")
        self.metric_labels = {}
        for key, title in (
            ("cpu", "CPU"),
            ("memory", "MEMORY"),
            ("battery", "BATTERY"),
            ("disk", "DISK"),
            ("network", "NETWORK TODAY"),
        ):
            card = tk.Frame(cards, bg="white", padx=14, pady=12, highlightbackground="#e7eaf1", highlightthickness=1)
            card.pack(side="left", fill="both", expand=True, padx=(0, 8))
            tk.Label(card, text=title, bg="white", fg="#8a93a5", font=("Segoe UI", 8, "bold")).pack(anchor="w")
            value = tk.Label(card, text="—", bg="white", fg="#263149", font=("Segoe UI", 16, "bold"))
            value.pack(anchor="w", pady=(8, 0))
            self.metric_labels[key] = value
        self.metric_labels["network"].master.pack_configure(padx=(0, 0))

        active = tk.Frame(shell, bg="#eaf0ff", padx=16, pady=13)
        active.pack(fill="x", pady=(17, 18))
        tk.Label(active, text="ACTIVE APP", bg="#eaf0ff", fg="#687cae", font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.active_label = tk.Label(active, text="Waiting for activity…", bg="#eaf0ff", fg="#243a70", font=("Segoe UI", 12, "bold"))
        self.active_label.pack(anchor="w", pady=(5, 0))

        table_header = tk.Frame(shell, bg="#f4f6fb")
        table_header.pack(fill="x", pady=(0, 8))
        tk.Label(table_header, text="App usage today", bg="#f4f6fb", fg="#20283a", font=("Segoe UI", 14, "bold")).pack(side="left")
        self.total_usage_label = tk.Label(table_header, text="0m total", bg="#f4f6fb", fg="#788196", font=("Segoe UI", 9))
        self.total_usage_label.pack(side="right", pady=(4, 0))

        table_frame = tk.Frame(shell, bg="white", highlightbackground="#e7eaf1", highlightthickness=1)
        table_frame.pack(fill="both", expand=True)
        self.app_table = ttk.Treeview(table_frame, columns=("application", "duration"), show="headings")
        self.app_table.heading("application", text="APPLICATION")
        self.app_table.heading("duration", text="TIME USED")
        self.app_table.column("application", anchor="w", width=580)
        self.app_table.column("duration", anchor="e", width=160)
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.app_table.yview)
        self.app_table.configure(yscrollcommand=scrollbar.set)
        self.app_table.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        scrollbar.pack(side="right", fill="y", padx=(0, 8), pady=8)

        self.message_label = tk.Label(shell, text="", bg="#f4f6fb", fg="#b24a45", font=("Segoe UI", 9), anchor="w", justify="left")
        self.message_label.pack(fill="x", pady=(9, 0))
        footer = tk.Frame(shell, bg="#f4f6fb")
        footer.pack(fill="x", pady=(8, 0))
        tk.Label(
            footer,
            text="Only executable names and device metrics are stored. No screenshots, keystrokes, or window titles.",
            bg="#f4f6fb", fg="#929aab", font=("Segoe UI", 8),
        ).pack(side="left")
        ttk.Button(footer, text="Retry connection", command=self.start_monitoring).pack(side="right")

    def start_monitoring(self):
        if self.worker and self.worker.is_alive():
            return
        try:
            database_url = get_database_url()
        except RuntimeError as error:
            self.status_label.configure(text="Not connected", fg="#b24a45")
            self.message_label.configure(
                text="{}\nSet it in PowerShell, close this window, then start the app again.".format(error)
            )
            return
        self.message_label.configure(text="")
        self.status_label.configure(text="Connecting to PostgreSQL…", fg="#788196")
        self.worker = MonitoringWorker(database_url, self._queue_event)
        self.worker.start()

    def _queue_event(self, event):
        try:
            self.root.after(0, self._handle_event, event)
        except tk.TclError:
            pass

    def _handle_event(self, event):
        if event["type"] == "error":
            self.status_label.configure(text="Tracking stopped", fg="#b24a45")
            self.message_label.configure(text="Database or monitor error: {}".format(event["message"]))
            return
        if event["type"] == "status":
            self.status_label.configure(text=event["message"], fg="#21845f")
            return

        metrics = event["metrics"]
        summary = event["summary"] or {}
        self.device_label.configure(
            text="{} · {} {}".format(
                event["device"]["hostname"],
                event["device"]["os_name"],
                event["device"]["os_release"],
            )
        )
        app_name = event["active_app"] or "Idle · not counting app usage"
        self.active_label.configure(text=app_name)

        self.metric_labels["cpu"].configure(text="{:.0f}%".format(metrics["cpu_percent"]))
        self.metric_labels["memory"].configure(text="{:.0f}%".format(metrics["memory_percent"]))
        battery = metrics["battery_percent"]
        plugged = metrics["battery_plugged"]
        if battery is None:
            battery_text = "N/A"
        else:
            battery_text = "{:.0f}% {}".format(battery, "· charging" if plugged else "")
        self.metric_labels["battery"].configure(text=battery_text)
        self.metric_labels["disk"].configure(
            text="{} / {}".format(
                format_bytes(metrics["disk_used_bytes"]),
                format_bytes(metrics["disk_total_bytes"]),
            )
        )
        sent = summary.get("network_sent_bytes", 0)
        received = summary.get("network_received_bytes", 0)
        self.metric_labels["network"].configure(text="↑ {}  ↓ {}".format(format_bytes(sent), format_bytes(received)))

        total_seconds = summary.get("total_app_seconds", 0)
        self.total_usage_label.configure(text="{} total · RAM {} / {}".format(
            format_duration(total_seconds),
            format_bytes(metrics["memory_used_bytes"]),
            format_bytes(metrics["memory_total_bytes"]),
        ))
        for row in self.app_table.get_children():
            self.app_table.delete(row)
        for app, seconds in summary.get("apps", []):
            self.app_table.insert("", "end", values=(app, format_duration(seconds)))

    def close(self):
        if self.worker and self.worker.is_alive():
            self.worker.stop()
            self.worker.join(timeout=5)
        self.root.destroy()


def main():
    if os.name != "nt":
        raise SystemExit("Laptop Usage Tracker currently supports Windows only.")
    root = tk.Tk()
    LaptopUsageApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
