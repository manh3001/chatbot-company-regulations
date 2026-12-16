# Thiết kế: Harness đánh giá chất lượng (eval)

Ngày: 2026-12-16
Trạng thái: Đã duyệt thiết kế, chờ kế hoạch triển khai.

## Bối cảnh

Chatbot hỏi–đáp nội quy công ty (FastAPI + Ollama + vanilla JS). Lộ trình nâng cấp
4 nhóm (bảo mật, SSE+trích dẫn, gap-analysis, RAG lai) đã xong. Đây là một ý tưởng
đột phá: bộ đánh giá chất lượng tự động, chống hồi quy khi đổi model/prompt/tài liệu.

Pipeline hiện tại: `main.build_answer(question, history)` → `prompt.format` +
`llm.invoke`. `rules.resolve_citation(answer, SECTIONS)` map trích dẫn về mục.
`analytics.NO_INFO` = câu canonical "Không có thông tin trong nội quy.".

## Mục tiêu

Bộ câu hỏi "vàng" + runner chạy qua pipeline thật, chấm điểm **lai** (luật tất định
+ LLM-judge tùy chọn), in báo cáo và trả exit code để cắm vào CI job riêng.

## Phi mục tiêu

- Không thêm dependency (dùng JSON stdlib, không YAML).
- Không trộn vào `pytest tests/` offline (harness cần Ollama).
- Không tự cắm vào `ci.yml` lần này (cần Ollama service trong CI — ghi chú hướng
  dẫn chạy tay; wiring CI để sau).
- Không đổi UI hay API runtime.

## Bộ câu vàng — `eval/golden.json`

Danh sách case; mỗi case:

```json
{
  "id": "gio-lam",
  "question": "Giờ làm việc?",
  "expect": {"source_id": "2", "contains": ["08:00", "17:00"]}
}
```

Các khoá trong `expect` đều **tùy chọn**:
- `source_id` (str): id mục trích dẫn kỳ vọng (so qua `resolve_citation`).
- `contains` (list[str]): các cụm phải xuất hiện trong câu trả lời (không phân biệt
  hoa/thường).
- `no_info` (bool): true = câu trả lời phải đúng câu canonical `NO_INFO`.
- `judge` (str): mô tả "ý đúng" để LLM-judge chấm (chỉ dùng khi bật `--judge`).

Seed sẵn ~5 case từ nội quy thật, gồm ít nhất một case `no_info` (câu ngoài nội quy)
và vài case có `source_id` + `contains`.

## Module — `app/eval.py`

Thuần ở phần chấm, tách rõ phần cần Ollama.

- `grade_case(case: dict, answer: str, sections: list[dict]) -> dict`: chấm **tất
  định**, trả `{"passed": bool, "failures": list[str]}`.
  - `no_info=True` → `answer.strip() == analytics.NO_INFO`, nếu không → failure.
  - `source_id` → `rules.resolve_citation(answer, sections)[1]` khác None và `["id"]`
    khớp; nếu không → failure.
  - mỗi cụm trong `contains` phải nằm trong `answer.lower()`; thiếu → failure.
  - `expect` rỗng/không có → `passed=True`, `failures=[]` (kèm cảnh báo khi chạy).
- `build_judge_prompt(case: dict, answer: str) -> str`: dựng prompt yêu cầu judge
  trả về dòng đầu `PASS` hoặc `FAIL` kèm lý do; chứa `question`, `answer`, và mô tả
  `case["judge"]`. Thuần.
- `parse_judgment(text: str) -> tuple[bool, str]`: đọc output judge; bắt đầu bằng
  `PASS` (không phân biệt hoa/thường, bỏ khoảng trắng) → `(True, reason)`; `FAIL` →
  `(False, reason)`; định dạng lạ → `(False, raw)`. Thuần.
- `judge_case(case, answer, llm) -> tuple[bool, str]`: gọi
  `llm.invoke(build_judge_prompt(...))` → `parse_judgment`. Chỉ gọi khi case có
  `judge` và bật `--judge`. Lỗi LLM → `(False, "lỗi judge: <e>")`.
- `run(golden_path: str, use_judge: bool, answer_fn=None, llm=None, sections=None)
  -> dict`: nạp golden; với mỗi case lấy answer (mặc định `main.build_answer(q, [])`,
  tiêm được qua `answer_fn` để test); chấm tất định (+ judge nếu bật và có `judge`);
  trả report `{"total", "passed", "cases": [{id, passed, failures, judge_reason?}]}`.
  Lỗi khi lấy answer → case FAIL kèm lý do, không sập cả lần chạy.
  **Import `app.main` phải lazy** (bên trong `run`, chỉ khi `answer_fn`/`sections`
  không được tiêm) để test offline tiêm `answer_fn` không kích hoạt nạp components.
  `app/eval.py` **không** import `app.main` ở đầu module.
- `main(argv=None)`: `python -m app.eval`. Cờ `--judge`, `--golden <path>`
  (mặc định `eval/golden.json`). In per-case `PASS/FAIL` + lý do, dòng tổng
  `X/Y passed`; **exit code 1 nếu `passed < total`**, 0 nếu tất cả pass.

## Luồng & phụ thuộc

- `python -m app.eval` → import `app.main` (nạp components), gọi `build_answer` thật
  → cần **Ollama chạy**. Công cụ chạy tay / CI job riêng; KHÔNG nằm trong
  `pytest tests/` offline.
- Phần thuần (`grade_case`, `parse_judgment`, `build_judge_prompt`) có test offline;
  `run` test offline bằng cách tiêm `answer_fn` giả (không cần Ollama).

## Xử lý lỗi & biên

- Case thiếu `expect` → pass + cảnh báo in ra.
- Lỗi LLM lấy answer hoặc judge → case FAIL kèm lý do; lần chạy vẫn hoàn tất.
- `--judge` tắt → bỏ tiêu chí judge; vẫn chấm tất định.
- Judge trả định dạng lạ → `parse_judgment` → FAIL kèm raw.
- `golden.json` không tồn tại/hỏng → thoát với thông báo lỗi + exit code ≠ 0.

## Kiểm thử (TDD, offline — `tests/test_eval.py`)

- `grade_case`: đúng `source_id`/`contains`/`no_info` → `passed=True`; sai từng loại
  → `passed=False` + `failures` mô tả; `expect` rỗng → pass. Dùng `SECTIONS` từ
  `rules.parse_sections(load_document())`.
- `parse_judgment`: `"PASS: ổn"` → (True, ...); `"FAIL: thiếu mục 2"` →
  (False, "thiếu mục 2"...); `"gì đó"` → (False, raw).
- `build_judge_prompt`: chứa question, answer, và `case["judge"]`.
- `run`: tiêm `answer_fn` trả đáp cố định → report có `total`/`passed` đúng, case
  hỏng được đánh dấu; không cần Ollama.

## File ảnh hưởng

- Create: `eval/golden.json`, `app/eval.py`, `tests/test_eval.py`.
- Modify: `README.md` (mục "Running the eval harness": cách chạy + yêu cầu Ollama).
