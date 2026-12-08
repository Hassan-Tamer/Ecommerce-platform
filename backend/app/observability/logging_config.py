"""Central logging setup for the API (and later the Celery worker).

Every record gets a ``correlation_id`` attribute (set per request by
asgi-correlation-id's middleware), so any ``logger.info(...)`` in the app is
tagged without passing the id around.
Only the formatter knows about the output shape: switching to JSON or OTel
later means adding a formatter here, not touching call sites.
"""

import logging
import logging.config
import os

from asgi_correlation_id import CorrelationIdFilter

TEXT_FORMAT = "%(asctime)s %(levelname)-7s [req=%(correlation_id)s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_LOG_FORMATS = {"text"}

# Third-party loggers that are too chatty at INFO.
_QUIET_LOGGERS = (
    "sqlalchemy.engine",
    "httpx",
    "httpcore",
    "LiteLLM",
    "LiteLLM Router",
    "LiteLLM Proxy",
    "google_adk",
    "botocore",
    "urllib3",
)


def _log_level() -> str:
    level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    if level not in logging.getLevelNamesMapping():
        raise RuntimeError(f"Invalid LOG_LEVEL {level!r}")
    return level


def _log_format() -> str:
    fmt = os.getenv("LOG_FORMAT", "text").strip().lower()
    if fmt not in _LOG_FORMATS:
        raise RuntimeError(f"Invalid LOG_FORMAT {fmt!r}; supported: {sorted(_LOG_FORMATS)}")
    return fmt


def configure_logging() -> None:
    """Configure the root logger; safe to call more than once."""
    level = _log_level()
    _log_format()  # only "text" for now; validated so a typo fails fast

    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            # "-" outside a request (startup, Celery for now).
            "filters": {
                "correlation_id": {"()": CorrelationIdFilter, "default_value": "-"},
            },
            "formatters": {
                "text": {"format": TEXT_FORMAT, "datefmt": DATE_FORMAT},
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stderr",
                    "formatter": "text",
                    "filters": ["correlation_id"],
                },
            },
            "root": {"level": level, "handlers": ["console"]},
            "loggers": {
                # Drop uvicorn's own handlers and route through ours, so its
                # startup/error lines use the same format.
                "uvicorn": {"handlers": [], "propagate": True},
                "uvicorn.error": {"handlers": [], "propagate": True},
                # Replaced by AccessLogMiddleware's "app.access" line.
                "uvicorn.access": {"level": "WARNING", "handlers": [], "propagate": True},
                **{
                    name: {"level": "WARNING", "handlers": [], "propagate": True}
                    for name in _QUIET_LOGGERS
                },
            },
        }
    )
