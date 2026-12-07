# ADR-0004：采用「能力驱动（Capability-driven）」的 Shopee Adapter

- 状态：已接受（Accepted）· **Implemented (Mock)** —— P2.6-004 已实现能力驱动 Shopee Adapter（商品/订单/库存只读，Mock 可运行）；**真实 Shopee = NOT VERIFIED**（无凭证、未联调）
- 日期：2026-12-06（提议）/ 2026-12-07（实现·Mock）
- 关联任务：P2.5-005（契约设计）、P2.6-004（实现·Mock）
- 关联文档：[`docs/SHOPEE_TW_ADAPTER_CONTRACT.md`](../SHOPEE_TW_ADAPTER_CONTRACT.md)

## 一、背景（Context）

Shopee 首期面向台湾站（TW），需同时支持 **Local Shop（本地店）** 与 **Cross Border Shop（跨境店）**。二者：
- 使用 `shop_id` 为主体（Shop API），跨境店可能另带 `merchant_id`；
- 能力/权限由 **App 类型 + Console API Permission 获批 + auth_type** 决定（Shopee v2 无 OAuth scope 字符串）；
- 不同能力在「店铺类型 / 站点 / 额外审批（如买家 PII）」上存在差异，且**部分能力官方未明确**（限流、TW 全量可用性、错误码明细）。

若在业务层用 `if shop_type == LOCAL ... else ...`、或为每市场派生 Adapter 子类，将导致：分支爆炸、权限/审批判断散落、未知能力被静默假设、难以测试与审计。

## 二、决策（Decision）

采用**能力驱动（Capability-driven）Adapter**：

1. 引入 `ShopIdentity`（`shop_id/merchant_id/region/shop_type`）与 `Capability` 枚举 + `CapabilitySet`。
2. **能力解析集中化**：`resolve_capabilities(identity, granted_app_permissions)` 由 `CapabilityRegistry`（元数据驱动，附官方 URL）计算；业务层只依赖 `CapabilitySet` 与抽象 `ShopeeShopAdapter` 接口。
3. **业务层零 `if/else`**：业务流程按能力调用抽象方法；Adapter 方法入口 `CapabilitySet.require(cap)` 做门控。
4. **fail-closed**：不支持 / 无权限 / 需额外审批未获批 → 明确异常（`CapabilityNotSupportedError` / `PermissionDeniedError` / `CapabilityRequiresApprovalError`），禁止静默降级。
5. **官方依据强绑定**：能力矩阵每项附官方文档 URL；无官方依据→标 `UNVERIFIED`，不虚构字段/权限/能力。
6. **Token 隔离**：Adapter 只持有 `AccessTokenRef`（不透明引用），原始 token 不进 DTO/日志/Prompt/MCP（配合 P1-004/P1-006）。

## 三、后果（Consequences）

正面：
- 业务层与「店铺类型/站点/权限」解耦；新增站点/能力只需扩 `CapabilityRegistry` 元数据。
- 权限与额外审批判断**单点集中**、可测试、可审计；未知能力显式失败而非误用。
- 与 SSOT（`SHOPEE_TW_ACCESS_RESEARCH.md` §C 19 接口矩阵）一一对应，降低虚构风险。

代价/约束：
- 需维护能力矩阵元数据（官方 URL/权限/审批/验证状态）并随官方文档更新；
- 对官方未明确项（限流、TW 全量可用、错误码）只能标 `UNVERIFIED`，需以联调/官方答复回填；
- 引入一层抽象，初期略增样板（DTO/映射）。

## 四、替代方案（Alternatives）

1. **业务层 `if shop_type` 分支**：实现快，但分支散落、权限判断重复、易漏审批/误用未支持能力 —— **否决**。
2. **按市场/店铺类型派生 Adapter 子类**：Local/CB 逻辑重复，扩展新站点成本高 —— **否决**（当前官方 Shop API 能力集一致，无需拆分）。
3. **仅用运行时 Feature Flag**：可开关能力，但缺少"能力→权限/审批/官方依据"的结构化元数据与 fail-closed 语义 —— **不足，仅作补充**。

## 五、参考资料（References）

- [`docs/SHOPEE_TW_ADAPTER_CONTRACT.md`](../SHOPEE_TW_ADAPTER_CONTRACT.md)（领域模型/能力矩阵/接口契约/错误模型）
- [`docs/SHOPEE_TW_ACCESS_RESEARCH.md`](../SHOPEE_TW_ACCESS_RESEARCH.md) §C（19 接口矩阵，官方核实）
- [`docs/SHOPEE_INTEGRATION.md`](../SHOPEE_INTEGRATION.md) §8/§9/§25
- [`platform/crossborder_oauth/`](../../platform/crossborder_oauth/)（OAuth 安全层 / TokenVault）

## 六、实现状态（P2.6-004，Mock）

实现位置：`backend/app/adapters/platforms/shopee/**`。落地要点：

- **能力注册表**：`registry.CapabilityRegistry`，元数据字段 `capability/shop_types/regions/
  required_scopes/required_credentials/verification_status/enabled/unsupported_reason/
  requires_approval/official_url`；`resolve()` 为纯函数，**UNVERIFIED/DISABLED fail-closed**，
  按元数据逐项判定（Local 不推断 CB）。
- **统一凭证 Provider**：`auth.ShopeeCredentialProvider`（作用域区分平台应用 partner_key /
  组织 tenant / 店铺 access_token），支持 `validate/invalidate/refresh`；Adapter 只持
  `AccessTokenRef`（不透明引用），明文仅内部解引用用于签名，**不进 DTO/日志/响应**。
- **单一 Adapter 接口**：`adapters.base.BaseShopeeAdapter` 实现 product/order/inventory 只读；
  `LocalShopAdapter` / `CrossBorderShopAdapter` 仅声明 shop_type，**不复制两套业务实现**。
- **PII 默认脱敏**：订单买家地址默认 `***MASKED***`；`get_order(include_pii=True)` 需
  `pii_approved`，否则 `CapabilityRequiresApprovalError`（fail-closed）。
- **Mock Client**：`mock.MockShopeeClient` 覆盖签名/分页/业务错误/Token 失效/限流/超时/重试/
  不支持能力/Local-CB 差异/凭证缺失；**Mock 通过 ≠ 真实联调通过**。

**状态：Implemented (Mock)。真实 Shopee = NOT VERIFIED（无 Partner Key / 未联调 / 未做 Sandbox）。**

---

_（ADR-0004：设计定稿 → P2.6-004 实现为能力驱动 Adapter（Mock）。真实平台对接仍 NOT VERIFIED。）_

---

### 补充：P2.6-004 收口（L1/L2/L3，2026-12-07，commit fffd254）

- **L3 能力三层模型落定**：平台支持（Metadata）∩ 店铺授权快照 `granted_capabilities`（**参与授权，fail-closed**）→ 可执行能力；`pii_approved` 仅控制未脱敏 PII 访问。`granted_capabilities` 由“只读可疑字段”改为**参与 fail-closed 门控**。
- **L1**：错误包络中的可重试错误进入统一重试；非可重试错误不重试。
- **L2**：`MockShopeeClient.calls` 记录脱敏，无明文 token/secret。
- 状态维持 **Implemented (Mock)**；真实 Shopee = NOT VERIFIED。