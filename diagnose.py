#!/usr/bin/env python3
import sqlite3
from werkzeug.security import check_password_hash

path = r'I:\Git\AntiGravityApps\MoneyTracker\bc.sqlite'
conn = sqlite3.connect(path)

# Check users
users = conn.execute('SELECT id, username, password_hash, role, is_global_admin, active FROM users').fetchall()
print('Users in database:')
for u in users:
    print(f'  id={u[0]}, username={u[1]}, pw_len={len(u[2])}, role={u[3]}, is_global_admin={u[4]}, active={u[5]}')

# Check admin specifically
admin = conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
if admin:
    print(f'\\nAdmin found: id={admin[0]}, username={admin[1]}, pw_len={len(admin[2])}')
    # Try to verify password
    result = check_password_hash(admin[2], 'admin123')
    print(f'Password check for admin123: {result}')
else:
    print('\\nAdmin NOT found!')

conn.close()
PYEOF