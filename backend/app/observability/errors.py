"""Logging for request validation errors (422)."""

import logging

from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("app.validation")


async def log_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Log which fields failed, then return FastAPI's usual 422 response.

    Only each field's location and error type are logged, never the submitted
    values: they can be passwords or other personal data.
    """
    fields = ", ".join(
        f"{'.'.join(str(part) for part in error['loc'])}({error['type']})"
        for error in exc.errors()
    )
    logger.warning("Invalid request %s %s: %s", request.method, request.url.path, fields)
    return await request_validation_exception_handler(request, exc)
