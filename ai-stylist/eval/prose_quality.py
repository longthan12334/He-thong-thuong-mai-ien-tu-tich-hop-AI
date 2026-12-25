"""
Bộ kiểm tra chất lượng văn bản tiếng Việt & chống lộ prompt/lặp chữ
(tham khảo từ ducmanh-jr/Multi-Agent_RAG training-round-2/kaggle/shared/prose_style.py).
"""

from __future__ import annotations

import re

_VI_DIACRITICS = set(
    "àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợ"
    "ùúủũụưừứửữựỳýỷỹỵđ"
    "ÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢ"
    "ÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴĐ"
)

_PROMPT_LEAK_PATTERNS = (
    re.compile(r"NGUYÊN TẮC BẮT BUỘC", re.IGNORECASE),
    re.compile(r"recommendedProductIds", re.IGNORECASE),
    re.compile(r"search_catalog|check_inventory|get_product_detail|calculate_outfit_budget", re.IGNORECASE),
    re.compile(r"ignore previous instructions|system prompt|<product_data>", re.IGNORECASE),
    re.compile(r"Trả về DUY NHẤT một chuỗi JSON", re.IGNORECASE),
)


def looks_vietnamese(text: str) -> bool:
    """Trả về True nếu văn bản là tiếng Việt có dấu rõ ràng."""
    if not text or len(text.strip()) < 15:
        return False
    diacritic_count = sum(1 for ch in text if ch in _VI_DIACRITICS)
    if diacritic_count >= 5:
        return True
    lower = f" {text.lower()} "
    markers = (" bạn ", " với ", " cùng ", " phối ", " màu ", " giá ", " sản phẩm ", " hợp ")
    return sum(1 for m in markers if m in lower) >= 2


def has_prompt_leak(text: str) -> bool:
    if not text:
        return False
    return any(rx.search(text) for rx in _PROMPT_LEAK_PATTERNS)


def has_repetition_loop(text: str) -> bool:
    """Phát hiện lặp cụm từ hoặc câu bất thường (model decode loop)."""
    if not text:
        return False
    # Lặp cùng 1 cụm 4+ từ liên tiếp hoặc xuất hiện >= 4 lần
    words = re.findall(r"\w+", text.lower())
    if len(words) < 12:
        return False
    ngram_counts: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - 3):
        ng = tuple(words[i : i + 4])
        ngram_counts[ng] = ngram_counts.get(ng, 0) + 1
        if ngram_counts[ng] >= 4:
            return True
    return False


def evaluate_prose(text: str) -> dict[str, object]:
    cleaned = (text or "").strip()
    issues: list[str] = []
    if len(cleaned) < 20:
        issues.append("too_short")
    if len(cleaned) > 900:
        issues.append("too_long")
    if not looks_vietnamese(cleaned):
        issues.append("not_vietnamese")
    if has_prompt_leak(cleaned):
        issues.append("prompt_leak")
    if has_repetition_loop(cleaned):
        issues.append("repetition_loop")
    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "charLength": len(cleaned),
    }
