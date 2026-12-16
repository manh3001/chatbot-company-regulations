"""Tổng hợp số liệu gap-analysis từ các lượt hội thoại. Thuần, test offline."""
from app import rules

NO_INFO = "Không có thông tin trong nội quy."


def _norm(q: str) -> str:
    return " ".join((q or "").lower().split())


def summarize(turns: list[dict], sections: list[dict], top_n: int = 10) -> dict:
    total = len(turns)
    no_info = up = down = no_citation = 0
    gap_counts: dict[str, list] = {}  # norm -> [count, câu đại diện]
    negatives = []

    for t in turns:
        question = t.get("question") or ""
        answer_raw = t.get("answer") or ""
        answer = answer_raw.strip()
        rating = t.get("rating")

        if answer == NO_INFO:
            no_info += 1
            key = _norm(question)
            if key in gap_counts:
                gap_counts[key][0] += 1
            else:
                gap_counts[key] = [1, question]

        if rules.resolve_citation(answer_raw, sections)[1] is None:
            no_citation += 1

        if rating == 1:
            up += 1
        elif rating == -1:
            down += 1
            negatives.append(
                {
                    "question": question,
                    "answer": answer_raw,
                    "timestamp": t.get("timestamp") or "",
                }
            )

    top_gaps = [
        {"question": q, "count": c}
        for c, q in sorted(gap_counts.values(), key=lambda v: v[0], reverse=True)
    ][:top_n]
    recent_negatives = sorted(
        negatives, key=lambda n: n["timestamp"], reverse=True
    )[:top_n]

    return {
        "stats": {
            "total": total,
            "no_info": no_info,
            "no_info_rate": round(no_info / total, 3) if total else 0,
            "up": up,
            "down": down,
            "no_citation": no_citation,
        },
        "top_gaps": top_gaps,
        "recent_negatives": recent_negatives,
    }


__all__ = ["summarize", "NO_INFO"]
