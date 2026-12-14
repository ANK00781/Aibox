const $ = (sel) => document.querySelector(sel);

const els = {
  chat: $("#chat"),
  input: $("#input"),
  composer: $("#composer"),
  send: $("#send"),
  strategy: $("#strategy"),
  trace: $("#trace"),
  log: $("#log"),
  providerList: $("#providerList"),
  filter: $("#filter"),
  reload: $("#reload"),
  activeCount: $("#activeCount"),
  catalogCount: $("#catalogCount"),
  workerState: $("#workerState"),
};

let providers = [];
let busy = false;

function log(line) {
  const t = new Date().toLocaleTimeString();
  els.log.textContent += `[${t}] ${line}\n`;
  els.log.scrollTop = els.log.scrollHeight;
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

/* ---------------- providers ---------------- */
async function loadProviders() {
  try {
    const res = await fetch("/api/providers");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    providers = data.providers || [];
    els.activeCount.textContent = data.count_active ?? 0;
    els.catalogCount.textContent = data.count_catalog ?? providers.length;
    els.workerState.textContent = data.browser_worker ? "on" : "off";
    renderProviders();
    if (!data.count_active) {
      els.trace.textContent = "No active providers. Enable a mock or start the browser worker.";
    } else {
      els.trace.textContent = `Ready. ${data.count_active} provider(s) active.`;
    }
  } catch (err) {
    els.trace.textContent = `Cannot reach API: ${err}`;
    log(`failed to load providers: ${err}`);
  }
}

function statusClass(status) {
  return ["ready", "disabled", "needs_browser", "needs_adapter", "error"].includes(status)
    ? status : "disabled";
}

function renderProviders() {
  const q = els.filter.value.trim().toLowerCase();
  const list = providers
    .filter((p) => !q || p.name.toLowerCase().includes(q))
    .slice()
    .sort((a, b) => {
      const rank = (p) => (p.status === "ready" ? 0 : p.source === "demo" ? 1 : 2);
      return rank(a) - rank(b) || a.name.localeCompare(b.name);
    });

  els.providerList.innerHTML = "";
  let readyHeader = false, otherHeader = false;
  for (const p of list) {
    const isReady = p.status === "ready";
    if (isReady && !readyHeader) {
      els.providerList.appendChild(groupLabel("Active"));
      readyHeader = true;
    }
    if (!isReady && !otherHeader) {
      els.providerList.appendChild(groupLabel("Catalog"));
      otherHeader = true;
    }
    const row = document.createElement("div");
    row.className = "provider";
    row.title = `${p.name} · ${p.pricing} · ${p.privacy}${p.url ? " · " + p.url : ""}`;
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = "#" + (p.color || "888888");
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = p.name;
    const badge = document.createElement("span");
    badge.className = "badge " + statusClass(p.status);
    badge.textContent = p.status;
    const lock = document.createElement("span");
    lock.className = "lock";
    lock.textContent = p.login_required ? "🔒" : "○";
    lock.title = p.login_required ? "login required" : "no login";
    row.append(dot, name, badge, lock);
    els.providerList.appendChild(row);
  }
  if (!list.length) {
    els.providerList.innerHTML = `<p class="muted" style="padding:8px">No providers match.</p>`;
  }
}

function groupLabel(text) {
  const d = document.createElement("div");
  d.className = "group-label";
  d.textContent = text;
  return d;
}

/* ---------------- chat bubbles ---------------- */
function addMessage(role, text) {
  const msg = document.createElement("div");
  msg.className = `msg ${role}`;
  const avatar = document.createElement("div");
  avatar.className = "avatar";
  avatar.textContent = role === "user" ? "U" : "AI";
  const content = document.createElement("div");
  content.className = "content";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text || "";
  const meta = document.createElement("div");
  meta.className = "meta-line";
  content.append(bubble, meta);
  msg.append(avatar, content);
  els.chat.appendChild(msg);
  els.chat.scrollTop = els.chat.scrollHeight;
  return { msg, bubble, meta };
}

function makeStreamingBubble() {
  const { msg, bubble, meta } = addMessage("assistant", "");
  const textEl = document.createElement("span");
  const cursor = document.createElement("span");
  cursor.className = "cursor";
  bubble.append(textEl, cursor);
  return {
    msg, bubble, meta, textEl, cursor,
    push(tok) {
      textEl.textContent += tok;
      els.chat.scrollTop = els.chat.scrollHeight;
    },
    finish(finalText) {
      textEl.textContent = finalText != null ? finalText : textEl.textContent;
      if (cursor.parentNode) cursor.remove();
    },
    fail(err) {
      if (cursor.parentNode) cursor.remove();
      textEl.textContent = (textEl.textContent || "") + `\n[error] ${err}`;
    },
    chip(label, ok, title) {
      const c = document.createElement("span");
      c.className = "chip " + (ok ? "ok" : "fail");
      c.textContent = label;
      if (title) c.title = title;
      meta.appendChild(c);
      return c;
    },
  };
}

/* ---------------- streaming ---------------- */
async function send(prompt) {
  if (busy || !prompt.trim()) return;
  busy = true;
  els.send.disabled = true;
  els.log.textContent = "";

  addMessage("user", prompt);
  const out = makeStreamingBubble();
  els.trace.textContent = "Routing…";

  let meta = {};
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ prompt, strategy: els.strategy.value }),
    });
    if (!res.ok || !res.body) {
      const err = await res.text().catch(() => "");
      throw new Error(`HTTP ${res.status} ${err}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalText = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop();
      for (const block of blocks) {
        const dataLine = block
          .split("\n")
          .filter((l) => l.startsWith("data:"))
          .map((l) => l.slice(5).trim())
          .join("");
        if (!dataLine) continue;
        let ev;
        try { ev = JSON.parse(dataLine); } catch { continue; }
        finalText = handleEvent(ev, out, meta) ?? finalText;
      }
    }
    out.finish(finalText);
    if (finalText != null) els.trace.textContent = meta.trace || els.trace.textContent;
  } catch (err) {
    out.fail(String(err));
    log(`stream error: ${err}`);
  } finally {
    busy = false;
    els.send.disabled = false;
    els.input.focus();
  }
}

function handleEvent(ev, out, meta) {
  switch (ev.type) {
    case "route": {
      const line = `Strategy: ${ev.strategy} — ${ev.reason} · ${ev.providers.join(", ")}`;
      meta.trace = line;
      els.trace.textContent = line;
      log(line);
      out.chip(ev.strategy, true);
      return null;
    }
    case "provider_start": {
      const label = ev.chunk ? `${ev.provider} #${ev.chunk}/${ev.total}` : ev.provider;
      log(`start ${label}${ev.synth ? " (synthesize)" : ""}`);
      return null;
    }
    case "token": {
      out.push(ev.text);
      return null;
    }
    case "provider_done": {
      const ms = ev.latency_ms != null ? ` ${ev.latency_ms}ms` : "";
      out.chip(`${ev.provider} ${ev.ok ? "ok" : "fail"}${ms}`, ev.ok, ev.error || "");
      log(`${ev.provider} ${ev.ok ? "ok" : "fail: " + (ev.error || "")}${ms}`);
      return null;
    }
    case "final": {
      log(`final (${ev.text ? ev.text.length : 0} chars)`);
      if (ev.winner) out.chip(`winner: ${ev.winner}`, true);
      if (ev.vote) out.chip(ev.vote, true);
      return ev.text;
    }
    case "heartbeat": {
      if (ev.provider) {
        els.trace.textContent = `Working… waiting for ${ev.provider}`;
      } else {
        els.trace.textContent = "Working… providers still running";
      }
      return null;
    }
    case "error": {
      log(`error: ${ev.message}`);
      out.fail(ev.message);
      return null;
    }
    default:
      return null;
  }
}

/* ---------------- events ---------------- */
els.composer.addEventListener("submit", (e) => {
  e.preventDefault();
  const prompt = els.input.value;
  els.input.value = "";
  autoGrow();
  send(prompt);
});

els.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    els.composer.requestSubmit();
  }
});

function autoGrow() {
  els.input.style.height = "auto";
  els.input.style.height = Math.min(els.input.scrollHeight, 180) + "px";
}
els.input.addEventListener("input", autoGrow);

els.reload.addEventListener("click", async () => {
  await fetch("/api/providers/reload", { method: "POST" });
  await loadProviders();
  log("catalog reloaded");
});

els.filter.addEventListener("input", renderProviders);

loadProviders();
fullyLoaded();
function fullyLoaded() {
  els.input.focus();
}
