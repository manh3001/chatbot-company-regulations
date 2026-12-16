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
