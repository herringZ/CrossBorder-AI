"""签名自测脚本（MOCK，本地运行，不联网）。

用途：用 **MOCK 凭证** 为首期 5 个数据 API 构造带签名的请求 URL，
验证签名算法在真实调用形态下可正常产出 64 位十六进制小写 sign。

⚠️ 本脚本不发起任何网络请求；partner_id / partner_key / access_token / shop_id
   全部为 MOCK 占位值，**不是真实凭证**，也不代表已与 Shopee 完成联调。

运行：
    python platform/mock/self_test.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shopee_sign as ss  # noqa: E402

HOST = "https://partner.shopeemobile.com"  # 生产域名；沙箱为 openplatform.sandbox.test-stable.shopee.sg
PARTNER_ID = 999999            # MOCK
PARTNER_KEY = "MOCK_PARTNER_KEY_DO_NOT_USE"  # MOCK
ACCESS_TOKEN = "MOCK_ACCESS_TOKEN"          # MOCK
SHOP_ID = 1000001              # MOCK
TS = 1700000000                # 固定时间戳，便于复现

# (名称, path, extra 业务参数)
CASES = [
    ("shop.get_shop_info", "/api/v2/shop/get_shop_info", {}),
    ("product.get_item_list", "/api/v2/product/get_item_list", {
        "offset": 0, "page_size": 20, "item_status": "NORMAL",
        "update_time_from": 1699000000, "update_time_to": 1700000000,
    }),
    ("product.get_item_base_info", "/api/v2/product/get_item_base_info", {
        "item_id_list": "[100001,100002]",
    }),
    ("order.get_order_list", "/api/v2/order/get_order_list", {
        "time_range_field": "update_time", "time_from": 1699000000,
        "time_to": 1700000000, "page_size": 20, "order_status": "READY_TO_SHIP",
    }),
    ("order.get_order_detail", "/api/v2/order/get_order_detail", {
        "order_sn_list": "MOCK-ORDER-0001,MOCK-ORDER-0002",
        "response_optional_fields": "order_status,total_amount",
    }),
]


def main() -> int:
    print("[MOCK] Shopee 数据 API 签名自测（不联网，凭证均为占位值）")
    print("-" * 78)
    ok = 0
    for name, path, extra in CASES:
        url = ss.build_signed_url(
            HOST, ss.SHOP, PARTNER_ID, PARTNER_KEY, path,
            access_token=ACCESS_TOKEN, shop_id=SHOP_ID, timestamp=TS, extra=extra,
        )
        # 提取 sign 校验格式
        sign_val = url.split("sign=")[1].split("&")[0]
        assert len(sign_val) == 64 and all(c in "0123456789abcdef" for c in sign_val), "sign 格式错误"
        print(f"[OK] {name}")
        print(f"     {url}")
        ok += 1
    print("-" * 78)
    print(f"SELF-TEST PASS: {ok}/{len(CASES)} 个 API 签名构造成功（MOCK，无网络）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
