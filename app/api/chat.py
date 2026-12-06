import asyncio

from fastapi import APIRouter

from app.models.chat import ChatRequest, ChatResponse
from app.rag.answers import answer_question

router = APIRouter()


@router.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    return await asyncio.to_thread(
        answer_question,
        request.question,
        request.thread_id,
    )
