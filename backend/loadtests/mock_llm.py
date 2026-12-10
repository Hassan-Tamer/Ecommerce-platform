"""A fake OpenAI-compatible LLM for load-testing the shop assistant.

It answers like the real model does in this app, so the whole agent loop runs:

  1st call (after the shopper's message): call the search_products tool.
  2nd call (after the tool result):       call set_model_response with a
                                           valid AssistantOutput, built from
                                           the products the tool returned.

Each call waits MOCK_LATENCY_MS (with jitter) like a real model would, so the
API holds its requests (and anything they hold, such as DB connections) for a
realistic time. It costs nothing and has no rate limits.

Run it, then start the API with ASSISTANT_LLM_BASE_URL pointing here:

    python loadtests/mock_llm.py                        # port 8099
    MOCK_LATENCY_MS=2000 python loadtests/mock_llm.py   # slower model

    ASSISTANT_LLM_BASE_URL=http://127.0.0.1:8099/v1 uvicorn app.main:app --port 3000

GET /stats shows how many calls it served and the most it had in flight at
once. POST /stats/reset zeroes them.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
import uuid

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

LATENCY_MS = float(os.getenv("MOCK_LATENCY_MS", "1000"))
JITTER = float(os.getenv("MOCK_JITTER", "0.3"))  # ±30% of the latency
# Tool rounds before the final answer. 0 answers at once without a tool.
TOOL_ROUNDS = int(os.getenv("MOCK_TOOL_ROUNDS", "1"))
PORT = int(os.getenv("MOCK_PORT", "8099"))

FINAL_TOOL = "set_model_response"
SEARCH_TERMS = ("shirt", "ring", "bag", "drive", "jacket", "shoe", "watch", "phone")

app = FastAPI(title="Mock LLM")

_stats = {"calls": 0, "tool_calls": 0, "final_answers": 0, "in_flight": 0, "peak_in_flight": 0}


async def _think() -> None:
    delay = LATENCY_MS * (1 + random.uniform(-JITTER, JITTER)) / 1000
    await asyncio.sleep(max(delay, 0))


def _tool_names(body: dict) -> list[str]:
    return [t.get("function", {}).get("name", "") for t in body.get("tools") or []]


def _since_last_user(messages: list[dict]) -> list[dict]:
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "user":
            return messages[i:]
    return messages


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # [{"type": "text", "text": ...}, ...]
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def _search_args(user_text: str) -> dict:
    words = re.findall(r"[a-z]+", user_text.lower())
    term = next((w for w in words for t in SEARCH_TERMS if w.startswith(t)), None)
    args: dict = {"limit": 5}
    if term:
        args["q"] = term
    return args


def _products_in(value, found: list[dict]) -> None:
    """Collect {id, slug} objects anywhere in a decoded tool result."""
    if isinstance(value, dict):
        if isinstance(value.get("id"), int) and isinstance(value.get("slug"), str):
            found.append(value)
            return
        for v in value.values():
            _products_in(v, found)
    elif isinstance(value, list):
        for v in value:
            _products_in(v, found)
    elif isinstance(value, str) and value[:1] in "{[":
        try:
            _products_in(json.loads(value), found)
        except ValueError:
            pass


def _final_output(turn: list[dict]) -> dict:
    found: list[dict] = []
    for m in turn:
        if m.get("role") == "tool":
            _products_in(_text(m.get("content")), found)
    if not found:
        return {"reply": "I couldn't find anything like that right now.", "actions": []}
    actions = []
    for p in found[:3]:
        actions += [
            {"type": "view_product", "label": "View product", "page": "", "slug": p["slug"],
             "product_id": p["id"], "quantity": 0},
            {"type": "add_to_cart", "label": "Add to cart", "page": "", "slug": "",
             "product_id": p["id"], "quantity": 1},
            {"type": "add_to_wishlist", "label": "Add to wishlist", "page": "", "slug": "",
             "product_id": p["id"], "quantity": 0},
        ]
    return {"reply": f"Here {'is one' if len(found) == 1 else 'are a few'} you might like.",
            "actions": actions}


def _decide(body: dict) -> dict:
    """The assistant message to return: a tool call, or text as a fallback."""
    tools = _tool_names(body)
    turn = _since_last_user(body.get("messages") or [])
    rounds_done = sum(1 for m in turn if m.get("role") == "assistant" and m.get("tool_calls"))

    if rounds_done < TOOL_ROUNDS and "search_products" in tools:
        name, args = "search_products", _search_args(_text(turn[0].get("content")))
    elif FINAL_TOOL in tools:
        name, args = FINAL_TOOL, _final_output(turn)
    else:  # no structured-output tool offered: answer with the JSON as text
        return {"role": "assistant", "content": json.dumps(_final_output(turn))}

    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": f"call_{uuid.uuid4().hex[:24]}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }],
    }


def _usage(body: dict, message: dict) -> dict:
    prompt = len(json.dumps(body.get("messages") or [])) // 4
    completion = len(json.dumps(message)) // 4
    return {"prompt_tokens": prompt, "completion_tokens": completion,
            "total_tokens": prompt + completion}


def _stream(model: str, message: dict, usage: dict):
    cid, created = f"chatcmpl-{uuid.uuid4().hex}", int(time.time())

    def chunk(delta: dict, finish: str | None = None, **extra) -> str:
        data = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                "service_tier": "on_demand", "system_fingerprint": "mock",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}
        return f"data: {json.dumps(data)}\n\n"

    delta = {"role": "assistant"}
    if message.get("tool_calls"):
        delta["tool_calls"] = [{"index": 0, **c} for c in message["tool_calls"]]
        finish = "tool_calls"
    else:
        delta["content"] = message["content"]
        finish = "stop"
    yield chunk(delta)
    yield chunk({}, finish, usage=usage)
    yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions")
@app.post("/chat/completions")
@app.post("/openai/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    _stats["calls"] += 1
    _stats["in_flight"] += 1
    _stats["peak_in_flight"] = max(_stats["peak_in_flight"], _stats["in_flight"])
    try:
        await _think()
        message = _decide(body)
    finally:
        _stats["in_flight"] -= 1

    calls = message.get("tool_calls") or []
    if any(c["function"]["name"] == FINAL_TOOL for c in calls):
        _stats["final_answers"] += 1
    elif calls:
        _stats["tool_calls"] += 1

    model = body.get("model", "mock")
    usage = _usage(body, message)
    if body.get("stream"):
        return StreamingResponse(_stream(model, message, usage), media_type="text/event-stream")
    return JSONResponse({
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message,
                     "finish_reason": "tool_calls" if calls else "stop"}],
        "usage": usage,
        # Groq sends these; LiteLLM's Groq provider fails without service_tier.
        "service_tier": "on_demand",
        "system_fingerprint": "mock",
    })


@app.get("/stats")
async def stats():
    return {**_stats, "latency_ms": LATENCY_MS, "jitter": JITTER, "tool_rounds": TOOL_ROUNDS}


@app.post("/stats/reset")
async def reset_stats():
    for key in ("calls", "tool_calls", "final_answers", "peak_in_flight"):
        _stats[key] = 0
    _stats["peak_in_flight"] = _stats["in_flight"]
    return await stats()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
