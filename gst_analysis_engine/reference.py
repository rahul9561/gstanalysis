"""GST reference data: states, GSTIN rules, tax periods and GSTR-3B due dates."""

from __future__ import annotations

import re
from datetime import date, timedelta

MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")
_MONTHS = [name[:3].lower() for name in MONTH_NAMES]

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "25": "Daman and Diu", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "28": "Andhra Pradesh (old)", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala",
    "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman and Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
}

# Quarterly (QRMP) GSTR-3B is due on the 22nd in these states and on the 24th in all others.
QRMP_22ND_STATES = {"22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36", "37"}

PAN_HOLDER_TYPES = {
    "P": "Individual / Proprietorship", "C": "Company", "H": "Hindu Undivided Family", "F": "Firm / LLP",
    "A": "Association of Persons", "T": "Trust", "B": "Body of Individuals", "L": "Local Authority",
    "J": "Artificial Juridical Person", "G": "Government",
}

GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{3}\b")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_checksum_ok(gstin: str) -> bool:
    """Check the GSTIN pattern and its 15th (check) character."""
    if not GSTIN_RE.fullmatch(gstin):
        return False
    total = 0
    for i, ch in enumerate(gstin[:14]):
        product = _CHARS.index(ch) * (1 + i % 2)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36] == gstin[14]


def next_month(year: int, month: int, day: int = 1) -> date:
    return date(year + month // 12, month % 12 + 1, day)


def parse_period(financial_year: str, label: str) -> tuple[date, date]:
    """``("2025-26", "Apr-Jun")`` or ``("2025-26", "April")`` -> first and last day of the period."""
    fy = re.search(r"(20\d{2})\s*-\s*(?:20)?\d{2}", financial_year or "")
    words = [w[:3] for w in re.findall(r"[a-z]+", (label or "").lower())]
    months = [_MONTHS.index(w) + 1 for w in words if w in _MONTHS]
    error = ValueError(f"Unrecognised tax period: {financial_year!r} {label!r}")
    if not fy or len(months) not in (1, 2):
        raise error
    first_year = int(fy.group(1))
    years = [first_year if m >= 4 else first_year + 1 for m in months]
    start = date(years[0], months[0], 1)
    end = next_month(years[-1], months[-1]) - timedelta(days=1)
    if end < start:
        raise error
    return start, end


def due_date(end: date, months: int, state_code: str) -> date:
    """Standard GSTR-3B due date. CBIC extensions for individual periods are not considered."""
    day = 20 if months == 1 else 22 if state_code in QRMP_22ND_STATES else 24
    return next_month(end.year, end.month, day)
