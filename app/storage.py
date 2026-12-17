"""
Lưu trữ lịch sử hội thoại bằng SQLite (chuẩn thư viện, không cần cài thêm).
Lịch sử tồn tại qua các lần restart server.
"""
import os
import sqlite3
import threading

DB_PATH = os.getenv("HISTORY_DB", "history.db")

_lock = threading.Lock()
_conn = None


def _get_conn():
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS turns (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                question    TEXT NOT NULL,
                answer      TEXT NOT NULL,
                timestamp   TEXT NOT NULL
            )
            """
        )
        _conn.execute("CREATE INDEX IF NOT EXISTS idx_session ON turns(session_id)")
        cols = [r[1] for r in _conn.execute("PRAGMA table_info(turns)").fetchall()]
        if "rating" not in cols:
            _conn.execute("ALTER TABLE turns ADD COLUMN rating INTEGER")
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rule_versions (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                content    TEXT NOT NULL,
                timestamp  TEXT NOT NULL,
                doc_hash   TEXT NOT NULL,
                note       TEXT
            )
            """
        )
        _conn.commit()
    return _conn


def add_turn(session_id: str, question: str, answer: str, timestamp: str) -> int:
    with _lock:
        conn = _get_conn()
        cur = conn.execute(
            "INSERT INTO turns (session_id, question, answer, timestamp) VALUES (?, ?, ?, ?)",
            (session_id, question, answer, timestamp),
        )
        conn.commit()
        return cur.lastrowid


def get_history(session_id: str, limit: int = 50):
    with _lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT id, question, answer, timestamp FROM turns "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    rows.reverse()  # trả về theo thứ tự thời gian tăng dần
    return [{"id": i, "user": q, "bot": a, "timestamp": t} for i, q, a, t in rows]


def set_rating(turn_id: int, rating: int) -> bool:
    with _lock:
        conn = _get_conn()
        cur = conn.execute("UPDATE turns SET rating = ? WHERE id = ?", (rating, turn_id))
        conn.commit()
        return cur.rowcount > 0


def all_turns(since_ts: str | None = None) -> list[dict]:
    with _lock:
        conn = _get_conn()
        if since_ts:
            rows = conn.execute(
                "SELECT id, question, answer, rating, timestamp FROM turns "
                "WHERE timestamp >= ? ORDER BY id DESC",
                (since_ts,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, question, answer, rating, timestamp FROM turns ORDER BY id DESC"
            ).fetchall()
    return [
        {"id": i, "question": q, "answer": a, "rating": r, "timestamp": t}
        for i, q, a, r, t in rows
    ]


def add_rule_version(content: str, timestamp: str, doc_hash: str, note: str = "") -> int:
    with _lock:
        conn = _get_conn()
        cur = conn.execute(
            "INSERT INTO rule_versions (content, timestamp, doc_hash, note) VALUES (?, ?, ?, ?)",
            (content, timestamp, doc_hash, note),
        )
        conn.commit()
        return cur.lastrowid


def list_rule_versions() -> list[dict]:
    with _lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT id, timestamp, doc_hash, note, length(content) "
            "FROM rule_versions ORDER BY id DESC"
        ).fetchall()
    return [
        {"id": i, "timestamp": t, "doc_hash": h, "note": n, "length": ln}
        for i, t, h, n, ln in rows
    ]


def get_rule_version(version_id: int) -> dict | None:
    with _lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT id, content, timestamp, doc_hash, note FROM rule_versions WHERE id = ?",
            (version_id,),
        ).fetchone()
    if row is None:
        return None
    i, c, t, h, n = row
    return {"id": i, "content": c, "timestamp": t, "doc_hash": h, "note": n}


def clear_all():
    """Xoá toàn bộ lịch sử và phiên bản nội quy (dùng cho test)."""
    with _lock:
        conn = _get_conn()
        conn.execute("DELETE FROM turns")
        conn.execute("DELETE FROM rule_versions")
        conn.commit()
