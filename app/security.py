import hmac

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

from app.config import settings

# Gives Swagger UI a single "Authorize" button for the x-api-key header.
api_key_header = APIKeyHeader(name="x-api-key", auto_error=False)

# What a key may do. API_KEY (staff / ops) can do everything; each app gets its own limited key.
SEARCH = "search"
DOCUMENTS = "documents"          # upload, list, status, delete
PICKS = "picks"                  # one student's recommendations
DIGEST_ADMIN = "digest-admin"    # run, preview, list, publish
ALL_SCOPES = frozenset({SEARCH, DOCUMENTS, PICKS, DIGEST_ADMIN})

DEFAULT_KEY = "change-me"


def _split(value: str) -> list[str]:
    return [k.strip() for k in value.split(",") if k.strip() and k.strip() != DEFAULT_KEY]


def _scopes_for(key: str) -> frozenset[str]:
    """Every setting may hold several comma-separated keys (the old and the new one in a rotation)."""
    granted: frozenset[str] = frozenset()
    for value, scopes in (
        (settings.api_key, ALL_SCOPES),
        (settings.api_keys, ALL_SCOPES),
        (settings.student_app_api_key, frozenset({SEARCH, PICKS})),
        (settings.portal_api_key, frozenset({SEARCH, DOCUMENTS})),
    ):
        for expected in _split(value):
            if hmac.compare_digest(key.encode(), expected.encode()):
                granted |= scopes
    return granted


def require_scope(scope: str):
    def check(key: str | None = Security(api_key_header)):
        scopes = _scopes_for(key) if key else frozenset()
        if not scopes:
            raise HTTPException(status_code=401, detail="Invalid API key")
        if scope not in scopes:
            raise HTTPException(status_code=403, detail="This API key is not allowed to do this")
    return check
