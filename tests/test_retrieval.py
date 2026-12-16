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
    scores = [s for _, s in ranked]
    assert scores == sorted(scores, reverse=True)


def test_rank_puts_working_hours_first():
    ranked = retrieval.BM25(SECTIONS).rank("giờ làm việc buổi sáng")
    assert ranked[0][0]["id"] == "2"


def test_select_context_includes_relevant_and_respects_budget():
    ctx = retrieval.select_context(SECTIONS, "nghỉ phép mấy ngày", char_budget=500)
    assert "phép" in ctx.lower()
    assert len(ctx) <= 500
    assert len(ctx) < len(load_document())


def test_select_context_nonsense_query_still_returns_content():
    ctx = retrieval.select_context(SECTIONS, "xyz qwerty zzz", char_budget=400)
    assert ctx.strip() != ""
    assert len(ctx) <= 400


def test_select_context_empty_sections():
    assert retrieval.select_context([], "bất kỳ", char_budget=500) == ""


def test_select_context_zero_budget_returns_first_section_only():
    ctx = retrieval.select_context(SECTIONS, "nghỉ phép", char_budget=0)
    assert ctx.strip() != ""  # vẫn gồm mục đầu dù budget 0
    assert "\n\n# " not in ctx  # chỉ một mục, không có mục thứ hai
