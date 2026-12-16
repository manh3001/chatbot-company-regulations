const keyInput = document.getElementById("admin-key");
const rangeSel = document.getElementById("range");
const refreshBtn = document.getElementById("refresh");
const dashMsg = document.getElementById("dash-msg");
const statsEl = document.getElementById("stats");
const gapsEl = document.getElementById("gaps");
const negEl = document.getElementById("negatives");

const ADMIN_KEY = "chat_admin_key";
keyInput.value = localStorage.getItem(ADMIN_KEY) || "";

function show(el, html) {
  el.innerHTML = html;
  el.hidden = false;
}

function esc(s) {
  const d = document.createElement("div");
  d.textContent = s == null ? "" : String(s);
  return d.innerHTML;
}

async function load() {
  const key = keyInput.value.trim();
  if (!key) {
    dashMsg.textContent = "Nhập ADMIN_KEY rồi bấm Tải.";
    dashMsg.hidden = false;
    return;
  }
  localStorage.setItem(ADMIN_KEY, key);
  const days = rangeSel.value;
  try {
    const res = await fetch(`/admin/stats?days=${days}`, {
      headers: { "X-Admin-Key": key },
    });
    if (res.status === 401) throw new Error("Sai ADMIN_KEY.");
    if (res.status === 503) throw new Error("Server chưa cấu hình ADMIN_KEY.");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    render(await res.json());
    dashMsg.hidden = true;
  } catch (err) {
    dashMsg.textContent = err.message || "Lỗi tải dữ liệu.";
    dashMsg.hidden = false;
    statsEl.hidden = gapsEl.hidden = negEl.hidden = true;
  }
}

function render(data) {
  const s = data.stats;
  show(
    statsEl,
    `<h2>Tổng quan</h2>
     <ul>
       <li>Tổng số câu hỏi: <strong>${s.total}</strong></li>
       <li>"Không có thông tin": <strong>${s.no_info}</strong> (${(s.no_info_rate * 100).toFixed(1)}%)</li>
       <li>Thiếu trích dẫn: <strong>${s.no_citation}</strong></li>
       <li>👍 ${s.up} · 👎 ${s.down}</li>
     </ul>`
  );

  const gapRows = data.top_gaps.length
    ? data.top_gaps
        .map((g) => `<tr><td>${esc(g.question)}</td><td>${g.count}</td></tr>`)
        .join("")
    : `<tr><td colspan="2">Không có.</td></tr>`;
  show(
    gapsEl,
    `<h2>Top câu "không có thông tin"</h2>
     <table><thead><tr><th>Câu hỏi</th><th>Số lần</th></tr></thead>
     <tbody>${gapRows}</tbody></table>`
  );

  const negRows = data.recent_negatives.length
    ? data.recent_negatives
        .map(
          (n) =>
            `<li><div class="neg-q">${esc(n.question)}</div><div class="neg-a">${esc(n.answer)}</div><div class="neg-t">${esc(n.timestamp)}</div></li>`
        )
        .join("")
    : `<li>Không có.</li>`;
  show(negEl, `<h2>Câu bị 👎 gần đây</h2><ul class="neg-list">${negRows}</ul>`);
}

refreshBtn.addEventListener("click", load);
if (keyInput.value) load();
