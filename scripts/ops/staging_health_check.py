#!/usr/bin/env python3
"""P2.12-08 staging 健康巡检（生产运行与用户支持 · 只读）。

对 staging 的 9 类组件做**只读、可复跑**的健康巡检，逐项给出诚实状态：

    backend(存活/就绪) · MySQL · Redis · Celery Worker · Celery Beat ·
    LLM Provider · 前端 · 监控(/metrics) · 告警 · 备份

设计原则（强约束）：
- **不伪造**：无法真实触达/无凭据/依赖缺失时，状态如实标记 ``NOT_VERIFIED``/``SKIP``，
  绝不当作 ``PASS``；``PASS`` 只可能在真实探测得到预期结果时出现。
- **只读**：仅 GET/连接探测，不做写操作、不发真实告警、不改任何状态。
- **退出码**：存在 ``FAIL`` 返回 1；否则 0（``NOT_VERIFIED``/``SKIP`` 不令退出码非 0，
  但会在摘要中醒目提示"未验证项"）。

主要输入（环境变量，均可选；缺省则不探测对应项）：
    STAGING_BASE_URL       后端基址，默认 http://127.0.0.1:8080
    FRONTEND_URL           前端基址，默认取 STAGING_BASE_URL 根
    MCP_URL                Remote MCP 基址（可选，做一次 HTTP 可达探测）
    REDIS_URL              redis://[:password@]host:port/db（直连 PING；缺省用 /health/dependencies）
    MYSQL_HOST/MYSQL_PORT  直连 TCP 可达探测（缺省用 /health/dependencies 的 db 项）
    BACKUP_DIR             备份目录（取最新备份文件时间；缺省读 /metrics 的 backup_last_status）
    ALERT_CHANNELS         告警渠道配置（log/webhook/none）——仅报告"配置就绪"，送达需真跑
    HEALTH_TIMEOUT_SECONDS 单项 HTTP 超时，默认 5

用法：
    python scripts/ops/staging_health_check.py                 # 巡检（默认 http://127.0.0.1:8080）
    STAGING_BASE_URL=https://staging.example.com \
      python scripts/ops/staging_health_check.py --json-out ops_health.json

真实 Redis/MySQL/Docker/前端/告警送达 = 需在具备对应基础设施的主机复跑；本脚本不臆造 PASS。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

PASS = "PASS"
FAIL = "FAIL"
NOT_VERIFIED = "NOT_VERIFIED"
SKIP = "SKIP"

_ORDER = {PASS: 0, SKIP: 1, NOT_VERIFIED: 2, FAIL: 3}


@dataclass
class Check:
    component: str
    status: str
    detail: str


def _timeout() -> float:
    try:
        return float(os.environ.get("HEALTH_TIMEOUT_SECONDS", "5"))
    except ValueError:
        return 5.0


def http_get(url: str, timeout: float | None = None) -> tuple[int | None, bytes, str]:
    """返回 (status_code, body, error)。错误时 status_code=None，error 非空。"""
    req = urllib.request.Request(url, method="GET", headers={"Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout or _timeout()) as resp:
            return int(resp.getcode()), resp.read(), ""
    except urllib.error.HTTPError as exc:  # 有响应但非 2xx
        try:
            body = exc.read()
        except Exception:  # noqa: BLE001
            body = b""
        return int(exc.code), body, f"HTTP {exc.code}"
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        # 仅保留稳定的异常类名，避免把本地化的 OS 错误文案写入报告（跨平台/编码友好）
        return None, b"", f"unreachable ({type(reason).__name__})"
    except Exception as exc:  # noqa: BLE001
        return None, b"", f"{type(exc).__name__}"


def _json_body(body: bytes) -> dict | None:
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None


def _tcp_reachable(host: str, port: int, timeout: float) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, "tcp connect ok"
    except Exception as exc:  # noqa: BLE001
        return False, f"tcp connect failed: {type(exc).__name__}"


# ---------------------------------------------------------------------------
# 各组件探测
# ---------------------------------------------------------------------------
def check_backend(base: str) -> list[Check]:
    checks: list[Check] = []
    # 存活探针：仅进程；期望 200
    code, body, err = http_get(f"{base}/health/live")
    if code == 200:
        checks.append(Check("backend.liveness", PASS, "/health/live -> 200"))
    elif code is None:
        checks.append(Check("backend.liveness", NOT_VERIFIED, f"/health/live 不可达（{err}）"))
    else:
        checks.append(Check("backend.liveness", FAIL, f"/health/live -> {code}"))

    # 就绪探针：关键依赖 DB+Redis；200=ready，503=未就绪（不是脚本错误，是真实故障）
    code, body, err = http_get(f"{base}/health/ready")
    if code == 200:
        checks.append(Check("backend.readiness", PASS, "/health/ready -> 200"))
    elif code == 503:
        jb = _json_body(body) or {}
        failing = [k for k, v in (jb.get("checks") or {}).items()
                   if str((v or {}).get("status")) != "ok"]
        checks.append(Check("backend.readiness", FAIL,
                            f"/health/ready -> 503（未就绪，依赖异常: {failing or '未知'}）"))
    elif code is None:
        checks.append(Check("backend.readiness", NOT_VERIFIED, f"/health/ready 不可达（{err}）"))
    else:
        checks.append(Check("backend.readiness", FAIL, f"/health/ready -> {code}"))
    return checks


def check_dependencies(base: str) -> list[Check]:
    """从 /health/dependencies 读取 db/redis/worker/beat/llm_provider 的真实逐项状态。"""
    code, body, err = http_get(f"{base}/health/dependencies")
    if code is None:
        return [
            Check(f"dependency.{n}", NOT_VERIFIED, f"/health/dependencies 不可达（{err}）")
            for n in ("db", "redis", "worker", "beat", "llm_provider")
        ]
    jb = _json_body(body)
    if not isinstance(jb, dict) or "checks" not in jb:
        return [Check("dependency", FAIL, f"/health/dependencies 返回非预期结构（{code}）")]
    labels = {
        "db": "MySQL",
        "redis": "Redis",
        "worker": "Celery Worker",
        "beat": "Celery Beat",
        "llm_provider": "LLM Provider",
    }
    out: list[Check] = []
    for name, label in labels.items():
        c = (jb.get("checks") or {}).get(name) or {}
        st = str(c.get("status", "unknown"))
        role = "关键" if name in ("db", "redis") else "非关键"
        detail = f"{label}（{role}）status={st}"
        cdetail = c.get("detail")
        if cdetail:
            detail += f" | {cdetail}"
        if st == "ok":
            out.append(Check(f"dependency.{name}", PASS, detail))
        elif st == "down":
            # 关键依赖 down = 故障(FAIL)；非关键 down = 降级(FAIL 仅当关键)；此处按真实语义：
            out.append(Check(f"dependency.{name}", FAIL if role == "关键" else NOT_VERIFIED, detail))
        elif st == "unknown":
            out.append(Check(f"dependency.{name}", NOT_VERIFIED, detail))
        else:
            out.append(Check(f"dependency.{name}", NOT_VERIFIED, detail))
    return out


def check_metrics(base: str) -> list[Check]:
    """监控：/metrics 可抓取（Prometheus 文本）。备份状态从指标中读取。"""
    code, body, err = http_get(f"{base}/metrics")
    if code == 200 and body:
        text = body.decode("utf-8", "replace")
        # 粗略判断指标族存在性
        families = [m for m in ("http_requests_total", "dependency_up", "celery_tasks_total",
                                "llm_requests_total") if m in text]
        detail = f"/metrics -> 200（families: {families or '未匹配到常见指标族'}）"
        checks = [Check("monitoring.metrics", PASS if families else NOT_VERIFIED, detail)]
        # 备份状态（若指标里有 backup_last_status）
        for line in text.splitlines():
            if line.startswith("backup_last_status"):
                val = line.rsplit(" ", 1)[-1].strip()
                checks.append(Check("backup.last_status",
                                    PASS if val not in ("0", "0.0") else FAIL,
                                    f"backup_last_status={val}（1=最近备份成功）"))
                break
        return checks
    if code is None:
        return [
            Check("monitoring.metrics", NOT_VERIFIED, f"/metrics 不可达（{err}）"),
        ]
    if code == 404:
        return [Check("monitoring.metrics", NOT_VERIFIED, "/metrics -> 404（可能已禁用 METRICS_ENABLED）")]
    return [Check("monitoring.metrics", FAIL, f"/metrics -> {code}")]


def check_frontend() -> Check:
    url = os.environ.get("FRONTEND_URL") or os.environ.get("STAGING_BASE_URL") or "http://127.0.0.1:8080"
    code, _body, err = http_get(url)
    if code is None:
        return Check("frontend", NOT_VERIFIED, f"前端 {url} 不可达（{err}）")
    if 200 <= code < 400:
        return Check("frontend", PASS, f"前端 {url} -> {code}")
    return Check("frontend", FAIL, f"前端 {url} -> {code}")


def check_mcp() -> Check:
    url = os.environ.get("MCP_URL")
    if not url:
        return Check("mcp", SKIP, "未配置 MCP_URL（跳过；MCP 无桌面/无实例时无法验证）")
    code, _body, err = http_get(url)
    if code is None:
        return Check("mcp", NOT_VERIFIED, f"MCP {url} 不可达（{err}）")
    # MCP 多为 SSE/JSON-RPC，端点根返回 200/4xx 均表示"进程可达"；语义级 ping 需客户端
    return Check("mcp", PASS if code is not None else NOT_VERIFIED,
                 f"MCP {url} 可达（HTTP {code}；RPC 级 ping 需 MCP 客户端，未验证）")


def check_redis_direct() -> list[Check]:
    url = os.environ.get("REDIS_URL")
    if not url:
        return []  # 由 /health/dependencies 的 redis 项覆盖
    try:
        import redis  # 延迟导入
    except Exception as exc:  # noqa: BLE001
        return [Check("redis.direct", NOT_VERIFIED, f"redis 库不可用（{type(exc).__name__}）")]
    try:
        client = redis.Redis.from_url(url, socket_connect_timeout=_timeout())
        pong = client.ping()
        return [Check("redis.direct", PASS if pong else FAIL, "直连 PING -> PONG" if pong else "PING 未返回真值")]
    except Exception as exc:  # noqa: BLE001
        return [Check("redis.direct", NOT_VERIFIED, f"直连 Redis 失败（{type(exc).__name__}）")]


def check_mysql_tcp() -> list[Check]:
    host = os.environ.get("MYSQL_HOST")
    if not host:
        return []
    port = int(os.environ.get("MYSQL_PORT", "3306") or 3306)
    ok, detail = _tcp_reachable(host, port, _timeout())
    return [Check("mysql.tcp", PASS if ok else NOT_VERIFIED, f"{host}:{port} {detail}")]


def check_alerting() -> Check:
    channels = (os.environ.get("ALERT_CHANNELS") or "log").strip()
    webhook = bool((os.environ.get("ALERT_WEBHOOK_URL") or "").strip())
    if channels == "none":
        return Check("alerting", NOT_VERIFIED, "ALERT_CHANNELS=none（告警关闭）")
    cfg = f"ALERT_CHANNELS={channels}" + ("；webhook 已配置" if webhook else "")
    return Check("alerting", NOT_VERIFIED,
                 f"配置就绪（{cfg}）；端到端告警送达需在真实故障演练中验证（不伪造 PASS）")


def check_backup_dir() -> Check:
    d = os.environ.get("BACKUP_DIR")
    if not d:
        return Check("backup.dir", SKIP, "未配置 BACKUP_DIR（备份新鲜度依赖 /metrics 的 backup_last_status）")
    p = Path(d)
    if not p.is_dir():
        return Check("backup.dir", FAIL, f"备份目录不存在: {d}")
    files = sorted(p.glob("**/*"), key=lambda f: f.stat().st_mtime if f.is_file() else 0)
    files = [f for f in files if f.is_file()]
    if not files:
        return Check("backup.dir", NOT_VERIFIED, f"备份目录为空: {d}")
    latest = max(files, key=lambda f: f.stat().st_mtime)
    age_h = (time.time() - latest.stat().st_mtime) / 3600.0
    status = PASS if age_h <= 26 else NOT_VERIFIED  # 日备；>26h 视为可能过期
    return Check("backup.dir", status, f"最新备份 {latest.name}（{age_h:.1f}h 前）")


# ---------------------------------------------------------------------------
# 编排
# ---------------------------------------------------------------------------
def run() -> list[Check]:
    base = (os.environ.get("STAGING_BASE_URL") or "http://127.0.0.1:8080").rstrip("/")
    checks: list[Check] = []
    checks.extend(check_backend(base))
    checks.extend(check_dependencies(base))
    checks.extend(check_redis_direct())
    checks.extend(check_mysql_tcp())
    checks.extend(check_metrics(base))
    checks.append(check_frontend())
    checks.append(check_mcp())
    checks.append(check_alerting())
    checks.append(check_backup_dir())
    return checks


def _print_report(checks: list[Check], base: str) -> int:
    width = max(len(c.component) for c in checks) + 2
    print("=" * 100)
    print(f"P2.12 staging 健康巡检  base={base}  {datetime.now(timezone.utc).isoformat()}")
    print("=" * 100)
    for c in checks:
        print(f"{c.component:<{width}} [{c.status:<12}] {c.detail}")
    print("-" * 100)
    counts: dict[str, int] = {}
    for c in checks:
        counts[c.status] = counts.get(c.status, 0) + 1
    print("汇总：", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    fails = [c for c in checks if c.status == FAIL]
    nv = [c for c in checks if c.status in (NOT_VERIFIED, SKIP)]
    if fails:
        print(f"\n[FAIL] 存在 {len(fails)} 个 FAIL（真实故障，需处置）：")
        for c in fails:
            print(f"   - {c.component}: {c.detail}")
    if nv:
        print(f"\n[WARN] 存在 {len(nv)} 个未验证/跳过项（本机无对应基础设施时属正常，禁止当作 PASS）：")
        for c in nv:
            print(f"   - {c.component}: {c.detail}")
    if not fails and not nv:
        print("\n[OK] 全部组件 PASS。")
    print("=" * 100)
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认 GBK，中文/符号易触发 UnicodeEncodeError；统一改 UTF-8 输出。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - 非 TextIOWrapper 或旧版本忽略
            pass
    parser = argparse.ArgumentParser(description="P2.12 staging 健康巡检（只读）")
    parser.add_argument("--json-out", default=None, help="将结构化巡检结果写入指定 JSON 文件")
    args = parser.parse_args(argv)

    base = (os.environ.get("STAGING_BASE_URL") or "http://127.0.0.1:8080").rstrip("/")
    checks = run()
    exit_code = _print_report(checks, base)

    if args.json_out:
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "base_url": base,
            "checks": [asdict(c) for c in checks],
            "summary": {
                "pass": sum(1 for c in checks if c.status == PASS),
                "fail": sum(1 for c in checks if c.status == FAIL),
                "not_verified": sum(1 for c in checks if c.status == NOT_VERIFIED),
                "skip": sum(1 for c in checks if c.status == SKIP),
            },
            "note": "真实 Redis/MySQL/Docker/前端/告警送达需在具备对应基础设施的主机复跑；本报告不臆造 PASS。",
        }
        Path(args.json_out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[报告已写入] {args.json_out}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
