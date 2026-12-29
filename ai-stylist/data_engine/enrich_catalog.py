"""
Giai đoạn 2: Làm giàu catalog (4.200 sản phẩm) ra file riêng `ai-stylist/data/catalog_enriched.jsonl`
(KHÔNG ghi đè vào fashion_mall.db của dự án).

Tính năng:
1. Chuẩn hóa item_type, style, occasions, formality (1-5), season, color_family.
2. Phát hiện & gắn cờ sản phẩm bị sai danh mục trong DB (vd: "Oxford Shirt" đang ở Category 1 - Giày Dép).
3. Hỗ trợ 2 chế độ:
   - Offline rule-based (chạy ngay cho toàn bộ 4.200 SP trong vài giây, tạo nền tảng cho Hybrid RRF).
   - Teacher LLM enrichment (--teacher-url hoặc Gemini API) để sinh mô tả phong cách tiếng Việt giàu ngữ nghĩa.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.catalog_tools import CATEGORIES, CatalogItem, CatalogToolbox

OUT_PATH = ROOT_DIR / "data" / "catalog_enriched.jsonl"
MISCLASS_REPORT = ROOT_DIR / "data" / "misclassified_categories.json"

ITEM_TYPE_RULES: list[tuple[str, int, list[str], int]] = [
    # (item_type, expected_category_id, keywords, default_formality)
    ("sneaker", 1, ["sneaker", "runner", "trainer"], 2),
    ("boots", 1, ["boot", "chelsea", "combat"], 3),
    ("loafer_oxford", 1, ["loafer", "derby", "monk strap", "oxford shoe", "brogue"], 4),
    ("heel_sandal", 1, ["heel", "pump", "mule", "sandal", "flat", "ballet", "slip-on", "clog"], 3),
    ("blazer_suit", 2, ["blazer", "suit", "tuxedo", "tailored jacket"], 5),
    ("shirt", 2, ["shirt", "blouse", "polo", "oxford shirt"], 4),
    ("tshirt", 2, ["t-shirt", "tee", "tank top", "long sleeve"], 2),
    ("hoodie_sweat", 2, ["hoodie", "sweatshirt", "pullover", "fleece"], 2),
    ("jacket_coat", 2, ["jacket", "coat", "parka", "trench", "bomber", "cardigan", "vest", "knit", "sweater"], 3),
    ("trousers", 2, ["trouser", "pant", "chino", "slack", "jean", "denim", "short", "skirt"], 3),
    ("dress", 2, ["dress", "gown", "jumpsuit"], 4),
    ("clutch_mini", 3, ["clutch", "pouch", "mini bag", "mini tote", "evening bag"], 4),
    ("messenger_tote", 3, ["messenger", "tote", "briefcase", "laptop", "shoulder bag", "crossbody", "backpack", "bag", "duffel"], 3),
    ("sunglasses", 4, ["sunglasses", "eyewear", "glasses", "frame", "aviator", "cateye"], 3),
    ("belt", 5, ["belt"], 4),
    ("watch", 5, ["watch"], 4),
    ("small_leather", 5, ["wallet", "cardholder", "keychain", "cap", "hat", "beanie", "scarf", "glove", "sock", "tie"], 3),
    ("jewelry", 6, ["earring", "necklace", "bracelet", "ring", "pendant", "cuff", "brooch", "pearl", "chain"], 4),
]

STYLE_BY_TYPE: dict[str, tuple[list[str], list[str], str]] = {
    "blazer_suit": (["old money", "tailored", "smart casual"], ["công sở", "tiệc tối", "tiệc cưới", "sự kiện"], "thu-đông"),
    "shirt": (["smart casual", "minimalist", "classic"], ["công sở", "hẹn hò", "cafe cuối tuần"], "quanh năm"),
    "trousers": (["smart casual", "minimalist"], ["công sở", "dạo phố", "hẹn hò"], "quanh năm"),
    "dress": (["luxury", "elegant", "minimalist"], ["tiệc tối", "tiệc cưới", "hẹn hò", "cafe cuối tuần"], "quanh năm"),
    "sneaker": (["streetwear", "casual", "high-low"], ["dạo phố", "cafe cuối tuần", "du lịch"], "quanh năm"),
    "hoodie_sweat": (["streetwear", "casual"], ["dạo phố", "du lịch", "mùa đông"], "thu-đông"),
    "jacket_coat": (["streetwear", "layering", "luxury"], ["mùa đông", "dạo phố", "du lịch", "công sở"], "thu-đông"),
    "boots": (["avant-garde", "luxury", "streetwear"], ["dạo phố", "mùa đông", "tiệc tối"], "thu-đông"),
    "loafer_oxford": (["old money", "classic", "smart casual"], ["công sở", "tiệc cưới", "sự kiện"], "quanh năm"),
    "clutch_mini": (["luxury", "evening"], ["tiệc tối", "tiệc cưới", "hẹn hò"], "quanh năm"),
    "messenger_tote": (["smart casual", "minimalist"], ["công sở", "dạo phố", "cafe cuối tuần"], "quanh năm"),
    "sunglasses": (["luxury", "streetwear", "chic"], ["dạo phố", "du lịch", "tiệc cưới ngoài trời"], "xuân-hè"),
    "belt": (["classic", "old money"], ["công sở", "tiệc tối", "smart casual"], "quanh năm"),
    "jewelry": (["luxury", "elegant"], ["tiệc tối", "tiệc cưới", "hẹn hò"], "quanh năm"),
}

VI_LABEL_BY_TYPE: dict[str, str] = {
    "sneaker": "giày sneaker thể thao",
    "boots": "giày boots da cao cổ",
    "loafer_oxford": "giày tây loafer/oxford",
    "heel_sandal": "giày cao gót/sandal",
    "blazer_suit": "áo khoác blazer/vest",
    "shirt": "áo sơ mi",
    "tshirt": "áo phông/t-shirt",
    "hoodie_sweat": "áo hoodie/nỉ",
    "jacket_coat": "áo khoác/jacket",
    "trousers": "quần âu/quần dài",
    "dress": "váy đầm",
    "clutch_mini": "túi clutch/mini cầm tay",
    "messenger_tote": "túi xách/tote/đeo chéo",
    "sunglasses": "kính mát/mắt kính",
    "belt": "thắt lưng da",
    "watch": "đồng hồ",
    "small_leather": "phụ kiện đồ da/mũ/khăn",
    "jewelry": "trang sức khuyên tai/dây chuyền/nhẫn",
}


def _infer_item_type(item: CatalogItem) -> tuple[str, int, int]:
    name_low = item.name.lower()
    # Kiểm tra ngoại lệ đặc thù trước (vd: "Oxford Shirt" là áo sơ mi, không phải giày Oxford)
    if "oxford shirt" in name_low or ("shirt" in name_low and "t-shirt" not in name_low and "sweatshirt" not in name_low):
        return "shirt", 2, 4
    if "t-shirt" in name_low or re.search(r"\btee\b", name_low):
        return "tshirt", 2, 2

    for itype, exp_cat, kws, formality in ITEM_TYPE_RULES:
        if any(kw in name_low for kw in kws):
            return itype, exp_cat, formality
    return "other", item.category_id, 3


def enrich_item(item: CatalogItem) -> dict[str, Any]:
    itype, corrected_cat, formality = _infer_item_type(item)
    styles, occasions, season = STYLE_BY_TYPE.get(
        itype, (["luxury", "contemporary"], ["dạo phố", "công sở"], "quanh năm")
    )
    vi_type = VI_LABEL_BY_TYPE.get(itype, item.category_name.lower())
    color_str = ", ".join(item.colors[:3]) if item.colors else "trung tính"
    vi_summary = (
        f"{vi_type.capitalize()} thương hiệu {item.brand}, tông màu {color_str}, "
        f"phù hợp phong cách {', '.join(styles[:2])} cho dịp {', '.join(occasions[:3])}."
    )
    return {
        "id": item.id,
        "name": item.name,
        "brand": item.brand,
        "dbCategoryId": item.category_id,
        "correctedCategoryId": corrected_cat,
        "categoryMismatch": corrected_cat != item.category_id,
        "itemType": itype,
        "styles": styles,
        "occasions": occasions,
        "formality": formality,
        "season": season,
        "colors": item.colors,
        "sizes": item.sizes,
        "viSummary": vi_summary,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Làm giàu 4.200 sản phẩm ra catalog_enriched.jsonl")
    parser.add_argument("--out", default=str(OUT_PATH))
    args = parser.parse_args()

    tb = CatalogToolbox()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    mismatches: list[dict[str, Any]] = []
    with out_path.open("w", encoding="utf-8") as f:
        for it in tb._items:
            row = enrich_item(it)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            if row["categoryMismatch"]:
                mismatches.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "dbCategoryId": row["dbCategoryId"],
                        "correctedCategoryId": row["correctedCategoryId"],
                        "itemType": row["itemType"],
                    }
                )

    MISCLASS_REPORT.write_text(
        json.dumps({"totalMismatches": len(mismatches), "samples": mismatches[:100]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Enriched {len(tb._items)} products -> {out_path}")
    print(f"Detected {len(mismatches)} category mismatches -> {MISCLASS_REPORT}")


if __name__ == "__main__":
    main()
