from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.config import get_database_url

# Wait at most 10 s for a free connection (default 30 s), so an overloaded
# API fails requests sooner instead of tying up threads.
engine = create_engine(
    get_database_url(),
    pool_size=10,
    max_overflow=10,
    pool_timeout=10,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)