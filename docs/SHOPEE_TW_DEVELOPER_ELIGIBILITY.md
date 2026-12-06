# Shopee 台湾站开发者资格进一步核实（P2-FIX-04）

> 任务：P2-FIX-04（CTO）——针对 7 个重点问题**进一步核实并文档化**。**仅研究/文档，不实现、不伪造、不假设资格已具备。**
> 唯一规则来源：[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md)。本文**只依据 `open.shopee.com` 官方文档**；复用 [`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) §A/§F（不重复展开），本文聚焦 7 问的**逐条核实 + 结论标签 + 英文咨询邮件草稿**。
> **标注约定（重要）**：每条结论明确分为——**【官方原文】**（可直接引用）、**【官方文档直接结论】**（文档明示）、**【基于官方原文的推断（待官方确认）】**、**【UNVERIFIED】**（官方未明确，不猜测）。**不把推断写成官方事实。**

---

## 0. 官方文档与更新时间（引用基线）

> 时间取自官方文档站数据接口返回的 `release_time/update_time`（UTC），抓取于 2026-12-06。文档可能随官网更新，引用前建议复核。

| 文档 | 官方链接 | release_time (UTC) | update_time (UTC) |
|---|---|---|---|
| Developer account registration | https://open.shopee.com/developer-guide/12 | 2022-08-18 06:18 | **2026-09-10 07:32** |
| App management | https://open.shopee.com/developer-guide/14 | 2022-08-18 06:19 | **2025-04-24 08:19** |
| Authorization and Authentication | https://open.shopee.com/developer-guide/20 | 2022-08-18 06:30 | **2026-07-23 17:15** |
| Sandbox Testing V2 | https://open.shopee.com/developer-guide/644 | 2025-04-30 16:07 | **2025-09-16 02:13** |
| Requesting Access to Sensitive Data | https://open.shopee.com/developer-guide/718 | 2025-12-28 07:51 | **2026-12-02 03:02** |
| **TW New Developer Audit** | https://open.shopee.com/developer-guide/732 | 2026-05-12 10:35 | **2026-05-12 10:35** |
| **TW Developer Screening** | https://open.shopee.com/developer-guide/646 | 2025-05-08 12:28 | **2026-10-13 10:30** |
| Data Protection Policy（被引用；正文未取到） | https://open.shopee.com/developer-guide/32 | — | **UNVERIFIED（接口超时，见 P2-001 §D.4）** |
| Push Mechanism(WebHook)（正文未取到） | https://open.shopee.com/developer-guide/18 | — | **UNVERIFIED（接口超时）** |

> 官方原文本地副本：`platform/_research/guide_zh_{12,14,20,644,718,732,646}.json/.txt`。

---

## 1. 七问结论速览

| # | 问题 | 结论标签 | 简要结论 | 主要官方依据 |
|---|---|---|---|---|
| 1 | 中国大陆注册公司能否申请 TW 开发者账号？ | **UNVERIFIED（官方未按注册地明文规定）** | 官方未设"按注册地禁止/允许"条款；适用的是 ISV/CB-CN 通用要求 + TW 新开发者审核（含资料在台）。能否以大陆主体直接申请 TW = 待官方确认 | doc12 §3.2、§3.1；doc732 §1/§2 |
| 2 | 自研自用能否申请 Registered Business？ | **官方文档直接结论：可以（限自营店）** | 企业自研自用可申请 Registered Business Seller（须营业执照），App 用 Seller In-house System；但**仅能服务自营店**，服务他店须转 ISV | doc12 §2；doc14 App 类型说明/矩阵/§FAQ Q3 注 |
| 3 | New Developer Audit 是否适用于本申请主体？ | **部分官方明确 + 主体适用性 UNVERIFIED** | 官方原文适用于"**所有欲申请台湾市场之新开发者账号申请者**"；我司是否属"新开发者/ISV 服务 TW"需官方确认 | doc732 §1 |
| 4 | 是否必须有台湾本地云服务与 ISO 27001？ | **官方原文：是（澄清表述）** | 须使用**符合资安认证（如 ISO 27001）的国际云端服务厂商**，并**确保主机资料存储地位于台湾**；并非限定"台湾本地厂商"，而是**数据存储地在台湾 + 云端 ISO27001** | doc732 §2 |
| 5 | 是否必须先接入台湾本地电商平台？ | **官方原文：是** | 须**先与其他台湾电商平台进行串接**（ISV 另要求现有电商串接须为有隐私规范的大型电商平台） | doc732 §2；doc12 §3.2 TW |
| 6 | 是否需要 Account Manager？ | **条件性：CB-CN 官方明确要求；其余 UNVERIFIED** | 若主体属 **CB-CN**：**申请前须通知 Account Manager**；TW 新开发者审核文档未提及 AM，其余情况是否需 AM = 待确认 | doc12 §3.1(CB-CN)/§3.2 脚注；doc732 |
| 7 | 台湾本土店与跨境店是否使用不同 App 或授权范围？ | **官方直接结论：同一 App 可跨市场授权；API 类型不同** | 官方 FAQ：**一个 App 可授权不同市场的店铺（Yes）**，无需为不同市场单独建 App；但**本地店用 Shop API、跨境可能需 Merchant API（merchant_id）**，授权范围/权限随 App 权限清单与 auth_type 不同 | doc14 FAQ Q2；doc16；SHOPEE_INTEGRATION §8/§9 |

---

## 2. 逐问核实（含条款原文）

### Q1. 中国大陆注册公司能否申请 Shopee 台湾市场开发者账号？
- **结论：【UNVERIFIED】。** 官方文档**没有**"按公司注册地禁止或允许申请 TW 市场"的明文条款；因此**不能断言"可以"或"不可以"**。
- **【官方原文】**（Developer account registration, doc12, update 2026-09-10）：
  - ISV 通用资格（§3.2）："You’re a registered business. Provide valid business documents during your application."；
  - **TW 附加**（§3.2）："TW (Taiwan) — Your existing ecommerce integration(s) must be with a major ecommerce platform that has regulations for user data privacy."；
  - **CB-CN 附加**（§3.2）："The business scope of your business license must be software development." / "Your registered capital must be higher than 100,000 RMB." / "You should have notified your Account Manager regarding your application."；
  - 跨境第三方合作方（§3.1 尾注）："Notify your Account Manager before you apply. If your company is registered in China, refer to Shopee企业ERP应用管理方案 for more information."
- **补充（TW 审核）**：doc732 §1 适用于"所有欲申请台湾市场之新开发者账号申请者"，其 §2 要求资料存储地在台湾（见 Q4）。
- **判断依据说明**：以上均为**适用条件**，非"注册地准入声明"。**大陆注册公司能否以 ISV 身份申请 TW 市场 = 需 Shopee 官方书面确认**（见 §4 邮件 Q1）。

### Q2. 自研自用能否申请 Registered Business？
- **结论：【官方文档直接结论】可以（但仅限自营店）。**
- **【官方原文】**（doc12 §2，update 2026-09-10）：
  - "Registered Business Seller - Accounts of businesses selling on Shopee with a registered license.(**Only support service your Shopee shop.**)"；
  - "Individual Seller - … (Only support service your Shopee shop. Closed for BR)"。
- **【官方原文】**（App management, doc14, update 2025-04-24）：
  - "Seller In-house System: Use this App type if you are a Shopee seller managing your own Apps."；
  - FAQ Q3 注："If you originally registered as an Individual Seller or Registered Business Seller but your team has grown and started to serve other sellers, you can switch to Third-party Partner Platform (ISV). Once approved, your App type will automatically change from Seller In-house System to ERP System."
- **说明**：自研自用 = "企业自营店自建 App" → **Registered Business Seller + Seller In-house System App**，官方允许；但**不能服务其他卖家**。**CrossBorder AI 面向外部卖家 → 应走 ISV + ERP System（见 SHOPEE_TW_ACCESS_RESEARCH §A.5）**，不属此列。

### Q3. New Developer Audit 是否适用于本申请主体？
- **结论：官方原文覆盖"所有欲申请台湾市场之新开发者账号申请者"；对我司具体主体/身份是否适用 = 【UNVERIFIED/待官方确认】。**
- **【官方原文】**（TW New Developer Audit, doc732, update 2026-05-12）§1 適用對象：
  > "所有欲申請台灣市場之新開發者帳號申請者。"
  （译：所有欲申请台湾市场之**新开发者账号申请者**。）
- §2 審核資格（原文）：
  > "針對台灣市場，除了一般申請資格外，您亦須符合以下資格要求：
  > - 您的系統介面必須支援繁體中文選項。
  > - 您必須先與其他台灣電商平台進行串接
  > - 您須使用符合資安認證 (e.g., ISO 27001) 的國際雲端服務廠商，並確保主機資料存儲地位於台灣，以符合資訊安全之合規要求。"
- **推断（待确认）**：若我司作为**新开发者**申请**台湾市场**账号，则**适用**；若以"已存在账号新增 TW 市场"或"ISV 仅服务 TW 卖家"是否仍属"新开发者账号申请"官方未明示——**需官方确认**（见 §4 邮件 Q2）。

### Q4. 是否必须有台湾本地云服务与 ISO 27001？
- **结论：【官方原文：是】——但需澄清表述**：官方要求是"**符合资安认证（如 ISO 27001）的国际云端服务厂商**"，并"**确保主机资料存储地位于台湾**"。即：**数据存储地在台湾 + 云端服务商具 ISO27001（等）认证**；并非限定"必须是台湾本地云厂商"。
- **【官方原文】**（doc732 §2，update 2026-05-12）：
  > "您須使用符合資安認證 (e.g., ISO 27001) 的國際雲端服務廠商，並確保主機資料存儲地位於台灣，以符合資訊安全之合規要求。"
- **适用范围**：此要求位于 **TW New Developer Audit** 框架内；是否适用于所有 TW 开发者（含非新申请）需结合 Q3 确认（**UNVERIFIED 对存量/非新开发者**）。

### Q5. 是否必须先接入台湾本地电商平台？
- **结论：【官方原文：是】。**
- **【官方原文】**（doc732 §2，update 2026-05-12）：
  > "您必須先與其他台灣電商平台進行串接"
- **【官方原文】**（doc12 §3.2 TW，update 2026-09-10）：
  > "TW (Taiwan) — Your existing ecommerce integration(s) must be with a major ecommerce platform that has regulations for user data privacy."
- **说明**：TW 审核要求"先与其他**台湾**电商平台串接"；ISV 通用要求"现有电商串接须为有隐私规范的大型平台"。二者一致指向**须有既存电商串接经验**。

### Q6. 是否需要 Account Manager？
- **结论：条件性。若主体属 CB-CN → 【官方原文：申请前须通知 Account Manager】；其余情况官方 TW 文档未提及 → 【UNVERIFIED】。**
- **【官方原文】**（doc12，update 2026-09-10）：
  - §3.1 尾注："Notify your Account Manager before you apply. If your company is registered in China, refer to Shopee企业ERP应用管理方案 for more information."
  - §3.2 CB-CN："You should have notified your Account Manager regarding your application."
- **TW 专属文档（doc732）未出现 Account Manager 要求**。
- **推断（待确认）**：大陆主体申请 TW 市场是否必须经 Account Manager → **需官方确认**（见 §4 邮件 Q4）。

### Q7. 台湾本土店与跨境店是否使用不同 App 或授权范围？
- **结论：【官方文档直接结论】(a) 同一 App 可授权不同市场店铺，无需分开建 App；(b) 授权/接口范围不同（本地店 Shop API，跨境可能需 Merchant API）。**
- **【官方原文】**（App management, doc14 FAQ，update 2025-04-24）：
  > "Q2: Can an App authorize shops from different markets? **A: Yes.**"
- **【官方原文】**（API calls, doc16，update 2026-07-23 见 §0 引用）：
  > "Currently, only Shopee cross-border merchants need to use Merchant API. Local sellers do not need to use it."
  > 三类 API：Shop API（`partner_id,timestamp,sign,access_token,shop_id`）、Merchant API（用 `merchant_id`）、Public API。
- **补充**：Shopee v2 **无 OAuth `scope` 字符串**；权限由 App 类型/已获批 API 权限清单 + `auth_type`（seller/supplier/user）决定（见 [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md) §8/§9）。
- **【基于官方原文的推断（待确认）】**：TW **本土店**通常走 Shop API；**跨境店**可能需要 Merchant API；**同一 App 可同时授权**本地与跨境店铺（官方 FAQ 已明确"不同市场可授权"）。是否存在 **TW 专属** App/授权范围差异，官方未按"台湾本土 vs 跨境"单列 → **需官方确认**（见 §4 邮件 Q5）。

---

## 3. 结论分类统计（供 CTO 审阅）

- **官方明确可引用**：Q2（自研自用可申请 Registered Business，仅自营店）、Q4（ISO27001 云端 + 资料存储地在台）、Q5（须先串接其他台湾电商平台）、Q7(a)（同一 App 可跨市场授权）。
- **条件性官方明确**：Q6（CB-CN 须通知 Account Manager）。
- **UNVERIFIED / 待官方确认**：Q1（大陆主体能否直接申请 TW）、Q3（审核对"我司主体/非新开发者"的适用性）、Q4/Q5 的适用范围边界、Q6（非 CB-CN 是否需 AM）、Q7 的 TW 本土/跨境授权范围细节。

---

## 4. 发给 Shopee 官方的英文咨询邮件草稿（Draft）

> 用途：就上述 **UNVERIFIED** 项向 Shopee 官方（Open Platform / 台湾市场审核团队）书面确认。可直接发送至开发者支持/工单或 Account Manager。

```text
Subject: Clarification Request – Shopee Taiwan Market Developer Account Eligibility (Shopee Open Platform)

Hello Shopee Open Platform Team,

We are CrossBorder AI, an enterprise building an AI operations SaaS for cross-border e-commerce sellers, and we plan to integrate with Shopee Open Platform (Open API v2) for the Taiwan (TW) market. Before we prepare our application, we would like to confirm several eligibility points that are not explicitly covered in the public documentation. Could you please advise on the following? We would appreciate a written reply suitable for our internal compliance records.

Context / our intended use:
- Account type we are considering: Third-party Partner Platform (ISV); App type: ERP System.
- We intend to serve Shopee sellers (not only our own shop).
- We may be a company registered in Mainland China (CB-CN), subject to your confirmation of the applicable route.

Questions:

1) Mainland China entity eligibility
   Is a company registered in Mainland China eligible to apply for a Shopee Taiwan market developer account? If yes, should we apply as an ISV, and are there additional documents beyond the standard ISV requirements (business license with software scope, registered capital > RMB 100,000, Account Manager notification)?

2) Applicability of the "TW New Developer Audit"
   Documentation [https://open.shopee.com/developer-guide/732] states it applies to "all applicants for new developer accounts for the Taiwan market". Does this audit apply to (a) a brand-new ISV applicant, (b) an existing developer account adding the TW market, and (c) an ISV serving TW sellers? Please confirm which cases require the three-stage audit (documents + video interview).

3) TW local cloud / ISO 27001 requirement – scope
   The same document requires an ISO 27001-certified international cloud provider with host data stored in Taiwan. Please confirm: (a) is a Taiwan-data-residency requirement mandatory for all TW-market apps, and (b) is an ISO 27001 certification of the cloud provider sufficient, or is an independent certification of our own company also required?

4) Account Manager requirement
   Documentation states that CB-CN applicants must notify their Account Manager before applying. Does a Mainland China entity applying for the TW market always require an Account Manager, and if we do not yet have one, what is the correct channel to request one?

5) Taiwan local shops vs cross-border shops: App and authorization scope
   Documentation FAQ [https://open.shopee.com/developer-guide/14] says one App can authorize shops from different markets ("A: Yes"). Please confirm:
   (a) Can a single ISV App authorize both Taiwan local shops and Taiwan cross-border shops?
   (b) Do Taiwan local shops and cross-border shops require different App types or different API scopes (e.g., Shop API vs Merchant API)?
   (c) Is any separate TW-specific authorization or additional approval required for cross-border shops operating in Taiwan?

6) Confirmation of document currency
   We referenced the following documents (last updated as shown): Developer account registration (2026-09-10), App management (2025-04-24), Authorization and Authentication (2026-07-23), TW New Developer Audit (2026-05-12), TW Developer Screening (2026-10-13). Please confirm these are the current authoritative versions, or point us to any newer policy.

Thank you very much for your guidance.

Best regards,
[Name]
[Title]
CrossBorder AI
[Company registered name / registration number]
[Email] | [Phone]
```

> 说明：邮件仅列**官方未明确**项与**范围澄清**项；**不**把推断当官方事实。发送前请由产品/法务确认主体信息与落款。

---

## 5. 与 P2-001 的关系（不重复）

- 资格背景、TW 审核三阶段细节、卖家/ISV 门槛、App 类型矩阵、授权流程等**已在** [`SHOPEE_TW_ACCESS_RESEARCH.md`](SHOPEE_TW_ACCESS_RESEARCH.md) **§A / §B / §F** 核实，本文**仅就 7 问做结论化与条款引用**，并新增"文档更新时间"与"英文咨询邮件草稿"。两文冲突时以本文 §2 的**条款原文引用 + 标签**为准；未明确处以本文 §4 邮件待确认。

## 6. UNVERIFIED 清单（P2-FIX-04）

1. 大陆注册公司能否直接申请 TW 市场开发者账号（Q1）。
2. New Developer Audit 对"我司主体 / 非新开发者 / ISV 服务 TW"的适用性（Q3）。
3. "资料存储地在台湾 + ISO27001" 是否适用于所有 TW 应用与是否需公司自身认证（Q4 范围）。
4. 非 CB-CN 主体是否需要 Account Manager（Q6）。
5. TW 本土店 vs 跨境店 是否存在 TW 专属 App/授权范围差异（Q7 细节）。
6. Data Protection Policy 全文（doc32）与 Push Mechanism 正文（doc18）本次仍未取到（沿用 P2-001 §D.4/§E，UNVERIFIED）。
7. 以上均**未与 Shopee 官方人工确认**，本文不改写为官方事实。

---

_（P2-FIX-04 完；7 问逐条核实 + 条款原文 + 文档更新时间 + 英文咨询邮件草稿；推断与 UNVERIFIED 均显式标注，未伪造、未把推断写成官方事实。）_
