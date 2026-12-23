"""PDF report (ReportLab, A4)."""

from __future__ import annotations

import io
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, KeepTogether, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle)

from ..analysis import inr, pct
from ..parser import COLUMN_NAMES, HEAD_NAMES, HEADS, TABLE_TITLES

ASSETS = Path(__file__).resolve().parent / "assets"
FONT, MEDIUM, BOLD = "Roboto-Regular", "Roboto-Medium", "Roboto-Bold"
HEADING, HEADING_SEMI, DISPLAY = "Montserrat-Bold", "Montserrat-SemiBold", "Poppins-SemiBold"

NAVY, NAVY_LIGHT = HexColor("#1b2370"), HexColor("#3446b4")
INK, MUTED = HexColor("#1d2342"), HexColor("#666a80")
LABEL_BG, ZEBRA, BORDER = HexColor("#f2f4fb"), HexColor("#f8f9fd"), HexColor("#dde2f0")
GOOD, WARN, BAD, INFO = HexColor("#0a7d1c"), HexColor("#b45309"), HexColor("#c22b2c"), HexColor("#2370cd")
SERIES_1, SERIES_2 = HexColor("#257de0"), HexColor("#f47230")
SEVERITY = {"HIGH": BAD, "MEDIUM": WARN, "LOW": INFO, "POSITIVE": GOOD, "INFO": MUTED}

MARGIN = 13 * mm
WIDTH = A4[0] - 2 * MARGIN


def _register_fonts() -> None:
    for name in (FONT, MEDIUM, BOLD, HEADING, HEADING_SEMI, DISPLAY):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(ASSETS / f"{name}.ttf")))


def _style(name: str, font: str, size: float, color=INK, **extra) -> ParagraphStyle:
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=extra.pop("leading", size * 1.35),
                          textColor=color, **extra)


BODY = _style("body", FONT, 8.5)
CELL = _style("cell", FONT, 7.6)
CELL_BOLD = _style("cell_bold", BOLD, 7.6)
NUMBER = _style("number", FONT, 7.6, alignment=TA_RIGHT)
NUMBER_BOLD = _style("number_bold", BOLD, 7.6, alignment=TA_RIGHT)
HEAD = _style("head", MEDIUM, 7.4, white)
HEAD_RIGHT = _style("head_right", MEDIUM, 7.4, white, alignment=TA_RIGHT)
SMALL = _style("small", FONT, 7.2, MUTED)


def _colored(text: str, color, bold: bool = True) -> Paragraph:
    return Paragraph(f'<font color="#{color.hexval()[2:]}">{escape(text)}</font>', CELL_BOLD if bold else CELL)


def _fit(text: str, font: str, size: float, width: float) -> str:
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


# --------------------------------------------------------------------------- building blocks

class Banner(Flowable):
    """Title block with logo, business identity and status."""

    def __init__(self, data: dict, logo: Path | None):
        super().__init__()
        self.data, self.logo, self.width, self.height = data, logo, WIDTH, 34 * mm

    def draw(self) -> None:
        c, data = self.canv, self.data
        payer, cover = data["taxpayer"], data["coverage"]
        c.saveState()
        clip = c.beginPath()
        clip.roundRect(0, 0, self.width, self.height, 8)
        c.clipPath(clip, stroke=0)
        c.linearGradient(0, 0, self.width, 0, (NAVY, NAVY_LIGHT))
        c.restoreState()
        x, top = 6 * mm, self.height - 6 * mm
        if self.logo:
            image = ImageReader(str(self.logo))
            w, h = image.getSize()
            height = 8 * mm
            width = min(height * w / h, 50 * mm)
            c.drawImage(image, x, top - height + 2 * mm, width, width * h / w, mask="auto")
            top -= height + 1 * mm
        box = 52 * mm
        text_width = self.width - box - 18 * mm
        c.setFillColor(white)
        c.setFont(HEADING, 15)
        c.drawString(x, top - 4 * mm, "GST ANALYSIS REPORT")
        c.setFont(MEDIUM, 9)
        c.drawString(x, top - 9.5 * mm, _fit(payer["trade_name"] or payer["legal_name"], MEDIUM, 9, text_width))
        c.setFont(FONT, 7.8)
        c.drawString(x, top - 14 * mm, f"GSTIN {payer['gstin']}  ·  GSTR-3B  ·  {cover['from']:%b %Y} to {cover['to']:%b %Y}")

        ok = data["status"] == "VERIFIED"
        bx, by, bh = self.width - box - 6 * mm, 8 * mm, 18 * mm
        c.setFillColor(white)
        c.roundRect(bx, by, box, bh, 5, stroke=0, fill=1)
        c.setFillColor(GOOD if ok else WARN)
        c.circle(bx + 5 * mm, by + bh - 5.6 * mm, 1.5 * mm, stroke=0, fill=1)
        c.setFont(HEADING_SEMI, 9.5)
        c.drawString(bx + 8.5 * mm, by + bh - 6.8 * mm, "VERIFIED" if ok else "NEEDS REVIEW")
        c.setFillColor(MUTED)
        c.setFont(FONT, 7)
        passed = sum(1 for k in data["checks"] if k["status"] == "PASS")
        c.drawString(bx + 4 * mm, by + 6.6 * mm, f"{passed} of {len(data['checks'])} checks passed")
        c.drawString(bx + 4 * mm, by + 3 * mm, f"Generated {datetime.fromisoformat(data['generated_at']):%d %b %Y, %I:%M %p}")


class SectionTitle(Flowable):
    def __init__(self, text: str):
        super().__init__()
        self.text, self.width, self.height = text, WIDTH, 7.5 * mm

    def draw(self) -> None:
        c = self.canv
        c.setFillColor(NAVY)
        c.roundRect(0, 0, self.width, self.height, 3, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont(HEADING_SEMI, 9.5)
        c.drawString(4 * mm, 2.5 * mm, self.text)


class Tiles(Flowable):
    """Row of headline figures: (label, value, note)."""

    def __init__(self, tiles: list[tuple[str, str, str]]):
        super().__init__()
        self.tiles, self.width, self.height = tiles, WIDTH, 19 * mm

    def draw(self) -> None:
        c, gap = self.canv, 3 * mm
        w = (self.width - gap * (len(self.tiles) - 1)) / len(self.tiles)
        for i, (label, value, note) in enumerate(self.tiles):
            x, inner = i * (w + gap), w - 6 * mm
            c.setStrokeColor(BORDER)
            c.setFillColor(white)
            c.roundRect(x, 0, w, self.height, 4, stroke=1, fill=1)
            c.setFillColor(MUTED)
            c.setFont(MEDIUM, 7)
            c.drawString(x + 3 * mm, self.height - 5 * mm, _fit(label, MEDIUM, 7, inner))
            size = 13.0
            while size > 7 and pdfmetrics.stringWidth(value, DISPLAY, size) > inner:
                size -= 0.5
            c.setFillColor(INK)
            c.setFont(DISPLAY, size)
            c.drawString(x + 3 * mm, 7.2 * mm, value)
            c.setFillColor(MUTED)
            c.setFont(FONT, 6.8)
            c.drawString(x + 3 * mm, 3 * mm, _fit(note, FONT, 6.8, inner))


def compact(value, trim: bool = False) -> str:
    """Short rupee amount for chart labels: ₹10.07 L, ₹1.25 Cr."""
    value = Decimal(value)
    for size, unit in ((Decimal(10) ** 7, "Cr"), (Decimal(10) ** 5, "L"), (Decimal(1000), "K")):
        if abs(value) >= size:
            scaled = (value / size).quantize(Decimal("0.01"))
            return f"₹{scaled.normalize() if trim else scaled:f} {unit}"
    return f"₹{value:.0f}"


def _axis_top(peak: float) -> tuple[float, float]:
    """Round axis maximum and tick step giving 3 to 5 intervals."""
    if peak <= 0:
        return 1, 1
    magnitude = 10 ** (len(str(int(peak))) - 1)
    for factor in (0.2, 0.25, 0.5, 1, 2, 2.5):
        step = magnitude * factor
        if peak <= step * 4:
            break
    count = 1
    while count * step < peak:
        count += 1
    return count * step, step


class ColumnChart(Flowable):
    """Grouped columns from a zero baseline; one value axis, labelled directly while there is room."""

    def __init__(self, title: str, labels: list[str], series: list[tuple[str, object, list[Decimal]]],
                 width: float, height: float = 56 * mm):
        super().__init__()
        self.title, self.labels, self.series, self.width, self.height = title, labels, series, width, height

    def draw(self) -> None:
        c = self.canv
        c.setStrokeColor(BORDER)
        c.setFillColor(white)
        c.roundRect(0, 0, self.width, self.height, 4, stroke=1, fill=1)
        c.setFillColor(INK)
        c.setFont(HEADING_SEMI, 8)
        c.drawString(4 * mm, self.height - 6 * mm, self.title)
        head = 10 * mm
        if len(self.series) > 1:
            x = 4 * mm
            for name, color, _ in self.series:
                c.setFillColor(color)
                c.roundRect(x, self.height - 11 * mm, 2.4 * mm, 2.4 * mm, 0.8, stroke=0, fill=1)
                c.setFillColor(MUTED)
                c.setFont(FONT, 7)
                c.drawString(x + 3.6 * mm, self.height - 10.7 * mm, name)
                x += 8 * mm + pdfmetrics.stringWidth(name, FONT, 7)
            head = 15 * mm
        left, right, bottom = 17 * mm, self.width - 4 * mm, 9 * mm
        plot = self.height - head - bottom - 3 * mm
        values = [max(float(v), 0) for _, _, vs in self.series for v in vs]
        top, step = _axis_top(max(values, default=0))
        tick = 0.0
        while tick <= top * 1.001:
            y = bottom + plot * tick / top
            c.setStrokeColor(MUTED if tick == 0 else BORDER)
            c.setLineWidth(0.6 if tick == 0 else 0.4)
            c.line(left, y, right, y)
            c.setFillColor(MUTED)
            c.setFont(FONT, 6.5)
            c.drawRightString(left - 1.5 * mm, y - 2, compact(Decimal(str(tick)), trim=True))
            tick += step
        slot = (right - left) / len(self.labels)
        gap = 1.5
        bar = min(slot * 0.62 / len(self.series), 13 * mm)
        group = bar * len(self.series) + gap * (len(self.series) - 1)
        widest = max(pdfmetrics.stringWidth(compact(v), MEDIUM, 6.5) for _, _, vs in self.series for v in vs)
        direct = widest <= slot / len(self.series) - 2
        every = 1
        while max(pdfmetrics.stringWidth(t, FONT, 6.8) for t in self.labels) > slot * every - 3:
            every += 1
        for i, label in enumerate(self.labels):
            centre = left + slot * (i + 0.5)
            for k, (_, color, vs) in enumerate(self.series):
                x = centre - group / 2 + k * (bar + gap)
                h = plot * max(float(vs[i]), 0) / top
                if h > 0:
                    r = min(2.0, bar / 3, h)
                    p = c.beginPath()
                    p.moveTo(x, bottom)
                    p.lineTo(x, bottom + h - r)
                    p.curveTo(x, bottom + h - r / 2, x + r / 2, bottom + h, x + r, bottom + h)
                    p.lineTo(x + bar - r, bottom + h)
                    p.curveTo(x + bar - r / 2, bottom + h, x + bar, bottom + h - r / 2, x + bar, bottom + h - r)
                    p.lineTo(x + bar, bottom)
                    p.close()
                    c.setFillColor(color)
                    c.drawPath(p, stroke=0, fill=1)
                if direct:
                    c.setFillColor(INK)
                    c.setFont(MEDIUM, 6.5)
                    anchor = centre + (k - (len(self.series) - 1) / 2) * max(bar + gap, widest + 3)
                    c.drawCentredString(anchor, bottom + h + 2.5, compact(vs[i]))
            if i % every == 0:
                c.setFillColor(MUTED)
                c.setFont(FONT, 6.8)
                c.drawCentredString(centre, bottom - 4 * mm, label)


def _table(header: list[str], rows: list[list], widths: list[float], *, text_columns=(0,), total: bool = False) -> Table:
    """Striped table. Widths are relative; columns outside ``text_columns`` are right aligned."""
    scale = WIDTH / sum(widths)
    # One size for all numbers: as large as the widest amount allows, so that amounts never wrap.
    fits = [(widths[i] * scale - 10.5) / pdfmetrics.stringWidth(str(v), BOLD, 1) for row in rows for i, v in enumerate(row)
            if i not in text_columns and not isinstance(v, Flowable) and str(v)]
    size = max(min([NUMBER.fontSize, *fits]), 5)
    number, number_bold = (ParagraphStyle(s.name + "_fit", parent=s, fontSize=size) for s in (NUMBER, NUMBER_BOLD))
    body = [[Paragraph(escape(h), HEAD if i in text_columns else HEAD_RIGHT) for i, h in enumerate(header)]]
    for n, row in enumerate(rows):
        bold = total and n == len(rows) - 1
        left, right = (CELL_BOLD, number_bold) if bold else (CELL, number)
        body.append([v if isinstance(v, Flowable) else Paragraph(escape(str(v)), left if i in text_columns else right)
                     for i, v in enumerate(row)])
    table = Table(body, colWidths=[w * scale for w in widths], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY_LIGHT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [white, ZEBRA]), ("LINEBELOW", (0, 0), (-1, -1), 0.4, BORDER),
        ("BOX", (0, 0), (-1, -1), 0.4, BORDER), ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    if total:
        style += [("BACKGROUND", (0, -1), (-1, -1), LABEL_BG), ("LINEABOVE", (0, -1), (-1, -1), 0.8, NAVY)]
    table.setStyle(TableStyle(style))
    return table


def _details(items: list[tuple[str, str]]) -> Table:
    cells = [cell for label, value in items
             for cell in (Paragraph(escape(label), CELL_BOLD), Paragraph(escape(str(value) or "–"), CELL))]
    cells += [""] * (-len(cells) % 4)
    table = Table([cells[i:i + 4] for i in range(0, len(cells), 4)],
                  colWidths=[WIDTH * f for f in (0.18, 0.32, 0.18, 0.32)])
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER), ("BACKGROUND", (0, 0), (0, -1), LABEL_BG),
        ("BACKGROUND", (2, 0), (2, -1), LABEL_BG), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


# --------------------------------------------------------------------------- report

def build_pdf(data: dict, logo="default") -> bytes:
    _register_fonts()
    logo_path = ASSETS / "av-logo.png" if logo == "default" else Path(logo) if logo else None
    if logo_path and not logo_path.is_file():
        raise FileNotFoundError(f"Logo not found: {logo_path}")
    payer = data["taxpayer"]

    def footer(canvas, doc) -> None:
        canvas.saveState()
        canvas.setStrokeColor(BORDER)
        canvas.line(MARGIN, 11 * mm, A4[0] - MARGIN, 11 * mm)
        canvas.setFillColor(MUTED)
        canvas.setFont(FONT, 7)
        canvas.drawString(MARGIN, 7 * mm, f"GST analysis · {payer['gstin']} · Confidential, automated analysis, not issued by GSTN")
        canvas.drawRightString(A4[0] - MARGIN, 7 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    doc = BaseDocTemplate(buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                          bottomMargin=15 * mm, title=f"GST Analysis Report {payer['gstin']}", author="GST Analysis Engine",
                          subject="GSTR-3B analysis")
    frame = Frame(MARGIN, 15 * mm, WIDTH, A4[1] - MARGIN - 15 * mm, 0, 0, 0, 0)
    doc.addPageTemplates(PageTemplate("page", [frame], onPage=footer))
    doc.build(_story(data, logo_path))
    return buffer.getvalue()


def _section(number: int, title: str, *content) -> list:
    """Section heading that stays with the start of its content; long tables may run over pages."""
    needed = content[0].height + 12 * mm if isinstance(content[0], (Tiles, ColumnChart)) else 45 * mm
    return [Spacer(1, 5 * mm), CondPageBreak(needed), SectionTitle(f"{number}. {title}"), Spacer(1, 2.5 * mm), *content]


def _story(data: dict, logo: Path | None) -> list:
    payer, cover, s, periods = data["taxpayer"], data["coverage"], data["summary"], data["periods"]
    gap = Spacer(1, 3 * mm)
    names = [p["period"] for p in periods]
    story: list = [Banner(data, logo)]

    story += _section(
        1, "Business and key figures",
        Tiles([
            ("Total outward supplies", inr(s["total_outward_supplies"], 0), f"{cover['months_covered']} months, {cover['returns']} returns"),
            ("Monthly average", inr(s["monthly_average_supplies"], 0), f"Annualised estimate {compact(s['annualised_supplies_estimate'])}"),
            ("Output tax", inr(s["output_tax"]["total"], 0), f"Average rate {pct(s['effective_tax_rate_pct'])}"),
        ]), gap,
        Tiles([
            ("Net ITC claimed", inr(s["itc_net"]["total"], 0), f"{pct(s['itc_to_output_tax_pct'])} of output tax"),
            ("GST paid in cash", inr(s["paid_in_cash"], 0), f"{pct(s['cash_share_pct'])} of net tax payable"),
            ("Returns filed on time", f"{s['returns_on_time']} of {cover['returns']}", "Against standard due dates"),
        ]), gap,
        _details([
            ("GSTIN", payer["gstin"]), ("PAN", payer["pan"]),
            ("Legal name", payer["legal_name"]), ("Trade name", payer["trade_name"]),
            ("Constitution", payer["constitution"] + " (from PAN)"), ("State", f"{payer['state']} ({payer['state_code']})"),
            ("Period covered", f"{cover['from']:%d %b %Y} to {cover['to']:%d %b %Y}"),
            ("Missing months", ", ".join(cover["missing_months"]) or "None"),
        ]))

    story += _section(2, "Observations", _table(
        ["Level", "Finding"],
        [[_colored(o["severity"].title(), SEVERITY[o["severity"]]),
          Paragraph(f'<font name="{BOLD}">{escape(o["title"])}</font><br/>{escape(o["detail"])}', CELL)]
         for o in data["observations"]] or [["–", "Nothing to report."]], [12, 88], text_columns=(0, 1)))

    story += _section(
        3, "Period-wise supplies and tax",
        ColumnChart("Total outward supplies", names,
                    [("Supplies", SERIES_1, [p["total_outward_supplies"] for p in periods])], WIDTH), gap,
        _table(["Period", "Taxable", "Zero rated, exempt, other", "Total supplies", "Growth", "CGST + SGST", "IGST + cess", "Output tax"],
               [[p["period"], inr(p["taxable_supplies"]), inr(p["total_outward_supplies"] - p["taxable_supplies"]),
                 inr(p["total_outward_supplies"]), pct(p["growth_pct"], signed=True),
                 inr(p["output_tax"]["cgst"] + p["output_tax"]["sgst"]),
                 inr(p["output_tax"]["igst"] + p["output_tax"]["cess"]), inr(p["output_tax"]["total"])] for p in periods]
               + [["Total", inr(s["taxable_supplies"]), inr(s["total_outward_supplies"] - s["taxable_supplies"]),
                   inr(s["total_outward_supplies"]), "", inr(s["output_tax"]["cgst"] + s["output_tax"]["sgst"]),
                   inr(s["output_tax"]["igst"] + s["output_tax"]["cess"]), inr(s["output_tax"]["total"])]],
               [14, 14, 12, 14, 10, 14, 11, 14], total=True))
    years = data["financial_years"]
    if len(years) > 1:
        story += [gap, _table(
            ["Financial year", "Months", "Total supplies", "Monthly average", "Output tax", "Net ITC", "Paid in cash"],
            [[y["financial_year"], y["months_covered"], inr(y["total_outward_supplies"]), inr(y["monthly_average_supplies"]),
              inr(y["output_tax"]["total"]), inr(y["itc_net"]["total"]), inr(y["paid_in_cash"])] for y in years],
            [14, 8, 16, 16, 15, 15, 15])]

    story += _section(
        4, "Input tax credit and payment",
        ColumnChart("Output tax and net ITC claimed", names,
                    [("Output tax", SERIES_1, [p["output_tax"]["total"] for p in periods]),
                     ("Net ITC claimed", SERIES_2, [p["itc_net"]["total"] for p in periods])], WIDTH), gap,
        _table(["Period", "ITC available", "Reversed", "Net ITC", "% of output tax", "Tax payable", "Paid by ITC", "Paid in cash", "ITC not used"],
               [[p["period"], inr(p["itc_gross"]), inr(p["itc_reversed"]), inr(p["itc_net"]["total"]),
                 pct(p["itc_to_output_tax_pct"]), inr(p["tax_liability"]), inr(p["paid_by_itc"]), inr(p["paid_in_cash"]),
                 inr(p["itc_net_less_used"]["total"])] for p in periods]
               + [["Total", inr(s["itc_gross"]), inr(s["itc_reversed"]), inr(s["itc_net"]["total"]),
                   pct(s["itc_to_output_tax_pct"]), inr(s["tax_liability"]), inr(s["paid_by_itc"]), inr(s["paid_in_cash"]),
                   inr(s["itc_net_less_used"]["total"])]],
               [14, 13, 11, 13, 10, 13, 13, 13, 12], total=True), gap,
        KeepTogether([_table(
            ["Credit by tax head", "Output tax", "Net ITC claimed", "ITC used", "Net ITC less used"],
            [[HEAD_NAMES[h], *[inr(s[k][h]) for k in ("output_tax", "itc_net", "itc_used", "itc_net_less_used")]] for h in HEADS],
            [24, 19, 19, 19, 19]), Spacer(1, 1.5 * mm),
            Paragraph("Table 6.1 is filed in whole rupees, so credit used can differ from credit claimed by a few paise or rupees.", SMALL)]))

    def filing_status(f: dict) -> Paragraph:
        if f["status"] == "LATE":
            return _colored(f"{f['delay_days']} day(s) late", BAD)
        return _colored("On time", GOOD) if f["status"] == "ON_TIME" else _colored("Unknown", WARN)

    story += _section(5, "Filing record", _table(
        ["Period", "Type", "ARN", "Filed on", "Standard due date", "Status", "Interest", "Late fee"],
        [[p["period"], p["frequency"].title(), p["filing"]["arn"] or "–",
          f"{p['filing']['filed_on']:%d %b %Y}" if p["filing"]["filed_on"] else "–", f"{p['filing']['due_on']:%d %b %Y}",
          filing_status(p["filing"]), inr(p["interest_paid"]), inr(p["late_fee_paid"])] for p in periods],
        [14, 10, 18, 13, 14, 13, 9, 9], text_columns=(0, 1, 2, 3, 4, 5)))

    titles: dict[str, list[dict]] = {}
    for check in data["checks"]:
        titles.setdefault(check["title"], []).append(check)
    rows = []
    for title, items in titles.items():
        failed = [c for c in items if c["status"] == "FAIL"]
        differences = [c["max_difference"] for c in items if c["max_difference"] is not None]
        rows.append([title, f"{len(items) - len(failed)} of {len(items)}", inr(max(differences)) if differences else "–",
                     _colored("Failed: " + ", ".join(c["period"] for c in failed), BAD) if failed else _colored("Passed", GOOD)])
    story += _section(6, "Reconciliation checks", _table(
        ["Check", "Returns passed", "Largest difference", "Result"], rows, [54, 14, 16, 20], text_columns=(0, 3)))
    if data["warnings"]:
        story += [gap, *[Paragraph("• " + escape(w), _style("warning", FONT, 8, WARN)) for w in data["warnings"]]]

    story += _section(7, "Return figures as filed", *_filed_lines(data["returns"]))
    story += _section(8, "How to read this report",
                      *[Paragraph("• " + escape(n), _style("note", FONT, 8, leftIndent=8, bulletIndent=0, firstLineIndent=-8, spaceAfter=3))
                        for n in data["notes"]])
    return story


def _filed_lines(returns: list[dict]) -> list:
    """Form lines with an amount in at least one return, four periods per table."""
    out: list = [Paragraph("Lines that are zero or not applicable in every return shown are left out here; "
                           "the Excel and JSON outputs have every line.", SMALL)]
    for start in range(0, len(returns), 4):
        group = returns[start:start + 4]
        rows = []
        for table, title in TABLE_TITLES.items():
            lines: dict = {}
            for ret in group:
                for key, values in ret["tables"].get(table, {}).items():
                    for column, value in values.items():
                        if column != "label" and value:
                            lines.setdefault((key, column), values["label"])
            if lines:
                rows.append([Paragraph(escape(title), CELL_BOLD), "", *[""] * len(group)])
            previous = None
            for (key, column), label in lines.items():
                rows.append(["" if key == previous else label, COLUMN_NAMES[column],
                             *[inr(r["tables"].get(table, {}).get(key, {}).get(column)) for r in group]])
                previous = key
        if rows:
            table = _table(["Form line", "Amount", *[r["period"] for r in group]], rows,
                           [40, 18, *[14] * len(group)], text_columns=(0, 1))
            spans = [("SPAN", (0, i), (-1, i)) for i, row in enumerate(rows, 1) if isinstance(row[0], Paragraph)]
            table.setStyle(TableStyle(spans + [("BACKGROUND", (0, a[1]), (-1, a[1]), LABEL_BG) for _, a, _ in spans]))
            out += [Spacer(1, 2 * mm), table]
    return out
