"""
Interface de Linha de Comando (CLI) interativa do Agente de IA Térmico e de Desempenho.
Permite operar o agente em modo ultraleve direto no terminal (com dry-run, perfis, aprovações e factory reset).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.ai_engine import ThermalAIAgent


def print_status(agent: ThermalAIAgent) -> None:
    st = agent.get_full_state()
    t = st["telemetry"]
    h = st["health"] or {}
    print("\n" + "=" * 72)
    print(f" THERMAL AI AGENT  |  Host: IdeaPad Slim 3 15IRH10  |  Admin: {'SIM' if st['is_admin'] else 'NAO'}")
    print("=" * 72)
    print(f" Modo Execucao : {'SIMULACAO (DRY-RUN)' if st['dry_run'] else 'ATIVO (APLICANDO)'}  |  IA Adaptativa: {'ON' if st['auto_mode'] else 'OFF'}")
    print(f" Perfil Ativo  : {st['active_profile']['name']} (AC max {st['active_profile']['max_proc_ac']}% / DC max {st['active_profile']['max_proc_dc']}%)")
    print(f" Failsafe 85C  : {'!!! ATIVO !!!' if st['failsafe']['active'] else 'Normal (Monitorando)'}")
    print(f" Raciocinio IA : {st['ai_reasoning']}")
    print("-" * 72)
    temp_str = f"{t.get('temp_c'):.1f} C ({t.get('temp_source')})" if t.get("temp_c") is not None else "N/D"
    fan_str = f"{t.get('fan_rpm')} RPM" if t.get("fan_rpm") is not None else "EC Automatico (requer Admin/WMI)"
    print(f" Temperatura   : {temp_str}")
    print(f" CPU           : {t.get('cpu_pct')}% uso | {t.get('cpu_freq_mhz')} MHz | Turbo: {'SIM' if t.get('turbo_active') else 'NAO'} | ~{t.get('est_package_power_w')} W est.")
    print(f" GPU Integrada : {t.get('gpu_pct')}%  |  Ventoinha: {fan_str}")
    print(f" Memoria RAM   : {t.get('ram_used_pct')}% ({t.get('ram_avail_mb')} MB livres | Commit {t.get('ram_commit_gb')}/{t.get('ram_commit_limit_gb')} GB)")
    print(f" Disco NVMe    : {t.get('disk_pct')}% ativo ({t.get('disk_rw_mbps')} MB/s) | Livre: {t.get('disk_free_gb')} GB")
    print(f" Energia       : {'Tomada AC' if t.get('on_ac') else 'Bateria'} ({t.get('battery_pct')}%) | App em Foco: {t.get('fg_process')} [{t.get('fg_category')}]")
    print("-" * 72)
    print(f" Saude Geral   : {h.get('overall_score', '--')}/100 ({str(h.get('overall_status', '--')).upper()})")
    alerts = h.get("replacement_alerts") or []
    if alerts:
        print(" ALERTAS DE LIMITE / TROCA DE PECAS:")
        for a in alerts:
            print(f"   [!] {a['component']} ({a['severity'].upper()}): {a['headline']}")
    approvals = st.get("approvals_pending") or []
    if approvals:
        print(f" APROVACOES HUMANAS PENDENTES: {len(approvals)} (digite 'approvals')")
    print("=" * 72)


def interactive_cli(dry_run: bool = True) -> None:
    agent = ThermalAIAgent(dry_run=dry_run, auto_mode=True)
    agent.start_background_loop()
    print_status(agent)
    print("Comandos: status | quiet | balanced | performance | auto | live | dryrun | approvals | approve <id> | reject <id> | reset | quit")

    try:
        while True:
            cmd = input("\nthermal-ai> ").strip()
            if not cmd:
                continue
            parts = cmd.split()
            verb = parts[0].lower()

            if verb in {"quit", "exit", "q"}:
                break
            elif verb == "status":
                agent.step(force_deep=True, force_health=True)
                print_status(agent)
            elif verb in {"quiet", "balanced", "performance"}:
                res = agent.set_profile(verb, manual=True)
                print(res)
            elif verb == "auto":
                print(agent.set_auto_mode(True))
            elif verb == "dryrun":
                print(agent.set_dry_run(True))
            elif verb == "live":
                confirm = input("Confirmar desativar Dry-Run e aplicar otimizacoes seguras? (sim/nao): ").strip().lower()
                if confirm == "sim":
                    print(agent.set_dry_run(False))
                else:
                    print("Mantido em Modo Simulacao (Dry-Run).")
            elif verb == "approvals":
                items = agent.storage.get_approvals(status="pending")
                if not items:
                    print("Nenhuma aprovacao humana pendente.")
                for it in items:
                    print(f"  #{it['id']} [{it['risk_level']}] {it['title']}\n     {it['description']}\n     Cmd: {it['command_preview']}")
            elif verb == "approve" and len(parts) > 1:
                print(agent.approve_action(int(parts[1]), True))
            elif verb == "reject" and len(parts) > 1:
                print(agent.approve_action(int(parts[1]), False))
            elif verb == "reset":
                confirm = input("Restaurar Padrao de Fabrica agora? Digite 'RESTAURAR' para confirmar (ou Enter para simular): ").strip()
                res = agent.guardrails.restore_factory_defaults(execute=(confirm == "RESTAURAR"))
                print(res)
            else:
                print("Comando desconhecido. Use: status | quiet | balanced | performance | auto | live | dryrun | approvals | reset | quit")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        agent.stop_background_loop()
        print("Agente encerrado.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CLI do Agente de IA Termico")
    parser.add_argument("--once", action="store_true", help="Mostra um snapshot e encerra")
    parser.add_argument("--live", action="store_true", help="Inicia em modo ativo (fora do Dry-Run)")
    args = parser.parse_args()
    if args.once:
        ag = ThermalAIAgent(dry_run=not args.live, auto_mode=True)
        print_status(ag)
    else:
        interactive_cli(dry_run=not args.live)
