"use strict";

(() => {
  const STATUS_LABELS = {
    ready: "Pronto",
    listening: "Ouvindo",
    thinking: "Pensando",
    speaking: "Falando",
  };

  const BAR_WEIGHTS = [0.36, 0.54, 0.74, 0.92, 1.0, 0.92, 0.74, 0.54, 0.36];

  const state = {
    statusKey: "ready",
    busy: false,
    dictationState: "idle", // "idle" | "recording" | "transcribing"
    wakeActive: false,
    alwaysOnTop: false,
    fullControl: false,
    mcpPending: false,
    activeRequestId: null,
    activeModel: null,
    models: [],
    pendingConfirmId: null,
    sessions: [],
    activeSessionId: null,
  };

  let clientReqCounter = 0;
  const turnCards = new Map();
  const cancelledRequests = new Set();
  const viewListeners = new Set();
  const eventListeners = new Map();

  const voiceAnim = {
    targetLevel: 0,
    smoothLevel: 0,
    rafId: 0,
    timerId: 0,
    startedAt: 0,
    phase: 0,
  };

  const el = {
    sidebar: document.getElementById("sidebar"),
    btnCollapseSidebar: document.getElementById("btnCollapseSidebar"),
    btnExpandSidebar: document.getElementById("btnExpandSidebar"),
    btnNewChat: document.getElementById("btnNewChat"),
    sessionList: document.getElementById("sessionList"),
    liveStatusBadge: document.getElementById("liveStatusBadge"),
    liveStatusText: document.getElementById("liveStatusText"),
    btnSidebarFullControl: document.getElementById("btnSidebarFullControl"),
    mcpFooterDot: document.getElementById("mcpFooterDot"),
    mcpFooterSpinner: document.getElementById("mcpFooterSpinner"),
    mcpFooterTag: document.getElementById("mcpFooterTag"),
    mcpFooterMeta: document.getElementById("mcpFooterMeta"),
    modelPicker: document.getElementById("modelPicker"),
    btnModelTrigger: document.getElementById("btnModelTrigger"),
    activeModelDot: document.getElementById("activeModelDot"),
    activeModelLabel: document.getElementById("activeModelLabel"),
    modelPopover: document.getElementById("modelPopover"),
    modelGroups: document.getElementById("modelGroups"),
    btnPinTop: document.getElementById("btnPinTop"),
    btnFullControl: document.getElementById("btnFullControl"),
    mcpHeaderDot: document.getElementById("mcpHeaderDot"),
    mcpHeaderSpinner: document.getElementById("mcpHeaderSpinner"),
    mcpHeaderLabel: document.getElementById("mcpHeaderLabel"),
    mcpHeaderBadge: document.getElementById("mcpHeaderBadge"),
    chatScroll: document.getElementById("chatScroll"),
    emptyHero: document.getElementById("emptyHero"),
    messagesList: document.getElementById("messagesList"),
    composerBox: document.getElementById("composerBox"),
    chatInput: document.getElementById("chatInput"),
    voiceDictationBar: document.getElementById("voiceDictationBar"),
    voiceRecDot: document.getElementById("voiceRecDot"),
    voiceTranscribeSpinner: document.getElementById("voiceTranscribeSpinner"),
    voiceBars: document.getElementById("voiceBars"),
    voiceBarItems: Array.from(document.querySelectorAll("#voiceBars .voice-bar")),
    voiceTimer: document.getElementById("voiceTimer"),
    voiceStatusLabel: document.getElementById("voiceStatusLabel"),
    btnStopDictation: document.getElementById("btnStopDictation"),
    btnCancelDictation: document.getElementById("btnCancelDictation"),
    btnMicOnce: document.getElementById("btnMicOnce"),
    micBtnLabel: document.getElementById("micBtnLabel"),
    btnWakeToggle: document.getElementById("btnWakeToggle"),
    btnSend: document.getElementById("btnSend"),
    sendIcon: document.querySelector("#btnSend .icon-send"),
    stopBtnContent: document.querySelector("#btnSend .stop-btn-content"),
    confirmModal: document.getElementById("confirmModal"),
    confirmSummary: document.getElementById("confirmSummary"),
    btnConfirmCancel: document.getElementById("btnConfirmCancel"),
    btnConfirmApprove: document.getElementById("btnConfirmApprove"),
    toastStack: document.getElementById("toastStack"),
  };

  /* ------------------------------------------------------------------
   * Utilitários compartilhados (SRP / DRY)
   * ------------------------------------------------------------------ */
  function api() {
    return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
  }

  function nowTime() {
    const now = new Date();
    return `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  }

  function showToast(message, level = "info") {
    if (!message) return;
    const item = document.createElement("div");
    item.className = `toast-item ${level}`;
    item.textContent = message;
    el.toastStack.appendChild(item);
    setTimeout(() => item.remove(), 3800);
  }

  function escapeHtml(raw) {
    return String(raw ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function copyWithButtonFeedback(text, btn, idleLabel, doneLabel = "Copiado") {
    try {
      await navigator.clipboard.writeText(String(text ?? ""));
      btn.textContent = doneLabel;
      setTimeout(() => {
        btn.textContent = idleLabel;
      }, 1400);
    } catch {
      showToast("Não foi possível copiar para a área de transferência.", "error");
    }
  }

  function scrollChatToBottom(smooth = true) {
    requestAnimationFrame(() => {
      el.chatScroll.scrollTo({
        top: el.chatScroll.scrollHeight,
        behavior: smooth ? "smooth" : "auto",
      });
    });
  }

  /* ------------------------------------------------------------------
   * Renderização completa e limpa de Markdown (títulos, listas, tabelas, código)
   * ------------------------------------------------------------------ */
  function formatInline(escapedText) {
    const inlineCodes = [];
    const withPlaceholders = escapedText.replace(/`([^`\n]+)`/g, (_m, code) => {
      const idx = inlineCodes.push(`<code class="inline-code">${code}</code>`) - 1;
      return `\u0000CODE${idx}\u0000`;
    });

    const formatted = withPlaceholders
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, "$1<em>$2</em>");

    return formatted.replace(/\u0000CODE(\d+)\u0000/g, (_m, idx) => inlineCodes[Number(idx)] || "");
  }

  function splitTableCells(line) {
    const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
    return trimmed.split("|").map((cell) => cell.trim());
  }

  function isTableDivider(line) {
    const trimmed = line.trim();
    if (!trimmed.includes("|") && !trimmed.includes("-")) return false;
    const cells = splitTableCells(trimmed);
    return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
  }

  function renderTable(tableLines) {
    const headers = splitTableCells(tableLines[0]);
    const rows = tableLines.slice(2).map(splitTableCells);
    const thead = `<thead><tr>${headers.map((h) => `<th>${formatInline(h)}</th>`).join("")}</tr></thead>`;
    const tbody = `<tbody>${rows
      .map((cols) => `<tr>${headers.map((_h, idx) => `<td>${formatInline(cols[idx] || "")}</td>`).join("")}</tr>`)
      .join("")}</tbody>`;
    return `<div class="md-table-wrap"><table class="md-table">${thead}${tbody}</table></div>`;
  }

  function renderTextBlocks(rawSegment) {
    const lines = escapeHtml(rawSegment).split(/\r?\n/);
    const out = [];
    let listType = null;
    let listItems = [];

    const flushList = () => {
      if (!listItems.length || !listType) return;
      out.push(`<${listType}>${listItems.map((item) => `<li>${item}</li>`).join("")}</${listType}>`);
      listItems = [];
      listType = null;
    };

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        flushList();
        continue;
      }

      if (trimmed.includes("|") && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
        flushList();
        const tbl = [trimmed, lines[i + 1].trim()];
        i += 2;
        while (i < lines.length && lines[i].trim().includes("|")) {
          tbl.push(lines[i].trim());
          i += 1;
        }
        i -= 1;
        out.push(renderTable(tbl));
        continue;
      }

      const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (heading) {
        flushList();
        const level = heading[1].length;
        out.push(`<h${level}>${formatInline(heading[2])}</h${level}>`);
        continue;
      }

      if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
        flushList();
        out.push("<hr />");
        continue;
      }

      const quote = trimmed.match(/^&gt;\s*(.+)$/);
      if (quote) {
        flushList();
        out.push(`<blockquote>${formatInline(quote[1])}</blockquote>`);
        continue;
      }

      const ulMatch = trimmed.match(/^[-*•]\s+(.+)$/);
      if (ulMatch) {
        if (listType && listType !== "ul") flushList();
        listType = "ul";
        listItems.push(formatInline(ulMatch[1]));
        continue;
      }

      const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
      if (olMatch) {
        if (listType && listType !== "ol") flushList();
        listType = "ol";
        listItems.push(formatInline(olMatch[1]));
        continue;
      }

      flushList();
      out.push(`<p>${formatInline(trimmed)}</p>`);
    }

    flushList();
    return out.join("");
  }

  function renderMarkdown(raw) {
    const text = String(raw ?? "");
    const fenceRegex = /```([a-zA-Z0-9_+#.-]*)\r?\n?([\s\S]*?)```/g;
    let html = "";
    let lastIdx = 0;
    let match;

    while ((match = fenceRegex.exec(text)) !== null) {
      if (match.index > lastIdx) {
        html += renderTextBlocks(text.slice(lastIdx, match.index));
      }
      const lang = escapeHtml(match[1] || "código");
      const code = escapeHtml(match[2].replace(/\r?\n$/, ""));
      html += `
        <div class="code-card">
          <div class="code-card-header">
            <span>${lang}</span>
            <button class="copy-code-btn" type="button">Copiar</button>
          </div>
          <pre><code>${code}</code></pre>
        </div>`;
      lastIdx = fenceRegex.lastIndex;
    }

    if (lastIdx < text.length) {
      html += renderTextBlocks(text.slice(lastIdx));
    }
    return html || `<p>${formatInline(escapeHtml(text))}</p>`;
  }

  /* ------------------------------------------------------------------
   * Fluxo de Mensagens e Cards Estilo Gemini
   * ------------------------------------------------------------------ */
  function appendUserBubble(text, timeLabel, source = "text") {
    el.emptyHero.classList.add("hidden");

    const row = document.createElement("div");
    row.className = "msg-row user";

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.textContent = text;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    meta.textContent = [timeLabel || nowTime(), source === "voice" ? "voz" : ""].filter(Boolean).join(" · ");

    row.appendChild(bubble);
    row.appendChild(meta);
    el.messagesList.appendChild(row);
  }

  function createAssistantProgressCard(requestId, initialLabel = "Pensando...") {
    el.emptyHero.classList.add("hidden");

    const row = document.createElement("div");
    row.className = "msg-row assistant";
    row.dataset.requestId = requestId;

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.innerHTML = `
      <div class="ze-progress">
        <span class="ze-sparkle" aria-hidden="true"></span>
        <span class="ze-progress-label">${escapeHtml(initialLabel)}</span>
      </div>
    `;

    const footer = document.createElement("div");
    footer.className = "assistant-footer hidden";

    row.appendChild(bubble);
    row.appendChild(footer);
    el.messagesList.appendChild(row);

    const record = { row, bubble, footer, rawText: "" };
    turnCards.set(requestId, record);
    scrollChatToBottom(true);
    return record;
  }

  function getOrCreateAssistantCard(requestId) {
    return turnCards.get(requestId) || createAssistantProgressCard(requestId, "Pensando...");
  }

  function populateAssistantCard(card, msg) {
    const status = msg.status || "ok";
    const text = String(msg.text ?? "");
    card.rawText = text;

    if (status === "error") {
      card.bubble.className = "msg-bubble is-error";
      card.bubble.innerHTML = renderMarkdown(text);
      card.footer.innerHTML = `<span class="assistant-footer-meta">${escapeHtml(msg.time || nowTime())} · Erro</span>`;
    } else if (status === "cancelled") {
      card.bubble.className = "msg-bubble is-cancelled";
      card.bubble.textContent = text || "Ação cancelada.";
      card.footer.innerHTML = `<span class="assistant-footer-meta">${escapeHtml(msg.time || nowTime())}</span>`;
    } else {
      card.bubble.className = "msg-bubble";
      card.bubble.innerHTML = renderMarkdown(text);
      const metaParts = [msg.time || nowTime(), msg.model || ""].filter(Boolean).join(" · ");
      card.footer.innerHTML = `
        <span class="assistant-footer-meta">${escapeHtml(metaParts)}</span>
        <button class="copy-reply-btn" type="button">Copiar resposta</button>
      `;
    }
    card.footer.classList.remove("hidden");
  }

  function handleTurnStarted(payload) {
    if (!payload || !payload.request_id) return;
    const reqId = payload.request_id;
    if (cancelledRequests.has(reqId) || turnCards.has(reqId)) return;

    state.activeRequestId = reqId;
    state.busy = true;
    syncActionButtons();

    appendUserBubble(payload.user_text || "", payload.time || nowTime(), payload.source || "voice");
    createAssistantProgressCard(reqId, "Pensando...");
  }

  function handleTurnProgress(payload) {
    if (!payload || !payload.request_id || cancelledRequests.has(payload.request_id)) return;
    const card = getOrCreateAssistantCard(payload.request_id);
    const labelEl = card.bubble.querySelector(".ze-progress-label");
    if (labelEl) {
      labelEl.textContent = payload.label || "Pensando...";
    }
    scrollChatToBottom(true);
  }

  function handleTurnResponse(payload) {
    if (!payload || !payload.request_id || cancelledRequests.has(payload.request_id)) return;
    const card = getOrCreateAssistantCard(payload.request_id);
    populateAssistantCard(card, {
      text: payload.text,
      time: payload.time || nowTime(),
      model: payload.model || "",
      status: "ok",
    });

    if (state.activeRequestId === payload.request_id) {
      state.activeRequestId = null;
    }
    syncActionButtons();
    scrollChatToBottom(true);
  }

  function handleTurnError(payload) {
    if (!payload || !payload.request_id || cancelledRequests.has(payload.request_id)) return;
    const card = getOrCreateAssistantCard(payload.request_id);
    populateAssistantCard(card, {
      text: payload.error || "Ocorreu um erro inesperado ao processar a solicitação.",
      time: payload.time || nowTime(),
      status: "error",
    });

    if (state.activeRequestId === payload.request_id) {
      state.activeRequestId = null;
      state.busy = false;
    }
    syncActionButtons();
    scrollChatToBottom(true);
  }

  function handleTurnCancelled(payload) {
    const reqId = (payload && payload.request_id) || state.activeRequestId;
    if (!reqId) return;
    cancelledRequests.add(reqId);

    const card = turnCards.get(reqId);
    if (card) {
      populateAssistantCard(card, {
        text: (payload && payload.text) || "Ação cancelada.",
        time: (payload && payload.time) || nowTime(),
        status: "cancelled",
      });
    }

    if (state.activeRequestId === reqId) {
      state.activeRequestId = null;
    }
    state.busy = false;
    syncActionButtons();
    scrollChatToBottom(true);
  }

  function clearChatUI() {
    turnCards.clear();
    el.messagesList.innerHTML = "";
    el.emptyHero.classList.remove("hidden");
  }

  function restoreConversationMessages(messages) {
    clearChatUI();
    if (!Array.isArray(messages) || !messages.length) return;

    messages.forEach((msg, idx) => {
      if (msg.role === "user") {
        appendUserBubble(msg.text || "", msg.time || "", msg.source || "text");
      } else if (msg.role === "assistant") {
        const reqId = msg.request_id || `restored-${idx}`;
        const card = createAssistantProgressCard(reqId, "");
        populateAssistantCard(card, msg);
      }
    });
    scrollChatToBottom(false);
  }

  /* ------------------------------------------------------------------
   * Sessão atual (histórico temporário em memória na sidebar)
   * ------------------------------------------------------------------ */
  function renderSessionList(payload) {
    if (!payload) return;
    if (Array.isArray(payload.sessions)) {
      state.sessions = payload.sessions;
    }
    if ("active_id" in payload) {
      state.activeSessionId = payload.active_id;
    }

    el.sessionList.innerHTML = "";
    if (!state.sessions.length) {
      const empty = document.createElement("div");
      empty.className = "session-empty";
      empty.textContent = "Nenhuma conversa ainda";
      el.sessionList.appendChild(empty);
      return;
    }

    for (const conv of state.sessions) {
      const item = document.createElement("div");
      item.className = `session-item${conv.id === state.activeSessionId ? " active" : ""}`;
      item.setAttribute("role", "listitem");
      item.dataset.sessionId = conv.id;
      item.title = conv.title;

      const titleSpan = document.createElement("span");
      titleSpan.className = "session-item-title";
      titleSpan.textContent = conv.title;

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "session-delete-btn";
      delBtn.dataset.deleteSessionId = conv.id;
      delBtn.title = "Descartar conversa";
      delBtn.setAttribute("aria-label", `Descartar conversa ${conv.title}`);
      delBtn.textContent = "✕";

      item.appendChild(titleSpan);
      item.appendChild(delBtn);
      el.sessionList.appendChild(item);
    }
  }

  async function handleSelectConversation(sessionId) {
    const bridge = api();
    if (!bridge || !sessionId) return;
    try {
      const res = await bridge.select_conversation(sessionId);
      if (!res || !res.ok) {
        showToast((res && res.error) || "Não foi possível abrir a conversa.", "error");
        return;
      }
      renderSessionList(res);
      if (!res.unchanged && res.conversation) {
        restoreConversationMessages(res.conversation.messages);
      }
      switchView("chat");
      el.chatInput.focus();
    } catch (err) {
      showToast(`Erro ao trocar de conversa: ${err && err.message ? err.message : String(err)}`, "error");
    }
  }

  async function handleDeleteConversation(sessionId) {
    const bridge = api();
    if (!bridge || !sessionId) return;
    try {
      const res = await bridge.delete_conversation(sessionId);
      if (!res || !res.ok) {
        showToast((res && res.error) || "Não foi possível descartar a conversa.", "error");
        return;
      }
      renderSessionList(res);
    } catch (err) {
      showToast(`Erro ao descartar conversa: ${err && err.message ? err.message : String(err)}`, "error");
    }
  }

  /* ------------------------------------------------------------------
   * Modo Faz Tudo (Header + Sidebar sincronizados)
   * ------------------------------------------------------------------ */
  function applyMcpStatus(mcp) {
    if (!mcp) return;
    const pending = Boolean(mcp.pending);
    const transition = mcp.transition || "idle";
    const active = Boolean(mcp.full_control_mode);
    const toolCount = Number(mcp.tool_count || 0);

    state.mcpPending = pending;
    state.fullControl = active;

    const controls = [el.btnFullControl, el.btnSidebarFullControl];
    controls.forEach((btn) => {
      btn.disabled = pending;
      btn.setAttribute("aria-busy", String(pending));
      btn.classList.toggle("is-pending", pending);
      btn.classList.toggle("is-on", !pending && active);
      btn.classList.toggle("is-off", !pending && !active);
    });

    el.mcpHeaderSpinner.classList.toggle("hidden", !pending);
    el.mcpFooterSpinner.classList.toggle("hidden", !pending);
    el.mcpHeaderDot.classList.toggle("hidden", pending);
    el.mcpFooterDot.classList.toggle("hidden", pending);

    if (pending) {
      const pendingLabel = transition === "disconnecting" ? "Desconectando..." : "Conectando...";
      el.mcpHeaderLabel.textContent = pendingLabel;
      el.mcpHeaderBadge.classList.add("hidden");
      el.mcpFooterTag.textContent = "...";
      el.mcpFooterMeta.textContent = pendingLabel;
      return;
    }

    el.mcpHeaderLabel.textContent = "Modo Faz Tudo";
    el.mcpHeaderBadge.classList.remove("hidden");

    if (active) {
      const toolsText = `${toolCount} ${toolCount === 1 ? "tool" : "tools"}`;
      el.mcpHeaderBadge.textContent = "ON";
      el.mcpFooterTag.textContent = "ON";
      el.mcpFooterMeta.textContent = `Ativo · ${toolsText}`;
    } else {
      el.mcpHeaderBadge.textContent = "OFF";
      el.mcpFooterTag.textContent = "OFF";
      el.mcpFooterMeta.textContent = "Desativado";
    }
  }

  async function handleToggleFullControl() {
    if (state.mcpPending) return;
    const bridge = api();
    if (!bridge) return;

    applyMcpStatus({
      full_control_mode: state.fullControl,
      pending: true,
      transition: state.fullControl ? "disconnecting" : "connecting",
    });

    const res = await bridge.toggle_full_control();
    if (res && !res.ok && !res.pending && res.error) {
      showToast(res.error, "error");
    }
  }

  /* ------------------------------------------------------------------
   * Ditado por Voz com Barrinhas de Áudio ao Vivo (~15 FPS -> 60 FPS suave)
   * ------------------------------------------------------------------ */
  function formatDuration(totalSeconds) {
    const mins = Math.floor(totalSeconds / 60);
    const secs = totalSeconds % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function stopVoiceVisualizer() {
    if (voiceAnim.rafId) {
      cancelAnimationFrame(voiceAnim.rafId);
      voiceAnim.rafId = 0;
    }
    if (voiceAnim.timerId) {
      clearInterval(voiceAnim.timerId);
      voiceAnim.timerId = 0;
    }
    voiceAnim.targetLevel = 0;
    voiceAnim.smoothLevel = 0;
    el.voiceBarItems.forEach((bar) => {
      bar.style.height = "4px";
    });
  }

  function renderVoiceBarsFrame() {
    if (state.dictationState !== "recording") return;

    const attack = voiceAnim.targetLevel > voiceAnim.smoothLevel ? 0.34 : 0.16;
    voiceAnim.smoothLevel += (voiceAnim.targetLevel - voiceAnim.smoothLevel) * attack;
    voiceAnim.phase += 0.24;

    el.voiceBarItems.forEach((bar, idx) => {
      const weight = BAR_WEIGHTS[idx] || 0.5;
      const wave = voiceAnim.smoothLevel > 0.03 ? Math.sin(voiceAnim.phase + idx * 0.72) * 0.16 : 0;
      const norm = Math.max(0, Math.min(1, voiceAnim.smoothLevel * weight + wave * voiceAnim.smoothLevel));
      const heightPx = Math.round(4 + norm * 22);
      bar.style.height = `${heightPx}px`;
    });

    voiceAnim.rafId = requestAnimationFrame(renderVoiceBarsFrame);
  }

  function startVoiceVisualizer() {
    stopVoiceVisualizer();
    voiceAnim.startedAt = Date.now();
    el.voiceTimer.textContent = "00:00";

    voiceAnim.timerId = setInterval(() => {
      const elapsedSec = Math.max(0, Math.floor((Date.now() - voiceAnim.startedAt) / 1000));
      el.voiceTimer.textContent = formatDuration(elapsedSec);
    }, 250);

    voiceAnim.rafId = requestAnimationFrame(renderVoiceBarsFrame);
  }

  function applyDictationState(payload) {
    const nextState = (payload && payload.state) || "idle";
    state.dictationState = nextState;

    const isVisible = nextState === "recording" || nextState === "transcribing";
    const isTranscribing = nextState === "transcribing";

    el.composerBox.classList.toggle("is-dictating", isVisible);
    el.voiceDictationBar.classList.toggle("hidden", !isVisible);
    el.chatInput.classList.toggle("hidden", isVisible);

    el.voiceRecDot.classList.toggle("hidden", isTranscribing);
    el.voiceBars.classList.toggle("hidden", isTranscribing);
    el.voiceTimer.classList.toggle("hidden", isTranscribing);
    el.voiceTranscribeSpinner.classList.toggle("hidden", !isTranscribing);
    el.voiceStatusLabel.classList.toggle("hidden", !isTranscribing);

    el.btnStopDictation.disabled = isTranscribing;
    el.btnCancelDictation.disabled = isTranscribing;
    el.btnMicOnce.classList.toggle("recording", nextState === "recording");
    el.micBtnLabel.textContent = nextState === "recording" ? "Ouvindo…" : "Falar";

    if (nextState === "recording") {
      startVoiceVisualizer();
    } else {
      stopVoiceVisualizer();
      if (nextState === "idle") {
        el.chatInput.focus();
      }
    }
    syncActionButtons();
  }

  async function handleStartDictation() {
    if (state.dictationState === "recording") {
      await handleFinishDictation();
      return;
    }
    if (state.busy || state.dictationState === "transcribing") return;
    const bridge = api();
    if (!bridge) return;
    switchView("chat");
    const res = await bridge.start_voice_dictation();
    if (res && !res.ok && res.error) {
      showToast(res.error, "error");
    }
  }

  async function handleFinishDictation() {
    if (state.dictationState !== "recording") return;
    applyDictationState({ state: "transcribing" });
    const bridge = api();
    if (bridge) {
      await bridge.finish_voice_dictation();
    }
  }

  async function handleCancelDictation() {
    if (state.dictationState === "idle") return;
    applyDictationState({ state: "idle" });
    const bridge = api();
    if (bridge) {
      await bridge.cancel_voice_dictation();
    }
  }

  /* ------------------------------------------------------------------
   * Status Geral + Botão Global ■ Parar (e atalho Esc)
   * ------------------------------------------------------------------ */
  function isActionCancelable() {
    if (state.dictationState !== "idle") return false;
    return (
      state.busy ||
      Boolean(state.activeRequestId) ||
      state.statusKey === "thinking" ||
      state.statusKey === "speaking"
    );
  }

  function syncActionButtons() {
    const cancelable = isActionCancelable();
    const hasText = el.chatInput.value.trim().length > 0;

    el.btnSend.classList.toggle("is-stop", cancelable);
    el.sendIcon.classList.toggle("hidden", cancelable);
    el.stopBtnContent.classList.toggle("hidden", !cancelable);

    if (cancelable) {
      el.btnSend.disabled = false;
      el.btnSend.title = "Cancelar ação (Esc)";
    } else {
      el.btnSend.disabled = !hasText || state.dictationState !== "idle";
      el.btnSend.title = "Enviar mensagem (Enter)";
    }

    el.btnMicOnce.disabled = cancelable || state.dictationState === "transcribing";
  }

  async function cancelActiveAction() {
    const activeId = state.activeRequestId;
    if (activeId) {
      handleTurnCancelled({ request_id: activeId, text: "Ação cancelada.", time: nowTime() });
    }
    applyStatus({
      status: state.wakeActive ? "listening" : "ready",
      busy: false,
      wake_active: state.wakeActive,
    });

    const bridge = api();
    if (bridge) {
      await bridge.cancel_current_action();
    }
  }

  function applyStatus(payload) {
    if (!payload) return;
    const statusKey = STATUS_LABELS[payload.status] ? payload.status : "ready";
    state.statusKey = statusKey;
    state.busy = Boolean(payload.busy);
    if (typeof payload.wake_active === "boolean") {
      state.wakeActive = payload.wake_active;
    }

    el.liveStatusBadge.dataset.state = statusKey;
    el.liveStatusText.textContent = STATUS_LABELS[statusKey];
    el.btnWakeToggle.classList.toggle("active", state.wakeActive);
    syncActionButtons();
  }

  /* ------------------------------------------------------------------
   * Seletor de Modelos, Navegação, Envio e Confirmação
   * ------------------------------------------------------------------ */
  function renderModelPicker(activeModel, modelsList) {
    state.activeModel = activeModel || state.activeModel;
    state.models = Array.isArray(modelsList) ? modelsList : state.models;

    if (state.activeModel) {
      el.activeModelLabel.textContent = state.activeModel.model || "Selecionar IA";
      el.activeModelDot.classList.toggle("ready", Boolean(state.activeModel.configured));
    }

    const grouped = new Map();
    for (const item of state.models) {
      if (!grouped.has(item.provider)) {
        grouped.set(item.provider, {
          label: item.provider_label,
          configured: item.configured,
          items: [],
        });
      }
      grouped.get(item.provider).items.push(item);
    }

    el.modelGroups.innerHTML = "";
    for (const [providerId, group] of grouped.entries()) {
      const section = document.createElement("div");
      section.className = "provider-group";

      const head = document.createElement("div");
      head.className = "provider-group-title";
      head.innerHTML = `
        <span>${escapeHtml(group.label)}</span>
        <span class="provider-badge">${group.configured ? "API pronta" : "Sem chave"}</span>
      `;
      section.appendChild(head);

      for (const item of group.items) {
        const isCurrent =
          state.activeModel &&
          state.activeModel.provider === providerId &&
          state.activeModel.model === item.model;

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "model-option";
        btn.disabled = !item.configured;
        btn.innerHTML = `
          <span class="model-option-left">
            <span class="provider-dot ${item.configured ? "ready" : ""}"></span>
            <span class="model-option-name">${escapeHtml(item.model)}</span>
          </span>
          <span class="model-check">${isCurrent ? "✓" : ""}</span>
        `;
        btn.addEventListener("click", async () => {
          closeModelPopover();
          const bridge = api();
          if (!bridge) return;
          const res = await bridge.select_model(providerId, item.model);
          if (!res || !res.ok) {
            showToast((res && res.error) || "Não foi possível trocar o modelo.", "error");
          }
        });
        section.appendChild(btn);
      }
      el.modelGroups.appendChild(section);
    }
  }

  function applyWindowState(payload) {
    if (!payload || typeof payload.always_on_top !== "boolean") return;
    state.alwaysOnTop = payload.always_on_top;
    el.btnPinTop.classList.toggle("active", state.alwaysOnTop);
    el.btnPinTop.setAttribute("aria-pressed", String(state.alwaysOnTop));
    el.btnPinTop.title = "Mantém a janela do Zé por cima de outros apps";
  }

  function switchView(viewName) {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view-pane").forEach((pane) => {
      pane.classList.toggle("active", pane.id === `view-${viewName}`);
    });
    viewListeners.forEach((fn) => fn(viewName));
  }

  function onViewChange(fn) {
    viewListeners.add(fn);
  }

  function onEvent(type, fn) {
    if (!eventListeners.has(type)) {
      eventListeners.set(type, new Set());
    }
    eventListeners.get(type).add(fn);
  }

  function setSidebarCollapsed(collapsed) {
    el.sidebar.classList.toggle("collapsed", collapsed);
    el.btnExpandSidebar.classList.toggle("hidden", !collapsed);
  }

  function closeModelPopover() {
    el.modelPopover.classList.add("hidden");
    el.btnModelTrigger.setAttribute("aria-expanded", "false");
  }

  function autoResizeInput() {
    el.chatInput.style.height = "auto";
    el.chatInput.style.height = `${Math.min(el.chatInput.scrollHeight, 156)}px`;
    syncActionButtons();
  }

  async function sendCurrentInput(overrideText) {
    const text = (typeof overrideText === "string" ? overrideText : el.chatInput.value).trim();
    if (!text || isActionCancelable() || state.dictationState !== "idle") return;
    const bridge = api();
    if (!bridge) {
      showToast("Ponte nativa do Zé indisponível.", "error");
      return;
    }

    if (typeof overrideText !== "string") {
      el.chatInput.value = "";
      autoResizeInput();
    }

    switchView("chat");
    clientReqCounter += 1;
    const requestId = `ui-${Date.now()}-${clientReqCounter}`;

    state.activeRequestId = requestId;
    state.busy = true;
    syncActionButtons();

    appendUserBubble(text, nowTime(), "text");
    createAssistantProgressCard(requestId, "Pensando...");

    try {
      const res = await bridge.send_message(text, requestId);
      if (!res || !res.ok) {
        handleTurnError({
          request_id: requestId,
          error: (res && res.error) || "Não foi possível enviar a mensagem ao assistente.",
          time: nowTime(),
        });
      }
    } catch (err) {
      handleTurnError({
        request_id: requestId,
        error: `Falha na comunicação com o backend: ${err && err.message ? err.message : String(err)}`,
        time: nowTime(),
      });
    }
  }

  function openConfirmModal(req) {
    state.pendingConfirmId = req.id;
    el.confirmSummary.textContent = req.summary || "Deseja autorizar esta operação?";
    el.confirmModal.classList.remove("hidden");
  }

  function closeConfirmModal() {
    state.pendingConfirmId = null;
    el.confirmModal.classList.add("hidden");
  }

  async function answerConfirmation(approved) {
    const reqId = state.pendingConfirmId;
    closeConfirmModal();
    const bridge = api();
    if (bridge && reqId) {
      await bridge.resolve_confirmation(reqId, approved);
    }
  }

  /* ------------------------------------------------------------------
   * Dispatcher Único Python -> Frontend (`window.__zeEvent`)
   * ------------------------------------------------------------------ */
  const EVENT_HANDLERS = {
    status: applyStatus,
    chat_turn_started: handleTurnStarted,
    chat_progress: handleTurnProgress,
    chat_response: handleTurnResponse,
    chat_error: handleTurnError,
    chat_cancelled: handleTurnCancelled,
    mcp: applyMcpStatus,
    models: (payload) => renderModelPicker(payload.active_model, payload.models),
    window: applyWindowState,
    sessions: renderSessionList,
    conversation_cleared: clearChatUI,
    confirm_request: openConfirmModal,
    confirm_cancelled: closeConfirmModal,
    voice_dictation: applyDictationState,
    voice_level: (payload) => {
      if (state.dictationState === "recording" && payload && typeof payload.level === "number") {
        voiceAnim.targetLevel = Math.max(0, Math.min(1, payload.level));
      }
    },
    toast: (payload) => {
      if (payload) showToast(payload.message, payload.level || "info");
    },
  };

  window.__zeEvent = (event, payload) => {
    if (!event) return;
    const handler = EVENT_HANDLERS[event];
    if (handler) {
      handler(payload || {});
    }
    const subs = eventListeners.get(event);
    if (subs) {
      subs.forEach((fn) => fn(payload || {}));
    }
  };

  window.ZeUI = {
    api,
    showToast,
    escapeHtml,
    clearChatUI,
    switchView,
    onViewChange,
    onEvent,
  };

  /* ------------------------------------------------------------------
   * Bindings de DOM e Atalhos Globais
   * ------------------------------------------------------------------ */
  function bindEvents() {
    el.btnCollapseSidebar.addEventListener("click", () => setSidebarCollapsed(true));
    el.btnExpandSidebar.addEventListener("click", () => setSidebarCollapsed(false));

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    el.btnNewChat.addEventListener("click", async () => {
      const bridge = api();
      if (!bridge) return;
      try {
        const res = await bridge.start_new_conversation();
        if (!res || !res.ok) {
          showToast((res && res.error) || "Não foi possível iniciar nova conversa.", "error");
          return;
        }
        renderSessionList(res);
        switchView("chat");
        el.chatInput.focus();
      } catch (err) {
        showToast(`Erro ao iniciar nova conversa: ${err && err.message ? err.message : String(err)}`, "error");
      }
    });

    el.sessionList.addEventListener("click", (ev) => {
      const delBtn = ev.target.closest("[data-delete-session-id]");
      if (delBtn) {
        ev.stopPropagation();
        handleDeleteConversation(delBtn.dataset.deleteSessionId);
        return;
      }
      const item = ev.target.closest(".session-item");
      if (item && item.dataset.sessionId) {
        handleSelectConversation(item.dataset.sessionId);
      }
    });

    el.btnModelTrigger.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const willOpen = el.modelPopover.classList.contains("hidden");
      el.modelPopover.classList.toggle("hidden", !willOpen);
      el.btnModelTrigger.setAttribute("aria-expanded", String(willOpen));
    });

    document.addEventListener("click", (ev) => {
      if (!el.modelPicker.contains(ev.target)) {
        closeModelPopover();
      }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape") return;
      if (!el.confirmModal.classList.contains("hidden")) {
        ev.preventDefault();
        answerConfirmation(false);
      } else if (!el.modelPopover.classList.contains("hidden")) {
        ev.preventDefault();
        closeModelPopover();
      } else if (state.dictationState === "recording") {
        ev.preventDefault();
        handleCancelDictation();
      } else if (isActionCancelable()) {
        ev.preventDefault();
        cancelActiveAction();
      }
    });

    el.btnPinTop.addEventListener("click", async () => {
      const bridge = api();
      if (!bridge || el.btnPinTop.disabled) return;
      el.btnPinTop.disabled = true;
      try {
        const res = await bridge.toggle_always_on_top();
        if (res && typeof res.always_on_top === "boolean") {
          applyWindowState(res);
        }
        if (!res || !res.ok) {
          showToast((res && res.error) || "Não foi possível alterar 'Fixar no topo'.", "error");
        }
      } catch (err) {
        showToast(`Erro ao alterar 'Fixar no topo': ${err && err.message ? err.message : String(err)}`, "error");
      } finally {
        el.btnPinTop.disabled = false;
      }
    });

    el.btnFullControl.addEventListener("click", handleToggleFullControl);
    el.btnSidebarFullControl.addEventListener("click", handleToggleFullControl);

    document.querySelectorAll(".action-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const prompt = chip.dataset.prompt || "";
        if (prompt) sendCurrentInput(prompt);
      });
    });

    el.messagesList.addEventListener("click", (ev) => {
      const codeBtn = ev.target.closest(".copy-code-btn");
      if (codeBtn) {
        const card = codeBtn.closest(".code-card");
        const codeEl = card ? card.querySelector("pre code") : null;
        if (codeEl) {
          copyWithButtonFeedback(codeEl.textContent || "", codeBtn, "Copiar");
        }
        return;
      }

      const replyBtn = ev.target.closest(".copy-reply-btn");
      if (replyBtn) {
        const row = replyBtn.closest(".msg-row.assistant");
        const reqId = row ? row.dataset.requestId : "";
        const record = reqId ? turnCards.get(reqId) : null;
        const textToCopy = record ? record.rawText : (row ? row.querySelector(".msg-bubble")?.innerText : "");
        copyWithButtonFeedback(textToCopy || "", replyBtn, "Copiar resposta", "Copiado!");
      }
    });

    el.chatInput.addEventListener("input", autoResizeInput);
    el.chatInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        if (!isActionCancelable()) {
          sendCurrentInput();
        }
      }
    });

    el.btnSend.addEventListener("click", () => {
      if (isActionCancelable()) {
        cancelActiveAction();
      } else {
        sendCurrentInput();
      }
    });

    el.btnMicOnce.addEventListener("click", handleStartDictation);
    el.btnStopDictation.addEventListener("click", handleFinishDictation);
    el.btnCancelDictation.addEventListener("click", handleCancelDictation);

    el.btnWakeToggle.addEventListener("click", async () => {
      const bridge = api();
      if (!bridge) return;
      const res = await bridge.toggle_wake_listening();
      if (res && res.ok) {
        state.wakeActive = Boolean(res.wake_active);
        el.btnWakeToggle.classList.toggle("active", state.wakeActive);
      }
    });

    el.btnConfirmCancel.addEventListener("click", () => answerConfirmation(false));
    el.btnConfirmApprove.addEventListener("click", () => answerConfirmation(true));
  }

  async function bootstrap() {
    const bridge = api();
    if (!bridge) return;
    const snap = await bridge.get_initial_state();
    if (!snap) return;

    applyWindowState(snap);
    renderModelPicker(snap.active_model, snap.models);
    applyMcpStatus(snap.mcp);
    renderSessionList({
      sessions: snap.sessions || [],
      active_id: snap.active_session_id ?? null,
    });
    if (Array.isArray(snap.active_messages) && snap.active_messages.length) {
      restoreConversationMessages(snap.active_messages);
    }
    applyStatus({
      status: snap.status,
      busy: snap.busy,
      wake_active: snap.wake_active,
    });
  }

  bindEvents();
  if (window.pywebview && window.pywebview.api) {
    bootstrap();
  } else {
    window.addEventListener("pywebviewready", bootstrap, { once: true });
  }
})();
