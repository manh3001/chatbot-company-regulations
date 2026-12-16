"""Truy hồi BM25 trên các mục nội quy — dùng khi tài liệu vượt ngân sách ngữ cảnh.
Thuần, không phụ thuộc web/DB — test offline."""
import re
import math
from collections import Counter

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


class BM25:
    def __init__(self, sections: list[dict], k1: float = 1.5, b: float = 0.75):
        self.sections = sections
        self.k1 = k1
        self.b = b
        self.docs = [tokenize(s.get("text", "")) for s in sections]
        self.doc_len = [len(d) for d in self.docs]
        n = len(self.docs)
        self.avgdl = (sum(self.doc_len) / n) if n else 0.0
        self.tf = [Counter(d) for d in self.docs]
        df: Counter = Counter()
        for d in self.docs:
            for term in set(d):
                df[term] += 1
        self.idf = {
            term: math.log(1 + (n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def _score(self, query_terms: list[str], i: int) -> float:
        if not self.doc_len[i] or not self.avgdl:
            return 0.0
        tf = self.tf[i]
        score = 0.0
        for term in query_terms:
            freq = tf.get(term, 0)
            if not freq:
                continue
            idf = self.idf.get(term, 0.0)
            denom = freq + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl)
            score += idf * (freq * (self.k1 + 1)) / denom
        return score

    def rank(self, query: str) -> list[tuple[dict, float]]:
        terms = tokenize(query)
        scored = [
            (self.sections[i], self._score(terms, i)) for i in range(len(self.sections))
        ]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored


def select_context(sections: list[dict], query: str, char_budget: int) -> str:
    """Chọn các mục liên quan nhất, nối lại trong char_budget. Luôn gồm ít nhất
    mục đầu tiên. Query vô nghĩa (mọi điểm 0) -> chọn theo thứ tự tài liệu."""
    if not sections:
        return ""
    ranked = BM25(sections).rank(query)
    if all(score == 0 for _, score in ranked):
        ordered = list(sections)
    else:
        ordered = [sec for sec, _ in ranked]

    blocks: list[str] = []
    used = 0
    for sec in ordered:
        block = f"# {sec['id']}. {sec['title']}\n{sec['text']}"
        sep = 2 if blocks else 0  # độ dài "\n\n"
        if blocks and used + sep + len(block) > char_budget:
            break
        blocks.append(block)
        used += sep + len(block)
    return "\n\n".join(blocks)


__all__ = ["tokenize", "BM25", "select_context"]
