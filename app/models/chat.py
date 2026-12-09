from datetime import date
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ChatMode(str, Enum):
    ANSWER = "answer"
    REFUSAL = "refusal"
    CLARIFICATION = "clarification"
    FALLBACK = "fallback"
    PERFORMANCE = "performance"


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID
    question: str = Field(min_length=1, max_length=2000)


class ChatResponse(BaseModel):
    thread_id: UUID
    answer: str
    mode: ChatMode
    source_url: str | None
    last_updated: date

