import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = ""
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    gemini_base_url: str = os.getenv(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"
    )
    corpus_refresh_secret: str = os.getenv("CORPUS_REFRESH_SECRET", "")
    active_index_path: str = os.getenv("ACTIVE_INDEX_PATH", "/data/index")
    embedding_model: str = os.getenv(
        "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
    )
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    allowed_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "ALLOWED_ORIGINS",
            "http://localhost:3000",
        ).split(",")
        if origin.strip()
    )
    max_request_bytes: int = int(os.getenv("MAX_REQUEST_BYTES", "16384"))


def get_settings() -> Settings:
    settings = Settings()
    object.__setattr__(settings, "gemini_api_key", os.getenv("GEMINI_API_KEY", ""))
    object.__setattr__(
        settings,
        "corpus_refresh_secret",
        os.getenv("CORPUS_REFRESH_SECRET", ""),
    )
    return settings
