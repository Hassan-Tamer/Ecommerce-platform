"""Attach the authenticated user to the current request's logs and Sentry events."""

import sentry_sdk
from starlette.requests import Request


def set_request_user(request: Request, user_id: int) -> None:
    # request.state, not a contextvar, for the access log: sync dependencies
    # and routes run in a threadpool, so a contextvar set here would not reach
    # the middleware.
    request.state.user_id = user_id
    # Only the ID: no email or name in Sentry. A no-op when Sentry is off.
    sentry_sdk.set_user({"id": str(user_id)})
