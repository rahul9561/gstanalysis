"""GST analysis engine: GSTR-3B PDFs in, JSON / PDF / Excel analysis out."""

from .exceptions import (GSTAnalysisError, InvalidPDFError, MixedGSTINError, NoInputError, ParseError,
                         PasswordRequiredError, ScannedPDFError, UnsupportedDocumentError)
from .pipeline import BatchResult, GSTAnalysisResult, GSTAnalyzer

__version__ = "1.0.0"
__all__ = [
    "GSTAnalyzer", "GSTAnalysisResult", "BatchResult", "GSTAnalysisError", "InvalidPDFError", "MixedGSTINError",
    "NoInputError", "ParseError", "PasswordRequiredError", "ScannedPDFError", "UnsupportedDocumentError",
]
