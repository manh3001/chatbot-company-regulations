# Thiết kế: Gap Analysis cho HR

Ngày: 2026-12-16
Trạng thái: Đã duyệt thiết kế, chờ kế hoạch triển khai.

## Bối cảnh

Chatbot hỏi–đáp nội quy công ty (FastAPI + Ollama + vanilla JS). Nhóm 1 (bảo mật)
và nhóm 2 (SSE + trích dẫn thật) đã xong. Đây là nhóm 3 — biến chatbot từ công cụ
tra cứu thành công cụ *cải thiện chính sách*: cho HR thấy nhân viên đang hỏi gì mà
nội quy chưa quy định, và câu trả lời nào bị đánh giá kém.

Bot trả đúng câu canonical `"Không có thông tin trong nội quy."` khi nội quy không
bao phủ (theo prompt trong `app/rag_chain.py`). Trích dẫn đã được map server-side
qua `app/rules.resolve_citation` (nhóm 2).

## Mục tiêu

1. Thu thập phản hồi 👍/👎 cho từng câu trả lời.
2. Dashboard HR: thống kê tổng quan, top câu "không có thông tin", câu bị 👎 gần
   đây, lọc theo khoảng thời gian.
3. Bảo vệ dashboard bằng khoá admin riêng.

## Phi mục tiêu

- Không làm RAG/retrieval (nhóm sau).
- Không phân quyền theo từng người dùng (dùng ADMIN_KEY chung cho HR).
- Không auto-sửa nội quy; dashboard chỉ để đọc/phân tích.

## Mô hình dữ liệu & thu thập

- **Phản hồi:** thêm cột `rating` (NULL / 1 / -1) vào bảng `turns`. Migration:
  trong `_get_conn`, kiểm tra `PRAGMA table_info(turns)` và `ALTER TABLE turns ADD
  COLUMN rating INTEGER` nếu chưa có (tương thích DB cũ).
- **`storage` bổ sung:**
  - `add_turn(...)` trả về `turn_id` (`cursor.lastrowid`).
  - `set_rating(turn_id: int, rating: int) -> bool` — cập nhật, trả True nếu có
    hàng bị sửa.
  - `all_turns(since_ts: str | None = None) -> list[dict]` — trả mọi lượt
    `{id, question, answer, rating, timestamp}`, lọc `timestamp >= since_ts` nếu có.
  - `get_history` trả thêm `id` mỗi lượt.
- **Phơi `turn_id`:** `/ask` body, `event: meta` của SSE, mỗi lượt `/history` kèm
  `id` để frontend gửi phản hồi.
- **Lọc thời gian:** dựa trên `timestamp` (`%Y-%m-%d %H:%M:%S`, sắp xếp theo chuỗi
  đúng thứ tự). `days=N` → `since_ts` = (nay - N ngày) định dạng cùng kiểu.

## Module phân tích — `app/analytics.py` (mới, thuần)

- `NO_INFO = "Không có thông tin trong nội quy."` (hằng số, so khớp sau khi
  `.strip()`).
- `summarize(turns: list[dict], sections: list[dict], top_n: int = 10) -> dict`:
  - `stats`: `{total, no_info, no_info_rate, up, down, no_citation}` — đếm trên
    `turns`. `no_info` = số lượt answer.strip() == NO_INFO; `no_citation` = số lượt
    `rules.resolve_citation(answer, sections)[1] is None`; `up`/`down` từ `rating`.
    `no_info_rate` làm tròn 3 chữ số, 0 nếu `total == 0`.
  - `top_gaps`: gom các lượt **no-info** theo câu hỏi chuẩn hoá (gộp khoảng trắng,
    lower), mỗi mục `{question, count}` (dùng câu hỏi gốc đại diện là lần xuất hiện
    đầu), sắp giảm dần theo `count`, cắt `top_n`.
  - `recent_negatives`: các lượt `rating == -1`, mới nhất trước, mỗi mục
    `{question, answer, timestamp}`, cắt `top_n`.
- Thuần, không phụ thuộc web/DB — test offline. `storage` chỉ lo truy vấn thô; lọc
  thời gian truyền vào qua `all_turns(since_ts)` trước khi gọi `summarize`.
- Lý do tổng hợp bằng Python thay vì SQL: dễ test offline, DB nội bộ nhỏ.
- `top_gaps` chỉ dùng tín hiệu no-info (rõ nhất cho "thiếu quy định"); `source=null`
  giữ ở dạng số `no_citation` trong `stats` để tránh nhiễu từ câu chào hỏi.

## API & bảo vệ

- **`POST /feedback`** (user): body `{turn_id: int, rating: "up" | "down"}` →
  `storage.set_rating(turn_id, 1|-1)`. Bảo vệ bằng `require_api_key` + `rate_limit`
  (như `/ask`). `rating` ngoài {"up","down"} → 400. `turn_id` không tồn tại → 404.
- **`GET /admin/stats?days=N`** (HR): `days` tùy chọn (số nguyên dương; thiếu/0/
  không hợp lệ → tất cả). Trả dict `summarize(all_turns(since_ts), SECTIONS)`.
  Bảo vệ bằng `require_admin_key` mới.
- **`GET /admin`**: trả `static/admin.html` (FileResponse). Trang tĩnh; dữ liệu lấy
  qua `/admin/stats` có khoá.

### `require_admin_key` (trong `app/security.py`)
- `async def require_admin_key(x_admin_key: str | None = Header(default=None))`:
  đọc env `ADMIN_KEY`. **Nếu trống → 503** (dashboard chưa cấu hình, chặn hết —
  khác `API_KEY` vì dashboard nhạy cảm, không được mở mặc định). Có giá trị →
  so khớp `hmac.compare_digest`, sai/thiếu → 401.

## Frontend

- **Chat (`script.js`):** trong `finalize(answer, timestamp, source, turnId)` thêm
  2 nút 👍/👎 trong `message-meta`. Bấm → `POST /feedback {turn_id, rating}` (kèm
  `apiKeyHeaders()`); thành công → làm nổi nút đã chọn, khoá 2 nút. `turnId` lấy từ
  `meta.turn_id` (stream) hoặc `turn.id` (history). Lượt không có `turnId` (vd lỗi)
  → không hiện nút.
- **Dashboard `static/admin.html` + `static/admin.js` + style trong `style.css`:**
  - Ô nhập ADMIN_KEY (lưu `localStorage['chat_admin_key']`), nút chọn khoảng
    (7 ngày / 30 ngày / tất cả).
  - Gọi `GET /admin/stats?days=` với header `X-Admin-Key`. 401/503 → hiện thông
    báo nhắc nhập/cấu hình khoá.
  - 3 khối: thống kê tổng quan (total, no-info + tỉ lệ, 👍/👎, thiếu trích dẫn);
    bảng top câu "không có thông tin" (câu hỏi + số lần); danh sách câu bị 👎 (câu
    hỏi + trả lời + thời gian). Render text an toàn (textContent), tông theo CSS
    hiện có.

## Xử lý lỗi

- `/feedback`: rating sai → 400; turn_id không có → 404; thiếu/sai API key → 401.
- `/admin/stats`: `ADMIN_KEY` trống → 503; sai/thiếu `X-Admin-Key` → 401.
- `summarize` với `total == 0` → mọi số 0, danh sách rỗng (không chia cho 0).
- Migration chạy idempotent; DB cũ không có `rating` vẫn nâng cấp êm.

## Kiểm thử (TDD — viết test trước)

Python (pytest):
- `analytics.summarize`: đếm no-info/👍/👎/no_citation đúng; `top_gaps` gom theo câu
  chuẩn hoá + xếp theo tần suất + cắt `top_n`; `recent_negatives` đúng thứ tự;
  danh sách rỗng → zero an toàn.
- `storage`: `add_turn` trả id tăng dần; `set_rating` cập nhật đúng + trả False khi
  id không tồn tại; `all_turns(since_ts)` lọc đúng; `get_history` có `id`.
- `security.require_admin_key`: trống → 503; đúng khoá → qua; sai/thiếu → 401.
- API: `/ask` & `/history` có `id`; SSE `meta` có `turn_id`; `/feedback` cập nhật
  rating (401 khi API_KEY bật mà thiếu; 400 rating sai; 404 id lạ); `/admin/stats`
  (503 khi chưa cấu hình; 401 sai khoá; cấu trúc đúng khi có khoá).

Frontend (node:test): nếu tách được logic thuần (vd dựng tham số truy vấn) thì thêm
test; dashboard & nút feedback DOM kiểm thử thủ công.

## File ảnh hưởng

- Create: `app/analytics.py`, `static/admin.html`, `static/admin.js`,
  `tests/test_analytics.py`.
- Modify: `app/storage.py` (rating, migration, set_rating, all_turns, id),
  `app/security.py` (require_admin_key), `app/main.py` (turn_id phơi ra, /feedback,
  /admin/stats, /admin), `static/script.js` (nút feedback),
  `static/style.css` (nút feedback + dashboard), `tests/test_api.py`,
  `tests/test_security.py`, `README.md` (ADMIN_KEY + dashboard).
- `.env.example`: thêm `ADMIN_KEY`.
