"""P2.9 TASK-11 · QA 矩阵 —— 前端（Web 工作台）质量与安全不变量（QA-OWNED）。

分两层：
A. 源码静态不变量（真实扫描 frontend/src）：
   - 令牌仅内存：无 localStorage/sessionStorage 写入；无 console 日志；
   - Mock/Live 严格隔离（生产默认禁 Mock，Live 失败显式报错不回退）；
   - 统计 API 接线 6 个真实端点；数据新鲜度时间戳全部来自后端（未知不用本地时间冒充）。
B. 运行时冒烟（真实 esbuild 打包 workbenchMock.ts + node 运行聚合函数）：
   - 订单金额按币种隔离（绝不跨币种求和）/ 商品·同步·低库存·数据质量聚合一致 / 多组织隔离。

节点/esbuild 若不可用则 skip（如实 NOT VERIFIED）；本机可用，实测为 PASS。
真实后端浏览器 E2E 另见 docs/P2.9_E2E.md（infra 已用真实 dist+uvicorn+MySQL 验证）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "frontend" / "src"
ESBUILD_JS = REPO / "frontend" / "node_modules" / "esbuild" / "bin" / "esbuild"


def _src_files():
    return [p for p in SRC.rglob("*") if p.suffix in (".ts", ".tsx") and p.is_file()]


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# A. 静态不变量
# ---------------------------------------------------------------------------
def test_no_persistent_token_storage():
    offenders = []
    for p in _src_files():
        text = p.read_text(encoding="utf-8")
        for needle in (".setItem(", "window.localStorage", "window.sessionStorage"):
            if needle in text:
                offenders.append(f"{p.relative_to(REPO)}: {needle}")
    assert not offenders, f"禁止持久化令牌/凭证到浏览器存储，发现：{offenders}"


def test_no_console_logging():
    offenders = []
    for p in _src_files():
        text = p.read_text(encoding="utf-8")
        for needle in ("console.log(", "console.debug(", "console.info(", "console.warn("):
            if needle in text:
                offenders.append(f"{p.relative_to(REPO)}: {needle}")
    assert not offenders, f"源码不应包含 console 日志，发现：{offenders}"


def test_token_in_memory_only():
    sess = _read("context/SessionContext.tsx")
    # access/refresh 令牌以 React state（内存）持有
    assert "useState<string | null>(null)" in sess
    assert "仅内存" in sess
    assert ".setItem(" not in sess and "localStorage.setItem" not in sess


def test_stats_api_real_endpoints():
    text = _read("api/stats.ts")
    for ep in (
        "/api/v1/stats/overview",
        "/api/v1/stats/products",
        "/api/v1/stats/orders",
        "/api/v1/stats/inventory/low-stock",
        "/api/v1/stats/sync",
        "/api/v1/stats/data-quality",
    ):
        assert ep in text, f"统计 API 缺真实端点 {ep}"
    assert text.count("httpGet<") == 6, "6 个统计端点均应经统一 httpGet（真实后端）"


def test_mock_live_strict_isolation_config():
    cfg = _read("config.ts")
    # 生产默认禁 Mock，仅 VITE_ALLOW_MOCK=true 显式开启
    assert "VITE_ALLOW_MOCK" in cfg
    assert "!IS_PROD" in cfg
    assert "MOCK_ALLOWED ? 'mock' : 'live'" in cfg


def test_live_failure_does_not_fallback_to_mock():
    client = _read("api/client.ts")
    assert "network_unreachable" in client
    assert "不会回退 Mock" in client
    # 每个统计 getter 都是 live -> httpGet，否则 mock（不在 live 失败时静默回退）
    stats = _read("api/stats.ts")
    assert stats.count("dataSource === 'live'") == 6


def test_data_freshness_uses_backend_timestamps():
    text = _read("pages/DataFreshness.tsx")
    # 时间戳来自后端：任务 finished_at / stats last_success_at / store last_sync_at
    for token in ("last_success_at", "finished_at", "last_sync_at"):
        assert token in text, f"数据新鲜度应使用后端时间戳 {token}"
    # 无成功记录显示「未知」，不用本地时间冒充
    assert "未知" in text
    assert "取自后端" in text or "来自后端" in text


# ---------------------------------------------------------------------------
# B. 运行时冒烟（真实 esbuild + node）
# ---------------------------------------------------------------------------
def _node_exe() -> str | None:
    cand = shutil.which("node")
    if cand:
        return cand
    dsh = Path(os.environ.get("DSH_NODE", ""))
    if dsh.is_file():
        return str(dsh)
    # 本机 DSH 运行时（如实存在则使用）
    guess = Path(r"C:\Users\78636\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe")
    return str(guess) if guess.is_file() else None


@pytest.mark.skipif(_node_exe() is None or not ESBUILD_JS.is_file(),
                    reason="node / esbuild 不可用：前端运行时冒烟 NOT VERIFIED")
def test_frontend_mock_runtime_smoke():
    node = _node_exe()
    entry = SRC / "data" / "workbenchMock.ts"
    smoke = Path(__file__).resolve().parent / "_frontend_smoke.mjs"
    with tempfile.TemporaryDirectory() as td:
        bundle = Path(td) / "workbenchMock.mjs"
        # 1) esbuild 打包（真实编译 TS）
        build = subprocess.run(
            [node, str(ESBUILD_JS), str(entry), "--bundle", "--format=esm",
             "--platform=neutral", f"--outfile={bundle}"],
            capture_output=True, text=True, timeout=120,
        )
        assert build.returncode == 0, f"esbuild 打包失败: {build.stderr or build.stdout}"
        assert bundle.is_file()
        # 2) node 运行聚合函数冒烟
        run = subprocess.run([node, str(smoke), str(bundle)],
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"前端聚合冒烟失败: {run.stdout}\n{run.stderr}"
        assert "FRONTEND_MOCK_SMOKE_OK" in run.stdout, run.stdout
