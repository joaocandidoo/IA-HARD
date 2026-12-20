"""Gera relatórios periódicos de saúde de hardware em HTML portátil (PDF), Markdown e JSON."""

from __future__ import annotations

import html
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.benchmark_logger import BenchmarkLogger
from agent.config import DIAGNOSTICS_PATH, REPORTS_DIR
from agent.health_advisor import HardwareHealthAdvisor
from agent.storage import AgentStorage
from agent.telemetry import TelemetryCollector

log = logging.getLogger(__name__)


def _sanitize_tag(tag: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "", (tag or "").strip())
    return cleaned[:24] or "auto"


def _build_svg_trend(history: list[dict[str, Any]]) -> str:
    if len(history) < 2:
        return ""
    w, hh, pad = 680, 160, 16
    n = len(history)

    def pts(key: str) -> str:
        coords = []
        for i, s in enumerate(history):
            x = pad + (i / (n - 1)) * (w - pad * 2)
            val = max(0.0, min(100.0, float(s.get(key) or 0.0)))
            y = hh - pad - (val / 100.0) * (hh - pad * 2)
            coords.append(f"{x:.1f},{y:.1f}")
        return " ".join(coords)

    y85 = hh - pad - 0.85 * (hh - pad * 2)
    return (
        f'<line x1="{pad}" y1="{y85:.1f}" x2="{w - pad}" y2="{y85:.1f}" '
        'stroke="#f43f5e" stroke-opacity="0.45" stroke-dasharray="5,5"/>'
        f'<polyline fill="none" stroke="#f59e0b" stroke-width="2.2" points="{pts("ram_used_pct")}"/>'
        f'<polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="{pts("cpu_pct")}"/>'
        f'<polyline fill="none" stroke="#f43f5e" stroke-width="2.5" points="{pts("temp_c")}"/>'
    )


class HardwareReportGenerator:
    def __init__(self) -> None:
        self.storage = AgentStorage()
        self.advisor = HardwareHealthAdvisor()
        self.benchmarks = BenchmarkLogger(self.storage)
        self.reports_dir = REPORTS_DIR
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def _load_diagnostics(self) -> dict[str, Any]:
        if not DIAGNOSTICS_PATH.exists():
            return {}
        try:
            return json.loads(DIAGNOSTICS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Falha ao carregar diagnóstico: %s", exc)
            return {}

    def build_report_payload(self, refresh_if_empty: bool = True, persist_health: bool = True) -> dict[str, Any]:
        diag = self._load_diagnostics()
        recent = self.storage.get_recent_telemetry(limit=180)
        if not recent and refresh_if_empty:
            sample = TelemetryCollector().collect(force_deep=True)
            self.storage.insert_telemetry(sample)
            recent = [sample]

        latest = recent[-1] if recent else {}
        health = self.advisor.evaluate(latest, recent, diag)
        if persist_health:
            self.storage.save_health_snapshot(health)

        def _vals(key: str) -> list[float]:
            return [float(s[key]) for s in recent if s.get(key) is not None]

        temps, cpus, rams, gpus, disks = _vals("temp_c"), _vals("cpu_pct"), _vals("ram_used_pct"), _vals("gpu_pct"), _vals("disk_pct")
        stats = {
            "sample_count": len(recent),
            "temp_avg_c": round(sum(temps) / len(temps), 1) if temps else None,
            "temp_max_c": round(max(temps), 1) if temps else None,
            "temp_min_c": round(min(temps), 1) if temps else None,
            "cpu_avg_pct": round(sum(cpus) / len(cpus), 1) if cpus else 0.0,
            "cpu_max_pct": round(max(cpus), 1) if cpus else 0.0,
            "ram_avg_pct": round(sum(rams) / len(rams), 1) if rams else 0.0,
            "ram_max_pct": round(max(rams), 1) if rams else 0.0,
            "gpu_avg_pct": round(sum(gpus) / len(gpus), 1) if gpus else 0.0,
            "disk_avg_pct": round(sum(disks) / len(disks), 1) if disks else 0.0,
            "throttle_events": sum(1 for s in recent if int(s.get("throttle_reasons") or 0) > 0),
            "failsafe_events": sum(1 for s in recent if s.get("failsafe_active")),
        }

        hw = diag.get("hardware") or {}
        comp = hw.get("computer") or {}
        cpus_hw = hw.get("cpu") or []
        gpus_hw = hw.get("gpus") or []
        disks_hw = hw.get("disks") or []
        os_hw = hw.get("os") or {}

        machine = {
            "host": diag.get("host", "DESKTOP"),
            "manufacturer": comp.get("Manufacturer", ""),
            "family": comp.get("SystemFamily", "Notebook"),
            "model": comp.get("Model", "--"),
            "bios": (hw.get("bios") or {}).get("SMBIOSBIOSVersion", "--"),
            "os": f"{os_hw.get('Caption', 'Windows')} (Build {os_hw.get('BuildNumber', '--')})",
            "cpu": cpus_hw[0].get("Name") if isinstance(cpus_hw, list) and cpus_hw else "CPU",
            "gpu": gpus_hw[0].get("Name") if isinstance(gpus_hw, list) and gpus_hw else "GPU",
            "ssd": disks_hw[0].get("Model") if isinstance(disks_hw, list) and disks_hw else "SSD",
        }

        return {
            "generated_at_local": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "machine": machine,
            "latest": latest,
            "stats": stats,
            "health": health,
            "health_history": self.storage.get_health_history(limit=30),
            "history": recent[-80:],
            "benchmarks": self.benchmarks.get_comparison_summary(),
            "recent_actions": self.storage.get_recent_actions(limit=15),
            "security_and_locks": diag.get("security_and_locks") or {},
        }

    def render_markdown(self, payload: dict[str, Any]) -> str:
        m, h, st = payload["machine"], payload["health"], payload["stats"]
        alerts = h.get("replacement_alerts") or []

        lines = [
            "# Relatório de Saúde de Hardware & Controle Térmico",
            f"**Gerado em:** {payload['generated_at_local']}  ",
            f"**Equipamento:** {m['manufacturer']} {m['family']} (`{m['model']}`, BIOS `{m['bios']}`)  ",
            f"**SO:** {m['os']} | **CPU:** {m['cpu']} | **GPU:** {m['gpu']} | **SSD:** {m['ssd']}",
            "",
            f"## Resumo Executivo — Score Geral: **{h['overall_score']}/100** (`{h['overall_status'].upper()}`)",
            f"> {h['summary']}",
            "",
            "| Métrica | Média | Máximo | Info |",
            "|---|---:|---:|---|",
            f"| Temperatura | {st['temp_avg_c']} °C | {st['temp_max_c']} °C | Min {st['temp_min_c']} °C (Throttling: {st['throttle_events']}) |",
            f"| CPU | {st['cpu_avg_pct']}% | {st['cpu_max_pct']}% | Amostras: {st['sample_count']} |",
            f"| RAM | {st['ram_avg_pct']}% | {st['ram_max_pct']}% | Commit: {payload['latest'].get('ram_commit_gb', '--')} GB |",
            f"| GPU / Disco | GPU {st['gpu_avg_pct']}% | Disco {st['disk_avg_pct']}% | Failsafe 85 °C: {st['failsafe_events']} |",
            "",
            "## Alertas de Limite e Substituição de Peças",
        ]

        if not alerts:
            lines.append("- **Nenhuma peça próxima do limite crítico.**")
        else:
            for a in alerts:
                lines.extend(
                    [
                        f"### [{a['severity'].upper()}] {a['component']} — {a['urgency']}",
                        f"- **Diagnóstico:** {a['headline']}",
                        f"- **Análise:** {a['detail']}",
                        f"- **Peça / Ação:** {a['suggested_part']}",
                        "",
                    ]
                )

        lines.extend(["## Saúde por Componente", "| Componente | Modelo | Score | Status | Recomendação |", "|---|---|---:|---|---|"])
        for c in h.get("components") or []:
            lines.append(f"| {c['name']} | {c['model']} | {c['score']}/100 | `{c['status'].upper()}` | {c['recommendation']} |")

        b = payload.get("benchmarks") or {}
        base, opt = b.get("latest_baseline"), b.get("latest_optimized")
        lines.extend(["", "## Comparativo Antes vs. Depois"])
        if base:
            lines.append(f"- **Antes:** Temp `{base.get('avg_temp_c')} °C`, RAM `{base.get('avg_ram_pct')}%`, Clock `{base.get('avg_cpu_freq_mhz')} MHz`")
        if opt:
            lines.append(f"- **Depois:** Temp `{opt.get('avg_temp_c')} °C`, RAM `{opt.get('avg_ram_pct')}%`, Clock `{opt.get('avg_cpu_freq_mhz')} MHz`")
        if not base and not opt:
            lines.append("- Sem sessões comparativas registradas.")
        return "\n".join(lines) + "\n"

    def render_standalone_html(self, payload: dict[str, Any]) -> str:
        """Mantém CSS embutido de propósito para que o HTML exportado abra offline/PDF sem quebrar."""
        m, h, st = payload["machine"], payload["health"], payload["stats"]
        alerts = h.get("replacement_alerts") or []
        score = float(h.get("overall_score", 0))
        circ = 2 * 3.14159 * 54
        dash_offset = circ * (1 - max(0.0, min(100.0, score)) / 100.0)
        score_color = "#f43f5e" if score < 65 else ("#f59e0b" if score < 85 else "#10b981")

        svg_lines = _build_svg_trend(payload.get("history") or [])

        if not alerts:
            alerts_html = '<div class="ok-box">Nenhuma peça atingiu ou se aproximou do limite crítico.</div>'
        else:
            alerts_html = "".join(
                f"""<div class="alert-card {'sev-high' if a['severity'] == 'alta' else 'sev-med'}">
                  <div class="alert-head"><strong>{html.escape(a['component'])}</strong><span class="tag">{html.escape(a['urgency'])}</span></div>
                  <div class="alert-title">{html.escape(a['headline'])}</div>
                  <p>{html.escape(a['detail'])}</p>
                  <div class="part-rec">Recomendação: <strong>{html.escape(a['suggested_part'])}</strong></div>
                </div>"""
                for a in alerts
            )

        comp_cards = ""
        for c in h.get("components") or []:
            col = "#f43f5e" if c["status"] == "critico" else ("#f59e0b" if c["status"] == "atencao" else "#10b981")
            metrics = " • ".join(f"{html.escape(k.replace('_', ' '))}: <strong>{html.escape(str(v))}</strong>" for k, v in (c.get("metrics") or {}).items())
            comp_cards += (
                f'<div class="comp-card"><div class="comp-top"><div>'
                f'<div class="comp-name">{html.escape(c["name"])}</div>'
                f'<div class="comp-model">{html.escape(c["model"])}</div></div>'
                f'<div class="comp-score" style="color:{col}">{c["score"]}<span>/100</span></div></div>'
                f'<div class="meter"><div style="width:{c["score"]}%;background:{col}"></div></div>'
                f'<div class="comp-metrics">{metrics}</div>'
                f'<div class="comp-rec">{html.escape(c["recommendation"])}</div></div>'
            )

        temp_avg = st["temp_avg_c"] if st["temp_avg_c"] is not None else "--"
        temp_max = st["temp_max_c"] if st["temp_max_c"] is not None else "--"

        return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<title>Relatório — {html.escape(m['family'])} ({html.escape(payload['generated_at_local'])})</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #070b14; color: #e2e8f0; padding: 32px; line-height: 1.5; font-variant-numeric: tabular-nums; }}
  .sheet {{ max-width: 1080px; margin: 0 auto; }}
  .hero {{ display: grid; grid-template-columns: 1fr 190px; gap: 24px; align-items: center; background: linear-gradient(135deg, #0f172a, #16223a); border: 1px solid rgba(148,163,184,0.18); border-radius: 20px; padding: 28px 32px; margin-bottom: 22px; }}
  .eyebrow {{ font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.12em; color: #38bdf8; font-weight: 700; }}
  h1 {{ font-size: 1.85rem; letter-spacing: -0.03em; margin: 6px 0 8px; color: #fff; }}
  .meta {{ font-size: 0.86rem; color: #94a3b8; }}
  .summary {{ margin-top: 12px; font-size: 0.94rem; color: #cbd5e1; }}
  .gauge-wrap {{ position: relative; width: 150px; height: 150px; margin: 0 auto; }}
  .gauge-label {{ position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }}
  .gauge-label strong {{ font-size: 1.9rem; color: #fff; }}
  .gauge-label span {{ font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.08em; color: {score_color}; font-weight: 700; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 22px; }}
  .kpi {{ background: #0d1322; border: 1px solid rgba(148,163,184,0.14); border-radius: 14px; padding: 16px 18px; }}
  .kpi small {{ font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.08em; color: #94a3b8; }}
  .kpi b {{ display: block; font-size: 1.55rem; color: #fff; margin: 4px 0; }}
  .kpi span {{ font-size: 0.78rem; color: #64748b; }}
  section {{ background: #0d1322; border: 1px solid rgba(148,163,184,0.14); border-radius: 16px; padding: 22px 24px; margin-bottom: 20px; }}
  h2 {{ font-size: 1.05rem; margin-bottom: 14px; color: #f8fafc; }}
  .alert-card {{ padding: 16px 18px; border-radius: 12px; background: #131c31; border: 1px solid rgba(148,163,184,0.16); margin-bottom: 12px; }}
  .sev-high {{ border-left: 5px solid #f43f5e; }} .sev-med {{ border-left: 5px solid #f59e0b; }}
  .alert-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
  .tag {{ font-size: 0.72rem; padding: 3px 10px; border-radius: 999px; background: rgba(244,63,94,0.16); color: #fda4af; font-weight: 600; }}
  .alert-title {{ font-weight: 600; color: #fff; margin-bottom: 5px; }}
  .alert-card p {{ font-size: 0.85rem; color: #94a3b8; }}
  .part-rec {{ margin-top: 8px; font-size: 0.82rem; color: #7dd3fc; }}
  .ok-box {{ padding: 14px; border-radius: 10px; background: rgba(16,185,129,0.12); color: #6ee7b7; border: 1px solid rgba(16,185,129,0.3); }}
  .grid-comp {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; }}
  .comp-card {{ background: #111a2e; border: 1px solid rgba(148,163,184,0.12); border-radius: 12px; padding: 15px 17px; }}
  .comp-top {{ display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 10px; }}
  .comp-name {{ font-weight: 700; color: #f8fafc; }} .comp-model {{ font-size: 0.78rem; color: #94a3b8; }}
  .comp-score {{ font-size: 1.35rem; font-weight: 700; }} .comp-score span {{ font-size: 0.75rem; color: #64748b; }}
  .meter {{ height: 6px; border-radius: 999px; background: rgba(148,163,184,0.16); overflow: hidden; margin-bottom: 10px; }}
  .meter > div {{ height: 100%; border-radius: 999px; }}
  .comp-metrics {{ font-size: 0.78rem; color: #cbd5e1; margin-bottom: 6px; }}
  .comp-rec {{ font-size: 0.79rem; color: #94a3b8; }}
  .chart {{ background: #080d18; border-radius: 12px; padding: 10px; border: 1px solid rgba(148,163,184,0.12); }}
  footer {{ text-align: center; color: #64748b; font-size: 0.76rem; margin-top: 16px; }}
  @media print {{
    body {{ background: #fff; color: #0f172a; padding: 12px; }}
    .hero, section, .kpi, .comp-card, .alert-card {{ background: #fff !important; color: #0f172a !important; border-color: #cbd5e1 !important; }}
    h1, h2, .comp-name, .kpi b, .gauge-label strong, .alert-title {{ color: #0f172a !important; }}
  }}
</style>
</head>
<body>
<div class="sheet">
  <div class="hero">
    <div>
      <div class="eyebrow">Hardware Health &amp; Thermal Report</div>
      <h1>{html.escape(m['manufacturer'])} {html.escape(m['family'])}</h1>
      <div class="meta">Modelo {html.escape(m['model'])} • BIOS {html.escape(m['bios'])} • {html.escape(m['cpu'])} • {html.escape(payload['generated_at_local'])}</div>
      <div class="summary">{html.escape(h['summary'])}</div>
    </div>
    <div class="gauge-wrap">
      <svg viewBox="0 0 130 130">
        <circle cx="65" cy="65" r="54" fill="none" stroke="rgba(148,163,184,0.16)" stroke-width="11"/>
        <circle cx="65" cy="65" r="54" fill="none" stroke="{score_color}" stroke-width="11" stroke-linecap="round"
          stroke-dasharray="{circ:.1f}" stroke-dashoffset="{dash_offset:.1f}" transform="rotate(-90 65 65)"/>
      </svg>
      <div class="gauge-label"><strong>{score:.0f}</strong><span>{html.escape(h['overall_status'])}</span></div>
    </div>
  </div>
  <div class="kpis">
    <div class="kpi"><small>Temperatura Média</small><b>{temp_avg} °C</b><span>Pico {temp_max} °C • Failsafe: {st['failsafe_events']}</span></div>
    <div class="kpi"><small>Carga Média CPU</small><b>{st['cpu_avg_pct']}%</b><span>Pico {st['cpu_max_pct']}% • {st['sample_count']} amostras</span></div>
    <div class="kpi"><small>Pressão de RAM</small><b>{st['ram_avg_pct']}%</b><span>Pico {st['ram_max_pct']}% • Commit {payload['latest'].get('ram_commit_gb', '--')} GB</span></div>
    <div class="kpi"><small>GPU &amp; Disco NVMe</small><b>{st['gpu_avg_pct']}% / {st['disk_avg_pct']}%</b><span>Throttling: {st['throttle_events']}</span></div>
  </div>
  <section><h2>Alertas de Limite e Substituição de Peças</h2>{alerts_html}</section>
  <section><h2>Saúde por Componente</h2><div class="grid-comp">{comp_cards}</div></section>
  <section><h2>Tendência Histórica (Temp °C • CPU % • RAM %)</h2><div class="chart"><svg viewBox="0 0 680 160" style="width:100%;height:160px;display:block;">{svg_lines}</svg></div></section>
  <footer>Hardware Health Reporter • Thermal AI Agent</footer>
</div>
</body>
</html>"""

    def generate_and_save(self, tag: str = "auto") -> dict[str, Any]:
        payload = self.build_report_payload(refresh_if_empty=True, persist_health=True)
        safe_tag = _sanitize_tag(tag)
        base_name = f"relatorio_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_tag}"

        html_path = self.reports_dir / f"{base_name}.html"
        md_path = self.reports_dir / f"{base_name}.md"
        json_path = self.reports_dir / f"{base_name}.json"

        html_path.write_text(self.render_standalone_html(payload), encoding="utf-8")
        md_path.write_text(self.render_markdown(payload), encoding="utf-8")
        json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

        return {
            "ok": True,
            "id": base_name,
            "generated_at": payload["generated_at_local"],
            "overall_score": payload["health"]["overall_score"],
            "overall_status": payload["health"]["overall_status"],
            "alerts_count": len(payload["health"].get("replacement_alerts") or []),
            "files": {"html": html_path.name, "md": md_path.name, "json": json_path.name},
        }

    def list_saved_reports(self, limit: int = 30) -> list[dict[str, Any]]:
        items = []
        for jf in sorted(self.reports_dir.glob("relatorio_*.json"), reverse=True)[:limit]:
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("Relatório corrompido ignorado (%s): %s", jf.name, exc)
                continue
            base = jf.stem
            health = data.get("health") or {}
            stats = data.get("stats") or {}
            items.append(
                {
                    "id": base,
                    "generated_at": data.get("generated_at_local", ""),
                    "overall_score": health.get("overall_score", 0),
                    "overall_status": health.get("overall_status", "saudavel"),
                    "alerts_count": len(health.get("replacement_alerts") or []),
                    "temp_avg_c": stats.get("temp_avg_c"),
                    "ram_avg_pct": stats.get("ram_avg_pct"),
                    "html_file": f"{base}.html",
                    "md_file": f"{base}.md",
                }
            )
        return items
