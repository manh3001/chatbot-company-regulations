# Hybrid RAG (BM25 Fallback) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Khi tài liệu vượt ngân sách ngữ cảnh, tự động chọn các mục liên quan nhất bằng BM25 thay vì để tràn; tài liệu nhỏ giữ nguyên hành vi nạp nguyên văn.

**Architecture:** Thêm module thuần `app/retrieval.py` (tokenize + BM25 + `select_context`). `app/main.py` thêm `get_context(question)` chọn giữa nguyên văn (khi `context_fits`) và context rút gọn từ BM25 (khi tràn); `build_answer` và nhánh stream dùng `get_context`.

**Tech Stack:** Python chuẩn thư viện (`re`, `math`, `collections`), FastAPI, pytest.

## Global Constraints

- Không thêm thư viện mới — chỉ chuẩn thư viện + dep đã có.
- Không dùng embedding/vector DB (BM25 thuần).
- Chỉ fallback khi tràn: `context_fits=True` → nguyên văn (không hồi quy); `False` → BM25.
- Trích dẫn (`rules.resolve_citation` trên `SECTIONS`) không đổi.
- Mục định dạng khối: `"# {id}. {title}\n{text}"`, ngăn bằng `\n\n`.
- BM25 tham số `k1=1.5`, `b=0.75`.
- `CONTEXT_BUDGET_CHARS = int(max(LLM_NUM_CTX - 512, 0) * 2.5 * 0.8)` (mặc định num_ctx=4096).
- Vietnamese user-facing text.
- Python 3.10+.
- Spec nguồn: `docs/superpowers/specs/2026-12-16-hybrid-rag-design.md`.

---

## File Structure

- **Create `app/retrieval.py`** — `tokenize`, `class BM25`, `select_context`.
- **Create `tests/test_retrieval.py`** — unit test.
- **Modify `app/main.py`** — `CONTEXT_BUDGET_CHARS`, `get_context`, dùng trong `build_answer` + nhánh stream.
- **Modify `tests/test_api.py`** — test `get_context` (full vs retrieval).
- **Modify `README.md`** — mô tả chế độ lai.

---

### Task 1: `app/retrieval.py` — BM25 + select_context (thuần)

**Files:**
- Create: `app/retrieval.py`
- Test: `tests/test_retrieval.py`

**Interfaces:**
- Consumes: không có (nhận `sections` dạng `{id, title, text}` từ `rules.parse_sections`).
- Produces:
  - `tokenize(text: str) -> list[str]`.
  - `class BM25` với `__init__(self, sections, k1=1.5, b=0.75)` và `rank(self, query: str) -> list[tuple[dict, float]]`.
  - `select_context(sections: list[dict], query: str, char_budget: int) -> str`.

- [ ] **Step 1: Write the failing tests**

Tạo `tests/test_retrieval.py`:

```python
"""Unit test cho app/retrieval.py — thuần."""
from app import retrieval
from app.rag_chain import load_document
from app import rules

SECTIONS = rules.parse_sections(load_document())


def test_tokenize_lowercases_and_splits():
    assert retrieval.tokenize("Giờ làm việc, 08:00!") == ["giờ", "làm", "việc", "08", "00"]
    assert retrieval.tokenize("") == []


def test_rank_puts_leave_section_first():
    ranked = retrieval.BM25(SECTIONS).rank("nghỉ phép mấy ngày trong năm")
    assert ranked[0][0]["id"] == "6"
    # điểm giảm dần
    scores = [s for _, s in ranked]
    assert scores == sorted(scores, reverse=True)


def test_rank_puts_working_hours_first():
    ranked = retrieval.BM25(SECTIONS).rank("giờ làm việc buổi sáng")
    assert ranked[0][0]["id"] == "2"


def test_select_context_includes_relevant_and_respects_budget():
    ctx = retrieval.select_context(SECTIONS, "nghỉ phép mấy ngày", char_budget=500)
    assert "phép" in ctx.lower()
    assert len(ctx) <= 500  # có chỗ cho >1 mục ngắn, không vượt budget
    assert len(ctx) < len(load_document())


def test_select_context_nonsense_query_still_returns_content():
    ctx = retrieval.select_context(SECTIONS, "xyz qwerty zzz", char_budget=400)
    assert ctx.strip() != ""
    assert len(ctx) <= 400


def test_select_context_empty_sections():
    assert retrieval.select_context([], "bất kỳ", char_budget=500) == ""
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_retrieval.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.retrieval'`.

- [ ] **Step 3: Write implementation**

Tạo `app/retrieval.py`:

```python
"""Truy hồi BM25 trên các mục nội quy — dùng khi tài liệu vượt ngân sách ngữ cảnh.
Thuần, không phụ thuộc web/DB — test offline."""
import re
import math
from collections import Counter

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


class BM25:
    def __init__(self, sections: list[dict], k1: float = 1.5, b: float = 0.75):
        self.sections = sections
        self.k1 = k1
        self.b = b
        self.docs = [tokenize(s.get("text", "")) for s in sections]
        self.doc_len = [len(d) for d in self.docs]
        n = len(self.docs)
        self.avgdl = (sum(self.doc_len) / n) if n else 0.0
        self.tf = [Counter(d) for d in self.docs]
        df: Counter = Counter()
        for d in self.docs:
            for term in set(d):
                df[term] += 1
        self.idf = {
            term: math.log(1 + (n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def _score(self, query_terms: list[str], i: int) -> float:
        if not self.doc_len[i] or not self.avgdl:
            return 0.0
        tf = self.tf[i]
        score = 0.0
        for term in query_terms:
            freq = tf.get(term, 0)
            if not freq:
                continue
            idf = self.idf.get(term, 0.0)
            denom = freq + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl)
            score += idf * (freq * (self.k1 + 1)) / denom
        return score

    def rank(self, query: str) -> list[tuple[dict, float]]:
        terms = tokenize(query)
        scored = [
            (self.sections[i], self._score(terms, i)) for i in range(len(self.sections))
        ]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored


def select_context(sections: list[dict], query: str, char_budget: int) -> str:
    """Chọn các mục liên quan nhất, nối lại trong char_budget. Luôn gồm ít nhất
    mục đầu tiên. Query vô nghĩa (mọi điểm 0) -> chọn theo thứ tự tài liệu."""
    if not sections:
        return ""
    ranked = BM25(sections).rank(query)
    if all(score == 0 for _, score in ranked):
        ordered = list(sections)
    else:
        ordered = [sec for sec, _ in ranked]

    blocks: list[str] = []
    used = 0
    for sec in ordered:
        block = f"# {sec['id']}. {sec['title']}\n{sec['text']}"
        sep = 2 if blocks else 0  # độ dài "\n\n"
        if blocks and used + sep + len(block) > char_budget:
            break
        blocks.append(block)
        used += sep + len(block)
    return "\n\n".join(blocks)


__all__ = ["tokenize", "BM25", "select_context"]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_retrieval.py -v`
Expected: PASS (6 test).

> Nếu `test_select_context_includes_relevant_and_respects_budget` fail vì mục nghỉ phép dài hơn 500 ký tự, kiểm tra lại độ dài mục 6 trong `data/company_rules.txt`; mục này ngắn (~200 ký tự) nên vừa. Nếu tài liệu đã bị sửa dài hơn, tăng `char_budget` trong test cho khớp.

- [ ] **Step 5: Commit**

```bash
git add app/retrieval.py tests/test_retrieval.py
git commit -m "feat: add BM25 retrieval over regulation sections"
```

---

### Task 2: Wire `get_context` vào `app/main.py` + docs

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_api.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `retrieval.select_context` (Task 1); `SECTIONS`, `context_text`, `context_fits` (có sẵn trong main).
- Produces: `get_context(question: str) -> str`; `CONTEXT_BUDGET_CHARS` (int).

- [ ] **Step 1: Viết test (failing)**

Thêm vào cuối `tests/test_api.py`:

```python
def test_get_context_full_when_fits(monkeypatch):
    monkeypatch.setattr(main_module, "context_fits", True)
    assert main_module.get_context("giờ làm việc") == main_module.context_text


def test_get_context_retrieves_when_overflow(monkeypatch):
    monkeypatch.setattr(main_module, "context_fits", False)
    monkeypatch.setattr(main_module, "CONTEXT_BUDGET_CHARS", 500)
    ctx = main_module.get_context("nghỉ phép mấy ngày")
    assert "phép" in ctx.lower()
    assert len(ctx) < len(main_module.context_text)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_api.py -k get_context -v`
Expected: FAIL — `AttributeError: module 'app.main' has no attribute 'get_context'`.

- [ ] **Step 3: Sửa `app/main.py`**

3a. Thêm import (cạnh `from app import analytics`):

```python
from app import retrieval
```

3b. Thêm `CONTEXT_BUDGET_CHARS` và `get_context` (ngay sau dòng `SECTIONS = rules.parse_sections(context_text)`):

```python
_num_ctx = int(os.getenv("LLM_NUM_CTX", "4096"))
CONTEXT_BUDGET_CHARS = int(max(_num_ctx - 512, 0) * 2.5 * 0.8)


def get_context(question: str) -> str:
    """Nguyên văn khi tài liệu vừa ngân sách; ngược lại chọn mục liên quan bằng BM25."""
    if context_fits:
        return context_text
    return retrieval.select_context(SECTIONS, question, CONTEXT_BUDGET_CHARS)
```

3c. Sửa `build_answer` dùng `get_context`:

```python
def build_answer(question: str, history) -> str:
    formatted = prompt.format(
        context=get_context(question),
        question=question,
        history=format_history(history),
    )
    return call_llm(formatted).strip()
```

3d. Sửa nhánh stream formatting — tìm trong `ask_question_stream`:

```python
    formatted = prompt.format(
        context=context_text,
        question=question,
        history=format_history(prior),
    )
```
thay bằng:

```python
    formatted = prompt.format(
        context=get_context(question),
        question=question,
        history=format_history(prior),
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_api.py -k get_context -v`
Expected: PASS (2 test).

- [ ] **Step 5: Chạy toàn bộ suite**

Run: `python -m pytest tests/ -q`
Expected: PASS toàn bộ.

- [ ] **Step 6: Cập nhật README**

Trong `README.md`, mục **How it works**, thay đoạn mô tả `check_context_fits`. Tìm:

```markdown
window so you can raise `LLM_NUM_CTX` or switch to a retrieval approach.
```
Thay cả câu chứa nó bằng:

```markdown
window. If the document would overflow, the app automatically falls back to
**BM25 retrieval**: it ranks the regulation sections against the question and
feeds only the most relevant ones (within the context budget) into the prompt,
instead of letting the answer get truncated. Small documents keep using the
full-text mode unchanged.
```

Và trong mục **Features**, thêm sau dòng "Grounded answers":

```markdown
- **Scales to larger rule sets** — hybrid context: full-text for small documents,
  automatic BM25 retrieval of the most relevant sections when the document would
  overflow the model's context window.
```

- [ ] **Step 7: Commit**

```bash
git add app/main.py tests/test_api.py README.md
git commit -m "feat: fall back to BM25 retrieval when the document overflows context"
```

---

## Self-Review Notes

- **Spec coverage:** `tokenize`/`BM25`/`select_context` → Task 1. `get_context` + `CONTEXT_BUDGET_CHARS` + dùng trong build_answer/stream → Task 2. Trích dẫn không đổi (không sửa resolve_citation). Docs → Task 2 (6). Edge cases (rỗng, query vô nghĩa, budget) → Task 1 tests.
- **Type consistency:** `tokenize`, `BM25.rank -> list[tuple[dict,float]]`, `select_context(sections, query, char_budget) -> str`, `get_context(question) -> str`, `CONTEXT_BUDGET_CHARS` dùng thống nhất.
- **Không placeholder:** mọi step có code/lệnh/expected cụ thể.
