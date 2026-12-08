"""Sentry: error tracking, tracing and logs.

Does nothing when SENTRY_DSN is unset, so local runs and tests need no account.
"""

import logging
import os

import sentry_sdk
from sentry_sdk.integrations.litellm import LiteLLMIntegration
from sentry_sdk.integrations.logging import LoggingIntegration

from app.observability.middleware import access_logger

logger = logging.getLogger(__name__)

# Sample every trace locally so one is always there to look at; production
# starts low because traces count against the quota.
_DEFAULT_TRACE_RATES = {"development": 1.0}
_DEFAULT_PRODUCTION_TRACE_RATE = 0.1


def _traces_sample_rate(environment: str) -> float:
    explicit = os.getenv("SENTRY_TRACES_SAMPLE_RATE")
    if explicit:
        return float(explicit)
    return _DEFAULT_TRACE_RATES.get(environment, _DEFAULT_PRODUCTION_TRACE_RATE)


def _drop_access_log_events(event, hint):
    # The access line for a 500 is logged at ERROR, which would open a second,
    # traceback-less issue next to the real one from "app.errors". It still
    # goes to Sentry as a log, just not as an error event.
    if event.get("logger") == access_logger.name:
        return None
    return event


def init_sentry() -> None:
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn:
        logger.info("Sentry disabled: SENTRY_DSN is not set")
        return

    environment = os.getenv("SENTRY_ENVIRONMENT", "development").strip()
    traces_sample_rate = _traces_sample_rate(environment)
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=os.getenv("SENTRY_RELEASE") or None,
        traces_sample_rate=traces_sample_rate,
        data_collection={
            # Local variable values go out with stack traces and aren't
            # scrubbed by default: a crash inside login_user would send
            # `password`. Denylist mode drops password/token/secret-like names.
            "stack_frame_variables": {"mode": "denylist"},
        },
        integrations=[
            # Not on by default in SDK 3. INFO+ become Sentry logs and
            # breadcrumbs; ERROR+ (our logger.exception calls) become issues.
            # Our middleware handles crashes itself, so this is how they reach
            # Sentry.
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
            LiteLLMIntegration(),
        ],
        before_send=_drop_access_log_events,
    )
    logger.info(
        "Sentry enabled environment=%s traces_sample_rate=%s", environment, traces_sample_rate
    )
