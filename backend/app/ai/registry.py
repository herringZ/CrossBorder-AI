"""P2.10-01 Provider 注册表与进程级运行时。

- ``ProviderRegistry``：按配置构建/持有 provider，支持按名称获取、列出（掩码视图）、
  **启用/禁用切换**；全局 AI 开关（``llm_enabled``）与生产约束在 ``get`` 时 fail-closed。
- ``get_provider_registry`` / ``get_usage_ledger``：进程级单例（懒加载，Settings 驱动）。
- ``reset_ai_runtime``：测试用重置。

安全/边界：
- 生产环境禁止 Mock（``LLMConfigError``）；非 Mock 缺 API Key -> 不可用（``LLMUnavailableError``）。
- 列出的 provider 视图不含明文密钥（``to_safe_dict``）。
"""
from __future__ import annotations

import threading
from typing import Any

from app.ai.config import LLMProviderConfig, configs_from_settings
from app.ai.errors import LLMConfigError, LLMUnavailableError
from app.ai.providers.base import LLMProvider
from app.ai.providers.factory import LLMProviderFactory
from app.ai.usage import UsageLedger

_lock = threading.Lock()
_provider_registry: "ProviderRegistry | None" = None
_usage_ledger: UsageLedger | None = None


class ProviderRegistry:
    """provider 注册表。"""

    def __init__(
        self,
        configs: list[LLMProviderConfig],
        *,
        factory: LLMProviderFactory | None = None,
        production: bool = False,
        global_enabled: bool = True,
        default_name: str | None = None,
    ) -> None:
        self._factory = factory or LLMProviderFactory()
        self._production = production
        self._global_enabled = global_enabled
        self._providers: dict[str, LLMProvider] = {}
        self._default_name: str | None = default_name
        for config in configs:
            self.register(config)
        if self._default_name is None and configs:
            self._default_name = configs[0].name

    # --- 注册/获取 ---
    def register(self, config: LLMProviderConfig, *, replace: bool = True) -> LLMProvider:
        # 构造期宽松（不在启动时因缺密钥崩溃）；生产约束在 get() 时 fail-closed。
        provider = self._factory.create(config, production=False)
        if not replace and config.name in self._providers:
            raise LLMConfigError(f"provider 已存在：{config.name}", code="duplicate_provider")
        self._providers[config.name] = provider
        return provider

    @property
    def default_name(self) -> str | None:
        return self._default_name

    def names(self) -> list[str]:
        return list(self._providers.keys())

    def peek(self, name: str) -> LLMProvider | None:
        """按名取 provider（**不做可用性/生产门禁**；用于测试连接等诊断）。"""
        return self._providers.get(name)

    @property
    def global_enabled(self) -> bool:
        return self._global_enabled

    def set_global_enabled(self, enabled: bool) -> None:
        self._global_enabled = bool(enabled)

    def get(self, name: str | None = None) -> LLMProvider:
        """获取可用 provider；不可用/禁用 -> ``LLMUnavailableError``（fail-closed）。"""
        if not self._global_enabled:
            raise LLMUnavailableError("AI 功能未启用（llm_enabled=false）", code="disabled")
        target = name or self._default_name
        if not target or target not in self._providers:
            raise LLMUnavailableError(
                f"未找到 LLM provider：{target!r}", code="provider_not_found"
            )
        provider = self._providers[target]
        if self._production and provider.provider_type == "mock":
            raise LLMConfigError(
                f"生产环境禁止 Mock provider（{target}）", provider=target,
                code="mock_forbidden_in_production",
            )
        if not provider.is_available():
            raise LLMUnavailableError(
                f"LLM provider '{target}' 不可用（禁用或缺 API Key）",
                provider=target, code="unavailable",
            )
        return provider

    def list_providers(self) -> list[dict[str, Any]]:
        """安全视图列表（无明文密钥）。"""
        result: list[dict[str, Any]] = []
        for provider in self._providers.values():
            view = provider.config.to_safe_dict()
            view["available"] = provider.is_available()
            view["default"] = provider.name == self._default_name
            result.append(view)
        return result

    def set_enabled(self, name: str, enabled: bool) -> bool:
        """启用/禁用单个 provider；返回是否找到。"""
        provider = self._providers.get(name)
        if provider is None:
            return False
        provider.config.enabled = bool(enabled)
        return True


def get_provider_registry() -> ProviderRegistry:
    """进程级 provider 注册表（Settings 驱动；懒加载）。"""
    global _provider_registry
    with _lock:
        if _provider_registry is None:
            from app.core.config import get_settings

            settings = get_settings()
            configs = configs_from_settings(settings)
            production = (str(getattr(settings, "app_env", "")).strip().lower() in ("production", "prod"))
            default_name = getattr(settings, "llm_default_provider_name", None)
            _provider_registry = ProviderRegistry(
                configs,
                production=production,
                global_enabled=bool(getattr(settings, "llm_enabled", False)),
                default_name=default_name,
            )
        return _provider_registry


def get_usage_ledger() -> UsageLedger:
    """进程级用量台账（懒加载）。"""
    global _usage_ledger
    with _lock:
        if _usage_ledger is None:
            _usage_ledger = UsageLedger()
        return _usage_ledger


def reset_ai_runtime() -> None:
    """重置进程级运行时（仅测试使用）。"""
    global _provider_registry, _usage_ledger
    with _lock:
        _provider_registry = None
        _usage_ledger = None


__all__ = [
    "ProviderRegistry",
    "get_provider_registry",
    "get_usage_ledger",
    "reset_ai_runtime",
]
