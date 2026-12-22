from __future__ import annotations

from functools import wraps
from flask import jsonify
from flask_login import current_user


def login_required(f):
    """Decorator to ensure a user is logged in before accessing a route."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            return auth_required_json()
        return f(*args, **kwargs)
    return decorated_function


def verify_password(password: str, password_hash: str) -> bool:
    from werkzeug.security import check_password_hash
    return check_password_hash(password_hash, password)


def hash_password(password: str) -> str:
    from werkzeug.security import generate_password_hash
    return generate_password_hash(password)


def auth_required_json():
    """Standardized JSON response for failed API authentication."""
    return jsonify({"ok": False, "error": "Authentication required."}), 401


def api_require_login() -> bool:
    """Non-aborting check for login status."""
    return bool(current_user.is_authenticated)


def role_rank(role: str) -> int:
    return {"viewer": 1, "editor": 2, "admin": 3}.get(role or "", 0)


def require_admin():
    from flask import abort
    if not getattr(current_user, "is_global_admin", False):
        abort(403, description="Admin access required.")


def get_current_user_id() -> int:
    """Get the current authenticated user's ID."""
    if current_user.is_authenticated:
        return current_user.id
    raise RuntimeError("No authenticated user")
