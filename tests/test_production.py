"""Production pieces from the documentation: keys, readiness, queues, schedule, cohort documents."""
import importlib

import fakeredis
import pytest
from fastapi.testclient import TestClient

from app import main
from app.api import documents
from app.config import settings
from app.core import status


@pytest.fixture
def client(monkeypatch):
    fake = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(status, "r", fake)
    monkeypatch.setattr(settings, "api_key", "main-key")
    monkeypatch.setattr(settings, "api_keys", "old-key, ")
    return TestClient(main.app)          # no lifespan: nothing connects to Qdrant


def test_keys(client, monkeypatch):
    url = "/v1/documents?cohort_id=c1"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"x-api-key": "wrong"}).status_code == 401
    assert client.get(url, headers={"x-api-key": "main-key"}).status_code == 200
    assert client.get(url, headers={"x-api-key": "old-key"}).status_code == 200
    monkeypatch.setattr(settings, "api_key", "change-me")
    assert client.get(url, headers={"x-api-key": "change-me"}).status_code == 401


def test_docs_shortcut(client):
    for path in ("/", "/api-docs"):
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 307 and res.headers["location"] == "/docs"


def test_readiness(client, monkeypatch):
    monkeypatch.setattr(main.r, "ping", lambda: True, raising=False)
    monkeypatch.setattr(main.vectorstore.client, "get_collections", lambda: [], raising=False)
    assert client.get("/health/ready").status_code == 200

    def down():
        raise ConnectionError("secret-host:6333")
    monkeypatch.setattr(main.vectorstore.client, "get_collections", down, raising=False)
    res = client.get("/health/ready")
    assert res.status_code == 503 and res.json() == {"redis": "ok", "qdrant": "error"}


def test_cohort_documents_are_listed_and_forgotten(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(documents.ingest_document, "delay", lambda *a: None)
    monkeypatch.setattr(documents.vectorstore, "delete_document", lambda _id: None)
    h = {"x-api-key": "main-key"}
    res = client.post("/v1/documents", headers=h, files={"file": ("notes.txt", b"hello")},
                      data={"department": "ml", "cohort_id": "c1"})
    assert res.status_code == 202
    doc_id = res.json()["document_id"]
    listed = client.get("/v1/documents?cohort_id=c1", headers=h).json()["documents"]
    assert [d["document_id"] for d in listed] == [doc_id]
    assert client.get("/v1/documents?cohort_id=other", headers=h).json() == {"documents": []}
    assert client.delete(f"/v1/documents/{doc_id}", headers=h).status_code == 200
    assert client.get("/v1/documents?cohort_id=c1", headers=h).json() == {"documents": []}


def test_digest_queue_and_weekly_switch(monkeypatch):
    from app.worker import celery_app
    assert celery_app.celery.conf.task_routes == {"digest.*": {"queue": "digest"}}
    original = celery_app.celery
    try:
        for enabled, count in ((True, 1), (False, 0)):
            monkeypatch.setattr(settings, "digest_weekly_enabled", enabled)
            assert len(importlib.reload(celery_app).celery.conf.beat_schedule) == count
    finally:
        celery_app.celery = original


ROUTES = {
    "search": [("POST", "/v1/search")],
    "documents": [("GET", "/v1/documents?cohort_id=c"), ("POST", "/v1/documents"),
                  ("GET", "/v1/documents/x"), ("DELETE", "/v1/documents/x")],
    "picks": [("POST", "/v1/digests/student/s/recommendation"), ("GET", "/v1/digests/student/s")],
    "admin": [("POST", "/v1/digests/run"), ("POST", "/v1/digests/preview"), ("GET", "/v1/digests/run-status"),
              ("GET", "/v1/digests"), ("GET", "/v1/digests/w/s"), ("POST", "/v1/digests/w/s/publish")],
}


def test_every_route_is_guarded_and_keys_are_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "student_app_api_key", "student-key")
    monkeypatch.setattr(settings, "portal_api_key", "portal-key")
    listed = {(m.upper(), p) for p, ms in main.app.openapi()["paths"].items() if p.startswith("/v1") for m in ms}
    assert len(listed) == sum(len(v) for v in ROUTES.values())      # a new route must be added above
    denied = {"student-key": ("documents", "admin"), "portal-key": ("picks", "admin")}
    for group, routes in ROUTES.items():
        for method, url in routes:
            assert client.request(method, url).status_code == 401, url
            for key, groups in denied.items():
                if group in groups:
                    assert client.request(method, url, headers={"x-api-key": key}).status_code == 403, (key, url)
    assert client.get("/v1/documents?cohort_id=c", headers={"x-api-key": "portal-key"}).status_code == 200


@pytest.mark.parametrize("bad", ["../../srv/app", "..", "a/b", ".hidden", "x" * 65, "a\x00b"])
def test_document_id_cannot_leave_the_uploads_folder(client, monkeypatch, tmp_path, bad):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(settings, "upload_dir", str(uploads))
    monkeypatch.setattr(documents.ingest_document, "delay", lambda *a: None)
    res = client.post("/v1/documents", headers={"x-api-key": "main-key"}, files={"file": ("n.txt", b"x")},
                      data={"department": "ml", "cohort_id": "c", "document_id": bad})
    assert res.status_code == 422
    assert list(uploads.iterdir()) == [] and [p.name for p in tmp_path.iterdir()] == ["uploads"]
    with pytest.raises(documents.HTTPException):
        documents.delete(bad)


def test_too_large_upload_keeps_the_existing_document(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "max_upload_mb", 0)
    res = client.post("/v1/documents", headers={"x-api-key": "main-key"}, files={"file": ("n.txt", b"x")},
                      data={"department": "ml", "cohort_id": "c", "document_id": "keep"})
    assert res.status_code == 413 and list(tmp_path.iterdir()) == []
