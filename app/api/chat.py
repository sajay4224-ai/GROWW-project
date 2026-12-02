from datetime import date

from fastapi import APIRouter

from app.models.chat import ChatMode, ChatRequest, ChatResponse

router = APIRouter()


@router.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    return ChatResponse(
        thread_id=request.thread_id,
        answer=(
            "The corpus-backed answer service is not enabled in this phase. "
            "Consult the official HDFC Mutual Fund factsheet for scheme details "
            "[Official HDFC factsheets](https://www.hdfcfund.com/statutory-disclosure). "
            f"\n\nLast updated from sources: {date.today().isoformat()}"
        ),
        mode=ChatMode.FALLBACK,
        source_url="https://www.hdfcfund.com/statutory-disclosure",
        last_updated=date.today(),
    )
