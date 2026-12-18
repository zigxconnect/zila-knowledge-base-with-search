import hmac

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

from app.config import settings

# Gives Swagger UI a single "Authorize" button for the x-api-key header.
api_key_header = APIKeyHeader(name="x-api-key", auto_error=False)

DEFAULT_KEY = "change-me"


def _accepted_keys() -> list[str]:
    """API_KEY plus API_KEYS (the old and the new key during a rotation). The default is refused."""
    keys = [settings.api_key, *settings.api_keys.split(",")]
    return [k.strip() for k in keys if k.strip() and k.strip() != DEFAULT_KEY]


def require_api_key(key: str | None = Security(api_key_header)):
    if not key or not any(hmac.compare_digest(key.encode(), k.encode()) for k in _accepted_keys()):
        raise HTTPException(status_code=401, detail="Invalid API key")
