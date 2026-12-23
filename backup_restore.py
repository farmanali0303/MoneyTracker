import sqlite3
import shutil
import os
from pathlib import Path
from datetime import datetime

DB_PATH = Path(__file__).with_name("moneytracker.sqlite")
BACKUP_DIR = Path(__file__).with_name("backups")


def ensure_backup_dir():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def list_backups():
    """List existing backup files sorted by date (newest first)."""
    ensure_backup_dir()
    files = sorted(BACKUP_DIR.glob("moneytracker_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def create_backup(description: str = None):
    """Create a backup of the current database with a timestamp filename."""
    ensure_backup_dir()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    desc = description or "manual"
    backup_name = f"moneytracker_{timestamp}"
    if desc != "manual":
        backup_name += f"_{desc}"
    backup_path = BACKUP_DIR / f"{backup_name}.sqlite"
    shutil.copy2(DB_PATH, backup_path)
    return backup_path


def restore_backup(backup_path):
    """Restore the database from a backup file. Replaces the current DB."""
    p = Path(backup_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup not found: {p}")
    # Create a new backup of the current DB before overwriting
    create_backup(description="pre_restore")
    shutil.copy2(p, DB_PATH)


def get_db_path():
    return str(DB_PATH)