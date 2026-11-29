# Project instructions

* This is a Windows desktop app built with Python's standard-library Tkinter UI. Keep monitoring and database logic separate from widgets.
* Collect foreground executable names and active website domains only. Never record keystrokes, screenshots, window titles, URL paths, search text, or application/browser content.
* Read PostgreSQL connection settings from `TRACKER_DATABASE_URL`; never commit credentials or log the full connection URL.
* Use `psutil` for system metrics, `psycopg` for PostgreSQL access, and the loopback-only `browser_bridge.py` for extension events. Preserve the database schema and use parameterized SQL.
* Keep session lifecycle, app/domain activity events, and to-do records in PostgreSQL. Save appearance preferences locally without storing credentials.
* Add focused tests under `tests/`. Run them with `python -m unittest discover -s tests -v`.
* Surface connection and monitoring failures in the UI; do not silently stop tracking or invent fallback data.
