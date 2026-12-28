let currentState = null;
let activeTab = 'inicio';
let processSortBy = 'cpu';
let zeOpen = false;
let zeBusy = false;
let vaultTechOpen = false;
let criticalTarget = { tab: 'saude', section: 'section-alerts' };

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function showToast(msg) {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('visible');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => {
    el.classList.remove('visible');
  }, 4200);
}

async function apiGet(url) {
  try {
    const res = await fetch(url);
    if (res.status === 401) {
      window.location.href = '/login';
      return { ok: false };
    }
    return await res.json();
  } catch (e) {
    return { ok: false, error: 'Sem conexão com o servidor.' };
  }
}

async function apiPost(url, body = {}) {
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (res.status === 401) {
      window.location.href = '/login';
      return { ok: false, error: 'Sessão expirada.' };
    }
    return await res.json();
  } catch (e) {
    showToast('Falha de comunicação com o servidor local.');
    return { ok: false, error: 'Sem conexão com o servidor.' };
  }
}

/* ==========================================================================
   NAVEGAÇÃO EM ABAS & REVELAÇÃO PROGRESSIVA
   ========================================================================== */
function switchTab(tabId) {
  activeTab = tabId;
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    const isTarget = btn.dataset.tab === tabId;
    btn.classList.toggle('active', isTarget);
    btn.setAttribute('aria-selected', isTarget ? 'true' : 'false');
  });
  document.querySelectorAll('.tab-view').forEach((view) => {
    view.classList.toggle('active', view.id === `view-${tabId}`);
  });
}

function navigateToSection(tabId, sectionId, sortPref = null) {
  if (sortPref) {
    setProcessSort(sortPref, false);
  }
  switchTab(tabId);
  if (!sectionId) return;
  requestAnimationFrame(() => {
    const target = document.getElementById(sectionId);
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    target.classList.add('section-highlight');
    setTimeout(() => target.classList.remove('section-highlight'), 1400);
  });
}

function openVillainsView() {
  navigateToSection('desempenho', 'section-processes', 'cpu');
}

function handleCriticalBannerClick() {
  navigateToSection(criticalTarget.tab, criticalTarget.section);
}

function setProcessSort(mode, rerender = true) {
  processSortBy = mode === 'ram' ? 'ram' : 'cpu';
  document.getElementById('sort-cpu-btn')?.classList.toggle('active', processSortBy === 'cpu');
  document.getElementById('sort-ram-btn')?.classList.toggle('active', processSortBy === 'ram');
  if (rerender && currentState) {
    renderProcesses(currentState);
  }
}

function toggleVaultTech() {
  vaultTechOpen = !vaultTechOpen;
  const panel = document.getElementById('vault-tech-panel');
  const btn = document.getElementById('btn-vault-tech');
  if (panel) panel.classList.toggle('hidden', !vaultTechOpen);
  if (btn) {
    btn.textContent = vaultTechOpen ? 'Ocultar detalhes técnicos' : 'Ver detalhes técnicos';
    btn.setAttribute('aria-expanded', vaultTechOpen ? 'true' : 'false');
  }
}

/* ==========================================================================
   GRÁFICO EM TEMPO REAL
   ========================================================================== */
function drawChart(history) {
  const svg = document.getElementById('trend-svg');
  if (!svg) return;
  if (!history || history.length < 2) {
    svg.innerHTML = '<text x="20" y="100" fill="#8a99af" font-size="13">Coletando amostras em tempo real...</text>';
    return;
  }
  const W = 720, H = 190, pad = 14;
  const n = history.length;
  const x = (i) => pad + (i / (n - 1)) * (W - pad * 2);
  const yPct = (v) => H - pad - (Math.max(0, Math.min(100, v || 0)) / 100) * (H - pad * 2);

  const buildLine = (key, color, fillId) => {
    const coords = history.map((s, i) => [x(i), yPct(s[key])]);
    const pts = coords.map(([cx, cy]) => `${cx.toFixed(1)},${cy.toFixed(1)}`).join(' ');
    const areaPts = `${coords[0][0].toFixed(1)},${(H - pad).toFixed(1)} ${pts} ${coords[coords.length - 1][0].toFixed(1)},${(H - pad).toFixed(1)}`;
    return `
      ${fillId ? `<polygon points="${areaPts}" fill="url(#${fillId})" />` : ''}
      <polyline fill="none" stroke="${color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" points="${pts}" />
    `;
  };

  const gridLines = [25, 50, 75].map((pct) => {
    const gy = yPct(pct).toFixed(1);
    return `<line x1="${pad}" y1="${gy}" x2="${W - pad}" y2="${gy}" stroke="rgba(255,255,255,0.045)" />`;
  }).join('');

  const y85 = yPct(85).toFixed(1);
  svg.innerHTML = `
    <defs>
      <linearGradient id="gradTemp" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#f43f5e" stop-opacity="0.22"/>
        <stop offset="100%" stop-color="#f43f5e" stop-opacity="0.0"/>
      </linearGradient>
      <linearGradient id="gradCpu" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.16"/>
        <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.0"/>
      </linearGradient>
    </defs>
    ${gridLines}
    <line x1="${pad}" y1="${y85}" x2="${W - pad}" y2="${y85}" stroke="rgba(244,63,94,0.42)" stroke-dasharray="5,5" />
    <text x="${W - 108}" y="${Number(y85) - 5}" fill="#fda4af" font-size="10.5">Limite 85 °C</text>
    ${buildLine('ram_used_pct', '#f59e0b', '')}
    ${buildLine('cpu_pct', '#38bdf8', 'gradCpu')}
    ${buildLine('temp_c', '#f43f5e', 'gradTemp')}
  `;
}

/* ==========================================================================
   TRADUÇÕES HUMANAS (SEM TEXTO CRU DE LOG)
   ========================================================================== */
function humanizeApproval(a) {
  const type = String(a.action_type || '');
  const payload = a.payload || {};
  if (type === 'unlock_hidden_power_knob') {
    return {
      title: 'Liberar opção de Turbo Boost nas Configurações de Energia',
      desc: 'Torna visível o controle nativo de Turbo Boost no Painel de Energia do Windows 11, sem alterar voltagens.',
      badge: 'Ajuste do Windows',
    };
  }
  if (type === 'terminate_unknown_process') {
    const pname = payload.name || 'Aplicativo em segundo plano';
    const cpu = payload.cpu_pct != null ? `${payload.cpu_pct}% de CPU` : 'alto uso de CPU';
    return {
      title: `Encerrar '${pname}' que está puxando ${cpu}`,
      desc: 'Este aplicativo desconhecido estava consumindo bastante processador em segundo plano e gerando calor.',
      badge: 'Alívio Térmico',
    };
  }
  if (type === 'tdp_limit') {
    return {
      title: 'Ajustar teto térmico de energia do processador',
      desc: a.description || 'Limita picos excessivos de energia para manter o notebook frio e estável.',
      badge: 'Energia',
    };
  }
  return {
    title: a.title || 'Ação pendente de confirmação',
    desc: a.description || 'Confirme se deseja aplicar este ajuste no sistema.',
    badge: 'Confirmação',
  };
}

function humanizeModeBadge(mode, status) {
  const mMap = {
    dry_run: 'Simulação',
    live: 'Ativo',
    web_chat: 'Chat do Zé',
    voice_tool: 'Assistente Zé',
    voice_confirm: 'Confirmação Zé',
    mcp_tool: 'Obsidian MCP',
    hitl_approved: 'Aprovado',
    hitl: 'Aprovação',
    failsafe: 'Proteção 85 °C',
    system: 'Sistema',
    blocked: 'Segurança',
    awaiting_approval: 'Pendente',
  };
  const sMap = {
    applied: 'Aplicado',
    simulated: 'Simulado',
    approved: 'Autorizado',
    executed: 'Executado',
    rejected: 'Recusado',
    blocked: 'Bloqueado',
    skipped: 'Ignorado',
    failed: 'Falhou',
    partial: 'Parcial',
    pending_human_approval: 'Aguardando você',
    triggered: 'Acionado',
    released: 'Normalizado',
  };
  return `${mMap[mode] || mode} • ${sMap[status] || status}`;
}

function formatLocalTime(isoStr) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

/* ==========================================================================
   RENDERIZAÇÃO DAS SEÇÕES
   ========================================================================== */
function renderProcesses(st) {
  const t = st.telemetry || {};
  const fgPid = Number(t.fg_pid || 0);
  const villainPids = new Set((st.villains || []).map((v) => Number(v.pid)));
  const procs = [...(t.top_processes || [])];

  if (processSortBy === 'ram') {
    procs.sort((a, b) => (Number(b.ram_mb || 0) - Number(a.ram_mb || 0)) || (Number(b.cpu_pct || 0) - Number(a.cpu_pct || 0)));
  } else {
    procs.sort((a, b) => (Number(b.cpu_pct || 0) - Number(a.cpu_pct || 0)) || (Number(b.ram_mb || 0) - Number(a.ram_mb || 0)));
  }

  const tbody = document.getElementById('proc-tbody');
  if (!tbody) return;

  if (!procs.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="muted">Nenhum processo ativo relevante detectado.</td></tr>';
    return;
  }

  tbody.innerHTML = procs.slice(0, 10).map((p) => {
    const pid = Number(p.pid) || 0;
    const cpu = Number(p.cpu_pct || 0);
    const ram = Math.round(Number(p.ram_mb || 0));
    const isFrozen = p.responding === false;
    const isVillain = villainPids.has(pid);
    const isFocus = pid > 0 && pid === fgPid;
    const isProtected = Boolean(p.is_protected);

    let statusBadge = '<span class="status-chip">Normal</span>';
    if (isFrozen) {
      statusBadge = '<span class="status-chip danger">Travado</span>';
    } else if (isVillain) {
      statusBadge = '<span class="status-chip warn">Vilão 2º Plano</span>';
    } else if (isFocus) {
      statusBadge = '<span class="status-chip info-subtle">Em Foco</span>';
    } else if (isProtected) {
      statusBadge = '<span class="status-chip">Sistema</span>';
    }

    const subtitle = p.window_title
      ? `${esc(p.window_title)} • PID ${pid}`
      : `PID ${pid}`;

    const actionHtml = isProtected
      ? '<span class="muted">Protegido</span>'
      : `<button class="btn-kill ${isFrozen || isVillain ? 'urgent' : ''}" data-pid="${pid}" data-name="${esc(p.name)}" onclick="terminateProcessFromBtn(this)">Encerrar</button>`;

    return `
      <tr>
        <td class="proc-name-cell">
          <strong>${esc(p.name)}</strong>
          <span class="proc-sub">${subtitle}</span>
        </td>
        <td>${statusBadge}</td>
        <td class="num-col ${cpu >= 18 ? 'text-danger' : ''}">${cpu.toFixed(1)}%</td>
        <td class="num-col ${ram >= 450 ? 'text-warn' : ''}">${ram} MB</td>
        <td class="act-col">${actionHtml}</td>
      </tr>
    `;
  }).join('');
}

function render(st) {
  currentState = st;
  const t = st.telemetry || {};
  const h = st.health || {};
  const alerts = h.replacement_alerts || [];
  const approvals = st.approvals_pending || [];
  const villains = st.villains || [];
  const frozenProcs = (t.top_processes || []).filter((p) => p.responding === false);

  if (st.machine_label) {
    document.getElementById('hw-subtitle').textContent = st.machine_label;
  }

  // Topbar Chips
  const modeBadge = document.getElementById('badge-mode');
  modeBadge.textContent = st.dry_run ? 'Modo Simulação' : 'Modo Ativo';
  modeBadge.className = 'status-chip clickable ' + (st.dry_run ? 'warn' : 'ok');

  const fs = document.getElementById('badge-failsafe');
  fs.textContent = st.failsafe?.active ? 'Proteção 85 °C ATIVA!' : 'Proteção 85 °C: OK';
  fs.className = 'status-chip ' + (st.failsafe?.active ? 'danger' : 'ok');

  const pwr = document.getElementById('badge-power');
  pwr.textContent = (t.on_ac ? 'Tomada AC' : 'Bateria') + (t.battery_pct != null ? ` • ${t.battery_pct}%` : '');

  const adm = document.getElementById('badge-admin');
  adm.textContent = st.is_admin ? 'Admin' : 'Usuário Padrão';
  adm.className = 'status-chip ' + (st.is_admin ? 'ok' : 'warn');

  // Contadores discretos nas Abas
  const perfCount = approvals.length + frozenProcs.length + villains.length;
  const perfBadge = document.getElementById('tab-badge-perf');
  perfBadge.textContent = String(perfCount);
  perfBadge.classList.toggle('hidden', perfCount === 0);
  perfBadge.classList.toggle('critical', frozenProcs.length > 0);

  const healthBadge = document.getElementById('tab-badge-health');
  healthBadge.textContent = String(alerts.length);
  healthBadge.classList.toggle('hidden', alerts.length === 0);
  healthBadge.classList.toggle('critical', alerts.some((a) => a.severity === 'alta'));

  // Banner Condicional na Tela Início (somente quando há algo crítico/importante)
  const critBanner = document.getElementById('home-critical-alert');
  const critTitle = document.getElementById('home-critical-title');
  const critDesc = document.getElementById('home-critical-desc');
  const highAlerts = alerts.filter((a) => a.severity === 'alta');

  if (st.failsafe?.active) {
    criticalTarget = { tab: 'desempenho', section: 'section-chart' };
    critTitle.textContent = 'Proteção térmica de 85 °C acionada';
    critDesc.textContent = 'Reduzindo calor automaticamente para proteger o processador.';
    critBanner.className = 'critical-strip';
  } else if (frozenProcs.length > 0) {
    criticalTarget = { tab: 'desempenho', section: 'section-processes' };
    critTitle.textContent = `Aplicativo não está respondendo (${frozenProcs[0].name})`;
    critDesc.textContent = 'Clique para abrir a lista de processos e encerrá-lo com segurança.';
    critBanner.className = 'critical-strip';
  } else if (highAlerts.length > 0) {
    criticalTarget = { tab: 'saude', section: 'section-alerts' };
    critTitle.textContent = `Alerta crítico em ${highAlerts[0].component}`;
    critDesc.textContent = highAlerts[0].headline;
    critBanner.className = 'critical-strip';
  } else if (approvals.length > 0) {
    criticalTarget = { tab: 'desempenho', section: 'section-approvals' };
    critTitle.textContent = `${approvals.length} ajuste(s) aguardando sua aprovação`;
    critDesc.textContent = humanizeApproval(approvals[0]).title;
    critBanner.className = 'critical-strip warn-level';
  } else if (alerts.length > 0) {
    criticalTarget = { tab: 'saude', section: 'section-alerts' };
    critTitle.textContent = `Atenção preventiva: ${alerts[0].component}`;
    critDesc.textContent = alerts[0].headline;
    critBanner.className = 'critical-strip warn-level';
  } else {
    critBanner.className = 'critical-strip hidden';
  }

  // 5 KPI Cards (Início)
  const temp = t.temp_c;
  document.getElementById('kpi-temp').textContent = temp != null ? `${temp.toFixed(1)} °C` : 'N/D';
  const tempState = temp == null ? 'Sensor ACPI' : temp >= 85 ? 'Acima do limite seguro' : temp >= 73 ? 'Aquecimento moderado' : 'Temperatura ideal';
  document.getElementById('kpi-temp-src').textContent = tempState;
  const tempBar = document.getElementById('bar-temp');
  tempBar.style.width = `${Math.min(100, Math.max(8, temp || 0))}%`;
  tempBar.className = 'progress-fill ' + (temp >= 85 ? 'rose' : temp >= 73 ? 'amber' : 'emerald');

  const cpuPct = Number(t.cpu_pct ?? 0);
  document.getElementById('kpi-cpu').textContent = `${cpuPct.toFixed(0)} %`;
  document.getElementById('kpi-cpu-meta').textContent =
    `${Math.round(t.cpu_freq_mhz || 0)} MHz • Turbo ${t.turbo_active ? 'ON' : 'OFF'} • ~${t.est_package_power_w || 0} W`;
  const cpuBar = document.getElementById('bar-cpu');
  cpuBar.style.width = `${Math.min(100, cpuPct)}%`;
  cpuBar.className = 'progress-fill ' + (cpuPct >= 85 ? 'rose' : cpuPct >= 65 ? 'amber' : 'cyan');

  const ramPct = Number(t.ram_used_pct ?? 0);
  const availGb = ((Number(t.ram_avail_mb || 0)) / 1024).toFixed(1).replace('.', ',');
  const totalGb = ((Number(t.ram_total_mb || 0)) / 1024).toFixed(0);
  document.getElementById('kpi-ram').textContent = `${ramPct.toFixed(0)} %`;
  document.getElementById('kpi-ram-meta').textContent = `${availGb} GB livres de ${totalGb} GB`;
  const ramBar = document.getElementById('bar-ram');
  ramBar.style.width = `${Math.min(100, ramPct)}%`;
  ramBar.className = 'progress-fill ' + (ramPct >= 88 ? 'rose' : ramPct >= 80 ? 'amber' : 'emerald');

  const diskUsedPct = t.disk_used_pct != null ? Number(t.disk_used_pct) : Number(t.disk_pct ?? 0);
  const freeDiskTxt = t.disk_free_gb != null ? `${t.disk_free_gb} GB livres` : `Uso ativo ${(t.disk_pct ?? 0).toFixed(0)}%`;
  document.getElementById('kpi-disk').textContent = `${diskUsedPct.toFixed(0)} %`;
  document.getElementById('kpi-disk-meta').textContent = `${freeDiskTxt} • ${t.disk_rw_mbps ?? 0} MB/s`;
  const diskBar = document.getElementById('bar-disk');
  diskBar.style.width = `${Math.min(100, diskUsedPct)}%`;
  diskBar.className = 'progress-fill ' + (diskUsedPct >= 90 ? 'rose' : diskUsedPct >= 80 ? 'amber' : 'indigo');

  const score = Math.round(Number(h.overall_score ?? 0));
  document.getElementById('kpi-health').innerHTML = `${score}<small>/100</small>`;
  const bh = t.battery_health || {};
  const healthWord = score < 65 ? 'Crítico' : score < 85 ? 'Atenção' : 'Saudável';
  document.getElementById('kpi-bat-meta').textContent =
    bh.health_percent != null
      ? `${healthWord} • Bateria ${Math.round(bh.health_percent)}%`
      : `${healthWord} • Componentes monitorados`;
  const hBar = document.getElementById('bar-health');
  hBar.style.width = `${Math.min(100, score)}%`;
  hBar.className = 'progress-fill ' + (score < 65 ? 'rose' : score < 85 ? 'amber' : 'emerald');

  // Perfis
  document.getElementById('ai-reasoning').textContent = st.ai_reasoning || '';
  const fgName = (t.fg_process || 'Área de Trabalho').replace(/\.exe$/i, '');
  document.getElementById('fg-pill').textContent = `Em foco: ${fgName}`;

  document.getElementById('btn-auto').classList.toggle('active', Boolean(st.auto_mode));
  ['quiet', 'balanced', 'performance'].forEach((p) => {
    const el = document.getElementById('btn-' + p);
    if (el) el.classList.toggle('active', !st.auto_mode && st.active_profile?.id === p);
  });

  if (st.active_profile) {
    document.getElementById('profile-limits').textContent =
      `Perfil em operação: ${st.active_profile.name} • Teto CPU: ${st.active_profile.max_proc_ac}% na tomada / ${st.active_profile.max_proc_dc}% na bateria`;
  }

  // Aba 2: Gráfico, Processos e Aprovações
  drawChart(st.history);
  renderProcesses(st);

  const apb = document.getElementById('approvals-box');
  apb.innerHTML = !approvals.length
    ? '<div class="empty-state">Tudo em ordem — nenhuma ação sensível aguarda sua autorização.</div>'
    : approvals.map((a) => {
      const aid = Number(a.id) || 0;
      const human = humanizeApproval(a);
      return `
        <div class="item-card border-amber">
          <div class="row-between">
            <strong>${esc(human.title)}</strong>
            <span class="status-chip warn">${esc(human.badge)}</span>
          </div>
          <div class="muted mt-xs">${esc(human.desc)}</div>
          ${a.command_preview ? `
            <details class="tech-details">
              <summary>Ver comando técnico do sistema</summary>
              <div class="code-preview">${esc(a.command_preview)}</div>
            </details>
          ` : ''}
          <div class="btn-row mt-sm">
            <button class="btn-ok" onclick="resolveApproval(${aid}, true)">Aprovar e Aplicar</button>
            <button class="btn-danger-outline" onclick="resolveApproval(${aid}, false)">Recusar</button>
          </div>
        </div>
      `;
    }).join('');

  // Aba 3: Saúde & Hardware
  const ab = document.getElementById('alerts-box');
  ab.innerHTML = !alerts.length
    ? '<div class="item-card border-emerald"><strong class="text-ok">Hardware saudável:</strong> todas as peças (RAM, SSD, bateria e sistema térmico) operam dentro da faixa segura.</div>'
    : alerts.map((a) => `
      <div class="item-card ${a.severity === 'alta' ? 'border-rose' : 'border-amber'}">
        <div class="row-between">
          <strong>${esc(a.component)}</strong>
          <span class="status-chip ${a.severity === 'alta' ? 'danger' : 'warn'}">${esc(a.urgency)}</span>
        </div>
        <div class="mt-xs">${esc(a.headline)}</div>
        <div class="muted mt-xs">${esc(a.detail)}</div>
        ${a.suggested_part ? `<div class="part-suggestion">Peça recomendada: ${esc(a.suggested_part)}</div>` : ''}
      </div>
    `).join('');

  const comps = h.components || [];
  const compGrid = document.getElementById('components-grid');
  if (compGrid) {
    compGrid.innerHTML = comps.map((c) => {
      const cScore = Math.round(Number(c.score ?? 100));
      const pillCls = c.status === 'critico' ? 'danger' : c.status === 'atencao' ? 'warn' : 'ok';
      const pillTxt = c.status === 'critico' ? 'Crítico' : c.status === 'atencao' ? 'Atenção' : 'Saudável';
      const barCls = c.status === 'critico' ? 'rose' : c.status === 'atencao' ? 'amber' : 'emerald';
      return `
        <div class="comp-card">
          <div class="row-between">
            <strong>${esc(c.name)}</strong>
            <span class="status-chip ${pillCls}">${cScore}/100 • ${pillTxt}</span>
          </div>
          <div class="comp-model">${esc(c.model || '')}</div>
          <div class="progress-track"><span class="progress-fill ${barCls}" style="width:${Math.min(100, cScore)}%"></span></div>
          <div class="comp-rec">${esc(c.recommendation || '')}</div>
        </div>
      `;
    }).join('');
  }

  const uv = st.undervolt_advisory || {};
  const uvLocked = !uv.undervolt_available;
  document.getElementById('undervolt-box').innerHTML = `
    <div class="item-card">
      <div class="row-between">
        <strong>${esc(uv.cpu || 'Processador Principal')}</strong>
        <span class="status-chip ${uvLocked ? 'info-subtle' : 'warn'}">${uvLocked ? 'Protegido de Fábrica' : 'Validação Manual'}</span>
      </div>
      <div class="muted mt-sm">
        ${uvLocked
          ? 'Seu processador possui trava de fábrica contra alteração direta de voltagem (proteção de segurança do firmware e Windows 11). Isso é normal e esperado: o IA-HARD reduz a temperatura com total estabilidade gerenciando o limite de energia, Turbo Boost e ventoinha, sem risco de tela azul.'
          : esc(uv.explanation || '')}
      </div>
    </div>
  `;

  // Aba 4: Avançado (Modo, Benchmark, Logs e Cofre)
  document.getElementById('mode-explain').textContent = st.dry_run
    ? 'Modo Simulação ativo: nenhuma mudança profunda de energia é gravada no Windows.'
    : 'Modo Ativo habilitado: o IA-HARD está aplicando perfis térmicos e otimizações seguras em tempo real.';

  const b = st.benchmarks || {};
  const base = b.latest_baseline;
  const opt = b.latest_optimized;
  const d = b.deltas || {};
  document.getElementById('bench-box').innerHTML = `
    <div class="item-card">
      <div><strong>Captura em andamento:</strong> ${b.active_capture ? `${esc(b.active_capture === 'baseline' ? 'Antes (Baseline)' : 'Depois (Otimizado)')} — ${Number(b.active_samples) || 0} amostras` : 'Nenhuma'}</div>
      <div class="muted mt-xs">
        <strong>Antes:</strong> ${base ? `${esc(base.avg_temp_c ?? '--')} °C médios • RAM ${esc(base.avg_ram_pct ?? '--')}% • ${esc(base.avg_cpu_freq_mhz ?? '--')} MHz` : 'Sem medição inicial'}
      </div>
      <div class="muted mt-xs">
        <strong>Depois:</strong> ${opt ? `${esc(opt.avg_temp_c ?? '--')} °C médios • RAM ${esc(opt.avg_ram_pct ?? '--')}% • ${esc(opt.avg_cpu_freq_mhz ?? '--')} MHz` : 'Capture o estado otimizado para comparar'}
      </div>
      ${d.avg_temp_delta_c != null ? `<div class="text-ok mt-sm"><strong>Resultado:</strong> Temperatura ${d.avg_temp_delta_c > 0 ? '+' : ''}${esc(d.avg_temp_delta_c)} °C • Memória RAM ${esc(d.avg_ram_delta_pct ?? '--')}%</div>` : ''}
    </div>
  `;

  const acts = (st.recent_actions || []).slice(0, 15);
  document.getElementById('actions-box').innerHTML = !acts.length
    ? '<div class="empty-state">Nenhuma ação registrada recentemente.</div>'
    : acts.map((a) => {
      const pillTone = a.execution_mode === 'dry_run' ? 'warn' : a.status === 'blocked' || a.status === 'failed' ? 'danger' : 'ok';
      const timeTxt = formatLocalTime(a.ts);
      return `
        <div class="item-card">
          <div class="row-between">
            <strong>${esc(a.action_name)}</strong>
            <span class="status-chip ${pillTone}">${esc(humanizeModeBadge(a.execution_mode, a.status))}</span>
          </div>
          <div class="muted mt-xs">${timeTxt ? `${timeTxt} — ` : ''}${esc(a.reason || '')}</div>
        </div>
      `;
    }).join('');

  const db = st.db_security;
  if (db) {
    document.getElementById('db-human-summary').textContent =
      `Cofre Criptografado: Ativo • ${Number(db.encrypted_records_total || 0).toLocaleString('pt-BR')} registros protegidos neste computador`;
    document.getElementById('db-meta').textContent =
      `${db.db_file} (${db.db_size_kb} KB) • Chave DEK v${db.active_key_version} • ${db.encryption_algo} • KDF: ${db.kdf_algo} • ${db.local_key_protection}`;

    const aud = (db.recent_audit || []).slice(0, 8);
    document.getElementById('db-audit-box').innerHTML = aud.map((ev) => `
      <div class="audit-card">
        <div class="row-between">
          <strong>${esc(ev.event_type)}</strong>
          <span class="muted">v${Number(ev.key_version) || 1} • #${esc(ev.record_hash_short)}</span>
        </div>
        <div class="muted mt-xs">Ator: ${esc(ev.actor)} • ${esc((ev.ts || '').slice(0, 19).replace('T', ' '))} UTC</div>
      </div>
    `).join('');
  }

  if (st.ze_quota) {
    updateZeQuotaBadge(st.ze_quota);
  }
}

/* ==========================================================================
   AÇÕES DO PAINEL & MANUTENÇÃO 1-CLIQUE
   ========================================================================== */
async function withBusyButton(btn, fn) {
  if (btn) btn.disabled = true;
  try {
    await fn();
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function setProfile(id) {
  const names = { quiet: 'Frio / Silencioso', balanced: 'Equilibrado', performance: 'Desempenho Máximo' };
  const r = await apiPost('/api/profile', { profile_id: id, manual: true });
  showToast(r.ok ? `Perfil alterado para ${names[id] || id}.` : (r.error || 'Erro ao alterar perfil.'));
  fetchState();
}

async function setAutoMode(enabled) {
  await apiPost('/api/auto_mode', { enabled });
  showToast('Perfil Adaptativo (Auto IA) ativado.');
  fetchState();
}

async function optimizeRamNow(btn) {
  await withBusyButton(btn, async () => {
    showToast('Otimizando memória RAM ociosa...');
    const r = await apiPost('/api/optimize_ram', {});
    showToast(
      r.ok
        ? `RAM otimizada: ${r.before.used_pct}% → ${r.after.used_pct}% (+${r.freed_mb} MB liberados em ${r.trimmed_processes} processos)`
        : (r.error || 'Não foi possível otimizar a RAM.')
    );
    fetchState();
  });
}

async function cleanTempNow(btn) {
  await withBusyButton(btn, async () => {
    showToast('Limpando arquivos temporários (%TEMP%)...');
    const r = await apiPost('/api/maintenance/clean_temp', {});
    showToast(r.ok ? r.message : (r.error || 'Erro ao limpar temporários.'));
    fetchState();
  });
}

async function restartExplorerNow(btn) {
  await withBusyButton(btn, async () => {
    showToast('Reiniciando Windows Explorer...');
    const r = await apiPost('/api/maintenance/restart_explorer', {});
    showToast(r.ok ? r.message : (r.error || 'Falha ao reiniciar Explorer.'));
  });
}

async function flushDnsNow(btn) {
  await withBusyButton(btn, async () => {
    showToast('Limpando cache de rede (DNS)...');
    const r = await apiPost('/api/maintenance/flush_dns', {});
    showToast(r.message || (r.ok ? 'Cache DNS limpo.' : 'Falha ao limpar DNS.'));
    fetchState();
  });
}

async function terminateProcessFromBtn(btn) {
  const pid = Number(btn?.dataset?.pid || 0);
  const name = btn?.dataset?.name || '';
  if (!pid && !name) return;
  if (!confirm(`Encerrar "${name}" (PID ${pid}) agora?\nCertifique-se de não ter arquivos não salvos nesse programa.`)) {
    return;
  }
  await withBusyButton(btn, async () => {
    const r = await apiPost('/api/process/terminate', { pid, name, force: true });
    showToast(r.ok ? r.message : (r.error || r.message || 'Não foi possível encerrar o processo.'));
    fetchState();
  });
}

async function toggleDryRun() {
  if (!currentState) return;
  const next = !currentState.dry_run;
  if (!next && !confirm('Ativar o Modo Ativo do IA-HARD para aplicar perfis de energia e otimizações reais?')) return;
  await apiPost('/api/dry_run', { enabled: next });
  showToast(next ? 'Modo Simulação ativado.' : 'Modo Ativo habilitado.');
  fetchState();
}

async function factoryReset() {
  const sim = currentState?.dry_run;
  const msg = sim
    ? 'Testar restauração do Padrão de Fábrica em modo Simulação?'
    : 'Restaurar as configurações originais de energia e ventoinha salvas?';
  if (!confirm(msg)) return;
  const r = await apiPost('/api/factory_reset', { execute: !sim });
  showToast(
    r.simulated
      ? 'Simulação registrada no histórico.'
      : (r.ok ? 'Padrão de Fábrica restaurado com sucesso!' : 'Restauração parcial (abra como Admin para controle total).')
  );
  fetchState();
}

async function requestUnlockTurbo() {
  const r = await apiPost('/api/unlock_turbo_request', {});
  showToast(r.message || 'Solicitação adicionada à fila de Aprovação Humana.');
  fetchState();
}

async function resolveApproval(id, approve) {
  const r = await apiPost('/api/approval', { id, approve });
  showToast(r.message || (approve ? 'Ação aprovada.' : 'Ação recusada.'));
  fetchState();
}

async function startBench(phase) {
  await apiPost('/api/benchmark/start', { phase });
  const label = phase === 'baseline' ? 'Antes (Baseline)' : 'Depois (Otimizado)';
  showToast(`Captura "${label}" iniciada. Aguarde ~30s e clique em Finalizar Captura.`);
  fetchState();
}

async function finishBench() {
  const r = await apiPost('/api/benchmark/finish', { notes: 'Captura pelo painel IA-HARD' });
  showToast(r.ok ? 'Comparativo salvo com sucesso.' : (r.error || 'Inicie uma captura primeiro.'));
  fetchState();
}

async function forceRefresh() {
  showToast('Atualizando leituras do hardware...');
  await apiPost('/api/refresh', {});
  fetchState();
}

async function verifyDbIntegrity() {
  const r = await apiPost('/api/db/verify', {});
  showToast(
    r.ok
      ? `Cofre íntegro: ${r.aead_records_verified} registros e ${r.audit_chain_entries} elos verificados sem falhas.`
      : `Alerta de integridade: ${(r.errors || []).join('; ')}`
  );
}

async function backupDb() {
  const r = await apiPost('/api/db/backup', {});
  showToast(
    r.ok
      ? `Backup criptografado salvo: ${r.file} (${(r.size_bytes / 1024).toFixed(1)} KB)`
      : (r.error || 'Erro ao exportar backup.')
  );
  fetchState();
}

async function rotateDbKey() {
  if (!confirm('Gerar uma nova versão da chave criptográfica (DEK) do cofre?')) return;
  const r = await apiPost('/api/db/rotate_key', {});
  showToast(r.ok ? `Chave criptográfica rotacionada para v${r.active_key_version}.` : (r.error || 'Erro ao rotacionar chave.'));
  fetchState();
}

/* ==========================================================================
   ASSISTENTE ZÉ (CHAT LATERAL RETRÁTIL)
   ========================================================================== */
function formatRouteLabel(route) {
  if (route === 'local') return { text: '⚡ Local • 0 tokens', zero: true };
  if (route === 'cache') return { text: '⚡ Cache • 0 tokens', zero: true };
  if (route === 'gemini') return { text: 'IA • Gemini', zero: false };
  if (route === 'groq_fallback') return { text: 'IA • Groq', zero: false };
  if (route === 'quota_blocked') return { text: 'Limite diário IA', zero: false };
  return { text: '', zero: false };
}

function updateZeQuotaBadge(q) {
  const el = document.getElementById('ze-quota-label');
  if (!el || !q) return;
  el.textContent = `${q.local_zero_llm_calls || 0} ações locais (0 tokens) • IA hoje: ${q.used}/${q.limit}`;
}

function renderZeMessages(messages) {
  const box = document.getElementById('ze-messages');
  if (!box) return;
  box.innerHTML = (messages || []).map((m) => {
    const isUser = m.role === 'user';
    const rInfo = !isUser ? formatRouteLabel(m.route) : { text: '', zero: false };
    return `
      <div class="ze-msg ${isUser ? 'user' : 'assistant'}">
        <div>${esc(m.text)}</div>
        ${rInfo.text ? `<div class="ze-route-tag ${rInfo.zero ? 'zero-token' : ''}">${esc(rInfo.text)}</div>` : ''}
      </div>
    `;
  }).join('');
  box.scrollTop = box.scrollHeight;
}

async function loadZeHistory() {
  const res = await apiGet('/api/ze/history');
  if (res.ok) {
    renderZeMessages(res.messages || []);
    if (res.quota) updateZeQuotaBadge(res.quota);
  }
}

function toggleZeChat(forceState = null) {
  zeOpen = typeof forceState === 'boolean' ? forceState : !zeOpen;
  const drawer = document.getElementById('ze-drawer');
  const backdrop = document.getElementById('ze-backdrop');
  const btn = document.getElementById('btn-ze-toggle');

  document.body.classList.toggle('ze-open', zeOpen);
  drawer?.classList.toggle('open', zeOpen);
  drawer?.setAttribute('aria-hidden', zeOpen ? 'false' : 'true');
  backdrop?.classList.toggle('hidden', !zeOpen);
  btn?.setAttribute('aria-expanded', zeOpen ? 'true' : 'false');

  if (zeOpen) {
    loadZeHistory();
    setTimeout(() => document.getElementById('ze-input')?.focus(), 120);
  }
}

async function sendZeMessage(text) {
  const clean = (text || '').trim();
  if (!clean || zeBusy) return;
  zeBusy = true;

  const input = document.getElementById('ze-input');
  const sendBtn = document.getElementById('ze-send-btn');
  const box = document.getElementById('ze-messages');
  if (input) input.value = '';
  if (sendBtn) sendBtn.disabled = true;

  // Mostra mensagem do usuário e indicador de execução imediatamente
  if (box) {
    box.insertAdjacentHTML(
      'beforeend',
      `<div class="ze-msg user"><div>${esc(clean)}</div></div>
       <div id="ze-typing" class="ze-msg assistant"><div class="muted">Zé está executando...</div></div>`
    );
    box.scrollTop = box.scrollHeight;
  }

  try {
    const res = await apiPost('/api/ze/chat', { message: clean });
    document.getElementById('ze-typing')?.remove();
    if (res.ok) {
      renderZeMessages(res.messages || []);
      if (res.quota) updateZeQuotaBadge(res.quota);
      if (res.state) render(res.state);
    } else {
      showToast(res.error || 'Não foi possível enviar mensagem ao Zé.');
    }
  } finally {
    zeBusy = false;
    if (sendBtn) sendBtn.disabled = false;
    input?.focus();
  }
}

function submitZeChat(ev) {
  ev.preventDefault();
  const input = document.getElementById('ze-input');
  if (input) sendZeMessage(input.value);
}

function sendZeQuick(promptText) {
  if (!zeOpen) toggleZeChat(true);
  sendZeMessage(promptText);
}

async function clearZeChat() {
  const res = await apiPost('/api/ze/clear', {});
  if (res.ok) {
    renderZeMessages(res.messages || []);
    if (res.quota) updateZeQuotaBadge(res.quota);
    showToast('Histórico do chat limpo.');
  }
}

// Atalhos de teclado: Ctrl+K abre/fecha o Zé; Esc fecha o Zé
document.addEventListener('keydown', (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'k') {
    ev.preventDefault();
    toggleZeChat();
  } else if (ev.key === 'Escape' && zeOpen) {
    toggleZeChat(false);
  }
});

/* ==========================================================================
   LOOP DE SINCRONIZAÇÃO
   ========================================================================== */
async function fetchState() {
  const res = await apiGet('/api/state');
  if (res && res.telemetry) {
    render(res);
  }
}

fetchState();
setInterval(fetchState, 3000);
