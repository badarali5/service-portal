import os
import socket

import psycopg2
import psycopg2.extras
from flask import Flask, jsonify, redirect, render_template_string, request

APP_ENV = os.getenv("APP_ENV", "development")
DB = dict(
    host=os.getenv("DB_HOST", "portal-db"),   # container/service name, NOT localhost
    port=int(os.getenv("DB_PORT", "5432")),
    dbname=os.getenv("DB_NAME", "portaldb"),
    user=os.getenv("DB_USER", "portal"),
    password=os.getenv("DB_PASSWORD", ""),
    connect_timeout=3,
)
STATUSES = ["Pending", "In Progress", "Completed"]
CATEGORIES = ["IT Support", "Maintenance", "Event Assistance", "Other"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id          SERIAL PRIMARY KEY,
    requester   VARCHAR(100) NOT NULL,
    category    VARCHAR(50)  NOT NULL,
    title       VARCHAR(150) NOT NULL,
    description TEXT         NOT NULL DEFAULT '',
    status      VARCHAR(20)  NOT NULL DEFAULT 'Pending',
    created_at  TIMESTAMP    NOT NULL DEFAULT NOW()
);
"""
COLS = ("id, requester, category, title, description, status, "
        "to_char(created_at,'YYYY-MM-DD HH24:MI:SS') AS created_at")

app = Flask(__name__)


def run(sql, params=None, fetch=False):
    conn = psycopg2.connect(**DB)
    try:
        with conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(SCHEMA)
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()] if fetch else None
    finally:
        conn.close()


def create_request(data):
    requester = (data.get("requester") or "").strip()
    title = (data.get("title") or "").strip()
    category = data.get("category") or "Other"
    if not requester or not title:
        raise ValueError("requester and title are required")
    if category not in CATEGORIES:
        raise ValueError("invalid category")
    return run(
        f"INSERT INTO requests (requester, category, title, description) "
        f"VALUES (%s,%s,%s,%s) RETURNING {COLS}",
        (requester, category, title, (data.get("description") or "").strip()),
        fetch=True,
    )[0]


def set_status(req_id, status):
    if status not in STATUSES:
        raise ValueError("status must be one of: " + ", ".join(STATUSES))
    rows = run(f"UPDATE requests SET status=%s WHERE id=%s RETURNING {COLS}",
               (status, req_id), fetch=True)
    return rows[0] if rows else None


INDEX = """<!doctype html><html><head><meta charset="utf-8">
<title>Service Request Portal</title>
<style>
body{font-family:Arial,sans-serif;max-width:920px;margin:30px auto;padding:0 12px}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:6px;text-align:left}
th{background:#f0f0f0}.err{background:#fde8e8;border:1px solid #d33;padding:8px;margin:10px 0}
.badge{padding:2px 8px;border-radius:10px;font-size:12px}
.Pending{background:#fff3cd}.InProgress{background:#cfe2ff}.Completed{background:#d1e7dd}
input,select,textarea{padding:6px;margin:4px 0 10px;width:100%;box-sizing:border-box}
button{padding:6px 12px}.meta{color:#555;font-size:13px}
</style></head><body>
<h1>Service Request Portal</h1>
<p class="meta">Environment: <b>{{ env }}</b> &nbsp;|&nbsp; Served by container: <b>{{ host }}</b></p>
{% if error %}<div class="err"><b>Database unavailable:</b> {{ error }}</div>{% endif %}
<h2>Submit a request</h2>
<form method="post" action="/requests">
  <label>Your name</label><input name="requester" required>
  <label>Category</label>
  <select name="category">{% for c in categories %}<option>{{ c }}</option>{% endfor %}</select>
  <label>Title</label><input name="title" required>
  <label>Description</label><textarea name="description" rows="3"></textarea>
  <button type="submit">Submit request</button>
</form>
<h2>Submitted requests ({{ rows|length }})</h2>
<table><tr><th>ID</th><th>Requester</th><th>Category</th><th>Title</th><th>Status</th><th>Created</th><th>Update status</th></tr>
{% for r in rows %}<tr>
<td>{{ r.id }}</td><td>{{ r.requester }}</td><td>{{ r.category }}</td><td>{{ r.title }}</td>
<td><span class="badge {{ r.status|replace(' ','') }}">{{ r.status }}</span></td><td>{{ r.created_at }}</td>
<td><form method="post" action="/requests/{{ r.id }}/status" style="margin:0">
<select name="status" style="width:auto;margin:0">{% for s in statuses %}<option {{ 'selected' if s==r.status }}>{{ s }}</option>{% endfor %}</select>
<button type="submit">Save</button></form></td></tr>
{% else %}<tr><td colspan="7">No requests yet.</td></tr>{% endfor %}</table>
<p class="meta">API: <a href="/api/requests">/api/requests</a> | <a href="/health">/health</a></p>
</body></html>"""


@app.get("/")
def index():
    rows, error = [], None
    try:
        rows = run(f"SELECT {COLS} FROM requests ORDER BY id DESC", fetch=True)
    except psycopg2.Error as exc:
        error = str(exc).strip().splitlines()[0]
    return render_template_string(INDEX, rows=rows, error=error, env=APP_ENV,
                                  host=socket.gethostname(),
                                  statuses=STATUSES, categories=CATEGORIES)


@app.post("/requests")
def form_create():
    try:
        create_request(request.form)
    except (ValueError, psycopg2.Error):
        pass
    return redirect("/")


@app.post("/requests/<int:req_id>/status")
def form_status(req_id):
    try:
        set_status(req_id, request.form.get("status"))
    except (ValueError, psycopg2.Error):
        pass
    return redirect("/")


@app.get("/api/requests")
def api_list():
    try:
        return jsonify(run(f"SELECT {COLS} FROM requests ORDER BY id", fetch=True))
    except psycopg2.Error as exc:
        return jsonify(error=str(exc).strip().splitlines()[0]), 503


@app.post("/api/requests")
def api_create():
    try:
        return jsonify(create_request(request.get_json(force=True, silent=True) or {})), 201
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except psycopg2.Error as exc:
        return jsonify(error=str(exc).strip().splitlines()[0]), 503


@app.route("/api/requests/<int:req_id>/status", methods=["PUT", "PATCH"])
def api_status(req_id):
    try:
        row = set_status(req_id, (request.get_json(force=True, silent=True) or {}).get("status"))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except psycopg2.Error as exc:
        return jsonify(error=str(exc).strip().splitlines()[0]), 503
    return (jsonify(row), 200) if row else (jsonify(error="not found"), 404)


@app.get("/health")
def health():
    try:
        run("SELECT 1")
        db = "connected"
    except psycopg2.Error:
        db = "unreachable"
    return jsonify(app="up", database=db, env=APP_ENV, host=DB["host"], container=socket.gethostname())
