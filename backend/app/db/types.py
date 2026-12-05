"""自定义 SQLAlchemy 列类型。"""
from __future__ import annotations

from sqlalchemy import BigInteger, Integer, Text
from sqlalchemy.types import TypeDecorator

from app.core.crypto import decrypt, encrypt

# 主键类型：MySQL 用 BIGINT；SQLite（测试）退化为 INTEGER 以启用 rowid 自增。
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class EncryptedString(TypeDecorator):
    """透明加密的字符串列。

    - 写入（bind）时加密，读取（result）时解密。
    - 数据库中仅存 Fernet 密文，业务代码无感知。
    - impl 使用 Text，避免密文长度超出 VARCHAR 限制。
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        return encrypt(str(value))

    def process_result_value(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        return decrypt(value)
