# Thiết kế: Admin UI biên tập nội quy + versioning

Ngày: 2026-12-17
Trạng thái: Đã duyệt thiết kế, chờ kế hoạch triển khai.

## Bối cảnh

Chatbot hỏi–đáp nội quy công ty. Nội quy nạp từ `data/company_rules.txt` lúc khởi
tạo thành các global trong `app/main.py`: `context_text`, `SECTIONS`
(`rules.parse_sections`), `DOC_HASH` (`rag_chain.compute_doc_hash`), `context_fits`
(`rag_chain.check_context_fits`), `CACHE` (`rag_chain.load_cache`). Gap-analysis
dashboard `/admin` (gated bằng `ADMIN_KEY`) đã có.

Hiện muốn sửa nội quy phải sửa file + **restart** server. Tính năng này cho HR sửa
ngay trên web, áp dụng nóng, và lưu lịch sử phiên bản — đóng vòng với gap-analysis
(thấy lỗ hổng → vá ngay).

## Mục tiêu

1. Biên tập nội quy (markdown) trên web, lưu → **hot-reload** không cần restart.
2. Lưu lịch sử phiên bản (kèm ghi chú), xem lại, khôi phục (rollback).
3. Bảo vệ bằng `ADMIN_KEY` (dùng chung với dashboard).

## Phi mục tiêu

- Không diff view (YAGNI).
- Không phân quyền nhiều người; dùng `ADMIN_KEY` chung.
- Không thêm dependency.
- Không đổi runtime chat/API khác.

## Lưu trữ phiên bản — `app/storage.py`

- Bảng mới (migration idempotent trong `_get_conn`, kiểu như cột `rating`):
  ```sql
  CREATE TABLE IF NOT EXISTS rule_versions (
      id         INTEGER PRIMARY KEY AUTOINCREMENT,
      content    TEXT NOT NULL,
      timestamp  TEXT NOT NULL,
      doc_hash   TEXT NOT NULL,
      note       TEXT
  )
  ```
- `add_rule_version(content: str, timestamp: str, doc_hash: str, note: str = "") -> int`
  — trả id (`lastrowid`).
- `list_rule_versions() -> list[dict]` — `{id, timestamp, doc_hash, note, length}`
  (length = `len(content)`, **không** trả `content`), mới nhất trước (ORDER BY id DESC).
- `get_rule_version(version_id: int) -> dict | None` — `{id, content, timestamp,
  doc_hash, note}`.

## Hot-reload — `app/main.py`

- Hằng `RULES_PATH = "data/company_rules.txt"`.
- `reload_rules(new_text: str) -> dict`:
  - Ghi `new_text` vào `RULES_PATH` (utf-8).
  - Gán lại các **global** (dùng `global`): `context_text = new_text`;
    `DOC_HASH = compute_doc_hash(new_text)`; `SECTIONS = rules.parse_sections(new_text)`;
    `context_fits = check_context_fits(new_text, _num_ctx)`;
    `CACHE = load_cache(DOC_HASH)` (hash đổi → rỗng → câu trả lời cache cũ hết hiệu lực).
  - Giữ nguyên `prompt`, `llm`, `CONTEXT_BUDGET_CHARS`.
  - Trả `{"doc_hash": DOC_HASH, "sections": len(SECTIONS)}`.
  - Cần import `compute_doc_hash`, `check_context_fits` từ `rag_chain` (hiện chỉ
    import `create_qa_components`, `load_cache`, `save_cache`, `format_history`).
- `build_answer`/`get_context` đọc global lúc gọi → áp dụng ngay sau reload.

## API (đều gated `Depends(security.require_admin_key)`)

- `GET /admin/rules` → `{"content": context_text, "doc_hash": DOC_HASH,
  "versions": storage.list_rule_versions()}`.
- `POST /admin/rules` body `{content: str, note?: str}`:
  - `content.strip()` rỗng → `400`.
  - `timestamp = now`; `doc_hash = compute_doc_hash(content)`;
    `storage.add_rule_version(content, timestamp, doc_hash, note)`; rồi
    `reload_rules(content)`. Trả `{"ok": true, "doc_hash", "sections"}`.
- `GET /admin/rules/versions/{version_id}` → `get_rule_version`; None → `404`.
- `POST /admin/rules/versions/{version_id}/restore`:
  - `v = get_rule_version(id)`; None → `404`.
  - Lưu phiên bản mới với `note = f"khôi phục từ #{id}"` + `reload_rules(v["content"])`.
    Trả `{"ok": true, "doc_hash", "sections"}`.
- `GET /admin/editor` → `FileResponse("static/editor.html")` (trang tĩnh, không gated;
  dữ liệu lấy qua API có khoá — giống `/admin`).

## Frontend — `static/editor.html` + `static/editor.js` + CSS

- Dùng chung `localStorage['chat_admin_key']`; gửi header `X-Admin-Key`.
- Bố cục: ô nhập ADMIN_KEY + nút Tải; `<textarea>` markdown (nạp từ `GET /admin/rules`);
  ô ghi chú; nút **Lưu** (POST `/admin/rules`). Khối danh sách phiên bản (từ
  `versions`): thời gian + ghi chú + độ dài; bấm → `GET .../versions/{id}` đổ nội dung
  vào textarea (xem/sửa tiếp); nút **Khôi phục** (POST restore).
- Báo trạng thái: "Đã lưu, N mục", lỗi 400 (rỗng) / 401 (sai khoá) / 503 (chưa cấu hình).
- Render text bằng `textContent` (an toàn). Link "Biên tập nội quy" thêm vào
  `static/admin.html`. CSS trong `static/style.css` theo tông hiện có.

## Xử lý lỗi & biên

- Content rỗng → 400, không ghi version, không reload.
- `ADMIN_KEY` trống → 503; phiên bản không tồn tại → 404.
- Version được ghi **trước** reload để luôn truy vết được kể cả khi reload lỗi;
  reload lỗi bất ngờ → 500 kèm thông báo.
- Hash đổi làm cache rỗng là chủ ý (tránh trả lời theo nội quy cũ).

## Kiểm thử (TDD)

Python (pytest):
- `storage`: `add_rule_version` trả id tăng; `list_rule_versions` trả metadata
  (không `content`, mới nhất trước); `get_rule_version` đúng + None khi thiếu.
- `reload_rules`: với text mới (ví dụ thêm `# 99. Mục Test ...`) → `SECTIONS` chứa
  mục mới, `context_text` == text, `DOC_HASH` đổi; ghi đúng file. **Test trỏ
  `main.RULES_PATH` vào tmp và khôi phục toàn bộ global bị đổi sau test** (fixture
  snapshot/restore `context_text`, `SECTIONS`, `DOC_HASH`, `CACHE`, `context_fits`)
  để không ảnh hưởng test khác.
- API: `GET/POST/restore` thiếu/sai ADMIN_KEY → 503/401; POST content rỗng → 400;
  POST hợp lệ (dưới khoá) → `versions` dài thêm + `reload` đổi SECTIONS; restore phiên
  bản cũ → `GET /admin/rules` content khớp phiên bản đó. Các test này dùng fixture
  snapshot/restore global + `RULES_PATH` tmp.

Frontend: DOM/network → kiểm thử thủ công (nạp, lưu, xem phiên bản, khôi phục, lỗi khoá).

## File ảnh hưởng

- Modify: `app/storage.py` (bảng + 3 hàm), `app/main.py` (RULES_PATH, reload_rules,
  4 endpoint, import thêm từ rag_chain), `static/admin.html` (link),
  `static/style.css` (editor), `tests/test_storage.py`, `tests/test_api.py`.
- Create: `static/editor.html`, `static/editor.js`.
- Modify: `README.md` (mục dashboard: thêm trình biên tập + hot-reload).
