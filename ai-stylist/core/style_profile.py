"""
Hồ sơ cơ thể & phong cách tùy chọn (StyleProfile) cho Aethelgard AI Stylist.
- Hoàn toàn KHÔNG bắt buộc: khi bỏ trống, toàn bộ hệ thống chạy y hệt mặc định.
- Tính size tham khảo theo chuẩn Á / Việt Nam (S, M, L, XL) — chỉ áp dụng cho nhóm
  cần phom dáng (Category 2: áo khoác, blazer, sơ mi, quần, váy).
- Không ép lọc chiều cao/cân nặng lên phụ kiện One Size (túi, kính, trang sức).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

STYLE_OPTIONS: dict[str, tuple[str, list[str]]] = {
    "minimal": ("Tối giản", ["minimal", "clean", "solid", "monochrome", "basic", "classic", "structured", "cotton", "wool"]),
    "office": ("Công sở", ["blazer", "shirt", "trouser", "tailored", "pleated", "loaf", "derby", "oxford", "monk", "briefcase", "structured", "leather"]),
    "street": ("Đường phố", ["sneaker", "hoodie", "cargo", "baggy", "oversized", "denim", "graphic", "cap", "backpack", "sweatshirt"]),
    "classic": ("Cổ điển", ["trench", "wool", "cashmere", "polo", "cardigan", "loafer", "belt", "scarf", "check", "plaid", "herringbone"]),
    "evening": ("Tiệc tối", ["dress", "gown", "heel", "clutch", "satin", "silk", "velvet", "pearl", "crystal", "embroidered", "gold", "silver"]),
}

FIT_OPTIONS: dict[str, str] = {
    "slim": "Ôm gọn",
    "regular": "Vừa vặn",
    "relaxed": "Rộng thoải mái",
}

BUDGET_TIERS: dict[str, tuple[str, Optional[float]]] = {
    "": ("Không giới hạn", None),
    "under10": ("Dưới 10tr", 10_000_000.0),
    "10to25": ("10–25tr", 25_000_000.0),
    "over25": ("Trên 25tr", None),
}

SIZE_ORDER = ("S", "M", "L", "XL")


@dataclass
class StyleProfile:
    """Thông số tùy chọn do người dùng tự nhập (có thể bỏ trống toàn bộ hoặc nhập 1 phần)."""

    gender: str = ""  # "", "M", "F"
    height_cm: Optional[int] = None
    weight_kg: Optional[int] = None
    fit_pref: str = ""  # "", "slim", "regular", "relaxed"
    styles: list[str] = field(default_factory=list)
    budget_tier: str = ""  # "", "under10", "10to25", "over25"

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "StyleProfile":
        if not data or not isinstance(data, dict):
            return cls()
        g = str(data.get("gender") or "").upper().strip()
        if g not in ("M", "F"):
            g = ""
        h = _parse_int_range(data.get("height_cm"), 130, 215)
        w = _parse_int_range(data.get("weight_kg"), 30, 160)
        fit = str(data.get("fit_pref") or "").lower().strip()
        if fit not in FIT_OPTIONS:
            fit = ""
        raw_styles = data.get("styles") or []
        styles = [str(s).strip() for s in raw_styles if str(s).strip() in STYLE_OPTIONS]
        bt = str(data.get("budget_tier") or "").strip()
        if bt not in BUDGET_TIERS:
            bt = ""
        return cls(
            gender=g,
            height_cm=h,
            weight_kg=w,
            fit_pref=fit,
            styles=list(dict.fromkeys(styles)),
            budget_tier=bt,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "gender": self.gender,
            "height_cm": self.height_cm,
            "weight_kg": self.weight_kg,
            "fit_pref": self.fit_pref,
            "styles": list(self.styles),
            "budget_tier": self.budget_tier,
        }

    def is_empty(self) -> bool:
        return not any([self.gender, self.height_cm, self.weight_kg, self.fit_pref, self.styles, self.budget_tier])

    def has_body_metrics(self) -> bool:
        return self.height_cm is not None or self.weight_kg is not None

    def max_price(self) -> Optional[float]:
        return BUDGET_TIERS.get(self.budget_tier, ("", None))[1]

    def min_price(self) -> Optional[float]:
        return 25_000_000.0 if self.budget_tier == "over25" else None


def _parse_int_range(val: Any, lo: int, hi: int) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        num = int(round(float(str(val).strip().replace(",", "."))))
    except (ValueError, TypeError):
        return None
    if num < lo or num > hi:
        return None
    return num


def effective_gender(profile: Optional[StyleProfile], anchor_gender: Optional[str]) -> Optional[str]:
    """Ưu tiên giới tính khách chủ động chọn; nếu bỏ trống thì dùng giới tính SP đang xem."""
    if profile and profile.gender in ("M", "F"):
        return profile.gender
    ag = (anchor_gender or "").upper().strip()
    return ag if ag in ("M", "F") else None


def estimate_vn_size(profile: Optional[StyleProfile], fallback_gender: Optional[str] = None) -> Optional[dict[str, Any]]:
    """
    Ước lượng size quần áo chuẩn Á / Việt Nam (S, M, L, XL) — chỉ mang tính THAM KHẢO.
    Trả về None nếu người dùng chưa nhập chiều cao hoặc cân nặng.
    """
    if not profile or (profile.height_cm is None and profile.weight_kg is None):
        return None

    g = effective_gender(profile, fallback_gender) or "F"
    h = profile.height_cm
    w = profile.weight_kg

    # Tính điểm kích cỡ theo chuẩn Á / Việt Nam (0=S, 1=M, 2=L, 3=XL)
    if g == "M":
        h_idx = 0 if (h is not None and h < 167) else 1 if (h is not None and h < 173) else 2 if (h is not None and h < 179) else 3
        w_idx = 0 if (w is not None and w < 58) else 1 if (w is not None and w < 67) else 2 if (w is not None and w < 76) else 3
        petite = h is not None and h < 168
        tall = h is not None and h >= 178
    else:
        h_idx = 0 if (h is not None and h < 156) else 1 if (h is not None and h < 162) else 2 if (h is not None and h < 168) else 3
        w_idx = 0 if (w is not None and w < 48) else 1 if (w is not None and w < 55) else 2 if (w is not None and w < 62) else 3
        petite = h is not None and h < 160
        tall = h is not None and h >= 169

    if h is not None and w is not None:
        # Cân nặng chi phối nhỉnh hơn khi chọn size áo khoác/quần chuẩn Á
        idx = int(round(0.4 * h_idx + 0.6 * w_idx))
        bmi = w / ((h / 100.0) ** 2)
    elif w is not None:
        idx = w_idx
        bmi = None
    else:
        idx = h_idx
        bmi = None

    # Điều chỉnh nhẹ theo gu mặc ôm gọn / rộng thoải mái
    if profile.fit_pref == "relaxed" and idx < 3:
        idx += 1
    elif profile.fit_pref == "slim" and idx > 0 and (bmi is None or bmi < 24.5):
        idx -= 1

    size = SIZE_ORDER[max(0, min(3, idx))]

    if bmi is not None and bmi >= 24.0:
        build_tag = "fuller"
        build_note = "ưu tiên phom đứng dáng, gọn vai"
    elif petite:
        build_tag = "petite"
        build_note = "ưu tiên phom gọn, tôn chiều cao"
    elif tall and (bmi is None or bmi < 21.0):
        build_tag = "tall_slim"
        build_note = "hợp dáng dài, layering hoặc phom rộng"
    else:
        build_tag = "regular"
        build_note = "dễ phối nhiều phom dáng"

    return {
        "size": size,
        "build_tag": build_tag,
        "build_note": build_note,
        "bmi": round(bmi, 1) if bmi is not None else None,
        "label": f"Size {size} (tham khảo · kiểu Á)",
    }


def compute_profile_score_boost(
    item_name: str,
    item_cat: int,
    item_fit_tags: list[str],
    item_sizes: list[str],
    profile: Optional[StyleProfile],
    fallback_gender: Optional[str] = None,
) -> float:
    """
    Điểm cộng/trừ MỀM (soft re-rank) theo hồ sơ khách hàng:
    - Cat 2 (Trang phục): áp dụng đầy đủ size tồn kho + độ ôm + tỷ lệ chiều cao/cân nặng + phong cách.
    - Cat 3 (Túi xách): áp dụng nhẹ tỷ lệ túi (người nhỏ ưu tiên túi mini/small) + phong cách.
    - Cat 1 (Giày) & Cat 4/5/6 (Kính/Phụ kiện/Trang sức One Size): KHÔNG ép chiều cao/cân nặng, chỉ ưu tiên phong cách.
    """
    if not profile or profile.is_empty():
        return 0.0

    boost = 0.0
    name_low = (item_name or "").lower()
    tags = set(item_fit_tags or [])

    # 1. Cộng điểm phong cách cho TẤT CẢ danh mục
    for st_key in profile.styles:
        entry = STYLE_OPTIONS.get(st_key)
        if not entry:
            continue
        kws = entry[1]
        hits = sum(1 for kw in kws if kw in name_low or kw in tags)
        if hits > 0:
            boost += 0.014 * min(hits, 3)

    # 2. Tỷ lệ & size chỉ áp dụng sâu cho nhóm cần phom dáng (Cat 2)
    est = estimate_vn_size(profile, fallback_gender=fallback_gender)
    if item_cat == 2:
        if est:
            want_sz = est["size"].lower()
            if any((s or "").strip().lower() == want_sz for s in (item_sizes or [])):
                boost += 0.018

            btag = est["build_tag"]
            if btag == "petite":
                if tags & {"cropped", "tailored", "slim", "high_waist"}:
                    boost += 0.02
                if tags & {"oversized", "long"}:
                    boost -= 0.015
            elif btag == "tall_slim":
                if tags & {"oversized", "relaxed", "long"}:
                    boost += 0.018
            elif btag == "fuller":
                if tags & {"tailored", "relaxed"}:
                    boost += 0.018
                if tags & {"cropped", "slim"}:
                    boost -= 0.015

        # Gu độ ôm khách chủ động chọn
        if profile.fit_pref == "slim":
            if tags & {"slim", "tailored"}:
                boost += 0.022
            if "oversized" in tags:
                boost -= 0.015
        elif profile.fit_pref == "relaxed":
            if tags & {"oversized", "relaxed"}:
                boost += 0.022
            if "slim" in tags:
                boost -= 0.01
        elif profile.fit_pref == "regular":
            if "tailored" in tags:
                boost += 0.01

    # 3. Túi xách (Cat 3): gợi ý tỷ lệ nhẹ theo vóc dáng, KHÔNG lọc cứng
    elif item_cat == 3 and est:
        if est["build_tag"] == "petite":
            if "mini_bag" in tags:
                boost += 0.012
            elif "large_bag" in tags:
                boost -= 0.008
        elif est["build_tag"] == "tall_slim":
            if "large_bag" in tags:
                boost += 0.008

    # 4. Giày (Cat 1): nếu khách dáng nhỏ thích tôn dáng -> cộng nhẹ platform/heel
    elif item_cat == 1 and est and est["build_tag"] == "petite":
        if tags & {"platform", "heel"}:
            boost += 0.01

    return round(boost, 5)


def profile_badge_label(profile: Optional[StyleProfile]) -> str:
    """Nhãn ngắn gọn hiển thị trên nút 'Cho tôi hiểu bạn hơn' sau khi khách đã lưu."""
    if not profile or profile.is_empty():
        return "Cho tôi hiểu bạn hơn"
    parts: list[str] = []
    if profile.gender == "F":
        parts.append("Nữ")
    elif profile.gender == "M":
        parts.append("Nam")
    if profile.height_cm:
        h = profile.height_cm
        parts.append(f"{h // 100}m{h % 100:02d}" if h >= 100 else f"{h}cm")
    if profile.weight_kg:
        parts.append(f"{profile.weight_kg}kg")
    if profile.styles:
        parts.append(STYLE_OPTIONS[profile.styles[0]][0])
    elif profile.fit_pref:
        parts.append(FIT_OPTIONS[profile.fit_pref])
    elif profile.budget_tier:
        parts.append(BUDGET_TIERS[profile.budget_tier][0])
    return " · ".join(parts[:4]) if parts else "Hồ sơ của bạn"


def profile_prompt_context(profile: Optional[StyleProfile], fallback_gender: Optional[str] = None) -> dict[str, Any]:
    """Tạo dict gọn để đưa vào constraints cho LLM / fallback (rỗng nếu khách chưa nhập gì)."""
    if not profile or profile.is_empty():
        return {}
    out: dict[str, Any] = {}
    eff_g = effective_gender(profile, fallback_gender)
    if profile.gender in ("M", "F"):
        out["gender"] = "Nữ" if profile.gender == "F" else "Nam"
    if profile.height_cm:
        out["height_cm"] = profile.height_cm
    if profile.weight_kg:
        out["weight_kg"] = profile.weight_kg
    est = estimate_vn_size(profile, fallback_gender=eff_g)
    if est:
        out["suggested_size_vn"] = est["size"]
        out["fit_guidance"] = est["build_note"]
    if profile.fit_pref:
        out["fit_pref"] = FIT_OPTIONS[profile.fit_pref]
    if profile.styles:
        out["styles"] = [STYLE_OPTIONS[s][0] for s in profile.styles]
    mp = profile.max_price()
    if mp is not None:
        out["max_price"] = int(mp)
    elif profile.budget_tier == "over25":
        out["min_price"] = 25_000_000
    return out


def format_profile_advice_hint(
    profile: Optional[StyleProfile],
    picks: list[dict[str, Any]],
    fallback_gender: Optional[str] = None,
) -> str:
    """Câu nhắc size tham khảo ngắn gọn, CHỈ hiện khi có gợi ý trang phục (Cat 2)."""
    if not profile or not profile.has_body_metrics():
        return ""
    has_garment = any(int(p.get("categoryId") or 0) == 2 for p in picks)
    if not has_garment:
        return ""
    est = estimate_vn_size(profile, fallback_gender=fallback_gender)
    if not est:
        return ""
    return f" Với vóc dáng bạn nhập, mình gợi ý size {est['size']} (tham khảo · kiểu Á) và {est['build_note']} cho phần trang phục."
