with open(r'i:\Git\AntiGravityApps\MoneyTracker\routes\auth_routes.py', 'a', encoding='utf-8') as f:
    f.write('''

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
''')
print("Done part 3b")