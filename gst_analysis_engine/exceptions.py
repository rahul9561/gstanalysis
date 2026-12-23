"""Errors raised by the engine. ``str(exc)`` is always safe to show to an end user."""


class GSTAnalysisError(Exception):
    """Base class for every error raised by the engine."""

    code = "GST_ANALYSIS_ERROR"


class NoInputError(GSTAnalysisError):
    code = "NO_INPUT"


class InvalidPDFError(GSTAnalysisError):
    code = "INVALID_PDF"


class PasswordRequiredError(GSTAnalysisError):
    code = "PASSWORD_REQUIRED"


class ScannedPDFError(GSTAnalysisError):
    code = "SCANNED_PDF"


class UnsupportedDocumentError(GSTAnalysisError):
    code = "UNSUPPORTED_DOCUMENT"


class ParseError(GSTAnalysisError):
    code = "PARSE_ERROR"


class MixedGSTINError(GSTAnalysisError):
    code = "MIXED_GSTIN"
