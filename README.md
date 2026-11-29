# Work Tracker

A small, local work tracker for creating tasks, changing their status, logging completed hours, and viewing total progress. Tasks are saved as JSON in `data/tasks.json`; the app has no third-party dependencies.

## Run

```powershell
python server.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in a browser. Stop the server with `Ctrl+C`.

The server binds to `127.0.0.1` by default. Set `PORT` to use another port. To make it available on a network, set `HOST` explicitly.

## API

* `GET /api/tasks` — list tasks
* `POST /api/tasks` — add a task (`title`, optional `description`, `estimated_hours`, `completed_hours`)
* `PATCH /api/tasks/{id}` — update task fields
* `DELETE /api/tasks/{id}` — remove a task

Task statuses are `Todo`, `In progress`, and `Done`. Run the tests with:

```powershell
python -m unittest discover -s tests -v
```