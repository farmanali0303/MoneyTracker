# MoneyTracker User Guide

> Your complete guide to using the Personal Budget & Bank Statement Analyser

## Table of Contents

1. [Getting Started](#getting-started)
2. [Authentication](#authentication)
3. [Personal Budget Module](#personal-budget-module)
4. [Bank Statements](#bank-statements)
5. [Templates](#templates)
6. [Monthly Budget](#monthly-budget)
7. [Settings](#settings)
8. [Troubleshooting](#troubleshooting)

## Getting Started

### Accessing the Application

1. **Start the application:**
   ```bash
   python app.py
   ```

2. **Default access:**
   - URL: `http://127.0.0.1:5000`
   - The app auto-initializes the database on first run
   - Default admin account is created if tables are empty

3. **Login credentials (first time):**
   - Username: `admin`
   - Password: `admin123`
   - **Note:** Change these after first login!

### Dashboard Overview

Once logged in, you'll see the personal budget dashboard with:
- Monthly financial summary (in/out/net)
- Quick access to templates
- Recent bank statements
- Month selection navigator

---

## Authentication

### Login Page (`/login`)

**What it does:** Handles user authentication and session management.

**How to use:**
1. Navigate to the application URL
2. Enter your username and password
3. Click "Login"

**Why it exists:**
- Secure access to financial data
- Session management with persistent server-side tokens
- Account disable status checking
- Failed login attempt handling

**Features:**
- Persistent 30-day server-side session tokens
- Account lockout if disabled
- Remember me functionality via session cookies
- Secure password hashing with werkzeug

### Logout Page (`/logout`)

**What it does:** Clears user session and logs out.

**How to use:**
1. Click the logout button in the top navigation
2. Or visit `/logout` directly

**Why it exists:**
- Invalidate server-side session tokens
- Clear session data
- Redirect to login page
- Prevent unauthorized access if browser is left open

---

## Personal Budget Module

### Dashboard (`/` after login)

**What it does:** Main entry point showing budget overview.

**How to use:**
- View current month's financial summary
- Navigate to different months using the month selector
- Access template management
- Import bank statements

**Why it exists:**
- Single page overview of financial position
- Quick navigation to all major features
- Summary of income, expenses, and projections

### Personal Budget Routes (`/pb/*`)

The `/pb` prefix includes all personal budget functionality:

#### 1. Templates Management

**Page:** `/pb/templates` or via dashboard navigation

**What it does:** Manage recurring budget templates.

**How to use:**
- **Create template:** Click "Add Template", fill in:
  - Title (e.g., "Salary", "Rent")
  - Type: IN (income) or OUT (expense)
  - Default amount
  - Default day of month (when recurring occurs)
  - Category (optional)
  - Active status
- **Edit template:** Click edit on any template
- **Delete template:** Click delete (hard delete)
- **Activate/Deactivate:** Toggle active status

**Why templates exist:**
- Automate recurring budget entries
- Reduce manual data entry
- Enable month population from templates
- Track consistent income/expense patterns

#### 2. Month Population (`/pb/populate`)

**What it does:** Auto-create budget entries from templates for a target month.

**How to use:**
1. Select target month (YYYY-MM format)
2. Click "Populate Month"
3. System creates entries for templates not yet entered this month

**Why it exists:**
- Idempotent month setup (safe to re-run)
- Only adds missing template entries
- Saves time setting up new months
- Ensures all active templates are represented

#### 3. Month Copy (`/pb/copy`)

**What it does:** Copy entries from one month to another.

**How to use:**
1. Source month: Select which month to copy from
2. Target month: Select destination month
3. Click "Copy Month"
4. System preserves estimated amounts and categories, resets status to EXPECTED

**Why it exists:**
- Quick setup for new months
- Maintains consistency across months
- Prevents duplication (checks existing entries)
- Useful for rolling budgets

#### 4. Bank Statement Import (`/pb/import`)

**What it does:** Import and parse bank statements from various institutions.

**How to use:**
1. Select bank type: Monzo, Monzo Flex, Amex, or Lloyds
2. Upload CSV or PDF file
3. System auto-detects format and parses transactions
4. Review and categorize transactions
5. Save to database

**Supported formats:**
- **Monzo CSV:** Standard current account exports
- **Monzo Flex CSV:** Credit/liability product exports (inverted logic)
- **Amex PDF:** American Express statement PDFs
- **Lloyds Bank PDF:** Lloyds Bank statement PDFs

**Why bank import exists:**
- Automate transaction entry (vs manual typing)
- Reduce data entry errors
- Support multiple banks/institutions
- Enable historical financial tracking

#### 5. Monthly Entries (`/pb/monthly`)

**What it does:** View and manage individual budget entries for a selected month.

**How to use:**
1. Select month (YYYY-MM)
2. View entries list with:
   - Title/description
   - Type (IN/OUT)
   - Estimated vs Actual amounts
   - Status (EXPECTED/SETTLED)
   - Category
3. Actions available:
   - Settle entry (mark as paid/received)
   - Update entry details
   - Delete entry
   - Revert settled entry

**Why monthly entries exist:**
- Track actual vs planned spending
- Mark transactions as settled once completed
- Monitor budget performance per month
- Enable financial analysis and reporting

---

## Bank Statements

### Bank Statement Viewer (`/pb/statements`)

**What it does:** View imported bank statements and associated transactions.

**How to use:**
- List all imported statements
- View statement metadata (bank name, date range, transaction count)
- Click to view individual transactions
- Filter by bank, date range, or status

**Why it exists:**
- Track all imported bank data
- Provide audit trail of imported statements
- Enable statement comparison/analysis
- Support duplicate detection on re-imports

### Transaction Details

Each transaction shows:
- Date and time of transaction
- Merchant/payee name
- Amount (positive = money in, negative = money out)
- Category (from bank or manual assignment)
- Notes/description
- Receipt attachment (if any)
- External ID (for deduplication)

---

## Templates

### Template Types

**IN Templates (Income):**
- Example: "Salary", "Freelance payment", "Tax refund"
- Type: IN
- Affects: Total income calculations
- Status: Can be EXPECTED or SETTLED

**OUT Templates (Expenses):**
- Example: "Rent", "Groceries", "Utilities"
- Type: OUT
- Affects: Total expense calculations
- Status: Can be EXPECTED or SETTLED

### Template Fields

| Field | Type | Description | Example |
|-------|------|-------------|---------|
| title | Text | Template name/description | "Monthly Salary" |
| type | ENUM | IN or OUT | "IN" |
| default_amount | Real | Recurring amount | 3000.00 |
| default_day_of_month | Integer | Day of month to trigger (1-31) | 15 |
| category | Text | Budget category | "Income" |
| is_active | Boolean | Whether template is active | True |

### Template Best Practices

1. **Be specific** with titles (e.g., "Net Salary" vs "Salary")
2. **Set day-of-month** for recurring expenses (rent typically 1st, utilities mid-month)
3. **Use consistent categories** for easy reporting
4. **Keep templates active** only if you use them
5. **Review monthly** to remove unused templates

---

## Monthly Budget

### Month View

**What it does:** Full monthly budget overview with summary and projections.

**How to use:**
1. Select month from dropdown or navigator
2. View summary section showing:
   - Total estimated income/outgo
   - Total settled (actual) amounts
   - Expected (pending) amounts
   - Starting balance
   - Projected net remaining
3. View entries list below summary

**Key Summary Metrics:**

| Metric | Description |
|--------|-------------|
| total_in | Sum of all estimated IN entries |
| total_out | Sum of all estimated OUT entries |
| net_estimated | total_in - total_out |
| settled_in | Sum of actual amounts for SETTLED IN entries |
| settled_out | Sum of actual amounts for SETTLED OUT entries |
| expected_in | Sum of ESTIMATED IN entries still pending |
| expected_out | Sum of ESTIMATED OUT entries still pending |
| projected_net | starting_amount + settled_in - settled_out (cash flow projection) |
| full_projected_net | starting_amount + total_in - total_out (if all estimated became actual) |

### Entry Statuses

- **EXPECTED:** Planned/anticipated transaction, no actual amount yet
- **SETTLED:** Transaction has occurred, actual amount recorded

**Settling an Entry:**
1. Find the entry in month view
2. Click "Settle" or mark as SETTLED
3. Enter actual amount received/spent
4. Optionally enter transaction date
5. Entry moves to SETTLED status, affects projections

**Unsettling an Entry:**
- Revert SETTLED back to EXPECTED
- Clear actual amount and transaction date
- Useful if entry was settled in error

---

## Settings

### Application Settings

**Current settings accessible from user menu:**

| Setting | Description | Default |
|---------|-------------|---------|
| SECRET_KEY | Flask session encryption | Auto-generated |
| Admin credentials | Login username/password | admin/admin123 |
| Database path | Location of SQLite file | moneytracker.sqlite |

### Backup & Restore (Admin Only)

**What it does:** Database backup and restore functionality.

**How to access (admin only):**
1. Log in as admin
2. Navigate to `/backup` in the navigation
3. Available options:
   - **Create Backup:** Generate timestamped backup of current database
   - **List Backups:** View all available backup files
   - **Restore Backup:** Select backup to restore (clean or merge mode)

**Backup Files:**
- Stored in `backups/` directory
- Named: `moneytracker_YYYYMMDD_HHMMSS_*.sqlite`
- Includes: All users, templates, entries, bank statements

**Restore Modes:**
- **Clean Restore:** Replace current database entirely with backup
- **Merge Restore:** Import data from backup while avoiding duplicates
  - Overlap-aware statement folding
  - Transaction fingerprint dedupe
  - Preserves existing data where no conflict

**Why backup/restore exists:**
- Data safety (protect against corruption)
- Disaster recovery
- Testing new features safely
- Migration between environments
- Transaction dedupe prevents double-imports

### Database Maintenance

**Maintenance tasks (accessible via fix_db.py):**

1. **Reset database:** Complete rebuild from seed
   ```bash
   python fix_db.py
   ```

2. **Rebuild from seed:** Reset and re-seed admin user
   ```bash
   python _rebuild_db.py
   ```

3. **Diagnose issues:** Check database health
   ```bash
   python diagnose.py
   ```