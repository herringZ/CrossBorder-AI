# Shopee 台湾站（TW）官方资格与接口核实（P2-001 研究）

> 任务：P2-001（CTO《Shopee Taiwan 专项任务书》）——**只做官方资料核实与文档化，不写业务实现**。
> 唯一规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。本文所有结论均来自 **Shopee Open Platform 官方文档**（`open.shopee.com`，URL 逐条附后）；本地留存官方原文见 [`platform/_research/`](../platform/_research/)。
> **重要前提**：当前**不假设开发者资格 / Partner App / 生产权限已具备**，也**无真实授权**。所有"可调用"均为"按官方文档可实现，待资质与授权到位后验证"；**未做任何真实联调、未伪造任何真实返回**。凡官方未明确的一律标 **UNVERIFIED**，不猜测。

## 0. 调研方法与证据

`open.shopee.com` 为前端渲染站点（直接抓 HTML 只得空壳）。沿用 P1 的官方文档站数据接口取证：

- 文档目录：`https://open.shopee.com/opservice/api/v1/doc/module/?version=2`
- 文档正文：`https://open.shopee.com/opservice/api/v1/developer_guide/detail?document_id=<ID>&language_code=zh`
- API 参考：`https://open.shopee.com/opservice/api/v1/doc/api/?version=2&api_id=<ID>`

本次新增抓取的官方原文（存于 `platform/_research/`）：`guide_zh_732.json`（TW New Developer Audit）、`guide_zh_646.json`（TW Developer Screening）；API 参考 `api_id_{618,1981,617,651,652,543,551,552,559,1542,1543,1867,1869}.json`；汇总见 `api_summary_tw.txt`。另有 P1 已抓取的 `guide_zh_{12,14,20,644,718}.json` 与本文件 §1/§2/§3 复用（见 [`docs/SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) 第一/二部分，不重复）。

---

## A. 开发者资格（台湾站）

### A.1 通用开发者账号类型（决定能创建哪些 App）
来源：[Developer account registration（developer-guide/12）](https://open.shopee.com/developer-guide/12)。
- **Individual Seller**（个人卖家，仅服务自营店）、**Registered Business Seller**（企业卖家，仅服务自营店）、**Third-party Partner Platform (ISV)**（服务其他卖家的服务商，**CrossBorder AI 属此类型**）。

### A.2 台湾市场"新开发者"额外审核（关键：TW 特有）
来源：[**TW New Developer Audit（developer-guide/732）**](https://open.shopee.com/developer-guide/732)（官方原文，繁体中文）。
- **适用对象**：所有欲申请**台湾市场**之**新开发者**账号申请者。
- **额外资格（除一般资格外，全满足）**：
  1. 系统介面**必须支持繁体中文**；
  2. **必须已与其他台湾电商平台完成串接**；
  3. 须使用符合资安认证（如 **ISO 27001**）的**国际云端服务厂商**，并确保**主机资料存储地位于台湾**。
- **三阶段审核**：①资格審查（填开发申请表并符合上述资格）→ ②资料安全文件審查（提交《资料安全调查问卷》+《资料安全声明书》）→ ③**视讯访谈抽验**（随机抽验，结果为最终通过依据）。
- **限制**：安全问卷不通过 → 同一统一编号企业最多提 **3 次**（含首次）；视讯访谈不通过 → 最多 **2 次**（含首次）；**未出席视讯访谈视为不通过**。

### A.3 台湾市场卖家 / ISV 基础门槛
来源：[developer-guide/12](https://open.shopee.com/developer-guide/12)。
- **Shopee Seller（台湾）**：资格表列 **TW = Mall Sellers**（即台湾本地卖家接入以 Mall Seller 为主）。
- **Third-party Partner Platform（TW 附加）**：现有电商串接须为"设有用户资料隐私规范的大型电商平台"。
- 跨境视角：资格表另列 `CB-CN / CB-KR / CB-JP / BR` 等跨境区域，属**不同申请区域/卖家类型**。

### A.4 中国大陆公司主体能否申请台湾市场？
- 官方文档**未按"申请人国籍/注册地"直接规定台湾市场准入**；台湾市场走 **A.2 的 TW New Developer Audit**（要求繁体中文 UI、先串接台湾电商平台、ISO 27001 云端、**资料存储地在台湾**）。
- 跨境 ISV（含 **CB-CN**）另有通用要求：**申请前通知 Shopee Account Manager**、营业执照经营范围含软件开发、注册资本 **> 100,000 RMB**（[developer-guide/12](https://open.shopee.com/developer-guide/12)）。
- **结论：中国大陆公司主体"能否"直接申请台湾市场 = UNVERIFIED**（官方未给出按注册地的明文准入/禁止条款；受 A.2 台湾资料在地化与 ISO27001 约束）。**不假设可行**。

### A.5 App 类型与开发者类型限制
来源：[App management（developer-guide/14）](https://open.shopee.com/developer-guide/14)。
- App 类型矩阵：`ERP System` 仅 **ISV** 可建；`Product/Order/Accounting/Marketing/…` 为 ISV 或（原有）Individual Third Party；`Seller In-house System` 仅卖家自建。**CrossBorder AI 作为服务商应走 ISV + 相关 App 类型**。
- 新建 App **仅有 v2.0 API 权限**，不能调 v1.0。

### A.6 是否需要 Shopee Account Manager
- **跨境 CB-CN ISV**：官方明确"**申请前须通知 Account Manager**"（[developer-guide/12](https://open.shopee.com/developer-guide/12)）。
- **台湾新开发者审核（732）**：官方流程未提及 Account Manager（走表单+文件+视讯审核）。
- **结论**：是否必须有 AM = **取决于申请主体是否属 CB-CN**；台湾市场审核本身未强制要求 AM（**UNVERIFIED**：若为大陆主体是否需 AM 官方未明示）。

### A.7 额外公司资料（台湾）
- 通用：有效营业执照、线上产品 URL（HTTPS/TLS1.2、安全评级 A）、试用账号（[developer-guide/12](https://open.shopee.com/developer-guide/12)）。
- **台湾额外**：《资料安全调查问卷》《资料安全声明书》、ISO 27001 认证云端证明、资料存储地在台湾的说明、视讯访谈（[developer-guide/732](https://open.shopee.com/developer-guide/732)）。
- **年度资安调查**（TW Developer Screening）：所有 TW 开发者须配合年度资安调查，三阶段（资安问卷→视讯验证→矫正计划），逾期将限制账号权限（[developer-guide/646](https://open.shopee.com/developer-guide/646)）。

---

## B. App 与授权

> 授权链路细节已在 [`docs/SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) 第一/二部分（§2–§7、§11）核实，本节只做 TW 相关提炼与引用，不重复。

### B.1 Partner App 申请流程
1. 注册开发者账号 → 选账号类型（ISV）→ 提交资质审批（TW 另走 A.2 三阶段审核）→ Console `Create App`（得 **Test Partner ID + Test Key**）→ `Go Live` 审核（约 24h）→ 得 **Live Partner ID + Live Key**。
2. 依据：[developer-guide/12](https://open.shopee.com/developer-guide/12)、[developer-guide/14](https://open.shopee.com/developer-guide/14)、[developer-guide/732](https://open.shopee.com/developer-guide/732)。

### B.2 Sandbox / Production
- 生产 API（SG 就近）`https://partner.shopeemobile.com`；沙箱 `https://openplatform.sandbox.test-stable.shopee.sg`（CN：`...shopee.cn`）。来源：[API calls（developer-guide/16）](https://open.shopee.com/developer-guide/16)。
- 授权固定 URL 按区域：**Global（除中国大陆/巴西）** `https://open.shopee.com/auth`；沙箱 Global `https://open.sandbox.test-stable.shopee.com/auth`。**TW 未单列 → 归入 Global 域（属官方区域划分推断，UNVERIFIED 精确 TW 域名）**。来源：[Authorization and Authentication（developer-guide/20）](https://open.shopee.com/developer-guide/20)。
- 沙箱测试店铺/OTP=123456、Push 测试数据：[Sandbox Testing V2（developer-guide/644）](https://open.shopee.com/developer-guide/644)。

### B.3 Partner ID / Partner Key
- 创建 App 即得 **Test Partner ID/Key（仅沙箱）**；`Go Live` 审核通过后得 **Live Partner ID/Key（生产）**。来源：[developer-guide/14](https://open.shopee.com/developer-guide/14)。

### B.4 OAuth 授权流程（TW 同 v2 通用）
- 新版授权链接：`https://open.shopee.com/auth?partner_id=..&auth_type=seller&redirect_uri=..&response_type=code&state=..`（无需 sign）；回调得 `code` + `shop_id`/`main_account_id`；`POST /api/v2/auth/token/get` 换 token；`POST /api/v2/auth/access_token/get` 刷新。详见 [SHOPEE_INTEGRATION.md](SHOPEE_INTEGRATION.md) §3–§7；来源：[developer-guide/20](https://open.shopee.com/developer-guide/20)。

### B.5 回调要求（redirect_uri）
- 须在 Console 为 App 配置 **Test/Live Redirect URL Domain**；`redirect_uri` 域名须与之一致（否则报 `The domain of redirect_uri is not consistent with the Redirect URL Domain declared in console`）；须 HTTPS。来源：[developer-guide/20](https://open.shopee.com/developer-guide/20)。
- 台湾额外：系统 UI 须支持繁体中文、资料须存储在台湾（[developer-guide/732](https://open.shopee.com/developer-guide/732)）。

### B.6 Shop ID / Merchant ID 获取
- 店铺账号授权 → 回调 `shop_id`；主账号授权 → 回调 `main_account_id`，`get_access_token` 响应含 `shop_id_list`/`merchant_id_list`。`get_shops_by_partner` / `get_merchants_by_partner` 可枚举已授权对象。来源：[developer-guide/20](https://open.shopee.com/developer-guide/20)、[API 参考 get_merchants_by_partner](https://open.shopee.com/documents/v2/v2.public.get_merchants_by_partner?module=104&type=1)。

### B.7 Token 交换 / 刷新 / 撤销
- 交换：`POST /api/v2/auth/token/get`（code 10 分钟一次性）；刷新：`POST /api/v2/auth/access_token/get`（refresh 30 天、单次、轮换；access 4 小时）。来源：[developer-guide/20](https://open.shopee.com/developer-guide/20)。
- **撤销**：官方通过**取消授权链接**（`/cancel_auth`）或卖家在 Seller Center 解除授权；取消后 App 不再能访问该卖家信息。**无独立"撤销 token"API**（以取消授权+令牌自然过期实现）。来源：[developer-guide/20](https://open.shopee.com/developer-guide/20)（Canceling authorization）。

---

## C. API 能力（Local Shop 与 Cross Border Shop）

### C.0 通用约定与判定口径
- 下列接口**均为 Shop API**：公共参数 `partner_id + timestamp + sign + access_token + shop_id`（GET/POST 见各表；`method 2=GET, 1=POST`）。来源：[developer-guide/16](https://open.shopee.com/developer-guide/16)。
- **适用店铺类型**：`本地店(Local) ✔ / 跨境店(CB) ✔`（Shop API 按 `shop_id` 操作，二者均适用）；若需按商家主账号聚合多店，另用 **Merchant API（merchant_id，仅跨境）**。TW 本地以 Mall Seller 为主；某跨境店是否覆盖 TW 站点以实际授权为准（**UNVERIFIED**）。
- **必要权限**：以各接口官方 `api_permission` 字段列出 App 类型；实际调用还须该 App 已获批对应 **API Permission**（Console）。
- **额外审批**：除 App 权限外，**仅当需要未脱敏买家 PII**（如订单收件人姓名/电话/地址）时才需**敏感数据审批**；TW 另有**年度资安调查**（[developer-guide/646](https://open.shopee.com/developer-guide/646)、[developer-guide/718](https://open.shopee.com/developer-guide/718)）。
- **限流**：官方各接口 `rate_limit` 字段为 `[0,0,0]` 或空 → **具体 QPS 未公布（UNVERIFIED）**；实现需保守并发+退避+限流错误处理，以联调为准。
- **验证状态**：本文均为**官方文档核实**（path/method/参数/响应结构）；**真实调用未验证**（无授权，绝不伪造）。

### C.1 商品：列表 / 详情

| 能力 | 官方文档 / API | Path · Method | 必要权限（官方 api_permission 摘要） | 适用店铺 | 额外审批 | 关键请求参数 | 响应结构（要点） | 限流 | 验证 |
|---|---|---|---|---|---|---|---|---|---|
| 商品列表 | [v2.product.get_item_list（614）](https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1) | `/api/v2/product/get_item_list` · GET | ERP System、Seller In House System、Product Management… | 本地✔/跨境✔ | 无（App 权限即可） | `offset`(必) `page_size`(必,≤100) `item_status`(必) `update_time_from/to`(选) | `response.item[]{item_id,item_status,tag,update_time}`、`total_count/has_next_page/next_offset` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 商品详情(基础) | [v2.product.get_item_base_info（612）](https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1) | `/api/v2/product/get_item_base_info` · GET | ERP System、Product/Order Management、Accounting… | 本地✔/跨境✔ | 无 | `item_id_list`(必,≤50) `need_tax_info` `need_complaint_policy` | `response.item_list[]{item_id,category_id,item_name,item_sku,price_info[],image,weight,dimension,logistic_info[],item_status,has_model,stock_info_v2,...}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 商品详情(销量扩展) | [v2.product.get_item_extra_info（613）](https://open.shopee.com/documents/v2/v2.product.get_item_extra_info?module=89&type=1) | `/api/v2/product/get_item_extra_info` · GET | ERP System、Product Management… | 本地✔/跨境✔ | 无 | `item_id_list`(必,≤50) | `response.item_list[]{item_id,sale,views,likes,rating_star,comment_count}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 店铺信息(判定 is_cb/region) | [v2.shop.get_shop_info（536）](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1) | `/api/v2/shop/get_shop_info` · GET | ERP System、Product/Order Management… | 本地✔/跨境✔ | 无 | （仅公共参数） | `shop_name,region,status,is_cb,merchant_id,auth_time,expire_time,...` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |

> `get_shop_info.region` 可区分站点（如 `TW`）、`is_cb` 区分本地/跨境、`merchant_id` 见跨境归属——首期同步前应先用它判定店铺类型。

### C.2 SKU 与变体 / 库存查询

| 能力 | 官方文档 / API | Path · Method | 必要权限 | 适用店铺 | 额外审批 | 关键请求参数 | 响应结构（要点） | 限流 | 验证 |
|---|---|---|---|---|---|---|---|---|---|
| SKU/型号列表(含各型号价/库存) | [v2.product.get_model_list（618）](https://open.shopee.com/documents/v2/v2.product.get_model_list?module=89&type=1) | `/api/v2/product/get_model_list` · GET | ERP System、Product Management、Accounting… | 本地✔/跨境✔ | 无 | `item_id`(必) | `response.tier_variation[]{name,option_list[]}`、`response.model[]{model_sku,model_status,price_info[](含 currency，官方样例为 TWD),stock_info_v2.summary_info{total_available_stock,total_reserved_stock},...}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 变体树(类目变体选项) | [v2.product.get_variations（1981）](https://open.shopee.com/documents/v2/v2.product.get_variations?module=89&type=1) | `/api/v2/product/get_variation_tree` · GET | ERP System、Product Management | 本地✔/跨境✔ | 无 | `category_id`(必) | `data.standardise_variation_list[]{variation_id,variation_name,variation_group_list[]...}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 库存查询 | 同上 `get_item_base_info.stock_info_v2` 与 `get_model_list.model.stock_info_v2` | 见 C.1 / C.2 | 见上 | 本地✔/跨境✔ | 无 | 见上 | `stock_info_v2.summary_info{total_reserved_stock,total_available_stock}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |

> 官方 `get_model_list` 响应样例价格币种为 **TWD**（台湾），可作为 TW 适用性的官方佐证（样例值，非真实调用）。

### C.3 商品更新（名称/描述/价格/库存）

| 能力 | 官方文档 / API | Path · Method | 必要权限 | 适用店铺 | 额外审批 | 关键请求参数 | 响应结构（要点） | 限流 | 验证 |
|---|---|---|---|---|---|---|---|---|---|
| 更新商品(基础字段) | [v2.product.update_item（617）](https://open.shopee.com/documents/v2/v2.product.update_item?module=89&type=1) | `/api/v2/product/update_item` · POST | ERP System、Product Management | 本地✔/跨境✔ | 无 | `item_id`(必) + 可更新字段 `item_name,description,item_sku,category_id,attribute_list,image,weight,dimension,brand,item_status,...` | `response{...更新后的字段...}`（部分字段更新） | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 更新价格 | [v2.product.update_price（651）](https://open.shopee.com/documents/v2/v2.product.update_price?module=89&type=1) | `/api/v2/product/update_price` · POST | ERP System、Product Management | 本地✔/跨境✔ | 无 | `item_id`(必) `price_list`(必, object[]) | `response.success_list[] / failure_list[]` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 更新库存 | [v2.product.update_stock（652）](https://open.shopee.com/documents/v2/v2.product.update_stock?module=89&type=1) | `/api/v2/product/update_stock` · POST | ERP System、Product Management | 本地✔/跨境✔ | 无 | `item_id`(必) `stock_list`(必, object[]) | `response.success_list[] / failure_list[]` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |

### C.4 订单：列表 / 详情 / 状态

| 能力 | 官方文档 / API | Path · Method | 必要权限 | 适用店铺 | 额外审批 | 关键请求参数 | 响应结构（要点） | 限流 | 验证 |
|---|---|---|---|---|---|---|---|---|---|
| 订单列表 | [v2.order.get_order_list（542）](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1) | `/api/v2/order/get_order_list` · GET | ERP System、Order Management… | 本地✔/跨境✔ | 无 | `time_range_field`(必:create_time/update_time) `time_from`(必) `time_to`(必,**≤15天**) `page_size`(必 1-100) `cursor` `order_status` `response_optional_fields` | `response{more,next_cursor,order_list[]{order_sn(+order_status 若请求)}}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 订单详情 | [v2.order.get_order_detail（557）](https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1) | `/api/v2/order/get_order_detail` · GET | ERP System、Order Management、Accounting… | 本地✔/跨境✔ | **含买家 PII 时需敏感数据审批（TW 另有年度资安调查）** | `order_sn_list`(必,≤50) `response_optional_fields` `request_order_status_pending` | `response.order_list[]{order_sn,order_status,currency,total_amount,create_time,update_time,item_list[],package_list[],recipient_address{...}}`（官方样例 recipient_address 已脱敏） | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 订单状态 | 无独立"状态"API：来自 `get_order_list.order_status`（过滤/可选返回）与 `get_order_detail.order_status` 字段 | 见上两条 | 同上 | 本地✔/跨境✔ | 无 | 见上 | `order_status` 取值：`UNPAID/READY_TO_SHIP/PROCESSED/SHIPPED/COMPLETED/IN_CANCEL/CANCELLED/INVOICE_PENDING`（`request_order_status_pending=true` 支持 PENDING） | — | 文档核实；真实调用未验证 |
| 包裹/发货列表 | [v2.order.get_shipment_list（543）](https://open.shopee.com/documents/v2/v2.order.get_shipment_list?module=94&type=1) | `/api/v2/order/get_shipment_list` · GET | ERP System、Order Management | 本地✔/跨境✔ | 无 | `page_size`(必) `cursor`(选) | `response{order_list[]{order_sn,package_number},more,next_cursor}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |

### C.5 物流信息

| 能力 | 官方文档 / API | Path · Method | 必要权限 | 适用店铺 | 额外审批 | 关键请求参数 | 响应结构（要点） | 限流 | 验证 |
|---|---|---|---|---|---|---|---|---|---|
| 物流轨迹 | [v2.logistics.get_tracking_info（551）](https://open.shopee.com/documents/v2/v2.logistics.get_tracking_info?module=95&type=1) | `/api/v2/logistics/get_tracking_info` · GET | ERP System、Order Management、Customer Service | 本地✔/跨境✔ | 无 | `order_sn`(必) `package_number`(选) | `response{order_sn,package_number,logistics_status,tracking_info[]{update_time,description,logistics_status},...}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 运单号 | [v2.logistics.get_tracking_number（552）](https://open.shopee.com/documents/v2/v2.logistics.get_tracking_number?module=95&type=1) | `/api/v2/logistics/get_tracking_number` · GET | ERP System、Order Management、Customer Service | 本地✔/跨境✔ | 无 | `order_sn`(必) `package_number`(选) `response_optional_fields`(选) | `response{tracking_number,first_mile_tracking_number}` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |
| 物流渠道列表 | [v2.logistics.get_channel_list（559）](https://open.shopee.com/documents/v2/v2.logistics.get_channel_list?module=95&type=1) | `/api/v2/logistics/get_channel_list` · GET | ERP System、Product/Order Management | 本地✔/跨境✔ | 无 | （仅公共参数） | `response.logistics_channel_list[]` | 未公布（UNVERIFIED） | 文档核实；真实调用未验证 |

### C.6 Webhook / Push

| 能力 | 官方文档 / API | Path · Method | 必要权限 | 适用店铺 | 额外审批 | 关键请求参数 | 响应结构（要点） | 限流 | 验证 |
|---|---|---|---|---|---|---|---|---|---|
| 设置 Push 回调 | [v2.push.set_app_push_config（1542）](https://open.shopee.com/documents/v2/v2.push.set_app_push_config?module=105&type=1) | `/api/v2/push/set_app_push_config` · POST | ERP System、Order Management、Product Management… | 本地✔/跨境✔ | 无（需 App 具备 Push 权限） | `callback_url` `set_push_config_on[]` `set_push_config_off[]` `blocked_shop_id_list[]` | `response.result` | UNVERIFIED（rate_limit 空） | 文档核实；真实调用未验证 |
| 查询 Push 回调 | [v2.push.get_app_push_config（1543）](https://open.shopee.com/documents/v2/v2.push.get_app_push_config?module=105&type=1) | `/api/v2/push/get_app_push_config` · GET | 同上 | 本地✔/跨境✔ | 无 | （仅公共参数） | `response{callback_url,live_push_status,suspended_time,blocked_shop_id,push_config_on_list,push_config_off_list}` | UNVERIFIED（空） | 文档核实；真实调用未验证 |
| 拉取丢失 Push | [v2.push.get_lost_push_message（1867）](https://open.shopee.com/documents/v2/v2.push.get_lost_push_message?module=105&type=1) | `/api/v2/push/get_lost_push_message` · GET | 同上 | 本地✔/跨境✔ | 无 | （仅公共参数） | `response{push_message_list[],has_next_page,last_message_id}` | UNVERIFIED（空） | 文档核实；真实调用未验证 |
| 确认已消费丢失 Push | [v2.push.confirm_consumed_lost_push_message（1869）](https://open.shopee.com/documents/v2/v2.push.confirm_consumed_lost_push_message?module=105&type=1) | `/api/v2/push/confirm_consumed_lost_push_message` · POST | 同上 | 本地✔/跨境✔ | 无 | `last_message_id`(必) | `{error,message,request_id,warning}` | UNVERIFIED（空） | 文档核实；真实调用未验证 |

> Push（WebHook）机制/推送码释义见官方《Push Mechanism(WebHook)》[developer-guide/18](https://open.shopee.com/developer-guide/18)（**正文本次未能成功抓取，标 UNVERIFIED**，仅据模块/API 参考确认存在 Push 配置与丢消息补偿 API；沙箱可在 Console "Push Test Data" 直接推测试数据，见 [developer-guide/644](https://open.shopee.com/developer-guide/644)）。

### C.7 Local Shop vs Cross Border Shop 适用性小结
- 上述 **商品/订单/物流/Push 全部为 Shop API**，**本地店与跨境店均可用**（按 `shop_id`）；差异主要在**数据面**（跨境店 `is_cb=true`、可能有 `merchant_id`；币种/物流渠道/字段随站点不同，如 TW 样例币种 **TWD**）。
- **Merchant API**（`merchant_id`）仅**跨境卖家**需要；TW 本地店铺通常走 Shop API。**某跨境店是否覆盖 TW 站点 = UNVERIFIED（以实际授权/店铺 region 为准）**。
- 具体某接口在 TW 是否全量开放（如部分物流渠道、本地化字段）官方未按站点逐条列明 → **UNVERIFIED，需沙箱/真实店铺验证**。

---

## D. 台湾站「买家个人资料保留/删除」合规（90 天）—— 专项核实

> CTO 追加合规点，供 P2-002 数据合规回填。**仅据官方文本，不猜测适用范围。**

### D.1 可引用的官方来源（已取到原文）
- **官方主文档（已抓取全文）**：[**TW Developer Screening（developer-guide/646）**](https://open.shopee.com/developer-guide/646)（繁体中文，原文见 `platform/_research/guide_zh_646.json/.txt`）。
  - 其第 1 节明确引用《虾皮开放平台资料保护政策》：
    - **第 10.6 条：删除超过 90 天的个人资料**；
    - **第 10.2 条：就 90 天内的个资，按产业标准加密算法及密钥强度进行加密**。
- **被引用的政策原文**：Shopee Open Platform **Data Protection Policy**，官方页面 [developer-guide/32](https://open.shopee.com/developer-guide/32)。
  - ⚠️ **政策全文本次未能直接取到**：通过官方文档数据接口 `developer_guide/detail?document_id=32`（zh / en）多次请求均**超时**；`web_fetch https://open.shopee.com/developer-guide/32` 返回 **fetch failed（SPA/网络不可达）**。故 **§10.6/§10.2 的条款文字依据官方 646 号文档的引用**；政策 32 全文 = **UNVERIFIED（未直接取到原文）**。

### D.2 关键条款摘要（依据官方 646 引用 + 其"资料保存验证参考范例"）
- **> 90 天的订单资料**：应**完整移除订单资料**；**如因财务目的需留存**，应将**属个资栏位（例如姓名、手机、地址）以删除/乱数/星号等方式永久去识别化后储存**。
- **物流配送标签**：如包含个人资料，**不论物流方式为何，皆不能储存在系统中**。
- **≤ 90 天的订单资料**：提供给卖家使用的介面**不能直接展示完整个人资料**（例如需新增"点开才可阅览"的功能）；储存个人资料应**按产业标准加密算法及密钥强度加密**（对应 §10.2）。
- 违反平台准则时，虾皮有权限制开发者使用开放平台（646 §4 注意）。

### D.3 适用范围判断（重要，避免过度解读）
- 90 天期限的官方表述针对 **"个人资料（PII）"**（姓名/手机/地址等）；官方"保存验证范例"明确：**超过 90 天的订单资料，如因财务目的需留存，订单业务数据可保留，但其中的 PII 栏位必须永久去识别化**。
- 因此：**90 天规则 = PII 保留/删除期限，并不等于"必须删除全部订单业务数据"**；但**含 PII 的物流面单一律不得存储**。**（此判断基于官方 646 的验证范例；政策的字面全量条文 UNVERIFIED，不臆断其覆盖非 PII 的业务数据。）**
- 适用对象：**所有拥有虾皮开放平台账号的 TW 开发者**（646 §2），须配合**年度资安调查**；逾期未完成 → 账号将**无法通过 API 取得买家个资、无法授权新卖场**（646 §5.2）。

### D.4 已尝试但失败的 URL（如实记录，不猜测 90 天适用全部数据）
| 目标 | 方式 | 结果 |
|---|---|---|
| `https://open.shopee.com/opservice/api/v1/developer_guide/detail?document_id=32&language_code=zh` | 官方数据接口 | **超时**（多次，含 170s） |
| `...document_id=32&language_code=en` | 官方数据接口 | **超时** |
| `https://open.shopee.com/developer-guide/32` | web_fetch | **fetch failed**（SPA/网络） |
| `https://shopee.tw/privacy` | web_fetch | **fetch failed**（台湾站不可达） |

> 结论：**"90 天删除个人资料" 有官方 646 文档的明确引用可引**；但"90 天适用全部数据/要求删除全部订单业务数据"**不成立**——官方范例反而允许财务留存订单业务数据（PII 去标识化）。政策 32 全文与 shopee.tw 隐私页 **UNVERIFIED**。

---

## E. UNVERIFIED / 待验证清单（P2-001）

1. **中国大陆公司主体能否申请 TW 市场**：官方未按注册地明文规定 → UNVERIFIED（受 TW 资料在地化/ISO27001 约束）。
2. **TW 专属 Production/Sandbox 域名**：官方按 Global/中国大陆/巴西划分，TW 未单列 → 归入 Global 属推断，精确域名 UNVERIFIED。
3. **是否必须 Shopee Account Manager**：仅 CB-CN 明确要求；TW 审核未提及；大陆主体申请 TW 是否需 AM → UNVERIFIED。
4. **各接口 TW 站点全量可用性 / 本地化字段差异**：官方未按站点逐条列明 → UNVERIFIED（需沙箱/真实店铺）。
5. **跨境店是否覆盖 TW 站点**：UNVERIFIED（以授权店铺 `region`/`is_cb` 为准）。
6. **Data Protection Policy（doc 32）全文**：数据接口超时、web_fetch 失败 → UNVERIFIED（条款依 646 引用）。
7. **shopee.tw 隐私页**：不可达 → UNVERIFIED。
8. **各 API 速率限制具体 QPS**：官方 `rate_limit` 空/[0,0,0] → UNVERIFIED。
9. **Push Mechanism(WebHook) 正文（doc 18）**：本次抓取超时 → UNVERIFIED（仅据模块/API 参考确认能力）。
10. **真实 OAuth/API 联调**：无 Partner App/店铺授权 → 全部真实调用**未验证**，本文无任何真实返回。

## F. 官方文档来源汇总

| 主题 | 官方 URL |
|---|---|
| Developer account registration（账号类型/资格/审核时长/站点资格） | https://open.shopee.com/developer-guide/12 |
| App management（App 类型矩阵/创建/Test·Live Key/Go Live/回调域名） | https://open.shopee.com/developer-guide/14 |
| Authorization and Authentication（授权链接/回调/Token/取消授权） | https://open.shopee.com/developer-guide/20 |
| API calls（域名/公共参数/签名/Shop·Merchant·Public） | https://open.shopee.com/developer-guide/16 |
| Sandbox Testing V2（沙箱账号/OTP/Push 测试） | https://open.shopee.com/developer-guide/644 |
| **TW New Developer Audit（台湾新开发者审核资格/三阶段）** | https://open.shopee.com/developer-guide/732 |
| **TW Developer Screening（TW 年度资安调查 + 资料保护政策§10.6/§10.2 引用）** | https://open.shopee.com/developer-guide/646 |
| Data Protection Policy（被引用政策全文；本次未取到=UNVERIFIED） | https://open.shopee.com/developer-guide/32 |
| Requesting Access to Sensitive Data（PII/渗透测试/2年） | https://open.shopee.com/developer-guide/718 |
| Push Mechanism(WebHook)（正文未取到=UNVERIFIED） | https://open.shopee.com/developer-guide/18 |
| 商品列表 / 详情 / 扩展 | https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1 ；…/v2.product.get_item_base_info?module=89&type=1 ；…/v2.product.get_item_extra_info?module=89&type=1 |
| SKU/变体 | https://open.shopee.com/documents/v2/v2.product.get_model_list?module=89&type=1 ；…/v2.product.get_variations?module=89&type=1 |
| 商品更新 / 价格 / 库存 | …/v2.product.update_item?module=89&type=1 ；…/v2.product.update_price?module=89&type=1 ；…/v2.product.update_stock?module=89&type=1 |
| 店铺信息 | https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1 |
| 订单列表 / 详情 / 发货列表 | …/v2.order.get_order_list?module=94&type=1 ；…/v2.order.get_order_detail?module=94&type=1 ；…/v2.order.get_shipment_list?module=94&type=1 |
| 物流轨迹 / 运单号 / 渠道 | …/v2.logistics.get_tracking_info?module=95&type=1 ；…/v2.logistics.get_tracking_number?module=95&type=1 ；…/v2.logistics.get_channel_list?module=95&type=1 |
| Push 配置 / 丢消息 | …/v2.push.set_app_push_config?module=105&type=1 ；…/v2.push.get_app_push_config?module=105&type=1 ；…/v2.push.get_lost_push_message?module=105&type=1 ；…/v2.push.confirm_consumed_lost_push_message?module=105&type=1 |

（以上 "…/" 均为 `https://open.shopee.com/documents/v2/` 前缀；完整链接见各节表格。）

## G. 结论与下一步（研究结论，不实现）

1. **资格**：TW 市场走 **TW New Developer Audit** 三阶段审核（繁中 UI、先串接台湾电商、ISO27001 云端且资料在台、视讯访谈）；**大陆主体能否申请 = UNVERIFIED**，**不得假设已具备资格**。
2. **App/授权**：TW 沿用 v2 OAuth（Global 域）；Partner ID/Key 分 Test/Live；Token 交换/刷新/取消授权均有官方依据；**无独立 revoke token API**。
3. **API 能力**：商品/订单/物流/Push 所需接口路径、方法、权限、参数、响应结构已按要求逐条核实（见 §C）；**限流与 TW 站点全量可用性 UNVERIFIED**；真实调用未验证。
4. **数据合规（90 天）**：**"删除超过 90 天个人资料"有官方 646 文档明确引用**；**90 天针对 PII 字段，不等于删除全部订单业务数据**（财务留存需 PII 去标识化；含 PII 物流面单不得存储）；政策 32 全文与 shopee.tw 隐私页 **UNVERIFIED**（已列失败 URL）。
5. **下一步**：先取得 TW 开发者资格（A.2）与 Test Partner ID/Key + 沙箱店铺，再用 [`platform/mock/shopee_sign.py`](../platform/mock/shopee_sign.py) 与本文接口清单做沙箱冒烟；P2-002 数据合规可引用 §D（646 链接 + 90 天=PII 范围内的结论）。

---

_（P2-001 研究文档完；仅官方资料核实与研究，无业务实现、无真实授权、无伪造返回；未明确项均标 UNVERIFIED。）_
