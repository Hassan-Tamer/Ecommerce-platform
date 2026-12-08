import app.env  # noqa: F401 — load backend/.env before other app imports

from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.middleware import Middleware

from app.announcements import admin_router as announcements_admin_router
from app.announcements import router as announcements_router
from app.auth import router as auth_router
from app.products import admin_router as products_admin_router
from app.products import router as products_router
from app.ratelimit import limiter
from app.cart import router as cart_router
from app.coupons import admin_router as coupons_admin_router
from app.coupons import router as coupons_router
from app.reviews import admin_router as reviews_admin_router
from app.reviews import router as reviews_router
from app.wishlist import router as wishlist_router
from app.orders import admin_router as orders_admin_router
from app.orders import router as orders_router
from app.assistant import router as assistant_router
from app.observability import (
    REQUEST_ID_HEADER,
    AccessLogMiddleware,
    configure_logging,
    init_sentry,
    log_validation_error,
)

# After all imports, so libraries that attach their own handlers at import
# time (e.g. LiteLLM) are routed through ours instead.
configure_logging()
# Before the app is created, so the FastAPI integration instruments it.
init_sentry()


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    response = JSONResponse({"detail": "Too many requests"}, status_code=429)
    return request.app.state.limiter._inject_headers(
        response, request.state.view_rate_limit
    )


app = FastAPI(
    title="E-commerce API",
    # First = outermost: a request passes through these top to bottom, the
    # response bottom to top.
    middleware=[
        # Outermost, so every response (our 500s included) gets CORS headers.
        Middleware(
            CORSMiddleware,
            allow_origins=[
                "http://localhost:5173",
                "http://127.0.0.1:5173",
            ],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[REQUEST_ID_HEADER],
        ),
        # Before the access log, so the ID exists when its line is written.
        Middleware(CorrelationIdMiddleware, header_name=REQUEST_ID_HEADER),
        # Before rate limiting, so 429s are logged too.
        Middleware(AccessLogMiddleware),
        Middleware(SlowAPIMiddleware),
    ],
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)
app.add_exception_handler(RequestValidationError, log_validation_error)

app.include_router(auth_router, tags=["auth"])
app.include_router(products_router)
app.include_router(products_admin_router)
app.include_router(announcements_router)
app.include_router(announcements_admin_router)
app.include_router(wishlist_router)
app.include_router(cart_router)
app.include_router(coupons_router)
app.include_router(coupons_admin_router)
app.include_router(reviews_router)
app.include_router(reviews_admin_router)
app.include_router(orders_router)
app.include_router(orders_admin_router)
app.include_router(assistant_router)

@app.get("/health")
def health():
    return {"status": "healthy"}
