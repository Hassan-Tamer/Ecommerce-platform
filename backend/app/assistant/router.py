from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response

from app.auth.dependencies import get_current_user_id
from app.ratelimit import limiter

from . import service
from .schemas import AssistantMessageIn, AssistantMessageOut

router = APIRouter(prefix="/assistant", tags=["assistant"])


@router.post("/messages", response_model=AssistantMessageOut)
@limiter.limit("30/minute")
async def post_assistant_message(
    request: Request,
    response: Response,
    body: AssistantMessageIn,
    # The id comes from the token alone: no database session for this request,
    # so nothing is held while the agent waits on the LLM. Its tool calls are
    # separate requests that use the database only while they run.
    user_id: int = Depends(get_current_user_id),
    authorization: Annotated[str | None, Header()] = None,
) -> AssistantMessageOut:
    return await service.reply_for_user(
        user_id,
        body.message,
        authorization=authorization,
    )