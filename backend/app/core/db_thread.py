"""Thread-local SQLAlchemy sessions for asyncio.to_thread workers."""


def run_with_thread_db(fn, *args, **kwargs):
    """Run *fn(db, *args, **kwargs)* on a fresh Session, closed in finally."""
    from .database import SessionLocal

    db = SessionLocal()
    try:
        return fn(db, *args, **kwargs)
    finally:
        db.close()
