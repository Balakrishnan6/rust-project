# Laptop Usage Tracker

Angular web interface backed by a Python API and Windows monitor. It tracks foreground application time, basic system metrics, sessions, optional website domains, and personal to-do tasks in PostgreSQL.

The tracker records executable names and website domains only. It does not collect keystrokes, screenshots, window titles, URL paths, searches, page contents, browser history, or network destinations. Monitoring runs on the Windows computer hosting the Python service and only while a signed-in user starts tracking.

## Requirements

* Windows 10 or later
* Python 3.10+
* Node.js 20.19+ and npm
* PostgreSQL and a database named `laptop_usage`

## Configure PostgreSQL

From the project folder in PowerShell, create a local environment file:

```powershell
Copy-Item .env.example .env
notepad .env
```

Set `DATABASE_URL` in `.env` to your PostgreSQL username, password, server, port, and database, for example:

```text
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/laptop_usage
```

Keep `.env` private; it is ignored by Git. If your password contains URL-reserved characters, URL-encode those characters in the connection string.

Install the Python service dependencies before continuing:

```powershell
python -m pip install -r requirements.txt
```

### Optional one-time clean reset

If you want to delete existing tracker accounts, sessions, app usage, website events, system samples, and tasks, run this once before starting the API:

```powershell
python reset_database.py --confirm-reset --database-name laptop_usage
```

The command verifies the connected database name and only drops tables owned by this tracker. It does not run automatically during startup. This action is irreversible.

## Install and run

Terminal 1 — start the API/Windows monitor service:

```powershell
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Close the older Tkinter `desktop_app.py` first so its website bridge releases port `8765`.

Terminal 2 — install and start Angular:

```powershell
Set-Location frontend
npm install
npm start
```

Open `http://localhost:4200`. Register the first account to create the Admin. Later registrations are Users by default. An Admin can promote or demote accounts in the Users page; at least one Admin must remain.

## Roles and privacy

* **Admin:** manage account roles and view all users' sessions.
* **User:** view only their own sessions and personal tracking data/tasks.
* Every API query enforces ownership in Python/PostgreSQL; hiding a page in Angular is not the security boundary.
* Accounts use salted PBKDF2 password hashes and random, HttpOnly session cookies.
* Tracking starts when a signed-in user opens the Dashboard and can be stopped from the header. Only one account can monitor this computer at a time.

## Website-domain extension

The optional Chrome/Edge extension sends the active hostname only to the loopback bridge at `127.0.0.1:8765`. It does not send complete URLs or page content.

1. Start the Python API.
2. Open `chrome://extensions` or `edge://extensions`.
3. Enable **Developer mode**, choose **Load unpacked**, and select `browser_extension`.

## Validation

Backend tests:

```powershell
python -m unittest discover -s tests -v
```

Angular production build (from `frontend`):

```powershell
npm run build
```
