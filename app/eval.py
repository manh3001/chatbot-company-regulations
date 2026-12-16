"""Harness đánh giá chất lượng: chấm câu trả lời của chatbot so với bộ câu vàng.
Phần chấm tất định là thuần (test offline); phần cần Ollama nằm ở judge_case/run."""
import sys
import json
import argparse

from app import rules
from app import analytics


def grade_case(case: dict, answer: str, sections: list[dict]) -> dict:
    """Chấm tất định một case. Trả {'passed': bool, 'failures': [str]}."""
    expect = case.get("expect") or {}
    failures: list[str] = []
    ans = answer or ""

    if expect.get("no_info"):
        if ans.strip() != analytics.NO_INFO:
            failures.append(f"kỳ vọng no-info nhưng trả lời khác: {ans.strip()[:60]!r}")

    src_id = expect.get("source_id")
    if src_id is not None:
        _, source = rules.resolve_citation(ans, sections)
        if source is None:
            failures.append(f"kỳ vọng nguồn mục {src_id} nhưng không có trích dẫn")
        elif source["id"] != src_id:
            failures.append(f"kỳ vọng nguồn mục {src_id} nhưng nhận mục {source['id']}")

    for sub in expect.get("contains") or []:
        if sub.lower() not in ans.lower():
            failures.append(f"thiếu cụm {sub!r}")

    return {"passed": not failures, "failures": failures}


def build_judge_prompt(case: dict, answer: str) -> str:
    return (
        "Bạn là giám khảo chấm câu trả lời của trợ lý nội quy công ty.\n"
        f"Tiêu chí ĐÚNG: {case.get('judge', '')}\n\n"
        f"Câu hỏi: {case.get('question', '')}\n"
        f"Câu trả lời của trợ lý: {answer}\n\n"
        "Nếu câu trả lời thỏa tiêu chí, trả về đúng một dòng bắt đầu bằng 'PASS'. "
        "Nếu không, trả về một dòng bắt đầu bằng 'FAIL' kèm lý do ngắn."
    )


def parse_judgment(text: str) -> tuple[bool, str]:
    raw = (text or "").strip()
    upper = raw.upper()
    if upper.startswith("PASS"):
        return True, raw[4:].lstrip(": ").strip()
    if upper.startswith("FAIL"):
        return False, raw[4:].lstrip(": ").strip()
    return False, raw


def judge_case(case: dict, answer: str, llm) -> tuple[bool, str]:
    try:
        out = llm.invoke(build_judge_prompt(case, answer))
        text = out if isinstance(out, str) else str(out)
    except Exception as e:
        return False, f"lỗi judge: {e}"
    return parse_judgment(text)
