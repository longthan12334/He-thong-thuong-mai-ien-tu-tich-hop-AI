"""
Hybrid RAG & Tool Executor cho Aethelgard AI Stylist Agent.
Đọc trực tiếp từ SQLite database của dự án ở chế độ READ-ONLY (không sửa dữ liệu gốc).
"""

from __future__ import annotations

import math
import os
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

_ROOT_DIR = Path(__file__).resolve().parent.parent
_LOCAL_DB_PATH = _ROOT_DIR / "data" / "fashion_mall.db"
_PROJECT_DB_PATH = (
    _ROOT_DIR.parent
    / "backend"
    / "src"
    / "Ecommerce.API"
    / "fashion_mall.db"
)
DEFAULT_DB_PATH = _LOCAL_DB_PATH if _LOCAL_DB_PATH.exists() else _PROJECT_DB_PATH

CATEGORIES: dict[int, str] = {
    1: "Giày Dép & Sneaker",
    2: "Trang Phục & Quần Áo",
    3: "Túi Xách & Balo",
    4: "Kính Mát & Mắt Kính",
    5: "Phụ Kiện & Đồ Da",
    6: "Trang Sức Cao Cấp",
}


def _strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


VI_TO_FASHION_SYNONYMS: dict[str, list[str]] = {
    "tiec": ["luxury", "evening", "dress", "bag", "clutch", "heel", "jewelry", "bracelet", "necklace"],
    "da": ["leather", "bag", "jacket", "boots", "belt", "wallet"],
    "dao": ["streetwear", "sneaker", "hoodie", "jacket", "tee", "cap"],
    "pho": ["streetwear", "sneaker", "hoodie", "jacket", "tee", "casual"],
    "nang": ["sneaker", "hoodie", "sport", "jacket", "cap"],
    "dong": ["jacket", "down", "coat", "wool", "hoodie", "boots", "knit"],
    "van": ["oxford", "loafer", "blazer", "shirt", "trouser", "leather"],
    "phong": ["oxford", "loafer", "blazer", "shirt", "trouser", "minimal"],
    "thanh": ["minimal", "classic", "loafer", "blazer", "shirt", "bag"],
    "lich": ["classic", "oxford", "blazer", "trouser", "watch", "belt"],
    "giay": ["sneaker", "boots", "oxford", "loafer", "shoe", "sandal"],
    "ao": ["jacket", "hoodie", "shirt", "tee", "coat", "sweater", "blazer", "cardigan"],
    "quan": ["pant", "trouser", "jean", "denim", "short"],
    "tui": ["bag", "tote", "crossbody", "backpack", "clutch", "shoulder"],
    "kinh": ["sunglasses", "glasses", "eyewear", "frame"],
    "den": ["black", "noir", "dark"],
    "trang": ["white", "ivory", "cream", "ecru"],
    "nau": ["brown", "tan", "camel", "cognac"],
    "be": ["beige", "sand", "taupe"],
}


def _tokenize(text: str) -> list[str]:
    norm = _strip_accents(text.lower())
    return re.findall(r"[a-z0-9]+", norm)


def _expand_query_tokens(tokens: list[str]) -> list[str]:
    expanded = list(tokens)
    for t in tokens:
        expanded.extend(VI_TO_FASHION_SYNONYMS.get(t, []))
    return list(dict.fromkeys(expanded))


def _extract_brand(name: str, collection: str | None) -> str:
    if " - " in name:
        return name.split(" - ", 1)[0].strip()
    if collection:
        return collection.strip()
    return name.split(" ", 1)[0].strip() if name else ""


_SKU_GENDER_PAT = re.compile(r"(?:^|/)\d{6}([MFU])\d+")


def detect_gender(sku: str = "", image_url: str = "") -> str:
    """Xác định giới tính sản phẩm (M=Nam, F=Nữ, U=Unisex) từ mã SKU/ImageUrl SSENSE."""
    for text in (sku or "", image_url or ""):
        m = _SKU_GENDER_PAT.search(text)
        if m:
            return m.group(1)
    return "U"


@dataclass
class CatalogItem:
    id: int
    name: str
    category_id: int
    category_name: str
    collection_name: str
    brand: str
    description: str
    material: str
    base_price: float
    image_url: str
    rating: float
    stock_quantity: int
    colors: list[str]
    sizes: list[str]
    search_tokens: set[str]
    sku: str = ""
    gender: str = "U"


class CatalogToolbox:
    """Bộ công cụ truy vấn kho thật (4.200+ SP, 12.240+ variants) cho AI Stylist Agent."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_db = os.getenv("FASHION_MALL_DB_PATH", "").strip()
        self.db_path = Path(db_path) if db_path else (Path(env_db) if env_db else DEFAULT_DB_PATH)
        if not self.db_path.exists():
            raise FileNotFoundError(f"Không tìm thấy database tại: {self.db_path}")
        self._items: list[CatalogItem] = []
        self._by_id: dict[int, CatalogItem] = {}
        self._idf: dict[str, float] = {}
        self._load_catalog()

    def _connect_ro(self) -> sqlite3.Connection:
        """Mở DB chỉ đọc. DB đang ở chế độ WAL nên trên thư mục read-only (vd: /kaggle/input)
        `mode=ro` sẽ lỗi `unable to open database file` vì không tạo được file -shm
        -> tự động fallback sang `immutable=1`."""
        from urllib.parse import quote

        base = quote(self.db_path.resolve().as_posix(), safe="/:")
        last_exc: Exception | None = None
        for params in ("mode=ro", "mode=ro&immutable=1"):
            try:
                conn = sqlite3.connect(f"file:{base}?{params}", uri=True)
                conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                conn.row_factory = sqlite3.Row
                return conn
            except sqlite3.OperationalError as exc:
                last_exc = exc
        raise sqlite3.OperationalError(f"Không mở được DB {self.db_path}: {last_exc}")

    def _load_catalog(self) -> None:
        with self._connect_ro() as conn:
            cat_rows = conn.execute("SELECT Id, Name FROM Categories").fetchall()
            cat_map = {int(r["Id"]): str(r["Name"]) for r in cat_rows} or CATEGORIES

            variant_rows = conn.execute(
                """
                SELECT ProductId, Size, Color, StockQuantity
                FROM ProductVariants
                WHERE StockQuantity > 0
                """
            ).fetchall()

            colors_by_pid: dict[int, set[str]] = {}
            sizes_by_pid: dict[int, set[str]] = {}
            variant_stock_by_pid: dict[int, int] = {}
            for vr in variant_rows:
                pid = int(vr["ProductId"])
                variant_stock_by_pid[pid] = variant_stock_by_pid.get(pid, 0) + int(vr["StockQuantity"] or 0)
                if vr["Color"]:
                    colors_by_pid.setdefault(pid, set()).add(str(vr["Color"]).strip())
                if vr["Size"]:
                    sizes_by_pid.setdefault(pid, set()).add(str(vr["Size"]).strip())

            prod_rows = conn.execute(
                """
                SELECT Id, Name, CategoryId, Sku, CollectionName, Description, Material,
                       BasePrice, ImageUrl, Rating, StockQuantity, IsActive
                FROM Products
                WHERE IsActive = 1
                """
            ).fetchall()

        df: dict[str, int] = {}
        items: list[CatalogItem] = []
        for r in prod_rows:
            pid = int(r["Id"])
            name = str(r["Name"] or "")
            cat_id = int(r["CategoryId"] or 0)
            cat_name = cat_map.get(cat_id, f"Nhóm {cat_id}")
            collection = str(r["CollectionName"] or "")
            desc = str(r["Description"] or "")
            material = str(r["Material"] or "")
            brand = _extract_brand(name, collection)
            colors = sorted(colors_by_pid.get(pid, set()))
            sizes = sorted(sizes_by_pid.get(pid, set()))
            effective_stock = max(int(r["StockQuantity"] or 0), variant_stock_by_pid.get(pid, 0))

            blob = f"{name} {cat_name} {collection} {brand} {desc} {material} {' '.join(colors)}"
            tokens = set(_tokenize(blob))
            for t in tokens:
                df[t] = df.get(t, 0) + 1

            sku = str(r["Sku"] or "").strip()
            image_url = str(r["ImageUrl"] or "")
            item = CatalogItem(
                id=pid,
                name=name,
                category_id=cat_id,
                category_name=cat_name,
                collection_name=collection,
                brand=brand,
                description=desc,
                material=material,
                base_price=float(r["BasePrice"] or 0),
                image_url=image_url,
                rating=float(r["Rating"] or 0),
                stock_quantity=effective_stock,
                colors=colors,
                sizes=sizes,
                search_tokens=tokens,
                sku=sku,
                gender=detect_gender(sku, image_url),
            )
            items.append(item)
            self._by_id[pid] = item

        n_docs = max(len(items), 1)
        self._idf = {t: math.log(1 + (n_docs - freq + 0.5) / (freq + 0.5)) for t, freq in df.items()}
        self._items = items

    # ------------------------------------------------------------------
    # Tool 1: Hybrid Search Catalog (BM25-lite + SQL-like Exact Filters)
    # ------------------------------------------------------------------
    def search_catalog(
        self,
        query: str = "",
        category_id: Optional[int] = None,
        exclude_category_ids: Optional[list[int]] = None,
        max_price: Optional[float] = None,
        min_price: Optional[float] = None,
        brand: Optional[str] = None,
        color: Optional[str] = None,
        size: Optional[str] = None,
        in_stock_only: bool = True,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Tìm kiếm sản phẩm trong kho theo từ khóa + bộ lọc giá, danh mục, thương hiệu, màu, size."""
        q_tokens = _expand_query_tokens(_tokenize(query or ""))
        brand_norm = _strip_accents(brand.lower().strip()) if brand else None
        color_norm = _strip_accents(color.lower().strip()) if color else None
        size_norm = size.lower().strip() if size else None
        excluded = set(exclude_category_ids or [])

        scored: list[tuple[float, CatalogItem]] = []
        filtered_pool: list[CatalogItem] = []
        for item in self._items:
            if in_stock_only and item.stock_quantity <= 0:
                continue
            if category_id is not None and item.category_id != category_id:
                continue
            if item.category_id in excluded:
                continue
            if max_price is not None and item.base_price > max_price:
                continue
            if min_price is not None and item.base_price < min_price:
                continue
            if brand_norm and brand_norm not in _strip_accents(f"{item.brand} {item.name}".lower()):
                continue
            if color_norm:
                colors_blob = _strip_accents(" ".join(item.colors + [item.name]).lower())
                if color_norm not in colors_blob:
                    continue
            if size_norm:
                if not any(s.lower() == size_norm for s in item.sizes):
                    continue

            filtered_pool.append(item)
            score = item.rating * 0.25
            if q_tokens:
                overlap = sum(self._idf.get(t, 1.0) for t in q_tokens if t in item.search_tokens)
                if overlap == 0 and query.strip():
                    continue
                score += overlap

            scored.append((score, item))

        if not scored and filtered_pool:
            scored = [(item.rating * 0.25, item) for item in filtered_pool]

        scored.sort(key=lambda pair: (-pair[0], -pair[1].rating, pair[1].base_price))
        return [self._to_summary(item) for _, item in scored[: max(1, min(limit, 20))]]

    # ------------------------------------------------------------------
    # Tool 2: Get Product Detail
    # ------------------------------------------------------------------
    def get_product_detail(self, product_id: int) -> dict[str, Any] | None:
        """Lấy thông tin chi tiết của 1 sản phẩm theo ID, bao gồm chất liệu, màu và size còn hàng."""
        item = self._by_id.get(int(product_id))
        if not item:
            return None
        return {
            "id": item.id,
            "name": item.name,
            "categoryId": item.category_id,
            "categoryName": item.category_name,
            "collectionName": item.collection_name or None,
            "brand": item.brand,
            "basePrice": int(item.base_price),
            "material": item.material or None,
            "description": item.description[:400],
            "imageUrl": item.image_url,
            "rating": item.rating,
            "stockQuantity": item.stock_quantity,
            "availableColors": item.colors,
            "availableSizes": item.sizes,
            "gender": item.gender,
        }

    # ------------------------------------------------------------------
    # Tool 3: Check Inventory Variants
    # ------------------------------------------------------------------
    def check_inventory(
        self,
        product_ids: list[int],
        size: Optional[str] = None,
        color: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Kiểm tra tồn kho thực tế theo productIds (và tùy chọn size/màu) trong ProductVariants."""
        if not product_ids:
            return []
        pids = [int(pid) for pid in product_ids[:10]]
        placeholders = ",".join("?" for _ in pids)
        sql = f"""
            SELECT ProductId, Size, Color, Price, StockQuantity
            FROM ProductVariants
            WHERE ProductId IN ({placeholders}) AND StockQuantity > 0
        """
        with self._connect_ro() as conn:
            rows = conn.execute(sql, pids).fetchall()

        size_norm = size.lower().strip() if size else None
        color_norm = _strip_accents(color.lower().strip()) if color else None

        grouped: dict[int, list[dict[str, Any]]] = {pid: [] for pid in pids}
        for r in rows:
            pid = int(r["ProductId"])
            v_size = str(r["Size"] or "")
            v_color = str(r["Color"] or "")
            if size_norm and v_size.lower().strip() != size_norm:
                continue
            if color_norm and color_norm not in _strip_accents(v_color.lower()):
                continue
            grouped.setdefault(pid, []).append(
                {
                    "size": v_size,
                    "color": v_color,
                    "price": float(r["Price"] or 0),
                    "stockQuantity": int(r["StockQuantity"] or 0),
                }
            )

        results = []
        for pid in pids:
            item = self._by_id.get(pid)
            variants = grouped.get(pid, [])
            results.append(
                {
                    "productId": pid,
                    "name": item.name if item else None,
                    "inStock": bool(variants) or (item is not None and item.stock_quantity > 0 and not size_norm and not color_norm),
                    "totalMatchingStock": sum(v["stockQuantity"] for v in variants),
                    "matchingVariants": variants[:8],
                }
            )
        return results

    # ------------------------------------------------------------------
    # Tool 4: Calculate Outfit Budget
    # ------------------------------------------------------------------
    def calculate_outfit_budget(
        self,
        product_ids: list[int],
        budget: Optional[float] = None,
    ) -> dict[str, Any]:
        """Tính tổng giá trị set đồ và kiểm tra xem có vượt ngân sách hay không."""
        items_info = []
        total = 0.0
        for pid in product_ids:
            item = self._by_id.get(int(pid))
            if item:
                total += item.base_price
                items_info.append({"id": item.id, "name": item.name, "basePrice": int(item.base_price)})
        return {
            "items": items_info,
            "totalPrice": int(total),
            "budget": int(budget) if budget is not None else None,
            "withinBudget": (total <= budget) if budget is not None else None,
            "difference": int(budget - total) if budget is not None else None,
        }

    def to_recommended_dto(self, product_id: int) -> dict[str, Any] | None:
        """Xuất đúng định dạng OutfitRecommendedProductDto của Backend."""
        item = self._by_id.get(int(product_id))
        if not item:
            return None
        return {
            "id": item.id,
            "name": item.name,
            "basePrice": int(item.base_price),
            "imageUrl": item.image_url,
            "categoryId": item.category_id,
            "categoryName": item.category_name,
            "collectionName": item.collection_name or None,
            "gender": item.gender,
        }

    @staticmethod
    def _to_summary(item: CatalogItem) -> dict[str, Any]:
        return {
            "id": item.id,
            "name": item.name,
            "categoryId": item.category_id,
            "categoryName": item.category_name,
            "brand": item.brand,
            "basePrice": int(item.base_price),
            "rating": round(item.rating, 2),
            "stockQuantity": item.stock_quantity,
            "colors": item.colors[:5],
            "sizes": item.sizes[:6],
            "gender": item.gender,
        }


# OpenAI-compatible Tool Schemas cho Qwen2.5 / vLLM / Ollama
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_catalog",
            "description": "Tìm kiếm sản phẩm thật còn hàng trong kho Aethelgard Mall theo từ khóa, danh mục (1: Giày, 2: Quần áo, 3: Túi xách, 4: Kính mát, 5: Phụ kiện, 6: Trang sức), giá tối đa, thương hiệu, màu sắc hoặc size.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Từ khóa phong cách/sản phẩm (vd: 'blazer đen', 'sneaker trắng', 'túi xách dạ tiệc')"},
                    "category_id": {"type": "integer", "description": "ID danh mục từ 1 đến 6"},
                    "exclude_category_ids": {"type": "array", "items": {"type": "integer"}, "description": "Danh sách ID danh mục muốn loại trừ (vd: danh mục sản phẩm đang xem)"},
                    "max_price": {"type": "number", "description": "Giá tối đa (VNĐ)"},
                    "min_price": {"type": "number", "description": "Giá tối thiểu (VNĐ)"},
                    "brand": {"type": "string", "description": "Tên thương hiệu (vd: Gucci, Prada, Dior, Balenciaga)"},
                    "color": {"type": "string", "description": "Màu sắc (vd: Đen, Trắng, Be, Nâu)"},
                    "size": {"type": "string", "description": "Kích cỡ (vd: 40, M, L)"},
                    "limit": {"type": "integer", "description": "Số lượng kết quả (mặc định 6)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_product_detail",
            "description": "Xem chi tiết 1 sản phẩm đang được khách hỏi (giá, chất liệu, màu sắc, size hiện có).",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "integer", "description": "ID sản phẩm"}
                },
                "required": ["product_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_inventory",
            "description": "Kiểm tra tồn kho thực tế theo danh sách product_ids, có thể lọc theo size và màu sắc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_ids": {"type": "array", "items": {"type": "integer"}},
                    "size": {"type": "string"},
                    "color": {"type": "string"},
                },
                "required": ["product_ids"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_outfit_budget",
            "description": "Tính tổng tiền của set đồ gồm nhiều product_ids và kiểm tra có nằm trong ngân sách khách yêu cầu không.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_ids": {"type": "array", "items": {"type": "integer"}},
                    "budget": {"type": "number", "description": "Ngân sách tối đa (VNĐ)"},
                },
                "required": ["product_ids"],
            },
        },
    },
]


if __name__ == "__main__":
    tb = CatalogToolbox()
    print(f"Loaded {len(tb._items)} active products.")
    sample = tb.search_catalog(query="jacket đen", category_id=2, max_price=40_000_000, limit=3)
    print("Search sample:", sample)
    if sample:
        print("Inventory check:", tb.check_inventory([sample[0]["id"]]))
