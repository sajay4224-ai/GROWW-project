import asyncio
import json
import logging
from hmac import compare_digest

from fastapi import APIRouter, Header, HTTPException, Request, Response, status

from app.config import get_settings
from app.models.index import RefreshResponse
from app.rag.refresh import refresh_corpus_index

router = APIRouter()


@router.post("/internal/corpus/refresh", response_model=RefreshResponse)
async def refresh_corpus(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
) -> RefreshResponse:
    settings = get_settings()
    if not settings.corpus_refresh_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refresh service is not configured",
        )

    scheme = "Bearer "
    provided = authorization[len(scheme):] if authorization and authorization.startswith(scheme) else ""
    if not compare_digest(provided, settings.corpus_refresh_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )

    refresh_lock: asyncio.Lock = request.app.state.refresh_lock
    if refresh_lock.locked():
        response.status_code = status.HTTP_409_CONFLICT
        return RefreshResponse(status="busy", message="A corpus refresh is already running")

    await refresh_lock.acquire()
    try:
        return await asyncio.to_thread(
            refresh_corpus_index,
            settings.active_index_path,
        )
    except Exception as exc:
        logging.getLogger("app").error(
            json.dumps({
                "event": "corpus_refresh_failed",
                "error_type": type(exc).__name__,
                "error": str(exc)[:500],
            })
        )
        response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        return RefreshResponse(
            status="error",
            message="Corpus refresh failed; the active index was not changed",
        )
    finally:
        refresh_lock.release()
