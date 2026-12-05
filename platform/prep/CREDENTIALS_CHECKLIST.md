# Shopee 真实接入凭证 Checklist（P1-008）

> **用途**：产品负责人 / 运维 / 安全 逐项准备与勾选，作为从 Mock → 真实接入（沙箱 → 生产）的准入清单。
> **规范来源**：全部依据 Shopee Open Platform 官方文档（URL 见每项），技术细节见 [`docs/SHOPEE_INTEGRATION.md`](../../docs/SHOPEE_INTEGRATION.md) 第三部分（§31–§38）。
> **当前事实**：以下**尚无一项已取得**；在全部到位前，平台**只能使用 Mock**（[`platform/mock/`](../mock/)，均 `_MOCK:true`），**不得对外声称"已接入 / 联调成功"**（Brief 约束 9、10）。
> **安全红线**：`partner_key` / `access_token` / `refresh_token` 仅后端 Service 层加密持有，**禁止进入 DSH Agent / 前端 / 日志**（Brief 约束 4）。

## 使用方法
- 每项填：`状态`（待办 / 进行中 / 已取得 / 已验证 / 不适用）、`负责人`、`日期`、`凭证存放位置`（**只记录位置，不在此明文写密钥**）。
- "已验证"须附实际验证证据（截图/请求ID），未实际验证不得勾"已验证"。

---

## A. 资质与账号（Gate 1）

- [ ] **A1 ISV 开发者账号**：企业营业执照；经营范围含软件开发；注册资本 > 100,000 RMB（CB-CN）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/12](https://open.shopee.com/developer-guide/12)
- [ ] **A2 通知 Account Manager**（跨境 ISV 申请前置）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/12](https://open.shopee.com/developer-guide/12)
- [ ] **A3 线上产品 URL**（HTTPS / TLS1.2 / 安全评级 A）+ 试用账号。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/12](https://open.shopee.com/developer-guide/12)

## B. App 与密钥（Gate 2）

- [ ] **B1 App 已创建**（App 类型：ERP System / 或 Custom；仅 v2.0 权限）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/14](https://open.shopee.com/developer-guide/14)
- [ ] **B2 Test Partner ID + Test Key**（仅沙箱）。`状态：待办`　`负责人：`　`存放位置：`　`日期：`
  - 官方：[developer-guide/14](https://open.shopee.com/developer-guide/14)
- [ ] **B3 Live Partner ID + Live Key**（Go Live 审核通过后）。`状态：待办`　`负责人：`　`存放位置：`　`日期：`
  - 官方：[developer-guide/14](https://open.shopee.com/developer-guide/14)
- [ ] **B4 App 状态 = Online**（生产可授权/可调用前提）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/14](https://open.shopee.com/developer-guide/14)

## C. 回调域名（Gate 2）

- [ ] **C1 Test Redirect URL Domain**（HTTPS）。`状态：待办`　`负责人：`　`日期：`
- [ ] **C2 Live Redirect URL Domain**（HTTPS）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/20](https://open.shopee.com/developer-guide/20)（域名不一致会报 `redirect_uri ... not consistent`）

## D. 沙箱联调（Gate 3）

- [ ] **D1 Sandbox 测试账号**（Sandbox v2 测试店铺/商家；OTP=123456）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/644](https://open.shopee.com/developer-guide/644)
- [ ] **D2 测试店铺授权完成**，取得 `shop_id` / `main_account_id` 与 `access_token`/`refresh_token`。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/20](https://open.shopee.com/developer-guide/20)
- [ ] **D3 沙箱实测 5 个数据 API**（shop_info / item_list / item_base_info / item_extra_info / order_list / order_detail）。`状态：待办`　`负责人：`　`日期：`　`证据(request_id)：`
  - 参考：[`docs/SHOPEE_INTEGRATION.md`](../../docs/SHOPEE_INTEGRATION.md) §20–§24、§29

## E. 权限与敏感数据（Gate 4）

- [ ] **E1 App API 权限清单获批**（店铺/商品/订单）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/14](https://open.shopee.com/developer-guide/14)
- [ ] **E2（如需买家 PII 明文）敏感数据审批**：渗透测试报告（ISV 特定市场）+ PII Necessity Declaration + 服务器 IP 声明；有效期 2 年。`状态：待办 / 不适用`　`负责人：`　`日期：`
  - 官方：[developer-guide/718](https://open.shopee.com/developer-guide/718)

## F. 生产准备（Gate 5）

- [ ] **F1 生产静态 IP 声明**（IT Assets；动态 IP 需说明理由）。`状态：待办`　`负责人：`　`日期：`
  - 官方：[developer-guide/14](https://open.shopee.com/developer-guide/14)
- [ ] **F2 生产灰度授权真实店铺**（Live Partner ID/Key + Live 回调域名）。`状态：待办`　`负责人：`　`日期：`

## G. 产品决策项（阻塞下游）

- [ ] **G1 首期站点**：`☐ SG ☐ MY ☐ TH ☐ ID ☐ VN ☐ PH ☐ TW ☐ BR ☐ 其他____`　`状态：待办`
- [ ] **G2 店铺形态**：`☐ 本地店 ☐ 跨境店`　`状态：待办`
- [ ] **G3 是否启用 Merchant API**（依赖 G2）：`☐ 需要 ☐ 不需要`　`状态：待办`
  - 官方：[developer-guide/16](https://open.shopee.com/developer-guide/16)、[developer-guide/12](https://open.shopee.com/developer-guide/12)

---

## 签署

| 角色 | 姓名 | 结论（具备/不具备真实接入条件） | 日期 |
|---|---|---|---|
| 产品负责人 | | | |
| 平台研发 | | | |
| 安全/运维 | | | |

> 未完成 A–F 全部必需项前，**真实接入不具备条件，继续以 Mock 运行**。
