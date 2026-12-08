"""P2.11-04 真实 LLM Provider 联调验证框架测试。

验收对应：
- 验证矩阵完整覆盖（连接/对话/JSON/商品订单库存分析/业务统计摘要/usage/成本/超时/401-403/
  429/服务异常/非法JSON/超长/重试/降级/日志脱敏/组织额度）；
- 离线矩阵（ScriptedTransport + MockProvider）全通过，且**权威来源如实标注**（fake_transport/mock/local），
  ``real_llm_status`` 在无真实 Key 时为 NOT_VERIFIED（不伪造）；
- 本地镜像业务数据标注 ``data_source=local_mirror``（L-ISMOCK）；
- 无 Key 时 ``run_real_validation`` 不发起任何网络请求（用"一调用即断言失败"的 transport 证明）；
- 报告可 JSON 序列化，且不泄漏任何 API Key 明文。

真实模型/网络 = NOT VERIFIED（本测试全部离线：ScriptedTransport / MockProvider）。
"""
from __future__ import annotations

import json
import logging

import pytest
from pydantic import SecretStr

from app.ai.config import LLMProviderConfig
from app.ai.transport import HttpTransportResponse
from app.ai.validation import (
    FAKE_API_KEY,
    Authority,
    CaseStatus,
    ScriptedTransport,
    build_business_backend_summary,
    build_local_mirror_metrics,
    local_mirror_findings,
    run_fake_error_cases,
    run_guardrail_cases,
    run_inference_cases,
    run_mock_validation,
    run_offline_validation,
    run_real_validation,
)
from app.ai.client import LLMClient
from app.ai.providers.openai_compatible import OpenAICompatibleProvider


def _case_by_name(report, name):  # noqa: ANN001
    for c in report.cases:
        if c.name == name:
            return c
    raise AssertionError(f"用例缺失：{name}")


# ---------------------------------------------------------------------------
# 离线矩阵：全通过 + 标签正确 + NOT_VERIFIED
# ---------------------------------------------------------------------------
def test_offline_validation_all_pass():
    report = run_offline_validation(organization_id=1)
    counts = report.counts()
    assert counts["fail"] == 0, [c.to_dict() for c in report.cases if c.status == "fail"]
    assert counts["error"] == 0, [c.to_dict() for c in report.cases if c.status == "error"]
    assert report.all_inference_passed() is True
    # 无真实 Key：真实模型联调必须 NOT_VERIFIED（不伪造）
    assert report.real_llm_status == "NOT_VERIFIED"
    assert report.data_source == "local_mirror"


def test_offline_matrix_covers_required_categories():
    report = run_offline_validation()
    names = {c.name for c in report.cases}
    required = {
        "connection", "simple_chat", "structured_json",
        "business_analysis_local_mirror", "business_stats_summary_local_mirror",
        "usage_capture", "cost_estimate",
        "timeout", "auth_401_403", "rate_limit_429", "upstream_5xx",
        "invalid_json", "retry_then_success", "degradation_fallback", "log_redaction",
        "overlong_input", "org_quota",
    }
    missing = required - names
    assert not missing, f"缺少用例：{missing}"
    # 关键用例均 PASS
    for name in required:
        assert _case_by_name(report, name).status == "pass", _case_by_name(report, name).to_dict()


def test_offline_authorities_are_honest_labels():
    report = run_offline_validation()
    # 推理/错误路径应为 fake_transport，护栏/成本为 local，降级为 mock
    assert _case_by_name(report, "simple_chat").authority == Authority.FAKE_TRANSPORT.value
    assert _case_by_name(report, "timeout").authority == Authority.FAKE_TRANSPORT.value
    assert _case_by_name(report, "org_quota").authority == Authority.LOCAL.value
    assert _case_by_name(report, "overlong_input").authority == Authority.LOCAL.value
    assert _case_by_name(report, "degradation_fallback").authority == Authority.MOCK.value
    # 不存在被冒充为 real 的用例
    assert all(c.authority != Authority.REAL.value for c in report.cases)


# ---------------------------------------------------------------------------
# 本地镜像标注（L-ISMOCK / 任务要求：data_source=local_mirror）
# ---------------------------------------------------------------------------
def test_business_analysis_labeled_local_mirror():
    report = run_offline_validation()
    c = _case_by_name(report, "business_analysis_local_mirror")
    assert c.status == "pass"
    assert c.evidence["data_source"] == "local_mirror"
    # 防编造护栏生效（数字需能在 metrics 核对；假传输返回无数字叙述 -> verified True）
    assert c.evidence["verified"] is True


def test_business_summary_labeled_local_mirror():
    report = run_offline_validation()
    c = _case_by_name(report, "business_stats_summary_local_mirror")
    assert c.status == "pass"
    assert c.evidence["data_source"] == "local_mirror"
    assert c.evidence["backend_summary_len"] > 0


def test_local_mirror_metrics_and_summary_shape():
    metrics = build_local_mirror_metrics()
    assert metrics["products"]["total"] == 128
    assert metrics["orders"]["amount_by_currency"][0]["currency"] == "TWD"
    summary = build_business_backend_summary(metrics)
    assert "商品" in summary and "订单" in summary and "库存" in summary and "同步" in summary
    # 币种隔离说明存在，不含跨币种相加
    assert "币种隔离" in summary
    findings = local_mirror_findings()
    assert findings and findings[0].metric_refs == ["inventory.low_stock_count"]


# ---------------------------------------------------------------------------
# 错误路径 / 韧性 / 脱敏 单测（直接针对假传输）
# ---------------------------------------------------------------------------
def test_fake_error_cases_all_pass():
    cases = run_fake_error_cases()
    by = {c.name: c for c in cases}
    for name in ("timeout", "auth_401_403", "rate_limit_429", "upstream_5xx",
                 "invalid_json", "retry_then_success", "degradation_fallback", "log_redaction"):
        assert by[name].status == "pass", by[name].to_dict()
    # 401/403 不回显供应商原文
    assert by["auth_401_403"].evidence["http_401"]["leaked"] is False
    assert by["auth_401_403"].evidence["http_401"]["attempts"] == 1  # 不重试
    # 5xx 不回显 body
    assert by["upstream_5xx"].evidence["leaked"] is False
    # 重试后成功：2 次调用
    assert by["retry_then_success"].evidence["attempts"] == 2


def test_log_redaction_never_leaks_key(caplog):
    """调用期间 API Key 明文绝不进入日志。"""
    secret = "sk-LOG-REDACTION-CANARY-9f9f9f"
    prov = OpenAICompatibleProvider(
        LLMProviderConfig(
            name="redact", provider_type="openai_compatible",
            base_url="https://fake.invalid/v1", model="m",
            api_key=SecretStr(secret), max_retries=0,
        ),
        transport=ScriptedTransport(lambda p, i: _ok("hi")),
    )
    with caplog.at_level(logging.DEBUG):
        prov.chat(_text_request("hello"))
    assert secret not in caplog.text


def test_guardrail_cases_local():
    by = {c.name: c for c in run_guardrail_cases(organization_id=1)}
    assert by["overlong_input"].status in ("pass", "skip")
    assert by["org_quota"].status == "pass"
    assert by["org_quota"].evidence["code"] == "budget_exceeded"


# ---------------------------------------------------------------------------
# Mock 验证：全通过 + 标签 MOCK + NOT_VERIFIED
# ---------------------------------------------------------------------------
def test_mock_validation_all_pass_labeled_mock():
    report = run_mock_validation()
    counts = report.counts()
    assert counts["fail"] == 0 and counts["error"] == 0
    assert report.real_llm_status == "NOT_VERIFIED"
    assert report.authority == Authority.MOCK.value
    assert all(c.authority in (Authority.MOCK.value, Authority.LOCAL.value) for c in report.cases)


# ---------------------------------------------------------------------------
# 真实 Provider：无 Key -> NOT_VERIFIED 且绝不触网
# ---------------------------------------------------------------------------
class _ExplodingTransport:
    """若被调用即证明发起了网络；测试据此断言"无 Key 时不发请求"。"""

    def __init__(self) -> None:
        self.calls = 0

    def post_json(self, url, headers, payload, timeout):  # noqa: ANN001
        self.calls += 1
        raise AssertionError("无 Key 时不应发起任何 LLM 网络请求")


def test_real_validation_no_key_not_verified_and_no_network():
    cfg = LLMProviderConfig(
        name="deepseek-unkeyed", provider_type="deepseek",
        base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key=None,
    )
    transport = _ExplodingTransport()
    report = run_real_validation(cfg, transport=transport)
    assert transport.calls == 0, "无 Key 时 run_real_validation 不得发起网络请求"
    assert report.real_llm_status == "NOT_VERIFIED"
    # real_llm_call 显式标注 NOT_VERIFIED
    assert _case_by_name(report, "real_llm_call").status == "not_verified"
    # 本地护栏仍可验证
    assert _case_by_name(report, "org_quota").status == "pass"
    # 不存在任何真实推理 PASS 的伪造
    assert not any(c.status == "pass" and c.authority == Authority.REAL.value and c.name.startswith("real_llm")
                   for c in report.cases)


def test_real_validation_injected_transport_exercises_real_path():
    """注入 ScriptedTransport 复现"有 Key"分支（离线、无网络），验证真实路径代码可用。"""
    cfg = LLMProviderConfig(
        name="deepseek-keyed", provider_type="deepseek",
        base_url="https://api.deepseek.com/v1", model="deepseek-chat",
        api_key=SecretStr("sk-test-injected-only"), max_retries=0,
        input_cost_per_1k_usd=0.001, output_cost_per_1k_usd=0.002,
    )
    report = run_real_validation(cfg, transport=ScriptedTransport(_fake_inference_handler))
    # 推理类用例（真实路径）应全部通过
    by = {c.name: c for c in report.cases}
    for name in ("connection", "simple_chat", "structured_json",
                 "business_analysis_local_mirror", "business_stats_summary_local_mirror", "usage_capture"):
        assert by[name].status == "pass", by[name].to_dict()
        assert by[name].authority == Authority.REAL.value
    # 真实上游错误诱导仍标 NOT_VERIFIED（不可安全诱导），整体 PARTIAL
    assert by["real_timeout"].status == "not_verified"
    assert report.real_llm_status == "PARTIAL"


# ---------------------------------------------------------------------------
# 报告序列化 / 不泄漏密钥
# ---------------------------------------------------------------------------
def test_report_to_dict_serializable_and_no_secret():
    report = run_offline_validation()
    dumped = json.dumps(report.to_dict(), ensure_ascii=False)
    assert FAKE_API_KEY not in dumped  # 假 Key 不得出现在报告中（仅作 Authorization 头）
    assert '"counts"' in dumped and '"cases"' in dumped


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------
def _ok(content: str):
    body = {
        "id": "x", "model": "fake-model",
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }
    return HttpTransportResponse(200, {}, json.dumps(body))


def _fake_inference_handler(payload, _idx):  # noqa: ANN001
    if (payload.get("response_format") or {}).get("type") == "json_object":
        return _ok(json.dumps({
            "summary": "整体平稳，存在低库存。", "key_observations": ["已完成为主。"],
            "risks": [], "recommendations": ["补货低库存。"],
        }, ensure_ascii=False))
    return _ok("你好，来自假传输的示例。")


def _text_request(text: str):  # noqa: ANN001
    from app.ai.types import ChatCompletionRequest, ChatMessage, ChatRole

    return ChatCompletionRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)])
