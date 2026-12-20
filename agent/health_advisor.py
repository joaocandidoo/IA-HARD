"""
Motor Preditivo de Saúde de Hardware e Alerta de Limite / Troca de Peças.
Avalia continuamente cada componente físico do notebook e avisa proativamente
assim que alguma peça se aproxima ou atinge o limite crítico de desgaste ou gargalo.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


class HardwareHealthAdvisor:
    """Analisa RAM, Bateria, SSD NVMe, Refrigeração/Pasta Térmica, CPU e GPU."""

    def evaluate(
        self,
        latest_sample: dict[str, Any],
        recent_samples: list[dict[str, Any]],
        diagnostics: dict[str, Any],
    ) -> dict[str, Any]:
        components: list[dict[str, Any]] = []
        replacement_alerts: list[dict[str, Any]] = []

        hw = diagnostics.get("hardware") or {}
        samples = recent_samples if recent_samples else ([latest_sample] if latest_sample else [])

        def avg(key: str, default: float = 0.0) -> float:
            vals = [float(s[key]) for s in samples if s.get(key) is not None]
            return round(sum(vals) / len(vals), 1) if vals else default

        def peak(key: str, default: float = 0.0) -> float:
            vals = [float(s[key]) for s in samples if s.get(key) is not None]
            return round(max(vals), 1) if vals else default

        # 1. MEMÓRIA RAM
        ram_modules = hw.get("ram_modules") or []
        ram_count = len(ram_modules) if isinstance(ram_modules, list) else 1
        ram_total_gb = round((float(latest_sample.get("ram_total_mb") or 8041.0)) / 1024.0, 1)
        ram_avg = avg("ram_used_pct", float(latest_sample.get("ram_used_pct") or 0.0))
        ram_peak = peak("ram_used_pct", float(latest_sample.get("ram_used_pct") or 0.0))
        commit_gb = float(latest_sample.get("ram_commit_gb") or 0.0)
        commit_ratio = round(commit_gb / max(1.0, ram_total_gb), 2)

        ram_score = 100
        ram_status = "saudavel"
        ram_action = "Operação normal."
        if ram_total_gb <= 8.5 and ram_count <= 1:
            ram_score -= 18
        if ram_avg >= 88.0:
            ram_score -= 42
            ram_status = "critico"
            ram_action = "UPGRADE / EXPANSÃO NECESSÁRIA: RAM saturada (>88% contínua). Adicionar módulo DDR5 para 16 GB Dual-Channel."
        elif ram_avg >= 80.0 or commit_ratio >= 1.8:
            ram_score -= 28
            ram_status = "atencao"
            ram_action = "LIMITE PRÓXIMO: Memória de 8 GB Single-Channel operando no limite com paginação intensa. Recomenda-se upgrade para 16 GB DDR5."

        ram_score = max(15, min(100, ram_score))
        ram_comp = {
            "id": "ram",
            "name": "Memória RAM",
            "model": f"{ram_total_gb:.0f} GB DDR5 ({'Single-Channel' if ram_count <= 1 else f'{ram_count} módulos'})",
            "score": ram_score,
            "status": ram_status,
            "wear_or_load_pct": ram_avg,
            "metrics": {
                "uso_medio_pct": ram_avg,
                "pico_pct": ram_peak,
                "commit_gb": commit_gb,
                "razao_commit": f"{commit_ratio}x RAM física",
                "canais": "Single-Channel" if ram_count <= 1 else "Dual-Channel",
            },
            "recommendation": ram_action,
        }
        components.append(ram_comp)
        if ram_status in {"atencao", "critico"}:
            replacement_alerts.append(
                {
                    "component": "Memória RAM",
                    "severity": "alta" if ram_status == "critico" else "media",
                    "urgency": "Upgrade altamente recomendado" if ram_status == "critico" else "Planejar upgrade em breve",
                    "headline": f"RAM de {ram_total_gb:.0f} GB no limite ({ram_avg:.0f}% média | {commit_gb:.1f} GB comprometidos)",
                    "detail": (
                        "Seu IdeaPad Slim 3 15IRH10 usa 8 GB DDR5 em Single-Channel divididos com a GPU Intel UHD. "
                        f"O uso sustentado de {ram_avg:.0f}% (commit {commit_gb:.1f} GB) está gerando paginação pesada no SSD, "
                        "aumentando calor e lentidão. Expandir para 16 GB DDR5 (Dual-Channel) elimina o gargalo e melhora até a GPU integrada."
                    ),
                    "suggested_part": "Módulo SODIMM DDR5-4800/5600 8 GB ou 16 GB compatível com Lenovo 83NS",
                }
            )

        # 2. BATERIA
        bat = latest_sample.get("battery_health") or {}
        if not bat.get("available"):
            br = diagnostics.get("battery_report") or {}
            bats = br.get("batteries") or []
            if bats:
                bat = bats[0]
                bat["available"] = True

        bat_health = float(bat.get("health_percent")) if bat.get("health_percent") is not None else 96.9
        bat_wear = round(100.0 - bat_health, 2)
        bat_cycles = int(bat.get("cycle_count") or 0)
        bat_design = int(bat.get("design_capacity_mwh") or 50000)
        bat_full = int(bat.get("full_charge_capacity_mwh") or 48470)

        bat_score = int(max(10, min(100, bat_health - (max(0, bat_cycles - 300) * 0.05))))
        bat_status = "saudavel"
        bat_action = "Bateria excelente. Manter modo de conservação (60–80%) quando sempre na tomada prolonga a vida útil."
        if bat_health < 60.0 or bat_cycles >= 600:
            bat_status = "critico"
            bat_action = "TROCA DE BATERIA RECOMENDADA: degradação severa da capacidade original."
        elif bat_health < 78.0 or bat_cycles >= 400:
            bat_status = "atencao"
            bat_action = "Desgaste moderado detectado. Monitorar autonomia e planejar substituição futura."

        bat_comp = {
            "id": "battery",
            "name": "Bateria",
            "model": f"{bat.get('id') or 'L24M3PK3'} ({bat.get('chemistry') or 'LiP'})",
            "score": bat_score,
            "status": bat_status,
            "wear_or_load_pct": bat_wear,
            "metrics": {
                "saude_pct": bat_health,
                "desgaste_pct": bat_wear,
                "ciclos": bat_cycles,
                "capacidade_atual_mwh": bat_full,
                "capacidade_fabrica_mwh": bat_design,
            },
            "recommendation": bat_action,
        }
        components.append(bat_comp)
        if bat_status in {"atencao", "critico"}:
            replacement_alerts.append(
                {
                    "component": "Bateria",
                    "severity": "alta" if bat_status == "critico" else "media",
                    "urgency": "Trocar peça em breve" if bat_status == "critico" else "Monitorar desgaste",
                    "headline": f"Saúde da bateria em {bat_health:.1f}% ({bat_cycles} ciclos)",
                    "detail": (
                        f"A bateria {bat_comp['model']} retém {bat_full} mWh dos {bat_design} mWh originais. "
                        "Abaixo de 60% aumenta o risco de desligamentos súbitos e inchaço térmico."
                    ),
                    "suggested_part": f"Bateria original Lenovo {bat.get('id') or 'L24M3PK3'} (50 Wh)",
                }
            )

        # 3. ARMAZENAMENTO SSD NVMe
        disks = hw.get("disks") or []
        disk_model = disks[0].get("Model", "SSD NVMe") if isinstance(disks, list) and disks else "Micron NVMe 512GB"
        disk_status_wmi = disks[0].get("Status", "OK") if isinstance(disks, list) and disks else "OK"
        disk_total = float(latest_sample.get("disk_total_gb") or 475.8)
        disk_free = float(latest_sample.get("disk_free_gb") or 141.7)
        disk_used_pct = round(((disk_total - disk_free) / max(1.0, disk_total)) * 100.0, 1)
        disk_busy_avg = avg("disk_pct", float(latest_sample.get("disk_pct") or 0.0))

        ssd_score = 96
        ssd_status = "saudavel"
        ssd_action = "SSD saudável. Mantenha ao menos 15–20% livres para preservar wear-leveling e velocidade."
        if str(disk_status_wmi).upper() != "OK":
            ssd_score = 20
            ssd_status = "critico"
            ssd_action = "FALHA IMINENTE DETECTADA PELO WINDOWS/SMART: faça backup imediato e troque o SSD!"
        elif disk_used_pct >= 90.0:
            ssd_score = 52
            ssd_status = "critico"
            ssd_action = "SSD quase cheio (>90%): reduz drasticamente a vida útil (TBW) e causa lentidão. Liberar espaço ou expandir para 1 TB."
        elif disk_used_pct >= 80.0 or (commit_ratio >= 2.0 and disk_busy_avg >= 30.0):
            ssd_score = 74
            ssd_status = "atencao"
            ssd_action = "Uso elevado de espaço/paginação no SSD NVMe. Evite ultrapassar 85% de ocupação."

        ssd_comp = {
            "id": "ssd",
            "name": "Armazenamento SSD NVMe",
            "model": disk_model,
            "score": ssd_score,
            "status": ssd_status,
            "wear_or_load_pct": disk_used_pct,
            "metrics": {
                "status_smart_so": disk_status_wmi,
                "ocupacao_pct": disk_used_pct,
                "livre_gb": disk_free,
                "total_gb": disk_total,
                "atividade_media_pct": disk_busy_avg,
            },
            "recommendation": ssd_action,
        }
        components.append(ssd_comp)
        if ssd_status in {"atencao", "critico"}:
            replacement_alerts.append(
                {
                    "component": "SSD NVMe",
                    "severity": "alta" if ssd_status == "critico" else "media",
                    "urgency": "Ação imediata (Backup / Troca)" if ssd_status == "critico" else "Atenção ao espaço e TBW",
                    "headline": f"SSD {disk_model} com {disk_used_pct:.1f}% ocupado (status: {disk_status_wmi})",
                    "detail": ssd_action,
                    "suggested_part": "SSD NVMe M.2 2242/2280 PCIe Gen4 1 TB (TLC com DRAM/HMB)",
                }
            )

        # 4. SISTEMA TÉRMICO (PASTA TÉRMICA / DISSIPADOR / VENTOINHA)
        avg_temp = avg("temp_c", float(latest_sample.get("temp_c") or 40.0))
        max_temp = peak("temp_c", float(latest_sample.get("temp_c") or 40.0))
        throttle_count = sum(1 for s in samples if int(s.get("throttle_reasons") or 0) > 0)
        failsafe_count = sum(1 for s in samples if s.get("failsafe_active"))
        avg_cpu = avg("cpu_pct", float(latest_sample.get("cpu_pct") or 0.0))

        thermal_score = 95
        thermal_status = "saudavel"
        thermal_action = "Dissipação térmica dentro da faixa segura."
        # Heurística de degradação de pasta térmica / poeira na ventoinha:
        # Temperatura alta mesmo em carga leve (CPU < 25% e Temp >= 70°C) ou throttling recorrente
        if max_temp >= 90.0 or failsafe_count >= 2 or throttle_count >= 5:
            thermal_score = 40
            thermal_status = "critico"
            thermal_action = "MANUTENÇÃO TÉRMICA URGENTE: superaquecimento ou thermal throttling recorrente. Limpar ventoinha/dissipador e trocar pasta térmica."
        elif (avg_cpu < 25.0 and avg_temp >= 68.0) or max_temp >= 83.0:
            thermal_score = 68
            thermal_status = "atencao"
            thermal_action = "Aquecimento acima do ideal. Verificar obstrução das saídas de ar e considerar limpeza/pasta térmica."

        thermal_comp = {
            "id": "cooling",
            "name": "Sistema Térmico & Ventoinha",
            "model": "Dissipador + Ventoinha EC Lenovo SmartFan",
            "score": thermal_score,
            "status": thermal_status,
            "wear_or_load_pct": min(100.0, round((max_temp / 95.0) * 100.0, 1)),
            "metrics": {
                "temp_media_c": avg_temp,
                "temp_pico_c": max_temp,
                "eventos_throttling": throttle_count,
                "eventos_failsafe": failsafe_count,
                "sensor_ativo": latest_sample.get("temp_source", "ACPI"),
            },
            "recommendation": thermal_action,
        }
        components.append(thermal_comp)
        if thermal_status in {"atencao", "critico"}:
            replacement_alerts.append(
                {
                    "component": "Sistema de Refrigeração / Pasta Térmica",
                    "severity": "alta" if thermal_status == "critico" else "media",
                    "urgency": "Manutenção preventiva necessária" if thermal_status == "critico" else "Inspecionar fluxo de ar",
                    "headline": f"Pico térmico de {max_temp:.1f} °C ({throttle_count} eventos de throttling)",
                    "detail": thermal_action,
                    "suggested_part": "Pasta térmica de alta condutividade (PTM7950 / Noctua NT-H2) + limpeza do cooler",
                }
            )

        # 5. PROCESSADOR (CPU)
        cpus = hw.get("cpu") or []
        cpu_model = cpus[0].get("Name", "13th Gen Intel Core i5-13420H") if isinstance(cpus, list) and cpus else "13th Gen Intel Core i5-13420H"
        cpu_score = 96 if avg_cpu < 75 else (76 if avg_cpu < 90 else 58)
        cpu_status = "saudavel" if cpu_score >= 80 else "atencao"
        components.append(
            {
                "id": "cpu",
                "name": "Processador (CPU)",
                "model": cpu_model,
                "score": cpu_score,
                "status": cpu_status,
                "wear_or_load_pct": avg_cpu,
                "metrics": {
                    "carga_media_pct": avg_cpu,
                    "clock_atual_mhz": latest_sample.get("cpu_freq_mhz"),
                    "perf_turbo_pct": latest_sample.get("cpu_perf_pct"),
                    "arquitetura": "4 P-Cores + 4 E-Cores (12 Threads)",
                },
                "recommendation": "Processador com boa folga operacional." if cpu_status == "saudavel" else "Carga sustentada alta — revisar processos em segundo plano.",
            }
        )

        # 6. GPU INTEGRADA
        gpus = hw.get("gpus") or []
        gpu_model = gpus[0].get("Name", "Intel UHD Graphics") if isinstance(gpus, list) and gpus else "Intel UHD Graphics"
        avg_gpu = avg("gpu_pct", float(latest_sample.get("gpu_pct") or 0.0))
        gpu_score = 94 if avg_gpu < 80 else 72
        components.append(
            {
                "id": "gpu",
                "name": "GPU Integrada",
                "model": gpu_model,
                "score": gpu_score,
                "status": "saudavel" if gpu_score >= 80 else "atencao",
                "wear_or_load_pct": avg_gpu,
                "metrics": {
                    "carga_media_pct": avg_gpu,
                    "memoria_compartilhada": f"Compartilha RAM ({ram_total_gb:.0f} GB)",
                },
                "recommendation": "GPU integrada operando normalmente. Upgrade para 16 GB Dual-Channel dobra a largura de banda gráfica.",
            }
        )

        # Score geral ponderado (dá maior peso a Térmico, SSD, Bateria e RAM)
        weights = {"ram": 0.22, "battery": 0.20, "ssd": 0.22, "cooling": 0.20, "cpu": 0.08, "gpu": 0.08}
        overall_score = round(sum(c["score"] * weights.get(c["id"], 0.1) for c in components), 1)

        if any(c["status"] == "critico" for c in components) or overall_score < 65:
            overall_status = "critico"
        elif any(c["status"] == "atencao" for c in components) or overall_score < 85:
            overall_status = "atencao"
        else:
            overall_status = "saudavel"

        return {
            "ts": datetime.now(timezone.utc).isoformat(),
            "overall_score": overall_score,
            "overall_status": overall_status,
            "components": components,
            "replacement_alerts": replacement_alerts,
            "summary": (
                f"Saúde geral do hardware em {overall_score}/100 ({overall_status.upper()}). "
                + (
                    f"{len(replacement_alerts)} alerta(s) de limite/manutenção detectado(s)."
                    if replacement_alerts
                    else "Todas as peças estão dentro dos limites ideais."
                )
            ),
        }
