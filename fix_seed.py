#!/usr/bin/env python3
import re

db_path = r"I:\Git\AntiGravityApps\MoneyTracker\db.py"
content = open(db_path).read()

old = """    # Default committee - safely check table exists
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
            )"""

new = """    with get_conn() as conn:
        # Default committee - safely check table exists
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
            )"""

if old in content:
    content = content.replace(old, new)
    open(db_path, "w").write(content)
    print("Fixed!")
else:
    print("Pattern not found")
    # Debug: show what's near the target
    idx = content.find("Default committee")
    if idx >= 0:
        print(content[idx:idx+500])