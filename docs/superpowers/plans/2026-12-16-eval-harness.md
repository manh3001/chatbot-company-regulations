# Eval Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bộ câu hỏi "vàng" + runner CLI chạy qua pipeline thật, chấm lai (luật tất định + LLM-judge tùy chọn), trả exit code để chống hồi quy.

**Architecture:** `app/eval.py` giữ phần chấm thuần (`grade_case`, `build_judge_prompt`, `parse_judgment`) tách khỏi phần cần Ollama (`judge_case`, `run` với lazy-import `app.main`). CLI `python -m app.eval` in báo cáo + exit code. Bộ câu vàng ở `eval/golden.json`.

**Tech Stack:** Python chuẩn thư viện (`json`, `argparse`, `sys`), pytest.

## Global Constraints

- Không thêm thư viện mới — chỉ chuẩn thư viện + dep đã có. Golden set dùng JSON (không YAML).
- `app/eval.py` **không** import `app.main` ở đầu module; import lazy trong `run` (chỉ khi không tiêm `answer_fn`/`sections`/`llm`) để test offline.
- Không trộn vào `pytest tests/` offline phần cần Ollama; phần thuần + `run` (tiêm `answer_fn`) test offline bình thường.
- Không đụng `ci.yml` lần này.
- `NO_INFO` lấy từ `app.analytics.NO_INFO`; trích dẫn qua `app.rules.resolve_citation`.
- Thông báo tiếng Việt. Python 3.10+.
- Spec nguồn: `docs/superpowers/specs/2026-12-16-eval-harness-design.md`.

---

## File Structure

- **Create `eval/golden.json`** — bộ câu vàng (seed ~5 case).
- **Create `app/eval.py`** — grader thuần + judge + runner + CLI.
- **Create `tests/test_eval.py`** — test offline cho phần thuần + `run` (tiêm).
- **Modify `README.md`** — cách chạy harness.

---

### Task 1: Bộ câu vàng + `grade_case` (tất định, thuần)

**Files:**
- Create: `eval/golden.json`
- Create: `app/eval.py` (phần đầu: imports + `grade_case`)
- Test: `tests/test_eval.py`

**Interfaces:**
- Consumes: `app.rules.resolve_citation`, `app.analytics.NO_INFO`.
- Produces: `grade_case(case: dict, answer: str, sections: list[dict]) -> dict` trả `{"passed": bool, "failures": list[str]}`.

- [ ] **Step 1: Tạo bộ câu vàng**

Tạo `eval/golden.json`:

```json
[
  {"id": "gio-lam-viec", "question": "Giờ làm việc là mấy giờ?",
   "expect": {"source_id": "2", "contains": ["08:00", "17:00"]}},
  {"id": "nghi-trua", "question": "Nghỉ trưa từ mấy giờ đến mấy giờ?",
   "expect": {"source_id": "2", "contains": ["12:00"]}},
  {"id": "nghi-phep", "question": "Một năm được bao nhiêu ngày phép?",
   "expect": {"source_id": "6", "contains": ["12"]}},
  {"id": "ngay-tra-luong", "question": "Ngày trả lương cố định là ngày nào?",
   "expect": {"source_id": "7", "contains": ["05"]}},
  {"id": "ngoai-noi-quy", "question": "Công ty có hỗ trợ tiền xăng xe không?",
   "expect": {"no_info": true}}
]
```

- [ ] **Step 2: Write the failing tests**

Tạo `tests/test_eval.py`:

```python
"""Test offline cho app/eval.py — phần thuần, không cần Ollama."""
import json

from app import eval as evalmod
from app import rules
from app.rag_chain import load_document
from app.analytics import NO_INFO

SECTIONS = rules.parse_sections(load_document())


def test_grade_case_all_pass():
    case = {"id": "x", "question": "q", "expect": {"source_id": "2", "contains": ["08:00"]}}
    answer = "Giờ làm 08:00–17:00.\nNguồn: Mục 2. Thời gian làm việc"
    r = evalmod.grade_case(case, answer, SECTIONS)
    assert r["passed"] is True
    assert r["failures"] == []


def test_grade_case_wrong_source():
    case = {"id": "x", "question": "q", "expect": {"source_id": "6"}}
    answer = "abc\nNguồn: Mục 2. Thời gian làm việc"
    r = evalmod.grade_case(case, answer, SECTIONS)
    assert r["passed"] is False
    assert any("6" in f for f in r["failures"])


def test_grade_case_missing_contains():
    case = {"id": "x", "question": "q", "expect": {"contains": ["xyz"]}}
    r = evalmod.grade_case(case, "không có cụm đó", SECTIONS)
    assert r["passed"] is False


def test_grade_case_no_info():
    case = {"id": "x", "question": "q", "expect": {"no_info": True}}
    assert evalmod.grade_case(case, NO_INFO, SECTIONS)["passed"] is True
    assert evalmod.grade_case(case, "Có chứ.", SECTIONS)["passed"] is False


def test_grade_case_empty_expect_passes():
    assert evalmod.grade_case({"id": "x", "question": "q"}, "bất kỳ", SECTIONS)["passed"] is True
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python -m pytest tests/test_eval.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.eval'`.

- [ ] **Step 4: Write `app/eval.py` (phần grader)**

Tạo `app/eval.py`:

```python
"""Harness đánh giá chất lượng: chấm câu trả lời của chatbot so với bộ câu vàng.
Phần chấm tất định là thuần (test offline); phần cần Ollama nằm ở judge_case/run."""
import sys
import json
import argparse

from app import rules
from app import analytics


def grade_case(case: dict, answer: str, sections: list[dict]) -> dict:
    """Chấm tất định một case. Trả {'passed': bool, 'failures': [str]}."""
    expect = case.get("expect") or {}
    failures: list[str] = []
    ans = answer or ""

    if expect.get("no_info"):
        if ans.strip() != analytics.NO_INFO:
            failures.append(f"kỳ vọng no-info nhưng trả lời khác: {ans.strip()[:60]!r}")

    src_id = expect.get("source_id")
    if src_id is not None:
        _, source = rules.resolve_citation(ans, sections)
        if source is None:
            failures.append(f"kỳ vọng nguồn mục {src_id} nhưng không có trích dẫn")
        elif source["id"] != src_id:
            failures.append(f"kỳ vọng nguồn mục {src_id} nhưng nhận mục {source['id']}")

    for sub in expect.get("contains") or []:
        if sub.lower() not in ans.lower():
            failures.append(f"thiếu cụm {sub!r}")

    return {"passed": not failures, "failures": failures}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_eval.py -v`
Expected: PASS (5 test).

- [ ] **Step 6: Commit**

```bash
git add eval/golden.json app/eval.py tests/test_eval.py
git commit -m "feat: add golden set and deterministic eval grader"
```

---

### Task 2: LLM-judge (prompt + parse + judge_case)

**Files:**
- Modify: `app/eval.py`
- Test: `tests/test_eval.py`

**Interfaces:**
- Produces:
  - `build_judge_prompt(case: dict, answer: str) -> str`.
  - `parse_judgment(text: str) -> tuple[bool, str]`.
  - `judge_case(case: dict, answer: str, llm) -> tuple[bool, str]` (gọi `llm.invoke`).

- [ ] **Step 1: Write the failing tests**

Thêm vào `tests/test_eval.py`:

```python
def test_parse_judgment_pass():
    ok, reason = evalmod.parse_judgment("PASS: đủ ý")
    assert ok is True


def test_parse_judgment_fail():
    ok, reason = evalmod.parse_judgment("FAIL: thiếu mục 2")
    assert ok is False
    assert "thiếu" in reason


def test_parse_judgment_garbage_is_fail():
    ok, _ = evalmod.parse_judgment("linh tinh không rõ")
    assert ok is False


def test_build_judge_prompt_contains_fields():
    p = evalmod.build_judge_prompt(
        {"question": "Giờ làm?", "judge": "nêu khung 08:00-17:00"}, "08:00-17:00"
    )
    assert "Giờ làm?" in p
    assert "08:00-17:00" in p
    assert "nêu khung 08:00-17:00" in p


def test_judge_case_uses_llm_and_parses():
    class _LLM:
        def invoke(self, prompt):
            return "PASS: ổn"

    ok, _ = evalmod.judge_case({"question": "q", "judge": "x"}, "answer", _LLM())
    assert ok is True


def test_judge_case_llm_error_is_fail():
    class _LLM:
        def invoke(self, prompt):
            raise RuntimeError("down")

    ok, reason = evalmod.judge_case({"question": "q", "judge": "x"}, "answer", _LLM())
    assert ok is False
    assert "lỗi judge" in reason
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_eval.py -k "judgment or judge or judge_prompt" -v`
Expected: FAIL — `AttributeError: module 'app.eval' has no attribute 'parse_judgment'`.

- [ ] **Step 3: Thêm vào `app/eval.py`** (sau `grade_case`)

```python
def build_judge_prompt(case: dict, answer: str) -> str:
    return (
        "Bạn là giám khảo chấm câu trả lời của trợ lý nội quy công ty.\n"
        f"Tiêu chí ĐÚNG: {case.get('judge', '')}\n\n"
        f"Câu hỏi: {case.get('question', '')}\n"
        f"Câu trả lời của trợ lý: {answer}\n\n"
        "Nếu câu trả lời thỏa tiêu chí, trả về đúng một dòng bắt đầu bằng 'PASS'. "
        "Nếu không, trả về một dòng bắt đầu bằng 'FAIL' kèm lý do ngắn."
    )


def parse_judgment(text: str) -> tuple[bool, str]:
    raw = (text or "").strip()
    upper = raw.upper()
    if upper.startswith("PASS"):
        return True, raw[4:].lstrip(": ").strip()
    if upper.startswith("FAIL"):
        return False, raw[4:].lstrip(": ").strip()
    return False, raw


def judge_case(case: dict, answer: str, llm) -> tuple[bool, str]:
    try:
        out = llm.invoke(build_judge_prompt(case, answer))
        text = out if isinstance(out, str) else str(out)
    except Exception as e:
        return False, f"lỗi judge: {e}"
    return parse_judgment(text)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_eval.py -v`
Expected: PASS (11 test).

- [ ] **Step 5: Commit**

```bash
git add app/eval.py tests/test_eval.py
git commit -m "feat: add optional LLM-as-judge grading to eval harness"
```

---

### Task 3: Runner + CLI + docs

**Files:**
- Modify: `app/eval.py`
- Test: `tests/test_eval.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `grade_case`, `judge_case` (Tasks 1–2); lazy `app.main.build_answer`, `app.main.SECTIONS`, `app.main.llm`.
- Produces: `run(golden_path, use_judge=False, answer_fn=None, llm=None, sections=None) -> dict`; `main(argv=None) -> int`.

- [ ] **Step 1: Write the failing test**

Thêm vào `tests/test_eval.py`:

```python
def test_run_with_injected_answer_fn(tmp_path):
    golden = tmp_path / "g.json"
    golden.write_text(
        json.dumps(
            [
                {"id": "ok", "question": "q1", "expect": {"contains": ["alpha"]}},
                {"id": "bad", "question": "q2", "expect": {"contains": ["beta"]}},
            ]
        ),
        encoding="utf-8",
    )
    answers = {"q1": "alpha ok", "q2": "khong co"}
    report = evalmod.run(
        str(golden), use_judge=False, answer_fn=lambda q: answers[q], sections=SECTIONS
    )
    assert report["total"] == 2
    assert report["passed"] == 1
    by_id = {c["id"]: c["passed"] for c in report["cases"]}
    assert by_id == {"ok": True, "bad": False}


def test_run_marks_case_failed_on_answer_error(tmp_path):
    golden = tmp_path / "g.json"
    golden.write_text(
        json.dumps([{"id": "boom", "question": "q", "expect": {"contains": ["x"]}}]),
        encoding="utf-8",
    )

    def boom(_q):
        raise RuntimeError("llm down")

    report = evalmod.run(str(golden), answer_fn=boom, sections=SECTIONS)
    assert report["passed"] == 0
    assert report["cases"][0]["passed"] is False
    assert any("llm down" in f for f in report["cases"][0]["failures"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_eval.py -k run -v`
Expected: FAIL — `AttributeError: module 'app.eval' has no attribute 'run'`.

- [ ] **Step 3: Thêm `run` + `main` vào `app/eval.py`** (sau `judge_case`)

```python
def _default_answer_fn(question: str) -> str:
    from app import main as app_main  # lazy: tránh nạp components khi test offline

    return app_main.build_answer(question, [])


def _default_sections() -> list[dict]:
    from app import main as app_main

    return app_main.SECTIONS


def _default_llm():
    from app import main as app_main

    return app_main.llm


def run(golden_path: str, use_judge: bool = False, answer_fn=None, llm=None, sections=None) -> dict:
    with open(golden_path, "r", encoding="utf-8") as f:
        cases = json.load(f)
    if answer_fn is None:
        answer_fn = _default_answer_fn
    if sections is None:
        sections = _default_sections()

    results = []
    passed = 0
    for case in cases:
        entry = {"id": case.get("id", "?"), "passed": False, "failures": [], "warnings": []}
        if not case.get("expect") and not case.get("judge"):
            entry["warnings"].append("case không có tiêu chí 'expect'/'judge'")
        try:
            answer = answer_fn(case["question"])
        except Exception as e:
            entry["failures"].append(f"lỗi khi lấy câu trả lời: {e}")
            results.append(entry)
            continue

        graded = grade_case(case, answer, sections)
        entry["passed"] = graded["passed"]
        entry["failures"].extend(graded["failures"])

        if use_judge and case.get("judge"):
            jllm = llm if llm is not None else _default_llm()
            ok, reason = judge_case(case, answer, jllm)
            entry["judge_reason"] = reason
            if not ok:
                entry["passed"] = False
                entry["failures"].append(f"judge FAIL: {reason}")

        if entry["passed"]:
            passed += 1
        results.append(entry)

    return {"total": len(cases), "passed": passed, "cases": results}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Eval harness cho chatbot nội quy")
    parser.add_argument("--golden", default="eval/golden.json")
    parser.add_argument("--judge", action="store_true", help="Bật LLM-as-judge")
    args = parser.parse_args(argv)

    try:
        report = run(args.golden, use_judge=args.judge)
    except FileNotFoundError:
        print(f"Không tìm thấy golden: {args.golden}")
        return 2
    except json.JSONDecodeError as e:
        print(f"golden.json hỏng: {e}")
        return 2

    for c in report["cases"]:
        print(f"[{'PASS' if c['passed'] else 'FAIL'}] {c['id']}")
        for f in c["failures"]:
            print(f"    - {f}")
        for w in c.get("warnings", []):
            print(f"    ! {w}")
    print(f"\n{report['passed']}/{report['total']} passed")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_eval.py -v`
Expected: PASS (13 test).

- [ ] **Step 5: Chạy toàn bộ suite offline**

Run: `python -m pytest tests/ -q`
Expected: PASS toàn bộ (harness không làm hỏng suite cũ; không gọi Ollama trong test).

- [ ] **Step 6: Cập nhật README**

Thêm một mục mới vào `README.md` (sau mục "Running tests"):

```markdown
## Running the eval harness

The eval harness runs a golden question set through the **real** QA pipeline and
grades each answer (deterministic rules + optional LLM-as-judge). It needs Ollama
running (it calls the model), so it is separate from the offline `pytest` suite.

```bash
# Deterministic grading only
python -m app.eval

# Also run the optional LLM-as-judge on cases that declare a `judge` field
python -m app.eval --judge

# Custom golden set
python -m app.eval --golden path/to/golden.json
```

Edit `eval/golden.json` to add cases. Each case has a `question` and an `expect`
block with optional `source_id`, `contains`, `no_info`, and `judge`. The command
exits non-zero if any case fails — suitable for a dedicated CI job with Ollama.

The pure grading functions have offline unit tests in `tests/test_eval.py`.
```

- [ ] **Step 7: Commit**

```bash
git add app/eval.py tests/test_eval.py README.md
git commit -m "feat: add eval runner CLI with exit code and docs"
```

---

## Self-Review Notes

- **Spec coverage:** golden.json + `grade_case` → Task 1. `build_judge_prompt`/`parse_judgment`/`judge_case` → Task 2. `run` (lazy import, injectable) + `main` CLI (exit code) + README → Task 3. Edge cases (expect rỗng → cảnh báo; lỗi answer → FAIL; judge off; golden hỏng → exit 2) covered trong code + test.
- **Type consistency:** `grade_case -> {passed, failures}`, `parse_judgment -> (bool, str)`, `judge_case(case, answer, llm) -> (bool, str)`, `run(...) -> {total, passed, cases}`, `main -> int` dùng thống nhất.
- **Không placeholder:** mọi step có code/lệnh/expected cụ thể.
