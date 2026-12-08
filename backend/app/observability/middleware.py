"""One access-log line per HTTP request, plus the catch-all for unhandled errors.

The request id itself comes from asgi-correlation-id's CorrelationIdMiddleware,
which must wrap this one; the log filter adds it to every line.
Pure ASGI (not BaseHTTPMiddleware) so streaming responses pass through untouched.
"""

import logging
import time

from asgi_correlation_id import correlation_id
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Paths hit by probes; logged at DEBUG so they don't flood the logs.
_QUIET_PATHS = frozenset({"/health"})

access_logger = logging.getLogger("app.access")
error_logger = logging.getLogger("app.errors")


def _level_for(status: int, path: str) -> int:
    if status >= 500:
        return logging.ERROR
    if status >= 400:
        return logging.WARNING
    if path in _QUIET_PATHS:
        return logging.DEBUG
    return logging.INFO


class AccessLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 500  # stays 500 if the app raises before responding
        response_started = False
        failed = False
        path = scope["path"]  # no query string: it may carry tokens/emails

        async def send_capturing_status(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_capturing_status)
        except Exception:
            failed = True
            # Unhandled errors only: HTTPException (404, 401...) was already
            # turned into a response further in and never reaches here.
            # Caught here, not in an app.add_exception_handler(Exception, ...)
            # handler: that one runs outside every middleware, so its 500
            # would miss the X-Request-ID and CORS headers.
            error_logger.exception("Unhandled error on %s %s", scope["method"], path)
            if response_started:
                # Headers already sent (e.g. mid-stream): a 500 can't be sent
                # any more, so let the server close the connection.
                raise
            response = JSONResponse(
                {"detail": "Internal server error", "request_id": correlation_id.get()},
                status_code=500,
            )
            await response(scope, receive, send_capturing_status)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            user_id = (scope.get("state") or {}).get("user_id")
            access_logger.log(
                # A crash mid-stream keeps the 200 already sent; still an error.
                logging.ERROR if failed else _level_for(status, path),
                "%s %s %d %.0fms user_id=%s",
                scope["method"],
                path,
                status,
                duration_ms,
                user_id if user_id is not None else "-",
            )
