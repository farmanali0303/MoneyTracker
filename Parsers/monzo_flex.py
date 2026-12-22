import pandas as pd
import csv
import re
from datetime import datetime


def parse_monzo_flex_csv(csv_path):
    """
    Parses Monzo Flex CSV exports and returns a standardized DataFrame.

    Monzo Flex is a buy-now-pay-later / credit product, so:
      - account_type = 'Liability'
      - Spend (Money Out) = negative amount = debt being added
      - Payments/credits (Money In) = positive = debt being repaid

    Schema matches Parsers/monzo.py and Parsers/amex.py:
      ['date', 'description', 'amount', 'institution', 'account_type', 'type']
    """
    transactions = []

    encodings = ['utf-8-sig', 'utf-8', 'latin-1']
    rows = None
    for enc in encodings:
        try:
            with open(csv_path, mode='r', encoding=enc) as f:
                reader = csv.DictReader(f)
                rows = list(reader)
                break
        except (UnicodeDecodeError, FileNotFoundError):
            continue

    if rows is None:
        return pd.DataFrame(columns=['date', 'description', 'amount', 'institution', 'account_type', 'type'])

    def _normalize_date(date_str):
        s = (date_str or '').strip()
        if not s:
            return ""
        if len(s) == 10 and s[4] == '-' and s[7] == '-':
            return s
        parts = s.split('/')
        if len(parts) == 3:
            try:
                d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                if y < 100:
                    y += 2000
                return f"{y:04d}-{m:02d}-{d:02d}"
            except ValueError:
                pass
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
            except ValueError:
                pass
        return s

    def _clean_amount(val):
        if not val:
            return 0.0
        s = str(val).replace('£', '').replace('$', '').replace('€', '').replace(',', '').strip()
        try:
            return float(s)
        except ValueError:
            return 0.0

    def _get_val(row, *aliases):
        for a in aliases:
            if a in row and row[a] is not None:
                return str(row[a]).strip()
            for k, v in row.items():
                if k and k.strip().lower() == a.lower() and v is not None:
                    return str(v).strip()
        return ""

    for row in rows:
        if not row or all(v is None or str(v).strip() == '' for v in row.values()):
            continue

        raw_date = _get_val(row, 'Date')
        date_iso = _normalize_date(raw_date)
        if not date_iso:
            continue

        name = _get_val(row, 'Name', 'Description') or 'Unnamed'

        raw_money_in  = _clean_amount(_get_val(row, 'Money In'))
        raw_money_out = _clean_amount(_get_val(row, 'Money Out'))
        raw_amount    = _clean_amount(_get_val(row, 'Amount'))

        if raw_money_in > 0:
            final_amount = abs(raw_money_in)
            is_credit = True
        elif raw_money_out > 0:
            final_amount = -abs(raw_money_out)
            is_credit = False
        elif raw_amount > 0:
            final_amount = abs(raw_amount)
            is_credit = True
        elif raw_amount < 0:
            final_amount = -abs(raw_amount)
            is_credit = False
        else:
            final_amount = 0.0
            is_credit = True

        transactions.append({
            'date':         date_iso,
            'description':  name,
            'amount':       round(final_amount, 2),
            'institution':  'Monzo Flex',
            'account_type': 'Liability',   # Flex is a credit product
            'type':         'Credit' if is_credit else 'Debit',
        })

    return pd.DataFrame(transactions)
