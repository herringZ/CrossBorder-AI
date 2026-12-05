# platform/mock — Shopee 数据 API 的 MOCK 样例与签名自测

> **MOCK 声明（重要）**
> 本目录所有内容均为 **MOCK（模拟）样例**，字段结构参考 Shopee Open Platform **官方文档**示例，
> 数值全部为**占位 / 脱敏**值，**不是真实 API 返回**，**未与 Shopee 完成任何真实联调**。
> 无真实 Partner App / Test·Live Partner ID·Key / 店铺授权 / access_token。
> 不得将本目录内容作为"联调成功"或"真实数据"的依据（Brief 第五节约束 9、10）。

## 文件

| 文件 | 说明 |
|---|---|
| `shopee_sign.py` | Shopee Open API v2 签名工具：`build_base_string` / `sign` / `build_signed_query` / `build_signed_url`（纯本地，不联网） |
| `self_test.py` | 签名自测脚本：用 MOCK 凭证为首期 5 个数据 API 构造带签名 URL，校验 sign 格式；**不发网络请求** |
| `test_shopee_sign.py` | 签名算法单元测试（`unittest`），含官方 base string 示例比对与固定向量 |
| `sample_responses/*.mock.json` | 5 个数据 API 的 MOCK 样例响应（含 `_MOCK: true` 标注） |

## 覆盖的 5 个数据 API

| 文件 | API | 官方参考 |
|---|---|---|
| `shop_get_shop_info.mock.json` | `v2.shop.get_shop_info` | [文档](https://open.shopee.com/documents/v2/v2.shop.get_shop_info?module=92&type=1) |
| `product_get_item_list.mock.json` | `v2.product.get_item_list` | [文档](https://open.shopee.com/documents/v2/v2.product.get_item_list?module=89&type=1) |
| `product_get_item_base_info.mock.json` | `v2.product.get_item_base_info` | [文档](https://open.shopee.com/documents/v2/v2.product.get_item_base_info?module=89&type=1) |
| `order_get_order_list.mock.json` | `v2.order.get_order_list` | [文档](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1) |
| `order_get_order_detail.mock.json` | `v2.order.get_order_detail` | [文档](https://open.shopee.com/documents/v2/v2.order.get_order_detail?module=94&type=1) |

## 运行（Windows / PowerShell，Python 3.11+）

```powershell
# 1) 签名算法单元测试
python platform/mock/test_shopee_sign.py
#   或： python -m unittest -v platform/mock/test_shopee_sign.py

# 2) 签名自测（构造 5 个 API 的带签名 URL，不联网）
python platform/mock/self_test.py
```

## 签名规则（与官方一致）

- Shop API：`base = partner_id + api_path + timestamp + access_token + shop_id`
- Merchant API：`base = partner_id + api_path + timestamp + access_token + merchant_id`
- Public API：`base = partner_id + api_path + timestamp`
- `sign = HMAC-SHA256(partner_key, base)`，输出 **十六进制小写**。

> `partner_key` / `access_token` 属最高机密：生产中只能由后端 Service 层持有，**不得进入 DSH Agent、前端或日志**（Brief 约束 4）。
