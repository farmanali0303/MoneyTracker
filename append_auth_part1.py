with open(r'i:\Git\AntiGravityApps\MoneyTracker\routes\auth_routes.py', 'a', encoding='utf-8') as f:
    f.write('''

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
''')
print("Done part 1")