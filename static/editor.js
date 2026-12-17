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
