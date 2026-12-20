"""
Configurações centrais, perfis térmicos e constantes de segurança do Agente de IA.
Calibrado automaticamente para o hardware detectado na Fase 1:
Lenovo IdeaPad Slim 3 15IRH10 (83NS) | Intel Core i5-13420H | 8 GB DDR5 | Intel UHD | SSD Micron 512 GB.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
BACKUPS_DIR = DATA_DIR / "backups"
TLS_DIR = DATA_DIR / "tls"
DB_PATH = DATA_DIR / "secure_vault.db"
LEGACY_DB_PATH = DATA_DIR / "thermal_agent.db"
DPAPI_KEY_PATH = DATA_DIR / "vault.dpapi"
DIAGNOSTICS_PATH = DATA_DIR / "phase1_diagnostics.json"

AGENT_HOST = "127.0.0.1"
AGENT_PORT = 8765
REPORTER_HOST = "127.0.0.1"
REPORTER_PORT = 8788

# GUIDs oficiais do Windows powercfg (Subgrupo do Processador)
POWERCFG_SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
POWERCFG_PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
POWERCFG_PROCTHROTTLEMAX = "bc5038f7-23e0-4960-96da-33abaf5935ec"
POWERCFG_PERFBOOSTMODE = "be337238-0d82-4146-a960-4f3749d470c7"
POWERCFG_SYSTEM_COOLING = "94d3a615-a299-4a57-a6a4-6f8113be2477"

# Valores do PERFBOOSTMODE (Turbo Boost no Windows)
# 0 = Disabled, 1 = Enabled, 2 = Aggressive, 3 = Efficient Enabled, 4 = Efficient Aggressive
BOOST_DISABLED = 0
BOOST_EFFICIENT_ENABLED = 3
BOOST_EFFICIENT_AGGRESSIVE = 4
BOOST_AGGRESSIVE = 2

# Modos Lenovo SmartFan (LENOVO_GAMEZONE_DATA.SetSmartFanMode)
LENOVO_FAN_QUIET = 1
LENOVO_FAN_BALANCED = 2
LENOVO_FAN_PERFORMANCE = 3

# === GUARDRAILS TÉRMICOS RÍGIDOS ===
FAILSAFE_TEMP_C = 85.0
FAILSAFE_EXTREME_TEMP_C = 92.0
FAILSAFE_RELEASE_TEMP_C = 74.0
FAILSAFE_SUSTAINED_SECONDS = 12.0
FAILSAFE_RELEASE_SECONDS = 20.0

# Histerese de transição entre perfis (evita oscilação brusca)
PROFILE_SWITCH_COOLDOWN_SEC = 18.0
TEMP_WARM_THRESHOLD_C = 72.0
TEMP_COOL_THRESHOLD_C = 60.0

# Cadências leves de telemetria (baixo consumo de CPU/RAM)
FAST_POLL_INTERVAL_SEC = 3.0
DEEP_POLL_INTERVAL_SEC = 9.0
HEALTH_EVAL_INTERVAL_SEC = 30.0
BATTERY_REPORT_INTERVAL_SEC = 1800.0  # 30 min

# Processos protegidos do sistema (JAMAIS reduzir prioridade, suspender ou encerrar)
PROTECTED_PROCESSES = frozenset(
    {
        "system",
        "system idle process",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "svchost.exe",
        "dwm.exe",
        "explorer.exe",
        "fontdrvhost.exe",
        "memory compression",
        "msmpeng.exe",
        "securityhealthservice.exe",
        "audiodg.exe",
        "lenovovantageservice.exe",
        "lenovofnandfunctionkeys.exe",
        "wudfhost.exe",
        "sihost.exe",
        "taskhostw.exe",
        "ctfmon.exe",
        "searchindexer.exe",
        "runtimebroker.exe",
        "python.exe",
        "py.exe",
    }
)

# Classificação de aplicativos em primeiro plano para o Motor de IA Adaptativo
APP_CATEGORIES = {
    "gaming": {
        "valorant.exe", "cs2.exe", "gta5.exe", "fortniteclient-win64-shipping.exe",
        "league of legends.exe", "minecraft.exe", "javaw.exe", "robloxplayerbeta.exe",
        "cyberpunk2077.exe", "eldenring.exe", "fc24.exe", "fc25.exe", "dota2.exe",
        "genshinimpact.exe", "steamwebhelper.exe", "epicgameslauncher.exe",
    },
    "heavy_creative": {
        "blender.exe", "premiere.exe", "adobe premiere pro.exe", "afterfx.exe",
        "davinci resolve.exe", "resolve.exe", "photoshop.exe", "obs64.exe",
        "handbrake.exe", "ffmpeg.exe", "unity.exe", "unrealeditor.exe",
        "autocad.exe", "acad.exe", "solidworks.exe", "freecad.exe",
    },
    "dev_ide": {
        "code.exe", "cursor.exe", "antigravity.exe", "pycharm64.exe", "idea64.exe",
        "devenv.exe", "rider64.exe", "webstorm64.exe", "androidstudio64.exe",
        "windowsterminal.exe", "powershell.exe", "pwsh.exe", "node.exe",
        "docker desktop.exe",
    },
    "light_productivity": {
        "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
        "obsidian.exe", "notion.exe", "winword.exe", "excel.exe", "powerpnt.exe",
        "notepad.exe", "notepad++.exe", "spotify.exe", "whatsapp.exe", "discord.exe",
        "telegram.exe", "vlc.exe", "acrobat.exe",
    },
}

# Vilões clássicos em segundo plano (candidatos a redução de prioridade quando em background e consumindo CPU)
BACKGROUND_THROTTLE_CANDIDATES = frozenset(
    {
        "onedrive.exe",
        "teams.exe",
        "ms-teams.exe",
        "epicwebhelper.exe",
        "steamwebhelper.exe",
        "adobedesktopservice.exe",
        "ccxprocess.exe",
        "creative cloud.exe",
        "yourphone.exe",
        "phoneexperiencehost.exe",
        "widgets.exe",
        "widgetservice.exe",
        "microsoftedgeupdate.exe",
        "googleupdate.exe",
        "dropbox.exe",
        "spotify.exe",
        "discord.exe",
    }
)


@dataclass(frozen=True)
class ThermalProfile:
    id: str
    name: str
    description: str
    max_proc_ac: int
    max_proc_dc: int
    min_proc_ac: int
    min_proc_dc: int
    turbo_boost_ac: int
    turbo_boost_dc: int
    lenovo_fan_mode: int
    target_temp_c: float
    hysteresis_c: float
    ram_trim_threshold_pct: float
    bg_cpu_villain_threshold_pct: float


PROFILES: dict[str, ThermalProfile] = {
    "quiet": ThermalProfile(
        id="quiet",
        name="Modo Frio / Silencioso",
        description="Foco máximo em temperatura baixa, silêncio e vida útil. Desativa Turbo Boost agressivo e limita teto da CPU.",
        max_proc_ac=80,
        max_proc_dc=65,
        min_proc_ac=5,
        min_proc_dc=5,
        turbo_boost_ac=BOOST_DISABLED,
        turbo_boost_dc=BOOST_DISABLED,
        lenovo_fan_mode=LENOVO_FAN_QUIET,
        target_temp_c=60.0,
        hysteresis_c=4.0,
        ram_trim_threshold_pct=82.0,
        bg_cpu_villain_threshold_pct=8.0,
    ),
    "balanced": ThermalProfile(
        id="balanced",
        name="Modo Equilibrado (Fluxo Ideal)",
        description="Equilibra temperatura, silêncio e responsividade moldando energia e prioridades conforme o app em foco.",
        max_proc_ac=95,
        max_proc_dc=80,
        min_proc_ac=5,
        min_proc_dc=5,
        turbo_boost_ac=BOOST_EFFICIENT_ENABLED,
        turbo_boost_dc=BOOST_DISABLED,
        lenovo_fan_mode=LENOVO_FAN_BALANCED,
        target_temp_c=70.0,
        hysteresis_c=5.0,
        ram_trim_threshold_pct=85.0,
        bg_cpu_villain_threshold_pct=12.0,
    ),
    "performance": ThermalProfile(
        id="performance",
        name="Modo Desempenho Máximo",
        description="Libera potência controlada para jogos, IDEs pesadas e renderização, respeitando teto térmico seguro (85 °C).",
        max_proc_ac=100,
        max_proc_dc=90,
        min_proc_ac=10,
        min_proc_dc=5,
        turbo_boost_ac=BOOST_EFFICIENT_AGGRESSIVE,
        turbo_boost_dc=BOOST_EFFICIENT_ENABLED,
        lenovo_fan_mode=LENOVO_FAN_PERFORMANCE,
        target_temp_c=78.0,
        hysteresis_c=4.0,
        ram_trim_threshold_pct=88.0,
        bg_cpu_villain_threshold_pct=15.0,
    ),
}
