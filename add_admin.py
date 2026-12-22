#!/usr/bin/env python3
import sqlite3
import hashlib
import os

path = r'I:\Git\AntiGravityApps\MoneyTracker\bc.sqlite'
if os.path.exists(path):
    conn = sqlite3.connect(path)
    # Check if admin already exists
    admin = conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
    if not admin:
        # Hash the password the same way the app does
        pw = hashlib.sha256(b'admin123').hexdigest()
        conn.execute("INSERT INTO users (username, password_hash, role, is_global_admin, active) VALUES (?,?,?,?,1)",
            ('admin', pw, 'admin', 1))
        conn.commit()
        print('Admin user added to database')
    else:
        print('Admin user already exists')
    conn.close()
else:
    print('Database does not exist')