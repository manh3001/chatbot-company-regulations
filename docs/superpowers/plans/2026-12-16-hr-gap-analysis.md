# HR Gap Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Thu thập phản hồi 👍/👎 và dựng dashboard HR cho thấy lỗ hổng nội quy (câu "không có thông tin", câu bị 👎, thống kê, lọc theo thời gian).

**Architecture:** Thêm cột `rating` vào bảng `turns` (migration) và các hàm truy vấn thô trong `storage`. Module thuần `app/analytics.py` tổng hợp số liệu. `app/main.py` phơi `turn_id`, thêm `/feedback`, `/admin/stats`, `/admin`. Dashboard là trang tĩnh gọi API có khoá `ADMIN_KEY`.

**Tech Stack:** FastAPI, SQLite (stdlib `sqlite3`), chuẩn thư viện Python, pytest + TestClient, vanilla JS.

## Global Constraints

- Không thêm thư viện mới — chỉ chuẩn thư viện + dep đã có.
- Thông báo/text tiếng Việt, khớp giọng codebase.
- Hằng số no-info: `"Không có thông tin trong nội quy."` (so khớp sau `.strip()`).
- `ADMIN_KEY` trống → `/admin/stats` trả **503** (khác `API_KEY` vốn trống=tắt auth); có giá trị → yêu cầu header `X-Admin-Key` khớp `hmac.compare_digest`, sai/thiếu → 401.
- `/feedback` bảo vệ bằng `require_api_key` + `rate_limit` như `/ask`.
- Migration idempotent (DB cũ không có `rating` vẫn nâng cấp êm).
- `top_gaps` chỉ từ tín hiệu no-info; `source=null` là số `no_citation` trong stats.
- Python 3.10+.
- Spec nguồn: `docs/superpowers/specs/2026-12-16-hr-gap-analysis-design.md`.

---

## File Structure

- **Modify `app/storage.py`** — migration `rating`; `add_turn` trả id; `set_rating`; `all_turns`; `get_history` kèm `id`.
- **Create `app/analytics.py`** — `summarize` (thuần).
- **Modify `app/security.py`** — `require_admin_key`.
- **Modify `app/main.py`** — phơi `turn_id`; `/feedback`; `/admin/stats`; `/admin`.
- **Modify `static/script.js`** — nút 👍/👎.
- **Create `static/admin.html`, `static/admin.js`** — dashboard.
- **Modify `static/style.css`** — nút feedback + dashboard.
- **Create `tests/test_storage.py`, `tests/test_analytics.py`**; **Modify `tests/test_api.py`, `tests/test_security.py`, `tests/conftest.py`**.
- **Modify `.env.example`, `README.md`**.

---

### Task 1: `storage.py` — rating, migration, id, truy vấn

**Files:**
- Modify: `app/storage.py`
- Test: `tests/test_storage.py` (create)

**Interfaces:**
- Produces:
  - `add_turn(session_id, question, answer, timestamp) -> int` (trả id).
  - `set_rating(turn_id: int, rating: int) -> bool`.
  - `all_turns(since_ts: str | None = None) -> list[dict]` — `{id, question, answer, rating, timestamp}`, mới nhất trước.
  - `get_history(...)` trả thêm khoá `id` mỗi lượt.

- [ ] **Step 1: Write the failing tests**

Tạo `tests/test_storage.py`:

```python
"""Unit test cho app/storage.py (DB tạm do conftest cấu hình)."""
from app import storage


def test_add_turn_returns_increasing_ids():
    storage.clear_all()
    a = storage.add_turn("s", "q1", "a1", "2026-01-01 00:00:00")
    b = storage.add_turn("s", "q2", "a2", "2026-01-02 00:00:00")
    assert isinstance(a, int) and b > a


def test_set_rating_updates_and_reports():
    storage.clear_all()
    tid = storage.add_turn("s", "q", "a", "2026-01-01 00:00:00")
    assert storage.set_rating(tid, -1) is True
    assert storage.set_rating(999999, 1) is False
    row = next(t for t in storage.all_turns() if t["id"] == tid)
    assert row["rating"] == -1


def test_all_turns_filters_by_since():
    storage.clear_all()
    storage.add_turn("s", "old", "a", "2026-01-01 00:00:00")
    storage.add_turn("s", "new", "a", "2026-06-01 00:00:00")
    rows = storage.all_turns(since_ts="2026-03-01 00:00:00")
    assert [r["question"] for r in rows] == ["new"]


def test_get_history_includes_id():
    storage.clear_all()
    storage.add_turn("s", "q", "a", "2026-01-01 00:00:00")
    h = storage.get_history("s")
    assert isinstance(h[0]["id"], int)
    assert h[0]["user"] == "q"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_storage.py -v`
Expected: FAIL — `set_rating`/`all_turns` chưa có; `add_turn` trả None.

- [ ] **Step 3: Sửa `app/storage.py`**

Thay hàm `_get_conn` để thêm migration (thêm trước `_conn.commit()`):

```python
def _get_conn():
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS turns (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                question    TEXT NOT NULL,
                answer      TEXT NOT NULL,
                timestamp   TEXT NOT NULL
            )
            """
        )
        _conn.execute("CREATE INDEX IF NOT EXISTS idx_session ON turns(session_id)")
        cols = [r[1] for r in _conn.execute("PRAGMA table_info(turns)").fetchall()]
        if "rating" not in cols:
            _conn.execute("ALTER TABLE turns ADD COLUMN rating INTEGER")
        _conn.commit()
    return _conn
```

Thay `add_turn` (trả id):

```python
def add_turn(session_id: str, question: str, answer: str, timestamp: str) -> int:
    with _lock:
        conn = _get_conn()
        cur = conn.execute(
            "INSERT INTO turns (session_id, question, answer, timestamp) VALUES (?, ?, ?, ?)",
            (session_id, question, answer, timestamp),
        )
        conn.commit()
        return cur.lastrowid
```

Thay `get_history` (thêm id):

```python
def get_history(session_id: str, limit: int = 50):
    with _lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT id, question, answer, timestamp FROM turns "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    rows.reverse()  # trả về theo thứ tự thời gian tăng dần
    return [{"id": i, "user": q, "bot": a, "timestamp": t} for i, q, a, t in rows]
```

Thêm 2 hàm (trước `clear_all`):

```python
def set_rating(turn_id: int, rating: int) -> bool:
    with _lock:
        conn = _get_conn()
        cur = conn.execute("UPDATE turns SET rating = ? WHERE id = ?", (rating, turn_id))
        conn.commit()
        return cur.rowcount > 0


def all_turns(since_ts: str | None = None) -> list[dict]:
    with _lock:
        conn = _get_conn()
        if since_ts:
            rows = conn.execute(
                "SELECT id, question, answer, rating, timestamp FROM turns "
                "WHERE timestamp >= ? ORDER BY id DESC",
                (since_ts,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, question, answer, rating, timestamp FROM turns ORDER BY id DESC"
            ).fetchall()
    return [
        {"id": i, "question": q, "answer": a, "rating": r, "timestamp": t}
        for i, q, a, r, t in rows
    ]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_storage.py -v`
Expected: PASS (4 test).

> Nếu DB tạm cũ còn schema cũ gây lỗi, xoá file tạm `%TEMP%/chatbot_test_history.db` rồi chạy lại — migration sẽ dựng cột `rating`.

- [ ] **Step 5: Commit**

```bash
git add app/storage.py tests/test_storage.py
git commit -m "feat: add rating column, turn ids, and analytics queries to storage"
```

---

### Task 2: `app/analytics.py` — tổng hợp số liệu (thuần)

**Files:**
- Create: `app/analytics.py`
- Test: `tests/test_analytics.py` (create)

**Interfaces:**
- Consumes: `app.rules.resolve_citation` (nhóm 2).
- Produces: `summarize(turns: list[dict], sections: list[dict], top_n: int = 10) -> dict` với khoá `stats` (`{total, no_info, no_info_rate, up, down, no_citation}`), `top_gaps` (`[{question, count}]`), `recent_negatives` (`[{question, answer, timestamp}]`). `NO_INFO` (hằng số).

- [ ] **Step 1: Write the failing tests**

Tạo `tests/test_analytics.py`:

```python
"""Unit test cho app/analytics.py — thuần."""
from app import analytics

SECTIONS = [{"id": "2", "title": "Thời gian làm việc", "text": "08:00–17:00"}]
NO_INFO = analytics.NO_INFO


def _turn(q, a, rating=None, ts="2026-01-01 00:00:00"):
    return {"id": 1, "question": q, "answer": a, "rating": rating, "timestamp": ts}


def test_empty_is_safe():
    s = analytics.summarize([], SECTIONS)
    assert s["stats"]["total"] == 0
    assert s["stats"]["no_info_rate"] == 0
    assert s["top_gaps"] == []
    assert s["recent_negatives"] == []


def test_counts_signals():
    turns = [
        _turn("A?", NO_INFO),
        _turn("B?", "Giờ làm 8h.\nNguồn: Mục 2. Thời gian làm việc", rating=1),
        _turn("C?", "Trả lời không nguồn.", rating=-1),
    ]
    s = analytics.summarize(turns, SECTIONS)
    assert s["stats"]["total"] == 3
    assert s["stats"]["no_info"] == 1
    assert s["stats"]["up"] == 1
    assert s["stats"]["down"] == 1
    # no_citation = câu A (no-info) + câu C (không map được) = 2
    assert s["stats"]["no_citation"] == 2
    assert s["stats"]["no_info_rate"] == round(1 / 3, 3)


def test_top_gaps_groups_normalized_questions():
    turns = [
        _turn("Phụ cấp xăng xe?", NO_INFO),
        _turn("  phụ cấp   XĂNG xe? ", NO_INFO),
        _turn("Du lịch hằng năm?", NO_INFO),
    ]
    gaps = analytics.summarize(turns, SECTIONS)["top_gaps"]
    assert gaps[0]["count"] == 2  # hai câu phụ cấp gộp lại
    assert sum(g["count"] for g in gaps) == 3


def test_recent_negatives_newest_first():
    turns = [
        _turn("Cũ?", "x", rating=-1, ts="2026-01-01 00:00:00"),
        _turn("Mới?", "y", rating=-1, ts="2026-06-01 00:00:00"),
    ]
    neg = analytics.summarize(turns, SECTIONS)["recent_negatives"]
    assert [n["question"] for n in neg] == ["Mới?", "Cũ?"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_analytics.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.analytics'`.

- [ ] **Step 3: Write implementation**

Tạo `app/analytics.py`:

```python
"""Tổng hợp số liệu gap-analysis từ các lượt hội thoại. Thuần, test offline."""
from app import rules

NO_INFO = "Không có thông tin trong nội quy."


def _norm(q: str) -> str:
    return " ".join((q or "").lower().split())


def summarize(turns: list[dict], sections: list[dict], top_n: int = 10) -> dict:
    total = len(turns)
    no_info = up = down = no_citation = 0
    gap_counts: dict[str, list] = {}  # norm -> [count, câu đại diện]
    negatives = []

    for t in turns:
        question = t.get("question") or ""
        answer_raw = t.get("answer") or ""
        answer = answer_raw.strip()
        rating = t.get("rating")

        if answer == NO_INFO:
            no_info += 1
            key = _norm(question)
            if key in gap_counts:
                gap_counts[key][0] += 1
            else:
                gap_counts[key] = [1, question]

        if rules.resolve_citation(answer_raw, sections)[1] is None:
            no_citation += 1

        if rating == 1:
            up += 1
        elif rating == -1:
            down += 1
            negatives.append(
                {
                    "question": question,
                    "answer": answer_raw,
                    "timestamp": t.get("timestamp") or "",
                }
            )

    top_gaps = [
        {"question": q, "count": c}
        for c, q in sorted(gap_counts.values(), key=lambda v: v[0], reverse=True)
    ][:top_n]
    recent_negatives = sorted(
        negatives, key=lambda n: n["timestamp"], reverse=True
    )[:top_n]

    return {
        "stats": {
            "total": total,
            "no_info": no_info,
            "no_info_rate": round(no_info / total, 3) if total else 0,
            "up": up,
            "down": down,
            "no_citation": no_citation,
        },
        "top_gaps": top_gaps,
        "recent_negatives": recent_negatives,
    }


__all__ = ["summarize", "NO_INFO"]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_analytics.py -v`
Expected: PASS (4 test).

- [ ] **Step 5: Commit**

```bash
git add app/analytics.py tests/test_analytics.py
git commit -m "feat: add analytics.summarize for gap analysis"
```

---

### Task 3: `require_admin_key` trong `app/security.py`

**Files:**
- Modify: `app/security.py`
- Test: `tests/test_security.py`

**Interfaces:**
- Produces: `async def require_admin_key(x_admin_key: str | None = Header(default=None))` — `ADMIN_KEY` trống → 503; đúng → qua; sai/thiếu → 401.

- [ ] **Step 1: Write the failing tests**

Thêm vào cuối `tests/test_security.py`:

```python
def test_require_admin_key_blocks_when_unset(monkeypatch):
    monkeypatch.delenv("ADMIN_KEY", raising=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(security.require_admin_key(x_admin_key=None))
    assert exc.value.status_code == 503


def test_require_admin_key_accepts_correct(monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    assert asyncio.run(security.require_admin_key(x_admin_key="hr")) is None


def test_require_admin_key_rejects_wrong(monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(security.require_admin_key(x_admin_key="nope"))
    assert exc.value.status_code == 401
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_security.py -k admin_key -v`
Expected: FAIL — `require_admin_key` chưa tồn tại.

- [ ] **Step 3: Write implementation**

Thêm vào `app/security.py` (sau `require_api_key`):

```python
async def require_admin_key(x_admin_key: str | None = Header(default=None)):
    """Dashboard HR: ADMIN_KEY trống -> 503 (chưa cấu hình); sai/thiếu -> 401."""
    expected = os.getenv("ADMIN_KEY")
    if not expected:
        raise HTTPException(
            status_code=503, detail="Dashboard chưa được cấu hình (thiếu ADMIN_KEY)."
        )
    if not x_admin_key or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=401, detail="Admin key không hợp lệ.")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_security.py -k admin_key -v`
Expected: PASS (3 test).

- [ ] **Step 5: Commit**

```bash
git add app/security.py tests/test_security.py
git commit -m "feat: add require_admin_key dependency for HR dashboard"
```

---

### Task 4: Wire turn_id + /feedback + /admin vào `app/main.py`

**Files:**
- Modify: `app/main.py`
- Modify: `tests/conftest.py`
- Modify: `tests/test_api.py`

**Interfaces:**
- Consumes: `storage.set_rating`, `storage.all_turns`, `analytics.summarize`, `security.require_admin_key` (Tasks 1–3).
- Produces: `/ask` & `/history` có `turn_id`/`id`; SSE `meta` có `turn_id`; `POST /feedback`; `GET /admin/stats?days=N`; `GET /admin`.

- [ ] **Step 1: Cập nhật `tests/conftest.py`**

Thêm (cạnh dòng `os.environ.pop("API_KEY", None)`):

```python
os.environ.pop("ADMIN_KEY", None)  # dashboard tắt mặc định trong test
```

- [ ] **Step 2: Viết test (failing)**

Thêm vào cuối `tests/test_api.py`:

```python
def test_ask_includes_turn_id(client, fake_llm):
    data = client.post("/ask", json={"question": "x"}).json()
    assert isinstance(data["turn_id"], int)


def test_history_includes_turn_id(client, fake_llm):
    sid = client.post("/ask", json={"question": "x"}).json()["session_id"]
    hist = client.get(f"/history/{sid}").json()["history"]
    assert isinstance(hist[0]["id"], int)


def test_stream_meta_includes_turn_id(client, fake_llm, monkeypatch):
    class _FakeLLM:
        def stream(self, formatted):
            yield "Trả lời."

    monkeypatch.setattr(main_module, "llm", _FakeLLM())
    with client.stream("POST", "/ask_stream", json={"question": "q"}) as r:
        body = "".join(r.iter_text())
    meta = next(d for e, d in _parse_sse(body) if e == "meta")
    assert isinstance(meta["turn_id"], int)


def test_feedback_updates_rating(client, fake_llm):
    tid = client.post("/ask", json={"question": "x"}).json()["turn_id"]
    r = client.post("/feedback", json={"turn_id": tid, "rating": "down"})
    assert r.status_code == 200
    assert any(t["id"] == tid and t["rating"] == -1 for t in storage.all_turns())


def test_feedback_bad_rating(client, fake_llm):
    tid = client.post("/ask", json={"question": "x"}).json()["turn_id"]
    assert client.post("/feedback", json={"turn_id": tid, "rating": "meh"}).status_code == 400


def test_feedback_unknown_turn(client, fake_llm):
    assert client.post("/feedback", json={"turn_id": 999999, "rating": "up"}).status_code == 404


def test_admin_stats_requires_config(client, fake_llm, monkeypatch):
    monkeypatch.delenv("ADMIN_KEY", raising=False)
    assert client.get("/admin/stats").status_code == 503


def test_admin_stats_rejects_wrong_key(client, fake_llm, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    assert client.get("/admin/stats").status_code == 401
    ok = client.get("/admin/stats", headers={"X-Admin-Key": "hr"})
    assert ok.status_code == 200
    body = ok.json()
    assert "stats" in body and "top_gaps" in body and "recent_negatives" in body
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python -m pytest tests/test_api.py -k "turn_id or feedback or admin" -v`
Expected: FAIL — chưa có `turn_id`, `/feedback`, `/admin/stats`.

- [ ] **Step 4: Sửa `app/main.py`**

4a. Đổi import datetime và thêm analytics:

```python
from datetime import datetime, timedelta
```
và (cạnh `from app import rules`):
```python
from app import analytics
```

4b. `store_answer` trả `(timestamp, turn_id)`:

```python
def store_answer(session_id: str, question: str, answer: str, is_first_turn: bool) -> tuple[str, int]:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    turn_id = storage.add_turn(session_id, question, answer, timestamp)
    if is_first_turn:
        CACHE[normalize_question(question)] = {"answer": answer, "timestamp": timestamp}
        save_cache(CACHE, DOC_HASH)
    return timestamp, turn_id
```

4c. `/ask` — nhánh cache thêm `"turn_id": None`; nhánh thường nhận `turn_id` và thêm vào body. Nhánh cache return:

```python
            return JSONResponse(
                {
                    "session_id": session_id,
                    "question": question,
                    "answer": cached["answer"],
                    "response_time": round(time.time() - start, 3),
                    "cached": True,
                    "timestamp": cached["timestamp"],
                    "source": source,
                    "turn_id": None,
                }
            )
```

Nhánh thường:

```python
        answer = await run_in_threadpool(build_answer, question, prior)
        timestamp, turn_id = await run_in_threadpool(
            store_answer, session_id, question, answer, is_first_turn
        )
        elapsed = round(time.time() - start, 3)
        logger.info("Trả lời xong trong %ss", elapsed)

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
                "turn_id": turn_id,
            }
        )
```

4d. `/ask_stream` — nhánh cache meta thêm `"turn_id": None`; generator nhận turn_id và đưa vào meta. Trong `cached_gen`, khung meta thêm `"turn_id": None`. Trong `generator`, thay phần cuối:

```python
        timestamp, turn_id = store_answer(session_id, question, raw, first_turn)
        clean, source = rules.resolve_citation(raw, SECTIONS)
        yield _sse(
            {
                "session_id": session_id,
                "timestamp": timestamp,
                "answer": clean,
                "source": source,
                "turn_id": turn_id,
            },
            event="meta",
        )
```

4e. `/history` — thêm `id` mỗi lượt:

```python
        history.append(
            {
                "id": r["id"],
                "user": r["user"],
                "bot": clean,
                "source": source,
                "timestamp": r["timestamp"],
            }
        )
```

4f. Thêm model + endpoint `/feedback` (sau `/history`):

```python
class FeedbackRequest(BaseModel):
    turn_id: int
    rating: str


@app.post("/feedback", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def feedback(req: FeedbackRequest):
    mapping = {"up": 1, "down": -1}
    if req.rating not in mapping:
        raise HTTPException(status_code=400, detail="rating phải là 'up' hoặc 'down'.")
    ok = await run_in_threadpool(storage.set_rating, req.turn_id, mapping[req.rating])
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy lượt hội thoại.")
    return {"ok": True}
```

4g. Thêm endpoint `/admin/stats` và `/admin` (sau `/feedback`):

```python
@app.get("/admin/stats", dependencies=[Depends(security.require_admin_key)])
async def admin_stats(days: int = 0):
    since_ts = None
    if days and days > 0:
        cutoff = datetime.now() - timedelta(days=days)
        since_ts = cutoff.strftime("%Y-%m-%d %H:%M:%S")
    turns = await run_in_threadpool(storage.all_turns, since_ts)
    return analytics.summarize(turns, SECTIONS)


@app.get("/admin")
async def admin_page():
    return FileResponse("static/admin.html")
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_api.py -v`
Expected: PASS toàn bộ.

- [ ] **Step 6: Chạy toàn bộ suite**

Run: `python -m pytest tests/ -q`
Expected: PASS toàn bộ.

- [ ] **Step 7: Commit**

```bash
git add app/main.py tests/conftest.py tests/test_api.py
git commit -m "feat: expose turn ids, add /feedback and /admin endpoints"
```

---

### Task 5: Nút 👍/👎 trong chat (`static/script.js`, `static/style.css`)

**Files:**
- Modify: `static/script.js`
- Modify: `static/style.css`

**Interfaces:**
- Consumes: `/ask_stream` meta `turn_id`, `/history` turn `id`, endpoint `/feedback`.

> DOM/network — kiểm thử thủ công ở Step cuối.

- [ ] **Step 1: `finalize` nhận `turnId` + dựng nút feedback**

Trong `static/script.js`, đổi chữ ký `finalize(answer, timestamp, source)` thành
`finalize(answer, timestamp, source, turnId)`. Ngay trước dòng tạo `const meta =
document.createElement("div");` trong `finalize`, thêm khối nút feedback:

```javascript
      if (turnId != null) {
        const fb = document.createElement("div");
        fb.className = "feedback";
        const up = document.createElement("button");
        up.type = "button";
        up.className = "fb-btn";
        up.textContent = "👍";
        const down = document.createElement("button");
        down.type = "button";
        down.className = "fb-btn";
        down.textContent = "👎";
        const send = async (rating, btn) => {
          try {
            const res = await fetch("/feedback", {
              method: "POST",
              headers: { "Content-Type": "application/json", ...apiKeyHeaders() },
              body: JSON.stringify({ turn_id: turnId, rating }),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            btn.classList.add("chosen");
            up.disabled = true;
            down.disabled = true;
          } catch (err) {
            console.error(err);
          }
        };
        up.addEventListener("click", () => send("up", up));
        down.addEventListener("click", () => send("down", down));
        fb.append(up, down);
        msg.appendChild(fb);
      }
```

- [ ] **Step 2: Truyền `turnId` từ các nơi gọi `finalize`**

`appendBotMessage` (history):

```javascript
function appendBotMessage(answer, timestamp, source, turnId) {
  const handle = startBotMessage();
  handle.finalize(answer, timestamp, source, turnId);
}
```

Trong `handleEvents` của `sendMessage`, nhánh meta:

```javascript
        if (ev.event === "meta") {
          if (payload.session_id) setSessionId(payload.session_id);
          bot.finalize(payload.answer, payload.timestamp, payload.source, payload.turn_id);
          finalized = true;
        }
```

Trong `loadHistory`, vòng lặp:

```javascript
    for (const turn of turns) {
      appendUserMessage(turn.user, turn.timestamp);
      appendBotMessage(turn.bot, turn.timestamp, turn.source, turn.id);
    }
```

- [ ] **Step 3: Style nút feedback**

Thêm vào `static/style.css` (sau khối `.copy-btn`):

```css
.feedback { display: flex; gap: 6px; margin-top: 4px; }
.fb-btn {
  background: none;
  border: 1px solid var(--border);
  border-radius: 6px;
  cursor: pointer;
  font-size: 0.85rem;
  padding: 1px 6px;
  line-height: 1.4;
}
.fb-btn:hover { border-color: var(--accent); }
.fb-btn.chosen { background: rgba(127, 127, 127, 0.2); }
.fb-btn:disabled { cursor: default; opacity: 0.8; }
```

- [ ] **Step 4: Kiểm thử thủ công**

1. `ollama serve` + `uvicorn app.main:app --reload`, mở `http://127.0.0.1:8000/`.
2. Hỏi 1 câu → dưới câu trả lời có 👍 👎. Bấm 👎 → nút nổi bật, cả hai bị khoá.
3. DevTools → Network: `POST /feedback` trả 200.
4. Reload trang → lịch sử khôi phục vẫn có nút feedback (chưa chọn lại được là chấp nhận; trạng thái rating không hiển thị lại — ngoài phạm vi).

- [ ] **Step 5: Commit**

```bash
git add static/script.js static/style.css
git commit -m "feat: add thumbs up/down feedback buttons to chat"
```

---

### Task 6: Dashboard HR (`static/admin.html`, `static/admin.js`, `static/style.css`)

**Files:**
- Create: `static/admin.html`, `static/admin.js`
- Modify: `static/style.css`

**Interfaces:**
- Consumes: `GET /admin/stats?days=N` (header `X-Admin-Key`), `GET /admin`.

> DOM/network — kiểm thử thủ công ở Step cuối.

- [ ] **Step 1: Tạo `static/admin.html`**

```html
<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>HR Dashboard — Gap Analysis</title>
  <link rel="stylesheet" href="/static/style.css" />
</head>
<body>
  <div class="app">
    <header class="app-header">
      <h1>Gap Analysis — Nội quy</h1>
      <div class="header-actions">
        <input id="admin-key" type="password" placeholder="ADMIN_KEY" aria-label="ADMIN_KEY" />
        <select id="range" aria-label="Khoảng thời gian">
          <option value="7">7 ngày</option>
          <option value="30" selected>30 ngày</option>
          <option value="0">Tất cả</option>
        </select>
        <button id="refresh" type="button">Tải</button>
      </div>
    </header>
    <main id="dash" class="chat-box">
      <div id="dash-msg" class="empty-state">Nhập ADMIN_KEY rồi bấm Tải.</div>
      <section id="stats" class="dash-section" hidden></section>
      <section id="gaps" class="dash-section" hidden></section>
      <section id="negatives" class="dash-section" hidden></section>
    </main>
  </div>
  <script src="/static/admin.js"></script>
</body>
</html>
```

- [ ] **Step 2: Tạo `static/admin.js`**

```javascript
const keyInput = document.getElementById("admin-key");
const rangeSel = document.getElementById("range");
const refreshBtn = document.getElementById("refresh");
const dashMsg = document.getElementById("dash-msg");
const statsEl = document.getElementById("stats");
const gapsEl = document.getElementById("gaps");
const negEl = document.getElementById("negatives");

const ADMIN_KEY = "chat_admin_key";
keyInput.value = localStorage.getItem(ADMIN_KEY) || "";

function show(el, html) {
  el.innerHTML = html;
  el.hidden = false;
}

function esc(s) {
  const d = document.createElement("div");
  d.textContent = s == null ? "" : String(s);
  return d.innerHTML;
}

async function load() {
  const key = keyInput.value.trim();
  if (!key) {
    dashMsg.textContent = "Nhập ADMIN_KEY rồi bấm Tải.";
    dashMsg.hidden = false;
    return;
  }
  localStorage.setItem(ADMIN_KEY, key);
  const days = rangeSel.value;
  try {
    const res = await fetch(`/admin/stats?days=${days}`, {
      headers: { "X-Admin-Key": key },
    });
    if (res.status === 401) throw new Error("Sai ADMIN_KEY.");
    if (res.status === 503) throw new Error("Server chưa cấu hình ADMIN_KEY.");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    render(await res.json());
    dashMsg.hidden = true;
  } catch (err) {
    dashMsg.textContent = err.message || "Lỗi tải dữ liệu.";
    dashMsg.hidden = false;
    statsEl.hidden = gapsEl.hidden = negEl.hidden = true;
  }
}

function render(data) {
  const s = data.stats;
  show(
    statsEl,
    `<h2>Tổng quan</h2>
     <ul>
       <li>Tổng số câu hỏi: <strong>${s.total}</strong></li>
       <li>"Không có thông tin": <strong>${s.no_info}</strong> (${(s.no_info_rate * 100).toFixed(1)}%)</li>
       <li>Thiếu trích dẫn: <strong>${s.no_citation}</strong></li>
       <li>👍 ${s.up} · 👎 ${s.down}</li>
     </ul>`
  );

  const gapRows = data.top_gaps.length
    ? data.top_gaps
        .map((g) => `<tr><td>${esc(g.question)}</td><td>${g.count}</td></tr>`)
        .join("")
    : `<tr><td colspan="2">Không có.</td></tr>`;
  show(
    gapsEl,
    `<h2>Top câu "không có thông tin"</h2>
     <table><thead><tr><th>Câu hỏi</th><th>Số lần</th></tr></thead>
     <tbody>${gapRows}</tbody></table>`
  );

  const negRows = data.recent_negatives.length
    ? data.recent_negatives
        .map(
          (n) =>
            `<li><div class="neg-q">${esc(n.question)}</div><div class="neg-a">${esc(n.answer)}</div><div class="neg-t">${esc(n.timestamp)}</div></li>`
        )
        .join("")
    : `<li>Không có.</li>`;
  show(negEl, `<h2>Câu bị 👎 gần đây</h2><ul class="neg-list">${negRows}</ul>`);
}

refreshBtn.addEventListener("click", load);
if (keyInput.value) load();
```

- [ ] **Step 3: Style dashboard**

Thêm vào `static/style.css`:

```css
.dash-section {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 16px;
}
.dash-section h2 { font-size: 1rem; margin: 0 0 8px; }
.dash-section table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
.dash-section th, .dash-section td {
  text-align: left;
  padding: 6px 8px;
  border-bottom: 1px solid var(--border);
}
.neg-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.neg-list li { border-bottom: 1px solid var(--border); padding-bottom: 6px; }
.neg-q { font-weight: 600; }
.neg-a { color: var(--text-muted); font-size: 0.9rem; }
.neg-t { color: var(--text-muted); font-size: 0.75rem; }
#admin-key { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface-2); color: var(--text); }
#range { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface-2); color: var(--text); }
```

- [ ] **Step 4: Kiểm thử thủ công**

1. Đặt `ADMIN_KEY=hr` trong `.env`, chạy server. Hỏi vài câu (gồm câu ngoài nội quy để tạo no-info) và bấm 👎 một câu.
2. Mở `http://127.0.0.1:8000/admin`. Nhập `hr`, chọn "30 ngày", bấm Tải.
3. Thấy 3 khối: tổng quan (số liệu), top câu "không có thông tin", câu bị 👎.
4. Nhập sai khoá → thông báo "Sai ADMIN_KEY." Bỏ `ADMIN_KEY` khỏi `.env`, restart → "Server chưa cấu hình ADMIN_KEY."

- [ ] **Step 5: Commit**

```bash
git add static/admin.html static/admin.js static/style.css
git commit -m "feat: add HR gap-analysis dashboard page"
```

---

### Task 7: Tài liệu (`.env.example`, `README.md`)

**Files:**
- Modify: `.env.example`, `README.md`

- [ ] **Step 1: `.env.example`**

Thêm sau dòng `SESSION_SECRET=`:

```
# ADMIN_KEY: khoá cho dashboard HR (/admin). Để trống = tắt dashboard (trả 503).
ADMIN_KEY=
```

- [ ] **Step 2: `README.md`**

Trong bảng Configuration (sau `SESSION_SECRET`), thêm:

```markdown
| `ADMIN_KEY`          | *(empty → disabled)*     | Key for the HR gap-analysis dashboard at `/admin` (empty returns 503) |
```

Trong mục **Features**, thêm:

```markdown
- **Gap analysis for HR** — thumbs up/down feedback per answer and an `/admin`
  dashboard showing uncovered questions ("không có thông tin"), recent 👎 answers,
  and summary stats, filterable by time range. Gated by `ADMIN_KEY`.
```

Trong bảng API endpoints, thêm:

```markdown
| `POST` | `/feedback`            | Rate an answer (`{turn_id, rating}`)           |
| `GET`  | `/admin/stats`         | Gap-analysis summary (requires `X-Admin-Key`)  |
| `GET`  | `/admin`               | HR dashboard page                              |
```

- [ ] **Step 3: Commit**

```bash
git add .env.example README.md
git commit -m "docs: document ADMIN_KEY, feedback, and dashboard endpoints"
```

---

## Self-Review Notes

- **Spec coverage:** rating+migration+id+queries → Task 1. `summarize` → Task 2. `require_admin_key` → Task 3. turn_id phơi ra + `/feedback` + `/admin/stats` + `/admin` → Task 4. Nút 👍/👎 → Task 5. Dashboard (stats/top_gaps/negatives + lọc thời gian + ADMIN_KEY) → Task 6. Docs → Task 7.
- **Type consistency:** `add_turn->int`, `store_answer->(timestamp,turn_id)`, `set_rating->bool`, `all_turns(since_ts)`, `summarize(...)` khoá `stats/top_gaps/recent_negatives`, `require_admin_key`, `turn_id`/`id` dùng thống nhất.
- **Không placeholder:** mọi step có code/lệnh/expected cụ thể.
