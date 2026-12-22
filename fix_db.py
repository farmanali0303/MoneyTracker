#!/usr/bin/env python3
import sys
import os

db_path = r"I:\Git\AntiGravityApps\MoneyTracker\db.py"

# Read current file
with open(db_path, "r") as f:
    content = f.read()

# Find and replace the seed_if_empty function
old_func = """def seed_if_empty():
    """Seed default data into empty tables."""
    with get_conn() as conn:
        # Default committee - safely check table exists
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
            conn.commit()

        # Seed users if empty
        u = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if u == 0:
            pw = hash_password("default123")
            conn.execute(
                "INSERT INTO users (username, password_hash, role, is_global_admin, active) VALUES ('admin', pw, 'admin', 1, 1)"
            )
            conn.commit()"""

new_func = '''def seed_if_empty():
    """Seed default data into empty tables."""
    with get_conn() as conn:
        # Ensure committees table exists
        if not _table_exists(conn, "committees"):
            conn.execute(
                "CREATE TABLE committees ("
                "id INTEGER PRIMARY KEY, "
                "name TEXT NOT NULL, "
                "description TEXT, "
                "active INTEGER DEFAULT 1)"
            )
            conn.execute(
                "INSERT INTO committees (name, description) VALUES ('General', 'Default committee')"
            )
            conn.commit()

        # Seed users if empty
        u = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if u == 0:
            pw = hash_password("default123")
            conn.execute(
                "INSERT INTO users (username, password_hash, role, is_global_admin, active) VALUES ('admin', pw, 'admin', 1, 1)"
            )
            conn.commit()'''

if old_func in content:
    content = content.replace(old_func, new_func)
    with open(db_path, "w") as f:
        f.write(content)
    print("Fixed seed_if_empty function")
else:
    print("OLD FUNCTION NOT FOUND - checking what's there")
    # Show context
    idx = content.find("def seed_if_empty")
    if idx >= 0:
        print(content[idx:idx+800])
    else:
        print("def seed_if_empty not found in file")