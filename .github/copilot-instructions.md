# Project instructions

* The user interface is an Angular single-page application in `frontend/`; the Python FastAPI service provides the API and runs the Windows-only usage monitor.
* Load database settings from the root `.env` file using `DATABASE_URL`; never commit credentials or log the full connection URL.
* The first registered account is Admin. Later registrations are Users unless an Admin changes their role. Enforce roles and ownership in API/database queries, never only in Angular.
* Users may read and change only their own tracking data, sessions, and tasks. Admins may view all sessions and manage account roles; other tracking data stays user-scoped.
* Store password hashes, use opaque HttpOnly authentication cookies, validate request origins, and never store plain-text passwords or session tokens.
* Collect foreground executable names and active website domains only. Never record keystrokes, screenshots, window titles, URL paths, search text, or application/browser content.
* Website events must remain domain-only and pass through the loopback-only browser bridge.
* Keep database access parameterized and preserve the explicit, database-name-checked reset command; application startup must never drop data.
* Add focused backend tests under `tests/`. Run them with `python -m unittest discover -s tests -v`. Build the frontend with `npm run build` in `frontend/`.
