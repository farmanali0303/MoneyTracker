#!/usr/bin/env python3
# Fix the \\n escape sequences in db.py line 321
with open('I:\\Git\\AntiGravityApps\\MoneyTracker\\db.py', 'r') as f:
    content = f.read()

# Replace the broken pattern
old = "try:\\n            m = conn.execute(\"SELECT COUNT(*) AS n FROM members\").fetchone()[\"n\"]\\n        except sqlite3.OperationalError:\\n            m = 0"
new = "m = conn.execute(\"SELECT COUNT(*) AS n FROM members\").fetchone()[\"n\"]"

if old in content:
    content = content.replace(old, new)
    with open('I:\\Git\\AntiGravityApps\\MoneyTracker\\db.py', 'w') as f:
        f.write(content)
    print("Fixed db.py line 321")
else:
    print("Pattern not found - trying alternative")
    # Try without the \\n at end
    old2 = "try:\\n            m = conn.execute(\"SELECT COUNT(*) AS n FROM members\").fetchone()[\"n\"]\\n        except sqlite3.OperationalError:\\n"
    new2 = "try:\n            m = conn.execute(\"SELECT COUNT(*) AS n FROM members\").fetchone()[\"n\"]"
    if old2 in content:
        content = content.replace(old2, new2)
        with open('I:\\Git\\AntiGravityApps\\MoneyTracker\\db.py', 'w') as f:
            f.write(content)
        print("Fixed db.py with alternative pattern")
    else:
        print("Alternative pattern not found either")
        # Show what's actually there
        idx = content.find("Seed members if empty")
        if idx >= 0:
            print("Found 'Seed members if empty' at index", idx)
            print("Context:", repr(content[idx:idx+80]))