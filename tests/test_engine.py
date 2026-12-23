import io
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pymupdf
import pytest

from gst_analysis_engine import (GSTAnalyzer, InvalidPDFError, MixedGSTINError, NoInputError, PasswordRequiredError,
                                 ScannedPDFError, UnsupportedDocumentError)
from gst_analysis_engine.__main__ import main
from gst_analysis_engine.analysis import inr
from gst_analysis_engine.parser import parse_amount, parse_gstr3b
from gst_analysis_engine.reference import due_date, gstin_checksum_ok, parse_period

from make_return import gstin, make_return

ENGINE = GSTAnalyzer()
MAY = {"period": "May", "arn": "AA270525000002B", "arn_date": "18/06/2025"}
JUNE = {"period": "June", "arn": "AA270625000003C", "arn_date": "20/07/2025"}


def codes(result):
    return {o["code"] for o in result.data["observations"]}


def failed(result):
    return {c["id"] for c in result.data["checks"] if c["status"] == "FAIL"}


# ---------------------------------------------------------------- helpers

def test_amounts():
    assert parse_amount("1,23,456.70") == Decimal("123456.70")
    assert parse_amount("(50.00)") == parse_amount("-50.00") == Decimal("-50")
    assert parse_amount("-") is None
    for bad in ("", "abc", "NaN", "1.2.3"):
        with pytest.raises(ValueError):
            parse_amount(bad)


def test_indian_grouping():
    assert inr(Decimal("12345678.9")) == "₹1,23,45,678.90"
    assert inr(Decimal("999")) == "₹999.00"
    assert inr(Decimal("-100000"), 0) == "-₹1,00,000"


def test_periods_and_due_dates():
    assert parse_period("2025-26", "Jan-Mar") == (date(2026, 1, 1), date(2026, 3, 31))
    assert parse_period("2025-26", "December") == (date(2025, 12, 1), date(2025, 12, 31))
    assert parse_period("2023-24", "February") == (date(2024, 2, 1), date(2024, 2, 29))
    with pytest.raises(ValueError):
        parse_period("2025-26", "whole year")
    assert due_date(date(2025, 12, 31), 1, "03") == date(2026, 1, 20)
    assert due_date(date(2025, 6, 30), 3, "03") == date(2025, 7, 24)
    assert due_date(date(2025, 6, 30), 3, "27") == date(2025, 7, 22)


def test_gstin_check_digit():
    good = gstin()
    assert gstin_checksum_ok(good)
    assert not gstin_checksum_ok(good[:-1] + ("A" if good[-1] != "A" else "B"))


# ---------------------------------------------------------------- parsing

def test_monthly_return():
    ret = parse_gstr3b(make_return())
    assert ret.warnings == []
    assert (ret.label, ret.months, ret.trade_name, ret.filed_watermark) == ("Apr 2025", 1, "TEST & SONS <DEMO>", True)
    assert ret.get("3.1", "outward_taxable", "taxable_value") == 100000
    assert ret.tables["3.1"]["nil_exempt"] == {"taxable_value": 2500, "igst": None, "cgst": None, "sgst": None, "cess": None}
    assert ret.get("6.1A", "cgst", "itc_cgst") == 5000 and ret.get("6.1A", "cgst", "cash") == 4000


def test_form_variants():
    ret = parse_gstr3b(make_return(eco=True, old_payment=True))
    assert ret.warnings == []
    assert ret.get("3.1.1", "eco_supplier", "taxable_value") == 700
    assert ret.get("6.1A", "sgst", "cash") == 4000
    result = ENGINE.analyze(make_return(eco=True, old_payment=True))
    assert result.status == "VERIFIED"
    assert result.data["summary"]["total_outward_supplies"] == 100000 + 2500 + 700
    assert result.data["summary"]["tax_liability"] == 18000


def test_missing_row_is_reported_not_zeroed():
    result = ENGINE.analyze(make_return(drop="All other ITC"))
    assert result.status == "REQUIRES_REVIEW"
    assert any("All other ITC" in w for w in result.data["warnings"])
    assert "UNREADABLE_DATA" in codes(result)
    assert "itc_other" not in result.to_dict()["returns"][0]["tables"]["4"]


def test_bad_inputs(tmp_path):
    with pytest.raises(InvalidPDFError):
        ENGINE.analyze(b"not a pdf")
    blank = pymupdf.open()
    blank.new_page()
    with pytest.raises(ScannedPDFError):
        ENGINE.analyze(blank.tobytes())
    with pytest.raises(UnsupportedDocumentError):
        ENGINE.analyze(make_return(title="Form GSTR-1"))
    with pytest.raises(NoInputError):
        ENGINE.analyze(tmp_path)
    with pytest.raises(NoInputError):
        ENGINE.analyze(tmp_path / "missing.pdf")


def test_password():
    locked = make_return(password="secret")
    with pytest.raises(PasswordRequiredError):
        ENGINE.analyze(locked)
    with pytest.raises(PasswordRequiredError, match="wrong"):
        GSTAnalyzer(password="other").analyze(locked)
    assert GSTAnalyzer(password="secret").analyze(locked).status == "VERIFIED"


# ---------------------------------------------------------------- analysis

def test_growth_late_filing_and_cash():
    result = ENGINE.analyze([
        make_return(**MAY | {"taxable": 60000.0, "cgst": 5400.0, "sgst": 5400.0, "interest": 10.0, "late_fee": 25.0,
                             "arn_date": "25/06/2025"}),
        make_return()])  # order given does not matter
    april, may = result.data["periods"]
    assert (april["period"], may["period"]) == ("Apr 2025", "May 2025")
    assert may["growth_pct"] == Decimal("-39.02")  # 62,500 against 1,02,500
    assert may["filing"]["delay_days"] == 5 and may["filing"]["status"] == "LATE"
    assert may["interest_paid"] == 20 and may["late_fee_paid"] == 50
    assert result.data["summary"]["paid_in_cash"] == 8000 + 800
    assert {"LATE_FILING", "INTEREST_LATE_FEE", "TURNOVER_FALL"} <= codes(result)
    assert result.status == "VERIFIED"


def test_gap_gives_missing_month_and_no_growth():
    result = ENGINE.analyze([make_return(), make_return(**JUNE)])
    assert result.data["coverage"]["missing_months"] == ["May 2025"]
    assert result.data["periods"][1]["growth_pct"] is None
    assert "MISSING_RETURNS" in codes(result)


def test_year_on_year_and_two_financial_years():
    result = ENGINE.analyze([make_return(), make_return(
        year="2026-27", arn="AA270426000009A", arn_date="15/05/2026", taxable=202500.0, cgst=18225.0, sgst=18225.0)])
    assert result.data["periods"][1]["yoy_growth_pct"] == 100
    assert [y["financial_year"] for y in result.data["financial_years"]] == ["2025-26", "2026-27"]


def test_reverse_charge_and_reversal():
    result = ENGINE.analyze(make_return(rcm=300.0, reversed_itc=1000.0))
    s = result.data["summary"]
    assert result.status == "VERIFIED"
    assert (s["reverse_charge_tax"], s["itc_gross"], s["itc_reversed"], s["itc_net"]["total"]) == (600, 10000, 2000, 8000)
    assert s["tax_liability"] == 18600 and s["paid_by_itc"] + s["paid_in_cash"] == 18600
    assert "HIGH_ITC_REVERSAL" in codes(result)


@pytest.mark.parametrize("change, check", [
    ({"net_itc": (0.0, 6000.0, 5000.0)}, "ITC_NET"),
    ({"cash": [0.0, 1.0, 4000.0]}, "PAYMENT_COMPLETE"),
    ({"sgst": 8000.0}, "CGST_SGST_EQUAL"),
    ({"arn": "AA270725000001A"}, "ARN_MATCHES"),
    ({"gst": "27AAAPZ1234C1ZZ"}, "GSTIN_VALID"),
])
def test_checks_catch_errors(change, check):
    result = ENGINE.analyze(make_return(**change))
    assert result.status == "REQUIRES_REVIEW"
    assert check in failed(result)


def test_duplicates_and_conflicts():
    assert ENGINE.analyze([make_return(), make_return()]).data["warnings"] == []
    clash = ENGINE.analyze([make_return(), make_return(taxable=999.0)])
    assert clash.data["coverage"]["returns"] == 1
    assert clash.status == "REQUIRES_REVIEW" and "same period" in clash.data["warnings"][0]


def test_nil_return_renders():
    result = ENGINE.analyze(make_return(taxable=0.0, cgst=0.0, sgst=0.0, itc=(0.0, 0.0, 0.0)))
    assert result.data["summary"]["itc_to_output_tax_pct"] is None
    assert result.to_pdf().startswith(b"%PDF") and result.to_excel().startswith(b"PK")


def test_several_gstins():
    other = make_return(gst=gstin("29"), arn="AA290425000001A")
    with pytest.raises(MixedGSTINError):
        ENGINE.analyze([make_return(), other])
    batch = ENGINE.analyze_all([make_return(), other, b"junk"])
    assert [r.gstin for r in batch.results] == [gstin("27"), gstin("29")]
    assert batch.errors[0]["code"] == "INVALID_PDF"


# ---------------------------------------------------------------- outputs

def test_outputs_agree(tmp_path):
    result = ENGINE.analyze([io.BytesIO(make_return()), make_return(**MAY)])
    json_path, pdf_path, excel_path = result.save(tmp_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["summary"]["total_outward_supplies"] == 205000.0
    with pymupdf.open(pdf_path) as doc:
        text = "".join(p.get_text() for p in doc)
    assert "₹2,05,000" in text and "TEST & SONS <DEMO>" in text
    values = openpyxl.load_workbook(excel_path, data_only=True)["Period-wise"]
    formulas = openpyxl.load_workbook(excel_path)["Period-wise"]
    assert values["H7"].value == 205000 and formulas["H7"].value == "=SUM(H5:H6)"


def test_long_history_renders():
    """Three years of monthly returns must lay out without errors."""
    months = ["April", "May", "June", "July", "August", "September", "October", "November", "December",
              "January", "February", "March"]
    files = []
    for y in (2023, 2024, 2025):
        for i, m in enumerate(months):
            number, year = (i + 3) % 12 + 1, y + (i >= 9)
            due_year, due_month = (year + 1, 1) if number == 12 else (year, number + 1)
            files.append(make_return(year=f"{y}-{(y + 1) % 100}", period=m, arn=f"AA27{number:02d}{year % 100:02d}0000{i:02d}A",
                                     arn_date=f"15/{due_month:02d}/{due_year}", taxable=100000.0 + 1000 * i))
    result = ENGINE.analyze(files)
    assert result.status == "VERIFIED" and result.data["coverage"]["missing_months"] == []
    assert len(result.to_pdf()) > 10000 and result.to_excel().startswith(b"PK")


def test_command_line(tmp_path, capsys):
    source = tmp_path / "in"
    source.mkdir()
    (source / "april.pdf").write_bytes(make_return())
    assert main([str(source), "--out", str(tmp_path / "out"), "--formats", "json,excel"]) == 0
    assert sorted(p.suffix for p in (tmp_path / "out").iterdir()) == [".json", ".xlsx"]
    (source / "broken.pdf").write_bytes(b"junk")
    assert main([str(source), "--out", str(tmp_path / "out")]) == 1
    assert "INVALID_PDF" in capsys.readouterr().err


# ---------------------------------------------------------------- the real samples, when present

SAMPLES = sorted((Path(__file__).parents[1] / "input").glob("GSTR3B_*.pdf"))


@pytest.mark.skipif(not SAMPLES, reason="no sample returns in input/")
@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_sample_return_reconciles(path):
    result = ENGINE.analyze(path)
    assert result.data["warnings"] == [] and failed(result) == set()
    assert result.status == "VERIFIED"
