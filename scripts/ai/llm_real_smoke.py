#!/usr/bin/env python
"""P2.11-04 真实 LLM Provider 联调冒烟脚本（DeepSeek / OpenAI-compatible）。

本脚本是可重复执行的"联调证据生成器"，严格区分真伪、绝不伪造：

1. **离线矩阵**（始终执行）：ScriptedTransport + MockProvider 覆盖
   连接/对话/JSON/商品订单库存分析/业务统计摘要/usage/成本/超时/401-403/429/5xx/非法JSON/
   超长/重试/降级/日志脱敏/组织额度——权威来源标注 fake_transport/mock/local。
2. **真实调用**（有真实 API Key 时）：对真实 OpenAI-compatible / DeepSeek 端点执行
   —— 对话 / 结构化分析 / 业务统计摘要（本地镜像数据）—— 权威来源标注 real；real_llm_status 反映真实结果。
3. **实时可达性探测**（无 Key 时，默认开启）：对目标端点发起一次**无鉴权**探针，仅记录
   网络可达性 + 鉴权拒绝状态（401/403）；据此证明"端点可达但无法完成真实推理"，真实联调仍为 NOT VERIFIED。

真实 Key 来源（优先级）：``--api-key-env`` → ``DEEPSEEK_API_KEY`` / ``OPENAI_API_KEY`` / ``LLM_API_KEY``
→ ``LLM_PROVIDERS``（JSON 首项的 ``api_key_env``）。**脚本绝不打印 Key 明文**。

用法（从仓库根目录）::

    python scripts/ai/llm_real_smoke.py
    python scripts/ai/llm_real_smoke.py --provider-type deepseek --model deepseek-chat \
        --json-out scripts/ai/llm_real_smoke_report.json
    # 有真实 Key 时：
    DEEPSEEK_API_KEY=sk-... python scripts/ai/llm_real_smoke.py --require-real

退出码：0=报告已生成（默认）；2=离线/Mock 矩阵出现回归失败（代码问题）；3=--require-real 但真实未验证。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND = _REPO_ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.ai.config import LLMProviderConfig, mask_secret  # noqa: E402
from app.ai.validation import (  # noqa: E402
    CaseStatus,
    run_mock_validation,
    run_offline_validation,
    run_real_validation,
)

_DEFAULT_ENDPOINTS = {
    "deepseek": ("https://api.deepseek.com/v1", "deepseek-chat"),
    "openai_compatible": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "custom": ("", ""),
}


def _load_dotenv() -> None:
    """尽力加载 repo/.env 与 backend/.env 中的 LLM_* 变量（不覆盖已存在环境变量）。"""
    for path in (_REPO_ROOT / ".env", _BACKEND / ".env"):
        if not path.exists():
            continue
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key.startswith("LLM_") or key in (
                    "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY", "LLM_PROVIDERS",
                ):
                    os.environ.setdefault(key, value.strip().strip('"').strip("'"))
        except Exception:  # noqa: BLE001 - 读取 .env 失败不阻断
            pass


def _resolve_api_key(explicit_env: str | None) -> tuple[str | None, str]:
    """返回 (api_key, 来源说明)。绝不回显明文。"""
    candidates = []
    if explicit_env:
        candidates.append(explicit_env)
    candidates += ["DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY"]
    for name in candidates:
        value = os.environ.get(name)
        if value:
            return value, f"env:{name}"
    raw = os.environ.get("LLM_PROVIDERS")
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and parsed:
                first = parsed[0]
                env_name = first.get("api_key_env")
                if env_name and os.environ.get(env_name):
                    return os.environ[env_name], f"LLM_PROVIDERS[0].api_key_env:{env_name}"
                if first.get("api_key"):
                    return str(first["api_key"]), "LLM_PROVIDERS[0].api_key(inline)"
        except Exception:  # noqa: BLE001
            pass
    return None, "none"


def _build_config(args: argparse.Namespace) -> tuple[LLMProviderConfig, dict]:
    provider_type = args.provider_type or os.environ.get("LLM_PROVIDER_TYPE") or "deepseek"
    d_base, d_model = _DEFAULT_ENDPOINTS.get(provider_type, ("", ""))
    base_url = args.base_url or os.environ.get("LLM_BASE_URL") or d_base
    model = args.model or os.environ.get("LLM_MODEL") or d_model
    api_key, key_source = _resolve_api_key(args.api_key_env)

    cfg = LLMProviderConfig(
        name=args.name or "p2.11-smoke",
        provider_type=provider_type,
        base_url=base_url or None,
        model=model or None,
        api_key=(__import__("pydantic").SecretStr(api_key) if api_key else None),
        timeout_seconds=float(args.timeout),
        max_retries=int(args.max_retries),
        max_tokens=int(args.max_tokens),
        temperature=0.0,
    )
    meta = {
        "provider_type": provider_type,
        "base_url": base_url or None,
        "model": model or None,
        "has_api_key": bool(api_key),
        "api_key_source": key_source,
        "api_key_masked": mask_secret(api_key),
    }
    return cfg, meta


def _live_probe(base_url: str | None, model: str | None, timeout: float) -> dict:
    """无鉴权实时可达性探测：只记录网络可达性 + HTTP 状态，不做真实推理。

    这是**真实网络观测**（非伪造），但不构成"真实 LLM 推理联调"（无 Key 无法完成鉴权推理）。
    """
    result: dict = {"attempted": True, "url": None, "reachable": None, "http_status": None, "classification": None}
    if not base_url:
        result.update(attempted=False, classification="no_base_url")
        return result
    url = base_url.rstrip("/") + "/chat/completions"
    result["url"] = url
    try:
        from app.ai.transport import HttpxTransport, TransportConnectionError, TransportTimeout
        import json as _json

        payload = {"model": model or "unknown", "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}
        try:
            resp = HttpxTransport().post_json(url, {"Content-Type": "application/json"}, payload, timeout)
            result["reachable"] = True
            result["http_status"] = resp.status_code
            if resp.status_code in (401, 403):
                result["classification"] = "endpoint_reachable_auth_rejected"
            elif 200 <= resp.status_code < 300:
                result["classification"] = "endpoint_reachable_authorized(unexpected_without_key)"
            else:
                result["classification"] = f"endpoint_reachable_http_{resp.status_code}"
        except TransportTimeout as exc:
            result.update(reachable=False, classification="endpoint_timeout", detail=str(exc))
        except TransportConnectionError as exc:
            result.update(reachable=False, classification="endpoint_unreachable", detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        result.update(reachable=False, classification="probe_error", detail=f"{type(exc).__name__}: {exc}")
    return result


def _print_human(report: dict) -> None:
    print("=" * 78)
    print("P2.11-04 真实 LLM Provider 联调 —— 冒烟报告")
    print("=" * 78)
    cfg = report["config"]
    print(f"provider_type : {cfg['provider_type']}")
    print(f"base_url      : {cfg['base_url']}")
    print(f"model         : {cfg['model']}")
    print(f"has_api_key   : {cfg['has_api_key']} (source={cfg['api_key_source']}, masked={cfg['api_key_masked']})")
    print()
    for label, key in (("MOCK 离线确定性", "mock"), ("OFFLINE 脚本化假传输", "offline_fake"), ("REAL 真实上游", "real")):
        r = report[key]
        c = r["counts"]
        print(f"[{label}] real_llm_status={r['real_llm_status']}  "
              f"pass={c.get('pass', 0)} fail={c.get('fail', 0)} error={c.get('error', 0)} "
              f"not_verified={c.get('not_verified', 0)} skip={c.get('skip', 0)} total={c.get('total', 0)}")
        fails = [x for x in r["cases"] if x["status"] in ("fail", "error")]
        for f in fails:
            print(f"    ! {f['name']}: {f['status']} - {f['detail']}")
    lp = report.get("live_probe") or {}
    if lp.get("attempted"):
        print()
        print(f"[LIVE PROBE] reachable={lp.get('reachable')} http_status={lp.get('http_status')} "
              f"classification={lp.get('classification')} url={lp.get('url')}")
    print()
    print(f">>> REAL_LLM = {report['real_llm_status']}")
    if report["real_llm_status"] == "NOT_VERIFIED":
        print("    （无真实 API Key 或未通过鉴权：真实模型推理联调 = NOT VERIFIED；以上真实推理项不伪造。"
              "离线/假传输矩阵仅验证代码路径。）")
    print("=" * 78)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P2.11-04 真实 LLM Provider 联调冒烟")
    parser.add_argument("--provider-type", default=None, help="deepseek | openai_compatible | custom | mock")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--name", default=None)
    parser.add_argument("--api-key-env", default=None, help="从该环境变量读取 API Key")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--max-retries", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--json-out", default=None, help="把结构化报告写入该路径")
    parser.add_argument("--no-live-probe", action="store_true", help="无 Key 时跳过实时可达性探测")
    parser.add_argument("--strict", action="store_true", help="离线/Mock 矩阵出现 fail/error 时以退出码 2 结束")
    parser.add_argument("--require-real", action="store_true", help="要求真实联调已验证，否则退出码 3")
    args = parser.parse_args(argv)

    _load_dotenv()
    cfg, meta = _build_config(args)

    mock_report = run_mock_validation().to_dict()
    offline_report = run_offline_validation().to_dict()

    if meta["provider_type"] == "mock":
        real_report = {
            "provider_name": cfg.name, "provider_type": "mock", "authority": "real",
            "real_llm_status": "NOT_VERIFIED", "data_source": "local_mirror",
            "counts": {}, "cases": [{
                "name": "real_llm_call", "category": "provider", "authority": "real",
                "status": "not_verified",
                "detail": "provider_type=mock：未配置真实 provider；真实模型联调 = NOT VERIFIED。",
                "evidence": {},
            }],
            "limitations": ["provider_type=mock，无真实上游。"],
        }
        live_probe = {"attempted": False, "classification": "mock_provider"}
    else:
        real_report = run_real_validation(cfg).to_dict()
        if meta["has_api_key"]:
            live_probe = {"attempted": False, "classification": "api_key_present_real_inference_used"}
        elif args.no_live_probe:
            live_probe = {"attempted": False, "classification": "skipped_by_flag"}
        else:
            live_probe = _live_probe(meta["base_url"], meta["model"], timeout=args.timeout)

    overall = {
        "report": "P2.11-04 REAL_LLM_VALIDATION",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": meta,
        "mock": mock_report,
        "offline_fake": offline_report,
        "real": real_report,
        "real_llm_status": real_report["real_llm_status"],
        "live_probe": live_probe,
        "notes": [
            "REAL=真实上游；FAKE_TRANSPORT=脚本化假传输；MOCK=离线确定性；LOCAL=本地护栏。",
            "业务分析/统计摘要使用本地镜像数据（data_source=local_mirror），非真实平台直连。",
            "无真实 API Key/网络时 REAL_LLM=NOT_VERIFIED，绝不伪造 PASS。",
        ],
    }

    _print_human(overall)

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(overall, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[json] 报告已写入：{out}")

    # 退出码
    regressed = any(c["status"] in ("fail", "error") for r in (mock_report, offline_report) for c in r["cases"])
    if args.strict and regressed:
        return 2
    if args.require_real and overall["real_llm_status"] not in ("VERIFIED", "PARTIAL"):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
