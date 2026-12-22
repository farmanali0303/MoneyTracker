"""
app.py: MoneyTracker - Personal Budget & Bank Statement Analyser
Standalone Flask application. Zero dependency on bc_app.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import Flask, g, redirect, render_template, request, session, url_for
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)

from db import get_conn, init_db, seed_if_empty
from models import User

# Import the personal-budget blueprint
from routes.personal_budget_routes import personal_budget_bp
from routes.auth_routes import auth_bp
from services.personal_budget_service import init_pb_tables


# ============================================================
# 1. App Configuration & Initialization
# ============================================================

app = Flask(__name__, static_folder="static", template_folder="templates")
app.secret_key = os.environ.get("SECRET_KEY", secrets.token_hex(32))

# Flask-Login
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)


@login_manager.user_loader
def load_user(user_id: str):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, role, is_global_admin, active FROM users WHERE id=?",
            (int(user_id),),
        ).fetchone()
    if not row or int(row["active"]) != 1:
        return None
    return User(row["id"], row["username"], row["role"], row["is_global_admin"])


# Initialize database on startup
with app.app_context():
    init_db()
    # seed_if_empty()
    with get_conn() as conn:
        init_pb_tables(conn)


# ============================================================
# 2. Auth Routes (built-in, no bc_app dependency)
# ============================================================

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, role, is_global_admin, active FROM users WHERE username=?",
                (username,),
            ).fetchone()

        if row and __import__("werkzeug.security", fromlist=["check_password_hash"]).check_password_hash(
            row["password_hash"], password
        ):
            if int(row["active"]) != 1:
                return render_template("login.html", error="Account is disabled.")
            user = User(row["id"], row["username"], row["role"], row["is_global_admin"])
            login_user(user)

            # Create a persistent server-side session token
            token = secrets.token_urlsafe(32)
            expires = datetime.now(timezone.utc) + timedelta(days=30)
            with get_conn() as conn:
                conn.execute(
                    "INSERT INTO sessions(user_id, token, expires_at) VALUES(?,?,?)",
                    (row["id"], token, expires.isoformat()),
                )
                conn.commit()

            next_url = request.args.get("next") or url_for("personal_budget.dashboard")
            return redirect(next_url)

        return render_template("login.html", error="Invalid username or password.")

    return render_template("login.html")


@app.route("/logout")
def logout():
    # Invalidate server-side session
    token = session.get("session_token")
    if token:
        with get_conn() as conn:
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            conn.commit()
    logout_user()
    session.clear()
    return redirect(url_for("login"))


@app.before_request
def load_session_token():
    g.session_token = session.get("session_token")


# ============================================================
# 3. Blueprint Registration
# ============================================================

app.register_blueprint(personal_budget_bp, url_prefix="/pb")
app.register_blueprint(auth_bp)


# ============================================================
# 4. Root redirect
# ============================================================

@app.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("personal_budget.dashboard"))
    return redirect(url_for("login"))


# ============================================================
# 5. Error Handling
# ============================================================

@app.errorhandler(404)
def not_found(e):
    return render_template("login.html"), 404


@app.errorhandler(Exception)
def handle_exception(e):
    import traceback

    print("=" * 80)
    print(f"UNHANDLED EXCEPTION: {type(e).__name__}: {str(e)}")
    print(traceback.format_exc())
    print("=" * 80)
    return {"ok": False, "error": "Internal server error."}, 500


# ============================================================
# 6. Bootstrap & Run
# ============================================================

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)