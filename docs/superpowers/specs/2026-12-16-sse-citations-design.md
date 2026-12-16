# Thiết kế: SSE + Trích dẫn thật

Ngày: 2026-12-16
Trạng thái: Đã duyệt thiết kế, chờ kế hoạch triển khai.

## Bối cảnh

Chatbot hỏi–đáp nội quy công ty (FastAPI + Ollama + vanilla JS). Nhóm 1 (ổn định +
bảo mật) đã merge vào `main`. Đây là nhóm 2 trong lộ trình.

Hiện trạng streaming/citation:
- `/ask_stream` gửi token plain-text (`text/plain`); session trả qua header
  `X-Session-Id`.
- Citation: LLM được nhắc in dòng cuối `Nguồn: <tên mục>`; frontend (`lib.js`
  `parseCitation`) tự tách chuỗi để lấy nguồn. Mong manh: phụ thuộc định dạng LLM,
  và chỉ hiển thị tên mục chứ không có nội dung mục gốc.

Tài liệu `data/company_rules.txt` có cấu trúc mục sạch: 11 mục dạng `# N. Tiêu đề`
ngăn bằng `---`, phía trên có phần `## Mục lục` (không phải nội dung mục).

## Mục tiêu

1. Chuyển `/ask_stream` sang **SSE framing** có cấu trúc (`text/event-stream`),
   gửi kèm metadata (session, timestamp, nguồn) thay cho header + parse client.
2. **Trích dẫn thật**: server map mục LLM trích dẫn về mục có thật trong tài liệu,
   gửi kèm nội dung mục; frontend hiện chip "Nguồn" bấm mở **accordion inline**
   hiển thị đúng đoạn nội quy gốc. Áp dụng cho cả câu trả lời mới và lịch sử khôi phục.

## Phi mục tiêu

- Không làm retrieval/RAG để tự chọn mục (đó là nhóm 3). Vẫn dựa vào mục do LLM
  trích, chỉ **xác thực + map** về mục thật.
- Không hỗ trợ nhiều nguồn/offset trong một câu trả lời (YAGNI cho tài liệu nhỏ).
- Không đổi lược đồ lưu trữ: vẫn lưu câu trả lời đầy đủ (gồm dòng `Nguồn:`); map
  lúc đọc/stream.

## Kiến trúc / module

### `app/rules.py` (mới) — parse tài liệu thành mục
- `parse_sections(text: str) -> list[Section]` với `Section = {"id": str, "title":
  str, "text": str}`. Bắt các khối bắt đầu bằng `# N. Tiêu đề` (N là số nguyên),
  bỏ tiêu đề lớn `# NỘI QUY CÔNG TY` và phần `## Mục lục`. `text` là nội dung mục
  (không gồm dòng tiêu đề và dấu `---`).
- `find_section(sections, name: str) -> Section | None`: tách số nguyên đầu tiên
  trong `name` (vd "Mục 2. Thời gian làm việc" → "2") và khớp theo `id`. Nếu không
  có số → khớp mục mà `title` (chuẩn hoá lower, bỏ khoảng trắng thừa) nằm trong
  `name` hoặc ngược lại. Không khớp → `None`.
- Thuần, DOM-free, test không cần server.

### Phân giải citation (dùng chung) — trong `app/rules.py`
- `resolve_citation(raw_answer: str, sections) -> tuple[str, dict | None]`:
  tách dòng cuối khớp `^\s*Nguồn:\s*(.+)$` (bỏ các dòng trống cuối), map tên mục
  qua `find_section`. Trả `(clean_answer, source)` với
  `source = {"id", "title", "text"} | None`. Nếu không có dòng Nguồn hoặc mục
  không tồn tại → `(answer_đã_bỏ_dòng_nguồn_nếu_có, None)`.
- Logic tách dòng Nguồn khớp đúng hành vi `parseCitation` cũ ở frontend (để không
  đổi ngữ nghĩa với dữ liệu lịch sử đã lưu).

### `app/main.py` — wiring
- Nạp `SECTIONS = parse_sections(context_text)` một lần lúc khởi tạo (cạnh
  components). `context_text` đã có sẵn.
- `/ask` (JSON): sau khi có `answer`, gọi `resolve_citation` → body thêm trường
  `source` (dict hoặc null); `answer` giữ nguyên toàn văn (không đổi khoá cũ để
  tương thích). Thêm `source` là bổ sung, không phá vỡ client cũ.
- `/ask_stream` (SSE): `media_type="text/event-stream"`. Mỗi token →
  `data: <json>\n\n` với `{"text": "..."}` (token thô, gồm cả dòng `Nguồn:` nếu
  LLM phát — hiển thị dần như hiện tại). Khi stream xong (hoặc nhánh cache),
  `resolve_citation` trên toàn văn → gửi khung cuối
  `event: meta\ndata: <json>\n\n` với `{"session_id","timestamp","answer","source"}`,
  trong đó `answer` là câu trả lời **đã bỏ dòng Nguồn** để frontend finalize sạch.
  Lỗi giữa chừng → `event: error\ndata: {"message": "..."}\n\n`. Bỏ header
  `X-Session-Id` (session nằm trong `meta`). Headers SSE: `Cache-Control: no-cache`,
  `X-Accel-Buffering: no`.
- `/history`: với mỗi lượt gọi `resolve_citation(turn_answer)` → trả
  `{"user","bot","source","timestamp"}` với `bot` là câu trả lời đã bỏ dòng Nguồn.

### Frontend — `static/lib.js` + `static/script.js`
- `lib.js`: **bỏ** `parseCitation` (server đã làm). Thêm `parseSSE(buffer) ->
  {events: [{event, data}], rest: string}` thuần: tách các khung SSE hoàn chỉnh
  (ngăn bằng `\n\n`), phần dư trả lại để nối chunk sau. `renderMarkdown`,
  `escapeHtml` giữ nguyên.
- `script.js`:
  - `sendMessage`: đọc stream, dùng `parseSSE` gom khung. Khung token (`data` mặc
    định hoặc `event: token`) → nối text, cập nhật bong bóng. Khung `event: meta`
    → `setSessionId(session_id)`, finalize với `source`. Khung `event: error` →
    hiện lỗi.
  - `finalize(answer, timestamp, source)`: dùng `answer` sạch từ khung `meta`
    (thay thế nội dung đã stream thô), render markdown; nếu có `source` → chip
    "Nguồn: {source.title}"; bấm chip toggle một accordion inline dưới tin nhắn
    hiển thị `renderMarkdown(source.text)`.
  - `loadHistory`: mỗi lượt dùng `turn.bot` + `turn.source` để dựng lại y hệt
    (chip + accordion).
- `style.css`: thêm style cho accordion nguồn (ẩn/hiện, viền nhẹ) theo tông hiện có.

## Giao thức SSE (chi tiết)

Khung token:
```
data: {"text": "Giờ làm việc "}

```
Khung kết thúc:
```
event: meta
data: {"session_id": "<token>", "timestamp": "2026-...", "answer": "Giờ làm việc 08:00–17:00.", "source": {"id": "2", "title": "Thời gian làm việc", "text": "..."}}

```
Khung lỗi:
```
event: error
data: {"message": "..."}

```
`source` có thể là `null`. Mỗi khung kết thúc bằng một dòng trống (`\n\n`).

## Xử lý lỗi

- Lỗi LLM khi stream → `event: error` (thay cho việc nhét `[Lỗi: ...]` vào body).
  Frontend hiện thông báo lỗi tiếng Việt. HTTP vẫn 200 (đã mở stream) — nhất quán
  với giới hạn của streaming.
- LLM trích mục không tồn tại → `source=null`, câu trả lời vẫn hiển thị bình thường.
- `parse_sections` với tài liệu không đúng định dạng → trả danh sách rỗng; mọi
  citation khi đó map về `None` (không vỡ).

## Kiểm thử (TDD — viết test trước)

Python (pytest):
- `parse_sections`: tài liệu thật → 11 mục, id "1".."11", title đúng, `text` chứa
  nội dung mục và không chứa dòng `#`/`---`/`## Mục lục`.
- `find_section`: "Mục 2. Thời gian làm việc"→id "2"; "thời gian làm việc"→id "2";
  "Mục 99"→None; chuỗi rác→None.
- `resolve_citation`: raw có "Nguồn: Mục 2..." → clean answer (không còn dòng Nguồn)
  + source id "2" kèm text; raw không có dòng Nguồn → (raw, None); "Nguồn: Mục 99"
  → (clean, None).
- API: `/ask` body có `source` (dict khi hợp lệ); `/ask_stream` — đọc toàn stream,
  parse khung, xác nhận có token và một `event: meta` với `source.id` đúng, session
  hợp lệ; nhánh cache cũng phát `meta`. `/history` trả `source` mỗi lượt và `bot`
  đã bỏ dòng Nguồn.

Frontend (node:test):
- `parseSSE`: gom nhiều khung trong một chunk; khung bị cắt giữa chừng → giữ ở
  `rest`, hoàn thiện khi nối chunk sau; phân biệt `event:` có tên và mặc định.
- Bỏ bộ test `parseCitation` cũ; `renderMarkdown` test giữ nguyên.

## File ảnh hưởng

- Create: `app/rules.py`, test tương ứng (`tests/test_rules.py`).
- Modify: `app/main.py` (SSE, source, history mapping, nạp SECTIONS),
  `static/lib.js` (bỏ parseCitation, thêm parseSSE), `static/script.js` (SSE +
  accordion), `static/style.css` (accordion), `tests/test_api.py`,
  `tests/frontend/lib.test.js`.
- Ghi chú README mục "Features"/"How it works" nếu cần (streaming SSE + nguồn có
  nội dung).
