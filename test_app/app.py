"""
test_app/app.py — Intentionally buggy Flask application
Used to test NEXUS incident detection via GitHub webhooks.

Known issues (intentional for NEXUS demo):
  1. ValueError  — user_id parsed without validation
  2. SQL Injection — f-string query in get_user()
  3. Unhandled exception — divide-by-zero in /stats
  4. Missing auth — /admin has no authentication check
"""

from flask import Flask, request, jsonify
import sqlite3
import os

app = Flask(__name__)
DB_PATH = os.environ.get("DB_PATH", ":memory:")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/users/<user_id>")
def get_user(user_id):
    # BUG 1: No type validation — crashes on non-integer input
    uid = int(user_id)  # raises ValueError on e.g. /users/abc

    # BUG 2: SQL Injection via f-string interpolation
    conn = get_db()
    cursor = conn.cursor()
    query = f"SELECT * FROM users WHERE id = {uid}"  # noqa: S608
    cursor.execute(query)
    row = cursor.fetchone()
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify(dict(row))


@app.route("/stats")
def stats():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as count FROM users")
    total = cursor.fetchone()["count"]

    # BUG 3: ZeroDivisionError when table is empty
    active = 0
    ratio = active / total  # crashes when total == 0
    return jsonify({"total": total, "active": active, "ratio": ratio})


@app.route("/admin/users")
def admin_users():
    # BUG 4: No authentication check — anyone can call this
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, email, role FROM users")
    rows = [dict(r) for r in cursor.fetchall()]
    return jsonify({"users": rows})


@app.route("/payment", methods=["POST"])
def process_payment():
    data = request.json or {}
    amount = data.get("amount")
    # BUG 5: No input validation on amount — accepts negative values
    return jsonify({"charged": amount, "status": "success"})


if __name__ == "__main__":
    app.run(debug=True, port=5001)
