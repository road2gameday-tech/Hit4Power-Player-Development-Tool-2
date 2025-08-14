import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from .models import Base, Instructor
from itsdangerous import URLSafeSerializer

DB_URL = os.environ.get("DATABASE_URL", "sqlite:///data.db")
if DB_URL.startswith("postgres://"):
    DB_URL = DB_URL.replace("postgres://", "postgresql+psycopg://", 1)

engine = create_engine(DB_URL, connect_args={"check_same_thread": False} if DB_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db():
    Base.metadata.create_all(bind=engine)
    # seed master instructor if not exists
    from sqlalchemy import select
    master_code = os.environ.get("INSTRUCTOR_MASTER_CODE", "999999")
    with SessionLocal() as db:
        existing = db.scalar(select(Instructor).where(Instructor.login_code == master_code))
        if not existing:
            inst = Instructor(name="Master Coach", login_code=master_code)
            db.add(inst)
            db.commit()
