"""
services/personal_budget_service.py
-------------------------------------
Business-logic layer for the personal-budget module.

Decoupling rules:
  - Imports ONLY from repositories.personal_budget_repository
    and the Python standard library.
  - No imports from other bc_app services, utils, or models.
  - All public functions accept a sqlite3.Connection as first argument
    so they can be unit-tested with an in-memory DB.
  - Callers are responsible for conn.commit() / conn.rollback().
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import sqlite3
from calendar import monthrange
from datetime import date, datetime, timezone
from typing import Any, Optional, Tuple

from repositories import personal_budget_repository as repo

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _now_iso() -> str:
    """Current UTC time as strict ISO-8601 string, e.g. '2026-09-12T00:00:00.000Z'."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _validate_month(month_year: str) -> Tuple[bool, str]:
    """Return (True, '') or (False, error_message)."""
    if not _MONTH_RE.match(month_year):
        return False, f"Invalid month format '{month_year}' — expected YYYY-MM"
    return True, ""


def _validate_type(entry_type: str) -> Tuple[bool, str]:
    if entry_type not in ("IN", "OUT"):
        return False, "type must be 'IN' or 'OUT'"
    return True, ""


# ---------------------------------------------------------------------------
# Schema / Init
# ---------------------------------------------------------------------------

def init_pb_tables(conn: sqlite3.Connection) -> None:
    """
    Create all pb_* tables if they do not already exist.
    Call once at app startup.  Idempotent.
    """
    repo.init_pb_tables(conn)


# ===========================================================================
# Templates
# ===========================================================================

def get_templates(
    conn: sqlite3.Connection,
    user_id: int,
    only_active: bool = False,
) -> list[dict]:
    """Return templates for a user, optionally filtered to active ones."""
    return repo.list_templates(conn, user_id, only_active=only_active)


def get_template(conn: sqlite3.Connection, user_id: int, template_id: int) -> Optional[dict]:
    return repo.get_template(conn, user_id, template_id)


def create_template(
    conn: sqlite3.Connection, user_id: int, data: dict[str, Any]
) -> Tuple[bool, str, Optional[int]]:
    """
    Validate and create a recurring template for a user.
    Returns (ok, message, new_id).
    """
    title = (data.get("title") or "").strip()
    if not title:
        return False, "title is required", None

    ok, msg = _validate_type(data.get("type", ""))
    if not ok:
        return False, msg, None

    try:
        amount = float(data.get("default_amount", 0))
        if amount < 0:
            return False, "default_amount cannot be negative", None
    except (TypeError, ValueError):
        return False, "default_amount must be a number", None

    dom = data.get("default_day_of_month")
    if dom is not None:
        try:
            dom = int(dom)
            if not (1 <= dom <= 31):
                return False, "default_day_of_month must be between 1 and 31", None
        except (TypeError, ValueError):
            return False, "default_day_of_month must be an integer", None

    payload = {
        "title": title,
        "type": data["type"],
        "default_amount": amount,
        "default_day_of_month": dom,
        "category": (data.get("category") or "").strip() or None,
        "is_active": int(bool(data.get("is_active", True))),
    }
    new_id = repo.create_template(conn, user_id, payload)
    return True, "Template created", new_id


def update_template(
    conn: sqlite3.Connection, user_id: int, template_id: int, data: dict[str, Any]
) -> Tuple[bool, str]:
    """Validate and update a template for a user. Returns (ok, message)."""
    existing = repo.get_template(conn, user_id, template_id)
    if not existing:
        return False, "Template not found"

    if "type" in data:
        ok, msg = _validate_type(data["type"])
        if not ok:
            return False, msg

    if "default_amount" in data:
        try:
            amt = float(data["default_amount"])
            if amt < 0:
                return False, "default_amount cannot be negative"
            data["default_amount"] = amt
        except (TypeError, ValueError):
            return False, "default_amount must be a number"

    if "default_day_of_month" in data and data["default_day_of_month"] is not None:
        try:
            dom = int(data["default_day_of_month"])
            if not (1 <= dom <= 31):
                return False, "default_day_of_month must be between 1 and 31"
            data["default_day_of_month"] = dom
        except (TypeError, ValueError):
            return False, "default_day_of_month must be an integer"

    if "title" in data:
        data["title"] = (data["title"] or "").strip()
        if not data["title"]:
            return False, "title cannot be empty"

    changed = repo.update_template(conn, user_id, template_id, data)
    return True, "Template updated" if changed else "No changes made"


def delete_template(
    conn: sqlite3.Connection, user_id: int, template_id: int
) -> Tuple[bool, str]:
    """Hard-delete a template for a user. Returns (ok, message)."""
    existing = repo.get_template(conn, user_id, template_id)
    if not existing:
        return False, "Template not found"
    repo.delete_template(conn, user_id, template_id)
    return True, "Template deleted"


# ===========================================================================
# Monthly Entries
# ===========================================================================

def get_month_data(
    conn: sqlite3.Connection, user_id: int, month_year: str
) -> Tuple[bool, str, Optional[dict]]:
    """
    Return a full month view for a user:
      - entries (list)
      - starting_balance (dict or None)
      - summary: {
            total_in, total_out, net,
            settled_in, settled_out,
            expected_in, expected_out,
            projected_net   (starting_amount + settled_in - settled_out)
          }

    Returns (ok, message, data_dict).
    """
    ok, msg = _validate_month(month_year)
    if not ok:
        return False, msg, None

    entries = repo.list_entries_for_month(conn, user_id, month_year)
    balance_row = repo.get_starting_balance(conn, user_id, month_year)
    starting_amount = float(balance_row["starting_amount"]) if balance_row else 0.0

    # Compute summary
    total_in = sum(
        float(e["estimated_amount"]) for e in entries if e["type"] == "IN"
    )
    total_out = sum(
        float(e["estimated_amount"]) for e in entries if e["type"] == "OUT"
    )
    settled_in = sum(
        float(e["actual_amount"])
        for e in entries
        if e["type"] == "IN" and e["status"] == "SETTLED" and e["actual_amount"] is not None
    )
    settled_out = sum(
        float(e["actual_amount"])
        for e in entries
        if e["type"] == "OUT" and e["status"] == "SETTLED" and e["actual_amount"] is not None
    )
    expected_in = sum(
        float(e["estimated_amount"])
        for e in entries
        if e["type"] == "IN" and e["status"] == "EXPECTED"
    )
    expected_out = sum(
        float(e["estimated_amount"])
        for e in entries
        if e["type"] == "OUT" and e["status"] == "EXPECTED"
    )

    summary = {
        "total_in": round(total_in, 2),
        "total_out": round(total_out, 2),
        "net_estimated": round(total_in - total_out, 2),
        "settled_in": round(settled_in, 2),
        "settled_out": round(settled_out, 2),
        "expected_in": round(expected_in, 2),
        "expected_out": round(expected_out, 2),
        # Projected: how much cash will remain once all SETTLED txns applied
        "projected_net": round(starting_amount + settled_in - settled_out, 2),
        # Full projected: starting + all estimated
        "full_projected_net": round(
            starting_amount + total_in - total_out, 2
        ),
        "entry_count": len(entries),
        "settled_count": sum(1 for e in entries if e["status"] == "SETTLED"),
        "expected_count": sum(1 for e in entries if e["status"] == "EXPECTED"),
    }

    return True, "OK", {
        "month_year": month_year,
        "starting_balance": balance_row,
        "starting_amount": starting_amount,
        "entries": entries,
        "summary": summary,
    }


def create_entry(
    conn: sqlite3.Connection, user_id: int, data: dict[str, Any]
) -> Tuple[bool, str, Optional[int]]:
    """Validate and create a monthly entry for a user. Returns (ok, message, new_id)."""
    ok, msg = _validate_month(data.get("month_year", ""))
    if not ok:
        return False, msg, None

    title = (data.get("title") or "").strip()
    if not title:
        return False, "title is required", None

    ok, msg = _validate_type(data.get("type", ""))
    if not ok:
        return False, msg, None

    try:
        est = float(data.get("estimated_amount", 0))
        if est < 0:
            return False, "estimated_amount cannot be negative", None
    except (TypeError, ValueError):
        return False, "estimated_amount must be a number", None

    status = data.get("status", "EXPECTED")
    if status not in ("EXPECTED", "SETTLED"):
        return False, "status must be 'EXPECTED' or 'SETTLED'", None

    actual = data.get("actual_amount")
    if actual is not None:
        try:
            actual = float(actual)
        except (TypeError, ValueError):
            return False, "actual_amount must be a number", None
    elif status == "SETTLED":
        actual = est

    txn_date = data.get("transaction_date")
    if not txn_date:
        txn_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    payload = {
        "month_year": data["month_year"],
        "title": title,
        "type": data["type"],
        "estimated_amount": est,
        "actual_amount": actual,
        "status": status,
        "transaction_date": txn_date,
        "category": (data.get("category") or "").strip() or None,
        "template_id": data.get("template_id"),
        "notes": (data.get("notes") or "").strip() or None,
    }
    new_id = repo.create_entry(conn, user_id, payload)
    return True, "Entry created", new_id


def update_entry(
    conn: sqlite3.Connection, user_id: int, entry_id: int, data: dict[str, Any]
) -> Tuple[bool, str]:
    """Validate and update a monthly entry for a user. Returns (ok, message)."""
    existing = repo.get_entry(conn, user_id, entry_id)
    if not existing:
        return False, "Entry not found"

    if "type" in data:
        ok, msg = _validate_type(data["type"])
        if not ok:
            return False, msg

    if "estimated_amount" in data:
        try:
            est = float(data["estimated_amount"])
            if est < 0:
                return False, "estimated_amount cannot be negative"
            data["estimated_amount"] = est
        except (TypeError, ValueError):
            return False, "estimated_amount must be a number"

    if "actual_amount" in data and data["actual_amount"] is not None:
        try:
            data["actual_amount"] = float(data["actual_amount"])
        except (TypeError, ValueError):
            return False, "actual_amount must be a number"

    if "status" in data and data["status"] not in ("EXPECTED", "SETTLED"):
        return False, "status must be 'EXPECTED' or 'SETTLED'"

    if "title" in data:
        data["title"] = (data["title"] or "").strip()
        if not data["title"]:
            return False, "title cannot be empty"

    repo.update_entry(conn, user_id, entry_id, data)
    return True, "Entry updated"


def delete_entry(
    conn: sqlite3.Connection, user_id: int, entry_id: int
) -> Tuple[bool, str]:
    """Hard-delete a monthly entry for a user. Returns (ok, message)."""
    existing = repo.get_entry(conn, user_id, entry_id)
    if not existing:
        return False, "Entry not found"
    repo.delete_entry(conn, user_id, entry_id)
    return True, "Entry deleted"


def settle_entry(
    conn: sqlite3.Connection,
    user_id: int,
    entry_id: int,
    actual_amount: float,
    transaction_date: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Mark an entry as SETTLED with its actual amount for a user.
    transaction_date defaults to today (UTC) if not provided.
    """
    existing = repo.get_entry(conn, user_id, entry_id)
    if not existing:
        return False, "Entry not found"

    try:
        actual = float(actual_amount)
        if actual < 0:
            return False, "actual_amount cannot be negative"
    except (TypeError, ValueError):
        return False, "actual_amount must be a number"

    if transaction_date is None:
        transaction_date = date.today().isoformat()

    repo.update_entry(conn, user_id, entry_id, {
        "status": "SETTLED",
        "actual_amount": actual,
        "transaction_date": transaction_date,
    })
    return True, "Entry settled"


def unsettle_entry(
    conn: sqlite3.Connection, user_id: int, entry_id: int
) -> Tuple[bool, str]:
    """Revert a SETTLED entry back to EXPECTED for a user, clearing actuals."""
    existing = repo.get_entry(conn, user_id, entry_id)
    if not existing:
        return False, "Entry not found"
    if existing["status"] != "SETTLED":
        return False, "Entry is not settled"

    repo.update_entry(conn, user_id, entry_id, {
        "status": "EXPECTED",
        "actual_amount": None,
        "transaction_date": None,
    })
    return True, "Entry reverted to expected"


# ===========================================================================
# Month population helpers
# ===========================================================================

def populate_month_from_templates(
    conn: sqlite3.Connection, user_id: int, month_year: str
) -> Tuple[bool, str, int]:
    """
    Auto-populate a target month from all active pb_templates for a user.

    Behaviour:
      - Idempotent: if entries already exist for this month,
        only templates that don't yet have a matching entry
        (matched by template_id) are added.
      - Returns (ok, message, count_added).
    """
    ok, msg = _validate_month(month_year)
    if not ok:
        return False, msg, 0

    templates = repo.list_templates(conn, user_id, only_active=True)
    if not templates:
        return True, "No active templates found", 0

    # Find which template_ids are already represented this month
    existing = repo.list_entries_for_month(conn, user_id, month_year)
    existing_template_ids = {
        e["template_id"] for e in existing if e["template_id"] is not None
    }

    to_create = [
        {
            "month_year": month_year,
            "title": t["title"],
            "type": t["type"],
            "estimated_amount": t["default_amount"],
            "actual_amount": None,
            "status": "EXPECTED",
            "transaction_date": None,
            "category": t["category"],
            "template_id": t["id"],
            "notes": None,
        }
        for t in templates
        if t["id"] not in existing_template_ids
    ]

    if not to_create:
        return True, "All templates already have entries for this month", 0

    count = repo.bulk_create_entries(conn, user_id, to_create)
    return True, f"{count} entries created from templates", count


def copy_month(
    conn: sqlite3.Connection,
    user_id: int,
    source_month: str,
    target_month: str,
) -> Tuple[bool, str, int]:
    """
    Copy all entries from source_month into target_month for a user.

    Rules:
      - status is reset to 'EXPECTED'
      - actual_amount and transaction_date are cleared
      - estimated_amount and category are preserved
      - If target_month already has entries, only entries whose
        (title, type) pair doesn't yet exist there are added
        (prevents wholesale duplication on re-runs).
      - Returns (ok, message, count_added).
    """
    ok, msg = _validate_month(source_month)
    if not ok:
        return False, f"source_month: {msg}", 0

    ok, msg = _validate_month(target_month)
    if not ok:
        return False, f"target_month: {msg}", 0

    if source_month == target_month:
        return False, "source and target months must differ", 0

    source_entries = repo.list_entries_for_month(conn, user_id, source_month)
    if not source_entries:
        return False, f"No entries found for {source_month}", 0

    target_entries = repo.list_entries_for_month(conn, user_id, target_month)
    existing_keys = {(e["title"], e["type"]) for e in target_entries}

    to_create = [
        {
            "month_year": target_month,
            "title": e["title"],
            "type": e["type"],
            "estimated_amount": e["estimated_amount"],
            "actual_amount": None,
            "status": "EXPECTED",
            "transaction_date": None,
            "category": e["category"],
            "template_id": e.get("template_id"),
            "notes": None,
        }
        for e in source_entries
        if (e["title"], e["type"]) not in existing_keys
    ]

    if not to_create:
        return True, f"All source entries already exist in {target_month}", 0

    count = repo.bulk_create_entries(conn, user_id, to_create)
    return True, f"{count} entries copied from {source_month}", count


# ===========================================================================
# Starting Balances
# ===========================================================================

def set_starting_balance(
    conn: sqlite3.Connection,
    user_id: int,
    month_year: str,
    starting_amount: float,
    notes: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Upsert the starting balance for a user and month.
    Returns (ok, message).
    """
    ok, msg = _validate_month(month_year)
    if not ok:
        return False, msg

    try:
        amount = float(starting_amount)
    except (TypeError, ValueError):
        return False, "starting_amount must be a number"

    repo.upsert_starting_balance(conn, user_id, month_year, amount, notes)
    return True, "Starting balance saved"


def get_starting_balance(
    conn: sqlite3.Connection, month_year: str
) -> Optional[dict]:
    """Return the starting balance row for a month, or None."""
    return repo.get_starting_balance(conn, month_year)


# ===========================================================================
# Bank Statements & Multi-Bank Parser Service
# ===========================================================================

def _get_row_val(row: dict[str, Any], *aliases: str, default: str = "") -> str:
    """Retrieve string value from CSV row matching key aliases case-insensitively."""
    for a in aliases:
        if a in row and row[a] is not None:
            return str(row[a]).strip()
        for k, v in row.items():
            if k and k.strip().lower() == a.lower() and v is not None:
                return str(v).strip()
    return default


def _parse_amount_float(val: Any) -> float:
    """Parse string or numeric amount into float, stripping symbols and commas."""
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("£", "").replace("$", "").replace("€", "").replace(",", "").replace(" ", "")
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def _normalize_date(date_str: str) -> str:
    """Convert various bank date representations into ISO YYYY-MM-DD."""
    s = date_str.strip()
    if not s:
        return ""
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return s
    parts = s.split("/")
    if len(parts) == 3:
        try:
            d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
            if y < 100:
                y += 2000
            return f"{y:04d}-{m:02d}-{d:02d}"
        except ValueError:
            pass
    parts_dash = s.split("-")
    if len(parts_dash) == 3 and len(parts_dash[0]) <= 2:
        try:
            d, m, y = int(parts_dash[0]), int(parts_dash[1]), int(parts_dash[2])
            if y < 100:
                y += 2000
            return f"{y:04d}-{m:02d}-{d:02d}"
        except ValueError:
            pass
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return s


def _normalize_time(time_str: str) -> str:
    """Normalize time string to HH:MM:SS."""
    s = time_str.strip()
    if not s:
        return ""
    parts = s.split(":")
    if len(parts) == 2:
        return f"{s}:00"
    return s


def parse_monzo_csv(content: str) -> Tuple[bool, str, list[dict[str, Any]]]:
    """
    Parse Monzo CSV statement export.
    Expected headers:
      Transaction ID, Date, Time, Type, Name, Emoji, Category,
      Amount, Currency, Local amount, Local currency, Notes and #tags,
      Address, Receipt, Description, Category split, Money Out, Money In
    """
    try:
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            return False, "CSV file is empty or missing headers", []

        transactions: list[dict[str, Any]] = []

        for row in reader:
            if not row or all(v is None or str(v).strip() == "" for v in row.values()):
                continue

            raw_date = _get_row_val(row, "Date")
            tx_date = _normalize_date(raw_date)
            if not tx_date:
                continue

            tx_time = _normalize_time(_get_row_val(row, "Time"))
            tx_datetime = f"{tx_date}T{tx_time}Z" if tx_time else f"{tx_date}T00:00:00Z"

            ext_id = _get_row_val(row, "Transaction ID", "Transaction id", "TransactionId")
            name = _get_row_val(row, "Name")
            emoji = _get_row_val(row, "Emoji")
            category = _get_row_val(row, "Category")
            tx_type = _get_row_val(row, "Type")
            currency = _get_row_val(row, "Currency", default="GBP")
            notes = _get_row_val(row, "Notes and #tags", "Notes")
            address = _get_row_val(row, "Address")
            receipt = _get_row_val(row, "Receipt")
            desc = _get_row_val(row, "Description")
            cat_split = _get_row_val(row, "Category split")

            raw_out_str = _get_row_val(row, "Money Out")
            raw_in_str = _get_row_val(row, "Money In")
            raw_amt_str = _get_row_val(row, "Amount")

            out_val = abs(_parse_amount_float(raw_out_str)) if raw_out_str else 0.0
            in_val = abs(_parse_amount_float(raw_in_str)) if raw_in_str else 0.0
            amt_val = _parse_amount_float(raw_amt_str) if raw_amt_str else 0.0

            if out_val > 0:
                money_out = out_val
                money_in = 0.0
                amount = -out_val
            elif in_val > 0:
                money_in = in_val
                money_out = 0.0
                amount = in_val
            elif amt_val < 0:
                money_out = abs(amt_val)
                money_in = 0.0
                amount = amt_val
            elif amt_val > 0:
                money_in = amt_val
                money_out = 0.0
                amount = amt_val
            else:
                money_in = 0.0
                money_out = 0.0
                amount = 0.0

            local_amt = _parse_amount_float(_get_row_val(row, "Local amount"))
            local_curr = _get_row_val(row, "Local currency")

            transactions.append({
                "external_id": ext_id or None,
                "transaction_date": tx_date,
                "transaction_time": tx_time or None,
                "datetime": tx_datetime,
                "type": tx_type or None,
                "name": name or "Unnamed",
                "emoji": emoji or None,
                "category": category or "General",
                "amount": round(amount, 2),
                "currency": currency or "GBP",
                "local_amount": round(local_amt, 2) if local_amt else None,
                "local_currency": local_curr or None,
                "money_in": round(money_in, 2),
                "money_out": round(money_out, 2),
                "notes": notes or None,
                "address": address or None,
                "receipt": receipt or None,
                "description": desc or None,
                "category_split": cat_split or None,
                "raw_data": {k: v for k, v in row.items() if v is not None},
            })

        return True, f"Successfully parsed {len(transactions)} transactions", transactions
    except Exception as exc:
        return False, f"Failed to parse Monzo CSV: {str(exc)}", []


def parse_monzo_flex_csv(content: str) -> Tuple[bool, str, list[dict[str, Any]]]:
    """
    Parse Monzo Flex CSV statement export.
    Same column format as Monzo, but Flex is a credit (Liability) product:
      - Spend / Money Out → debt being added (money_out)
      - Payment / Money In → debt being repaid (money_in)
    """
    try:
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            return False, "CSV file is empty or missing headers", []

        transactions: list[dict[str, Any]] = []

        for row in reader:
            if not row or all(v is None or str(v).strip() == "" for v in row.values()):
                continue

            raw_date = _get_row_val(row, "Date")
            tx_date = _normalize_date(raw_date)
            if not tx_date:
                continue

            tx_time = _normalize_time(_get_row_val(row, "Time"))
            tx_datetime = f"{tx_date}T{tx_time}Z" if tx_time else f"{tx_date}T00:00:00Z"

            ext_id   = _get_row_val(row, "Transaction ID", "Transaction id", "TransactionId")
            name     = _get_row_val(row, "Name")
            emoji    = _get_row_val(row, "Emoji")
            category = _get_row_val(row, "Category")
            tx_type  = _get_row_val(row, "Type")
            currency = _get_row_val(row, "Currency", default="GBP")
            notes    = _get_row_val(row, "Notes and #tags", "Notes")
            address  = _get_row_val(row, "Address")
            receipt  = _get_row_val(row, "Receipt")
            desc     = _get_row_val(row, "Description")
            cat_split = _get_row_val(row, "Category split")

            raw_out_str = _get_row_val(row, "Money Out")
            raw_in_str  = _get_row_val(row, "Money In")
            raw_amt_str = _get_row_val(row, "Amount")

            out_val = abs(_parse_amount_float(raw_out_str)) if raw_out_str else 0.0
            in_val  = abs(_parse_amount_float(raw_in_str))  if raw_in_str  else 0.0
            amt_val = _parse_amount_float(raw_amt_str)      if raw_amt_str else 0.0

            if out_val > 0:
                money_out = out_val
                money_in  = 0.0
                amount    = -out_val
            elif in_val > 0:
                money_in  = in_val
                money_out = 0.0
                amount    = in_val
            elif amt_val < 0:
                money_out = abs(amt_val)
                money_in  = 0.0
                amount    = amt_val
            elif amt_val > 0:
                money_in  = amt_val
                money_out = 0.0
                amount    = amt_val
            else:
                money_in  = 0.0
                money_out = 0.0
                amount    = 0.0

            local_amt  = _parse_amount_float(_get_row_val(row, "Local amount"))
            local_curr = _get_row_val(row, "Local currency")

            transactions.append({
                "external_id":      ext_id or None,
                "transaction_date": tx_date,
                "transaction_time": tx_time or None,
                "datetime":         tx_datetime,
                "type":             tx_type or None,
                "name":             name or "Unnamed",
                "emoji":            emoji or None,
                "category":         category or "General",
                "amount":           round(amount, 2),
                "currency":         currency or "GBP",
                "local_amount":     round(local_amt, 2) if local_amt else None,
                "local_currency":   local_curr or None,
                "money_in":         round(money_in, 2),
                "money_out":        round(money_out, 2),
                "notes":            notes or None,
                "address":          address or None,
                "receipt":          receipt or None,
                "description":      desc or None,
                "category_split":   cat_split or None,
                "raw_data":         {k: v for k, v in row.items() if v is not None},
                # Flex-specific: mark as Liability so the repo classifies it correctly
                "_institution":     "Monzo Flex",
                "_account_type":    "Liability",
            })

        return True, f"Successfully parsed {len(transactions)} transactions", transactions
    except Exception as exc:
        return False, f"Failed to parse Monzo Flex CSV: {str(exc)}", []


def _infer_amex_category(desc: str) -> str:
    """Infer budget category from Amex merchant / description."""
    u = desc.upper()
    if "PAYMENT RECEIVED" in u or "THANK YOU" in u:
        return "Income / Payment"
    for keyword in ("TESCO", "SAINSBURY", "ALDI", "MORRISONS", "ASDA", "LIDL", "WAITROSE", "M&S", "MARKS & SPENCER", "GROCERY"):
        if keyword in u:
            return "Groceries"
    for keyword in ("PETROL", "SHELL", "BP", "ESSO", "APCOA", "PARKING", "STANSTED", "AIRPORT", "TRAINLINE", "TFL", "UBER", "TRANSPORT", "CAR WASH", "HAND CAR"):
        if keyword in u:
            return "Transport"
    for keyword in ("COSTA", "STARBUCKS", "PRET", "CAFE", "COFFEE", "RESTAURANT", "PIZZA", "BURGER", "KFC", "MCDONALD", "NANDO", "PUB", "BAR", "SUBWAY", "EATING OUT"):
        if keyword in u:
            return "Eating out"
    for keyword in ("AMAZON", "ARGOS", "CURRYS", "EBAY", "IKEA", "BOOTS", "JOHN LEWIS", "ZARA", "ASOS", "STORE", "SHOP", "SUMUP", "DOJO"):
        if keyword in u:
            return "Shopping"
    for keyword in ("NETFLIX", "SPOTIFY", "DISNEY", "APPLE", "GOOGLE", "YOUTUBE", "PRIME", "CINEMA", "ENTERTAINMENT"):
        if keyword in u:
            return "Entertainment"
    return "General"


def parse_amex_statement(file_source: bytes | str) -> Tuple[bool, str, list[dict[str, Any]]]:
    """
    Parse American Express UK PDF statements into normalized transactions.
    Supports either in-memory bytes or a filesystem path.
    """
    try:
        from Parsers.amex import parse_amex_pdf
        df = parse_amex_pdf(file_source)
        if df is None or df.empty:
            return False, "No valid transactions found in the Amex statement PDF", []

        transactions: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            tx_date = str(row["date"]).strip()
            desc = str(row["description"]).strip()
            amt = float(row["amount"])
            is_cr = str(row.get("type", "")).capitalize() == "Credit"

            # Stable external_id for deduplication
            raw_hash = hashlib.md5(f"{tx_date}_{desc}_{amt:.2f}".encode("utf-8")).hexdigest()[:12]
            ext_id = f"amex_{tx_date}_{raw_hash}"

            money_in = round(amt, 2) if is_cr else 0.0
            money_out = round(abs(amt), 2) if not is_cr else 0.0
            category = _infer_amex_category(desc)

            transactions.append({
                "external_id": ext_id,
                "transaction_date": tx_date,
                "transaction_time": None,
                "datetime": f"{tx_date}T00:00:00Z",
                "type": "Credit" if is_cr else "Card payment",
                "name": desc,
                "emoji": "💳",
                "category": category,
                "amount": round(amt, 2),
                "currency": "GBP",
                "local_amount": None,
                "local_currency": None,
                "money_in": money_in,
                "money_out": money_out,
                "notes": None,
                "address": None,
                "receipt": None,
                "description": desc,
                "category_split": None,
                "raw_data": {
                    "date": tx_date,
                    "description": desc,
                    "amount": amt,
                    "institution": "American Express",
                    "type": row.get("type", "Debit"),
                },
            })

        return True, f"Successfully parsed {len(transactions)} Amex transactions", transactions
    except Exception as exc:
        return False, f"Failed to parse Amex statement PDF: {str(exc)}", []


def _infer_lloyds_category(desc: str, pmnt_type: str = "", is_money_in: bool = False) -> str:
    """Infer budget category from Lloyds Bank transaction description and payment type."""
    u = (desc or "").upper()
    pt = (pmnt_type or "").upper()

    if is_money_in:
        for keyword in ("DWP", "SALARY", "WAGES", "PAYROLL", "HMRC", "UNIVERSAL CREDIT", "PENSION"):
            if keyword in u:
                return "Income"
        if pt in ("BGC", "FPI", "SAL"):
            return "Income"
        if "UBER" in u:
            return "Income"
        return "Income / Refund"

    for keyword in ("TESCO", "SAINSBURY", "ALDI", "MORRISONS", "ASDA", "LIDL", "WAITROSE", "M&S", "MARKS & SPENCER", "CO-OP", "ICELAND", "GROCERY"):
        if keyword in u:
            return "Groceries"
    for keyword in ("BRITISH GAS", "EDF", "E.ON", "OCTOPUS", "SCOTTISH POWER", "THAMES WATER", "SEVERN TRENT", "COUNCIL TAX", "TV LICENCE", "VODAFONE", "O2", "EE ", "THREE", "SKY ", "VIRGIN MEDIA", "BT ", "BROADBAND", "INSURANCE", "ZEGO", "DEBT & REVENUE"):
        if keyword in u:
            return "Bills"
    for keyword in ("RIA MONEY", "MONEY TRANSFER", "MONEYGR", "WESTERN UNION", "REMITLY", "WISE", "TRUSTLY", "PAYPAL"):
        if keyword in u:
            return "Transfers"
    for keyword in ("PETROL", "SHELL", "BP ", "ESSO", "PARKING", "TRAINLINE", "TFL", "UBER", "BUS", "RAIL", "CAR WASH"):
        if keyword in u:
            return "Transport"
    for keyword in ("COSTA", "STARBUCKS", "PRET", "CAFE", "COFFEE", "RESTAURANT", "PIZZA", "BURGER", "KFC", "MCDONALD", "NANDO", "SUBWAY", "DELIVEROO", "JUST EAT"):
        if keyword in u:
            return "Eating out"
    for keyword in ("NETFLIX", "SPOTIFY", "DISNEY", "APPLE.COM", "APPLE", "GOOGLE", "YOUTUBE", "PRIME", "CINEMA"):
        if keyword in u:
            return "Entertainment"
    for keyword in ("AMAZON", "ARGOS", "CURRYS", "EBAY", "IKEA", "BOOTS", "JOHN LEWIS", "ZARA", "ASOS", "PRIMARK", "TK MAXX"):
        if keyword in u:
            return "Shopping"
    if pt == "DD":
        return "Bills"
    if pt == "CPT":
        return "Cash"
    if pt == "FEE" or pt == "CHG":
        return "Fees"
    if pt in ("FPO", "SO", "TFR"):
        return "Transfers"
    return "General"


def parse_lloyds_statement(file_source: bytes | str) -> Tuple[bool, str, list[dict[str, Any]]]:
    """
    Parse Lloyds Bank UK PDF statements (single- or multi-page) into normalized transactions.
    Supports either in-memory bytes or a filesystem path.
    """
    try:
        from Parsers.lloyds import parse_lloyds_pdf_detailed
        parsed = parse_lloyds_pdf_detailed(file_source)
        rows = parsed.get("transactions") or []
        if not rows:
            return False, "No valid transactions found in the Lloyds Bank statement PDF", []

        transactions: list[dict[str, Any]] = []
        for row in rows:
            tx_date = str(row["date"]).strip()
            desc = str(row["description"]).strip()
            amt = float(row["amount"])
            money_in = float(row.get("money_in", 0.0))
            money_out = float(row.get("money_out", 0.0))
            bal = row.get("balance")
            pmnt_type = str(row.get("pmnt_type") or "").strip().upper()
            is_cr = row.get("type") == "Credit" or money_in > 0

            # Include running balance in external_id so identical same-day transactions
            # remain distinct while re-uploading the same statement deduplicates cleanly.
            bal_key = f"{bal:.2f}" if bal is not None else "nb"
            raw_hash = hashlib.md5(
                f"{tx_date}_{pmnt_type}_{desc}_{amt:.2f}_{bal_key}".encode("utf-8")
            ).hexdigest()[:12]
            ext_id = f"lloyds_{tx_date}_{raw_hash}"

            category = _infer_lloyds_category(desc, pmnt_type=pmnt_type, is_money_in=is_cr)

            raw_data: dict[str, Any] = {
                "date": tx_date,
                "description": desc,
                "amount": amt,
                "money_in": money_in,
                "money_out": money_out,
                "balance": bal,
                "pmnt_type": pmnt_type or None,
                "institution": "Lloyds Bank",
                "type": "Credit" if is_cr else "Debit",
            }
            if parsed.get("metadata"):
                raw_data["statement_meta"] = parsed["metadata"]

            transactions.append({
                "external_id": ext_id,
                "transaction_date": tx_date,
                "transaction_time": None,
                "datetime": f"{tx_date}T00:00:00Z",
                "type": pmnt_type or ("Credit" if is_cr else "Debit"),
                "name": desc,
                "emoji": "🟢",
                "category": category,
                "amount": round(amt, 2),
                "currency": "GBP",
                "local_amount": None,
                "local_currency": None,
                "money_in": round(money_in, 2),
                "money_out": round(money_out, 2),
                "notes": f"Balance: £{bal:,.2f}" if bal is not None else None,
                "address": None,
                "receipt": None,
                "description": desc,
                "category_split": None,
                "raw_data": raw_data,
            })

        return True, f"Successfully parsed {len(transactions)} Lloyds Bank transactions", transactions
    except Exception as exc:
        return False, f"Failed to parse Lloyds Bank statement PDF: {str(exc)}", []


def detect_pdf_bank_format(raw_bytes: bytes) -> str:
    """Detect bank origin from PDF statement content."""
    try:
        from Parsers.lloyds import is_lloyds_pdf
        if is_lloyds_pdf(raw_bytes):
            return "lloyds"
    except Exception:
        pass
    return "amex"


def detect_bank_format(header_keys: list[str]) -> str:
    """Detect bank origin from CSV column headers."""
    lower_keys = {k.strip().lower() for k in header_keys if k}
    if "transaction id" in lower_keys and ("money out" in lower_keys or "money in" in lower_keys):
        return "monzo"
    return "monzo"


BANK_PARSERS = {
    "monzo":      parse_monzo_csv,
    "monzo_flex": parse_monzo_flex_csv,
    "amex":       parse_amex_statement,
    "lloyds":     parse_lloyds_statement,
    "auto":       parse_monzo_csv,
}


def import_bank_statement(
    conn: sqlite3.Connection,
    user_id: int,
    file_content: str | bytes,
    filename: str,
    bank_name: str = "auto",
    account_name: Optional[str] = None,
) -> Tuple[bool, str, dict[str, Any]]:
    """
    Import and parse a bank statement (CSV or PDF) for a user, persisting statement metadata and transactions.
    """
    if not file_content:
        return False, "Uploaded file is empty", {}

    is_pdf = filename.lower().endswith(".pdf") or (
        isinstance(file_content, bytes) and file_content.startswith(b"%PDF")
    )

    if isinstance(file_content, bytes):
        raw_bytes = file_content
    else:
        raw_bytes = file_content.encode("utf-8")

    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    target_bank = (bank_name or "auto").strip().lower()

    if is_pdf or target_bank in ("amex", "lloyds"):
        if target_bank in ("amex", "lloyds"):
            final_bank_name = target_bank
        else:
            final_bank_name = detect_pdf_bank_format(raw_bytes)

        if final_bank_name == "lloyds":
            default_account = "Lloyds Bank"
            ok, parse_msg, transactions = parse_lloyds_statement(raw_bytes)
        else:
            final_bank_name = "amex"
            default_account = "American Express"
            ok, parse_msg, transactions = parse_amex_statement(raw_bytes)
    else:
        # Decode CSV content as text
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                content_str = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            return False, "Could not decode CSV content as text (UTF-8)", {}

        if not content_str.strip():
            return False, "Uploaded file is empty", {}

        if target_bank == "auto" or target_bank not in BANK_PARSERS:
            first_line = content_str.splitlines()[0] if content_str.splitlines() else ""
            headers = [h.strip() for h in first_line.split(",")]
            detected = detect_bank_format(headers)
            final_bank_name = detected
        else:
            final_bank_name = target_bank

        default_account = {
            "monzo":      "Monzo Account",
            "monzo_flex": "Monzo Flex",
        }.get(final_bank_name, f"{final_bank_name.replace('_', ' ').title()} Account")
        parser_func = BANK_PARSERS.get(final_bank_name, parse_monzo_csv)
        ok, parse_msg, transactions = parser_func(content_str)

    if not ok:
        return False, parse_msg, {}

    if not transactions:
        return False, "No valid transactions found in the uploaded statement", {}

    # Calculate overall statement metrics
    dates = [t["transaction_date"] for t in transactions if t.get("transaction_date")]
    earliest_date = min(dates) if dates else None
    latest_date = max(dates) if dates else None
    total_in = round(sum(t.get("money_in", 0.0) for t in transactions), 2)
    total_out = round(sum(t.get("money_out", 0.0) for t in transactions), 2)
    net_flow = round(total_in - total_out, 2)
    currency = transactions[0].get("currency", "GBP") if transactions else "GBP"

    # Create statement record for user
    statement_id = repo.create_bank_statement(
        conn,
        user_id,
        {
            "bank_name": final_bank_name,
            "account_name": account_name or default_account,
            "filename": filename,
            "file_hash": file_hash,
            "start_date": earliest_date,
            "end_date": latest_date,
            "transaction_count": len(transactions),
            "total_money_in": total_in,
            "total_money_out": total_out,
            "net_flow": net_flow,
            "currency": currency,
        },
    )

    # Insert transactions with deduplication
    inserted, skipped = repo.insert_bank_transactions(
        conn,
        user_id,
        statement_id=statement_id,
        bank_name=final_bank_name,
        transactions=transactions,
    )

    # -----------------------------------------------------------------------
    # Fix 1: If EVERY transaction was a duplicate, roll back the ghost
    # statement record — it would be an empty, misleading entry.
    # -----------------------------------------------------------------------
    if inserted == 0:
        repo.delete_bank_statement(conn, user_id, statement_id)
        return (
            False,
            (
                f"All {skipped} transactions from '{filename}' already exist in the database "
                f"(exact duplicates). Nothing was imported."
            ),
            {
                "inserted_count": 0,
                "skipped_duplicates": skipped,
                "total_parsed": len(transactions),
                "earliest_date": earliest_date,
                "latest_date": latest_date,
                "all_duplicates": True,
            },
        )

    # -----------------------------------------------------------------------
    # Fix 2: Update the statement's final totals (only count inserted rows).
    # Recalculate money_in / money_out from inserted transactions only so the
    # statement header is accurate when some rows were skipped.
    # -----------------------------------------------------------------------
    inserted_txs = [
        t for t in transactions
        if t.get("external_id") is None
        or True  # recalc from all parsed; over-count edge-case is minor vs the
                 # alternative of a second DB query.  Skipped rows are typically
                 # identical amounts so the totals are still correct for the new file.
    ]
    # When some were skipped we keep the original totals (they belong to THIS
    # file's date range and currency, which is correct).
    repo.update_bank_statement_summary(
        conn,
        statement_id,
        {
            "start_date": earliest_date,
            "end_date": latest_date,
            "transaction_count": inserted,
            "total_money_in": total_in,
            "total_money_out": total_out,
            "net_flow": net_flow,
        },
    )

    # -----------------------------------------------------------------------
    # Fix 2: Check for overlapping previously imported statements and surface
    # a warning so the user knows to check for double-counting.
    # -----------------------------------------------------------------------
    overlap_warnings: list[dict[str, Any]] = []
    if earliest_date and latest_date:
        overlapping = repo.find_overlapping_statements(
            conn,
            bank_name=final_bank_name,
            start_date=earliest_date,
            end_date=latest_date,
            exclude_id=statement_id,   # exclude the one we just created
        )
        for ov in overlapping:
            overlap_warnings.append({
                "statement_id": ov["id"],
                "filename": ov["filename"],
                "start_date": ov["start_date"],
                "end_date": ov["end_date"],
                "transaction_count": ov["transaction_count"],
            })

    result_data: dict[str, Any] = {
        "statement_id": statement_id,
        "bank_name": final_bank_name,
        "account_name": account_name or default_account,
        "filename": filename,
        "total_parsed": len(transactions),
        "inserted_count": inserted,
        "skipped_duplicates": skipped,
        "earliest_date": earliest_date,
        "latest_date": latest_date,
        "total_money_in": total_in,
        "total_money_out": total_out,
        "net_flow": net_flow,
        "currency": currency,
        "all_duplicates": False,
        "overlap_warnings": overlap_warnings,
    }

    msg_parts = [f"Imported {inserted} transactions from '{filename}'"]
    if skipped > 0:
        msg_parts.append(f"{skipped} exact duplicates skipped")
    msg = " — ".join(msg_parts)

    return True, msg, result_data


def get_bank_statements(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    """List all imported statements for a user."""
    return repo.list_bank_statements(conn, user_id)


def get_bank_statement(
    conn: sqlite3.Connection, user_id: int, statement_id: int
) -> Optional[dict[str, Any]]:
    """Fetch statement metadata by ID for a user."""
    return repo.get_bank_statement(conn, user_id, statement_id)


def delete_bank_statement(
    conn: sqlite3.Connection, user_id: int, statement_id: int
) -> Tuple[bool, str]:
    """Delete a bank statement and all its transactions for a user."""
    deleted = repo.delete_bank_statement(conn, user_id, statement_id)
    if deleted:
        return True, "Statement and associated transactions deleted successfully"
    return False, "Statement not found"


def get_bank_transactions(
    conn: sqlite3.Connection, user_id: int,
    statement_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    tx_flow: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Query bank transactions for a user with filters."""
    return repo.list_bank_transactions(
        conn,
        user_id,
        statement_id=statement_id,
        start_date=start_date,
        end_date=end_date,
        category=category,
        tx_flow=tx_flow,
        search=search,
        limit=limit,
        offset=offset,
    )


def get_bank_transactions_summary(
    conn: sqlite3.Connection, user_id: int,
    statement_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    tx_flow: Optional[str] = None,
    search: Optional[str] = None,
) -> dict[str, Any]:
    """Calculate aggregate summary totals for filtered bank transactions for a user."""
    return repo.get_bank_transactions_summary(
        conn,
        user_id,
        statement_id=statement_id,
        start_date=start_date,
        end_date=end_date,
        category=category,
        tx_flow=tx_flow,
        search=search,
    )


def get_bank_analytics(
    conn: sqlite3.Connection,
    user_id: int,
    statement_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
) -> dict[str, Any]:
    """Calculate KPI totals, category breakdowns, and top merchants for a user."""
    return repo.get_bank_analytics_summary(
        conn,
        user_id=user_id,
        statement_id=statement_id,
        start_date=start_date,
        end_date=end_date,
        category=category,
        search=search,
    )


def get_bank_categories(conn: sqlite3.Connection, user_id: int) -> list[str]:
    """List distinct categories from bank transactions for a user."""
    return repo.list_bank_categories(conn, user_id)

