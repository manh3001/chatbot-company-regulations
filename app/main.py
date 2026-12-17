import os
import json
import time
import logging
import urllib.request
from datetime import datetime, timedelta
from dotenv import load_dotenv

from fastapi import FastAPI, HTTPException, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import storage
from app import security
from app import rules
from app import analytics
from app import retrieval
from app.rag_chain import (
    create_qa_components,
    load_cache,
    save_cache,
    format_history,
    compute_doc_hash,
    check_context_fits,
)

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("chatbot_api")

app = FastAPI(title="Company Chatbot API", version="2.0.0")

# CORS — giới hạn origin cho môi trường nội bộ; dùng API key qua header (không cookie)
_origins = [
    o.strip()
    for o in os.getenv(
        "ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
    ).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key"],
    expose_headers=["X-Session-Id"],
)

MAX_HISTORY = 50
MAX_QUESTION_LEN = 1000
HISTORY_LIMIT = 3


class QuestionRequest(BaseModel):
    question: str
    session_id: str = ""
    stream: bool = Field(False, description="Nếu true dùng streaming endpoint")


# Load components (llm, prompt, full-document context)
components = create_qa_components()
prompt = components["prompt"]
llm = components["llm"]
context_text = components["context"]
context_fits = components.get("context_fits", True)

DOC_HASH = components["doc_hash"]
CACHE = load_cache(DOC_HASH)  # normalized question -> {answer, timestamp}
SECTIONS = rules.parse_sections(context_text)  # mục nội quy để map trích dẫn

_num_ctx = int(os.getenv("LLM_NUM_CTX", "4096"))
CONTEXT_BUDGET_CHARS = int(max(_num_ctx - 512, 0) * 2.5 * 0.8)


def get_context(question: str) -> str:
    """Nguyên văn khi tài liệu vừa ngân sách; ngược lại chọn mục liên quan bằng BM25."""
    if context_fits:
        return context_text
    return retrieval.select_context(SECTIONS, question, CONTEXT_BUDGET_CHARS)


RULES_PATH = "data/company_rules.txt"


def reload_rules(new_text: str) -> dict:
    """Ghi nội quy mới ra file và nạp lại các global (giữ nguyên prompt/llm)."""
    global context_text, DOC_HASH, SECTIONS, context_fits, CACHE
    with open(RULES_PATH, "w", encoding="utf-8") as f:
        f.write(new_text)
    context_text = new_text
    DOC_HASH = compute_doc_hash(new_text)
    SECTIONS = rules.parse_sections(new_text)
    context_fits = check_context_fits(new_text, _num_ctx)
    CACHE = load_cache(DOC_HASH)
    return {"doc_hash": DOC_HASH, "sections": len(SECTIONS)}

logger.info("🌟 QA components loaded thành công")


def normalize_question(question: str) -> str:
    """Chuẩn hoá câu hỏi để dùng làm khoá cache (gộp khoảng trắng, bỏ hoa/thường)."""
    return " ".join(question.lower().split())


def resolve_session(session_id: str) -> str:
    """Giữ session nếu chữ ký hợp lệ, ngược lại cấp token mới đã ký."""
    if session_id and security.verify_session(session_id):
        return session_id
    return security.issue_session()


def _sse(data: dict, event: str | None = None) -> str:
    """Dựng một khung SSE. event=None -> khung 'message' mặc định."""
    prefix = f"event: {event}\n" if event else ""
    return f"{prefix}data: {json.dumps(data, ensure_ascii=False)}\n\n"


def validate_question(question: str) -> str:
    question = question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Câu hỏi không được để trống.")
    if len(question) > MAX_QUESTION_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"Câu hỏi quá dài (tối đa {MAX_QUESTION_LEN} ký tự).",
        )
    return question


def call_llm(formatted: str) -> str:
    """Gọi LLM và trả về text. OllamaLLM.invoke trả về str."""
    out = llm.invoke(formatted)
    return out if isinstance(out, str) else str(out)


def build_answer(question: str, history) -> str:
    formatted = prompt.format(
        context=get_context(question),
        question=question,
        history=format_history(history),
    )
    return call_llm(formatted).strip()


def store_answer(session_id: str, question: str, answer: str, is_first_turn: bool) -> tuple[str, int]:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    turn_id = storage.add_turn(session_id, question, answer, timestamp)
    if is_first_turn:
        CACHE[normalize_question(question)] = {"answer": answer, "timestamp": timestamp}
        save_cache(CACHE, DOC_HASH)
    return timestamp, turn_id


@app.post("/ask", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def ask_question(req: QuestionRequest):
    question = validate_question(req.question)
    session_id = resolve_session(req.session_id)
    start = time.time()
    logger.info("Nhận câu hỏi: %s (session=%s)", question, session_id)

    prior = await run_in_threadpool(storage.get_history, session_id, HISTORY_LIMIT)
    is_first_turn = len(prior) == 0

    if is_first_turn:
        cached = CACHE.get(normalize_question(question))
        if cached:
            logger.info("Lấy câu trả lời từ cache")
            _, source = rules.resolve_citation(cached["answer"], SECTIONS)
            return JSONResponse(
                {
                    "session_id": session_id,
                    "question": question,
                    "answer": cached["answer"],
                    "response_time": round(time.time() - start, 3),
                    "cached": True,
                    "timestamp": cached["timestamp"],
                    "source": source,
                    "turn_id": None,
                }
            )

    try:
        answer = await run_in_threadpool(build_answer, question, prior)
        timestamp, turn_id = await run_in_threadpool(
            store_answer, session_id, question, answer, is_first_turn
        )
        elapsed = round(time.time() - start, 3)
        logger.info("Trả lời xong trong %ss", elapsed)

        _, source = rules.resolve_citation(answer, SECTIONS)
        return JSONResponse(
            {
                "session_id": session_id,
                "question": question,
                "answer": answer,
                "response_time": elapsed,
                "cached": False,
                "timestamp": timestamp,
                "source": source,
                "turn_id": turn_id,
            }
        )
    except Exception as e:
        logger.exception("❌ Lỗi xử lý câu hỏi")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/ask_stream", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def ask_question_stream(req: QuestionRequest):
    """Streaming endpoint: trả token dần bằng API streaming gốc của Ollama."""
    question = validate_question(req.question)
    session_id = resolve_session(req.session_id)
    logger.info("Nhận (stream) câu hỏi: %s (session=%s)", question, session_id)

    prior = storage.get_history(session_id, limit=HISTORY_LIMIT)
    is_first_turn = len(prior) == 0

    sse_headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

    if is_first_turn:
        cached = CACHE.get(normalize_question(question))
        if cached:
            logger.info("Stream câu trả lời từ cache")

            def cached_gen():
                raw = cached["answer"]
                yield _sse({"text": raw})
                clean, source = rules.resolve_citation(raw, SECTIONS)
                yield _sse(
                    {
                        "session_id": session_id,
                        "timestamp": cached["timestamp"],
                        "answer": clean,
                        "source": source,
                        "turn_id": None,
                    },
                    event="meta",
                )

            return StreamingResponse(
                cached_gen(), media_type="text/event-stream", headers=sse_headers
            )

    formatted = prompt.format(
        context=get_context(question),
        question=question,
        history=format_history(prior),
    )

    first_turn = is_first_turn

    def generator():
        parts = []
        try:
            for chunk in llm.stream(formatted):
                text = chunk if isinstance(chunk, str) else str(chunk)
                parts.append(text)
                yield _sse({"text": text})
        except Exception as e:
            logger.exception("❌ Lỗi streaming")
            yield _sse({"message": str(e)}, event="error")
            return
        raw = "".join(parts).strip()
        if not raw:
            yield _sse({"message": "Không có câu trả lời phù hợp."}, event="error")
            return
        timestamp, turn_id = store_answer(session_id, question, raw, first_turn)
        clean, source = rules.resolve_citation(raw, SECTIONS)
        yield _sse(
            {
                "session_id": session_id,
                "timestamp": timestamp,
                "answer": clean,
                "source": source,
                "turn_id": turn_id,
            },
            event="meta",
        )

    return StreamingResponse(
        generator(), media_type="text/event-stream", headers=sse_headers
    )


@app.get("/history/{session_id}", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def get_history(session_id: str):
    if not security.verify_session(session_id):
        raise HTTPException(status_code=403, detail="Session không hợp lệ.")
    rows = await run_in_threadpool(storage.get_history, session_id, MAX_HISTORY)
    history = []
    for r in rows:
        clean, source = rules.resolve_citation(r["bot"], SECTIONS)
        history.append(
            {
                "id": r["id"],
                "user": r["user"],
                "bot": clean,
                "source": source,
                "timestamp": r["timestamp"],
            }
        )
    return {"session_id": session_id, "history": history}


class FeedbackRequest(BaseModel):
    turn_id: int
    rating: str


@app.post("/feedback", dependencies=[Depends(security.require_api_key), Depends(security.rate_limit)])
async def feedback(req: FeedbackRequest):
    mapping = {"up": 1, "down": -1}
    if req.rating not in mapping:
        raise HTTPException(status_code=400, detail="rating phải là 'up' hoặc 'down'.")
    ok = await run_in_threadpool(storage.set_rating, req.turn_id, mapping[req.rating])
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy lượt hội thoại.")
    return {"ok": True}


@app.get("/admin/stats", dependencies=[Depends(security.require_admin_key)])
async def admin_stats(days: int = 0):
    since_ts = None
    if days and days > 0:
        cutoff = datetime.now() - timedelta(days=days)
        since_ts = cutoff.strftime("%Y-%m-%d %H:%M:%S")
    turns = await run_in_threadpool(storage.all_turns, since_ts)
    return analytics.summarize(turns, SECTIONS)


@app.get("/admin")
async def admin_page():
    return FileResponse("static/admin.html")


class RulesRequest(BaseModel):
    content: str
    note: str = ""


@app.get("/admin/rules", dependencies=[Depends(security.require_admin_key)])
async def admin_rules_get():
    return {
        "content": context_text,
        "doc_hash": DOC_HASH,
        "versions": await run_in_threadpool(storage.list_rule_versions),
    }


@app.post("/admin/rules", dependencies=[Depends(security.require_admin_key)])
async def admin_rules_post(req: RulesRequest):
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="Nội quy không được để trống.")
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    doc_hash = compute_doc_hash(req.content)
    await run_in_threadpool(
        storage.add_rule_version, req.content, timestamp, doc_hash, req.note
    )
    result = reload_rules(req.content)
    return {"ok": True, **result}


@app.get("/admin/rules/versions/{version_id}", dependencies=[Depends(security.require_admin_key)])
async def admin_rules_version(version_id: int):
    v = await run_in_threadpool(storage.get_rule_version, version_id)
    if v is None:
        raise HTTPException(status_code=404, detail="Phiên bản không tồn tại.")
    return v


@app.post("/admin/rules/versions/{version_id}/restore", dependencies=[Depends(security.require_admin_key)])
async def admin_rules_restore(version_id: int):
    v = await run_in_threadpool(storage.get_rule_version, version_id)
    if v is None:
        raise HTTPException(status_code=404, detail="Phiên bản không tồn tại.")
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    doc_hash = compute_doc_hash(v["content"])
    await run_in_threadpool(
        storage.add_rule_version, v["content"], timestamp, doc_hash,
        f"khôi phục từ #{version_id}",
    )
    result = reload_rules(v["content"])
    return {"ok": True, **result}


@app.get("/admin/editor")
async def admin_editor():
    return FileResponse("static/editor.html")


@app.get("/health")
async def health():
    """Kiểm tra cả API lẫn kết nối tới Ollama."""
    base_url = os.getenv("BASE_URL", "http://127.0.0.1:11434")
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=3) as resp:
            ollama_ok = resp.status == 200
    except Exception as e:
        logger.warning("Ollama không phản hồi: %s", e)
        ollama_ok = False

    status = "ok" if ollama_ok else "degraded"
    return JSONResponse(
        status_code=200 if ollama_ok else 503,
        content={
            "status": status,
            "ollama": ollama_ok,
            "context_chars": len(context_text),
            "context_fits": context_fits,
        },
    )


# Static & Root
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def root():
    return FileResponse("static/index.html")
