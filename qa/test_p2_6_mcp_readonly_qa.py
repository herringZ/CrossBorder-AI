"""P2.6-006 QA · MCP 只读业务工具静态安全断言（QA-OWNED，backend venv 可运行）。

在不依赖 MCP 运行时（``httpx2`` / ``mcp`` SDK 仅在 mcp/.venv 可用的前提下）的情况下，
对 MCP 源码做**独立静态/AST 复核**，锁定「只读、无任意写/execute/SQL/HTTP 绕过、
不接受 org 参数（租户仅服务端解析）、无 DB 直连」等安全不变量。

功能可用性（真实调用 6 个只读工具、错误/超时/脱敏/追踪）由配套脚本
``qa/verify_p2_6_mcp_readonly.py`` 在 mcp venv 下独立执行（本文件不含运行时依赖）。

真实环境 = NOT VERIFIED：真实 Shopee / 真实 MySQL8 / Redis 未验证；本文件仅静态复核源码契约。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MCP_DIR = REPO / "mcp"
BIZ_CLIENT = MCP_DIR / "server" / "biz_client.py"
BIZ_TOOLS = MCP_DIR / "server" / "biz_tools.py"
APP = MCP_DIR / "server" / "app.py"

BIZ_TOOL_NAMES = {
    "list_stores",
    "list_products",
    "get_product",
    "list_orders",
    "get_order",
    "get_inventory",
    # P2.8-06：只读同步查询 + 受控只读同步触发（固定 POST，无平台写）
    "list_sync_tasks",
    "get_sync_task",
    "trigger_sync",
    # P2.9-08：只读业务统计工具（薄封装后端 /api/v1/stats，无 DB 直连/无写）
    "get_store_overview",
    "get_product_statistics",
    "get_order_statistics",
    "list_low_stock_items",
}
ORG_PARAM_NAMES = {"org", "org_id", "organization_id"}


def _read(p: Path) -> str:
    assert p.exists(), f"missing source file: {p}"
    return p.read_text(encoding="utf-8")


def _module(p: Path) -> ast.Module:
    return ast.parse(_read(p))


# ---------------------------------------------------------------------------
# 1) 只读客户端：仅 GET，无 post/put/delete/patch/request
# ---------------------------------------------------------------------------
def test_biz_client_uses_only_get() -> None:
    src = _read(BIZ_CLIENT)
    assert re.search(r"client\.get\(", src), "biz_client 必须通过 httpx GET 调用后端只读接口"
    # P2.8-06：仅允许「受控只读同步触发」的固定 POST（/api/v1/sync/jobs）；其余写/任意方法一律禁止。
    forbidden = re.search(r"client\.(put|delete|patch|request|stream)\(", src)
    assert forbidden is None, f"biz_client 不得有任意/写 HTTP 方法调用: {forbidden}"
    assert len(re.findall(r"client\.post\(", src)) == 1, "client.post 仅允许在 _post 中出现一次"
    assert '_post("/api/v1/sync/jobs"' in src, "受控 POST 必须只调用固定 /api/v1/sync/jobs"


def test_biz_client_methods_all_readonly() -> None:
    tree = _module(BIZ_CLIENT)
    cls = next((n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
                and n.name == "BizApiClient"), None)
    assert cls is not None, "未找到 BizApiClient 类"
    method_names = [n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    stats_client_methods = {
        "stats_overview", "stats_products", "stats_orders", "stats_low_stock", "stats_sync",
    }
    # P2.10-09：AI 分析/建议/报告（只读；generate_operation_report 仅写报告记录不改业务数据）
    ai_client_methods = {
        "analytics_store", "analytics",
        "list_operation_suggestions", "list_operation_reports", "generate_operation_report",
    }
    allowed = (
        {"__init__", "_get", "_post", "_error_from_response"}
        | BIZ_TOOL_NAMES
        | stats_client_methods
        | ai_client_methods
    )
    unexpected = [m for m in method_names if m not in allowed]
    assert not unexpected, f"BizApiClient 出现非只读方法: {unexpected}"
    for m in method_names:
        assert not re.search(r"(write|create|update|delete|execute|sql|shell|run_)", m.lower()), (
            f"BizApiClient 方法名疑似写能力: {m}"
        )


def test_biz_client_requires_token_failclosed() -> None:
    src = _read(BIZ_CLIENT)
    # 未配置 BIZ_API_TOKEN 时 fail-closed，绝不发起匿名请求
    assert "if not self.token" in src
    assert "credential_unavailable" in src


def test_biz_client_error_status_map_semantics() -> None:
    src = _read(BIZ_CLIENT)
    for token in (
        '429: "rate_limited"',
        '504: "upstream_timeout"',
        '403: "forbidden"',
        '404: "not_found"',
        '409: "store_not_authorized"',
        '422: "validation_error"',
    ):
        assert token in src, f"错误码映射缺失: {token}"
    # 超时 -> upstream_timeout（fail-closed）
    assert "upstream_timeout" in src and "TimeoutException" in src


# ---------------------------------------------------------------------------
# 2) 业务工具注册：恰好 6 个只读工具（无写/execute/sql/http）
# ---------------------------------------------------------------------------
def _tool_spec_names(tree: ast.Module) -> list[str]:
    def _extract(node) -> list[str] | None:
        if isinstance(node, ast.List):
            names: list[str] = []
            for elt in node.elts:
                if isinstance(elt, ast.Tuple) and elt.elts:
                    first = elt.elts[0]
                    if isinstance(first, ast.Name):
                        names.append(first.id)
                    elif isinstance(first, ast.Constant):
                        names.append(str(first.value))
            return names
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "TOOL_SPECS":
                    names = _extract(node.value)
                    if names is not None:
                        return names
        elif isinstance(node, ast.AnnAssign):
            tgt = node.target
            if isinstance(tgt, ast.Name) and tgt.id == "TOOL_SPECS":
                names = _extract(node.value)
                if names is not None:
                    return names
    raise AssertionError("未找到 TOOL_SPECS 定义")


def test_tool_specs_readonly_and_controlled_sync() -> None:
    tree = _module(BIZ_TOOLS)
    names = set(_tool_spec_names(tree))
    assert names == BIZ_TOOL_NAMES, f"业务工具集合不符: {names}"
    readonly = {
        "list_stores", "list_products", "get_product",
        "list_orders", "get_order", "get_inventory",
        "list_sync_tasks", "get_sync_task",
        "get_store_overview", "get_product_statistics",
        "get_order_statistics", "list_low_stock_items",
    }
    controlled = {"trigger_sync"}  # 受控只读同步触发（固定 POST，无平台写）
    assert readonly | controlled == BIZ_TOOL_NAMES
    for n in readonly:
        assert n.startswith(("list_", "get_")), f"只读工具应为 list_/get_: {n}"
    for n in names:
        assert not re.search(r"(write|create|update|delete|execute|sql|shell|run_|http_)", n), (
            f"出现非只读/任意工具名: {n}"
        )


def test_biz_tool_functions_exist_and_no_org_param() -> None:
    tree = _module(BIZ_TOOLS)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for name in BIZ_TOOL_NAMES:
        fn = funcs.get(name)
        assert fn is not None, f"缺少工具函数: {name}"
        args = [a.arg for a in fn.args.args] + [a.arg for a in fn.args.kwonlyargs]
        leaked = ORG_PARAM_NAMES & set(args)
        assert not leaked, f"工具 {name} 暴露 org 参数（租户必须服务端解析）: {leaked}"


def test_biz_tools_no_generic_execute_or_db() -> None:
    for p in (BIZ_TOOLS, BIZ_CLIENT, APP):
        src = _read(p)
        for bad in ("import sqlalchemy", "from app.", "Session(", "create_engine",
                    ".execute(", "subprocess", "os.system", "eval(", "exec("):
            assert bad not in src, f"{p.name} 出现禁止的 DB/通用执行能力: {bad}"


# ---------------------------------------------------------------------------
# 3) MCP server 仅注册 system_ping 一个显式工具 + 6 只读业务工具
# ---------------------------------------------------------------------------
def test_app_registers_only_system_ping_tool() -> None:
    tree = _module(APP)
    tool_funcs = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                text = ast.dump(dec)
                if "'tool'" in text or '"tool"' in text:
                    tool_funcs.append(node.name)
    assert tool_funcs == ["system_ping"], f"app.py 显式 @mcp.tool 应仅 system_ping: {tool_funcs}"
    src = _read(APP)
    assert "register_biz_tools(mcp)" in src, "app.py 必须注册只读业务工具"


def test_envelope_contract_structured() -> None:
    src = _read(BIZ_TOOLS)
    for key in ('"ok"', '"tool"', '"request_id"', '"source"', '"data"', '"error"'):
        assert key in src, f"结构化信封缺少字段: {key}"
    assert "internal-business-api" in src


def test_no_org_not_trusting_client_side() -> None:
    """工具层不发/不接收 org；biz_client 路径不含 org/organization_id 查询构造。"""
    src_client = _read(BIZ_CLIENT)
    # 业务路径均为 /api/v1/stores/... 且参数表不含 org
    assert "/api/v1/stores" in src_client
    for bad in ('"org"', '"organization_id"', '"org_id"', "organization_id="):
        assert bad not in src_client, f"biz_client 不应携带 org 参数: {bad}"
