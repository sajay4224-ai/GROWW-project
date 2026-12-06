import asyncio
import json
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.chat import router as chat_router
from app.api.corpus import router as corpus_router
from app.api.health import router as health_router
from app.config import get_settings


class StructuredLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.service = "groww-mutual-fund-faq"
        return True


class RequestSizeMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_request_bytes: int) -> None:
        super().__init__(app)
        self.max_request_bytes = max_request_bytes

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > self.max_request_bytes:
            return JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                content={"detail": "Request too large"},
            )
        return await call_next(request)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    active_index = Path(settings.active_index_path)
    app.state.active_index_available = (active_index / "active.json").is_file()
    app.state.refresh_lock = asyncio.Lock()
    logging.getLogger("app").info(
        json.dumps(
            {
                "event": "startup",
                "active_index_available": app.state.active_index_available,
            }
        )
    )
    yield


settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(service)s %(message)s",
    stream=sys.stdout,
)
for handler in logging.getLogger().handlers:
    handler.addFilter(StructuredLogFilter())

app = FastAPI(
    title="Facts-Only Mutual Fund FAQ",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(
    RequestSizeMiddleware,
    max_request_bytes=settings.max_request_bytes,
)

app.include_router(chat_router)
app.include_router(corpus_router)
app.include_router(health_router)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    logging.getLogger("app").warning(
        json.dumps({"event": "validation_error", "path": request.url.path})
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": "Invalid request"},
    )


@app.exception_handler(Exception)
async def internal_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    logging.getLogger("app").error(
        json.dumps({"event": "internal_error", "path": request.url.path})
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"},
    )
