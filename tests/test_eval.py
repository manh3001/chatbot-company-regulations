"""Test offline cho app/eval.py — phần thuần, không cần Ollama."""
import json

from app import eval as evalmod
from app import rules
from app.rag_chain import load_document
from app.analytics import NO_INFO

SECTIONS = rules.parse_sections(load_document())


def test_grade_case_all_pass():
    case = {"id": "x", "question": "q", "expect": {"source_id": "2", "contains": ["08:00"]}}
    answer = "Giờ làm 08:00–17:00.\nNguồn: Mục 2. Thời gian làm việc"
    r = evalmod.grade_case(case, answer, SECTIONS)
    assert r["passed"] is True
    assert r["failures"] == []


def test_grade_case_wrong_source():
    case = {"id": "x", "question": "q", "expect": {"source_id": "6"}}
    answer = "abc\nNguồn: Mục 2. Thời gian làm việc"
    r = evalmod.grade_case(case, answer, SECTIONS)
    assert r["passed"] is False
    assert any("6" in f for f in r["failures"])


def test_grade_case_missing_contains():
    case = {"id": "x", "question": "q", "expect": {"contains": ["xyz"]}}
    r = evalmod.grade_case(case, "không có cụm đó", SECTIONS)
    assert r["passed"] is False


def test_grade_case_no_info():
    case = {"id": "x", "question": "q", "expect": {"no_info": True}}
    assert evalmod.grade_case(case, NO_INFO, SECTIONS)["passed"] is True
    assert evalmod.grade_case(case, "Có chứ.", SECTIONS)["passed"] is False


def test_grade_case_empty_expect_passes():
    assert evalmod.grade_case({"id": "x", "question": "q"}, "bất kỳ", SECTIONS)["passed"] is True
