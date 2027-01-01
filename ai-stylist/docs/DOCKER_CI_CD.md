# Docker và CI/CD cho AI Stylist

## Khởi chạy 3 dịch vụ

Từ thư mục gốc repository:

```bash
docker compose up --build --wait --wait-timeout 180
python scripts/check-compose-smoke.py
```

- Backend .NET: `http://localhost:5000/api`.
- Frontend: `http://localhost:3001`.
- AI Stylist chạy nội bộ tại `http://ai-stylist:8000`; trình duyệt truy cập bằng các đường dẫn cùng origin `/stylist-api/api/ai/...` do Next.js proxy. Health check qua `http://localhost:3001/stylist-api/health`.
- Dùng `sqlite_data:/app/data:ro` cho Stylist, chung volume với Backend. Chỉ Backend ghi CSDL. Catalog là ảnh chụp tại lúc khởi động; sau cập nhật lớn cần `docker compose restart ai-stylist`. Backend vẫn là nguồn có thẩm quyền cho đơn hàng và tồn kho khi mua.
- Docker sử dụng chế độ CPU, BM25/FTS5/RRF. Không tự tải BGE-M3, trọng số Qwen hoặc chạy huấn luyện. LLM cloud tùy chọn qua `STYLIST_LLM_BASE_URL`, `STYLIST_LLM_API_KEY`, `STYLIST_LLM_MODEL` trong `.env`/`.env.production`; không cấu hình vẫn hoạt động offline. Cập nhật cấu hình bằng `docker compose up -d ai-stylist`.
- Không publish cổng 8000 ra host hoặc proxy các endpoint quản trị cloud. Chế độ container vô hiệu hóa quản trị cloud và CORS trực tiếp (proxy cùng origin); chạy local bằng `start-all.cmd` giữ hành vi trước đó.

## Kiểm thử cục bộ

```bash
python -m pip install -r ai-stylist/serving/requirements-test.txt
python -m unittest discover -s ai-stylist/tests -v
python scripts/test_compose_smoke.py
```

Test dùng bản sao CSDL seed, chặn gọi mạng và kiểm tra readiness, API danh mục, starter, chat offline, maintenance, guardrail và việc tắt quản trị cloud. Smoke test xác minh cả Backend, Frontend và readiness của AI qua proxy Frontend.

## CI/CD

CI thêm job `ai-stylist-ci` chạy compileall + unittest Python. Docker Compose smoke test phụ thuộc cả 3 job kiểm tra. CD dùng workflow CI tái sử dụng làm cổng kiểm soát, sau đó phát hành 3 image (`backend`, `frontend`, `ai-stylist`) lên GHCR; thất bại bất cứ image nào làm CD thất bại. Workflow chưa tự SSH deploy VPS.
