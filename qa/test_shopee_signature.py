"""Shopee 签名算法测试（QA-OWNED）。

独立复验平台 T004 的签名实现 ``platform/mock/shopee_sign.py``：
- Shop / Merchant / Public 三类 base string 拼接顺序与官方《API calls》示例逐字符一致；
- HMAC-SHA256 输出 64 位十六进制小写；固定向量回归保护；
- shop_id / merchant_id 敏感性（不同主体签名不同）；
- 公共参数/业务参数构造正确，Public API 不携带 token。
全部为纯本地、确定性、不联网。
"""
from __future__ import annotations

import hashlib
import hmac

import shopee_sign as ss

TEST_KEY = "MOCK_QA_TEST_PARTNER_KEY"

OFFICIAL_SHOP_BASE = (
    "2001887/api/v2/shop/get_shop_info165571443159777174636562737266615546704c6d14701711"
)
OFFICIAL_MERCHANT_BASE = (
    "2001887/api/v2/global_product/get_category165571443109777174636962737266615546704c6d1000000"
)


def test_shop_base_string_matches_official() -> None:
    base = ss.build_base_string(
        "shop", 2001887, "/api/v2/shop/get_shop_info", 1655714431,
        access_token="59777174636562737266615546704c6d", shop_id=14701711,
    )
    assert base == OFFICIAL_SHOP_BASE


def test_merchant_base_string_matches_official() -> None:
    base = ss.build_base_string(
        "merchant", 2001887, "/api/v2/global_product/get_category", 1655714431,
        access_token="09777174636962737266615546704c6d", merchant_id=1000000,
    )
    assert base == OFFICIAL_MERCHANT_BASE


def test_public_base_string_no_token() -> None:
    base = ss.build_base_string("public", 2001887, "/api/v2/public/get_shops_by_partner", 1655714431)
    assert base == "2001887/api/v2/public/get_shops_by_partner1655714431"


def test_sign_matches_independent_hmac() -> None:
    """用标准库独立计算 HMAC，验证实现无偏差。"""
    base = OFFICIAL_SHOP_BASE
    expected = hmac.new(TEST_KEY.encode(), base.encode(), hashlib.sha256).hexdigest()
    assert ss.sign(TEST_KEY, base) == expected
    assert len(expected) == 64 and expected == expected.lower()


def test_known_vector_regression() -> None:
    """固定向量回归保护：实现或拼接规则被改动时此测试失败。"""
    assert ss.sign(TEST_KEY, "2001887/api/v2/public/get_shops_by_partner1655714431") == (
        "7771d670bc2532c94e086b476f8b89a683293b6b8a8b830f076a75a9bd19d018"
    )
    assert ss.sign(TEST_KEY, OFFICIAL_SHOP_BASE) == (
        "1bb027aeb98992383b2cf562da245800e9f0f55d709db587496d9abdf49536f9"
    )
    assert ss.sign(TEST_KEY, OFFICIAL_MERCHANT_BASE) == (
        "02c9c97061089cb8790eed12df2a3e204a2eb96bd6599cae90f098811405f4ec"
    )


def test_shop_id_sensitivity() -> None:
    a = ss.sign(TEST_KEY, ss.build_base_string("shop", 1, "/p", 100, access_token="t", shop_id=111))
    b = ss.sign(TEST_KEY, ss.build_base_string("shop", 1, "/p", 100, access_token="t", shop_id=222))
    assert a != b


def test_build_signed_query_contains_params() -> None:
    q = ss.build_signed_query(
        "shop", 2001887, TEST_KEY, "/api/v2/shop/get_shop_info",
        access_token="MOCK_TOKEN", shop_id=14701711, timestamp=1655714431,
        extra={"language": "zh-hans"},
    )
    for frag in ("partner_id=2001887", "timestamp=1655714431", "sign=",
                 "access_token=MOCK_TOKEN", "shop_id=14701711", "language=zh-hans"):
        assert frag in q


def test_public_query_has_no_token() -> None:
    q = ss.build_signed_query(
        "public", 2001887, TEST_KEY, "/api/v2/public/get_shops_by_partner", timestamp=1655714431,
    )
    assert "access_token" not in q and "shop_id" not in q
