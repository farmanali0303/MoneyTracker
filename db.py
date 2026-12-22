import sqlite3
from pathlib import Path
from werkzeug.security import generate_password_hash

DB_PATH = Path(__file__).with_name("bc.sqlite")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    result = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return bool(result)


def _colnames(conn: sqlite3.Connection, table: str) -> list[str]:
    if not _table_exists(conn, table):
        return []
    try:
        return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    except Exception:
        return []


def _add_column_if_missing(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    """
    ddl example: "updated_at TEXT"
    """
    cols = _colnames(conn, table)
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl};")


def _ensure_table(conn: sqlite3.Connection, name: str, create_sql: str) -> None:
    """
    Create a table if it does not already exist.
    create_sql should be a full CREATE TABLE ... statement.
    """
    if not _table_exists(conn, name):
        conn.executescript(create_sql)


def init_db():
    """
    Creates tables and applies safe migrations for older DB files.
    """
    schema_path = Path(__file__).with_name("schema.sql")

    with get_conn() as conn:
        # -----------------------------------------------------
        # 0) PRE-MIGRATION (before schema.sql)
        # -----------------------------------------------------
        if _table_exists(conn, "payments"):
            cols = _colnames(conn, "payments")
            if "is_deleted" not in cols:
                conn.execute("ALTER TABLE payments ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0;")
            if "deleted_at" not in cols:
                conn.execute("ALTER TABLE payments ADD COLUMN deleted_at TEXT;")
            if "deleted_by" not in cols:
                conn.execute("ALTER TABLE payments ADD COLUMN deleted_by INTEGER;")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE payments ADD COLUMN updated_at TEXT;")
            if "updated_by" not in cols:
                conn.execute("ALTER TABLE payments ADD COLUMN updated_by INTEGER;")
            if "created_by" not in cols:
                conn.execute("ALTER TABLE payments ADD COLUMN created_by INTEGER;")

        if _table_exists(conn, "expenses"):
            cols = _colnames(conn, "expenses")
            if "is_deleted" not in cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0;")
            if "deleted_at" not in cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN deleted_at TEXT;")
            if "deleted_by" not in cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN deleted_by INTEGER;")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN updated_at TEXT;")
            if "updated_by" not in cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN updated_by INTEGER;")
            if "created_by" not in cols:
                conn.execute("ALTER TABLE expenses ADD COLUMN created_by INTEGER;")

        # -----------------------------------------------------
        # 1) Apply base schema (tables, indexes, etc.)
        # -----------------------------------------------------
        conn.executescript(schema_path.read_text(encoding="utf-8"))

        # -----------------------------------------------------
        # 2) SAFE MIGRATIONS (for databases from older versions)
        # -----------------------------------------------------

        # --- committees columns ---
        # --- committees columns ---
        if _table_exists(conn, "committees"):
            cols = _colnames(conn, "committees")
            if "created_by" not in cols:
                conn.execute("ALTER TABLE committees ADD COLUMN created_by INTEGER;")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE committees ADD COLUMN updated_at TEXT;")
            if "updated_by" not in cols:
                conn.execute("ALTER TABLE committees ADD COLUMN updated_by INTEGER;")
            # NEW: default_cycle_days (fixed length for all cycles in this committee)
            if "default_cycle_days" not in cols:
                conn.execute("ALTER TABLE committees ADD COLUMN default_cycle_days INTEGER NOT NULL DEFAULT 30;")
            # NEW: perday_amount for committee (all cycles use this)
            if "perday_amount" not in cols:
                conn.execute("ALTER TABLE committees ADD COLUMN perday_amount INTEGER NOT NULL DEFAULT 3000;")

        # --- members columns ---
        if _table_exists(conn, "members"):
            cols = _colnames(conn, "members")
            if "created_by" not in cols:
                conn.execute("ALTER TABLE members ADD COLUMN created_by INTEGER;")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE members ADD COLUMN updated_at TEXT;")
            if "updated_by" not in cols:
                conn.execute("ALTER TABLE members ADD COLUMN updated_by INTEGER;")

        # --- cycles columns ---
        if _table_exists(conn, "cycles"):
            cols = _colnames(conn, "cycles")
            if "committee_id" not in cols:
                conn.execute("ALTER TABLE cycles ADD COLUMN committee_id INTEGER;")
            if "created_by" not in cols:
                conn.execute("ALTER TABLE cycles ADD COLUMN created_by INTEGER;")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE cycles ADD COLUMN updated_at TEXT;")
            if "updated_by" not in cols:
                conn.execute("ALTER TABLE cycles ADD COLUMN updated_by INTEGER;")

        # --- users table migrations (CRITICAL) ---
        if _table_exists(conn, "users"):
            cols = _colnames(conn, "users")

            if "is_global_admin" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN is_global_admin INTEGER NOT NULL DEFAULT 0;")

            if "role" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'viewer';")

            if "email" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT '';")
                # Backfill email from username for existing users
                conn.execute("UPDATE users SET email = username || '@local' WHERE email = '';")
                # Make unique after backfill
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email);")

            if "updated_at" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));")

            conn.execute("UPDATE users SET role='admin' WHERE is_global_admin=1;")
            conn.execute("UPDATE users SET role='viewer' WHERE role IS NULL OR TRIM(role)='';")

        # --- committee_members: ensure sort_order exists ---
        if _table_exists(conn, "committee_members"):
            cols = _colnames(conn, "committee_members")
            if "sort_order" not in cols:
                conn.execute("ALTER TABLE committee_members ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 100000;")

        # --- Personal Budget: add user_id columns for data isolation ---
        # pb_templates
        if _table_exists(conn, "pb_templates"):
            cols = _colnames(conn, "pb_templates")
            if "user_id" not in cols:
                conn.execute("ALTER TABLE pb_templates ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_templates_user ON pb_templates(user_id);")

        # pb_monthly_entries
        if _table_exists(conn, "pb_monthly_entries"):
            cols = _colnames(conn, "pb_monthly_entries")
            if "user_id" not in cols:
                conn.execute("ALTER TABLE pb_monthly_entries ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_entries_user ON pb_monthly_entries(user_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_entries_month ON pb_monthly_entries(user_id, month_year, type);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_entries_status ON pb_monthly_entries(user_id, month_year, status);")

        # pb_starting_balances
        if _table_exists(conn, "pb_starting_balances"):
            cols = _colnames(conn, "pb_starting_balances")
            if "user_id" not in cols:
                conn.execute("ALTER TABLE pb_starting_balances ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_starting_balances_user ON pb_starting_balances(user_id);")
                # Note: Can't add UNIQUE constraint via ALTER, will be handled in schema.sql for new DBs

        # pb_bank_statements
        if _table_exists(conn, "pb_bank_statements"):
            cols = _colnames(conn, "pb_bank_statements")
            if "user_id" not in cols:
                conn.execute("ALTER TABLE pb_bank_statements ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_bank_stmt_user ON pb_bank_statements(user_id);")

        # pb_bank_transactions
        if _table_exists(conn, "pb_bank_transactions"):
            cols = _colnames(conn, "pb_bank_transactions")
            if "user_id" not in cols:
                conn.execute("ALTER TABLE pb_bank_transactions ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pb_bank_tx_user ON pb_bank_transactions(user_id);")

        # --- Ensure committee_users exists (extra safety) ---
        conn.execute("""
        CREATE TABLE IF NOT EXISTS committee_users (
          committee_id INTEGER NOT NULL,
          user_id INTEGER NOT NULL,
          role TEXT NOT NULL CHECK(role IN ('admin','editor','viewer')),
          PRIMARY KEY (committee_id, user_id),
          FOREIGN KEY (committee_id) REFERENCES committees(id) ON DELETE CASCADE,
          FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """)

# --- Ensure payment_adjustments table exists (for deductions / adjustments) ---
        _ensure_table(conn, "payment_adjustments", """
CREATE TABLE IF NOT EXISTS payment_adjustments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  committee_id INTEGER NOT NULL,
  cycle_id TEXT NOT NULL,
  member_id INTEGER NOT NULL,
  days_delta INTEGER NOT NULL,
  amount_delta INTEGER NOT NULL,
  reason TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  created_by INTEGER,
  is_deleted INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1)),
  deleted_at TEXT,
  deleted_by INTEGER,
  FOREIGN KEY (committee_id) REFERENCES committees(id) ON DELETE CASCADE,
  FOREIGN KEY (cycle_id, committee_id) REFERENCES cycles(id, committee_id) ON DELETE CASCADE,
  FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_adjustments_lookup 
ON payment_adjustments(committee_id, cycle_id, member_id) 
WHERE is_deleted = 0;
""")

# --- Ensure skip_days table exists ---
        _ensure_table(conn, "skip_days", """
CREATE TABLE IF NOT EXISTS skip_days (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  committee_id INTEGER NOT NULL,
  cycle_id TEXT NOT NULL,
  skip_date TEXT NOT NULL,

  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  created_by INTEGER,

  is_deleted INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1)),
  deleted_at TEXT,
  deleted_by INTEGER,

  FOREIGN KEY (committee_id) REFERENCES committees(id) ON DELETE CASCADE,
  FOREIGN KEY (cycle_id, committee_id) REFERENCES cycles(id, committee_id) ON DELETE CASCADE
);
-- Note: Partial index cannot be created inside CREATE TABLE in all SQLite versions, 
-- but _ensure_table runs exec_script, so we can append it here:
CREATE UNIQUE INDEX IF NOT EXISTS idx_skip_days_unique_active
ON skip_days(committee_id, cycle_id, skip_date)
WHERE is_deleted = 0;

CREATE INDEX IF NOT EXISTS idx_skip_days_cc_cycle
ON skip_days(committee_id, cycle_id)
WHERE is_deleted = 0;
""")

        # --- Ensure cycle_skipped_days table exists (for holiday/skip days) ---
        _ensure_table(conn, "cycle_skipped_days", """
CREATE TABLE IF NOT EXISTS cycle_skipped_days (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  committee_id INTEGER NOT NULL,
  cycle_id TEXT NOT NULL,
  day_date TEXT NOT NULL,
  UNIQUE (committee_id, cycle_id, day_date)
);
""")


def seed_if_empty():
    """
    Seeds default data ONLY if database is empty.
    """
    from datetime import date

    with get_conn() as conn:
        # Default committee - safely check table exists
        if not _table_exists(conn, "committees"):
            conn.execute(
                "CREATE TABLE committees ("
                "id INTEGER PRIMARY KEY, "
                "name TEXT NOT NULL, "
                "description TEXT, "
                "active INTEGER DEFAULT 1, "
                "default_cycle_days INTEGER NOT NULL DEFAULT 30, "
                "perday_amount INTEGER NOT NULL DEFAULT 3000)"
            )
            conn.execute(
                "INSERT INTO committees (name, description) VALUES ('General', 'Default committee')"
            )
            # Ensure committee_settings table exists
            conn.execute(
                "CREATE TABLE IF NOT EXISTS committee_settings (\n"
                "  committee_id INTEGER NOT NULL,\n"
                "  active_cycle_id TEXT NOT NULL DEFAULT '',\n"
                "  PRIMARY KEY (committee_id)\n"
                ")"
            )
            c = 1
        else:
            try:
                c = conn.execute("SELECT COUNT(*) AS n FROM committees").fetchone()["n"]
            except sqlite3.OperationalError:
                c = 0
        if c == 0:
            default_days = 30
            default_perday = 3000  # Default daily amount
            conn.execute(
                "INSERT INTO committees(name, active, created_by, default_cycle_days, perday_amount) "
                "VALUES(?,1,NULL,?,?)",
                ("Default Committee", default_days, default_perday),
            )

        committee_row = conn.execute(
            "SELECT id, default_cycle_days, COALESCE(perday_amount, 3000) AS perday_amount FROM committees ORDER BY id ASC LIMIT 1"  # Added perday_amount
        ).fetchone()
        committee_id = committee_row["id"]
        default_cycle_days = committee_row["default_cycle_days"] or 30
        perday_amount = committee_row["perday_amount"] or 3000  # Get perday_amount

        # committee_settings
        if not _table_exists(conn, "committee_settings"):
            conn.execute(
                "CREATE TABLE committee_settings (\n"
                "  committee_id INTEGER NOT NULL,\n"
                "  active_cycle_id TEXT NOT NULL DEFAULT '',\n"
                "  PRIMARY KEY (committee_id)\n"
                ")"
            )
        conn.execute(
            "INSERT OR IGNORE INTO committee_settings(committee_id, active_cycle_id) VALUES(?, '')",
            (committee_id,),
        )

        # Default admin user if none exist
        u = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if u == 0:
            conn.execute(
                "INSERT INTO users(username, password_hash, role, is_global_admin, active) "
                "VALUES(?,?,?,?,1)",
                ("admin", generate_password_hash("admin123"), "admin", 1),
            )

        # Ensure the admin has access to the default committee (safely)
        admin_row = conn.execute(
            "SELECT id FROM users WHERE username='admin'"
        ).fetchone()
        if admin_row:
            admin_id = admin_row["id"]
            conn.execute(
                "INSERT OR IGNORE INTO committee_users(committee_id, user_id, role) "
                "VALUES(?,?, 'admin')",
                (committee_id, admin_id),
            )

        # Seed members if empty
        m = conn.execute("SELECT COUNT(*) AS n FROM members").fetchone()["n"]
        if m == 0:
            conn.executemany(
                "INSERT INTO members(name, active, created_by) VALUES(?,1,NULL)",
                [("Ali",), ("Usman",), ("Hira",)],
            )

        # Seed committee roster if empty
        cm = conn.execute(
            "SELECT COUNT(*) AS n FROM committee_members WHERE committee_id=?",
            (committee_id,),
        ).fetchone()["n"]
        if cm == 0:
            ids = conn.execute("SELECT id FROM members WHERE active=1").fetchall()
            conn.executemany(
                "INSERT OR IGNORE INTO committee_members(committee_id, member_id, active) "
                "VALUES (?,?,1)",
                [(committee_id, r["id"]) for r in ids],
            )

        # Ensure at least one cycle for committee
        cy = conn.execute(
            "SELECT COUNT(*) AS n FROM cycles WHERE committee_id=?",
            (committee_id,),
        ).fetchone()["n"]
        if cy == 0:
            today = date.today().isoformat()
            cycle_no = 1
            cid = str(cycle_no)
            conn.execute(
                "INSERT INTO cycles("
                "id, committee_id, cycle_no, start_date, days, daily_amount, status, created_by"
                ") VALUES(?,?,?,?,?,?, 'ACTIVE', NULL)",
                (cid, committee_id, cycle_no, today, default_cycle_days, perday_amount),  # Use perday_amount instead of 3000
            )
            conn.execute(
                "UPDATE committee_settings SET active_cycle_id=? WHERE committee_id=?",
                (cid, committee_id),
            )

        # --- Personal Budget Seed Data ---
        # Seed Budget Accounts
        acc_count = conn.execute("SELECT COUNT(*) AS n FROM budget_accounts").fetchone()["n"]
        if acc_count == 0:
            conn.execute(
                "INSERT INTO budget_accounts(name, type, starting_balance, active) VALUES(?, ?, ?, 1)",
                ("Cash", "cash", 0)
            )
            conn.execute(
                "INSERT INTO budget_accounts(name, type, starting_balance, active) VALUES(?, ?, ?, 1)",
                ("Bank Account", "bank", 0)
            )

        # Seed Budget Categories
        cat_count = conn.execute("SELECT COUNT(*) AS n FROM budget_categories").fetchone()["n"]
        if cat_count == 0:
            income_cats = [("Salary", 1), ("Bonus", 2), ("Gift", 3)]
            expense_cats = [("Food", 1), ("Rent", 2), ("Transport", 3), ("Utilities", 4), ("Entertainment", 5)]
            
            conn.executemany(
                "INSERT INTO budget_categories(name, kind, sort_order, active) VALUES(?, 'income', ?, 1)",
                income_cats
            )
            conn.executemany(
                "INSERT INTO budget_categories(name, kind, sort_order, active) VALUES(?, 'expense', ?, 1)",
                expense_cats
            )

        # Seed Budget Income Sources
        source_count = conn.execute("SELECT COUNT(*) AS n FROM budget_income_sources").fetchone()["n"]
        if source_count == 0:
            conn.execute(
                "INSERT INTO budget_income_sources(name, source_type, active) VALUES(?, ?, 1)",
                ("Primary Job", "employment")
            )
