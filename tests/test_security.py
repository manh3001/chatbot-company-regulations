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
