"""P2.11-04 真实 LLM Provider 联调验证框架（validation harness）。

"真实模型联调" 不是"跑一下看返回"——而是对统一 LLM 抽象层逐项验证，并产出**可审计、可区分真伪**的
结构化报告。本模块不替代单元测试，而是把 P2.11-04 要求的验证矩阵编码为可重复执行的检查，并显式标注
每条用例的**权威来源**：

- ``REAL``          —— 真实上游 LLM 调用（需要真实 API Key + 网络；无则 NOT_VERIFIED）。
- ``FAKE_TRANSPORT``—— 脚本化 ``ScriptedTransport`` 注入的**假传输**（验证协议/重试/解析/错误分类，不产生真实推理）。
- ``MOCK``          —— 离线确定性 ``MockProvider``（无网络/无凭证，仅验证调用链）。
- ``LOCAL``         —— 纯本地计算/护栏（成本估算、输入上限、组织额度、日志脱敏等），不涉及网络。

覆盖矩阵（对应任务验收项）：
连接 / 简单对话 / JSON 结构化 / 商品订单库存分析 / 业务统计摘要 / usage 获取 / 成本估算 /
超时 / 401-403 / 429 / 服务异常(5xx) / 非法 JSON / 超长输入 / 重试 / 降级 / 日志脱敏 / 组织额度。

关键设计：
- **导入不触网**：``HttpxTransport`` 惰性 ``import httpx``，本模块本身不发起任何网络请求。
- **本地镜像标注**：业务分析与统计摘要用例使用**本地镜像**指标快照，``data_source="local_mirror"``，
  对应 L-ISMOCK（同步数据来源可追溯，不与真实平台直连混淆）。
- **指标只来自后端**：复用 ``app.analytics.insight.build_ai_insight`` 的防编造护栏（数字必须能在
  metrics 中核对），LLM 只「解释/建议」，绝不产生指标。
- **无 Key/网络 → NOT_VERIFIED**：``run_real_validation`` 在缺 Key 时直接返回 NOT_VERIFIED 报告，
  不发请求、不伪造 PASS。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable

from app.ai.client import LLMClient
from app.ai.config import LLMProviderConfig
from app.ai.cost import CostEstimator
from app.ai.errors import (
    LLMAuthenticationError,
    LLMBudgetExceededError,
    LLMInputTooLargeError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUpstreamError,
)
from app.ai.providers.factory import LLMProviderFactory
from app.ai.providers.mock import MockProvider
from app.ai.providers.openai_compatible import OpenAICompatibleProvider
from app.ai.transport import (
    HttpTransportResponse,
    TransportTimeout,
)
from app.ai.types import (
    ChatCompletionRequest,
    ChatMessage,
    ChatRole,
    LLMUsage,
    ResponseFormat,
)
from app.ai.usage import UsageLedger
from app.analytics.insight import build_ai_insight
from app.analytics.schema import Finding, Severity

logger = logging.getLogger(__name__)

#: 离线脚本化传输使用的假 Key（非真实凭证；仅用于验证 Authorization 头/脱敏路径）。
FAKE_API_KEY = "sk-P2.11-offline-fakedo-notuse-0000"


# ---------------------------------------------------------------------------
# 结果模型
# ---------------------------------------------------------------------------
class Authority(str, Enum):
    """用例证据的权威来源（真伪区分）。"""

    REAL = "real"                      # 真实上游调用
    FAKE_TRANSPORT = "fake_transport"  # 脚本化假传输
    MOCK = "mock"                      # 离线确定性 Mock
    LOCAL = "local"                    # 纯本地计算/护栏


class CaseStatus(str, Enum):
    """单条用例状态。"""

    PASS = "pass"
    FAIL = "fail"
    NOT_VERIFIED = "not_verified"
    SKIP = "skip"
    ERROR = "error"


@dataclass
class ValidationCase:
    """一条验证用例结果。"""

    name: str
    category: str
    authority: str
    status: str
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "authority": self.authority,
            "status": self.status,
            "detail": self.detail,
            "evidence": self.evidence,
        }


@dataclass
class ValidationReport:
    """一次验证运行的汇总报告。"""

    provider_name: str
    provider_type: str
    authority: str
    real_llm_status: str  # VERIFIED | PARTIAL | NOT_VERIFIED | FAILED
    data_source: str
    cases: list[ValidationCase]
    generated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    limitations: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in CaseStatus}
        for c in self.cases:
            out[c.status] = out.get(c.status, 0) + 1
        out["total"] = len(self.cases)
        return out

    def all_inference_passed(self) -> bool:
        """所有"应通过"的用例是否通过（无 FAIL/ERROR）。"""
        return not any(c.status in (CaseStatus.FAIL.value, CaseStatus.ERROR.value) for c in self.cases)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "provider_type": self.provider_type,
            "authority": self.authority,
            "real_llm_status": self.real_llm_status,
            "data_source": self.data_source,
            "generated_at": self.generated_at,
            "counts": self.counts(),
            "cases": [c.to_dict() for c in self.cases],
            "limitations": self.limitations,
        }


# ---------------------------------------------------------------------------
# 脚本化传输 & 响应构造（离线，不触网）
# ---------------------------------------------------------------------------
class ScriptedTransport:
    """实现 ``HttpTransport`` 协议的脚本化传输。

    ``handler(payload, call_index)`` 返回 ``HttpTransportResponse`` 或直接抛异常（如
    ``TransportTimeout``）。用于离线复现成功/超时/401/403/429/5xx/非法 JSON/重试等路径。
    """

    def __init__(self, handler: Callable[[dict[str, Any], int], Any]) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def post_json(self, url, headers, payload, timeout):  # noqa: ANN001 - 协议签名
        idx = len(self.calls)
        self.calls.append(
            {"url": url, "headers": dict(headers), "payload": payload, "timeout": timeout}
        )
        return self._handler(payload, idx)


def _http_ok(content: str, *, model: str = "fake-model", usage: dict | None = None) -> HttpTransportResponse:
    """构造一个 200 的 OpenAI Chat Completions 响应体。"""
    body = {
        "id": "chatcmpl-p211-fake",
        "model": model,
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": usage
        or {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }
    return HttpTransportResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=json.dumps(body, ensure_ascii=False),
    )


def _inference_handler(payload: dict[str, Any], _idx: int) -> HttpTransportResponse:
    """假传输的通用推理响应：JSON 模式返回合法结构化叙述（无数字，规避编造护栏）。"""
    fmt = (payload.get("response_format") or {}).get("type")
    if fmt == "json_object":
        return _http_ok(
            json.dumps(
                {
                    "summary": "商品与订单整体平稳，库存存在低库存项需关注。",
                    "key_observations": ["订单以已完成状态为主。", "存在低库存商品。"],
                    "risks": ["低库存可能影响履约节奏。"],
                    "recommendations": ["优先补货低库存商品。"],
                },
                ensure_ascii=False,
            )
        )
    return _http_ok("你好，我是离线脚本化假传输返回的助手示例。")


# ---------------------------------------------------------------------------
# 本地镜像业务数据（固定快照；data_source=local_mirror）
# ---------------------------------------------------------------------------
def build_local_mirror_metrics() -> dict[str, Any]:
    """固定的**本地镜像**业务指标快照（商品/订单/库存/同步聚合）。

    说明：这是用于验证 LLM"只解释不产生指标"的确定性样例；真实运行时指标来自
    ``BusinessStatsService``（本地镜像聚合）。数据来源统一标注 ``data_source=local_mirror``。
    """
    return {
        "products": {"total": 128, "active": 120, "soft_deleted": 8},
        "skus": {"total": 356},
        "orders": {
            "total": 42,
            "status_distribution": {"COMPLETED": 30, "PENDING": 12},
            "amount_by_currency": [
                {"currency": "TWD", "order_count": 40, "total_amount": 12800.0}
            ],
        },
        "inventory": {
            "low_stock_count": 5,
            "evaluated_count": 120,
            "no_threshold_count": 4,
            "no_available_count": 3,
        },
        "sync": {
            "total_jobs": 18,
            "failure_count": 1,
            "last_success_at": "2026-12-08T06:00:00+00:00",
        },
    }


def local_mirror_findings() -> list[Finding]:
    """本地镜像数据的确定性规则结论（非 LLM）。"""
    return [
        Finding(
            code="inventory.low_stock",
            severity=Severity.WARNING,
            title="存在低库存商品",
            detail="有 5 个商品低于库存阈值，需关注补货。",
            metric_refs=["inventory.low_stock_count"],
            recommended_action="优先补货低库存商品。",
        )
    ]


def build_business_backend_summary(metrics: dict[str, Any]) -> str:
    """基于本地镜像指标生成确定性业务统计摘要（权威、可复核，非 LLM 叙述）。"""
    p = metrics["products"]
    o = metrics["orders"]
    inv = metrics["inventory"]
    skus = metrics["skus"]
    sync = metrics["sync"]
    status = "，".join(f"{k}={v}" for k, v in o["status_distribution"].items()) or "无"
    amounts = "；".join(
        f"{a['currency']} 订单 {a['order_count']} 笔、金额 {a['total_amount']}"
        for a in o["amount_by_currency"]
    ) or "暂无订单金额数据"
    return (
        f"商品：总数 {p['total']}，在架 {p['active']}，软删除 {p['soft_deleted']}；SKU {skus['total']}。"
        f"订单：总数 {o['total']}；状态分布 {status}。"
        f"金额（按币种隔离，绝不跨币种相加）：{amounts}。"
        f"库存：低库存 {inv['low_stock_count']}（已评估 {inv['evaluated_count']}，"
        f"无阈值 {inv['no_threshold_count']}，库存缺失 {inv['no_available_count']}）。"
        f"同步：任务 {sync['total_jobs']}，失败 {sync['failure_count']}，"
        f"最近成功 {sync['last_success_at']}。"
    )


# ---------------------------------------------------------------------------
# 请求构造
# ---------------------------------------------------------------------------
def _text_request(text: str, *, max_tokens: int | None = None) -> ChatCompletionRequest:
    return ChatCompletionRequest(
        messages=[ChatMessage(role=ChatRole.USER, content=text)], max_tokens=max_tokens
    )


def _json_request(text: str) -> ChatCompletionRequest:
    return ChatCompletionRequest(
        messages=[ChatMessage(role=ChatRole.USER, content=text)],
        response_format=ResponseFormat.JSON_OBJECT,
    )


def _openai_provider(
    *,
    api_key: str | None,
    transport=None,  # noqa: ANN001
    max_retries: int = 0,
    base_url: str = "https://fake.invalid/v1",
    model: str = "fake-model",
    timeout_seconds: float = 5.0,
    **overrides: Any,
) -> OpenAICompatibleProvider:
    from pydantic import SecretStr

    cfg = LLMProviderConfig(
        name="offline-fake",
        provider_type="openai_compatible",
        base_url=base_url,
        model=model,
        api_key=SecretStr(api_key) if api_key else None,
        max_retries=max_retries,
        retry_backoff_seconds=0.0,
        timeout_seconds=timeout_seconds,
        **overrides,
    )
    return OpenAICompatibleProvider(cfg, transport=transport)


def _case(name: str, category: str, authority: str, status: CaseStatus, detail: str = "", **evidence: Any) -> ValidationCase:
    return ValidationCase(name, category, authority, status.value, detail, evidence)


# ---------------------------------------------------------------------------
# 推理类用例（连接 / 对话 / 结构化 / 业务分析 / 业务统计摘要 / usage / 成本）
# ---------------------------------------------------------------------------
def run_inference_cases(
    client: LLMClient,
    *,
    authority: str,
    organization_id: int,
) -> list[ValidationCase]:
    """对给定客户端执行推理类用例。authority 决定证据真伪标签（REAL/FAKE_TRANSPORT/MOCK）。"""
    cases: list[ValidationCase] = []
    provider = client.provider

    # 1) 连接
    try:
        conn = provider.test_connection()
        ok = bool(conn.get("ok"))
        cases.append(
            _case(
                "connection", "connectivity", authority,
                CaseStatus.PASS if ok else CaseStatus.FAIL,
                f"test_connection ok={conn.get('ok')} error_code={conn.get('error_code')} mock={conn.get('mock')}",
                ok=conn.get("ok"), error_code=conn.get("error_code"), mock=conn.get("mock"),
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("connection", "connectivity", authority, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 2) 简单对话
    try:
        resp = client.chat(_text_request("你好，请用一句话介绍你自己。"), organization_id=organization_id)
        ok = bool(resp.content)
        cases.append(
            _case(
                "simple_chat", "inference", authority,
                CaseStatus.PASS if ok else CaseStatus.FAIL,
                f"content_len={len(resp.content or '')} model={resp.model}",
                content_len=len(resp.content or ""), model=resp.model,
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("simple_chat", "inference", authority, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 3) JSON 结构化
    try:
        resp = client.chat(
            _json_request('请只输出 JSON：{"ok": true, "note": "示例"}'),
            organization_id=organization_id,
        )
        ok = isinstance(resp.structured, dict)
        cases.append(
            _case(
                "structured_json", "inference", authority,
                CaseStatus.PASS if ok else CaseStatus.FAIL,
                "structured 已解析为对象" if ok else "structured 非对象",
                structured_type=type(resp.structured).__name__,
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("structured_json", "inference", authority, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 4) 商品订单库存分析（结构化；本地镜像指标；复用防编造护栏）
    metrics = build_local_mirror_metrics()
    findings = local_mirror_findings()
    try:
        insight, warnings, limitations = build_ai_insight(
            client, analysis_type="product", metrics=metrics, findings=findings,
            organization_id=organization_id,
        )
        ok = insight is not None and bool(insight.summary)
        cases.append(
            _case(
                "business_analysis_local_mirror", "business_analysis", authority,
                CaseStatus.PASS if ok else CaseStatus.FAIL,
                "结构化业务分析(商品/订单/库存)已生成" if ok else "结构化业务分析未生成",
                data_source="local_mirror",
                verified=(insight.verified if insight else None),
                guard=(insight.guard if insight else None),
                is_mock=(insight.is_mock if insight else None),
                warnings=warnings,
                limitations=limitations,
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(
            _case("business_analysis_local_mirror", "business_analysis", authority, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}", data_source="local_mirror")
        )

    # 5) 业务统计摘要（确定性摘要 + LLM 结构化摘要）
    try:
        backend_summary = build_business_backend_summary(metrics)
        resp = client.chat(
            _json_request(
                "请基于以下本地镜像指标给出 JSON 摘要（仅解释，不新增数字）："
                + json.dumps(metrics, ensure_ascii=False)
            ),
            organization_id=organization_id,
        )
        ok = bool(backend_summary) and isinstance(resp.structured, dict)
        cases.append(
            _case(
                "business_stats_summary_local_mirror", "business_summary", authority,
                CaseStatus.PASS if ok else CaseStatus.FAIL,
                "业务统计摘要(确定性+LLM结构化)已生成" if ok else "业务统计摘要未通过",
                data_source="local_mirror",
                backend_summary_len=len(backend_summary),
                structured=isinstance(resp.structured, dict),
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(
            _case("business_stats_summary_local_mirror", "business_summary", authority, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}", data_source="local_mirror")
        )

    # 6) usage 获取（LLM 返回 usage 且按组织记录）
    try:
        summary = client.ledger.summary(organization_id)
        ok = summary.get("calls", 0) >= 4 and summary.get("total_tokens", 0) > 0
        cases.append(
            _case(
                "usage_capture", "usage", authority,
                CaseStatus.PASS if ok else CaseStatus.FAIL,
                f"calls={summary.get('calls')} total_tokens={summary.get('total_tokens')} cost_usd={summary.get('cost_usd')}",
                calls=summary.get("calls"), total_tokens=summary.get("total_tokens"),
                cost_usd=summary.get("cost_usd"),
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("usage_capture", "usage", authority, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 7) 成本估算（本地计算，按配置单价）
    cfg = client.config
    usage = LLMUsage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500)
    expected = round(
        1000 / 1000.0 * cfg.input_cost_per_1k_usd + 500 / 1000.0 * cfg.output_cost_per_1k_usd, 8
    )
    got = CostEstimator.estimate(usage, cfg.input_cost_per_1k_usd, cfg.output_cost_per_1k_usd)
    ok = abs(got - expected) <= 1e-12
    cases.append(
        _case(
            "cost_estimate", "cost", Authority.LOCAL.value,
            CaseStatus.PASS if ok else CaseStatus.FAIL,
            f"estimate={got} expected={expected}",
            estimate_usd=got, expected_usd=expected,
            input_cost_per_1k_usd=cfg.input_cost_per_1k_usd,
            output_cost_per_1k_usd=cfg.output_cost_per_1k_usd,
        )
    )
    return cases


# ---------------------------------------------------------------------------
# 本地护栏用例（超长输入 / 组织额度）——无网络
# ---------------------------------------------------------------------------
def run_guardrail_cases(*, organization_id: int = 1) -> list[ValidationCase]:
    """纯本地护栏：输入上限（超长拒绝）与组织成本额度（超额拒绝），不发起上游调用。"""
    from app.core.config import get_settings

    cases: list[ValidationCase] = []

    # 超长输入：构造超过 llm_max_input_chars 的 prompt -> 预检拒绝（provider 不被调用）
    max_chars = int(getattr(get_settings(), "llm_max_input_chars", 0) or 0)
    provider = MockProvider(LLMProviderConfig(name="mock-guard", provider_type="mock"))
    client = LLMClient(provider, organization_id=organization_id)
    if max_chars <= 0:
        cases.append(_case("overlong_input", "guardrail", Authority.LOCAL.value, CaseStatus.SKIP, "llm_max_input_chars 未启用上限"))
    else:
        try:
            client.chat(_text_request("x" * (max_chars + 5)), organization_id=organization_id)
            cases.append(_case("overlong_input", "guardrail", Authority.LOCAL.value, CaseStatus.FAIL, "超长输入未被拒绝"))
        except LLMInputTooLargeError as exc:
            cases.append(
                _case(
                    "overlong_input", "guardrail", Authority.LOCAL.value, CaseStatus.PASS,
                    f"超长输入被拒绝 code={exc.code}，provider 调用 0 次",
                    max_input_chars=max_chars, provider_calls=len(provider.calls),
                )
            )
        except Exception as exc:  # noqa: BLE001
            cases.append(_case("overlong_input", "guardrail", Authority.LOCAL.value, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 组织额度：极小组织上限 + 高单价 -> 预检 worst-case 超限 -> 拒绝
    high = LLMProviderConfig(
        name="mock-quota", provider_type="mock",
        max_tokens=1000, input_cost_per_1k_usd=10.0, output_cost_per_1k_usd=10.0,
    )
    quota_client = LLMClient(MockProvider(high), organization_id=organization_id, max_cost_usd_per_org=1e-9)
    try:
        quota_client.chat(_text_request("hello"), organization_id=organization_id)
        cases.append(_case("org_quota", "guardrail", Authority.LOCAL.value, CaseStatus.FAIL, "组织额度未生效"))
    except LLMBudgetExceededError as exc:
        cases.append(
            _case(
                "org_quota", "guardrail", Authority.LOCAL.value, CaseStatus.PASS,
                f"组织累计成本超限被拒绝 code={exc.code}",
                code=exc.code,
            )
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("org_quota", "guardrail", Authority.LOCAL.value, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))
    return cases


# ---------------------------------------------------------------------------
# 错误路径 & 韧性用例（仅脚本化假传输；真实上游不可安全诱导）
# ---------------------------------------------------------------------------
def run_fake_error_cases(*, api_key: str = FAKE_API_KEY) -> list[ValidationCase]:
    """超时/401-403/429/5xx/非法JSON/重试/降级/日志脱敏——均用 ScriptedTransport 复现。"""
    cases: list[ValidationCase] = []
    auth = Authority.FAKE_TRANSPORT.value

    # 超时（1 次 + 1 重试 = 2 次尝试后抛 LLMTimeoutError）
    t_timeout = ScriptedTransport(lambda p, i: (_ for _ in ()).throw(TransportTimeout("simulated")))
    prov = _openai_provider(api_key=api_key, transport=t_timeout, max_retries=1)
    try:
        prov.chat(_text_request("ping"))
        cases.append(_case("timeout", "resilience", auth, CaseStatus.FAIL, "超时未被抛出"))
    except LLMTimeoutError as exc:
        cases.append(
            _case("timeout", "resilience", auth, CaseStatus.PASS,
                  f"超时映射为 LLMTimeoutError code={exc.code}，尝试 {len(t_timeout.calls)} 次（含1次重试）",
                  attempts=len(t_timeout.calls))
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("timeout", "resilience", auth, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 401 / 403（认证失败，不重试）
    def _status_code(code: int):
        return lambda p, i: HttpTransportResponse(code, {}, json.dumps({"error": {"message": "vendor raw text SHOULD-NOT-LEAK"}}))

    auth_ok = True
    auth_ev: dict[str, Any] = {}
    for code in (401, 403):
        tr = ScriptedTransport(_status_code(code))
        prov = _openai_provider(api_key=api_key, transport=tr, max_retries=3)
        try:
            prov.chat(_text_request("ping"))
            auth_ok = False
            auth_ev[f"http_{code}"] = "no_error_raised"
        except LLMAuthenticationError as exc:
            auth_ev[f"http_{code}"] = {"code": exc.code, "attempts": len(tr.calls), "leaked": "SHOULD-NOT-LEAK" in str(exc)}
            if len(tr.calls) != 1 or "SHOULD-NOT-LEAK" in str(exc):
                auth_ok = False
        except Exception as exc:  # noqa: BLE001
            auth_ok = False
            auth_ev[f"http_{code}"] = f"{type(exc).__name__}: {exc}"
    cases.append(
        _case("auth_401_403", "resilience", auth, CaseStatus.PASS if auth_ok else CaseStatus.FAIL,
              "401/403 均映射为 authentication_error 且不重试、不回显供应商原文" if auth_ok else "认证错误处理异常",
              **auth_ev)
    )

    # 429（限流：重试后仍 429 -> LLMRateLimitError）
    t_429 = ScriptedTransport(lambda p, i: HttpTransportResponse(429, {}, "rate"))
    prov = _openai_provider(api_key=api_key, transport=t_429, max_retries=1)
    try:
        prov.chat(_text_request("ping"))
        cases.append(_case("rate_limit_429", "resilience", auth, CaseStatus.FAIL, "429 未被抛出"))
    except LLMRateLimitError as exc:
        cases.append(
            _case("rate_limit_429", "resilience", auth, CaseStatus.PASS,
                  f"429 映射为 rate_limited code={exc.code}，尝试 {len(t_429.calls)} 次", attempts=len(t_429.calls))
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("rate_limit_429", "resilience", auth, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 5xx（服务异常：重试后仍 503 -> LLMUpstreamError，body 不回显）
    t_500 = ScriptedTransport(lambda p, i: HttpTransportResponse(503, {}, json.dumps({"error": {"message": "internal SHOULD-NOT-LEAK"}})))
    prov = _openai_provider(api_key=api_key, transport=t_500, max_retries=1)
    try:
        prov.chat(_text_request("ping"))
        cases.append(_case("upstream_5xx", "resilience", auth, CaseStatus.FAIL, "5xx 未被抛出"))
    except LLMUpstreamError as exc:
        leaked = "SHOULD-NOT-LEAK" in str(exc)
        cases.append(
            _case("upstream_5xx", "resilience", auth, CaseStatus.PASS if (exc.http_status == 503 and not leaked) else CaseStatus.FAIL,
                  f"5xx 映射为 upstream_error http_status={exc.http_status}，body 未回显={not leaked}",
                  http_status=exc.http_status, leaked=leaked, attempts=len(t_500.calls))
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("upstream_5xx", "resilience", auth, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 非法 JSON（结构化模式解析失败 -> invalid_json）
    t_bad = ScriptedTransport(lambda p, i: _http_ok("{not-valid-json"))
    prov = _openai_provider(api_key=api_key, transport=t_bad, max_retries=0)
    try:
        prov.chat(_json_request("return json"))
        cases.append(_case("invalid_json", "resilience", auth, CaseStatus.FAIL, "非法 JSON 未被识别"))
    except LLMInvalidResponseError as exc:
        cases.append(_case("invalid_json", "resilience", auth, CaseStatus.PASS, f"非法 JSON 映射为 invalid_response code={exc.code}", code=exc.code))
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("invalid_json", "resilience", auth, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 重试后成功（500 -> 200）
    seq = [HttpTransportResponse(500, {}, "boom"), _http_ok("ok-after-retry")]
    t_retry = ScriptedTransport(lambda p, i: seq[min(i, len(seq) - 1)])
    prov = _openai_provider(api_key=api_key, transport=t_retry, max_retries=2)
    try:
        resp = prov.chat(_text_request("ping"))
        ok = resp.content == "ok-after-retry" and len(t_retry.calls) == 2
        cases.append(
            _case("retry_then_success", "resilience", auth, CaseStatus.PASS if ok else CaseStatus.FAIL,
                  f"首次500重试后成功，调用 {len(t_retry.calls)} 次", attempts=len(t_retry.calls), content=resp.content)
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("retry_then_success", "resilience", auth, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 降级：LLM 失败时 build_ai_insight 返回 (None, warnings, limitations)，后端指标不受影响
    failing = MockProvider(
        LLMProviderConfig(name="mock-fail", provider_type="mock"),
        raise_error=LLMUpstreamError("boom", provider="mock-fail", code="upstream_error"),
    )
    fail_client = LLMClient(failing, organization_id=1)
    metrics = build_local_mirror_metrics()
    try:
        insight, warnings, limitations = build_ai_insight(
            fail_client, analysis_type="product", metrics=metrics,
            findings=local_mirror_findings(), organization_id=1,
        )
        ok = insight is None and bool(warnings) and metrics is not None
        cases.append(
            _case("degradation_fallback", "resilience", Authority.MOCK.value, CaseStatus.PASS if ok else CaseStatus.FAIL,
                  "LLM 失败时降级为仅返回后端指标/规则结论（未使用 LLM 叙述）" if ok else "降级路径异常",
                  insight_is_none=(insight is None), warnings=warnings)
        )
    except Exception as exc:  # noqa: BLE001
        cases.append(_case("degradation_fallback", "resilience", Authority.MOCK.value, CaseStatus.ERROR, f"{type(exc).__name__}: {exc}"))

    # 日志脱敏：调用期间 API Key 明文不出现在日志中
    captured: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                captured.append(record.getMessage())
            except Exception:  # noqa: BLE001
                pass

    handler = _Capture()
    root = logging.getLogger()
    root.addHandler(handler)
    old_level = root.level
    root.setLevel(logging.DEBUG)
    try:
        prov = _openai_provider(api_key=api_key, transport=ScriptedTransport(_inference_handler))
        prov.chat(_text_request("hello redaction"))
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    redaction_ok = all(api_key not in m for m in captured)
    cases.append(
        _case("log_redaction", "security", auth, CaseStatus.PASS if redaction_ok else CaseStatus.FAIL,
              "调用日志中未出现 API Key 明文" if redaction_ok else "日志中出现 API Key 明文",
              log_lines=len(captured), api_key_leaked=(not redaction_ok))
    )
    return cases


# ---------------------------------------------------------------------------
# 高层入口
# ---------------------------------------------------------------------------
def run_mock_validation(*, organization_id: int = 1) -> ValidationReport:
    """离线 MockProvider 验证（无网络/无凭证）：验证调用链，权威来源标注 MOCK。"""
    provider = MockProvider(
        LLMProviderConfig(name="mock", provider_type="mock", max_tokens=256),
        json_response={
            "summary": "商品与订单整体平稳，库存存在低库存项。",
            "key_observations": ["订单以已完成状态为主。"],
            "risks": [],
            "recommendations": ["关注低库存商品。"],
        },
    )
    client = LLMClient(provider, usage_ledger=UsageLedger(), organization_id=organization_id)
    cases = run_inference_cases(client, authority=Authority.MOCK.value, organization_id=organization_id)
    return ValidationReport(
        provider_name="mock",
        provider_type="mock",
        authority=Authority.MOCK.value,
        real_llm_status="NOT_VERIFIED",
        data_source="local_mirror",
        cases=cases,
        limitations=[
            "MockProvider 为离线确定性实现（无网络/无凭证）；仅验证调用链与解析，不代表真实模型行为。",
            "真实模型联调 = NOT VERIFIED（未发生真实上游调用）。",
        ],
    )


def run_offline_validation(*, organization_id: int = 1) -> ValidationReport:
    """完整离线验证矩阵：脚本化假传输覆盖成功/错误/韧性 + 本地护栏。权威来源标注 FAKE_TRANSPORT/LOCAL。

    这是"代码 + FakeTransport 测试"的核心：无真实 Key/网络也能完整验证协议、重试、错误分类、护栏、
    降级与脱敏，并**如实标注**为假传输结果（不冒充真实联调）。
    """
    client = LLMClient(
        _openai_provider(api_key=FAKE_API_KEY, transport=ScriptedTransport(_inference_handler)),
        usage_ledger=UsageLedger(),
        organization_id=organization_id,
    )
    cases: list[ValidationCase] = []
    cases += run_inference_cases(client, authority=Authority.FAKE_TRANSPORT.value, organization_id=organization_id)
    cases += run_guardrail_cases(organization_id=organization_id)
    cases += run_fake_error_cases(api_key=FAKE_API_KEY)
    return ValidationReport(
        provider_name="offline-fake",
        provider_type="openai_compatible",
        authority=Authority.FAKE_TRANSPORT.value,
        real_llm_status="NOT_VERIFIED",
        data_source="local_mirror",
        cases=cases,
        limitations=[
            "本报告全部使用 ScriptedTransport/MockProvider：验证协议/重试/错误分类/护栏/降级/脱敏，非真实上游推理。",
            "真实模型联调（真实 DeepSeek/OpenAI 调用）= NOT VERIFIED；需真实 API Key + 网络。",
            "业务分析/统计摘要使用本地镜像快照（data_source=local_mirror），非真实平台直连数据。",
        ],
    )


def _derive_real_status(cases: list[ValidationCase]) -> str:
    real = [c for c in cases if c.authority == Authority.REAL.value]
    if not real:
        return "NOT_VERIFIED"
    if any(c.status in (CaseStatus.FAIL.value, CaseStatus.ERROR.value) for c in real):
        return "FAILED"
    if all(c.status in (CaseStatus.NOT_VERIFIED.value, CaseStatus.SKIP.value) for c in real):
        return "NOT_VERIFIED"
    if any(c.status in (CaseStatus.NOT_VERIFIED.value, CaseStatus.SKIP.value) for c in real):
        return "PARTIAL"
    return "VERIFIED"


_ERROR_CASES_NOT_INDUCIBLE = (
    "timeout", "auth_401_403", "rate_limit_429", "upstream_5xx", "invalid_json", "retry_then_success",
)


def run_real_validation(
    config: LLMProviderConfig,
    *,
    transport=None,  # noqa: ANN001 - 测试可注入假传输，生产为 None(真实 HttpxTransport)
    organization_id: int = 1,
) -> ValidationReport:
    """真实 Provider 验证。

    - 缺 API Key（或 provider 禁用）→ 直接返回 NOT_VERIFIED 报告，**不发起任何网络请求**（不伪造）。
    - 具备 Key（或测试注入 transport）→ 运行推理类 + 本地护栏用例，权威来源标注 REAL；
      超时/401/429/5xx/重试等**无法在真实上游安全诱导**，标注 NOT_VERIFIED（说明可另行按需注入）。
    """
    limitations = [
        "真实上游的错误诱导（强制超时/429/5xx）不在生产端点执行；如需可用脚本化 transport 复现（见 run_fake_error_cases）。",
        "业务分析/统计摘要使用本地镜像快照（data_source=local_mirror），真实平台数据核验另见同步任务。",
    ]

    if not config.enabled:
        return ValidationReport(
            provider_name=config.name, provider_type=config.provider_type,
            authority=Authority.REAL.value, real_llm_status="NOT_VERIFIED",
            data_source="local_mirror",
            cases=[_case("provider_enabled", "provider", Authority.REAL.value, CaseStatus.NOT_VERIFIED, "provider 已禁用，未发起真实调用")],
            limitations=["provider 已禁用；真实模型联调 = NOT VERIFIED。"] + limitations,
        )

    if config.requires_api_key and not config.has_api_key():
        cases = [
            _case("real_llm_call", "provider", Authority.REAL.value, CaseStatus.NOT_VERIFIED,
                  "无 API Key / 未配置真实凭证：真实模型联调 = NOT VERIFIED（不发起请求、不伪造 PASS）。")
        ]
        cases += run_guardrail_cases(organization_id=organization_id)  # 本地护栏仍可验证
        return ValidationReport(
            provider_name=config.name, provider_type=config.provider_type,
            authority=Authority.REAL.value, real_llm_status="NOT_VERIFIED",
            data_source="local_mirror", cases=cases,
            limitations=["无真实 API Key：真实模型联调 = NOT VERIFIED。"] + limitations,
        )

    provider = OpenAICompatibleProvider(config, transport=transport)
    client = LLMClient(provider, usage_ledger=UsageLedger(), organization_id=organization_id)
    cases = run_inference_cases(client, authority=Authority.REAL.value, organization_id=organization_id)
    cases += run_guardrail_cases(organization_id=organization_id)
    for name in _ERROR_CASES_NOT_INDUCIBLE:
        cases.append(
            _case(f"real_{name}", "resilience", Authority.REAL.value, CaseStatus.NOT_VERIFIED,
                  "真实上游不可安全诱导该错误；已由 ScriptedTransport 离线覆盖（见 run_fake_error_cases）。")
        )
    return ValidationReport(
        provider_name=config.name, provider_type=config.provider_type,
        authority=Authority.REAL.value, real_llm_status=_derive_real_status(cases),
        data_source="local_mirror", cases=cases, limitations=limitations,
    )


__all__ = [
    "Authority",
    "CaseStatus",
    "ValidationCase",
    "ValidationReport",
    "ScriptedTransport",
    "FAKE_API_KEY",
    "build_local_mirror_metrics",
    "local_mirror_findings",
    "build_business_backend_summary",
    "run_inference_cases",
    "run_guardrail_cases",
    "run_fake_error_cases",
    "run_mock_validation",
    "run_offline_validation",
    "run_real_validation",
]
