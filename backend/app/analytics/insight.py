"""P2.10-02/03/04/05 LLM 洞察构建（只「理解/解释/建议」，绝不产生指标）。

设计要点（团队强制）：

- **指标由后端提供**：本模块只把已聚合的 ``metrics`` + 规则 ``findings`` 交给 LLM，
  要求其**只能解释与建议、不得编造或推算任何数字**；绝不塞全表。
- **结构隔离**：LLM 输出写入 ``ai_insight``，与 ``metrics`` 严格分离，永不并入指标。
- **防编造护栏（metric guard）**：从 LLM 叙述中抽取数字，核对是否都能在给定 metrics
  中找到；出现无法核对的数字即标记 ``verified=False`` 并列入 ``fabricated_numbers`` 告警，
  绝不静默接受。
- **降级安全**：LLM 不可用/调用失败/结构非法时，返回 ``None`` + 安全告警，指标与规则结论
  仍完整返回；真实模型联调标注 NOT VERIFIED。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from app.ai.client import LLMClient
from app.ai.errors import LLMError
from app.ai.types import ChatCompletionRequest, ChatMessage, ChatRole, ResponseFormat
from app.analytics.schema import AIInsight, AIInsightPayload, Finding

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")

SYSTEM_PROMPT = (
    "你是跨境电商运营分析助手。规则（必须严格遵守）：\n"
    "1) 你只能基于用户提供的后端聚合指标进行解释、归因与给出建议，"
    "严禁编造、推测或自行计算任何新的数字/比例/金额。\n"
    "2) 只能引用输入中真实出现的数字；如果某指标为 null 或缺失，明确说“数据缺失/未知”，"
    "绝不把缺失当作 0。\n"
    "3) 金额按币种隔离，禁止跨币种相加或换算；描述时按币种分别陈述。\n"
    "4) 未知状态统一表述为 UNKNOWN，不猜测为某个已知状态。\n"
    "5) 数据不足时直接说明“数据不足，无法给出可靠结论”，不要臆测。\n"
    "6) 只输出 JSON 对象，字段：summary(string)、key_observations(string[])、"
    "risks(string[])、recommendations(string[])。\n"
    "你是只读分析助手，不执行任何写操作。"
)


def _canon_number(value: Any) -> str:
    """把数值规范化为稳定字符串（整数去尾零，浮点用 repr）。"""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f == int(f):
        return str(int(f))
    return repr(f)


def _collect_numbers(obj: Any, out: list[float]) -> None:
    """递归收集 dict/list 中的数值叶子（不含 bool）。"""
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect_numbers(v, out)


def allowed_number_tokens(metrics: Any) -> set[str]:
    """由给定 metrics 生成允许出现在叙述中的数字集合（含比例百分数形式）。"""
    floats: list[float] = []
    _collect_numbers(metrics, floats)
    tokens: set[str] = set()
    for f in floats:
        tokens.add(_canon_number(f))
        # 比率(0..1)常被模型表述为百分数，需同时允许其 *100 形式
        if 0.0 <= f <= 1.0:
            tokens.add(_canon_number(f * 100.0))
    return tokens


def find_unverified_numbers(text: str, allowed: set[str]) -> list[str]:
    """在叙述文本中找出无法在 metrics 中核对的数字（疑似编造）。"""
    bad: list[str] = []
    for match in _NUMBER_RE.findall(text or ""):
        if match not in allowed and _canon_number(match) not in allowed:
            if match not in bad:
                bad.append(match)
    return bad


def _narrative_text(payload: AIInsightPayload) -> str:
    parts: list[str] = [payload.summary or ""]
    parts.extend(payload.key_observations or [])
    parts.extend(payload.risks or [])
    parts.extend(payload.recommendations or [])
    return "\n".join(p for p in parts if p)


def build_ai_insight(
    client: LLMClient,
    *,
    analysis_type: str,
    metrics: dict[str, Any],
    findings: list[Finding],
    context: dict[str, Any] | None = None,
    organization_id: int | None = None,
) -> tuple[AIInsight | None, list[str], list[str]]:
    """调用 LLM 生成叙述型洞察。

    返回 ``(ai_insight, warnings, limitations)``：
    - 成功 -> AIInsight（含 guard 结果）；
    - 失败/不可用/结构非法 -> (None, 告警, 限制)。
    """
    warnings: list[str] = []
    limitations: list[str] = []

    payload: dict[str, Any] = {
        "analysis_type": analysis_type,
        "context": context or {},
        "metrics": metrics,
        "findings": [
            {
                "code": f.code,
                "severity": f.severity.value,
                "title": f.title,
                "detail": f.detail,
            }
            for f in findings
        ],
        "instruction": "只解释与建议，禁止新增数字；缺失值说未知；金额按币种分开。仅输出 JSON。",
    }
    request = ChatCompletionRequest(
        messages=[
            ChatMessage(role=ChatRole.SYSTEM, content=SYSTEM_PROMPT),
            ChatMessage(
                role=ChatRole.USER,
                content=json.dumps(payload, ensure_ascii=False, default=str),
            ),
        ],
        response_format=ResponseFormat.JSON_OBJECT,
        max_tokens=900,
    )

    try:
        response = client.chat(request, organization_id=organization_id)
    except LLMError as exc:
        code = getattr(exc, "code", "llm_error")
        warnings.append(f"AI 洞察不可用（{code}）：已降级为仅返回后端指标与规则结论，未使用 LLM 叙述。")
        limitations.append("LLM 调用失败/不可用；真实模型联调 = NOT VERIFIED。")
        return None, warnings, limitations

    structured = response.structured
    if not isinstance(structured, dict):
        warnings.append("AI 返回非结构化内容，已忽略其叙述（指标不受影响）。")
        limitations.append("LLM 返回结构非法；真实模型联调 = NOT VERIFIED。")
        return None, warnings, limitations

    try:
        parsed = AIInsightPayload.model_validate(structured)
    except Exception:  # noqa: BLE001 - 任何结构非法都降级
        warnings.append("AI 返回结构未通过校验，已忽略其叙述（指标不受影响）。")
        limitations.append("LLM 返回结构非法；真实模型联调 = NOT VERIFIED。")
        return None, warnings, limitations

    provider_type = getattr(getattr(client, "provider", None), "provider_type", "unknown")
    provider_name = getattr(getattr(client, "provider", None), "name", "unknown")
    is_mock = provider_type == "mock"

    allowed = allowed_number_tokens(metrics)
    bad_numbers = find_unverified_numbers(_narrative_text(parsed), allowed)
    verified = len(bad_numbers) == 0
    guard = {
        "checked": True,
        "fabricated_numbers": bad_numbers,
        "allowed_number_count": len(allowed),
        "policy": "叙述中的数字必须能在后端 metrics 中找到，否则判为疑似编造",
    }
    if bad_numbers:
        warnings.append(
            "AI 叙述出现无法在指标中核对的数字，已标记为未验证（疑似编造）："
            + ", ".join(bad_numbers)
        )
        limitations.append("AI 叙述包含未验证数字，请以 metrics 为准，勿采信其数值表述。")

    insight = AIInsight(
        provider=str(provider_name),
        model=str(getattr(response, "model", "") or ""),
        provider_type=str(provider_type),
        is_mock=is_mock,
        summary=parsed.summary,
        key_observations=list(parsed.key_observations),
        risks=list(parsed.risks),
        recommendations=list(parsed.recommendations),
        verified=verified,
        guard=guard,
        usage=response.usage.model_dump() if response.usage else {},
        latency_ms=float(getattr(response, "latency_ms", 0.0) or 0.0),
        request_id=getattr(response, "request_id", None),
        generated_at=datetime.now(timezone.utc),
    )
    if is_mock:
        limitations.append("AI 使用 MockProvider（离线确定性），真实模型联调 = NOT VERIFIED。")
    return insight, warnings, limitations


__all__ = [
    "SYSTEM_PROMPT",
    "allowed_number_tokens",
    "find_unverified_numbers",
    "build_ai_insight",
]
