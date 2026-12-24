"""
repositories/personal_budget_repository.py
-------------------------------------------
Raw SQL CRUD for the personal-budget module's three pb_* tables.

Design rules (keep this module portable):
  - Import ONLY sqlite3 and pathlib — no other app modules.
  - Return plain dict / list[dict], never sqlite3.Row, so callers
    are not tied to the SQLite driver.
  - All timestamps written here use _now_iso() → strict ISO-8601 UTC.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_SCHEMA_PATH = Path(__file__).parent.parent / "pb_schema.sql"


def _now_iso() -> str:
    """Return the current UTC time as a strict ISO-8601 string with ms."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _row_to_dict(row: sqlite3.Row) -> dict:
    """Convert a sqlite3.Row to a plain dict."""
    return dict(row)


def _rows_to_list(rows: list[sqlite3.Row]) -> list[dict]:
    return [_row_to_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Transaction identity (duplicate detection)
# ---------------------------------------------------------------------------

def _fingerprint_datetime(dt, transaction_date=None, transaction_time=None) -> str:
    """Return a timestamp string truncated to whole seconds for comparisons."""
    if dt is not None:
        s = str(dt).strip().replace(" ", "T")
        if s:
            return s[:19]
    date_part = str(transaction_date).strip() if transaction_date is not None else ""
    time_part = str(transaction_time).strip() if transaction_time is not None else ""
    return f"{date_part}T{time_part[:8] or '00:00:00'}"


def _fingerprint_money(value) -> float:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def transaction_fingerprint(tx: dict) -> tuple:
    """
    Stable identity for a bank transaction, independent of ids/statement.

    Used to detect the same transaction arriving twice - e.g. from two
    statement files whose date ranges overlap.  Rows with a bank-supplied
    external_id are identified by that; everything else by timestamp (to the
    second) plus name/type/amount/money_in/money_out.  User-editable fields
    (category, notes, description, ...) are deliberately excluded so re-tagging
    a transaction never makes it look new.
    """
    ext = tx.get("external_id")
    if ext:
        return ("ext", str(ext).strip())
    return (
        "fp",
        _fingerprint_datetime(
            tx.get("datetime"), tx.get("transaction_date"), tx.get("transaction_time")
        ),
        str(tx.get("name") or "").strip(),
        str(tx.get("type") or "").strip(),
        _fingerprint_money(tx.get("amount")),
        _fingerprint_money(tx.get("money_in")),
        _fingerprint_money(tx.get("money_out")),
    )


# ---------------------------------------------------------------------------
# Schema initialisation
# ---------------------------------------------------------------------------

def init_pb_tables(conn: sqlite3.Connection) -> None:
    """
    Create all pb_* tables if they do not already exist.
    Safe to call multiple times (idempotent — uses CREATE TABLE IF NOT EXISTS).
    """
    sql = _SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(sql)


# ===========================================================================
# pb_templates
# ===========================================================================

def list_templates(
    conn: sqlite3.Connection,
    user_id: int,
    only_active: bool = False,
) -> list[dict]:
    """Return all templates for a user, optionally filtered to active ones only."""
    if only_active:
        rows = conn.execute(
            "SELECT * FROM pb_templates WHERE user_id = ? AND is_active = 1 ORDER BY type, title",
            (user_id,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM pb_templates WHERE user_id = ? ORDER BY type, title",
            (user_id,)
        ).fetchall()
    return _rows_to_list(rows)


def get_template(conn: sqlite3.Connection, user_id: int, template_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM pb_templates WHERE id = ? AND user_id = ?", (template_id, user_id)
    ).fetchone()
    return _row_to_dict(row) if row else None


def create_template(conn: sqlite3.Connection, user_id: int, data: dict[str, Any]) -> int:
    """
    Insert a new template for a user.  Returns the new row id.
    Required keys: title, type.
    Optional keys: default_amount, default_day_of_month, category, is_active.
    """
    now = _now_iso()
    cur = conn.execute(
        """
        INSERT INTO pb_templates
            (user_id, title, type, default_amount, default_day_of_month, category, is_active,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            data["title"],
            data["type"],
            data.get("default_amount", 0),
            data.get("default_day_of_month"),
            data.get("category"),
            int(data.get("is_active", 1)),
            now,
            now,
        ),
    )
    return cur.lastrowid  # type: ignore[return-value]


def update_template(
    conn: sqlite3.Connection, user_id: int, template_id: int, data: dict[str, Any]
) -> bool:
    """
    Update allowed fields on a template for a user.  Returns True if a row was changed.
    """
    allowed = {
        "title", "type", "default_amount", "default_day_of_month",
        "category", "is_active",
    }
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return False

    fields["updated_at"] = _now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [template_id, user_id]

    cur = conn.execute(
        f"UPDATE pb_templates SET {set_clause} WHERE id = ? AND user_id = ?", values
    )
    return cur.rowcount > 0


def delete_template(conn: sqlite3.Connection, user_id: int, template_id: int) -> bool:
    """Hard-delete a template for a user.  Returns True if a row was removed."""
    cur = conn.execute("DELETE FROM pb_templates WHERE id = ? AND user_id = ?", (template_id, user_id))
    return cur.rowcount > 0


# ===========================================================================
# pb_monthly_entries
# ===========================================================================

def list_entries_for_month(
    conn: sqlite3.Connection,
    user_id: int,
    month_year: str,
) -> list[dict]:
    """Return all entries for a user for a given YYYY-MM month, ordered type then title."""
    rows = conn.execute(
        """
        SELECT * FROM pb_monthly_entries
        WHERE user_id = ? AND month_year = ?
        ORDER BY type DESC, title
        """,
        (user_id, month_year),
    ).fetchall()
    return _rows_to_list(rows)


def get_entry(conn: sqlite3.Connection, user_id: int, entry_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM pb_monthly_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
    ).fetchone()
    return _row_to_dict(row) if row else None


def create_entry(conn: sqlite3.Connection, user_id: int, data: dict[str, Any]) -> int:
    """
    Insert a new monthly entry for a user.  Returns the new row id.
    Required keys: month_year, title, type.
    Optional keys: estimated_amount, actual_amount, status, transaction_date,
                   category, template_id, notes.
    """
    now = _now_iso()
    cur = conn.execute(
        """
        INSERT INTO pb_monthly_entries
            (user_id, month_year, title, type, estimated_amount, actual_amount,
             status, transaction_date, category, template_id, notes,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            data["month_year"],
            data["title"],
            data["type"],
            data.get("estimated_amount", 0),
            data.get("actual_amount"),
            data.get("status", "EXPECTED"),
            data.get("transaction_date"),
            data.get("category"),
            data.get("template_id"),
            data.get("notes"),
            now,
            now,
        ),
    )
    return cur.lastrowid  # type: ignore[return-value]


def update_entry(
    conn: sqlite3.Connection, user_id: int, entry_id: int, data: dict[str, Any]
) -> bool:
    """
    Update allowed fields on a monthly entry for a user.  Returns True if a row was changed.
    """
    allowed = {
        "title", "type", "estimated_amount", "actual_amount",
        "status", "transaction_date", "category", "notes",
    }
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return False

    fields["updated_at"] = _now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [entry_id, user_id]

    cur = conn.execute(
        f"UPDATE pb_monthly_entries SET {set_clause} WHERE id = ? AND user_id = ?", values
    )
    return cur.rowcount > 0


def delete_entry(conn: sqlite3.Connection, user_id: int, entry_id: int) -> bool:
    """Hard-delete a monthly entry for a user.  Returns True if a row was removed."""
    cur = conn.execute("DELETE FROM pb_monthly_entries WHERE id = ? AND user_id = ?", (entry_id, user_id))
    return cur.rowcount > 0


def entries_exist_for_month(conn: sqlite3.Connection, month_year: str) -> bool:
    """Check whether any entries already exist for a given month."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM pb_monthly_entries WHERE month_year = ?",
        (month_year,),
    ).fetchone()
    return row["n"] > 0


def bulk_create_entries(
    conn: sqlite3.Connection, user_id: int, rows: list[dict[str, Any]]
) -> int:
    """
    Insert multiple entries for a user in one shot.  Returns count of inserted rows.
    Each dict must satisfy the same contract as create_entry().
    """
    now = _now_iso()
    data_tuples = [
        (
            user_id,
            r["month_year"],
            r["title"],
            r["type"],
            r.get("estimated_amount", 0),
            r.get("actual_amount"),
            r.get("status", "EXPECTED"),
            r.get("transaction_date"),
            r.get("category"),
            r.get("template_id"),
            r.get("notes"),
            now,
            now,
        )
        for r in rows
    ]
    conn.executemany(
        """
        INSERT INTO pb_monthly_entries
            (user_id, month_year, title, type, estimated_amount, actual_amount,
             status, transaction_date, category, template_id, notes,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        data_tuples,
    )
    return len(data_tuples)


# ===========================================================================
# pb_starting_balances
# ===========================================================================

def get_starting_balance(
    conn: sqlite3.Connection, user_id: int, month_year: str
) -> Optional[dict]:
    """Return the starting balance row for a user and month, or None."""
    row = conn.execute(
        "SELECT * FROM pb_starting_balances WHERE user_id = ? AND month_year = ?",
        (user_id, month_year),
    ).fetchone()
    return _row_to_dict(row) if row else None


def upsert_starting_balance(
    conn: sqlite3.Connection,
    user_id: int,
    month_year: str,
    starting_amount: float,
    notes: Optional[str] = None,
) -> None:
    """
    Insert or update the starting balance for a user and month.
    ON CONFLICT updates amount, notes, and updated_at.
    """
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO pb_starting_balances
            (user_id, month_year, starting_amount, notes, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, month_year) DO UPDATE SET
            starting_amount = excluded.starting_amount,
            notes           = excluded.notes,
            updated_at      = excluded.updated_at
        """,
        (user_id, month_year, starting_amount, notes, now, now),
    )


# ===========================================================================
# pb_bank_statements
# ===========================================================================

def create_bank_statement(
    conn: sqlite3.Connection,
    user_id: int,
    statement_data: dict[str, Any],
) -> int:
    """Create a new statement header record for a user and return its primary key ID."""
    now = _now_iso()
    cursor = conn.execute(
        """
        INSERT INTO pb_bank_statements
            (user_id, bank_name, account_name, filename, file_hash,
             start_date, end_date, transaction_count,
             total_money_in, total_money_out, net_flow, currency,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            statement_data.get("bank_name", "monzo"),
            statement_data.get("account_name"),
            statement_data["filename"],
            statement_data.get("file_hash"),
            statement_data.get("start_date"),
            statement_data.get("end_date"),
            int(statement_data.get("transaction_count", 0)),
            float(statement_data.get("total_money_in", 0.0)),
            float(statement_data.get("total_money_out", 0.0)),
            float(statement_data.get("net_flow", 0.0)),
            statement_data.get("currency", "GBP"),
            now,
            now,
        ),
    )
    return cursor.lastrowid  # type: ignore[return-value]


def get_bank_statement(
    conn: sqlite3.Connection, user_id: int, statement_id: int
) -> Optional[dict]:
    """Fetch a single statement by ID for a user."""
    row = conn.execute(
        "SELECT * FROM pb_bank_statements WHERE id = ? AND user_id = ?",
        (statement_id, user_id),
    ).fetchone()
    return _row_to_dict(row) if row else None


def list_bank_statements(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """List all uploaded statements for a user ordered by created_at descending."""
    rows = conn.execute(
        """
        SELECT * FROM pb_bank_statements
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (user_id,)
    ).fetchall()
    return _rows_to_list(rows)


def find_overlapping_statements(
    conn: sqlite3.Connection,
    user_id: int,
    bank_name: str,
    start_date: str,
    end_date: str,
    exclude_id: Optional[int] = None,
) -> list[dict]:
    """
    Return existing statements for a user and bank whose date range overlaps
    [start_date, end_date].  Two ranges overlap when:
        existing.start_date <= end_date AND existing.end_date >= start_date
    Optionally exclude a specific statement (useful right after creating one).
    """
    params: list[Any] = [user_id, bank_name, end_date, start_date]
    exclude_clause = ""
    if exclude_id is not None:
        exclude_clause = "AND id != ?"
        params.append(exclude_id)

    rows = conn.execute(
        f"""
        SELECT * FROM pb_bank_statements
        WHERE user_id = ?
          AND bank_name = ?
          AND start_date IS NOT NULL
          AND end_date IS NOT NULL
          AND start_date <= ?
          AND end_date   >= ?
          {exclude_clause}
        ORDER BY start_date ASC
        """,
        params,
    ).fetchall()
    return _rows_to_list(rows)


def delete_bank_statement(conn: sqlite3.Connection, user_id: int, statement_id: int) -> bool:
    """Delete a bank statement and its associated transactions for a user."""
    conn.execute(
        "DELETE FROM pb_bank_transactions WHERE statement_id = ? AND user_id = ?",
        (statement_id, user_id),
    )
    cursor = conn.execute(
        "DELETE FROM pb_bank_statements WHERE id = ? AND user_id = ?",
        (statement_id, user_id),
    )
    return cursor.rowcount > 0


def update_bank_statement_summary(
    conn: sqlite3.Connection,
    user_id: int,
    statement_id: int,
    summary: dict[str, Any],
) -> None:
    """Update aggregated stats on an existing statement for a user."""
    now = _now_iso()
    conn.execute(
        """
        UPDATE pb_bank_statements
        SET start_date        = ?,
            end_date          = ?,
            transaction_count = ?,
            total_money_in    = ?,
            total_money_out   = ?,
            net_flow          = ?,
            updated_at        = ?
        WHERE id = ? AND user_id = ?
        """,
        (
            summary.get("start_date"),
            summary.get("end_date"),
            int(summary.get("transaction_count", 0)),
            float(summary.get("total_money_in", 0.0)),
            float(summary.get("total_money_out", 0.0)),
            float(summary.get("net_flow", 0.0)),
            now,
            statement_id,
            user_id,
        ),
    )


# ===========================================================================
# pb_bank_transactions
# ===========================================================================

def insert_bank_transactions(
    conn: sqlite3.Connection,
    user_id: int,
    statement_id: int,
    bank_name: str,
    transactions: list[dict[str, Any]],
) -> tuple[int, int]:
    """
    Insert a list of normalized bank transactions for a statement for a user.
    Skips duplicates already stored for that user + bank:
      - rows with an external_id (Monzo Transaction ID) match on it;
      - rows without one (Amex/Lloyds PDFs) match on transaction_fingerprint()
        - same datetime (to the second) + name + type + amount/money_in/out -
        so statements with the same or partially overlapping date ranges do
        not duplicate the transactions they share.
    Returns (inserted_count, skipped_duplicate_count).
    """
    if not transactions:
        return 0, 0

    # Fetch existing external_ids for deduplication
    existing_rows = conn.execute(
        "SELECT external_id FROM pb_bank_transactions WHERE bank_name = ? AND user_id = ? AND external_id IS NOT NULL",
        (bank_name, user_id),
    ).fetchall()
    existing_ext_ids: set[str] = {r[0] for r in existing_rows if r[0]}

    # Fingerprint counts of stored rows that have no external_id.  Kept as a
    # multiset (fingerprint -> count) so identical purchases on the same day
    # are still imported as many times as they occur.
    fp_rows = conn.execute(
        "SELECT datetime, transaction_date, transaction_time, name, type, amount, money_in, money_out "
        "FROM pb_bank_transactions "
        "WHERE bank_name = ? AND user_id = ? AND (external_id IS NULL OR external_id = '')",
        (bank_name, user_id),
    ).fetchall()
    existing_fps: dict[tuple, int] = {}
    for r in fp_rows:
        fp = transaction_fingerprint({
            "datetime": r[0], "transaction_date": r[1], "transaction_time": r[2],
            "name": r[3], "type": r[4], "amount": r[5], "money_in": r[6], "money_out": r[7],
        })
        existing_fps[fp] = existing_fps.get(fp, 0) + 1

    now = _now_iso()
    to_insert: list[tuple] = []
    skipped = 0

    for tx in transactions:
        ext_id = tx.get("external_id")
        if ext_id:
            if ext_id in existing_ext_ids:
                skipped += 1
                continue
            existing_ext_ids.add(ext_id)
        else:
            fp = transaction_fingerprint(tx)
            if existing_fps.get(fp, 0) > 0:
                existing_fps[fp] -= 1
                skipped += 1
                continue

        raw_data_json = (
            json.dumps(tx.get("raw_data", {}), ensure_ascii=False)
            if tx.get("raw_data")
            else None
        )

        to_insert.append((
            user_id,
            statement_id,
            bank_name,
            ext_id,
            tx["transaction_date"],
            tx.get("transaction_time"),
            tx.get("datetime"),
            tx.get("type"),
            tx.get("name"),
            tx.get("emoji"),
            tx.get("category"),
            float(tx.get("amount", 0.0)),
            tx.get("currency", "GBP"),
            tx.get("local_amount"),
            tx.get("local_currency"),
            float(tx.get("money_in", 0.0)),
            float(tx.get("money_out", 0.0)),
            tx.get("notes"),
            tx.get("address"),
            tx.get("receipt"),
            tx.get("description"),
            tx.get("category_split"),
            raw_data_json,
            now,
            now,
        ))

    if to_insert:
        conn.executemany(
            """
            INSERT INTO pb_bank_transactions
                (user_id, statement_id, bank_name, external_id,
                 transaction_date, transaction_time, datetime,
                 type, name, emoji, category,
                 amount, currency, local_amount, local_currency,
                 money_in, money_out,
                 notes, address, receipt, description, category_split,
                 raw_data, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            to_insert,
        )

    return len(to_insert), skipped


def list_bank_transactions(
    conn: sqlite3.Connection,
    user_id: int,
    statement_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    tx_flow: Optional[str] = None,   # 'IN', 'OUT'
    search: Optional[str] = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict]:
    """Query bank transactions for a user with flexible filters and pagination."""
    clauses: list[str] = ["user_id = ?"]
    params: list[Any] = [user_id]

    if statement_id is not None:
        clauses.append("statement_id = ?")
        params.append(statement_id)

    if start_date:
        clauses.append("transaction_date >= ?")
        params.append(start_date)

    if end_date:
        clauses.append("transaction_date <= ?")
        params.append(end_date)

    if category:
        clauses.append("category = ?")
        params.append(category)

    if tx_flow == "IN":
        clauses.append("money_in > 0")
    elif tx_flow == "OUT":
        clauses.append("money_out > 0")

    if search:
        search_like = f"%{search.strip()}%"
        clauses.append("(name LIKE ? OR notes LIKE ? OR description LIKE ? OR category LIKE ?)")
        params.extend([search_like, search_like, search_like, search_like])

    where_sql = "WHERE " + " AND ".join(clauses)
    params.extend([limit, offset])

    sql = f"""
        SELECT * FROM pb_bank_transactions
        {where_sql}
        ORDER BY transaction_date DESC, transaction_time DESC, id DESC
        LIMIT ? OFFSET ?
    """
    rows = conn.execute(sql, params).fetchall()
    return _rows_to_list(rows)


def get_bank_transactions_summary(
    conn: sqlite3.Connection,
    user_id: int,
    statement_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    tx_flow: Optional[str] = None,   # 'IN', 'OUT'
    search: Optional[str] = None,
) -> dict[str, Any]:
    """Calculate aggregate totals (count, money_in, money_out, net_flow) for filtered transactions for a user."""
    clauses: list[str] = ["user_id = ?"]
    params: list[Any] = [user_id]

    if statement_id is not None:
        clauses.append("statement_id = ?")
        params.append(statement_id)

    if start_date:
        clauses.append("transaction_date >= ?")
        params.append(start_date)

    if end_date:
        clauses.append("transaction_date <= ?")
        params.append(end_date)

    if category:
        clauses.append("category = ?")
        params.append(category)

    if tx_flow == "IN":
        clauses.append("money_in > 0")
    elif tx_flow == "OUT":
        clauses.append("money_out > 0")

    if search:
        search_like = f"%{search.strip()}%"
        clauses.append("(name LIKE ? OR notes LIKE ? OR description LIKE ? OR category LIKE ?)")
        params.extend([search_like, search_like, search_like, search_like])

    where_sql = "WHERE " + " AND ".join(clauses)

    sql = f"""
        SELECT
            COUNT(*)                      AS total_count,
            COALESCE(SUM(money_in), 0.0)  AS total_in,
            COALESCE(SUM(money_out), 0.0) AS total_out,
            COALESCE(SUM(amount), 0.0)    AS net_flow
        FROM pb_bank_transactions
        {where_sql}
    """
    row = conn.execute(sql, params).fetchone()
    return {
        "total_count": int(row["total_count"]) if row else 0,
        "total_in": round(float(row["total_in"]), 2) if row else 0.0,
        "total_out": round(float(row["total_out"]), 2) if row else 0.0,
        "net_flow": round(float(row["net_flow"]), 2) if row else 0.0,
    }


def get_bank_analytics_summary(
    conn: sqlite3.Connection,
    user_id: int,
    statement_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
) -> dict[str, Any]:
    """
    Compute comprehensive KPI summary and breakdown for bank transactions for a user.
    """
    clauses: list[str] = ["user_id = ?"]
    params: list[Any] = [user_id]

    if statement_id is not None:
        clauses.append("statement_id = ?")
        params.append(statement_id)

    if start_date:
        clauses.append("transaction_date >= ?")
        params.append(start_date)

    if end_date:
        clauses.append("transaction_date <= ?")
        params.append(end_date)

    if category:
        clauses.append("category = ?")
        params.append(category)

    if search:
        search_like = f"%{search.strip()}%"
        clauses.append("(name LIKE ? OR notes LIKE ? OR description LIKE ? OR category LIKE ?)")
        params.extend([search_like, search_like, search_like, search_like])

    where_sql = "WHERE " + " AND ".join(clauses)

    # Aggregate KPI figures
    summary_row = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(money_in), 0.0)                                    AS total_in,
            COALESCE(SUM(money_out), 0.0)                                   AS total_out,
            COUNT(*)                                                        AS tx_count,
            COUNT(CASE WHEN money_in > 0 THEN 1 END)                        AS in_count,
            COUNT(CASE WHEN money_out > 0 THEN 1 END)                       AS out_count,
            MIN(transaction_date)                                           AS earliest_date,
            MAX(transaction_date)                                           AS latest_date
        FROM pb_bank_transactions
        {where_sql}
        """,
        params,
    ).fetchone()

    total_in = round(float(summary_row["total_in"]), 2)
    total_out = round(float(summary_row["total_out"]), 2)
    net_flow = round(total_in - total_out, 2)
    tx_count = int(summary_row["tx_count"])
    in_count = int(summary_row["in_count"])
    out_count = int(summary_row["out_count"])
    earliest_date = summary_row["earliest_date"] or ""
    latest_date = summary_row["latest_date"] or ""

    # Spending by Category (for money_out > 0)
    cat_rows = conn.execute(
        f"""
        SELECT
            COALESCE(category, 'Uncategorized') AS category,
            COALESCE(emoji, '')                 AS emoji,
            ROUND(SUM(money_out), 2)            AS total_spent,
            COUNT(*)                            AS count
        FROM pb_bank_transactions
        {where_sql} {"AND" if clauses else "WHERE"} money_out > 0
        GROUP BY COALESCE(category, 'Uncategorized')
        ORDER BY total_spent DESC
        """,
        params,
    ).fetchall()

    categories: list[dict[str, Any]] = []
    for r in cat_rows:
        spent = float(r["total_spent"])
        pct = round((spent / total_out * 100), 1) if total_out > 0 else 0.0
        categories.append({
            "category": r["category"],
            "emoji": r["emoji"],
            "total_spent": spent,
            "count": int(r["count"]),
            "percentage": pct,
        })

    # Top Merchants / Payees (for money_out > 0)
    merchant_rows = conn.execute(
        f"""
        SELECT
            COALESCE(NULLIF(TRIM(name), ''), 'Unnamed Payee') AS name,
            COALESCE(category, '')                            AS category,
            COALESCE(emoji, '')                               AS emoji,
            ROUND(SUM(money_out), 2)                          AS total_spent,
            COUNT(*)                                          AS count
        FROM pb_bank_transactions
        {where_sql} {"AND" if clauses else "WHERE"} money_out > 0
        GROUP BY COALESCE(NULLIF(TRIM(name), ''), 'Unnamed Payee')
        ORDER BY total_spent DESC
        LIMIT 10
        """,
        params,
    ).fetchall()

    top_merchants: list[dict[str, Any]] = [
        {
            "name": r["name"],
            "category": r["category"],
            "emoji": r["emoji"],
            "total_spent": float(r["total_spent"]),
            "count": int(r["count"]),
        }
        for r in merchant_rows
    ]

    # Top Income Payees (for money_in > 0)
    income_rows = conn.execute(
        f"""
        SELECT
            COALESCE(NULLIF(TRIM(name), ''), 'Unnamed Payer') AS name,
            COALESCE(category, '')                            AS category,
            ROUND(SUM(money_in), 2)                           AS total_received,
            COUNT(*)                                          AS count
        FROM pb_bank_transactions
        {where_sql} {"AND" if clauses else "WHERE"} money_in > 0
        GROUP BY COALESCE(NULLIF(TRIM(name), ''), 'Unnamed Payer')
        ORDER BY total_received DESC
        LIMIT 10
        """,
        params,
    ).fetchall()

    top_income: list[dict[str, Any]] = [
        {
            "name": r["name"],
            "category": r["category"],
            "total_received": float(r["total_received"]),
            "count": int(r["count"]),
        }
        for r in income_rows
    ]

    # Accounts Breakdown (Assets vs Liabilities / Balances & Debts)
    # Pull balance from pb_bank_statements (the authoritative per-bank reported net),
    # which correctly reflects Monzo's own reported totals (net of pot transfers etc.)
    # rather than re-summing raw transactions which can double-count internal moves.
    account_rows = conn.execute(
        """
        SELECT
            s.bank_name,
            COALESCE(SUM(s.total_money_in),  0.0) AS total_in,
            COALESCE(SUM(s.total_money_out), 0.0) AS total_out,
            COALESCE(SUM(s.net_flow),        0.0) AS net_flow,
            COALESCE(SUM(s.transaction_count), 0) AS tx_count
        FROM pb_bank_statements s
        GROUP BY s.bank_name
        ORDER BY s.bank_name ASC
        """
    ).fetchall()

    accounts_breakdown: list[dict[str, Any]] = []
    total_cash_available = 0.0
    total_debt_owed = 0.0
    LIABILITY_BANKS = {"amex", "american express", "credit_card", "barclaycard", "monzo_flex", "monzo flex"}

    for ar in account_rows:
        b_name = (ar["bank_name"] or "").lower()
        t_in   = float(ar["total_in"])
        t_out  = float(ar["total_out"])
        is_liability = any(lb in b_name for lb in LIABILITY_BANKS)

        if is_liability:
            # Credit product: amount owed = total spending (money_out)
            balance = t_out
            total_debt_owed += balance
            acc_type = "Liability"
            if "amex" in b_name:
                display_title = "American Express"
                icon = "💳"
            elif "flex" in b_name:
                display_title = "Monzo Flex"
                icon = "🟣"
            else:
                display_title = b_name.replace("_", " ").title()
                icon = "💳"
        else:
            # Bank account: available cash = net_flow (bank's reported in - out)
            balance = float(ar["net_flow"])
            total_cash_available += balance
            acc_type = "Asset"
            if "monzo" in b_name:
                display_title = "Monzo"
                icon = "🟠"
            elif "lloyds" in b_name:
                display_title = "Lloyds Bank"
                icon = "🟢"
            else:
                display_title = b_name.replace("_", " ").title()
                icon = "🏦"

        accounts_breakdown.append({
            "bank_name": ar["bank_name"],
            "display_name": display_title,
            "account_type": acc_type,
            "icon": icon,
            "balance": round(balance, 2),
            "total_in": round(t_in, 2),
            "total_out": round(t_out, 2),
            "tx_count": int(ar["tx_count"]),
        })

    net_liquid_position = round(total_cash_available - total_debt_owed, 2)

    return {
        "total_in": total_in,
        "total_out": total_out,
        "net_flow": net_flow,
        "total_cash_available": round(total_cash_available, 2),
        "total_debt_owed": round(total_debt_owed, 2),
        "net_liquid_position": net_liquid_position,
        "accounts_breakdown": accounts_breakdown,
        "tx_count": tx_count,
        "in_count": in_count,
        "out_count": out_count,
        "earliest_date": earliest_date,
        "latest_date": latest_date,
        "categories": categories,
        "top_merchants": top_merchants,
        "top_income": top_income,
    }


def list_bank_categories(conn: sqlite3.Connection, user_id: int) -> list[str]:
    """Return distinct categories from all bank transactions for a user."""
    rows = conn.execute(
        """
        SELECT DISTINCT category
        FROM pb_bank_transactions
        WHERE user_id = ? AND category IS NOT NULL AND TRIM(category) != ''
        ORDER BY category ASC
        """,
        (user_id,)
    ).fetchall()
    return [r[0] for r in rows if r[0]]

