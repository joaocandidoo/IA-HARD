"use strict";

(() => {
  const ui = window.ZeUI;
  if (!ui) return;

  const { api, showToast, escapeHtml, clearChatUI, onViewChange, onEvent } = ui;

  /* ------------------------------------------------------------------
   * Componentes reutilizáveis (cards, inputs, toggles, badges)
   * ------------------------------------------------------------------ */
  function createEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function createButton(label, variant = "secondary", onClick) {
    const btn = createEl("button", `btn btn-${variant}`, label);
    btn.type = "button";
    if (onClick) btn.addEventListener("click", onClick);
    return btn;
  }

  function createBadge(text, variant = "neutral") {
    return createEl("span", `status-badge badge-${variant}`, text);
  }

  function setBadge(badgeEl, text, variant) {
    badgeEl.className = `status-badge badge-${variant}`;
    badgeEl.textContent = text;
  }

  function createPageHeader(title, subtitle, actionEl) {
    const header = createEl("div", "page-header");
    const copy = createEl("div", "page-header-copy");
    copy.append(createEl("h1", "page-title", title), createEl("p", "page-subtitle", subtitle));
    header.appendChild(copy);
    if (actionEl) header.appendChild(actionEl);
    return header;
  }

  function createSectionCard({ title, subtitle, actionEl, bodyEl }) {
    const card = createEl("section", "section-card");
    if (title || actionEl) {
      const head = createEl("div", "section-card-head");
      const copy = createEl("div", "section-card-copy");
      if (title) copy.appendChild(createEl("h2", "section-card-title", title));
      if (subtitle) copy.appendChild(createEl("p", "section-card-sub", subtitle));
      head.appendChild(copy);
      if (actionEl) head.appendChild(actionEl);
      card.appendChild(head);
    }
    if (bodyEl) card.appendChild(bodyEl);
    return card;
  }

  function createField({ id, label, placeholder = "", type = "text", value = "", mono = false }) {
    const wrap = createEl("div", "field-group");
    const lbl = createEl("label", "field-label", label);
    lbl.htmlFor = id;
    const input = createEl("input", `text-input${mono ? " mono" : ""}`);
    input.id = id;
    input.type = type;
    input.placeholder = placeholder;
    input.value = value;
    input.autocomplete = "off";
    wrap.append(lbl, input);
    return { wrap, input };
  }

  function createToggleRow({ id, title, description, checked, onChange }) {
    const row = createEl("div", "toggle-row");
    const info = createEl("div", "toggle-copy");
    info.append(createEl("div", "toggle-title", title));
    if (description) info.append(createEl("div", "toggle-desc", description));

    const label = createEl("label", "switch");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = id;
    input.checked = Boolean(checked);
    input.addEventListener("change", () => onChange(input.checked, input));
    label.append(input, createEl("span", "switch-track"));

    row.append(info, label);
    return { row, input };
  }

  /* ==================================================================
   * 1. TELA APPS & PROJETOS
   * ================================================================== */
  const appsState = {
    items: [],
    editingId: null,
    built: false,
    refs: {},
  };

  function buildAppsView() {
    const root = document.getElementById("appsRoot");
    if (!root || appsState.built) return;
    appsState.built = true;

    const addBtn = createButton("+ Adicionar App/Projeto", "primary", () => openAppForm(null));
    const header = createPageHeader(
      "Apps & Projetos",
      "Cadastre pastas, executáveis, URLs ou comandos rápidos integrados em tempo real com o chat e voz do Zé.",
      addBtn
    );

    const formBody = createEl("form", "app-form");
    const fieldsGrid = createEl("div", "form-grid");
    const fName = createField({ id: "appName", label: "Nome *", placeholder: "Ex.: IA-HARD, Candivest, Painel GitHub" });
    const fPath = createField({ id: "appPath", label: "Caminho da pasta ou executável", placeholder: "Ex.: C:\\Users\\...\\Desktop\\IA-HARD", mono: true });
    const fUrl = createField({ id: "appUrl", label: "URL opcional", placeholder: "Ex.: https://github.com/...", mono: true });
    const fCmd = createField({ id: "appCommand", label: "Comando opcional", placeholder: "Ex.: code . ou npm run dev", mono: true });
    fieldsGrid.append(fName.wrap, fPath.wrap, fUrl.wrap, fCmd.wrap);

    const formError = createEl("div", "inline-error hidden");
    const formActions = createEl("div", "form-actions");
    const cancelBtn = createButton("Cancelar", "secondary", closeAppForm);
    const submitBtn = createButton("Salvar", "primary");
    submitBtn.type = "submit";
    formActions.append(cancelBtn, submitBtn);

    formBody.append(fieldsGrid, formError, formActions);
    formBody.addEventListener("submit", submitAppForm);

    const formCard = createSectionCard({
      title: "Novo App / Projeto",
      subtitle: "Informe o nome e ao menos um destino (caminho, URL ou comando).",
      bodyEl: formBody,
    });
    formCard.classList.add("hidden");

    const listHost = createEl("div", "cards-grid");

    root.append(header, formCard, listHost);
    appsState.refs = {
      formCard,
      formTitle: formCard.querySelector(".section-card-title"),
      fName: fName.input,
      fPath: fPath.input,
      fUrl: fUrl.input,
      fCmd: fCmd.input,
      formError,
      submitBtn,
      listHost,
    };
  }

  function openAppForm(item) {
    const r = appsState.refs;
    appsState.editingId = item ? item.id : null;
    r.formTitle.textContent = item ? `Editar "${item.name}"` : "Novo App / Projeto";
    r.submitBtn.textContent = item ? "Salvar alterações" : "Adicionar";
    r.fName.value = item ? item.name : "";
    r.fPath.value = item ? item.path : "";
    r.fUrl.value = item ? item.url : "";
    r.fCmd.value = item ? item.command : "";
    r.formError.classList.add("hidden");
    r.formCard.classList.remove("hidden");
    r.fName.focus();
  }

  function closeAppForm() {
    appsState.editingId = null;
    appsState.refs.formCard.classList.add("hidden");
    appsState.refs.formError.classList.add("hidden");
  }

  async function submitAppForm(ev) {
    ev.preventDefault();
    const r = appsState.refs;
    const payload = {
      id: appsState.editingId || "",
      name: r.fName.value.trim(),
      path: r.fPath.value.trim(),
      url: r.fUrl.value.trim(),
      command: r.fCmd.value.trim(),
    };

    if (!payload.name) {
      showInlineError(r.formError, "Informe um nome para o app ou projeto.");
      r.fName.focus();
      return;
    }
    if (!payload.path && !payload.url && !payload.command) {
      showInlineError(r.formError, "Preencha ao menos um caminho, URL ou comando.");
      r.fPath.focus();
      return;
    }
    if (payload.url && !/^https?:\/\//i.test(payload.url)) {
      showInlineError(r.formError, "A URL deve começar com http:// ou https://.");
      r.fUrl.focus();
      return;
    }

    const bridge = api();
    if (!bridge) return;
    r.submitBtn.disabled = true;
    try {
      const res = await bridge.save_app_project(payload);
      if (!res || !res.ok) {
        showInlineError(r.formError, (res && res.error) || "Falha ao salvar.");
        return;
      }
      appsState.items = res.items || [];
      const wasEdit = Boolean(appsState.editingId);
      closeAppForm();
      renderAppsList();
      showToast(wasEdit ? `Atualizado: ${payload.name}` : `Adicionado: ${payload.name}`);
    } finally {
      r.submitBtn.disabled = false;
    }
  }

  function showInlineError(elNode, message) {
    elNode.textContent = message;
    elNode.classList.remove("hidden");
  }

  function renderAppsList() {
    const host = appsState.refs.listHost;
    if (!host) return;
    host.innerHTML = "";

    if (!appsState.items.length) {
      const empty = createEl("div", "empty-state-card");
      empty.append(
        createEl("div", "empty-state-title", "Nenhum app ou projeto cadastrado"),
        createEl(
          "p",
          "empty-state-desc",
          'Adicione suas pastas de trabalho, apps ou links favoritos para abrir com 1 clique ou pedir "Ei Zé, abre o projeto...".'
        ),
        createButton("+ Adicionar primeiro item", "primary", () => openAppForm(null))
      );
      host.appendChild(empty);
      return;
    }

    for (const item of appsState.items) {
      const card = createEl("article", "item-card");
      const top = createEl("div", "item-card-top");
      top.appendChild(createEl("h3", "item-card-title", item.name));

      const meta = createEl("div", "item-meta-list");
      const rows = [
        ["Caminho", item.path],
        ["URL", item.url],
        ["Comando", item.command],
      ].filter(([, val]) => Boolean(val));

      for (const [label, val] of rows) {
        const line = createEl("div", "item-meta-row");
        line.append(
          createEl("span", "item-meta-key", label),
          createEl("span", "item-meta-val", val)
        );
        line.title = val;
        meta.appendChild(line);
      }

      const actions = createEl("div", "item-card-actions");
      const openBtn = createButton("Abrir", "primary", async () => {
        const bridge = api();
        if (!bridge) return;
        const res = await bridge.open_app_project(item.id);
        if (res && res.ok) {
          showToast(`Abrindo ${item.name}…`);
        } else {
          showToast((res && res.error) || `Não foi possível abrir ${item.name}.`, "error");
        }
      });
      const editBtn = createButton("Editar", "secondary", () => openAppForm(item));
      const delBtn = createButton("Remover", "danger", async () => {
        const bridge = api();
        if (!bridge) return;
        const res = await bridge.delete_app_project(item.id);
        if (res && res.ok) {
          appsState.items = res.items || [];
          if (appsState.editingId === item.id) closeAppForm();
          renderAppsList();
          showToast(`Removido: ${item.name}`);
        } else {
          showToast((res && res.error) || "Falha ao remover.", "error");
        }
      });

      actions.append(openBtn, editBtn, delBtn);
      card.append(top, meta, actions);
      host.appendChild(card);
    }
  }

  async function loadApps() {
    buildAppsView();
    const bridge = api();
    if (!bridge) return;
    const res = await bridge.list_apps_projects();
    if (res && res.ok) {
      appsState.items = res.items || [];
      renderAppsList();
    }
  }

  /* ==================================================================
   * 2. TELA MCP & FERRAMENTAS
   * ================================================================== */
  const mcpState = {
    built: false,
    reconnecting: false,
    refs: {},
  };

  function buildMcpView() {
    const root = document.getElementById("mcpRoot");
    if (!root || mcpState.built) return;
    mcpState.built = true;

    const reconnectBtn = createButton("Reconectar agora", "primary", handleMcpReconnect);
    const header = createPageHeader(
      "MCP & Ferramentas",
      "Gerencie servidores externos, inspecione ferramentas descobertas e edite data/mcp_servers.json.",
      reconnectBtn
    );

    const statusBadge = createBadge("Desconectado", "neutral");
    const autoToggle = createToggleRow({
      id: "toggleMcpAutoConnect",
      title: "Conectar MCP automaticamente ao abrir",
      description: "Inicia o Modo Faz Tudo e conecta os servidores configurados ao abrir o Zé IA.",
      checked: false,
      onChange: async (checked, input) => {
        const bridge = api();
        if (!bridge) return;
        const res = await bridge.set_mcp_auto_connect(checked);
        if (res && res.ok) {
          showToast(checked ? "Auto-conexão MCP ativada." : "Auto-conexão MCP desativada.");
        } else {
          input.checked = !checked;
          showToast("Não foi possível salvar a preferência MCP.", "error");
        }
      },
    });
    const controlCard = createSectionCard({
      title: "Conexão da ponte MCP",
      subtitle: "Ative ou reconecte servidores stdio/SSE configurados localmente.",
      actionEl: statusBadge,
      bodyEl: autoToggle.row,
    });

    const serversGrid = createEl("div", "cards-grid");
    const serversSection = createSectionCard({
      title: "Servidores e ferramentas descobertas",
      subtitle: "Ferramentas MCP disponíveis para o Zé quando o Modo Faz Tudo está ativo.",
      bodyEl: serversGrid,
    });

    const jsonBadge = createBadge("JSON válido", "ready");
    const editorWrap = createEl("div", "json-editor-wrap");
    const jsonArea = createEl("textarea", "json-editor");
    jsonArea.id = "mcpJsonEditor";
    jsonArea.spellcheck = false;
    jsonArea.rows = 12;

    const jsonError = createEl("div", "inline-error hidden");
    const editorActions = createEl("div", "form-actions");
    const formatBtn = createButton("Formatar JSON", "secondary", formatMcpJson);
    const saveJsonBtn = createButton("Salvar JSON", "primary", saveMcpJson);
    editorActions.append(formatBtn, saveJsonBtn);
    editorWrap.append(jsonArea, jsonError, editorActions);

    jsonArea.addEventListener("input", () => validateMcpJson(false));

    const editorCard = createSectionCard({
      title: "Editor data/mcp_servers.json",
      subtitle: "Validação de sintaxe em tempo real antes de gravar no disco.",
      actionEl: jsonBadge,
      bodyEl: editorWrap,
    });

    root.append(header, controlCard, serversSection, editorCard);
    mcpState.refs = {
      reconnectBtn,
      statusBadge,
      autoToggleInput: autoToggle.input,
      serversGrid,
      editorSub: editorCard.querySelector(".section-card-sub"),
      jsonBadge,
      jsonArea,
      jsonError,
      saveJsonBtn,
    };
  }

  function validateMcpJson(showEmptyError) {
    const r = mcpState.refs;
    const raw = r.jsonArea.value.trim();
    if (!raw) {
      setBadge(r.jsonBadge, "Vazio", "error");
      if (showEmptyError) showInlineError(r.jsonError, "O JSON não pode estar vazio.");
      r.saveJsonBtn.disabled = true;
      return null;
    }
    try {
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || typeof parsed.mcpServers !== "object" || Array.isArray(parsed.mcpServers)) {
        setBadge(r.jsonBadge, "Estrutura inválida", "error");
        showInlineError(r.jsonError, 'A raiz precisa ser um objeto JSON contendo a chave "mcpServers".');
        r.saveJsonBtn.disabled = true;
        return null;
      }
      setBadge(r.jsonBadge, "JSON válido", "ready");
      r.jsonError.classList.add("hidden");
      r.saveJsonBtn.disabled = false;
      return parsed;
    } catch (err) {
      setBadge(r.jsonBadge, "Erro de sintaxe", "error");
      showInlineError(r.jsonError, err.message);
      r.saveJsonBtn.disabled = true;
      return null;
    }
  }

  function formatMcpJson() {
    const parsed = validateMcpJson(true);
    if (!parsed) return;
    mcpState.refs.jsonArea.value = JSON.stringify(parsed, null, 2);
    showToast("JSON formatado.");
  }

  async function saveMcpJson() {
    const parsed = validateMcpJson(true);
    if (!parsed) return;
    const bridge = api();
    if (!bridge) return;
    const r = mcpState.refs;
    r.saveJsonBtn.disabled = true;
    try {
      const res = await bridge.save_mcp_config_json(r.jsonArea.value);
      if (!res || !res.ok) {
        showInlineError(r.jsonError, (res && res.error) || "Erro ao salvar JSON.");
        setBadge(r.jsonBadge, "Erro ao salvar", "error");
        return;
      }
      showToast(`mcp_servers.json salvo (${res.count} servidor(es)).`);
      await loadMcpData(false);
    } finally {
      validateMcpJson(false);
    }
  }

  async function handleMcpReconnect() {
    const bridge = api();
    if (!bridge || mcpState.reconnecting) return;
    mcpState.reconnecting = true;
    const btn = mcpState.refs.reconnectBtn;
    btn.disabled = true;
    btn.textContent = "Reconectando…";
    await bridge.reconnect_mcp();
  }

  function renderMcpStatus(status) {
    if (!mcpState.built || !status) return;
    const r = mcpState.refs;

    if (mcpState.reconnecting) {
      mcpState.reconnecting = false;
      r.reconnectBtn.disabled = false;
      r.reconnectBtn.textContent = "Reconectar agora";
    }

    const active = Boolean(status.full_control_mode || status.active);
    const totalTools = Number(status.tool_count || 0);
    setBadge(
      r.statusBadge,
      active ? `Conectado · ${totalTools} ${totalTools === 1 ? "tool" : "tools"}` : "Desconectado",
      active ? "ready" : "neutral"
    );

    r.serversGrid.innerHTML = "";
    const servers = Array.isArray(status.servers) ? status.servers : [];

    if (!servers.length) {
      const empty = createEl("div", "empty-state-card");
      empty.append(
        createEl("div", "empty-state-title", "Nenhum servidor MCP configurado"),
        createEl(
          "p",
          "empty-state-desc",
          'Adicione servidores em "mcpServers" no editor JSON abaixo e clique em "Reconectar agora".'
        )
      );
      r.serversGrid.appendChild(empty);
      return;
    }

    for (const srv of servers) {
      const card = createEl("article", "item-card");
      const top = createEl("div", "item-card-top");
      const badgeLabel =
        srv.status === "connected" ? "Conectado" : srv.status === "error" ? "Erro" : "Desconectado";
      const badgeVariant =
        srv.status === "connected" ? "ready" : srv.status === "error" ? "error" : "neutral";
      top.append(createEl("h3", "item-card-title", srv.name), createBadge(badgeLabel, badgeVariant));
      card.appendChild(top);

      if (srv.error) {
        card.appendChild(createEl("div", "inline-error", srv.error));
      }

      const tools = Array.isArray(srv.tools) ? srv.tools : [];
      if (tools.length) {
        const list = createEl("div", "tool-chips");
        for (const tool of tools) {
          const pill = createEl("span", "tool-pill", tool.name);
          if (tool.description) pill.title = tool.description;
          list.appendChild(pill);
        }
        card.appendChild(list);
      } else {
        const hint = srv.connected
          ? "Servidor conectado sem ferramentas listadas."
          : 'Clique em "Reconectar agora" para descobrir as ferramentas.';
        card.appendChild(createEl("p", "muted-note", hint));
      }

      r.serversGrid.appendChild(card);
    }
  }

  async function loadMcpData(overwriteEditor = true) {
    buildMcpView();
    const bridge = api();
    if (!bridge) return;
    const res = await bridge.get_mcp_panel_data();
    if (!res || !res.ok) return;

    const r = mcpState.refs;
    r.autoToggleInput.checked = Boolean(res.auto_connect);
    if (res.config_path) r.editorSub.textContent = res.config_path;
    if (overwriteEditor) {
      r.jsonArea.value = res.config_json || "";
      validateMcpJson(false);
    }
    renderMcpStatus(res.status);
  }

  /* ==================================================================
   * 3. TELA CONFIGURAÇÕES
   * ================================================================== */
  const settingsState = {
    built: false,
    refs: {},
  };

  function buildSettingsView() {
    const root = document.getElementById("settingsRoot");
    if (!root || settingsState.built) return;
    settingsState.built = true;

    const header = createPageHeader(
      "Configurações",
      "Chaves de API, controles de voz, personalidade do Zé e janela — tudo aplicado em tempo real."
    );

    // Seção 1: Provedores & APIs
    const providersHost = createEl("div", "providers-list");
    const providersCard = createSectionCard({
      title: "Provedores & APIs",
      subtitle: "Salva direto no .env e atualiza o seletor de IA no topo imediatamente.",
      bodyEl: providersHost,
    });

    // Seção 2: Voz & Áudio
    const voiceBody = createEl("div", "toggle-list");
    const wakeToggle = createToggleRow({
      id: "cfgWakeOnStartup",
      title: 'Iniciar escuta "Ei Zé" ao abrir',
      description: "Ativa ou pausa a detecção contínua por voz em tempo real.",
      checked: true,
      onChange: (checked, input) => updateVoicePref("wake_on_startup", checked, input),
    });
    const ttsToggle = createToggleRow({
      id: "cfgTtsEnabled",
      title: "Responder com voz (TTS)",
      description: "Lê em voz alta as respostas do Zé quando acionado por voz.",
      checked: true,
      onChange: (checked, input) => updateVoicePref("tts_enabled", checked, input),
    });
    const muteToggle = createToggleRow({
      id: "cfgMuted",
      title: "Mudo rápido",
      description: "Silencia imediatamente qualquer saída de áudio do Zé.",
      checked: false,
      onChange: (checked, input) => updateVoicePref("muted", checked, input),
    });
    voiceBody.append(wakeToggle.row, ttsToggle.row, muteToggle.row);
    const voiceCard = createSectionCard({
      title: "Voz & Áudio",
      subtitle: "Aplicado na hora no motor de voz e na janela atual.",
      bodyEl: voiceBody,
    });

    // Seção 3: Personalidade & Janela
    const persBody = createEl("div", "settings-stack");
    const instrWrap = createEl("div", "field-group");
    const instrLabel = createEl("label", "field-label", "Instruções personalizadas do Zé");
    instrLabel.htmlFor = "cfgCustomInstructions";
    const instrArea = createEl("textarea", "text-area");
    instrArea.id = "cfgCustomInstructions";
    instrArea.rows = 4;
    instrArea.maxLength = 2000;
    instrArea.placeholder = "Ex.: Prefira respostas ultra-objetivas, sempre cite comandos em PowerShell e me chame pelo nome…";
    const instrActions = createEl("div", "form-actions");
    const saveInstrBtn = createButton("Salvar instruções", "primary", saveCustomInstructions);
    instrActions.appendChild(saveInstrBtn);
    instrWrap.append(instrLabel, instrArea, instrActions);

    const onTopToggle = createToggleRow({
      id: "cfgAlwaysOnTop",
      title: "Sempre no topo",
      description: "Mantém a janela do Zé IA acima dos outros aplicativos.",
      checked: false,
      onChange: async (checked, input) => {
        const bridge = api();
        if (!bridge) return;
        const res = await bridge.set_always_on_top(checked);
        if (res && res.ok) {
          showToast(checked ? "Janela fixada no topo." : "Janela liberada do topo.");
        } else {
          input.checked = !checked;
        }
      },
    });

    const clearRow = createEl("div", "action-row");
    const clearCopy = createEl("div", "toggle-copy");
    clearCopy.append(
      createEl("div", "toggle-title", "Histórico da conversa"),
      createEl("div", "toggle-desc", "Limpa a memória de curto prazo do Zé e as mensagens da tela atual.")
    );
    const clearBtn = createButton("Limpar histórico da conversa", "danger", async () => {
      const bridge = api();
      if (!bridge) return;
      await bridge.start_new_conversation();
      clearChatUI();
      showToast("Histórico da conversa limpo.");
    });
    clearRow.append(clearCopy, clearBtn);

    persBody.append(instrWrap, onTopToggle.row, clearRow);
    const persCard = createSectionCard({
      title: "Personalidade & Janela",
      subtitle: "Injetado automaticamente no prompt do Zé sem reiniciar.",
      bodyEl: persBody,
    });

    root.append(header, providersCard, voiceCard, persCard);
    settingsState.refs = {
      providersHost,
      wakeInput: wakeToggle.input,
      ttsInput: ttsToggle.input,
      muteInput: muteToggle.input,
      instrArea,
      saveInstrBtn,
      onTopInput: onTopToggle.input,
    };
  }

  function renderProviders(providers) {
    const host = settingsState.refs.providersHost;
    if (!host) return;
    host.innerHTML = "";

    for (const prov of providers || []) {
      const card = createEl("div", "provider-card");
      const head = createEl("div", "provider-card-head");
      const info = createEl("div", "provider-info");
      info.innerHTML = `
        <span class="provider-name">${escapeHtml(prov.label)}</span>
        <span class="provider-env">${escapeHtml(prov.env_key)} · ${escapeHtml(prov.default_model)}</span>
      `;
      const badge = createBadge(
        prov.configured ? "Configurada" : "Pendente",
        prov.configured ? "ready" : "pending"
      );
      head.append(info, badge);

      const controls = createEl("div", "provider-controls");
      const input = createEl("input", "text-input mono");
      input.type = "password";
      input.placeholder = `Cole sua ${prov.env_key}…`;
      input.value = prov.api_key || "";
      input.autocomplete = "off";

      const eyeBtn = createButton("Mostrar", "ghost", () => {
        const reveal = input.type === "password";
        input.type = reveal ? "text" : "password";
        eyeBtn.textContent = reveal ? "Ocultar" : "Mostrar";
      });

      const saveBtn = createButton("Salvar", "primary", async () => {
        const bridge = api();
        if (!bridge) return;
        saveBtn.disabled = true;
        try {
          const res = await bridge.save_provider_key(prov.id, input.value.trim());
          if (!res || !res.ok) {
            showToast((res && res.error) || `Erro ao salvar ${prov.label}.`, "error");
            return;
          }
          setBadge(badge, res.configured ? "Configurada" : "Pendente", res.configured ? "ready" : "pending");
          showToast(
            res.configured
              ? `Chave ${prov.label} salva e aplicada.`
              : `Chave ${prov.label} removida.`
          );
        } finally {
          saveBtn.disabled = false;
        }
      });

      controls.append(input, eyeBtn, saveBtn);
      card.append(head, controls);
      host.appendChild(card);
    }
  }

  async function updateVoicePref(key, checked, input) {
    const bridge = api();
    if (!bridge) return;
    const res = await bridge.update_voice_settings({ [key]: checked });
    if (!res || !res.ok) {
      input.checked = !checked;
      showToast("Não foi possível atualizar preferência de voz.", "error");
      return;
    }
    const labels = {
      wake_on_startup: checked ? 'Escuta "Ei Zé" ativada.' : 'Escuta "Ei Zé" pausada.',
      tts_enabled: checked ? "Respostas por voz ativadas." : "Respostas por voz desativadas.",
      muted: checked ? "Mudo rápido ativado." : "Mudo rápido desativado.",
    };
    showToast(labels[key] || "Preferência de voz salva.");
  }

  async function saveCustomInstructions() {
    const bridge = api();
    if (!bridge) return;
    const r = settingsState.refs;
    r.saveInstrBtn.disabled = true;
    try {
      const res = await bridge.save_personality(r.instrArea.value.trim());
      if (res && res.ok) {
        showToast("Instruções personalizadas aplicadas.");
      } else {
        showToast("Falha ao salvar instruções.", "error");
      }
    } finally {
      r.saveInstrBtn.disabled = false;
    }
  }

  async function loadSettingsData() {
    buildSettingsView();
    const bridge = api();
    if (!bridge) return;
    const res = await bridge.get_settings_data();
    if (!res || !res.ok) return;

    const r = settingsState.refs;
    const voice = (res.settings && res.settings.voice) || {};
    const pers = (res.settings && res.settings.personality) || {};

    r.wakeInput.checked = typeof res.wake_active === "boolean" ? res.wake_active : Boolean(voice.wake_on_startup);
    r.ttsInput.checked = Boolean(voice.tts_enabled);
    r.muteInput.checked = Boolean(voice.muted);
    r.instrArea.value = pers.custom_instructions || "";
    r.onTopInput.checked = Boolean(res.always_on_top);

    renderProviders(res.providers);
  }

  /* ------------------------------------------------------------------
   * Sincronização em tempo real com eventos do app.js / Python
   * ------------------------------------------------------------------ */
  onViewChange((viewName) => {
    if (viewName === "apps") loadApps();
    else if (viewName === "mcp") loadMcpData(true);
    else if (viewName === "settings") loadSettingsData();
  });

  onEvent("mcp", (payload) => renderMcpStatus(payload));

  onEvent("window", (payload) => {
    if (settingsState.built && payload && typeof payload.always_on_top === "boolean") {
      settingsState.refs.onTopInput.checked = payload.always_on_top;
    }
  });

  onEvent("status", (payload) => {
    if (settingsState.built && payload && typeof payload.wake_active === "boolean") {
      settingsState.refs.wakeInput.checked = payload.wake_active;
    }
  });
})();
