from backend.app.core.database import engine, Base
from sqlalchemy import text

with engine.connect() as conn:
    res = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table';")).fetchall()
    print("Tables:", res)
