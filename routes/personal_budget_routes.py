"""
routes/personal_budget_routes.py
----------------------------------
Flask Blueprint for the personal-budget module.

URL prefix: /pb

All endpoints return JSON { ok, ... }.
Auth: uses login_required / api_require_login from the host app's
      auth_service — the only coupling to bc_app.  When extracting
      to a standalone app, swap these two imports with your own auth.

Endpoints:
  Templates:
    GET    /pb/api/templates
    POST   /pb/api/templates
    PUT    /pb/api/templates/<id>
    DELETE /pb/api/templates/<id>

  Month view:
    GET    /pb/api/month/<YYYY-MM>
    POST   /pb/api/month/<YYYY-MM>/populate
    POST   /pb/api/month/<YYYY-MM>/copy-from/<src_month>
    POST   /pb/api/month/<YYYY-MM>/starting-balance

  Entries:
    POST   /pb/api/entries
    PUT    /pb/api/entries/<id>
    DELETE /pb/api/entries/<id>
    POST   /pb/api/entries/<id>/settle
    POST   /pb/api/entries/<id>/unsettle
"""

from __future__ import annotations

from datetime import date
from flask import Blueprint, jsonify, redirect, render_template, request, url_for

# ---------------------------------------------------------------------------
# Host-app integration points (swap these two when extracting):
# ---------------------------------------------------------------------------
from db import get_conn
from services.auth_service import api_require_login, auth_required_json, login_required, get_current_user_id

try:
    from utils import event_backup
except ImportError:
    def event_backup(reason: str, force: bool = False):
        pass

# ---------------------------------------------------------------------------
# The module's own service — no other bc_app imports
# ---------------------------------------------------------------------------
from services import personal_budget_service as svc

# ---------------------------------------------------------------------------
# Blueprint
# ---------------------------------------------------------------------------
personal_budget_bp = Blueprint(
    "personal_budget",
    __name__,
)

# ---------------------------------------------------------------------------
# Helper: auth gate reused in every endpoint
# ---------------------------------------------------------------------------

def _auth():
    """Return a 401 response if the user is not logged in, else None."""
    if not api_require_login():
        return auth_required_json()
    return None


def _get_adjacent_months(month_year: str) -> tuple[str, str]:
    try:
        y, m = map(int, month_year.split("-"))
        if m == 1:
            prev_m = f"{y-1:04d}-12"
        else:
            prev_m = f"{y:04d}-{m-1:02d}"
        if m == 12:
            next_m = f"{y+1:04d}-01"
        else:
            next_m = f"{y:04d}-{m+1:02d}"
        return prev_m, next_m
    except Exception:
        return "", ""


def _uid() -> int:
    """Get current user ID."""
    return get_current_user_id()


# ===========================================================================
# HTML Page Routes
# ===========================================================================

@personal_budget_bp.route("/dashboard", methods=["GET"])
@personal_budget_bp.route("", methods=["GET"])
@personal_budget_bp.route("/", methods=["GET"], endpoint="dashboard")
@personal_budget_bp.route("/", methods=["GET"], endpoint="dashboard_page")
@login_required
def dashboard():
    uid = _uid()
    month_year = request.args.get("month")
    if not month_year or not svc._validate_month(month_year)[0]:
        month_year = date.today().strftime("%Y-%m")

    prev_month, next_month = _get_adjacent_months(month_year)

    with get_conn() as conn:
        ok, msg, data = svc.get_month_data(conn, uid, month_year)
        templates = svc.get_templates(conn, uid, only_active=True)

    if not ok or not data:
        data = {
            "month_year": month_year,
            "starting_balance": None,
            "starting_amount": 0.0,
            "entries": [],
            "summary": {
                "total_in": 0.0, "total_out": 0.0, "net_estimated": 0.0,
                "settled_in": 0.0, "settled_out": 0.0, "expected_in": 0.0,
                "expected_out": 0.0, "projected_net": 0.0, "full_projected_net": 0.0,
                "entry_count": 0, "settled_count": 0, "expected_count": 0
            }
        }

    return render_template(
        "personal_budget/dashboard.html",
        title=f"Personal Budget – {month_year}",
        month_year=month_year,
        prev_month=prev_month,
        next_month=next_month,
        data=data,
        templates_count=len(templates),
    )


@personal_budget_bp.route("/templates", methods=["GET"], endpoint="templates")
@personal_budget_bp.route("/templates-page", methods=["GET"], endpoint="templates_page")
@login_required
def templates_page():
    uid = _uid()
    with get_conn() as conn:
        templates = svc.get_templates(conn, uid, only_active=False)
    return render_template(
        "personal_budget/templates.html",
        title="Recurring Budget Templates",
        templates=templates,
    )


@personal_budget_bp.route("/statements", methods=["GET"], endpoint="statements")
@personal_budget_bp.route("/statements-page", methods=["GET"], endpoint="statements_page")
@login_required
def statements_page():
    uid = _uid()
    with get_conn() as conn:
        statements = svc.get_bank_statements(conn, uid)
        categories = svc.get_bank_categories(conn, uid)
        analytics = svc.get_bank_analytics(conn, uid)
        templates = svc.get_templates(conn, uid, only_active=True)
    return render_template(
        "personal_budget/statements.html",
        title="Bank Statements & Analytics",
        statements=statements,
        categories=categories,
        analytics=analytics,
        templates_count=len(templates),
    )


@personal_budget_bp.route("/settings", methods=["GET"], endpoint="settings")
@login_required
def settings():
    return redirect(url_for("personal_budget.dashboard"))

@personal_budget_bp.route("/help", methods=["GET"], endpoint="help_page")
@login_required
def help_page():
    return render_template("personal_budget/help.html", title="Help & User Guide")


# ===========================================================================
# Templates
# ===========================================================================

@personal_budget_bp.route("/api/templates", methods=["GET"])
def api_list_templates():
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    only_active = request.args.get("active", "false").lower() == "true"
    with get_conn() as conn:
        templates = svc.get_templates(conn, uid, only_active=only_active)
    return jsonify({"ok": True, "templates": templates})


@personal_budget_bp.route("/api/templates", methods=["POST"])
def api_create_template():
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    data = request.get_json(force=True) or {}
    with get_conn() as conn:
        ok, msg, new_id = svc.create_template(conn, uid, data)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg, "id": new_id}), (201 if ok else 400)


@personal_budget_bp.route("/api/templates/<int:template_id>", methods=["PUT"])
def api_update_template(template_id: int):
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    data = request.get_json(force=True) or {}
    with get_conn() as conn:
        ok, msg = svc.update_template(conn, uid, template_id, data)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@personal_budget_bp.route("/api/templates/<int:template_id>", methods=["DELETE"])
def api_delete_template(template_id: int):
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg = svc.delete_template(conn, uid, template_id)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 404)


# ===========================================================================
# Month view
# ===========================================================================

@personal_budget_bp.route("/api/month/<month_year>", methods=["GET"])
def api_get_month(month_year: str):
    """
    Full month view:  entries + starting balance + computed summary.
    """
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg, data = svc.get_month_data(conn, uid, month_year)
    if not ok:
        return jsonify({"ok": False, "error": msg}), 400

    return jsonify({"ok": True, **data})


@personal_budget_bp.route("/api/month/<month_year>/populate", methods=["POST"])
def api_populate_month(month_year: str):
    """
    Auto-populate the month from active pb_templates.
    Idempotent — safe to call multiple times.
    """
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg, count = svc.populate_month_from_templates(conn, uid, month_year)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg, "added": count}), (200 if ok else 400)


@personal_budget_bp.route(
    "/api/month/<month_year>/copy-from/<src_month>", methods=["POST"]
)
def api_copy_month(month_year: str, src_month: str):
    """
    Copy all entries from src_month into month_year
    (reset to EXPECTED, actuals cleared).
    """
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg, count = svc.copy_month(conn, uid, src_month, month_year)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg, "added": count}), (200 if ok else 400)


@personal_budget_bp.route("/api/month/<month_year>/starting-balance", methods=["POST"])
def api_set_starting_balance(month_year: str):
    """
    Upsert the starting balance for a month.
    Body: { "starting_amount": <number>, "notes": <str|null> }
    """
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    body = request.get_json(force=True) or {}
    amount = body.get("starting_amount", 0)
    notes = body.get("notes")

    with get_conn() as conn:
        ok, msg = svc.set_starting_balance(conn, uid, month_year, amount, notes)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


# ===========================================================================
# Entries
# ===========================================================================

@personal_budget_bp.route("/api/entries", methods=["POST"])
def api_create_entry():
    """
    Create a single monthly entry.
    Body: { month_year, title, type, estimated_amount, category?, notes? }
    """
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    data = request.get_json(force=True) or {}
    with get_conn() as conn:
        ok, msg, new_id = svc.create_entry(conn, uid, data)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg, "id": new_id}), (201 if ok else 400)


@personal_budget_bp.route("/api/entries/<int:entry_id>", methods=["PUT"])
def api_update_entry(entry_id: int):
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    data = request.get_json(force=True) or {}
    with get_conn() as conn:
        ok, msg = svc.update_entry(conn, uid, entry_id, data)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@personal_budget_bp.route("/api/entries/<int:entry_id>", methods=["DELETE"])
def api_delete_entry(entry_id: int):
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg = svc.delete_entry(conn, uid, entry_id)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 404)


@personal_budget_bp.route("/api/entries/<int:entry_id>/settle", methods=["POST"])
def api_settle_entry(entry_id: int):
    """
    Settle an entry.
    Body: { "actual_amount": <number>, "transaction_date"?: "YYYY-MM-DD" }
    """
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    body = request.get_json(force=True) or {}
    actual = body.get("actual_amount")
    txn_date = body.get("transaction_date")

    if actual is None:
        return jsonify({"ok": False, "error": "actual_amount is required"}), 400

    with get_conn() as conn:
        ok, msg = svc.settle_entry(conn, uid, entry_id, actual, txn_date)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@personal_budget_bp.route("/api/entries/<int:entry_id>/unsettle", methods=["POST"])
def api_unsettle_entry(entry_id: int):
    """Revert a settled entry back to EXPECTED."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg = svc.unsettle_entry(conn, uid, entry_id)
        if ok:
            conn.commit()
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


# ===========================================================================
# Bank Statements API
# ===========================================================================

@personal_budget_bp.route("/api/statements/upload", methods=["POST"])
def api_upload_statement():
    """Upload a bank statement CSV for the current user."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    file = request.files.get("statement_file") or request.files.get("file")
    if not file or not file.filename:
        return jsonify({"ok": False, "error": "No file uploaded"}), 400

    bank_name = request.form.get("bank_name", "monzo")
    account_name = request.form.get("account_name", "")

    try:
        content_bytes = file.read()
        with get_conn() as conn:
            ok, msg, data = svc.import_bank_statement(
                conn,
                uid,
                file_content=content_bytes,
                filename=file.filename,
                bank_name=bank_name,
                account_name=account_name or None,
            )
            if ok:
                conn.commit()
                event_backup("pb:statement_import")
            return jsonify({"ok": ok, "message": msg, "data": data}), (200 if ok else 400)
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Upload processing failed: {str(exc)}"}), 500


@personal_budget_bp.route("/api/statements", methods=["GET"])
def api_list_statements():
    """List all uploaded statements for the current user."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        statements = svc.get_bank_statements(conn, uid)
    return jsonify({"ok": True, "statements": statements})


@personal_budget_bp.route("/api/statements/<int:statement_id>", methods=["DELETE"])
def api_delete_statement(statement_id: int):
    """Delete a bank statement and its transactions for the current user."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        ok, msg = svc.delete_bank_statement(conn, uid, statement_id)
        if ok:
            conn.commit()
            event_backup("pb:statement_delete")
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 404)


@personal_budget_bp.route("/api/bank-transactions", methods=["GET"])
def api_list_bank_transactions():
    """Query bank transactions with filters for the current user."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    statement_id = request.args.get("statement_id", type=int)
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    category = request.args.get("category")
    tx_flow = request.args.get("tx_flow")
    search = request.args.get("search")
    page = request.args.get("page", default=1, type=int)
    if page < 1:
        page = 1
    limit = request.args.get("limit", default=25, type=int)
    if limit < 1:
        limit = 25
    offset_arg = request.args.get("offset", type=int)
    offset = offset_arg if offset_arg is not None else ((page - 1) * limit)

    with get_conn() as conn:
        txs = svc.get_bank_transactions(
            conn,
            uid,
            statement_id=statement_id,
            start_date=start_date,
            end_date=end_date,
            category=category,
            tx_flow=tx_flow,
            search=search,
            limit=limit,
            offset=offset,
        )
        summary = svc.get_bank_transactions_summary(
            conn,
            uid,
            statement_id=statement_id,
            start_date=start_date,
            end_date=end_date,
            category=category,
            tx_flow=tx_flow,
            search=search,
        )

    total_count = summary["total_count"]
    total_pages = max(1, (total_count + limit - 1) // limit) if limit > 0 else 1

    return jsonify({
        "ok": True,
        "transactions": txs,
        "count": len(txs),
        "total_count": total_count,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "summary": summary,
    })


@personal_budget_bp.route("/api/bank-analytics", methods=["GET"])
def api_get_bank_analytics():
    """Get KPI summary and category breakdowns for the current user."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    statement_id = request.args.get("statement_id", type=int)
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    category = request.args.get("category")
    search = request.args.get("search")

    with get_conn() as conn:
        analytics = svc.get_bank_analytics(
            conn,
            uid,
            statement_id=statement_id,
            start_date=start_date,
            end_date=end_date,
            category=category,
            search=search,
        )
    return jsonify({"ok": True, "analytics": analytics})


@personal_budget_bp.route("/api/bank-categories", methods=["GET"])
def api_get_bank_categories():
    """Get list of distinct bank categories for the current user."""
    guard = _auth()
    if guard:
        return guard

    uid = _uid()
    with get_conn() as conn:
        categories = svc.get_bank_categories(conn, uid)
    return jsonify({"ok": True, "categories": categories})

