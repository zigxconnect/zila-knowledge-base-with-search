import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse

from app.api import digests, documents, search
from app.config import settings
from app.core import vectorstore
from app.core.status import r


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Qdrant may still be booting under docker compose: retry.
    for attempt in range(20):
        try:
            vectorstore.ensure_collection()
            break
        except Exception as e:
            if attempt == 19:
                raise RuntimeError(
                    f"Cannot reach Qdrant at {settings.qdrant_url}. Is it running?"
                ) from e
            time.sleep(3)
    yield


app = FastAPI(title="Zigex Internship RAG + Opportunity Digest", lifespan=lifespan,
              docs_url="/docs" if settings.enable_docs else None,
              redoc_url=None,
              openapi_url="/openapi.json" if settings.enable_docs else None)
app.include_router(documents.router)
app.include_router(search.router)
app.include_router(digests.router)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/v1"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/health/ready")
def ready():
    """Checks Redis and Qdrant too. Never calls Gemini or Tavily, so it costs no quota."""
    checks = {}
    for name, check in (("redis", r.ping), ("qdrant", vectorstore.client.get_collections)):
        try:
            check()
            checks[name] = "ok"
        except Exception:                       # noqa: BLE001
            checks[name] = "error"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(checks, status_code=200 if ok else 503)


if settings.enable_docs:
    @app.get("/", include_in_schema=False)
    @app.get("/api-docs", include_in_schema=False)
    def docs_shortcut():
        return RedirectResponse("/docs")
