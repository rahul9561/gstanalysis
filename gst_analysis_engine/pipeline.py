"""Public entry point: GSTR-3B PDFs in, one analysis per GSTIN out (JSON, Excel, PDF)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Union

from . import analysis
from .exceptions import GSTAnalysisError, MixedGSTINError, NoInputError
from .parser import ROW_LABELS, ParsedReturn, parse_gstr3b

SCHEMA_VERSION = "1.0"
FORMATS = ("json", "pdf", "excel")
EXTENSIONS = {"json": ".json", "pdf": ".pdf", "excel": ".xlsx"}
NOTES = [
    "Figures are taken from the GSTR-3B PDFs as filed. GSTR-1, GSTR-2B, GSTR-9, e-way bills, books of account "
    "and the electronic ledgers were not seen.",
    "Total outward supplies = 3.1(a) taxable + 3.1(b) zero rated + 3.1(c) nil rated/exempt + 3.1(e) non-GST "
    "+ 3.1.1(ii) supplies through an e-commerce operator. Reverse charge purchases in 3.1(d) are not sales.",
    "Annualised supplies = supplies in the periods provided / months covered x 12. It is an estimate.",
    "ITC not used is the net ITC claimed less ITC used for payment in these periods. It is not the credit ledger "
    "balance, because the opening balance is not printed in GSTR-3B.",
    "Due dates are the standard ones: 20th of the next month for monthly filers, 22nd or 24th (by state) for "
    "quarterly filers. Extensions announced by CBIC for particular periods are not considered.",
    "Growth compares periods of the same length only.",
    "This is an automated reading of the returns. It is not tax advice and gives no credit score or lending decision.",
]

Source = Union[str, os.PathLike, bytes, Any]  # path, folder, PDF bytes or binary file object


@dataclass
class GSTAnalysisResult:
    """Analysis of every return supplied for one GSTIN."""

    data: dict
    returns: list[ParsedReturn] = field(repr=False, default_factory=list)

    @property
    def gstin(self) -> str:
        return self.data["taxpayer"]["gstin"]

    @property
    def status(self) -> str:
        """``VERIFIED`` (all rows read, all checks pass) or ``REQUIRES_REVIEW``."""
        return self.data["status"]

    def to_dict(self) -> dict:
        """Plain JSON-ready dict (floats, ISO dates)."""
        return analysis.to_plain(self.data)

    def to_json(self, path: str | os.PathLike | None = None) -> str:
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        if path is not None:
            Path(path).write_text(text, encoding="utf-8")
        return text

    def to_excel(self, path: str | os.PathLike | None = None) -> bytes:
        from .reports.excel import build_excel
        return _deliver(build_excel(self.data), path)

    def to_pdf(self, path: str | os.PathLike | None = None, *, logo: str | os.PathLike | None = "default") -> bytes:
        """``logo``: image path, ``None`` for no logo, or leave out for the bundled one."""
        from .reports.pdf import build_pdf
        return _deliver(build_pdf(self.data, logo=logo), path)

    def save(self, folder: str | os.PathLike, formats: Iterable[str] = FORMATS, name: str | None = None) -> list[Path]:
        """Write the chosen formats to ``folder`` and return the paths."""
        formats = list(formats)
        unknown = set(formats) - set(FORMATS)
        if unknown:
            raise ValueError(f"Unknown format(s): {', '.join(sorted(unknown))}. Choose from {', '.join(FORMATS)}.")
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for fmt in formats:
            path = folder / f"{name or f'GST_Analysis_{self.gstin}'}{EXTENSIONS[fmt]}"
            getattr(self, f"to_{fmt}")(path)
            paths.append(path)
        return paths


@dataclass
class BatchResult:
    """Outcome of :meth:`GSTAnalyzer.analyze_all`."""

    results: list[GSTAnalysisResult]
    errors: list[dict]  # {"file", "code", "message"}


def _deliver(content: bytes, path) -> bytes:
    if path is not None:
        Path(path).write_bytes(content)
    return content


def _load(sources: Source | Iterable[Source]) -> list[tuple[str, Any]]:
    """Expand folders and name every source as (name, path or bytes)."""
    if isinstance(sources, (str, os.PathLike, bytes, bytearray)) or hasattr(sources, "read"):
        sources = [sources]
    loaded: list[tuple[str, Any]] = []
    for i, source in enumerate(sources, 1):
        if isinstance(source, (bytes, bytearray)):
            loaded.append((f"document-{i}.pdf", bytes(source)))
        elif hasattr(source, "read"):
            loaded.append((Path(str(getattr(source, "name", "") or f"document-{i}.pdf")).name, source.read()))
        else:
            path = Path(source)
            if path.is_dir():
                loaded.extend((p.name, p) for p in sorted(path.iterdir()) if p.suffix.lower() == ".pdf")
            elif path.is_file():
                loaded.append((path.name, path))
            else:
                raise NoInputError(f"File or folder not found: {path}")
    if not loaded:
        raise NoInputError("No PDF files were given.")
    return loaded


class GSTAnalyzer:
    """Analyse GSTR-3B return PDFs.

    >>> result = GSTAnalyzer().analyze("input")          # folder, file, bytes, file object or a list of them
    >>> result.save("output")                            # JSON + PDF + Excel
    """

    def __init__(self, password: str | None = None):
        self.password = password

    def analyze(self, sources: Source | Iterable[Source]) -> GSTAnalysisResult:
        """Analyse returns of one GSTIN. Any unreadable file raises a :class:`GSTAnalysisError`."""
        returns = [self._parse(name, content) for name, content in _load(sources)]
        gstins = sorted({r.gstin for r in returns})
        if len(gstins) > 1:
            raise MixedGSTINError(f"Returns of {len(gstins)} GSTINs were given ({', '.join(gstins)}). "
                                  "Use analyze_all() to get one analysis for each.")
        return build_result(returns)

    def analyze_all(self, sources: Source | Iterable[Source]) -> BatchResult:
        """Analyse a mixed set: one result per GSTIN, with unreadable files listed in ``errors``."""
        groups: dict[str, list[ParsedReturn]] = {}
        errors = []
        for name, content in _load(sources):
            try:
                ret = self._parse(name, content)
                groups.setdefault(ret.gstin, []).append(ret)
            except GSTAnalysisError as exc:
                errors.append({"file": name, "code": exc.code, "message": str(exc)})
        return BatchResult([build_result(groups[g]) for g in sorted(groups)], errors)

    def _parse(self, name: str, content) -> ParsedReturn:
        data = content.read_bytes() if isinstance(content, Path) else content
        return parse_gstr3b(data, name, self.password)


def _one_per_period(returns: list[ParsedReturn]) -> tuple[list[ParsedReturn], list[str]]:
    kept: list[ParsedReturn] = []
    warnings = []
    for ret in sorted(returns, key=lambda r: (r.start, r.end, r.arn_date or date.min)):
        clash = next((k for k in kept if ret.start <= k.end and k.start <= ret.end), None)
        if clash is None:
            kept.append(ret)
        elif (clash.tables, clash.arn, clash.start, clash.end) != (ret.tables, ret.arn, ret.start, ret.end):
            warnings.append(f"{ret.source} ({ret.label}) covers the same period as {clash.source} ({clash.label}) "
                            f"with different content; only {clash.source} was used.")
    return kept, warnings


def _raw_return(ret: ParsedReturn) -> dict:
    return {
        "period": ret.label, "source_file": ret.source, "gstin": ret.gstin, "legal_name": ret.legal_name,
        "trade_name": ret.trade_name, "financial_year": ret.financial_year, "tax_period": ret.period_label,
        "arn": ret.arn, "arn_date": ret.arn_date, "filed_watermark": ret.filed_watermark,
        "tables": {t: {k: {"label": ROW_LABELS[t, k], **values} for k, values in rows.items()}
                   for t, rows in sorted(ret.tables.items())},
        "liability_breakup": ret.liability_breakup,
    }


def build_result(returns: list[ParsedReturn]) -> GSTAnalysisResult:
    returns, warnings = _one_per_period(returns)
    warnings += [f"{r.source}: {w}" for r in returns for w in r.warnings]
    periods = [analysis.period_metrics(r) for r in returns]
    analysis.add_growth(periods)
    all_checks = [c for r in returns for c in analysis.checks(r)]
    failed = [c for c in all_checks if c["status"] == "FAIL"]
    summary, cover = analysis.totals(periods), analysis.coverage(periods)
    data = {
        "schema_version": SCHEMA_VERSION,
        "document_type": "GSTR-3B",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "currency": "INR",
        "status": "REQUIRES_REVIEW" if failed or warnings else "VERIFIED",
        "taxpayer": analysis.taxpayer(returns),
        "coverage": cover,
        "summary": summary,
        "financial_years": analysis.by_financial_year(periods),
        "periods": periods,
        "observations": analysis.observations(periods, summary, cover, failed, warnings),
        "checks": all_checks,
        "warnings": warnings,
        "returns": [_raw_return(r) for r in returns],
        "notes": NOTES,
    }
    return GSTAnalysisResult(data, returns)


