# Thiết kế: RAG lai (BM25 fallback)

Ngày: 2026-12-16
Trạng thái: Đã duyệt thiết kế, chờ kế hoạch triển khai.

## Bối cảnh

Chatbot hỏi–đáp nội quy công ty (FastAPI + Ollama + vanilla JS). Nhóm 1 (bảo mật),
nhóm 2 (SSE + trích dẫn thật), nhóm 3 (gap analysis) đã xong. Đây là nhóm cuối.

Hiện tại nạp **nguyên văn** tài liệu vào context (tốt cho tài liệu nhỏ, tránh truy
hồi sai đoạn). `rag_chain.check_context_fits` ước lượng token và cảnh báo khi tài
liệu có nguy cơ vượt `LLM_NUM_CTX`, nhưng **chỉ cảnh báo** — nếu tràn thì câu trả
lời có thể bị cắt. `rules.parse_sections` (nhóm 2) đã chia tài liệu thành các mục
`{id, title, text}`.

## Mục tiêu

Khi tài liệu vượt ngân sách ngữ cảnh, tự động chuyển sang **truy hồi BM25**: chọn
các mục liên quan nhất tới câu hỏi, nhét vào prompt trong giới hạn ngân sách — thay
vì để tràn. Tài liệu nhỏ giữ nguyên hành vi nạp nguyên văn.

## Phi mục tiêu

- Không dùng embedding / vector DB (để tương lai; nhóm này BM25 thuần).
- Không thêm dependency mới.
- Không đổi UI, không đổi cơ chế trích dẫn.
- Không "luôn luôn retrieval" — chỉ fallback khi tràn (bảo toàn chất lượng hiện tại).

## Kiến trúc — `app/retrieval.py` (mới, thuần)

- `tokenize(text: str) -> list[str]`: lower, tách theo ký tự không phải chữ/số
  (regex `\w+` theo Unicode). Phù hợp BM25 từ khoá cho tiếng Việt (âm tiết tách
  bằng dấu cách).
- `class BM25`:
  - `__init__(self, sections: list[dict])`: lưu `sections`; dựng chỉ mục — tần suất
    từ mỗi mục (trên `text`), độ dài tài liệu, `df` (document frequency), `idf`,
    `avgdl`. Tham số chuẩn `k1=1.5`, `b=0.75`.
  - `rank(self, query: str) -> list[tuple[dict, float]]`: trả danh sách
    `(section, score)` sắp giảm dần theo điểm BM25. Mục không chứa từ khoá nào →
    điểm 0.
- `select_context(sections: list[dict], query: str, char_budget: int) -> str`:
  - Dựng `BM25(sections)`, `rank(query)`.
  - Nếu mọi điểm = 0 → chọn mục theo **thứ tự tài liệu** (giữ nguyên `sections`).
    Ngược lại → theo thứ tự điểm giảm dần.
  - Nối lần lượt từng mục dạng `"# {id}. {title}\n{text}"`, ngăn bằng `\n\n`, cho
    tới khi thêm mục kế tiếp sẽ vượt `char_budget` thì dừng. Luôn gồm ít nhất mục
    đầu tiên (kể cả khi nó dài hơn budget) để không trả rỗng khi còn mục.
  - Trả về khối context (chuỗi).
- Thuần, DOM/DB-free — test offline.

## Luồng chọn context

- `rag_chain.create_qa_components` giữ nguyên: trả `context` (nguyên văn),
  `context_fits` (cờ), v.v. (đã có).
- `app/main.py`:
  - Nạp sẵn `SECTIONS = rules.parse_sections(context_text)` (đã có từ nhóm 2).
  - Tính `CONTEXT_BUDGET_CHARS` từ `LLM_NUM_CTX`: `max(num_ctx - 512, 0) * 2.5`,
    rồi chừa thêm cho lịch sử → dùng `int(budget_tokens * 2.5 * 0.8)` (80% ngân
    sách ký tự, phần còn lại cho prompt + lịch sử). `num_ctx` đọc từ env như
    `rag_chain` (`LLM_NUM_CTX`, mặc định 4096).
  - Thêm `get_context(question: str) -> str`:
    - `context_fits == True` → trả `context_text` (nguyên văn, hành vi hiện tại).
    - `context_fits == False` → trả
      `retrieval.select_context(SECTIONS, question, CONTEXT_BUDGET_CHARS)`.
  - `build_answer(question, history)` và nhánh stream: thay dùng biến `context_text`
    tĩnh bằng `get_context(question)` khi `prompt.format(context=...)`.
- Trích dẫn (`resolve_citation` trên `SECTIONS`) **không đổi** — vì mục giữ nguyên
  id/tiêu đề dù context bị rút gọn.

## Xử lý lỗi & biên

- Tài liệu parse ra 0 mục → `select_context` trả `""` (prompt vẫn chạy, LLM trả
  "Không có thông tin trong nội quy.").
- Query không khớp từ khoá nào → chọn mục theo thứ tự tài liệu tới khi đầy budget
  (không trả rỗng).
- `char_budget <= 0` → vẫn trả ít nhất mục đầu (tránh context rỗng ngoài ý muốn).
- Chế độ nguyên văn (`context_fits=True`) giữ y hệt hiện tại → không hồi quy với
  tài liệu nhỏ (mặc định hiện tại vừa khít).

## Kiểm thử (TDD — viết test trước)

Python (pytest), dùng `app.rules.parse_sections(load_document())` làm dữ liệu:
- `tokenize`: lower + bỏ dấu câu + tách từ; chuỗi rỗng → `[]`.
- `BM25.rank`: "nghỉ phép mấy ngày" → mục id "6" xếp đầu; "giờ làm việc" → mục "2"
  xếp đầu; điểm giảm dần.
- `select_context`: không vượt `char_budget` (trừ khi chỉ có một mục bắt buộc);
  chứa mục liên quan nhất với query cụ thể; query vô nghĩa ("xyz qwerty") → vẫn trả
  nội dung không rỗng trong budget.
- Tích hợp (`tests/test_api.py`): ép `main_module.context_fits = False` +
  `main_module.CONTEXT_BUDGET_CHARS` nhỏ (monkeypatch) → `get_context("nghỉ phép")`
  trả context rút gọn chứa mục nghỉ phép và ngắn hơn nguyên văn; `context_fits=True`
  → trả nguyên văn. (LLM vẫn mock qua `build_answer` nên chạy offline.)

## File ảnh hưởng

- Create: `app/retrieval.py`, `tests/test_retrieval.py`.
- Modify: `app/main.py` (`get_context`, `CONTEXT_BUDGET_CHARS`, dùng trong
  `build_answer` + nhánh stream), `tests/test_api.py`.
- Modify: `README.md` (mô tả chế độ lai), `docs` mục "How it works".
