let schedState = { enabled: true, interval_minutes: 30 };

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window._t);
  window._t = setTimeout(() => { el.style.display = 'none'; }, 4000);
}

function statusColor(status) {
  if (status === 'critico') return '#f43f5e';
  if (status === 'atencao') return '#f59e0b';
  return '#10b981';
}

function drawHistoryChart(history) {
  const svg = document.getElementById('history-svg');
  if (!history || history.length < 2) {
    svg.innerHTML = '<text x="24" y="105" fill="#64748b" font-size="13">Aguardando mais amostras históricas...</text>';
    return;
  }
  const W = 700, H = 210, pL = 34, pR = 14, pT = 14, pB = 20;
  const n = history.length;
  const x = (i) => pL + (i / (n - 1)) * (W - pL - pR);
  const y = (v) => H - pB - (Math.max(0, Math.min(100, v || 0)) / 100) * (H - pT - pB);

  let grid = '';
  [0, 25, 50, 75, 100].forEach((val) => {
    const yy = y(val);
    grid += `<line x1="${pL}" y1="${yy}" x2="${W - pR}" y2="${yy}" stroke="rgba(148,163,184,0.10)" />`;
    grid += `<text x="4" y="${yy + 4}" fill="#64748b" font-size="10">${val}</text>`;
  });
  const y85 = y(85);
  grid += `<line x1="${pL}" y1="${y85}" x2="${W - pR}" y2="${y85}" stroke="#f43f5e" stroke-opacity="0.45" stroke-dasharray="5,5" />`;
  grid += `<text x="${W - 102}" y="${y85 - 4}" fill="#fda4af" font-size="10">Failsafe 85 °C</text>`;

  const poly = (key, color, width, fillGrad) => {
    const pts = history.map((s, i) => `${x(i).toFixed(1)},${y(s[key]).toFixed(1)}`).join(' ');
    const area = fillGrad
      ? `<polygon points="${x(0).toFixed(1)},${H - pB} ${pts} ${x(n - 1).toFixed(1)},${H - pB}" fill="url(#${fillGrad})" />`
      : '';
    return area + `<polyline fill="none" stroke="${color}" stroke-width="${width}" stroke-linejoin="round" points="${pts}" />`;
  };

  svg.innerHTML = `
    <defs>
      <linearGradient id="tempFill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#f43f5e" stop-opacity="0.25"/>
        <stop offset="100%" stop-color="#f43f5e" stop-opacity="0.0"/>
      </linearGradient>
      <linearGradient id="cpuFill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.18"/>
        <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.0"/>
      </linearGradient>
    </defs>
    ${grid}
    ${poly('disk_pct', '#818cf8', 1.6)}
    ${poly('ram_used_pct', '#f59e0b', 2.0)}
    ${poly('cpu_pct', '#38bdf8', 2.1, 'cpuFill')}
    ${poly('temp_c', '#f43f5e', 2.5, 'tempFill')}
  `;
}

function render(d) {
  const m = d.machine || {};
  const h = d.health || {};
  const st = d.stats || {};
  const latest = d.latest || {};

  document.getElementById('machine-title').textContent = `${m.manufacturer || ''} ${m.family || 'Notebook'}`.trim();
  document.getElementById('machine-spec').textContent =
    `Modelo ${m.model || '--'} • BIOS ${m.bios || '--'} • ${m.cpu || '--'} • ${m.gpu || '--'} • ${m.ssd || '--'}`;
  document.getElementById('last-update').textContent = `Atualizado: ${d.generated_at_local || '--'}`;

  const score = Number(h.overall_score || 0);
  const arc = document.getElementById('gauge-arc');
  arc.style.strokeDashoffset = (402.1 * (1 - Math.max(0, Math.min(100, score)) / 100)).toFixed(1);
  const col = statusColor(h.overall_status);
  document.getElementById('g-stop1').setAttribute('stop-color', col);
  document.getElementById('g-stop2').setAttribute('stop-color', h.overall_status === 'saudavel' ? '#38bdf8' : col);
  document.getElementById('score-num').textContent = score.toFixed(0);
  const badge = document.getElementById('score-badge');
  badge.textContent = (h.overall_status || 'saudavel').toUpperCase();
  badge.className = 'gauge-status st-' + (h.overall_status || 'saudavel');
  document.getElementById('score-summary').textContent = h.summary || '';

  const alerts = h.replacement_alerts || [];
  const pill = document.getElementById('alerts-pill');
  pill.textContent = alerts.length ? `${alerts.length} alerta(s) de limite` : 'Sem alertas críticos';
  pill.className = 'gauge-status ' + (alerts.some((a) => a.severity === 'alta') ? 'st-critico' : alerts.length ? 'st-atencao' : 'st-saudavel');

  const ac = document.getElementById('alerts-container');
  ac.innerHTML = !alerts.length
    ? '<div class="alert-item" style="border-left:4px solid var(--emerald);"><div class="alert-comp" style="color:#6ee7b7;">Hardware dentro dos limites nominais</div><div class="alert-detail" style="margin-top:4px;">Qualquer peça próxima do desgaste crítico ou gargalo será sinalizada aqui.</div></div>'
    : alerts.map((a) => `
      <div class="alert-item ${esc(a.severity)}">
        <div class="alert-top">
          <span class="alert-comp">${esc(a.component)}</span>
          <span class="gauge-status ${a.severity === 'alta' ? 'st-critico' : 'st-atencao'}">${esc(a.urgency)}</span>
        </div>
        <div class="alert-headline">${esc(a.headline)}</div>
        <div class="alert-detail">${esc(a.detail)}</div>
        <div class="alert-part"><strong>Peça / Ação recomendada:</strong> ${esc(a.suggested_part)}</div>
      </div>
    `).join('');

  document.getElementById('stat-temp').textContent = st.temp_avg_c != null ? `${st.temp_avg_c} °C` : '-- °C';
  document.getElementById('stat-temp-sub').textContent = `Pico ${st.temp_max_c ?? '--'} °C • Throttling: ${st.throttle_events ?? 0}`;
  document.getElementById('stat-cpu').textContent = `${st.cpu_avg_pct ?? 0} %`;
  document.getElementById('stat-cpu-sub').textContent = `Pico ${st.cpu_max_pct ?? 0}% • ${st.sample_count ?? 0} amostras`;
  document.getElementById('stat-ram').textContent = `${st.ram_avg_pct ?? 0} %`;
  document.getElementById('stat-ram-sub').textContent = `Pico ${st.ram_max_pct ?? 0}% • Commit ${latest.ram_commit_gb ?? '--'} GB`;
  document.getElementById('stat-io').textContent = `${st.gpu_avg_pct ?? 0}% / ${st.disk_avg_pct ?? 0}%`;
  document.getElementById('stat-io-sub').textContent = `SSD livre: ${latest.disk_free_gb ?? '--'} GB`;

  const cg = document.getElementById('components-grid');
  cg.innerHTML = (h.components || []).map((c) => {
    const colC = statusColor(c.status);
    const filled = Math.round((c.score || 0) / 10);
    let segs = '';
    for (let i = 0; i < 10; i++) {
      segs += `<div class="seg" style="background:${i < filled ? colC : 'rgba(148,163,184,0.14)'}"></div>`;
    }
    const chips = Object.entries(c.metrics || {}).map(([k, v]) =>
      `<span class="kv-chip">${esc(k.replace(/_/g, ' '))}: <strong>${esc(v)}</strong></span>`
    ).join('');
    return `
      <div class="comp-card">
        <div class="comp-head">
          <div>
            <div class="comp-title">${esc(c.name)}</div>
            <div class="comp-model">${esc(c.model)}</div>
          </div>
          <div class="comp-score" style="color:${colC}">${Number(c.score) || 0}<span>/100</span></div>
        </div>
        <div class="seg-bar">${segs}</div>
        <div class="kv-grid">${chips}</div>
        <div class="comp-rec">${esc(c.recommendation)}</div>
      </div>
    `;
  }).join('');

  drawHistoryChart(d.history);

  const b = d.benchmarks || {};
  const base = b.latest_baseline;
  const opt = b.latest_optimized;
  const deltas = b.deltas || {};
  document.getElementById('compare-box').innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
      <strong style="font-size:0.88rem;">Comparativo Antes vs. Depois das Otimizações</strong>
      <span class="panel-sub">${(b.sessions || []).length} sessão(ões) registrada(s)</span>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;font-size:0.82rem;color:var(--ink-2);">
      <div><strong style="color:var(--amber);">Antes (Baseline):</strong><br>${base ? `Temp ${esc(base.avg_temp_c ?? '--')} °C • RAM ${esc(base.avg_ram_pct ?? '--')}% • Clock ${esc(base.avg_cpu_freq_mhz ?? '--')} MHz` : 'Sem baseline'}</div>
      <div><strong style="color:var(--emerald);">Depois (Otimizado):</strong><br>${opt ? `Temp ${esc(opt.avg_temp_c ?? '--')} °C • RAM ${esc(opt.avg_ram_pct ?? '--')}% • Clock ${esc(opt.avg_cpu_freq_mhz ?? '--')} MHz` : 'Inicie uma captura no Agente IA para comparar'}</div>
    </div>
    ${deltas.avg_temp_delta_c != null ? `<div style="margin-top:8px;font-size:0.82rem;color:#6ee7b7;font-weight:600;">Ganho medido: Temp ${deltas.avg_temp_delta_c > 0 ? '+' : ''}${esc(deltas.avg_temp_delta_c)} °C | RAM ${esc(deltas.avg_ram_delta_pct ?? '--')}%</div>` : ''}
  `;

  if (d.scheduler) {
    schedState = d.scheduler;
    document.getElementById('sched-interval').value = String(schedState.interval_minutes);
    const btn = document.getElementById('sched-toggle');
    btn.textContent = schedState.enabled ? 'Agendador: ON' : 'Agendador: OFF';
    btn.style.borderColor = schedState.enabled ? 'var(--emerald)' : 'var(--crimson)';
  }

  const rl = document.getElementById('reports-list');
  const reps = d.saved_reports || [];
  rl.innerHTML = reps.length ? reps.map((r) => `
    <div class="rep-row">
      <div>
        <strong>${esc(r.generated_at)} • Score ${esc(r.overall_score)}/100</strong>
        <small>Temp ${esc(r.temp_avg_c ?? '--')} °C • RAM ${esc(r.ram_avg_pct ?? '--')}% • ${Number(r.alerts_count) || 0} alerta(s)</small>
      </div>
      <div class="rep-links">
        <a href="/reports/${encodeURIComponent(r.html_file)}" target="_blank">HTML / PDF</a>
        <a href="/reports/${encodeURIComponent(r.md_file)}" target="_blank">MD</a>
      </div>
    </div>
  `).join('') : '<div class="panel-sub">Nenhum relatório salvo ainda.</div>';
}

async function loadDashboard() {
  try {
    const res = await fetch('/api/dashboard');
    if (res.status === 401) {
      window.location.href = '/login';
      return;
    }
    render(await res.json());
  } catch (e) {
    // Reconexão automática no próximo tick
  }
}

async function generateNow() {
  const res = await fetch('/api/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tag: 'manual' }),
  });
  const r = await res.json();
  toast(r.ok ? `Relatório gerado: ${r.files.html} (Score ${r.overall_score}/100)` : 'Erro ao gerar relatório');
  loadDashboard();
}

async function updateScheduler() {
  const mins = Number(document.getElementById('sched-interval').value || 30);
  await fetch('/api/scheduler', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ interval_minutes: mins, enabled: schedState.enabled }),
  });
  toast(`Relatórios configurados a cada ${mins} min.`);
  loadDashboard();
}

async function toggleScheduler() {
  await fetch('/api/scheduler', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: !schedState.enabled }),
  });
  toast(!schedState.enabled ? 'Agendador ativado.' : 'Agendador pausado.');
  loadDashboard();
}

loadDashboard();
setInterval(loadDashboard, 6000);
