"""FastAPI dependencies for auth (e.g. current user)."""

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.enums import TokenType, UserRole
from .jwt import decode_token
from app.db.deps import get_db
from app.db.models import User
from app.observability import set_request_user

_bearer = HTTPBearer()
_bearer_optional = HTTPBearer(auto_error=False)


def _user_id_from_token(token: str) -> int:
    payload = decode_token(token, expected_type=TokenType.ACCESS)
    try:
        return int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token") from None


async def get_current_user_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> int:
    """The user id from the access token's sub claim, without a database query.

    For routes that only need the id and hold the request open for a long
    time, such as the assistant waiting on its LLM: they don't hold a
    database connection while they wait. The trade-off: a user deleted after
    the token was issued is still accepted until the token expires.
    Async, so it runs on the event loop and never waits for a threadpool thread.
    """
    user_id = _user_id_from_token(credentials.credentials)
    set_request_user(request, user_id)
    return user_id


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    user_id = _user_id_from_token(credentials.credentials)

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    set_request_user(request, user.id)
    return user


def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_optional),
    db: Session = Depends(get_db),
) -> User | None:
    if credentials is None:
        return None
    return get_current_user(request=request, credentials=credentials, db=db)


def get_current_admin(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    payload = decode_token(credentials.credentials, expected_type=TokenType.ACCESS)

    token_role = payload.get("role")
    if token_role != UserRole.ADMIN.value:
        raise HTTPException(status_code=403, detail="Admin access required")

    user = get_current_user(request=request, credentials=credentials, db=db)
    if user.role != UserRole.ADMIN.value:
        raise HTTPException(status_code=403, detail="Admin access required")

    return user