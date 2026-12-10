from collections.abc import AsyncGenerator

from sqlalchemy.orm import Session

from app.db.session import SessionLocal


async def get_db() -> AsyncGenerator[Session, None]:
    """A database session for one request, closed when the request ends.

    Async on purpose, though the session is sync: FastAPI runs a sync yield
    dependency's cleanup on the same threadpool (40 threads) as the sync
    routes. Under overload every thread can be waiting for a pooled
    connection, so finished requests can't get a thread to run db.close() and
    return theirs, and the API jams until pool timeouts break the cycle.
    As an async dependency, setup and db.close() run on the event loop and
    never wait for a thread. Both are quick: creating a Session does no I/O
    (it connects at the first query), and close() returns the connection to
    the pool.

    The routes stay sync and still run their queries on the threadpool.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()