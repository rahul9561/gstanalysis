"""Web pages and a JSON API around :class:`gst_analysis_engine.GSTAnalyzer`."""

from __future__ import annotations

import threading
import uuid

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from gst_analysis_engine import BatchResult, GSTAnalysisError, GSTAnalyzer

# extension -> (method of GSTAnalysisResult, content type)
DOWNLOADS = {
    "json": ("to_json", "application/json; charset=utf-8"),
    "pdf": ("to_pdf", "application/pdf"),
    "xlsx": ("to_excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}
API_FORMATS = {"json": "json", "pdf": "pdf", "excel": "xlsx"}

_engine_lock = threading.Lock()  # PyMuPDF must not be used by two threads at once


class UploadError(GSTAnalysisError):
    code = "UPLOAD_REJECTED"


def _uploads(request) -> list:
    files = request.FILES.getlist("files")
    if len(files) > settings.GST_MAX_FILES:
        raise UploadError(f"Upload at most {settings.GST_MAX_FILES} files at a time.")
    for file in files:
        if file.size > settings.GST_MAX_FILE_MB * 1024 * 1024:
            raise UploadError(f"{file.name}: the file is larger than {settings.GST_MAX_FILE_MB} MB.")
    return files


def _run(sources, password: str | None) -> BatchResult:
    with _engine_lock:
        return GSTAnalyzer(password=password or None).analyze_all(sources)


def _file_response(result, ext: str) -> HttpResponse:
    method, content_type = DOWNLOADS[ext]
    response = HttpResponse(getattr(result, method)(), content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="GST_Analysis_{result.gstin}.{ext}"'
    return response


def _index(request, error: str = "", status: int = 200) -> HttpResponse:
    folder = settings.GST_INPUT_DIR
    names = sorted(p.name for p in folder.iterdir() if p.suffix.lower() == ".pdf") if folder.is_dir() else []
    return render(request, "gst_web/index.html", {"input_files": names, "error": error}, status=status)


@never_cache
@require_GET
def index(request):
    return _index(request)


@require_POST
def analyse(request):
    """Analyse the uploaded files, or the PDFs of the input folder, and go to the result page."""
    try:
        sources = settings.GST_INPUT_DIR if request.POST.get("source") == "input" else _uploads(request)
        batch = _run(sources, request.POST.get("password"))
    except GSTAnalysisError as exc:
        return _index(request, str(exc), 400)
    batch_id = uuid.uuid4()
    cache.set(f"gst:{batch_id}", batch, settings.GST_RESULT_SECONDS)
    return redirect("gst_web:results", batch_id=batch_id)


def _batch(batch_id) -> BatchResult:
    batch = cache.get(f"gst:{batch_id}")
    if batch is None:
        raise Http404("This result has expired. Analyse the returns again.")
    return batch


@never_cache
@require_GET
def results(request, batch_id):
    batch = _batch(batch_id)
    return render(request, "gst_web/results.html", {
        "batch_id": batch_id, "analyses": [r.data for r in batch.results], "errors": batch.errors})


@never_cache
@require_GET
def download(request, batch_id, gstin, ext):
    result = next((r for r in _batch(batch_id).results if r.gstin == gstin), None)
    if result is None or ext not in DOWNLOADS:
        raise Http404("No such report.")
    return _file_response(result, ext)


@csrf_exempt  # called by scripts and other servers; it stores nothing and uses no login cookie
@require_POST
def api_analyse(request):
    """POST ``files`` (and ``password``). ``?format=pdf|excel`` returns the report of a single GSTIN."""
    fmt = request.GET.get("format", "json")
    if fmt not in API_FORMATS:
        return JsonResponse({"code": "BAD_FORMAT", "message": "format must be json, pdf or excel."}, status=400)
    try:
        batch = _run(_uploads(request), request.POST.get("password"))
    except GSTAnalysisError as exc:
        return JsonResponse({"code": exc.code, "message": str(exc)}, status=400)
    if fmt == "json":
        return JsonResponse({"results": [r.to_dict() for r in batch.results], "errors": batch.errors},
                            status=200 if batch.results else 400)
    if batch.errors:  # a PDF or Excel report cannot carry the error list, so never drop a return silently
        return JsonResponse({"code": "FILES_FAILED", "message": "Some files could not be read.",
                             "errors": batch.errors}, status=400)
    if len(batch.results) > 1:
        return JsonResponse({"code": "MIXED_GSTIN",
                             "message": "Send the returns of one GSTIN for a PDF or Excel report."}, status=400)
    return _file_response(batch.results[0], API_FORMATS[fmt])
