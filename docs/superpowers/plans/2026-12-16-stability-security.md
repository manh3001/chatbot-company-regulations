# Stability + Security Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Vá 3 vấn đề đỏ của chatbot nội quy — LLM chặn event loop, CORS mở toang, và thiếu auth/rate-limit/scope lịch sử — cho môi trường nội bộ LAN/VPN.

**Architecture:** Tách toàn bộ logic bảo mật thuần (ký session HMAC, rate-limit in-memory, kiểm tra API key) vào module mới `app/security.py` để test độc lập không cần dựng server. `app/main.py` chỉ wiring: cấu hình CORS từ env, gắn dependency vào route, cấp/xác thực session, bọc lời gọi LLM bằng threadpool. Frontend lấy session đã ký từ server thay vì tự sinh UUID.

**Tech Stack:** FastAPI, Starlette (`run_in_threadpool`), chuẩn thư viện Python (`hmac`, `hashlib`, `uuid`, `threading`, `time`), pytest + TestClient, vanilla JS.

## Global Constraints

- Không thêm thư viện mới — chỉ dùng chuẩn thư viện Python + các dep đã có (đúng tinh thần `app/storage.py`).
- Môi trường đích: nội bộ LAN/VPN. `API_KEY` mặc định **trống** (auth tắt). `RATE_LIMIT_PER_MINUTE` mặc định `30`, giá trị `0` = tắt.
- So sánh bí mật/khoá luôn dùng `hmac.compare_digest` (chống timing attack).
- Giữ nguyên hành vi hiện có của `/ask`, `/health`, cache, và lịch sử trừ phần spec yêu cầu đổi.
- Thông báo lỗi bằng tiếng Việt, khớp giọng codebase hiện tại.
- Spec nguồn: `docs/superpowers/specs/2026-12-16-stability-security-design.md`.

---

## File Structure

- **Create `app/security.py`** — logic bảo mật thuần + 3 FastAPI dependency:
  `issue_session()`, `verify_session()`, `RateLimiter`, `rate_limit`, `require_api_key`.
- **Modify `app/main.py`** — CORS từ env, wiring dependency, threadpool, session.
- **Modify `static/script.js`** — session lấy từ server.
- **Modify `tests/conftest.py`** — tắt rate-limit khi test; DB tạm (đã có).
- **Create `tests/test_security.py`** — unit test cho `app/security.py`.
- **Modify `tests/test_api.py`** — cập nhật luồng `/history` cần chữ ký + tích hợp auth/rate-limit.
- **Modify `.env.example`** + **`README.md`** — tài liệu hoá biến mới.

---

### Task 1: Session signing (HMAC) trong `app/security.py`

**Files:**
- Create: `app/security.py`
- Test: `tests/test_security.py`

**Interfaces:**
- Produces:
  - `issue_session() -> str` — trả token dạng `"<uuid_hex>.<sig>"`.
  - `verify_session(token: str | None) -> bool` — True nếu chữ ký khớp bí mật hiện tại.
  - Module đọc `SESSION_SECRET` từ env lúc import; nếu trống thì sinh `os.urandom(32)` kèm cảnh báo log.

- [ ] **Step 1: Write the failing test**

Tạo `tests/test_security.py`:

```python
"""Unit test cho app/security.py — không cần dựng server."""
from app import security


def test_issue_session_round_trips():
    token = security.issue_session()
    assert security.verify_session(token) is True


def test_issue_session_is_unique():
    assert security.issue_session() != security.issue_session()


def test_verify_rejects_tampered_signature():
    token = security.issue_session()
    raw, _sig = token.rsplit(".", 1)
    assert security.verify_session(f"{raw}.deadbeef") is False


def test_verify_rejects_tampered_payload():
    token = security.issue_session()
    _raw, sig = token.rsplit(".", 1)
    assert security.verify_session(f"forged.{sig}") is False


def test_verify_rejects_garbage():
    assert security.verify_session("") is False
    assert security.verify_session(None) is False
    assert security.verify_session("no-dot-here") is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_security.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.security'`.

- [ ] **Step 3: Write minimal implementation**

Tạo `app/security.py`:

```python
"""
Logic bảo mật thuần cho chatbot nội bộ: ký session HMAC, rate-limit in-memory,
kiểm tra API key. Chỉ dùng chuẩn thư viện. Có thể test không cần dựng server.
"""
import os
import hmac
import time
import uuid
import hashlib
import logging
import threading

logger = logging.getLogger(__name__)

# --- Session signing ---------------------------------------------------------

_env_secret = os.getenv("SESSION_SECRET")
if _env_secret:
    _SECRET = _env_secret.encode("utf-8")
else:
    _SECRET = os.urandom(32)
    logger.warning(
        "⚠️ SESSION_SECRET chưa đặt — dùng secret tạm theo tiến trình; "
        "session cũ sẽ mất khi restart. Hãy đặt SESSION_SECRET trong .env."
    )


def _sign(raw: str) -> str:
    return hmac.new(_SECRET, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def issue_session() -> str:
    """Cấp một session token mới đã ký: '<uuid_hex>.<sig>'."""
    raw = uuid.uuid4().hex
    return f"{raw}.{_sign(raw)}"


def verify_session(token) -> bool:
    """True nếu token do server này ký (chữ ký khớp bí mật hiện tại)."""
    if not token or not isinstance(token, str) or "." not in token:
        return False
    raw, sig = token.rsplit(".", 1)
    return hmac.compare_digest(sig, _sign(raw))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_security.py -v`
Expected: PASS (5 test).

- [ ] **Step 5: Commit**

```bash
git add app/security.py tests/test_security.py
git commit -m "feat: add HMAC-signed session tokens"
```

---

### Task 2: Rate limiter in-memory trong `app/security.py`

**Files:**
- Modify: `app/security.py`
- Test: `tests/test_security.py`

**Interfaces:**
- Consumes: không có.
- Produces:
  - `class RateLimiter` với `__init__(self, per_minute: int)` và `allow(self, client: str) -> bool`.
  - `per_minute <= 0` → luôn `True` (tắt). Fixed-window theo phút, có khoá threading.

- [ ] **Step 1: Write the failing test**

Thêm vào `tests/test_security.py`:

```python
def test_rate_limiter_allows_within_limit():
    rl = security.RateLimiter(per_minute=3)
    assert [rl.allow("a") for _ in range(3)] == [True, True, True]


def test_rate_limiter_blocks_over_limit():
    rl = security.RateLimiter(per_minute=2)
    rl.allow("a")
    rl.allow("a")
    assert rl.allow("a") is False


def test_rate_limiter_is_per_client():
    rl = security.RateLimiter(per_minute=1)
    assert rl.allow("a") is True
    assert rl.allow("b") is True  # client khác, không bị ảnh hưởng


def test_rate_limiter_zero_disables():
    rl = security.RateLimiter(per_minute=0)
    assert all(rl.allow("a") for _ in range(100)) is True


def test_rate_limiter_resets_next_window(monkeypatch):
    rl = security.RateLimiter(per_minute=1)
    monkeypatch.setattr(security.time, "time", lambda: 60.0)  # phút 1
    assert rl.allow("a") is True
    assert rl.allow("a") is False
    monkeypatch.setattr(security.time, "time", lambda: 120.0)  # phút 2
    assert rl.allow("a") is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_security.py -k rate_limiter -v`
Expected: FAIL — `AttributeError: module 'app.security' has no attribute 'RateLimiter'`.

- [ ] **Step 3: Write minimal implementation**

Thêm vào cuối `app/security.py`:

```python
# --- Rate limiting -----------------------------------------------------------


class RateLimiter:
    """Giới hạn fixed-window theo client, in-memory. per_minute<=0 = tắt."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._lock = threading.Lock()
        self._hits: dict[str, tuple[int, int]] = {}  # client -> (phút, số lần)

    def allow(self, client: str) -> bool:
        if self.per_minute <= 0:
            return True
        now_min = int(time.time() // 60)
        with self._lock:
            window, count = self._hits.get(client, (now_min, 0))
            if window != now_min:
                window, count = now_min, 0
            count += 1
            self._hits[client] = (window, count)
            return count <= self.per_minute
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_security.py -k rate_limiter -v`
Expected: PASS (5 test).

- [ ] **Step 5: Commit**

```bash
git add app/security.py tests/test_security.py
git commit -m "feat: add in-memory fixed-window rate limiter"
```

---

### Task 3: FastAPI dependencies (API key + rate-limit) trong `app/security.py`

**Files:**
- Modify: `app/security.py`
- Test: `tests/test_security.py`

**Interfaces:**
- Consumes: `RateLimiter` (Task 2).
- Produces:
  - `async def require_api_key(x_api_key: str | None = Header(default=None))` — đọc env `API_KEY` lúc request; trống → cho qua; có → so khớp `hmac.compare_digest`, sai/thiếu → `HTTPException(401)`.
  - `_rate_limiter` — instance toàn cục khởi tạo từ env `RATE_LIMIT_PER_MINUTE` (mặc định 30).
  - `async def rate_limit(request: Request)` — lấy client id (API key nếu có, ngược lại IP) → gọi `_rate_limiter.allow`; vượt → `HTTPException(429)`.

- [ ] **Step 1: Write the failing test**

Thêm vào `tests/test_security.py`:

```python
import pytest
from fastapi import HTTPException


@pytest.mark.anyio
async def test_require_api_key_disabled_when_unset(monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    # Không raise = cho qua
    assert await security.require_api_key(x_api_key=None) is None


@pytest.mark.anyio
async def test_require_api_key_accepts_correct_key(monkeypatch):
    monkeypatch.setenv("API_KEY", "s3cret")
    assert await security.require_api_key(x_api_key="s3cret") is None


@pytest.mark.anyio
async def test_require_api_key_rejects_wrong_key(monkeypatch):
    monkeypatch.setenv("API_KEY", "s3cret")
    with pytest.raises(HTTPException) as exc:
        await security.require_api_key(x_api_key="nope")
    assert exc.value.status_code == 401


@pytest.mark.anyio
async def test_require_api_key_rejects_missing_key(monkeypatch):
    monkeypatch.setenv("API_KEY", "s3cret")
    with pytest.raises(HTTPException) as exc:
        await security.require_api_key(x_api_key=None)
    assert exc.value.status_code == 401
```

Thêm fixture `anyio_backend` vào `tests/conftest.py` để chạy test async (xem Task 4 Step về conftest; nếu Task 4 chưa chạy, thêm tạm vào đầu `tests/test_security.py`):

```python
@pytest.fixture
def anyio_backend():
    return "asyncio"
```

> Lưu ý: pytest cần `@pytest.mark.anyio` nhận backend. Nếu chưa có plugin anyio, thay bằng gọi trực tiếp qua `asyncio.run(...)` trong test đồng bộ:
> ```python
> import asyncio
> def test_require_api_key_rejects_wrong_key(monkeypatch):
>     monkeypatch.setenv("API_KEY", "s3cret")
>     with pytest.raises(HTTPException) as exc:
>         asyncio.run(security.require_api_key(x_api_key="nope"))
>     assert exc.value.status_code == 401
> ```
> **Dùng biến thể `asyncio.run` này** cho cả 4 test để không phụ thuộc plugin ngoài.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_security.py -k api_key -v`
Expected: FAIL — `AttributeError: module 'app.security' has no attribute 'require_api_key'`.

- [ ] **Step 3: Write minimal implementation**

Thêm import ở đầu `app/security.py`:

```python
from fastapi import Header, HTTPException, Request
```

Thêm vào cuối `app/security.py`:

```python
# --- FastAPI dependencies -----------------------------------------------------

_rate_limiter = RateLimiter(int(os.getenv("RATE_LIMIT_PER_MINUTE", "30")))


async def require_api_key(x_api_key: str | None = Header(default=None)):
    """Nếu env API_KEY được đặt thì bắt buộc header X-API-Key khớp."""
    expected = os.getenv("API_KEY")
    if not expected:
        return  # auth tắt (môi trường nội bộ dựa vào VPN/LAN)
    if not x_api_key or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=401, detail="API key không hợp lệ.")


def _client_id(request: Request) -> str:
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return f"key:{api_key}"
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


async def rate_limit(request: Request):
    if not _rate_limiter.allow(_client_id(request)):
        raise HTTPException(status_code=429, detail="Quá nhiều yêu cầu, thử lại sau.")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_security.py -k api_key -v`
Expected: PASS (4 test). Chạy cả file: `pytest tests/test_security.py -v` → tất cả PASS.

- [ ] **Step 5: Commit**

```bash
git add app/security.py tests/test_security.py
git commit -m "feat: add API key and rate-limit FastAPI dependencies"
```

---

### Task 4: Wire security + CORS + threadpool + session vào `app/main.py`

**Files:**
- Modify: `app/main.py`
- Modify: `tests/conftest.py`
- Modify: `tests/test_api.py`

**Interfaces:**
- Consumes: `issue_session`, `verify_session`, `require_api_key`, `rate_limit` (Tasks 1–3).
- Produces: `/ask` trả `session_id` đã ký trong body; `/ask_stream` trả qua header `X-Session-Id`; `/history/{sid}` trả `403` nếu chữ ký sai.

- [ ] **Step 1: Cập nhật `tests/conftest.py` (tắt rate-limit khi test)**

Thêm 2 dòng env vào `tests/conftest.py` (trước khi app import), nối tiếp phần đã có:

```python
os.environ["HISTORY_DB"] = _tmp_db
os.environ["RATE_LIMIT_PER_MINUTE"] = "0"   # tắt rate-limit trong test
os.environ.pop("API_KEY", None)             # auth tắt mặc định trong test
```

- [ ] **Step 2: Viết/điều chỉnh test API cho luồng session mới (failing)**

Thay thế các test đụng tới `/history` và session trong `tests/test_api.py` bằng bản dùng session server cấp. Thay `test_history_records_turn`, `test_history_persists_across_storage_calls`, `test_followup_in_session_is_not_cached`, `test_history_passed_to_llm_on_followup` bằng:

```python
def test_history_records_turn(client, fake_llm):
    r = client.post("/ask", json={"question": "Giờ làm việc?"})
    sid = r.json()["session_id"]
    hist = client.get(f"/history/{sid}").json()
    assert len(hist["history"]) == 1
    assert hist["history"][0]["user"] == "Giờ làm việc?"


def test_history_persists_across_storage_calls(client, fake_llm):
    r1 = client.post("/ask", json={"question": "Giờ làm việc?"})
    sid = r1.json()["session_id"]
    client.post("/ask", json={"question": "Nghỉ trưa mấy giờ?", "session_id": sid})
    rows = storage.get_history(sid)
    assert [r["user"] for r in rows] == ["Giờ làm việc?", "Nghỉ trưa mấy giờ?"]
    assert all("timestamp" in r for r in rows)


def test_followup_in_session_is_not_cached(client, fake_llm):
    first = client.post("/ask", json={"question": "Giờ làm việc?"}).json()
    sid = first["session_id"]
    second = client.post(
        "/ask", json={"question": "Giờ làm việc?", "session_id": sid}
    ).json()
    assert first["cached"] is False
    assert second.get("cached") is False
    assert fake_llm["count"] == 2


def test_history_passed_to_llm_on_followup(client, fake_llm):
    first = client.post("/ask", json={"question": "Giờ làm việc?"}).json()
    sid = first["session_id"]
    client.post("/ask", json={"question": "Còn nghỉ trưa?", "session_id": sid})
    history = fake_llm["last_history"]
    assert history is not None
    assert any(turn["user"] == "Giờ làm việc?" for turn in history)
    assert len(history) == 1
```

Thêm test mới cho session ký + auth (cuối file):

```python
def test_ask_returns_signed_session(client, fake_llm):
    from app import security
    sid = client.post("/ask", json={"question": "Giờ làm việc?"}).json()["session_id"]
    assert security.verify_session(sid) is True


def test_forged_session_rejected_on_history(client, fake_llm):
    r = client.get("/history/forged.deadbeef")
    assert r.status_code == 403


def test_stream_returns_session_header(client, fake_llm, monkeypatch):
    # stream dùng llm.stream trực tiếp; mock để chạy offline
    monkeypatch.setattr(main_module.llm, "stream", lambda formatted: iter(["xin ", "chào"]))
    with client.stream("POST", "/ask_stream", json={"question": "Chào?"}) as r:
        assert r.status_code == 200
        sid = r.headers.get("X-Session-Id")
        list(r.iter_bytes())  # drain
    from app import security
    assert sid and security.verify_session(sid) is True


def test_api_key_enforced_when_set(client, fake_llm, monkeypatch):
    monkeypatch.setenv("API_KEY", "s3cret")
    assert client.post("/ask", json={"question": "x"}).status_code == 401
    ok = client.post("/ask", json={"question": "x"}, headers={"X-API-Key": "s3cret"})
    assert ok.status_code == 200


def test_rate_limit_returns_429(client, fake_llm, monkeypatch):
    from app import security
    monkeypatch.setattr(security, "_rate_limiter", security.RateLimiter(per_minute=1))
    assert client.post("/ask", json={"question": "a"}).status_code == 200
    assert client.post("/ask", json={"question": "b"}).status_code == 429
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `pytest tests/test_api.py -v`
Expected: FAIL — `/ask` chưa trả session ký / `/history` chưa trả 403 / header `X-Session-Id` chưa có.

- [ ] **Step 4: Sửa `app/main.py`**

4a. Thêm import (gần các import FastAPI hiện có):

```python
from fastapi import FastAPI, HTTPException, Depends
from fastapi.concurrency import run_in_threadpool
from app import security
```

4b. Đổi CORS middleware (thay khối `app.add_middleware(CORSMiddleware, ...)` hiện tại):

```python
_origins = [
    o.strip()
    for o in os.getenv(
        "ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
    ).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key"],
    expose_headers=["X-Session-Id"],
)
```

4c. Đổi `QuestionRequest.session_id` (bỏ auto-UUID ở client):

```python
class QuestionRequest(BaseModel):
    question: str
    session_id: str = ""
    stream: bool = Field(False, description="Nếu true dùng streaming endpoint")
```

4d. Thêm helper phân giải session (đặt gần `normalize_question`):

```python
def resolve_session(session_id: str) -> str:
    """Giữ session nếu chữ ký hợp lệ, ngược lại cấp token mới đã ký."""
    if session_id and security.verify_session(session_id):
        return session_id
    return security.issue_session()
```

4e. Gắn dependency + threadpool cho `/ask` (thay signature và thân hàm):

```python
@app.post("/ask", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def ask_question(req: QuestionRequest):
    question = validate_question(req.question)
    session_id = resolve_session(req.session_id)
    start = time.time()
    logger.info("Nhận câu hỏi: %s (session=%s)", question, session_id)

    prior = await run_in_threadpool(storage.get_history, session_id, HISTORY_LIMIT)
    is_first_turn = len(prior) == 0

    if is_first_turn:
        cached = CACHE.get(normalize_question(question))
        if cached:
            logger.info("Lấy câu trả lời từ cache")
            return JSONResponse(
                {
                    "session_id": session_id,
                    "question": question,
                    "answer": cached["answer"],
                    "response_time": round(time.time() - start, 3),
                    "cached": True,
                    "timestamp": cached["timestamp"],
                }
            )

    try:
        answer = await run_in_threadpool(build_answer, question, prior)
        timestamp = await run_in_threadpool(
            store_answer, session_id, question, answer, is_first_turn
        )
        elapsed = round(time.time() - start, 3)
        logger.info("Trả lời xong trong %ss", elapsed)
        return JSONResponse(
            {
                "session_id": session_id,
                "question": question,
                "answer": answer,
                "response_time": elapsed,
                "cached": False,
                "timestamp": timestamp,
            }
        )
    except Exception as e:
        logger.exception("❌ Lỗi xử lý câu hỏi")
        raise HTTPException(status_code=500, detail=str(e))
```

4f. Gắn dependency + session header cho `/ask_stream` (thay signature, phần session, và return):

```python
@app.post("/ask_stream", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def ask_question_stream(req: QuestionRequest):
    """Streaming endpoint: trả token dần bằng API streaming gốc của Ollama."""
    question = validate_question(req.question)
    session_id = resolve_session(req.session_id)
    logger.info("Nhận (stream) câu hỏi: %s (session=%s)", question, session_id)

    prior = storage.get_history(session_id, limit=HISTORY_LIMIT)
    is_first_turn = len(prior) == 0

    headers = {"X-Session-Id": session_id}

    if is_first_turn:
        cached = CACHE.get(normalize_question(question))
        if cached:
            logger.info("Stream câu trả lời từ cache")

            def cached_gen():
                yield cached["answer"]

            return StreamingResponse(
                cached_gen(), media_type="text/plain", headers=headers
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
                yield text
        except Exception as e:
            logger.exception("❌ Lỗi streaming")
            yield f"\n[Lỗi: {e}]"
            return
        answer = "".join(parts).strip()
        if answer:
            store_answer(session_id, question, answer, first_turn)

    return StreamingResponse(generator(), media_type="text/plain", headers=headers)
```

> `/ask_stream` giữ sync-generator trong `StreamingResponse` — Starlette đã tự chạy generator này trong threadpool, nên không chặn event loop. Không cần đổi thêm.

4g. Gắn dependency + verify chữ ký cho `/history`:

```python
@app.get("/history/{session_id}", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def get_history(session_id: str):
    if not security.verify_session(session_id):
        raise HTTPException(status_code=403, detail="Session không hợp lệ.")
    rows = await run_in_threadpool(storage.get_history, session_id, MAX_HISTORY)
    return {"session_id": session_id, "history": rows}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_api.py tests/test_security.py -v`
Expected: PASS toàn bộ. Nếu `test_rate_limit_returns_429` fail vì state dính giữa test, xác nhận `monkeypatch.setattr(security, "_rate_limiter", ...)` thay đúng instance module dùng.

- [ ] **Step 6: Chạy toàn bộ suite**

Run: `pytest -v`
Expected: PASS toàn bộ (gồm `test_rag_chain.py` không đổi).

- [ ] **Step 7: Commit**

```bash
git add app/main.py tests/conftest.py tests/test_api.py
git commit -m "feat: wire CORS/api-key/rate-limit + signed sessions + threadpool"
```

---

### Task 5: Frontend lấy session từ server (`static/script.js`)

**Files:**
- Modify: `static/script.js`

**Interfaces:**
- Consumes: `/ask_stream` trả header `X-Session-Id`; `/history/{sid}` trả 403 khi chữ ký sai.
- Produces: không (UI layer).

> Phần này là DOM/network, không có harness test tự động trong dự án — kiểm thử thủ công ở Step cuối.

- [ ] **Step 1: Bỏ sinh UUID ở client, chỉ đọc/ghi localStorage**

Thay khối `getSessionId` + `let sessionId = getSessionId();` (dòng ~5–21) bằng:

```javascript
const SESSION_KEY = "chat_session_id";

// Session do server cấp (đã ký HMAC). Client chỉ lưu lại, không tự sinh.
let sessionId = localStorage.getItem(SESSION_KEY) || "";

function setSessionId(id) {
  if (!id) return;
  sessionId = id;
  localStorage.setItem(SESSION_KEY, id);
}

function apiKeyHeaders() {
  const key = localStorage.getItem("chat_api_key");
  return key ? { "X-API-Key": key } : {};
}
```

- [ ] **Step 2: Gửi session hiện có và nhận session server cấp trong `sendMessage`**

Trong `sendMessage`, thay lời gọi `fetch("/ask_stream", {...})` và phần đọc reader:

```javascript
    const response = await fetch("/ask_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...apiKeyHeaders() },
      body: JSON.stringify({ question, session_id: sessionId }),
    });
    if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);

    const serverSession = response.headers.get("X-Session-Id");
    if (serverSession) setSessionId(serverSession);
```

(Giữ nguyên phần đọc stream phía dưới.)

- [ ] **Step 3: `loadHistory` chỉ chạy khi đã có session**

Thay thân `loadHistory` + lời gọi cuối:

```javascript
async function loadHistory() {
  if (!sessionId) {
    clearChat();
    showWelcome();
    return;
  }
  try {
    const res = await fetch(`/history/${sessionId}`, { headers: apiKeyHeaders() });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const turns = (data && data.history) || [];
    clearChat();
    if (turns.length === 0) {
      showWelcome();
      return;
    }
    for (const turn of turns) {
      appendUserMessage(turn.user, turn.timestamp);
      appendBotMessage(turn.bot, turn.timestamp);
    }
  } catch (err) {
    console.error(err);
    clearChat();
    showWelcome();
  }
}
```

- [ ] **Step 4: Nút "Mới" xoá session để server cấp id mới**

Thay handler `newChatBtn` click:

```javascript
newChatBtn.addEventListener("click", () => {
  sessionId = "";
  localStorage.removeItem(SESSION_KEY);
  clearChat();
  showWelcome();
  userInput.focus();
});
```

- [ ] **Step 5: Kiểm thử thủ công**

1. Chạy `uvicorn app.main:app --reload` + `ollama serve`.
2. Mở `http://127.0.0.1:8000/`, gửi 1 câu → có trả lời; mở DevTools → Application → Local Storage thấy `chat_session_id` dạng `<hex>.<sig>`.
3. Reload trang → lịch sử khôi phục đúng.
4. Bấm "Mới" → chat trống, `chat_session_id` bị xoá; gửi câu mới → id mới xuất hiện.
5. DevTools → Network: response `/ask_stream` có header `X-Session-Id`.

- [ ] **Step 6: Commit**

```bash
git add static/script.js
git commit -m "feat: frontend uses server-issued signed session"
```

---

### Task 6: Tài liệu hoá biến mới (`.env.example`, `README.md`)

**Files:**
- Modify: `.env.example`
- Modify: `README.md`

- [ ] **Step 1: Thêm biến vào `.env.example`**

Nối vào cuối `.env.example`:

```
# Bảo mật (môi trường nội bộ LAN/VPN)
# ALLOWED_ORIGINS: danh sách origin được phép (phân tách bằng dấu phẩy)
ALLOWED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000
# API_KEY: để trống = tắt auth (dựa vào VPN/LAN). Đặt giá trị để bắt buộc header X-API-Key.
API_KEY=
# RATE_LIMIT_PER_MINUTE: số request/phút mỗi client; 0 = tắt
RATE_LIMIT_PER_MINUTE=30
# SESSION_SECRET: khoá ký session HMAC; đặt cố định để session sống qua restart
SESSION_SECRET=
```

- [ ] **Step 2: Thêm bảng cấu hình + ghi chú bảo mật vào `README.md`**

Trong bảng Configuration (sau dòng `LOG_LEVEL`), thêm:

```markdown
| `ALLOWED_ORIGINS`    | `http://localhost:8000,http://127.0.0.1:8000` | Allowed CORS origins (comma-separated) |
| `API_KEY`            | *(empty)*                | Nếu đặt, yêu cầu header `X-API-Key` cho `/ask`, `/ask_stream`, `/history` |
| `RATE_LIMIT_PER_MINUTE` | `30`                  | Giới hạn request/phút mỗi client (0 = tắt) |
| `SESSION_SECRET`     | *(empty → ephemeral)*    | Khoá ký session HMAC; đặt cố định để session sống qua restart |
```

Và thêm một đoạn ngắn dưới bảng:

```markdown
> **Security (internal LAN/VPN):** session ids are HMAC-signed by the server, so
> clients cannot read another session's history. Set `API_KEY` to require
> `X-API-Key` on the API; leave it empty when the VPN/LAN perimeter is enough.
> Requests are rate-limited per client.
```

- [ ] **Step 3: Commit**

```bash
git add .env.example README.md
git commit -m "docs: document ALLOWED_ORIGINS, API_KEY, rate limit, SESSION_SECRET"
```

---

## Self-Review Notes

- **Spec coverage:** Fix blocking → Task 4 (4e, 4f note). CORS → Task 4 (4b). API key → Task 3 + Task 4. Rate-limit → Task 2 + Task 3 + Task 4. Session HMAC → Task 1 + Task 4 (4d,4f,4g) + Task 5. API key/web UI decision → Task 5 (`apiKeyHeaders` đọc `chat_api_key`) + Task 6 docs. Tests → mọi task TDD; frontend thủ công (ghi rõ lý do).
- **Type consistency:** `issue_session`/`verify_session`/`RateLimiter.allow`/`require_api_key`/`rate_limit`/`_rate_limiter`/`resolve_session` dùng thống nhất qua các task.
- **Không placeholder:** mọi step có code/lệnh/expected cụ thể.
