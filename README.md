# Laptop Usage Tracker

A Windows desktop app for monitoring laptop usage. It creates a session while open, tracks foreground app time and system metrics, optionally records active website domains through a Chrome/Edge extension, and provides a PostgreSQL-backed to-do list.

The interface has Dashboard, Apps, Websites, Sessions, Raw Events, To-do, and Settings pages. Settings let you choose a dark/light theme and accent color.

The tracker records app executable names and website domains only. It does not collect keystrokes, screenshots, window titles, URL paths, search text, page contents, browser history, or network destinations. Idle time is excluded from app usage.

## Requirements

* Windows 10 or later
* Python 3.10+
* A running PostgreSQL server and an existing database

## Install and run

From PowerShell in the project folder:

```powershell
python -m pip install -r requirements.txt
$env:TRACKER_DATABASE_URL = "postgresql://username:password@localhost:5432/laptop_usage"
python desktop_app.py
```

Replace the connection values with your PostgreSQL username, password, host, port, and database name. Keep the connection string in an environment variable; do not commit it. The app creates the required tables and indexes on first connection.

## Track website domains

The browser extension is optional. While the desktop app is open and connected, it receives the active tab's hostname only.

* Chrome: open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select `browser_extension`.
* Edge: open `edge://extensions`, enable **Developer mode**, choose **Load unpacked**, and select `browser_extension`.

The extension sends to the desktop app's loopback-only bridge at `127.0.0.1:8765`. It does not send full URLs or page content. See [browser_extension/README.md](./browser_extension/README.md).

## Features

* Foreground application durations, grouped by device and local day.
* CPU, memory, battery, disk, and network byte totals; system metrics are sampled once per minute.
* Automatic sessions with start/end records and an activity-event timeline.
* Website-domain visit counts when the extension is installed.
* PostgreSQL-backed to-do list with todo, in-progress, and done statuses.
* Locally saved appearance preferences; passwords and database connection strings are not saved by the app.

## Tests

```powershell
python -m unittest discover -s tests -v
```
