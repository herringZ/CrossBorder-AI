"""SQLAlchemy 2.x Declarative Base。

统一命名约定，保证 Alembic 生成的约束名可预测、可回滚。
"""
from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """全局 Declarative Base。所有 ORM 模型继承此类。"""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
