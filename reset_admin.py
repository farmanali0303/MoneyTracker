#!/usr/bin/env python3
import sqlite3
from werkzeug.security import generate_password_hash

path = r'I:\Git\AntiGravityApps\MoneyTracker\bc.sqlite'
conn = sqlite3.connect(path)

# Delete existing admin
conn.execute("DELETE FROM users WHERE username='admin'")
conn.commit()
print('Existing admin user deleted')

# Add admin with proper password hash
pw = generate_password_hash('admin123')
conn.execute("INSERT INTO users (username, password_hash, role, is_global_admin, active) VALUES (?,?,?,?,1)",
    ('admin', pw, 'admin', 1))
conn.commit()
print('Admin user added with proper werkzeug hash')

# Verify
admin = conn.execute("SELECT id, username, is_global_admin, active FROM users WHERE username='admin'").fetchone()
print(f'Admin: id={admin[0]}, username={admin[1]}, is_global_admin={admin[2]}, active={admin[3]}')

# Test password check
from werkzeug.security import check_password_hash
result = check_password_hash(admin[2], 'admin123')
print(f'Password check admin123: {result}')

conn.close()
PYEOF