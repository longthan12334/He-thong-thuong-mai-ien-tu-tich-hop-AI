"""
Bộ ghép bộ sưu tập thác nước 3 tầng, lý do gợi ý ngắn và đổi 1 món (dùng chung cho API & Test Lab).
- Không phụ thuộc Gradio -> nhẹ, import tức thì (< 5 ms).
- Tầng 1: Cùng hãng + cùng giới tính + cùng mẫu/dòng -> ưu tiên CÙNG MÀU, đa dạng loại,
          loại trùng biến thể nhìn giống nhau, hiển thị đủ tối đa 6 món (có nút Xem thêm nếu > 6).
- Tầng 2: Cùng hãng + cùng giới tính + khác loại -> 3 món.
- Tầng 3: Phối chéo hãng theo hợp tông màu + formality + tầm giá + StyleProfile -> 3 món.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from core.catalog_tools import CATEGORIES, CatalogItem, CatalogToolbox
from core.style_profile import (
    StyleProfile,
    compute_profile_score_boost,
    effective_gender,
    estimate_vn_size,
)
from retrieval.hybrid_rrf import HybridCatalogRetriever

NEUTRAL_COLORS = {"black", "white", "gray", "beige", "brown", "navy", "metallic"}
COLOR_FAMILIES: list[tuple[str, tuple[str, ...]]] = [
    ("black", ("black", "noir", "đen", "charcoal")),
    ("white", ("white", "off-white", "ivory", "cream", "trắng", "kem")),
    ("gray", ("gray", "grey", "xám", "slate")),
    ("beige", ("beige", "khaki", "taupe", "sand", "tan", "camel", "be")),
    ("brown", ("brown", "chocolate", "coffee", "burgundy", "nâu")),
    ("navy", ("navy", "indigo")),
    ("blue", ("blue", "xanh dương", "denim")),
    ("green", ("green", "olive", "sage", "xanh rêu", "xanh lá")),
    ("red", ("red", "crimson", "đỏ")),
    ("pink", ("pink", "rose", "blush", "hồng")),
    ("yellow", ("yellow", "mustard", "vàng")),
    ("orange", ("orange", "cam", "rust")),
    ("purple", ("purple", "lavender", "violet", "tím")),
    ("metallic", ("gold", "silver", "bronze", "bạc", "vàng kim")),
]
CLASHING_ACCENTS = {("red", "green"), ("orange", "purple"), ("yellow", "purple"), ("pink", "orange")}

COLOR_VI_LABELS: dict[str, str] = {
    "black": "đen",
    "white": "trắng",
    "gray": "xám",
    "beige": "be",
    "brown": "nâu",
    "navy": "navy",
    "blue": "xanh",
    "green": "xanh rêu",
    "red": "đỏ",
    "pink": "hồng",
    "yellow": "vàng",
    "orange": "cam",
    "purple": "tím",
    "metallic": "ánh kim",
}

SERIES_FALLBACK_STOP = {
    "black", "white", "off", "gray", "grey", "blue", "navy", "red", "green", "brown", "beige", "khaki",
    "pink", "yellow", "purple", "orange", "gold", "silver", "tan", "cream", "ivory", "mini", "small",
    "medium", "large", "oversized", "slim", "short", "long", "cotton", "wool", "leather", "silk",
    "linen", "denim", "nylon", "knit", "mesh", "suede", "canvas", "ribbed", "cropped", "pleated",
    "shirt", "blazer", "jacket", "coat", "trousers", "pants", "jeans", "shorts", "skirt", "dress",
    "bag", "tote", "pouch", "clutch", "wallet", "belt", "scarf", "boots", "sneakers", "loafers",
    "sandals", "heels", "flats", "sunglasses", "glasses", "ring", "earrings", "necklace", "bracelet",
}


def strip_brand_title(name: str, brand: str = "") -> str:
    txt = (name or "").strip()
    if " - " in txt:
        return txt.split(" - ", 1)[1].strip()
    if brand and txt.lower().startswith(brand.lower()):
        return txt[len(brand):].lstrip(" -")
    return txt


def primary_color_family(item: Any) -> str:
    blob = " ".join(list(getattr(item, "colors", None) or []) + [getattr(item, "name", "")]).lower()
    for fam, kws in COLOR_FAMILIES:
        if any(kw in blob for kw in kws):
            return fam
    return ""


def color_harmony_score(fam_a: str, fam_b: str) -> float:
    if not fam_a or not fam_b:
        return 0.0
    if fam_a == fam_b:
        return 0.65 if fam_a in NEUTRAL_COLORS else 0.45
    if (fam_a, fam_b) in CLASHING_ACCENTS or (fam_b, fam_a) in CLASHING_ACCENTS:
        return -0.25
    if fam_a in NEUTRAL_COLORS and fam_b in NEUTRAL_COLORS:
        return 0.55
    if fam_a in NEUTRAL_COLORS or fam_b in NEUTRAL_COLORS:
        return 0.4
    return -0.05


def formality_score(f_a: int, f_b: int) -> float:
    diff = abs(int(f_a) - int(f_b))
    if diff == 0:
        return 0.6
    if diff == 1:
        return 0.35
    if diff == 2:
        return 0.0
    return -0.4


def _fallback_series_tokens(name: str, brand: str = "") -> list[str]:
    title = strip_brand_title(name, brand).lower()
    out: list[str] = []
    for raw in re.findall(r"[a-zA-Z0-9]{4,}", title):
        if raw.isdigit() or raw in SERIES_FALLBACK_STOP:
            continue
        out.append(raw)
    return list(dict.fromkeys(out))


def _garment_subgroup(name: str, eff_cat: int, brand: str = "") -> str:
    if eff_cat != 2:
        return f"cat_{eff_cat}"
    low = strip_brand_title(name, brand).lower()
    if re.search(r"\b(trousers?|pants?|jeans?|shorts?|skirts?|chinos?|slacks?)\b", low):
        return "cat_2_bottom"
    if re.search(r"\b(dress(?:es)?|minidress|gowns?|jumpsuits?)\b", low):
        return "cat_2_dress"
    return "cat_2_top"


def item_enriched_meta(retriever: HybridCatalogRetriever, item: CatalogItem, eff_cat: int) -> tuple[str, list[str], int]:
    enr = retriever.enriched.get(item.id) or {}
    sub = str(enr.get("subgroup") or _garment_subgroup(item.name, eff_cat, item.brand or ""))
    stoks = enr.get("seriesTokens")
    if not isinstance(stoks, list):
        stoks = _fallback_series_tokens(item.name, item.brand or "")
    formality = int(enr.get("formality") or 3)
    return sub, [str(t) for t in stoks], formality


def visual_family_key(name: str, eff_cat: int, brand: str = "", stoks: Optional[list[str]] = None) -> str:
    title = strip_brand_title(name, brand).lower()
    for grp, pat in (
        ("beauty_bag", r"\bbeauty\s+(bag|pouch)\b"),
        ("gloves", r"\bgloves?\b"),
        ("scarf", r"\bscarf|scarves\b"),
        ("cap_hat", r"\b(cap|hat|beanie)\b"),
        ("earring_cuff", r"\b(ear\s*cuff|earrings?)\b"),
        ("backpack", r"\b(backpack|packpack)\b"),
        ("suitcase", r"\b(suitcase|trolley|roller)\b"),
        ("tote_bag", r"\btotes?\b"),
        ("shirt", r"\bshirts?\b"),
        ("sneaker", r"\bsneakers?\b"),
        ("boots", r"\bboots?\b"),
    ):
        if re.search(pat, title):
            return grp
    toks = stoks if stoks is not None else _fallback_series_tokens(name, brand)
    if len(toks) >= 2:
        return f"m_{'_'.join(toks[:2])}"
    return ""


def build_match_reason(
    anchor: Any,
    item: Any,
    eff_cat: int,
    series_tag: str = "",
    profile: Optional[StyleProfile] = None,
) -> str:
    if series_tag:
        return f"Cùng mẫu {series_tag}"
    anchor_brand = (getattr(anchor, "brand", "") or "").lower()
    item_brand = (getattr(item, "brand", "") or "").lower()
    if anchor_brand and item_brand == anchor_brand:
        return "Cùng nhà mốt"
    est = estimate_vn_size(profile, fallback_gender=effective_gender(profile, getattr(anchor, "gender", "U")))
    if est and eff_cat == 2:
        if any((s or "").strip().lower() == est["size"].lower() for s in (getattr(item, "sizes", None) or [])):
            return f"Còn size {est['size']} · kiểu Á"
    ac = primary_color_family(anchor)
    pc = primary_color_family(item)
    if ac and pc == ac and ac in COLOR_VI_LABELS:
        return f"Hợp tông {COLOR_VI_LABELS[ac]}"
    if ac and pc and ac in NEUTRAL_COLORS and pc in NEUTRAL_COLORS:
        return "Phối màu hài hòa"
    return "Phù hợp dịp mặc"


def compute_collection_starter(
    tb: CatalogToolbox,
    retriever: HybridCatalogRetriever,
    anchor_id: int,
    profile: Optional[StyleProfile] = None,
    expand_all: bool = False,
) -> tuple[list[dict[str, Any]], str, int]:
    anchor = tb._by_id.get(anchor_id)
    if not anchor:
        return [], "Gợi ý phối cùng sản phẩm đang xem", 0
    anchor_brand = (anchor.brand or "").strip()
    anchor_brand_low = anchor_brand.lower()
    anchor_price = float(anchor.base_price or 0)
    anchor_gender = effective_gender(profile, getattr(anchor, "gender", "U"))
    anchor_eff_cat = retriever._effective_category(anchor)
    anchor_sub, anchor_stoks_list, anchor_formality = item_enriched_meta(retriever, anchor, anchor_eff_cat)
    anchor_series = set(anchor_stoks_list)
    anchor_color = primary_color_family(anchor)
    anchor_item_type = str((retriever.enriched.get(anchor.id) or {}).get("itemType") or "")
    anchor_vkey = visual_family_key(anchor.name, anchor_eff_cat, anchor_brand, anchor_stoks_list)

    p_max = profile.max_price() if profile else None
    p_min = profile.min_price() if profile else None

    series_candidates: list[tuple[float, int, str, str, str, str, Any]] = []
    other_ranked: list[tuple[float, int, str, Any]] = []
    for p in tb._items:
        if p.id == anchor.id or p.stock_quantity <= 0:
            continue
        if anchor_gender in ("M", "F") and getattr(p, "gender", "U") not in (anchor_gender, "U"):
            continue
        if p_max is not None and p.base_price > p_max:
            continue
        if p_min is not None and p.base_price < p_min:
            continue
        eff_cat = retriever._effective_category(p)
        sub, p_stoks, p_formality = item_enriched_meta(retriever, p, eff_cat)
        p_itype = str((retriever.enriched.get(p.id) or {}).get("itemType") or sub)
        p_color = primary_color_family(p)

        same_brand = bool(anchor_brand_low and (p.brand or "").lower() == anchor_brand_low)
        shared_tok = ""
        if same_brand and anchor_series:
            for tk in p_stoks:
                if tk in anchor_series:
                    shared_tok = tk
                    break

        score = (p.rating or 0.0) / 5.0
        if same_brand:
            score += 2.2
        if anchor_price > 0:
            score += max(0.0, 1.0 - abs(float(p.base_price) - anchor_price) / anchor_price)
        score += color_harmony_score(anchor_color, p_color)
        score += formality_score(anchor_formality, p_formality)
        if profile and not profile.is_empty():
            score += compute_profile_score_boost(
                item_name=p.name,
                item_cat=eff_cat,
                item_fit_tags=retriever._fit_tags(p),
                item_sizes=p.sizes,
                profile=profile,
                fallback_gender=anchor_gender,
            ) * 35.0

        if shared_tok:
            s_score = score + 6.0
            if anchor_color and p_color == anchor_color:
                s_score += 2.0
            if {anchor_sub, sub} == {"cat_2_top", "cat_2_bottom"}:
                s_score += 1.5
            p_vkey = visual_family_key(p.name, eff_cat, p.brand or "", p_stoks)
            if (p_vkey and p_vkey == anchor_vkey) or (sub == anchor_sub and p_itype == anchor_item_type):
                continue
            series_candidates.append((s_score, eff_cat, sub, p_itype, p_vkey, shared_tok, p))
        else:
            if sub == anchor_sub:
                continue
            other_ranked.append((score, eff_cat, sub, p))

    series_candidates.sort(key=lambda x: x[0], reverse=True)
    other_ranked.sort(key=lambda x: x[0], reverse=True)

    used_subs: set[str] = {anchor_sub}
    used_vkeys: set[str] = {anchor_vkey} if anchor_vkey else set()
    used_pids: set[int] = {anchor.id}
    matched_series: list[str] = []
    all_series_dtos: list[dict[str, Any]] = []
    same_brand_count = 0

    if series_candidates:
        tok_counts: dict[str, int] = {}
        for _, _, _, _, _, stk, _ in series_candidates:
            tok_counts[stk] = tok_counts.get(stk, 0) + 1
        main_tok = max(tok_counts.items(), key=lambda x: x[1])[0]
        filtered_series = [c for c in series_candidates if c[5] == main_tok]

        overflow_series: list[tuple[float, int, str, str, str, str, Any]] = []
        for row in filtered_series:
            _, eff_cat, sub, _, p_vkey, stk, p = row
            if p_vkey and p_vkey in used_vkeys:
                continue
            if sub not in used_subs:
                used_subs.add(sub)
                if p_vkey:
                    used_vkeys.add(p_vkey)
                used_pids.add(p.id)
                matched_series.append(stk)
                same_brand_count += 1
                dto = tb.to_recommended_dto(p.id)
                if dto:
                    dto["categoryId"] = eff_cat
                    dto["categoryName"] = CATEGORIES.get(eff_cat, dto.get("categoryName"))
                    dto["seriesTag"] = stk.capitalize()
                    dto["matchReason"] = build_match_reason(anchor, p, eff_cat, stk.capitalize(), profile)
                    all_series_dtos.append(dto)
            else:
                overflow_series.append(row)

        for _, eff_cat, _, _, p_vkey, stk, p in overflow_series:
            if p.id in used_pids or (p_vkey and p_vkey in used_vkeys):
                continue
            if p_vkey:
                used_vkeys.add(p_vkey)
            used_pids.add(p.id)
            matched_series.append(stk)
            same_brand_count += 1
            dto = tb.to_recommended_dto(p.id)
            if dto:
                dto["categoryId"] = eff_cat
                dto["categoryName"] = CATEGORIES.get(eff_cat, dto.get("categoryName"))
                dto["seriesTag"] = stk.capitalize()
                dto["matchReason"] = build_match_reason(anchor, p, eff_cat, stk.capitalize(), profile)
                all_series_dtos.append(dto)

    picks: list[dict[str, Any]] = []
    if all_series_dtos:
        cap = len(all_series_dtos) if expand_all else 6
        picks = all_series_dtos[:cap]
        hidden_more = max(0, len(all_series_dtos) - len(picks))
        if len(picks) < 3:
            for _, eff_cat, sub, p in other_ranked:
                if p.id in used_pids or sub in used_subs:
                    continue
                if eff_cat == 2 and anchor_eff_cat == 2:
                    continue
                used_subs.add(sub)
                used_pids.add(p.id)
                if anchor_brand_low and (p.brand or "").lower() == anchor_brand_low:
                    same_brand_count += 1
                dto = tb.to_recommended_dto(p.id)
                if dto:
                    dto["categoryId"] = eff_cat
                    dto["categoryName"] = CATEGORIES.get(eff_cat, dto.get("categoryName"))
                    dto["seriesTag"] = ""
                    dto["matchReason"] = build_match_reason(anchor, p, eff_cat, "", profile)
                    picks.append(dto)
                if len(picks) >= 3:
                    break
        s_label = matched_series[0].capitalize()
        section_label = f"Bộ sưu tập cùng mẫu {s_label} · {anchor_brand} ({len(all_series_dtos)} món phối kèm)"
        return picks, section_label, hidden_more

    for _, eff_cat, sub, p in other_ranked:
        if sub in used_subs:
            continue
        if eff_cat == 2 and anchor_eff_cat == 2:
            continue
        used_subs.add(sub)
        if anchor_brand_low and (p.brand or "").lower() == anchor_brand_low:
            same_brand_count += 1
        dto = tb.to_recommended_dto(p.id)
        if dto:
            dto["categoryId"] = eff_cat
            dto["categoryName"] = CATEGORIES.get(eff_cat, dto.get("categoryName"))
            dto["seriesTag"] = ""
            dto["matchReason"] = build_match_reason(anchor, p, eff_cat, "", profile)
            picks.append(dto)
        if len(picks) == 3:
            break

    if same_brand_count >= 2 and anchor_brand:
        section_label = f"Bộ sưu tập gợi ý · {anchor_brand}"
    else:
        section_label = "Gợi ý phối cùng sản phẩm đang xem"
    return picks, section_label, 0


def pick_replacement_item(
    tb: CatalogToolbox,
    retriever: HybridCatalogRetriever,
    anchor_id: int,
    old_pid: int,
    exclude_ids: set[int],
    profile: Optional[StyleProfile] = None,
    max_price: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    anchor = tb._by_id.get(anchor_id)
    old_item = tb._by_id.get(old_pid)
    if not anchor or not old_item:
        return None
    target_cat = retriever._effective_category(old_item)
    target_gender = effective_gender(profile, getattr(anchor, "gender", "U"))
    anchor_color = primary_color_family(anchor)
    anchor_formality = int((retriever.enriched.get(anchor.id) or {}).get("formality") or 3)
    p_max = max_price if max_price is not None else (profile.max_price() if profile else None)
    p_min = profile.min_price() if (profile and p_max is None) else None

    ranked: list[tuple[float, Any]] = []
    for p in tb._items:
        if p.id in exclude_ids or p.stock_quantity <= 0:
            continue
        if target_gender in ("M", "F") and getattr(p, "gender", "U") not in (target_gender, "U"):
            continue
        if retriever._effective_category(p) != target_cat:
            continue
        if p_max is not None and p.base_price > p_max:
            continue
        if p_min is not None and p.base_price < p_min:
            continue
        p_color = primary_color_family(p)
        p_formality = int((retriever.enriched.get(p.id) or {}).get("formality") or 3)
        score = (p.rating or 0.0) / 5.0
        if anchor.brand and (p.brand or "").lower() == anchor.brand.lower():
            score += 1.2
        score += color_harmony_score(anchor_color, p_color)
        score += formality_score(anchor_formality, p_formality)
        if anchor.base_price > 0:
            score += max(0.0, 0.8 - abs(float(p.base_price) - float(anchor.base_price)) / float(anchor.base_price))
        if profile and not profile.is_empty():
            score += compute_profile_score_boost(
                item_name=p.name,
                item_cat=target_cat,
                item_fit_tags=retriever._fit_tags(p),
                item_sizes=p.sizes,
                profile=profile,
                fallback_gender=target_gender,
            ) * 35.0
        ranked.append((score, p))

    if not ranked:
        return None
    ranked.sort(key=lambda x: x[0], reverse=True)
    chosen = ranked[0][1]
    dto = tb.to_recommended_dto(chosen.id)
    if not dto:
        return None
    dto["categoryId"] = target_cat
    dto["categoryName"] = CATEGORIES.get(target_cat, dto.get("categoryName"))
    dto["matchReason"] = build_match_reason(anchor, chosen, target_cat, "", profile)
    return dto
