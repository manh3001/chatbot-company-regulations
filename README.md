# Company Regulations Chatbot

A lightweight chatbot that answers questions about a company's internal
regulations, powered by a local large language model (LLM) served through
[Ollama](https://ollama.com/). The whole rules document is fed directly into the
model's context, so answers stay grounded in the source text instead of being
made up.

Built with **FastAPI**, **LangChain**, and **Ollama**. Answers are produced in
Vietnamese, matching the language of the source regulations.

## Features

- **Grounded answers** — the model is instructed to reply only from the supplied
  regulations and to say so when the information is not covered.
- **Scales to larger rule sets** — hybrid context: full-text for small documents,
  automatic BM25 retrieval of the most relevant sections when the document would
  overflow the model's context window.
- **Source citation** — answers map to the actual regulation section; the web UI
  shows a "Nguồn" chip that expands to reveal the original section text.
- **Streaming responses** — Server-Sent Events (SSE) stream tokens and deliver
  structured metadata (session, timestamp, source) in a final `meta` event.
- **Answer cache** — repeated questions are served instantly from a JSON cache.
- **Persistent history** — conversations are stored in SQLite and survive
  restarts.
- **Health check** — verifies both the API and the Ollama connection.
- **Gap analysis for HR** — thumbs up/down feedback per answer and an `/admin`
  dashboard showing uncovered questions ("không có thông tin"), recent 👎 answers,
  and summary stats, filterable by time range. Gated by `ADMIN_KEY`.
- **Live rule editing** — HR can edit the regulations (markdown) at `/admin/editor`,
  save to hot-reload them without a restart, and browse/restore previous versions.
  Gated by `ADMIN_KEY`.
- **Modern web UI** — a responsive, vanilla front end served from `/` with
  light/dark themes, streamed answers, markdown rendering, visible source
  citations, conversation history restored on reload, copy-to-clipboard, and a
  "new chat" button. No build step.

## How it works

Because the regulations document is small, the app loads the **entire document
into the model's context** on startup — this avoids retrieving the wrong passage.
A rough token estimate (`check_context_fits`) checks whether the document fits the
context window. If the document would overflow, the app automatically falls back to
**BM25 retrieval**: it ranks the regulation sections against the question and feeds
only the most relevant ones (within the context budget) into the prompt, instead of
letting the answer get truncated. Small documents keep using the full-text mode
unchanged.

## Tech stack

| Component        | Purpose                                  |
| ---------------- | ---------------------------------------- |
| FastAPI + Uvicorn | HTTP API and ASGI server                |
| LangChain (`langchain-ollama`, `langchain-core`) | Prompt + LLM orchestration |
| Ollama           | Local LLM runtime (default `qwen2.5:3b`) |
| SQLite           | Persistent conversation history          |
| Pydantic         | Request validation                       |
| python-dotenv    | Environment configuration                |

## Project structure

```
.
├── app/
│   ├── main.py        # FastAPI app and HTTP endpoints
│   ├── rag_chain.py   # LLM setup, prompt, document loading, cache
│   └── storage.py     # SQLite conversation history
├── data/
│   └── company_rules.txt   # Source regulations (edit this)
├── static/            # Web UI (index.html, script.js, lib.js, style.css)
├── tests/             # pytest suite
├── .env.example       # Configuration template
├── requirements.txt
└── requirements-dev.txt
```

## Prerequisites

- Python 3.10+
- [Ollama](https://ollama.com/) installed and running
- A pulled model (the default is `qwen2.5:3b`, which handles Vietnamese well):

  ```bash
  ollama pull qwen2.5:3b
  ```

## Getting started

```bash
# 1. Clone the repository
git clone https://github.com/manh3001/chatbot-company-regulations.git
cd chatbot-company-regulations

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables
cp .env.example .env        # then edit .env as needed

# 5. Start the Ollama server (in a separate terminal)
ollama serve

# 6. Run the API
uvicorn app.main:app --reload
```

Once running, open <http://127.0.0.1:8000/> for the web UI, or explore the
interactive API docs at <http://127.0.0.1:8000/docs>.

## Configuration

Copy `.env.example` to `.env` and adjust as needed:

| Variable             | Default                  | Description                              |
| -------------------- | ------------------------ | ---------------------------------------- |
| `OLLAMA_MODEL`       | `qwen2.5:3b`             | Ollama model name                        |
| `BASE_URL`           | `http://127.0.0.1:11434` | Ollama server URL                        |
| `LLM_TEMPERATURE`    | `0.1`                    | Sampling temperature                     |
| `LLM_REPEAT_PENALTY` | `1.2`                    | Repetition penalty                       |
| `LLM_NUM_CTX`        | `4096`                   | Context window size (tokens)             |
| `HISTORY_DB`         | `history.db`             | SQLite file for conversation history     |
| `LOG_LEVEL`          | `INFO`                   | Logging level                            |
| `ALLOWED_ORIGINS`    | `http://localhost:8000,http://127.0.0.1:8000` | Allowed CORS origins (comma-separated) |
| `API_KEY`            | *(empty)*                | If set, require an `X-API-Key` header on `/ask`, `/ask_stream`, `/history` |
| `RATE_LIMIT_PER_MINUTE` | `30`                  | Max requests per minute per client (0 = disabled) |
| `SESSION_SECRET`     | *(empty → ephemeral)*    | HMAC key for signing session ids; set a fixed value so sessions survive restarts |
| `ADMIN_KEY`          | *(empty → disabled)*     | Key for the HR gap-analysis dashboard at `/admin` (empty returns 503) |

> `.env` holds local settings only and is git-ignored — never commit it.

> **Security (internal LAN/VPN):** session ids are HMAC-signed by the server, so
> clients cannot read another session's history. Set `API_KEY` to require
> `X-API-Key` on the API; leave it empty when the VPN/LAN perimeter is enough.
> Requests are rate-limited per client.

## API endpoints

| Method | Path                   | Description                                    |
| ------ | ---------------------- | ---------------------------------------------- |
| `POST` | `/ask`                 | Ask a question, get a single JSON answer       |
| `POST` | `/ask_stream`          | Ask a question, stream the answer as plain text|
| `GET`  | `/history/{session_id}`| Retrieve conversation history for a session    |
| `POST` | `/feedback`            | Rate an answer (`{turn_id, rating}`)           |
| `GET`  | `/admin/stats`         | Gap-analysis summary (requires `X-Admin-Key`)  |
| `GET`  | `/admin`               | HR dashboard page                              |
| `GET`  | `/admin/rules`         | Current rules + version list (requires `X-Admin-Key`) |
| `POST` | `/admin/rules`         | Save new rules and hot-reload (`{content, note}`)     |
| `POST` | `/admin/rules/versions/{id}/restore` | Restore a previous rules version |
| `GET`  | `/admin/editor`        | Rule editor page                               |
| `GET`  | `/health`              | API and Ollama connectivity check              |
| `GET`  | `/`                    | Web UI                                          |

### Example request

```bash
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "What are the working hours?"}'
```

```json
{
  "session_id": "…",
  "question": "What are the working hours?",
  "answer": "…",
  "response_time": 1.234,
  "cached": false,
  "timestamp": "2026-06-24 10:00:00"
}
```

The request body accepts an optional `session_id` (auto-generated if omitted) to
group a conversation, and a `stream` flag.

## Updating the regulations

Edit `data/company_rules.txt` with your own content, then restart the server so
the new document is loaded into context.

## Running tests

```bash
pip install -r requirements-dev.txt
pytest
```

Front-end pure functions (markdown rendering, citation parsing) have their own
Node-based unit tests:

```bash
node --test "tests/frontend/**/*.test.js"
```

## Running the eval harness

The eval harness runs a golden question set through the **real** QA pipeline and
grades each answer (deterministic rules + optional LLM-as-judge). It needs Ollama
running (it calls the model), so it is separate from the offline `pytest` suite.

```bash
# Deterministic grading only
python -m app.eval

# Also run the optional LLM-as-judge on cases that declare a `judge` field
python -m app.eval --judge

# Custom golden set
python -m app.eval --golden path/to/golden.json
```

Edit `eval/golden.json` to add cases. Each case has a `question` and an `expect`
block with optional `source_id`, `contains`, `no_info`, and `judge`. The command
exits non-zero if any case fails — suitable for a dedicated CI job with Ollama.
The pure grading functions have offline unit tests in `tests/test_eval.py`.

## License

This project is provided as-is for internal and educational use.
