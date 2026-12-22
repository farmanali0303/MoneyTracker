import io
import re
from pathlib import Path
from typing import Any

import pandas as pd
import pdfplumber

MONTHS = {
    "jan": "01", "feb": "02", "mar": "03", "apr": "04",
    "may": "05", "jun": "06", "jul": "07", "aug": "08",
    "sep": "09", "oct": "10", "nov": "11", "dec": "12",
}

MONTH_NAMES = {
    "january": "01", "february": "02", "march": "03", "april": "04",
    "may": "05", "june": "06", "july": "07", "august": "08",
    "september": "09", "october": "10", "november": "11", "december": "12",
}

STANDARD_COLUMNS = ["date", "description", "amount", "institution", "account_type", "type"]

KNOWN_PMNT_TYPES = {
    "BGC", "FPO", "FPI", "DEB", "DD", "SO", "CPT", "FEE", "DEP", "CHQ",
    "PAY", "TFR", "CHG", "COR", "BP", "CSH", "INT", "CRE", "DR", "CDM",
    "CSQ", "MPO", "MPI", "MPD", "DIV", "SPB", "BNK", "CWP", "CR", "SAL",
}

CREDIT_PMNT_TYPES = {"BGC", "FPI", "DEP", "CRE", "INT", "DIV", "CR", "MPI", "SAL"}

BOILERPLATE_MARKERS = (
    "things you need to know",
    "about our debit card fees",
    "protecting yourself from fraud",
    "keeping your data safe",
    "financial services compensation scheme",
    "if your vision is impaired",
)

FOOTER_STOP_PATTERNS = (
    re.compile(r"^payment\s*types\s*:", re.IGNORECASE),
    re.compile(r"^transaction\s+details\b", re.IGNORECASE),
    re.compile(r'^the\s+"?details"?\s+column\b', re.IGNORECASE),
    re.compile(r"^lloyds\s+bank\s+plc\b", re.IGNORECASE),
    re.compile(r"^registered\s+office\s*:", re.IGNORECASE),
    re.compile(r"^page\s+\d+\s+of\s+\d+\b", re.IGNORECASE),
    re.compile(r"^\(?continued\b", re.IGNORECASE),
    re.compile(r"^bgc\s*[-–]\s*bank\s+giro", re.IGNORECASE),
    re.compile(r"^fpo\s*[-–]\s*faster\s+payment", re.IGNORECASE),
    re.compile(r"^fpi\s*[-–]\s*faster\s+payment", re.IGNORECASE),
    re.compile(r"^deb\s*[-–]\s*debit\s+card", re.IGNORECASE),
    re.compile(r"^dd\s*[-–]\s*direct\s+debit", re.IGNORECASE),
    re.compile(r"^so\s*[-–]\s*standing\s+order", re.IGNORECASE),
    re.compile(r"^cpt\s*[-–]\s*cashpoint", re.IGNORECASE),
    re.compile(r"^statement\s+(?:no\.?|number)\b", re.IGNORECASE),
    re.compile(r"^sort\s+code\b", re.IGNORECASE),
    re.compile(r"^account\s+number\b", re.IGNORECASE),
    re.compile(r"^your\s+transactions\b", re.IGNORECASE),
)

IGNORE_DESC_MARKERS = (
    "STATEMENT OPENING BALANCE",
    "STATEMENT CLOSING BALANCE",
    "OPENING BALANCE",
    "CLOSING BALANCE",
    "BALANCE BROUGHT FORWARD",
    "BALANCE CARRIED FORWARD",
    "BROUGHT FORWARD",
    "CARRIED FORWARD",
)

DATE_SHORT_RE = re.compile(
    r"^(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{2,4})$",
    re.IGNORECASE,
)

DATE_COMPACT_RE = re.compile(
    r"^(\d{1,2})(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(\d{2,4})$",
    re.IGNORECASE,
)

DATE_SLASH_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")

AMOUNT_TOKEN_RE = re.compile(
    r"^(-?£?\s*[\d,]+\.\d{2}|£?\s*[\d,]+\.\d{2}\s*(?:OD|DR|D|CR)?)$",
    re.IGNORECASE,
)

INLINE_DATE_PREFIX_RE = re.compile(
    r"^(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{2,4})\b",
    re.IGNORECASE,
)


def _open_pdf(pdf_source: str | Path | bytes | io.BytesIO):
    if isinstance(pdf_source, bytes):
        return pdfplumber.open(io.BytesIO(pdf_source))
    return pdfplumber.open(pdf_source)


def _parse_lloyds_date(raw: str) -> str | None:
    s = (raw or "").strip()
    m = DATE_SHORT_RE.match(s)
    if m:
        day, mon, yr = m.groups()
        mon_num = MONTHS.get(mon[:3].lower())
        if not mon_num:
            return None
        year_int = int(yr)
        if year_int < 100:
            year_int += 2000
        return f"{year_int:04d}-{mon_num}-{int(day):02d}"

    m2 = DATE_SLASH_RE.match(s)
    if m2:
        day, mon, yr = m2.groups()
        year_int = int(yr)
        if year_int < 100:
            year_int += 2000
        return f"{year_int:04d}-{int(mon):02d}-{int(day):02d}"

    m3 = DATE_COMPACT_RE.match(s)
    if m3:
        day, mon, yr = m3.groups()
        mon_num = MONTHS.get(mon[:3].lower())
        if not mon_num:
            return None
        year_int = int(yr)
        if year_int < 100:
            year_int += 2000
        return f"{year_int:04d}-{mon_num}-{int(day):02d}"

    return None


def _parse_long_date(raw: str) -> str | None:
    m = re.match(
        r"(\d{1,2})\s*(January|February|March|April|May|June|July|August|September|October|November|December)\s*(\d{4})",
        (raw or "").strip(),
        re.IGNORECASE,
    )
    if not m:
        return None
    day, mon, yr = m.groups()
    return f"{int(yr):04d}-{MONTH_NAMES[mon.lower()]}-{int(day):02d}"


def _parse_amount(raw: str, allow_negative: bool = True) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None

    is_neg = False
    upper = s.upper()
    if upper.endswith(("OD", "DR")) or re.search(r"\d\s+D$", upper):
        is_neg = True
    if s.startswith("-") or "-£" in s or "£-" in s:
        is_neg = True

    num_match = re.search(r"([\d,]+\.\d{2})", s)
    if not num_match:
        return None

    val = float(num_match.group(1).replace(",", ""))
    if is_neg and allow_negative:
        val = -val
    return round(val, 2)


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()


def _is_footer_line(text: str) -> bool:
    t = _clean_text(text)
    if not t:
        return True
    for pat in FOOTER_STOP_PATTERNS:
        if pat.search(t):
            return True
    return False


def _is_boilerplate_page(text: str) -> bool:
    lower = (text or "").lower()
    if "your transactions" in lower:
        return False
    hits = sum(1 for marker in BOILERPLATE_MARKERS if marker in lower)
    return hits >= 2


def is_lloyds_pdf(pdf_source: str | Path | bytes | io.BytesIO) -> bool:
    """Return True if the PDF appears to be a Lloyds Bank statement."""
    try:
        with _open_pdf(pdf_source) as pdf:
            sample_parts = []
            for page in pdf.pages[:4]:
                sample_parts.append((page.extract_text() or "").lower())
            sample = "\n".join(sample_parts)

            if "lloyds bank" in sample or "lloydsbank.com" in sample or "loydgb21" in sample:
                return True
            if "pmnt type" in sample and "money out" in sample and "money in" in sample:
                return True
            return False
    except Exception:
        return False


def _extract_metadata(pdf: pdfplumber.PDF) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "opening_balance": None,
        "closing_balance": None,
        "summary_money_in": None,
        "summary_money_out": None,
        "statement_number": None,
        "period_start": None,
        "period_end": None,
        "account_product": None,
    }

    for page in pdf.pages[:2]:
        txt = page.extract_text() or ""
        if not txt:
            continue

        if meta["statement_number"] is None:
            m = re.search(
                r"Statement\s*(?:number|No\.?)\s*(\d+)", txt, re.IGNORECASE
            )
            if m:
                meta["statement_number"] = m.group(1)

        if meta["period_start"] is None:
            m = re.search(
                r"(\d{1,2}\s*(?:January|February|March|April|May|June|July|August|September|October|November|December)\s*\d{4})"
                r"\s*to\s*"
                r"(\d{1,2}\s*(?:January|February|March|April|May|June|July|August|September|October|November|December)\s*\d{4})",
                txt,
                re.IGNORECASE,
            )
            if m:
                meta["period_start"] = _parse_long_date(m.group(1))
                meta["period_end"] = _parse_long_date(m.group(2))

        bal_matches = re.findall(
            r"Balance\s*on\s*\d{1,2}\s*[A-Za-z]+\s*\d{4}\s*"
            r"(-?£?\s*[\d,]+\.\d{2}(?:\s*(?:OD|DR|D))?)",
            txt,
            re.IGNORECASE,
        )
        if bal_matches:
            if meta["opening_balance"] is None:
                meta["opening_balance"] = _parse_amount(bal_matches[0])
            if len(bal_matches) >= 2 and meta["closing_balance"] is None:
                meta["closing_balance"] = _parse_amount(bal_matches[-1])

        if meta["summary_money_in"] is None:
            m = re.search(r"Money\s*in\s*£?\s*([\d,]+\.\d{2})", txt, re.IGNORECASE)
            if m:
                meta["summary_money_in"] = _parse_amount(m.group(1), allow_negative=False)

        if meta["summary_money_out"] is None:
            m = re.search(r"Money\s*out\s*£?\s*([\d,]+\.\d{2})", txt, re.IGNORECASE)
            if m:
                meta["summary_money_out"] = _parse_amount(m.group(1), allow_negative=False)

        if meta["account_product"] is None:
            for line in txt.splitlines():
                stripped = line.strip()
                if re.match(
                    r"^(CLASSIC|CLUB LLOYDS|SILVER|PLATINUM|GOLD|PREMIER|BASIC|STUDENT|GRADUATE|UNDER\s+19S)\b",
                    stripped,
                    re.IGNORECASE,
                ):
                    meta["account_product"] = stripped.split("  ")[0].strip()
                    break

    return meta


def _group_words_into_lines(words: list[dict[str, Any]], y_tol: float = 3.5) -> list[list[dict[str, Any]]]:
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (round(w["top"], 1), w["x0"]))
    lines: list[list[dict[str, Any]]] = []
    current_line: list[dict[str, Any]] = [sorted_words[0]]
    current_top = sorted_words[0]["top"]

    for w in sorted_words[1:]:
        if abs(w["top"] - current_top) <= y_tol:
            current_line.append(w)
            current_top = (current_top * (len(current_line) - 1) + w["top"]) / len(current_line)
        else:
            current_line.sort(key=lambda item: item["x0"])
            lines.append(current_line)
            current_line = [w]
            current_top = w["top"]

    current_line.sort(key=lambda item: item["x0"])
    lines.append(current_line)
    return lines


def _detect_columns_from_header(line_words: list[dict[str, Any]]) -> dict[str, Any] | None:
    """
    Detect Lloyds transaction table header coordinates from a visual line of words.
    Handles both column orderings:
      Layout A: Date | Pmnt Type | Details | Money Out | Money In | Balance
      Layout B: Date | Description | Type | Money In | Money Out | Balance
    Column positions are detected independently; no fixed ordering is assumed.
    """
    texts = [w["text"].strip().lower() for w in line_words]
    joined = " ".join(texts)

    has_date = any(t == "date" for t in texts)
    has_details = any(t in ("details", "description") for t in texts)
    has_balance = any(t.startswith("balance") for t in texts)
    has_money_cols = ("out" in joined and "in" in joined)

    if not (has_date and has_details and has_balance and has_money_cols):
        return None

    date_w = next(w for w in line_words if w["text"].strip().lower() == "date")
    details_w = next(w for w in line_words if w["text"].strip().lower() in ("details", "description"))
    balance_w = next(w for w in line_words if w["text"].strip().lower().startswith("balance"))

    pmnt_w = next(
        (w for w in line_words if w["text"].strip().lower() in ("pmnt", "payment", "type")),
        None,
    )

    out_w = next(
        (w for w in line_words if w["text"].strip().lower() == "out"),
        next(
            (
                w
                for w in line_words
                if "money" in w["text"].strip().lower()
                and "out" in w["text"].strip().lower()
            ),
            None,
        ),
    )
    in_w = next(
        (w for w in line_words if w["text"].strip().lower() == "in"),
        next(
            (
                w
                for w in line_words
                if "money" in w["text"].strip().lower()
                and "in" in w["text"].strip().lower()
            ),
            None,
        ),
    )
    money_words = [w for w in line_words if w["text"].strip().lower() == "money"]

    if not (out_w and in_w):
        return None

    # Include preceding "Money" word and trailing "(£)" token in each column span
    def _col_bounds(label_w: dict[str, Any], prev_money: dict[str, Any] | None) -> tuple[float, float, float]:
        x0 = prev_money["x0"] if prev_money else label_w["x0"]
        x1 = label_w["x1"]
        for w in line_words:
            if w["x0"] >= label_w["x1"] - 1 and w["x0"] - label_w["x1"] <= 20 and "£" in w["text"]:
                x1 = max(x1, w["x1"])
        return x0, x1, (x0 + x1) / 2.0

    out_money = next((mw for mw in money_words if mw["x0"] < out_w["x0"] and out_w["x0"] - mw["x1"] < 15), None)
    in_money = next((mw for mw in money_words if mw["x0"] < in_w["x0"] and in_w["x0"] - mw["x1"] < 15), None)

    out_x0, out_x1, out_xc = _col_bounds(out_w, out_money)
    in_x0, in_x1, in_xc = _col_bounds(in_w, in_money)
    bal_x0, bal_x1, bal_xc = _col_bounds(balance_w, None)

    # Column centers for order-agnostic word bucketing
    date_center = (date_w["x0"] + date_w["x1"]) / 2.0
    type_center = (pmnt_w["x0"] + pmnt_w["x1"]) / 2.0 if pmnt_w else None
    details_center = (details_w["x0"] + details_w["x1"]) / 2.0

    # Determine column ordering in the middle section
    # Layout A: Date | Type | Details | Amount  (type_center < details_center)
    # Layout B: Date | Details | Type | Amount  (details_center < type_center)
    if type_center is not None and details_center is not None:
        type_first = type_center < details_center
    elif type_center is not None:
        type_first = True
    elif details_center is not None:
        type_first = False
    else:
        type_first = True

    # Amount boundary: before the leftmost amount column
    first_amount_xc = min(out_xc, in_xc)
    first_amount_x0 = min(out_x0, in_x0)
    amount_boundary = first_amount_x0 - 15.0

    # Middle section boundary between Type and Details columns
    # Use midpoint of header word positions; x0-based since words are left-aligned
    if type_center is not None and details_center is not None:
        type_details_boundary = (type_center + details_center) / 2.0
    elif type_center is not None:
        type_details_boundary = type_center + 20.0  # Type column, rest flows to details
    elif details_center is not None:
        type_details_boundary = details_center - 20.0  # Details column, rest flows to type
    else:
        type_details_boundary = first_amount_x0 - 15.0

    # Date boundary: midpoint between date column and nearest middle column
    next_middle = min([c for c in [type_center, details_center] if c is not None], default=first_amount_xc)
    date_boundary = (date_center + next_middle) / 2.0

    return {
        "header_top": line_words[0]["top"],
        "date_boundary": date_boundary,
        "type_details_boundary": type_details_boundary,
        "type_first": type_first,
        "amount_boundary": amount_boundary,
        "out_x0": out_x0,
        "out_x1": out_x1,
        "out_xc": out_xc,
        "in_x0": in_x0,
        "in_x1": in_x1,
        "in_xc": in_xc,
        "bal_x0": bal_x0,
        "bal_x1": bal_x1,
        "bal_xc": bal_xc,
    }


def _assign_amount_column(word: dict[str, Any], cols: dict[str, Any]) -> str:
    """Assign a numeric token to 'out', 'in', or 'bal' using nearest column center."""
    x1 = word["x1"]
    xc = (word["x0"] + word["x1"]) / 2.0

    # Compare against both right edge and center for each amount column.
    # No midpoint shortcut: column order varies (In before Out in Layout B),
    # so midpoint boundaries would misroute amounts.
    candidates = {
        "out": min(abs(x1 - cols["out_x1"]), abs(xc - cols["out_xc"])),
        "in": min(abs(x1 - cols["in_x1"]), abs(xc - cols["in_xc"])),
        "bal": min(abs(x1 - cols["bal_x1"]), abs(xc - cols["bal_xc"])),
    }

    return min(candidates, key=candidates.get)


def _extract_leading_date(date_words: list[dict[str, Any]]) -> str | None:
    if not date_words:
        return None
    raw = " ".join(w["text"] for w in date_words).strip()
    parsed = _parse_lloyds_date(raw)
    if parsed:
        return parsed
    # Try first 3 tokens if something extra snuck into date column
    if len(date_words) >= 3:
        parsed = _parse_lloyds_date(" ".join(w["text"] for w in date_words[:3]))
        if parsed:
            return parsed
    return None


def _finalize_tx(tx: dict[str, Any], prev_balance: float | None) -> tuple[dict[str, Any] | None, float | None]:
    desc = _clean_text(tx.get("description", ""))
    desc_upper = desc.upper()

    bal = tx.get("balance")

    # Opening / Closing / Brought Forward / Carried Forward summary rows
    if any(marker in desc_upper for marker in IGNORE_DESC_MARKERS):
        if bal is not None:
            return None, bal
        return None, prev_balance

    money_out = tx.get("money_out")
    money_in = tx.get("money_in")
    pmnt_type = (tx.get("pmnt_type") or "").strip().upper()

    if money_out is None and money_in is None:
        return None, bal if bal is not None else prev_balance

    out_val = abs(money_out) if money_out is not None else 0.0
    in_val = abs(money_in) if money_in is not None else 0.0

    # Cross-check direction using running balance when available
    if prev_balance is not None and bal is not None:
        delta = round(bal - prev_balance, 2)
        if out_val > 0 and in_val == 0:
            if delta > 0 and abs(delta - out_val) <= 0.02:
                # Column mis-assignment corrected by running balance delta
                in_val = out_val
                out_val = 0.0
        elif in_val > 0 and out_val == 0:
            if delta < 0 and abs(abs(delta) - in_val) <= 0.02:
                out_val = in_val
                in_val = 0.0

    # Fallback if both somehow got values (shouldn't happen)
    if out_val > 0 and in_val > 0 and prev_balance is not None and bal is not None:
        delta = round(bal - prev_balance, 2)
        if delta > 0:
            out_val = 0.0
        else:
            in_val = 0.0

    if in_val > 0 and out_val == 0:
        amount = round(in_val, 2)
        tx_type = "Credit"
    elif out_val > 0 and in_val == 0:
        amount = round(-out_val, 2)
        tx_type = "Debit"
    elif in_val == 0 and out_val == 0:
        return None, bal if bal is not None else prev_balance
    else:
        amount = round(in_val - out_val, 2)
        tx_type = "Credit" if amount >= 0 else "Debit"

    result = {
        "date": tx["date"],
        "description": desc or pmnt_type or "Lloyds Transaction",
        "amount": amount,
        "money_in": round(in_val, 2),
        "money_out": round(out_val, 2),
        "balance": bal,
        "pmnt_type": pmnt_type or None,
        "institution": "Lloyds Bank",
        "account_type": "Asset",
        "type": tx_type,
    }

    next_prev = bal if bal is not None else (
        round(prev_balance + amount, 2) if prev_balance is not None else None
    )
    return result, next_prev


def _parse_via_coordinates(pdf: pdfplumber.PDF, meta: dict[str, Any]) -> list[dict[str, Any]]:
    transactions: list[dict[str, Any]] = []
    cols: dict[str, Any] | None = None
    in_tx_section = False
    saw_closing = False
    prev_balance: float | None = meta.get("opening_balance")
    current_tx: dict[str, Any] | None = None

    def _flush_current():
        nonlocal current_tx, prev_balance
        if current_tx is not None:
            finalized, prev_balance = _finalize_tx(current_tx, prev_balance)
            if finalized is not None:
                transactions.append(finalized)
            current_tx = None

    for page in pdf.pages:
        page_text = page.extract_text() or ""
        if _is_boilerplate_page(page_text):
            _flush_current()
            continue

        words = page.extract_words(
            keep_blank_chars=False,
            use_text_flow=False,
            x_tolerance=2,
            y_tolerance=3,
        )
        if not words:
            continue

        lines = _group_words_into_lines(words, y_tol=3.5)
        page_has_header = False
        header_idx = -1

        for idx, line_words in enumerate(lines):
            detected = _detect_columns_from_header(line_words)
            if detected:
                # Fresh table header (either first transaction page or continuation page)
                _flush_current()
                cols = detected
                in_tx_section = True
                saw_closing = False
                page_has_header = True
                header_idx = idx
                break

        if not in_tx_section or cols is None:
            continue

        # On continuation pages without a fresh header, skip if we already closed out the statement
        if not page_has_header and saw_closing:
            continue

        start_idx = header_idx + 1 if page_has_header else 0

        for idx in range(start_idx, len(lines)):
            line_words = lines[idx]
            full_line = _clean_text(" ".join(w["text"] for w in line_words))
            if not full_line:
                continue

            # Skip the wrapped second line of the header ("Type" alone)
            if page_has_header and idx == header_idx + 1 and full_line.strip().lower() == "type":
                continue

            # Stop at footer sections
            if _is_footer_line(full_line):
                _flush_current()
                break

            # Bucket words using header-derived X boundaries
            # Handles both Layout A (Type before Details) and Layout B (Details before Type)
            date_words: list[dict[str, Any]] = []
            type_words: list[dict[str, Any]] = []
            detail_words: list[dict[str, Any]] = []
            money_out: float | None = None
            money_in: float | None = None
            balance: float | None = None

            date_boundary = cols["date_boundary"]
            type_details_boundary = cols["type_details_boundary"]
            type_first = cols["type_first"]
            amount_boundary = cols["amount_boundary"]

            skip_next = False
            for wi, w in enumerate(line_words):
                if skip_next:
                    skip_next = False
                    continue
                txt = w["text"].strip()
                if not txt:
                    continue
                x0 = w["x0"]
                xc = (w["x0"] + w["x1"]) / 2.0

                if xc < date_boundary:
                    date_words.append(w)
                elif x0 >= amount_boundary and AMOUNT_TOKEN_RE.match(txt):
                    amt_val = _parse_amount(txt)
                    if amt_val is not None:
                        col_name = _assign_amount_column(w, cols)
                        # Check for trailing separate OD / DR / D overdraft marker token
                        if col_name == "bal" and wi + 1 < len(line_words):
                            nxt = line_words[wi + 1]["text"].strip().upper()
                            if nxt in ("OD", "DR", "D"):
                                amt_val = -abs(amt_val)
                                skip_next = True
                        if col_name == "out":
                            money_out = amt_val
                        elif col_name == "in":
                            money_in = amt_val
                        elif col_name == "bal":
                            balance = amt_val
                else:
                    # Middle section: assign to Type or Details based on column order
                    if type_first:
                        # Layout A: Date | Type | Details | Amount
                        if x0 < type_details_boundary:
                            type_words.append(w)
                        else:
                            detail_words.append(w)
                    else:
                        # Layout B: Date | Details | Type | Amount
                        if x0 < type_details_boundary:
                            detail_words.append(w)
                        else:
                            type_words.append(w)

            tx_date = _extract_leading_date(date_words)
            if tx_date:
                # Only start a new transaction when this line carries financial data
                # (payment type or amount). A date-like token on a pure continuation
                # line (e.g. wrapped "06APR25 19:20" in Details) must not flush an
                # in-progress transaction that hasn't received its amounts yet.
                has_financial_data = (
                    bool(type_words)
                    or money_out is not None
                    or money_in is not None
                    or balance is not None
                )
                if has_financial_data or current_tx is None:
                    # Start of a new transaction (or opening/closing balance row)
                    _flush_current()

                    desc_text = _clean_text(" ".join(w["text"] for w in detail_words))
                    pmnt_text = _clean_text(" ".join(w["text"] for w in type_words)).upper()
                else:
                    # Date-like token on a pure continuation line (e.g. wrapped
                    # "06APR25 19:20" in Details). Treat as continuation, not a new tx.
                    cont_text = _clean_text(" ".join(w["text"] for w in detail_words))
                    if cont_text and not _is_footer_line(cont_text):
                        current_tx["description"] = _clean_text(
                            f"{current_tx['description']} {cont_text}"
                        )
                    # Do not adopt amounts from this line; they belong to the next real row

                # Handle OCR/layout cases where payment type landed in details first token
                if not pmnt_text and desc_text:
                    first_tok = desc_text.split()[0].upper()
                    if first_tok in KNOWN_PMNT_TYPES and len(desc_text.split()) > 1:
                        pmnt_text = first_tok
                        desc_text = desc_text[len(first_tok):].strip()

                desc_upper = desc_text.upper()
                if "CLOSING BALANCE" in desc_upper or "BALANCE CARRIED FORWARD" in desc_upper:
                    if balance is not None:
                        meta["closing_balance"] = balance
                        prev_balance = balance
                    saw_closing = True
                    current_tx = None
                    continue

                if "OPENING BALANCE" in desc_upper or "BALANCE BROUGHT FORWARD" in desc_upper:
                    if balance is not None:
                        if meta["opening_balance"] is None:
                            meta["opening_balance"] = balance
                        prev_balance = balance
                    current_tx = None
                    continue

                current_tx = {
                    "date": tx_date,
                    "pmnt_type": pmnt_text,
                    "description": desc_text,
                    "money_out": money_out,
                    "money_in": money_in,
                    "balance": balance,
                }
            elif current_tx is not None:
                # Continuation line (e.g., wrapped Details like "03APR25 09:54")
                # Ignore stray lines that have only payment type header text
                if not detail_words and not money_out and not money_in and balance is None:
                    continue

                cont_text = _clean_text(" ".join(w["text"] for w in detail_words))
                if cont_text and not _is_footer_line(cont_text):
                    current_tx["description"] = _clean_text(f"{current_tx['description']} {cont_text}")

                # Some layouts align the amount on the second line of a multi-line entry
                if money_out is not None and current_tx["money_out"] is None:
                    current_tx["money_out"] = money_out
                if money_in is not None and current_tx["money_in"] is None:
                    current_tx["money_in"] = money_in
                if balance is not None and current_tx["balance"] is None:
                    current_tx["balance"] = balance

    _flush_current()
    return transactions


def _parse_via_tables(pdf: pdfplumber.PDF, meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Fallback table extraction for Lloyds PDFs with explicit grid borders."""
    transactions: list[dict[str, Any]] = []
    prev_balance: float | None = meta.get("opening_balance")

    for page in pdf.pages:
        page_text = page.extract_text() or ""
        if _is_boilerplate_page(page_text):
            continue

        tables = page.extract_tables() or []
        for table in tables:
            col_map: dict[str, int] = {}
            for row in table:
                clean = [_clean_text(str(c) if c else "") for c in row]
                if not any(clean):
                    continue

                lower_joined = " ".join(clean).lower()
                if "date" in lower_joined and ("details" in lower_joined or "description" in lower_joined):
                    for i, cell in enumerate(clean):
                        cl = cell.lower()
                        if "date" in cl:
                            col_map["date"] = i
                        elif "type" in cl or "pmnt" in cl:
                            col_map["type"] = i
                        elif "detail" in cl or "desc" in cl:
                            col_map["details"] = i
                        elif "out" in cl:
                            col_map["out"] = i
                        elif "in" in cl:
                            col_map["in"] = i
                        elif "bal" in cl:
                            col_map["bal"] = i
                    continue

                if not col_map or "date" not in col_map:
                    continue

                raw_date = clean[col_map["date"]] if col_map["date"] < len(clean) else ""
                tx_date = _parse_lloyds_date(raw_date)
                if not tx_date:
                    continue

                pmnt_type = clean[col_map["type"]] if "type" in col_map and col_map["type"] < len(clean) else ""
                desc = clean[col_map["details"]] if "details" in col_map and col_map["details"] < len(clean) else ""
                out_raw = clean[col_map["out"]] if "out" in col_map and col_map["out"] < len(clean) else ""
                in_raw = clean[col_map["in"]] if "in" in col_map and col_map["in"] < len(clean) else ""
                bal_raw = clean[col_map["bal"]] if "bal" in col_map and col_map["bal"] < len(clean) else ""

                tx_candidate = {
                    "date": tx_date,
                    "pmnt_type": pmnt_type,
                    "description": desc,
                    "money_out": _parse_amount(out_raw, allow_negative=False),
                    "money_in": _parse_amount(in_raw, allow_negative=False),
                    "balance": _parse_amount(bal_raw),
                }
                finalized, prev_balance = _finalize_tx(tx_candidate, prev_balance)
                if finalized is not None:
                    transactions.append(finalized)

    return transactions


def _parse_via_text_stream(pdf: pdfplumber.PDF, meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Fallback regex text parser using running-balance deltas to determine Money In vs Out."""
    transactions: list[dict[str, Any]] = []
    prev_balance: float | None = meta.get("opening_balance")
    in_tx_section = False
    current_tx: dict[str, Any] | None = None

    def _flush():
        nonlocal current_tx, prev_balance
        if current_tx is not None:
            finalized, prev_balance = _finalize_tx(current_tx, prev_balance)
            if finalized is not None:
                transactions.append(finalized)
            current_tx = None

    line_re = re.compile(
        r"^(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\s+"
        r"(?:([A-Z]{2,4})\s+)?"
        r"(.+?)\s+"
        r"(-?£?[\d,]+\.\d{2}(?:\s*(?:OD|DR|D))?)"
        r"(?:\s+(-?£?[\d,]+\.\d{2}(?:\s*(?:OD|DR|D))?))?$",
        re.IGNORECASE,
    )

    for page in pdf.pages:
        txt = page.extract_text() or ""
        if not txt or _is_boilerplate_page(txt):
            continue

        if "your transactions" in txt.lower() or ("money out" in txt.lower() and "money in" in txt.lower()):
            in_tx_section = True

        if not in_tx_section:
            continue

        for raw_line in txt.splitlines():
            line = _clean_text(raw_line)
            if not line:
                continue

            if _is_footer_line(line):
                _flush()
                continue

            m = line_re.match(line)
            if m:
                raw_date, pmnt_type, desc, num1_raw, num2_raw = m.groups()
                tx_date = _parse_lloyds_date(raw_date)
                if not tx_date:
                    continue

                desc_upper = desc.upper()
                if any(marker in desc_upper for marker in IGNORE_DESC_MARKERS):
                    _flush()
                    last_bal = _parse_amount(num2_raw if num2_raw else num1_raw)
                    if last_bal is not None:
                        prev_balance = last_bal
                        if "OPENING" in desc_upper and meta["opening_balance"] is None:
                            meta["opening_balance"] = last_bal
                        if "CLOSING" in desc_upper:
                            meta["closing_balance"] = last_bal
                    continue

                _flush()
                pmnt_up = (pmnt_type or "").upper()
                if pmnt_up and pmnt_up not in KNOWN_PMNT_TYPES:
                    desc = f"{pmnt_type} {desc}"
                    pmnt_up = ""

                amt_val: float | None = None
                bal_val: float | None = None
                if num2_raw:
                    amt_val = _parse_amount(num1_raw, allow_negative=False)
                    bal_val = _parse_amount(num2_raw)
                else:
                    amt_val = _parse_amount(num1_raw, allow_negative=False)

                money_in = None
                money_out = None
                if amt_val is not None:
                    if prev_balance is not None and bal_val is not None:
                        delta = round(bal_val - prev_balance, 2)
                        if delta > 0:
                            money_in = amt_val
                        else:
                            money_out = amt_val
                    elif pmnt_up in CREDIT_PMNT_TYPES:
                        money_in = amt_val
                    else:
                        money_out = amt_val

                current_tx = {
                    "date": tx_date,
                    "pmnt_type": pmnt_up,
                    "description": desc,
                    "money_out": money_out,
                    "money_in": money_in,
                    "balance": bal_val,
                }
            elif current_tx is not None and not INLINE_DATE_PREFIX_RE.match(line):
                # Continuation description line
                if not re.match(r"^(date|type|pmnt|details|money\s+out|balance)\b", line, re.IGNORECASE):
                    current_tx["description"] = _clean_text(f"{current_tx['description']} {line}")

    _flush()
    return transactions


def parse_lloyds_pdf_detailed(pdf_path: str | Path | bytes | io.BytesIO) -> dict[str, Any]:
    """
    Parse a Lloyds Bank UK PDF statement (including multi-page statements).
    Returns both detailed transaction records (with payment type & running balance)
    and extracted statement metadata.
    """
    with _open_pdf(pdf_path) as pdf:
        meta = _extract_metadata(pdf)

        txs = _parse_via_coordinates(pdf, meta)
        if not txs:
            txs = _parse_via_tables(pdf, meta)
        if not txs:
            txs = _parse_via_text_stream(pdf, meta)

        # Populate closing/opening fallbacks from parsed transactions
        if meta["opening_balance"] is None and txs and txs[0].get("balance") is not None:
            meta["opening_balance"] = round(txs[0]["balance"] - txs[0]["amount"], 2)
        if meta["closing_balance"] is None and txs and txs[-1].get("balance") is not None:
            meta["closing_balance"] = txs[-1]["balance"]

    return {
        "transactions": txs,
        "metadata": meta,
    }


def parse_lloyds_pdf(pdf_path: str | Path | bytes | io.BytesIO) -> pd.DataFrame:
    """
    Parses Lloyds Bank UK PDF statements (single- or multi-page) and returns a
    standardized DataFrame matching Parsers/amex.py and Parsers/monzo.py.

    Columns: ['date', 'description', 'amount', 'institution', 'account_type', 'type']
    """
    result = parse_lloyds_pdf_detailed(pdf_path)
    txs = result["transactions"]
    if not txs:
        return pd.DataFrame(columns=STANDARD_COLUMNS)

    rows = [
        {
            "date": tx["date"],
            "description": tx["description"],
            "amount": tx["amount"],
            "institution": tx["institution"],
            "account_type": tx["account_type"],
            "type": tx["type"],
        }
        for tx in txs
    ]
    return pd.DataFrame(rows, columns=STANDARD_COLUMNS)
