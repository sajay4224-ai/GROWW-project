from fastapi import APIRouter, Header, HTTPException, status
from hmac import compare_digest

from app.config import get_settings
from app.models.index import RefreshResponse

router = APIRouter()


@router.post("/internal/corpus/refresh", response_model=RefreshResponse)
async def refresh_corpus(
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

    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Corpus refresh is not implemented in this phase",
    )
