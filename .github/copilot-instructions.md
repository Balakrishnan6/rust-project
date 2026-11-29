# Project instructions

* The backend uses Python's standard-library HTTP server in `server.py`; keep API routes and task validation there unless the project grows enough to justify separation.
* The frontend is plain HTML, CSS, and JavaScript under `web/`. Keep it dependency-free and use DOM APIs for user-provided text.
* Persist tasks as JSON in `data/tasks.json`; do not add a database or third-party packages without a clear requirement.
* Preserve the task API shape and statuses (`Todo`, `In progress`, `Done`) when changing behavior.
* Add or update focused tests in `tests/` for API or persistence changes. Run `python -m unittest discover -s tests -v`.
* Keep changes focused, preserve existing behavior, and report any validation that could not be run.
