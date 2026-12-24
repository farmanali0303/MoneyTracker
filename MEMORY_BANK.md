# MoneyTracker Memory Bank

> **Personal Budget & Bank Statement Analyser**
> Standalone Flask application with zero dependency on bc_app.

## Overview

MoneyTracker is a personal finance management application built with Flask that helps users:
- Track income and expenses via a personal budget module
- Import and parse bank statements from various institutions (Monzo, Monzo Flex, Amex, Lloyds)
- Set recurring budget templates
- Monitor monthly financial performance with summaries and projections
- User authentication and session management

The application uses SQLite for data storage and is designed to be standalone (no bc_app dependency).

## Project Structure

```
MoneyTracker/
├── app.py                      # Main Flask application entry point
├── requirements.txt            # Python dependencies
├── schema.sql                  # Database schema
├── moneytracker.sqlite         # SQLite database file
├── .gitignore                  # Git ignore rules
├── backups/                    # Database backups
├── Data/                       # Data files
├── instance/                   # Instance directory
├── migrations/                 # Database migrations
├── Parsers/                    # Bank statement parsers
│   ├── amex.py                 # AMEX PDF parser
│   └── lloyds.py               # Lloyds Bank PDF parser
├── repositories/               # Data access layer
│   ├── personal_budget_repository.py
│   └── ...
├── routes/                     # Flask blueprints
│   ├── personal_budget_routes.py
│   └── auth_routes.py
├── services/                   # Business logic services
│   ├── personal_budget_service.py
│   └── ...
├── static/                     # Static assets (CSS, JS, images)
├── templates/                  # HTML templates
├── tests/                      # Test files
└── __pycache__/               # Python bytecode cache
```

## Key Modules

### 1. Authentication (app.py)
- Flask-Login integration
- User session management with tokens
- Login/logout routes
- Password hashing with werkzeug

### 2. Personal Budget Service (services/personal_budget_service.py)
- **Templates**: Create, update, delete recurring budget templates
  - Template types: IN (income) or OUT (expense)
  - Default amount and day-of-month scheduling
  - Category assignment and active/inactive status
- **Monthly Entries**: Track actual budget entries per month
  - Status: EXPECTED or SETTLED
  - Actual vs estimated amounts
  - Notes and template associations
- **Starting Balances**: Initial cash balance per month
- **Bank Statement Import**: Parse and import bank CSV/PDF statements
  - Monzo CSV format
  - Monzo Flex (liability) CSV format
  - AMEX PDF statements
  - Lloyds Bank PDF statements
  - Auto-detection of bank format
- **Month Population**: Auto-populate months from templates
- **Month Copy**: Copy entries between months

### 3. Database (db.py)
- SQLite connection management
- `get_conn()`: Get a connection with row factory and foreign keys enabled
- `init_db()`: Initialize database from schema.sql
- `seed_if_empty()`: Seed default admin user if tables are empty

### 4. Database Schema (schema.sql)
**Base Auth Tables:**
- `users`: User accounts with roles (admin/viewer) and admin flags
- `sessions`: Server-side session tokens with expiry

**Personal Budget Tables:**
- `pb_templates`: Recurring budget templates
- `pb_monthly_entries`: Individual budget entries per month
- `pb_starting_balances`: Initial balance per user per month (unique constraint on user_id + month_year)
- `pb_bank_statements`: Imported bank statement metadata
- `pb_bank_transactions`: Individual transactions from bank statements

**Indexes:** Optimized for user-centric queries, month-year filtering, status tracking, and template lookups.

### 5. Repository Layer (repositories/)
- Abstracts database operations from services
- Follows clean architecture pattern
- Each repository handles specific entity operations

### 6. Bank Statement Parsers (Parsers/)
- **Monzo CSV**: Parse Monzo transaction exports
- **Monzo Flex CSV**: Parse Monzo Flex (credit liability) exports
- **AMEX PDF**: Parse American Express PDF statements
- **Lloyds Bank PDF**: Parse Lloyds Bank PDF statements
- **Format Detection**: Auto-detect bank statement format from headers/content

### 7. Routes (routes/)
- `personal_budget_bp`: Budget-related routes (under `/pb` prefix)
- `auth_bp`: Authentication routes (login, logout)

### 8. Templates (templates/)
- HTML templates for the web interface
- Login page, dashboard, budget views

## Design Patterns & Conventions

### Decoupling Rules (from services/personal_budget_service.py)
- Services import ONLY from `repositories.personal_budget_repository` and the Python standard library
- **No imports** from other services, utils, or models
- All public functions accept a `sqlite3.Connection` as first argument for testability
- Callers responsible for `conn.commit()` / `conn.rollback()`

### Date/Time Handling
- All timestamps stored as ISO-8601 strings in UTC
- `_now_iso()` helper: `datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"`
- Month format: `YYYY-MM` (validated via `_MONTH_RE = re.compile(r"^\\d{4}-(0[1-9]|1[0-2])$")`

### Amount Handling
- `_parse_amount_float()`: Strips currency symbols (£, $, €), commas, and whitespace
- Amounts rounded to 2 decimal places for display
- Negative amounts indicate money out/expenses

### Error Handling
- All service functions return `(ok, message, data)` tuples
- `ok` is boolean; `message` is status string; `data` is optional result
- Validation performed before any database operations

### Database Constraints
- Foreign key enforcement via `PRAGMA foreign_keys = ON`
- UNIQUE constraints where appropriate (e.g., `users.username`, `users.email`, `pb_starting_balances(user_id, month_year)`
- CHECK constraints for role values, is_active flags, status values

## API Endpoints (app.py)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/login` | GET, POST | User login |
| `/logout` | GET | User logout |
| `/` | GET | Root redirect (dashboard if auth, login if not) |
| `/pb/*` | Various | Personal budget routes (registered via blueprint) |

**Error Handlers:**
- `404`: Returns login template
- `Exception`: Logs full traceback, returns `{"ok": False, "error": "Internal server error."}`, 500

## Configuration

- `SECRET_KEY`: Environment variable or auto-generated token
- Database path: `moneytracker.sqlite` in the project root (relative to `app.py`)
- Default admin credentials: `admin` / `admin123`

## Development & Testing

### Setup
1. Install dependencies: `pip install -r requirements.txt`
2. Initialize database: The app auto-initializes on first run via `init_db()` and `seed_if_empty()`
3. Run: `python app.py` (defaults to `127.0.0.1:5000` with debug=True)

### Testing
- Services accept `sqlite3.Connection` as first argument
- Can use in-memory DB for unit tests
- All functions return `(ok, message, data)` for easy assertion

### Common Tasks
- **Add a template**: Use `create_template()` with title, type, amount, day-of-month, category
- **Populate a month**: Use `populate_month_from_templates()`
- **Import bank statement**: Use `import_bank_statement()` with file content and bank name
- **Settle an entry**: Use `settle_entry()` with actual amount and optional transaction date

## Known Issues & TODO

- [ ] Add more bank parser formats (Revolut, Starling, etc.)
- [ ] Implement duplicate detection on bank import
- [ ] Add budget alerts/notifications
- [ ] Enhance reporting with charts/graphs
- [ ] Add multi-currency support
- [ ] Implement export functionality (CSV/Excel)
- [ ] Add unit test coverage for all service functions
- [ ] Improve template validation edge cases
- [ ] Add rate limiting on auth routes

## Recent Changes

- **12/24/2026**: Memory bank created
- **12/24/2026**: Backup/restore functionality with UI - full merge/restore mode with overlap-aware statement folding, transaction fingerprint dedupe, and clean Backup & Restore UI
- **12/23/2026**: Database file (bc.sqlite / moneytracker.sqlite) + backup image files
- **12/22/2026**: Multiple auth append scripts (append_auth_part1-3) + backup/restore UI: page with create button, restore dropdown, and Flask JSON API routes
- **12/21/2026**: Initial project structure established + backup_restore module: create/list/restore SQLite backups with timestamp filenames

## Backup & Restore Feature

### Overview
MoneyTracker includes a comprehensive backup and restore system for database safety:

- **Backup Creation**: Creates timestamped SQLite backup files in the `backups/` directory
- **Restore Options**: 
  - **Clean Restore**: Replace current database with backup (overlap-aware)
  - **Merge Restore**: Import data from backup while avoiding duplicate transactions
- **Smart Dedup**: Transaction fingerprint dedupe prevents duplicate imports on re-runs
- **Overlap Detection**: Statement folding handles overlapping date ranges intelligently
- **Admin-Only Access**: Restore functionality restricted to admin users

### Backup Files (backups/ directory)
Typical backup files include:
- `moneytracker_YYYYMMDD_HHMMSS_test.sqlite` - Test backup
- `moneytracker_YYYYMMDD_HHMMSS_pre_restore.sqlite` - Pre-restore snapshot
- `moneytracker_YYYYMMDD_HHMMSS_*.sqlite` - Various restore points

### API Endpoints (backup_restore module)
- `GET /backup/create` - Create new backup
- `GET /backup/restore` - List available backups
- `POST /backup/restore` - Restore selected backup
- `GET /backup/status` - Restore status and progress

### Key Features
1. **Merge Mode**: intelligently merges backup data with existing database
2. **Dedupe**: Transaction fingerprinting prevents duplicate entries
3. **Overlap-Aware**: Handles overlapping statement date ranges
4. **JSON API**: Programmatic access to backup operations
5. **Flask UI**: Web interface for backup management

### Usage
```bash
# Create a backup via the web UI or API
# Restore a specific backup point
# List available backups for rollback

# CLI (if available)
python backup_restore.py --create
python backup_restore.py --restore <backup_filename>
```

## Quick Reference Commands

```bash
# Initialize/reset database
python fix_db.py

# Rebuild database from seed
python _rebuild_db.py

# Run the application
python app.py

# Run tests (if any)
python -m pytest tests/
```