import sqlite3
from werkzeug.security import generate_password_hash

conn = sqlite3.connect(r'I:\Git\AntiGravityApps\MoneyTracker\bc.sqlite')
pw = generate_password_hash('admin123')
conn.execute("UPDATE users SET password_hash = ? WHERE username = 'admin'", (pw,))
conn.commit()
print('Admin password updated to use werkzeug hash')

# Verify
admin = conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
from werkzeug.security import check_password_hash
print(f'Password check admin123: {check_password_hash(admin[2], \"admin123\")}')
conn.close()
