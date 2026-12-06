from pathlib import Path

from fastapi import APIRouter

from app.config import get_settings
from app.models.index import IndexHealth
from app.rag.index import IndexStore
from app.rag.ingest import load_json

router = APIRouter()
ROOT = Path(__file__).resolve().parents[2]


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/corpus", response_model=IndexHealth)
@router.get("/api/corpus-health", response_model=IndexHealth)
async def corpus_health() -> IndexHealth:
    allowlist = load_json(ROOT / "data/source_allowlist.json")
    store = IndexStore(get_settings().active_index_path, allowlist)
    return store.health()
