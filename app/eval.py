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


def _default_answer_fn(question: str) -> str:
    from app import main as app_main  # lazy: tránh nạp components khi test offline

    return app_main.build_answer(question, [])


def _default_sections() -> list[dict]:
    from app import main as app_main

    return app_main.SECTIONS


def _default_llm():
    from app import main as app_main

    return app_main.llm


def run(golden_path: str, use_judge: bool = False, answer_fn=None, llm=None, sections=None) -> dict:
    with open(golden_path, "r", encoding="utf-8") as f:
        cases = json.load(f)
    if answer_fn is None:
        answer_fn = _default_answer_fn
    if sections is None:
        sections = _default_sections()

    results = []
    passed = 0
    for case in cases:
        entry = {"id": case.get("id", "?"), "passed": False, "failures": [], "warnings": []}
        if not case.get("expect") and not case.get("judge"):
            entry["warnings"].append("case không có tiêu chí 'expect'/'judge'")
        try:
            answer = answer_fn(case["question"])
        except Exception as e:
            entry["failures"].append(f"lỗi khi lấy câu trả lời: {e}")
            results.append(entry)
            continue

        graded = grade_case(case, answer, sections)
        entry["passed"] = graded["passed"]
        entry["failures"].extend(graded["failures"])

        if use_judge and case.get("judge"):
            jllm = llm if llm is not None else _default_llm()
            ok, reason = judge_case(case, answer, jllm)
            entry["judge_reason"] = reason
            if not ok:
                entry["passed"] = False
                entry["failures"].append(f"judge FAIL: {reason}")

        if entry["passed"]:
            passed += 1
        results.append(entry)

    return {"total": len(cases), "passed": passed, "cases": results}


def main(argv=None) -> int:
    # Console Windows mặc định cp1252 không in được tiếng Việt -> ép UTF-8.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Eval harness cho chatbot nội quy")
    parser.add_argument("--golden", default="eval/golden.json")
    parser.add_argument("--judge", action="store_true", help="Bật LLM-as-judge")
    args = parser.parse_args(argv)

    try:
        report = run(args.golden, use_judge=args.judge)
    except FileNotFoundError:
        print(f"Không tìm thấy golden: {args.golden}")
        return 2
    except json.JSONDecodeError as e:
        print(f"golden.json hỏng: {e}")
        return 2

    for c in report["cases"]:
        print(f"[{'PASS' if c['passed'] else 'FAIL'}] {c['id']}")
        for f in c["failures"]:
            print(f"    - {f}")
        for w in c.get("warnings", []):
            print(f"    ! {w}")
    print(f"\n{report['passed']}/{report['total']} passed")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
