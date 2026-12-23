"""
Bước 1 (Làm lại thật kỹ): Bộ truy vấn truy hồi tiếng Việt ĐA DẠNG, TỰ NHIÊN, KHÔNG LẶP MẪU
để đo trung thực Recall@10 và nDCG@10 (tránh điểm ảo từ bộ 10 mẫu lặp cũ).

Mỗi câu hỏi mô phỏng cách khách hàng Việt Nam hỏi thật trên sàn Aethelgard Mall:
- Có câu mô tả theo dịp/phong cách (ẩn dụ, không chứa từ khóa tiếng Anh)
- Có câu nhắc tên thương hiệu cụ thể (Gucci, Prada, LEMAIRE, Vivienne Westwood, Dunst...)
- Có câu kết hợp nhiều ràng buộc (màu + giá + loại món)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUT_PATH = Path(__file__).resolve().parent / "suites" / "retrieval_queries_hard.jsonl"

# 60 truy vấn độc lập hoàn toàn (không lặp lại template)
HARD_RETRIEVAL_QUERIES: list[dict[str, Any]] = [
    # --- Category 1: Giày Dép & Sneaker (10 câu) ---
    {"id": "hret_001", "query": "đôi giày thể thao trắng tối giản đi hằng ngày", "categoryId": 1, "color": "Trắng", "maxPrice": 10_000_000, "expectedKeywords": ["sneaker"]},
    {"id": "hret_002", "query": "boot da cổ cao màu đen phong cách cá tính", "categoryId": 1, "color": "Đen", "maxPrice": None, "expectedKeywords": ["boot"]},
    {"id": "hret_003", "query": "giày lười đi làm công sở màu nâu", "categoryId": 1, "color": "Nâu", "maxPrice": 20_000_000, "expectedKeywords": ["loafer", "moccasin", "slip"]},
    {"id": "hret_004", "query": "giày da buộc dây lịch lãm dự sự kiện", "categoryId": 1, "color": "Đen", "maxPrice": None, "expectedKeywords": ["derby", "oxford", "lace"]},
    {"id": "hret_005", "query": "sneaker Vans cổ điển giá mềm dưới 3 triệu", "categoryId": 1, "brand": "Vans", "maxPrice": 3_000_000, "expectedKeywords": ["vans", "sneaker"]},
    {"id": "hret_006", "query": "giày adidas màu trắng kem đi dạo phố", "categoryId": 1, "brand": "adidas", "maxPrice": 8_000_000, "expectedKeywords": ["adidas", "sneaker"]},
    {"id": "hret_007", "query": "sandal hoặc dép da sang trọng đi biển nghỉ dưỡng", "categoryId": 1, "maxPrice": 15_000_000, "expectedKeywords": ["sandal", "slide", "mule", "clog"]},
    {"id": "hret_008", "query": "giày cao gót hoặc boot gót nhọn đi tiệc tối", "categoryId": 1, "color": "Đen", "maxPrice": None, "expectedKeywords": ["heel", "pump", "boot"]},
    {"id": "hret_009", "query": "đôi boots Guidi thủ công màu đen", "categoryId": 1, "brand": "Guidi", "maxPrice": None, "expectedKeywords": ["guidi", "boot"]},
    {"id": "hret_010", "query": "giày sneaker xanh hoặc màu nổi tạo điểm nhấn", "categoryId": 1, "maxPrice": 15_000_000, "expectedKeywords": ["sneaker"]},

    # --- Category 2: Trang Phục & Quần Áo (15 câu) ---
    {"id": "hret_011", "query": "áo khoác blazer đen mặc đi họp quan trọng", "categoryId": 2, "color": "Đen", "maxPrice": 30_000_000, "expectedKeywords": ["blazer"]},
    {"id": "hret_012", "query": "quần âu ống rộng xếp ly màu xám đi làm", "categoryId": 2, "color": "Xám", "maxPrice": 10_000_000, "expectedKeywords": ["trouser", "pant"]},
    {"id": "hret_013", "query": "sơ mi cotton màu xám hoặc kẻ sọc lịch sự", "categoryId": 2, "maxPrice": 8_000_000, "expectedKeywords": ["shirt"]},
    {"id": "hret_014", "query": "áo phao lông vũ giữ ấm đi du lịch xứ lạnh", "categoryId": 2, "maxPrice": 15_000_000, "expectedKeywords": ["down", "jacket", "puffer", "coat"]},
    {"id": "hret_015", "query": "váy đầm dài màu đen mặc dự tiệc tối sang trọng", "categoryId": 2, "color": "Đen", "maxPrice": 20_000_000, "expectedKeywords": ["dress"]},
    {"id": "hret_016", "query": "áo hoodie đen form rộng mặc streetwear cuối tuần", "categoryId": 2, "color": "Đen", "maxPrice": 10_000_000, "expectedKeywords": ["hoodie", "sweatshirt"]},
    {"id": "hret_017", "query": "áo thun trắng cơ bản dễ mặc bên trong blazer", "categoryId": 2, "color": "Trắng", "maxPrice": 5_000_000, "expectedKeywords": ["t-shirt", "tee"]},
    {"id": "hret_018", "query": "quần jean denim bụi bặm cá tính", "categoryId": 2, "maxPrice": 15_000_000, "expectedKeywords": ["jean", "denim"]},
    {"id": "hret_019", "query": "áo len dệt kim hoặc cardigan mặc mùa thu nhẹ nhàng", "categoryId": 2, "maxPrice": 15_000_000, "expectedKeywords": ["sweater", "cardigan", "knit", "pullover"]},
    {"id": "hret_020", "query": "áo khoác dạ dáng dài phong cách Old Money", "categoryId": 2, "maxPrice": 40_000_000, "expectedKeywords": ["coat", "trench", "overcoat", "wool"]},
    {"id": "hret_021", "query": "trang phục xếp ly của Issey Miyake", "categoryId": 2, "brand": "ISSEY MIYAKE", "maxPrice": None, "expectedKeywords": ["pleats", "issey"]},
    {"id": "hret_022", "query": "áo khoác gió The North Face mặc đi phượt", "categoryId": 2, "brand": "The North Face", "maxPrice": 10_000_000, "expectedKeywords": ["jacket", "fleece"]},
    {"id": "hret_023", "query": "quần chino màu xanh rêu hoặc be mặc smart casual", "categoryId": 2, "maxPrice": 10_000_000, "expectedKeywords": ["trouser", "chino", "pant"]},
    {"id": "hret_024", "query": "váy midi màu nổi đi tiệc cưới ban ngày", "categoryId": 2, "maxPrice": 20_000_000, "expectedKeywords": ["dress"]},
    {"id": "hret_025", "query": "áo khoác denim phong cách Diesel", "categoryId": 2, "brand": "Diesel", "maxPrice": None, "expectedKeywords": ["diesel", "jacket", "blazer", "denim"]},

    # --- Category 3: Túi Xách & Balo (12 câu) ---
    {"id": "hret_026", "query": "túi da đeo chéo màu đen đựng tài liệu đi làm", "categoryId": 3, "color": "Đen", "maxPrice": 10_000_000, "expectedKeywords": ["messenger", "laptop", "reporter", "bag"]},
    {"id": "hret_027", "query": "túi cầm tay nhỏ gọn dự tiệc cưới buổi tối", "categoryId": 3, "maxPrice": 10_000_000, "expectedKeywords": ["clutch", "mini", "pouch"]},
    {"id": "hret_028", "query": "túi tote vải rộng rãi đi cafe cuối tuần dưới 3 triệu", "categoryId": 3, "maxPrice": 3_000_000, "expectedKeywords": ["tote"]},
    {"id": "hret_029", "query": "túi xách hình học BAO BAO ISSEY MIYAKE", "categoryId": 3, "brand": "BAO BAO", "maxPrice": None, "expectedKeywords": ["bao bao", "tote", "bag"]},
    {"id": "hret_030", "query": "túi đeo vai tối giản phong cách Pháp LEMAIRE", "categoryId": 3, "brand": "LEMAIRE", "maxPrice": None, "expectedKeywords": ["lemaire", "bag", "croissant"]},
    {"id": "hret_031", "query": "balo màu đen đi công tác ngắn ngày", "categoryId": 3, "color": "Đen", "maxPrice": 15_000_000, "expectedKeywords": ["backpack"]},
    {"id": "hret_032", "query": "túi xách màu nâu đất phối đồ mùa thu", "categoryId": 3, "color": "Nâu", "maxPrice": 15_000_000, "expectedKeywords": ["bag", "tote", "clutch"]},
    {"id": "hret_033", "query": "túi đeo chéo nhỏ gọn đi dạo phố dưới 5 triệu", "categoryId": 3, "maxPrice": 5_000_000, "expectedKeywords": ["crossbody", "reporter", "pouch", "bag"]},
    {"id": "hret_034", "query": "túi da đựng laptop Lacoste hoặc BOSS", "categoryId": 3, "color": "Đen", "maxPrice": 10_000_000, "expectedKeywords": ["laptop", "messenger", "bag"]},
    {"id": "hret_035", "query": "túi mini màu trắng kem nữ tính", "categoryId": 3, "color": "Trắng", "maxPrice": 10_000_000, "expectedKeywords": ["mini", "tote", "bag"]},
    {"id": "hret_036", "query": "túi kẹp nách màu đen sang chảnh đi hẹn hò", "categoryId": 3, "color": "Đen", "maxPrice": 15_000_000, "expectedKeywords": ["shoulder", "clutch", "bag"]},
    {"id": "hret_037", "query": "túi xách A.P.C. thiết kế tinh gọn", "categoryId": 3, "brand": "A.P.C.", "maxPrice": None, "expectedKeywords": ["a.p.c.", "bag", "tote"]},

    # --- Category 4: Kính Mát & Mắt Kính (8 câu) ---
    {"id": "hret_038", "query": "kính râm gọng vuông màu đen hiệu Gucci", "categoryId": 4, "brand": "Gucci", "color": "Đen", "maxPrice": 12_000_000, "expectedKeywords": ["gucci", "sunglasses"]},
    {"id": "hret_039", "query": "kính mắt mèo sang chảnh đi tiệc ngoài trời", "categoryId": 4, "maxPrice": 12_000_000, "expectedKeywords": ["cateye", "cat-eye", "sunglasses"]},
    {"id": "hret_040", "query": "kính mát gọng màu be sáng đi du lịch hè", "categoryId": 4, "maxPrice": 12_000_000, "expectedKeywords": ["sunglasses", "glasses"]},
    {"id": "hret_041", "query": "mắt kính Givenchy gọng đen tối giản", "categoryId": 4, "brand": "Givenchy", "color": "Đen", "maxPrice": None, "expectedKeywords": ["givenchy", "sunglasses", "glasses"]},
    {"id": "hret_042", "query": "kính gọng mảnh thanh lịch đi làm", "categoryId": 4, "maxPrice": 15_000_000, "expectedKeywords": ["glasses", "optical", "sunglasses", "frame"]},
    {"id": "hret_043", "query": "kính mát màu nâu hổ phách phong cách retro", "categoryId": 4, "maxPrice": 15_000_000, "expectedKeywords": ["sunglasses", "tortoise", "brown"]},
    {"id": "hret_044", "query": "kính râm thể thao phối đồ streetwear", "categoryId": 4, "maxPrice": 12_000_000, "expectedKeywords": ["sunglasses"]},
    {"id": "hret_045", "query": "kính mát hàng hiệu dưới 8 triệu", "categoryId": 4, "maxPrice": 8_000_000, "expectedKeywords": ["sunglasses"]},

    # --- Category 5: Phụ Kiện & Đồ Da (8 câu) ---
    {"id": "hret_046", "query": "thắt lưng da bò màu nâu cổ điển phối quần âu", "categoryId": 5, "color": "Nâu", "maxPrice": 6_000_000, "expectedKeywords": ["belt"]},
    {"id": "hret_047", "query": "dây nịt da màu đen mặc công sở lịch lãm", "categoryId": 5, "color": "Đen", "maxPrice": 6_000_000, "expectedKeywords": ["belt"]},
    {"id": "hret_048", "query": "ví da nhỏ gọn hoặc đựng thẻ cao cấp", "categoryId": 5, "maxPrice": 8_000_000, "expectedKeywords": ["wallet", "card"]},
    {"id": "hret_049", "query": "mũ lưỡi trai hoặc mũ len giữ ấm mùa đông", "categoryId": 5, "maxPrice": 6_000_000, "expectedKeywords": ["cap", "beanie", "hat"]},
    {"id": "hret_050", "query": "khăn choàng cổ mùa đông sang trọng", "categoryId": 5, "maxPrice": 10_000_000, "expectedKeywords": ["scarf"]},
    {"id": "hret_051", "query": "đồng hồ đeo tay phong cách streetwear", "categoryId": 5, "maxPrice": 15_000_000, "expectedKeywords": ["watch"]},
    {"id": "hret_052", "query": "phụ kiện thắt lưng BOSS màu đen", "categoryId": 5, "brand": "BOSS", "maxPrice": 5_000_000, "expectedKeywords": ["boss", "belt"]},
    {"id": "hret_053", "query": "móc khóa hoặc phụ kiện đồ da nhỏ làm quà tặng", "categoryId": 5, "maxPrice": 5_000_000, "expectedKeywords": ["keychain", "charm", "wallet", "card", "belt"]},

    # --- Category 6: Trang Sức Cao Cấp (7 câu) ---
    {"id": "hret_054", "query": "khuyên tai ngọc trai nữ tính dự tiệc cưới", "categoryId": 6, "maxPrice": 10_000_000, "expectedKeywords": ["pearl", "earring"]},
    {"id": "hret_055", "query": "dây chuyền mặt mảnh cá tính phối áo phông đen", "categoryId": 6, "maxPrice": 6_000_000, "expectedKeywords": ["necklace", "pendant"]},
    {"id": "hret_056", "query": "trang sức Vivienne Westwood biểu tượng", "categoryId": 6, "brand": "Vivienne Westwood", "maxPrice": None, "expectedKeywords": ["vivienne", "earring", "necklace", "bracelet", "ring"]},
    {"id": "hret_057", "query": "vòng tay kim loại tối giản đeo đi làm", "categoryId": 6, "maxPrice": 8_000_000, "expectedKeywords": ["bracelet", "cuff", "bangle"]},
    {"id": "hret_058", "query": "nhẫn bạc phong cách thiết kế độc bản", "categoryId": 6, "maxPrice": 10_000_000, "expectedKeywords": ["ring"]},
    {"id": "hret_059", "query": "bông tai Simone Rocha sang trọng", "categoryId": 6, "brand": "Simone Rocha", "maxPrice": None, "expectedKeywords": ["simone rocha", "earring"]},
    {"id": "hret_060", "query": "trang sức Justine Clenquet giá dưới 4 triệu", "categoryId": 6, "brand": "Justine Clenquet", "maxPrice": 4_000_000, "expectedKeywords": ["justine", "earring", "necklace", "bracelet"]},
]


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for row in HARD_RETRIEVAL_QUERIES:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Wrote {len(HARD_RETRIEVAL_QUERIES)} hard non-repeating retrieval queries -> {OUT_PATH}")


if __name__ == "__main__":
    main()
