from google.genai.errors import APIError

from app.core import chunker, embedder, parsers, vectorstore
from app.core.status import set_status
from app.worker.celery_app import celery

RETRYABLE = (ConnectionError, APIError)


class NoTextError(ValueError):
    """The file has no text layer (usually a scanned PDF)."""


def error_code(e: Exception) -> str:
    """Stable code next to the raw message, so the portal can say what to do."""
    if isinstance(e, NoTextError):
        return "scanned_pdf"
    if isinstance(e, APIError):
        return "embedding_failed"
    if isinstance(e, (ValueError, KeyError)) and "unsupported" in str(e).lower():
        return "unsupported"
    return "processing_failed"


@celery.task(
    bind=True,
    autoretry_for=RETRYABLE,
    retry_backoff=60,
    retry_backoff_max=300,
    max_retries=3,
)
def ingest_document(self, document_id, path, department, cohort_id, title,
                    filename, chunk_size=None, chunk_overlap=None):
    try:
        set_status(document_id, state="parsing")
        sections, kind = parsers.parse_file(path)

        set_status(document_id, state="chunking")
        chunks = chunker.chunk_document(sections, kind, chunk_size, chunk_overlap)
        if not chunks:
            raise NoTextError("No extractable text found (scanned PDF?)")

        set_status(document_id, state="embedding", chunks=len(chunks))
        vectors = embedder.embed_documents([c.text for c in chunks])

        set_status(document_id, state="indexing")
        vectorstore.delete_document(document_id)      # clean re-ingest
        vectorstore.upsert_chunks(document_id, department, cohort_id,
                                  title, filename, chunks, vectors)
        set_status(document_id, state="done", chunks=len(chunks), error="", error_code="")
    except Exception as e:
        will_retry = isinstance(e, RETRYABLE) and self.request.retries < self.max_retries
        set_status(document_id,
                   state="retrying" if will_retry else "failed",
                   error=str(e), error_code=error_code(e))
        raise
