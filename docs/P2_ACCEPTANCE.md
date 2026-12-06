# CrossBorder AI · Phase 2（Shopee 台湾专项）本轮验收报告（P2_ACCEPTANCE）

> 任务：**P2-ACCEPT 本轮（研究/设计/CI 骨架）验收汇总与 CTO 提交材料**　执行：**Docs Agent（docs）**
> 依据：CTO《Shopee Taiwan 专项任务书》§8 与 §6（第一/二阶段）；[`P2_PLAN.md`](P2_PLAN.md)、[`P2_TASKS.md`](P2_TASKS.md)。规则：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。
> 口径：**达成 / 部分达成 / NOT VERIFIED / 待凭证**；**绝不把未验证写成已验证**；未执行项不计为通过。

| 项    | 内容                                                                                                                                                                           |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 阶段   | Phase 2 本轮：研究核实 + 数据保护方案/设计 + CI 骨架（**不做完整业务开发**）                                                                                                                            |
| 汇总日期 | 2026-12-06（Asia/Shanghai）                                                                                                                                                    |
| 环境   | Windows / PowerShell；Python 3.12.13（`backend/.venv`）                                                                                                                         |
| 覆盖任务 | P2-001、P2-002、P2-002-QA、P2-003、P2-FIX-01（SEC-P1），本报告=P2-ACCEPT                                                                                                               |
| 当日复跑 | backend `50 passed/3 skipped`；backend PII `11 passed`；platform OAuth `26 passed`；compose 三密钥 `exit 0` / 缺密钥 `exit 1`；**qa 套件 `1 failed/92 passed`（见 §⑤ 说明，SEC-P1 修复后的测试漂移）** |

---

## 一、验收结论摘要

**结论：本轮研究/设计/CI 骨架交付完成，主体「达成」；关键合规与真实链路项为「NOT VERIFIED / 待凭证」，须 CTO 提供资质与验证环境后方可进入第三阶段。**

- 已完成：P2-001（研究，`docs/SHOPEE_TW_ACCESS_RESEARCH.md`）、P2-002（PII 数据保护实现+合成单测，`docs/SHOPEE_TW_DATA_PROTECTION.md`）、P2-002-QA（测试矩阵+合规复核，`docs/QA_STRATEGY_PHASE2.md`）、P2-003（CI 骨架，`.github/workflows/infra-integration.yml` + `docs/P2_INFRA_CI.md`）、P2-FIX-01（SEC-P1 默认脱敏修复）。
- **合规 Blocker（CMP-1）**：90 天规则官方原文/适用范围 **NOT VERIFIED**（SPA 空壳、`shopee.tw` 不可达）——保留，须 Platform/CTO 回填原文并由法务确认。
- **验证 High（VER-1）**：真实 MySQL8 落库/加密 at-rest、Celery Beat 真实触发、Actions 实跑 —— **NOT VERIFIED**（本机无 Docker/虚拟化/远端 runner）。
- **诚实披露**：`SEC-P1`（默认脱敏）已由 P2-FIX-01 修复（默认 `masked=True`）；但 QA 旧用例 `test_default_read_masked_flag_is_false_known_gap` 仍断言旧默认值 `False`，导致当前 `pytest qa` = **1 failed / 92 passed**（测试/doc 漂移，归属 QA 更新，见 §⑤/§⑥）。

---

## 二、① 本轮交付清单与证据路径

| 交付物          | 归属       | 说明                                                                                   | 证据路径                                                                                                                                                                                                      |
| ------------ | -------- | ------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| TW 资格与接口研究   | Platform | A 资格 / B 授权 / C API / D 90 天 / E UNVERIFIED / F URL / G 结论；71 官方 URL、48 处 UNVERIFIED | [`docs/SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md)                                                                                                                                       |
| TW 数据保护方案+实现 | Backend  | PII 独立表+加密、90 天清理机制、禁存标签、访问控制+审计、导出/删除、迁移 0005、合成单测                                  | [`docs/SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)；`backend/app/models/pii.py`、`app/services/pii_service.py`、`alembic/versions/0005_buyer_pii.py`、`backend/tests/test_pii_compliance.py` |
| QA 安全矩阵+合规复核 | QA       | PII 矩阵 M1–M16、双店铺 D1–D9、90 天复核、分级 Blocker                                            | [`docs/QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md)；`qa/test_phase2_pii_security.py`                                                                                                                    |
| CI 骨架        | Backend  | GitHub Actions：MySQL8+Redis7+Backend+Worker 全链路断言（骨架）                                | [`.github/workflows/infra-integration.yml`](../.github/workflows/infra-integration.yml)、[`docs/P2_INFRA_CI.md`](P2_INFRA_CI.md)、`scripts/ci/**`                                                           |
| SEC-P1 修复    | Backend  | `get_by_order` 默认 `masked=True`；明文路径角色+用途+审计                                         | `backend/app/services/pii_service.py`、`backend/tests/test_pii_compliance.py`（11 通过）                                                                                                                       |
| 计划/任务/验收     | Docs     | 计划、任务状态、本报告                                                                          | [`docs/P2_PLAN.md`](P2_PLAN.md)、[`docs/P2_TASKS.md`](P2_TASKS.md)、本文件                                                                                                                                     |

---

## 三、② 台湾站开发者资格结论（逐条）

来源：[`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §A。

| 结论项                                           | 判定                    | 依据/说明                                       |
| --------------------------------------------- | --------------------- | ------------------------------------------- |
| 通用开发者账号类型（Individual/Registered Business/ISV） | **明确**                | 官方 developer-guide/12                       |
| 台湾市场「新开发者」额外审核（New Developer Audit, 732）三阶段   | **明确**                | 繁中 UI、先串接台湾电商、ISO27001 云端且资料在台、视讯访谈、申请次数限制  |
| 台湾卖家/ISV 基础门槛（注册资本、经营范围等）                     | **明确**                | 官方明列门槛                                      |
| **中国大陆公司主体能否申请台湾市场**                          | **UNVERIFIED**        | 官方未按注册地明文准入/禁止；受资料在地化+ISO27001 约束，**不假设可行** |
| App 类型与开发者类型限制                                | **明确**                | 官方 developer-guide/14                       |
| 是否必须有 Shopee Account Manager                  | **部分明确 / UNVERIFIED** | CB-CN 明确要求 AM；大陆主体申请 TW 是否需 AM 官方未明示        |
| TW 专属 Production/Sandbox 精确域名                 | **UNVERIFIED**        | 官方按 Global/中国大陆/巴西划分，TW 未单列；归 Global 属推断    |
| 额外公司资料（TW）                                    | **明确**                | 官方列示                                        |

> **判定：资格研究「达成」（文档核实层面）；其中「大陆主体准入」「TW 精确域名」「AM 要求」为 UNVERIFIED，须 CTO 用官方账号确认。**

---

## 四、③ Local Shop vs Cross Border Shop 接口能力矩阵摘要

来源：[`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §C（每个接口均含官方 URL/Path/Method/权限/店铺类型/额外审批/参数/响应/限流/验证状态）。以下为摘要，**全部为「文档核实、真实调用未验证」**；限流 QPS 官方未公布（UNVERIFIED）。

| 能力             | 代表接口（官方 URL）                                                                                                                                                                                                                                                                               | 适用店铺           | 权限/额外审批                              | 验证状态                    |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------- | ------------------------------------ | ----------------------- |
| 店铺信息           | [`v2.shop.get_shop_info`（536）](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1)                                                                                                                                                                                | Local ✔ / CB ✔ | 无                                    | 文档核实；真实调用未验证            |
| 商品列表           | [`v2.product.get_item_list`（614）](https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1)                                                                                                                                                                          | ✔ / ✔          | 无                                    | 同上                      |
| 商品详情（基础/扩展）    | [`612`](https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1)、[`613`](https://open.shopee.com/documents/v2/v2.product.get_item_extra_info?module=89&type=1)                                                                                                 | ✔ / ✔          | 无                                    | 同上                      |
| SKU/变体/库存      | [`get_model_list`（618）](https://open.shopee.com/documents/v2/v2.product.get_model_list?module=89&type=1)、[`get_variations`（1981）](https://open.shopee.com/documents/v2/v2.product.get_variations?module=89&type=1)                                                                         | ✔ / ✔          | 无                                    | 同上                      |
| 商品更新（基础/价格/库存） | [`617`](https://open.shopee.com/documents/v2/v2.product.update_item?module=89&type=1)、[`651`](https://open.shopee.com/documents/v2/v2.product.update_price?module=89&type=1)、[`652`](https://open.shopee.com/documents/v2/v2.product.update_stock?module=89&type=1)                        | ✔ / ✔          | 无                                    | 同上                      |
| 订单列表/详情        | [`get_order_list`（542）](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1)（≤15 天窗口）、[`get_order_detail`（557）](https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1)                                                                 | ✔ / ✔          | 订单详情含买家 PII **需敏感数据审批（TW 另有年度资安调查）** | 文档核实；真实调用未验证            |
| 发货/包裹列表        | [`get_shipment_list`（543）](https://open.shopee.com/documents/v2/v2.order.get_shipment_list?module=94&type=1)                                                                                                                                                                               | ✔ / ✔          | 无                                    | 同上                      |
| 物流（轨迹/运单/渠道）   | [`551`](https://open.shopee.com/documents/v2/v2.logistics.get_tracking_info?module=95&type=1)、[`552`](https://open.shopee.com/documents/v2/v2.logistics.get_tracking_number?module=95&type=1)、[`559`](https://open.shopee.com/documents/v2/v2.logistics.get_channel_list?module=95&type=1) | ✔ / ✔          | 无                                    | 同上                      |
| Push/WebHook   | [`set_app_push_config`（1542）](https://open.shopee.com/documents/v2/v2.push.set_app_push_config?module=105&type=1) 等                                                                                                                                                                        | ✔ / ✔          | 需 Push 权限                            | 文档核实；正文/真实调用 UNVERIFIED |

**Local vs CB 小结**：Shop API 按 `shop_id`，Local 与 CB 均适用；**Merchant API（`merchant_id`）仅跨境卖家需要**；**某跨境店是否覆盖 TW 站点 = UNVERIFIED**（以授权店铺 `region`/`is_cb` 为准）。**判定：矩阵摘要「达成」（文档核实）；真实可用性与站点差异「待 Sandbox 验证」。**

---

## 五、④ 数据保护方案与 90 天规则官方结论（适用范围，不得误读）

来源：[`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)、[`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md) §3。

**已实现（代码/合成单测）**：

- PII 独立表 `order_buyer_pii`（`buyer_name/phone/address` 用 `EncryptedString` 加密，库内密文、ORM 明文）；迁移 `0005_buyer_pii`。
- 90 天保留：`retention_expire_at`；`PiiRetentionService.run_cleanup(deidentify|purge)`；Celery Beat `pii-cleanup-daily` 每日 03:00。
- 禁存含 PII 物流标签（列名巡检测试）；PII 访问控制（TenantScopedRepository 跨租户 403）+ 审计（不含明文）；导出/删除（Service 层，API 未暴露）。
- P2-FIX-01：`get_by_order` **默认 `masked=True`**；明文路径需 owner/admin + 非空 `purpose` + 审计（不含明文）；`backend/tests/test_pii_compliance.py` **11 passed**。

**90 天规则官方结论（关键，避免误读）**：

- 官方《TW Developer Screening（developer-guide/646）》第 1 节**引用**资料保护政策 §10.6「删除超过 90 天的个人资料」、§10.2「90 天内个资按产业标准加密」；并给验证范例：>90 天订单资料应移除，**因财务目的留存须将 PII 栏位永久去标识化后储存**；**含 PII 物流面单不得存储**。
- **适用范围判断**：**90 天 = PII（姓名/电话/地址等）保留/删除期限，并不等于「删除全部订单业务数据」**；订单号/金额/状态等非 PII 业务数据按业务/财务/法定留存另行保留，不受本清理连带删除。本实现仅作用于 `order_buyer_pii` PII 字段。
- **NOT VERIFIED**：政策 32 全文（数据接口超时、web_fetch 失败）与 `shopee.tw` 隐私页（不可达）**unverified**；90 天起算点/例外为**待确认假设**。→ **合规 Blocker CMP-1**：原文确认+法务书面意见前，**不得**对真实台湾买家 PII 开启生产自动清理调度。

**判定：数据保护方案与实现「达成」（代码/合成单测）；90 天规则「适用范围结论」为「部分达成——有官方 646 引用，但政策全文/法务确认 NOT VERIFIED」。**

---

## 六、⑤ CI 骨架说明与 NOT VERIFIED

来源：[`P2_INFRA_CI.md`](P2_INFRA_CI.md)、[`.github/workflows/infra-integration.yml`](../.github/workflows/infra-integration.yml)。

**工作流骨架（已交付）**：`ubuntu-latest`；service `mysql:8.0` + `redis:7`（healthcheck）；Python 3.12；步骤覆盖：真实 MySQL8 `alembic upgrade head`（断言 dialect=mysql，禁 SQLite）→ `verify_mysql_tables` → backend `/health/live` → `redis-cli ping` → Celery worker 真实异步任务（`ping_task.delay().get()`）→ `/health` 三项 → `check_encryption`（密文落库/明文读回）→ `check_redis_dedup`（SET NX 去重）→ 多租户 pytest → 缺密钥 fail-closed（非零退出）；密钥用 GitHub Secrets。

**本机静态校验（真实执行）**：`python scripts/ci/validate_workflow.py` → **OK**（YAML 可解析；`services=mysql,redis`；`steps=16`；断言覆盖 alembic/health/redis-cli/celery/encryption/dedup/tenant/fail-closed；含 3 个 secret 引用）；`py_compile scripts/ci/*.py` → exit 0。

**NOT VERIFIED（如实）**：

1. **GitHub Actions 真实运行** —— 需 CTO 提供 GitHub 仓库 + push/手动触发（本机无 Docker/远端 runner）。
2. 真实 MySQL8/Redis7/Celery worker 端到端 —— 本机无 Docker/虚拟化（见 `docs/runlogs/P1-002-summary.md`）。
3. `actionlint` 静态校验 —— 本机未安装、不可执行。
4. `assert_failclosed.sh` 实际退出码 —— 仅人工审阅（WSL 不可用）。

**判定：CI 骨架「达成（骨架+静态校验）」；Actions 真实运行「NOT VERIFIED」。**

---

## 七、⑥ 未完成 / 待凭证 / 待 CTO 提供事项

| #   | 事项                                                                                                                                                                                           | 状态                                               | 归属           |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------ | ------------ |
| 1   | **90 天规则官方原文 URL+条款号 + 法务书面确认**（CMP-1）                                                                                                                                                       | 待 CTO/Platform/法务                                | Platform/CTO |
| 2   | **跨境数据传输/数据本地化/同意记录评估**（CMP-2）                                                                                                                                                               | 待法务                                              | 法务/DPO       |
| 3   | 台湾站开发者资格确认（含大陆主体可否申请）+ 申请主体                                                                                                                                                                  | 待 CTO                                            | CTO          |
| 4   | Test/Live **Partner ID+Key**、Sandbox 测试账号与授权店铺                                                                                                                                               | 待提供                                              | CTO/产品       |
| 5   | **回调域名（redirect_uri）**、App 类型与 API 权限清单、PII 审批、静态 IP（如需）                                                                                                                                     | 待提供                                              | CTO/产品       |
| 6   | **GitHub 仓库/远端** 以实跑 P2-003 CI（Actions 真实运行）                                                                                                                                                 | 待提供                                              | CTO          |
| 7   | 真实 MySQL8 落库/加密 at-rest、Celery Beat 真实触发复验（VER-1）                                                                                                                                            | 待环境                                              | Backend/QA   |
| 8   | **SEC-P2**：PII 导出/删除 API 的角色级授权+二次确认+审批                                                                                                                                                      | 后续（P2-FIX-01 §九 已提）                              | Backend      |
| 9   | **QA 测试/doc 漂移修正**：`qa/test_phase2_pii_security.py::test_default_read_masked_flag_is_false_known_gap` 仍断言旧默认 `False`，SEC-P1 修复后应改为断言 `True`（缺口关闭）；`QA_STRATEGY_PHASE2 §0/§1.1/§4.2(P3)` 同步更新 | **待 QA 更新**（真实导致 `pytest qa` 1 failed/92 passed） | QA           |
| 10  | MODEL-1 增加 `shop_type`（Local/CB 数据层区分）                                                                                                                                                       | 后续                                               | Backend      |

---

## 八、⑦ 进入第三阶段前置清单（Sandbox 真实联调）

> 判定门：以下为**进入第三阶段（CTO 确认资格 + 提供测试凭证后做 Sandbox 联调）的最小前置**。

1. **CTO 确认台湾站开发者资格结论**（尤其：大陆公司主体可否申请、申请主体、是否需 AM）。
2. **提供 Test Partner ID + Partner Key + Sandbox 测试账号 + 授权店铺**（Local 与/或 CB），密钥走安全渠道交给后端（不进 DSH/前端/日志）。
3. **配置回调域名（redirect_uri，HTTPS）** 并列入白名单；确认 App 类型与首期 API 权限清单（商品/订单/物流/Push）；PII 审批需求；静态 IP（如需要）。
4. **提供 GitHub 仓库/远端** 以实跑 P2-003 CI（关闭 Actions NOT VERIFIED）。
5. **提供具备 Docker+虚拟化的验证机或 CI** 以复验真实 MySQL8 迁移/加密 at-rest/Celery Beat（关闭 VER-1）。
6. **法务/DPO 对 90 天 PII 策略书面确认 + 回填官方原文**（关闭 CMP-1/CMP-2 后，方可对真实 PII 开启生产自动清理）。
7. **QA 修正测试/doc 漂移** 使 `pytest qa` 全绿（当前 1 failed/92 passed）。
8. 真实环境就绪后，按 `P2_PLAN §1` 第三阶段执行 Sandbox 真实联调，**禁止以 Mock 代替真实平台验收**。

---

## 九、⑧ P2-004 / P2-005 / P2-006 后续规划状态

| 任务         | 名称                          | 状态              | 说明（本轮仅规划）                                                                                        |
| ---------- | --------------------------- | --------------- | ------------------------------------------------------------------------------------------------ |
| **P2-004** | Shopee 双店铺 Adapter（接口设计→开发） | **未开始**（待凭证/后续） | 目录 `backend/app/adapters/platforms/shopee/**`，共享接口 + capabilities；先交接口设计/数据模型再开发                 |
| **P2-005** | Token 生命周期管理                | **未开始**（待凭证/后续） | Celery Beat 刷新、锁、状态、迁移；复用 P1 crypto/security_checks + platform/refresh                           |
| **P2-006** | MCP 只读业务工具                  | **未开始**（待凭证/后续） | `shopee_store_list/product_list/order_list/sync_status` 等只读；经 Cloud API、不直连 DB、不返 Token、PII 默认脱敏 |

> 三项均为 Sandbox 之后阶段，本轮不派发、不实现（依据 [`P2_PLAN.md`](P2_PLAN.md) §2、[`P2_TASKS.md`](P2_TASKS.md)）。

---

## 十、本轮真实测试现状（当日复跑，如实）

| 命令                                                  | 结果                       | 说明                                                                                                                                                                             |
| --------------------------------------------------- | ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `cd backend && pytest`（py3.12）                      | **50 passed, 3 skipped** | 跳过=真实中间件集成用例                                                                                                                                                                   |
| `cd backend && pytest tests/test_pii_compliance.py` | **11 passed**            | PII 合规（含 P2-FIX-01 新增）                                                                                                                                                         |
| `pytest platform/crossborder_oauth/tests`           | **26 passed**            | OAuth 安全回归                                                                                                                                                                     |
| `python scripts/ci/validate_workflow.py`            | **OK**（steps=16）         | CI 骨架静态校验                                                                                                                                                                      |
| `docker compose config`（三密钥齐备 / 缺密钥）                | **exit 0 / exit 1**      | 缺密钥 fail-fast（DEP-1 修复生效）                                                                                                                                                      |
| **`pytest qa`**                                     | **1 failed, 92 passed**  | 失败=`test_phase2_pii_security.py::test_default_read_masked_flag_is_false_known_gap`：**旧用例断言默认 `masked=False`（曾经的已知缺口），SEC-P1 修复后默认改为 `True`，该跟踪用例失效**；须由 QA 更新断言（见 §⑥ #9、§⑦ #7） |

> **诚实声明**：QA 套件当前**非全绿**（1 failed）。该失败不表示 SEC-P1 复发，而是 QA 测试在 Backend 修复后未同步（跨归属漂移）。本报告不将其计为通过，已列为待 QA 修正项。

---

## 十一、需 CTO 决策事项

| #   | 决策/提供                                                                  | 影响                      |
| --- | ---------------------------------------------------------------------- | ----------------------- |
| D1  | 确认台湾站开发者资格结论与申请主体（含大陆主体可否）                                             | 决定能否进入第三阶段              |
| D2  | 提供 Test/Live Partner ID+Key、Sandbox 账号、授权店铺、回调域名、App 权限清单、PII 审批、静态 IP | 解锁 Sandbox 真实联调         |
| D3  | 提供 GitHub 仓库实跑 P2-003 CI                                               | 关闭 Actions NOT VERIFIED |
| D4  | 提供 Docker+虚拟化验证机/CI                                                    | 关闭 VER-1                |
| D5  | 法务/DPO 对 90 天 PII 策略确认 + 回填官方原文（CMP-1/CMP-2）                           | 合规上线前置                  |
| D6  | 是否批准进入第三阶段；P2-004/005/006 排期与范围                                        | 阶段推进                    |
| D7  | SEC-P2（导出/删除 API 角色级授权+审批）是否纳入下一轮                                      | 安全加固                    |

---

## 十二、证据索引

| 文档/路径                                                                                                                                                                  | 说明                                        |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------- |
| [`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md)                                                                                                         | TW 资格/授权/API/90 天研究（48 UNVERIFIED、71 URL） |
| [`SHOPEE_TW_DATA_PROTECTION.md`](SHOPEE_TW_DATA_PROTECTION.md)                                                                                                         | PII 数据保护方案+官方核实                           |
| [`QA_STRATEGY_PHASE2.md`](QA_STRATEGY_PHASE2.md)                                                                                                                       | 安全矩阵+合规复核+分级 Blocker                      |
| [`P2_INFRA_CI.md`](P2_INFRA_CI.md)、[`.github/workflows/infra-integration.yml`](../.github/workflows/infra-integration.yml)                                             | CI 骨架+静态校验                                |
| [`P2_PLAN.md`](P2_PLAN.md)、[`P2_TASKS.md`](P2_TASKS.md)                                                                                                                | 计划与任务状态                                   |
| `backend/app/models/pii.py`、`app/services/pii_service.py`、`alembic/versions/0005_buyer_pii.py`、`backend/tests/test_pii_compliance.py`、`qa/test_phase2_pii_security.py` | PII 实现与测试                                 |
| **P2_ACCEPTANCE.md（本文件）**                                                                                                                                              | 本轮验收汇总与 CTO 提交材料                          |

---

_（本报告为 Phase 2 本轮验收归档；研究/设计/CI 骨架层面交付完成，真实凭证与真实链路项均标 NOT VERIFIED/待凭证，绝不计为通过。）_
