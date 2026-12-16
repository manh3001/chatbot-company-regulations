const chatBox = document.getElementById("chat-box");
const userInput = document.getElementById("user-input");
const sendBtn = document.getElementById("send-btn");

const SESSION_KEY = "chat_session_id";

// Session do server cấp (đã ký HMAC). Client chỉ lưu lại, không tự sinh.
let sessionId = localStorage.getItem(SESSION_KEY) || "";

function setSessionId(id) {
  if (!id) return;
  sessionId = id;
  localStorage.setItem(SESSION_KEY, id);
}

function apiKeyHeaders() {
  const key = localStorage.getItem("chat_api_key");
  return key ? { "X-API-Key": key } : {};
}

let isStreaming = false;

function nowStamp() {
  return new Date().toLocaleString("vi-VN");
}

function scrollToBottom() {
  chatBox.scrollTop = chatBox.scrollHeight;
}

function clearChat() {
  chatBox.innerHTML = "";
}

function autoResize() {
  userInput.style.height = "auto";
  userInput.style.height = Math.min(userInput.scrollHeight, 140) + "px";
}

function appendUserMessage(text, timestamp) {
  // Drop the welcome/empty state once a real conversation starts.
  const empty = chatBox.querySelector(".empty-state");
  if (empty) empty.remove();

  const msg = document.createElement("div");
  msg.className = "message user";

  const body = document.createElement("div");
  body.className = "message-body";
  body.textContent = text;

  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = timestamp || nowStamp();

  msg.append(body, meta);
  chatBox.appendChild(msg);
  scrollToBottom();
}

// Builds an empty bot message with a typing indicator. Returns helpers to
// stream text in and to finalize with markdown + citation + copy + timestamp.
function startBotMessage() {
  const msg = document.createElement("div");
  msg.className = "message bot";

  const body = document.createElement("div");
  body.className = "message-body";
  body.innerHTML = '<div class="typing"><span></span><span></span><span></span></div>';

  msg.appendChild(body);
  chatBox.appendChild(msg);
  scrollToBottom();

  let started = false;
  return {
    pushToken(delta) {
      if (!started) {
        body.innerHTML = "";
        started = true;
      }
      body.textContent += delta;
      scrollToBottom();
    },
    finalize(answer, timestamp, source, turnId) {
      body.innerHTML = renderMarkdown(answer || "");

      if (source) {
        const chip = document.createElement("button");
        chip.className = "source-chip";
        chip.type = "button";
        chip.textContent = "Nguồn: " + source.title;

        const panel = document.createElement("div");
        panel.className = "source-panel";
        panel.hidden = true;
        panel.innerHTML = renderMarkdown(source.text || "");

        chip.addEventListener("click", () => {
          panel.hidden = !panel.hidden;
          scrollToBottom();
        });
        msg.append(chip, panel);
      }

      if (turnId != null) {
        const fb = document.createElement("div");
        fb.className = "feedback";
        const up = document.createElement("button");
        up.type = "button";
        up.className = "fb-btn";
        up.textContent = "👍";
        const down = document.createElement("button");
        down.type = "button";
        down.className = "fb-btn";
        down.textContent = "👎";
        const send = async (rating, btn) => {
          try {
            const res = await fetch("/feedback", {
              method: "POST",
              headers: { "Content-Type": "application/json", ...apiKeyHeaders() },
              body: JSON.stringify({ turn_id: turnId, rating }),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            btn.classList.add("chosen");
            up.disabled = true;
            down.disabled = true;
          } catch (err) {
            console.error(err);
          }
        };
        up.addEventListener("click", () => send("up", up));
        down.addEventListener("click", () => send("down", down));
        fb.append(up, down);
        msg.appendChild(fb);
      }

      const meta = document.createElement("div");
      meta.className = "message-meta";
      const time = document.createElement("span");
      time.textContent = timestamp || nowStamp();
      const copy = document.createElement("button");
      copy.className = "copy-btn";
      copy.type = "button";
      copy.textContent = "Sao chép";
      copy.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(answer);
          copy.textContent = "Đã sao chép";
        } catch {
          copy.textContent = "Không sao chép được";
        }
        setTimeout(() => (copy.textContent = "Sao chép"), 1500);
      });
      meta.append(time, copy);
      msg.appendChild(meta);
      scrollToBottom();
    },
    error(message) {
      body.textContent = message;
    },
  };
}

// Dựng lại một câu trả lời đã biết đầy đủ (dùng khi khôi phục lịch sử).
function appendBotMessage(answer, timestamp, source, turnId) {
  const handle = startBotMessage();
  handle.finalize(answer, timestamp, source, turnId);
}

async function sendMessage() {
  const question = userInput.value.trim();
  if (!question) return;
  if (isStreaming) return;

  appendUserMessage(question);
  userInput.value = "";
  autoResize();
  isStreaming = true;
  sendBtn.disabled = true;

  const bot = startBotMessage();
  try {
    const response = await fetch("/ask_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...apiKeyHeaders() },
      body: JSON.stringify({ question, session_id: sessionId }),
    });
    if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalized = false;

    const handleEvents = (events) => {
      for (const ev of events) {
        let payload;
        try {
          payload = JSON.parse(ev.data);
        } catch {
          continue;
        }
        if (ev.event === "meta") {
          if (payload.session_id) setSessionId(payload.session_id);
          bot.finalize(payload.answer, payload.timestamp, payload.source, payload.turn_id);
          finalized = true;
        } else if (ev.event === "error") {
          bot.error(payload.message || "Đã xảy ra lỗi.");
          finalized = true;
        } else if (payload.text) {
          bot.pushToken(payload.text);
        }
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const { events, rest } = parseSSE(buffer);
      buffer = rest;
      handleEvents(events);
    }
    buffer += decoder.decode();
    handleEvents(parseSSE(buffer + "\n\n").events);

    if (!finalized) {
      bot.error("Xin lỗi, tôi chưa có câu trả lời phù hợp.");
    }
  } catch (err) {
    console.error(err);
    bot.error("Lỗi kết nối đến server.");
  } finally {
    isStreaming = false;
    sendBtn.disabled = false;
    userInput.focus();
  }
}

sendBtn.addEventListener("click", sendMessage);

userInput.addEventListener("input", autoResize);
userInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

function showWelcome() {
  const div = document.createElement("div");
  div.className = "empty-state";
  div.textContent = "Xin chào! Hãy đặt câu hỏi về nội quy công ty.";
  chatBox.appendChild(div);
}

async function loadHistory() {
  if (!sessionId) {
    clearChat();
    showWelcome();
    return;
  }
  try {
    const res = await fetch(`/history/${sessionId}`, { headers: apiKeyHeaders() });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const turns = (data && data.history) || [];
    clearChat();
    if (turns.length === 0) {
      showWelcome();
      return;
    }
    for (const turn of turns) {
      appendUserMessage(turn.user, turn.timestamp);
      appendBotMessage(turn.bot, turn.timestamp, turn.source, turn.id);
    }
  } catch (err) {
    console.error(err);
    clearChat();
    showWelcome();
  }
}

loadHistory();

const THEME_KEY = "chat_theme";
const themeToggle = document.getElementById("theme-toggle");
const newChatBtn = document.getElementById("new-chat-btn");

function applyTheme(theme) {
  if (theme === "dark") {
    document.documentElement.setAttribute("data-theme", "dark");
    themeToggle.textContent = "☀️";
  } else {
    document.documentElement.removeAttribute("data-theme");
    themeToggle.textContent = "🌙";
  }
}

function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  const prefersDark =
    window.matchMedia &&
    window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (prefersDark ? "dark" : "light"));
}

themeToggle.addEventListener("click", () => {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  const next = isDark ? "light" : "dark";
  localStorage.setItem(THEME_KEY, next);
  applyTheme(next);
});

newChatBtn.addEventListener("click", () => {
  sessionId = "";
  localStorage.removeItem(SESSION_KEY);
  clearChat();
  showWelcome();
  userInput.focus();
});

initTheme();
