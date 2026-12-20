let currentState = null;

function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => { t.style.display = 'none'; }, 4200);
}

async function apiPost(url, body = {}) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return await res.json();
}

function drawChart(history) {
  const svg = document.getElementById('trend-svg');
  if (!history || history.length < 2) {
    svg.innerHTML = '<text x="16" y="88" fill="#64748b" font-size="13">Coletando série histórica...</text>';
    return;
  }
  const W = 600;
  const H = 170;
  const pad = 12;
  const n = history.length;
  const x = (i) => pad + (i / (n - 1)) * (W - pad * 2);
  const yPct = (v) => H - pad - (Math.max(0, Math.min(100, v || 0)) / 100) * (H - pad * 2);

  const line = (key, color) => {
    const pts = history.map((s, i) => `${x(i).toFixed(1)},${yPct(s[key]).toFixed(1)}`).join(' ');
    return `<polyline fill="none" stroke="${color}" stroke-width="2.2" points="${pts}" />`;
  };

  const y85 = yPct(85);
  svg.innerHTML = `
    <line x1="${pad}" y1="${y85}" x2="${W - pad}" y2="${y85}" stroke="rgba(244,63,94,0.45)" stroke-dasharray="5,5" />
    <text x="${W - 95}" y="${y85 - 4}" fill="#fda4af" font-size="10">Failsafe 85 °C</text>
    ${line('ram_used_pct', '#f59e0b')}
    ${line('cpu_pct', '#38bdf8')}
    ${line('temp_c', '#f43f5e')}
  `;
}

function render(st) {
  currentState = st;
  const t = st.telemetry || {};
  const h = st.health || {};

  const modeBadge = document.getElementById('badge-mode');
  modeBadge.textContent = st.dry_run ? 'SIMULAÇÃO (DRY-RUN)' : 'MODO ATIVO';
  modeBadge.className = 'pill ' + (st.dry_run ? 'warn' : 'ok');

  const adm = document.getElementById('badge-admin');
  adm.textContent = st.is_admin ? 'Privilégio: Administrador' : 'Usuário Padrão (Use Admin p/ WMI)';
  adm.className = 'pill ' + (st.is_admin ? 'ok' : 'warn');

  const fs = document.getElementById('badge-failsafe');
  fs.textContent = st.failsafe.active ? 'FAILSAFE 85 °C ATIVO!' : 'Failsafe 85 °C: OK';
  fs.className = 'pill ' + (st.failsafe.active ? 'danger' : 'ok');
  document.getElementById('ai-banner').className = st.failsafe.active ? 'banner failsafe' : 'banner';

  document.getElementById('badge-power').textContent =
    (t.on_ac ? 'Tomada AC' : 'Bateria') + (t.battery_pct != null ? ` (${t.battery_pct}%)` : '');
  document.getElementById('ai-reasoning').textContent = st.ai_reasoning || '';
  document.getElementById('fg-pill').textContent = `Foco: ${t.fg_process || '--'} (${t.fg_category || 'general'})`;

  const temp = t.temp_c;
  document.getElementById('kpi-temp').textContent = temp != null ? `${temp.toFixed(1)} °C` : 'N/D';
  document.getElementById('kpi-temp-src').textContent = t.temp_source || 'ACPI';
  const tempBar = document.getElementById('bar-temp');
  tempBar.style.width = `${Math.min(100, temp || 0)}%`;
  tempBar.style.background = temp >= 85 ? 'var(--rose)' : temp >= 72 ? 'var(--amber)' : 'var(--emerald)';

  document.getElementById('kpi-cpu').textContent = `${(t.cpu_pct ?? 0).toFixed(1)} %`;
  document.getElementById('kpi-cpu-meta').textContent =
    `${Math.round(t.cpu_freq_mhz || 0)} MHz • Turbo: ${t.turbo_active ? 'ON' : 'OFF'} • ~${t.est_package_power_w || 0}W`;
  document.getElementById('bar-cpu').style.width = `${Math.min(100, t.cpu_pct || 0)}%`;

  const ramPct = t.ram_used_pct ?? 0;
  document.getElementById('kpi-ram').textContent = `${ramPct.toFixed(0)} %`;
  document.getElementById('kpi-ram-meta').textContent =
    `Livres: ${Math.round(t.ram_avail_mb || 0)} MB | Commit: ${t.ram_commit_gb || 0}/${t.ram_commit_limit_gb || 0} GB`;
  const ramBar = document.getElementById('bar-ram');
  ramBar.style.width = `${Math.min(100, ramPct)}%`;
  ramBar.style.background = ramPct >= 88 ? 'var(--rose)' : ramPct >= 80 ? 'var(--amber)' : 'var(--emerald)';

  document.getElementById('kpi-gpu').textContent = `${(t.gpu_pct ?? 0).toFixed(0)} %`;
  document.getElementById('kpi-disk-meta').textContent =
    `Disco: ${(t.disk_pct ?? 0).toFixed(0)}% (${t.disk_rw_mbps ?? 0} MB/s) • Livre: ${t.disk_free_gb ?? '--'} GB`;
  document.getElementById('bar-gpu').style.width = `${Math.min(100, t.gpu_pct || 0)}%`;

  const score = h.overall_score ?? 0;
  document.getElementById('kpi-health').textContent = `${score} /100`;
  const bh = t.battery_health || {};
  document.getElementById('kpi-bat-meta').textContent =
    `Bateria: ${bh.health_percent ?? '--'}% saúde (${bh.cycle_count ?? '--'} ciclos)`;
  const hBar = document.getElementById('bar-health');
  hBar.style.width = `${score}%`;
  hBar.style.background = score < 65 ? 'var(--rose)' : score < 85 ? 'var(--amber)' : 'var(--emerald)';

  document.getElementById('btn-auto').className = st.auto_mode ? 'active' : '';
  ['quiet', 'balanced', 'performance'].forEach((p) => {
    document.getElementById('btn-' + p).className = st.active_profile.id === p ? 'active' : '';
  });
  document.getElementById('profile-limits').textContent =
    `Ativo: ${st.active_profile.name} (AC ${st.active_profile.max_proc_ac}% / DC ${st.active_profile.max_proc_dc}%)`;

  drawChart(st.history);

  const alerts = h.replacement_alerts || [];
  const ab = document.getElementById('alerts-box');
  if (!alerts.length) {
    ab.innerHTML =
      '<div class="list-item"><strong style="color:#6ee7b7">Tudo saudável:</strong> nenhuma peça próxima do limite crítico.</div>';
  } else {
    ab.innerHTML = alerts.map((a) => `
      <div class="list-item alert-${a.severity}">
        <div style="display:flex;justify-content:space-between;gap:8px;">
          <strong>${a.component}</strong>
          <span class="pill ${a.severity === 'alta' ? 'danger' : 'warn'}">${a.urgency}</span>
        </div>
        <div style="margin-top:4px;">${a.headline}</div>
        <div class="muted" style="margin-top:4px;">${a.detail}</div>
        <div style="margin-top:5px;font-size:0.78rem;color:#7dd3fc;">Sugestão: ${a.suggested_part}</div>
      </div>
    `).join('');
  }

  const uv = st.undervolt_advisory || {};
  document.getElementById('undervolt-box').innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <strong>${uv.cpu || 'CPU'}</strong>
      <span class="pill warn">${uv.status_badge || 'N/D'}</span>
    </div>
    <div class="muted" style="margin-top:5px;">${uv.explanation || ''}</div>
  `;

  const apps = st.approvals_pending || [];
  const apb = document.getElementById('approvals-box');
  if (!apps.length) {
    apb.innerHTML = '<div class="muted">Nenhuma ação crítica aguardando sua aprovação no momento.</div>';
  } else {
    apb.innerHTML = apps.map((a) => `
      <div class="list-item alert-media">
        <strong>#${a.id} — ${a.title}</strong>
        <div class="muted" style="margin-top:3px;">${a.description}</div>
        <div class="code-preview">${a.command_preview || ''}</div>
        <div class="btn-group" style="margin-top:8px;">
          <button class="ok-btn" onclick="resolveApproval(${a.id}, true)">Aprovar e Executar</button>
          <button class="danger-btn" onclick="resolveApproval(${a.id}, false)">Rejeitar</button>
        </div>
      </div>
    `).join('');
  }

  const b = st.benchmarks || {};
  const base = b.latest_baseline;
  const opt = b.latest_optimized;
  const d = b.deltas || {};
  document.getElementById('bench-box').innerHTML = `
    <div class="list-item">
      <div><strong>Captura ativa:</strong> ${b.active_capture ? `${b.active_capture.toUpperCase()} (${b.active_samples} amostras)` : 'Nenhuma'}</div>
      <div class="muted" style="margin-top:4px;">
        <strong>Antes (Baseline):</strong> ${base ? `Temp média ${base.avg_temp_c ?? '--'} °C | RAM ${base.avg_ram_pct ?? '--'}% | Clock ${base.avg_cpu_freq_mhz ?? '--'} MHz` : 'Sem registro'}
      </div>
      <div class="muted" style="margin-top:2px;">
        <strong>Depois (Otimizado):</strong> ${opt ? `Temp média ${opt.avg_temp_c ?? '--'} °C | RAM ${opt.avg_ram_pct ?? '--'}% | Clock ${opt.avg_cpu_freq_mhz ?? '--'} MHz` : 'Execute uma captura otimizada para comparar'}
      </div>
      ${d.avg_temp_delta_c != null ? `<div style="margin-top:5px;color:#6ee7b7;font-weight:600;">Delta Térmico: ${d.avg_temp_delta_c > 0 ? '+' : ''}${d.avg_temp_delta_c} °C | Delta RAM: ${d.avg_ram_delta_pct ?? '--'}%</div>` : ''}
    </div>
  `;

  const procs = (t.top_processes || []).slice(0, 8);
  document.getElementById('proc-tbody').innerHTML = procs.map((p) => `
    <tr>
      <td>${p.name}</td>
      <td class="muted">${p.pid}</td>
      <td style="color:${p.cpu_pct >= 15 ? '#fda4af' : '#f1f5f9'}">${p.cpu_pct}%</td>
      <td style="color:${p.ram_mb >= 400 ? '#fcd34d' : '#cbd5e1'}">${p.ram_mb}</td>
    </tr>
  `).join('');

  const acts = (st.recent_actions || []).slice(0, 12);
  document.getElementById('actions-box').innerHTML = acts.map((a) => `
    <div class="list-item" style="padding:8px 10px;">
      <div style="display:flex;justify-content:space-between;">
        <strong>${a.action_name}</strong>
        <span class="pill ${a.execution_mode === 'dry_run' ? 'warn' : a.status === 'blocked' ? 'danger' : 'ok'}">${a.execution_mode} / ${a.status}</span>
      </div>
      <div class="muted" style="margin-top:2px;">${a.reason || ''}</div>
    </div>
  `).join('');

  const db = st.db_security;
  if (db) {
    document.getElementById('db-badge').textContent =
      `Chave DEK v${db.active_key_version} • ${db.encrypted_records_total} registros cifrados`;
    document.getElementById('db-meta').textContent =
      `Arquivo: ${db.db_file} (${db.db_size_kb} KB) • ${db.encryption_algo} • KDF: ${db.kdf_algo} • ${db.local_key_protection}`;
    const aud = (db.recent_audit || []).slice(0, 6);
    document.getElementById('db-audit-box').innerHTML = aud.map((ev) => `
      <div class="list-item" style="margin:0;padding:8px 10px;">
        <div style="display:flex;justify-content:space-between;font-size:0.78rem;">
          <strong>${ev.event_type}</strong>
          <span class="muted">v${ev.key_version} • #${ev.record_hash_short}</span>
        </div>
        <div class="muted" style="font-size:0.74rem;margin-top:2px;">Ator: ${ev.actor} • ${(ev.ts || '').slice(0, 19).replace('T', ' ')} UTC</div>
      </div>
    `).join('');
  }
}

async function setProfile(id) {
  const r = await apiPost('/api/profile', { profile_id: id, manual: true });
  showToast(r.ok ? `Perfil alterado para ${id}.` : (r.error || 'Erro'));
  fetchState();
}

async function setAutoMode(enabled) {
  await apiPost('/api/auto_mode', { enabled });
  showToast('Modo IA Adaptativa ativado.');
  fetchState();
}

async function toggleDryRun() {
  if (!currentState) return;
  const next = !currentState.dry_run;
  if (!next && !confirm('Desativar Modo Simulação (Dry-Run) e permitir que o agente aplique otimizações seguras (mantendo Human-in-the-Loop para ações críticas)?')) return;
  await apiPost('/api/dry_run', { enabled: next });
  showToast(next ? 'Modo Simulação (Dry-Run) ATIVADO.' : 'Modo ATIVO habilitado (guardrails mantidos).');
  fetchState();
}

async function factoryReset() {
  const sim = currentState?.dry_run;
  const msg = sim
    ? 'Executar SIMULAÇÃO da Restauração Padrão de Fábrica?'
    : 'Restaurar TODAS as configurações de energia/ventoinha para o Padrão de Fábrica salvo?';
  if (!confirm(msg)) return;
  const r = await apiPost('/api/factory_reset', { execute: !sim });
  showToast(r.simulated ? 'Simulação de Factory Reset registrada nos logs.' : (r.ok ? 'Padrão de Fábrica restaurado!' : 'Restauração parcial (verifique privilégio Admin).'));
  fetchState();
}

async function requestUnlockTurbo() {
  const r = await apiPost('/api/unlock_turbo_request', {});
  showToast(r.message || 'Proposta enviada para fila de aprovação humana.');
  fetchState();
}

async function resolveApproval(id, approve) {
  const r = await apiPost('/api/approval', { id, approve });
  showToast(r.message || `Solicitação #${id}: ${r.status}`);
  fetchState();
}

async function startBench(phase) {
  await apiPost('/api/benchmark/start', { phase });
  showToast(`Captura '${phase}' iniciada! Aguarde 30–60s e clique em Finalizar Captura.`);
  fetchState();
}

async function finishBench() {
  const r = await apiPost('/api/benchmark/finish', { notes: 'Captura via painel web' });
  showToast(r.ok ? 'Sessão comparativa salva com sucesso!' : (r.error || 'Erro'));
  fetchState();
}

async function forceRefresh() {
  await apiPost('/api/refresh', {});
  fetchState();
}

async function optimizeRamNow() {
  showToast('Compactando memória ociosa com segurança...');
  const r = await apiPost('/api/optimize_ram', {});
  if (r.ok) {
    showToast(`RAM otimizada: ${r.before.used_pct}% -> ${r.after.used_pct}% (+${r.freed_mb} MB livres em ${r.trimmed_processes} processos)`);
  } else {
    showToast(r.error || 'Erro ao otimizar RAM');
  }
  fetchState();
}

async function verifyDbIntegrity() {
  const r = await apiPost('/api/db/verify', {});
  if (r.ok) {
    showToast(`Integridade 100% VÁLIDA! Cadeia HMAC (${r.audit_chain_entries}) + AEAD (${r.aead_records_verified} registros) verificados.`);
  } else {
    showToast(`ALERTA DE INTEGRIDADE: ${(r.errors || []).join('; ')}`);
  }
}

async function backupDb() {
  const r = await apiPost('/api/db/backup', {});
  showToast(r.ok ? `Backup criptografado salvo: ${r.file} (${(r.size_bytes / 1024).toFixed(1)} KB)` : (r.error || 'Erro no backup'));
  fetchState();
}

async function rotateDbKey() {
  if (!confirm('Rotacionar a chave DEK de criptografia do banco para a próxima versão (mantendo leitura dos dados antigos)?')) return;
  const r = await apiPost('/api/db/rotate_key', {});
  showToast(r.ok ? `Chave DEK rotacionada com sucesso para versão v${r.active_key_version}!` : (r.error || 'Erro'));
  fetchState();
}

async function fetchState() {
  try {
    const res = await fetch('/api/state');
    const st = await res.json();
    render(st);
  } catch (e) {
    // Silencioso durante reconexão
  }
}

fetchState();
setInterval(fetchState, 3000);
