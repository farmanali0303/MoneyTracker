"""
Authentication and User Management Routes
"""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request, send_file, url_for, flash
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from backup_restore import (
    BACKUP_KINDS,
    create_backup,
    create_data_backup,
    create_schema_backup,
    delete_backup,
    detect_backup_kind,
    list_backup_entries,
    list_backups,
    merge_backup,
    resolve_backup_file,
    restore_backup,
    restore_data_backup,
    restore_schema_backup,
)
from db import get_conn
from models import User

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def admin_required():
    if not current_user.is_authenticated or not current_user.is_global_admin:
        return False
    return True

# ============================================================
# Registration
# ============================================================

@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        email = (request.form.get("email") or "").strip()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        errors = []
        if not username:
            errors.append("Username is required.")
        elif len(username) < 3:
            errors.append("Username must be at least 3 characters.")
        elif len(username) > 50:
            errors.append("Username must be less than 50 characters.")

        if not email:
            errors.append("Email is required.")
        elif "@" not in email:
            errors.append("Invalid email format.")

        if not password:
            errors.append("Password is required.")
        elif len(password) < 8:
            errors.append("Password must be at least 8 characters.")
        elif password != confirm_password:
            errors.append("Passwords do not match.")

        if errors:
            return render_template("auth/register.html", errors=errors, username=username, email=email)

        with get_conn() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE username = ? OR email = ?",
                (username, email)
            ).fetchone()

            if existing:
                errors.append("Username or email already exists.")
                return render_template("auth/register.html", errors=errors, username=username, email=email)

            password_hash = generate_password_hash(password)
            cursor = conn.execute(
                """INSERT INTO users (username, email, password_hash, role, is_global_admin, active)
                   VALUES (?, ?, ?, 'viewer', 0, 1)""",
                (username, email, password_hash)
            )
            user_id = cursor.lastrowid
            conn.commit()

        user = User(user_id, username, "viewer", 0)
        login_user(user)

        import secrets
        from datetime import datetime, timedelta, timezone
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(days=30)
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO sessions(user_id, token, expires_at) VALUES(?,?,?)",
                (user_id, token, expires.isoformat())
            )
            conn.commit()

        flash("Welcome! Your account has been created.", "success")
        return redirect(url_for("personal_budget.dashboard"))

    return render_template("auth/register.html")


# ============================================================
# User Profile
# ============================================================

@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        action = request.form.get("action")

        if action == "change_password":
            current_password = request.form.get("current_password") or ""
            new_password = request.form.get("new_password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            errors = []
            with get_conn() as conn:
                row = conn.execute(
                    "SELECT password_hash FROM users WHERE id = ?",
                    (current_user.id,)
                ).fetchone()

            if not row or not check_password_hash(row["password_hash"], current_password):
                errors.append("Current password is incorrect.")

            if not new_password:
                errors.append("New password is required.")
            elif len(new_password) < 8:
                errors.append("Password must be at least 8 characters.")
            elif new_password != confirm_password:
                errors.append("Passwords do not match.")

            if errors:
                return render_template("auth/profile.html", errors=errors, tab="password")

            new_hash = generate_password_hash(new_password)
            with get_conn() as conn:
                conn.execute(
                    "UPDATE users SET password_hash = ?, updated_at = datetime('now') WHERE id = ?",
                    (new_hash, current_user.id)
                )
                conn.execute(
                    "DELETE FROM sessions WHERE user_id = ? AND token != ?",
                    (current_user.id, request.cookies.get("session_token", ""))
                )
                conn.commit()

            flash("Password updated successfully. Please log in again.", "success")
            return redirect(url_for("auth.logout"))

        elif action == "update_email":
            new_email = (request.form.get("email") or "").strip()
            if not new_email or "@" not in new_email:
                return render_template("auth/profile.html", errors=["Invalid email format."], tab="email")

            with get_conn() as conn:
                existing = conn.execute(
                    "SELECT id FROM users WHERE email = ? AND id != ?",
                    (new_email, current_user.id)
                ).fetchone()

                if existing:
                    return render_template("auth/profile.html", errors=["Email already in use."], tab="email")

                conn.execute(
                    "UPDATE users SET email = ?, updated_at = datetime('now') WHERE id = ?",
                    (new_email, current_user.id)
                )
                conn.commit()

            flash("Email updated successfully.", "success")
            return redirect(url_for("auth.profile"))

    with get_conn() as conn:
        user = conn.execute(
            "SELECT username, email, role, is_global_admin, active, created_at FROM users WHERE id = ?",
            (current_user.id,)
        ).fetchone()

    return render_template("auth/profile.html", user=user)


# ============================================================
# Admin User Management
# ============================================================

@auth_bp.route("/admin/users")
@login_required
def admin_users():
    if not admin_required():
        flash("Access denied.", "error")
        return redirect(url_for("personal_budget.dashboard"))

    with get_conn() as conn:
        users = conn.execute(
            """SELECT id, username, email, role, is_global_admin, active, created_at,
                      (SELECT COUNT(*) FROM pb_templates WHERE user_id = u.id) as template_count,
                      (SELECT COUNT(*) FROM pb_monthly_entries WHERE user_id = u.id) as entry_count
               FROM users u ORDER BY created_at DESC"""
        ).fetchall()

    return render_template("auth/admin_users.html", users=users)


@auth_bp.route("/admin/users/create", methods=["GET", "POST"])
@login_required
def admin_create_user():
    if not admin_required():
        flash("Access denied.", "error")
        return redirect(url_for("personal_budget.dashboard"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        email = (request.form.get("email") or "").strip()
        password = request.form.get("password") or ""
        role = request.form.get("role") or "viewer"
        is_global_admin = 1 if request.form.get("is_global_admin") else 0
        active = 1 if request.form.get("active") else 0

        errors = []
        if not username:
            errors.append("Username is required.")
        if not email or "@" not in email:
            errors.append("Valid email is required.")
        if not password or len(password) < 8:
            errors.append("Password must be at least 8 characters.")
        if role not in ("viewer", "admin"):
            errors.append("Invalid role.")

        if errors:
            return render_template("auth/admin_user_form.html", errors=errors, 
                                 username=username, email=email, role=role, 
                                 is_global_admin=is_global_admin, active=active, action="create")

        with get_conn() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE username = ? OR email = ?",
                (username, email)
            ).fetchone()

            if existing:
                errors.append("Username or email already exists.")
                return render_template("auth/admin_user_form.html", errors=errors,
                                     username=username, email=email, role=role,
                                     is_global_admin=is_global_admin, active=active, action="create")

            password_hash = generate_password_hash(password)
            conn.execute(
                """INSERT INTO users (username, email, password_hash, role, is_global_admin, active)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (username, email, password_hash, role, is_global_admin, active)
            )
            conn.commit()

        flash("User created successfully.", "success")
        return redirect(url_for("auth.admin_users"))

    return render_template("auth/admin_user_form.html", action="create")


@auth_bp.route("/admin/users/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
def admin_edit_user(user_id: int):
    if not admin_required():
        flash("Access denied.", "error")
        return redirect(url_for("personal_budget.dashboard"))

    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, email, role, is_global_admin, active FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()

    if not user:
        flash("User not found.", "error")
        return redirect(url_for("auth.admin_users"))

    if user["id"] == current_user.id:
        flash("You cannot edit your own account here.", "error")
        return redirect(url_for("auth.admin_users"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        role = request.form.get("role") or "viewer"
        is_global_admin = 1 if request.form.get("is_global_admin") else 0
        active = 1 if request.form.get("active") else 0

        errors = []
        if not email or "@" not in email:
            errors.append("Valid email is required.")
        if role not in ("viewer", "admin"):
            errors.append("Invalid role.")

        if errors:
            return render_template("auth/admin_user_form.html", errors=errors, user=user, action="edit")

        with get_conn() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = ? AND id != ?",
                (email, user_id)
            ).fetchone()

            if existing:
                errors.append("Email already in use.")
                return render_template("auth/admin_user_form.html", errors=errors, user=user, action="edit")

            conn.execute(
                """UPDATE users SET email = ?, role = ?, is_global_admin = ?, active = ?,
                           updated_at = datetime('now') WHERE id = ?""",
                (email, role, is_global_admin, active, user_id)
            )
            conn.commit()

        flash("User updated successfully.", "success")
        return redirect(url_for("auth.admin_users"))

    return render_template("auth/admin_user_form.html", user=user, action="edit")


@auth_bp.route("/admin/users/<int:user_id>/reset-password", methods=["POST"])
@login_required
def admin_reset_password(user_id: int):
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403

    new_password = request.form.get("new_password") or ""
    if not new_password or len(new_password) < 8:
        return jsonify({"ok": False, "error": "Password must be at least 8 characters"}), 400

    with get_conn() as conn:
        user = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            return jsonify({"ok": False, "error": "User not found"}), 404

        password_hash = generate_password_hash(new_password)
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = datetime('now') WHERE id = ?",
            (password_hash, user_id)
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()

    return jsonify({"ok": True, "message": "Password reset successfully"})


@auth_bp.route("/admin/users/<int:user_id>/toggle-status", methods=["POST"])
@login_required
def admin_toggle_user_status(user_id: int):
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403

    if user_id == current_user.id:
        return jsonify({"ok": False, "error": "Cannot deactivate yourself"}), 400

    with get_conn() as conn:
        user = conn.execute("SELECT id, active FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            return jsonify({"ok": False, "error": "User not found"}), 404

        new_status = 0 if user["active"] else 1
        conn.execute(
            "UPDATE users SET active = ?, updated_at = datetime('now') WHERE id = ?",
            (new_status, user_id)
        )
        if new_status == 0:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()

    return jsonify({"ok": True, "active": new_status, "message": f"User {'activated' if new_status else 'deactivated'}"})


@auth_bp.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@login_required
def admin_delete_user(user_id: int):
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403

    if user_id == current_user.id:
        return jsonify({"ok": False, "error": "Cannot delete yourself"}), 400

    with get_conn() as conn:
        user = conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            return jsonify({"ok": False, "error": "User not found"}), 404

        conn.execute(
            """UPDATE users SET 
                   username = 'deleted_' || id || '_' || username,
                   email = 'deleted_' || id || '_' || email,
                   active = 0,
                   updated_at = datetime('now')
               WHERE id = ?""",
            (user_id,)
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()

    return jsonify({"ok": True, "message": "User deleted"})


# ============================================================
# Backup & Restore
# ============================================================

@auth_bp.route("/backup-restore")
@login_required
def backup_restore_page():
    if not admin_required():
        flash("Access denied.", "error")
        return redirect(url_for("personal_budget.dashboard"))
    return render_template("backup_restore.html")


@auth_bp.route("/backup_list", methods=["GET"])
@login_required
def backup_list():
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403
    try:
        entries = list_backup_entries()
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({
        "ok": True,
        "entries": entries,
        # Full-backup paths kept for backwards compatibility with the old API
        "backups": [str(p) for p in list_backups()],
    })


@auth_bp.route("/backup", methods=["GET", "POST"])
@login_required
def backup_create():
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403

    payload = request.get_json(silent=True) or {}
    kind = (payload.get("kind") or request.form.get("kind") or "full").strip().lower()
    if kind not in BACKUP_KINDS:
        return jsonify({"ok": False, "error": "Invalid backup type"}), 400

    description = (payload.get("description") or request.form.get("description") or "").strip() or None
    try:
        if kind == "schema":
            backup_path = create_schema_backup(description)
        elif kind == "data":
            backup_path = create_data_backup(description)
        else:
            backup_path = create_backup(description)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify({
        "ok": True,
        "kind": kind,
        "backup": backup_path.name,
        "path": str(backup_path),
        "size": backup_path.stat().st_size,
    })


@auth_bp.route("/backup/download/<path:name>", methods=["GET"])
@login_required
def backup_download(name):
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403
    try:
        target = resolve_backup_file(name)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return send_file(target, as_attachment=True, download_name=target.name)


@auth_bp.route("/backup/delete", methods=["POST"])
@login_required
def backup_delete():
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or request.form.get("name") or "").strip()
    try:
        deleted = delete_backup(name)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "name": deleted.name, "message": f"Deleted {deleted.name}"})


@auth_bp.route("/restore", methods=["POST"])
@login_required
def backup_restore_submit():
    if not admin_required():
        return jsonify({"ok": False, "error": "Access denied"}), 403

    payload = request.get_json(silent=True) or {}
    raw_path = (
        payload.get("path") or payload.get("name") or request.form.get("path") or ""
    ).strip()
    if not raw_path:
        return jsonify({"ok": False, "error": "No backup selected"}), 400

    mode = (payload.get("mode") or request.form.get("mode") or "replace").strip().lower()
    if mode not in ("replace", "merge"):
        return jsonify({"ok": False, "error": "Invalid restore mode"}), 400

    policy = (payload.get("policy") or request.form.get("policy") or "current").strip().lower()
    if policy not in ("current", "backup"):
        return jsonify({"ok": False, "error": "Invalid merge policy"}), 400

    dry_run_raw = payload.get("dry_run")
    if dry_run_raw is None:
        dry_run_raw = request.form.get("dry_run")
    dry_run = str(dry_run_raw or "").strip().lower() in ("1", "true", "yes")

    # Only backups that live in the backups/ folder may be restored (no path traversal)
    try:
        target = resolve_backup_file(raw_path)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400

    kind = detect_backup_kind(target)
    default_user_id = getattr(current_user, "id", None)

    try:
        if kind == "schema":
            # Structure only: replace rebuilds everything, merge adds what is missing.
            report = restore_schema_backup(target, mode=mode, dry_run=dry_run)
        elif kind == "data":
            # Rows only: replace clears + reloads, merge folds rows in.
            report = restore_data_backup(
                target,
                mode=mode,
                policy=policy,
                dry_run=dry_run,
                default_user_id=default_user_id,
            )
        elif mode == "replace":
            pre_backup = restore_backup(target)
            report = {
                "mode": "replace",
                "kind": "full",
                "dry_run": False,
                "tables": {},
                "totals": {"added": 0, "updated": 0, "skipped": 0, "conflicts": 0, "removed": 0},
                "notes": ["The whole database file was replaced; all data now comes from the backup."],
                "pre_backup": str(pre_backup) if pre_backup else None,
            }
        else:
            report = merge_backup(
                target,
                policy=policy,
                dry_run=dry_run,
                default_user_id=default_user_id,
            )
            report["kind"] = "full"
    except FileNotFoundError as e:
        return jsonify({"ok": False, "error": str(e)}), 404
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    report.setdefault("kind", kind)
    report["dry_run"] = dry_run
    totals = report.get("totals", {})
    if dry_run:
        message = (
            f"Preview only: {totals.get('added', 0)} added, "
            f"{totals.get('updated', 0)} updated, {totals.get('conflicts', 0)} conflict(s)."
        )
    elif mode == "replace":
        message = (
            f"Restore complete: {totals.get('added', 0)} added, "
            f"{totals.get('removed', 0)} removed."
        )
    else:
        message = (
            f"Merge complete: {totals.get('added', 0)} added, "
            f"{totals.get('updated', 0)} updated, {totals.get('conflicts', 0)} conflict(s)."
        )

    return jsonify({
        "ok": True,
        "kind": kind,
        "mode": mode,
        "dry_run": dry_run,
        "policy": policy,
        "message": message,
        "report": report,
    })
