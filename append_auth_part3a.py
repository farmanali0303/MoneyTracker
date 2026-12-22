with open(r'i:\Git\AntiGravityApps\MoneyTracker\routes\auth_routes.py', 'a', encoding='utf-8') as f:
    f.write('''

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
''')
print("Done part 3a")