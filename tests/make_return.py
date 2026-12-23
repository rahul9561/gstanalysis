"""Draws fictional GSTR-3B PDFs in the portal's layout, so tests need no real taxpayer data."""

from __future__ import annotations

import io

from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table

from gst_analysis_engine.reference import _CHARS, gstin_checksum_ok

STYLE = getSampleStyleSheet()["BodyText"]
STYLE.fontSize, STYLE.leading = 7, 8


def gstin(state: str = "27", pan: str = "AAAPZ1234C") -> str:
    """Made-up GSTIN with a correct check digit."""
    return next(f"{state}{pan}1Z{c}" for c in _CHARS if gstin_checksum_ok(f"{state}{pan}1Z{c}"))


def n(value) -> str:
    return value if isinstance(value, str) else f"{value:.2f}"


def make_return(*, gst: str | None = None, year="2025-26", period="April", arn="AA270425000001A", arn_date="15/05/2025",
                taxable=100000.0, igst=0.0, cgst=9000.0, sgst=9000.0, rcm=0.0, itc=(0.0, 5000.0, 5000.0),
                reversed_itc=0.0, net_itc=None, used=None, cash=None, interest=0.0, late_fee=0.0,
                eco=False, old_payment=False, drop: str = "", password: str | None = None, title="Form GSTR-3B") -> bytes:
    gst = gst or gstin()
    due = [igst, cgst, sgst]
    net = list(net_itc) if net_itc else [itc[0], itc[1] - reversed_itc, itc[2] - reversed_itc]
    used = used if used is not None else [min(a, b) for a, b in zip(net, due)]
    cash = cash if cash is not None else [d - u for d, u in zip(due, used)]
    zeros = [0.0] * 4
    buffer = io.BytesIO()

    def table(rows, widths):
        rows = [[Paragraph(escape(n(c)), STYLE) for c in row] for row in rows if not (drop and drop in n(row[0]))]
        return [Table(rows, colWidths=widths, style=[("GRID", (0, 0), (-1, -1), 0.5, colors.black)]), Spacer(1, 12)]

    story = [Paragraph(title, STYLE)]
    story += table([["Year", year], ["Period", period]], [80, 100])
    story += table([["GSTIN of the supplier", gst], ["2(a). Legal name of the registered person", "TEST PERSON"],
                    ["2(b). Trade name, if any", "TEST & SONS <DEMO>"], ["2(c). ARN", arn], ["2(d). Date of ARN", arn_date]], [200, 300])
    supply = [235, 70, 60, 60, 60, 40]
    story += table([
        ["Nature of Supplies", "Total taxable value", "Integrated tax", "Central tax", "State/UT tax", "Cess"],
        ["(a) Outward taxable supplies (other than zero rated, nil rated and exempted)", f"{taxable:,.2f}", igst, cgst, sgst, 0.0],
        ["(b) Outward taxable supplies (zero rated)", 0.0, 0.0, "-", "-", 0.0],
        ["(c ) Other outward supplies (nil rated, exempted)", 2500.0, "-", "-", "-", "-"],
        ["(d) Inward supplies (liable to reverse charge)", rcm * 10, 0.0, rcm, rcm, 0.0],
        ["(e) Non-GST outward supplies", 0.0, "-", "-", "-", "-"]], supply)
    if eco:
        story += table([
            ["Nature of Supplies", "Total taxable value", "Integrated tax", "Central tax", "State/UT tax", "Cess"],
            ["(i) Taxable supplies on which electronic commerce operator pays tax u/s 9(5)", *[0.0] * 5],
            ["(ii) Taxable supplies made by registered person through electronic commerce operator, on which electronic "
             "commerce operator is required to pay tax u/s 9(5)", 700.0, "-", "-", "-", "-"]], supply)
    story += table([
        ["Nature of Supplies", "Total taxable value", "Integrated tax"],
        ["Supplies made to Unregistered Persons", 0.0, 0.0],
        ["Supplies made to Composition Taxable Persons", 0.0, 0.0], ["Supplies made to UIN holders", 0.0, 0.0]], [235, 145, 145])
    heads = ["Details", "Integrated tax", "Central tax", "State/UT tax", "Cess"]
    credit = [245, 70, 70, 70, 70]
    blank = [""] * 4
    story += table([
        heads, ["A. ITC Available (whether in full or part)", *blank], ["(1) Import of goods", *zeros],
        ["(2) Import of services", *zeros], ["(3) Inward supplies liable to reverse charge (other than 1 & 2 above)", *zeros],
        ["(4) Inward supplies from ISD", *zeros], ["(5) All other ITC", *itc, 0.0], ["B. ITC Reversed", *blank],
        ["(1) As per rules 38,42 & 43 of CGST Rules and section 17(5)", 0.0, reversed_itc, reversed_itc, 0.0], ["(2) Others", *zeros],
        ["C. Net ITC available (A-B)", *net, 0.0], ["(D) Other Details", *zeros],
        ["(1) ITC reclaimed which was reversed under Table 4(B)(2) in earlier tax period", *zeros],
        ["(2) Ineligible ITC under section 16(4) & ITC restricted due to PoS rules", *zeros]], credit)
    story.append(PageBreak())
    story += table([["Details", "Integrated tax", "Central tax", "State/UT tax", "Cess"], ["System computed Interest", *["-"] * 4],
                    ["Interest Paid", *zeros], ["Late fee", "-", 0.0, 0.0, "-"]], credit)

    def pay(name, total, *rest):
        return [name, total, *([] if old_payment else [0.0, total]), *rest]

    width = 9 if old_payment else 11
    middle = [] if old_payment else ["Adjustment", "Net Tax Payable"]
    rows = [["Description", "Tax payable", *middle, "Integrated tax", "Central tax", "State/UT tax", "Cess",
             "Tax paid in cash", "Interest paid in cash", "Late fee paid in cash"],
            ["(A) Other than reverse charge", *[""] * (width - 1)],
            pay("Integrated tax", igst, used[0], 0.0, 0.0, "-", cash[0], 0.0, "-"),
            pay("Central tax", cgst, 0.0, used[1], "-", "-", cash[1], interest, late_fee),
            pay("State/UT tax", sgst, 0.0, "-", used[2], "-", cash[2], interest, late_fee),
            pay("Cess", 0.0, "-", "-", "-", 0.0, 0.0, 0.0, "-"),
            ["(B) Reverse charge and supplies made u/s 9(5)", *[""] * (width - 1)],
            *[pay(h, v, "-", "-", "-", "-", v, "-", "-")
              for h, v in (("Integrated tax", 0.0), ("Central tax", rcm), ("State/UT tax", rcm), ("Cess", 0.0))]]
    style = [("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("SPAN", (0, 1), (-1, 1)), ("SPAN", (0, 6), (-1, 6))]
    cells = [[Paragraph(escape(n(c)), STYLE) for c in row] for row in rows]
    story.append(Table(cells, colWidths=[60] + [47] * (width - 1), style=style))

    def watermark(canvas, _doc):
        canvas.saveState()
        canvas.setFillGray(0.5)
        canvas.setFont("Helvetica", 150)
        canvas.translate(120, 120)
        canvas.rotate(55)
        canvas.drawString(0, 0, "FILED")
        canvas.restoreState()

    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=20, rightMargin=20, topMargin=30, bottomMargin=20, encrypt=password).build(
        story, onFirstPage=watermark, onLaterPages=watermark)
    return buffer.getvalue()
