"""Command line: ``python -m gst_analysis_engine input --out output``."""

from __future__ import annotations

import argparse
import sys

from .analysis import inr, pct
from .exceptions import GSTAnalysisError
from .pipeline import FORMATS, GSTAnalyzer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gst-analysis", description="Analyse GSTR-3B return PDFs.")
    parser.add_argument("sources", nargs="*", default=["input"], help="PDF files or folders (default: input)")
    parser.add_argument("-o", "--out", default="output", help="output folder (default: output)")
    parser.add_argument("-f", "--formats", default=",".join(FORMATS), help="comma separated: json,pdf,excel")
    parser.add_argument("-p", "--password", help="password, if the PDFs are protected")
    args = parser.parse_args(argv)
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    if not formats or set(formats) - set(FORMATS):
        parser.error(f"--formats must be one or more of {', '.join(FORMATS)}")
    for stream in (sys.stdout, sys.stderr):  # the Windows console code page has no rupee sign
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    try:
        batch = GSTAnalyzer(password=args.password).analyze_all(args.sources)
        for result in batch.results:
            paths = result.save(args.out, formats)
            payer, cover, total = result.data["taxpayer"], result.data["coverage"], result.data["summary"]
            print(f"{payer['gstin']}  {payer['trade_name'] or payer['legal_name']}  [{result.status}]")
            print(f"  Returns   {cover['returns']} ({cover['from']:%b %Y} to {cover['to']:%b %Y})")
            print(f"  Supplies  {inr(total['total_outward_supplies'])}")
            print(f"  GST       {inr(total['output_tax']['total'])} output tax, {inr(total['paid_in_cash'])} paid in cash")
            print(f"  Net ITC   {inr(total['itc_net']['total'])} ({pct(total['itc_to_output_tax_pct'])} of output tax)")
            for warning in result.data["warnings"]:
                print(f"  Warning   {warning}")
            for path in paths:
                print(f"  Saved     {path}")
    except (GSTAnalysisError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    for error in batch.errors:
        print(f"Not analysed [{error['code']}] {error['message']}", file=sys.stderr)
    return 1 if batch.errors else 0


if __name__ == "__main__":
    sys.exit(main())
