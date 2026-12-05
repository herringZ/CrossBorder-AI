"""Shopee 签名算法单元测试（本地、确定性、不联网）。

运行：
    python -m unittest -v platform/mock/test_shopee_sign.py
或：
    python platform/mock/test_shopee_sign.py

覆盖点：
- Shop / Merchant / Public 三类 base string 拼接顺序；
- Shop、Merchant 的 base string 与官方《API calls》文档给出的示例完全一致；
- HMAC-SHA256 输出为 64 位十六进制小写；
- 固定测试向量的稳定摘要；
- 必填参数校验与 shop_id 敏感性。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shopee_sign as ss  # noqa: E402

# 固定测试密钥（MOCK，仅用于单测；不是任何真实 partner_key）
TEST_KEY = "MOCK_TEST_PARTNER_KEY"

# 官方文档《API calls》中给出的 base string 示例（用于验证拼接顺序正确）
OFFICIAL_SHOP_BASE = (
    "2001887/api/v2/shop/get_shop_info165571443159777174636562737266615546704c6d14701711"
)
OFFICIAL_MERCHANT_BASE = (
    "2001887/api/v2/global_product/get_category165571443109777174636962737266615546704c6d1000000"
)


class TestBaseString(unittest.TestCase):
    def test_public_base_string(self):
        b = ss.build_base_string("public", 2001887, "/api/v2/public/get_shops_by_partner", 1655714431)
        self.assertEqual(b, "2001887/api/v2/public/get_shops_by_partner1655714431")

    def test_shop_base_string_matches_official_example(self):
        b = ss.build_base_string(
            "shop", 2001887, "/api/v2/shop/get_shop_info", 1655714431,
            access_token="59777174636562737266615546704c6d", shop_id=14701711,
        )
        self.assertEqual(b, OFFICIAL_SHOP_BASE)

    def test_merchant_base_string_matches_official_example(self):
        b = ss.build_base_string(
            "merchant", 2001887, "/api/v2/global_product/get_category", 1655714431,
            access_token="09777174636962737266615546704c6d", merchant_id=1000000,
        )
        self.assertEqual(b, OFFICIAL_MERCHANT_BASE)

    def test_shop_requires_access_token_and_shop_id(self):
        with self.assertRaises(ValueError):
            ss.build_base_string("shop", 1, "/api/v2/shop/get_shop_info", 1655714431)

    def test_merchant_requires_merchant_id(self):
        with self.assertRaises(ValueError):
            ss.build_base_string("merchant", 1, "/p", 1655714431, access_token="t")

    def test_unknown_api_type(self):
        with self.assertRaises(ValueError):
            ss.build_base_string("whatever", 1, "/p", 1655714431)


class TestSignature(unittest.TestCase):
    def test_sign_is_64_lower_hex(self):
        s = ss.sign(TEST_KEY, "abc")
        self.assertEqual(len(s), 64)
        self.assertRegex(s, r"^[0-9a-f]{64}$")

    def test_known_vectors(self):
        # 固定向量：算法或拼接规则被改动时本测试会失败（回归保护）
        vectors = {
            "2001887/api/v2/public/get_shops_by_partner1655714431":
                "769788fc230d8ecf4104c96623a81d365057c7041f7722d224f8a94bacfa2707",
            OFFICIAL_SHOP_BASE:
                "c99a001d00d8a806ec47d270033e65d0e95017a740f2e7643b0c4a8f7592978b",
            OFFICIAL_MERCHANT_BASE:
                "71dd6a1811c5f70612344b800927e6992e09787d9ea69ecd651882f0e557036e",
        }
        for base, expected in vectors.items():
            with self.subTest(base=base):
                self.assertEqual(ss.sign(TEST_KEY, base), expected)

    def test_shop_id_sensitivity(self):
        a = ss.sign(TEST_KEY, ss.build_base_string(
            "shop", 1, "/p", 100, access_token="t", shop_id=111))
        b = ss.sign(TEST_KEY, ss.build_base_string(
            "shop", 1, "/p", 100, access_token="t", shop_id=222))
        self.assertNotEqual(a, b)

    def test_build_signed_query_common_params(self):
        q = ss.build_signed_query(
            "shop", 2001887, TEST_KEY, "/api/v2/shop/get_shop_info",
            access_token="MOCK_TOKEN", shop_id=14701711, timestamp=1655714431,
            extra={"language": "zh-hans"},
        )
        for frag in ("partner_id=2001887", "timestamp=1655714431", "sign=",
                     "access_token=MOCK_TOKEN", "shop_id=14701711", "language=zh-hans"):
            self.assertIn(frag, q)

    def test_build_signed_query_public_has_no_token(self):
        q = ss.build_signed_query(
            "public", 2001887, TEST_KEY, "/api/v2/public/get_shops_by_partner",
            timestamp=1655714431,
        )
        self.assertNotIn("access_token", q)
        self.assertNotIn("shop_id", q)


if __name__ == "__main__":
    unittest.main(verbosity=2)
