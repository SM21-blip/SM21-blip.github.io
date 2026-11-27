import hmac
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from urllib.parse import urlsplit

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER_EXTERNAL_HOSTNAME")),
)

DATABASE_URL = os.environ.get("DATABASE_URL", "")
SQLITE_PATH = os.environ.get("SQLITE_PATH", "shortener.sqlite3")
SLUG_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
DOMAIN_PATTERN = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
RESERVED_SLUGS = {"create", "healthz", "login", "logout"}

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Short links</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, sans-serif; }
    body { background: #111318; color: #f5f5f5; margin: 0; }
    main { margin: 3rem auto; max-width: 860px; padding: 0 1rem; }
    h1 { margin-bottom: .3rem; }
    .muted { color: #b7bac4; }
    form, .card { background: #1a1c22; border: 1px solid #343741;
      border-radius: 10px; margin: 1rem 0; padding: 1rem; }
    label { display: block; font-weight: 600; margin: .8rem 0 .3rem; }
    input, select, button { border: 1px solid #555a66; border-radius: 6px;
      box-sizing: border-box; font: inherit; padding: .65rem; }
    input, select { background: #111318; color: inherit; width: 100%; }
    button { background: #4859e8; color: white; cursor: pointer; margin-top: 1rem; }
    a { color: #a9b5ff; overflow-wrap: anywhere; }
    table { border-collapse: collapse; width: 100%; }
    th, td { border-bottom: 1px solid #343741; padding: .7rem .4rem;
      text-align: left; vertical-align: top; overflow-wrap: anywhere; }
    .flash { background: #33303b; border-radius: 6px; padding: .7rem; }
    .top { align-items: center; display: flex; justify-content: space-between; }
    .top form { background: none; border: 0; margin: 0; padding: 0; }
    .top button { background: #292c35; margin: 0; }
    @media (max-width: 600px) { th:nth-child(3), td:nth-child(3) { display: none; } }
  </style>
</head>
<body><main>
  <div class="top"><div><h1>Short links</h1>
    <div class="muted">Create links and track visits.</div></div>
    {% if logged_in %}<form method="post" action="{{ url_for('logout') }}">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <button type="submit">Sign out</button></form>{% endif %}
  </div>
  {% for message in get_flashed_messages() %}<p class="flash">{{ message }}</p>{% endfor %}
  {% if not logged_in %}
    <form method="post" action="{{ url_for('login') }}">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <label for="password">Admin password</label>
      <input id="password" name="password" type="password" required autocomplete="current-password">
      <button type="submit">Sign in</button>
    </form>
  {% else %}
    <form method="post" action="{{ url_for('create_link') }}">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <label for="target">Destination URL</label>
      <input id="target" name="target" type="url" required maxlength="2048"
        placeholder="https://example.com/article">
      <label for="domain">Short-link domain</label>
      <select id="domain" name="domain">
        {% for domain in domains %}<option value="{{ domain }}">{{ domain }}</option>{% endfor %}
      </select>
      <label for="slug">Custom slug <span class="muted">(optional)</span></label>
      <input id="slug" name="slug" maxlength="32" pattern="[A-Za-z0-9_-]{1,32}"
        placeholder="random slug if blank">
      <button type="submit">Create short link</button>
    </form>
    <section class="card"><h2>Your links</h2>
      {% if links %}
      <table><thead><tr><th>Short link</th><th>Visits</th><th>Destination</th></tr></thead>
      <tbody>{% for link in links %}<tr>
        <td><a href="{{ link.short_url }}">{{ link.short_url }}</a></td>
        <td>{{ link.clicks }}</td><td>{{ link.target_url }}</td>
      </tr>{% endfor %}</tbody></table>
      {% else %}<p class="muted">No links yet.</p>{% endif %}
    </section>
  {% endif %}
</main></body></html>"""


def connect_db():
    if DATABASE_URL.startswith(("postgres://", "postgresql://")):
        import psycopg
        from psycopg.rows import tuple_row

        return psycopg.connect(DATABASE_URL, row_factory=tuple_row)
    connection = sqlite3.connect(SQLITE_PATH)
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


@contextmanager
def db_session():
    connection = connect_db()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def placeholder():
    return "%s" if DATABASE_URL.startswith(("postgres://", "postgresql://")) else "?"


def init_db():
    with db_session() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS links (
                domain TEXT NOT NULL,
                slug TEXT NOT NULL,
                target_url TEXT NOT NULL,
                clicks INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (domain, slug)
            )"""
        )


def normalize_domain(value):
    value = value.strip().rstrip(".")
    if not value or any(char in value for char in "/:@?#"):
        raise ValueError("Invalid domain.")
    try:
        domain = value.encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise ValueError("Invalid domain.") from error
    if not DOMAIN_PATTERN.fullmatch(domain):
        raise ValueError("Invalid domain.")
    return domain


def configured_domains():
    domains = set()
    values = os.environ.get("SHORT_DOMAINS", "")
    for item in values.split(","):
        if item.strip():
            domains.add(normalize_domain(item))
    render_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if render_hostname:
        domains.add(normalize_domain(render_hostname))
    return domains


def current_domain():
    host = urlsplit("//" + request.host).hostname
    if not host:
        abort(404)
    try:
        return normalize_domain(host)
    except ValueError:
        abort(404)


def allowed_domains():
    domains = configured_domains()
    if not domains and not os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
        domains.add(current_domain())
    return sorted(domains)


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(24)
        session["csrf_token"] = token
    return token


def check_csrf():
    submitted = request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    if not expected or not hmac.compare_digest(submitted, expected):
        abort(400, description="Invalid form token. Reload the page and try again.")


def valid_target(value):
    if not value or len(value) > 2048:
        return False
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def get_links():
    with db_session() as connection:
        rows = connection.execute(
            f"SELECT domain, slug, target_url, clicks FROM links "
            f"ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
    scheme = "https" if os.environ.get("RENDER_EXTERNAL_HOSTNAME") else request.scheme
    return [
        {
            "short_url": f"{scheme}://{domain}/{slug}",
            "target_url": target,
            "clicks": clicks,
        }
        for domain, slug, target, clicks in rows
    ]


def render_home():
    logged_in = session.get("admin") is True
    domains = allowed_domains()
    return render_template_string(
        PAGE,
        logged_in=logged_in,
        csrf_token=csrf_token(),
        domains=domains,
        links=get_links() if logged_in else [],
    )


@app.get("/")
def home():
    return render_home()


@app.post("/login")
def login():
    check_csrf()
    password = os.environ.get("ADMIN_PASSWORD", "")
    supplied = request.form.get("password", "")
    if not password or not hmac.compare_digest(supplied, password):
        flash("Sign-in failed. Check the password configured for this service.")
        return redirect(url_for("home"))
    session.clear()
    session["admin"] = True
    csrf_token()
    return redirect(url_for("home"))


@app.post("/logout")
def logout():
    check_csrf()
    session.clear()
    return redirect(url_for("home"))


@app.post("/create")
def create_link():
    if session.get("admin") is not True:
        abort(401)
    check_csrf()
    target = request.form.get("target", "").strip()
    if not valid_target(target):
        flash("Enter a valid http or https destination URL.")
        return redirect(url_for("home"))

    try:
        domain = normalize_domain(request.form.get("domain", ""))
    except ValueError:
        abort(400, description="Invalid short-link domain.")
    domains = allowed_domains()
    if domain not in domains:
        abort(400, description="That domain is not configured for this service.")

    requested_slug = request.form.get("slug", "").strip()
    if requested_slug and (
        not SLUG_PATTERN.fullmatch(requested_slug)
        or requested_slug.lower() in RESERVED_SLUGS
    ):
        flash("Use a 1–32 character slug with letters, numbers, _ or -.")
        return redirect(url_for("home"))

    mark = placeholder()
    for _ in range(10):
        slug = requested_slug or secrets.token_urlsafe(5).replace("=", "")
        with db_session() as connection:
            cursor = connection.execute(
                f"INSERT INTO links (domain, slug, target_url) "
                f"VALUES ({mark}, {mark}, {mark}) "
                f"ON CONFLICT (domain, slug) DO NOTHING",
                (domain, slug, target),
            )
            created = cursor.rowcount == 1
        if created:
            flash(f"Created https://{domain}/{slug}")
            return redirect(url_for("home"))
        if requested_slug:
            flash("That custom slug is already in use on this domain.")
            return redirect(url_for("home"))

    flash("Could not find an available short code. Please try again.")
    return redirect(url_for("home"))


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/<slug>")
def follow_link(slug):
    domain = current_domain()
    if domain not in allowed_domains() or not SLUG_PATTERN.fullmatch(slug):
        abort(404)
    mark = placeholder()
    with db_session() as connection:
        row = connection.execute(
            f"SELECT target_url FROM links WHERE domain = {mark} AND slug = {mark}",
            (domain, slug),
        ).fetchone()
        if row:
            connection.execute(
                f"UPDATE links SET clicks = clicks + 1 "
                f"WHERE domain = {mark} AND slug = {mark}",
                (domain, slug),
            )
    if not row:
        abort(404)
    return redirect(row[0], code=302)


init_db()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
