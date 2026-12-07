# platform/live_smoke — Shopee 真实接口联调冒烟（P2.9 TASK-01）

> **状态**：工具就绪；**真实联调 = NOT VERIFIED**（当前无 Partner 凭证 / 店铺授权 / 网络证据）。
> 无凭证时工具只打印 `REAL_SHOPEE_API=NOT VERIFIED` 并退出 0，**绝不联网、绝不伪造返回**。

## 目的

为 TASK-01「有凭证则真实调用 12 项并保存脱敏样本」提供**可执行、可复现、不可伪造**的工具：
凭证到位后一条命令即可完成 12 项只读调用的冒烟与脱敏取证；凭证缺失时如实标注 NOT VERIFIED。

## 12 项只读接口

| # | API | Path |
|---|---|---|
| 1 | `shop.get_shop_info` | `/api/v2/shop/get_shop_info` |
| 2 | `product.get_item_list` | `/api/v2/product/get_item_list` |
| 3 | `product.get_item_base_info` | `/api/v2/product/get_item_base_info` |
| 4 | `product.get_item_extra_info` | `/api/v2/product/get_item_extra_info` |
| 5 | `product.get_model_list` | `/api/v2/product/get_model_list` |
| 6 | `order.get_order_list` | `/api/v2/order/get_order_list` |
| 7 | `order.get_order_detail` | `/api/v2/order/get_order_detail` |
| 8 | `order.get_shipment_list` | `/api/v2/order/get_shipment_list` |
| 9 | `logistics.get_channel_list` | `/api/v2/logistics/get_channel_list` |
| 10 | `logistics.get_tracking_info` | `/api/v2/logistics/get_tracking_info` |
| 11 | `logistics.get_tracking_number` | `/api/v2/logistics/get_tracking_number` |
| 12 | `push.get_app_push_config` | `/api/v2/push/get_app_push_config` |

其中 3/4/5 需 `SHOPEE_SMOKE_ITEM_ID`，7/10/11 需 `SHOPEE_SMOKE_ORDER_SN`；未提供则该项 `SKIPPED`（不伪造）。

## 用法

```powershell
# dry-run（不联网）：打印计划 + NOT VERIFIED
python platform/live_smoke/shopee_live_smoke.py

# 真实联调（凭证齐全）：执行 12 项并保存脱敏样本到 platform/live_smoke/samples/
$env:SHOPEE_PARTNER_ID="..."; $env:SHOPEE_PARTNER_KEY="..."; $env:SHOPEE_ACCESS_TOKEN="..."; $env:SHOPEE_SHOP_ID="..."
$env:SHOPEE_API_ENVIRONMENT="sandbox"; $env:SHOPEE_REGION="TW"
$env:SHOPEE_SMOKE_ITEM_ID="..."; $env:SHOPEE_SMOKE_ORDER_SN="..."
python platform/live_smoke/shopee_live_smoke.py --live --out platform/live_smoke/samples
```

## 安全与脱敏

- 签名复用 `platform/mock/shopee_sign.py`（与后端 `signer.py` 规则一致：HMAC-SHA256，小写十六进制）。
- 落盘样本对 `access_token` / `sign` / 买家 PII（`name` / `phone` / `full_address`）一律掩码。
- 不落完整带 query 的 URL（query 含 token/sign）；仅记录 path + 状态 + request_id + 耗时。
- 只读：仅调用读取接口；写能力（product/inventory.write）仍 DISABLED。

> 官方依据见 [`docs/P2.9_SHOPEE_API_VALIDATION.md`](../../docs/P2.9_SHOPEE_API_VALIDATION.md) 与
> [`docs/SHOPEE_TW_ACCESS_RESEARCH.md`](../../docs/SHOPEE_TW_ACCESS_RESEARCH.md)。
