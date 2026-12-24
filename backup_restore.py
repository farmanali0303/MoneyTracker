import sqlite3
import shutil
import os
from pathlib import Path
from datetime import datetime, timezone

from repositories.personal_budget_repository import transaction_fingerprint

DB_PATH = Path(__file__).with_name("moneytracker.sqlite")
BACKUP_DIR = Path(__file__).with_name("backups")


def ensure_backup_dir():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def list_backups():
    """List existing backup files sorted by date (newest first)."""
    ensure_backup_dir()
    files = sorted(BACKUP_DIR.glob("moneytracker_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def create_backup(description: str = None):
    """Create a backup of the current database with a timestamp filename."""
    ensure_backup_dir()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    desc = description or "manual"
    backup_name = f"moneytracker_{timestamp}"
    if desc != "manual":
        backup_name += f"_{desc}"
    backup_path = BACKUP_DIR / f"{backup_name}.sqlite"
    shutil.copy2(DB_PATH, backup_path)
    return backup_path


def restore_backup(backup_path):
    """Restore the database from a backup file. Replaces the current DB."""
    p = Path(backup_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup not found: {p}")
    # Create a new backup of the current DB before overwriting
    create_backup(description="pre_restore")
    shutil.copy2(p, DB_PATH)


def get_db_path():
    return str(DB_PATH)


# ============================================================
# Merge restore
# ============================================================
#
# Unlike restore_backup() (which swaps the whole file), merge_backup() folds
# the backup's rows into the live database:
#   - rows that only exist in the backup are inserted,
#   - rows that exist in both are matched on natural keys and either kept
#     (policy="current") or replaced with the backup's version (policy="backup").
# `sessions` is intentionally ignored (short-lived auth tokens) and existing
# user accounts are never overwritten (credentials stay exactly as they are).

# Foreign keys translated from backup ids to live ids.  Value = required:
# required refs that cannot be resolved make the row unmergeable (skipped),
# optional ones are simply cleared.
_MAPPED_FKS = {
    "user_id": True,       # NOT NULL on every table
    "statement_id": True,  # NOT NULL, references pb_bank_statements
    "template_id": False,  # nullable, no FK constraint in the schema
}

# Bookkeeping columns ignored when deciding whether two rows differ: the same
# logical row created in two different databases always has different defaults.
_IGNORED_DIFF_COLUMNS = {"created_at", "updated_at"}


def _new_counts():
    return {"added": 0, "updated": 0, "skipped": 0, "conflicts": 0}


def _total_counts(tables):
    totals = _new_counts()
    for counts in tables.values():
        for key in totals:
            totals[key] += counts.get(key, 0)
    return totals


def _table_columns(conn, schema, table):
    """Return the ordered column names of schema.table (empty list if missing)."""
    rows = conn.execute(f"PRAGMA {schema}.table_info({table})").fetchall()
    return [row[1] for row in rows]


def _fetch_rows(conn, schema, table, columns):
    """Fetch rows from schema.table as a list of dicts limited to `columns`."""
    cols = ", ".join(f'"{c}"' for c in columns)
    cur = conn.execute(f'SELECT {cols} FROM "{schema}"."{table}"')
    return [dict(zip(columns, tuple(r))) for r in cur.fetchall()]


def _insert_row(conn, table, row, columns):
    """Insert one dict row into main.table, returning the new row id."""
    cols = ", ".join(f'"{c}"' for c in columns)
    marks = ", ".join("?" for _ in columns)
    cur = conn.execute(
        f'INSERT INTO main."{table}" ({cols}) VALUES ({marks})',
        [row.get(c) for c in columns],
    )
    return cur.lastrowid


def _update_row(conn, table, row_id, row, columns):
    """Overwrite the given columns of a live row with the backup values."""
    set_clause = ", ".join(f'"{c}" = ?' for c in columns)
    conn.execute(
        f'UPDATE main."{table}" SET {set_clause} WHERE id = ?',
        [row.get(c) for c in columns] + [row_id],
    )


# --- natural keys used to match backup rows against live rows ----------------

def _key_templates(row):
    return (row.get("user_id"), row.get("title"), row.get("type"))


def _key_starting_balances(row):
    return (row.get("user_id"), row.get("month_year"))


def _key_entries(row):
    return (row.get("user_id"), row.get("month_year"), row.get("title"), row.get("type"))


def _key_transactions(row):
    """Identity of a transaction: user + bank + external id / fingerprint.

    transaction_fingerprint() (shared with the statement importer) matches
    rows without an external_id on datetime-to-the-second + name + type +
    amount/money_in/money_out, so the same transaction arriving from two
    statements with overlapping date ranges is never duplicated.
    """
    return (row.get("user_id"), row.get("bank_name")) + transaction_fingerprint(row)


def _merge_users(conn, counts, user_map, notes):
    """Add backup users that don't exist yet; never overwrite existing accounts."""
    bk_cols = _table_columns(conn, "bk", "users")
    main_cols = _table_columns(conn, "main", "users")
    if not bk_cols:
        notes.append("users: table not present in backup; skipped.")
        return

    common = [c for c in main_cols if c in bk_cols and c != "id"]
    if "username" not in common:
        notes.append("users: backup users table has no username column; skipped.")
        return

    existing = {}
    for row in _fetch_rows(conn, "main", "users", ["id", "username", "email"]):
        existing[("username", row["username"])] = row["id"]
        if row.get("email"):
            existing[("email", row["email"])] = row["id"]

    matched = 0
    for bk_row in _fetch_rows(conn, "bk", "users", ["id"] + common):
        bk_id = bk_row["id"]
        match = existing.get(("username", bk_row.get("username")))
        if match is None and bk_row.get("email"):
            match = existing.get(("email", bk_row.get("email")))
        if match is not None:
            user_map[bk_id] = match
            counts["skipped"] += 1
            matched += 1
            continue

        new_id = _insert_row(conn, "users", bk_row, common)
        user_map[bk_id] = new_id
        existing[("username", bk_row.get("username"))] = new_id
        if bk_row.get("email"):
            existing[("email", bk_row.get("email"))] = new_id
        counts["added"] += 1

    if matched:
        notes.append(
            f"users: {matched} existing account(s) kept as-is; "
            "passwords and roles are never overwritten by a merge."
        )


def _now_iso():
    """Current UTC time in the same ISO-8601 format the app writes."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse_iso_date(value):
    """Return a date object for an ISO date/datetime string, or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _range_overlap_days(a_start, a_end, b_start, b_end):
    """Number of shared calendar days between two date ranges (0 if disjoint)."""
    a_s, a_e = _parse_iso_date(a_start), _parse_iso_date(a_end)
    b_s, b_e = _parse_iso_date(b_start), _parse_iso_date(b_end)
    if not all((a_s, a_e, b_s, b_e)):
        return 0
    lo = max(min(a_s, a_e), min(b_s, b_e))
    hi = min(max(a_s, a_e), max(b_s, b_e))
    if hi < lo:
        return 0
    return (hi - lo).days + 1


def _statement_matches(candidate, existing):
    """True if two statement rows refer to the same or an overlapping period."""
    if candidate.get("user_id") != existing.get("user_id"):
        return False
    if candidate.get("bank_name") != existing.get("bank_name"):
        return False
    c_hash, e_hash = candidate.get("file_hash"), existing.get("file_hash")
    if c_hash and e_hash and c_hash == e_hash:
        return True  # identical uploaded file (even if renamed)
    if (
        candidate.get("start_date") is not None
        and candidate.get("start_date") == existing.get("start_date")
        and candidate.get("end_date") == existing.get("end_date")
    ):
        return True  # same date range
    return _range_overlap_days(
        candidate.get("start_date"),
        candidate.get("end_date"),
        existing.get("start_date"),
        existing.get("end_date"),
    ) > 0


def _merge_statements(conn, user_map, default_user_id, counts, notes):
    """
    Merge pb_bank_statements, folding same/overlapping periods together.

    A backup statement is matched against a live one for the same user + bank
    when the uploaded file is identical (file_hash), the date range is the
    same, or the date ranges overlap.  Matched statements are not duplicated;
    their transactions are attached to the existing statement instead, and
    the transactions both statements share are de-duplicated by fingerprint.
    Returns the {backup statement id: live statement id} map.
    """
    statement_map = {}
    bk_cols = _table_columns(conn, "bk", "pb_bank_statements")
    main_cols = _table_columns(conn, "main", "pb_bank_statements")
    if not bk_cols:
        notes.append("pb_bank_statements: table not present in backup; skipped.")
        return statement_map
    if not main_cols:
        notes.append("pb_bank_statements: table not present in the live database; skipped.")
        return statement_map

    common = [c for c in main_cols if c in bk_cols and c != "id"]
    needs_user = "user_id" in main_cols and "user_id" not in bk_cols
    if needs_user and not default_user_id:
        notes.append(
            "pb_bank_statements: backup rows have no user_id and no fallback user was supplied; skipped."
        )
        return statement_map

    live_rows = _fetch_rows(conn, "main", "pb_bank_statements", ["id"] + common)
    unresolved = 0
    for bk_row in _fetch_rows(conn, "bk", "pb_bank_statements", ["id"] + common):
        bk_id = bk_row["id"]
        row = dict(bk_row)
        if needs_user:
            row["user_id"] = default_user_id
        elif row.get("user_id") not in user_map:
            unresolved += 1
            counts["skipped"] += 1
            continue
        else:
            row["user_id"] = user_map[row["user_id"]]

        match = None
        best_overlap = 0
        for live_row in live_rows:
            if not _statement_matches(row, live_row):
                continue
            # Prefer an identical file hash, otherwise the largest overlap
            if row.get("file_hash") and row.get("file_hash") == live_row.get("file_hash"):
                match = live_row
                break
            overlap = _range_overlap_days(
                row.get("start_date"), row.get("end_date"),
                live_row.get("start_date"), live_row.get("end_date"),
            )
            if overlap >= best_overlap:
                best_overlap = overlap
                match = live_row
        if match is not None:
            statement_map[bk_id] = match["id"]
            counts["skipped"] += 1
            continue

        new_id = _insert_row(conn, "pb_bank_statements", row, common)
        statement_map[bk_id] = new_id
        inserted = dict(row)
        inserted["id"] = new_id
        live_rows.append(inserted)
        counts["added"] += 1

    if unresolved:
        notes.append(
            f"pb_bank_statements: {unresolved} row(s) skipped because their user could not be matched."
        )
    return statement_map


def _recompute_statement_summaries(conn, statement_ids):
    """
    Refresh stored statement counts/totals/date range from the real rows.

    After a merge a statement may have gained transactions (or had some
    skipped because another statement already held them), so its stored
    summary must match what is actually in pb_bank_transactions now.
    """
    now = _now_iso()
    for statement_id in sorted({sid for sid in statement_ids if sid}):
        conn.execute(
            """
            UPDATE main.pb_bank_statements
            SET transaction_count = (
                    SELECT COUNT(*) FROM main.pb_bank_transactions t
                    WHERE t.statement_id = pb_bank_statements.id),
                total_money_in = ROUND(COALESCE((
                    SELECT SUM(t.money_in) FROM main.pb_bank_transactions t
                    WHERE t.statement_id = pb_bank_statements.id), 0), 2),
                total_money_out = ROUND(COALESCE((
                    SELECT SUM(t.money_out) FROM main.pb_bank_transactions t
                    WHERE t.statement_id = pb_bank_statements.id), 0), 2),
                net_flow = ROUND(
                    COALESCE((SELECT SUM(t.money_in) FROM main.pb_bank_transactions t
                              WHERE t.statement_id = pb_bank_statements.id), 0) -
                    COALESCE((SELECT SUM(t.money_out) FROM main.pb_bank_transactions t
                              WHERE t.statement_id = pb_bank_statements.id), 0), 2),
                start_date = COALESCE((
                    SELECT MIN(t.transaction_date) FROM main.pb_bank_transactions t
                    WHERE t.statement_id = pb_bank_statements.id), start_date),
                end_date = COALESCE((
                    SELECT MAX(t.transaction_date) FROM main.pb_bank_transactions t
                    WHERE t.statement_id = pb_bank_statements.id), end_date),
                updated_at = ?
            WHERE id = ?
            """,
            (now, statement_id),
        )


def _merge_table(
    conn,
    table,
    key_fn,
    maps,
    policy,
    counts,
    notes,
    default_user_id=None,
    id_map_key=None,
):
    """Merge one table from the attached backup into the live database."""
    bk_cols = _table_columns(conn, "bk", table)
    main_cols = _table_columns(conn, "main", table)
    if not bk_cols:
        notes.append(f"{table}: table not present in backup; skipped.")
        return
    if not main_cols:
        notes.append(f"{table}: table not present in the live database; skipped.")
        return

    common = [c for c in main_cols if c in bk_cols and c != "id"]
    if not common:
        notes.append(f"{table}: backup shares no columns with the live table; skipped.")
        return

    # Very old backups stored pb_* rows without a user_id column; attribute
    # those rows to the admin running the merge when one is supplied.
    needs_user = "user_id" in main_cols and "user_id" not in bk_cols
    if needs_user and not default_user_id:
        notes.append(
            f"{table}: backup rows have no user_id and no fallback user was supplied; skipped."
        )
        return

    read_cols = (["id"] if id_map_key else []) + common
    live_rows = _fetch_rows(conn, "main", table, ["id"] + common)
    # key -> list of live rows.  A list, not a dict: identical rows are
    # legitimately stored more than once (e.g. two identical purchases on the
    # same day), so each backup row consumes one live row and any surplus in
    # the backup is inserted as a genuinely new row.
    index = {}
    for live_row in live_rows:
        index.setdefault(key_fn(live_row), []).append({"row": live_row, "matched": False})
    content_cols = [c for c in common if c not in _IGNORED_DIFF_COLUMNS]
    update_cols = content_cols + (["updated_at"] if "updated_at" in common else [])

    unresolved = 0
    for bk_row in _fetch_rows(conn, "bk", table, read_cols):
        bk_id = bk_row.pop("id", None)
        row = bk_row

        # Translate foreign keys from backup ids to live ids
        ok = True
        for fk, required in _MAPPED_FKS.items():
            if fk not in common:
                continue
            value = row.get(fk)
            if value is None:
                continue
            mapping = maps.get(fk, {})
            if value in mapping:
                row[fk] = mapping[value]
            elif required:
                ok = False
                break
            else:
                row[fk] = None
        if not ok:
            unresolved += 1
            counts["skipped"] += 1
            continue
        if needs_user:
            row["user_id"] = default_user_id

        key = key_fn(row)
        existing = None
        for candidate in index.get(key, ()):
            if not candidate["matched"]:
                candidate["matched"] = True
                existing = candidate["row"]
                break
        if existing is not None:
            if id_map_key and bk_id is not None:
                maps[id_map_key][bk_id] = existing["id"]
            differs = any(existing.get(c) != row.get(c) for c in content_cols)
            if policy == "backup" and differs:
                _update_row(conn, table, existing["id"], row, update_cols)
                existing.update(row)
                counts["updated"] += 1
            else:
                if differs:
                    counts["conflicts"] += 1
                counts["skipped"] += 1
            continue

        new_id = _insert_row(conn, table, row, common)
        if id_map_key and bk_id is not None:
            maps[id_map_key][bk_id] = new_id
        inserted = dict(row)
        inserted["id"] = new_id
        index.setdefault(key, []).append({"row": inserted, "matched": True})
        counts["added"] += 1

    if unresolved:
        notes.append(
            f"{table}: {unresolved} row(s) skipped because a referenced parent row could not be matched."
        )


def _merge_into(conn, policy="current", default_user_id=None):
    """Fold all backup rows into the live database inside the open transaction."""
    bk_tables = {
        r[0] for r in conn.execute("SELECT name FROM bk.sqlite_master WHERE type='table'")
    }
    report = {"tables": {}, "notes": []}
    maps = {"user_id": {}, "statement_id": {}, "template_id": {}}

    # Pre-create the table entries so the report keeps a stable display order
    for name in (
        "users",
        "pb_templates",
        "pb_starting_balances",
        "pb_monthly_entries",
        "pb_bank_statements",
        "pb_bank_transactions",
    ):
        report["tables"][name] = _new_counts()

    if "users" in bk_tables:
        _merge_users(conn, report["tables"]["users"], maps["user_id"], report["notes"])
    else:
        report["notes"].append("users: table not present in backup; skipped.")

    # Statements are merged first (parents of transactions) and fold
    # same/overlapping periods into a single live statement record.
    if "pb_bank_statements" in bk_tables:
        maps["statement_id"] = _merge_statements(
            conn,
            maps["user_id"],
            default_user_id,
            report["tables"]["pb_bank_statements"],
            report["notes"],
        )
    else:
        report["notes"].append("pb_bank_statements: table not present in backup; skipped.")

    # Remaining tables in foreign-key safe order
    plan = (
        ("pb_templates", _key_templates, "template_id"),
        ("pb_starting_balances", _key_starting_balances, None),
        ("pb_monthly_entries", _key_entries, None),
        ("pb_bank_transactions", _key_transactions, None),
    )
    for table, key_fn, id_map_key in plan:
        counts = report["tables"][table]
        if table not in bk_tables:
            report["notes"].append(f"{table}: table not present in backup; skipped.")
            continue
        _merge_table(
            conn,
            table,
            key_fn,
            maps,
            policy,
            counts,
            report["notes"],
            default_user_id=default_user_id,
            id_map_key=id_map_key,
        )

    # A matched statement may have gained transactions (or had some skipped as
    # duplicates held by another statement): refresh its stored summary.
    _recompute_statement_summaries(conn, maps["statement_id"].values())

    report["totals"] = _total_counts(report["tables"])
    return report


def merge_backup(backup_path, policy="current", dry_run=False, default_user_id=None):
    """
    Merge the contents of a backup database into the live database.

    Unlike restore_backup() (full replace), rows already present in the live
    database are matched on natural keys and either kept (`policy="current"`)
    or overwritten with the backup's version (`policy="backup"`).  Rows that
    only exist in the backup are always added.

    `dry_run=True` computes the same report inside a rolled-back transaction,
    so callers can preview what would change without touching the database.
    """
    p = Path(backup_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup not found: {p}")
    if policy not in ("current", "backup"):
        raise ValueError(f"Unknown merge policy: {policy}")

    # Validate that the file really is a readable SQLite database first
    probe = None
    try:
        probe = sqlite3.connect(str(p))
        probe.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Backup is not a valid SQLite database: {exc}") from exc
    finally:
        if probe is not None:
            probe.close()

    pre_merge_backup = None
    if not dry_run:
        pre_merge_backup = create_backup(description="pre_merge")

    conn = sqlite3.connect(str(DB_PATH))
    conn.isolation_level = None  # manual transaction control
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("ATTACH DATABASE ? AS bk", (str(p),))
        try:
            conn.execute("BEGIN IMMEDIATE")
            report = _merge_into(conn, policy=policy, default_user_id=default_user_id)
            conn.execute("ROLLBACK" if dry_run else "COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            try:
                conn.execute("DETACH DATABASE bk")
            except sqlite3.Error:
                pass
    finally:
        conn.close()

    report["mode"] = "merge"
    report["policy"] = policy
    report["dry_run"] = dry_run
    report["pre_merge_backup"] = str(pre_merge_backup) if pre_merge_backup else None
    return report