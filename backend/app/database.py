import os
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, sessionmaker

database_url_env = os.environ.get("DATABASE_URL")
if database_url_env:
    database_url = database_url_env
else:
    database_url = URL.create(
        drivername="postgresql+psycopg",
        username=os.environ.get("POSTGRES_USER", "storage"),
        password=os.environ.get("POSTGRES_PASSWORD", "storage"),
        host=os.environ.get("DB_HOST", "db"),
        port=5432,
        database=os.environ.get("POSTGRES_DB", "storage_manager"),
    )

engine = create_engine(
    database_url,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)

class Base(DeclarativeBase):
    pass

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
