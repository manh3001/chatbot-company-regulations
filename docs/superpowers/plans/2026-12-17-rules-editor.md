# Rules Editor + Versioning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cho HR biên tập nội quy trên web, lưu → hot-reload không cần restart, có lịch sử phiên bản + khôi phục, bảo vệ bằng `ADMIN_KEY`.

**Architecture:** `app/storage.py` thêm bảng `rule_versions` + hàm truy vấn. `app/main.py` thêm `reload_rules(new_text)` gán lại các global nội quy + 4 endpoint gated `ADMIN_KEY`. Trang `static/editor.html`/`editor.js` gọi API.

**Tech Stack:** FastAPI, SQLite (stdlib), chuẩn thư viện Python, pytest + TestClient, vanilla JS.

## Global Constraints

- Không thêm thư viện mới — stdlib + dep đã có.
- `ADMIN_KEY` trống → endpoint admin trả 503; sai/thiếu → 401 (qua `security.require_admin_key` đã có). Trang `/admin/editor` tĩnh, không gated; dữ liệu lấy qua API có khoá.
- Migration idempotent; `clear_all` (dùng cho test) xoá cả `turns` lẫn `rule_versions`.
- `reload_rules` gán lại global `context_text`, `DOC_HASH`, `SECTIONS`, `context_fits`, `CACHE`; giữ `prompt`, `llm`, `CONTEXT_BUDGET_CHARS`.
- `RULES_PATH = "data/company_rules.txt"`.
- Content rỗng → 400; phiên bản không tồn tại → 404.
- Thông báo tiếng Việt. Python 3.10+.
- Spec nguồn: `docs/superpowers/specs/2026-12-17-rules-editor-design.md`.

---

## File Structure

- **Modify `app/storage.py`** — bảng `rule_versions`; `add_rule_version`, `list_rule_versions`, `get_rule_version`; `clear_all` xoá thêm bảng mới.
- **Modify `app/main.py`** — import thêm từ rag_chain; `RULES_PATH`; `reload_rules`; 4 endpoint + `RulesRequest`.
- **Create `static/editor.html`, `static/editor.js`**; **Modify `static/admin.html`** (link), `static/style.css` (editor).
- **Modify `tests/test_storage.py`, `tests/test_api.py`**; **Modify `README.md`**.

---

### Task 1: `storage.py` — bảng rule_versions + hàm

**Files:**
- Modify: `app/storage.py`
- Test: `tests/test_storage.py`

**Interfaces:**
- Produces:
  - `add_rule_version(content: str, timestamp: str, doc_hash: str, note: str = "") -> int`
  - `list_rule_versions() -> list[dict]` — `{id, timestamp, doc_hash, note, length}`, mới nhất trước.
  - `get_rule_version(version_id: int) -> dict | None` — `{id, content, timestamp, doc_hash, note}`.
  - `clear_all()` xoá cả `turns` lẫn `rule_versions`.

- [ ] **Step 1: Write the failing tests**

Thêm vào `tests/test_storage.py`:

```python
def test_add_and_get_rule_version():
    storage.clear_all()
    vid = storage.add_rule_version("noi dung", "2026-01-01 00:00:00", "hash1", "ghi chu")
    assert isinstance(vid, int)
    v = storage.get_rule_version(vid)
    assert v["content"] == "noi dung"
    assert v["note"] == "ghi chu"
    assert v["doc_hash"] == "hash1"


def test_get_rule_version_missing():
    assert storage.get_rule_version(999999) is None


def test_list_rule_versions_metadata_newest_first():
    storage.clear_all()
    storage.add_rule_version("a", "2026-01-01 00:00:00", "h1", "first")
    storage.add_rule_version("bb", "2026-01-02 00:00:00", "h2", "second")
    vs = storage.list_rule_versions()
    assert vs[0]["note"] == "second"  # mới nhất trước
    assert "content" not in vs[0]
    assert vs[0]["length"] == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_storage.py -k rule_version -v`
Expected: FAIL — `AttributeError: module 'app.storage' has no attribute 'add_rule_version'`.

- [ ] **Step 3: Sửa `app/storage.py`**

3a. Trong `_get_conn`, sau khối migration cột `rating` (trước `_conn.commit()`), thêm:

```python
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
```

3b. Sửa `clear_all` để xoá cả bảng mới:

```python
def clear_all():
    """Xoá toàn bộ lịch sử và phiên bản nội quy (dùng cho test)."""
    with _lock:
        conn = _get_conn()
        conn.execute("DELETE FROM turns")
        conn.execute("DELETE FROM rule_versions")
        conn.commit()
```

3c. Thêm 3 hàm (trước `clear_all`):

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_storage.py -v`
Expected: PASS (các test cũ + 3 test mới).

- [ ] **Step 5: Commit**

```bash
git add app/storage.py tests/test_storage.py
git commit -m "feat: add rule_versions table and queries to storage"
```

---

### Task 2: `reload_rules` + `RULES_PATH` trong `app/main.py`

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `rag_chain.compute_doc_hash`, `rag_chain.check_context_fits`, `rules.parse_sections`, `load_cache` (có sẵn).
- Produces: `RULES_PATH` (str); `reload_rules(new_text: str) -> dict` trả `{"doc_hash", "sections"}`; fixture test `rules_sandbox`.

- [ ] **Step 1: Thêm fixture + test (failing) vào `tests/test_api.py`**

Thêm fixture (sau fixture `client`) và test:

```python
@pytest.fixture
def rules_sandbox(tmp_path, monkeypatch):
    """Reload nội quy mà không clobber file thật hay rò rỉ global sang test khác."""
    keys = ["context_text", "SECTIONS", "DOC_HASH", "CACHE", "context_fits"]
    snap = {k: getattr(main_module, k) for k in keys}
    rules_file = tmp_path / "rules.txt"
    rules_file.write_text(main_module.context_text, encoding="utf-8")
    monkeypatch.setattr(main_module, "RULES_PATH", str(rules_file))
    yield rules_file
    for k, v in snap.items():
        setattr(main_module, k, v)


def test_reload_rules_updates_globals(rules_sandbox):
    new_text = (
        main_module.context_text
        + "\n\n---\n\n# 99. Mục Thử Nghiệm\n\nQuy định WFH thử nghiệm.\n"
    )
    old_hash = main_module.DOC_HASH
    result = main_module.reload_rules(new_text)
    assert main_module.context_text == new_text
    assert any(s["id"] == "99" for s in main_module.SECTIONS)
    assert main_module.DOC_HASH != old_hash
    assert result["sections"] == len(main_module.SECTIONS)
    assert rules_sandbox.read_text(encoding="utf-8") == new_text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_api.py::test_reload_rules_updates_globals -v`
Expected: FAIL — `AttributeError: module 'app.main' has no attribute 'reload_rules'`.

- [ ] **Step 3: Sửa `app/main.py`**

3a. Mở rộng import rag_chain (thay khối import hiện có):

```python
from app.rag_chain import (
    create_qa_components,
    load_cache,
    save_cache,
    format_history,
    compute_doc_hash,
    check_context_fits,
)
```

3b. Thêm `RULES_PATH` + `reload_rules` (ngay sau khối `get_context` / `CONTEXT_BUDGET_CHARS`):

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_api.py::test_reload_rules_updates_globals -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_api.py
git commit -m "feat: add hot-reload of regulations via reload_rules"
```

---

### Task 3: Endpoint admin biên tập nội quy (`app/main.py`)

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `reload_rules` (Task 2); `storage.add_rule_version/list_rule_versions/get_rule_version` (Task 1); `security.require_admin_key`; `rules_sandbox` fixture (Task 2).
- Produces: `GET/POST /admin/rules`, `GET /admin/rules/versions/{id}`, `POST /admin/rules/versions/{id}/restore`, `GET /admin/editor`.

- [ ] **Step 1: Write the failing tests**

Thêm vào `tests/test_api.py`:

```python
def test_rules_get_requires_admin(client, rules_sandbox, monkeypatch):
    assert client.get("/admin/rules").status_code == 503
    monkeypatch.setenv("ADMIN_KEY", "hr")
    assert client.get("/admin/rules").status_code == 401
    r = client.get("/admin/rules", headers={"X-Admin-Key": "hr"})
    assert r.status_code == 200
    assert r.json()["content"] == main_module.context_text


def test_rules_post_saves_and_reloads(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    new_text = main_module.context_text + "\n\n---\n\n# 99. Mục Thử\n\nWFH thử nghiệm.\n"
    r = client.post(
        "/admin/rules", json={"content": new_text, "note": "thêm 99"},
        headers={"X-Admin-Key": "hr"},
    )
    assert r.status_code == 200
    assert any(s["id"] == "99" for s in main_module.SECTIONS)
    versions = client.get("/admin/rules", headers={"X-Admin-Key": "hr"}).json()["versions"]
    assert versions[0]["note"] == "thêm 99"


def test_rules_post_empty_is_400(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    r = client.post("/admin/rules", json={"content": "   "}, headers={"X-Admin-Key": "hr"})
    assert r.status_code == 400


def test_rules_version_view_404(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    assert client.get("/admin/rules/versions/999999", headers={"X-Admin-Key": "hr"}).status_code == 404


def test_rules_restore_sets_current(client, rules_sandbox, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "hr")
    original = main_module.context_text
    client.post("/admin/rules", json={"content": original, "note": "v-base"},
                headers={"X-Admin-Key": "hr"})
    base_id = client.get("/admin/rules", headers={"X-Admin-Key": "hr"}).json()["versions"][0]["id"]
    client.post("/admin/rules",
                json={"content": original + "\n\n---\n\n# 99. X\n\nthay đổi.\n", "note": "v2"},
                headers={"X-Admin-Key": "hr"})
    rr = client.post(f"/admin/rules/versions/{base_id}/restore", headers={"X-Admin-Key": "hr"})
    assert rr.status_code == 200
    assert main_module.context_text == original
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_api.py -k "rules_" -v`
Expected: FAIL — các route `/admin/rules*` chưa tồn tại (404/405).

- [ ] **Step 3: Sửa `app/main.py`** — thêm model + 4 endpoint (sau endpoint `/admin` hiện có)

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_api.py -k "rules_" -v`
Expected: PASS (5 test).

- [ ] **Step 5: Chạy toàn bộ suite**

Run: `python -m pytest tests/ -q`
Expected: PASS toàn bộ (fixture `rules_sandbox` khôi phục global → test khác không bị ảnh hưởng).

- [ ] **Step 6: Commit**

```bash
git add app/main.py tests/test_api.py
git commit -m "feat: add admin endpoints to edit, version, and restore rules"
```

---

### Task 4: Trang biên tập (`static/editor.html`, `editor.js`, link + CSS)

**Files:**
- Create: `static/editor.html`, `static/editor.js`
- Modify: `static/admin.html`, `static/style.css`

> DOM/network — kiểm thử thủ công ở Step cuối.

- [ ] **Step 1: Tạo `static/editor.html`**

```html
<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Biên tập nội quy</title>
  <link rel="stylesheet" href="/static/style.css" />
</head>
<body>
  <div class="app">
    <header class="app-header">
      <h1>Biên tập nội quy</h1>
      <div class="header-actions">
        <input id="admin-key" type="password" placeholder="ADMIN_KEY" aria-label="ADMIN_KEY" />
        <button id="load" type="button">Tải</button>
      </div>
    </header>
    <main class="chat-box">
      <div id="msg" class="empty-state">Nhập ADMIN_KEY rồi bấm Tải.</div>
      <textarea id="rules" class="rules-editor" placeholder="Nội dung nội quy (markdown)..."></textarea>
      <div class="editor-actions">
        <input id="note" type="text" placeholder="Ghi chú thay đổi (tùy chọn)" aria-label="Ghi chú" />
        <button id="save" type="button">Lưu &amp; áp dụng</button>
      </div>
      <section id="versions" class="dash-section" hidden></section>
    </main>
  </div>
  <script src="/static/editor.js"></script>
</body>
</html>
```

- [ ] **Step 2: Tạo `static/editor.js`**

```javascript
const keyInput = document.getElementById("admin-key");
const loadBtn = document.getElementById("load");
const saveBtn = document.getElementById("save");
const rulesEl = document.getElementById("rules");
const noteEl = document.getElementById("note");
const msgEl = document.getElementById("msg");
const versionsEl = document.getElementById("versions");

const ADMIN_KEY = "chat_admin_key";
keyInput.value = localStorage.getItem(ADMIN_KEY) || "";

function headers() {
  return { "Content-Type": "application/json", "X-Admin-Key": keyInput.value.trim() };
}

function esc(s) {
  const d = document.createElement("div");
  d.textContent = s == null ? "" : String(s);
  return d.innerHTML;
}

function setMsg(text) {
  msgEl.textContent = text;
  msgEl.hidden = false;
}

function errText(status) {
  if (status === 401) return "Sai ADMIN_KEY.";
  if (status === 503) return "Server chưa cấu hình ADMIN_KEY.";
  if (status === 400) return "Nội quy không được để trống.";
  return `Lỗi HTTP ${status}.`;
}

async function load() {
  const key = keyInput.value.trim();
  if (!key) return setMsg("Nhập ADMIN_KEY rồi bấm Tải.");
  localStorage.setItem(ADMIN_KEY, key);
  try {
    const res = await fetch("/admin/rules", { headers: headers() });
    if (!res.ok) throw new Error(errText(res.status));
    const data = await res.json();
    rulesEl.value = data.content;
    renderVersions(data.versions);
    setMsg(`Đã tải (hash ${data.doc_hash.slice(0, 8)}).`);
  } catch (e) {
    setMsg(e.message);
    versionsEl.hidden = true;
  }
}

async function save() {
  const key = keyInput.value.trim();
  if (!key) return setMsg("Nhập ADMIN_KEY trước.");
  try {
    const res = await fetch("/admin/rules", {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ content: rulesEl.value, note: noteEl.value }),
    });
    if (!res.ok) throw new Error(errText(res.status));
    const data = await res.json();
    noteEl.value = "";
    setMsg(`Đã lưu & áp dụng — ${data.sections} mục.`);
    load();
  } catch (e) {
    setMsg(e.message);
  }
}

function renderVersions(versions) {
  if (!versions || !versions.length) {
    versionsEl.hidden = true;
    return;
  }
  const rows = versions
    .map(
      (v) =>
        `<li data-id="${v.id}"><span class="v-meta">#${v.id} · ${esc(v.timestamp)} · ${v.length} ký tự · ${esc(v.note || "")}</span>
         <button type="button" class="v-view" data-id="${v.id}">Xem</button>
         <button type="button" class="v-restore" data-id="${v.id}">Khôi phục</button></li>`
    )
    .join("");
  versionsEl.innerHTML = `<h2>Phiên bản</h2><ul class="neg-list">${rows}</ul>`;
  versionsEl.hidden = false;
  versionsEl.querySelectorAll(".v-view").forEach((b) =>
    b.addEventListener("click", () => viewVersion(b.dataset.id))
  );
  versionsEl.querySelectorAll(".v-restore").forEach((b) =>
    b.addEventListener("click", () => restoreVersion(b.dataset.id))
  );
}

async function viewVersion(id) {
  try {
    const res = await fetch(`/admin/rules/versions/${id}`, { headers: headers() });
    if (!res.ok) throw new Error(errText(res.status));
    const v = await res.json();
    rulesEl.value = v.content;
    setMsg(`Đang xem phiên bản #${id} (chưa áp dụng — bấm Lưu để đặt làm hiện hành).`);
  } catch (e) {
    setMsg(e.message);
  }
}

async function restoreVersion(id) {
  try {
    const res = await fetch(`/admin/rules/versions/${id}/restore`, {
      method: "POST",
      headers: headers(),
    });
    if (!res.ok) throw new Error(errText(res.status));
    const data = await res.json();
    setMsg(`Đã khôi phục phiên bản #${id} — ${data.sections} mục.`);
    load();
  } catch (e) {
    setMsg(e.message);
  }
}

loadBtn.addEventListener("click", load);
saveBtn.addEventListener("click", save);
if (keyInput.value) load();
```

- [ ] **Step 3: Link từ dashboard + CSS**

Trong `static/admin.html`, thêm vào `.header-actions` (sau nút `refresh`):

```html
        <a id="editor-link" href="/admin/editor">Biên tập nội quy</a>
```

Thêm vào `static/style.css`:

```css
.rules-editor {
  width: 100%;
  min-height: 320px;
  resize: vertical;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-2);
  color: var(--text);
  font-family: "Segoe UI", Tahoma, sans-serif;
  font-size: 0.95rem;
  line-height: 1.5;
}
.editor-actions { display: flex; gap: 8px; margin-top: 8px; }
.editor-actions #note { flex: 1; padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface-2); color: var(--text); }
.v-meta { flex: 1; font-size: 0.82rem; }
.neg-list li { display: flex; gap: 8px; align-items: center; }
#editor-link { align-self: center; color: var(--accent); font-size: 0.9rem; }
```

- [ ] **Step 4: Kiểm thử thủ công**

1. `ollama serve` + `uvicorn app.main:app --reload`; đặt `ADMIN_KEY=hr` trong `.env`.
2. Mở `http://127.0.0.1:8000/admin/editor`. Nhập `hr`, bấm Tải → textarea hiện nội quy; danh sách phiên bản (ban đầu rỗng).
3. Sửa (thêm một mục), ghi chú "thử", bấm Lưu → báo "Đã lưu — N mục"; hỏi mục mới trong trang chat `/` → trả lời đúng (không cần restart).
4. Danh sách phiên bản có mục mới; bấm "Xem" một phiên bản → textarea đổi; bấm "Khôi phục" → báo khôi phục, chat phản ánh.
5. Nhập sai khoá → "Sai ADMIN_KEY."; bỏ `ADMIN_KEY` khỏi `.env`, restart → "Server chưa cấu hình ADMIN_KEY."

- [ ] **Step 5: Commit**

```bash
git add static/editor.html static/editor.js static/admin.html static/style.css
git commit -m "feat: add rules editor page with version list and restore"
```

---

### Task 5: Tài liệu (`README.md`)

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Cập nhật mục Features + dashboard note**

Trong `README.md`, mục **Features**, bổ sung sau dòng gap-analysis:

```markdown
- **Live rule editing** — HR can edit the regulations (markdown) at `/admin/editor`,
  save to hot-reload them without a restart, and browse/restore previous versions.
  Gated by `ADMIN_KEY`.
```

Trong bảng API endpoints, thêm:

```markdown
| `GET`  | `/admin/rules`         | Current rules + version list (requires `X-Admin-Key`) |
| `POST` | `/admin/rules`         | Save new rules and hot-reload (`{content, note}`)     |
| `POST` | `/admin/rules/versions/{id}/restore` | Restore a previous version              |
| `GET`  | `/admin/editor`        | Rule editor page                               |
```

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs: document rule editor and versioning endpoints"
```

---

## Self-Review Notes

- **Spec coverage:** bảng + hàm versions → Task 1. `reload_rules` + `RULES_PATH` → Task 2. 4 endpoint (get/post/view/restore) + editor route → Task 3. editor page + link + CSS → Task 4. docs → Task 5. Fixture snapshot/restore global + `RULES_PATH` tmp → Task 2 (dùng lại ở Task 3). `clear_all` xoá rule_versions → Task 1.
- **Type consistency:** `add_rule_version/list_rule_versions/get_rule_version`, `reload_rules -> {doc_hash, sections}`, `RULES_PATH`, `RulesRequest{content, note}` dùng thống nhất; endpoint trả `{ok, doc_hash, sections}`.
- **Không placeholder:** mọi step có code/lệnh/expected cụ thể.
