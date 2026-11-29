# Laptop Usage Tracker

A Windows desktop app that tracks which foreground applications are in use, how long they are used, and periodic CPU, memory, battery, disk, and network statistics. It also records basic device and Windows details. Data is saved to PostgreSQL. Tracking runs only while the app is open.

The tracker stores executable names and durations, not window titles or app contents. It does not record keystrokes, screenshots, browser history, or network destinations.

## Requirements

* Windows 10 or later
* Python 3.10+
* A PostgreSQL server and an existing database

## Install and run

From PowerShell in the project folder:

```powershell
python -m pip install -r requirements.txt
$env:TRACKER_DATABASE_URL = "postgresql://username:password@localhost:5432/laptop_usage"
python desktop_app.py
```

Replace the connection values with your PostgreSQL username, password, host, port, and database name. The app creates its tables on first connection. Keep the connection string in an environment variable; do not add it to source files.

To keep the setting for future PowerShell sessions, use Windows **Environment Variables** to add `TRACKER_DATABASE_URL` as a user variable, then reopen PowerShell.

## Collected data

* Foreground process executable name and accumulated seconds, grouped by device and local calendar day. Idle time is excluded.
* CPU and memory utilization and memory totals.
* Battery percentage and charging state, when the device reports them.
* System-drive used and total space.
* Network bytes sent and received between samples. No addresses, hosts, or packet contents are stored.
* Hostname and basic OS / processor information.

System metrics are sampled once per minute. App usage is polled while the desktop app is running and periodically written to PostgreSQL.

## Tests

```powershell
python -m unittest discover -s tests -v
```
