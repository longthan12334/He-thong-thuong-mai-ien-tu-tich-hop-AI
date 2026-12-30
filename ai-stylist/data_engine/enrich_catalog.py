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
    # (item_type, expected_category_id, word-boundary regex keywords, default_formality)
    # Ưu tiên danh từ chính (head noun) & tránh va chạm substring (vd: Panthère≠pant, Suitcase≠suit, Coated≠coat, Canotiers≠tie)
    ("sunglasses", 4, [r"\bsunglasses\b", r"\beyewear\b", r"\bglasses\b", r"\baviator\b", r"\bcateye\b", r"\bcat-eye\b", r"\boptical\b", r"\bgoggles\b"], 3),
    ("jewelry", 6, [r"\bearrings?\b", r"\bnecklaces?\b", r"\bbracelets?\b", r"\bchokers?\b", r"\bpendants?\b", r"\bbrooch(?:es)?\b", r"\bear cuff\b", r"\brings?\b"], 4),
    ("watch", 5, [r"\bwatch(?:es)?\b"], 4),
    ("belt", 5, [r"\bbelts?\b"], 4),
    ("small_leather", 5, [
        r"\bcard\s*holders?\b", r"\bwallets?\b", r"\bkeychains?\b", r"\bkeyrings?\b",
        r"\bpassport\b", r"\bphone\s*case\b", r"\bsuitcases?\b", r"\bluggage\b",
        r"\bbeanies?\b", r"\bcaps?\b", r"\bhats?\b", r"\bscarf\b", r"\bscarves\b",
        r"\bgloves?\b", r"\bsocks?\b", r"\bneck\s*warmer\b", r"\btie\b", r"\bties\b",
    ], 3),
    ("clutch_mini", 3, [r"\bclutch(?:es)?\b", r"\bpouch(?:es)?\b", r"\bmini\s+bags?\b", r"\bmini\s+totes?\b", r"\bevening\s+bags?\b", r"\bframe\s+purses?\b", r"\bpurses?\b"], 4),
    ("messenger_tote", 3, [r"\bmessenger\b", r"\btotes?\b", r"\bbriefcases?\b", r"\bsatchels?\b", r"\bbackpacks?\b", r"\bpackpacks?\b", r"\bduffel\b", r"\bduffle\b", r"\bcrossbody\b", r"\bshoulder\s+bags?\b", r"\bbags?\b"], 3),
    ("sneaker", 1, [r"\bsneakers?\b", r"\brunners?\b", r"\btrainers?\b"], 2),
    ("boots", 1, [r"\bboots?\b", r"\bchelsea\s+boots?\b", r"\bcombat\s+boots?\b"], 3),
    ("loafer_oxford", 1, [r"\bloafers?\b", r"\bderby\b", r"\bderbies\b", r"\bmonk\s*straps?\b", r"\boxford\s+shoes?\b", r"\bbrogues?\b", r"\bboat\s+shoes?\b"], 4),
    ("heel_sandal", 1, [r"\bheels?\b", r"\bpumps?\b", r"\bmules?\b", r"\bsandals?\b", r"\bballerina\b", r"\bballet\s+flats?\b", r"\bslip-on\s+flats?\b", r"\bmary\s+janes?\b", r"\bflat\s+shoes?\b", r"\bclogs?\b", r"\bslippers?\b", r"\bslides?\b", r"\bespadrilles?\b", r"\bshoes?\b"], 3),
    ("dress", 2, [r"\bminidress\b", r"\bdress(?:es)?\b", r"\bgowns?\b", r"\bjumpsuits?\b"], 4),
    ("blazer_suit", 2, [r"\bblazers?\b", r"\btuxedos?\b", r"\btailored\s+jackets?\b", r"\bsuit\s+jackets?\b", r"\bsuits?\b"], 5),
    ("shirt", 2, [r"\boxford\s+shirts?\b", r"\bshirts?\b", r"\bblouses?\b", r"\bpolos?\b"], 4),
    ("tshirt", 2, [r"\bt-shirts?\b", r"\btees?\b", r"\btank\s+tops?\b", r"\b(?<!high[- ])(?<!low[- ])(?<!mid[- ])tops?\b(?!\s+handle)", r"\bhenleys?\b", r"\blong\s+sleeves?\b"], 2),
    ("hoodie_sweat", 2, [r"\bhoodies?\b", r"\bsweatshirts?\b", r"\bpullovers?\b", r"\bfleece\b"], 2),
    ("trousers", 2, [r"\btrousers?\b", r"\bpants?\b", r"\bchinos?\b", r"\bslacks?\b", r"\bjeans?\b", r"\bshorts?\b", r"\bskirts?\b"], 3),
    ("jacket_coat", 2, [r"\bjackets?\b", r"\bcoats?\b", r"\bparkas?\b", r"\btrench\b", r"\bbombers?\b", r"\bcardigans?\b", r"\bvests?\b", r"\bturtlenecks?\b", r"\bsweaters?\b", r"\bknits?\b"], 3),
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


_COMPILED_RULES: list[tuple[str, int, list[re.Pattern[str]], int]] = [
    (itype, exp_cat, [re.compile(pat, re.IGNORECASE) for pat in pats], formality)
    for itype, exp_cat, pats, formality in ITEM_TYPE_RULES
]


def _product_title_without_brand(item: CatalogItem) -> str:
    """Tách bỏ phần thương hiệu trước ' - ' để tránh 'Jean Paul Gaultier' -> jeans, 'Polo Ralph Lauren' -> polo."""
    name = (item.name or "").strip()
    if " - " in name:
        return name.split(" - ", 1)[1].strip()
    if item.brand and name.lower().startswith(item.brand.lower()):
        return name[len(item.brand):].lstrip(" -")
    return name


def _infer_item_type(item: CatalogItem) -> tuple[str, int, int]:
    title_low = _product_title_without_brand(item).lower()
    # Ngoại lệ kết hợp đặc thù
    if re.search(r"\bsuit\s+trousers?\b", title_low):
        return "trousers", 2, 4
    if re.search(r"\bshirt\s+dress\b", title_low):
        return "dress", 2, 4
    if re.search(r"\boxford\s+shirt\b", title_low):
        return "shirt", 2, 4
    if re.search(r"\bbelt\s+bags?\b", title_low):
        return "messenger_tote", 3, 2

    # Trong tên SP tiếng Anh, DANH TỪ CHÍNH (head noun) nằm ở phía cuối cụm
    # (vd: "Sock Boots" -> Boots, "Ring Sneakers" -> Sneakers, "Scarf Bag" -> Bag, "Belt Loop Jeans" -> Jeans)
    best: tuple[int, int, str, int, int] | None = None
    for rule_idx, (itype, exp_cat, rx_list, formality) in enumerate(_COMPILED_RULES):
        for rx in rx_list:
            for m in rx.finditer(title_low):
                cand = (m.end(), -rule_idx, itype, exp_cat, formality)
                if best is None or cand > best:
                    best = cand
    if best is not None:
        _, _, itype, exp_cat, formality = best
        return itype, exp_cat, formality
    return "other", item.category_id, 3


FIT_TAG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("oversized", re.compile(r"\b(oversized?|boxy|loose|baggy|wide[- ]leg)\b", re.I)),
    ("relaxed", re.compile(r"\b(relaxed|slouchy|easy\s+fit|flowy|draped)\b", re.I)),
    ("slim", re.compile(r"\b(slim|skinny|fitted|bodycon|tight)\b", re.I)),
    ("tailored", re.compile(r"\b(tailored|structured|double[- ]breasted|blazer|suit|pleated)\b", re.I)),
    ("cropped", re.compile(r"\b(cropped|crop|short)\b", re.I)),
    ("long", re.compile(r"\b(long|maxi|overcoat|trench)\b", re.I)),
    ("high_waist", re.compile(r"\b(high[- ]waist(?:ed)?|high[- ]rise)\b", re.I)),
    ("mini_bag", re.compile(r"\b(mini|small|micro|clutch|pouch)\b", re.I)),
    ("large_bag", re.compile(r"\b(large|oversized|xl|duffel|duffle|weekender|tote)\b", re.I)),
    ("platform", re.compile(r"\b(platform|chunky|wedge)\b", re.I)),
    ("heel", re.compile(r"\b(heels?|stiletto|pump|kitten)\b", re.I)),
    ("flat", re.compile(r"\b(flats?|ballerina|loafer|slip-on)\b", re.I)),
]


SERIES_STOP_WORDS = {
    # Màu sắc & sắc độ
    "black", "white", "off", "gray", "grey", "blue", "navy", "red", "green", "brown", "beige", "khaki",
    "pink", "yellow", "purple", "orange", "gold", "silver", "tan", "cream", "ivory", "burgundy", "taupe",
    "indigo", "olive", "camel", "charcoal", "multicolor", "multi", "color", "colors", "tone", "tones",
    "dark", "light", "pale", "deep", "washed", "faded", "matte", "gloss", "shiny", "metallic",
    # Kích cỡ & phom dáng
    "mini", "small", "medium", "large", "micro", "oversized", "oversize", "slim", "skinny", "short", "long",
    "high", "low", "mid", "crop", "cropped", "maxi", "midi", "wide", "straight", "loose", "baggy", "boxy",
    "relaxed", "tailored", "fitted", "structured", "double", "single", "heavy", "heavyweight", "lightweight",
    "fine", "thick", "thin", "plus", "size", "regular", "classic", "standard", "tall", "petite",
    # Chất liệu & xử lý bề mặt
    "cotton", "wool", "leather", "silk", "linen", "denim", "nylon", "knit", "knitted", "mesh", "suede",
    "canvas", "rib", "ribbed", "faux", "vegan", "pebbled", "grained", "smooth", "brushed", "dyed", "garment",
    "merino", "cashmere", "mohair", "alpaca", "poplin", "twill", "jersey", "fleece", "satin", "velvet",
    "lace", "shearling", "fur", "rubber", "metal", "brass", "sterling", "crystal", "pearl", "shell",
    "coated", "coating", "woven", "embossed", "engraved", "printed", "print", "textured", "wrinkled",
    "pleated", "quilted", "padded", "paneled", "panel", "patched", "patch", "striped", "stripe", "check",
    "checked", "plaid", "floral", "motif", "embroidered", "jacquard", "stretch", "soft", "raw", "vintage",
    # Chi tiết cấu tạo & từ chung (tránh khớp nhầm kiểu 'flap', 'drawstring', 'front', 'pocket'...)
    "flap", "drawstring", "buckle", "snap", "button", "zipper", "zipped", "zip", "front", "side", "back",
    "trim", "trimmed", "detail", "details", "handle", "strap", "strapped", "chain", "pocket", "pockets",
    "collar", "cuff", "cuffs", "waist", "sleeve", "sleeves", "neck", "neckline", "hem", "heel", "heels",
    "sole", "toe", "loop", "ring", "stud", "studded", "fringe", "knot", "bow", "tie", "belt", "belted",
    "slip", "hook", "fold", "folding", "wrap", "wrapped", "open", "closed", "layered", "layers", "reversible",
    "removable", "adjustable", "convertible", "foldable", "waterproof", "insulated", "thermal",
    # Danh mục sản phẩm & từ tiếp thị chung
    "with", "from", "into", "over", "under", "edition", "series", "version", "pack", "studio", "work",
    "ssense", "exclusive", "signature", "essential", "essentials", "basic", "basics", "new", "original",
    "official", "collection", "style", "look", "item", "logo", "lettering", "graphic", "badge", "brand",
    "shirt", "blazer", "jacket", "coat", "overcoat", "trench", "parka", "bomber", "trousers", "pants",
    "jeans", "shorts", "skirt", "dress", "minidress", "gown", "jumpsuit", "hoodie", "sweatshirt", "sweater",
    "cardigan", "polo", "blouse", "vest", "tank", "turtleneck", "henley", "pullover", "tote", "pouch",
    "clutch", "wallet", "cardholder", "card", "holder", "beanie", "scarf", "gloves", "glove", "socks",
    "boots", "boot", "sneakers", "sneaker", "loafers", "loafer", "sandals", "sandal", "flats", "flat",
    "ballerina", "mules", "mule", "derby", "derbies", "oxford", "monkstrap", "monkstraps", "clogs",
    "sunglasses", "glasses", "eyewear", "earrings", "earring", "necklace", "bracelet", "choker", "brooch",
    "pendant", "purse", "backpack", "briefcase", "satchel", "duffel", "duffle", "crossbody", "shoulder",
    "frame", "hand", "handbag", "bags", "bag", "ankle", "arch", "square", "round", "oval", "pointed",
    "penny", "court", "runner", "runners", "trainer", "trainers", "shoe", "shoes", "skate", "cargo", "chino",
    "chinos", "slack", "slacks", "suit", "suits", "suitcase", "roller", "rolling", "travel", "wash", "coin",
    "book", "document", "laptop", "phone", "case", "keychain", "keyring", "charm", "hat", "cap", "watch",
    "neckwear", "eyeglass", "reading", "optical", "aviator", "cateye", "clean", "modern", "miniature",
    "everyday", "daily", "city", "urban", "outdoor", "sport", "active", "athleisure", "street", "utility",
    "half", "full", "body", "head", "face", "hand", "foot", "wear", "gear", "only", "plus", "inch", "cm",
}


def _extract_series_tokens(item: CatalogItem) -> list[str]:
    title = _product_title_without_brand(item).lower()
    out: list[str] = []
    for raw in re.findall(r"[a-zA-Z0-9]{4,}", title):
        if raw.isdigit() or raw in SERIES_STOP_WORDS:
            continue
        out.append(raw)
    return list(dict.fromkeys(out))


def _infer_subgroup(item: CatalogItem, corrected_cat: int) -> str:
    """Tách áo (top) vs quần/váy (bottom) để bộ sưu tập ghép được cả cặp áo đi liền quần."""
    if corrected_cat != 2:
        return f"cat_{corrected_cat}"
    low = _product_title_without_brand(item).lower()
    if re.search(r"\b(trousers?|pants?|jeans?|shorts?|skirts?|chinos?|slacks?)\b", low):
        return "cat_2_bottom"
    if re.search(r"\b(dress(?:es)?|minidress|gowns?|jumpsuits?)\b", low):
        return "cat_2_dress"
    return "cat_2_top"


def _extract_fit_tags(item: CatalogItem) -> list[str]:
    title = _product_title_without_brand(item)
    return [tag for tag, rx in FIT_TAG_PATTERNS if rx.search(title)]


def enrich_item(item: CatalogItem) -> dict[str, Any]:
    itype, corrected_cat, formality = _infer_item_type(item)
    fit_tags = _extract_fit_tags(item)
    series_tokens = _extract_series_tokens(item)
    subgroup = _infer_subgroup(item, corrected_cat)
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
        "subgroup": subgroup,
        "seriesTokens": series_tokens,
        "fitTags": fit_tags,
        "styles": styles,
        "occasions": occasions,
        "formality": formality,
        "season": season,
        "colors": item.colors,
        "sizes": item.sizes,
        "gender": item.gender,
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
