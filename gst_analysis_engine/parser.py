"""Read one GSTR-3B PDF (GST portal layout) into a :class:`ParsedReturn`.

Cells come from the ruled tables in the PDF. Rows are matched by their printed label, never by
position, so extra rows or page breaks do not shift values. A row that is absent stays absent
and is reported in ``warnings``; it is never silently taken as zero.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import pymupdf

from .exceptions import (InvalidPDFError, ParseError, PasswordRequiredError, ScannedPDFError,
                         UnsupportedDocumentError)
from .reference import GSTIN_RE, MONTH_NAMES, gstin_checksum_ok, parse_period

if hasattr(pymupdf, "no_recommend_layout"):  # otherwise find_tables() prints a notice to stdout
    pymupdf.no_recommend_layout()

# When the pymupdf_layout package is installed, newer PyMuPDF versions guess table areas from the page layout and
# merge the separate GSTR-3B tables into one. The form has ruled lines, so always use those.
_FIND_TABLES = ({"use_layout": False}
                if "use_layout" in inspect.signature(pymupdf.table.find_tables).parameters else {})
WATERMARK_MIN_SIZE = 40
_GSTIN_ANYWHERE = re.compile(r"(?=(\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{3}))")
HEADS = ("igst", "cgst", "sgst", "cess")
HEAD_NAMES = {"igst": "Integrated tax", "cgst": "Central tax", "sgst": "State/UT tax", "cess": "Cess"}
_VALUE_HEADS = ("taxable_value", *HEADS)
_VALUE_IGST = ("taxable_value", "igst")
_INTER_INTRA = ("inter_state", "intra_state")

# (table, key, official label, columns, label pattern, required context or None)
ROWS = [
    ("3.1", "outward_taxable", "(a) Outward taxable supplies (other than zero rated, nil rated and exempted)",
     _VALUE_HEADS, r"outward taxable supplies \(other than", None),
    ("3.1", "zero_rated", "(b) Outward taxable supplies (zero rated)",
     _VALUE_HEADS, r"outward taxable supplies \(zero", None),
    ("3.1", "nil_exempt", "(c) Other outward supplies (nil rated, exempted)",
     _VALUE_HEADS, r"other outward supplies", None),
    ("3.1", "reverse_charge", "(d) Inward supplies (liable to reverse charge)",
     _VALUE_HEADS, r"inward supplies \(liable to reverse", None),
    ("3.1", "non_gst", "(e) Non-GST outward supplies", _VALUE_HEADS, r"non-? ?gst outward", None),
    ("3.1.1", "eco_operator", "(i) Supplies on which e-commerce operator pays tax u/s 9(5)",
     _VALUE_HEADS, r"on which electronic commerce operator pays", None),
    ("3.1.1", "eco_supplier", "(ii) Supplies made through e-commerce operator u/s 9(5)",
     _VALUE_HEADS, r"made by registered person through", None),
    ("3.2", "unregistered", "Supplies made to unregistered persons", _VALUE_IGST,
     r"supplies made to unregistered", None),
    ("3.2", "composition", "Supplies made to composition taxable persons", _VALUE_IGST,
     r"supplies made to composition", None),
    ("3.2", "uin_holders", "Supplies made to UIN holders", _VALUE_IGST, r"supplies made to uin", None),
    ("4", "import_goods", "A(1) Import of goods", HEADS, r"import of goods", None),
    ("4", "import_services", "A(2) Import of services", HEADS, r"import of services", None),
    ("4", "itc_reverse_charge", "A(3) Inward supplies liable to reverse charge", HEADS,
     r"inward supplies liable to reverse", None),
    ("4", "itc_isd", "A(4) Inward supplies from ISD", HEADS, r"inward supplies from isd", None),
    ("4", "itc_other", "A(5) All other ITC", HEADS, r"all other itc", None),
    ("4", "reversed_rules", "B(1) Reversed under rules 38, 42, 43 and section 17(5)", HEADS, r"as per rules?", "4B"),
    ("4", "reversed_others", "B(2) Reversed - others", HEADS, r"\bothers$", "4B"),
    ("4", "net_itc", "C. Net ITC available (A-B)", HEADS, r"net itc available", None),
    ("4", "reclaimed", "D(1) ITC reclaimed that was reversed earlier", HEADS, r"itc reclaimed", None),
    ("4", "ineligible", "D(2) Ineligible ITC u/s 16(4) and PoS rules", HEADS, r"ineligible itc under section", None),
    ("4", "ineligible_17_5", "D(1) Ineligible ITC u/s 17(5) (older form)", HEADS, r"as per section 17", "4D"),
    ("4", "ineligible_others", "D(2) Ineligible ITC - others (older form)", HEADS, r"\bothers$", "4D"),
    ("5", "inward_exempt", "Composition, exempt and nil rated inward supplies", _INTER_INTRA,
     r"from a supplier under composition", None),
    ("5", "inward_non_gst", "Non-GST inward supplies", _INTER_INTRA, r"^non-? ?gst supply", None),
    ("5.1", "interest_computed", "System computed interest", HEADS, r"^system computed", None),
    ("5.1", "interest_paid", "Interest paid", HEADS, r"^interest( paid)?$", None),
    ("5.1", "late_fee", "Late fee", HEADS, r"^late fees?$", None),
]

_ITC_COLUMNS = tuple(f"itc_{h}" for h in HEADS)
PAYMENT_COLUMNS = {  # keyed by the number of amounts printed in a Table 6.1 row
    10: ("tax_payable", "adjustment", "net_payable", *_ITC_COLUMNS, "cash", "interest", "late_fee"),
    8: ("tax_payable", *_ITC_COLUMNS, "cash", "interest", "late_fee"),  # form without the adjustment columns
}
_PAYMENT_HEADS = {name.lower(): head for head, name in HEAD_NAMES.items()}

COLUMN_NAMES = {
    "taxable_value": "Taxable value", **HEAD_NAMES, "inter_state": "Inter-state", "intra_state": "Intra-state",
    "tax_payable": "Tax payable", "adjustment": "Adjustment", "net_payable": "Net tax payable",
    "itc_igst": "Paid by IGST credit", "itc_cgst": "Paid by CGST credit", "itc_sgst": "Paid by SGST credit",
    "itc_cess": "Paid by cess credit", "cash": "Paid in cash", "interest": "Interest in cash",
    "late_fee": "Late fee in cash",
}
TABLE_TITLES = {
    "3.1": "3.1 Outward supplies and inward supplies liable to reverse charge",
    "3.1.1": "3.1.1 Supplies notified under section 9(5)",
    "3.2": "3.2 Inter-state supplies out of 3.1(a)",
    "4": "4. Eligible ITC",
    "5": "5. Exempt, nil rated and non-GST inward supplies",
    "5.1": "5.1 Interest and late fee for previous tax period",
    "6.1A": "6.1(A) Payment of tax - other than reverse charge",
    "6.1B": "6.1(B) Payment of tax - reverse charge and u/s 9(5)",
}
ROW_LABELS = {(table, key): label for table, key, label, *_ in ROWS}
ROW_LABELS.update({(t, h): name for t in ("6.1A", "6.1B") for h, name in HEAD_NAMES.items()})

REQUIRED = [("3.1", k) for k in ("outward_taxable", "zero_rated", "nil_exempt", "reverse_charge", "non_gst")] \
    + [("4", k) for k in ("import_goods", "import_services", "itc_reverse_charge", "itc_isd", "itc_other",
                          "reversed_rules", "reversed_others", "net_itc")] \
    + [(t, h) for t in ("6.1A", "6.1B") for h in HEADS]

_CONTEXTS = [
    (r"^\(?a\)?\.? ?itc available", "4A"),
    (r"^\(?b\)?\.? ?itc reversed", "4B"),
    (r"^\(?d\)?\.? ?(other details|ineligible itc$)", "4D"),
    (r"^\(a\) other than reverse charge", "6.1A"),
    (r"^\(b\) reverse charge", "6.1B"),
]
_FIELDS = [
    (r"^gstin", "gstin"), (r"legal name", "legal_name"), (r"trade name", "trade_name"),
    (r"date of arn", "arn_date"), (r"\barn$", "arn"), (r"^year$", "financial_year"), (r"^period$", "period_label"),
]


@dataclass
class ParsedReturn:
    """One filed GSTR-3B return exactly as printed."""

    source: str
    gstin: str
    financial_year: str
    period_label: str
    start: date
    end: date
    legal_name: str = ""
    trade_name: str = ""
    arn: str = ""
    arn_date: date | None = None
    filed_watermark: bool = False
    #: tables[table][row][column] -> Decimal, or None where the form prints "-" (not applicable)
    tables: dict[str, dict[str, dict[str, Decimal | None]]] = field(default_factory=dict)
    #: "Breakup of tax liability declared": month -> head -> amount
    liability_breakup: dict[str, dict[str, Decimal | None]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def months(self) -> int:
        return (self.end.year - self.start.year) * 12 + self.end.month - self.start.month + 1

    @property
    def label(self) -> str:
        first, last = MONTH_NAMES[self.start.month - 1][:3], MONTH_NAMES[self.end.month - 1][:3]
        return f"{first} {self.start.year}" if self.months == 1 else f"{first}-{last} {self.end.year}"

    def get(self, table: str, row: str, column: str) -> Decimal:
        """Amount for calculations: absent and not-applicable cells count as zero."""
        return self.tables.get(table, {}).get(row, {}).get(column) or Decimal(0)

    def has(self, table: str, row: str) -> bool:
        return row in self.tables.get(table, {})


def parse_amount(text: str) -> Decimal | None:
    """``"1,234.50"`` -> Decimal, ``"-"`` -> None. Raises ValueError for anything else."""
    cleaned = re.sub(r"[\s,₹]", "", text)
    if cleaned in {"-", "–", "—", "NA", "N/A"}:
        return None
    if re.fullmatch(r"\(.+\)", cleaned):
        cleaned = "-" + cleaned[1:-1]
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        value = Decimal("NaN")
    if not value.is_finite():
        raise ValueError(f"not an amount: {text!r}")
    return value


def _page_chars(page) -> tuple[list, bool]:
    """Characters as (x, y, char, line top) without the diagonal FILED watermark, and whether it was seen."""
    chars, filed = [], False
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            rotated = abs(line["dir"][1]) > 0.01
            for span in line["spans"]:
                if rotated or span["size"] > WATERMARK_MIN_SIZE:
                    filed |= "FILED" in "".join(c["c"] for c in span["chars"]).upper()
                    continue
                for c in span["chars"]:
                    x0, y0, x1, y1 = c["bbox"]
                    chars.append(((x0 + x1) / 2, (y0 + y1) / 2, c["c"], line["bbox"][1]))
    return chars, filed


def _cell_text(chars: list, bbox) -> str:
    x0, y0, x1, y1 = bbox
    out, previous_top = [], None
    for x, y, ch, top in chars:
        if x0 <= x < x1 and y0 <= y < y1:
            if previous_top is not None and abs(top - previous_top) > 1:
                out.append(" ")
            out.append(ch)
            previous_top = top
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _open(data: bytes, source: str, password: str | None):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise InvalidPDFError(f"{source}: the file is not a readable PDF.") from exc
    if doc.needs_pass and not (password and doc.authenticate(password)):
        doc.close()
        raise PasswordRequiredError(
            f"{source}: the PDF is password protected" + (" and the password is wrong." if password else "."))
    return doc


def _read(data: bytes, source: str, password: str | None) -> tuple[list[list[str]], str, bool]:
    rows, text, filed = [], [], False
    with _open(data, source, password) as doc:
        for page in doc:
            chars, seen = _page_chars(page)
            filed |= seen
            text.append("".join(c[2] for c in chars))
            for table in page.find_tables(**_FIND_TABLES).tables:
                rows.extend([_cell_text(chars, cell) for cell in row.cells if cell] for row in table.rows)
    return rows, "\n".join(text), filed


def parse_gstr3b(data: bytes, source: str = "document.pdf", password: str | None = None) -> ParsedReturn:
    rows, text, filed = _read(data, source, password)
    if len(text.strip()) < 50:
        raise ScannedPDFError(f"{source}: no text found. Scanned or image PDFs are not supported; "
                              "download the return PDF from the GST portal.")
    if not re.search(r"GSTR\s*-?\s*3B", text, re.I):
        raise UnsupportedDocumentError(f"{source}: this is not a GSTR-3B return.")

    info: dict[str, str] = {}
    tables: dict = {}
    breakup: dict = {}
    warnings: list[str] = []
    context = ""

    def store(target: dict, key: str, label: str, columns, values: list[str]) -> None:
        if key in target:
            warnings.append(f"Row '{label}' appears more than once; the first one was used.")
        elif len(values) != len(columns):
            warnings.append(f"Row '{label}' has {len(values)} values, expected {len(columns)}; it was not read.")
        else:
            try:
                target[key] = {c: parse_amount(v) for c, v in zip(columns, values)}
            except ValueError as exc:
                warnings.append(f"Row '{label}' was not read: {exc}.")

    for cells in rows:
        if not cells or not cells[0]:
            continue
        label, values = cells[0], cells[1:]
        low = label.lower()
        new_context = next((c for pattern, c in _CONTEXTS if re.search(pattern, low)), None)
        if new_context:
            context = new_context
        elif len(values) == 1:
            name = next((n for pattern, n in _FIELDS if re.search(pattern, low)), None)
            if name:
                info.setdefault(name, values[0])
        elif low in _PAYMENT_HEADS and context.startswith("6.1"):
            columns = PAYMENT_COLUMNS.get(len(values), PAYMENT_COLUMNS[10])
            store(tables.setdefault(context, {}), _PAYMENT_HEADS[low], f"{context} {label}", columns, values)
        elif re.fullmatch(rf"({'|'.join(MONTH_NAMES)}) 20\d\d", label, re.I):
            store(breakup, label, f"Liability breakup {label}", HEADS, values)
        else:
            for table, key, official, columns, pattern, needed in ROWS:
                if re.search(pattern, low) and needed in (None, context):
                    store(tables.setdefault(table, {}), key, official, columns, values)
                    break

    gstin = info.get("gstin", "").replace(" ", "")
    if not GSTIN_RE.fullmatch(gstin):
        # Page text has no spaces ("supplier03ABCDE1234F1Z52(a)"), so word boundaries never match:
        # try every position and keep the first candidate whose check character is right.
        gstin = next((m.group(1) for m in _GSTIN_ANYWHERE.finditer(text) if gstin_checksum_ok(m.group(1))), "")
        if not gstin:
            raise ParseError(f"{source}: GSTIN not found.")
    try:
        start, end = parse_period(info.get("financial_year", ""), info.get("period_label", ""))
    except ValueError as exc:
        raise ParseError(f"{source}: the tax period could not be read.") from exc

    arn_date = None
    try:
        arn_date = datetime.strptime(info.get("arn_date", ""), "%d/%m/%Y").date()
    except ValueError:
        warnings.append("Date of ARN is missing or unreadable, so the filing delay could not be worked out.")
    for table, key in REQUIRED:
        if key not in tables.get(table, {}):
            warnings.append(f"Table {table}: row '{ROW_LABELS[table, key]}' was not found or not readable.")

    return ParsedReturn(
        source=source, gstin=gstin, financial_year=info["financial_year"], period_label=info["period_label"],
        start=start, end=end, legal_name=info.get("legal_name", ""), trade_name=info.get("trade_name", ""),
        arn=info.get("arn", ""), arn_date=arn_date, filed_watermark=filed, tables=tables,
        liability_breakup=breakup, warnings=warnings)
