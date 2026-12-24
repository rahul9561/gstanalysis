"""Django pages and API, on made-up returns."""

import os
import re

import pytest

django = pytest.importorskip("django")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "gst_site.settings")

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.test.utils import setup_test_environment

from make_return import gstin, make_return

django.setup()
setup_test_environment()


def pdf(content, name="return.pdf"):
    return SimpleUploadedFile(name, content, "application/pdf")


@pytest.fixture
def client():
    return Client()


def test_upload_result_and_downloads(client):
    page = client.post("/analyse/", {"files": [pdf(make_return())]}, follow=True)
    assert page.status_code == 200
    html = page.content.decode()
    assert "VERIFIED" in html and "₹1,02,500.00" in html
    assert "TEST &amp; SONS &lt;DEMO&gt;" in html  # names from the PDF are escaped
    links = re.findall(r'href="(/results/[^"]+\.(\w+))"', html)
    assert {ext for _, ext in links} == {"pdf", "xlsx", "json"}
    starts = {"pdf": b"%PDF", "xlsx": b"PK", "json": b"{"}
    for link, ext in links:
        assert client.get(link).content.startswith(starts[ext])
    assert client.get(links[0][0].rsplit(".", 1)[0] + ".exe").status_code == 404


def test_input_folder(client, tmp_path):
    (tmp_path / "april.pdf").write_bytes(make_return())
    with override_settings(GST_INPUT_DIR=tmp_path):
        assert "april.pdf" in client.get("/").content.decode()
        assert "VERIFIED" in client.post("/analyse/", {"source": "input"}, follow=True).content.decode()
    with override_settings(GST_INPUT_DIR=tmp_path / "missing"):
        assert client.get("/").status_code == 200
        assert client.post("/analyse/", {"source": "input"}).status_code == 400


def test_bad_uploads(client):
    assert client.post("/analyse/").status_code == 400
    files = [pdf(make_return()), pdf(b"junk", "bad.pdf"), pdf(b"", "empty.pdf")]
    html = client.post("/analyse/", {"files": files}, follow=True).content.decode()
    assert "VERIFIED" in html and "bad.pdf" in html and "empty.pdf" in html
    with override_settings(GST_MAX_FILE_MB=0):
        assert client.post("/analyse/", {"files": [pdf(make_return())]}).status_code == 400
    assert client.get("/results/00000000-0000-0000-0000-000000000000/").status_code == 404
    assert client.get("/analyse/").status_code == 405


def test_pages_need_csrf_token_but_api_does_not():
    strict = Client(enforce_csrf_checks=True)
    assert strict.post("/analyse/", {"files": [pdf(make_return())]}).status_code == 403
    assert strict.post("/api/analyse/", {"files": [pdf(make_return())]}).status_code == 200


def test_api(client):
    body = client.post("/api/analyse/", {"files": [pdf(make_return())]}).json()
    assert body["errors"] == [] and body["results"][0]["summary"]["total_outward_supplies"] == 102500.0
    locked = make_return(password="secret")
    failed = client.post("/api/analyse/", {"files": [pdf(locked)]})
    assert failed.status_code == 400 and failed.json()["errors"][0]["code"] == "PASSWORD_REQUIRED"
    assert client.post("/api/analyse/", {"files": [pdf(locked)], "password": "secret"}).status_code == 200
    assert client.post("/api/analyse/").json()["code"] == "NO_INPUT"


def test_api_report_formats(client):
    for fmt, start in (("pdf", b"%PDF"), ("excel", b"PK")):
        assert client.post(f"/api/analyse/?format={fmt}", {"files": [pdf(make_return())]}).content.startswith(start)
    other = make_return(gst=gstin("29"), arn="AA290425000001A")
    mixed = client.post("/api/analyse/?format=pdf", {"files": [pdf(make_return()), pdf(other)]})
    assert mixed.status_code == 400 and mixed.json()["code"] == "MIXED_GSTIN"
    partial = client.post("/api/analyse/?format=pdf", {"files": [pdf(make_return()), pdf(b"junk")]})
    assert partial.status_code == 400 and partial.json()["code"] == "FILES_FAILED"
    assert client.post("/api/analyse/?format=doc").status_code == 400
