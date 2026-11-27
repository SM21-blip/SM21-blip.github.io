# P.I.P. Link Shortener

A small Bitly-style link shortener with optional custom slugs, per-domain short
links, an admin-only dashboard, and click counts. The app can run locally with
SQLite or on Render with PostgreSQL.

## Run locally

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:ADMIN_PASSWORD = "choose-a-long-password"
py app.py
```

Open `http://127.0.0.1:5000`. Local data is stored in `shortener.sqlite3`.

## Deploy on Render

1. Push this repository to GitHub and create a Render Blueprint from it.
2. Set the `ADMIN_PASSWORD` value when Render prompts for it.
3. Render creates the web service and PostgreSQL database from `render.yaml`.
4. Open the service's `onrender.com` URL and sign in with the admin password.

The free Render service/database have provider-specific limits and may not be
appropriate for permanent production data. Review Render's current plan and
database-retention terms before relying on it.

## Custom domains

The service cannot register or own domain names. First register a domain you
control, then add each short-link hostname in the Render service's Custom
Domains settings and configure the DNS records Render provides. Set
`SHORT_DOMAINS` on the service to a comma-separated list such as
`go.example.com,links.example.com`. The app will then let you create links on
those configured domains.
