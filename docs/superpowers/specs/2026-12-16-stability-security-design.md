# Thiết kế: Ổn định + Bảo mật (nội bộ LAN/VPN)

Ngày: 2026-12-16
Trạng thái: Đã duyệt thiết kế, chờ kế hoạch triển khai.

## Bối cảnh

Chatbot hỏi–đáp nội quy công ty: FastAPI + LangChain + Ollama, nạp nguyên văn
tài liệu vào context, lưu lịch sử SQLite, cache JSON theo hash tài liệu, streaming
qua `text/plain`, frontend vanilla JS không build.

Môi trường triển khai: **nội bộ LAN/VPN** (chỉ nhân viên trong mạng dùng) → mức
bảo mật nhẹ là đủ, nhưng cần vá các lỗ hổng đúng/bảo mật trước khi làm tính năng.

Đây là hạng mục đầu tiên ("3 vấn đề đỏ"). Các hạng mục khác (SSE + trích dẫn thật,
gap analysis cho HR, RAG lai) giữ lại làm sau, không bỏ.

## Mục tiêu

1. Sửa LLM gọi đồng bộ chặn event loop.
2. Vá cấu hình CORS sai/mở toang.
3. Thêm API key chung, rate-limit nhẹ, và session ký HMAC chống đọc chéo lịch sử.

## Phi mục tiêu

- Không làm login/auth theo từng người dùng (môi trường nội bộ, dùng API key chung).
- Không chuyển streaming sang SSE ở hạng mục này (để hạng mục sau).
- Không đụng RAG / trích dẫn / dashboard.

## Thiết kế chi tiết

### 1. Fix blocking event loop

- `/ask` hiện gọi `llm.invoke()` đồng bộ trong `async def`, chặn event loop khi
  có nhiều request đồng thời. Bọc lời gọi LLM bằng
  `fastapi.concurrency.run_in_threadpool`. Các lời gọi `storage.*` (SQLite, rất
  nhanh) cũng bọc để nhất quán.
- `/ask_stream` dùng sync-generator trong `StreamingResponse`; Starlette đã tự
  chạy sync-generator trong threadpool. **Xác nhận lại hành vi này**; nếu đúng thì
  giữ nguyên, không sửa thừa.

### 2. Vá CORS

- Thêm env `ALLOWED_ORIGINS` (danh sách phân tách bằng dấu phẩy), mặc định
  `http://localhost:8000,http://127.0.0.1:8000`.
- Dùng API key qua header (không dùng cookie) → `allow_credentials=False`.
- Giới hạn `allow_methods` và `allow_headers` theo nhu cầu thật (POST/GET,
  `Content-Type`, `X-API-Key`). Bỏ toàn bộ `"*"`.

### 3. API key chung

- Env `API_KEY`.
  - Có đặt → các endpoint `/ask`, `/ask_stream`, `/history` yêu cầu header
    `X-API-Key` khớp, so sánh bằng `hmac.compare_digest` (chống timing attack).
    Sai/thiếu → `401`.
  - Bỏ trống → mở hết (tiện chạy local/dev).
- `/health` và `/` (web UI) luôn mở.
- Triển khai bằng một FastAPI dependency dùng chung.

### 4. Rate-limit nhẹ (không thêm thư viện)

- Bộ giới hạn **fixed-window** theo client (API key nếu có, ngược lại theo IP),
  viết thuần Python, in-memory — đúng tinh thần tối giản của `storage.py`.
- Env `RATE_LIMIT_PER_MINUTE`, mặc định `30`. Giá trị `0` = tắt rate-limit.
- Vượt ngưỡng → `429` kèm thông báo. Áp cho `/ask` và `/ask_stream`.
- Cấu trúc: dict `client -> (window_start_epoch_minute, count)` có khoá threading.

### 5. Session ký HMAC (chống đọc chéo lịch sử)

Hiện `session_id` do client tự sinh (UUID trong localStorage); ai biết id người
khác có thể đọc lịch sử của họ qua `/history/{id}`. Khắc phục bằng chữ ký HMAC.

- Token session dạng `<uuid>.<hmac>` với `hmac = HMAC-SHA256(SESSION_SECRET, uuid)`
  (hex, có thể cắt ngắn gọn). Env `SESSION_SECRET`; nếu trống → sinh ngẫu nhiên
  một lần theo tiến trình kèm log cảnh báo (restart sẽ làm mất session cũ; khuyến
  nghị đặt cố định trong `.env`).
- Hai hàm thuần: `issue_session() -> str` và `verify_session(token) -> bool`.
- **Backend:**
  - `session_id` trong request body là optional. Nếu thiếu hoặc chữ ký sai →
    server cấp token mới hợp lệ và dùng nó cho lượt này.
  - `GET /history/{session_id}`: verify chữ ký trước. Sai → `403`.
  - Trả token (mới hoặc đã xác thực) về client:
    - `/ask`: trong body JSON (`session_id`).
    - `/ask_stream`: qua header phản hồi `X-Session-Id` (vì body là plain text).
- **Frontend (`static/script.js`):**
  - Bỏ sinh UUID ở client. Lấy session từ server: đọc `X-Session-Id` (stream)
    hoặc `session_id` trong body (`/ask`), rồi lưu localStorage.
  - `loadHistory` chỉ chạy nếu đã có id lưu sẵn; chưa có → hiện welcome.
  - Nút "Mới": xoá id local; lần gửi kế server sẽ cấp id mới.
  - Gửi kèm header `X-API-Key` nếu được cấu hình (đọc từ đâu: xem Mở).

## Kiến trúc / module

- **Mới `app/security.py`** — đơn vị độc lập, DOM-free, dễ test:
  - `require_api_key` (FastAPI dependency).
  - `issue_session()`, `verify_session(token)`.
  - `RateLimiter` (class in-memory) + dependency `rate_limit`.
  - Mỗi hàm có đầu vào/ra rõ ràng, test được không cần dựng server.
- `app/main.py` — chỉ wiring: thêm CORS từ env, gắn dependencies vào route, cấp/
  xác thực session, set header `X-Session-Id`.
- `static/script.js` — lấy session từ server thay vì tự sinh.
- `.env.example` + `README.md` — tài liệu hoá biến mới.

## Luồng dữ liệu (ví dụ lượt hỏi đầu, có API key)

1. Client POST `/ask_stream` kèm `X-API-Key`, không có `session_id`.
2. `require_api_key` pass → `rate_limit` pass.
3. `session_id` trống → `issue_session()` tạo token ký.
4. LLM stream câu trả lời (threadpool), lưu lịch sử gắn với session đã ký.
5. Response set header `X-Session-Id: <token>`; client lưu localStorage.
6. Lần sau client gửi lại token đó; `/history` verify chữ ký trước khi trả.

## Xử lý lỗi

- Thiếu/sai API key → `401`. Vượt rate-limit → `429`. Session sai chữ ký ở
  `/history` → `403`. Lỗi LLM → `500` (giữ hành vi hiện tại).
- `SESSION_SECRET` trống → vẫn chạy được (secret tạm theo tiến trình) + cảnh báo.

## Kiểm thử (TDD — viết test trước)

Pytest mới:
- `issue_session()` tạo token mà `verify_session()` chấp nhận; token bị sửa/bịa →
  `verify_session()` từ chối.
- Dependency API key: không cấu hình → cho qua; cấu hình + đúng key → qua; sai/
  thiếu → 401.
- Rate limiter: trong ngưỡng → qua; vượt → 429; cửa sổ mới → reset; `0` → tắt.
- CORS: preflight từ origin được phép có header đúng; origin lạ không được phép.
- `/history` với token chữ ký hợp lệ → 200; token bịa → 403.

Cập nhật `tests/test_api.py` cho luồng `/history` cần chữ ký và `/ask` trả session
đã ký. Frontend: bổ sung/giữ test Node cho phần logic thuần nếu phát sinh.

## Quyết định về API key và web UI

- Mặc định `API_KEY` **để trống** — ranh giới bảo mật thật của môi trường nội bộ
  là VPN/LAN. Khi trống, web UI và API chạy bình thường không cần key.
- Khi admin đặt `API_KEY` để khoá truy cập chương-trình từ ngoài: web UI (tĩnh,
  cùng origin) đọc key từ `localStorage['chat_api_key']` và gắn vào header
  `X-API-Key`; nếu không có thì không gắn. **Không** nhúng cứng key vào JS. Việc
  nhập key vào `localStorage` (hoặc một ô settings) có thể bổ sung sau — ngoài
  phạm vi hạng mục này.
