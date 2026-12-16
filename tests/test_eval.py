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


def test_parse_judgment_pass():
    ok, reason = evalmod.parse_judgment("PASS: đủ ý")
    assert ok is True


def test_parse_judgment_fail():
    ok, reason = evalmod.parse_judgment("FAIL: thiếu mục 2")
    assert ok is False
    assert "thiếu" in reason


def test_parse_judgment_garbage_is_fail():
    ok, _ = evalmod.parse_judgment("linh tinh không rõ")
    assert ok is False


def test_build_judge_prompt_contains_fields():
    p = evalmod.build_judge_prompt(
        {"question": "Giờ làm?", "judge": "nêu khung 08:00-17:00"}, "08:00-17:00"
    )
    assert "Giờ làm?" in p
    assert "08:00-17:00" in p
    assert "nêu khung 08:00-17:00" in p


def test_judge_case_uses_llm_and_parses():
    class _LLM:
        def invoke(self, prompt):
            return "PASS: ổn"

    ok, _ = evalmod.judge_case({"question": "q", "judge": "x"}, "answer", _LLM())
    assert ok is True


def test_judge_case_llm_error_is_fail():
    class _LLM:
        def invoke(self, prompt):
            raise RuntimeError("down")

    ok, reason = evalmod.judge_case({"question": "q", "judge": "x"}, "answer", _LLM())
    assert ok is False
    assert "lỗi judge" in reason
