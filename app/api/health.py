from pathlib import Path

from fastapi import APIRouter

from app.config import get_settings
from app.models.index import IndexHealth

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/corpus", response_model=IndexHealth)
async def corpus_health() -> IndexHealth:
    active_index = Path(get_settings().active_index_path)
    if not active_index.exists():
        return IndexHealth(status="unavailable")
    return IndexHealth(status="unavailable")
