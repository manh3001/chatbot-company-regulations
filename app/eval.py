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
