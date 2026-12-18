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
