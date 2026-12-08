"""P2.10 Reviewer Medium 回归：REV-AI-02 CJK prompt token 估算上界（防中文击穿成本上限）。"""
from __future__ import annotations

from app.ai.cost import estimate_prompt_tokens


def test_cjk_token_estimate_not_underestimated() -> None:
    s = "你好" * 500  # 1000 CJK 字符
    est = estimate_prompt_tokens(s)
    # CJK 近似 1 token/字符的上界：不得低于字符数，且显著高于旧 len//4 估算
    assert est >= len(s)
    assert est > len(s) // 4


def test_ascii_estimate_conservative_upper_bound() -> None:
    s = "a" * 300
    est = estimate_prompt_tokens(s)
    assert est >= max(1, len(s) // 3)


def test_empty_text_min_one() -> None:
    assert estimate_prompt_tokens("") == 1
    assert estimate_prompt_tokens(None) == 1
