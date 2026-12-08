"""P2.10-01 LLM Provider 配置与密钥安全。

- ``LLMProviderConfig``：provider 的完整配置（名称/类型/base_url/模型/超时/最大 token/
  温度/重试上限/结构化格式/成本单价/单次成本上限/启用状态/**API Key**）。
  **模型名与 endpoint 全由配置提供，代码不写死任何供应商默认值**。
- **API Key 安全**：内存中用 ``SecretStr``（``repr`` 不显示）；``to_safe_dict`` 只输出掩码；
  提供 ``encrypt_api_key`` / ``decrypt_api_key`` 复用既有 ``app.core.crypto``（Fernet）加密落库。
- ``config_from_settings`` / ``configs_from_settings``：从 ``app.core.config.Settings`` 装配，
  环境变量驱动、无硬编码模型/端点。
- ``validate_for_use(production=...)``：生产非 Mock 缺 Key -> ``LLMConfigError``（fail-closed）；生产禁 Mock。
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.ai.errors import LLMConfigError
from app.ai.types import ResponseFormat

#: 支持的 provider 类型（OpenAI-compatible 家族 + Mock）。
ALLOWED_PROVIDER_TYPES = (
    "openai_compatible",  # 任意 OpenAI /chat/completions 兼容端点
    "deepseek",           # DeepSeek（OpenAI 兼容，独立类型便于审计/统计）
    "custom",             # 自定义 endpoint（同为 OpenAI 兼容，语义区分）
    "mock",               # 离线确定性 Mock（无网络/无凭证）
)


def mask_secret(value: str | None) -> str:
    """把密钥掩码为 ``***<末4位>``；空值返回 ``***``。**绝不返回完整明文**。"""
    if not value:
        return "***"
    if len(value) <= 4:
        return "***"
    return "***" + value[-4:]


class LLMProviderConfig(BaseModel):
    """单个 LLM Provider 的配置（配置化，不写死模型/端点）。"""

    model_config = ConfigDict(extra="forbid")

    name: str = "default"
    provider_type: str = "openai_compatible"
    base_url: str | None = None
    model: str | None = None
    # 明文仅在内存使用；repr=False + SecretStr 双重防泄漏
    api_key: SecretStr | None = Field(default=None, repr=False)
    timeout_seconds: float = 30.0
    max_tokens: int = 1024
    temperature: float = 0.2
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5
    response_format: ResponseFormat = ResponseFormat.TEXT
    enabled: bool = True
    # 成本估算单价（美元 / 1K tokens）；默认 0 表示不计费，由配置显式给出。
    input_cost_per_1k_usd: float = 0.0
    output_cost_per_1k_usd: float = 0.0
    # 单次请求成本上限（美元）；None=不限。
    max_cost_usd_per_request: float | None = None
    # 供应商特有参数（透传；如 api_version 等），默认空。
    extras: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate(self) -> "LLMProviderConfig":
        if self.provider_type not in ALLOWED_PROVIDER_TYPES:
            raise ValueError(
                f"provider_type 非法：{self.provider_type!r}（允许 {ALLOWED_PROVIDER_TYPES}）"
            )
        if self.provider_type != "mock":
            if not (self.base_url or "").strip():
                raise ValueError("非 mock provider 必须配置 base_url（endpoint 由配置提供，不写死）")
            if not (self.model or "").strip():
                raise ValueError("非 mock provider 必须配置 model（模型名由配置提供，不写死）")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须为正")
        if self.max_tokens <= 0:
            raise ValueError("max_tokens 必须为正")
        if not (0.0 <= self.temperature <= 2.0):
            raise ValueError("temperature 必须在 [0, 2]")
        if self.max_retries < 0:
            raise ValueError("max_retries 不能为负")
        if self.retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds 不能为负")
        if self.input_cost_per_1k_usd < 0 or self.output_cost_per_1k_usd < 0:
            raise ValueError("成本单价不能为负")
        return self

    # --- 密钥相关 ---
    @property
    def requires_api_key(self) -> bool:
        return self.provider_type != "mock"

    @property
    def api_key_value(self) -> str | None:
        """取明文（仅内部调用传输层时使用，切勿记录/外传）。"""
        return self.api_key.get_secret_value() if self.api_key is not None else None

    def has_api_key(self) -> bool:
        return bool(self.api_key_value)

    def masked_api_key(self) -> str:
        return mask_secret(self.api_key_value)

    def validate_for_use(self, *, production: bool = False) -> None:
        """调用前校验：生产非 Mock 缺 Key -> fail-closed；生产禁止 Mock。"""
        if production and self.provider_type == "mock":
            raise LLMConfigError(
                f"生产环境禁止使用 Mock provider（'{self.name}'）；请配置真实 provider",
                provider=self.name,
                code="mock_forbidden_in_production",
            )
        if self.requires_api_key and not self.has_api_key():
            raise LLMConfigError(
                f"provider '{self.name}' 缺少 API Key（生产/调用 fail-closed）",
                provider=self.name,
                code="missing_api_key",
            )

    def to_safe_dict(self) -> dict[str, Any]:
        """安全视图：只写掩码，绝不含明文 API Key。"""
        return {
            "name": self.name,
            "provider_type": self.provider_type,
            "base_url": self.base_url,
            "model": self.model,
            "enabled": self.enabled,
            "timeout_seconds": self.timeout_seconds,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "max_retries": self.max_retries,
            "response_format": self.response_format.value,
            "has_api_key": self.has_api_key(),
            "api_key_masked": self.masked_api_key(),
            "input_cost_per_1k_usd": self.input_cost_per_1k_usd,
            "output_cost_per_1k_usd": self.output_cost_per_1k_usd,
            "max_cost_usd_per_request": self.max_cost_usd_per_request,
        }


# --- API Key 加解密（复用既有 Fernet 加密；密文落库、明文仅内存）---
def encrypt_api_key(plaintext: str) -> str:
    """明文 API Key -> Fernet 密文（用于加密存储）。"""
    from app.core.crypto import encrypt

    return encrypt(plaintext)


def decrypt_api_key(token: str) -> str:
    """Fernet 密文 -> 明文 API Key（仅内部使用）。"""
    from app.core.crypto import decrypt

    return decrypt(token)


def _secret(value: str | None) -> SecretStr | None:
    return SecretStr(value) if value else None


def config_from_settings(settings: Any | None = None) -> LLMProviderConfig:
    """从全局 Settings 装配单个默认 provider（环境变量驱动）。"""
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    return LLMProviderConfig(
        name=getattr(settings, "llm_default_provider_name", "default"),
        provider_type=getattr(settings, "llm_provider_type", "mock"),
        base_url=getattr(settings, "llm_base_url", None),
        model=getattr(settings, "llm_model", None),
        api_key=_secret(getattr(settings, "llm_api_key", None)),
        timeout_seconds=getattr(settings, "llm_timeout_seconds", 30.0),
        max_tokens=getattr(settings, "llm_max_tokens", 1024),
        temperature=getattr(settings, "llm_temperature", 0.2),
        max_retries=getattr(settings, "llm_max_retries", 2),
        retry_backoff_seconds=getattr(settings, "llm_retry_backoff_seconds", 0.5),
        response_format=ResponseFormat(getattr(settings, "llm_response_format", "text") or "text"),
        input_cost_per_1k_usd=getattr(settings, "llm_input_cost_per_1k_usd", 0.0),
        output_cost_per_1k_usd=getattr(settings, "llm_output_cost_per_1k_usd", 0.0),
        max_cost_usd_per_request=getattr(settings, "llm_max_cost_usd_per_request", None),
    )


def configs_from_settings(settings: Any | None = None) -> list[LLMProviderConfig]:
    """装配全部 provider 配置。

    - 若提供 ``LLM_PROVIDERS``（JSON 数组），逐项构造（模型/端点/参数全配置化）；
    - 否则退化为单个默认 provider（``config_from_settings``）。
    """
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    raw = getattr(settings, "llm_providers", None)
    if not raw or not str(raw).strip():
        return [config_from_settings(settings)]
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise LLMConfigError("LLM_PROVIDERS 不是合法 JSON", code="invalid_providers_json") from exc
    if not isinstance(parsed, list) or not parsed:
        raise LLMConfigError("LLM_PROVIDERS 必须是非空 JSON 数组", code="invalid_providers_json")
    configs: list[LLMProviderConfig] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise LLMConfigError("LLM_PROVIDERS 每项必须是对象", code="invalid_providers_json")
        data = dict(item)
        # 支持 api_key_env 间接引用（推荐）：从环境读取明文，避免明文写进配置串
        api_key_env = data.pop("api_key_env", None)
        if api_key_env and not data.get("api_key"):
            import os

            env_value = os.environ.get(str(api_key_env))
            if env_value:
                data["api_key"] = env_value
        configs.append(LLMProviderConfig(**data))
    return configs


__all__ = [
    "ALLOWED_PROVIDER_TYPES",
    "LLMProviderConfig",
    "mask_secret",
    "encrypt_api_key",
    "decrypt_api_key",
    "config_from_settings",
    "configs_from_settings",
]
