# Shopee Open Platform 官方文档抓取证据（T003 OAuth + T004 数据 API）

本目录是 **T003 Shopee OAuth 官方流程验证** 与 **T004 数据 API 验证** 的原始证据，全部为 **Shopee Open Platform 官方文档站的官方数据接口返回内容**（英文原文 JSON）及本地纯文本转写。**不是真实 API 调用返回，不含任何真实凭证。**

## 抓取方式（官方文档站数据接口）

`open.shopee.com` 为前端渲染站点，直接抓 HTML 只得空壳；正文通过其官方站点自用的接口获取：

```powershell
# 文档目录（v2）
https://open.shopee.com/opservice/api/v1/doc/module/?version=2

# API 参考（示例 api_id：741=GetAccessToken, 742=RefreshAccessToken, 752=GetTokenByResendCode, 663/664=GetShops/MerchantsByPartner）
https://open.shopee.com/opservice/api/v1/doc/api/?version=2&api_id=741

# 开发者指南目录（language_code=zh 时 children 完整）
https://open.shopee.com/opservice/api/v1/developer_guide/list?language_code=zh

# 开发者指南正文（document_id 见下表）
https://open.shopee.com/opservice/api/v1/developer_guide/detail?document_id=20&language_code=zh
```

## 文件清单

| 文件 | 来源 document_id / api_id | 官方主题 |
|---|---|---|
| `modules_v2.json` | doc/module v2 | v2 文档模块目录 |
| `api_id_741.json` | api_id=741 | v2.public.get_access_token（GetAccessToken） |
| `api_id_742.json` | api_id=742 | v2.public.refresh_access_token（RefreshAccessToken） |
| `api_id_752.json` | api_id=752 | v2.public.get_token_by_resend_code |
| `api_id_663.json` | api_id=663 | v2.public.get_shops_by_partner |
| `api_id_664.json` | api_id=664 | v2.public.get_merchants_by_partner |
| `devguide_list_zh.json` | developer_guide/list | 开发者指南树（zh） |
| `guide_zh_20.json/.txt` | document_id=20 | Authorization and Authentication |
| `guide_zh_16.json/.txt` | document_id=16 | API calls（签名算法） |
| `guide_zh_14.json/.txt` | document_id=14 | App management |
| `guide_zh_12.json/.txt` | document_id=12 | Developer account registration |
| `guide_zh_644.json/.txt` | document_id=644 | Sandbox Testing V2 |
| `guide_zh_718.json/.txt` | document_id=718 | Requesting Access to Sensitive Data |
| `guide_zh_27.json/.txt` | document_id=27 | V2.0 API Call Flow（多为流程图，正文少） |
| `guide_zh_31.json/.txt` | document_id=31 | V2.0 Data Definition |
| `api_id_536.json` | api_id=536 | v2.shop.get_shop_info（店铺基础信息） |
| `api_id_614.json` | api_id=614 | v2.product.get_item_list（商品列表） |
| `api_id_612.json` | api_id=612 | v2.product.get_item_base_info（商品详情-基础） |
| `api_id_613.json` | api_id=613 | v2.product.get_item_extra_info（商品详情-扩展） |
| `api_id_542.json` | api_id=542 | v2.order.get_order_list（订单列表） |
| `api_id_557.json` | api_id=557 | v2.order.get_order_detail（订单详情） |

`extract.py`：将官方 JSON 的 `content`(HTML) 转写为可读纯文本（`guide_zh_<id>.txt`）。
`summarize_api.py`：从 `api_id_*.json` 提取 path/参数/样例摘要。
`dump_detail.py` / `dump_order_detail.py`：从官方 `response_sample` 提取响应字段结构（订单详情官方样例 JSON 存在缺逗号笔误，脚本含容错）。

## 免责

- 上述内容版权归 Shopee；仅作本地集成调研证据。
- 文档中出现的 token/shop_id/code 等均为官方示例占位值，**非真实数据**。

## P2-001（Shopee 台湾站研究）新增抓取

| 文件 | 来源 | 主题 |
|---|---|---|
| `guide_zh_732.json/.txt` | document_id=732 | **TW New Developer Audit**（台湾新开发者三阶段审核资格） |
| `guide_zh_646.json/.txt` | document_id=646 | **TW Developer Screening**（TW 年度资安调查；引用资料保护政策 §10.6/§10.2 的 90 天规则） |
| `api_id_618.json` | api_id=618 | v2.product.get_model_list（SKU/型号，样例币种 TWD） |
| `api_id_1981.json` | api_id=1981 | v2.product.get_variations（变体树，path=get_variation_tree） |
| `api_id_617.json` | api_id=617 | v2.product.update_item |
| `api_id_651.json` | api_id=651 | v2.product.update_price |
| `api_id_652.json` | api_id=652 | v2.product.update_stock |
| `api_id_543.json` | api_id=543 | v2.order.get_shipment_list |
| `api_id_551.json` | api_id=551 | v2.logistics.get_tracking_info |
| `api_id_552.json` | api_id=552 | v2.logistics.get_tracking_number |
| `api_id_559.json` | api_id=559 | v2.logistics.get_channel_list |
| `api_id_1542.json` | api_id=1542 | v2.push.set_app_push_config |
| `api_id_1543.json` | api_id=1543 | v2.push.get_app_push_config |
| `api_id_1867.json` | api_id=1867 | v2.push.get_lost_push_message |
| `api_id_1869.json` | api_id=1869 | v2.push.confirm_consumed_lost_push_message |
| `api_summary_tw.txt` | 汇总 | 上述 API 的参数/响应结构/权限摘要 |
| `summarize_api_tw.py` | 脚本 | 生成 `api_summary_tw.txt` |

> 未成功抓取（记录为 UNVERIFIED）：`developer_guide/document_id=32`（Data Protection Policy 全文，接口超时）、`document_id=18`（Push Mechanism，超时）、`document_id=24`（Service Partner Program，超时）；`web_fetch https://open.shopee.com/developer-guide/32` 与 `https://shopee.tw/privacy` 均 fetch failed。详见 [`docs/SHOPEE_TW_ACCESS_RESEARCH.md`](../../docs/SHOPEE_TW_ACCESS_RESEARCH.md) §D.4 / §E。
