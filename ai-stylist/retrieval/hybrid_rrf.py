"""
Bước 2 (Nâng cấp chuẩn): Hybrid Retrieval Engine
Kết hợp 3 nguồn:
  1. BM25 (có tách riêng cụm tiếng Việt có dấu -> từ khóa thời trang Anh, tránh lỗi bỏ dấu 'lông' -> 'long')
  2. SQLite FTS5 (in-memory)
  3. Dense Semantic Search (BAAI/bge-m3 trong RAM khi đã build index .npy)
Trộn bằng Weighted Reciprocal Rank Fusion (RRF, k=60) + Entity Priority Boost
(kế thừa từ ducmanh-jr/Multi-Agent_RAG: lexical_rrf.py & hybrid.py).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import sys
import threading
import unicodedata
from pathlib import Path
from typing import Any, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.catalog_tools import CATEGORIES, CatalogItem, CatalogToolbox
from core.style_profile import StyleProfile, compute_profile_score_boost, effective_gender
from dense_bge_m3 import DenseBgeM3Searcher

ENRICHED_PATH = ROOT_DIR / "data" / "catalog_enriched.jsonl"

# Khớp cụm tiếng Việt CÓ DẤU trước khi bỏ dấu -> tránh triệt để lỗi "lông" -> "long" (Long Sleeve)!
VI_PHRASE_TO_EN: list[tuple[str, list[str]]] = [
    # Giày dép
    ("giày thể thao", ["sneakers", "trainer", "runner"]),
    ("giày lười", ["loafer", "moccasin", "slip-on"]),
    ("buộc dây", ["derby", "oxford", "lace-up", "lace"]),
    ("giày tây", ["derby", "oxford", "loafer", "brogue"]),
    ("cao gót", ["heel", "kitten", "pump", "stiletto"]),
    ("gót nhọn", ["heel", "kitten", "pump"]),
    ("sandal", ["sandal", "slide", "mule", "clog"]),
    ("dép da", ["sandal", "slide", "mule", "clog"]),
    ("boot da", ["boots", "chelsea", "combat"]),
    ("cổ cao", ["boots", "high-top", "tall"]),
    # Quần áo
    ("áo phao", ["down", "puffer", "insulated", "jacket"]),
    ("lông vũ", ["down", "puffer", "hydrenalite", "nuptse"]),
    ("áo khoác dạ", ["coat", "overcoat", "trench", "wool"]),
    ("dáng dài", ["coat", "overcoat", "trench", "long coat", "maxi"]),
    ("áo khoác gió", ["jacket", "windbreaker", "shell", "fleece"]),
    ("áo khoác denim", ["denim jacket", "denim blazer", "jacket"]),
    ("áo khoác", ["jacket", "coat", "blazer", "parka"]),
    ("quần âu", ["trousers", "pleated", "suit trousers", "tailored"]),
    ("quần chino", ["chino", "trousers", "pants"]),
    ("quần jean", ["jeans", "denim"]),
    ("quần dài", ["trousers", "pants"]),
    ("sơ mi", ["shirt", "oxford shirt", "cotton shirt"]),
    ("áo thun", ["t-shirt", "tee"]),
    ("áo phông", ["t-shirt", "tee"]),
    ("áo len", ["sweater", "knit", "cardigan", "pullover"]),
    ("dệt kim", ["knit", "sweater", "cardigan"]),
    ("váy đầm", ["dress", "maxi", "midi", "gown"]),
    ("váy midi", ["midi dress", "dress"]),
    ("xếp ly", ["pleats", "pleated"]),
    # Túi xách & Balo
    ("balo", ["backpack"]),
    ("ba lô", ["backpack"]),
    ("túi cầm tay", ["clutch", "pouch", "mini tote"]),
    ("túi clutch", ["clutch", "pouch", "mini"]),
    ("túi tote", ["tote"]),
    ("đeo chéo", ["messenger", "crossbody", "reporter"]),
    ("đựng laptop", ["laptop", "messenger", "briefcase"]),
    ("đựng tài liệu", ["messenger", "laptop", "briefcase"]),
    ("đeo vai", ["shoulder", "croissant", "bag"]),
    ("kẹp nách", ["shoulder", "bag", "clutch"]),
    ("túi mini", ["mini", "mini tote", "pouch"]),
    # Kính mắt
    ("mắt mèo", ["cateye", "cat-eye"]),
    ("gọng vuông", ["square", "square-frame"]),
    ("gọng mảnh", ["optical", "glasses", "frame", "sunglasses"]),
    ("kính râm", ["sunglasses"]),
    ("kính mát", ["sunglasses"]),
    ("mắt kính", ["sunglasses", "glasses", "eyewear"]),
    # Phụ kiện & Đồ da
    ("thắt lưng", ["belt"]),
    ("dây nịt", ["belt"]),
    ("ví da", ["wallet", "cardholder", "bifold"]),
    ("đựng thẻ", ["cardholder", "card holder", "wallet"]),
    ("mũ lưỡi trai", ["cap", "baseball cap"]),
    ("mũ len", ["beanie", "knit hat"]),
    ("khăn choàng", ["scarf"]),
    ("đồng hồ", ["watch"]),
    ("móc khóa", ["keychain", "charm", "keyring"]),
    # Trang sức
    ("khuyên tai", ["earring", "earrings", "hoop"]),
    ("bông tai", ["earring", "earrings", "hoop"]),
    ("ngọc trai", ["pearl", "faux-pearl"]),
    ("dây chuyền", ["necklace", "pendant", "chain"]),
    ("vòng tay", ["bracelet", "cuff", "bangle"]),
    ("nhẫn bạc", ["ring", "silver ring"]),
    ("nhẫn", ["ring"]),
    # Màu sắc & Dịp mặc
    ("màu đen", ["black", "noir"]),
    ("màu trắng", ["white", "off-white", "ivory", "cream"]),
    ("màu xám", ["gray", "grey", "charcoal"]),
    ("màu nâu", ["brown", "tan", "camel", "cognac"]),
    ("màu be", ["beige", "taupe", "sand"]),
    ("xanh rêu", ["green", "olive", "khaki"]),
    ("tiệc cưới", ["wedding", "evening", "clutch", "pearl", "dress"]),
    ("tiệc tối", ["evening", "luxury", "clutch", "pearl", "dress"]),
    ("công sở", ["office", "tailored", "shirt", "trousers", "blazer", "messenger", "belt"]),
]

# Từ Việt dễ bị bỏ dấu trùng từ tiếng Anh sai nghĩa (cấm đưa bản bỏ dấu thô vào lexical search)
VI_FALSE_FRIENDS_STRIPPED = {
    "long", "mat", "da", "dai", "cho", "co", "den", "go", "ban", "can", "con", "day", "don", "gia", "gio", "hay",
    "lam", "len", "mac", "mau", "moi", "nam", "ngay", "nha", "nho", "noi", "pho", "qua", "ra", "sau", "tay", "the",
    "thi", "tim", "toi", "tot", "vai", "vao", "voi",
}


def _strip(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _strip(text.lower()))


def reciprocal_rank_fusion(
    ranked_lists: list[list[int]],
    k: int = 60,
    weights: Optional[list[float]] = None,
) -> dict[int, float]:
    """Weighted RRF (k=60) chuẩn từ Multi-Agent_RAG/hybrid.py."""
    scores: dict[int, float] = {}
    for list_idx, id_list in enumerate(ranked_lists):
        w = weights[list_idx] if (weights and list_idx < len(weights)) else 1.0
        for rank, pid in enumerate(id_list):
            scores[pid] = scores.get(pid, 0.0) + float(w) / (k + rank + 1)
    return scores


class HybridCatalogRetriever:
    """Bộ truy hồi lai 3 nhánh: BM25 + SQLite FTS5 + Dense BGE-M3 trộn bằng Weighted RRF."""

    def __init__(self, toolbox: CatalogToolbox, enriched_path: Path | None = None) -> None:
        self.tb = toolbox
        self.dense = DenseBgeM3Searcher()
        self.enriched: dict[int, dict[str, Any]] = {}
        ep = enriched_path or ENRICHED_PATH
        if ep.exists():
            with ep.open("r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        row = json.loads(line)
                        self.enriched[int(row["id"])] = row

        self._doc_tokens: dict[int, list[str]] = {}
        self._idf: dict[str, float] = {}
        self._avg_dl: float = 1.0
        self._fts_lock = threading.Lock()
        self._fts_conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._build_lexical_indexes()

    def _fit_tags(self, item: CatalogItem) -> list[str]:
        enr = self.enriched.get(item.id)
        if enr and isinstance(enr.get("fitTags"), list):
            return [str(t) for t in enr["fitTags"]]
        return []

    def _effective_category(self, item: CatalogItem) -> int:
        enr = self.enriched.get(item.id)
        if enr and enr.get("correctedCategoryId"):
            return int(enr["correctedCategoryId"])
        return item.category_id

    def _build_lexical_indexes(self) -> None:
        self._fts_conn.execute("CREATE VIRTUAL TABLE prod_fts USING fts5(pid UNINDEXED, content)")
        df: dict[str, int] = {}
        total_len = 0
        fts_rows = []

        for item in self.tb._items:
            enr = self.enriched.get(item.id, {})
            extra = " ".join(
                [
                    str(enr.get("itemType", "")),
                    " ".join(enr.get("styles", [])),
                    " ".join(enr.get("occasions", [])),
                ]
            )
            blob = f"{item.name} {item.brand} {item.category_name} {' '.join(item.colors)} {extra}"
            toks = _tokens(blob)
            self._doc_tokens[item.id] = toks
            total_len += len(toks)
            for t in set(toks):
                df[t] = df.get(t, 0) + 1
            fts_rows.append((item.id, " ".join(toks)))

        self._fts_conn.executemany("INSERT INTO prod_fts (pid, content) VALUES (?, ?)", fts_rows)
        n = max(len(self.tb._items), 1)
        self._avg_dl = max(total_len / n, 1.0)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def _expand_queries(self, query: str) -> tuple[list[str], list[str]]:
        q_low = (query or "").lower()
        entities: list[str] = []
        expanded: list[str] = []

        # 1. Khớp cụm tiếng Việt CÓ DẤU trước (không bị nhầm "lông" -> "long")
        for phrase, en_terms in VI_PHRASE_TO_EN:
            if phrase in q_low:
                entities.extend(en_terms)
                for term in en_terms:
                    expanded.extend(_tokens(term))

        # 2. Giữ các token tiếng Anh/tên thương hiệu gốc trong câu hỏi, loại bỏ từ Việt dễ trùng sai nghĩa
        for raw_tok in re.findall(r"[a-zA-Z0-9À-ỹ]+", q_low):
            has_vi_diacritic = raw_tok != _strip(raw_tok)
            stripped = _strip(raw_tok)
            if not stripped or len(stripped) <= 1:
                continue
            if has_vi_diacritic and stripped in VI_FALSE_FRIENDS_STRIPPED:
                continue
            if not has_vi_diacritic:
                # Token không dấu (tên hãng như Gucci, Vans, LEMAIRE, sneaker, blazer...)
                expanded.append(stripped)
            elif stripped not in VI_FALSE_FRIENDS_STRIPPED:
                expanded.append(stripped)

        return list(dict.fromkeys(expanded)), list(dict.fromkeys(entities))

    def _bm25_rank(self, query_tokens: list[str], pool_ids: set[int], top_k: int = 80) -> list[int]:
        if not query_tokens:
            return []
        k1, b = 1.5, 0.75
        scored: list[tuple[float, int]] = []
        for pid in pool_ids:
            doc = self._doc_tokens.get(pid)
            if not doc:
                continue
            dl = len(doc)
            tf_map: dict[str, int] = {}
            for t in doc:
                tf_map[t] = tf_map.get(t, 0) + 1
            s = 0.0
            for qt in query_tokens:
                tf = tf_map.get(qt, 0)
                if tf > 0:
                    idf = self._idf.get(qt, 0.5)
                    s += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / self._avg_dl))
            if s > 0:
                scored.append((s, pid))
        scored.sort(key=lambda x: -x[0])
        return [pid for _, pid in scored[:top_k]]

    def _fts5_rank(self, query_tokens: list[str], pool_ids: set[int], top_k: int = 80) -> list[int]:
        if not query_tokens:
            return []
        fts_expr = " OR ".join(f'"{t}"' for t in query_tokens[:16])
        try:
            with self._fts_lock:
                rows = self._fts_conn.execute(
                    "SELECT pid FROM prod_fts WHERE prod_fts MATCH ? ORDER BY bm25(prod_fts) LIMIT ?",
                    (fts_expr, top_k * 3),
                ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [int(r[0]) for r in rows if int(r[0]) in pool_ids][:top_k]

    def search(
        self,
        query: str = "",
        category_id: Optional[int] = None,
        exclude_category_ids: Optional[list[int]] = None,
        max_price: Optional[float] = None,
        min_price: Optional[float] = None,
        brand: Optional[str] = None,
        color: Optional[str] = None,
        size: Optional[str] = None,
        gender: Optional[str] = None,
        profile: Optional[StyleProfile] = None,
        in_stock_only: bool = True,
        limit: int = 10,
        exclude_ids: Optional[set[int]] = None,
    ) -> list[dict[str, Any]]:
        brand_norm = _strip(brand.lower().strip()) if brand else None
        color_norm = _strip(color.lower().strip()) if color else None
        size_norm = size.lower().strip() if size else None
        gender_norm = effective_gender(profile, gender)
        excluded = set(exclude_category_ids or [])

        pool: list[CatalogItem] = []
        for item in self.tb._items:
            eff_cat = self._effective_category(item)
            if exclude_ids and item.id in exclude_ids:
                continue
            if in_stock_only and item.stock_quantity <= 0:
                continue
            if gender_norm in ("M", "F") and getattr(item, "gender", "U") not in (gender_norm, "U"):
                continue
            if category_id is not None and eff_cat != category_id:
                continue
            if eff_cat in excluded:
                continue
            if max_price is not None and item.base_price > max_price:
                continue
            if min_price is not None and item.base_price < min_price:
                continue
            if brand_norm and brand_norm not in _strip(f"{item.brand} {item.name}".lower()):
                continue
            if color_norm:
                colors_blob = _strip(" ".join(item.colors + [item.name]).lower())
                if color_norm not in colors_blob:
                    continue
            if size_norm and not any(s.lower() == size_norm for s in item.sizes):
                continue
            pool.append(item)

        if not pool:
            return []

        pool_ids = {it.id for it in pool}
        q_tokens, entities = self._expand_queries(query or "")

        bm25_list = self._bm25_rank(q_tokens, pool_ids, top_k=80)
        fts5_list = self._fts5_rank(q_tokens, pool_ids, top_k=80)
        dense_list = self.dense.rank(query or "", pool_ids, top_k=80) if self.dense.available else []

        ranked_lists: list[list[int]] = []
        weights: list[float] = []
        has_brand = bool(brand_norm)
        if bm25_list:
            ranked_lists.append(bm25_list)
            weights.append(1.4 if has_brand else 1.1)
        if fts5_list:
            ranked_lists.append(fts5_list)
            weights.append(1.0)
        if dense_list:
            ranked_lists.append(dense_list)
            weights.append(1.0 if has_brand else 1.6)

        if ranked_lists:
            rrf_scores = reciprocal_rank_fusion(ranked_lists, k=60, weights=weights)
        else:
            rrf_scores = {it.id: it.rating * 0.01 for it in pool}

        # Entity Priority Boost (kế thừa từ dev/ducmanh-conti/lexical_rrf.py)
        if entities:
            for pid in list(rrf_scores.keys()):
                item = self.tb._by_id[pid]
                name_low = item.name.lower()
                hits = sum(1 for e in entities if e in name_low)
                if hits > 0:
                    rrf_scores[pid] += 0.03 * min(hits, 3)

        # Hồ sơ cơ thể & phong cách (soft re-rank, KHÔNG ép cứng phụ kiện One Size)
        if profile and not profile.is_empty():
            for pid in list(rrf_scores.keys()):
                item = self.tb._by_id[pid]
                eff_cat = self._effective_category(item)
                rrf_scores[pid] += compute_profile_score_boost(
                    item_name=item.name,
                    item_cat=eff_cat,
                    item_fit_tags=self._fit_tags(item),
                    item_sizes=item.sizes,
                    profile=profile,
                    fallback_gender=gender_norm,
                )

        sorted_pids = sorted(
            rrf_scores.keys(),
            key=lambda pid: (-rrf_scores[pid], -self.tb._by_id[pid].rating, self.tb._by_id[pid].base_price),
        )
        results = []
        for pid in sorted_pids[: max(1, min(limit, 30))]:
            item = self.tb._by_id[pid]
            summary = self.tb._to_summary(item)
            # DB có sản phẩm sai danh mục (vd: váy nằm trong "Túi Xách") -> trả về danh mục đã hiệu chỉnh
            eff_cat = self._effective_category(item)
            if eff_cat != summary.get("categoryId"):
                summary["categoryId"] = eff_cat
                summary["categoryName"] = CATEGORIES.get(eff_cat, summary.get("categoryName"))
            summary["rrfScore"] = round(rrf_scores[pid], 5)
            results.append(summary)
        return results

    def search_complementary_fast_path(
        self,
        query: str,
        anchor_category_id: int,
        max_price: Optional[float] = None,
        min_price: Optional[float] = None,
        color: Optional[str] = None,
        size: Optional[str] = None,
        gender: Optional[str] = None,
        profile: Optional[StyleProfile] = None,
        per_category: int = 4,
    ) -> list[dict[str, Any]]:
        picks: list[dict[str, Any]] = []
        seen_brands_per_cat: dict[int, set[str]] = {}
        eff_g = effective_gender(profile, gender)
        for cid in sorted(CATEGORIES.keys()):
            if cid == anchor_category_id:
                continue
            cands = self.search(
                query=query,
                category_id=cid,
                max_price=max_price,
                min_price=min_price,
                color=color,
                size=size,
                gender=eff_g,
                profile=profile,
                limit=per_category * 2,
            )
            cat_added = 0
            for c in cands:
                bset = seen_brands_per_cat.setdefault(cid, set())
                if c["brand"] in bset and len(cands) > per_category:
                    continue
                bset.add(c["brand"])
                picks.append(c)
                cat_added += 1
                if cat_added >= per_category:
                    break
        return picks
