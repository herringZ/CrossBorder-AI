"""数据库引擎与会话工厂（SQLAlchemy 2）。

- 同步引擎（pymysql 驱动），模块化单体阶段不引入异步复杂度。
- `get_db` 作为 FastAPI 依赖，保证请求级 Session 自动关闭。
- 注意：Agent 不得直接访问业务数据库，必须经由 Service 层；
  这里仅提供底层会话基础设施。
"""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

engine = create_engine(
    _settings.database_url,
    pool_pre_ping=True,
    pool_size=_settings.db_pool_size,
    max_overflow=_settings.db_max_overflow,
    pool_recycle=_settings.db_pool_recycle,
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
    class_=Session,
)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：请求级数据库会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
