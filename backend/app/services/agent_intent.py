"""P2.10-06 NL 意图识别与参数抽取（确定性、可测试；只选「工具」不做数据计算）。

流程中的「意图→参数→选工具」采用**确定性规则**（非 LLM）：好处是——即便 LLM 不可用，
后端仍能正确路由到只读工具并返回权威数据；LLM 只在最后一步「组织/解释」已算好的数据。

- 意图集合与工具一一对应（见 ``app.services.agent_tools``）。
- 店铺抽取：识别「店铺 101」「store 101」「店铺ID: 101」「store_id=101」等；
  最终归属由 ``ToolRegistry.validate_store`` 服务端校验（此处仅解析候选值）。
- 时间范围：本地镜像为**快照聚合**，不按日期过滤；若用户提到「最近 N 天」等，仅作为口径提示记录。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# 意图 -> (tool_name, 关键词)。顺序即优先级（先匹配者优先）。
_INTENT_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("data_quality", "stats.data_quality", ("数据质量", "质量体检", "对账", "data quality", "quality")),
    ("inventory", "stats.inventory", ("库存", "低库存", "缺货", "断货", "inventory", "stock")),
    ("product", "stats.products", ("商品", "产品", "product", "item", "sku", "listing")),
    ("order", "stats.orders", ("订单", "order")),
    ("sync", "stats.sync", ("同步", "sync", "同步任务")),
    ("suggestions", "operation.suggestions", ("建议", "待办", "待办事项", "suggestion", "todo", "task")),
    ("overview", "stats.overview", ("总览", "概览", "总体", "大盘", "概况", "整体", "overview", "summary", "dashboard")),
]

_ANALYSIS_KEYWORDS = ("分析", "诊断", "洞察", "为什么", "归因", "analyze", "analysis", "insight", "diagnose")
_ANALYSIS_TOOL = {
    "product": "analysis.product",
    "order": "analysis.order",
    "inventory": "analysis.inventory",
}

_STORE_PATTERNS = (
    re.compile(r"(?:店铺|store|shop)\s*(?:id|ID|编号|号)?\s*[:：=]?\s*(\d+)"),
    re.compile(r"(?:store_id|storeId)\s*[:：=]\s*(\d+)"),
    re.compile(r"#\s*(\d+)"),
)


@dataclass
class IntentResult:
    """意图识别结果。"""

    intent: str
    tool_name: str | None
    params: dict[str, Any] = field(default_factory=dict)
    store_id: int | None = None
    confidence: float = 0.0
    matched_keywords: list[str] = field(default_factory=list)
    clarification: str | None = None
    is_analysis: bool = False


def extract_store_id(message: str) -> int | None:
    """从自然语言中抽取候选店铺 ID（归属由服务端再校验）。"""
    for pattern in _STORE_PATTERNS:
        match = pattern.search(message or "")
        if match:
            try:
                return int(match.group(1))
            except (TypeError, ValueError):
                continue
    return None


def classify(message: str) -> IntentResult:
    """确定性意图分类 + 参数抽取。"""
    text = (message or "").strip()
    lowered = text.lower()
    if not text:
        return IntentResult(
            intent="unknown", tool_name=None,
            clarification="请输入你想查询的内容，例如「商品总览」「订单金额」「库存低库存」「同步状态」「数据质量」。",
        )

    store_id = extract_store_id(text)
    is_analysis = any(k in lowered for k in _ANALYSIS_KEYWORDS)

    matched_intent: str | None = None
    matched_tool: str | None = None
    matched_keywords: list[str] = []
    for intent, tool_name, keywords in _INTENT_RULES:
        hits = [k for k in keywords if k in lowered]
        if hits:
            matched_intent = intent
            matched_tool = tool_name
            matched_keywords = hits
            break

    if matched_intent is None:
        return IntentResult(
            intent="unknown", tool_name=None, store_id=store_id,
            clarification=(
                "未能识别查询意图。支持：商品、订单、库存、同步、数据质量、总览、"
                "运营建议；也可加「分析」一词获取 AI 分析（如「订单分析」）。"
            ),
        )

    # 商品/订单/库存 + 「分析」-> 升级到 AI 分析工具
    if is_analysis and matched_intent in _ANALYSIS_TOOL:
        matched_tool = _ANALYSIS_TOOL[matched_intent]

    params: dict[str, Any] = {"store_id": store_id}
    return IntentResult(
        intent=matched_intent,
        tool_name=matched_tool,
        params=params,
        store_id=store_id,
        confidence=min(1.0, 0.5 + 0.2 * len(matched_keywords)),
        matched_keywords=matched_keywords,
        is_analysis=matched_tool in _ANALYSIS_TOOL.values() if matched_tool else False,
    )


__all__ = ["IntentResult", "extract_store_id", "classify"]
