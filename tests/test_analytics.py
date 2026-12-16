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
