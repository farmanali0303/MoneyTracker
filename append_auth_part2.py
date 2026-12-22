with open(r'i:\Git\AntiGravityApps\MoneyTracker\routes\auth_routes.py', 'a', encoding='utf-8') as f:
    f.write('''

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
''')
print("Done part 2")