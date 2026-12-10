from __future__ import annotations

import logging
from functools import lru_cache

import sentry_sdk
from fastapi import HTTPException
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, DatabaseSessionService
from google.genai import types

from app.db.config import get_database_url
from app.db.models import User

from .agent import ASSISTANT_APP_NAME, root_agent
from .schemas import AssistantMessageOut, parse_assistant_output
from .tools import AUTH_HEADER_STATE_KEY

logger = logging.getLogger(__name__)


def _count_reply(outcome: str) -> None:
    sentry_sdk.metrics.count("assistant.reply", 1, attributes={"outcome": outcome})


_sessions_ready: set[str] = set()


# ADK keeps conversations in Postgres, in the "adk" schema (migration
# 20251210_017), so they survive restarts and are shared by every worker.
# It uses its own async engine and pool, next to the app's sync one: count
# both when sizing against max_connections.
ADK_DB_SCHEMA = "adk"


def _session_service() -> DatabaseSessionService:
    return DatabaseSessionService(
        db_url=get_database_url(),
        connect_args={"options": f"-c search_path={ADK_DB_SCHEMA}"},
        pool_timeout=10,
    )


@lru_cache
def _runtime() -> tuple[Runner, BaseSessionService]:
    session_service = _session_service()
    runner = Runner(
        agent=root_agent,
        app_name=ASSISTANT_APP_NAME,
        session_service=session_service,
    )
    return runner, session_service


async def _ensure_session(
    session_service: BaseSessionService,
    *,
    user_id: str,
    session_id: str,
) -> None:
    key = f"{user_id}:{session_id}"
    if key in _sessions_ready:
        return
    # The session may already be in the database from an earlier process or
    # another worker; only create it when it isn't.
    existing = await session_service.get_session(
        app_name=ASSISTANT_APP_NAME,
        user_id=user_id,
        session_id=session_id,
    )
    if existing is None:
        try:
            await session_service.create_session(
                app_name=ASSISTANT_APP_NAME,
                user_id=user_id,
                session_id=session_id,
            )
        except Exception:
            # Another worker created it between the check and now.
            logger.debug("Session may already exist for %s", key, exc_info=True)
    _sessions_ready.add(key)


def _text_from_event(event) -> str | None:
    if not event.is_final_response() or not event.content or not event.content.parts:
        return None
    chunks: list[str] = []
    for part in event.content.parts:
        if getattr(part, "thought", False):
            continue
        text = getattr(part, "text", None)
        if text and text.strip():
            chunks.append(text.strip())
    return "\n".join(chunks) if chunks else None


async def reply_for_user(
    user: User,
    message: str,
    *,
    authorization: str | None = None,
) -> AssistantMessageOut:
    text = message.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Message cannot be empty")

    runner, session_service = _runtime()
    user_id = str(user.id)
    session_id = f"shop-{user.id}"

    await _ensure_session(session_service, user_id=user_id, session_id=session_id)

    content = types.Content(role="user", parts=[types.Part(text=text)])

    state_delta: dict[str, str] | None = None
    if authorization and authorization.strip():
        state_delta = {AUTH_HEADER_STATE_KEY: authorization.strip()}

    try:
        reply: str | None = None
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=content,
            state_delta=state_delta,
        ):
            maybe = _text_from_event(event)
            if maybe:
                reply = maybe
    except Exception as exc:
        logger.exception("Assistant request failed for user %s", user.id)
        _count_reply("failed")
        raise HTTPException(status_code=502, detail="Assistant failed to respond") from exc

    if not reply:
        logger.warning("Assistant returned no final text for user %s", user.id)
        _count_reply("empty")
        raise HTTPException(status_code=502, detail="Assistant returned an empty reply")

    try:
        output = parse_assistant_output(reply)
    except ValueError as exc:
        logger.exception("Assistant output was not usable for user %s", user.id)
        _count_reply("unusable")
        raise HTTPException(status_code=502, detail="Assistant returned an empty reply") from exc
    _count_reply("ok")
    return output
