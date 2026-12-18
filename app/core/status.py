from datetime import datetime
from zoneinfo import ZoneInfo

import redis

from app.config import settings

r = redis.from_url(settings.redis_url, decode_responses=True)


def _cohort_key(cohort_id: str) -> str:
    return f"cohort_docs:{cohort_id}"


def set_status(doc_id: str, **fields):
    r.hset(f"doc:{doc_id}", mapping={k: str(v) for k, v in fields.items()})


def get_status(doc_id: str) -> dict | None:
    data = r.hgetall(f"doc:{doc_id}")
    return data or None


def reset_status(doc_id: str):
    """Clear stale fields (e.g. an old error) when a document is re-uploaded."""
    r.delete(f"doc:{doc_id}")


def register_document(doc_id: str, cohort_id: str, title: str):
    """Files the document under its cohort so the portal can list it."""
    uploaded_at = datetime.now(ZoneInfo(settings.digest_timezone)).isoformat(timespec="seconds")
    set_status(doc_id, title=title, uploaded_at=uploaded_at)
    r.sadd(_cohort_key(cohort_id), doc_id)


def forget_document(doc_id: str):
    """Drops the status hash (a deleted document then answers 404) and the cohort entry."""
    status = get_status(doc_id) or {}
    if status.get("cohort_id"):
        r.srem(_cohort_key(status["cohort_id"]), doc_id)
    r.delete(f"doc:{doc_id}")


def list_documents(cohort_id: str, department: str | None = None) -> list[dict]:
    ids = set(r.smembers(_cohort_key(cohort_id)))
    # Documents uploaded before the cohort index existed: find them once and index them
    if not ids:
        for key in r.scan_iter(match="doc:*", count=500):
            if r.hget(key, "cohort_id") == cohort_id:
                doc_id = key.split(":", 1)[1]
                ids.add(doc_id)
                r.sadd(_cohort_key(cohort_id), doc_id)

    docs = []
    for doc_id in ids:
        s = get_status(doc_id)
        if not s:
            r.srem(_cohort_key(cohort_id), doc_id)
            continue
        if department and s.get("department") != department:
            continue
        docs.append({
            "document_id": doc_id,
            "title": s.get("title") or s.get("filename"),
            "filename": s.get("filename"),
            "state": s.get("state"),
            "chunks": int(s["chunks"]) if s.get("chunks", "").isdigit() else None,
            "uploaded_at": s.get("uploaded_at"),
            "error": s.get("error") or None,
            "error_code": s.get("error_code") or None,
        })
    return sorted(docs, key=lambda d: d["uploaded_at"] or "", reverse=True)
