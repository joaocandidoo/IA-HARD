"""Interface de linha de comando (CLI) para operar o Thermal AI Agent no terminal."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.ai_engine import ThermalAIAgent

_HELP_TEXT = "Comandos: status | quiet | balanced | performance | auto | live | dryrun | approvals | approve <id> | reject <id> | reset | quit"


def print_status(agent: ThermalAIAgent) -> None:
    st = agent.get_full_state()
    t = st["telemetry"]
    h = st["health"] or {}
    temp_str = f"{t['temp_c']:.1f} C ({t.get('temp_source')})" if t.get("temp_c") is not None else "N/D"
    fan_str = f"{t['fan_rpm']} RPM" if t.get("fan_rpm") is not None else "EC automatico (requer Admin/WMI)"

    print("\n" + "=" * 72)
    print(f" THERMAL AI AGENT  |  Admin: {'SIM' if st['is_admin'] else 'NAO'}  |  Modo: {'DRY-RUN' if st['dry_run'] else 'ATIVO'}")
    print("=" * 72)
    print(f" Perfil Ativo  : {st['active_profile']['name']} (AC {st['active_profile']['max_proc_ac']}% / DC {st['active_profile']['max_proc_dc']}%) | Auto: {'ON' if st['auto_mode'] else 'OFF'}")
    print(f" Failsafe 85C  : {'ATIVO' if st['failsafe']['active'] else 'Normal'}")
    print(f" Decisao       : {st['ai_reasoning']}")
    print("-" * 72)
    print(f" Temperatura   : {temp_str}")
    print(f" CPU           : {t.get('cpu_pct')}% | {t.get('cpu_freq_mhz')} MHz | Turbo: {'SIM' if t.get('turbo_active') else 'NAO'} | ~{t.get('est_package_power_w')} W est.")
    print(f" GPU / Cooler  : GPU {t.get('gpu_pct')}% | Ventoinha: {fan_str}")
    print(f" Memoria RAM   : {t.get('ram_used_pct')}% ({t.get('ram_avail_mb')} MB livres | Commit {t.get('ram_commit_gb')}/{t.get('ram_commit_limit_gb')} GB)")
    print(f" Disco NVMe    : {t.get('disk_pct')}% ({t.get('disk_rw_mbps')} MB/s) | Livre: {t.get('disk_free_gb')} GB")
    print(f" Energia       : {'Tomada AC' if t.get('on_ac') else 'Bateria'} ({t.get('battery_pct')}%) | Foco: {t.get('fg_process')} [{t.get('fg_category')}]")
    print("-" * 72)
    print(f" Saude Geral   : {h.get('overall_score', '--')}/100 ({str(h.get('overall_status', '--')).upper()})")
    for a in h.get("replacement_alerts") or []:
        print(f"   [!] {a['component']} ({a['severity'].upper()}): {a['headline']}")
    approvals = st.get("approvals_pending") or []
    if approvals:
        print(f" Aprovacoes pendentes: {len(approvals)} (digite 'approvals')")
    print("=" * 72)


def interactive_cli(dry_run: bool = True) -> None:
    agent = ThermalAIAgent(dry_run=dry_run, auto_mode=True)
    agent.start_background_loop()
    print_status(agent)
    print(_HELP_TEXT)

    try:
        while True:
            cmd = input("\nthermal-ai> ").strip()
            if not cmd:
                continue
            parts = cmd.split()
            verb = parts[0].lower()

            if verb in {"quit", "exit", "q"}:
                break
            if verb == "status":
                agent.step(force_deep=True, force_health=True)
                print_status(agent)
            elif verb in {"quiet", "balanced", "performance"}:
                print(agent.set_profile(verb, manual=True))
            elif verb == "auto":
                print(agent.set_auto_mode(True))
            elif verb == "dryrun":
                print(agent.set_dry_run(True))
            elif verb == "live":
                if input("Desativar Dry-Run e aplicar otimizacoes seguras? (sim/nao): ").strip().lower() == "sim":
                    print(agent.set_dry_run(False))
                else:
                    print("Mantido em Dry-Run.")
            elif verb == "approvals":
                items = agent.storage.get_approvals(status="pending")
                if not items:
                    print("Nenhuma aprovacao pendente.")
                for it in items:
                    print(f"  #{it['id']} [{it['risk_level']}] {it['title']}\n     {it['description']}\n     Cmd: {it['command_preview']}")
            elif verb in {"approve", "reject"} and len(parts) > 1 and parts[1].isdigit():
                print(agent.approve_action(int(parts[1]), verb == "approve"))
            elif verb == "reset":
                confirm = input("Digite 'RESTAURAR' para aplicar ou Enter para simular: ").strip()
                print(agent.guardrails.restore_factory_defaults(execute=(confirm == "RESTAURAR")))
            else:
                print(_HELP_TEXT)
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        agent.stop_background_loop()
        print("Agente encerrado.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CLI do Thermal AI Agent")
    parser.add_argument("--once", action="store_true", help="Mostra um snapshot e encerra")
    parser.add_argument("--live", action="store_true", help="Inicia fora do modo Dry-Run")
    args = parser.parse_args()
    if args.once:
        print_status(ThermalAIAgent(dry_run=not args.live, auto_mode=True))
    else:
        interactive_cli(dry_run=not args.live)
