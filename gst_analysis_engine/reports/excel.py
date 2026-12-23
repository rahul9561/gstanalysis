"""Excel workbook. Totals are live formulas with their results stored, so any viewer shows them."""

from __future__ import annotations

import io
from datetime import datetime
from decimal import Decimal

import xlsxwriter
from xlsxwriter.utility import xl_col_to_name, xl_rowcol_to_cell

from ..parser import COLUMN_NAMES, HEAD_NAMES, HEADS, TABLE_TITLES

NAVY, BLUE, ORANGE = "#1B2370", "#257DE0", "#F47230"
# Lakh/crore grouping for positive amounts; negatives fall back to western grouping.
MONEY = '[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;#,##0.00'
PERCENT = '0.00"%"'


class _Book:
    def __init__(self) -> None:
        self.buffer = io.BytesIO()
        self.book = xlsxwriter.Workbook(self.buffer, {"in_memory": True, "strings_to_formulas": False,
                                                      "strings_to_urls": False})
        base = {"font_name": "Calibri", "font_size": 10, "valign": "vcenter"}

        def fmt(**extra):
            return self.book.add_format({**base, **extra})

        line = {"border": 1, "border_color": "#DDE2F0"}
        self.title = fmt(bold=True, font_size=16, font_color=NAVY)
        self.subtitle = fmt(font_color="#6B7290")
        self.section = fmt(bold=True, font_size=11, font_color="#FFFFFF", bg_color=NAVY)
        self.header = fmt(bold=True, bg_color="#EEF1FB", font_color=NAVY, text_wrap=True, align="center", **line)
        self.label = fmt(bg_color="#F2F4FB", bold=True, **line)
        self.text = fmt(align="left", **line)
        self.wrap = fmt(text_wrap=True, align="left", **line)
        self.plain_wrap = fmt(text_wrap=True, valign="top")
        self.integer = fmt(num_format="0", align="right", **line)
        self.date = fmt(num_format="dd-mmm-yyyy", align="left", **line)
        self.money = fmt(num_format=MONEY, align="right", **line)
        self.percent = fmt(num_format=PERCENT, align="right", **line)
        total = {"bold": True, "bg_color": "#EEF1FB", "top": 2, **line}
        self.total_label = fmt(**total)
        self.total_money = fmt(num_format=MONEY, align="right", **total)
        self.good = fmt(font_color="#006C10", bold=True, **line)
        self.bad = fmt(font_color="#B42324", bold=True, **line)
        self.warn = fmt(font_color="#8A5A00", bold=True, **line)

    def sheet(self, name: str, title: str, subtitle: str, widths: list[float], landscape: bool = True):
        ws = self.book.add_worksheet(name)
        ws.hide_gridlines(2)
        ws.set_paper(9)
        if landscape:
            ws.set_landscape()
        ws.fit_to_pages(1, 0)
        for col, width in enumerate(widths):
            ws.set_column(col, col, width)
        ws.set_row(0, 26)
        ws.write_string(0, 0, title, self.title)
        ws.write_string(1, 0, subtitle, self.subtitle)
        return ws

    def put(self, ws, row: int, col: int, value, cell_format=None) -> None:
        if value is None:
            ws.write_string(row, col, "–", cell_format or self.text)
        elif isinstance(value, Decimal):
            ws.write_number(row, col, float(value), cell_format or self.money)
        elif isinstance(value, int):
            ws.write_number(row, col, value, cell_format or self.integer)
        elif hasattr(value, "year"):
            ws.write_datetime(row, col, datetime(value.year, value.month, value.day), self.date)
        else:
            ws.write_string(row, col, str(value), cell_format or self.text)

    def sum_column(self, ws, row: int, col: int, first: int, last: int, value: Decimal) -> None:
        name = xl_col_to_name(col)
        ws.write_formula(row, col, f"=SUM({name}{first + 1}:{name}{last + 1})", self.total_money, float(value))


def build_excel(data: dict) -> bytes:
    b = _Book()
    payer, cover = data["taxpayer"], data["coverage"]
    name = payer["trade_name"] or payer["legal_name"]
    subtitle = f"{payer['gstin']} · {name} · {cover['from']:%b %Y} to {cover['to']:%b %Y} · amounts in ₹"
    b.book.set_properties({"title": f"GST analysis {payer['gstin']}", "subject": "GSTR-3B analysis"})
    _summary(b, data, subtitle)
    _periods(b, data, subtitle)
    _itc(b, data, subtitle)
    _filing(b, data, subtitle)
    _return_lines(b, data, subtitle)
    _checks(b, data, subtitle)
    _notes(b, data, subtitle)
    b.book.close()
    return b.buffer.getvalue()


def _summary(b: _Book, data: dict, subtitle: str) -> None:
    ws = b.sheet("Summary", "GST Analysis Report", subtitle, [38, 24, 38, 24], landscape=False)
    payer, cover, s = data["taxpayer"], data["coverage"], data["summary"]
    row = 3

    def block(title: str, items: list[tuple]) -> None:
        nonlocal row
        ws.merge_range(row, 0, row, 3, title, b.section)
        row += 1
        for i, (label, value, *fmt) in enumerate(items):
            r, c = row + i // 2, (i % 2) * 2
            ws.write_string(r, c, label, b.label)
            b.put(ws, r, c + 1, value, *fmt)
        row += (len(items) + 1) // 2 + 1

    block("Business", [
        ("GSTIN", payer["gstin"]), ("Report status", data["status"].replace("_", " ").title()),
        ("Legal name", payer["legal_name"]), ("Trade name", payer["trade_name"]),
        ("Constitution (from PAN)", payer["constitution"]), ("State", payer["state"]),
        ("Returns analysed", cover["returns"]), ("Months covered", cover["months_covered"]),
        ("Period from", cover["from"]), ("Period to", cover["to"]),
    ])
    block("Supplies", [
        ("Total outward supplies", s["total_outward_supplies"]), ("Taxable supplies", s["taxable_supplies"]),
        ("Monthly average", s["monthly_average_supplies"]),
        ("Annualised (estimate)", s["annualised_supplies_estimate"]),
        ("Zero rated supplies", s["zero_rated_supplies"]), ("Nil rated / exempt supplies", s["exempt_supplies"]),
    ])
    block("Tax and input tax credit", [
        ("Output tax (Table 3.1)", s["output_tax"]["total"]),
        ("Average tax rate on taxable supplies", s["effective_tax_rate_pct"], b.percent),
        ("Net ITC claimed (Table 4C)", s["itc_net"]["total"]),
        ("Net ITC as % of output tax", s["itc_to_output_tax_pct"], b.percent),
        ("Net tax payable (Table 6.1)", s["tax_liability"]), ("Paid by ITC", s["paid_by_itc"]),
        ("Paid in cash", s["paid_in_cash"]), ("Net ITC less ITC used", s["itc_net_less_used"]["total"]),
    ])
    block("Filing", [
        ("Returns on time", s["returns_on_time"]), ("Returns late", s["returns_late"]),
        ("Interest paid", s["interest_paid"]), ("Late fee paid", s["late_fee_paid"]),
    ])
    ws.merge_range(row, 0, row, 3, "Observations", b.section)
    colours = {"HIGH": b.bad, "MEDIUM": b.warn, "POSITIVE": b.good}
    for item in data["observations"]:
        row += 1
        ws.write_string(row, 0, item["severity"].title(), colours.get(item["severity"], b.text))
        ws.merge_range(row, 1, row, 3, f"{item['title']}. {item['detail']}", b.wrap)
        ws.set_row(row, 15 * (1 + (len(item["title"]) + len(item["detail"])) // 85))


def _periods(b: _Book, data: dict, subtitle: str) -> None:
    ws = b.sheet("Period-wise", "Period-wise performance", subtitle, [17, 8] + [15] * 13)
    headers = ["Period", "Months", "Taxable supplies", "Zero rated", "Nil / exempt", "Non-GST", "E-commerce 9(5)",
               "Total supplies", "Growth", "IGST", "CGST", "SGST", "Cess", "Output tax", "Tax rate"]
    ws.set_row(3, 30)
    for col, text in enumerate(headers):
        ws.write_string(3, col, text, b.header)
    first = 4
    for i, p in enumerate(data["periods"]):
        r = first + i
        b.put(ws, r, 0, p["period"])
        b.put(ws, r, 1, p["months"])
        for col, key in enumerate(("taxable_supplies", "zero_rated_supplies", "exempt_supplies", "non_gst_supplies",
                                   "ecommerce_9_5_supplies"), 2):
            b.put(ws, r, col, p[key])
        ws.write_formula(r, 7, f"=SUM(C{r + 1}:G{r + 1})", b.money, float(p["total_outward_supplies"]))
        b.put(ws, r, 8, p["growth_pct"], b.percent)
        for col, head in enumerate(HEADS, 9):
            b.put(ws, r, col, p["output_tax"][head])
        ws.write_formula(r, 13, f"=SUM(J{r + 1}:M{r + 1})", b.money, float(p["output_tax"]["total"]))
        b.put(ws, r, 14, p["effective_tax_rate_pct"], b.percent)
    last, total = first + len(data["periods"]) - 1, first + len(data["periods"])
    s = data["summary"]
    ws.write_string(total, 0, "Total", b.total_label)
    for col in (1, 8, 14):
        ws.write_string(total, col, "", b.total_label)
    sums = [s["taxable_supplies"], s["zero_rated_supplies"], s["exempt_supplies"], s["non_gst_supplies"],
            s["ecommerce_9_5_supplies"], s["total_outward_supplies"], None, *[s["output_tax"][h] for h in HEADS],
            s["output_tax"]["total"]]
    for col, value in enumerate(sums, 2):
        if value is not None:
            b.sum_column(ws, total, col, first, last, value)
    ws.freeze_panes(first, 1)
    chart = b.book.add_chart({"type": "column"})
    chart.add_series({"name": "Total supplies", "categories": ["Period-wise", first, 0, last, 0],
                      "values": ["Period-wise", first, 7, last, 7], "fill": {"color": BLUE}, "gap": 120})
    _style_chart(chart, "Total outward supplies (₹)", legend=False)
    ws.insert_chart(total + 2, 0, chart)


def _itc(b: _Book, data: dict, subtitle: str) -> None:
    ws = b.sheet("ITC and payment", "Input tax credit and tax payment", subtitle, [17] + [15] * 13)
    headers = ["Period", "ITC available", "ITC reversed", "Net ITC claimed", "Output tax", "Net ITC % of output tax",
               "Net tax payable", "Paid by IGST credit", "Paid by CGST credit", "Paid by SGST credit",
               "Paid by cess credit", "Paid in cash", "Net ITC less ITC used", "Interest + late fee"]
    ws.set_row(3, 30)
    for col, text in enumerate(headers):
        ws.write_string(3, col, text, b.header)
    first, s = 4, data["summary"]
    for i, p in enumerate(data["periods"]):
        r = first + i
        b.put(ws, r, 0, p["period"])
        b.put(ws, r, 1, p["itc_gross"])
        b.put(ws, r, 2, p["itc_reversed"])
        ws.write_formula(r, 3, f"=B{r + 1}-C{r + 1}", b.money, float(p["itc_net"]["total"]))
        b.put(ws, r, 4, p["output_tax"]["total"])
        ws.write_formula(r, 5, f'=IF(E{r + 1}=0,"–",D{r + 1}/E{r + 1}*100)', b.percent,
                         "–" if p["itc_to_output_tax_pct"] is None else float(p["itc_to_output_tax_pct"]))
        b.put(ws, r, 6, p["tax_liability"])
        for col, head in enumerate(HEADS, 7):
            b.put(ws, r, col, p["itc_used"][head])
        b.put(ws, r, 11, p["paid_in_cash"])
        ws.write_formula(r, 12, f"=D{r + 1}-SUM(H{r + 1}:K{r + 1})", b.money, float(p["itc_net_less_used"]["total"]))
        b.put(ws, r, 13, p["interest_paid"] + p["late_fee_paid"])
    last, total = first + len(data["periods"]) - 1, first + len(data["periods"])
    ws.write_string(total, 0, "Total", b.total_label)
    ws.write_string(total, 5, "", b.total_label)
    sums = {1: s["itc_gross"], 2: s["itc_reversed"], 3: s["itc_net"]["total"], 4: s["output_tax"]["total"],
            6: s["tax_liability"], 11: s["paid_in_cash"], 12: s["itc_net_less_used"]["total"],
            13: s["interest_paid"] + s["late_fee_paid"], **{7 + i: s["itc_used"][h] for i, h in enumerate(HEADS)}}
    for col, value in sums.items():
        b.sum_column(ws, total, col, first, last, value)
    ws.freeze_panes(first, 1)

    row = total + 2
    ws.merge_range(row, 0, row, 5, "Credit by tax head", b.section)
    for col, text in enumerate(["Head", "Net ITC claimed", "ITC used", "Net ITC less used"]):
        ws.write_string(row + 1, col, text, b.header)
    for i, head in enumerate(HEADS):
        r = row + 2 + i
        ws.write_string(r, 0, HEAD_NAMES[head], b.label)
        b.put(ws, r, 1, s["itc_net"][head])
        ws.write_formula(r, 2, f"={xl_rowcol_to_cell(total, 7 + i)}", b.money, float(s["itc_used"][head]))
        ws.write_formula(r, 3, f"=B{r + 1}-C{r + 1}", b.money, float(s["itc_net_less_used"][head]))
    chart = b.book.add_chart({"type": "column"})
    for title, col, colour in (("Output tax", 4, BLUE), ("Net ITC claimed", 3, ORANGE)):
        chart.add_series({"name": title, "categories": ["ITC and payment", first, 0, last, 0],
                          "values": ["ITC and payment", first, col, last, col], "fill": {"color": colour},
                          "gap": 80, "overlap": -5})
    _style_chart(chart, "Output tax and net ITC (₹)", legend=True)
    ws.insert_chart(row + 8, 0, chart)


def _style_chart(chart, title: str, legend: bool) -> None:
    chart.set_title({"name": title, "name_font": {"size": 12, "color": NAVY}, "overlay": False})
    chart.set_legend({"position": "top"} if legend else {"none": True})
    chart.set_y_axis({"num_format": MONEY.replace(".00", ""), "min": 0, "line": {"none": True},
                      "major_gridlines": {"visible": True, "line": {"color": "#E6E8F0"}}})
    chart.set_size({"width": 760, "height": 320})


def _filing(b: _Book, data: dict, subtitle: str) -> None:
    ws = b.sheet("Filing", "Filing record", subtitle, [17, 13, 13, 22, 16, 16, 12, 13, 44])
    for col, text in enumerate(["Period", "Year", "Frequency", "ARN", "Filed on", "Standard due date", "Days late",
                                "Status", "Source file"]):
        ws.write_string(3, col, text, b.header)
    for r, p in enumerate(data["periods"], 4):
        f = p["filing"]
        late = f["status"] == "LATE"
        for col, value in enumerate([p["period"], p["financial_year"], p["frequency"].title(), f["arn"], f["filed_on"],
                                     f["due_on"], f["delay_days"]]):
            b.put(ws, r, col, value)
        ws.write_string(r, 7, f["status"].replace("_", " ").capitalize(), b.bad if late else b.good if f["filed_on"] else b.warn)
        b.put(ws, r, 8, p["source_file"])
    ws.freeze_panes(4, 1)


def _return_lines(b: _Book, data: dict, subtitle: str) -> None:
    """Every amount printed in every return: one row per form line, one column per period."""
    returns = data["returns"]
    ws = b.sheet("GSTR-3B data", "GSTR-3B data as filed", subtitle + ' · "–" = not applicable on the form, blank = not in this return',
                 [62, 22] + [17] * len(returns))
    ws.write_string(3, 0, "Form line", b.header)
    ws.write_string(3, 1, "Amount", b.header)
    for col, ret in enumerate(returns, 2):
        ws.write_string(3, col, ret["period"], b.header)
    row = 4
    for table, title in TABLE_TITLES.items():
        rows: dict[str, dict] = {}
        for ret in returns:
            for key, values in ret["tables"].get(table, {}).items():
                rows.setdefault(key, values)
        if not rows:
            continue
        ws.merge_range(row, 0, row, 1 + len(returns), title, b.section)
        row += 1
        for key, sample in rows.items():
            for column in [c for c in sample if c != "label"]:
                ws.write_string(row, 0, sample["label"], b.text)
                ws.write_string(row, 1, COLUMN_NAMES[column], b.text)
                for col, ret in enumerate(returns, 2):
                    line = ret["tables"].get(table, {}).get(key)
                    if line is None or column not in line:
                        ws.write_blank(row, col, None, b.text)
                    else:
                        b.put(ws, row, col, line[column], b.money)
                row += 1
    ws.freeze_panes(4, 2)
    ws.repeat_rows(3)


def _checks(b: _Book, data: dict, subtitle: str) -> None:
    ws = b.sheet("Checks", "Reconciliation checks", subtitle, [17, 62, 10, 16, 12, 70])
    for col, text in enumerate(["Period", "Check", "Result", "Largest difference", "Tolerance", "Detail"]):
        ws.write_string(3, col, text, b.header)
    row = 4
    for c in data["checks"]:
        b.put(ws, row, 0, c["period"])
        b.put(ws, row, 1, c["title"])
        ws.write_string(row, 2, c["status"].title(), b.good if c["status"] == "PASS" else b.bad)
        b.put(ws, row, 3, c["max_difference"])
        b.put(ws, row, 4, c["tolerance"])
        b.put(ws, row, 5, c["detail"], b.wrap)
        row += 1
    ws.autofilter(3, 0, row - 1, 5)
    ws.freeze_panes(4, 0)
    ws.repeat_rows(3)


def _notes(b: _Book, data: dict, subtitle: str) -> None:
    ws = b.sheet("Notes", "Reading notes", subtitle, [120], landscape=False)
    row = 3
    for title, lines in (("Warnings", data["warnings"]), ("How the figures are worked out", data["notes"])):
        if not lines:
            continue
        ws.write_string(row, 0, title, b.section)
        for line in lines:
            row += 1
            ws.write_string(row, 0, line, b.plain_wrap)
            ws.set_row(row, 15 * (1 + len(line) // 120))
        row += 2
