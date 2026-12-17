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


def test_add_and_get_rule_version():
    storage.clear_all()
    vid = storage.add_rule_version("noi dung", "2026-01-01 00:00:00", "hash1", "ghi chu")
    assert isinstance(vid, int)
    v = storage.get_rule_version(vid)
    assert v["content"] == "noi dung"
    assert v["note"] == "ghi chu"
    assert v["doc_hash"] == "hash1"


def test_get_rule_version_missing():
    assert storage.get_rule_version(999999) is None


def test_list_rule_versions_metadata_newest_first():
    storage.clear_all()
    storage.add_rule_version("a", "2026-01-01 00:00:00", "h1", "first")
    storage.add_rule_version("bb", "2026-01-02 00:00:00", "h2", "second")
    vs = storage.list_rule_versions()
    assert vs[0]["note"] == "second"
    assert "content" not in vs[0]
    assert vs[0]["length"] == 2
