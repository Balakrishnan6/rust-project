"""Legacy Tkinter UI. Use the Angular frontend and FastAPI server for the current app."""

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import colorchooser, ttk

from browser_bridge import BrowserBridge
from database import TrackerDatabase, connect_database, get_database_url
from monitor import device_details, foreground_application, sample_system_metrics
from settings import (
    load_preferences,
    readable_accent_color,
    readable_text_color,
    save_preferences,
)


ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
POLL_SECONDS = 2
APP_USAGE_FLUSH_SECONDS = 15
SYSTEM_SAMPLE_SECONDS = 60
VIEW_REFRESH_SECONDS = 5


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


def format_timestamp(value):
    if value is None:
        return "Active"
    if value.tzinfo is not None:
        value = value.astimezone()
    return value.strftime("%Y-%m-%d %H:%M")


def enable_windows_dpi_awareness():
    if os.name != "nt":
        return
    try:
        setter = ctypes.windll.user32.SetProcessDpiAwarenessContext
        setter.argtypes = [ctypes.c_void_p]
        setter.restype = ctypes.c_bool
        if setter(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        setter = ctypes.windll.shcore.SetProcessDpiAwareness
        setter.argtypes = [ctypes.c_int]
        setter.restype = ctypes.c_long
        setter(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


class MonitoringWorker(threading.Thread):
    def __init__(self, database_url, on_update):
        super().__init__(name="usage-monitor", daemon=True)
        self.database_url = database_url
        self.on_update = on_update
        self.stop_event = threading.Event()
        self.session_ready = threading.Event()
        self.commands = queue.Queue()
        self.session_id = None

    def stop(self):
        self.stop_event.set()

    def submit_command(self, command, *args):
        if not self.session_ready.is_set():
            return False
        self.commands.put((command, args))
        return True

    def record_browser_domain(self, domain):
        return self.submit_command("website_visit", domain)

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
        device_id = device["device_id"]
        database.upsert_device(device)
        database.interrupt_open_sessions(device_id)
        session_id = database.start_session(device_id)
        self.session_id = session_id
        connection.commit()
        self.session_ready.set()
        self._notify({
            "type": "status",
            "message": "Connected · session started · tracking while app is open",
        })

        pending_usage = {}
        previous_app = None
        previous_tick = time.monotonic()
        last_usage_flush = previous_tick
        last_sample_at = 0.0
        last_view_refresh = 0.0
        previous_network = None
        sent_since_sample = 0
        received_since_sample = 0
        latest_metrics = None

        try:
            view_data = self._read_view_data(database, device_id)
            while not self.stop_event.is_set():
                now = time.monotonic()
                app_name = foreground_application()
                elapsed = max(0.0, min(now - previous_tick, POLL_SECONDS * 1.5))
                if previous_app and elapsed:
                    pending_usage[previous_app] = pending_usage.get(previous_app, 0.0) + elapsed
                if app_name != previous_app and app_name:
                    database.add_event(device_id, session_id, "app_changed", app_name=app_name)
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

                changed = self._process_commands(database, device_id, session_id)
                if now - last_usage_flush >= APP_USAGE_FLUSH_SECONDS:
                    for name, duration in pending_usage.items():
                        database.add_app_usage(device_id, date.today(), name, duration)
                    pending_usage.clear()
                    last_usage_flush = now
                    changed = True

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
                    changed = True

                if changed:
                    connection.commit()
                refresh_views = False
                if now - last_view_refresh >= VIEW_REFRESH_SECONDS:
                    connection.commit()
                    view_data = self._read_view_data(database, device_id)
                    last_view_refresh = now
                    refresh_views = True

                self._notify({
                    "type": "snapshot",
                    "active_app": app_name,
                    "metrics": latest_metrics,
                    "view": view_data,
                    "refresh_views": refresh_views,
                    "device": device,
                    "session_id": session_id,
                })
                self.stop_event.wait(POLL_SECONDS)
        finally:
            self.session_ready.clear()
            final_elapsed = max(0.0, min(time.monotonic() - previous_tick, POLL_SECONDS * 1.5))
            if previous_app and final_elapsed:
                pending_usage[previous_app] = pending_usage.get(previous_app, 0.0) + final_elapsed
            self._process_commands(database, device_id, session_id)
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
            database.end_session(device_id, session_id)
            connection.commit()
            self.session_id = None

    def _process_commands(self, database, device_id, session_id):
        changed = False
        while True:
            try:
                command, args = self.commands.get_nowait()
            except queue.Empty:
                return changed

            try:
                if command == "website_visit":
                    database.add_event(
                        device_id, session_id, "website_visit", domain=args[0]
                    )
                elif command == "create_task":
                    database.create_task(device_id, args[0], args[1])
                elif command == "update_task":
                    database.update_task_status(device_id, args[0], args[1])
                elif command == "delete_task":
                    database.delete_task(device_id, args[0])
                else:
                    raise ValueError("Unsupported tracker command")
                changed = True
            except ValueError as error:
                self._notify({"type": "command_error", "message": str(error)})

    @staticmethod
    def _read_view_data(database, device_id):
        today = date.today()
        return {
            "summary": database.daily_summary(device_id, today),
            "apps": database.app_usage_today(device_id, today),
            "websites": database.website_usage_today(device_id, today),
            "sessions": database.recent_sessions(device_id),
            "events": database.recent_events(device_id),
            "tasks": database.list_tasks(device_id),
        }


class LaptopUsageApp:
    def __init__(self, root):
        self.root = root
        self.worker = None
        self.bridge = None
        self.bridge_error = ""
        self.preferences = load_preferences()
        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.root.title("Laptop Usage Tracker")
        width = min(1280, int(self.root.winfo_screenwidth() * 0.94))
        height = min(820, int(self.root.winfo_screenheight() * 0.94))
        self.root.geometry("{}x{}".format(width, height))
        self.root.minsize(min(900, width), min(640, height))
        self._build_ui()
        self._apply_theme()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.bridge = BrowserBridge(self._record_browser_domain)
            self.bridge.start()
        except OSError as error:
            self.bridge_error = "Browser event bridge could not start: {}".format(error)
        self.start_monitoring()
        if self.bridge_error:
            self.message_label.configure(text=self.bridge_error)

    def _build_ui(self):
        self.shell = ttk.Frame(self.root)
        self.shell.pack(fill="both", expand=True)
        self.sidebar = ttk.Frame(self.shell, style="Sidebar.TFrame", width=216, padding=(14, 18))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        ttk.Label(self.sidebar, text="LT", style="BrandMark.TLabel", anchor="center").pack(
            fill="x", pady=(0, 8)
        )
        ttk.Label(self.sidebar, text="Laptop Tracker", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(
            self.sidebar, text="PERSONAL ANALYTICS", style="SidebarMuted.TLabel"
        ).pack(anchor="w", pady=(4, 24))

        ttk.Label(self.sidebar, text="WORKSPACE", style="SidebarHeading.TLabel").pack(
            anchor="w", pady=(0, 8)
        )
        self.page_descriptions = {
            "Dashboard": "A clear overview of today's activity",
            "Apps": "Foreground app time, grouped by application",
            "Websites": "Active website domains from your browser",
            "Sessions": "When tracking started and stopped",
            "Raw Events": "A timeline of app and website events",
            "To-do": "Keep personal tasks alongside your activity",
            "Settings": "Personalize appearance and integrations",
        }
        self.nav_buttons = {}
        self.current_page = None
        for name in self.page_descriptions:
            button = ttk.Button(
                self.sidebar,
                text=name,
                style="Nav.TButton",
                command=lambda page_name=name: self._show_page(page_name),
            )
            button.pack(fill="x", pady=2)
            self.nav_buttons[name] = button
        ttk.Frame(self.sidebar, style="Sidebar.TFrame").pack(fill="both", expand=True)
        self.sidebar_status = ttk.Label(
            self.sidebar,
            text="DATABASE\nWAITING TO CONNECT",
            style="SidebarMuted.TLabel",
            justify="left",
        )
        self.sidebar_status.pack(anchor="w", pady=(10, 4))

        self.content = ttk.Frame(self.shell)
        self.content.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(self.content, padding=(28, 21, 28, 16))
        header.pack(fill="x")
        title_block = ttk.Frame(header)
        title_block.pack(side="left")
        self.page_title = ttk.Label(title_block, text="Dashboard", style="Title.TLabel")
        self.page_title.pack(anchor="w")
        self.subtitle_label = ttk.Label(title_block, text="", style="Muted.TLabel")
        self.subtitle_label.pack(anchor="w", pady=(4, 0))
        self.status_label = ttk.Label(header, text="Starting…", style="Status.TLabel")
        self.status_label.pack(side="right", pady=(6, 0))

        self.pages = {}
        for name in self.page_descriptions:
            self.pages[name] = ttk.Frame(self.content, padding=(28, 22))

        self._build_dashboard()
        self._build_apps_page()
        self._build_websites_page()
        self._build_sessions_page()
        self._build_events_page()
        self._build_tasks_page()
        self._build_settings_page()
        for page in self.pages.values():
            page.pack_forget()
        self.message_label = ttk.Label(self.content, text="", style="Error.TLabel", padding=(28, 6))
        self.message_label.pack(fill="x", side="bottom")
        self._show_page("Dashboard")

    def _show_page(self, name):
        if self.current_page is not None:
            self.pages[self.current_page].pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        self.current_page = name
        self.page_title.configure(text=name)
        self.subtitle_label.configure(text=self.page_descriptions[name])
        for page_name, button in self.nav_buttons.items():
            style = "SelectedNav.TButton" if page_name == name else "Nav.TButton"
            button.configure(style=style)

    def _build_dashboard(self):
        page = self.pages["Dashboard"]
        self.session_label = ttk.Label(page, text="Session: waiting for database", style="Accent.TLabel")
        self.session_label.pack(anchor="w", pady=(0, 12))
        self.device_label = ttk.Label(page, text="Device details appear after connecting.", style="Muted.TLabel")
        self.device_label.pack(anchor="w", pady=(0, 14))

        self.summary_labels = {}
        summary_row = ttk.Frame(page)
        summary_row.pack(fill="x", pady=(0, 12))
        for index, (key, title) in enumerate((
            ("app_time", "APP TIME TODAY"),
            ("web_visits", "WEBSITE VISITS"),
            ("open_tasks", "OPEN TO-DOS"),
        )):
            card = self._metric_card(summary_row, title, "—")
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 8, 0))
            summary_row.columnconfigure(index, weight=1)
            self.summary_labels[key] = card.value_label

        metrics_grid = ttk.Frame(page)
        metrics_grid.pack(fill="x", pady=(0, 16))
        self.metric_labels = {}
        for index, (key, title) in enumerate((
            ("cpu", "CPU"),
            ("memory", "MEMORY"),
            ("battery", "BATTERY"),
            ("disk", "DISK"),
            ("network", "NETWORK TODAY"),
        )):
            row, column = divmod(index, 3)
            card = self._metric_card(metrics_grid, title, "—")
            card.grid(
                row=row, column=column, sticky="nsew",
                padx=(0 if column == 0 else 10, 0),
                pady=(0 if row == 0 else 10, 0),
            )
            metrics_grid.columnconfigure(column, weight=1)
            self.metric_labels[key] = card.value_label

        ttk.Label(page, text="Latest activity", style="Section.TLabel").pack(anchor="w", pady=(4, 8))
        self.dashboard_events = self._make_tree(
            page,
            (("time", "TIME", 170), ("event", "EVENT", 180), ("subject", "APP / DOMAIN", 430)),
            height=6,
        )

    def _build_apps_page(self):
        page = self.pages["Apps"]
        ttk.Label(page, text="Application usage", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            page, text="Foreground application time for today. Idle periods are excluded.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 12))
        self.apps_tree = self._make_tree(
            page,
            (("app", "APPLICATION", 560), ("time", "TIME USED TODAY", 220)),
        )

    def _build_websites_page(self):
        page = self.pages["Websites"]
        ttk.Label(page, text="Website domains", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            page,
            text="Install the Chrome/Edge extension in Settings. It records active tab domains only — never paths, searches, or page contents.",
            style="Muted.TLabel",
            wraplength=900,
        ).pack(anchor="w", pady=(4, 12))
        self.websites_tree = self._make_tree(
            page,
            (("domain", "DOMAIN", 480), ("visits", "VISITS TODAY", 140), ("last_seen", "LAST SEEN", 230)),
        )

    def _build_sessions_page(self):
        page = self.pages["Sessions"]
        ttk.Label(page, text="Tracking sessions", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            page, text="A session starts when the desktop app opens and ends when you close it.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 12))
        self.sessions_tree = self._make_tree(
            page,
            (
                ("id", "SESSION", 150),
                ("started", "STARTED", 180),
                ("ended", "ENDED", 180),
                ("status", "STATUS", 120),
                ("duration", "DURATION", 130),
            ),
        )

    def _build_events_page(self):
        page = self.pages["Raw Events"]
        ttk.Label(page, text="Raw activity events", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            page, text="Recent session, app-switch, and domain-visit events. No window titles or page text are collected.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 12))
        self.events_tree = self._make_tree(
            page,
            (("time", "TIME", 190), ("event", "EVENT TYPE", 190), ("subject", "APP / DOMAIN", 480)),
        )

    def _build_tasks_page(self):
        page = self.pages["To-do"]
        ttk.Label(page, text="Personal to-do list", style="Section.TLabel").pack(anchor="w")
        ttk.Label(page, text="Tasks are stored in the connected PostgreSQL database.", style="Muted.TLabel").pack(
            anchor="w", pady=(4, 12)
        )

        form = ttk.Frame(page, style="Card.TFrame", padding=12)
        form.pack(fill="x", pady=(0, 12))
        ttk.Label(form, text="Task title").grid(row=0, column=0, sticky="w")
        ttk.Label(form, text="Details (optional)").grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.task_title = tk.StringVar()
        self.task_description = tk.StringVar()
        ttk.Entry(form, textvariable=self.task_title, width=34).grid(row=1, column=0, sticky="ew", pady=(5, 0))
        ttk.Entry(form, textvariable=self.task_description, width=54).grid(
            row=1, column=1, sticky="ew", padx=(12, 0), pady=(5, 0)
        )
        ttk.Button(form, text="Add task", style="Accent.TButton", command=self._create_task).grid(
            row=1, column=2, padx=(12, 0), pady=(5, 0)
        )
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=2)

        self.tasks_tree = self._make_tree(
            page,
            (
                ("id", "ID", 70),
                ("title", "TASK", 260),
                ("description", "DETAILS", 320),
                ("status", "STATUS", 110),
                ("created", "CREATED", 160),
            ),
        )
        self.tasks_tree.bind("<<TreeviewSelect>>", self._select_task)
        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(10, 0))
        ttk.Label(controls, text="Selected task status:").pack(side="left")
        self.task_status = tk.StringVar(value="todo")
        ttk.Combobox(
            controls,
            textvariable=self.task_status,
            values=("todo", "in_progress", "done"),
            state="readonly",
            width=16,
        ).pack(side="left", padx=(8, 10))
        ttk.Button(controls, text="Update status", command=self._update_task).pack(side="left")
        ttk.Button(controls, text="Delete task", command=self._delete_task).pack(side="left", padx=(8, 0))

    def _build_settings_page(self):
        page = self.pages["Settings"]
        ttk.Label(page, text="Appearance & integrations", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            page,
            text="Choose a dark or light surface, then set the accent color used across the app.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 16))

        appearance = ttk.Frame(page, style="Card.TFrame", padding=16)
        appearance.pack(fill="x", pady=(0, 14))
        ttk.Label(appearance, text="Theme").grid(row=0, column=0, sticky="w")
        self.theme_value = tk.StringVar(value=self.preferences["theme"])
        theme_picker = ttk.Combobox(
            appearance,
            textvariable=self.theme_value,
            values=("dark", "light"),
            state="readonly",
            width=14,
        )
        theme_picker.grid(row=1, column=0, sticky="w", pady=(6, 0))
        theme_picker.bind("<<ComboboxSelected>>", self._change_theme)
        ttk.Label(appearance, text="Accent color").grid(row=0, column=1, sticky="w", padx=(28, 0))
        self.accent_label = ttk.Label(
            appearance, text=self.preferences["accent"], style="Accent.TLabel"
        )
        self.accent_label.grid(row=1, column=1, sticky="w", padx=(28, 0), pady=(6, 0))
        ttk.Button(appearance, text="Choose color…", command=self._choose_accent).grid(
            row=1, column=2, padx=(12, 0), pady=(6, 0)
        )

        integration = ttk.Frame(page, style="Card.TFrame", padding=16)
        integration.pack(fill="x")
        ttk.Label(integration, text="Chrome / Edge website-domain extension", style="Section.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            integration,
            text="1. Start the desktop app.  2. Open chrome://extensions or edge://extensions.  "
                 "3. Enable Developer mode → Load unpacked → select the browser_extension folder.",
            style="Muted.TLabel",
            wraplength=850,
        ).pack(anchor="w", pady=(8, 10))
        ttk.Label(
            integration,
            text="Local bridge: 127.0.0.1:8765 · domain names only · events are accepted only during a session.",
            style="Accent.TLabel",
        ).pack(anchor="w")
        ttk.Button(
            integration,
            text="Open extension folder",
            command=self._open_extension_folder,
        ).pack(anchor="w", pady=(12, 0))

    def _metric_card(self, parent, title, initial):
        card = ttk.Frame(parent, style="Card.TFrame", padding=(12, 11))
        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
        card.value_label = ttk.Label(card, text=initial, style="CardValue.TLabel")
        card.value_label.pack(anchor="w", pady=(7, 0))
        return card

    def _make_tree(self, parent, columns, height=16):
        tree = ttk.Treeview(
            parent,
            columns=tuple(column[0] for column in columns),
            show="headings",
            height=height,
        )
        for key, title, width in columns:
            tree.heading(key, text=title)
            tree.column(key, width=width, minwidth=60, anchor="w", stretch=True)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        return tree

    def _apply_theme(self):
        if self.preferences["theme"] == "dark":
            colors = {
                "background": "#0b1220",
                "sidebar": "#080d16",
                "panel": "#121d2e",
                "input": "#0e1726",
                "text": "#f0f5ff",
                "muted": "#c0cbdd",
                "border": "#2b3a51",
            }
        else:
            colors = {
                "background": "#f4f7fc",
                "sidebar": "#e9eff7",
                "panel": "#ffffff",
                "input": "#ffffff",
                "text": "#17243a",
                "muted": "#53647d",
                "border": "#d4deeb",
            }
        accent = self.preferences["accent"]
        accent_text = readable_text_color(accent)
        accent_label = readable_accent_color(accent, colors["background"], colors["text"])
        self.root.configure(bg=colors["background"])
        self.style.configure("TFrame", background=colors["background"])
        self.style.configure("Sidebar.TFrame", background=colors["sidebar"])
        self.style.configure("Card.TFrame", background=colors["panel"])
        self.style.configure(
            "TLabel",
            background=colors["background"],
            foreground=colors["text"],
            font=("Segoe UI", 11),
        )
        self.style.configure("Title.TLabel", font=("Segoe UI", 27, "bold"))
        self.style.configure("Section.TLabel", font=("Segoe UI", 18, "bold"))
        self.style.configure("Muted.TLabel", foreground=colors["muted"], font=("Segoe UI", 12))
        self.style.configure("Status.TLabel", foreground=accent_label, font=("Segoe UI", 11, "bold"))
        self.style.configure("Accent.TLabel", foreground=accent_label, font=("Segoe UI", 12, "bold"))
        self.style.configure("Error.TLabel", foreground="#ff7b83", font=("Segoe UI", 11))
        self.style.configure("Brand.TLabel", background=colors["sidebar"], foreground=colors["text"], font=("Segoe UI", 15, "bold"))
        self.style.configure("BrandMark.TLabel", background=accent, foreground=accent_text, font=("Segoe UI", 18, "bold"))
        self.style.configure("SidebarMuted.TLabel", background=colors["sidebar"], foreground=colors["muted"], font=("Segoe UI", 10))
        self.style.configure("SidebarHeading.TLabel", background=colors["sidebar"], foreground=colors["muted"], font=("Segoe UI", 10, "bold"))
        self.style.configure(
            "CardTitle.TLabel",
            background=colors["panel"],
            foreground=colors["muted"],
            font=("Segoe UI", 11, "bold"),
        )
        self.style.configure(
            "CardValue.TLabel",
            background=colors["panel"],
            foreground=colors["text"],
            font=("Segoe UI", 22, "bold"),
        )
        self.style.configure(
            "TButton",
            background=colors["panel"],
            foreground=colors["text"],
            padding=(12, 9),
            font=("Segoe UI", 11),
        )
        self.style.map("TButton", background=[("active", colors["border"])])
        self.style.configure("Accent.TButton", background=accent, foreground=accent_text, padding=(12, 10))
        self.style.map("Accent.TButton", background=[("active", accent)])
        self.style.configure(
            "Nav.TButton",
            background=colors["sidebar"],
            foreground=colors["muted"],
            padding=(13, 11),
            anchor="w",
            font=("Segoe UI", 12),
            borderwidth=0,
        )
        self.style.map(
            "Nav.TButton",
            background=[("active", colors["border"])],
            foreground=[("active", colors["text"])],
        )
        self.style.configure(
            "SelectedNav.TButton",
            background=accent,
            foreground="#ffffff",
            padding=(13, 11),
            anchor="w",
            font=("Segoe UI", 12, "bold"),
            borderwidth=0,
        )
        self.style.map("SelectedNav.TButton", background=[("active", accent)])
        self.style.configure(
            "Treeview",
            background=colors["panel"],
            fieldbackground=colors["panel"],
            foreground=colors["text"],
            rowheight=40,
            borderwidth=0,
            font=("Segoe UI", 12),
        )
        self.style.configure(
            "Treeview.Heading",
            background=colors["input"],
            foreground=colors["text"],
            font=("Segoe UI", 11, "bold"),
            padding=(10, 10),
        )
        self.style.map(
            "Treeview",
            background=[("selected", accent)],
            foreground=[("selected", accent_text)],
        )
        self.style.configure(
            "TEntry",
            fieldbackground=colors["input"],
            foreground=colors["text"],
            padding=10,
            font=("Segoe UI", 12),
        )
        self.style.configure(
            "TCombobox",
            fieldbackground=colors["input"],
            background=colors["input"],
            foreground=colors["text"],
            arrowcolor=colors["text"],
            padding=9,
            font=("Segoe UI", 12),
        )

    def _change_theme(self, _event=None):
        self.preferences["theme"] = self.theme_value.get()
        self._save_and_apply_preferences()

    def _choose_accent(self):
        _rgb, color = colorchooser.askcolor(
            color=self.preferences["accent"], parent=self.root, title="Choose accent color"
        )
        if color:
            self.preferences["accent"] = color
            self.accent_label.configure(text=color)
            self._save_and_apply_preferences()

    def _save_and_apply_preferences(self):
        try:
            save_preferences(self.preferences)
        except (OSError, ValueError, RuntimeError) as error:
            self.message_label.configure(text="Could not save appearance settings: {}".format(error))
            return
        self._apply_theme()
        self.accent_label.configure(text=self.preferences["accent"])
        self.message_label.configure(text="Appearance saved.")

    def _open_extension_folder(self):
        try:
            os.startfile(str(ROOT / "browser_extension"))
        except OSError as error:
            self.message_label.configure(text="Could not open extension folder: {}".format(error))

    def _record_browser_domain(self, domain):
        return bool(self.worker and self.worker.record_browser_domain(domain))

    def start_monitoring(self):
        if self.worker and self.worker.is_alive():
            return
        try:
            database_url = get_database_url()
        except RuntimeError as error:
            self.status_label.configure(text="Database not connected", style="Error.TLabel")
            self.sidebar_status.configure(text="DATABASE\nNOT CONNECTED")
            self.message_label.configure(
                text="{}\nSet it in PowerShell, close this window, then start the app again.".format(error)
            )
            return
        self.message_label.configure(text=self.bridge_error)
        self.status_label.configure(text="Connecting to PostgreSQL…", style="Status.TLabel")
        self.worker = MonitoringWorker(database_url, self._queue_event)
        self.worker.start()

    def _queue_event(self, event):
        try:
            self.root.after(0, self._handle_event, event)
        except tk.TclError:
            pass

    def _handle_event(self, event):
        if event["type"] == "error":
            self.status_label.configure(text="Tracking stopped", style="Error.TLabel")
            self.sidebar_status.configure(text="DATABASE\nTRACKING STOPPED")
            self.message_label.configure(text="Database or monitor error: {}".format(event["message"]))
            return
        if event["type"] == "command_error":
            self.message_label.configure(text=event["message"])
            return
        if event["type"] == "status":
            self.status_label.configure(text="SESSION ACTIVE", style="Status.TLabel")
            self.sidebar_status.configure(text="DATABASE\nCONNECTED")
            self.message_label.configure(text=self.bridge_error)
            return
        self._update_snapshot(event)

    def _update_snapshot(self, snapshot):
        metrics = snapshot["metrics"]
        view = snapshot["view"]
        summary = view["summary"]
        self.session_label.configure(
            text="Session {} · tracking automatically while the app is open".format(
                snapshot["session_id"][:10]
            )
        )
        self.device_label.configure(
            text="{} · {} {} · {}".format(
                snapshot["device"]["hostname"],
                snapshot["device"]["os_name"],
                snapshot["device"]["os_release"],
                snapshot["device"]["processor"],
            )
        )
        self.summary_labels["app_time"].configure(
            text=format_duration(summary["total_app_seconds"])
        )
        self.summary_labels["web_visits"].configure(text=str(summary["website_visits"]))
        self.summary_labels["open_tasks"].configure(text=str(summary["open_tasks"]))
        self.metric_labels["cpu"].configure(text="{:.0f}%".format(metrics["cpu_percent"]))
        self.metric_labels["memory"].configure(
            text="{} · {:.0f}%".format(
                format_bytes(metrics["memory_used_bytes"]), metrics["memory_percent"]
            )
        )
        battery = metrics["battery_percent"]
        if battery is None:
            battery_text = "N/A"
        else:
            battery_text = "{:.0f}%{}".format(
                battery, " · charging" if metrics["battery_plugged"] else ""
            )
        self.metric_labels["battery"].configure(text=battery_text)
        self.metric_labels["disk"].configure(
            text="{} / {}".format(
                format_bytes(metrics["disk_used_bytes"]),
                format_bytes(metrics["disk_total_bytes"]),
            )
        )
        self.metric_labels["network"].configure(
            text="↑ {}  ↓ {}".format(
                format_bytes(summary["network_sent_bytes"]),
                format_bytes(summary["network_received_bytes"]),
            )
        )

        if snapshot["refresh_views"]:
            self._replace_rows(self.apps_tree, [
                (app, format_duration(seconds)) for app, seconds in view["apps"]
            ])
            self._replace_rows(self.websites_tree, [
                (domain, visits, format_timestamp(last_seen))
                for domain, visits, last_seen in view["websites"]
            ])
            self._replace_rows(self.sessions_tree, [
                (session_id[:10], format_timestamp(started), format_timestamp(ended), status, format_duration(seconds))
                for session_id, started, ended, status, seconds in view["sessions"]
            ])
            event_rows = [
                (format_timestamp(occurred), event_type.replace("_", " "), subject)
                for occurred, event_type, subject in view["events"]
            ]
            self._replace_rows(self.events_tree, event_rows)
            self._replace_rows(self.dashboard_events, event_rows[:10])
            self._replace_rows(self.tasks_tree, [
                (
                    str(task_id), title, description, status.replace("_", " "),
                    format_timestamp(created),
                )
                for task_id, title, description, status, created in view["tasks"]
            ], item_ids=[str(row[0]) for row in view["tasks"]])

    @staticmethod
    def _replace_rows(tree, rows, item_ids=None):
        selected = tree.selection()
        for item in tree.get_children():
            tree.delete(item)
        for index, values in enumerate(rows):
            item_id = item_ids[index] if item_ids is not None else None
            item = tree.insert("", "end", iid=item_id, values=values)
            if item in selected:
                tree.selection_set(item)

    def _create_task(self):
        title = self.task_title.get().strip()
        if not title:
            self.message_label.configure(text="Enter a task title first.")
            return
        if not self._submit("create_task", title, self.task_description.get().strip()):
            return
        self.task_title.set("")
        self.task_description.set("")
        self.message_label.configure(text="Task added.")

    def _select_task(self, _event=None):
        selected = self.tasks_tree.selection()
        if selected:
            values = self.tasks_tree.item(selected[0], "values")
            if values:
                status = str(values[3]).replace(" ", "_")
                if status in {"todo", "in_progress", "done"}:
                    self.task_status.set(status)

    def _update_task(self):
        selected = self.tasks_tree.selection()
        if not selected:
            self.message_label.configure(text="Select a task first.")
            return
        if self._submit("update_task", int(selected[0]), self.task_status.get()):
            self.message_label.configure(text="Task status updated.")

    def _delete_task(self):
        selected = self.tasks_tree.selection()
        if not selected:
            self.message_label.configure(text="Select a task first.")
            return
        if self._submit("delete_task", int(selected[0])):
            self.message_label.configure(text="Task deleted.")

    def _submit(self, command, *args):
        if not self.worker or not self.worker.submit_command(command, *args):
            self.message_label.configure(text="Connect to PostgreSQL before changing tasks.")
            return False
        return True

    def close(self):
        if self.bridge:
            self.bridge.close()
            self.bridge = None
        if self.worker and self.worker.is_alive():
            self.worker.stop()
            self.worker.join(timeout=8)
        self.root.destroy()


def main():
    if os.name != "nt":
        raise SystemExit("Laptop Usage Tracker currently supports Windows only.")
    enable_windows_dpi_awareness()
    root = tk.Tk()
    root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    LaptopUsageApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
