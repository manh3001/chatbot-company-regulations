# SSE + Real Citations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Chuyển `/ask_stream` sang SSE có cấu trúc và map trích dẫn của LLM về mục nội quy thật, hiển thị đoạn gốc bằng accordion inline.

**Architecture:** Thêm module thuần `app/rules.py` (parse tài liệu thành mục + map citation). `app/main.py` nạp `SECTIONS` một lần, phát SSE cho `/ask_stream`, thêm `source` cho `/ask` và `/history`. Frontend bỏ `parseCitation`, thêm `parseSSE` thuần, tiêu thụ SSE và dựng chip + accordion.

**Tech Stack:** FastAPI, Starlette StreamingResponse, chuẩn thư viện Python (`re`, `json`), pytest + TestClient, vanilla JS + node:test.

## Global Constraints

- Không thêm thư viện mới — chỉ chuẩn thư viện Python + dep đã có.
- Thông báo lỗi/text tiếng Việt, khớp giọng codebase.
- Lưu trữ **không đổi**: vẫn lưu câu trả lời đầy đủ (gồm dòng `Nguồn:`); map lúc đọc/stream.
- Khung SSE: token `data: {"text": "..."}\n\n`; kết thúc `event: meta\ndata: {"session_id","timestamp","answer","source"}\n\n` (`answer` đã bỏ dòng Nguồn); lỗi `event: error\ndata: {"message": "..."}\n\n`. `source` là `{"id","title","text"}` hoặc `null`.
- `/ask_stream` dùng `media_type="text/event-stream"`, headers `Cache-Control: no-cache`, `X-Accel-Buffering: no`. Bỏ header `X-Session-Id`.
- Python 3.10+.
- Spec nguồn: `docs/superpowers/specs/2026-12-16-sse-citations-design.md`.

---

## File Structure

- **Create `app/rules.py`** — `parse_sections`, `find_section`, `resolve_citation` (thuần).
- **Create `tests/test_rules.py`** — unit test cho rules.
- **Modify `app/main.py`** — nạp `SECTIONS`; `/ask` thêm `source`; `/ask_stream` SSE; `/history` map source.
- **Modify `tests/test_api.py`** — cập nhật test stream (SSE) + thêm test source.
- **Modify `static/lib.js`** — bỏ `parseCitation`, thêm `parseSSE`.
- **Modify `tests/frontend/lib.test.js`** — bỏ test `parseCitation`, thêm test `parseSSE`.
- **Modify `static/script.js`** — tiêu thụ SSE + accordion; `loadHistory` dùng source.
- **Modify `static/style.css`** — style chip bấm được + panel accordion.
- **Modify `README.md`** — ghi chú SSE + nguồn có nội dung.

---

### Task 1: `app/rules.py` — parse mục + map citation

**Files:**
- Create: `app/rules.py`
- Test: `tests/test_rules.py`

**Interfaces:**
- Produces:
  - `parse_sections(text: str) -> list[dict]` — mỗi phần tử `{"id": str, "title": str, "text": str}`.
  - `find_section(sections: list[dict], name: str) -> dict | None`.
  - `resolve_citation(raw_answer: str, sections: list[dict]) -> tuple[str, dict | None]` — trả `(clean_answer, source)`.

- [ ] **Step 1: Write the failing tests**

Tạo `tests/test_rules.py`:

```python
"""Unit test cho app/rules.py — thuần, không cần server."""
from app import rules
from app.rag_chain import load_document

DOC = load_document()
SECTIONS = rules.parse_sections(DOC)


def test_parse_yields_eleven_sections():
    assert len(SECTIONS) == 11
    assert SECTIONS[0]["id"] == "1"
    assert SECTIONS[1]["id"] == "2"
    assert SECTIONS[1]["title"] == "Thời gian làm việc"


def test_section_text_excludes_markup():
    sec2 = next(s for s in SECTIONS if s["id"] == "2")
    assert "08:00" in sec2["text"]
    assert "---" not in sec2["text"]
    assert not sec2["text"].lstrip().startswith("#")
    assert "Mục lục" not in sec2["text"]


def test_find_section_by_number():
    s = rules.find_section(SECTIONS, "Mục 2. Thời gian làm việc")
    assert s is not None and s["id"] == "2"


def test_find_section_by_title_without_number():
    s = rules.find_section(SECTIONS, "thời gian làm việc")
    assert s is not None and s["id"] == "2"


def test_find_section_missing_number_returns_none():
    assert rules.find_section(SECTIONS, "Mục 99") is None


def test_find_section_garbage_returns_none():
    assert rules.find_section(SECTIONS, "xyz không có") is None
    assert rules.find_section(SECTIONS, "") is None


def test_resolve_citation_maps_source():
    raw = "Giờ làm việc 08:00–17:00.\nNguồn: Mục 2. Thời gian làm việc"
    clean, source = rules.resolve_citation(raw, SECTIONS)
    assert clean == "Giờ làm việc 08:00–17:00."
    assert source is not None and source["id"] == "2"
    assert "08:00" in source["text"]


def test_resolve_citation_no_source_line():
    raw = "Không có thông tin trong nội quy."
    clean, source = rules.resolve_citation(raw, SECTIONS)
    assert clean == raw
    assert source is None


def test_resolve_citation_unknown_section_strips_line_but_no_source():
    raw = "Trả lời gì đó.\nNguồn: Mục 99"
    clean, source = rules.resolve_citation(raw, SECTIONS)
    assert clean == "Trả lời gì đó."
    assert source is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_rules.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.rules'`.

- [ ] **Step 3: Write implementation**

Tạo `app/rules.py`:

```python
"""
Parse tài liệu nội quy thành danh sách mục và map trích dẫn ("Nguồn: ...") của
LLM về mục có thật. Thuần, không phụ thuộc web/DOM — test được độc lập.
"""
import re

_SECTION_RE = re.compile(r"^#\s+(\d+)\.\s+(.+?)\s*$")
_SOURCE_RE = re.compile(r"^\s*Nguồn:\s*(.+)$")


def parse_sections(text: str) -> list[dict]:
    """Tách các mục '# N. Tiêu đề'. Bỏ tiêu đề lớn, mục lục, và dấu '---'."""
    collected: list[dict] = []
    current = None
    for line in text.splitlines():
        m = _SECTION_RE.match(line)
        if m:
            if current is not None:
                collected.append(current)
            current = {"id": m.group(1), "title": m.group(2).strip(), "_lines": []}
        elif current is not None:
            current["_lines"].append(line)
    if current is not None:
        collected.append(current)

    result = []
    for s in collected:
        body_lines = [ln for ln in s["_lines"] if ln.strip() != "---"]
        result.append(
            {"id": s["id"], "title": s["title"], "text": "\n".join(body_lines).strip()}
        )
    return result


def find_section(sections: list[dict], name: str) -> dict | None:
    """Khớp theo số mục trước, fallback theo tiêu đề. Không khớp -> None."""
    if not name:
        return None
    m = re.search(r"\d+", name)
    if m:
        num = m.group(0)
        for s in sections:
            if s["id"] == num:
                return s
        return None
    norm = " ".join(name.lower().split())
    for s in sections:
        title = " ".join(s["title"].lower().split())
        if title and (title in norm or norm in title):
            return s
    return None


def resolve_citation(raw_answer: str, sections: list[dict]) -> tuple[str, dict | None]:
    """Tách dòng 'Nguồn:' ở cuối và map sang mục thật.
    Trả (câu trả lời đã bỏ dòng Nguồn, source|None)."""
    raw = str(raw_answer)
    lines = raw.split("\n")
    last = len(lines) - 1
    while last >= 0 and lines[last].strip() == "":
        last -= 1
    if last >= 0:
        m = _SOURCE_RE.match(lines[last])
        if m:
            clean = "\n".join(lines[:last]).strip()
            return clean, find_section(sections, m.group(1).strip())
    return raw.strip(), None


__all__ = ["parse_sections", "find_section", "resolve_citation"]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_rules.py -v`
Expected: PASS (9 test).

- [ ] **Step 5: Commit**

```bash
git add app/rules.py tests/test_rules.py
git commit -m "feat: add rules parser and server-side citation mapping"
```

---

### Task 2: Wire SSE + source vào `app/main.py`

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_api.py`

**Interfaces:**
- Consumes: `rules.parse_sections`, `rules.resolve_citation` (Task 1).
- Produces: `/ask` body có `source`; `/ask_stream` phát SSE (token + `meta` + `error`); `/history` trả `{user, bot, source, timestamp}`.

- [ ] **Step 1: Cập nhật test API (failing)**

Trong `tests/test_api.py`, thêm `import json` ở đầu (sau `import pytest`), và thêm helper + thay 2 test stream cũ.

Thêm helper (đặt sau các import, trước fixtures):

```python
def _parse_sse(text: str):
    """Tách khung SSE 'event/data' thành list (event, payload_dict)."""
    frames = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event, data = "message", None
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = line[len("data:"):].strip()
        frames.append((event, json.loads(data) if data else None))
    return frames
```

Thay `test_stream_returns_session_header` bằng:

```python
def test_stream_emits_tokens_and_meta(client, fake_llm, monkeypatch):
    class _FakeLLM:
        def stream(self, formatted):
            yield "Giờ làm việc 08:00–17:00.\n"
            yield "Nguồn: Mục 2. Thời gian làm việc"

    monkeypatch.setattr(main_module, "llm", _FakeLLM())
    with client.stream("POST", "/ask_stream", json={"question": "Giờ làm?"}) as r:
        assert r.status_code == 200
        assert "text/event-stream" in r.headers["content-type"]
        body = "".join(r.iter_text())
    frames = _parse_sse(body)
    events = [e for e, _ in frames]
    assert any(e == "message" for e in events)  # có token
    assert "meta" in events
    meta = next(d for e, d in frames if e == "meta")
    from app import security
    assert security.verify_session(meta["session_id"]) is True
    assert meta["source"]["id"] == "2"
    assert "Nguồn" not in meta["answer"]
```

Thay `test_cached_stream_sets_session_header` bằng:

```python
def test_cached_stream_emits_meta(client, fake_llm):
    q = "Giờ làm việc?"
    main_module.CACHE[main_module.normalize_question(q)] = {
        "answer": "8h-17h.\nNguồn: Mục 2. Thời gian làm việc",
        "timestamp": "2026-01-01 00:00:00",
    }
    with client.stream("POST", "/ask_stream", json={"question": q}) as r:
        body = "".join(r.iter_text())
    frames = _parse_sse(body)
    meta = next(d for e, d in frames if e == "meta")
    assert meta["source"]["id"] == "2"
    assert meta["answer"] == "8h-17h."
    assert meta["timestamp"] == "2026-01-01 00:00:00"
```

Thêm 2 test mới (cuối file):

```python
def test_ask_returns_source(client, fake_llm, monkeypatch):
    monkeypatch.setattr(
        main_module,
        "build_answer",
        lambda q, h: "8h-17h.\nNguồn: Mục 2. Thời gian làm việc",
    )
    data = client.post("/ask", json={"question": "Giờ làm?"}).json()
    assert data["source"]["id"] == "2"
    assert "08:00" in data["source"]["text"]


def test_history_maps_source_and_strips_line(client, fake_llm, monkeypatch):
    monkeypatch.setattr(
        main_module,
        "build_answer",
        lambda q, h: "8h-17h.\nNguồn: Mục 2. Thời gian làm việc",
    )
    sid = client.post("/ask", json={"question": "Giờ làm?"}).json()["session_id"]
    hist = client.get(f"/history/{sid}").json()["history"]
    assert hist[0]["bot"] == "8h-17h."
    assert hist[0]["source"]["id"] == "2"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_api.py -k "stream or source" -v`
Expected: FAIL — content-type vẫn `text/plain`, không có khung `meta`, `/ask` chưa có `source`.

- [ ] **Step 3: Sửa `app/main.py`**

3a. Thêm `import json` (cạnh các import chuẩn ở đầu) và import rules:

```python
import json
```
và (cạnh `from app import security`):
```python
from app import rules
```

3b. Nạp `SECTIONS` sau khi có `context_text` (ngay sau dòng `DOC_HASH = components["doc_hash"]`):

```python
SECTIONS = rules.parse_sections(context_text)
```

3c. Thêm helper SSE (đặt cạnh `resolve_session`):

```python
def _sse(data: dict, event: str | None = None) -> str:
    prefix = f"event: {event}\n" if event else ""
    return f"{prefix}data: {json.dumps(data, ensure_ascii=False)}\n\n"
```

3d. `/ask` — thêm `source` ở cả nhánh cache và nhánh thường. Trong nhánh cache, thay khối return JSONResponse để thêm `source`:

```python
        if cached:
            logger.info("Lấy câu trả lời từ cache")
            _, source = rules.resolve_citation(cached["answer"], SECTIONS)
            return JSONResponse(
                {
                    "session_id": session_id,
                    "question": question,
                    "answer": cached["answer"],
                    "response_time": round(time.time() - start, 3),
                    "cached": True,
                    "timestamp": cached["timestamp"],
                    "source": source,
                }
            )
```

Và trong nhánh thường, thay khối return JSONResponse:

```python
        _, source = rules.resolve_citation(answer, SECTIONS)
        return JSONResponse(
            {
                "session_id": session_id,
                "question": question,
                "answer": answer,
                "response_time": elapsed,
                "cached": False,
                "timestamp": timestamp,
                "source": source,
            }
        )
```

3e. Thay toàn bộ thân `/ask_stream` (từ sau dòng `is_first_turn = len(prior) == 0` tới hết hàm) bằng SSE:

```python
    sse_headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

    if is_first_turn:
        cached = CACHE.get(normalize_question(question))
        if cached:
            logger.info("Stream câu trả lời từ cache")

            def cached_gen():
                raw = cached["answer"]
                yield _sse({"text": raw})
                clean, source = rules.resolve_citation(raw, SECTIONS)
                yield _sse(
                    {
                        "session_id": session_id,
                        "timestamp": cached["timestamp"],
                        "answer": clean,
                        "source": source,
                    },
                    event="meta",
                )

            return StreamingResponse(
                cached_gen(), media_type="text/event-stream", headers=sse_headers
            )

    formatted = prompt.format(
        context=context_text,
        question=question,
        history=format_history(prior),
    )
    first_turn = is_first_turn

    def generator():
        parts = []
        try:
            for chunk in llm.stream(formatted):
                text = chunk if isinstance(chunk, str) else str(chunk)
                parts.append(text)
                yield _sse({"text": text})
        except Exception as e:
            logger.exception("❌ Lỗi streaming")
            yield _sse({"message": str(e)}, event="error")
            return
        raw = "".join(parts).strip()
        if not raw:
            yield _sse({"message": "Không có câu trả lời phù hợp."}, event="error")
            return
        timestamp = store_answer(session_id, question, raw, first_turn)
        clean, source = rules.resolve_citation(raw, SECTIONS)
        yield _sse(
            {
                "session_id": session_id,
                "timestamp": timestamp,
                "answer": clean,
                "source": source,
            },
            event="meta",
        )

    return StreamingResponse(
        generator(), media_type="text/event-stream", headers=sse_headers
    )
```

(Xoá dòng `headers = {"X-Session-Id": session_id}` cũ.)

3f. `/history` — map source mỗi lượt:

```python
@app.get("/history/{session_id}", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def get_history(session_id: str):
    if not security.verify_session(session_id):
        raise HTTPException(status_code=403, detail="Session không hợp lệ.")
    rows = await run_in_threadpool(storage.get_history, session_id, MAX_HISTORY)
    history = []
    for r in rows:
        clean, source = rules.resolve_citation(r["bot"], SECTIONS)
        history.append(
            {"user": r["user"], "bot": clean, "source": source, "timestamp": r["timestamp"]}
        )
    return {"session_id": session_id, "history": history}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_api.py -v`
Expected: PASS toàn bộ (gồm test cũ không đụng stream vẫn xanh).

- [ ] **Step 5: Chạy toàn bộ suite Python**

Run: `python -m pytest tests/ -q`
Expected: PASS toàn bộ.

- [ ] **Step 6: Commit**

```bash
git add app/main.py tests/test_api.py
git commit -m "feat: SSE streaming with structured citation metadata"
```

---

### Task 3: `parseSSE` thuần trong `static/lib.js`

**Files:**
- Modify: `static/lib.js`
- Modify: `tests/frontend/lib.test.js`

**Interfaces:**
- Produces: `parseSSE(buffer: string) -> { events: {event: string, data: string}[], rest: string }`.
- Removes: `parseCitation` (server đã đảm nhận).

- [ ] **Step 1: Sửa test frontend (failing)**

Trong `tests/frontend/lib.test.js`:

Đổi dòng require (dòng 3):

```javascript
const { escapeHtml, renderMarkdown, parseSSE } = require("../../static/lib.js");
```

Xoá 3 test `parseCitation` (các test "parseCitation splits off...", "parseCitation returns null source...", "parseCitation ignores trailing blank lines...").

Thêm test `parseSSE` (cuối file):

```javascript
test("parseSSE returns complete frames and keeps the remainder", () => {
  const { events, rest } = parseSSE(
    'data: {"text":"a"}\n\nevent: meta\ndata: {"x":1}\n\ndata: {"text":"b"}'
  );
  assert.equal(events.length, 2);
  assert.equal(events[0].event, "message");
  assert.equal(events[0].data, '{"text":"a"}');
  assert.equal(events[1].event, "meta");
  assert.equal(rest, 'data: {"text":"b"}');
});

test("parseSSE completes a split frame across two calls", () => {
  const first = parseSSE('data: {"text":"a"}\n\nev');
  assert.equal(first.events.length, 1);
  assert.equal(first.rest, "ev");
  const second = parseSSE(first.rest + "ent: meta\ndata: {}\n\n");
  assert.equal(second.events.length, 1);
  assert.equal(second.events[0].event, "meta");
  assert.equal(second.rest, "");
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `node --test tests/frontend/lib.test.js`
Expected: FAIL — `parseSSE` chưa tồn tại (undefined).

- [ ] **Step 3: Sửa `static/lib.js`**

Xoá hàm `parseCitation` (toàn bộ khối từ `function parseCitation(text) {` tới `}` ngay trước `if (typeof module ...`).

Thêm `parseSSE` (trước khối `module.exports`):

```javascript
// Gom các khung SSE hoàn chỉnh (ngăn bằng "\n\n") từ buffer đang tích luỹ.
// Trả { events, rest }; `rest` là phần khung chưa hoàn chỉnh để nối chunk sau.
function parseSSE(buffer) {
  const events = [];
  let idx;
  while ((idx = buffer.indexOf("\n\n")) !== -1) {
    const block = buffer.slice(0, idx);
    buffer = buffer.slice(idx + 2);
    let event = "message";
    let data = "";
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    }
    if (data) events.push({ event, data });
  }
  return { events, rest: buffer };
}
```

Đổi dòng export:

```javascript
if (typeof module !== "undefined" && module.exports) {
  module.exports = { escapeHtml, renderMarkdown, parseSSE };
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `node --test tests/frontend/lib.test.js`
Expected: PASS (các test còn lại + 2 test parseSSE).

- [ ] **Step 5: Commit**

```bash
git add static/lib.js tests/frontend/lib.test.js
git commit -m "feat: replace client parseCitation with pure parseSSE"
```

---

### Task 4: Frontend tiêu thụ SSE + accordion nguồn (`script.js`, `style.css`, README)

**Files:**
- Modify: `static/script.js`
- Modify: `static/style.css`
- Modify: `README.md`

**Interfaces:**
- Consumes: `parseSSE` (Task 3); SSE của `/ask_stream` và `source` của `/history` (Task 2).

> DOM/network — không có harness tự động; kiểm thử thủ công ở Step cuối.

- [ ] **Step 1: `finalize` nhận source có cấu trúc + accordion**

Trong `static/script.js`, thay khối `finalize(rawAnswer, timestamp) { ... }` trong `startBotMessage` bằng:

```javascript
    finalize(answer, timestamp, source) {
      body.innerHTML = renderMarkdown(answer || "");

      if (source) {
        const chip = document.createElement("button");
        chip.className = "source-chip";
        chip.type = "button";
        chip.textContent = "Nguồn: " + source.title;

        const panel = document.createElement("div");
        panel.className = "source-panel";
        panel.hidden = true;
        panel.innerHTML = renderMarkdown(source.text || "");

        chip.addEventListener("click", () => {
          panel.hidden = !panel.hidden;
          scrollToBottom();
        });
        msg.append(chip, panel);
      }

      const meta = document.createElement("div");
      meta.className = "message-meta";
      const time = document.createElement("span");
      time.textContent = timestamp || nowStamp();
      const copy = document.createElement("button");
      copy.className = "copy-btn";
      copy.type = "button";
      copy.textContent = "Sao chép";
      copy.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(answer || "");
          copy.textContent = "Đã sao chép";
        } catch {
          copy.textContent = "Không sao chép được";
        }
        setTimeout(() => (copy.textContent = "Sao chép"), 1500);
      });
      meta.append(time, copy);
      msg.appendChild(meta);
      scrollToBottom();
    },
```

- [ ] **Step 2: `pushToken` tích luỹ delta**

Thay helper `pushToken` trong `startBotMessage`:

```javascript
    pushToken(delta) {
      if (!started) {
        body.innerHTML = "";
        started = true;
      }
      body.textContent += delta;
      scrollToBottom();
    },
```

- [ ] **Step 3: `appendBotMessage` truyền source**

Thay hàm `appendBotMessage`:

```javascript
// Dựng lại một câu trả lời đã biết đầy đủ (dùng khi khôi phục lịch sử).
function appendBotMessage(answer, timestamp, source) {
  const handle = startBotMessage();
  handle.finalize(answer, timestamp, source);
}
```

- [ ] **Step 4: `sendMessage` tiêu thụ SSE**

Thay khối từ `const serverSession = response.headers.get("X-Session-Id");` tới hết phần đọc stream (trước `} catch (err) {`) bằng:

```javascript
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalized = false;

    const handleEvents = (events) => {
      for (const ev of events) {
        let payload;
        try {
          payload = JSON.parse(ev.data);
        } catch {
          continue;
        }
        if (ev.event === "meta") {
          if (payload.session_id) setSessionId(payload.session_id);
          bot.finalize(payload.answer, payload.timestamp, payload.source);
          finalized = true;
        } else if (ev.event === "error") {
          bot.error(payload.message || "Đã xảy ra lỗi.");
          finalized = true;
        } else if (payload.text) {
          bot.pushToken(payload.text);
        }
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const { events, rest } = parseSSE(buffer);
      buffer = rest;
      handleEvents(events);
    }
    buffer += decoder.decode();
    handleEvents(parseSSE(buffer + "\n\n").events);

    if (!finalized) {
      bot.error("Xin lỗi, tôi chưa có câu trả lời phù hợp.");
    }
```

- [ ] **Step 5: `loadHistory` truyền source**

Thay dòng gọi trong vòng lặp `loadHistory`:

```javascript
    for (const turn of turns) {
      appendUserMessage(turn.user, turn.timestamp);
      appendBotMessage(turn.bot, turn.timestamp, turn.source);
    }
```

- [ ] **Step 6: Style chip bấm được + panel accordion**

Trong `static/style.css`, thay khối `.source-chip { ... }` hiện có (giữ các thuộc tính cũ, thêm con trỏ + reset nút) và thêm `.source-panel`. Tìm khối bắt đầu `.source-chip {` và thay bằng:

```css
.source-chip {
  font-size: 0.78rem;
  color: var(--text-muted);
  background: rgba(127, 127, 127, 0.12);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 2px 10px;
  margin-top: 6px;
  cursor: pointer;
  align-self: flex-start;
}
.source-chip:hover {
  background: rgba(127, 127, 127, 0.2);
}
.source-panel {
  margin-top: 6px;
  padding: 8px 12px;
  font-size: 0.85rem;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: rgba(127, 127, 127, 0.06);
  max-width: 100%;
}
.source-panel p { margin: 0 0 6px; }
.source-panel p:last-child { margin-bottom: 0; }
```

> Lưu ý: giữ nguyên các dòng còn lại của khối `.source-chip` cũ nếu khác; mục tiêu là có `border-radius`, `padding`, `margin-top`, `cursor: pointer`, và reset nền/nút. Nếu khối cũ có thuộc tính `border-radius`/`padding` khác, thay bằng khối trên.

- [ ] **Step 7: Ghi chú README**

Trong `README.md`, mục **Features**, thay dòng mô tả streaming/citation. Tìm:

```markdown
- **Streaming responses** — token-by-token output via a dedicated endpoint.
```
và dòng:
```markdown
- **Source citation** — each answer references the relevant section of the rules.
```
Thay bằng:
```markdown
- **Source citation** — answers map to the actual regulation section; the web UI
  shows a "Nguồn" chip that expands to reveal the original section text.
- **Streaming responses** — Server-Sent Events (SSE) stream tokens and deliver
  structured metadata (session, timestamp, source) in a final `meta` event.
```

- [ ] **Step 8: Kiểm thử thủ công**

1. `ollama serve` + `uvicorn app.main:app --reload`, mở `http://127.0.0.1:8000/`.
2. Hỏi "Giờ làm việc?" → câu trả lời stream dần; cuối có chip "Nguồn: Thời gian làm việc".
3. Bấm chip → accordion mở ra hiển thị nội dung Mục 2; bấm lại → đóng.
4. DevTools → Network → `/ask_stream`: Response là `text/event-stream`, thấy các dòng `data:` và một `event: meta`.
5. Reload trang → lịch sử khôi phục kèm chip/accordion đúng.
6. Hỏi câu không có trong nội quy → trả lời "Không có thông tin..."; không có chip.

- [ ] **Step 9: Commit**

```bash
git add static/script.js static/style.css README.md
git commit -m "feat: consume SSE and show source section as inline accordion"
```

---

## Self-Review Notes

- **Spec coverage:** SSE framing → Task 2 (3e) + Task 3/4. `rules.py` parse+map → Task 1. `/ask` source → Task 2 (3d). `/history` map → Task 2 (3f). Bỏ `parseCitation`, thêm `parseSSE` → Task 3. Accordion inline + chip → Task 4 (1,6). meta mang `answer` sạch → Task 2 (3e) + Task 4 (finalize dùng `payload.answer`). History khôi phục có source → Task 4 (3,5). README → Task 4 (7).
- **Type consistency:** `parse_sections`/`find_section`/`resolve_citation`/`_sse`/`SECTIONS`/`parseSSE`/`finalize(answer,timestamp,source)`/`appendBotMessage(answer,timestamp,source)` dùng thống nhất qua các task.
- **Không placeholder:** mọi step có code/lệnh/expected cụ thể.
