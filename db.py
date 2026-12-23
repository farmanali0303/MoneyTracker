import sqlite3
from pathlib import Path
from werkzeug.security import generate_password_hash

DB_PATH = Path(__file__).with_name("moneytracker.sqlite")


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


def _ensure_table(conn: sqlite3.Connection, name: str, create_sql: str) -> None:
    if not _table_exists(conn, name):
        conn.executescript(create_sql)


def init_db():
    schema_path = Path(__file__).with_name("schema.sql")
    with get_conn() as conn:
        conn.executescript(schema_path.read_text(encoding="utf-8"))


def seed_if_empty():
    with get_conn() as conn:
        u = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if u == 0:
            conn.execute(
                "INSERT INTO users(username, email, password_hash, role, is_global_admin, active) "
                "VALUES(?,?,?,?,?,1)",
                ("admin", "admin@example.com", generate_password_hash("admin123"), "admin", 1),
            )