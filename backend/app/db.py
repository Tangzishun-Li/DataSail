"""元数据库：SQLAlchemy 2.x。生产 PostgreSQL，测试/本地 SQLite。"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


def build_engine(url: str | None = None):
    url = url or settings.database_url
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def configure(url: str | None = None):
    """运行时切换元数据库（测试用）。重建 engine 与 SessionLocal。"""
    global engine, SessionLocal
    engine = build_engine(url)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """建表 + 默认管理员。"""
    from . import models  # noqa: F401  # 注册 ORM
    from .security import hash_password

    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        if db.query(models.User).count() == 0:
            db.add(models.User(
                username=settings.admin_username,
                password_hash=hash_password(settings.admin_password),
                is_admin=True,
            ))
            db.commit()
