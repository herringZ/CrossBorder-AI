"""Shopee 真实接口联调冒烟工具（P2.9 TASK-01）——**12 项只读调用 + 脱敏样本**。

设计原则（强制）：

- **不伪造**：无真实凭证/网络时只输出 ``REAL_SHOPEE_API=NOT VERIFIED`` 并退出 0，
  **绝不**发起任何网络请求，也绝不生成任何"看似真实"的返回。
- **只读**：仅调用官方只读接口（无 update/create/delete；写能力仍 DISABLED）。
- **脱敏**：落盘样本对 ``access_token`` / ``sign`` / 买家 PII（姓名/电话/地址）一律脱敏；
  不落完整带 query 的 URL（query 含 token/sign）。
- **可控**：只有在显式传 ``--live`` 且环境变量凭证齐全时才真正联网；默认 dry-run。

凭证来源（仅环境变量，禁止明文入库/入日志）：

    SHOPEE_PARTNER_ID      （整数）
    SHOPEE_PARTNER_KEY     （HmacSHA256 密钥）
    SHOPEE_ACCESS_TOKEN    （店铺 OAuth access_token）
    SHOPEE_SHOP_ID         （店铺 shop_id）
    SHOPEE_API_ENVIRONMENT  sandbox | production（默认 sandbox）
    SHOPEE_REGION          SG / CN / BR ...（默认 SG；TW 回落 SG，站点路由 UNVERIFIED）
    SHOPEE_SMOKE_ITEM_ID   （可选；商品/库存类接口需要的 item_id）
    SHOPEE_SMOKE_ORDER_SN  （可选；订单/物流类接口需要的 order_sn）

用法：

    # dry-run（不联网）：打印 12 项计划 + NOT VERIFIED
    python platform/live_smoke/shopee_live_smoke.py

    # 真实联调（需凭证）：执行 12 项只读调用并保存脱敏样本
    python platform/live_smoke/shopee_live_smoke.py --live --out platform/live_smoke/samples

返回码：0（无论 VERIFIED / PARTIAL / NOT VERIFIED，均便于 CI 记录真实结论）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# 复用既有签名实现（与业务后端 signer.py 规则一致；纯本地、不联网）
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "mock"))
from shopee_sign import SHOP, build_signed_query  # noqa: E402

# 官方生产/沙箱域名（来源：developer-guide/16、developer-guide/644）
PRODUCTION_HOSTS = {
    "SG": "https://partner.shopeemobile.com",
    "CN": "https://openplatform.shopee.cn",
    "BR": "https://openplatform.shopee.com.br",
}
SANDBOX_HOSTS = {
    "SG": "https://openplatform.sandbox.test-stable.shopee.sg",
    "CN": "https://openplatform.sandbox.test-stable.shopee.cn",
    "BR": "https://openplatform.sandbox.test-stable.shopee.com.br",
}
_DEFAULT_REGION = "SG"
_TIMEOUT = 15.0

# PII 脱敏字段（订单收件人，官方样例已脱敏；此处再兜底覆盖）
_PII_KEYS = {"name", "phone", "full_address", "recipient_address"}
_MASK = "***MASKED***"
_SENSITIVE_QS_KEYS = {"access_token", "sign", "partner_key", "refresh_token"}


def _host(region: str, environment: str) -> str:
    table = SANDBOX_HOSTS if (environment or "sandbox").strip().lower() == "sandbox" else PRODUCTION_HOSTS
    key = (region or _DEFAULT_REGION).strip().upper()
    return table.get(key, table[_DEFAULT_REGION]).rstrip("/")


def _now() -> int:
    return int(time.time())


# ---------------------------------------------------------------------------
# 12 项只读接口定义（path / 业务参数构造 / 前置条件）
# ---------------------------------------------------------------------------
def _endpoints(item_id: int | None, order_sn: str | None) -> list[dict]:
    """返回 12 项只读调用计划；每项含 name / path / params / 前置条件。"""
    now = _now()
    return [
        {"name": "shop.get_shop_info", "path": "/api/v2/shop/get_shop_info", "params": {}},
        {
            "name": "product.get_item_list",
            "path": "/api/v2/product/get_item_list",
            "params": {"offset": 0, "page_size": 10, "item_status": "NORMAL"},
        },
        {
            "name": "product.get_item_base_info",
            "path": "/api/v2/product/get_item_base_info",
            "params": {"item_id_list": str(item_id) if item_id else None},
            "requires": ("item_id", item_id),
        },
        {
            "name": "product.get_item_extra_info",
            "path": "/api/v2/product/get_item_extra_info",
            "params": {"item_id_list": str(item_id) if item_id else None},
            "requires": ("item_id", item_id),
        },
        {
            "name": "product.get_model_list",
            "path": "/api/v2/product/get_model_list",
            "params": {"item_id": item_id},
            "requires": ("item_id", item_id),
        },
        {
            "name": "order.get_order_list",
            "path": "/api/v2/order/get_order_list",
            "params": {
                "time_range_field": "create_time",
                "time_from": now - 15 * 24 * 3600,
                "time_to": now,
                "page_size": 10,
                "response_optional_fields": "order_status",
            },
        },
        {
            "name": "order.get_order_detail",
            "path": "/api/v2/order/get_order_detail",
            "params": {"order_sn_list": order_sn, "response_optional_fields": "order_status"},
            "requires": ("order_sn", order_sn),
        },
        {
            "name": "order.get_shipment_list",
            "path": "/api/v2/order/get_shipment_list",
            "params": {"page_size": 10},
        },
        {
            "name": "logistics.get_channel_list",
            "path": "/api/v2/logistics/get_channel_list",
            "params": {},
        },
        {
            "name": "logistics.get_tracking_info",
            "path": "/api/v2/logistics/get_tracking_info",
            "params": {"order_sn": order_sn},
            "requires": ("order_sn", order_sn),
        },
        {
            "name": "logistics.get_tracking_number",
            "path": "/api/v2/logistics/get_tracking_number",
            "params": {"order_sn": order_sn},
            "requires": ("order_sn", order_sn),
        },
        {"name": "push.get_app_push_config", "path": "/api/v2/push/get_app_push_config", "params": {}},
    ]


# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------
def _mask_pii(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).lower() in _PII_KEYS:
                out[k] = _MASK if v is not None else None
            else:
                out[k] = _mask_pii(v)
        return out
    if isinstance(value, list):
        return [_mask_pii(v) for v in value]
    return value


def _sanitize_response(payload, secrets: list[str]) -> dict:
    """对响应包络脱敏：PII 掩码 + 移除任何出现的明文 secret 文本。"""
    masked = _mask_pii(payload)
    text = json.dumps(masked, ensure_ascii=False)
    for s in secrets:
        if s:
            text = text.replace(s, "***REDACTED***")
    return json.loads(text)


# ---------------------------------------------------------------------------
# 单次调用
# ---------------------------------------------------------------------------
def _call(host: str, endpoint: dict, creds: dict) -> dict:
    params = {k: v for k, v in endpoint["params"].items() if v is not None}
    query = build_signed_query(
        SHOP,
        partner_id=int(creds["partner_id"]),
        partner_key=creds["partner_key"],
        path=endpoint["path"],
        access_token=creds["access_token"],
        shop_id=int(creds["shop_id"]),
        extra=params,
    )
    url = f"{host}{endpoint['path']}?{query}"
    started = time.monotonic()
    try:
        req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:  # noqa: S310 - 官方域名
            body = resp.read()
            status = getattr(resp, "status", None) or resp.getcode()
            headers = dict(resp.headers.items()) if resp.headers else {}
    except urllib.error.HTTPError as exc:
        body = exc.read() or b""
        status = exc.code
        headers = dict(exc.headers.items()) if exc.headers else {}
    except (urllib.error.URLError, TimeoutError) as exc:
        return {
            "name": endpoint["name"],
            "path": endpoint["path"],
            "http_status": None,
            "ok": False,
            "error": f"network_error:{exc}",
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
        }
    latency = round((time.monotonic() - started) * 1000, 2)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = {"raw_non_json": body[:200].decode("utf-8", "replace")}
    request_id = (
        headers.get("X-Request-Id") or headers.get("x-request-id")
        or (payload.get("request_id") if isinstance(payload, dict) else None)
    )
    return {
        "name": endpoint["name"],
        "path": endpoint["path"],
        "http_status": status,
        "request_id": request_id,
        "latency_ms": latency,
        "ok": bool(isinstance(payload, dict) and payload.get("error", "") == "" and status == 200),
        "error": (payload.get("error") if isinstance(payload, dict) else "") or None,
        "sample": _sanitize_response(payload, [creds.get("access_token", "")]),
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shopee 12 项只读联调冒烟（无凭证则 NOT VERIFIED）")
    parser.add_argument("--live", action="store_true", help="真正联网调用（需环境变量凭证）")
    parser.add_argument("--out", default=os.path.join(_HERE, "samples"), help="脱敏样本输出目录")
    parser.add_argument("--region", default=os.environ.get("SHOPEE_REGION", "SG"))
    parser.add_argument("--environment", default=os.environ.get("SHOPEE_API_ENVIRONMENT", "sandbox"))
    args = parser.parse_args(argv)

    creds = {
        "partner_id": os.environ.get("SHOPEE_PARTNER_ID"),
        "partner_key": os.environ.get("SHOPEE_PARTNER_KEY"),
        "access_token": os.environ.get("SHOPEE_ACCESS_TOKEN"),
        "shop_id": os.environ.get("SHOPEE_SHOP_ID"),
    }
    item_id = os.environ.get("SHOPEE_SMOKE_ITEM_ID")
    order_sn = os.environ.get("SHOPEE_SMOKE_ORDER_SN")
    endpoints = _endpoints(int(item_id) if item_id else None, order_sn or None)

    missing = [k for k, v in creds.items() if not v]
    host = _host(args.region, args.environment)

    if not args.live:
        print("=== Shopee 12 项只读联调计划（dry-run，不联网）===")
        print(f"host={host}（environment={args.environment}, region={args.region}）")
        for i, ep in enumerate(endpoints, 1):
            need = ep.get("requires")
            suffix = ""
            if need and not need[1]:
                suffix = f"  [需 {need[0]}，未提供 -> 将 SKIPPED]"
            print(f"{i:>2}. {ep['name']:<32} {ep['path']}{suffix}")
        print("REAL_SHOPEE_API=NOT VERIFIED (dry-run；无真实凭证/未联网，未发起任何调用)")
        return 0

    if missing:
        print("=== Shopee 12 项只读联调 ===")
        print("REAL_SHOPEE_API=NOT VERIFIED (缺少环境变量: " + ", ".join(missing) + "；未发起网络请求)")
        return 0

    os.makedirs(args.out, exist_ok=True)
    results = []
    for i, ep in enumerate(endpoints, 1):
        need = ep.get("requires")
        if need and not need[1]:
            results.append({"name": ep["name"], "skipped": True, "reason": f"missing_{need[0]}"})
            print(f"{i:>2}. {ep['name']:<32} SKIPPED (missing {need[0]})")
            continue
        res = _call(host, ep, creds)
        results.append(res)
        status = res.get("http_status")
        print(f"{i:>2}. {ep['name']:<32} http={status} ok={res.get('ok')} "
              f"rid={res.get('request_id')} ({res.get('latency_ms')}ms)")
        safe = {k: v for k, v in res.items() if k != "sample"}
        sample_path = os.path.join(args.out, f"{i:02d}_{ep['name']}.json")
        with open(sample_path, "w", encoding="utf-8") as fh:
            json.dump({"meta": safe, "sample": res.get("sample")}, fh, ensure_ascii=False, indent=2)

    executed = [r for r in results if not r.get("skipped")]
    ok_count = sum(1 for r in executed if r.get("ok"))
    summary = {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": host,
        "total": len(endpoints),
        "executed": len(executed),
        "ok": ok_count,
        "skipped": len(results) - len(executed),
    }
    with open(os.path.join(args.out, "_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)

    if ok_count == len(endpoints):
        print("REAL_SHOPEE_API=VERIFIED (12/12 ok)")
    elif ok_count > 0:
        print(f"REAL_SHOPEE_API=PARTIAL ({ok_count}/{len(endpoints)} ok，其余失败/跳过)")
    else:
        print("REAL_SHOPEE_API=NOT VERIFIED (0 成功)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
