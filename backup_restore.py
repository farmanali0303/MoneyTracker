import json
import re
import sqlite3
import shutil
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from repositories.personal_budget_repository import transaction_fingerprint

DB_PATH = Path(__file__).with_name("moneytracker.sqlite")
BACKUP_DIR = Path(__file__).with_name("backups")

# Three backup kinds live side by side in the backups folder:
#   full   -> moneytracker_<ts>[_desc].sqlite       (schema + data, exact copy)
#   schema -> moneytracker_schema_<ts>[_desc].sql   (DDL only)
#   data   -> moneytracker_data_<ts>[_desc].json    (rows only, no schema)
BACKUP_KINDS = ("full", "schema", "data")
_KIND_SUFFIX = {"full": ".sqlite", "schema": ".sql", "data": ".json"}
_BACKUP_SUFFIXES = (".sqlite", ".sql", ".json")

# Auth tokens are short-lived and machine-specific: never exported with data.
_DATA_EXCLUDED_TABLES = {"sessions", "sqlite_sequence"}
# Dependency-safe order for data export/import (parents first).
_DATA_TABLE_ORDER = {
    "users": 1,
    "pb_templates": 2,
    "pb_starting_balances": 3,
    "pb_monthly_entries": 4,
    "pb_bank_statements": 5,
    "pb_bank_transactions": 6,
}
# Children first: the order rows are deleted when replacing data.
_PURGE_ORDER = (
    "pb_bank_transactions",
    "pb_bank_statements",
    "pb_monthly_entries",
    "pb_starting_balances",
    "pb_templates",
)

DATA_FORMAT = "moneytracker-data"
DATA_FORMAT_VERSION = 1


def ensure_backup_dir():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def _safe_label(description):
    """Reduce free text to a filename-safe label (letters, digits, - and _)."""
    if not description:
        return ""
    label = re.sub(r"[^A-Za-z0-9_-]+", "_", str(description).strip()).strip("_")
    return label[:40]


def _backup_path_for(kind, description=None):
    """Timestamped path for a new backup of the given kind."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    parts = ["moneytracker"]
    if kind != "full":
        parts.append(kind)
    parts.append(timestamp)
    label = _safe_label(description)
    if label:
        parts.append(label)
    return BACKUP_DIR / ("_".join(parts) + _KIND_SUFFIX[kind])


def detect_backup_kind(path):
    """Return 'full', 'schema' or 'data' for a backup filename."""
    suffix = Path(path).suffix.lower()
    if suffix == ".sql":
        return "schema"
    if suffix == ".json":
        return "data"
    return "full"


def list_backups():
    """List existing full (.sqlite) backup files sorted by date (newest first)."""
    ensure_backup_dir()
    files = sorted(BACKUP_DIR.glob("moneytracker_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def list_backup_entries():
    """Metadata for every backup file (all kinds), newest first."""
    ensure_backup_dir()
    found = []
    for p in BACKUP_DIR.iterdir():
        if not p.is_file() or not p.name.startswith("moneytracker_"):
            continue
        if p.suffix.lower() not in _BACKUP_SUFFIXES:
            continue
        try:
            stat = p.stat()
        except OSError:
            continue
        found.append((stat.st_mtime, {
            "name": p.name,
            "path": str(p),
            "kind": detect_backup_kind(p),
            "size": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }))
    found.sort(key=lambda item: item[0], reverse=True)
    return [entry for _mtime, entry in found]


def resolve_backup_file(name_or_path):
    """Resolve a backup name or path to a file inside BACKUP_DIR (no traversal)."""
    raw = str(name_or_path or "").strip()
    if not raw:
        raise ValueError("No backup selected")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = BACKUP_DIR / raw
        if not candidate.exists():
            alt = Path(__file__).resolve().parent / raw
            if alt.exists():
                candidate = alt
    try:
        resolved = candidate.resolve()
        backup_root = BACKUP_DIR.resolve()
    except OSError as exc:
        raise ValueError(f"Invalid backup path: {exc}") from exc
    if resolved.parent != backup_root or not resolved.name.startswith("moneytracker_"):
        raise ValueError("Invalid backup path")
    if not resolved.is_file():
        raise ValueError(f"Backup not found: {resolved.name}")
    return resolved


def delete_backup(name_or_path):
    """Delete a backup file from the backups folder."""
    target = resolve_backup_file(name_or_path)
    target.unlink()
    return target


def create_backup(description: str = None):
    """Create a full backup of the current database with a timestamp filename."""
    ensure_backup_dir()
    backup_path = _backup_path_for("full", description)
    shutil.copy2(DB_PATH, backup_path)
    return backup_path


def restore_backup(backup_path):
    """Restore the database from a full backup file. Replaces the current DB.

    Returns the path of the safety backup taken from the current DB first.
    """
    p = Path(backup_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup not found: {p}")
    # Create a new backup of the current DB before overwriting
    pre_restore = create_backup(description="pre_restore")
    shutil.copy2(p, DB_PATH)
    return pre_restore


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
    return {"added": 0, "updated": 0, "skipped": 0, "conflicts": 0, "removed": 0}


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


# ============================================================
# Schema backup (.sql — DDL only, no rows)
# ============================================================

_SCHEMA_OBJECT_ORDER = {"table": 1, "index": 2, "view": 3, "trigger": 4}


def _schema_ddl_objects(conn):
    """Return [(type, name, sql)] for every user schema object, parents first."""
    rows = conn.execute(
        "SELECT type, name, sql FROM main.sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    objects = [(r[0], r[1], r[2]) for r in rows if r[0] in _SCHEMA_OBJECT_ORDER]
    objects.sort(key=lambda o: (_SCHEMA_OBJECT_ORDER[o[0]], o[1]))
    return objects


def create_schema_backup(description=None):
    """Write the database structure (tables, indexes, views, triggers) to a .sql file."""
    ensure_backup_dir()
    conn = sqlite3.connect(str(DB_PATH))
    try:
        objects = _schema_ddl_objects(conn)
    finally:
        conn.close()

    lines = [
        "-- MoneyTracker schema backup",
        f"-- created: {_now_iso()}",
        f"-- objects: {len(objects)}",
        "",
        "PRAGMA foreign_keys = ON;",
        "",
    ]
    for obj_type, name, sql in objects:
        lines.append(f"-- {obj_type}: {name}")
        lines.append(sql.strip().rstrip(";") + ";")
        lines.append("")

    backup_path = _backup_path_for("schema", description)
    backup_path.write_text("\n".join(lines), encoding="utf-8")
    return backup_path


def _is_executable_sql(statement):
    """True when a chunk contains something other than comments/whitespace."""
    for line in statement.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("--"):
            return True
    return False


def _split_sql_script(script):
    """Split a SQL script into complete statements (sqlite3-aware, comment-safe)."""
    statements = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement and _is_executable_sql(statement):
                statements.append(statement)
            buffer = ""
    tail = buffer.strip()
    if tail and _is_executable_sql(tail):
        statements.append(tail)
    return statements


def _open_scratch_db(statements):
    """Execute DDL on an in-memory database to validate and inspect it."""
    scratch = sqlite3.connect(":memory:")
    try:
        for statement in statements:
            scratch.execute(statement)
    except sqlite3.Error as exc:
        scratch.close()
        raise ValueError(f"Backup schema is not valid SQL: {exc}") from exc
    return scratch


def _scratch_objects(scratch):
    """[(type, name, sql)] for schema objects in the scratch database, parents first."""
    rows = scratch.execute(
        "SELECT type, name, sql FROM main.sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    objects = [(r[0], r[1], r[2]) for r in rows if r[0] in _SCHEMA_OBJECT_ORDER]
    objects.sort(key=lambda o: (_SCHEMA_OBJECT_ORDER[o[0]], o[1]))
    return objects


def _column_defs(conn, schema, table):
    """Ordered column definitions for schema.table (name/type/notnull/default/pk)."""
    rows = conn.execute(f'PRAGMA "{schema}".table_info("{table}")').fetchall()
    return [
        {
            "name": row[1],
            "type": row[2],
            "notnull": bool(row[3]),
            "default": row[4],
            "pk": int(row[5]),
        }
        for row in rows
    ]


def _with_if_not_exists(sql, obj_type):
    """Rewrite CREATE <type> → CREATE <type> IF NOT EXISTS (idempotent apply)."""
    pattern = re.compile(
        rf"^\s*CREATE\s+(UNIQUE\s+|TEMP\s+|TEMPORARY\s+)*{obj_type}\s+(IF\s+NOT\s+EXISTS\s+)?",
        re.IGNORECASE,
    )

    def repl(match):
        return f"CREATE {match.group(1) or ''}{obj_type} IF NOT EXISTS "

    return pattern.sub(repl, sql, count=1)


def _add_column_sql(table, col):
    """Build ALTER TABLE ... ADD COLUMN for a backup column. Returns (sql, warning)."""
    if col["pk"]:
        return None, f'{table}.{col["name"]}: PRIMARY KEY column cannot be added to an existing table; skipped.'
    parts = [f'"{col["name"]}"']
    if col["type"]:
        parts.append(col["type"])
    warning = None
    if col["notnull"]:
        if col["default"] is None:
            warning = (
                f'{table}.{col["name"]}: added as nullable '
                "(NOT NULL needs a default value to backfill existing rows)."
            )
        else:
            parts.append("NOT NULL")
    if col["default"] is not None:
        parts.append(f"DEFAULT {col['default']}")
    return f'ALTER TABLE main."{table}" ADD COLUMN ' + " ".join(parts), warning


def _merge_missing_columns(conn, scratch, table, counts, notes):
    """ALTER TABLE ADD COLUMN for every backup column the live table lacks."""
    live_cols = set(_table_columns(conn, "main", table))
    added = 0
    for col in _column_defs(scratch, "main", table):
        if col["name"] in live_cols:
            continue
        sql, warning = _add_column_sql(table, col)
        if warning:
            notes.append(warning)
        if not sql:
            counts["skipped"] += 1
            continue
        conn.execute(sql)
        added += 1
        notes.append(f'{table}: column "{col["name"]}" added.')
    if added:
        counts["updated"] += added
    else:
        counts["skipped"] += 1


def _schema_merge_into(conn, scratch, report):
    """Create missing tables/indexes/views/triggers and add missing columns."""
    tables = report["tables"]
    notes = report["notes"]
    live_objects = {
        (r[0], r[1]) for r in conn.execute(
            "SELECT type, name FROM main.sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }

    for obj_type, name, sql in _scratch_objects(scratch):
        counts = tables.setdefault(name, _new_counts())
        if (obj_type, name) in live_objects:
            if obj_type == "table":
                _merge_missing_columns(conn, scratch, name, counts, notes)
            else:
                counts["skipped"] += 1
            continue
        conn.execute(_with_if_not_exists(sql, obj_type.upper()))
        counts["added"] += 1
        notes.append(f"{obj_type}: {name} created.")


def _schema_replace_into(conn, statements, scratch, report):
    """Drop every existing object (all data is lost), then rebuild from the backup."""
    tables = report["tables"]
    notes = report["notes"]
    existing = conn.execute(
        "SELECT type, name FROM main.sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()

    # Triggers and views hold no data: drop them first, then the tables
    # (their indexes disappear with them).
    for obj_type in ("trigger", "view"):
        for row in [r for r in existing if r[0] == obj_type]:
            conn.execute(f'DROP {obj_type.upper()} IF EXISTS main."{row[1]}"')
            tables.setdefault(row[1], _new_counts())["removed"] += 1
    for row in [r for r in existing if r[0] == "table"]:
        try:
            row_count = conn.execute(f'SELECT COUNT(*) FROM main."{row[1]}"').fetchone()[0]
        except sqlite3.Error:
            row_count = 0
        conn.execute(f'DROP TABLE IF EXISTS main."{row[1]}"')
        tables.setdefault(row[1], _new_counts())["removed"] += 1
        notes.append(f"{row[1]}: dropped ({row_count} row(s) removed).")

    for statement in statements:
        conn.execute(statement)

    scratch_tables = {
        r[0] for r in scratch.execute(
            "SELECT name FROM main.sqlite_master WHERE type='table'"
        ).fetchall()
    }
    for obj_type, name, _sql in _scratch_objects(scratch):
        tables.setdefault(name, _new_counts())["added"] += 1

    # A schema backup carries no rows: without an account nobody could sign in.
    if "users" in scratch_tables:
        remaining = conn.execute("SELECT COUNT(*) FROM main.users").fetchone()[0]
        if remaining == 0:
            from werkzeug.security import generate_password_hash

            conn.execute(
                "INSERT INTO main.users(username, email, password_hash, role, is_global_admin, active) "
                "VALUES(?,?,?,?,?,1)",
                ("admin", "admin@example.com", generate_password_hash("admin123"), "admin", 1),
            )
            notes.append(
                "users: no accounts in the restored schema — seeded the default admin login "
                "(admin / admin123). Change this password."
            )



def restore_schema_backup(backup_path, mode="replace", dry_run=False):
    """
    Restore the database *structure* from a schema backup (.sql).

    mode="replace" drops every existing object (ALL data is lost) and rebuilds
    the schema from the backup.  mode="merge" keeps existing tables and data:
    missing tables, indexes, views, triggers and columns are added instead.
    `dry_run=True` computes the same report inside a rolled-back transaction.
    """
    p = Path(backup_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup not found: {p}")
    if mode not in ("replace", "merge"):
        raise ValueError(f"Unknown restore mode: {mode}")

    raw = p.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError("Backup is not a text SQL schema file")
    statements = _split_sql_script(raw.decode("utf-8", errors="replace"))
    if not statements:
        raise ValueError("Schema backup contains no SQL statements")

    scratch = _open_scratch_db(statements)
    report = {"tables": {}, "notes": [], "mode": mode, "kind": "schema", "dry_run": dry_run}
    pre_backup = None
    try:
        if not dry_run:
            pre_backup = create_backup(description=f"pre_schema_{mode}")
        conn = sqlite3.connect(str(DB_PATH))
        conn.isolation_level = None  # manual transaction control
        try:
            conn.execute("PRAGMA foreign_keys = OFF" if mode == "replace" else "PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                if mode == "replace":
                    _schema_replace_into(conn, statements, scratch, report)
                else:
                    _schema_merge_into(conn, scratch, report)
                conn.execute("ROLLBACK" if dry_run else "COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                try:
                    conn.execute("PRAGMA foreign_keys = ON")
                except sqlite3.Error:
                    pass
        finally:
            conn.close()
    finally:
        scratch.close()

    report["totals"] = _total_counts(report["tables"])
    report["pre_backup"] = str(pre_backup) if pre_backup else None
    return report



# ============================================================
# Data-only backup (.json — rows only, no schema)
# ============================================================

def _json_safe_value(value):
    """Make a column value JSON-serialisable (BLOBs become text/hex)."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return bytes(value).hex()
    return str(value)


def _data_table_names(conn):
    """User tables that belong in a data-only backup, parents first."""
    rows = conn.execute(
        "SELECT name FROM main.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    names = [r[0] for r in rows if r[0] not in _DATA_EXCLUDED_TABLES]
    return sorted(names, key=lambda n: (_DATA_TABLE_ORDER.get(n, 99), n))


def create_data_backup(description=None):
    """Write every table's rows (no schema, no auth sessions) to a .json file."""
    ensure_backup_dir()
    conn = sqlite3.connect(str(DB_PATH))
    try:
        table_order = _data_table_names(conn)
        tables = {}
        counts = {}
        for table in table_order:
            cur = conn.execute(f'SELECT * FROM main."{table}"')
            cols = [d[0] for d in cur.description or []]
            rows = [
                {c: _json_safe_value(v) for c, v in zip(cols, tuple(row))}
                for row in cur.fetchall()
            ]
            tables[table] = rows
            counts[table] = len(rows)
    finally:
        conn.close()

    payload = {
        "format": DATA_FORMAT,
        "format_version": DATA_FORMAT_VERSION,
        "app": "MoneyTracker",
        "created_at": _now_iso(),
        "table_order": table_order,
        "counts": counts,
        "tables": tables,
    }
    backup_path = _backup_path_for("data", description)
    backup_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return backup_path


def _load_data_payload(path):
    """Read and validate a data-only backup file."""
    p = Path(path)
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Backup is not a readable data backup: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("format") != DATA_FORMAT:
        raise ValueError("Backup is not a MoneyTracker data backup")
    if not isinstance(payload.get("tables"), dict):
        raise ValueError("Backup is missing its table data")
    return payload


def _payload_table_names(payload):
    """Tables contained in a data payload, parents first."""
    tables = payload.get("tables") or {}
    return sorted(tables.keys(), key=lambda n: (_DATA_TABLE_ORDER.get(n, 99), n))


def _payload_to_temp_db(payload, table_names):
    """
    Materialise a data payload as a scratch SQLite database.

    The scratch file uses the live schema's DDL, so the regular merge engine
    (merge_backup) can ATTACH it as `bk` and fold the rows in exactly like a
    full-backup merge: natural-key matching, statement folding, fingerprint
    transaction de-duplication.  Returns (db_path, temp_dir).
    """
    tmpdir = tempfile.mkdtemp(prefix="mt_data_backup_")
    tmp_path = Path(tmpdir) / "data_backup.sqlite"
    main = sqlite3.connect(str(DB_PATH))
    scratch = sqlite3.connect(str(tmp_path))
    try:
        for table in table_names:
            if table in _DATA_EXCLUDED_TABLES:
                continue
            ddl_row = main.execute(
                "SELECT sql FROM main.sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not ddl_row or not ddl_row[0]:
                continue
            scratch.execute(ddl_row[0])
            columns = [r[1] for r in scratch.execute(f'PRAGMA main.table_info("{table}")').fetchall()]
            for raw in payload["tables"].get(table) or []:
                if not isinstance(raw, dict):
                    continue
                common = [c for c in columns if c in raw]
                if not common:
                    continue
                cols_sql = ", ".join(f'"{c}"' for c in common)
                marks = ", ".join("?" for _ in common)
                scratch.execute(
                    f'INSERT INTO "{table}" ({cols_sql}) VALUES ({marks})',
                    [raw.get(c) for c in common],
                )
        scratch.commit()
    finally:
        scratch.close()
        main.close()
    return tmp_path, tmpdir



def _map_or_add_users(conn, user_rows, report):
    """
    Map backup user ids to live ids for a data replace.

    Existing accounts are never overwritten (password, role and admin flag stay
    exactly as they are); accounts that exist only in the backup are added.
    Returns {backup user id: live user id}.
    """
    counts = report["tables"].setdefault("users", _new_counts())
    notes = report["notes"]
    user_map = {}

    live_cols = _table_columns(conn, "main", "users")
    id_cols = [c for c in ("id", "username", "email") if c in live_cols]
    if not id_cols:
        notes.append("users: live users table has no identifiable columns; skipped.")
        return user_map

    index = {}
    for row in _fetch_rows(conn, "main", "users", id_cols):
        if row.get("username") is not None:
            index[("username", row["username"])] = row["id"]
        if row.get("email"):
            index[("email", row["email"])] = row["id"]

    for raw in user_rows:
        if not isinstance(raw, dict):
            continue
        backup_id = raw.get("id")
        username = raw.get("username")
        email = raw.get("email")
        match = index.get(("username", username))
        if match is None and email:
            match = index.get(("email", email))
        if match is not None:
            if backup_id is not None:
                user_map[backup_id] = match
            counts["skipped"] += 1
            continue

        common = [c for c in live_cols if c in raw and c != "id"]
        if not common:
            counts["skipped"] += 1
            continue
        try:
            new_id = _insert_row(conn, "users", raw, common)
        except sqlite3.IntegrityError:
            counts["skipped"] += 1
            notes.append(f'users: "{username}" could not be added (username or email already in use).')
            continue
        if username is not None:
            index[("username", username)] = new_id
        if email:
            index[("email", email)] = new_id
        if backup_id is not None:
            user_map[backup_id] = new_id
        counts["added"] += 1
    return user_map


def _insert_payload_rows(conn, table, rows, user_map, default_user_id, counts, notes):
    """Insert backup rows into an already-emptied table, remapping user ids.

    Ids are kept as-is (the table is empty, so nothing collides): statement_id
    and template_id references between backup rows therefore stay valid and
    only user_id has to be translated.
    """
    live_cols = _table_columns(conn, "main", table)
    has_user = "user_id" in live_cols
    unresolved = 0
    integrity_errors = 0

    for raw in rows:
        if not isinstance(raw, dict):
            counts["skipped"] += 1
            continue
        row = dict(raw)
        if has_user:
            value = row.get("user_id")
            if value in user_map:
                row["user_id"] = user_map[value]
            elif default_user_id:
                row["user_id"] = default_user_id
            else:
                unresolved += 1
                counts["skipped"] += 1
                continue

        common = [c for c in live_cols if c in row]
        if not common:
            counts["skipped"] += 1
            continue
        cols_sql = ", ".join(f'"{c}"' for c in common)
        marks = ", ".join("?" for _ in common)
        try:
            conn.execute(
                f'INSERT INTO main."{table}" ({cols_sql}) VALUES ({marks})',
                [row.get(c) for c in common],
            )
        except sqlite3.IntegrityError as exc:
            counts["skipped"] += 1
            integrity_errors += 1
            if integrity_errors <= 5:
                notes.append(f"{table}: row skipped ({exc}).")
            continue
        counts["added"] += 1

    if integrity_errors > 5:
        notes.append(f"{table}: {integrity_errors} row(s) skipped in total due to constraint errors.")
    if unresolved:
        notes.append(
            f"{table}: {unresolved} row(s) skipped because their user could not be matched to an account."
        )


def _replace_data_into(conn, payload, default_user_id, report):
    """Clear the budget tables and load the backup rows (schema untouched)."""
    tables = report["tables"]
    notes = report["notes"]
    payload_tables = payload.get("tables") or {}
    live_tables = {
        r[0] for r in conn.execute("SELECT name FROM main.sqlite_master WHERE type='table'").fetchall()
    }

    user_map = {}
    if "users" in payload_tables:
        user_map = _map_or_add_users(conn, payload_tables.get("users") or [], report)

    # Children first, so foreign keys stay satisfied.
    for table in _PURGE_ORDER:
        if table not in live_tables:
            continue
        cur = conn.execute(f'DELETE FROM main."{table}"')
        entry = tables.setdefault(table, _new_counts())
        entry["removed"] = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        if table not in payload_tables:
            notes.append(f"{table}: not in backup — table cleared.")

    insert_order = (
        "pb_templates",
        "pb_starting_balances",
        "pb_monthly_entries",
        "pb_bank_statements",
        "pb_bank_transactions",
    )
    for table in insert_order:
        if table not in payload_tables:
            continue
        if table not in live_tables:
            notes.append(f"{table}: table not present in the live database; skipped.")
            continue
        entry = tables.setdefault(table, _new_counts())
        _insert_payload_rows(
            conn, table, payload_tables.get(table) or [], user_map, default_user_id, entry, notes
        )

    if "pb_bank_statements" in live_tables:
        statement_ids = [
            r[0] for r in conn.execute("SELECT id FROM main.pb_bank_statements").fetchall()
        ]
        if statement_ids:
            _recompute_statement_summaries(conn, statement_ids)



def restore_data_backup(
    backup_path,
    mode="replace",
    policy="current",
    dry_run=False,
    default_user_id=None,
):
    """
    Restore rows only from a data backup (.json).  The schema is never changed.

    mode="merge"   -> same natural-key merge as merge_backup(): rows only in the
                      backup are added, rows in both keep the current values
                      (policy="current") or take the backup's (policy="backup"),
                      overlapping statements fold together and transactions are
                      de-duplicated by fingerprint.
    mode="replace" -> the budget tables are cleared and the backup rows loaded.
                      User accounts are kept: backup rows are re-attributed to
                      the matching account (by username), unknown accounts are
                      added without overwriting existing credentials.
    `dry_run=True` computes the same report inside a rolled-back transaction.
    """
    p = Path(backup_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup not found: {p}")
    if mode not in ("replace", "merge"):
        raise ValueError(f"Unknown restore mode: {mode}")
    if policy not in ("current", "backup"):
        raise ValueError(f"Unknown merge policy: {policy}")
    payload = _load_data_payload(p)

    if mode == "merge":
        tmp_path, tmpdir = _payload_to_temp_db(payload, _payload_table_names(payload))
        try:
            report = merge_backup(
                tmp_path,
                policy=policy,
                dry_run=dry_run,
                default_user_id=default_user_id,
            )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        report["mode"] = "merge"
        report["kind"] = "data"
        report["pre_backup"] = report.get("pre_merge_backup")
        return report

    report = {"tables": {}, "notes": [], "mode": "replace", "kind": "data", "dry_run": dry_run}
    pre_backup = None
    if not dry_run:
        pre_backup = create_backup(description="pre_data_replace")
    conn = sqlite3.connect(str(DB_PATH))
    conn.isolation_level = None  # manual transaction control
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        try:
            _replace_data_into(conn, payload, default_user_id, report)
            conn.execute("ROLLBACK" if dry_run else "COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()

    report["totals"] = _total_counts(report["tables"])
    report["pre_backup"] = str(pre_backup) if pre_backup else None
    return report

