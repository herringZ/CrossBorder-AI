# P1-008 Shopee 真实接入准备 — 状态看板

> 本文件是 **P1-008** 的执行看板；**规范正文**见 [`docs/SHOPEE_INTEGRATION.md`](../../docs/SHOPEE_INTEGRATION.md) **第三部分（§31–§38）**，**可勾选凭证清单**见 [`CREDENTIALS_CHECKLIST.md`](./CREDENTIALS_CHECKLIST.md)。此处不重复调研内容，只做状态与决策跟踪。
> **原则**：无真实凭证前**只能 Mock**（[`platform/mock/`](../mock/)），**不得伪造联调成功**（Brief 约束 9、10）。

## 一、当前结论（一句话）

技术方案（OAuth + 5 个数据 API + 签名 + Mock/单测）已就绪并有官方依据；**真实接入的全部凭证/资质均未取得**，处于 M0（Mock）阶段，不可对外称"已接入"。

## 二、门禁状态（Gate）

| 门禁 | 内容 | 状态 | 阻塞下游 |
|---|---|---|---|
| Gate 1 资质 | ISV 账号、Account Manager 通知、线上产品 URL | ⛔ 未开始 | 全部 |
| Gate 2 App/密钥 | App 创建、Test/Live Partner ID+Key、回调域名、App=Online | ⛔ 未开始 | 沙箱/生产 |
| Gate 3 沙箱 | Sandbox 测试账号、测试店铺授权、5 API 实测 | ⛔ 未开始 | 生产验证 |
| Gate 4 权限/敏感数据 | API 权限获批、PII 审批（如需） | ⛔ 未开始 | 生产数据 |
| Gate 5 生产 | 静态 IP 声明、灰度真实店铺 | ⛔ 未开始 | 上线 |

> 逐项勾选与负责人/日期见 [CREDENTIALS_CHECKLIST.md](./CREDENTIALS_CHECKLIST.md)。

## 三、需产品负责人先定的决策（阻塞权限与数据模型）

1. **首期站点**：SG / MY / TH / ID / VN / PH / TW / BR / 其他？（官方资格表见 [developer-guide/12](https://open.shopee.com/developer-guide/12)）
2. **店铺形态**：本地店 vs 跨境店？
3. **是否启用 Merchant API**：依赖 2（官方：仅跨境卖家需要 Merchant API，见 [developer-guide/16](https://open.shopee.com/developer-guide/16)）。
4. **是否需要买家 PII 明文**：决定是否走敏感数据审批（[developer-guide/718](https://open.shopee.com/developer-guide/718)）。

## 四、里程碑

| 里程碑 | 判定标准 | 状态 |
|---|---|---|
| M0 Mock | 签名单测通过 + Mock 样例（已完成：11/11 测试、5/5 自测） | ✅ 已完成 |
| M1 资质 | Gate 1 通过 | ⛔ |
| M2 沙箱 | Gate 2/3 通过，5 API 沙箱实测 | ⛔ |
| M3 权限/敏感数据 | Gate 4 通过 | ⛔ |
| M4 生产 | Gate 5 通过，灰度真实店铺 | ⛔ |

## 五、官方来源（摘要）

- 账号/资质/站点：[developer-guide/12](https://open.shopee.com/developer-guide/12)
- App/密钥/Go Live/回调域名/IT Assets：[developer-guide/14](https://open.shopee.com/developer-guide/14)
- 授权/回调/Token：[developer-guide/20](https://open.shopee.com/developer-guide/20)
- API 类型（Shop/Merchant）：[developer-guide/16](https://open.shopee.com/developer-guide/16)
- 沙箱：[developer-guide/644](https://open.shopee.com/developer-guide/644)
- 敏感数据：[developer-guide/718](https://open.shopee.com/developer-guide/718)

_（完整清单与 URL 见 docs/SHOPEE_INTEGRATION.md §35、§37。）_
