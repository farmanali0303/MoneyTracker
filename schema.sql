PRAGMA foreign_keys = ON;

-- ============================================================
-- Base auth tables (MoneyTracker standalone)
-- ============================================================

CREATE TABLE IF NOT EXISTS users (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  username          TEXT    NOT NULL UNIQUE,
  email             TEXT    NOT NULL UNIQUE,
  password_hash     TEXT    NOT NULL,
  role              TEXT    NOT NULL DEFAULT 'viewer' CHECK (role IN ('admin','viewer')),
  is_global_admin   INTEGER NOT NULL DEFAULT 0 CHECK (is_global_admin IN (0,1)),
  active            INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
  created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS sessions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER NOT NULL,
  token      TEXT    NOT NULL UNIQUE,
  expires_at TEXT    NOT NULL,
  created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token);

-- ============================================================
-- Personal Budget Module Schema
-- ============================================================

-- pb_templates
CREATE TABLE IF NOT EXISTS pb_templates (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title               TEXT    NOT NULL,
  type                TEXT    NOT NULL CHECK (type IN ('IN', 'OUT')),
  default_amount      REAL    NOT NULL DEFAULT 0,
  default_day_of_month INTEGER         CHECK (default_day_of_month BETWEEN 1 AND 31),
  category            TEXT,
  is_active           INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
  created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_pb_templates_user ON pb_templates(user_id);

CREATE INDEX IF NOT EXISTS idx_pb_templates_active ON pb_templates(is_active);

-- pb_monthly_entries
CREATE TABLE IF NOT EXISTS pb_monthly_entries (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  month_year          TEXT    NOT NULL,
  title               TEXT    NOT NULL,
  type                TEXT    NOT NULL CHECK (type IN ('IN', 'OUT')),
  estimated_amount    REAL    NOT NULL DEFAULT 0,
  actual_amount       REAL,
  status              TEXT    NOT NULL DEFAULT 'EXPECTED' CHECK (status IN ('EXPECTED', 'SETTLED')),
  transaction_date    TEXT,
  category            TEXT,
  template_id         INTEGER,
  notes               TEXT,
  created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_pb_entries_user ON pb_monthly_entries(user_id);
CREATE INDEX IF NOT EXISTS idx_pb_entries_month ON pb_monthly_entries(user_id, month_year, type);
CREATE INDEX IF NOT EXISTS idx_pb_entries_status ON pb_monthly_entries(user_id, month_year, status);
CREATE INDEX IF NOT EXISTS idx_pb_entries_template ON pb_monthly_entries(template_id);

-- pb_starting_balances
CREATE TABLE IF NOT EXISTS pb_starting_balances (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  month_year          TEXT    NOT NULL,
  starting_amount     REAL    NOT NULL DEFAULT 0,
  notes               TEXT,
  created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  UNIQUE(user_id, month_year)
);

CREATE INDEX IF NOT EXISTS idx_pb_starting_balances_user ON pb_starting_balances(user_id);

-- pb_bank_statements
CREATE TABLE IF NOT EXISTS pb_bank_statements (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  bank_name           TEXT    NOT NULL DEFAULT 'monzo',
  account_name        TEXT,
  filename            TEXT    NOT NULL,
  file_hash           TEXT,
  start_date          TEXT,
  end_date            TEXT,
  transaction_count   INTEGER NOT NULL DEFAULT 0,
  total_money_in      REAL    NOT NULL DEFAULT 0,
  total_money_out     REAL    NOT NULL DEFAULT 0,
  net_flow            REAL    NOT NULL DEFAULT 0,
  currency            TEXT    NOT NULL DEFAULT 'GBP',
  created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_pb_bank_stmt_user ON pb_bank_statements(user_id);
CREATE INDEX IF NOT EXISTS idx_pb_bank_stmt_bank ON pb_bank_statements(bank_name);

-- pb_bank_transactions
CREATE TABLE IF NOT EXISTS pb_bank_transactions (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  statement_id        INTEGER NOT NULL REFERENCES pb_bank_statements(id) ON DELETE CASCADE,
  bank_name           TEXT    NOT NULL DEFAULT 'monzo',
  external_id         TEXT,
  transaction_date    TEXT    NOT NULL,
  transaction_time    TEXT,
  datetime            TEXT,
  type                TEXT,
  name                TEXT,
  emoji               TEXT,
  category            TEXT,
  amount              REAL    NOT NULL DEFAULT 0,
  currency            TEXT    NOT NULL DEFAULT 'GBP',
  local_amount        REAL,
  local_currency      TEXT,
  money_in            REAL    NOT NULL DEFAULT 0,
  money_out           REAL    NOT NULL DEFAULT 0,
  notes               TEXT,
  address             TEXT,
  receipt             TEXT,
  description         TEXT,
  category_split      TEXT,
  raw_data            TEXT,
  created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_pb_bank_tx_user ON pb_bank_transactions(user_id);
CREATE INDEX IF NOT EXISTS idx_pb_bank_tx_stmt ON pb_bank_transactions(statement_id);
CREATE INDEX IF NOT EXISTS idx_pb_bank_tx_date ON pb_bank_transactions(transaction_date);
CREATE INDEX IF NOT EXISTS idx_pb_bank_tx_category ON pb_bank_transactions(category);
CREATE INDEX IF NOT EXISTS idx_pb_bank_tx_bank_ext ON pb_bank_transactions(bank_name, external_id);