# Project instructions

* This is a Windows desktop app built with Python's standard-library Tkinter UI. Keep monitoring and database logic separate from widgets.
* Collect foreground executable names and aggregate usage time only. Never record keystrokes, screenshots, window titles, or application/browser content.
* Read PostgreSQL connection settings from `TRACKER_DATABASE_URL`; never commit credentials or log the full connection URL.
* Use `psutil` for system metrics and `psycopg` for PostgreSQL access. Preserve the existing schema and use parameterized SQL.
* Add focused tests under `tests/`. Run them with `python -m unittest discover -s tests -v`.
* Surface connection and monitoring failures in the UI; do not silently stop tracking or invent fallback data.
