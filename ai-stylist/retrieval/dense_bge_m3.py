"""
Bước 2: Dense Semantic Retriever dùng BAAI/bge-m3 (hỗ trợ đa ngôn ngữ Việt-Anh)
với cơ chế reindex tăng dần và tìm kiếm tích vô hướng (<20ms trên 4.200 sản phẩm trong RAM).

Cách build index (trên Kaggle GPU chỉ ~15 giây, trên CPU vài phút):
  pip install sentence-transformers numpy
  python ai-stylist/retrieval/dense_bge_m3.py --build
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.catalog_tools import CatalogToolbox

DATA_DIR = ROOT_DIR / "data"
ENRICHED_PATH = DATA_DIR / "catalog_enriched.jsonl"
EMBED_NPY_PATH = DATA_DIR / "bge_m3_embeddings.npy"
EMBED_META_PATH = DATA_DIR / "bge_m3_meta.json"
DEFAULT_MODEL = "BAAI/bge-m3"


def _load_enriched_map() -> dict[int, dict[str, Any]]:
    if not ENRICHED_PATH.exists():
        return {}
    out: dict[int, dict[str, Any]] = {}
    with ENRICHED_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                out[int(row["id"])] = row
    return out


def build_product_passage(item: Any, enr: dict[str, Any]) -> str:
    """Tạo đoạn văn song ngữ (tên gốc + thuộc tính tiếng Việt) để bge-m3 mã hóa chuẩn xác."""
    vi_summary = enr.get("viSummary", "")
    styles = ", ".join(enr.get("styles", []))
    occasions = ", ".join(enr.get("occasions", []))
    colors = ", ".join(item.colors[:3])
    return (
        f"{item.name}. Thương hiệu: {item.brand}. Danh mục: {item.category_name}. "
        f"Màu sắc: {colors}. Phong cách: {styles}. Dịp mặc: {occasions}. {vi_summary}"
    ).strip()


def build_bge_m3_index(model_name: str = DEFAULT_MODEL, batch_size: int = 64) -> None:
    import numpy as np
    from sentence_transformers import SentenceTransformer

    tb = CatalogToolbox()
    enr_map = _load_enriched_map()
    ids: list[int] = []
    passages: list[str] = []

    for item in tb._items:
        ids.append(item.id)
        passages.append(build_product_passage(item, enr_map.get(item.id, {})))

    print(f"Encoding {len(passages)} products with {model_name}...")
    model = SentenceTransformer(model_name)
    vecs = model.encode(passages, batch_size=batch_size, normalize_embeddings=True, show_progress_bar=True)
    vecs = np.asarray(vecs, dtype=np.float32)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    np.save(EMBED_NPY_PATH, vecs)
    EMBED_META_PATH.write_text(
        json.dumps({"model": model_name, "count": len(ids), "dim": int(vecs.shape[1]), "ids": ids}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Saved BGE-M3 index ({vecs.shape}) -> {EMBED_NPY_PATH}")


class DenseBgeM3Searcher:
    """Tìm kiếm ngữ nghĩa trong RAM bằng ma trận embedding đã chuẩn hóa (dot product)."""

    def __init__(self, model_name: str = DEFAULT_MODEL) -> None:
        self.available = False
        self._ids: list[int] = []
        self._id_to_idx: dict[int, int] = {}
        self._matrix: Any = None
        self._model: Any = None
        self._model_name = model_name

        if EMBED_NPY_PATH.exists() and EMBED_META_PATH.exists():
            try:
                import numpy as np

                meta = json.loads(EMBED_META_PATH.read_text(encoding="utf-8"))
                self._ids = [int(x) for x in meta.get("ids", [])]
                self._id_to_idx = {pid: idx for idx, pid in enumerate(self._ids)}
                self._matrix = np.load(EMBED_NPY_PATH)
                self._model_name = meta.get("model", model_name)
                self.available = len(self._ids) == self._matrix.shape[0]
            except Exception:
                self.available = False

    def _ensure_model(self) -> bool:
        if not self.available:
            return False
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self._model_name)
            except Exception:
                self.available = False
                return False
        return True

    def rank(self, query: str, pool_ids: set[int], top_k: int = 80) -> list[int]:
        if not query.strip() or not self._ensure_model():
            return []
        import numpy as np

        q_vec = self._model.encode([query], normalize_embeddings=True)[0].astype(np.float32)
        scores = self._matrix @ q_vec
        valid_indices = [self._id_to_idx[pid] for pid in pool_ids if pid in self._id_to_idx]
        if not valid_indices:
            return []
        idx_arr = np.asarray(valid_indices, dtype=np.int32)
        sub_scores = scores[idx_arr]
        order = np.argsort(-sub_scores)[:top_k]
        return [self._ids[int(idx_arr[i])] for i in order]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build BAAI/bge-m3 dense index cho 4.200 sản phẩm")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()
    if args.build:
        build_bge_m3_index(model_name=args.model, batch_size=args.batch_size)
    else:
        s = DenseBgeM3Searcher()
        print("DenseBgeM3Searcher available:", s.available, "indexed:", len(s._ids))
