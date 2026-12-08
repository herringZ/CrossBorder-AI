"""P2.10-01 Provider 配置存储（加密落库 + 只写掩码的参考实现）。

契约：

- **加密存储**：``api_key`` 以 Fernet 密文保存（``app.core.crypto``），存储内部**不保留明文**。
- **只写掩码**：对外 ``safe_view`` 只返回掩码；明文仅在内部 ``get_config`` 供传输层使用。
- 可替换：后续 DB 持久化实现只需满足 ``ProviderConfigStore`` 协议，调用方无需改动。

说明：默认参考实现为进程内存；生产持久化（DB 表）由后续任务接入。
"""
from __future__ import annotations

import threading
from typing import Any, Protocol, runtime_checkable

from pydantic import SecretStr

from app.ai.config import LLMProviderConfig, decrypt_api_key, encrypt_api_key


@runtime_checkable
class ProviderConfigStore(Protocol):
    """Provider 配置存储协议。"""

    def upsert(self, config: LLMProviderConfig) -> None:
        ...

    def get_config(self, name: str) -> LLMProviderConfig | None:
        ...

    def list_configs(self) -> list[LLMProviderConfig]:
        ...

    def safe_view(self, name: str) -> dict[str, Any] | None:
        ...

    def set_enabled(self, name: str, enabled: bool) -> bool:
        ...


class InMemoryProviderConfigStore:
    """内存版配置存储：API Key 以密文保存，读取时解密，对外只暴露掩码。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # name -> 存储字典（含 api_key_encrypted 密文；不含明文）
        self._rows: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _serialize(config: LLMProviderConfig) -> dict[str, Any]:
        data = config.model_dump()
        # 移除明文 api_key（model_dump 会把 SecretStr 序列化为明文），改为密文
        data.pop("api_key", None)
        plaintext = config.api_key_value
        if plaintext:
            data["api_key_encrypted"] = encrypt_api_key(plaintext)
        else:
            data["api_key_encrypted"] = None
        return data

    @staticmethod
    def _deserialize(row: dict[str, Any]) -> LLMProviderConfig:
        data = dict(row)
        encrypted = data.pop("api_key_encrypted", None)
        plaintext = decrypt_api_key(encrypted) if encrypted else None
        data["api_key"] = SecretStr(plaintext) if plaintext else None
        return LLMProviderConfig(**data)

    def upsert(self, config: LLMProviderConfig) -> None:
        row = self._serialize(config)
        with self._lock:
            self._rows[config.name] = row

    def get_config(self, name: str) -> LLMProviderConfig | None:
        with self._lock:
            row = self._rows.get(name)
        return self._deserialize(row) if row else None

    def list_configs(self) -> list[LLMProviderConfig]:
        with self._lock:
            rows = list(self._rows.values())
        return [self._deserialize(r) for r in rows]

    def safe_view(self, name: str) -> dict[str, Any] | None:
        config = self.get_config(name)
        return config.to_safe_dict() if config else None

    def set_enabled(self, name: str, enabled: bool) -> bool:
        config = self.get_config(name)
        if config is None:
            return False
        config.enabled = bool(enabled)
        self.upsert(config)
        return True

    # --- 测试辅助：确认存储内无明文 ---
    def raw_row(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._rows.get(name)) if name in self._rows else None


__all__ = ["ProviderConfigStore", "InMemoryProviderConfigStore"]
