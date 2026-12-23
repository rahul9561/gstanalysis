"""Period metrics, totals, reconciliation checks and observations computed from parsed returns."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .parser import HEAD_NAMES, HEADS, ParsedReturn
from .reference import PAN_HOLDER_TYPES, STATES, due_date, gstin_checksum_ok, next_month

ZERO = Decimal(0)
ROUNDING = Decimal(1)           # Table 6.1 is in whole rupees, Tables 3.1 and 4 are in paise
TURNOVER_SWING_PCT = Decimal(25)
HIGH_REVERSAL_PCT = Decimal(10)


def money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), ROUND_HALF_UP)


def percent(part: Decimal, whole: Decimal) -> Decimal | None:
    return money(part * 100 / whole) if whole else None


def change(current: Decimal, previous: Decimal | None) -> Decimal | None:
    return percent(current - previous, previous) if previous and previous > 0 else None


def inr(value: Decimal | None, decimals: int = 2) -> str:
    """Indian digit grouping: 1234567.5 -> ₹12,34,567.50"""
    if value is None:
        return "–"
    text = f"{abs(value):.{decimals}f}"
    whole, _, fraction = text.partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    sign = "-" if value < 0 and Decimal(text) else ""
    return f"{sign}₹{','.join([*groups, tail])}" + (f".{fraction}" if fraction else "")


def pct(value: Decimal | None, signed: bool = False) -> str:
    return "–" if value is None else f"{value:+.2f}%" if signed else f"{value:.2f}%"


# --------------------------------------------------------------------------- per-period metrics

def _sum_heads(ret: ParsedReturn, table: str, row: str) -> Decimal:
    return sum((ret.get(table, row, h) for h in HEADS), ZERO)


def _net_payable(ret: ParsedReturn, table: str, head: str) -> Decimal:
    row = ret.tables.get(table, {}).get(head, {})
    return ret.get(table, head, "net_payable" if "net_payable" in row else "tax_payable")


def _payment_total(ret: ParsedReturn, column: str) -> Decimal:
    return sum((ret.get(t, h, column) for t in ("6.1A", "6.1B") for h in HEADS), ZERO)


def period_metrics(ret: ParsedReturn) -> dict:
    taxable = ret.get("3.1", "outward_taxable", "taxable_value")
    zero_rated = ret.get("3.1", "zero_rated", "taxable_value")
    exempt = ret.get("3.1", "nil_exempt", "taxable_value")
    non_gst = ret.get("3.1", "non_gst", "taxable_value")
    through_eco = ret.get("3.1.1", "eco_supplier", "taxable_value")
    output = {h: ret.get("3.1", "outward_taxable", h) + ret.get("3.1", "zero_rated", h) for h in HEADS}
    net_itc = {h: ret.get("4", "net_itc", h) for h in HEADS}
    # Credit of each head used against any liability head, read down the Table 6.1 columns.
    used = {h: sum((ret.get("6.1A", liability, f"itc_{h}") for liability in HEADS), ZERO) for h in HEADS}
    reversed_itc = _sum_heads(ret, "4", "reversed_rules") + _sum_heads(ret, "4", "reversed_others")
    liability = sum((_net_payable(ret, t, h) for t in ("6.1A", "6.1B") for h in HEADS), ZERO)
    itc_paid, cash_paid = sum(used.values(), ZERO), _payment_total(ret, "cash")
    due = due_date(ret.end, ret.months, ret.gstin[:2])
    delay = max((ret.arn_date - due).days, 0) if ret.arn_date else None
    total_output, total_net_itc = sum(output.values(), ZERO), sum(net_itc.values(), ZERO)
    tax_on_taxable = _sum_heads(ret, "3.1", "outward_taxable")
    total_supplies = taxable + zero_rated + exempt + non_gst + through_eco
    return {
        "period": ret.label,
        "financial_year": ret.financial_year,
        "start": ret.start,
        "end": ret.end,
        "months": ret.months,
        "frequency": "MONTHLY" if ret.months == 1 else "QUARTERLY",
        "taxable_supplies": taxable,
        "zero_rated_supplies": zero_rated,
        "exempt_supplies": exempt,
        "non_gst_supplies": non_gst,
        "ecommerce_9_5_supplies": through_eco,
        "total_outward_supplies": total_supplies,
        "monthly_average_supplies": money(total_supplies / ret.months),
        "output_tax": {**output, "total": total_output},
        "tax_on_taxable_supplies": tax_on_taxable,
        "effective_tax_rate_pct": percent(tax_on_taxable, taxable),
        "reverse_charge_tax": _sum_heads(ret, "3.1", "reverse_charge"),
        "itc_gross": total_net_itc + reversed_itc,
        "itc_reversed": reversed_itc,
        "itc_net": {**net_itc, "total": total_net_itc},
        "itc_used": {**used, "total": itc_paid},
        "itc_net_less_used": {**{h: net_itc[h] - used[h] for h in HEADS}, "total": total_net_itc - itc_paid},
        "itc_to_output_tax_pct": percent(total_net_itc, total_output),
        "tax_liability": liability,
        "paid_by_itc": itc_paid,
        "paid_in_cash": cash_paid,
        "cash_share_pct": percent(cash_paid, liability),
        "interest_paid": _payment_total(ret, "interest"),
        "late_fee_paid": _payment_total(ret, "late_fee"),
        "growth_pct": None,
        "yoy_growth_pct": None,
        "filing": {
            "arn": ret.arn, "filed_on": ret.arn_date, "due_on": due, "delay_days": delay,
            "status": "UNKNOWN" if delay is None else "LATE" if delay else "ON_TIME",
        },
        "source_file": ret.source,
    }


def add_growth(periods: list[dict]) -> None:
    """Compare only like with like: the adjoining period, or last year's, of the same length."""
    for p in periods:
        for q in periods:
            if q["months"] != p["months"]:
                continue
            if next_month(q["end"].year, q["end"].month) == p["start"]:
                p["growth_pct"] = change(p["total_outward_supplies"], q["total_outward_supplies"])
            if (q["start"].year + 1, q["start"].month) == (p["start"].year, p["start"].month):
                p["yoy_growth_pct"] = change(p["total_outward_supplies"], q["total_outward_supplies"])


# --------------------------------------------------------------------------- whole-file views

def taxpayer(returns: list[ParsedReturn]) -> dict:
    latest = returns[-1]
    return {
        "gstin": latest.gstin, "gstin_valid": gstin_checksum_ok(latest.gstin), "pan": latest.gstin[2:12],
        "legal_name": latest.legal_name, "trade_name": latest.trade_name,
        "constitution": PAN_HOLDER_TYPES.get(latest.gstin[5], "Unknown"),
        "state_code": latest.gstin[:2], "state": STATES.get(latest.gstin[:2], "Unknown"),
    }


def coverage(periods: list[dict]) -> dict:
    missing: list[str] = []
    for before, after in zip(periods, periods[1:]):
        cursor = next_month(before["end"].year, before["end"].month)
        while cursor < after["start"]:
            missing.append(cursor.strftime("%b %Y"))
            cursor = next_month(cursor.year, cursor.month)
    return {
        "from": periods[0]["start"], "to": periods[-1]["end"], "returns": len(periods),
        "months_covered": sum(p["months"] for p in periods), "missing_months": missing,
    }


def totals(periods: list[dict]) -> dict:
    def add(key: str) -> Decimal:
        return sum((p[key] for p in periods), ZERO)

    def add_heads(key: str) -> dict:
        return {h: sum((p[key][h] for p in periods), ZERO) for h in (*HEADS, "total")}

    months = sum(p["months"] for p in periods)
    supplies, taxable = add("total_outward_supplies"), add("taxable_supplies")
    output, itc_net = add_heads("output_tax"), add_heads("itc_net")
    liability, cash = add("tax_liability"), add("paid_in_cash")
    delays = [p["filing"]["delay_days"] for p in periods]
    return {
        "total_outward_supplies": supplies,
        "taxable_supplies": taxable,
        "zero_rated_supplies": add("zero_rated_supplies"),
        "exempt_supplies": add("exempt_supplies"),
        "non_gst_supplies": add("non_gst_supplies"),
        "ecommerce_9_5_supplies": add("ecommerce_9_5_supplies"),
        "monthly_average_supplies": money(supplies / months),
        "annualised_supplies_estimate": money(supplies * 12 / months),
        "output_tax": output,
        "effective_tax_rate_pct": percent(add("tax_on_taxable_supplies"), taxable),
        "reverse_charge_tax": add("reverse_charge_tax"),
        "itc_gross": add("itc_gross"),
        "itc_reversed": add("itc_reversed"),
        "itc_net": itc_net,
        "itc_used": add_heads("itc_used"),
        "itc_net_less_used": add_heads("itc_net_less_used"),
        "itc_to_output_tax_pct": percent(itc_net["total"], output["total"]),
        "tax_liability": liability,
        "paid_by_itc": add("paid_by_itc"),
        "paid_in_cash": cash,
        "cash_share_pct": percent(cash, liability),
        "interest_paid": add("interest_paid"),
        "late_fee_paid": add("late_fee_paid"),
        "returns_on_time": sum(1 for d in delays if d == 0),
        "returns_late": sum(1 for d in delays if d),
        "max_delay_days": max((d for d in delays if d is not None), default=None),
    }


def by_financial_year(periods: list[dict]) -> list[dict]:
    years = sorted({p["financial_year"] for p in periods})
    return [{"financial_year": fy, "returns": len(rows), "months_covered": sum(p["months"] for p in rows), **totals(rows)}
            for fy in years for rows in [[p for p in periods if p["financial_year"] == fy]]]


# --------------------------------------------------------------------------- reconciliation checks

def checks(ret: ParsedReturn) -> list[dict]:
    """Arithmetic and cross-table checks. Checks whose rows were not read are left out."""
    out: list[dict] = []

    def compare(check_id: str, title: str, pairs: list[tuple[str, Decimal, Decimal]], tolerance: Decimal) -> None:
        worst = max(pairs, key=lambda p: abs(p[1] - p[2]))
        failed = [p for p in pairs if abs(p[1] - p[2]) > tolerance]
        out.append({
            "id": check_id, "period": ret.label, "title": title, "status": "FAIL" if failed else "PASS",
            "max_difference": abs(worst[1] - worst[2]), "tolerance": tolerance,
            "detail": "; ".join(f"{name}: expected {inr(e)}, return shows {inr(a)}" for name, e, a in failed),
        })

    def flag(check_id: str, title: str, ok: bool, detail: str) -> None:
        out.append({"id": check_id, "period": ret.label, "title": title, "status": "PASS" if ok else "FAIL",
                    "max_difference": None, "tolerance": None, "detail": "" if ok else detail})

    def have(*rows: tuple[str, str]) -> bool:
        return all(ret.has(*row) for row in rows)

    payment_a, payment_b = [("6.1A", h) for h in HEADS], [("6.1B", h) for h in HEADS]
    available = ("import_goods", "import_services", "itc_reverse_charge", "itc_isd", "itc_other")
    reversals = ("reversed_rules", "reversed_others")

    if have(*[("4", r) for r in (*available, *reversals, "net_itc")]):
        compare("ITC_NET", "Net ITC (4C) = ITC available (4A) less ITC reversed (4B)", [
            (HEAD_NAMES[h], sum((ret.get("4", r, h) for r in available), ZERO)
             - sum((ret.get("4", r, h) for r in reversals), ZERO), ret.get("4", "net_itc", h)) for h in HEADS],
            Decimal("0.05"))
    if have(("3.1", "outward_taxable"), ("3.1", "zero_rated"), *payment_a):
        compare("LIABILITY_OUTWARD", "Tax payable in 6.1(A) = tax on outward supplies in 3.1(a) + (b)", [
            (HEAD_NAMES[h], ret.get("3.1", "outward_taxable", h) + ret.get("3.1", "zero_rated", h),
             ret.get("6.1A", h, "tax_payable")) for h in HEADS], ROUNDING)
    if have(("3.1", "reverse_charge"), *payment_b):
        compare("LIABILITY_RCM", "Tax payable in 6.1(B) = reverse charge tax in 3.1(d) + 3.1.1(i)", [
            (HEAD_NAMES[h], ret.get("3.1", "reverse_charge", h) + ret.get("3.1.1", "eco_operator", h),
             ret.get("6.1B", h, "tax_payable")) for h in HEADS], ROUNDING)
    if have(*payment_a, *payment_b):
        compare("NET_PAYABLE", "Net tax payable = tax payable less adjustment", [
            (f"{t} {HEAD_NAMES[h]}", ret.get(t, h, "tax_payable") - abs(ret.get(t, h, "adjustment")),
             _net_payable(ret, t, h)) for t in ("6.1A", "6.1B") for h in HEADS], ROUNDING)
        compare("PAYMENT_COMPLETE", "Net tax payable = paid by ITC + paid in cash", [
            (f"{t} {HEAD_NAMES[h]}", _net_payable(ret, t, h),
             sum((ret.get(t, h, f"itc_{c}") for c in HEADS), ZERO) + ret.get(t, h, "cash"))
            for t in ("6.1A", "6.1B") for h in HEADS], ROUNDING)
    if have(("3.1", "outward_taxable")):
        compare("CGST_SGST_EQUAL", "Central tax = State/UT tax on outward supplies", [
            ("State/UT tax", ret.get("3.1", "outward_taxable", "cgst"), ret.get("3.1", "outward_taxable", "sgst"))],
            ROUNDING)
        inter_state = sum((ret.get("3.2", r, "taxable_value") for r in ("unregistered", "composition", "uin_holders")), ZERO)
        flag("INTER_STATE_WITHIN_TOTAL", "Inter-state supplies in 3.2 do not exceed 3.1(a)",
             inter_state <= ret.get("3.1", "outward_taxable", "taxable_value") + ROUNDING,
             f"3.2 shows {inr(inter_state)}, more than 3.1(a).")
    if ret.liability_breakup and have(*payment_a, *payment_b):
        # A return can also declare liability of earlier months; the months together make up the total.
        compare("BREAKUP", "Month-wise liability breakup = total tax payable", [
            (HEAD_NAMES[h], ret.get("6.1A", h, "tax_payable") + ret.get("6.1B", h, "tax_payable"),
             sum((row[h] or ZERO for row in ret.liability_breakup.values()), ZERO)) for h in HEADS], ROUNDING)
    flag("GSTIN_VALID", "GSTIN has a valid check digit", gstin_checksum_ok(ret.gstin), f"{ret.gstin} fails the check digit test.")
    arn = re.fullmatch(r"[A-Z]{2}(\d{2})(\d{2})(\d{2})\d{6}[0-9A-Z]", ret.arn)
    flag("ARN_MATCHES", "ARN carries the same state and tax period as the return",
         bool(arn) and arn.groups() == (ret.gstin[:2], f"{ret.end.month:02d}", f"{ret.end.year % 100:02d}"),
         f"ARN '{ret.arn or 'missing'}' does not match state {ret.gstin[:2]} and period {ret.label}.")
    return out


# --------------------------------------------------------------------------- observations

def observations(periods: list[dict], summary: dict, cover: dict, failed: list[dict], warnings: list[str]) -> list[dict]:
    """Plain-language findings. Severity says how soon to look, not that anything is wrong in law."""
    out: list[dict] = []

    def add(severity: str, code: str, title: str, detail: str) -> None:
        out.append({"severity": severity, "code": code, "title": title, "detail": detail})

    if warnings:
        add("HIGH", "UNREADABLE_DATA", "Some rows could not be read",
            f"{len(warnings)} reading warning(s). Figures that depend on those rows may be incomplete.")
    for check in failed:
        add("HIGH", "CHECK_FAILED", f"{check['period']}: {check['title']} does not hold", check["detail"])
    if cover["missing_months"]:
        add("HIGH", "MISSING_RETURNS", "Returns are missing between the first and last period",
            f"No return was supplied for {', '.join(cover['missing_months'])}. Totals leave these months out.")

    late = [p for p in periods if p["filing"]["status"] == "LATE"]
    if late:
        add("HIGH" if len(late) > 1 or late[-1] is periods[-1] else "MEDIUM", "LATE_FILING",
            f"{len(late)} of {len(periods)} returns filed after the standard due date",
            ", ".join(f"{p['period']} by {p['filing']['delay_days']} day(s)" for p in late)
            + ". Check whether a due date extension applied.")
    elif all(p["filing"]["status"] == "ON_TIME" for p in periods):
        add("POSITIVE", "ON_TIME_FILING", "Every return was filed on or before the standard due date",
            ", ".join(f"{p['period']}: {p['filing']['filed_on']:%d %b %Y} (due {p['filing']['due_on']:%d %b %Y})"
                      for p in periods[-6:]) + ".")
    if summary["interest_paid"] or summary["late_fee_paid"]:
        add("MEDIUM", "INTEREST_LATE_FEE", "Interest or late fee was paid",
            f"Interest {inr(summary['interest_paid'])}, late fee {inr(summary['late_fee_paid'])}.")

    ratio = summary["itc_to_output_tax_pct"]
    if ratio is not None and ratio > 100:
        above = [p["period"] for p in periods if (p["itc_to_output_tax_pct"] or ZERO) > 100]
        add("MEDIUM", "ITC_ABOVE_OUTPUT_TAX", f"ITC claimed is {pct(ratio)} of output tax",
            f"Net ITC {inr(summary['itc_net']['total'])} against output tax {inr(summary['output_tax']['total'])}; "
            f"above 100% in {', '.join(above)}. This can come from stock build-up, capital goods or expense credits. "
            "Match it with GSTR-2B, the purchase register and closing stock.")
    if summary["tax_liability"] and not summary["paid_in_cash"]:
        add("LOW", "NO_CASH_PAYMENT", "No GST was paid in cash",
            f"The full liability of {inr(summary['tax_liability'])} was set off against input tax credit.")
    gross = summary["itc_gross"]
    if gross and (percent(summary["itc_reversed"], gross) or ZERO) > HIGH_REVERSAL_PCT:
        add("MEDIUM", "HIGH_ITC_REVERSAL", "A large part of the ITC was reversed",
            f"{inr(summary['itc_reversed'])} of {inr(gross)} ({pct(percent(summary['itc_reversed'], gross))}).")
    movement = summary["itc_net_less_used"]["total"]
    if movement > len(periods) * ROUNDING:
        add("INFO", "UNUSED_CREDIT", f"Credit of {inr(movement)} was added but not used in these periods",
            "It should appear in the electronic credit ledger on top of any opening balance, which GSTR-3B does not show.")
    elif movement < -len(periods) * ROUNDING * 4:
        add("INFO", "OPENING_CREDIT_USED", f"{inr(-movement)} of older credit was used",
            "More credit was used than was claimed in these periods, so an opening credit balance must have existed.")

    compared = [p for p in periods if p["growth_pct"] is not None]
    for word, severity, swings in (
            ("fell", "MEDIUM", sorted((p for p in compared if p["growth_pct"] <= -TURNOVER_SWING_PCT), key=lambda p: p["growth_pct"])),
            ("rose", "INFO", sorted((p for p in compared if p["growth_pct"] >= TURNOVER_SWING_PCT), key=lambda p: -p["growth_pct"]))):
        if swings:
            add(severity, "TURNOVER_FALL" if word == "fell" else "TURNOVER_RISE",
                f"Supplies {word} by {TURNOVER_SWING_PCT}% or more in {len(swings)} of {len(compared)} period comparisons",
                "Largest: " + ", ".join(f"{p['period']} {pct(p['growth_pct'], signed=True)} to {inr(p['total_outward_supplies'], 0)}"
                                        for p in swings[:5]) + ".")
    if compared and all(abs(p["growth_pct"]) < TURNOVER_SWING_PCT for p in compared):
        add("POSITIVE", "STABLE_TURNOVER", "Turnover is steady from period to period",
            ", ".join(f"{p['period']} {pct(p['growth_pct'], signed=True)}" for p in compared[-6:]) + " over the period before.")
    nil = [p["period"] for p in periods if not p["total_outward_supplies"]]
    if nil:
        add("MEDIUM", "NIL_SUPPLIES", "No outward supplies were reported in some periods", ", ".join(nil) + ".")
    if summary["taxable_supplies"] and not summary["output_tax"]["igst"]:
        add("INFO", "INTRA_STATE_ONLY", "All taxable sales were within the state",
            "No integrated tax was charged on outward supplies in any period.")
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "POSITIVE": 3, "INFO": 4}
    return sorted(out, key=lambda o: order[o["severity"]])


def to_plain(value):
    """JSON-ready copy: Decimal -> float (two decimals survive exactly), date -> ISO text."""
    if isinstance(value, dict):
        return {k: to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value
