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
