# Shopee 集成说明（SHOPEE_INTEGRATION）

> 本文件归 **Platform Agent** 所有，记录 Shopee Open Platform 的官方集成结论。
> **唯一规则来源**：[`docs/PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。
> 本文所有结论均来自 Shopee Open Platform 官方文档（URL 见各节与[第 16 节](#16-官方文档来源链接)），**未做任何真实沙箱/生产联调**——凡未实际验证的，均在下文与[第 14 节](#14-未验证事项当前无法核实--待联调)显式标注「未验证」。

| 项 | 内容 |
|---|---|
| 文档状态 | 阶段 0 · OAuth 授权章节（T003）初稿 |
| 数据 API 章节（T004） | **已完成** — 见第二部分（第 18–30 节）：店铺/商品/订单 5 个接口 + Mock + 签名单测 |
| P1-008 真实接入准备 | **已完成** — 见第三部分（第 31–38 节）+ [`platform/prep/CREDENTIALS_CHECKLIST.md`](../platform/prep/CREDENTIALS_CHECKLIST.md) 凭证 checklist |
| P1-006 OAuth 安全加固 | **已完成（安全层实现 + 单测）** — 见第四部分（第 39–45 节）+ [`platform/crossborder_oauth/`](../platform/crossborder_oauth/) |
| 调研时间 | 2026-12-03（Asia/Shanghai） |
| 依据环境 | Shopee Open API **v2.0**（官方文档站当前默认版本 V2） |
| 验证级别 | **仅官方文档核实**，无真实 Partner App、无真实店铺授权、无真实 Token 返回 |

---

## 0. 调研方法与证据说明

Shopee 官方文档站 `open.shopee.com` 为前端渲染站点（直接抓 HTML 只能得到空壳）。本次通过其**文档站自身的官方数据接口**获取英文原文，属于一手官方资料：

- 文档目录：`https://open.shopee.com/opservice/api/v1/doc/module/?version=2`
- 文档正文：`https://open.shopee.com/opservice/api/v1/developer_guide/detail?document_id=<ID>&language_code=zh`
- API 参考：`https://open.shopee.com/opservice/api/v1/doc/api/?version=2&api_id=<API_ID>`

抓取的原始 JSON 证据保存在 [`platform/_research/`](../platform/_research/)（含 `modules_v2.json`、`api_id_*.json`、`guide_zh_*.json` 及其纯文本 `*.txt` 转写）。**这些是官方英文原文的本地副本，不是真实 API 调用返回。**

> ⚠️ 与本项目强约束相关的两条（来自 Brief 第五节）：
> 1. **不得伪造真实 API 返回**——本文中出现的 Token、`shop_id`、`code` 等样例值全部是 Shopee 官方文档里的**示例占位值**，不是我们获得的真实凭证。
> 2. **不得假设权限已获批**——我们当前**没有** Partner App、没有 Test/Live Partner ID、没有店铺授权，也没有敏感数据授权。下文一切"可调用"均应理解为"按官方文档可实现，待资质到位后验证"。

---

## 1. 关键概念与标识

| 名称 | 说明（官方口径） |
|---|---|
| **Partner App** | 在 Shopee Open Platform Console 创建的第三方应用；一个开发者账号最多创建 **10 个 App**。 |
| **partner_id** | App 的唯一标识。注册/创建 App 后分配。分 **Test Partner ID**（仅沙箱）与 **Live Partner ID**（仅生产）。 |
| **partner_key** | 与 partner_id 配对的密钥，用于 HMAC-SHA256 签名。同样分 Test Key / Live Key。**属最高机密，只能存在于后端。** |
| **shop_id** | Shopee 店铺唯一 ID；店铺账号授权后返回。用于 **Shop API**。 |
| **merchant_id / main_account_id** | 跨境卖家的"商家/主账号"标识。主账号授权后返回 `main_account_id`，兑换 Token 时返回其下的 `merchant_id_list` / `shop_id_list`。用于 **Merchant API**（官方明确：只有跨境卖家需要 Merchant API，本地卖家不需要）。 |
| **access_token** | 调用非公开 API 的动态令牌，**有效期 4 小时**，有效期内可多次使用。 |
| **refresh_token** | 用于刷新 access_token，**每个 shop_id / merchant_id / supplier_id / user_id 各自独立，有效期 30 天，单次使用**。 |
| **auth_type** | 授权角色类型：`seller`（店铺/商家）/ `supplier`（SCS 供应商）/ `user`（直播类用户）。 |

> 注意：Shopee v2 **没有** OAuth2 常见的 `scope` 参数。权限由「App 类型 + App 已获批的 API 权限清单 + auth_type」共同决定，另见第 9 节。

---

## 2. Partner App 申请与应用状态

### 2.1 开发者账号类型（申请前提）

来源：官方《Developer account registration》(id=12)。开发者账号分 3 类，**直接决定能创建哪些 App**：

- **Individual Seller**（个人卖家，无营业执照，仅服务自己的店）
- **Registered Business Seller**（企业卖家，有营业执照，仅服务自己的店）
- **Third-party Partner Platform (ISV)**（有营业执照、服务其他卖家的服务商）——**CrossBorder AI 作为 SaaS 服务商，应申请 ISV 账号**。
  - 跨境 ISV（含中国 CB-CN）额外要求：申请前先通知 Account Manager；营业执照经营范围需含软件开发；注册资本 > 100,000 RMB；需提供线上产品 URL（HTTPS/TLS1.2、安全评级 A）、试用账号等。
- 审核时长：Shopee Seller 申请约 **3 个工作日**（印尼 7 个）；Third-party Partner Platform 约 **10 个工作日**（印尼 14 个）。

> 待确认：我方以哪个主体（中国/新加坡等注册地）申请 ISV、是否已通知 Account Manager——见第 15 节。

### 2.2 创建 App 与密钥

来源：官方《App management》(id=14)：

1. 开发者账号审批通过后 → Console → Create App，填写 App Type / Name / Description / Logo。
2. 创建成功即获得 **Test Partner ID + Test Key**（**仅沙箱可用，不能用于生产**）。
3. 测试完成后 → App List → **Go Live** → 填写信息 → **24 小时后审核**；通过后获得 **Live Partner ID + Live Key**（生产可用）。
4. 密钥泄露可 Reset；删除 App 会使 Partner ID/Key 与所有已授权关系**全部失效**。

### 2.3 App 类型（决定 API 权限范围）

来源 id=14。常见类型：`ERP System`（除 Chat/Ads 外全部 API）、`Seller In-house System`（含 Chat 全部 API）、`Product Management`、`Order Management`、`Accounting and Finance`、`Marketing`、`Customer Service`、`Ads Service` 等。
- **新建 App 仅有 v2.0 API 权限，不能调用 v1.0 API。**
- 具体权限在 App 详情页 "API Permission" 查看/申请。

### 2.4 App 状态（对生产环境的限制）

来源 id=14：

| 状态 | 含义 | 生产环境限制 |
|---|---|---|
| **Developing** | 开发中 | 不能被授权访问生产店铺数据；不能调用生产 API |
| **Online** | 已上线 | 可授权访问生产店铺数据；可调用生产 API |
| **New App authorizations restricted** | 限制新授权 | 不能新增生产授权；**已有授权不受影响**；可调用生产 API |
| **API calls restricted** | 限制调用 | 不能新增授权；已有授权不受影响；**不能调用生产 API** |
| **Suspended** | 已下线 | 不能新增授权；**已有授权会被移除**；不能调用生产 API |

> 关键点：**无论 App 处于何种状态，均可继续使用 Test Partner ID 在沙箱环境授权测试**。这意味着"沙箱可测"不等于"生产已获批"。

---

## 3. 授权 URL 构建

来源：官方《Authorization and Authentication》(id=20) 的 "Generating the authorization link"。

### 3.1 新版授权链接（推荐，无需 sign）

固定授权 URL + 查询参数拼接：

| 环境 | 区域 | 固定授权 URL |
|---|---|---|
| 生产 | 全球（除中国大陆/巴西） | `https://open.shopee.com/auth` |
| 生产 | 中国大陆 | `https://open.shopee.cn/auth` |
| 生产 | 巴西 | `https://open.shopee.com.br/auth` |
| 沙箱 | 全球（除中国大陆/巴西） | `https://open.sandbox.test-stable.shopee.com/auth` |
| 沙箱 | 中国大陆 | `https://open.sandbox.test-stable.shopee.cn/auth` |
| 沙箱 | 巴西 | `https://open.sandbox.test-stable.shopee.com.br/auth` |

参数：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `partner_id` | int | 是 | App 的 partner_id |
| `auth_type` | string | 是 | `seller` / `supplier` / `user` |
| `redirect_uri` | string | 是 | 授权完成后接收 `code` 的回调地址；其域名必须与 App 中配置的 **Redirect URL Domain** 一致（见 3.3） |
| `response_type` | string | 是 | 固定 `code` |
| `state` | string | 否 | 随机不可猜串，防 CSRF；授权完成后原样回传 |

示例（生产）：`https://open.shopee.com/auth?partner_id=10090&auth_type=seller&redirect_uri=https://open.shopee.com&response_type=code`

### 3.2 旧版签名式授权链接（Legacy，仍出现在官方代码示例中）

官方《Authorization and Authentication》正文同时给出基于 `/api/v2/shop/auth_partner` 的旧式链接（partner_id + timestamp + sign + redirect），示例代码（Python/Java/PHP/Go）均按此写：

```
host  = https://partner.shopeemobile.com
path  = /api/v2/shop/auth_partner
sign  = HMAC_SHA256(partner_key, f"{partner_id}{path}{timestamp}")   # 十六进制小写
url   = host + path + f"?partner_id={partner_id}&timestamp={timestamp}&sign={sign}&redirect={redirect_url}"
```

- 旧式链接的 `timestamp`/`sign` **5 分钟有效**（正文 Note 提到 "The timestamp used to calculate the sign is only valid for 5 minutes"，该 Note 紧随新链接示例，实际指旧式签名链；新链接本身不含 timestamp/sign）。
- **实现建议**：优先使用 3.1 新版链接；仅在需要兼容旧流程时用 3.2。此为官方文档内的版本并存现象，两者需在联调时以实际生效为准（列入未验证事项）。

### 3.3 回调域名校验（Redirect URL Domain）

来源 id=20 "Redirect URL Domain Validation Requirements"：
- 必须在 Console 为每个 App 分别配置 **Test Redirect URL Domain** 与 **Live Redirect URL Domain**。
- `redirect_uri` 域名与 Console 声明不一致时，平台报错：`The domain of redirect_uri is not consistent with the Redirect URL Domain declared in console`。
- 未配置域名的存量 App：平台暂不强制校验，现有授权流程不受影响。

---

## 4. 店铺授权操作与回调参数

来源 id=20 "Acquiring authorizations from shop(s)"。卖家侧操作：

- **店铺账号（shop account）**：授权单个店铺。登录 → 手机验证码校验 → "Confirm Authorization" → 选择授权有效期（预设 7/30/90/180/365 天，或自定义 ≤365 天）→ 回调到 `redirect_uri`，携带 `code` 与 `shop_id`：
  `https://<redirect_uri>?code=xxxxxx&shop_id=xxxxxx`
- **主账号（main account）**：可授权多个 merchant/shop。需选择要授权的店铺；**跨境卖家如需调用 merchant API，要让卖家勾选 "Auth Merchant"**。回调携带 `code` 与 `main_account_id`：
  `https://<redirect_uri>?code=xxxxxx&main_account_id=xxxxxx`
- **子账号（sub-account）**：不能登录授权页。

回调返回参数：

| 参数 | 类型 | 说明 |
|---|---|---|
| `code` | string | 用于兑换 Token；**一次性，10 分钟过期** |
| `shop_id` | int | 店铺账号授权时返回 |
| `main_account_id` | int | 主账号授权时返回 |

> **授权有效期上限 365 天**（每个授权）；过期需联系卖家重新授权。CB SIP 主店授权时，其下所有 SIP 关联店自动获得相同授权（但关联店的 API 访问权限受限）。

---

## 5. Authorization Code 兑换 Token —— GetAccessToken

来源：官方 API 参考 `v2.public.get_access_token`（api_id=741）与 id=20 的 "GetAccesstoken" 小节。

| 项 | 生产环境 | 沙箱环境 |
|---|---|---|
| Path | `https://partner.shopeemobile.com/api/v2/auth/token/get` | `https://openplatform.sandbox.test-stable.shopee.sg/api/v2/auth/token/get` |
| Method | POST（JSON body） | POST |

> 生产还有按部署地就近的域名：`https://openplatform.shopee.cn/`（中国大陆）、`https://openplatform.shopee.com.br/`（美洲）。沙箱 CN 域名：`https://openplatform.sandbox.test-stable.shopee.cn/`。

**Common 参数（query）**：`partner_id`、`timestamp`（5 分钟内有效）、`sign`（见第 7 节，Public API 签名 = `partner_id + path + timestamp`）。

**Request body 参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string | 是 | 回调得到的 code，一次性、10 分钟过期 |
| `partner_id` | int | 是 | 放入 body |
| `shop_id` | int64 | 二选一 | 店铺账号授权时填，仅填 1 个 |
| `main_account_id` | int64 | 二选一 | 主账号授权时填，仅填 1 个 |

**Response 参数**：`request_id`、`error`（成功为空）、`message`、`access_token`、`refresh_token`、`expire_in`（access_token 有效秒数，通常 14400）、`shop_id_list`（主账号授权时返回本次授权的全部 shop_id）、`merchant_id_list`（含 main_account_id 时返回）、`supplier_id_list`（auth_type=supplier）、`user_id_list`（auth_type=user）。

官方示例响应（**官方样例值，非我方真实返回**）：

```json
{
  "error": "",
  "message": "",
  "request_id": "f2a678875e669fdbdb4cbc6a9a18b895",
  "shop_id_list": [368765100, 368765098, 368765097],
  "access_token": "6b5a46716e474d6f6e59777659459849",
  "refresh_token": "4c7259534969484e71734d695a6e0d55",
  "expire_in": 1767001812
}
```

错误示例：`{"error":"error_auth","message":"Invalid code","request_id":"..."}`。

---

## 6. Access Token 刷新 —— RefreshAccessToken

来源：官方 API 参考 `v2.public.refresh_access_token`（api_id=742）与 id=20 的 "RefreshAccessToken" 小节。

| 项 | 生产环境 | 沙箱环境 |
|---|---|---|
| Path | `https://partner.shopeemobile.com/api/v2/auth/access_token/get` | `https://openplatform.sandbox.test-stable.shopee.sg/api/v2/auth/access_token/get` |
| Method | POST（JSON body） | POST |

**Common 参数（query）**：`partner_id`、`timestamp`、`sign`（Public API 签名规则同上）。

**Request body 参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `refresh_token` | string | 是 | 用于换新 access_token；每个 refresh_token 30 天有效、单次使用 |
| `partner_id` | int | 是 | 放入 body |
| `shop_id` | int64 | 二选一 | 与 `merchant_id`/`supplier_id`/`user_id` **只能选一个，且必须分别刷新** |
| `merchant_id` | int64 | 二选一 | 同上 |
| `supplier_id` / `user_id` / `principal_id` | int64 | 可选 | 对应 auth_type |

**Response 参数**：`request_id`、`error`、`message`、`access_token`、`refresh_token`（新的）、`expire_in`、`partner_id`、`shop_id` / `merchant_id`（本次刷新对应的 ID）。

**刷新语义（重要）**：
- 同一个 `main_account_id` 首次 GetAccessToken 得到的 access/refresh_token 是**共享**的；对每个 shop_id / merchant_id **分别**调用 Refresh 后，各自生成**独立**的新 token，此后不再共享。
- 新 access_token 生成后，**旧 access_token 仍可再用 5 分钟**。
- **每次刷新必须保存新的 refresh_token**（旧的随即失效）；必须在**授权有效期内**刷新。
- **重新授权会同时刷新 refresh_token 与 access_token**。

---

## 7. 签名算法（sign）

来源：官方《API calls》(id=16) "Signature calculation" 与 id=20 "Calculating the sign parameter"。

**Step 1 — 拼 base string**（含 API path，不含 host；三段按严格顺序拼接）：

- **Shop API**：`partner_id + api_path + timestamp + access_token + shop_id`
- **Merchant API**：`partner_id + api_path + timestamp + access_token + merchant_id`
- **Public API**：`partner_id + api_path + timestamp`

**Step 2 — 计算签名**：`sign = HMAC_SHA256(partner_key, base_string)`，输出**十六进制小写**。

示例（官方）：base string = `2001887/api/v2/shop/get_shop_info165571443159777174636562737266615546704c6d14701711`。

Python 参考（官方 demo 结构，`get_access_token` 为 Public API，故 base string 不含 token/shop_id）：

```python
import hmac, hashlib, time
def sign_public(partner_id, partner_key, path):
    ts = int(time.time())
    base = f"{partner_id}{path}{ts}".encode()
    sign = hmac.new(partner_key.encode(), base, hashlib.sha256).hexdigest()
    return ts, sign
```

---

## 8. Shop ID 与 Merchant ID 使用场景

综合 id=16 与 API 参考 663/664：

| 维度 | Shop API（shop_id） | Merchant API（merchant_id） |
|---|---|---|
| 适用对象 | 所有店铺 | **仅跨境卖家**（本地卖家不需要） |
| 作用域 | 单店铺的商品/订单/物流等 | 商家主账号维度的店铺管理与跨境能力 |
| 公共参数 | `partner_id + timestamp + sign + access_token + shop_id` | `partner_id + timestamp + sign + access_token + merchant_id` |
| 发现已授权对象 | `v2.public.get_shops_by_partner`（分页返回 `authed_shop_list`） | `v2.public.get_merchants_by_partner`（分页返回 `authed_merchant_list`） |

- 主账号授权后：`get_access_token` 的响应含 `merchant_id_list` 与 `shop_id_list`，可枚举该主账号下所有已授权的商家与店铺。
- **我们的数据模型需同时以 `shop_id` 与 `merchant_id` 维度分别持久化 Token**（对应 Brief T006 的 `PlatformAccount` / `PlatformCredential`）。

---

## 9. 授权范围（Scope / Permission 模型）

Shopee v2 **不使用 OAuth `scope` 字符串**，权限是三层叠加：

1. **auth_type（授权角色）**：`seller` / `supplier` / `user`。决定授权主体类别。
2. **App 类型 + App 已获批的 API 权限清单**：如 ERP System 默认除 Chat/Ads 外全部；具体在 Console "API Permission" 申请/审批。**未获批的 API 即使拿到 token 也会被拒。**
3. **敏感数据（Sensitive Data）单独审批**：来源《Requesting Access to Sensitive Data》(id=718)：
   - 默认买家 PII（姓名、电话、邮箱、地址）**脱敏**。
   - 访问未脱敏敏感数据需满足：ISV 在特定市场（TH/MY/SG/VN/PH 及 CNCB/HKCB）须提交**渗透测试报告**；需要买家 PII 的 App 须开启 **PII Necessity Declaration** 并声明服务器 IP。
   - 敏感数据授权有效期 **2 年**（自渗透报告签发日起）。
   - 这意味着：**商品/订单数据里含买家 PII 的字段，在我们通过敏感数据审批前只能拿到脱敏值。**

> 结论：我们不能"默认所有 API 权限已获批"。Phase 0 只验证授权骨架；真正调用数据 API 前必须逐项确认 App 权限与敏感数据审批状态。

---

## 10. Token 生命周期

| 凭证 | 有效期 | 可复用性 | 说明 |
|---|---|---|---|
| Authorization `code` | **10 分钟** | 一次性 | 换取 access/refresh_token |
| `access_token` | **4 小时**（`expire_in`≈14400s） | 有效期内可多次 | 新 token 生成后旧 token 再存活 5 分钟 |
| `refresh_token` | **30 天** | **单次使用**（每次刷新换新） | 每个 shop_id/merchant_id 独立、需分别刷新 |
| 授权本身 | **最长 365 天**（卖家可选 7/30/90/180/365 或自定义 ≤365） | — | 过期需卖家重新授权；重新授权会重置 token |

生命周期规则小结：
- 必须在 access_token 过期**前**用 refresh_token 刷新；刷新必须在授权有效期内。
- 每次刷新后**立刻持久化**新的 access_token + refresh_token（旧的 refresh_token 立即失效）。
- 刷新失败/凭证丢失需按官方 FAQ 处理（不可自行伪造或复用过期 token）。

---

## 11. 测试（Sandbox）与生产差异

来源：《Sandbox Testing V2》(id=644) 与 id=16/20：

| 维度 | 生产环境 | 沙箱环境（Sandbox v2） |
|---|---|---|
| 授权 URL | `https://open.shopee.com/auth`（全球；CN/BR 另有域名） | `https://open.sandbox.test-stable.shopee.com/auth`（CN: `...shopee.cn`） |
| API 域名（SG 就近） | `https://partner.shopeemobile.com/` | `https://openplatform.sandbox.test-stable.shopee.sg/` |
| API 域名（CN） | `https://openplatform.shopee.cn/` | `https://openplatform.sandbox.test-stable.shopee.cn/` |
| Partner ID/Key | **Live** Partner ID/Key | **Test** Partner ID/Key（仅沙箱） |
| 登录账号 | 真实卖家账号 | **Sandbox 测试账号**（勿用 live 账号，否则报 "Account/Password Verification Failed"） |
| 手机验证码 | 真实短信 | 固定 **123456** |
| 测试数据 | 真实 | Console 可创建测试店铺/测试订单/测试推送 |
| Push 回调 | 需业务触发 | Console 内 "Push Test Data" 直接推测试数据 |
| 覆盖范围 | 全部 | 核心场景（商品/订单/物流等），全 API 走沙箱域名可调 |

> 沙箱仅用于功能验证；**沙箱可调 ≠ 生产权限获批**。生产上线还需：Go Live 审核通过、生产域名回调配置、App 权限审批、（如需 PII）敏感数据审批。

---

## 12. 取消授权

来源：id=20 "Canceling authorization"。

- 取消授权链接：将授权 URL 的 `/auth` 替换为 `/cancel_auth`（如 `https://open.shopee.com/cancel_auth`，沙箱 `https://open.sandbox.test-stable.shopee.com/cancel_auth`），其余参数（partner_id / auth_type / redirect_uri / response_type）相同。
- 或由卖家在 Seller Center → "Platform Partner"（本地卖家）/ "Open Platform Management"（CNSC/KRSC）中自行解除授权。
- 取消后：**App 不再能访问该卖家信息**；我方应同步清理本地对应 Token 并停止同步任务。

---

## 13. 授权流程图（Mermaid）

### 13.1 端到端授权 + Token 时序

```mermaid
sequenceDiagram
    autonumber
    participant Seller as 卖家 (Shop/Main Account)
    participant Browser as 卖家浏览器
    participant App as CrossBorder AI 后端
    participant SP as Shopee Open Platform

    Note over App: 1. 构建授权链接<br/>open.shopee.com/auth?partner_id&auth_type=seller&redirect_uri&response_type=code&state
    App->>Browser: 302 跳转授权链接 (带 state)
    Browser->>SP: 打开授权页
    Seller->>SP: 登录 + 手机验证码 + 确认授权(选择有效期/勾选 Auth Merchant)
    SP-->>Browser: 回调 redirect_uri?code=xxx&shop_id=xxx (或 main_account_id)
    Browser->>App: 携带 code / shop_id / main_account_id (+state 校验)
    Note over App: 2. 校验 state 防 CSRF，记录 OAuthState
    App->>SP: POST /api/v2/auth/token/get (code, partner_id, shop_id|main_account_id; sign)
    SP-->>App: access_token(4h) + refresh_token(30d) + shop_id_list / merchant_id_list
    Note over App: 3. 加密持久化 Token (按 shop_id / merchant_id 分别存)
    App->>SP: 调用业务 API (Shop/Merchant, 带 access_token + sign)
    SP-->>App: 业务数据
    Note over App: 4. access_token 到期前 (每 <4h) 刷新
    App->>SP: POST /api/v2/auth/access_token/get (refresh_token, shop_id|merchant_id; sign)
    SP-->>App: 新 access_token + 新 refresh_token (立即保存)
```

### 13.2 Token 生命周期状态

```mermaid
flowchart TD
    A[卖家完成授权] --> B[回调 code (10min/一次)]
    B --> C[GetAccessToken 兑换]
    C --> D[access_token 4h + refresh_token 30d]
    D --> E{access_token 是否临近过期?}
    E -- 否 --> F[调用业务 API]
    E -- 是 (剩余<阈值) --> G[RefreshAccessToken]
    G --> H[保存新 access_token + 新 refresh_token]
    H --> F
    D --> I{授权是否过期(≤365d)?}
    I -- 是 --> J[需卖家重新授权]
    I -- 否 --> E
    J --> A
    D --> K[卖家取消授权 /cancel_auth 或 Seller Center]
    K --> L[清理本地 Token 并停止同步]
```

---

## 14. 未验证事项（当前无法核实 / 待联调）

1. **无真实 Partner App**：我方尚无 Test/Live Partner ID、Partner Key，无法实际生成授权链接并走完真实卖家授权。所有"示例 URL/响应"均为官方文档样例。
2. **无真实店铺授权与真实 Token**：未获得任何 `access_token`/`refresh_token`，未真实调用 `get_access_token` / `refresh_access_token`。本文的 Token 值为占位样例。
3. **新旧授权链接并存**：官方正文推荐无 sign 的 `open.shopee.com/auth?...`，但同页代码示例仍用签名的 `/api/v2/shop/auth_partner?...&sign=...`；Note 中"timestamp/sign 5 分钟有效"与新链接参数不一致。**到底哪一种为当前生产实际生效、sign 是否仍必需，需以真实联调确认。**
4. **API 速率限制**：`get_access_token` / `refresh_access_token` 的 `rate_limit` 字段在官方文档中为 `[0,0,0]`（未公布具体值）。真实 QPS 限制**未核实**，需 T004 / 联调确认。
5. **敏感数据审批状态**：我方是否满足渗透测试报告 / PII 声明要求、能否拿到未脱敏 PII，全部**未验证**；默认按"返回脱敏"处理。
6. **App 类型与权限清单**：我方最终采用的 App 类型（ERP / Product / Order …）与获批 API 清单**未确定**，取决于产品负责人与 Shopee 审批结果。
7. **回调域名**：Test/Live Redirect URL Domain 尚未在 Console 配置，域名校验行为**未实测**。
8. **沙箱可用性**：Sandbox v2 需在 Console 创建测试账号，我方暂无沙箱测试账号与 Test Partner ID。
9. **授权有效期默认值**：卖家端可选 7–365 天，我方无法控制；若需长期同步，需在到期前提醒/引导重授权（产品策略待定）。

---

## 15. 需产品负责人 / CTO 提供的信息

1. **Shopee 开发者账号主体与类型**：以哪家公司主体申请？是否已注册 **ISV** 账号？（跨境 ISV 需先通知 Account Manager）
2. **Test / Live Partner ID + Partner Key**：需由有权限者在 Console 创建 App 后提供；**密钥只能走安全渠道交给后端，绝不进入 DSH Agent / 前端 / 日志**。
3. **App 类型与 API 权限清单**：首期需要哪些模块（Shop / Merchant / Product / Order / Logistics / Payment…）？据此确定 App 类型与需申请的 API 权限。
4. **目标市场与店铺形态**：首期 Shopee 站点（SG/MY/TH/ID/VN/PH/TW/BR/…）？本地店铺还是跨境店铺（决定是否必须 Merchant API / merchant_id）。
5. **回调地址（redirect_uri）与域名**：生产/沙箱各自的回调域名（需 HTTPS），用于 Console 的 Redirect URL Domain 配置。
6. **敏感数据（PII）需求与合规材料**：是否需要买家姓名/电话/地址等未脱敏数据？如需要，是否具备渗透测试报告与 PII 声明能力？
7. **App 上架（Go Live）计划**：何时提交审核？生产环境上线时间点（影响能否进入真实联调）。
8. **Sandbox 测试账号**：是否已在 Console 创建 Sandbox v2 测试店铺/商家账号，用于授权与 API 联调。
9. **授权有效期策略**：产品侧对 365 天上限、到期重授权提醒的接受度。

---

## 16. 官方文档来源链接

> 以下均为 Shopee Open Platform 官方文档（`open.shopee.com`）。正文经其官方文档站数据接口抓取（见第 0 节），抓取时间 2026-12-03。

| 主题 | 官方 URL |
|---|---|
| Authorization and Authentication（授权全流程、Token、签名、取消授权） | [https://open.shopee.com/developer-guide/20](https://open.shopee.com/developer-guide/20) |
| API calls（域名、公共参数、签名算法） | [https://open.shopee.com/developer-guide/16](https://open.shopee.com/developer-guide/16) |
| App management（App 类型、创建、Go Live、状态、密钥） | [https://open.shopee.com/developer-guide/14](https://open.shopee.com/developer-guide/14) |
| Developer account registration（账号类型、ISV 资质、审核时长） | [https://open.shopee.com/developer-guide/12](https://open.shopee.com/developer-guide/12) |
| Sandbox Testing V2（沙箱差异、测试账号、OTP=123456） | [https://open.shopee.com/developer-guide/644](https://open.shopee.com/developer-guide/644) |
| Requesting Access to Sensitive Data（PII / 渗透测试 / 2 年有效期） | [https://open.shopee.com/developer-guide/718](https://open.shopee.com/developer-guide/718) |
| OpenAPI 2.0 Overview（v2 总览） | [https://open.shopee.com/documents?module=87&type=2&id=58&version=2](https://open.shopee.com/documents?module=87&type=2&id=58&version=2) |
| API 参考：GetAccessToken（v2.public.get_access_token, api_id=741） | [https://open.shopee.com/documents/v2/v2.public.get_access_token?module=104&type=1](https://open.shopee.com/documents/v2/v2.public.get_access_token?module=104&type=1) |
| API 参考：RefreshAccessToken（v2.public.refresh_access_token, api_id=742） | [https://open.shopee.com/documents/v2/v2.public.refresh_access_token?module=104&type=1](https://open.shopee.com/documents/v2/v2.public.refresh_access_token?module=104&type=1) |
| API 参考：GetTokenByResendCode（v2.public.get_token_by_resend_code, api_id=752） | [https://open.shopee.com/documents/v2/v2.public.get_token_by_resend_code?module=104&type=1](https://open.shopee.com/documents/v2/v2.public.get_token_by_resend_code?module=104&type=1) |
| API 参考：GetShopsByPartner（v2.public.get_shops_by_partner, api_id=663） | [https://open.shopee.com/documents/v2/v2.public.get_shops_by_partner?module=104&type=1](https://open.shopee.com/documents/v2/v2.public.get_shops_by_partner?module=104&type=1) |
| API 参考：GetMerchantsByPartner（v2.public.get_merchants_by_partner, api_id=664） | [https://open.shopee.com/documents/v2/v2.public.get_merchants_by_partner?module=104&type=1](https://open.shopee.com/documents/v2/v2.public.get_merchants_by_partner?module=104&type=1) |

---

## 17. 落到平台实现的约束与建议（对应 Brief 工程约束）

> 本节为平台侧实现要点（不写业务代码，Phase 0 仅设计约束）；与 Brief 第五节强约束一一对应。

1. **Token 不暴露给 DSH Agent**（约束 4）：`partner_key`、`access_token`、`refresh_token` 由后端 `PlatformCredential` 加密存储，仅在**服务端 Service 层**使用；MCP/DSH Agent 只能通过受控 Service 调用业务能力，**绝不接触原始 Token**。
2. **Agent 不直连业务 DB**（约束 5）：Token 读写封装在 Service，Agent 无 DB 句柄。
3. **Web/MCP 共用 Service 层**（约束 6）：OAuth 回调、Token 刷新、店铺同步均实现为同一套 Service。
4. **多租户服务端校验**（约束 7）：`shop_id`/`merchant_id` 与 `Organization/Store` 绑定，任何接口按 `tenant_id` 校验归属，防越权。
5. **敏感操作审批**（约束 8）：授权、解绑、Token 重置等敏感动作记审计并走审批。
6. **平台 API 需官方依据**（约束 9）：本文即依据；数据 API 细节由 T004 补充并附官方 URL。
7. **OAuthState**（T006 模型）：授权链接的 `state` 落库校验，一次性消费，防 CSRF/重放。
8. **刷新任务**：Celery 定时任务在 access_token 到期前（如剩余 <30 分钟）按 shop_id/merchant_id 分别刷新并保存新 refresh_token；失败告警并按授权到期情况提示重新授权。

---

_（第一部分 T003 OAuth 章节完。）_

---

# 第二部分 · 数据 API 验证（T004）

## 18. 数据 API 验证概述与证据

- **范围**：首期 5 个接口 —— 店铺基础信息、商品列表、商品详情、订单列表、订单详情。
- **依据**：Shopee Open Platform 官方 API 参考（`api_id` = 536 / 614 / 612 / 613 / 542 / 557），经官方文档站数据接口抓取，原始 JSON 存 [`platform/_research/api_id_*.json`](../platform/_research/)。
- **MOCK 声明（重要）**：当前**无真实 Partner App / 店铺授权 / access_token**，以下全部为**按官方文档整理的 Mock**。样例响应见 [`platform/mock/sample_responses/`](../platform/mock/sample_responses/)（均含 `"_MOCK": true`）。**未做任何真实调用，不声称联调成功**（Brief 约束 9、10）。
- 5 个接口均为 **Shop API**：`GET` 方法，需 `access_token` + `shop_id`，签名按 Shop API 规则（第 19 节）。

## 19. 通用调用规范

**域名**（与 T003 一致）：

| 环境 | 域名 |
|---|---|
| 生产（SG 就近） | `https://partner.shopeemobile.com` |
| 生产（中国大陆） | `https://openplatform.shopee.cn` |
| 生产（美洲） | `https://openplatform.shopee.com.br` |
| 沙箱 | `https://openplatform.sandbox.test-stable.shopee.sg`（CN：`...shopee.cn`） |

**公共参数**（Shop API，放 query）：`partner_id`、`timestamp`（5 分钟内有效）、`sign`、`access_token`、`shop_id`。

**签名**（Shop API，`path` 不含 host）：
`base_string = partner_id + api_path + timestamp + access_token + shop_id` → `sign = HMAC_SHA256(partner_key, base_string)`（十六进制小写）。

**方法**：GET —— 公共参数 + 业务请求参数全部放 URL query。响应统一包络：
`error`（**成功时为空串**）、`message`（错误详情）、`warning`（成功但部分数据缺失/告警）、`request_id`（报障用）、`response`（业务数据）。

## 20. 店铺基础信息 — `v2.shop.get_shop_info`

| 项 | 值 |
|---|---|
| api_id | 536 |
| Path | `/api/v2/shop/get_shop_info` |
| 方法 | GET（仅需公共参数，**无业务请求参数**） |
| 签名类型 | Shop |

**响应关键字段**：`shop_name`、`region`（站点）、`status`（`NORMAL` / `BANNED` / `FROZEN`）、`is_cb`（是否跨境店）、`merchant_id`（若不属于任何 merchant 则为 null）、`auth_time`（授权时间）、`expire_time`（**授权到期时间**）、`is_sip` / `sip_affi_shops`、`is_upgraded_cbsc`、`shop_fulfillment_flag`（履约类型）、`linked_main_shop_id` / `is_direct_shop` 等店铺结构字段，另有 `request_id`。

> 用途：店铺建档 + **用 `auth_time`/`expire_time` 做授权到期监控与重授权提醒**。MOCK 样例：[`shop_get_shop_info.mock.json`](../platform/mock/sample_responses/shop_get_shop_info.mock.json)。

## 21. 商品列表 — `v2.product.get_item_list`

| 项 | 值 |
|---|---|
| api_id | 614 |
| Path | `/api/v2/product/get_item_list` |
| 方法 | GET |
| 签名类型 | Shop |

**请求参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `offset` | int64 | 是 | 起始条目，默认 0；翻页用 |
| `page_size` | int64 | 是 | 单页大小，**Max=100** |
| `item_status` | string[] | 是 | `NORMAL/BANNED/UNLIST/REVIEWING/SELLER_DELETE/SHOPEE_DELETE`；多值用重复参数（`item_status=NORMAL&item_status=BANNED`） |
| `update_time_from` | timestamp | 否 | 按**商品更新时间**过滤，起始 |
| `update_time_to` | timestamp | 否 | 按商品更新时间过滤，结束 |

**响应**：`response.item[]`（每项含 `item_id`、`item_status`、`tag`、`update_time`）、`response.total_count`、`response.has_next_page`、`response.next_offset`。

> 分页：`offset` + `page_size`。**列表只给 item_id + 状态 + 更新时间，商品详情需再调 get_item_base_info**。增量同步用 `update_time_from/to`。MOCK 样例：[`product_get_item_list.mock.json`](../platform/mock/sample_responses/product_get_item_list.mock.json)。

## 22. 商品详情 — `v2.product.get_item_base_info`（+ `get_item_extra_info`）

**基础信息** `v2.product.get_item_base_info`（api_id 612，GET，Shop）：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `item_id_list` | int64[] | 是 | **批量上限 [0,50]** |
| `need_tax_info` | boolean | 否 | true 时返回 `tax_info` |
| `need_complaint_policy` | boolean | 否 | true 时返回 `complaint_policy` |

**响应** `response.item_list[]` 关键字段：`item_id`、`category_id`、`item_name`、`description`、`item_sku`、`create_time`、`update_time`、`item_status`、`has_model`、`default_model_id`、`price_info[]`（currency/original_price/current_price…）、`image`、`weight`、`dimension`、`logistic_info[]`、`stock_info_v2`、`attribute_list[]`、`brand`、`wholesales[]`、`pre_order`、`condition`、`video_info[]` 等。

**扩展信息** `v2.product.get_item_extra_info`（api_id 613，GET，Shop）：请求同为 `item_id_list`（**上限 [0,50]**）；响应 `response.item_list[]` 含 `item_id`、`sale`（销量）、`views`、`likes`、`rating_star`、`comment_count`。

> **基础信息不含销量/浏览等指标**，需要时另调 `get_item_extra_info`。MOCK 样例：[`product_get_item_base_info.mock.json`](../platform/mock/sample_responses/product_get_item_base_info.mock.json)。

## 23. 订单列表 — `v2.order.get_order_list`

| 项 | 值 |
|---|---|
| api_id | 542 |
| Path | `/api/v2/order/get_order_list` |
| 方法 | GET |
| 签名类型 | Shop |

**请求参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `time_range_field` | string | 是 | `create_time` 或 `update_time` |
| `time_from` | timestamp | 是 | 区间起点；**与 time_to 的最大跨度为 15 天** |
| `time_to` | timestamp | 是 | 区间终点 |
| `page_size` | int32 | 是 | **1..100** |
| `cursor` | string | 否 | 游标；首页留空，翻页用 `next_cursor` |
| `order_status` | string | 否 | `UNPAID/READY_TO_SHIP/PROCESSED/SHIPPED/COMPLETED/IN_CANCEL/CANCELLED/INVOICE_PENDING`（单值） |
| `response_optional_fields` | string | 否 | 如 `order_status`（让列表返回状态） |
| `request_order_status_pending` | boolean | 否 | 迁移期兼容参数，true 支持 PENDING |
| `logistics_channel_id` | int32 | 否 | 仅 BR 有效 |

**响应**：`response.more`（是否还有下一页）、`response.next_cursor`、`response.order_list[]`（默认仅 `order_sn`；请求 `response_optional_fields=order_status` 时附 `order_status`）。

> 分页：**游标（cursor/next_cursor）**。**列表只给 order_sn → 订单详情需批量调 get_order_detail**。时间窗最大 15 天，增量同步需按窗口切片。MOCK 样例：[`order_get_order_list.mock.json`](../platform/mock/sample_responses/order_get_order_list.mock.json)。

## 24. 订单详情 — `v2.order.get_order_detail`

| 项 | 值 |
|---|---|
| api_id | 557 |
| Path | `/api/v2/order/get_order_detail` |
| 方法 | GET |
| 签名类型 | Shop |

**请求参数**：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `order_sn_list` | string | 是 | 多个 `order_sn` 英文逗号连接，**批量上限 [1,50]** |
| `response_optional_fields` | string | 否 | 逗号分隔的可选字段（如 `buyer_user_id,item_list,total_amount,recipient_address,package_list,payment_method,...`）；传入对象字段会带出其下全部 |
| `request_order_status_pending` | boolean | 否 | 迁移期兼容参数 |

**响应** `response.order_list[]` 关键字段（据官方样例整理）：`order_sn`、`order_status`、`currency`、`total_amount`、`create_time`、`update_time`、`pay_time`、`ship_by_date`、`days_to_ship`、`payment_method`、`fulfillment_flag`、`estimated_shipping_fee`、`actual_shipping_fee_confirmed`、`message_to_seller`、`note`、`note_update_time`、`buyer_user_id`、`buyer_username`、`cancel_by`、`cancel_reason`、`cod`、`dropshipper`、`split_up`、`item_list[]`、`package_list[]`、`recipient_address{}` 等。

- `item_list[]` 元素：`item_id`、`item_name`、`item_sku`、`model_id`、`model_name`、`model_sku`、`model_original_price`、`model_discounted_price`、`model_quantity_purchased`、`order_item_id`、`image_info`、`promotion_id`/`promotion_type` 等。
- `package_list[]` 元素：`package_number`、`logistics_status`、`shipping_carrier`、`logistics_channel_id`、`parcel_chargeable_weight_gram`、`item_list[]` 等。

> ⚠️ **PII 默认脱敏**：官方样例中 `recipient_address` 的 `name`=「P******n」、`phone`=「******64」、`full_address`=「Ấp******」；未获批敏感数据权限时只能拿到脱敏值（见 T003 第 9 节 / 官方《Requesting Access to Sensitive Data》）。
> ⚠️ 官方该接口**示例 cURL 的 host 为 `https://open.admin.shopee.io`（内部示例域名）**，真实调用 host 应为 `partner.shopeemobile.com`（依《API calls》）；且该示例 JSON 存在一处**缺少逗号的格式笔误**（`logistics_channel_id` 后缺 `,`）——**以字段语义为准，host 以联调为准**（列入第 28 节未验证）。MOCK 样例：[`order_get_order_detail.mock.json`](../platform/mock/sample_responses/order_get_order_detail.mock.json)。

## 25. 分页 / 速率限制 / 数据更新时间 汇总

| API | 分页方式 | 单页/批量上限 | 时间过滤 | 数据更新时间字段 |
|---|---|---|---|---|
| shop.get_shop_info | 无 | — | — | —（含 auth_time/expire_time） |
| product.get_item_list | offset + page_size | page_size ≤ 100 | update_time_from/to | `item.update_time` |
| product.get_item_base_info | 无（批量 item_id） | item_id_list ≤ 50 | — | `update_time` |
| product.get_item_extra_info | 无（批量 item_id） | item_id_list ≤ 50 | — | — |
| order.get_order_list | cursor 游标 | page_size 1..100 | time_from/to（**≤15 天**，create_time/update_time） | `order_list[].order_sn`（状态可选）→ 详情取 `update_time` |
| order.get_order_detail | 无（批量 order_sn） | order_sn_list ≤ 50 | — | `update_time` / `create_time` / `pay_time` |

**速率限制**：上述 API 的官方参考 `rate_limit` 字段均为 `[0,0,0]`，**官方未公布具体 QPS 数值**。→ 列入未验证事项；实现上按"保守并发 + 指数退避 + 处理限流错误（如 429/限流 error code）+ 记录 request_id"处理，**不臆造具体数值**。

**数据更新时间 / 增量同步**：商品用 `update_time`（`get_item_list` 支持 update_time 区间）；订单用 `update_time` 或 `create_time`（15 天窗口切片）；`SyncCursor` 应持久化 offset（商品）/cursor（订单）/最近 update_time。

## 26. 授权权限与敏感字段

- 5 个接口均为 **Shop API**：必须先在 T003 完成店铺授权，持有对应 `shop_id` 的 `access_token`。
- **API 权限由 App 类型 + 已获批权限清单决定**（官方 `api_permission` 字段列出可用 App 类型）：
  - `shop.get_shop_info` / `product.*` / `order.*` 均支持 **ERP System、Seller In House System**；
  - 商品类另支持 **Product Management**；订单类另支持 **Order Management** 等（逐接口见官方 API 参考）。
  - **未获批的 API 即便有 token 也会被拒**。
- **PII**：订单详情的 `recipient_address`（姓名/电话/地址）默认**脱敏**；未获批敏感数据权限只能取脱敏值。落库时默认按脱敏值存储，若确需明文须先通过敏感数据审批（T003 第 9 节）。

## 27. Mock 数据与签名自测（`platform/mock/`）

> 全部为 MOCK，非真实返回；详见 [`platform/mock/README.md`](../platform/mock/README.md)。

| 文件 | 说明 |
|---|---|
| `platform/mock/shopee_sign.py` | Shopee v2 签名工具（base string / HMAC-SHA256 / 生成签名 URL；纯本地不联网） |
| `platform/mock/self_test.py` | 签名自测：用 MOCK 凭证为 5 个数据 API 构造带签名 URL（不联网） |
| `platform/mock/test_shopee_sign.py` | 签名算法单元测试（unittest，含官方 base string 示例比对 + 固定向量） |
| `platform/mock/sample_responses/*.mock.json` | 5 个接口的 MOCK 样例响应（均 `_MOCK: true`） |

**实测结果（本地 Python 3.11.6，已实际运行）**：
- 单元测试：`python platform/mock/test_shopee_sign.py` → **Ran 11 tests, OK（11/11 通过，0 失败）**。测试覆盖：Shop/Merchant/Public 三类 base string 顺序、Shop 与 Merchant 的 base string 与官方示例**逐字符一致**、HMAC 输出 64 位小写十六进制、固定向量回归、参数校验。
- 签名自测：`python platform/mock/self_test.py` → **SELF-TEST PASS: 5/5**（5 个 API 均生成 64 位十六进制 sign，未联网）。
- Mock JSON：5 个 `*.mock.json` 均可解析且 `_MOCK=true`。
- **说明**：以上仅验证"我们实现的签名算法符合官方规则"，**不代表调通了 Shopee 服务**（无真实凭证）。

## 28. 未验证事项（T004）

1. **无真实授权 / 无真实调用**：5 个接口均未真实调用；字段结构仅据官方样例整理，真实返回可能有版本差异。
2. **速率限制数值未公布**：官方 `rate_limit=[0,0,0]`，具体 QPS 未知，需按官方 FAQ/联调确认。
3. **官方订单详情样例异常**：示例 host 为内部域名 `open.admin.shopee.io`，且 JSON 有一处缺逗号笔误；真实 host 与字段以联调为准。
4. **字段全量性**：`stock_info_v2`、`package_list`、`logistic_info` 等嵌套字段仅按样例部分核对，未逐字段比对官方定义。
5. **PII 明文可否获取**：未验证（依赖敏感数据审批）。
6. **站点差异**：如 BR 的 `logistics_channel_id`、VN 的本地化字段等未逐站点验证。
7. **15 天时间窗边界**（跨月/时区/夏令时）未实测。
8. **大数量分页稳定性与并发限速**未实测（无真实数据量）。

## 29. 官方文档来源链接（数据 API）

| 接口 | api_id | 官方 URL |
|---|---|---|
| v2.shop.get_shop_info（店铺基础信息） | 536 | [https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1) |
| v2.product.get_item_list（商品列表） | 614 | [https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1](https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1) |
| v2.product.get_item_base_info（商品详情-基础） | 612 | [https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1](https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1) |
| v2.product.get_item_extra_info（商品详情-扩展） | 613 | [https://open.shopee.com/documents/v2/v2.product.get_item_extra_info?module=89&type=1](https://open.shopee.com/documents/v2/v2.product.get_item_extra_info?module=89&type=1) |
| v2.order.get_order_list（订单列表） | 542 | [https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1) |
| v2.order.get_order_detail（订单详情） | 557 | [https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1](https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1) |
| API calls（签名与公共参数规则） | — | [https://open.shopee.com/developer-guide/16](https://open.shopee.com/developer-guide/16) |

## 30. 对同步引擎实现的约束（T004 → 供 T005/T006 参考）

1. **两段式拉取**：商品 `get_item_list`→批量 `get_item_base_info`(≤50)；订单 `get_order_list`→批量 `get_order_detail`(≤50)。
2. **增量同步**：商品按 `update_time` 区间；订单按 `update_time`/`create_time` **15 天窗口切片**；游标/offset/最近时间戳存 `SyncCursor`。
3. **限速与重试**：QPS 未公布 → 保守并发 + 指数退避 + 限流错误专门处理 + 全量记录 `request_id` 便于报障；按 `shop_id` 维度隔离配额。
4. **Token/签名边界**：签名与 Token 仅在 Service 层完成；**DSH Agent 不接触 partner_key/access_token**（Brief 约束 4、5）。
5. **PII 落库**：默认存脱敏值；确需明文须先过敏感数据审批；原始响应可留存 raw JSON 但须按敏感数据处理与审计。
6. **字段裁剪**：首期只落库业务必需字段 + 保留原始 JSON 快照，避免过度建模第三方易变字段。

---

_（第二部分 T004 数据 API 章节完；所有结论来自官方文档，Mock 样例均标注 MOCK，未真实联调。）_

---

# 第三部分 · P1-008 Shopee 真实接入准备（资质 / 站点 / 权限 / 凭证清单）

> 本部分**不重复**前两部分的调研，仅做"从技术验证 → 真实接入"所需的**资质、站点选择、权限、凭证**的收敛与清单化。技术细节（授权链路、数据 API、签名）见第一部分（第 2–17 节）与第二部分（第 18–30 节），此处只引用并标注官方来源。
> **核心原则（重申）**：当前**无真实 Partner App / Test·Live Partner ID·Key / 店铺授权 / access_token**。在此状态下**只能使用 Mock**（见 [`platform/mock/`](../platform/mock/)，均标 `_MOCK:true`），**不得伪造任何"联调成功 / 真实返回"**（Brief 约束 9、10）。下表中所有"当前状态"为事实记录，未取得的即为"待提供/待验证"。

## 31. Partner App 申请要求与流程

来源：官方《Developer account registration》[https://open.shopee.com/developer-guide/12](https://open.shopee.com/developer-guide/12)、官方《App management》[https://open.shopee.com/developer-guide/14](https://open.shopee.com/developer-guide/14)。（技术细节见本文第 2 节）

**申请路径（CrossBorder AI 作为服务商 → 应申请 ISV 账号）**：

1. **注册开发者账号**：邮箱注册 → 验证码 → 设密码。
2. **选择账号类型**：`Third-party Partner Platform (ISV)`（服务其他卖家；CrossBorder AI 属于此类型）。**不选** Individual / Registered Business Seller（仅能服务自营店）。
3. **提交资质并等待审批**：ISV 需提供有效营业执照、**线上产品 URL（HTTPS / TLS1.2 / 安全评级 A）**、试用账号等；跨境 ISV（含中国 CB-CN）另需：**申请前先通知 Account Manager**、营业执照经营范围含软件开发、注册资本 **> 100,000 RMB**。审核约 **10 个工作日**（印尼 14 个）。
4. **创建 App**：Console → Create App，选 App Type / 名称 / 描述 / Logo。创建即得 **Test Partner ID + Test Key（仅沙箱）**。
5. **测试完成后 Go Live**：App List → Go Live 填信息 → **24 小时后审核**；通过后得 **Live Partner ID + Live Key（生产）**。
6. **配置回调域名**：在 App 编辑页分别配置 **Test Redirect URL Domain** 与 **Live Redirect URL Domain**（HTTPS）。

> 官方依据：账号类型/ISV 资质/审核时长见 [developer-guide/12](https://open.shopee.com/developer-guide/12)；App 创建/密钥/Go Live/回调域名见 [developer-guide/14](https://open.shopee.com/developer-guide/14)、[developer-guide/20](https://open.shopee.com/developer-guide/20)。

## 32. 首期站点与店铺形态（本地店 vs 跨境店）

来源：站点可服务范围见官方《Developer account registration》资格表 [https://open.shopee.com/developer-guide/12](https://open.shopee.com/developer-guide/12)；本地/跨境差异与 Merchant API 适用范围见官方《API calls》[https://open.shopee.com/developer-guide/16](https://open.shopee.com/developer-guide/16)；店铺字段 `is_cb`/`merchant_id` 见 `v2.shop.get_shop_info` [参考](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1)。

**官方可服务站点**（部分，来自资格表）：SG、MY、TH、TW、ID、VN、PH、MX、CO、CL、BR、CB-KR、CB-JP、CB-CN（各地对卖家/ISV 资质要求不同；中国跨境 ISV 有额外注册资本/经营范围要求）。

**两种店铺形态对集成的直接影响**：

| 维度 | 本地店（Local） | 跨境店（Cross-border / CB / CNSC） |
|---|---|---|
| 主要 API | **Shop API**（shop_id） | **Shop API + Merchant API**（merchant_id） |
| 是否需 Merchant API | **否**（官方：仅跨境卖家需要 Merchant API） | **可能需要**（若要按商家主账号聚合/管理多店） |
| 授权主体 | 店铺账号授权（返回 `shop_id`） | 主账号授权（返回 `main_account_id`，兑换后含 `merchant_id_list`/`shop_id_list`；跨国卖家需勾选 "Auth Merchant"） |
| get_shop_info 标识 | `is_cb=false` | `is_cb=true`，可能带 `merchant_id` |
| 沙箱测试 | Sandbox v2 可建本地测试店 | 可选 CNSC / 跨境测试店（需先建 Merchant 主账号并绑定店铺） |

```mermaid
flowchart TD
    A[首期站点与店铺形态确定] --> B{是否跨境店?}
    B -- 否(本地店) --> C[仅 Shop API<br/>auth_type=seller, 用 shop_id]
    B -- 是(跨境店) --> D{是否需按商家主账号聚合?}
    D -- 否 --> C
    D -- 是 --> E[Shop API + Merchant API<br/>主账号授权 main_account_id → merchant_id_list]
    C --> F[权限: 商品/订单 API + App 权限获批]
    E --> F
    F --> G{是否需要买家 PII 明文?}
    G -- 否 --> H[默认脱敏, 直接接入]
    G -- 是 --> I[先过敏感数据审批<br/>渗透测试报告 + PII 声明]
```

> **待产品确认（P1-008 关键决策）**：① 首期选哪个/哪些站点？② 面向"本地店"还是"跨境店"卖家？③ 是否需要 Merchant API（依赖②）。此三点决定后续权限清单与数据模型（T006 的 Store/PlatformAccount 维度）。

## 33. Shop API 与 Merchant API 适用范围

来源：官方《API calls》API 类型说明 [https://open.shopee.com/developer-guide/16](https://open.shopee.com/developer-guide/16)；`v2.public.get_shops_by_partner` / `get_merchants_by_partner`（module 104）。技术对比见本文第 8 节。

- **Shop API**：公共参数 `partner_id + timestamp + sign + access_token + shop_id`；适用于所有店铺的单店商品/订单/物流等；**首期商品/订单接口均属 Shop API**。
- **Merchant API**：公共参数用 `merchant_id` 替代 `shop_id`；**官方明确仅跨境卖家需要**，本地卖家不用。
- **发现已授权对象**：`get_shops_by_partner`（店铺）/ `get_merchants_by_partner`（商家）用于授权后枚举。

> 结论：首期若面向本地店，**Shop API 即可满足**；若面向跨境店且需按商家聚合，再叠加 Merchant API。**具体取舍待第 32 节产品决策**。

## 34. 商品/订单所需权限清单

来源：各接口官方 `api_permission`（App 类型）字段 + 官方《App management》[https://open.shopee.com/developer-guide/14](https://open.shopee.com/developer-guide/14)；敏感数据见《Requesting Access to Sensitive Data》[https://open.shopee.com/developer-guide/718](https://open.shopee.com/developer-guide/718)。

**首期需开通的 API（均在第二部分详述）**：

| 能力 | API | api_id | 默认支持的 App 类型（官方 api_permission） |
|---|---|---|---|
| 店铺信息 | `v2.shop.get_shop_info` | 536 | ERP System、Seller In House System、Product/Order Management 等 |
| 商品列表 | `v2.product.get_item_list` | 614 | ERP System、Seller In House System、Product Management 等 |
| 商品详情 | `v2.product.get_item_base_info` | 612 | ERP System、Seller In House System、Product/Order Management、Accounting 等 |
| 商品销量扩展 | `v2.product.get_item_extra_info` | 613 | ERP System、Seller In House System、Product Management 等 |
| 订单列表 | `v2.order.get_order_list` | 542 | ERP System、Seller In House System、Order Management 等 |
| 订单详情 | `v2.order.get_order_detail` | 557 | ERP System、Seller In House System、Order Management 等 |

**App 类型建议**：首期以**一个 App** 覆盖商品+订单+店铺 → 建议 **`ERP System`**（官方：除 Chat/Ads 外全部 API）；如后续只需部分能力，可用 Custom App 精确申请（避免过度授权）。**新建 App 仅 v2.0 权限，不能调 v1.0**。

**额外需申请/注意**：
- **敏感数据（PII）**：默认脱敏；如需买家姓名/电话/地址明文，须通过敏感数据审批（ISV 特定市场需渗透测试报告 + PII Necessity Declaration + 服务器 IP 声明，授权有效期 2 年）。
- **未获批的 API 即便有 token 也会被拒**（权限以 App 已获批清单为准）。

## 35. 真实联调所需凭证清单（Checklist）

> 完整可勾选版见 [`platform/prep/CREDENTIALS_CHECKLIST.md`](../platform/prep/CREDENTIALS_CHECKLIST.md)。下表为汇总（状态以当前事实为准：**均为待提供/待验证，尚无一项已取得**）。

| # | 凭证 / 前置项 | 用途 | 官方依据 | 当前状态 | 负责方 |
|---|---|---|---|---|---|
| 1 | ISV 开发者账号（企业资质：营业执照、经营范围含软件开发、注册资本>100k RMB〔CB-CN〕） | 创建 App 的前提 | [developer-guide/12](https://open.shopee.com/developer-guide/12) | 待提供 | 产品/公司主体 |
| 2 | 已通知 Shopee Account Manager（跨境 ISV 申请前） | 申请前置 | [developer-guide/12](https://open.shopee.com/developer-guide/12) | 待确认 | 产品负责人 |
| 3 | 线上产品 URL（HTTPS/TLS1.2、安全评级 A）+ 试用账号 | ISV 资质审核材料 | [developer-guide/12](https://open.shopee.com/developer-guide/12) | 待提供 | 产品/研发 |
| 4 | App（选定 App 类型，如 ERP System） | 权限与凭证载体 | [developer-guide/14](https://open.shopee.com/developer-guide/14) | 待创建 | 产品负责人 |
| 5 | **Test Partner ID + Test Key** | 沙箱授权/调用 | [developer-guide/14](https://open.shopee.com/developer-guide/14) | 待提供 | 产品负责人（创建 App 后） |
| 6 | **Live Partner ID + Live Key** | 生产授权/调用 | [developer-guide/14](https://open.shopee.com/developer-guide/14) | 待提供（Go Live 审核通过后） | 产品负责人 |
| 7 | **Test Redirect URL Domain**（HTTPS） | 沙箱回调域名校验 | [developer-guide/20](https://open.shopee.com/developer-guide/20) | 待提供 | 研发/运维 |
| 8 | **Live Redirect URL Domain**（HTTPS） | 生产回调域名校验 | [developer-guide/20](https://open.shopee.com/developer-guide/20) | 待提供 | 研发/运维 |
| 9 | App 状态 = **Online** | 生产可授权/可调用前提 | [developer-guide/14](https://open.shopee.com/developer-guide/14) | 待验证 | 产品负责人 |
| 10 | App **API 权限清单获批**（商品/订单/店铺） | 调用业务 API | [developer-guide/14](https://open.shopee.com/developer-guide/14) | 待验证 | 产品负责人 |
| 11 | **Sandbox 测试账号**（Sandbox v2 测试店铺/商家，OTP=123456） | 沙箱联调 | [developer-guide/644](https://open.shopee.com/developer-guide/644) | 待提供 | 产品负责人 |
| 12 | 测试店铺授权（`shop_id`/`main_account_id` → `access_token`/`refresh_token`） | 真实调用前置 | [developer-guide/20](https://open.shopee.com/developer-guide/20) | 待执行 | 平台研发 + 卖家 |
| 13 | 敏感数据审批：渗透测试报告（ISV 特定市场）+ PII Necessity Declaration + 服务器 IP 声明 | 获取未脱敏 PII | [developer-guide/718](https://open.shopee.com/developer-guide/718) | 待评估/提供 | 安全/研发 |
| 14 | 生产静态 IP 声明（IT Assets；动态 IP 需说明理由） | 生产安全校验 | [developer-guide/14](https://open.shopee.com/developer-guide/14) | 待提供 | 运维 |
| 15 | 首期站点确认（SG/MY/TH/ID/VN/PH/TW/BR/…） | 决定本地/跨境与字段 | [developer-guide/12](https://open.shopee.com/developer-guide/12) | 待产品确认 | 产品负责人 |
| 16 | 店铺形态确认（本地店 vs 跨境店；是否需 Merchant API） | 决定 API/数据模型 | [developer-guide/16](https://open.shopee.com/developer-guide/16) | 待产品确认 | 产品负责人 |

> **安全红线**：`partner_key` / `access_token` / `refresh_token` 属最高机密，只能由后端 Service 层加密持有，**不得进入 DSH Agent、前端或日志**（Brief 约束 4）。

## 36. 待验证事项（P1-008）

1. **站点与店铺形态未定**：影响本地/CB 策略与是否启用 Merchant API，进而影响数据模型与权限清单。
2. **App 类型与权限审批结果未知**：ERP System 是否足够、需否 Custom App、哪些 API 会被拒，均待审批/联调确认。
3. **敏感数据审批可行性未评估**：是否满足渗透测试报告 + PII 声明条件未知。
4. **回调域名未定**：Test/Live Redirect URL Domain 尚未配置，域名校验行为未实测。
5. **沙箱测试账号是否存在**：未创建/未确认。
6. **新旧授权链接实际生效**：正文推荐无 sign 新链，代码示例仍用旧签名链（见第 3.2 节）。
7. **Go Live 审核时长/结果**：官方称 24 小时审核，实际以提交为准。
8. **生产静态 IP 可用性**：是否具备静态 IP（官方强烈建议）未确认。
9. **数据 API 速率限制**：官方 `rate_limit=[0,0,0]` 未公布（见第 25 节）。
10. **实际生产可用时间**：依赖上述全部到位，未排期。

## 37. 官方文档来源链接（P1-008 引用汇总）

| 主题 | 官方 URL |
|---|---|
| Developer account registration（账号类型 / ISV 资质 / 审核时长 / 站点资格） | [https://open.shopee.com/developer-guide/12](https://open.shopee.com/developer-guide/12) |
| App management（创建 / Test·Live Key / Go Live / 状态 / 回调域名 / IT Assets） | [https://open.shopee.com/developer-guide/14](https://open.shopee.com/developer-guide/14) |
| Authorization and Authentication（授权链接 / 回调 / Token / 取消授权） | [https://open.shopee.com/developer-guide/20](https://open.shopee.com/developer-guide/20) |
| API calls（API 类型 Shop/Merchant/Public、签名、公共参数） | [https://open.shopee.com/developer-guide/16](https://open.shopee.com/developer-guide/16) |
| Sandbox Testing V2（沙箱测试账号 / OTP / 本地 vs 跨境测试店） | [https://open.shopee.com/developer-guide/644](https://open.shopee.com/developer-guide/644) |
| Requesting Access to Sensitive Data（PII / 渗透测试 / 2 年） | [https://open.shopee.com/developer-guide/718](https://open.shopee.com/developer-guide/718) |
| v2.shop.get_shop_info（is_cb / merchant_id / auth_time / expire_time） | [https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1) |
| v2.public.get_shops_by_partner / get_merchants_by_partner（已授权对象枚举） | [https://open.shopee.com/documents/v2/v2.public.get_merchants_by_partner?module=104&type=1](https://open.shopee.com/documents/v2/v2.public.get_merchants_by_partner?module=104&type=1) |

## 38. 落地里程碑建议（真实接入路径）

1. **M0（当前）**：全部 Mock + 签名单测，无真实凭证，**不对外宣称已接入**。
2. **M1 资质**：ISV 账号审批通过 + Account Manager 已通知（第 35 节 #1/#2/#3）。
3. **M2 沙箱**：拿到 Test Partner ID+Key + Sandbox 测试账号 + Test 回调域名 → 跑通沙箱授权与 5 个数据 API（替换 Mock 为沙箱实测，仍不称生产）。
4. **M3 权限与敏感数据**：App API 权限获批 +（如需）PII 审批通过。
5. **M4 生产**：Go Live 审核通过 → Live Partner ID+Key + Live 回调域名 + 静态 IP 声明 → 生产灰度授权真实店铺。
6. 每一步真实结果都要回填本文"未验证事项"，**未实际跑通的不标通过**。

---

_（第三部分 P1-008 真实接入准备完；所有结论附官方 URL，尚无真实凭证，凭证清单见 platform/prep/CREDENTIALS_CHECKLIST.md。）_

---

# 第四部分 · P1-006 OAuth 安全加固（实现）

> 本部分记录 **实现**（非仅调研）：在平台集成层 `platform/crossborder_oauth/` 落地 OAuth 授权流程的服务端安全加固，**复用** P1-003 租户上下文、P1-004 加密接口与阶段 0 `OAuthState/PlatformAccount/PlatformCredential` 模型。
> **无真实授权**：Code 兑换/刷新使用 `MockShopeeTokenExchanger`（`is_mock=True`），**不联网、不伪造真实返回**。

## 39. 概述、实现位置与复用边界

- **位置**：`platform/crossborder_oauth/`（平台集成层，属 Platform Agent 归属）。未改动 `backend/app/**`。
- **复用**：
  - 加密：`app.core.crypto`（Fernet/MultiFernet）+ `app.db.types.EncryptedString`（P1-004）；
  - 租户：`app.security.tenant.TenantContext / assert_tenant_access`（P1-003）；
  - 模型：`OAuthState`（`state_token_hash` UK、`redirect_uri`、`code_verifier` 加密列、`status`、`expires_at/consumed_at`）、`PlatformAccount`、`PlatformCredential`（`secret_value` 加密列）（阶段 0 T006）。
- **DB 变更**：**无**（完全复用既有表/列，故**不需要新增 Alembic 迁移**）。若后续需新增字段/表，必须补迁移（遵循「改 DB 必须有迁移」）。
- **API 变更**：本任务为**服务层实现**，未新增 HTTP 路由（OAuth 回调路由接线由后续把本层接入 `backend/app/api` 的任务负责），因此**无对外 API 契约变更**；安全行为以服务级单测覆盖（见 §45）。
- **配置**：`OAuthSecurityConfig`（`PLATFORM_OAUTH_*` 环境变量），`state_secret` 必填（可回退 `AUTH_JWT_SECRET`）；回调白名单未配置时 **fail-closed**。

**文件清单**

| 文件 | 职责 |
|---|---|
| `platform/crossborder_oauth/state.py` | OAuthState 生成/校验/原子单次消费；授权链接构造 |
| `platform/crossborder_oauth/redirect.py` | redirect_uri 白名单校验 + 绑定一致性 |
| `platform/crossborder_oauth/code_store.py` | Authorization Code 一次性消费（内存/Redis 实现） |
| `platform/crossborder_oauth/tokens.py` | Token 加密保存（调 P1-004）+ 安全视图（无明文） |
| `platform/crossborder_oauth/refresh.py` | Token 刷新轮换、指数退避、告警占位 |
| `platform/crossborder_oauth/exchange.py` | 兑换/刷新抽象 + **MockShopeeTokenExchanger** |
| `platform/crossborder_oauth/pkce.py` | PKCE 官方支持性核实（结论：待验证） |
| `platform/crossborder_oauth/callback.py` | 回调编排（串起 ①②③④⑥） |
| `platform/crossborder_oauth/config.py` / `common.py` / `errors.py` | 配置 / 工具 / 异常 |
| `platform/crossborder_oauth/tests/test_oauth_security.py` | 26 条安全单测 |

## 40. OAuth State：生成 / 校验 / 一次性 / 绑定会话（防 CSRF）

来源依据：官方《Authorization and Authentication》[https://open.shopee.com/developer-guide/20](https://open.shopee.com/developer-guide/20)（授权链接含 `state`；回调原样返回）。

| 属性 | 实现 |
|---|---|
| **只存 Hash** | `state_token_hash = HMAC_SHA256(state_secret, raw_state + "\x1f" + session_id)`；原始 state 不落库（库内仅 64 位 hex） |
| **绑定会话** | 哈希输入含 `session_id`；回调会话不同 → 哈希不匹配 → 视为无效 state（防跨会话 CSRF） |
| **一次性** | 消费用「条件 `UPDATE ... WHERE status='pending'`」原子改 `consumed`，`rowcount==1` 才算成功（并发/重放仅一次成功） |
| **有效期** | `expires_at`（默认 600s，与 Shopee code 10 分钟对齐）；过期置 `expired` 并拒绝 |
| **绑定 redirect** | 创建时存 `redirect_uri`；回调校验与绑定值一致（防调包） |

## 41. 回调 `redirect_uri` 白名单（防开放重定向/截码）

来源依据：官方要求回调域名须与 App Console 配置的 Redirect URL Domain 一致（[developer-guide/20](https://open.shopee.com/developer-guide/20)）。

- 规则（全部满足）：绝对地址；`require_https` 时须 `https`（本地回环 `localhost/127.0.0.1/::1` 例外）；host 命中 `allowed_redirect_hosts` 或完整 URI 命中 `allowed_redirect_uris`；**白名单为空即拒绝（fail-closed）**。
- 回调编排中**先校验白名单再兑换**（`test_callback_rejects_bad_redirect_before_exchange` 证明不会进入兑换）。

## 42. Authorization Code 一次性消费 + 防回调重放（双层）

1. **State 单次消费**（§40）：同一回调（携带同一 state）第二次到达 → `StateConsumedError`（防整段回调重放）。
2. **Code 单次消费**（`code_store.py`）：对 `SHA-256(code)` 做「首次 True / 重复 False」幂等门；即便换了新 state 复用同一 code，也会被 `CodeReplayError` 拒绝（`test_callback_same_code_new_state_rejected`）。
3. Shopee 侧 code 本身一次性（官方：10 分钟、仅一次）；我方额外幂等门属**纵深防御**。

> 生产多实例部署：使用 `RedisCodeConsumptionStore`（`SET NX EX`）替代内存实现；该 Redis 实现**未在真实 Redis 上验证**（列入未验证）。

## 43. PKCE 官方支持性核实（结论：**待验证**，不假设支持）

**核实方式与依据**：
- 查阅官方《Authorization and Authentication》[https://open.shopee.com/developer-guide/20](https://open.shopee.com/developer-guide/20) 与《API calls》[https://open.shopee.com/developer-guide/16](https://open.shopee.com/developer-guide/16)、v2 token 相关 API 参考。
- 授权链接参数仅 `partner_id / auth_type / redirect_uri / response_type / state`，**未出现** `PKCE` / `code_challenge` / `code_challenge_method` / `code_verifier`。
- 对本地留存的官方原文（`platform/_research/guide_zh_20.json` 等）全文检索 `pkce|code_challenge|code_verifier` → **0 命中**。

**结论**：**官方文档未明确支持 PKCE，标记「待验证」；不得假设支持**。实现默认 `pkce_enabled=False`，授权链接默认**不发送** `code_challenge`（`test_authorize_url_default_no_pkce`）；`pkce.py::shopee_pkce_support()` 返回 `status="unverified"` 并附官方 URL。模型已有 `oauth_states.code_verifier`（加密列）为将来万一确认支持时就绪。

## 44. Token 服务端加密保存 + 防泄漏 + 刷新轮换

**加密保存（调用 P1-004 接口）**：`TokenVault.save_tokens()` 通过 `PlatformCredential.secret_value`（`EncryptedString`，底层 `app.core.crypto`）落库——**明文写入、库内密文**；`encryption_key_version` 记录密钥版本。单测 `test_token_encrypted_at_rest_and_safe_view` 断言：库内 `secret_value` ≠ 明文、明文不在密文中、`crypto.decrypt(库内密文)==明文`。

**防泄漏（Token 不进日志/提示/MCP 响应）**：
- 对外仅暴露 `TokenView` / `safe_summary()`（`present`/`expires_at`/`status`/`key_version`，**无 secret**）；`mask_secret()` 恒为 `***`。
- `OAuthCallbackResult.as_dict()` 只含安全视图；单测断言响应 JSON 不含 `MOCK_ACCESS` 明文。
- 约定：`get_token()` 仅限服务端 Service 内部使用，禁止写入日志/提示/MCP 响应（与 SECURITY §3.1.3 一致）。

**刷新与失败处理**（`refresh.py`）：
- 成功：用 refresh_token 换新 access/refresh，**轮换保存**（新 refresh 覆盖旧值，`rotated_at` 更新）——`test_refresh_rotation_saves_new_refresh`。
- 失败：指数退避 `delay=min(base*2^attempt, max)` 计算 `next_retry_at`；达阈值（默认 3 次）触发**告警占位**（`Notifier`，仅记录 account/attempt/error_type，**不含 token**）并将凭证置 `EXPIRED`——`test_refresh_failure_backoff_and_alert`（验 30s→60s 退避与告警、无 token 泄漏）。

## 45. 测试与验证结果 / 未验证事项

**真实执行（Python 3.12.13，内存 SQLite，P1-004 真 Fernet 密钥）**：

```text
$ backend\.venv\Scripts\python.exe -m pytest platform\crossborder_oauth\tests -q
26 passed in 0.41s
```

覆盖：state 只存 Hash/随机唯一/一次性/错会话/跨租户/过期/redirect 不一致；redirect 白名单（接受/拒主机/拒 http/空白名单 fail-closed/回环例外）；code 一次性；Token 库内密文+安全视图+跨租户拒绝；回调 Mock 兑换+ replay 拒绝+同码新 state 拒绝+坏 redirect 先拒；刷新轮换/退避/告警；PKCE 结论 unverified+授权链接默认无 code_challenge；P1-004 加解密往返。

**未验证事项（P1-006）**：
1. 真实 Shopee OAuth 联调未做（无 Partner App / 店铺授权）→ Code 兑换与刷新均为 **Mock**。
2. **PKCE 官方支持性未核实**（官方文档未明确）——已标「待验证」，默认不启用。
3. Redis code 去重实现（多实例）未在真实 Redis 上验证。
4. MySQL 8 下 BigInteger/加密列落库未验证（本机 SQLite）；模型沿用阶段 0 已定稿结构。
5. HTTP 回调路由尚未接入 FastAPI（本任务为服务层）；接入时须补端到端 API 测试与鉴权上下文传递联调。
6. 真实 `refresh_token` 30 天/`access_token` 4h 周期与失败码映射未实测（依官方文档，见 §10/§6）。

**官方来源**：授权/state/PKCE 检索依据 [developer-guide/20](https://open.shopee.com/developer-guide/20)；签名/API 类型 [developer-guide/16](https://open.shopee.com/developer-guide/16)；敏感数据 [developer-guide/718](https://open.shopee.com/developer-guide/718)。

---

_（第四部分 P1-006 OAuth 安全加固完；实现见 platform/crossborder_oauth/，26 条单测真实通过，无真实授权仅 Mock。）_

---

# 第五部分 · P2.6-004 能力驱动 Shopee Adapter（Mock 实现）

## 46. 概述、实现位置与状态

- **状态：Implemented (Mock)。真实 Shopee = NOT VERIFIED**（无 Partner Key / 未做 Sandbox / 未联调）。
- 实现位置：`backend/app/adapters/platforms/shopee/**`（能力驱动，业务层零 shop_type 分支）。
- 依据：[ADR-0004](ADR/0004-capability-driven-shopee-adapter.md)、[`SHOPEE_TW_ADAPTER_CONTRACT.md`](SHOPEE_TW_ADAPTER_CONTRACT.md)。

## 47. 能力驱动 Adapter 落地

- **Capability Registry**（`registry.py`）：元数据字段 `capability/shop_types/regions/required_scopes/
  required_credentials/verification_status/enabled/unsupported_reason/requires_approval/official_url`；
  `resolve()` 纯函数，**UNVERIFIED/DISABLED fail-closed**；Local 不推断 CB（元数据逐项判定）。
- **统一 Credential Provider**（`auth.py`）：作用域区分 **平台应用 partner_key / 组织 tenant /
  店铺 access_token**；支持 `validate/invalidate/refresh`；Adapter 只持 `AccessTokenRef`（不透明），
  明文仅内部解引用用于签名，**不进 DTO/日志/响应**（Brief 约束 4）。
- **单一 Adapter 接口**（`adapters/base.py`）：`list_products/get_product/list_product_variations`、
  `list_orders/get_order/list_order_items`、`get_inventory/list_inventory/get_stock_by_sku`；
  `LocalShopAdapter`/`CrossBorderShopAdapter` 仅声明 shop_type，**不复制两套实现**。

## 48. 接口约束（实现口径）

- **商品**：分页 `PageResult`（offset/page_size≤100）；错误映射；限流异常 + 退避重试。
- **订单**：时间范围 **≤15 天**（本地前置校验）；**买家 PII 默认脱敏**（`***MASKED***`）；
  `get_order(include_pii=True)` 需 `pii_approved`，否则 `CapabilityRequiresApprovalError`。
- **库存**：统一 `InventoryDTO`，**保留平台原始 item_id/model_id/status**。
- **写能力**：`product.write`/`inventory.write` 保持 **DISABLED**（本批不实现真实写入）。

## 49. Mock Client 与测试

- `mock.MockShopeeClient` 覆盖：签名、请求参数、分页、业务错误、Token 失效、限流、网络超时、
  重试、不支持能力、Local/CB 差异、凭证缺失、Secret 泄露检测。
- 单测：`backend/tests/test_shopee_adapter.py`。**Mock 通过 ≠ 真实联调通过**。

## 50. 未验证事项（P2.6-004）

1. **真实 Shopee 全部 NOT VERIFIED**：无 Partner Key / 无店铺授权 / 未做 Sandbox / 未联调。
2. 限流 QPS、错误码明细、TW 站点逐接口全量可用性：官方未明示，UNVERIFIED。
3. 真实 HTTP 客户端（发网络请求）未实现；Mock 客户端可替换接口已就绪。
4. `logistics.read` 能力元数据已声明，对应方法本批未实现（后续批次）。
5. **本地验证阻塞**：本机 workspace 文件夹的 Windows 权限异常导致所有 shell 命令（含 `pytest`）
   在执行前即被沙箱拒绝（`SetNamedSecurityInfoW … grantWrite`），**未能运行 `python -m pytest`**，
   因此“全量 pytest 通过”**未取得执行证据**（不得记为通过）。需在权限修复的环境重跑验证。
