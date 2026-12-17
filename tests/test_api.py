"""
Test cho API chatbot.

Các test này chạy OFFLINE: ta thay (mock) LLM bằng một hàm giả nên không cần
Ollama đang chạy. Mục tiêu là khoá hành vi của tầng API (validate, cache,
chuẩn hoá câu hỏi, health, history) để tránh hồi quy.
"""
import json

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app import storage
from app.main import app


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


@pytest.fixture(autouse=True)
def isolate_state(monkeypatch):
    """Mỗi test bắt đầu với cache/history sạch và không ghi cache ra đĩa."""
    main_module.CACHE.clear()
    storage.clear_all()
    monkeypatch.setattr(main_module, "save_cache", lambda data, doc_hash=None: None)
    yield
    main_module.CACHE.clear()
    storage.clear_all()


@pytest.fixture
def fake_llm(monkeypatch):
    """Thay LLM thật bằng câu trả lời cố định; ghi lại history nhận được."""
    calls = {"count": 0, "last_history": None}

    def fake_build_answer(question: str, history) -> str:
        calls["count"] += 1
        calls["last_history"] = history
        return f"Trả lời cho: {question}"

    monkeypatch.setattr(main_module, "build_answer", fake_build_answer)
    return calls


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def rules_sandbox(tmp_path, monkeypatch):
    """Reload nội quy mà không clobber file thật hay rò rỉ global sang test khác."""
    keys = ["context_text", "SECTIONS", "DOC_HASH", "CACHE", "context_fits"]
    snap = {k: getattr(main_module, k) for k in keys}
    rules_file = tmp_path / "rules.txt"
    rules_file.write_text(main_module.context_text, encoding="utf-8")
    monkeypatch.setattr(main_module, "RULES_PATH", str(rules_file))
    yield rules_file
    for k, v in snap.items():
        setattr(main_module, k, v)


def test_reload_rules_updates_globals(rules_sandbox):
    new_text = (
        main_module.context_text
        + "\n\n---\n\n# 99. Mục Thử Nghiệm\n\nQuy định WFH thử nghiệm.\n"
    )
    old_hash = main_module.DOC_HASH
    result = main_module.reload_rules(new_text)
    assert main_module.context_text == new_text
    assert any(s["id"] == "99" for s in main_module.SECTIONS)
    assert main_module.DOC_HASH != old_hash
    assert result["sections"] == len(main_module.SECTIONS)
    assert rules_sandbox.read_text(encoding="utf-8") == new_text


def test_ask_returns_answer(client, fake_llm):
    r = client.post("/ask", json={"question": "Giờ làm việc?"})
    assert r.status_code == 200
    data = r.json()
    assert data["answer"] == "Trả lời cho: Giờ làm việc?"
    assert data["cached"] is False
    assert fake_llm["count"] == 1


def test_empty_question_rejected(client, fake_llm):
    r = client.post("/ask", json={"question": "   "})
    assert r.status_code == 400


def test_too_long_question_rejected(client, fake_llm):
    r = client.post("/ask", json={"question": "a" * 1001})
    assert r.status_code == 400


def test_second_identical_question_is_cached(client, fake_llm):
    payload = {"question": "Nghỉ trưa mấy giờ?"}
    first = client.post("/ask", json=payload).json()
    second = client.post("/ask", json=payload).json()
    assert first["cached"] is False
    assert second["cached"] is True
    # LLM chỉ được gọi một lần — lần thứ hai lấy từ cache
    assert fake_llm["count"] == 1


def test_cache_key_is_normalized(client, fake_llm):
    client.post("/ask", json={"question": "Giờ làm việc?"})
    # Khác hoa/thường và khoảng trắng nhưng phải trúng cùng một cache entry
    second = client.post("/ask", json={"question": "  giờ   làm việc?  "}).json()
    assert second["cached"] is True
    assert fake_llm["count"] == 1


def test_history_records_turn(client, fake_llm):
    r = client.post("/ask", json={"question": "Giờ làm việc?"})
    sid = r.json()["session_id"]
    hist = client.get(f"/history/{sid}").json()
    assert len(hist["history"]) == 1
    assert hist["history"][0]["user"] == "Giờ làm việc?"


def test_health_reports_ollama_up(client, monkeypatch):
    class FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        "app.main.urllib.request.urlopen", lambda url, timeout=3: FakeResp()
    )
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["ollama"] is True
    assert "context_chars" in body


def test_health_reports_ollama_down(client, monkeypatch):
    def boom(url, timeout=3):
        raise OSError("connection refused")

    monkeypatch.setattr("app.main.urllib.request.urlopen", boom)
    r = client.get("/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["ollama"] is False


def test_history_persists_across_storage_calls(client, fake_llm):
    """Lịch sử ghi vào SQLite phải đọc lại được (không phụ thuộc bộ nhớ tiến trình)."""
    r1 = client.post("/ask", json={"question": "Giờ làm việc?"})
    sid = r1.json()["session_id"]
    client.post("/ask", json={"question": "Nghỉ trưa mấy giờ?", "session_id": sid})
    # đọc trực tiếp từ tầng storage, không qua dict trong main
    rows = storage.get_history(sid)
    assert [r["user"] for r in rows] == ["Giờ làm việc?", "Nghỉ trưa mấy giờ?"]
    assert all("timestamp" in r for r in rows)


def test_followup_in_session_is_not_cached(client, fake_llm):
    """Lượt 2 trong cùng session có lịch sử -> không dùng cache, gọi LLM lại."""
    first = client.post("/ask", json={"question": "Giờ làm việc?"}).json()
    sid = first["session_id"]
    second = client.post(
        "/ask", json={"question": "Giờ làm việc?", "session_id": sid}
    ).json()
    assert first["cached"] is False
    assert second.get("cached") is False
    assert fake_llm["count"] == 2


def test_history_passed_to_llm_on_followup(client, fake_llm):
    """Lượt sau phải nhận lịch sử của lượt trước trong cùng session."""
    first = client.post("/ask", json={"question": "Giờ làm việc?"}).json()
    sid = first["session_id"]
    client.post("/ask", json={"question": "Còn nghỉ trưa?", "session_id": sid})
    history = fake_llm["last_history"]
    assert history is not None
    assert any(turn["user"] == "Giờ làm việc?" for turn in history)
    assert len(history) == 1


def test_ask_returns_signed_session(client, fake_llm):
    from app import security
    sid = client.post("/ask", json={"question": "Giờ làm việc?"}).json()["session_id"]
    assert security.verify_session(sid) is True


def test_forged_session_rejected_on_history(client, fake_llm):
    r = client.get("/history/forged.deadbeef")
    assert r.status_code == 403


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


def test_history_requires_api_key_when_set(client, fake_llm, monkeypatch):
    # tạo session hợp lệ trước khi bật key
    sid = client.post("/ask", json={"question": "x"}).json()["session_id"]
    monkeypatch.setenv("API_KEY", "s3cret")
    assert client.get(f"/history/{sid}").status_code == 401
    ok = client.get(f"/history/{sid}", headers={"X-API-Key": "s3cret"})
    assert ok.status_code == 200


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


def test_stream_empty_answer_emits_error(client, fake_llm, monkeypatch):
    class _FakeLLM:
        def stream(self, formatted):
            yield "   "

    monkeypatch.setattr(main_module, "llm", _FakeLLM())
    with client.stream("POST", "/ask_stream", json={"question": "?"}) as r:
        body = "".join(r.iter_text())
    events = [e for e, _ in _parse_sse(body)]
    assert "error" in events
    assert "meta" not in events  # không lưu lượt rỗng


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


def test_get_context_full_when_fits(monkeypatch):
    monkeypatch.setattr(main_module, "context_fits", True)
    assert main_module.get_context("giờ làm việc") == main_module.context_text


def test_get_context_retrieves_when_overflow(monkeypatch):
    monkeypatch.setattr(main_module, "context_fits", False)
    monkeypatch.setattr(main_module, "CONTEXT_BUDGET_CHARS", 500)
    ctx = main_module.get_context("nghỉ phép mấy ngày")
    assert "phép" in ctx.lower()
    assert len(ctx) < len(main_module.context_text)


def test_rules_get_requires_admin(client, rules_sandbox, monkeypatch):
    assert client.get("/admin/rules").status_code == 503
    monkeypatch.setenv("ADMIN_KEY", "hr")
    assert client.get("/admin/rules").status_code == 401
    r = client.get("/admin/rules", headers={"X-Admin-Key": "hr"})
    assert r.status_code == 200
    assert r.json()["content"] == main_module.context_text


def test_rules_post_saves_and_reloads(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    new_text = main_module.context_text + "\n\n---\n\n# 99. Mục Thử\n\nWFH thử nghiệm.\n"
    r = client.post(
        "/admin/rules", json={"content": new_text, "note": "thêm 99"},
        headers={"X-Admin-Key": "hr"},
    )
    assert r.status_code == 200
    assert any(s["id"] == "99" for s in main_module.SECTIONS)
    versions = client.get("/admin/rules", headers={"X-Admin-Key": "hr"}).json()["versions"]
    assert versions[0]["note"] == "thêm 99"


def test_rules_post_empty_is_400(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    r = client.post("/admin/rules", json={"content": "   "}, headers={"X-Admin-Key": "hr"})
    assert r.status_code == 400


def test_rules_version_view_404(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    assert client.get("/admin/rules/versions/999999", headers={"X-Admin-Key": "hr"}).status_code == 404


def test_rules_restore_sets_current(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    original = main_module.context_text
    client.post("/admin/rules", json={"content": original, "note": "v-base"},
                headers={"X-Admin-Key": "hr"})
    base_id = client.get("/admin/rules", headers={"X-Admin-Key": "hr"}).json()["versions"][0]["id"]
    client.post("/admin/rules",
                json={"content": original + "\n\n---\n\n# 99. X\n\nthay đổi.\n", "note": "v2"},
                headers={"X-Admin-Key": "hr"})
    rr = client.post(f"/admin/rules/versions/{base_id}/restore", headers={"X-Admin-Key": "hr"})
    assert rr.status_code == 200
    assert main_module.context_text == original
