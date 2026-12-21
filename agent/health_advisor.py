"""Avaliação periódica da saúde de cada componente físico e alertas de desgaste/troca."""

from __future__ import annotations

from typing import Any

from .storage import utc_now_iso

_WEIGHTS = {"ram": 0.22, "battery": 0.20, "ssd": 0.22, "cooling": 0.20, "cpu": 0.08, "gpu": 0.08}


def _avg(samples: list[dict[str, Any]], key: str, default: float | None = 0.0) -> float | None:
    vals = [float(s[key]) for s in samples if s.get(key) is not None]
    return round(sum(vals) / len(vals), 1) if vals else default


def _peak(samples: list[dict[str, Any]], key: str, default: float | None = 0.0) -> float | None:
    vals = [float(s[key]) for s in samples if s.get(key) is not None]
    return round(max(vals), 1) if vals else default


class HardwareHealthAdvisor:
    def evaluate(
        self,
        latest_sample: dict[str, Any],
        recent_samples: list[dict[str, Any]],
        diagnostics: dict[str, Any],
    ) -> dict[str, Any]:
        hw = diagnostics.get("hardware") or {}
        samples = recent_samples if recent_samples else ([latest_sample] if latest_sample else [])
        alerts: list[dict[str, Any]] = []

        ram_comp, ram_total_gb, commit_ratio = self._eval_ram(latest_sample, samples, hw, alerts)
        bat_comp = self._eval_battery(latest_sample, diagnostics, alerts)
        ssd_comp = self._eval_ssd(latest_sample, samples, hw, commit_ratio, alerts)
        cool_comp, avg_cpu = self._eval_cooling(latest_sample, samples, alerts)
        cpu_comp = self._eval_cpu(latest_sample, hw, avg_cpu)
        gpu_comp = self._eval_gpu(latest_sample, samples, hw, ram_total_gb)

        components = [ram_comp, bat_comp, ssd_comp, cool_comp, cpu_comp, gpu_comp]
        overall_score = round(sum(c["score"] * _WEIGHTS.get(c["id"], 0.1) for c in components), 1)

        if any(c["status"] == "critico" for c in components) or overall_score < 65:
            overall_status = "critico"
        elif any(c["status"] == "atencao" for c in components) or overall_score < 85:
            overall_status = "atencao"
        else:
            overall_status = "saudavel"

        tail = (
            f"{len(alerts)} alerta(s) de limite/manutenção detectado(s)."
            if alerts
            else "Todas as peças estão dentro dos limites ideais."
        )
        return {
            "ts": utc_now_iso(),
            "overall_score": overall_score,
            "overall_status": overall_status,
            "components": components,
            "replacement_alerts": alerts,
            "summary": f"Saúde geral do hardware em {overall_score}/100 ({overall_status.upper()}). {tail}",
        }

    def _eval_ram(
        self,
        latest: dict[str, Any],
        samples: list[dict[str, Any]],
        hw: dict[str, Any],
        alerts: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], float, float]:
        ram_modules = hw.get("ram_modules") or []
        ram_count = len(ram_modules) if isinstance(ram_modules, list) else 1
        ram_total_mb = float(latest.get("ram_total_mb") or 0.0)
        ram_total_gb = round(ram_total_mb / 1024.0, 1) if ram_total_mb > 0 else 8.0
        ram_avg = _avg(samples, "ram_used_pct", float(latest.get("ram_used_pct") or 0.0)) or 0.0
        ram_peak = _peak(samples, "ram_used_pct", float(latest.get("ram_used_pct") or 0.0)) or 0.0
        commit_gb = float(latest.get("ram_commit_gb") or 0.0)
        commit_ratio = round(commit_gb / max(1.0, ram_total_gb), 2)

        score, status, rec = 100, "saudavel", "Operação normal."
        if ram_total_gb <= 8.5 and ram_count <= 1:
            score -= 18
        if ram_avg >= 88.0:
            score -= 42
            status = "critico"
            rec = "RAM saturada (>88% contínua). Recomenda-se expandir para 16 GB Dual-Channel."
        elif ram_avg >= 80.0 or commit_ratio >= 1.8:
            score -= 28
            status = "atencao"
            rec = "RAM operando no limite com paginação frequente. Planeje upgrade para 16 GB DDR5."

        score = max(15, min(100, score))
        channels = "Single-Channel" if ram_count <= 1 else "Dual-Channel"
        comp = {
            "id": "ram",
            "name": "Memória RAM",
            "model": f"{ram_total_gb:.0f} GB DDR5 ({channels if ram_count <= 1 else f'{ram_count} módulos'})",
            "score": score,
            "status": status,
            "wear_or_load_pct": ram_avg,
            "metrics": {
                "uso_medio_pct": ram_avg,
                "pico_pct": ram_peak,
                "commit_gb": commit_gb,
                "razao_commit": f"{commit_ratio}x RAM física",
                "canais": channels,
            },
            "recommendation": rec,
        }
        if status in {"atencao", "critico"}:
            alerts.append(
                {
                    "component": "Memória RAM",
                    "severity": "alta" if status == "critico" else "media",
                    "urgency": "Upgrade altamente recomendado" if status == "critico" else "Planejar upgrade em breve",
                    "headline": f"RAM de {ram_total_gb:.0f} GB no limite ({ram_avg:.0f}% média | {commit_gb:.1f} GB comprometidos)",
                    "detail": (
                        f"Uso contínuo em {ram_avg:.0f}% ({commit_gb:.1f} GB comprometidos) em {channels} "
                        "gera paginação pesada no SSD e limita a GPU integrada."
                    ),
                    "suggested_part": "Módulo SODIMM DDR5-4800/5600 8 GB ou 16 GB (para Dual-Channel)",
                }
            )
        return comp, ram_total_gb, commit_ratio

    def _eval_battery(
        self,
        latest: dict[str, Any],
        diagnostics: dict[str, Any],
        alerts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        bat = dict(latest.get("battery_health") or {})
        if not bat.get("available"):
            bats = (diagnostics.get("battery_report") or {}).get("batteries") or []
            if bats:
                bat = {**bats[0], "available": True}

        if not bat.get("available") or bat.get("health_percent") is None:
            return {
                "id": "battery",
                "name": "Bateria",
                "model": bat.get("id") or "Bateria interna",
                "score": 85,
                "status": "saudavel",
                "wear_or_load_pct": 0.0,
                "metrics": {"status": "Relatório de bateria ainda não disponível"},
                "recommendation": "Execute uma coleta com powercfg /batteryreport para medir o desgaste real.",
            }

        health = float(bat["health_percent"])
        wear = round(100.0 - health, 2)
        cycles = int(bat.get("cycle_count") or 0)
        design = int(bat.get("design_capacity_mwh") or 0)
        full = int(bat.get("full_charge_capacity_mwh") or 0)

        score = int(max(10, min(100, health - max(0, cycles - 300) * 0.05)))
        status = "saudavel"
        rec = "Bateria saudável. Usar limite de carga (60–80%) na tomada reduz desgaste."
        if health < 60.0 or cycles >= 600:
            status = "critico"
            rec = "Degradação severa na bateria. Troca recomendada."
        elif health < 78.0 or cycles >= 400:
            status = "atencao"
            rec = "Desgaste moderado. Monitorar autonomia e planejar troca futura."

        model = f"{bat.get('id') or 'Bateria'} ({bat.get('chemistry') or 'Li-Ion'})"
        if status in {"atencao", "critico"}:
            alerts.append(
                {
                    "component": "Bateria",
                    "severity": "alta" if status == "critico" else "media",
                    "urgency": "Trocar peça em breve" if status == "critico" else "Monitorar desgaste",
                    "headline": f"Saúde da bateria em {health:.1f}% ({cycles} ciclos)",
                    "detail": f"Capacidade atual {full} mWh de {design} mWh originais.",
                    "suggested_part": f"Bateria compatível {bat.get('id') or 'OEM'}",
                }
            )
        return {
            "id": "battery",
            "name": "Bateria",
            "model": model,
            "score": score,
            "status": status,
            "wear_or_load_pct": wear,
            "metrics": {
                "saude_pct": health,
                "desgaste_pct": wear,
                "ciclos": cycles,
                "capacidade_atual_mwh": full,
                "capacidade_fabrica_mwh": design,
            },
            "recommendation": rec,
        }

    def _eval_ssd(
        self,
        latest: dict[str, Any],
        samples: list[dict[str, Any]],
        hw: dict[str, Any],
        commit_ratio: float,
        alerts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        disks = hw.get("disks") or []
        model = disks[0].get("Model", "SSD NVMe") if isinstance(disks, list) and disks else "SSD NVMe"
        smart_status = disks[0].get("Status", "OK") if isinstance(disks, list) and disks else "OK"
        disk_total = latest.get("disk_total_gb")
        disk_free = latest.get("disk_free_gb")
        busy_avg = _avg(samples, "disk_pct", float(latest.get("disk_pct") or 0.0)) or 0.0

        used_pct = (
            round(((float(disk_total) - float(disk_free)) / max(1.0, float(disk_total))) * 100.0, 1)
            if disk_total is not None and disk_free is not None
            else None
        )

        score, status = 96, "saudavel"
        rec = "SSD saudável. Mantenha ao menos 15–20% livres para preservar desempenho e TBW."
        if str(smart_status).upper() != "OK":
            score, status = 20, "critico"
            rec = "Windows/SMART sinalizou falha no disco: faça backup imediato e troque o SSD."
        elif used_pct is not None and used_pct >= 90.0:
            score, status = 52, "critico"
            rec = "SSD acima de 90% de ocupação: acelera desgaste e degrada gravação. Libere espaço ou expanda."
        elif (used_pct is not None and used_pct >= 80.0) or (commit_ratio >= 2.0 and busy_avg >= 30.0):
            score, status = 74, "atencao"
            rec = "Uso alto de espaço ou paginação constante no SSD. Evite passar de 85%."

        if status in {"atencao", "critico"}:
            pct_txt = f"{used_pct:.1f}%" if used_pct is not None else "N/D"
            alerts.append(
                {
                    "component": "SSD NVMe",
                    "severity": "alta" if status == "critico" else "media",
                    "urgency": "Backup / Troca urgente" if status == "critico" else "Atenção ao espaço e escrita",
                    "headline": f"SSD {model} com {pct_txt} ocupado (status: {smart_status})",
                    "detail": rec,
                    "suggested_part": "SSD NVMe M.2 PCIe Gen4 1 TB (TLC)",
                }
            )
        return {
            "id": "ssd",
            "name": "Armazenamento SSD NVMe",
            "model": model,
            "score": score,
            "status": status,
            "wear_or_load_pct": used_pct if used_pct is not None else 0.0,
            "metrics": {
                "status_smart_so": smart_status,
                "ocupacao_pct": used_pct if used_pct is not None else "N/D",
                "livre_gb": disk_free if disk_free is not None else "N/D",
                "total_gb": disk_total if disk_total is not None else "N/D",
                "atividade_media_pct": busy_avg,
            },
            "recommendation": rec,
        }

    def _eval_cooling(
        self,
        latest: dict[str, Any],
        samples: list[dict[str, Any]],
        alerts: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], float]:
        temp_fallback = float(latest["temp_c"]) if latest.get("temp_c") is not None else None
        avg_temp = _avg(samples, "temp_c", temp_fallback)
        max_temp = _peak(samples, "temp_c", temp_fallback)
        throttle_count = sum(1 for s in samples if int(s.get("throttle_reasons") or 0) > 0)
        failsafe_count = sum(1 for s in samples if s.get("failsafe_active"))
        avg_cpu = _avg(samples, "cpu_pct", float(latest.get("cpu_pct") or 0.0)) or 0.0

        score, status, rec = 95, "saudavel", "Dissipação térmica dentro da faixa segura."
        if max_temp is not None:
            if max_temp >= 90.0 or failsafe_count >= 2 or throttle_count >= 5:
                score, status = 40, "critico"
                rec = "Superaquecimento ou throttling recorrente. Limpe o cooler e troque a pasta térmica."
            elif (avg_cpu < 25.0 and (avg_temp or 0.0) >= 68.0) or max_temp >= 83.0:
                score, status = 68, "atencao"
                rec = "Temperatura acima do esperado. Verifique saídas de ar e considere limpeza preventiva."

        if status in {"atencao", "critico"}:
            temp_txt = f"{max_temp:.1f} °C" if max_temp is not None else "N/D"
            alerts.append(
                {
                    "component": "Sistema de Refrigeração / Pasta Térmica",
                    "severity": "alta" if status == "critico" else "media",
                    "urgency": "Manutenção preventiva necessária" if status == "critico" else "Inspecionar fluxo de ar",
                    "headline": f"Pico térmico de {temp_txt} ({throttle_count} eventos de throttling)",
                    "detail": rec,
                    "suggested_part": "Pasta térmica de alta condutividade (PTM7950 / Noctua NT-H2) + limpeza do cooler",
                }
            )
        comp = {
            "id": "cooling",
            "name": "Sistema Térmico & Ventoinha",
            "model": "Dissipador + Ventoinha EC Lenovo SmartFan",
            "score": score,
            "status": status,
            "wear_or_load_pct": min(100.0, round(((max_temp or 0.0) / 95.0) * 100.0, 1)),
            "metrics": {
                "temp_media_c": avg_temp if avg_temp is not None else "N/D",
                "temp_pico_c": max_temp if max_temp is not None else "N/D",
                "eventos_throttling": throttle_count,
                "eventos_failsafe": failsafe_count,
                "sensor_ativo": latest.get("temp_source", "ACPI"),
            },
            "recommendation": rec,
        }
        return comp, avg_cpu

    def _eval_cpu(self, latest: dict[str, Any], hw: dict[str, Any], avg_cpu: float) -> dict[str, Any]:
        cpus = hw.get("cpu") or []
        model = cpus[0].get("Name", "CPU") if isinstance(cpus, list) and cpus else "CPU"
        score = 96 if avg_cpu < 75 else (76 if avg_cpu < 90 else 58)
        status = "saudavel" if score >= 80 else "atencao"
        return {
            "id": "cpu",
            "name": "Processador (CPU)",
            "model": model,
            "score": score,
            "status": status,
            "wear_or_load_pct": avg_cpu,
            "metrics": {
                "carga_media_pct": avg_cpu,
                "clock_atual_mhz": latest.get("cpu_freq_mhz"),
                "perf_turbo_pct": latest.get("cpu_perf_pct"),
            },
            "recommendation": (
                "Processador com boa folga operacional."
                if status == "saudavel"
                else "Carga sustentada alta — revise processos em segundo plano."
            ),
        }

    def _eval_gpu(
        self, latest: dict[str, Any], samples: list[dict[str, Any]], hw: dict[str, Any], ram_total_gb: float
    ) -> dict[str, Any]:
        gpus = hw.get("gpus") or []
        model = gpus[0].get("Name", "GPU") if isinstance(gpus, list) and gpus else "GPU"
        avg_gpu = _avg(samples, "gpu_pct", float(latest.get("gpu_pct") or 0.0)) or 0.0
        score = 94 if avg_gpu < 80 else 72
        return {
            "id": "gpu",
            "name": "GPU Integrada",
            "model": model,
            "score": score,
            "status": "saudavel" if score >= 80 else "atencao",
            "wear_or_load_pct": avg_gpu,
            "metrics": {
                "carga_media_pct": avg_gpu,
                "memoria_compartilhada": f"Compartilha RAM ({ram_total_gb:.0f} GB)",
            },
            "recommendation": "GPU integrada operando normalmente. Memória Dual-Channel aumenta a banda gráfica.",
        }
