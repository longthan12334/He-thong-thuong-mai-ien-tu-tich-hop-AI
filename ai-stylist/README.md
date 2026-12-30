# Aethelgard AI Stylist (`AI_styles`)

AI Stylist Agent độc lập cho sàn thương mại điện tử thời trang cao cấp **Aethelgard Mall**:
- **Hybrid RAG (BM25 + SQLite FTS5 + `BAAI/bge-m3` + Weighted RRF + Entity Priority Boost)** trên 4.200 sản phẩm & 12.240 biến thể (`Recall@10 = 100%`, `nDCG@10 = 0,9852` trên 60 truy vấn khó).
- **Kiến trúc 2 luồng (Fast Path + Tool Path)** + **Structured Session Memory** (tinh chỉnh ngân sách, thay món, đổi ý định, kiểm tra tồn kho size) + **3 lớp chống Prompt Injection**.
- **Chưng cất tri thức 32B → 14B & Huấn luyện 2 giai đoạn trên Kaggle `GPU T4 x2`:** Teacher Distillation bằng `Qwen/Qwen2.5-32B-Instruct-AWQ` (8 luồng song song) → Student `Qwen/Qwen2.5-14B-Instruct` (`rsLoRA r=64, α=128`, `NEFTune=5.0` → `DPO/RPO rpo_alpha=0.1`).
- **Trọng số đã huấn luyện:** lưu trữ tại GitHub Release [`v1-artifacts`](https://github.com/ducmanh-jr/AI_styles/releases/tag/v1-artifacts) (`stage2_dpo_lora.tar.gz`, 483,7 MB `float16`).

---

## Giao diện thực tế (AI Stylist Studio)

### 1. Giao diện khởi đầu & Bộ sưu tập gợi ý cùng nhà mốt
![Giao diện khởi đầu AI Stylist Studio và bộ sưu tập gợi ý cùng nhà mốt Givenchy](docs/images/ai_stylist_starter_collection.jpg)

### 2. Chọn phiên bản màu/size & Hoàn thiện bộ đồ
![Chọn phiên bản màu sắc và kích cỡ trước khi thêm vào bộ đồ](docs/images/ai_stylist_variant_picker.jpg)

### 3. Hội thoại tư vấn theo dịp mặc & gợi ý tinh chỉnh
![Hội thoại tư vấn phối đồ theo dịp mặc dự tiệc cưới ngoài trời](docs/images/ai_stylist_occasion_chat.jpg)

---

## Cấu trúc dự án

```text
ai-stylist/
├── boot.sh                      # Entrypoint 1 lệnh trên Kaggle (distill | sft | dpo | train | backup | eval | serve)
├── requirements.txt             # Danh sách phụ thuộc Python
├── README.md
├── core/                        # Tầng nền tảng dùng chung
│   ├── __init__.py
│   ├── catalog_tools.py         # Adapter SQLite read-only, schema dữ liệu & tool definitions
│   ├── collection_matcher.py    # Ghép bộ sưu tập 3 tầng (cùng mẫu, cùng hãng, hài hòa) & đổi món
│   ├── style_profile.py         # Hồ sơ cơ thể tùy chọn & ước lượng size châu Á (S/M/L/XL)
│   └── variants.py              # Đọc biến thể Size/Màu/Tồn kho thật từ ProductVariants
├── retrieval/                   # Tầng truy xuất thông tin (Hybrid RAG)
│   ├── __init__.py
│   ├── dense_bge_m3.py          # Dense semantic retriever (BAAI/bge-m3)
│   └── hybrid_rrf.py            # BM25 + FTS5 + BGE-M3 + Weighted RRF + Entity Priority Boost
├── agent/                       # Tầng tác tử hội thoại đa lượt
│   ├── __init__.py
│   ├── stylist_agent_v1.py      # Agent v1 (baseline)
│   └── stylist_agent_v2.py      # Agent v2 (Fast Path / Tool Path + Memory + 3-layer Guardrail)
├── data_engine/                 # Pipeline dữ liệu & chưng cất tri thức (Teacher 32B)
│   ├── __init__.py
│   ├── enrich_catalog.py        # Làm giàu thuộc tính & phát hiện sai lệch danh mục
│   ├── sample_utils.py          # Lấy mẫu đa dạng, loại rò rỉ eval, tạo cặp DPO negative
│   ├── build_sft_dpo_dataset.py # Sinh tập SFT/DPO tool-path & fallback
│   └── teacher_distill.py       # Chưng cất 1.500 mẫu SFT & DPO từ Qwen2.5-32B-Instruct-AWQ
├── training/                    # Huấn luyện QLoRA/rsLoRA 2 giai đoạn
│   ├── __init__.py
│   └── train_14b_t4x2.py        # Stage 1 SFT (assistant-only loss) -> Stage 2 DPO/RPO
├── serving/                     # Điều phối Kaggle, phục vụ vLLM, API cục bộ & sao lưu
│   ├── __init__.py
│   ├── .env.example             # Mẫu cấu hình URL Kaggle + API Key
│   ├── requirements.txt         # Phụ thuộc nhẹ cho máy cục bộ (FastAPI, Uvicorn, dotenv)
│   ├── cloud_bridge.py          # Kiểm tra sống/chết 3 tầng TryCloudflare + đọc/ghi serving/.env
│   ├── stylist_api.py           # FastAPI sidecar (port 8000) phục vụ API & 2 trang ẩn (/ & /cloud)
│   ├── web/                     # Web AI độc lập 2 trang (index.html, cloud.html, styles.css)
│   ├── kaggle_master_pipeline.py # Orchestrator cho build-bge, distill, train, backup, eval, serve
│   └── upload_github_release.py  # Tải lên / khôi phục artifact trên GitHub Release
├── eval/                        # Đánh giá chuẩn & báo cáo thực nghiệm
│   ├── __init__.py
│   ├── build_eval_suite.py
│   ├── build_hard_retrieval_eval.py
│   ├── eval_hard_retrieval.py
│   ├── gemini_baseline.py
│   ├── prose_quality.py
│   ├── run_benchmark.py
│   ├── suites/                  # Các bộ kiểm thử cố định (product-disjoint)
│   └── reports/                 # Báo cáo JSON kết quả benchmark
├── notebooks/                   # Kaggle Notebooks
│   ├── aethelgard_stylist_kaggle_t4x2.ipynb  # Notebook mẫu hướng dẫn
│   └── runs/                                 # Nhật ký các phiên chạy thực tế (đã ẩn secret)
│       └── kaggle_run_2026-12-29_dpo_serve_eval.ipynb
├── docs/                        # Tài liệu thiết kế, kế hoạch & ảnh giao diện
│   ├── KE_HOACH_AI_STYLIST_AGENT.md
│   └── images/                  # Ảnh chụp giao diện thực tế nhúng trong README
├── legacy/                      # Script v1 cũ (lưu đối chiếu lịch sử)
│   ├── README.md
│   ├── build_dataset.py
│   ├── eval_stylist.py
│   └── kaggle_train_and_serve.py
└── data/                        # CSDL SQLite, catalog làm giàu & dataset cục bộ
```

---

## Chạy 1 dòng duy nhất trên Kaggle (`GPU T4 x2`, bật `Internet`)

> **Lưu ý:** Dùng `export VAR=... && curl ... | sh` để biến môi trường được truyền qua dấu `|`.

### 1. Build Vector `BGE-M3` + Chưng cất 1.500 mẫu SFT & DPO (~1–1,5 giờ)
```bash
!curl -fsSL https://raw.githubusercontent.com/ducmanh-jr/AI_styles/main/boot.sh | sh -s -- distill
```

### 2. Huấn luyện (`SFT -> DPO` trên `Qwen2.5-14B-Instruct`, ~10,5 giờ tổng)
```bash
!export GH_TOKEN="<your-github-pat>" && curl -fsSL https://raw.githubusercontent.com/ducmanh-jr/AI_styles/main/boot.sh | sh -s -- train
```
*(Có thể chạy tách riêng từng giai đoạn bằng `sh -s -- sft`, `sh -s -- dpo`, hoặc sao lưu thủ công bằng `sh -s -- backup`.)*

### 3. Chấm điểm Benchmark cục bộ trên Kaggle (không cần `GH_TOKEN`)
```bash
# Chạy nhanh 20 ca (~25-30 phút)
!export EVAL_LIMIT=20 && curl -fsSL https://raw.githubusercontent.com/ducmanh-jr/AI_styles/main/boot.sh | sh -s -- eval

# Chạy FULL toàn bộ bộ kiểm thử (bỏ EVAL_LIMIT)
!curl -fsSL https://raw.githubusercontent.com/ducmanh-jr/AI_styles/main/boot.sh | sh -s -- eval
```

### 4. Phục vụ qua `vLLM 14B AWQ + LoRA` + `Cloudflare Tunnel` (không cần `GH_TOKEN`)
```bash
!export STYLIST_LLM_API_KEY="your-secret-key" && curl -fsSL https://raw.githubusercontent.com/ducmanh-jr/AI_styles/main/boot.sh | sh -s -- serve
```

### 5. Chạy AI Stylist API & trang kết nối Cloud ẩn trên máy cá nhân
```bash
pip install -r serving/requirements.txt
python serving/stylist_api.py --host 127.0.0.1 --port 8000
```
- **API & Web AI độc lập:** `http://localhost:8000/` (đồng thời được nhúng vào trang chi tiết sản phẩm của web chính `frontend/`).
- **Trang kết nối Cloud (ẩn riêng):** `http://localhost:8000/cloud` — dán link `https://...trycloudflare.com` để lưu vào `serving/.env` và bật Mức 2.
