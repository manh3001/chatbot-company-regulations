"""
Parse tài liệu nội quy thành danh sách mục và map trích dẫn ("Nguồn: ...") của
LLM về mục có thật. Thuần, không phụ thuộc web/DOM — test được độc lập.
"""
import re

_SECTION_RE = re.compile(r"^#\s+(\d+)\.\s+(.+?)\s*$")
_SOURCE_RE = re.compile(r"^\s*Nguồn:\s*(.+)$")


def parse_sections(text: str) -> list[dict]:
    """Tách các mục '# N. Tiêu đề'. Bỏ tiêu đề lớn, mục lục, và dấu '---'."""
    collected: list[dict] = []
    current = None
    for line in text.splitlines():
        m = _SECTION_RE.match(line)
        if m:
            if current is not None:
                collected.append(current)
            current = {"id": m.group(1), "title": m.group(2).strip(), "_lines": []}
        elif current is not None:
            current["_lines"].append(line)
    if current is not None:
        collected.append(current)

    result = []
    for s in collected:
        body_lines = [ln for ln in s["_lines"] if ln.strip() != "---"]
        result.append(
            {"id": s["id"], "title": s["title"], "text": "\n".join(body_lines).strip()}
        )
    return result


def find_section(sections: list[dict], name: str) -> dict | None:
    """Khớp theo số mục trước, fallback theo tiêu đề. Không khớp -> None."""
    if not name:
        return None
    m = re.search(r"\d+", name)
    if m:
        num = m.group(0)
        for s in sections:
            if s["id"] == num:
                return s
        return None
    norm = " ".join(name.lower().split())
    for s in sections:
        title = " ".join(s["title"].lower().split())
        if title and (title in norm or norm in title):
            return s
    return None


def resolve_citation(raw_answer: str, sections: list[dict]) -> tuple[str, dict | None]:
    """Tách dòng 'Nguồn:' ở cuối và map sang mục thật.
    Trả (câu trả lời đã bỏ dòng Nguồn, source|None)."""
    raw = str(raw_answer)
    lines = raw.split("\n")
    last = len(lines) - 1
    while last >= 0 and lines[last].strip() == "":
        last -= 1
    if last >= 0:
        m = _SOURCE_RE.match(lines[last])
        if m:
            clean = "\n".join(lines[:last]).strip()
            return clean, find_section(sections, m.group(1).strip())
    return raw.strip(), None


__all__ = ["parse_sections", "find_section", "resolve_citation"]
