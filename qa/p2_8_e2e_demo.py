"""P2.8-07 端到端验收 Demo（场景 A–F）— QA 真实进程 / 真实 HTTP。

启动**真实后端进程**（``qa/_serve_p2_8.py``：真实 FastAPI app + 内存 SQLite + MockShopeeClient），
通过**真实 HTTP** 驱动 P2.8 关键链路，逐项打印 PASS/FAIL：

  A 新用户：注册(open)/登录/建组织/绑设备/刷新轮换保持/登出旧 Token 失效
  B 加店铺：OAuth 新增授权 / Local·CB / 凭证(只写不可回读)/测试连接(mock 明示)/重授权/解绑/无凭证拒绝
  C 同步：商品/订单/库存 触发+状态+列表+幂等(重复不重复记录)+去重
  D Agent 只读分析：查店铺/商品/最近订单(PII 脱敏)/库存不足/最近同步/近一天订单统计
  E 多租户安全：A/B 互不可见 + 移除 Membership 禁访 + 设备撤销旧凭证失效
  F 异常恢复：Token 失效 / 无效 Token 拒绝（限流/Redis/超时/Worker/DB 见 pytest 套件）

真实 MySQL8 / Redis / Celery Worker / 真实 Shopee 联调 = **NOT VERIFIED**（SQLite + Mock）。

运行（Python 3.12，仓库根目录）：
    .venv312\\Scripts\\python.exe qa\\p2_8_e2e_demo.py
退出码 0 仅当全部检查通过。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
SERVE = os.path.join(HERE, "_serve_p2_8.py")
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from _p2_8_seed import (  # noqa: E402
    LOW_STOCK_THRESHOLD,
    PASSWORD,
    STORE_A,
    STORE_B,
    STORE_NOACC,
)

JWT_SECRET = "p28-qa-demo-jwt-secret"
REDIRECT_URI = "http://127.0.0.1:9999/callback"

results: list[tuple[str, str, bool, str]] = []


def record(scenario: str, name: str, ok: bool, evidence: str = "") -> None:
    results.append((scenario, name, bool(ok), evidence))
    print(("PASS" if ok else "FAIL") + f"  [{scenario}] {name}" + (f"  | {evidence}" if evidence else ""), flush=True)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout_s: float = 90.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code < 500:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return False


def _req(method: str, url: str, *, headers=None, params=None, json_body=None):
    r = httpx.request(method, url, headers=headers, params=params, json=json_body, timeout=25.0)
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        body = {"__raw__": r.text}
    return r.status_code, body


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _login(base: str, email: str, password: str = PASSWORD):
    return _req("POST", f"{base}/api/v1/auth/login", json_body={"email": email, "password": password})


def _access(base: str, email: str, password: str = PASSWORD) -> str | None:
    st, body = _login(base, email, password)
    return body.get("access_token") if st == 200 else None


def _ids(body: dict) -> list:
    return [it.get("id") for it in (body.get("items") or [])]


def run(base: str) -> None:
    # ===================== 场景 A：新用户 ===================== #
    email = "demo-newbie@example.com"
    st, body = _req("POST", f"{base}/api/v1/auth/register",
                    json_body={"email": email, "password": "NewbiePwd1!", "display_name": "Demo Newbie"})
    record("A", "开放注册成功（创建个人组织，owner）",
           st == 201 and (body.get("active_org") or {}).get("role") == "owner",
           f"http={st} active_org={(body.get('active_org') or {}).get('org_ref')}")

    st, body = _login(base, email, "NewbiePwd1!")
    token = body.get("access_token")
    me_st, me = _req("GET", f"{base}/api/v1/auth/me", headers=_bearer(token)) if token else (0, {})
    record("A", "登录 + /auth/me 当前用户正确",
           st == 200 and me_st == 200 and (me.get("user") or {}).get("email") == email,
           f"login={st} me={me_st}")

    old_refresh = (body or {}).get("refresh_token")
    st, rot = _req("POST", f"{base}/api/v1/auth/refresh", json_body={"refresh_token": old_refresh})
    ok_rot = st == 200 and rot.get("refresh_token") and rot.get("access_token")
    acc_ok = _req("GET", f"{base}/api/v1/auth/me", headers=_bearer(rot.get("access_token"))) [0] == 200 if ok_rot else False
    reuse_st, reuse = _req("POST", f"{base}/api/v1/auth/refresh", json_body={"refresh_token": old_refresh})
    record("A", "刷新轮换保持 + 旧 refresh 重放→整族撤销 401",
           ok_rot and acc_ok and reuse_st == 401 and reuse.get("code") == "token_revoked",
           f"rotate={st} reuse={reuse_st} code={reuse.get('code')}")

    st, lb = _login(base, email, "NewbiePwd1!")
    st2, _ = _req("POST", f"{base}/api/v1/auth/logout", json_body={"refresh_token": (lb or {}).get("refresh_token")})
    st3, _ = _req("POST", f"{base}/api/v1/auth/refresh", json_body={"refresh_token": (lb or {}).get("refresh_token")})
    record("A", "登出后旧 refresh Token 失效 401", st == 200 and st2 == 200 and st3 == 401,
           f"login={st} logout={st2} refresh_after={st3}")

    token = _access(base, email, "NewbiePwd1!")
    st, org = _req("POST", f"{base}/api/v1/orgs", headers=_bearer(token), json_body={"name": "Demo Second Co"})
    st2, orgs = _req("GET", f"{base}/api/v1/orgs", headers=_bearer(token))
    refs = {o.get("org_ref") for o in (orgs.get("items") or [])}
    record("A", "建组织成功且组织列表含新组织（≥2）",
           st == 201 and org.get("org_ref") in refs and len(refs) >= 2,
           f"create={st} org_ref={org.get('org_ref')} refs={sorted(refs)}")

    st, pc = _req("POST", f"{base}/api/v1/identity/devices/pairing-codes", headers=_bearer(token), json_body={})
    code = (pc or {}).get("pairing_code")
    st2, pair = _req("POST", f"{base}/api/v1/identity/devices/pair",
                     json_body={"pairing_code": code, "device_name": "Demo Device", "platform": "dsh"})
    secret = (pair or {}).get("device_credential")
    st3, mt = _req("POST", f"{base}/api/v1/identity/mcp/token",
                   headers={"Authorization": f"Device {secret}"})
    mcp_token = (mt or {}).get("access_token")
    st4 = _req("GET", f"{base}/api/v1/auth/me", headers=_bearer(mcp_token))[0] if mcp_token else 0
    record("A", "绑设备：配对码→设备凭证→换取用户 JWT→可访问",
           st == 201 and st2 == 201 and st3 == 200 and st4 == 200,
           f"code={st} pair={st2} token={st3} me={st4}")

    # ===================== 场景 B：加店铺 ===================== #
    ha = _bearer(_access(base, "owner-a@example.com"))
    hb = _bearer(_access(base, "owner-b@example.com"))
    st, auth = _req("GET", f"{base}/api/v1/stores/{STORE_A}/authorization", headers=ha)
    st2, authb = _req("GET", f"{base}/api/v1/stores/{STORE_B}/authorization", headers=hb)
    record("B", "店铺类型 Local|CB（A=跨境 cross_border；B=本地 local）",
           st == 200 and auth.get("shop_type") == "cross_border"
           and st2 == 200 and authb.get("shop_type") == "local",
           f"A={auth.get('shop_type')} B={authb.get('shop_type')}")

    st, oz = _req("GET", f"{base}/api/v1/oauth/authorize", headers=ha, params={"redirect_uri": REDIRECT_URI})
    state = (oz or {}).get("state")
    record("B", "OAuth authorize 返回 state（不含任何 Token）",
           st == 200 and bool(state) and "access_token" not in str(oz),
           f"http={st} has_state={bool(state)}")

    st, cb = _req("GET", f"{base}/api/v1/oauth/callback", headers=ha,
                  params={"code": "QADEMO-" + uuid.uuid4().hex[:10], "state": state,
                          "shop_id": "770001", "redirect_uri": REDIRECT_URI})
    new_store = (cb or {}).get("store_id")
    st2, stores = _req("GET", f"{base}/api/v1/stores", headers=ha)
    record("B", "OAuth callback 新增并授权店铺（mock=true）并出现在店铺列表",
           st == 200 and cb.get("status") == "authorized" and cb.get("mock") is True and new_store in _ids(stores),
           f"http={st} status={cb.get('status')} new_store={new_store}")

    st, cred = _req("POST", f"{base}/api/v1/stores/{new_store}/credentials", headers=ha,
                    json_body={"access_token": "DEMO-SECRET-XYZ-999", "refresh_token": "DEMO-REFRESH-ABC-999",
                               "access_expires_in": 3600, "scopes": "product,order"})
    no_plaintext = "DEMO-SECRET-XYZ-999" not in str(cred) and "DEMO-REFRESH-ABC-999" not in str(cred)
    masked = all(str(c.get("masked_value", "")).startswith("***") for c in (cred.get("credentials") or []))
    record("B", "凭证更新：只写不可回读（无明文）+ 掩码安全视图",
           st == 200 and cred.get("has_access_token") is True and no_plaintext and masked,
           f"http={st} has_access_token={cred.get('has_access_token')} masked={masked}")

    st, tc = _req("POST", f"{base}/api/v1/stores/{new_store}/credentials/test", headers=ha)
    record("B", "测试连接：Mock 明确标记 ok/mode=mock/mock=true（无 Secret）",
           st == 200 and tc.get("ok") is True and tc.get("mode") == "mock" and tc.get("mock") is True
           and "DEMO-SECRET-XYZ-999" not in str(tc),
           f"http={st} mode={tc.get('mode')} ok={tc.get('ok')}")

    st, ra = _req("POST", f"{base}/api/v1/stores/{new_store}/reauth", headers=ha)
    st2, ub = _req("POST", f"{base}/api/v1/stores/{new_store}/unbind", headers=ha)
    record("B", "重授权(AUTHORIZING)→解绑(UNAUTHORIZED，撤销凭证)",
           st == 200 and ra.get("status") == "authorizing"
           and st2 == 200 and ub.get("status") == "unauthorized" and (ub.get("credentials_revoked") or 0) >= 1,
           f"reauth={ra.get('status')} unbind={ub.get('status')} revoked={ub.get('credentials_revoked')}")

    st, nc = _req("POST", f"{base}/api/v1/stores/{STORE_NOACC}/credentials/test", headers=ha)
    record("B", "无凭证店铺：测试连接明确拒绝 409（不伪造成功）", st == 409, f"http={st}")

    # ===================== 场景 C：同步 ===================== #
    def _sync(resource, extra=None):
        payload = {"store_id": STORE_A, "resources": [resource], "run_immediately": True}
        if extra:
            payload.update(extra)
        return _req("POST", f"{base}/api/v1/sync/jobs", headers=ha, json_body=payload)

    sync_ok = {}
    for res in ("products", "orders", "inventory"):
        st, sb = _sync(res)
        item = (sb.get("items") or [{}])[0]
        sync_ok[res] = (st == 201 and item.get("status") == "success")
        record("C", f"触发 {res} 同步 → SUCCESS（状态/时间/统计）",
               sync_ok[res] and bool(item.get("started_at")) and bool(item.get("finished_at")),
               f"http={st} status={item.get('status')} stats={item.get('stats', {}).get('created')}")

    st, pr = _req("GET", f"{base}/api/v1/sync/stores/{STORE_A}/synced/products", headers=ha)
    st2, od = _req("GET", f"{base}/api/v1/sync/stores/{STORE_A}/synced/orders", headers=ha)
    st3, iv = _req("GET", f"{base}/api/v1/sync/stores/{STORE_A}/synced/inventory", headers=ha)
    pids = sorted(p.get("item_id") for p in (pr.get("items") or []))
    sns = sorted(o.get("order_sn") for o in (od.get("items") or []))
    avail = {i.get("item_id"): i.get("available") for i in (iv.get("items") or [])}
    pii_ok = all("Alice" not in str(o.get("recipient")) and "Bob" not in str(o.get("recipient"))
                 for o in (od.get("items") or []))
    record("C", "本地镜像列表：商品[1,2,3]/订单[SN1,SN2]/库存(5,3,0)+PII 脱敏",
           st == 200 and st2 == 200 and st3 == 200 and pids == [1, 2, 3]
           and sns == ["SN1", "SN2"] and avail.get(1) == 5 and avail.get(2) == 3 and avail.get(3) == 0 and pii_ok,
           f"pids={pids} sns={sns} avail={avail}")

    # 重复执行不重复记录（再跑一次 products → created=0）
    st, sb = _sync("products")
    item = (sb.get("items") or [{}])[0]
    st2, pr2 = _req("GET", f"{base}/api/v1/sync/stores/{STORE_A}/synced/products", headers=ha)
    record("C", "幂等：重复同步不重复记录（products 仍为 3，第二次 created=0）",
           (item.get("stats") or {}).get("created") == 0 and len(pr2.get("items") or []) == 3,
           f"created_2nd={(item.get('stats') or {}).get('created')} count={len(pr2.get('items') or [])}")

    # 去重（防重复任务）：先建 pending，再重复创建 → 同一任务
    st, j1 = _req("POST", f"{base}/api/v1/sync/jobs", headers=ha,
                  json_body={"store_id": STORE_A, "resources": ["orders"]})
    a1 = (j1.get("items") or [{}])[0]
    st2, j2 = _req("POST", f"{base}/api/v1/sync/jobs", headers=ha,
                   json_body={"store_id": STORE_A, "resources": ["orders"]})
    a2 = (j2.get("items") or [{}])[0]
    record("C", "去重：PENDING 期间重复创建返回同一任务（deduplicated=true）",
           a1.get("id") == a2.get("id") and a2.get("deduplicated") is True,
           f"id1={a1.get('id')} id2={a2.get('id')} dedup={a2.get('deduplicated')}")

    # 部分成功（max_items 截断）
    st, sp = _sync("products", {"scope": {"max_items": 1}})
    item = (sp.get("items") or [{}])[0]
    record("C", "部分成功：max_items=1 截断 → PARTIAL_SUCCESS（truncated）",
           item.get("status") == "partial_success" and (item.get("stats") or {}).get("truncated") is True,
           f"status={item.get('status')} fetched={(item.get('stats') or {}).get('fetched')}")

    # 超时（timeout_seconds<=0 → PARTIAL_SUCCESS + timeout）
    st, so = _sync("inventory", {"scope": {"timeout_seconds": 0}})
    item = (so.get("items") or [{}])[0]
    record("C", "超时：timeout_seconds=0 → PARTIAL_SUCCESS（error=timeout）",
           item.get("status") == "partial_success" and "timeout" in str(item.get("error") or "").lower(),
           f"status={item.get('status')} error={str(item.get('error'))[:40]}")

    # ===================== 场景 D：Agent 只读分析 ===================== #
    st, stores = _req("GET", f"{base}/api/v1/stores", headers=ha)
    record("D", "查店铺（仅本组织，含 store 101）", st == 200 and STORE_A in _ids(stores),
           f"store_ids={_ids(stores)}")

    st, prods = _req("GET", f"{base}/api/v1/stores/{STORE_A}/products", headers=ha, params={"page_size": 100})
    pids = sorted(p.get("item_id") for p in (prods.get("items") or []))
    record("D", "查商品（items [1,2,3]）", st == 200 and pids == [1, 2, 3], f"pids={pids}")

    st, orders = _req("GET", f"{base}/api/v1/stores/{STORE_A}/orders", headers=ha)
    sns = [o.get("order_sn") for o in (orders.get("items") or [])]
    record("D", "最近订单（SN1,SN2）", st == 200 and sns == ["SN1", "SN2"], f"sns={sns}")

    st, od1 = _req("GET", f"{base}/api/v1/stores/{STORE_A}/orders/SN1", headers=ha)
    record("D", "订单详情 PII 脱敏（无明文姓名/电话）",
           st == 200 and (od1.get("recipient_address") or {}).get("masked") is True
           and "Alice Real Name" not in str(od1) and "0900000000" not in str(od1),
           f"masked={(od1.get('recipient_address') or {}).get('masked')}")

    st, inv = _req("GET", f"{base}/api/v1/stores/{STORE_A}/inventory", headers=ha, params={"page_size": 100})
    low = sorted(i.get("item_id") for i in (inv.get("items") or []) if (i.get("available") or 0) < LOW_STOCK_THRESHOLD)
    record("D", f"库存不足（available<{LOW_STOCK_THRESHOLD}）→ item [2,3]", st == 200 and low == [2, 3],
           f"low={low}")

    now_ts = time.time()
    last_day = []
    for sn in sns:
        st, d = _req("GET", f"{base}/api/v1/stores/{STORE_A}/orders/{sn}", headers=ha)
        ct = d.get("create_time")
        if ct is not None and (now_ts - int(ct)) <= 24 * 3600:
            last_day.append(d)
    by_status: dict[str, int] = {}
    for d in last_day:
        k = d.get("order_status") or "UNKNOWN"
        by_status[k] = by_status.get(k, 0) + 1
    record("D", "近一天订单统计（total=1，READY_TO_SHIP=1）",
           len(last_day) == 1 and by_status.get("READY_TO_SHIP") == 1, f"stats={by_status}")

    st, jobs = _req("GET", f"{base}/api/v1/sync/jobs", headers=ha)
    has_recent = any(j.get("resource") == "products" and j.get("status") == "success" for j in (jobs.get("items") or []))
    record("D", "最近同步状态（存在 products SUCCESS 任务）", st == 200 and has_recent,
           f"n={len(jobs.get('items') or [])}")

    # ===================== 场景 E：多租户安全 ===================== #
    st, sa = _req("GET", f"{base}/api/v1/stores", headers=ha)
    st2, sb = _req("GET", f"{base}/api/v1/stores", headers=hb)
    ids_a, ids_b = _ids(sa), _ids(sb)
    record("E", "A/B 店铺互不可见（A 无 201，B 无 101）",
           STORE_A in ids_a and STORE_B not in ids_a and STORE_B in ids_b and STORE_A not in ids_b,
           f"A={ids_a} B={ids_b}")

    st, _ = _req("GET", f"{base}/api/v1/stores/{STORE_B}/products", headers=ha)
    st2, _ = _req("GET", f"{base}/api/v1/stores/{STORE_B}/credentials", headers=ha)
    record("E", "跨租户访问 → 403（商品/凭证端点）", st == 403 and st2 == 403, f"products={st} creds={st2}")

    admin_token = _access(base, "admin-a@example.com")
    before = _req("GET", f"{base}/api/v1/stores", headers=_bearer(admin_token))[0]
    st, _ = _req("DELETE", f"{base}/api/v1/orgs/acme/members/mem_a_admin", headers=ha)
    after = _req("GET", f"{base}/api/v1/stores", headers=_bearer(admin_token))[0]
    record("E", "移除 Membership 后禁访（admin 200→403）",
           before == 200 and st == 200 and after == 403, f"before={before} remove={st} after={after}")

    # 设备撤销 → 旧设备凭证换发 JWT 失效
    st, pc = _req("POST", f"{base}/api/v1/identity/devices/pairing-codes", headers=ha, json_body={})
    code = pc.get("pairing_code")
    st2, pair = _req("POST", f"{base}/api/v1/identity/devices/pair",
                     json_body={"pairing_code": code, "device_name": "Revoke Demo", "platform": "dsh"})
    secret = pair.get("device_credential")
    dev_ref = pair.get("device_ref")
    st3, mt = _req("POST", f"{base}/api/v1/identity/mcp/token", headers={"Authorization": f"Device {secret}"})
    inflight = mt.get("access_token")
    ok_before = _req("GET", f"{base}/api/v1/auth/me", headers=_bearer(inflight))[0] == 200 if inflight else False
    st4, _ = _req("DELETE", f"{base}/api/v1/identity/devices/{dev_ref}", headers=ha)
    st5, after_me = _req("GET", f"{base}/api/v1/auth/me", headers=_bearer(inflight)) if inflight else (0, {})
    record("E", "设备撤销 → 在途设备 JWT 立即失效 401 device_revoked",
           ok_before and st4 == 200 and st5 == 401 and after_me.get("code") == "device_revoked",
           f"before={ok_before} revoke={st4} after={st5} code={after_me.get('code')}")

    # ===================== 场景 F：异常恢复（可进程内复现部分）===================== #
    st, body = _req("GET", f"{base}/api/v1/stores", headers=_bearer("not-a-valid-jwt"))
    record("F", "Token 失效/非法 → 401（拒绝，无数据）", st == 401 and body.get("code") == "unauthorized",
           f"http={st} code={body.get('code')}")
    st, lb = _login(base, "owner-a@example.com")
    rt = (lb or {}).get("refresh_token")
    st2, fb = _req("GET", f"{base}/api/v1/stores", headers=_bearer(rt))
    record("F", "refresh token 不能当访问令牌 → 401", st == 200 and st2 == 401,
           f"login={st} as_access={st2}")
    print("NOTE  [F] 限流(429)/Redis 不可用(503 fail-closed)/超时/Worker 复验/DB 异常 500+恢复 "
          "见 qa/test_p2_8_e2e_acceptance.py（进程内故障注入可复现）；真实 Redis/MySQL8/CeleryWorker 由 TASK-05 infra 验证=NOT VERIFIED(本机)。",
          flush=True)


def main() -> None:
    if not os.path.exists(SERVE):
        print(f"serve harness missing: {SERVE}", file=sys.stderr)
        sys.exit(2)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    log_path = os.path.join(os.environ.get("TEMP", HERE), "p28_e2e_demo_backend.log")
    log = open(log_path, "w", encoding="utf-8")
    proc = None
    try:
        print(f"[e2e] python={sys.version.split()[0]} starting REAL backend on {base}", flush=True)
        proc = subprocess.Popen(
            [sys.executable, SERVE, "--port", str(port), "--secret", JWT_SECRET],
            cwd=REPO, stdout=log, stderr=subprocess.STDOUT,
        )
        if not (_wait_http(f"{base}/health/live", 90) or _wait_http(f"{base}/health", 10)):
            print("[e2e] backend failed to start; log tail:", flush=True)
            log.flush()
            with open(log_path, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-50:]), flush=True)
            sys.exit(1)
        record("SETUP", "真实后端 /health 就绪（真实进程 + 真实 HTTP）", True, base)
        run(base)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()
        log.close()
        print(f"[e2e] stopped backend (log={log_path})", flush=True)

    passed = sum(1 for _, _, ok, _ in results if ok)
    total = len(results)
    print(f"\nP2.8 E2E DEMO SUMMARY {passed}/{total} checks passed", flush=True)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
