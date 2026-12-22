import pdfplumber
import pandas as pd
import re
import io

def parse_amex_pdf(pdf_path, year="2026"):
    """
    Parses Amex UK PDF statements and returns a standardized DataFrame.
    Normalizes schema to match Monzo and other bank parsers.
    Columns: ['date', 'description', 'amount', 'institution', 'account_type', 'type']
    """
    transactions = []
    
    months = {
        'Jan': '01', 'Feb': '02', 'Mar': '03', 'Apr': '04', 
        'May': '05', 'Jun': '06', 'Jul': '07', 'Aug': '08', 
        'Sep': '09', 'Oct': '10', 'Nov': '11', 'Dec': '12'
    }

    month_names = {
        'January': '01', 'February': '02', 'March': '03', 'April': '04',
        'May': '05', 'June': '06', 'July': '07', 'August': '08',
        'September': '09', 'October': '10', 'November': '11', 'December': '12'
    }

    # Handle file path vs raw bytes/stream
    if isinstance(pdf_path, bytes):
        stream = io.BytesIO(pdf_path)
    else:
        stream = pdf_path

    with pdfplumber.open(stream) as pdf:
        # Detect statement year and month from cover text if possible
        detected_year = year
        detected_month = None
        for page in pdf.pages:
            txt = page.extract_text() or ''
            y_match = re.search(
                r'by\s*\d{1,2}\s*(January|February|March|April|May|June|July|August|September|October|November|December)\s*(\d{4})',
                txt, re.IGNORECASE
            )
            if y_match:
                detected_month = int(month_names.get(y_match.group(1).capitalize(), '09'))
                detected_year = y_match.group(2)
                break
            d_match = re.search(r'\b\d{2}/(\d{2})/(20\d{2})\b', txt)
            if d_match:
                detected_month = int(d_match.group(1))
                detected_year = d_match.group(2)
                break

        target_year = int(detected_year) if detected_year else 2026
        stmt_month = detected_month or 9

        # Pass 1: Attempt table-based extraction
        for page in pdf.pages:
            tables = page.extract_tables()
            if not tables:
                continue

            for table in tables:
                for row in table:
                    clean_row = [str(cell).strip() if cell else '' for cell in row]
                    
                    if len(clean_row) < 3:
                        continue

                    # Match date format like "Sep 11" or "Sep11" or "Aug 26"
                    tx_date_raw = clean_row[0]
                    date_match = re.match(r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*(\d{1,2})$', tx_date_raw)
                    
                    if date_match:
                        mon_str, day_str = date_match.groups()
                        mon_num = months[mon_str.capitalize()]
                        mon_int = int(mon_num)
                        tx_year = target_year - 1 if (stmt_month <= 2 and mon_int >= 11) else target_year
                        formatted_date = f"{tx_year}-{mon_num}-{int(day_str):02d}"

                        # Extract numeric amount and check for 'CR' (Credit/Payment)
                        amount_str = ""
                        is_cr = False
                        
                        for cell in reversed(clean_row):
                            if 'CR' in cell:
                                is_cr = True
                            val_match = re.search(r'([\d,]+\.\d{2})', cell)
                            if val_match and not amount_str:
                                amount_str = val_match.group(1)

                        if not amount_str:
                            continue

                        val = float(amount_str.replace(',', ''))
                        
                        # Spend = negative (-), Payments/Refunds = positive (+)
                        final_amount = val if is_cr else -val

                        # Clean multi-line merchant description
                        raw_desc = clean_row[2] if len(clean_row) > 2 else ""
                        clean_desc = re.sub(r'\s+', ' ', raw_desc.replace('\n', ' ')).strip()

                        if "Total new spend" in clean_desc or "Closing Balance" in clean_desc:
                            continue

                        transactions.append({
                            'date': formatted_date,
                            'description': clean_desc,
                            'amount': final_amount,
                            'institution': 'American Express',
                            'account_type': 'Liability',  # Credit Card
                            'type': 'Credit' if is_cr else 'Debit'
                        })

        # Pass 2: Fall back to text line stream if table gridlines are absent
        if len(transactions) < 5:
            text_txs = []
            for page in pdf.pages:
                text = page.extract_text()
                if not text:
                    continue

                lines = text.split('\n')
                i = 0
                while i < len(lines):
                    line = lines[i].strip()
                    m = re.match(
                        r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*(\d{1,2})\s+'
                        r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*(\d{1,2})\s+'
                        r'(.+?)\s+([\d,]+\.\d{2})(\s+CR)?$',
                        line,
                        re.IGNORECASE
                    )
                    if m:
                        mon_str, day_str, _, _, desc, amount_str, cr_flag = m.groups()
                        mon_num = months[mon_str.capitalize()]
                        mon_int = int(mon_num)
                        tx_year = target_year - 1 if (stmt_month <= 2 and mon_int >= 11) else target_year
                        formatted_date = f"{tx_year}-{mon_num}-{int(day_str):02d}"

                        is_cr = bool(cr_flag) or ('PAYMENT RECEIVED' in desc.upper())
                        if not is_cr and (i + 1 < len(lines)) and lines[i+1].strip() == 'CR':
                            is_cr = True
                            i += 1
                        elif (i + 1 < len(lines)) and lines[i+1].strip().upper() == 'GOODS':
                            i += 1

                        clean_desc = re.sub(r'\s+', ' ', desc.replace('\n', ' ')).strip()
                        val = float(amount_str.replace(',', ''))
                        final_amount = val if is_cr else -val

                        text_txs.append({
                            'date': formatted_date,
                            'description': clean_desc,
                            'amount': final_amount,
                            'institution': 'American Express',
                            'account_type': 'Liability',  # Credit Card
                            'type': 'Credit' if is_cr else 'Debit'
                        })
                    i += 1

            if len(text_txs) > len(transactions):
                transactions = text_txs

    return pd.DataFrame(transactions)