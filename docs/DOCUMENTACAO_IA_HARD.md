# Documentação Completa — IA-HARD & Assistente de Voz "Zé"

---

## 1. Visão Geral e README

O **IA-HARD** é um controlador inteligente para Windows 11 dedicado ao **gerenciamento térmico, controle de fluxo de energia/ventoinhas, otimização de desempenho e monitoramento preditivo de vida útil de hardware**, projetado inicialmente para notebooks com restrição de memória (8 GB RAM) e bloqueio de undervolt por firmware (como o Lenovo IdeaPad Slim 3 15IRH10 com Intel Core i5-13420H).

Integrado ao núcleo do IA-HARD está o **Assistente de Voz "Zé"** (`ze_assistant/`), um assistente híbrido otimizado para baixo consumo de RAM que combina comandos locais instantâneos com LLMs em nuvem (Gemini e Groq), reconhecimento de voz (STT via Groq Whisper), síntese de fala em PT-BR (`edge-tts`) e integração segura com notas em Markdown (Obsidian) com filtro de privacidade e redação automática de segredos.

### Principais Funcionalidades

- **Telemetria Ultraleve (`agent/telemetry.py`, `agent/win32_native.py`):** Coleta de CPU, RAM, commit, disco, bateria, processos e sensores térmicos/ventoinha via Python stdlib + Win32 `ctypes` e Lenovo WMI (`LENOVO_GAMEZONE_DATA`).
- **Controle Térmico e de Fluxo (`agent/flow_control.py`, `agent/cooling_strategies.py`):** Gerenciamento de planos de energia (`powercfg`), modos de ventoinha Lenovo (`SmartFanMode` / `FanCooling`) com histerese, controle de Turbo Boost (`PERFBOOSTMODE`), teto de clock (`PROCTHROTTLEMAX`) e contenção de processos vilões nos E-Cores (`0x0F00`).
- **Otimização de Desempenho (`agent/performance_optimizer.py`):** Priorização de aplicativos em primeiro plano (jogos nos P-Cores `0x00FF`, IDEs/render em todos os threads) e alívio seguro de memória (`EmptyWorkingSet`).
- **Motor Adaptativo (`agent/ai_engine.py`):** Alternância suave entre os perfis *Modo Frio / Silencioso*, *Modo Equilibrado (Fluxo Ideal)* e *Modo Desempenho Máximo*.
- **Guardrails de Segurança (`agent/safety_guardrails.py`):**
  - **Failsafe Térmico >= 85 °C:** Prioriza resfriamento máximo automaticamente.
  - **Modo Simulação (Dry-Run) padrão:** Permite auditar decisões sem modificar o sistema até ativação explícita.
  - **Human-in-the-Loop:** Ações críticas exigem aprovação manual.
  - **Bloqueio de risco:** Nunca desliga ventoinhas (0%), nunca desativa PROCHOT e nunca aplica undervolt automático.
  - **Reversibilidade total:** Restauração para o padrão de fábrica via snapshot criptografado.
- **Cofre Criptografado (`agent/crypto_vault.py`, `agent/storage.py`, `agent/auth.py`):** Banco SQLite protegido ponta a ponta com `AES-256-GCM`, derivação `Scrypt`, cadeia de integridade `HMAC-SHA256`, DPAPI do Windows e ACL NTFS.
- **Consultor Preditivo e Benchmarks (`agent/health_advisor.py`, `agent/benchmark_logger.py`):** Detecção de gargalos/desgaste (RAM, bateria, SSD, refrigeração, CPU/GPU) e logs comparativos *Antes vs. Depois*.
- **Painel Web do Agente (`agent_ui/`):** Interface web leve servida em `http://127.0.0.1:8765`.
- **Assistente de Voz "Zé" (`ze_assistant/`):** Modos *Wake Word* (`"Zé"` / `"Ei Zé"`), *Push-to-Talk* (`--ptt`), texto (`--text`) e execução ativa (`--live`), com controle do IA-HARD, mercado financeiro via TradingView 100% no Nível 1 (`0 LLM`), automação do Windows 11, cota diária de chamadas de IA e leitura/escrita filtrada de notas Markdown.

### Tecnologias Utilizadas

- **Linguagem / Runtime:** Python 3.10+ (stdlib + `ctypes` Win32 + WMI/PowerShell/powercfg)
- **Segurança e Persistência:** SQLite3, `cryptography` (AES-256-GCM, Scrypt, HMAC-SHA256), Windows DPAPI
- **Frontend:** HTML5, CSS3 e JavaScript puro (`agent_ui/`)
- **Voz e IA (Assistente Zé):** `sounddevice`, `numpy`, `edge-tts`, `miniaudio`, `httpx`, `python-dotenv`, Google Gemini API (`gemini-2.5-flash`), Groq API (`llama-3.3-70b-versatile` e `whisper-large-v3-turbo`)
- **Mercado Financeiro Local (0 LLM):** `tradingview-ta`, scanner público `scanner.tradingview.com` via `httpx` e fallback `yfinance`

---

## 2. Como Instalar e Iniciar

### Pré-requisitos

- **Sistema Operacional:** Windows 11 (64-bit)
- **Python:** 3.10 ou superior acessível via comando `py`
- **Permissões:** Execução padrão para modo simulação (*Dry-Run*); privilégios de **Administrador (UAC)** para controles reais via Lenovo WMI (`LENOVO_GAMEZONE_DATA`) e `powercfg`.
- **Chaves de API (para o Assistente Zé):** Conta/chave no Google AI Studio (`GEMINI_API_KEY`) e na Groq (`GROQ_API_KEY`).

### Instalação de Dependências

Na raiz do projeto (`<CAMINHO_DO_PROJETO>`), instale as dependências listadas em `requirements.txt`:

```powershell
py -m pip install -r requirements.txt
```

### Configuração do `.env`

Copie o arquivo `.env.example` para `.env` na raiz do projeto e preencha suas credenciais e caminhos locais (nunca versione o arquivo `.env`):

```powershell
Copy-Item .env.example .env
```

Variáveis principais (baseadas em `.env.example`):

| Variável | Obrigatória | Descrição |
|---|---|---|
| `GEMINI_API_KEY` | Sim (Zé) | Chave da API Gemini para o cérebro LLM do Zé |
| `GROQ_API_KEY` | Sim (Zé) | Chave da API Groq para STT (Whisper) e fallback LLM |
| `OBSIDIAN_VAULT_PATH` | Opcional | Caminho local do Vault de notas Markdown (ex.: `<CAMINHO_DO_PROJETO>\Obsidian Vault`) |
| `ZE_GEMINI_MODEL` | Opcional | Modelo Gemini padrão (`gemini-2.5-flash`) |
| `ZE_GROQ_MODEL` | Opcional | Modelo LLM Groq padrão (`llama-3.3-70b-versatile`) |
| `ZE_GROQ_STT_MODEL` | Opcional | Modelo STT Groq padrão (`whisper-large-v3-turbo`) |
| `ZE_TTS_VOICE` | Opcional | Voz PT-BR do `edge-tts` (`pt-BR-AntonioNeural`) |
| `ZE_TTS_RATE` | Opcional | Velocidade da fala (`+5%`) |
| `ZE_DAILY_LLM_LIMIT` | Opcional | Limite diário de chamadas de LLM (`120`) |
| `ZE_VAD_RMS_THRESHOLD` | Opcional | Sensibilidade de captura de voz do microfone (`0.015`) |
| `ZE_SENSITIVE_OBSIDIAN_DIRS` | Opcional | Pastas bloqueadas antes de envio a APIs (`privado,senhas,financeiro,pessoal,segredos`) |

### Comandos para Iniciar o Projeto

1. **IA-HARD em Modo Seguro (Simulação / Dry-Run, sem Admin):**
   ```powershell
   scripts\launch_agent.bat
   # ou diretamente:
   py -m agent.web_server
   ```
   Acesse o painel em `http://127.0.0.1:8765`.

2. **IA-HARD como Administrador (desbloqueia Lenovo WMI e `powercfg`, inicia em Dry-Run):**
   ```powershell
   scripts\launch_agent_admin.bat
   ```

3. **CLI Interativa do IA-HARD:**
   ```powershell
   scripts\launch_cli.bat
   # ou snapshot único:
   py -m agent.cli --once
   ```

4. **Diagnóstico Somente Leitura de Hardware (Fase 1):**
   ```powershell
   py scripts\phase1_diagnostics.py
   ```

5. **Assistente de Voz "Zé":**
   ```powershell
   # Como Administrador (recomendado para comandos de energia/ventoinha):
   scripts\launch_ze_admin.bat

   # Execução direta via Python (com flags opcionais):
   py -m ze_assistant.main
   py -m ze_assistant.main --text          # Modo texto (sem microfone)
   py -m ze_assistant.main --ptt           # Push-to-Talk
   py -m ze_assistant.main --live          # Modo ativo (fora do Dry-Run)
   py -m ze_assistant.main --no-tts        # Sem síntese de voz
   ```

6. **IA-HARD Studio (Painel de Relatórios Separado — opcional):**
   ```powershell
   py -m reporter_app.reporter_server --interval 30
   ```
   Acesse em `http://127.0.0.1:8788`.

---

## 3. Estrutura de Pastas

```text
<CAMINHO_DO_PROJETO>/
├── .env.example
├── .gitignore
├── README.md
├── requirements.txt
├── agent/
│   ├── __init__.py
│   ├── ai_engine.py
│   ├── auth.py
│   ├── benchmark_logger.py
│   ├── cli.py
│   ├── config.py
│   ├── cooling_strategies.py
│   ├── crypto_vault.py
│   ├── flow_control.py
│   ├── health_advisor.py
│   ├── http_base.py
│   ├── performance_optimizer.py
│   ├── safety_guardrails.py
│   ├── storage.py
│   ├── telemetry.py
│   ├── web_server.py
│   └── win32_native.py
├── agent_ui/
│   ├── app.js
│   ├── index.html
│   └── styles.css
├── ze_assistant/
│   ├── __init__.py
│   ├── brain.py
│   ├── config.py
│   ├── main.py
│   ├── market_tv.py
│   ├── tools.py
│   └── voice_io.py
├── scripts/
│   ├── launch_agent.bat
│   ├── launch_agent_admin.bat
│   ├── launch_cli.bat
│   ├── launch_ze_admin.bat
│   └── phase1_diagnostics.py
├── docs/
│   └── ESTRUTURA.md
├── reporter_app/          # Painel separado de relatórios periódicos (porta 8788)
├── tests/                 # Testes de guardrails e criptografia
├── data/                  # Dados locais criptografados (ignorado no Git)
└── reports/               # Relatórios gerados automaticamente
```

---

## 4. Código-Fonte
### `README.md`

````markdown
# IA-HARD & IA-HARD Studio

**IA-HARD** é um controlador inteligente dedicado exclusivamente ao **gerenciamento térmico, controle de fluxo ideal, otimização de desempenho e monitoramento preditivo de vida útil de peças**, arquitetado sob medida para o hardware real diagnosticado na Fase 1.

---

## 1. Diagnóstico Real do Hardware (Fase 1)

| Componente | Especificação Detectada | Status / Observação |
|---|---|---|
| **Notebook** | Lenovo **IdeaPad Slim 3 15IRH10** (`83NS`, placa `LNVNB161216`) | BIOS `QDCN32WW`, Modern Standby S0ix |
| **Sistema Operacional** | Microsoft **Windows 11 Pro** (Build `26300`, 64-bit) | VBS / HVCI (Isolamento de Núcleo) **Ativo** |
| **Processador (CPU)** | **13th Gen Intel Core i5-13420H** (4 P-Cores + 4 E-Cores / 12 Threads) | Undervolt via software **bloqueado** pela Intel/BIOS (Plundervolt + VBS) |
| **GPU** | **Intel UHD Graphics** (Integrada, driver `32.0.101.7088`) | Compartilha memória RAM do sistema |
| **Memória RAM** | **8 GB DDR5-5600** (operando a 4800 MT/s, **Single-Channel**) | **Gargalo crítico detectado (~90% em uso, Commit >18 GB)** |
| **Armazenamento** | **SSD NVMe Micron MTFDKCD512QGN-1BN1AABLA** (512 GB) | `141.7 GB` livres de `475.8 GB` (`Status: OK`) |
| **Bateria** | **L24M3PK3** (SMP, LiP, `50.000 mWh` fábrica / `48.470 mWh` atual) | **Saúde 96,94%** (`25` ciclos) |
| **Controle EC / Ventoinha** | Interface WMI **`LENOVO_GAMEZONE_DATA`** detectada | `GetCPUTemp`, `GetFan1Speed`, `SetSmartFanMode`, `SetFanCooling` (**requer Administrador**) |

---

## 2. Arquitetura (3 Módulos Integrados)

1. **IA-HARD — Controlador Térmico e de Desempenho (`agent/` + `agent_ui/` — porta `8765`):**
   - `scripts/phase1_diagnostics.py` — Inspeção 100% somente leitura do hardware, sensores e bloqueios.
   - `agent/telemetry.py` & `agent/win32_native.py` — Telemetria ultraleve em Python stdlib + Win32 `ctypes` (<0.5% CPU, ~25 MB RAM).
   - `agent/crypto_vault.py`, `agent/storage.py` & `agent/auth.py` — Cofre SQLite criptografado ponta a ponta (`AES-256-GCM`, `Scrypt`, cadeia `HMAC-SHA256`, DPAPI + ACL NTFS).
   - `agent/flow_control.py` — Controle de energia `powercfg` (AC vs Bateria) e Lenovo `SmartFanMode` / `FanCooling` com histerese.
   - `agent/cooling_strategies.py` — Controle de Turbo Boost (`PERFBOOSTMODE`), `PROCTHROTTLEMAX`, contenção de processos vilões nos **E-Cores (`0x0F00`)** e diagnóstico assistido de Undervolt.
   - `agent/performance_optimizer.py` — Priorização de apps em primeiro plano (jogos nos **P-Cores `0x00FF`**, IDEs/render em todos os threads) + alívio seguro de RAM (`EmptyWorkingSet`) quando os 8 GB saturam.
   - `agent/safety_guardrails.py` — **Failsafe Térmico >= 85 °C**, **Modo Simulação (Dry-Run)** padrão, **Human-in-the-Loop**, bloqueio contra desligar ventoinhas e **Restauração Padrão de Fábrica**.
   - `agent/ai_engine.py` — Motor adaptativo que alterna suavemente entre **Modo Frio / Silencioso**, **Modo Equilibrado (Fluxo Ideal)** e **Modo Desempenho Máximo**.
   - `agent/health_advisor.py` — Motor preditivo que detecta limites de desgaste/gargalo em RAM, Bateria, SSD, Refrigeração/Pasta Térmica, CPU e GPU.
   - `agent/benchmark_logger.py` — Logs comparativos **Antes vs. Depois** das otimizações.

2. **IA-HARD Studio — Painel de Relatórios Separado (`reporter_app/` — porta `8788`):**
   - Programa independente com design gráfico profissional, gauge vetorial de saúde global, radar proativo de **alertas de troca/upgrade de peças**, curva histórica SVG, comparativo Antes vs. Depois e **agendador automático** de relatórios em **HTML imprimível/PDF**, **Markdown** e **JSON** na pasta `reports/`.

3. **Assistente de Voz "Zé" (`ze_assistant/`):**
   - Assistente de voz acoplado ao núcleo IA-HARD, otimizado para Windows 11 com 8 GB de RAM (sem PyAudio, usando `sounddevice`, `numpy`, `edge-tts`, `miniaudio`, `httpx` e `python-dotenv`).
   - `ze_assistant/main.py` — Ponto de entrada com modos *Wake Word* (`"Zé"` / `"Ei Zé"`), *Push-to-Talk* (`--ptt`), terminal em texto (`--text`) e controle ativo (`--live`).
   - `ze_assistant/voice_io.py`, `ze_assistant/brain.py`, `ze_assistant/tools.py` & `ze_assistant/config.py` — Captura VAD e STT via Groq Whisper (`whisper-large-v3-turbo`), roteamento híbrido local + LLM (Gemini `gemini-2.5-flash` / Groq `llama-3.3-70b-versatile`) com cota diária, TTS em PT-BR (`edge-tts`) e consulta segura ao Vault do Obsidian.

---

## 3. Guia Rápido de Uso & Permissões

### Pré-requisitos
- Python 3.10+ (executado via `py` no Windows).
- Instale as dependências do núcleo IA-HARD e do assistente de voz "Zé":
  ```powershell
  py -m pip install -r requirements.txt
  ```
- Para usar o assistente de voz "Zé", copie `.env.example` para `.env` na raiz do projeto e preencha suas chaves (`GEMINI_API_KEY`, `GROQ_API_KEY` e `OBSIDIAN_VAULT_PATH`).

### Passo 1 — Testar em Modo Simulação (Dry-Run) Primeiro (Sem Admin)
1. Execute **`scripts/launch_agent.bat`** (ou `py -m agent.web_server`).
2. O painel abre em `http://127.0.0.1:8765` com **SIMULAÇÃO (DRY-RUN) ATIVADA** por padrão.
3. Observe a telemetria, as decisões da IA e o log de comandos simulados **sem alterar nada no sistema**.

### Passo 2 — Liberar Controles Reais (Lenovo WMI SmartFan + powercfg)
- Execute **`scripts/launch_agent_admin.bat`** e aceite o prompt UAC do Windows.
- Mesmo como Administrador, o agente **inicia em Dry-Run** por segurança. Quando revisar os comandos e estiver confortável, clique em **Alternar Simulação / Ativo** no painel.
- Ações críticas (registro do sistema, TDP, encerrar processos desconhecidos) sempre exigem clique explícito em **Aprovar e Executar** na fila *Human-in-the-Loop*.
- Para desfazer tudo instantaneamente, clique em **Restaurar Padrão de Fábrica**.

### Passo 3 — Abrir o Programa Separado de Relatórios Constantes
- Execute `py -m reporter_app.reporter_server --interval 30`.
- Acesse `http://127.0.0.1:8788`.
- Relatórios completos em HTML (pronto para imprimir/PDF), Markdown e JSON são gerados automaticamente na pasta `reports/` e ficam listados no histórico do painel.

### Passo 4 — CLI Interativa Ultraleve (Opcional)
- Execute **`scripts/launch_cli.bat`** ou `py -m agent.cli` (ou `py -m agent.cli --once` para snapshot único).

### Passo 5 — Assistente de Voz "Zé"
- Execute **`scripts/launch_ze_admin.bat`** (como Administrador) ou `py -m ze_assistant.main`.
- Opções úteis: `--text` (modo texto sem microfone), `--ptt` (*Push-to-Talk*), `--live` (fora do modo *Dry-Run*), `--no-tts` e `--no-agent-loop`.

---

## 4. Segurança e Regras Invioláveis
- **Failsafe Térmico >= 85 °C**: prioriza resfriamento máximo e reduz carga/Turbo Boost automaticamente.
- **Nunca desativa ventoinhas (0%)** nem proteções térmicas nativas (PROCHOT).
- **Nunca aplica voltagens/undervolt automaticamente** (e identifica o bloqueio de firmware do i5-13420H + VBS).
- **Reversibilidade total**: snapshot das configurações originais gravado automaticamente no cofre SQLite criptografado (`data/secure_vault.db`).
````

### `.env.example`

```dotenv
# ==============================================================================
# IA-HARD + Assistente de Voz "Zé" — Variáveis de Ambiente
# Copie este arquivo para ".env" na raiz do projeto e preencha suas chaves.
# Nunca commite o arquivo ".env".
# ==============================================================================

# Chaves de API (obrigatórias para Nível 2 / STT)
GEMINI_API_KEY=sua_chave_gemini_aqui
GROQ_API_KEY=sua_chave_groq_aqui

# Caminho do seu Vault do Obsidian (ex: <CAMINHO_DO_PROJETO>\Obsidian Vault)
OBSIDIAN_VAULT_PATH=<CAMINHO_DO_PROJETO>\Obsidian Vault

# ------------------------------------------------------------------------------
# Ajustes opcionais (valores padrão otimizados para Windows 11 com 8 GB RAM)
# ------------------------------------------------------------------------------
ZE_GEMINI_MODEL=gemini-2.5-flash
ZE_GROQ_MODEL=llama-3.3-70b-versatile
ZE_GROQ_STT_MODEL=whisper-large-v3-turbo

# Voz PT-BR do edge-tts (ex: pt-BR-AntonioNeural ou pt-BR-FranciscaNeural)
ZE_TTS_VOICE=pt-BR-AntonioNeural
ZE_TTS_RATE=+5%

# Trava diária de chamadas de IA (Nível 1 local continua funcionando sem limite)
ZE_DAILY_LLM_LIMIT=120

# Sensibilidade do microfone (VAD RMS — aumente p/ 0.025 em ambiente barulhento)
ZE_VAD_RMS_THRESHOLD=0.015

# Pastas extras do Obsidian bloqueadas antes de enviar conteúdo para APIs (separadas por vírgula)
ZE_SENSITIVE_OBSIDIAN_DIRS=privado,senhas,financeiro,pessoal,segredos
```

### `agent/__init__.py`

```python
"""IA-HARD — Gerenciamento Térmico, Otimização de Desempenho e Saúde de Hardware."""

__version__ = "1.0.0"
```

### `agent/ai_engine.py`

```python
"""Orquestrador principal do agente térmico: decide perfis, aplica guardrails e registra histórico."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

from .benchmark_logger import BenchmarkLogger
from .config import (
    FAILSAFE_TEMP_C,
    FAST_POLL_INTERVAL_SEC,
    HEALTH_EVAL_INTERVAL_SEC,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_SUB_PROCESSOR,
    PROFILES,
    PROFILE_SWITCH_COOLDOWN_SEC,
    ThermalProfile,
)
from .cooling_strategies import CoolingStrategies
from .flow_control import FlowController
from .health_advisor import HardwareHealthAdvisor
from .performance_optimizer import PerformanceOptimizer
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage, utc_now_iso
from .telemetry import TelemetryCollector
from .win32_native import is_admin, run_command

log = logging.getLogger(__name__)


def _serialize_profile(p: ThermalProfile) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "max_proc_ac": p.max_proc_ac,
        "max_proc_dc": p.max_proc_dc,
        "target_temp_c": p.target_temp_c,
    }


def _format_machine_label(diagnostics: dict[str, Any]) -> str:
    hw = diagnostics.get("hardware") or {}
    comp = hw.get("computer") or {}
    cpus = hw.get("cpu") or []
    gpus = hw.get("gpus") or []
    ram_total = comp.get("TotalPhysicalMemory")
    ram_gb = f"{round(int(ram_total) / (1024**3))} GB RAM" if ram_total else ""
    parts = [
        f"{comp.get('Manufacturer', '')} {comp.get('SystemFamily', '')}".strip(),
        cpus[0].get("Name", "") if isinstance(cpus, list) and cpus else "",
        ram_gb,
        gpus[0].get("Name", "") if isinstance(gpus, list) and gpus else "",
    ]
    return " • ".join(p for p in parts if p) or "Hardware Local"


class IAHardAgent:
    def __init__(self, dry_run: bool = True, auto_mode: bool = True) -> None:
        self.storage = AgentStorage()
        self.telemetry = TelemetryCollector()
        self.guardrails = SafetyGuardrails(self.storage, dry_run=dry_run)
        self.flow = FlowController(self.storage, self.guardrails)
        self.cooling = CoolingStrategies(self.storage, self.guardrails)
        self.perf = PerformanceOptimizer(self.storage, self.guardrails)
        self.health_advisor = HardwareHealthAdvisor()
        self.benchmarks = BenchmarkLogger(self.storage)

        self.auto_mode = auto_mode
        self.active_profile_id = "balanced"
        self.last_profile_switch_ts = 0.0
        self.last_health_eval_ts = 0.0
        self.last_ai_reasoning = "Inicializando motor adaptativo..."
        self.latest_sample: dict[str, Any] = {}
        self.latest_health: dict[str, Any] | None = self.storage.get_latest_health_snapshot()
        self.latest_villains: list[dict[str, Any]] = []
        self.latest_io_findings: list[str] = []

        self._temp_window: deque[float] = deque(maxlen=15)
        self._cpu_window: deque[float] = deque(maxlen=15)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._machine_label = _format_machine_label(self.telemetry.get_hardware_profile())

        self.step(force_deep=True, force_health=True)
        self._ensure_initial_baseline()

    def _ensure_initial_baseline(self) -> None:
        if self.storage.get_benchmark_sessions(limit=1) or not self.latest_sample:
            return
        s = self.latest_sample
        self.storage.save_benchmark_session(
            {
                "ts_start": s["ts"],
                "ts_end": s["ts"],
                "phase": "baseline",
                "profile_id": "balanced",
                "sample_count": 1,
                "avg_temp_c": s.get("temp_c"),
                "max_temp_c": s.get("temp_c"),
                "avg_cpu_pct": s.get("cpu_pct"),
                "avg_cpu_freq_mhz": s.get("cpu_freq_mhz"),
                "avg_ram_pct": s.get("ram_used_pct"),
                "throttle_events": 1 if int(s.get("throttle_reasons") or 0) > 0 else 0,
                "notes": "Baseline inicial automático antes de otimizações ativas",
            }
        )

    @property
    def active_profile(self) -> ThermalProfile:
        return PROFILES[self.active_profile_id]

    def set_dry_run(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.guardrails.dry_run = bool(enabled)
            self.storage.log_action(
                "system", "mode_change",
                f"Modo Simulação (Dry-Run) -> {'ATIVADO' if enabled else 'DESATIVADO (Ativo)'}",
                "applied", "Alterado pelo usuário",
            )
            return {"ok": True, "dry_run": self.guardrails.dry_run}

    def set_profile(self, profile_id: str, manual: bool = True) -> dict[str, Any]:
        if profile_id not in PROFILES:
            return {"ok": False, "error": f"Perfil inválido: {profile_id}"}
        with self._lock:
            self.active_profile_id = profile_id
            if manual:
                self.auto_mode = False
            self.last_profile_switch_ts = time.monotonic()
            self.last_ai_reasoning = (
                f"Perfil '{PROFILES[profile_id].name}' escolhido manualmente."
                if manual
                else f"Motor adaptativo ativou '{PROFILES[profile_id].name}'."
            )
            on_ac = bool(self.latest_sample.get("on_ac", True))
            fs = self.guardrails.failsafe.active
            res_pwr = self.flow.apply_power_profile(self.active_profile, on_ac=on_ac, failsafe=fs, force=True)
            res_fan = self.flow.apply_lenovo_fan_curve(self.active_profile, self.latest_sample.get("temp_c"), failsafe=fs)
            return {"ok": True, "profile": profile_id, "auto_mode": self.auto_mode, "power": res_pwr, "fan": res_fan}

    def set_auto_mode(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.auto_mode = bool(enabled)
            self.last_ai_reasoning = (
                "Modo adaptativo ativado: ajustando perfil conforme app em foco, energia e temperatura."
                if enabled
                else f"Modo manual fixo em '{self.active_profile.name}'."
            )
            return {"ok": True, "auto_mode": self.auto_mode}

    def _decide_adaptive_profile(self, sample: dict[str, Any]) -> tuple[str, str]:
        on_ac = bool(sample.get("on_ac", True))
        bat_pct = sample.get("battery_pct")
        fg_cat = str(sample.get("fg_category") or "general")
        fg_proc = str(sample.get("fg_process") or "desktop")
        temp_c = sample.get("temp_c")
        avg_cpu = sum(self._cpu_window) / len(self._cpu_window) if self._cpu_window else float(sample.get("cpu_pct") or 0.0)
        avg_temp = sum(self._temp_window) / len(self._temp_window) if self._temp_window else (float(temp_c) if temp_c is not None else 45.0)

        if not on_ac:
            if (bat_pct is not None and bat_pct <= 35) or fg_cat in {"light_productivity", "general"}:
                return "quiet", f"Na bateria ({bat_pct}%) com '{fg_proc}' — priorizando autonomia e baixa temperatura."
            return "balanced", f"Na bateria ({bat_pct}%) com carga ativa ('{fg_proc}') — mantendo equilíbrio."

        if fg_cat in {"gaming", "heavy_creative"}:
            if avg_temp >= 80.0:
                return "balanced", f"'{fg_proc}' ativo, mas média em {avg_temp:.1f} °C — segurando em Equilibrado."
            return "performance", f"Tomada AC + '{fg_proc}' ({fg_cat}) em foco com folga térmica ({avg_temp:.1f} °C)."

        if fg_cat == "dev_ide":
            if avg_cpu >= 55.0 and avg_temp < 76.0:
                return "performance", f"Carga pesada em IDE ('{fg_proc}', CPU {avg_cpu:.0f}%) — acelerando build."
            return "balanced", f"Ambiente de desenvolvimento ('{fg_proc}') — Fluxo Ideal (Equilibrado)."

        if avg_cpu < 18.0 and float(sample.get("gpu_pct") or 0.0) < 20.0:
            return "quiet", f"Uso leve ('{fg_proc}', CPU {avg_cpu:.0f}%, {avg_temp:.1f} °C) — Modo Frio/Silencioso."

        return "balanced", f"Uso misto ('{fg_proc}', CPU {avg_cpu:.0f}%, {avg_temp:.1f} °C) — Modo Equilibrado."

    def step(self, force_deep: bool = False, force_health: bool = False) -> dict[str, Any]:
        # Coleta CIM/PowerShell fora do lock para não travar requisições HTTP enquanto o PowerShell responde
        with self._lock:
            cur_profile = self.active_profile_id
            cur_fs = self.guardrails.failsafe.active

        sample = self.telemetry.collect(active_profile=cur_profile, failsafe_active=cur_fs, force_deep=force_deep)

        with self._lock:
            if sample.get("temp_c") is not None:
                self._temp_window.append(float(sample["temp_c"]))
            if sample.get("cpu_pct") is not None:
                self._cpu_window.append(float(sample["cpu_pct"]))

            fs_changed, fs_msg = self.guardrails.evaluate_failsafe(
                sample.get("temp_c"), int(sample.get("throttle_reasons") or 0)
            )
            sample["failsafe_active"] = self.guardrails.failsafe.active
            if fs_changed:
                self.last_ai_reasoning = fs_msg
                self.storage.log_action(
                    "failsafe", "thermal_failsafe", "Failsafe Térmico",
                    "triggered" if self.guardrails.failsafe.active else "released", fs_msg,
                )

            now_mono = time.monotonic()
            on_ac = bool(sample.get("on_ac", True))
            if self.guardrails.failsafe.active:
                self.flow.apply_power_profile(self.active_profile, on_ac=on_ac, failsafe=True)
                self.flow.apply_lenovo_fan_curve(self.active_profile, sample.get("temp_c"), failsafe=True)
            else:
                if self.auto_mode:
                    desired_id, reason = self._decide_adaptive_profile(sample)
                    if desired_id == self.active_profile_id:
                        self.last_ai_reasoning = reason
                    elif (now_mono - self.last_profile_switch_ts) >= PROFILE_SWITCH_COOLDOWN_SEC:
                        self.active_profile_id = desired_id
                        self.last_profile_switch_ts = now_mono
                        self.last_ai_reasoning = reason

                sample["active_profile"] = self.active_profile_id
                self.flow.apply_power_profile(self.active_profile, on_ac=on_ac, failsafe=False)
                self.flow.apply_lenovo_fan_curve(self.active_profile, sample.get("temp_c"), failsafe=False)

            fg_pid = int(sample.get("fg_pid") or 0)
            fg_proc = str(sample.get("fg_process") or "")
            top_procs = sample.get("top_processes") or []

            self.latest_villains = self.cooling.detect_heat_villains(
                top_procs, fg_pid, fg_proc, cpu_threshold=self.active_profile.bg_cpu_villain_threshold_pct
            )
            if self.latest_villains:
                self.cooling.contain_background_villains(self.latest_villains, self.active_profile)

            self.perf.optimize_foreground_app(
                fg_pid, fg_proc, str(sample.get("fg_category") or "general"),
                failsafe=self.guardrails.failsafe.active,
            )
            self.perf.optimize_ram_pressure(float(sample.get("ram_used_pct") or 0.0), top_procs, fg_pid, self.active_profile)
            self.latest_io_findings = self.perf.analyze_io_bottlenecks(sample)

            self.latest_sample = sample
            self.storage.insert_telemetry(sample)
            self.benchmarks.record_sample(sample)

            if force_health or (now_mono - self.last_health_eval_ts) >= HEALTH_EVAL_INTERVAL_SEC:
                recent = self.storage.get_recent_telemetry(limit=60)
                self.latest_health = self.health_advisor.evaluate(sample, recent, self.telemetry.get_hardware_profile())
                self.storage.save_health_snapshot(self.latest_health)
                self.last_health_eval_ts = now_mono

            return sample

    def approve_action(self, approval_id: int, approve: bool, note: str = "") -> dict[str, Any]:
        item = self.storage.get_approval_by_id(approval_id)
        if not item:
            return {"ok": False, "error": f"Solicitação #{approval_id} não encontrada."}
        if item["status"] != "pending":
            return {"ok": False, "error": f"Solicitação #{approval_id} já resolvida ({item['status']})."}

        if not approve:
            self.storage.resolve_approval(approval_id, "rejected", note or "Recusado pelo usuário")
            self.storage.log_action("hitl", item["action_type"], item["title"], "rejected", note or "Recusado pelo usuário")
            return {"ok": True, "status": "rejected"}

        atype = item["action_type"]
        payload = item.get("payload") or {}
        final_status = "executed"
        exec_msg = "Aprovação registrada."

        if atype == "unlock_hidden_power_knob":
            if not is_admin():
                final_status = "approved_pending_admin"
                exec_msg = "Requer privilégio de Administrador (execute scripts/launch_agent_admin.bat)."
            else:
                ok, out, err = run_command(
                    ["powercfg", "-attributes", POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, "-ATTRIB_HIDE"]
                )
                final_status = "executed" if ok else "execution_failed"
                exec_msg = out or err or "Turbo Boost desbloqueado no Painel de Energia."
        elif atype == "terminate_unknown_process":
            pid = int(payload.get("pid") or 0)
            ok, out, err = run_command(["taskkill", "/PID", str(pid)])
            final_status = "executed" if ok else "execution_failed"
            exec_msg = out or err or f"Processo {pid} encerrado."
        elif atype == "tdp_limit":
            final_status = "approved_advisory"
            exec_msg = "Aprovado; com VBS/HVCI ativo o controle é aplicado via Lenovo SmartFan/powercfg."

        self.storage.resolve_approval(approval_id, final_status, exec_msg)
        self.storage.log_action("hitl_approved", atype, item["title"], final_status, exec_msg, item.get("command_preview", ""))
        return {"ok": True, "status": final_status, "message": exec_msg}

    def start_background_loop(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.step()
                except Exception:
                    log.exception("Erro no ciclo de telemetria do agente")
                self._stop_event.wait(FAST_POLL_INTERVAL_SEC)

        self._thread = threading.Thread(target=_loop, name="IAHardLoop", daemon=True)
        self._thread.start()

    def stop_background_loop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5.0)

    def get_full_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ts": utc_now_iso(),
                "is_admin": is_admin(),
                "dry_run": self.guardrails.dry_run,
                "auto_mode": self.auto_mode,
                "machine_label": self._machine_label,
                "active_profile": _serialize_profile(self.active_profile),
                "available_profiles": [_serialize_profile(p) for p in PROFILES.values()],
                "ai_reasoning": self.last_ai_reasoning,
                "failsafe": {
                    "active": self.guardrails.failsafe.active,
                    "threshold_c": FAILSAFE_TEMP_C,
                    "events_count": self.guardrails.failsafe.events_count,
                    "last_reason": self.guardrails.failsafe.last_reason,
                },
                "telemetry": self.latest_sample,
                "history": self.storage.get_recent_telemetry(limit=60),
                "villains": self.latest_villains,
                "io_findings": self.latest_io_findings,
                "undervolt_advisory": self.cooling.get_undervolt_advisory(self.telemetry.get_hardware_profile()),
                "health": self.latest_health,
                "approvals_pending": self.storage.get_approvals(status="pending", limit=20),
                "recent_actions": self.storage.get_recent_actions(limit=25),
                "benchmarks": self.benchmarks.get_comparison_summary(),
                "factory_snapshot": self.storage.get_original_factory_snapshot(),
                "db_security": self.storage.get_security_status(),
            }
```

### `agent/auth.py`

```python
"""Autenticação de sessão local integrada às tabelas db_users e auth_sessions."""

from __future__ import annotations

import html
import logging
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie

from .crypto_vault import hash_session_token
from .storage import AgentStorage

log = logging.getLogger(__name__)

COOKIE_NAME = "thermal_ai_session"
SESSION_TTL_SECONDS = 12 * 3600


class AuthManager:
    def __init__(self, storage: AgentStorage | None = None) -> None:
        self.storage = storage if storage is not None else AgentStorage()
        self._lock = threading.RLock()
        self._failed_attempts: dict[str, list[float]] = {}

    def _is_rate_limited(self, client_ip: str) -> bool:
        now = time.time()
        recent = [t for t in self._failed_attempts.get(client_ip, []) if (now - t) < 120]
        self._failed_attempts[client_ip] = recent
        return len(recent) >= 8

    def authenticate(self, username: str, password: str, client_ip: str = "127.0.0.1") -> tuple[bool, str | None, str]:
        uname = username.strip()
        with self._lock:
            if self._is_rate_limited(client_ip):
                self.storage.record_audit(uname or "unknown", "login_rate_limited", {"ip": client_ip})
                return False, None, "Muitas tentativas inválidas. Aguarde 2 minutos."

            if not self.storage.verify_user_credentials(uname, password):
                self._failed_attempts.setdefault(client_ip, []).append(time.time())
                self.storage.record_audit(uname or "unknown", "login_failed", {"ip": client_ip})
                return False, None, "Usuário ou senha incorretos."

            self._failed_attempts.pop(client_ip, None)
            token = secrets.token_urlsafe(32)
            self.storage.create_session(hash_session_token(token), uname, time.time() + SESSION_TTL_SECONDS)
            self.storage.record_audit(uname, "login_success", {"ip": client_ip})
            return True, token, "Autenticado com sucesso."

    def _extract_session_token(self, cookie_header: str | None) -> str | None:
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except CookieError as exc:
            log.debug("Cookie malformado ignorado: %s", exc)
            return None
        morsel = cookie.get(COOKIE_NAME)
        return morsel.value.strip() if (morsel and morsel.value) else None

    def validate_cookie_header(self, cookie_header: str | None) -> str | None:
        if not self.storage.has_any_user():
            return "anonymous"
        token = self._extract_session_token(cookie_header)
        if not token:
            return None
        return self.storage.get_session_user(hash_session_token(token))

    def revoke_cookie_header(self, cookie_header: str | None) -> None:
        token = self._extract_session_token(cookie_header)
        if not token:
            return
        token_hash = hash_session_token(token)
        user = self.storage.get_session_user(token_hash) or "admin"
        self.storage.revoke_session(token_hash)
        self.storage.record_audit(user, "logout", {})

    @staticmethod
    def build_set_cookie(token: str) -> str:
        return f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"

    @staticmethod
    def build_clear_cookie() -> str:
        return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


def render_login_html(app_title: str, subtitle: str, error_msg: str = "") -> bytes:
    err_block = f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ""
    page = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Login — {html.escape(app_title)}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI Variable', 'Segoe UI', system-ui, sans-serif;
    min-height: 100vh; display: grid; place-items: center; padding: 24px;
    background:
      radial-gradient(800px 400px at 15% 10%, rgba(56,189,248,0.14), transparent 60%),
      radial-gradient(700px 400px at 85% 90%, rgba(99,102,241,0.14), transparent 60%),
      #060a14;
    color: #f8fafc;
  }}
  .card {{
    width: 100%; max-width: 420px; padding: 32px 30px; border-radius: 20px;
    background: #0d1424; border: 1px solid rgba(148,163,184,0.18);
    box-shadow: 0 25px 60px rgba(0,0,0,0.5);
  }}
  .eyebrow {{ font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.14em; color: #38bdf8; font-weight: 700; }}
  h1 {{ font-size: 1.45rem; letter-spacing: -0.02em; margin: 6px 0 4px; }}
  .sub {{ font-size: 0.84rem; color: #94a3b8; margin-bottom: 22px; }}
  label {{ display: block; font-size: 0.8rem; font-weight: 600; color: #cbd5e1; margin-bottom: 6px; }}
  input {{
    width: 100%; padding: 11px 13px; border-radius: 10px; border: 1px solid rgba(148,163,184,0.22);
    background: #070c17; color: #fff; font-size: 0.92rem; margin-bottom: 15px; outline: none;
  }}
  input:focus {{ border-color: #38bdf8; box-shadow: 0 0 0 3px rgba(56,189,248,0.18); }}
  button {{
    width: 100%; padding: 11px 16px; border: none; border-radius: 11px; cursor: pointer;
    background: linear-gradient(135deg, #0ea5e9, #6366f1); color: #fff;
    font-size: 0.92rem; font-weight: 700; box-shadow: 0 10px 24px rgba(14,165,233,0.25);
  }}
  button:hover {{ filter: brightness(1.08); }}
  .err {{
    background: rgba(244,63,94,0.16); border: 1px solid rgba(244,63,94,0.45);
    color: #fda4af; padding: 10px 12px; border-radius: 10px; font-size: 0.83rem; margin-bottom: 16px;
  }}
  .foot {{ margin-top: 16px; font-size: 0.74rem; color: #64748b; text-align: center; }}
</style>
</head>
<body>
  <div class="card">
    <div class="eyebrow">Cofre Criptografado • AES-256-GCM + Scrypt</div>
    <h1>{html.escape(app_title)}</h1>
    <div class="sub">{html.escape(subtitle)}</div>
    {err_block}
    <form method="POST" action="/login">
      <label for="username">Usuário</label>
      <input id="username" name="username" type="text" autocomplete="username" required autofocus value="admin">
      <label for="password">Senha</label>
      <input id="password" name="password" type="password" autocomplete="current-password" required>
      <button type="submit">Desbloquear e Entrar</button>
    </form>
    <div class="foot">Banco criptografado • Sessão SHA-256 HttpOnly • Cadeia HMAC</div>
  </div>
</body>
</html>"""
    return page.encode("utf-8")
```

### `agent/benchmark_logger.py`

```python
"""Registro de janelas comparativas (baseline vs. otimizado) para medir ganho térmico e de RAM."""

from __future__ import annotations

from typing import Any

from .storage import AgentStorage, utc_now_iso


class BenchmarkLogger:
    def __init__(self, storage: AgentStorage) -> None:
        self.storage = storage
        self._active_phase: str | None = None
        self._phase_start: str | None = None
        self._phase_profile = "balanced"
        self._buffer: list[dict[str, Any]] = []

    def start_capture(self, phase: str, profile_id: str) -> dict[str, Any]:
        self._active_phase = phase
        self._phase_start = utc_now_iso()
        self._phase_profile = profile_id
        self._buffer = []
        return {"ok": True, "phase": phase, "profile_id": profile_id, "ts_start": self._phase_start}

    def record_sample(self, sample: dict[str, Any]) -> None:
        if self._active_phase is not None:
            self._buffer.append(sample)

    def finish_capture(self, notes: str = "") -> dict[str, Any]:
        if self._active_phase is None or not self._buffer:
            return {"ok": False, "error": "Nenhuma captura ativa ou sem amostras coletadas."}

        def _vals(key: str) -> list[float]:
            return [float(s[key]) for s in self._buffer if s.get(key) is not None]

        temps, cpus, freqs, rams = _vals("temp_c"), _vals("cpu_pct"), _vals("cpu_freq_mhz"), _vals("ram_used_pct")
        session = {
            "ts_start": self._phase_start,
            "ts_end": utc_now_iso(),
            "phase": self._active_phase,
            "profile_id": self._phase_profile,
            "sample_count": len(self._buffer),
            "avg_temp_c": round(sum(temps) / len(temps), 2) if temps else None,
            "max_temp_c": round(max(temps), 2) if temps else None,
            "avg_cpu_pct": round(sum(cpus) / len(cpus), 2) if cpus else None,
            "avg_cpu_freq_mhz": round(sum(freqs) / len(freqs), 1) if freqs else None,
            "avg_ram_pct": round(sum(rams) / len(rams), 2) if rams else None,
            "throttle_events": sum(1 for s in self._buffer if int(s.get("throttle_reasons") or 0) > 0),
            "notes": notes,
        }
        session["id"] = self.storage.save_benchmark_session(session)
        self._active_phase = None
        self._buffer = []
        return {"ok": True, "session": session}

    def get_comparison_summary(self) -> dict[str, Any]:
        sessions = self.storage.get_benchmark_sessions(limit=40)
        latest_base = next((s for s in sessions if s["phase"] == "baseline"), None)
        latest_opt = next((s for s in sessions if s["phase"] == "optimized"), None)

        deltas: dict[str, float] = {}
        if latest_base and latest_opt:
            pairs = (
                ("avg_temp_c", "avg_temp_delta_c", 2),
                ("max_temp_c", "max_temp_delta_c", 2),
                ("avg_ram_pct", "avg_ram_delta_pct", 2),
                ("avg_cpu_freq_mhz", "avg_freq_delta_mhz", 1),
            )
            for src_key, dst_key, digits in pairs:
                if latest_base.get(src_key) is not None and latest_opt.get(src_key) is not None:
                    deltas[dst_key] = round(float(latest_opt[src_key]) - float(latest_base[src_key]), digits)

        return {
            "active_capture": self._active_phase,
            "active_samples": len(self._buffer),
            "latest_baseline": latest_base,
            "latest_optimized": latest_opt,
            "deltas": deltas,
            "sessions": sessions[:12],
        }
```

### `agent/cli.py`

```python
"""Interface de linha de comando (CLI) para operar o IA-HARD no terminal."""

from __future__ import annotations

import argparse

from agent.ai_engine import IAHardAgent

_HELP_TEXT = "Comandos: status | quiet | balanced | performance | auto | live | dryrun | approvals | approve <id> | reject <id> | reset | quit"


def print_status(agent: IAHardAgent) -> None:
    st = agent.get_full_state()
    t = st["telemetry"]
    h = st["health"] or {}
    temp_str = f"{t['temp_c']:.1f} C ({t.get('temp_source')})" if t.get("temp_c") is not None else "N/D"
    fan_str = f"{t['fan_rpm']} RPM" if t.get("fan_rpm") is not None else "EC automatico (requer Admin/WMI)"

    print("\n" + "=" * 72)
    print(f" IA-HARD  |  Admin: {'SIM' if st['is_admin'] else 'NAO'}  |  Modo: {'DRY-RUN' if st['dry_run'] else 'ATIVO'}")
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
    agent = IAHardAgent(dry_run=dry_run, auto_mode=True)
    agent.start_background_loop()
    print_status(agent)
    print(_HELP_TEXT)

    try:
        while True:
            cmd = input("\nia-hard> ").strip()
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
    parser = argparse.ArgumentParser(description="CLI do IA-HARD")
    parser.add_argument("--once", action="store_true", help="Mostra um snapshot e encerra")
    parser.add_argument("--live", action="store_true", help="Inicia fora do modo Dry-Run")
    args = parser.parse_args()
    if args.once:
        print_status(IAHardAgent(dry_run=not args.live, auto_mode=True))
    else:
        interactive_cli(dry_run=not args.live)
        
```

### `agent/config.py`

```python
"""Constantes, caminhos, limites térmicos e perfis de energia do agente."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
BACKUPS_DIR = DATA_DIR / "backups"
TLS_DIR = DATA_DIR / "tls"
DB_PATH = DATA_DIR / "secure_vault.db"
DPAPI_KEY_PATH = DATA_DIR / "vault.dpapi"
DIAGNOSTICS_PATH = DATA_DIR / "phase1_diagnostics.json"

AGENT_HOST = "127.0.0.1"
AGENT_PORT = 8765
REPORTER_HOST = "127.0.0.1"
REPORTER_PORT = 8788

# GUIDs do subgrupo de processador do Windows powercfg
POWERCFG_SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
POWERCFG_PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
POWERCFG_PROCTHROTTLEMAX = "bc5038f7-23e0-4960-96da-33abaf5935ec"
POWERCFG_PERFBOOSTMODE = "be337238-0d82-4146-a960-4f3749d470c7"

# Valores aceitos em PERFBOOSTMODE (0=desligado, 3=eficiente, 4=eficiente agressivo)
BOOST_DISABLED = 0
BOOST_EFFICIENT_ENABLED = 3
BOOST_EFFICIENT_AGGRESSIVE = 4

# Modos do método WMI LENOVO_GAMEZONE_DATA.SetSmartFanMode
LENOVO_FAN_QUIET = 1
LENOVO_FAN_BALANCED = 2
LENOVO_FAN_PERFORMANCE = 3

# Máscaras de afinidade para Intel Core i5-13420H (4 P-Cores = 0..7, 4 E-Cores = 8..11)
ALL_CORES_MASK = 0x0FFF
PCORE_AFFINITY_MASK = 0x00FF
ECORE_AFFINITY_MASK = 0x0F00

# Limites do failsafe térmico (histerese evita liga/desliga constante)
FAILSAFE_TEMP_C = 85.0
FAILSAFE_EXTREME_TEMP_C = 92.0
FAILSAFE_RELEASE_TEMP_C = 74.0
FAILSAFE_SUSTAINED_SECONDS = 12.0
FAILSAFE_RELEASE_SECONDS = 20.0

PROFILE_SWITCH_COOLDOWN_SEC = 18.0
FAST_POLL_INTERVAL_SEC = 3.0
DEEP_POLL_INTERVAL_SEC = 9.0
HEALTH_EVAL_INTERVAL_SEC = 30.0
BATTERY_REPORT_INTERVAL_SEC = 1800.0

# Processos essenciais do Windows e do próprio agente que não devem ser alterados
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

APP_CATEGORIES = {
    "gaming": {
        "valorant.exe", "cs2.exe", "gta5.exe", "fortniteclient-win64-shipping.exe",
        "league of legends.exe", "minecraft.exe", "javaw.exe", "robloxplayerbeta.exe",
        "cyberpunk2077.exe", "eldenring.exe", "fc24.exe", "fc25.exe", "dota2.exe",
        "genshinimpact.exe", "epicgameslauncher.exe",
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
        description="Mantém temperatura e ruído baixos, desligando Turbo Boost agressivo e limitando teto da CPU.",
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
        description="Ajusta energia e prioridades conforme o aplicativo em foco sem desperdiçar bateria nem aquecer à toa.",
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
        description="Libera potência para jogos, IDEs pesadas e renderização respeitando o teto térmico de 85 °C.",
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
```

### `agent/cooling_strategies.py`

```python
"""Redução de calor: detecção/contenção de processos de fundo e diagnóstico de undervolt."""

from __future__ import annotations

import time
from typing import Any

from .config import (
    BACKGROUND_THROTTLE_CANDIDATES,
    ECORE_AFFINITY_MASK,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_SUB_PROCESSOR,
    PROTECTED_PROCESSES,
    ThermalProfile,
)
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import BELOW_NORMAL_PRIORITY_CLASS, set_process_affinity, set_process_priority

_THROTTLE_CACHE_TTL_SEC = 300.0


class CoolingStrategies:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        # Guarda (nome_processo, timestamp) por PID para evitar reuso de PID e spam de log
        self._handled_pids: dict[int, tuple[str, float]] = {}

    def _is_recently_handled(self, pid: int, name: str, now: float) -> bool:
        self._handled_pids = {k: v for k, v in self._handled_pids.items() if (now - v[1]) < _THROTTLE_CACHE_TTL_SEC}
        entry = self._handled_pids.get(pid)
        return entry is not None and entry[0] == name.lower()

    def detect_heat_villains(
        self,
        top_processes: list[dict[str, Any]],
        fg_pid: int,
        fg_process: str,
        cpu_threshold: float = 10.0,
    ) -> list[dict[str, Any]]:
        villains = []
        fg_low = (fg_process or "").strip().lower()
        for p in top_processes:
            pid = int(p.get("pid") or 0)
            name = str(p.get("name") or "")
            low = name.lower()
            cpu = float(p.get("cpu_pct") or 0.0)
            ram = float(p.get("ram_mb") or 0.0)

            if pid <= 4 or pid == fg_pid or low == fg_low or low in PROTECTED_PROCESSES:
                continue

            is_known_bg = low in BACKGROUND_THROTTLE_CANDIDATES
            if cpu >= cpu_threshold or (is_known_bg and cpu >= max(4.0, cpu_threshold * 0.5)):
                villains.append(
                    {
                        "pid": pid,
                        "name": name,
                        "cpu_pct": cpu,
                        "ram_mb": ram,
                        "known_background_app": is_known_bg,
                        "recommendation": (
                            "Reduzir prioridade (BELOW_NORMAL) e mover para os E-Cores"
                            if is_known_bg
                            else "Processo desconhecido consumindo CPU em segundo plano"
                        ),
                    }
                )
        return villains

    def contain_background_villains(
        self,
        villains: list[dict[str, Any]],
        profile: ThermalProfile,
    ) -> list[dict[str, Any]]:
        """Diminui prioridade e confina processos de fundo aos E-Cores sem encerrá-los."""
        now = time.monotonic()
        actions = []
        for v in villains[:4]:
            pid, name = int(v["pid"]), str(v["name"])
            if self._is_recently_handled(pid, name, now):
                continue

            if not v["known_background_app"] and v["cpu_pct"] >= 35.0:
                dec = self.guardrails.validate_action(
                    action_type="terminate_unknown_process",
                    title=f"Avaliar processo desconhecido '{name}' (PID {pid} — {v['cpu_pct']}% CPU)",
                    description=(
                        f"'{name}' em segundo plano está consumindo {v['cpu_pct']}% de CPU e {v['ram_mb']} MB de RAM. "
                        "Aguarda sua aprovação antes de encerrar."
                    ),
                    command_preview=f"taskkill /PID {pid}",
                    payload={"pid": pid, "name": name, "cpu_pct": v["cpu_pct"]},
                    risk_level="medium",
                    target_process=name,
                )
                self._handled_pids[pid] = (name.lower(), now)
                actions.append({"pid": pid, "name": name, "status": "queued_for_approval", "approval_id": dec.approval_id})
                continue

            cmd_preview = f"SetPriorityClass(PID={pid}, BELOW_NORMAL) + Affinity(E-Cores 0x{ECORE_AFFINITY_MASK:04X})"
            dec = self.guardrails.validate_action(
                action_type="background_process_throttle",
                title=f"Conter processo de fundo '{name}' (PID {pid})",
                description=f"{v['cpu_pct']}% CPU em segundo plano no {profile.name}. Movendo para E-Cores.",
                command_preview=cmd_preview,
                payload=v,
                risk_level="low",
                target_process=name,
            )
            self._handled_pids[pid] = (name.lower(), now)
            if not dec.allowed:
                actions.append({"pid": pid, "name": name, "status": "simulated", "preview": cmd_preview})
                continue

            ok_p, msg_p = set_process_priority(pid, BELOW_NORMAL_PRIORITY_CLASS)
            ok_a, msg_a = set_process_affinity(pid, ECORE_AFFINITY_MASK)
            status = "applied" if (ok_p or ok_a) else "failed"
            self.storage.log_action(
                "live", "cooling_strategy", f"Contenção '{name}' (PID {pid})",
                status, f"Prioridade: {msg_p} | E-Cores: {msg_a}", cmd_preview,
            )
            actions.append({"pid": pid, "name": name, "status": status})
        return actions

    def request_unlock_turbo_boost_ui(self) -> dict[str, Any]:
        """Enfileira pedido (HITL) para desocultar o seletor de Turbo Boost no Windows."""
        cmd = f"powercfg -attributes {POWERCFG_SUB_PROCESSOR} {POWERCFG_PERFBOOSTMODE} -ATTRIB_HIDE"
        dec = self.guardrails.validate_action(
            action_type="unlock_hidden_power_knob",
            title="Desbloquear controle de Turbo Boost no Painel de Energia (Registro)",
            description="Remove apenas a flag ATTRIB_HIDE do ajuste PERFBOOSTMODE no Windows 11 S0ix.",
            command_preview=cmd,
            payload={"command": cmd},
            risk_level="medium",
        )
        return {
            "requires_approval": dec.requires_approval,
            "approval_id": dec.approval_id,
            "message": dec.blocked_reason,
            "command_preview": cmd,
        }

    def get_undervolt_advisory(self, diagnostics: dict[str, Any]) -> dict[str, Any]:
        locks = diagnostics.get("security_and_locks") or {}
        cpu_name = locks.get("cpu_name") or "CPU não identificada"
        supported = bool(locks.get("undervolt_software_supported", False))
        vbs = bool(locks.get("vbs_running", False))

        if not supported:
            explanation = (
                f"{cpu_name} tem bloqueio de voltagem no firmware (Plundervolt/OC Lock)"
                + (" e VBS/HVCI está ativo no Windows." if vbs else ".")
                + " O agente não altera voltagens automaticamente."
            )
        else:
            explanation = "Nenhum bloqueio evidente detectado; alterações de voltagem continuam exigindo validação manual."

        return {
            "cpu": cpu_name,
            "undervolt_available": supported,
            "vbs_hvci_active": vbs,
            "auto_apply_allowed": False,
            "status_badge": "BLOQUEADO POR FIRMWARE/VBS" if not supported else "REQUER VALIDAÇÃO MANUAL",
            "explanation": explanation,
        }
```

### `agent/crypto_vault.py`

```python
"""Criptografia do banco local: Scrypt, AES-256-GCM (envelope), HMAC, DPAPI e TLS local."""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.x509.oid import NameOID

from .win32_native import run_command

# N=32768 equilibra custo contra força bruta com uso seguro de memória em máquinas de 8 GB
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32
NONCE_LEN = 12


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(raw: bytes) -> tuple[_DATA_BLOB, ctypes.Array[ctypes.c_char]]:
    buf = ctypes.create_string_buffer(raw, len(raw))
    return _DATA_BLOB(len(raw), buf), buf


def dpapi_protect(plaintext: bytes, entropy: bytes = b"ThermalAI-Vault-v1") -> bytes:
    """Cifra bytes vinculados à conta Windows atual via CryptProtectData."""
    if os.name != "nt":
        raise RuntimeError("DPAPI disponível apenas no Windows.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    blob_in, _b1 = _make_blob(plaintext)
    blob_ent, _b2 = _make_blob(entropy)
    blob_out = _DATA_BLOB()

    # Flag 0x1 = CRYPTPROTECT_UI_FORBIDDEN
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in), "ThermalAI Secure Vault", ctypes.byref(blob_ent),
        None, None, 0x1, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptProtectData falhou (Win32 {kernel32.GetLastError()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def dpapi_unprotect(ciphertext: bytes, entropy: bytes = b"ThermalAI-Vault-v1") -> bytes:
    """Decifra bytes previamente protegidos pelo DPAPI do usuário atual."""
    if os.name != "nt":
        raise RuntimeError("DPAPI disponível apenas no Windows.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    blob_in, _b1 = _make_blob(ciphertext)
    blob_ent, _b2 = _make_blob(entropy)
    blob_out = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, ctypes.byref(blob_ent),
        None, None, 0x1, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData falhou (Win32 {kernel32.GetLastError()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def harden_file_acl(path: Path) -> bool:
    """Limita acesso NTFS do arquivo ao usuário logado e ao SYSTEM."""
    user = os.environ.get("USERNAME")
    if os.name != "nt" or not user or not path.exists():
        return False
    ok, _, _ = run_command(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)", "SYSTEM:(F)"],
        timeout=10,
    )
    return ok


def derive_kek(username: str, password: str, salt: bytes) -> bytes:
    material = f"{username.strip()}:{password}".encode("utf-8")
    return Scrypt(salt=salt, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(material)


def derive_subkey(master_dek: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None, info=info).derive(master_dek)


def hash_password_scrypt(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt_b = salt if salt is not None else os.urandom(32)
    digest = Scrypt(salt=salt_b, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(password.encode("utf-8"))
    return salt_b, digest


def verify_password_scrypt(password: str, salt: bytes, expected_hash: bytes) -> bool:
    _, computed = hash_password_scrypt(password, salt)
    return hmac.compare_digest(computed, expected_hash)


def hash_session_token(token: str) -> str:
    """Gera SHA-256 para guardar no banco em vez do cookie em texto puro."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class VaultCipher:
    """Cifra registros JSON com AES-256-GCM e assina a trilha de auditoria com HMAC-SHA256."""

    def __init__(self, deks_by_version: dict[int, bytes], active_version: int) -> None:
        if active_version not in deks_by_version:
            raise ValueError(f"Versão ativa {active_version} ausente no keyring.")
        self._deks = dict(deks_by_version)
        self.active_version = active_version
        self._data_aes = {
            ver: AESGCM(derive_subkey(dek, b"thermal-ai:data-aes256gcm:v1"))
            for ver, dek in self._deks.items()
        }
        self._audit_keys = {
            ver: derive_subkey(dek, b"thermal-ai:audit-hmac-sha256:v1")
            for ver, dek in self._deks.items()
        }

    def iter_deks(self) -> list[tuple[int, bytes]]:
        return list(self._deks.items())

    def next_key_version(self) -> int:
        return max(self._deks) + 1

    def with_new_dek(self, version: int, dek: bytes) -> VaultCipher:
        return VaultCipher({**self._deks, version: dek}, active_version=version)

    def encrypt_json(self, obj: Any, aad_context: str) -> tuple[bytes, bytes, int]:
        plaintext = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        nonce = os.urandom(NONCE_LEN)
        ver = self.active_version
        aad = f"{aad_context}|kv:{ver}".encode("utf-8")
        return nonce, self._data_aes[ver].encrypt(nonce, plaintext, aad), ver

    def decrypt_json(self, nonce: bytes, ciphertext: bytes, key_version: int, aad_context: str) -> Any:
        aes = self._data_aes.get(key_version)
        if aes is None:
            raise KeyError(f"Chave DEK versão {key_version} não disponível.")
        aad = f"{aad_context}|kv:{key_version}".encode("utf-8")
        plaintext = aes.decrypt(nonce, ciphertext, aad)
        return json.loads(plaintext.decode("utf-8"))

    def compute_audit_mac(
        self,
        prev_hash: str,
        ts: str,
        actor: str,
        event_type: str,
        ciphertext: bytes,
        key_version: int | None = None,
    ) -> str:
        ver = self.active_version if key_version is None else key_version
        mac = hmac.new(self._audit_keys[ver], digestmod=hashlib.sha256)
        for part in (prev_hash, "|", ts, "|", actor, "|", event_type, "|"):
            mac.update(part.encode("utf-8"))
        mac.update(ciphertext)
        return mac.hexdigest()

    @staticmethod
    def wrap_dek(dek: bytes, kek: bytes, username: str, key_version: int) -> tuple[bytes, bytes]:
        nonce = os.urandom(NONCE_LEN)
        aad = f"thermal-ai:wrap-dek:v1:{username.strip()}:kv:{key_version}".encode("utf-8")
        return nonce, AESGCM(kek).encrypt(nonce, dek, aad)

    @staticmethod
    def unwrap_dek(nonce: bytes, wrapped_dek: bytes, kek: bytes, username: str, key_version: int) -> bytes:
        aad = f"thermal-ai:wrap-dek:v1:{username.strip()}:kv:{key_version}".encode("utf-8")
        return AESGCM(kek).decrypt(nonce, wrapped_dek, aad)


def ensure_local_tls_certificate(tls_dir: Path) -> tuple[Path, Path]:
    """Cria (uma única vez) certificado X.509 local para 127.0.0.1/localhost."""
    tls_dir.mkdir(parents=True, exist_ok=True)
    cert_path = tls_dir / "localhost_cert.pem"
    key_path = tls_dir / "localhost_key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Thermal AI Local Vault"),
            x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1"),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    key_path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    harden_file_acl(key_path)
    return cert_path, key_path
```

### `agent/flow_control.py`

```python
"""Controle de fluxo de energia (powercfg AC/DC) e modos Lenovo SmartFan com histerese."""

from __future__ import annotations

import time
from typing import Any

from .config import (
    LENOVO_FAN_BALANCED,
    LENOVO_FAN_PERFORMANCE,
    LENOVO_FAN_QUIET,
    ThermalProfile,
)
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import (
    build_lenovo_fan_script,
    build_powercfg_commands,
    is_admin,
    run_command,
    run_powershell,
)

_FAN_MODE_LABELS = {
    LENOVO_FAN_QUIET: "Quiet (Silencioso)",
    LENOVO_FAN_BALANCED: "Balanced (Fluxo Ideal)",
    LENOVO_FAN_PERFORMANCE: "Performance (Alto Fluxo)",
}


class FlowController:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._last_applied_state: dict[str, Any] = {}
        self._last_simulated_state: dict[str, Any] = {}
        self._last_fan_change_ts = 0.0
        self._last_fan_target: tuple[int, int, bool] | None = None
        self._fan_hysteresis_cooldown = 15.0

    def apply_power_profile(
        self,
        profile: ThermalProfile,
        on_ac: bool,
        failsafe: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        max_ac = 70 if failsafe else profile.max_proc_ac
        max_dc = 60 if failsafe else profile.max_proc_dc
        min_ac = 5 if failsafe else profile.min_proc_ac
        min_dc = 5 if failsafe else profile.min_proc_dc
        boost_ac = 0 if failsafe else profile.turbo_boost_ac
        boost_dc = 0 if failsafe else profile.turbo_boost_dc

        target_state = {
            "profile": "failsafe" if failsafe else profile.id,
            "max_ac": max_ac,
            "max_dc": max_dc,
            "min_ac": min_ac,
            "min_dc": min_dc,
            "boost_ac": boost_ac,
            "boost_dc": boost_dc,
        }

        # Evita reaplicar ou encher o banco com logs repetidos no modo Dry-Run
        if not force:
            if not self.guardrails.dry_run and target_state == self._last_applied_state:
                return {"ok": True, "unchanged": True, "target": target_state}
            if self.guardrails.dry_run and not failsafe and target_state == self._last_simulated_state:
                return {"ok": True, "unchanged": True, "simulated": True, "target": target_state}

        commands = build_powercfg_commands(
            scheme="SCHEME_CURRENT",
            max_ac=max_ac,
            max_dc=max_dc,
            min_ac=min_ac,
            min_dc=min_dc,
            boost_ac=boost_ac,
            boost_dc=boost_dc,
        )
        preview = "\n".join(" ".join(c) for c in commands)

        decision = self.guardrails.validate_action(
            action_type="power_profile_update",
            title=f"Ajustar energia -> {'FAILSAFE' if failsafe else profile.name}",
            description=f"AC max={max_ac}% (boost={boost_ac}) | Bateria max={max_dc}% (boost={boost_dc}) | {'Tomada AC' if on_ac else 'Bateria'}",
            command_preview=preview,
            payload=target_state,
            risk_level="low",
            human_approved=failsafe,
        )
        if not decision.allowed:
            self._last_simulated_state = target_state
            return {"ok": True, "simulated": True, "reason": decision.blocked_reason, "preview": preview, "target": target_state}

        results = []
        for cmd in commands:
            ok, out, err = run_command(cmd)
            results.append({"cmd": " ".join(cmd), "ok": ok, "msg": err or out})

        any_ok = any(r["ok"] for r in results)
        if any_ok:
            self._last_applied_state = target_state

        self.storage.log_action(
            "live", "flow_control", f"Fluxo de Energia ({'FAILSAFE' if failsafe else profile.name})",
            "applied" if all(r["ok"] for r in results) else "partial",
            f"AC max={max_ac}%, DC max={max_dc}%, Boost AC/DC={boost_ac}/{boost_dc}",
            preview, details={"results": results, "is_admin": is_admin()},
        )
        return {"ok": any_ok, "simulated": False, "results": results, "target": target_state}

    def apply_lenovo_fan_curve(
        self,
        profile: ThermalProfile,
        temp_c: float | None,
        failsafe: bool = False,
    ) -> dict[str, Any]:
        """Seleciona o modo SmartFan Lenovo com histerese para evitar troca brusca de rotação."""
        now = time.monotonic()
        if not failsafe and (now - self._last_fan_change_ts) < self._fan_hysteresis_cooldown:
            return {"ok": True, "skipped": True, "reason": "Histerese de ventoinha ativa"}

        target_mode = profile.lenovo_fan_mode
        cooling_boost = 0
        if failsafe:
            target_mode = LENOVO_FAN_PERFORMANCE
            cooling_boost = 1
        elif temp_c is not None:
            if temp_c >= (profile.target_temp_c + profile.hysteresis_c):
                target_mode = LENOVO_FAN_PERFORMANCE
            elif temp_c <= (profile.target_temp_c - profile.hysteresis_c) and profile.id != "performance":
                target_mode = LENOVO_FAN_QUIET

        target_key = (target_mode, cooling_boost, self.guardrails.dry_run)
        if not failsafe and target_key == self._last_fan_target:
            return {"ok": True, "unchanged": True, "target_mode": target_mode}

        ps_cmd = build_lenovo_fan_script(target_mode, cooling_boost)
        label = _FAN_MODE_LABELS.get(target_mode, str(target_mode))

        decision = self.guardrails.validate_action(
            action_type="lenovo_fan_mode",
            title=f"Lenovo SmartFan -> {label}",
            description=f"Temp={temp_c}°C | FanCooling={'MAX (100%)' if cooling_boost else 'Automático EC'}",
            command_preview=ps_cmd,
            payload={"target_mode": target_mode, "cooling_boost": cooling_boost},
            risk_level="low",
            human_approved=failsafe,
            fan_target_pct=100 if cooling_boost else 50,
        )
        if not decision.allowed:
            self._last_fan_target = target_key
            self._last_fan_change_ts = now
            return {"ok": True, "simulated": True, "reason": decision.blocked_reason, "preview": ps_cmd}

        if not is_admin():
            self._last_fan_target = target_key
            self._last_fan_change_ts = now
            return {
                "ok": False,
                "needs_admin": True,
                "reason": "Controle Lenovo WMI exige Administrador (execute scripts/launch_agent_admin.bat).",
                "preview": ps_cmd,
            }

        ok, out, err = run_powershell(ps_cmd, timeout=10)
        msg = err or out or "OK"
        if ok:
            self._last_fan_change_ts = now
            self._last_fan_target = target_key
        self.storage.log_action("live", "fan_control", f"Lenovo SmartFan -> {label}", "applied" if ok else "failed", msg, ps_cmd)
        return {"ok": ok, "simulated": False, "target_mode": target_mode, "cooling_boost": cooling_boost, "msg": msg}
```

### `agent/health_advisor.py`

```python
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
```

### `agent/http_base.py`

```python
"""Base HTTP compartilhada pelos painéis locais (auth, headers de segurança, CSRF e estáticos)."""

from __future__ import annotations

import json
import ssl
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .auth import AuthManager, render_login_html
from .config import TLS_DIR
from .crypto_vault import ensure_local_tls_certificate

MAX_BODY_BYTES = 1_048_576  # 1 MB: evita abuso de memória em POSTs locais
STATIC_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
_LOCAL_ORIGINS = {"127.0.0.1", "localhost", "::1"}


class SecureHTTPHandler(BaseHTTPRequestHandler):
    """Subclasses definem auth, ui_dir, app_title, app_subtitle, handle_get e handle_post."""

    auth: AuthManager
    ui_dir: Path
    app_title: str = "IA-HARD"
    app_subtitle: str = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        cache_control: str = "no-store",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self._send_security_headers()
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status, extra_headers=extra_headers)

    def send_html(self, content: bytes, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        self._send_bytes(content, "text/html; charset=utf-8", status=status, extra_headers=extra_headers)

    def redirect(self, location: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", location)
        self._send_security_headers()
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def read_raw_body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return b""
        if length < 0 or length > MAX_BODY_BYTES:
            return None
        return self.rfile.read(length) if length > 0 else b""

    def read_json_body(self) -> dict[str, Any] | None:
        raw = self.read_raw_body()
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def _is_same_local_origin(self) -> bool:
        """Bloqueia POST vindo de sites externos (proteção contra CSRF)."""
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            return False

        origin = (self.headers.get("Origin") or "").strip()
        if not origin or origin.lower() == "null":
            return True

        host = (urlparse(origin).hostname or "").lower()
        return host in _LOCAL_ORIGINS

    def _current_user(self) -> str | None:
        return self.auth.validate_cookie_header(self.headers.get("Cookie"))

    def _serve_static(self, path: str) -> None:
        fname = Path(path.removeprefix("/static/")).name
        fpath = self.ui_dir / fname
        ctype = STATIC_MIME_TYPES.get(fpath.suffix.lower())
        if not ctype or not fpath.exists() or not fpath.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Arquivo estatico nao encontrado")
            return
        self._send_bytes(fpath.read_bytes(), ctype, cache_control="no-cache")

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path

        if path == "/login":
            if self._current_user():
                self.redirect("/")
                return
            self.send_html(render_login_html(self.app_title, self.app_subtitle))
            return

        if path == "/logout":
            self.auth.revoke_cookie_header(self.headers.get("Cookie"))
            self.redirect("/login", {"Set-Cookie": self.auth.build_clear_cookie()})
            return

        user = self._current_user()
        if not user:
            if path.startswith("/api/"):
                self.send_json({"ok": False, "error": "Autenticação necessária."}, status=401)
            else:
                self.redirect("/login")
            return

        if path in {"/", "/index.html"}:
            index_file = self.ui_dir / "index.html"
            if not index_file.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "UI nao encontrada")
                return
            self.send_html(index_file.read_bytes())
            return

        if path.startswith("/static/"):
            self._serve_static(path)
            return

        if not self.handle_get(path, user):
            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint nao encontrado")

    def do_POST(self) -> None:  # noqa: N802
        if not self._is_same_local_origin():
            self.send_json({"ok": False, "error": "Origem não permitida."}, status=403)
            return

        path = urlparse(self.path).path
        client_ip = self.client_address[0] if self.client_address else "127.0.0.1"

        if path == "/login":
            raw = self.read_raw_body()
            if raw is None:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Corpo muito grande")
                return
            form = parse_qs(raw.decode("utf-8", errors="replace"))
            ok, token, msg = self.auth.authenticate(
                (form.get("username") or [""])[0],
                (form.get("password") or [""])[0],
                client_ip,
            )
            if ok and token:
                self.redirect("/", {"Set-Cookie": self.auth.build_set_cookie(token)})
            else:
                self.send_html(render_login_html(self.app_title, self.app_subtitle, msg), status=401)
            return

        if path == "/api/auth/login":
            body = self.read_json_body()
            if body is None:
                self.send_json({"ok": False, "error": "Payload excedeu o limite."}, status=413)
                return
            ok, token, msg = self.auth.authenticate(
                str(body.get("username") or ""), str(body.get("password") or ""), client_ip
            )
            if ok and token:
                self.send_json({"ok": True, "message": msg}, extra_headers={"Set-Cookie": self.auth.build_set_cookie(token)})
            else:
                self.send_json({"ok": False, "error": msg}, status=401)
            return

        if path == "/api/auth/logout":
            self.auth.revoke_cookie_header(self.headers.get("Cookie"))
            self.send_json({"ok": True}, extra_headers={"Set-Cookie": self.auth.build_clear_cookie()})
            return

        user = self._current_user()
        if not user:
            self.send_json({"ok": False, "error": "Autenticação necessária."}, status=401)
            return

        body = self.read_json_body()
        if body is None:
            self.send_json({"ok": False, "error": "Payload excedeu o limite."}, status=413)
            return

        if not self.handle_post(path, user, body):
            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint POST nao encontrado")

    def handle_get(self, path: str, user: str) -> bool:
        return False

    def handle_post(self, path: str, user: str, body: dict[str, Any]) -> bool:
        return False


def wrap_server_tls(server: ThreadingHTTPServer) -> None:
    """Envolve o socket do servidor HTTP com TLS local (certificado X.509 em data/tls)."""
    cert_path, key_path = ensure_local_tls_certificate(TLS_DIR)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
```

### `agent/performance_optimizer.py`

```python
"""Otimização de desempenho: foco em primeiro plano, compactação segura de RAM e alertas de I/O."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from .config import ALL_CORES_MASK, PCORE_AFFINITY_MASK, PROTECTED_PROCESSES, ThermalProfile
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    get_memory_info,
    run_powershell,
    set_process_affinity,
    set_process_priority,
    trim_process_working_set,
)

log = logging.getLogger(__name__)


class PerformanceOptimizer:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._boosted_pid: int | None = None
        self._last_simulated_fg_pid: int | None = None
        self._last_ram_trim_ts = 0.0
        self._ram_trim_cooldown_sec = 45.0

    def optimize_foreground_app(
        self,
        fg_pid: int,
        fg_process: str,
        fg_category: str,
        failsafe: bool = False,
    ) -> dict[str, Any]:
        if failsafe:
            return {"ok": True, "skipped": True, "reason": "Failsafe térmico ativo"}

        low = (fg_process or "").strip().lower()
        if fg_pid <= 4 or low in PROTECTED_PROCESSES:
            return {"ok": True, "skipped": True, "reason": "App protegido ou desktop"}

        if fg_category not in {"gaming", "heavy_creative", "dev_ide"}:
            if self._boosted_pid and self._boosted_pid != fg_pid and not self.guardrails.dry_run:
                set_process_priority(self._boosted_pid, NORMAL_PRIORITY_CLASS)
                self._boosted_pid = None
            return {"ok": True, "skipped": True, "reason": f"Categoria '{fg_category}' não requer elevação"}

        if not self.guardrails.dry_run and self._boosted_pid == fg_pid:
            return {"ok": True, "unchanged": True, "pid": fg_pid, "process": fg_process}
        if self.guardrails.dry_run and self._last_simulated_fg_pid == fg_pid:
            return {"ok": True, "unchanged": True, "simulated": True, "pid": fg_pid, "process": fg_process}

        # Jogos ficam nos P-Cores (menor latência); IDEs e render aproveitam todos os 12 threads
        target_mask = PCORE_AFFINITY_MASK if fg_category == "gaming" else ALL_CORES_MASK
        mask_label = f"P-Cores (0x{PCORE_AFFINITY_MASK:04X})" if fg_category == "gaming" else f"Todos (0x{ALL_CORES_MASK:04X})"
        preview = f"SetPriorityClass(PID={fg_pid}, ABOVE_NORMAL) + Affinity({mask_label})"

        dec = self.guardrails.validate_action(
            action_type="foreground_performance_boost",
            title=f"Priorizar '{fg_process}' ({fg_category})",
            description=f"Prioridade ABOVE_NORMAL e afinidade {mask_label}.",
            command_preview=preview,
            payload={"pid": fg_pid, "process": fg_process, "category": fg_category, "mask": hex(target_mask)},
            risk_level="low",
            target_process=fg_process,
        )
        if not dec.allowed:
            self._last_simulated_fg_pid = fg_pid
            return {"ok": True, "simulated": True, "preview": preview, "reason": dec.blocked_reason}

        if self._boosted_pid and self._boosted_pid != fg_pid:
            set_process_priority(self._boosted_pid, NORMAL_PRIORITY_CLASS)

        ok_p, msg_p = set_process_priority(fg_pid, ABOVE_NORMAL_PRIORITY_CLASS)
        ok_a, msg_a = set_process_affinity(fg_pid, target_mask)
        if ok_p:
            self._boosted_pid = fg_pid

        self.storage.log_action(
            "live", "performance_optimizer", f"Otimizar Foco: {fg_process}",
            "applied" if ok_p else "failed", f"{msg_p} | {msg_a}", preview,
        )
        return {"ok": ok_p, "simulated": False, "pid": fg_pid, "process": fg_process, "msg": f"{msg_p} | {msg_a}"}

    def optimize_ram_pressure(
        self,
        ram_used_pct: float,
        top_processes: list[dict[str, Any]],
        fg_pid: int,
        profile: ThermalProfile,
    ) -> dict[str, Any]:
        """Compacta working set de processos pesados ociosos quando a RAM passa do limiar do perfil."""
        now = time.monotonic()
        if ram_used_pct < profile.ram_trim_threshold_pct:
            return {"ok": True, "needed": False, "ram_used_pct": ram_used_pct}
        if (now - self._last_ram_trim_ts) < self._ram_trim_cooldown_sec:
            return {"ok": True, "needed": True, "cooldown": True}

        candidates = [
            p
            for p in top_processes
            if int(p.get("pid") or 0) not in {0, fg_pid}
            and str(p.get("name") or "").lower() not in PROTECTED_PROCESSES
            and float(p.get("ram_mb") or 0.0) >= 180.0
            and float(p.get("cpu_pct") or 0.0) < 8.0
        ][:5]
        if not candidates:
            return {"ok": True, "needed": True, "candidates": 0}

        names = ", ".join(f"{c['name']}({c['ram_mb']}MB)" for c in candidates)
        preview = f"EmptyWorkingSet em processos ociosos: {names}"

        dec = self.guardrails.validate_action(
            action_type="ram_working_set_trim",
            title=f"Alívio seguro de RAM ({ram_used_pct:.0f}%)",
            description=f"RAM acima de {profile.ram_trim_threshold_pct:.0f}%. Compactando páginas ociosas sem fechar apps.",
            command_preview=preview,
            payload={"ram_used_pct": ram_used_pct, "candidates": candidates},
            risk_level="low",
        )
        self._last_ram_trim_ts = now
        if not dec.allowed:
            return {"ok": True, "simulated": True, "preview": preview, "candidates": len(candidates)}

        trimmed = [c["name"] for c in candidates if trim_process_working_set(int(c["pid"]))[0]]
        self.storage.log_action(
            "live", "ram_optimizer", f"Otimização de RAM ({ram_used_pct:.0f}%)",
            "applied" if trimmed else "skipped",
            f"Working set aliviado em {len(trimmed)} processos: {', '.join(trimmed)}",
            preview,
        )
        return {"ok": True, "simulated": False, "trimmed": trimmed}

    def optimize_ram_now(self, fg_pid: int = 0) -> dict[str, Any]:
        """Executa EmptyWorkingSet sob demanda nos processos elegíveis e retorna ganho real."""
        before = get_memory_info()
        ps = (
            "Get-Process | Where-Object { $_.Id -gt 4 -and $_.WorkingSet64 -ge 25MB } | "
            "Select-Object Id, ProcessName | ConvertTo-Json -Compress"
        )
        trimmed_count = 0
        trimmed_apps: set[str] = set()

        ok, stdout, err = run_powershell(ps, timeout=10)
        if ok and stdout:
            try:
                items = json.loads(stdout)
                if isinstance(items, dict):
                    items = [items]
                for it in items:
                    pid = int(it.get("Id") or 0)
                    pname = f"{it.get('ProcessName', '')}.exe"
                    if pid <= 4 or pid == fg_pid or pname.lower() in PROTECTED_PROCESSES:
                        continue
                    if trim_process_working_set(pid)[0]:
                        trimmed_count += 1
                        trimmed_apps.add(str(it.get("ProcessName") or ""))
            except (json.JSONDecodeError, ValueError) as exc:
                log.warning("Falha ao listar processos para otimização de RAM: %s", exc)
        elif err:
            log.warning("Erro PowerShell ao listar processos: %s", err)

        after = get_memory_info()
        freed_mb = round(max(0.0, after["avail_mb"] - before["avail_mb"]), 1)
        self.storage.log_action(
            "live", "ram_optimizer", "Otimização Manual de RAM (EmptyWorkingSet)", "applied",
            f"RAM {before['used_pct']:.0f}% -> {after['used_pct']:.0f}% (+{freed_mb} MB livres em {trimmed_count} processos)",
            f"EmptyWorkingSet em {trimmed_count} processos",
            before_value=f"{before['used_pct']:.1f}% ({before['avail_mb']:.0f} MB livres)",
            after_value=f"{after['used_pct']:.1f}% ({after['avail_mb']:.0f} MB livres)",
        )
        return {
            "ok": True,
            "before": before,
            "after": after,
            "freed_mb": freed_mb,
            "trimmed_processes": trimmed_count,
            "apps": sorted(trimmed_apps),
        }

    def analyze_io_bottlenecks(self, sample: dict[str, Any]) -> list[str]:
        findings = []
        ram_pct = float(sample.get("ram_used_pct") or 0.0)
        commit_gb = float(sample.get("ram_commit_gb") or 0.0)
        total_gb = float(sample.get("ram_total_mb") or 8192.0) / 1024.0
        disk_pct = float(sample.get("disk_pct") or 0.0)
        disk_q = int(sample.get("disk_queue") or 0)

        if ram_pct >= 88.0:
            findings.append(f"RAM em {ram_pct:.0f}%: sistema paginando para o SSD.")
        if commit_gb > (total_gb * 1.8):
            findings.append(f"Memória comprometida em {commit_gb:.1f} GB (>1.8x dos {total_gb:.1f} GB físicos).")
        if disk_pct >= 80.0 or disk_q >= 4:
            findings.append(f"Disco sob gargalo (uso {disk_pct:.0f}%, fila={disk_q}).")
        return findings
```

### `agent/safety_guardrails.py`

```python
"""Guardrails de segurança: failsafe térmico, modo dry-run, aprovação humana e restauração."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from .config import (
    FAILSAFE_EXTREME_TEMP_C,
    FAILSAFE_RELEASE_SECONDS,
    FAILSAFE_RELEASE_TEMP_C,
    FAILSAFE_SUSTAINED_SECONDS,
    FAILSAFE_TEMP_C,
    LENOVO_FAN_BALANCED,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_PROCTHROTTLEMAX,
    POWERCFG_PROCTHROTTLEMIN,
    POWERCFG_SUB_PROCESSOR,
    PROTECTED_PROCESSES,
)
from .storage import AgentStorage
from .win32_native import (
    build_lenovo_fan_script,
    build_powercfg_commands,
    is_admin,
    run_command,
    run_powershell,
)

HARD_FORBIDDEN_ACTIONS = frozenset(
    {
        "disable_fans",
        "zero_fan_speed",
        "disable_thermal_protection",
        "disable_prochot",
        "blind_undervolt",
    }
)

HITL_REQUIRED_TYPES = frozenset(
    {
        "registry_edit",
        "voltage_change",
        "tdp_limit",
        "terminate_unknown_process",
        "unlock_hidden_power_knob",
    }
)


@dataclass
class GuardrailDecision:
    allowed: bool
    requires_approval: bool = False
    blocked_reason: str = ""
    approval_id: int | None = None


@dataclass
class ThermalFailsafeState:
    active: bool = False
    hot_since: float | None = None
    cool_since: float | None = None
    events_count: int = 0
    last_reason: str = ""


class SafetyGuardrails:
    def __init__(self, storage: AgentStorage, dry_run: bool = True) -> None:
        self.storage = storage
        self.dry_run = dry_run
        self.failsafe = ThermalFailsafeState()
        self._ensure_factory_snapshot()

    def capture_current_system_state(self) -> dict[str, Any]:
        """Lê plano de energia e limites atuais do processador para permitir restauração exata."""
        _, active_raw, _ = run_command(["powercfg", "/getactivescheme"])
        guid_match = re.search(r"([0-9a-fA-F-]{36})", active_raw)
        active_guid = guid_match.group(1) if guid_match else "SCHEME_BALANCED"

        _, proc_query, _ = run_command(["powercfg", "/query", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR])

        def parse_setting(guid: str) -> dict[str, int | None]:
            idx = proc_query.lower().find(guid.lower())
            if idx == -1:
                return {"ac": None, "dc": None}
            # Os dois últimos hex do bloco retornado pelo powercfg correspondem a AC e DC
            hexes = re.findall(r"0x([0-9a-fA-F]{8})", proc_query[idx : idx + 700])
            if len(hexes) >= 2:
                return {"ac": int(hexes[-2], 16), "dc": int(hexes[-1], 16)}
            return {"ac": None, "dc": None}

        return {
            "active_scheme_guid": active_guid,
            "active_scheme_raw": active_raw,
            "procthrottlemin": parse_setting(POWERCFG_PROCTHROTTLEMIN),
            "procthrottlemax": parse_setting(POWERCFG_PROCTHROTTLEMAX),
            "perfboostmode": parse_setting(POWERCFG_PERFBOOSTMODE),
            "lenovo_fan_mode": 2,
            "is_admin_when_captured": is_admin(),
        }

    def _ensure_factory_snapshot(self) -> None:
        if self.storage.get_original_factory_snapshot() is None:
            self.storage.save_factory_snapshot(self.capture_current_system_state(), is_original=True)

    def _trigger_failsafe(self, reason: str) -> tuple[bool, str]:
        self.failsafe.active = True
        self.failsafe.events_count += 1
        self.failsafe.cool_since = None
        self.failsafe.last_reason = reason
        return True, reason

    def evaluate_failsafe(self, temp_c: float | None, throttle_reasons: int = 0) -> tuple[bool, str]:
        """Dispara failsafe acima de 85 °C sustentado (12s) ou 92 °C imediato; só libera <= 74 °C."""
        if temp_c is None:
            return False, ""

        now = time.monotonic()
        if not self.failsafe.active:
            if temp_c >= FAILSAFE_EXTREME_TEMP_C:
                return self._trigger_failsafe(
                    f"FAILSAFE IMEDIATO: temperatura atingiu {temp_c:.1f} °C (>= {FAILSAFE_EXTREME_TEMP_C:.0f} °C)."
                )
            if temp_c >= FAILSAFE_TEMP_C:
                if self.failsafe.hot_since is None:
                    self.failsafe.hot_since = now
                elif (now - self.failsafe.hot_since) >= FAILSAFE_SUSTAINED_SECONDS:
                    extra = f" (throttling={throttle_reasons})" if throttle_reasons else ""
                    return self._trigger_failsafe(
                        f"FAILSAFE TÉRMICO ATIVADO: {temp_c:.1f} °C por >= {FAILSAFE_SUSTAINED_SECONDS:.0f}s{extra}."
                    )
            else:
                self.failsafe.hot_since = None
            return False, ""

        if temp_c <= FAILSAFE_RELEASE_TEMP_C and throttle_reasons == 0:
            if self.failsafe.cool_since is None:
                self.failsafe.cool_since = now
            elif (now - self.failsafe.cool_since) >= FAILSAFE_RELEASE_SECONDS:
                self.failsafe.active = False
                self.failsafe.hot_since = None
                self.failsafe.cool_since = None
                self.failsafe.last_reason = f"Failsafe encerrado: temperatura estabilizou em {temp_c:.1f} °C."
                return True, self.failsafe.last_reason
        else:
            self.failsafe.cool_since = None

        return False, ""

    def validate_action(
        self,
        action_type: str,
        title: str,
        description: str,
        command_preview: str,
        payload: dict[str, Any] | None = None,
        risk_level: str = "low",
        human_approved: bool = False,
        target_process: str | None = None,
        fan_target_pct: int | None = None,
    ) -> GuardrailDecision:
        payload = payload or {}

        if action_type in HARD_FORBIDDEN_ACTIONS:
            reason = f"BLOQUEIO DE SEGURANÇA: ação '{action_type}' é proibida."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if fan_target_pct is not None and fan_target_pct <= 0:
            reason = "BLOQUEIO DE SEGURANÇA: proibido zerar ventoinhas (0%)."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if target_process and target_process.strip().lower() in PROTECTED_PROCESSES:
            reason = f"BLOQUEIO DE SEGURANÇA: processo crítico '{target_process}' é protegido."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if action_type in HITL_REQUIRED_TYPES and not human_approved:
            approval_id = self.storage.enqueue_approval(
                risk_level=risk_level or "high",
                action_type=action_type,
                title=title,
                description=description,
                command_preview=command_preview,
                payload=payload,
            )
            self.storage.log_action(
                "awaiting_approval", action_type, title, "pending_human_approval",
                description, command_preview, details={"approval_id": approval_id},
            )
            return GuardrailDecision(
                allowed=False,
                requires_approval=True,
                approval_id=approval_id,
                blocked_reason=f"Ação '{title}' aguarda sua aprovação explícita (ID #{approval_id}).",
            )

        if self.dry_run and not human_approved:
            self.storage.log_action("dry_run", action_type, title, "simulated", description, command_preview, details=payload)
            return GuardrailDecision(
                allowed=False,
                requires_approval=False,
                blocked_reason="Modo Simulação (Dry-Run) ativo — nenhuma alteração aplicada.",
            )

        return GuardrailDecision(allowed=True)

    def restore_factory_defaults(self, execute: bool | None = None) -> dict[str, Any]:
        """Reaplica os valores salvos no primeiro snapshot do sistema."""
        orig = self.storage.get_original_factory_snapshot()
        if not orig:
            return {"ok": False, "error": "Nenhum snapshot de fábrica encontrado."}

        snap = orig["snapshot"]
        scheme = snap.get("active_scheme_guid", "SCHEME_BALANCED")
        pmax = snap.get("procthrottlemax") or {}
        pmin = snap.get("procthrottlemin") or {}
        boost = snap.get("perfboostmode") or {}

        ac_max = 100 if pmax.get("ac") is None else pmax["ac"]
        dc_max = 100 if pmax.get("dc") is None else pmax["dc"]
        ac_min = 5 if pmin.get("ac") is None else pmin["ac"]
        dc_min = 5 if pmin.get("dc") is None else pmin["dc"]

        commands = build_powercfg_commands(
            scheme=scheme,
            max_ac=ac_max,
            max_dc=dc_max,
            min_ac=ac_min,
            min_dc=dc_min,
            boost_ac=boost.get("ac"),
            boost_dc=boost.get("dc"),
            activate_first=True,
        )

        preview = "\n".join(" ".join(c) for c in commands)
        should_exec = (not self.dry_run) if execute is None else execute
        if not should_exec:
            self.storage.log_action(
                "dry_run", "factory_reset", "Restaurar Padrão de Fábrica (Simulação)",
                "simulated", f"Restauraria snapshot original de {orig['ts']}", preview,
            )
            return {"ok": True, "simulated": True, "snapshot_ts": orig["ts"], "commands_preview": preview}

        results = []
        for cmd in commands:
            ok, _, err = run_command(cmd)
            results.append({"cmd": " ".join(cmd), "ok": ok, "stderr": err})

        if is_admin():
            run_powershell(build_lenovo_fan_script(LENOVO_FAN_BALANCED, cooling_boost=0, silent=True), timeout=10)

        all_ok = all(r["ok"] for r in results)
        self.storage.log_action(
            "live", "factory_reset", "Restaurar Padrão de Fábrica",
            "applied" if all_ok else "partial",
            f"Restaurado a partir do snapshot original ({orig['ts']})",
            preview, details={"results": results},
        )
        return {"ok": all_ok, "simulated": False, "snapshot_ts": orig["ts"], "results": results}
```

### `agent/storage.py`

```python
"""Persistência SQLite criptografada (AES-256-GCM por linha, envelope Scrypt e auditoria HMAC)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import BACKUPS_DIR, DB_PATH, DPAPI_KEY_PATH
from .crypto_vault import (
    KEY_LEN,
    NONCE_LEN,
    VaultCipher,
    derive_kek,
    dpapi_protect,
    dpapi_unprotect,
    harden_file_acl,
    hash_password_scrypt,
    verify_password_scrypt,
)

log = logging.getLogger(__name__)

_ENCRYPTED_TABLES: tuple[tuple[str, str], ...] = (
    ("telemetry_samples", "ts"),
    ("agent_actions", "ts"),
    ("approval_queue", "ts"),
    ("factory_snapshots", "ts"),
    ("benchmark_sessions", "ts_start"),
    ("hardware_health_snapshots", "ts"),
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS vault_keyring (
    key_version INTEGER PRIMARY KEY,
    is_active INTEGER NOT NULL DEFAULT 1,
    owner_username TEXT NOT NULL,
    kdf_algo TEXT NOT NULL,
    kdf_salt BLOB NOT NULL,
    wrap_nonce BLOB NOT NULL,
    wrapped_dek BLOB NOT NULL,
    created_ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS db_users (
    username TEXT PRIMARY KEY,
    role TEXT NOT NULL DEFAULT 'admin',
    pw_salt BLOB NOT NULL,
    pw_hash BLOB NOT NULL,
    kdf_algo TEXT NOT NULL DEFAULT 'scrypt-32768-8-1',
    created_ts TEXT NOT NULL,
    updated_ts TEXT NOT NULL,
    last_login_ts TEXT
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_sha256 TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    FOREIGN KEY (username) REFERENCES db_users(username) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS telemetry_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sec_tel_ts ON telemetry_samples(ts);

CREATE TABLE IF NOT EXISTS agent_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    dedupe_hash TEXT,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sec_app_status ON approval_queue(status);

CREATE TABLE IF NOT EXISTS factory_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    is_original INTEGER NOT NULL DEFAULT 0,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS benchmark_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_start TEXT NOT NULL,
    phase TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS hardware_health_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS security_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL,
    prev_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentStorage:
    def __init__(
        self,
        db_path: Path = DB_PATH,
        dpapi_path: Path | None = None,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.dpapi_path = (
            Path(dpapi_path)
            if dpapi_path is not None
            else (DPAPI_KEY_PATH if self.db_path == DB_PATH else self.db_path.with_suffix(".dpapi"))
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._cipher: VaultCipher | None = None
        self._unlocked_user = "admin"

        with self._lock, self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
        self._bootstrap_or_unlock(admin_username, admin_password)
        harden_file_acl(self.db_path)

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        # Sobrescreve páginas apagadas com zeros e mantém temporários só na RAM
        conn.execute("PRAGMA secure_delete=ON;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _require_cipher(self) -> VaultCipher:
        if self._cipher is None:
            raise RuntimeError("Cofre do banco de dados está trancado.")
        return self._cipher

    def _save_dpapi_credentials(self, username: str, password: str) -> None:
        if os.name != "nt":
            return
        blob = dpapi_protect(json.dumps({"u": username, "p": password}).encode("utf-8"))
        self.dpapi_path.parent.mkdir(parents=True, exist_ok=True)
        self.dpapi_path.write_bytes(blob)
        harden_file_acl(self.dpapi_path)

    def _load_dpapi_credentials(self) -> tuple[str, str] | None:
        if os.name != "nt" or not self.dpapi_path.exists():
            return None
        try:
            data = json.loads(dpapi_unprotect(self.dpapi_path.read_bytes()).decode("utf-8"))
            return str(data["u"]), str(data["p"])
        except (OSError, ValueError, KeyError) as exc:
            log.warning("Não foi possível ler credenciais DPAPI: %s", exc)
            return None

    def _bootstrap_or_unlock(self, username: str | None, password: str | None) -> None:
        with self._lock:
            with self._connect() as conn:
                has_keys = conn.execute("SELECT COUNT(*) FROM vault_keyring").fetchone()[0] > 0

            if not has_keys:
                if not username or not password:
                    creds = self._load_dpapi_credentials()
                    username, password = creds if creds else (os.environ.get("THERMAL_DB_USER"), os.environ.get("THERMAL_DB_PASS"))
                if not username or not password:
                    raise RuntimeError("Cofre não inicializado: informe admin_username e admin_password.")
                self.initialize_vault(username, password)
                return

            if username and password:
                self.unlock_vault(username, password)
                return
            creds = self._load_dpapi_credentials()
            if creds:
                self.unlock_vault(creds[0], creds[1])
                return
            raise RuntimeError("Cofre trancado: informe as credenciais de admin para desbloquear.")

    def initialize_vault(self, username: str, password: str) -> None:
        uname = username.strip()
        if not uname or not password:
            raise ValueError("Usuário e senha do banco são obrigatórios.")

        with self._lock:
            kdf_salt = os.urandom(32)
            dek = os.urandom(KEY_LEN)
            wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(dek, derive_kek(uname, password, kdf_salt), uname, 1)
            pw_salt, pw_hash = hash_password_scrypt(password)
            now = utc_now_iso()

            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO vault_keyring
                        (key_version, is_active, owner_username, kdf_algo, kdf_salt, wrap_nonce, wrapped_dek, created_ts)
                    VALUES (1, 1, ?, 'scrypt-32768-8-1', ?, ?, ?, ?)
                    """,
                    (uname, kdf_salt, wrap_nonce, wrapped_dek, now),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO db_users
                        (username, role, pw_salt, pw_hash, kdf_algo, created_ts, updated_ts)
                    VALUES (?, 'admin', ?, ?, 'scrypt-32768-8-1', ?, ?)
                    """,
                    (uname, pw_salt, pw_hash, now, now),
                )

            self._cipher = VaultCipher({1: dek}, active_version=1)
            self._unlocked_user = uname
            self._save_dpapi_credentials(uname, password)
            self.record_audit(uname, "vault_initialized", {"cipher": "AES-256-GCM", "key_version": 1})

    def unlock_vault(self, username: str, password: str) -> bool:
        uname = username.strip()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT * FROM vault_keyring ORDER BY key_version ASC").fetchall()
            if not rows:
                raise RuntimeError("Keyring vazio.")

            deks: dict[int, bytes] = {}
            active_ver = 1
            for r in rows:
                ver = int(r["key_version"])
                kek = derive_kek(uname, password, bytes(r["kdf_salt"]))
                deks[ver] = VaultCipher.unwrap_dek(
                    bytes(r["wrap_nonce"]), bytes(r["wrapped_dek"]), kek, str(r["owner_username"]), ver
                )
                if int(r["is_active"]) == 1:
                    active_ver = ver

            self._cipher = VaultCipher(deks, active_version=active_ver)
            self._unlocked_user = uname
            return True

    # -- Helpers genéricos para tabelas criptografadas --

    def _insert_encrypted(
        self,
        table: str,
        ts_col: str,
        ts_val: str,
        payload: dict[str, Any],
        extra_cols: dict[str, Any] | None = None,
        retain_limit: int | None = None,
    ) -> int:
        cipher = self._require_cipher()
        nonce, enc, ver = cipher.encrypt_json(payload, f"table:{table}|ts:{ts_val}")
        cols = [ts_col, "key_version", "nonce", "enc_payload"]
        vals: list[Any] = [ts_val, ver, nonce, enc]
        for k, v in (extra_cols or {}).items():
            cols.append(k)
            vals.append(v)

        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        with self._lock, self._connect() as conn:
            cur = conn.execute(f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})", vals)
            if retain_limit is not None:
                conn.execute(
                    f"DELETE FROM {table} WHERE id NOT IN (SELECT id FROM {table} ORDER BY id DESC LIMIT ?)",
                    (retain_limit,),
                )
            return int(cur.lastrowid)

    def _decrypt_row(self, row: sqlite3.Row, table: str, ts_col: str = "ts") -> dict[str, Any]:
        cipher = self._require_cipher()
        data = cipher.decrypt_json(
            bytes(row["nonce"]),
            bytes(row["enc_payload"]),
            int(row["key_version"]),
            f"table:{table}|ts:{row[ts_col]}",
        )
        data["id"] = row["id"]
        return data

    def _fetch_encrypted(
        self,
        table: str,
        ts_col: str = "ts",
        limit: int = 60,
        ascending: bool = False,
        where_sql: str = "",
        params: tuple[Any, ...] = (),
    ) -> list[dict[str, Any]]:
        clause = f"WHERE {where_sql}" if where_sql else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM {table} {clause} ORDER BY id DESC LIMIT ?", (*params, limit)
            ).fetchall()
        ordered = reversed(rows) if ascending else rows
        return [self._decrypt_row(r, table, ts_col) for r in ordered]

    # -- Usuários e sessões --

    def verify_user_credentials(self, username: str, password: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT pw_salt, pw_hash FROM db_users WHERE username = ?", (username.strip(),)
            ).fetchone()
            if not row or not verify_password_scrypt(password, bytes(row["pw_salt"]), bytes(row["pw_hash"])):
                return False
            conn.execute("UPDATE db_users SET last_login_ts = ? WHERE username = ?", (utc_now_iso(), username.strip()))
            return True

    def has_any_user(self) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM db_users").fetchone()[0] > 0

    def update_admin_password(self, username: str, new_password: str) -> None:
        """Re-embrulha todas as DEKs com a nova senha sem precisar re-cifrar os registros."""
        cipher = self._require_cipher()
        uname = username.strip()
        pw_salt, pw_hash = hash_password_scrypt(new_password)

        deks = cipher.iter_deks()
        with self._lock, self._connect() as conn:
            for ver, dek in deks:
                new_salt = os.urandom(32)
                wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(dek, derive_kek(uname, new_password, new_salt), uname, ver)
                conn.execute(
                    """
                    UPDATE vault_keyring
                    SET owner_username = ?, kdf_salt = ?, wrap_nonce = ?, wrapped_dek = ?
                    WHERE key_version = ?
                    """,
                    (uname, new_salt, wrap_nonce, wrapped_dek, ver),
                )
            conn.execute(
                "UPDATE db_users SET pw_salt = ?, pw_hash = ?, updated_ts = ? WHERE username = ?",
                (pw_salt, pw_hash, utc_now_iso(), uname),
            )
        self._save_dpapi_credentials(uname, new_password)
        self.record_audit(uname, "password_and_kek_rotated", {"keys_rewrapped": len(deks)})

    def rotate_dek(self, actor: str = "admin") -> dict[str, Any]:
        """Cria nova chave DEK (versão N+1) mantendo leitura das versões anteriores."""
        cipher = self._require_cipher()
        creds = self._load_dpapi_credentials()
        if not creds:
            return {"ok": False, "error": "Credenciais DPAPI indisponíveis para embrulhar nova DEK."}

        uname, password = creds
        new_ver = cipher.next_key_version()
        new_dek = os.urandom(KEY_LEN)
        new_salt = os.urandom(32)
        wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(new_dek, derive_kek(uname, password, new_salt), uname, new_ver)

        with self._lock, self._connect() as conn:
            conn.execute("UPDATE vault_keyring SET is_active = 0")
            conn.execute(
                """
                INSERT INTO vault_keyring
                    (key_version, is_active, owner_username, kdf_algo, kdf_salt, wrap_nonce, wrapped_dek, created_ts)
                VALUES (?, 1, ?, 'scrypt-32768-8-1', ?, ?, ?, ?)
                """,
                (new_ver, uname, new_salt, wrap_nonce, wrapped_dek, utc_now_iso()),
            )

        self._cipher = cipher.with_new_dek(new_ver, new_dek)
        self.record_audit(actor, "dek_rotated", {"new_key_version": new_ver})
        return {"ok": True, "active_key_version": new_ver, "total_key_versions": len(self._cipher.iter_deks())}

    def create_session(self, token_sha256: str, username: str, expires_at: float) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT INTO auth_sessions (token_sha256, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_sha256, username.strip(), now, expires_at),
            )

    def get_session_user(self, token_sha256: str) -> str | None:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT username, expires_at FROM auth_sessions WHERE token_sha256 = ?", (token_sha256,)
            ).fetchone()
            if not row:
                return None
            if float(row["expires_at"]) < now:
                conn.execute("DELETE FROM auth_sessions WHERE token_sha256 = ?", (token_sha256,))
                return None
            return str(row["username"])

    def revoke_session(self, token_sha256: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE token_sha256 = ?", (token_sha256,))

    # -- Cadeia de auditoria HMAC --

    def record_audit(self, actor: str, event_type: str, details: dict[str, Any] | None = None) -> int:
        cipher = self._require_cipher()
        ts = utc_now_iso()
        nonce, enc, ver = cipher.encrypt_json(details or {}, f"table:security_audit_log|ts:{ts}")
        with self._lock, self._connect() as conn:
            prev = conn.execute("SELECT record_hash FROM security_audit_log ORDER BY id DESC LIMIT 1").fetchone()
            prev_hash = str(prev["record_hash"]) if prev else ("0" * 64)
            rec_hash = cipher.compute_audit_mac(prev_hash, ts, actor, event_type, enc, key_version=ver)
            cur = conn.execute(
                """
                INSERT INTO security_audit_log
                    (ts, actor, event_type, key_version, nonce, enc_payload, prev_hash, record_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, actor, event_type, ver, nonce, enc, prev_hash, rec_hash),
            )
            return int(cur.lastrowid)

    def get_audit_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM security_audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            details = cipher.decrypt_json(
                bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]), f"table:security_audit_log|ts:{r['ts']}"
            )
            out.append(
                {
                    "id": r["id"],
                    "ts": r["ts"],
                    "actor": r["actor"],
                    "event_type": r["event_type"],
                    "key_version": r["key_version"],
                    "details": details,
                    "record_hash_short": str(r["record_hash"])[:16],
                }
            )
        return out

    def verify_integrity(self) -> dict[str, Any]:
        """Valida toda a cadeia HMAC da auditoria e as tags AEAD das tabelas cifradas."""
        cipher = self._require_cipher()
        errors: list[str] = []
        checked_audit = 0
        checked_records = 0

        with self._lock, self._connect() as conn:
            expected_prev = "0" * 64
            for r in conn.execute("SELECT * FROM security_audit_log ORDER BY id ASC").fetchall():
                checked_audit += 1
                if str(r["prev_hash"]) != expected_prev:
                    errors.append(f"Quebra de cadeia em security_audit_log id={r['id']}")
                expected_mac = cipher.compute_audit_mac(
                    str(r["prev_hash"]), str(r["ts"]), str(r["actor"]),
                    str(r["event_type"]), bytes(r["enc_payload"]), key_version=int(r["key_version"]),
                )
                if expected_mac != str(r["record_hash"]):
                    errors.append(f"HMAC inválido em security_audit_log id={r['id']}")
                try:
                    cipher.decrypt_json(
                        bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]),
                        f"table:security_audit_log|ts:{r['ts']}",
                    )
                except (InvalidTag, KeyError, ValueError):
                    errors.append(f"Tag AEAD inválida em security_audit_log id={r['id']}")
                expected_prev = str(r["record_hash"])

            for tbl, ts_col in _ENCRYPTED_TABLES:
                rows = conn.execute(
                    f"SELECT id, {ts_col} AS ts_val, key_version, nonce, enc_payload FROM {tbl} ORDER BY id DESC LIMIT 100"
                ).fetchall()
                for r in rows:
                    checked_records += 1
                    try:
                        cipher.decrypt_json(
                            bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]),
                            f"table:{tbl}|ts:{r['ts_val']}",
                        )
                    except (InvalidTag, KeyError, ValueError):
                        errors.append(f"Adulteração detectada (AEAD) em {tbl} id={r['id']}")

        return {
            "ok": not errors,
            "verified_at": utc_now_iso(),
            "audit_chain_entries": checked_audit,
            "aead_records_verified": checked_records,
            "errors": errors,
        }

    # -- Operações de dados do agente --

    def insert_telemetry(self, sample: dict[str, Any]) -> None:
        ts = str(sample.get("ts") or utc_now_iso())
        self._insert_encrypted("telemetry_samples", "ts", ts, {**sample, "ts": ts}, retain_limit=15000)

    def get_recent_telemetry(self, limit: int = 120) -> list[dict[str, Any]]:
        return self._fetch_encrypted("telemetry_samples", "ts", limit=limit, ascending=True)

    def log_action(
        self,
        execution_mode: str,
        category: str,
        action_name: str,
        status: str,
        reason: str = "",
        command_preview: str = "",
        before_value: str = "",
        after_value: str = "",
        details: dict[str, Any] | None = None,
    ) -> int:
        ts = utc_now_iso()
        payload = {
            "ts": ts,
            "execution_mode": execution_mode,
            "category": category,
            "action_name": action_name,
            "status": status,
            "reason": reason,
            "command_preview": command_preview,
            "before_value": before_value,
            "after_value": after_value,
            "details": details or {},
        }
        return self._insert_encrypted("agent_actions", "ts", ts, payload, retain_limit=2000)

    def get_recent_actions(self, limit: int = 60) -> list[dict[str, Any]]:
        return self._fetch_encrypted("agent_actions", "ts", limit=limit)

    def enqueue_approval(
        self,
        risk_level: str,
        action_type: str,
        title: str,
        description: str,
        command_preview: str,
        payload: dict[str, Any],
    ) -> int:
        dedupe = hashlib.sha256(f"{action_type}|{title}".encode("utf-8")).hexdigest()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM approval_queue WHERE status = 'pending' AND dedupe_hash = ? ORDER BY id DESC LIMIT 1",
                (dedupe,),
            ).fetchone()
            if existing:
                return int(existing["id"])

        ts = utc_now_iso()
        doc = {
            "ts": ts,
            "risk_level": risk_level,
            "action_type": action_type,
            "title": title,
            "description": description,
            "command_preview": command_preview,
            "payload": payload,
            "status": "pending",
            "resolved_ts": None,
            "resolution_note": "",
        }
        return self._insert_encrypted(
            "approval_queue", "ts", ts, doc, extra_cols={"status": "pending", "dedupe_hash": dedupe}
        )

    def get_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        where = "status = ?" if status else ""
        params = (status,) if status else ()
        return self._fetch_encrypted("approval_queue", "ts", limit=limit, where_sql=where, params=params)

    def get_approval_by_id(self, approval_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approval_queue WHERE id = ?", (approval_id,)).fetchone()
        if not row:
            return None
        doc = self._decrypt_row(row, "approval_queue")
        doc["status"] = row["status"]
        return doc

    def resolve_approval(self, approval_id: int, status: str, note: str = "") -> None:
        item = self.get_approval_by_id(approval_id)
        if not item:
            return
        ts = item["ts"]
        item["status"] = status
        item["resolved_ts"] = utc_now_iso()
        item["resolution_note"] = note
        nonce, enc, ver = self._require_cipher().encrypt_json(item, f"table:approval_queue|ts:{ts}")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE approval_queue SET status = ?, key_version = ?, nonce = ?, enc_payload = ? WHERE id = ?",
                (status, ver, nonce, enc, approval_id),
            )
        self.record_audit(self._unlocked_user, "approval_resolved", {"approval_id": approval_id, "status": status, "note": note})

    def save_factory_snapshot(self, snapshot: dict[str, Any], is_original: bool = False) -> int:
        if is_original:
            with self._lock, self._connect() as conn:
                exists = conn.execute("SELECT id FROM factory_snapshots WHERE is_original = 1 LIMIT 1").fetchone()
                if exists:
                    return int(exists["id"])
        return self._insert_encrypted(
            "factory_snapshots", "ts", utc_now_iso(), snapshot, extra_cols={"is_original": 1 if is_original else 0}
        )

    def get_original_factory_snapshot(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM factory_snapshots WHERE is_original = 1 ORDER BY id ASC LIMIT 1").fetchone()
        if not r:
            return None
        snap = self._require_cipher().decrypt_json(
            bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]), f"table:factory_snapshots|ts:{r['ts']}"
        )
        return {"id": r["id"], "ts": r["ts"], "snapshot": snap}

    def save_benchmark_session(self, session: dict[str, Any]) -> int:
        ts_start = str(session.get("ts_start") or utc_now_iso())
        phase = str(session.get("phase") or "baseline")
        return self._insert_encrypted(
            "benchmark_sessions", "ts_start", ts_start, {**session, "ts_start": ts_start, "phase": phase},
            extra_cols={"phase": phase},
        )

    def get_benchmark_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        return self._fetch_encrypted("benchmark_sessions", "ts_start", limit=limit)

    def save_health_snapshot(self, health_report: dict[str, Any]) -> int:
        ts = str(health_report.get("ts") or utc_now_iso())
        return self._insert_encrypted(
            "hardware_health_snapshots", "ts", ts, {**health_report, "ts": ts}, retain_limit=500
        )

    def get_latest_health_snapshot(self) -> dict[str, Any] | None:
        items = self._fetch_encrypted("hardware_health_snapshots", "ts", limit=1)
        return items[0] if items else None

    def get_health_history(self, limit: int = 40) -> list[dict[str, Any]]:
        items = self._fetch_encrypted("hardware_health_snapshots", "ts", limit=limit, ascending=True)
        return [
            {
                "ts": rep.get("ts"),
                "overall_score": rep.get("overall_score", 0),
                "overall_status": rep.get("overall_status", "saudavel"),
                "alerts_count": len(rep.get("replacement_alerts") or []),
            }
            for rep in items
        ]

    # -- Backup cifrado e status --

    def export_encrypted_backup(self, output_dir: Path = BACKUPS_DIR, actor: str = "admin") -> dict[str, Any]:
        creds = self._load_dpapi_credentials()
        if not creds:
            return {"ok": False, "error": "Credenciais DPAPI indisponíveis."}
        uname, password = creds

        output_dir.mkdir(parents=True, exist_ok=True)
        bundle = {
            "exported_at": utc_now_iso(),
            "schema_version": 2,
            "telemetry_samples": self.get_recent_telemetry(limit=5000),
            "agent_actions": self.get_recent_actions(limit=500),
            "approval_queue": self.get_approvals(limit=200),
            "factory_snapshot": self.get_original_factory_snapshot(),
            "benchmark_sessions": self.get_benchmark_sessions(limit=200),
            "health_latest": self.get_latest_health_snapshot(),
            "audit_logs": self.get_audit_logs(limit=200),
        }
        salt = os.urandom(32)
        nonce = os.urandom(NONCE_LEN)
        raw = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ct = AESGCM(derive_kek(uname, password, salt)).encrypt(nonce, raw, f"thermal-ai:backup:v1:{uname}".encode("utf-8"))

        # Layout binário: MAGIC (8B) | SALT (32B) | NONCE (12B) | CIPHERTEXT+TAG
        blob = b"THAI_VLT" + salt + nonce + ct
        out_path = output_dir / f"vault_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.encvault"
        out_path.write_bytes(blob)
        harden_file_acl(out_path)

        self.record_audit(actor, "encrypted_backup_exported", {"file": out_path.name, "size_bytes": len(blob)})
        return {"ok": True, "file": out_path.name, "path": str(out_path), "size_bytes": len(blob)}

    @staticmethod
    def decrypt_backup_file(backup_path: Path, username: str, password: str) -> dict[str, Any]:
        blob = backup_path.read_bytes()
        if len(blob) < 68 or blob[:8] != b"THAI_VLT":
            raise ValueError("Arquivo de backup inválido.")
        uname = username.strip()
        raw = AESGCM(derive_kek(uname, password, blob[8:40])).decrypt(
            blob[40:52], blob[52:], f"thermal-ai:backup:v1:{uname}".encode("utf-8")
        )
        return json.loads(raw.decode("utf-8"))

    def get_security_status(self) -> dict[str, Any]:
        cipher = self._require_cipher()
        all_tables = [t for t, _ in _ENCRYPTED_TABLES] + ["security_audit_log"]
        with self._lock, self._connect() as conn:
            counts = {t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in all_tables}
            users = [dict(u) for u in conn.execute("SELECT username, role, last_login_ts FROM db_users").fetchall()]
            key_versions = int(conn.execute("SELECT COUNT(*) FROM vault_keyring").fetchone()[0])

        return {
            "db_file": self.db_path.name,
            "db_size_kb": round(self.db_path.stat().st_size / 1024.0, 1) if self.db_path.exists() else 0.0,
            "encryption_algo": "AES-256-GCM (AEAD) + Envelope Encryption",
            "kdf_algo": "Scrypt (N=32768, r=8, p=1, 256-bit)",
            "audit_chain_algo": "HMAC-SHA256 Tamper-Evident Chain",
            "local_key_protection": "Windows DPAPI (CurrentUser) + NTFS ACL",
            "active_key_version": cipher.active_version,
            "total_key_versions": key_versions,
            "users": users,
            "encrypted_records_total": sum(counts.values()),
            "table_counts": counts,
            "recent_audit": self.get_audit_logs(limit=8),
        }
```

### `agent/telemetry.py`

```python
"""Coleta de telemetria em duas cadências: Win32 rápido (3s) e CIM/WMI consolidado (9s)."""

from __future__ import annotations

import json
import logging
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .config import (
    APP_CATEGORIES,
    BATTERY_REPORT_INTERVAL_SEC,
    DATA_DIR,
    DEEP_POLL_INTERVAL_SEC,
    DIAGNOSTICS_PATH,
)
from .storage import utc_now_iso
from .win32_native import (
    NativeCpuTracker,
    get_foreground_app,
    get_memory_info,
    get_power_status,
    is_admin,
    run_command,
    run_powershell,
)

log = logging.getLogger(__name__)

_DEEP_CIM_PS = r"""
$out = [ordered]@{}
$tempC = $null; $tempSrc = "unavailable"; $throttle = 0; $passive = 100
$fanRpm = $null; $lenovoMode = $null; $lenovoCool = $null

try {
    $gz = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop | Select-Object -First 1
    if ($gz) {
        try {
            $rTemp = Invoke-CimMethod -InputObject $gz -MethodName GetCPUTemp -ErrorAction Stop
            if ($rTemp.Data -and $rTemp.Data -gt 10 -and $rTemp.Data -lt 120) {
                $tempC = [double]$rTemp.Data; $tempSrc = "Lenovo_GameZone_CPU"
            }
        } catch {}
        try { $rFan = Invoke-CimMethod -InputObject $gz -MethodName GetFan1Speed -ErrorAction Stop; if ($null -ne $rFan.Data) { $fanRpm = [int]$rFan.Data } } catch {}
        try { $rMode = Invoke-CimMethod -InputObject $gz -MethodName GetSmartFanMode -ErrorAction Stop; if ($null -ne $rMode.Data) { $lenovoMode = [int]$rMode.Data } } catch {}
        try { $rCool = Invoke-CimMethod -InputObject $gz -MethodName GetFanCoolingStatus -ErrorAction Stop; if ($null -ne $rCool.Data) { $lenovoCool = [int]$rCool.Data } } catch {}
    }
} catch {}

try {
    $ptz = @(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop)
    if ($ptz.Count -gt 0) {
        $best = $ptz | Sort-Object HighPrecisionTemperature -Descending | Select-Object -First 1
        $acpiPerfC = if ($best.HighPrecisionTemperature) { [math]::Round(($best.HighPrecisionTemperature / 10.0) - 273.15, 1) } else { [math]::Round($best.Temperature - 273.15, 1) }
        $throttle = [int]$best.ThrottleReasons
        $passive = [int]$best.PercentPassiveLimit
        if ($null -eq $tempC -and $acpiPerfC -gt 5 -and $acpiPerfC -lt 125) {
            $tempC = $acpiPerfC; $tempSrc = "ACPI_ThermalZone (" + $best.Name + ")"
        }
    }
} catch {}

if ($null -eq $tempC) {
    try {
        $atz = @(Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop)
        if ($atz.Count -gt 0) {
            $maxT = ($atz | Measure-Object -Property CurrentTemperature -Maximum).Maximum
            $tempC = [math]::Round(($maxT / 10.0) - 273.15, 1); $tempSrc = "MSAcpi_ThermalZone"
        }
    } catch {}
}

$out.temp_c = $tempC; $out.temp_source = $tempSrc; $out.throttle_reasons = $throttle
$out.passive_limit_pct = $passive; $out.fan_rpm = $fanRpm
$out.lenovo_fan_mode = $lenovoMode; $out.lenovo_cooling_on = $lenovoCool

try {
    $cpu = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" -ErrorAction Stop | Select-Object -First 1
    $out.cpu_perf_pct = [math]::Round([double]$cpu.PercentProcessorPerformance, 1)
    $out.cpu_freq_mhz = [math]::Round([double]$cpu.ProcessorFrequency * ([double]$cpu.PercentProcessorPerformance / 100.0), 0)
    $out.cpu_base_mhz = [double]$cpu.ProcessorFrequency
} catch { $out.cpu_perf_pct = 100.0; $out.cpu_freq_mhz = 2100.0 }

try {
    $gpuSum = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction Stop | Measure-Object -Property UtilizationPercentage -Sum).Sum
    $out.gpu_pct = [math]::Min(100.0, [math]::Round([double]$gpuSum, 1))
} catch { $out.gpu_pct = 0.0 }

try {
    $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'" -ErrorAction Stop | Select-Object -First 1
    $out.disk_pct = [math]::Min(100.0, [math]::Round([double]$d.PercentDiskTime, 1))
    $out.disk_rw_mbps = [math]::Round(([double]$d.DiskReadBytesPersec + [double]$d.DiskWriteBytesPersec) / 1MB, 2)
    $out.disk_queue = [int]$d.CurrentDiskQueueLength
} catch { $out.disk_pct = 0.0; $out.disk_rw_mbps = 0.0; $out.disk_queue = 0 }

try {
    $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction Stop | Select-Object -First 1
    $out.disk_total_gb = [math]::Round($ld.Size / 1GB, 1)
    $out.disk_free_gb = [math]::Round($ld.FreeSpace / 1GB, 1)
} catch {}

try {
    $logicalCpus = [Environment]::ProcessorCount
    $procs = @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -ErrorAction Stop |
        Where-Object { $_.IDProcess -gt 4 -and $_.Name -notin @("_Total", "Idle") } |
        ForEach-Object {
            [PSCustomObject]@{
                pid = [int]$_.IDProcess
                name = ($_.Name -replace "#\d+$", "") + ".exe"
                cpu_pct = [math]::Round([double]$_.PercentProcessorTime / $logicalCpus, 1)
                ram_mb = [math]::Round([double]$_.WorkingSetPrivate / 1MB, 1)
            }
        } |
        Sort-Object -Property @{Expression="cpu_pct"; Descending=$true}, @{Expression="ram_mb"; Descending=$true} |
        Select-Object -First 10)
    $out.top_processes = $procs
} catch { $out.top_processes = @() }

$out | ConvertTo-Json -Depth 4 -Compress
"""


def parse_battery_xml(xml_path: Path) -> list[dict[str, Any]]:
    """Extrai dados de capacidade e ciclos das baterias do XML gerado pelo powercfg."""
    root = ET.parse(xml_path).getroot()
    ns = {"b": "http://schemas.microsoft.com/battery/2012"}
    batteries: list[dict[str, Any]] = []
    for el in root.findall(".//b:Batteries/b:Battery", ns):
        design = int(el.findtext("b:DesignCapacity", default="0", namespaces=ns) or 0)
        full = int(el.findtext("b:FullChargeCapacity", default="0", namespaces=ns) or 0)
        cycles = int(el.findtext("b:CycleCount", default="0", namespaces=ns) or 0)
        health_pct = round((full / design) * 100.0, 2) if design > 0 else None
        batteries.append(
            {
                "id": el.findtext("b:Id", default="", namespaces=ns).strip(),
                "manufacturer": el.findtext("b:Manufacturer", default="", namespaces=ns).strip(),
                "chemistry": el.findtext("b:Chemistry", default="", namespaces=ns).strip(),
                "design_capacity_mwh": design,
                "full_charge_capacity_mwh": full,
                "cycle_count": cycles,
                "health_percent": health_pct,
                "wear_percent": round(100.0 - health_pct, 2) if health_pct is not None else None,
            }
        )
    return batteries


def classify_foreground_process(process_name: str) -> str:
    low = (process_name or "").strip().lower()
    for cat, names in APP_CATEGORIES.items():
        if low in names:
            return cat
    return "general"


class TelemetryCollector:
    def __init__(self) -> None:
        self._cpu_tracker = NativeCpuTracker()
        self._cpu_tracker.sample_percent()  # referência inicial para o próximo delta
        self._is_admin = is_admin()
        self._last_deep_ts = 0.0
        self._last_bat_report_ts = 0.0
        self._cached_deep: dict[str, Any] = {
            "temp_c": None,
            "temp_source": "pending",
            "throttle_reasons": 0,
            "passive_limit_pct": 100,
            "cpu_perf_pct": 100.0,
            "cpu_freq_mhz": 2100.0,
            "gpu_pct": 0.0,
            "disk_pct": 0.0,
            "disk_rw_mbps": 0.0,
            "disk_queue": 0,
            "fan_rpm": None,
            "lenovo_fan_mode": None,
            "lenovo_cooling_on": None,
            "top_processes": [],
            "disk_free_gb": None,
            "disk_total_gb": None,
        }
        self._cached_battery_health = self._load_initial_battery_health()
        self._hardware_profile = self._load_hardware_profile()

    def _load_hardware_profile(self) -> dict[str, Any]:
        if not DIAGNOSTICS_PATH.exists():
            return {}
        try:
            return json.loads(DIAGNOSTICS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Falha ao ler diagnóstico salvo: %s", exc)
            return {}

    def _load_initial_battery_health(self) -> dict[str, Any]:
        xml_path = DATA_DIR / "battery_report.xml"
        if xml_path.exists():
            return self._parse_battery_xml(xml_path)
        return self.refresh_battery_health()

    def _parse_battery_xml(self, xml_path: Path) -> dict[str, Any]:
        try:
            batteries = parse_battery_xml(xml_path)
            if not batteries:
                return {"available": False}
            return {"available": True, **batteries[0]}
        except (OSError, ET.ParseError, ValueError) as exc:
            log.warning("Erro ao interpretar battery_report.xml: %s", exc)
            return {"available": False}

    def refresh_battery_health(self) -> dict[str, Any]:
        xml_path = DATA_DIR / "battery_report.xml"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        run_command(["powercfg", "/batteryreport", "/xml", "/output", str(xml_path)], timeout=12)
        if xml_path.exists():
            self._cached_battery_health = self._parse_battery_xml(xml_path)
            self._last_bat_report_ts = time.monotonic()
        return self._cached_battery_health

    def get_hardware_profile(self) -> dict[str, Any]:
        return self._hardware_profile

    def _poll_deep_cim(self) -> None:
        ok, stdout, err = run_powershell(_DEEP_CIM_PS, timeout=12)
        if not ok or not stdout:
            if err:
                log.debug("Coleta CIM falhou: %s", err)
            return
        try:
            data = json.loads(stdout)
            if isinstance(data, dict):
                self._cached_deep.update(data)
                self._last_deep_ts = time.monotonic()
        except json.JSONDecodeError as exc:
            log.warning("JSON inválido retornado pela coleta CIM: %s", exc)

    def collect(self, active_profile: str = "balanced", failsafe_active: bool = False, force_deep: bool = False) -> dict[str, Any]:
        now_mono = time.monotonic()
        if force_deep or (now_mono - self._last_deep_ts) >= DEEP_POLL_INTERVAL_SEC:
            self._poll_deep_cim()
        if (now_mono - self._last_bat_report_ts) >= BATTERY_REPORT_INTERVAL_SEC:
            self.refresh_battery_health()

        cpu_pct = self._cpu_tracker.sample_percent()
        mem = get_memory_info()
        pwr = get_power_status()
        fg = get_foreground_app()

        cpu_perf_pct = float(self._cached_deep.get("cpu_perf_pct") or 100.0)
        gpu_pct = float(self._cached_deep.get("gpu_pct") or 0.0)

        # Estimativa de consumo quando não há sensor RAPL (base ~4.5W idle + 38.5W CPU + 7W iGPU)
        load_factor = max(0.0, min(1.0, (cpu_pct / 100.0) * (cpu_perf_pct / 100.0)))
        est_power_w = round(4.5 + (load_factor * 38.5) + (gpu_pct / 100.0 * 7.0), 1)

        return {
            "ts": utc_now_iso(),
            "is_admin": self._is_admin,
            "temp_c": self._cached_deep.get("temp_c"),
            "temp_source": self._cached_deep.get("temp_source", "unavailable"),
            "throttle_reasons": int(self._cached_deep.get("throttle_reasons") or 0),
            "passive_limit_pct": int(self._cached_deep.get("passive_limit_pct") or 100),
            "cpu_pct": cpu_pct,
            "cpu_perf_pct": cpu_perf_pct,
            "cpu_freq_mhz": float(self._cached_deep.get("cpu_freq_mhz") or 2100.0),
            "turbo_active": cpu_perf_pct > 102.0,
            "est_package_power_w": est_power_w,
            "gpu_pct": gpu_pct,
            "ram_used_pct": mem["used_pct"],
            "ram_total_mb": mem["total_mb"],
            "ram_avail_mb": mem["avail_mb"],
            "ram_used_mb": mem["used_mb"],
            "ram_commit_gb": mem["commit_gb"],
            "ram_commit_limit_gb": mem["commit_limit_gb"],
            "disk_pct": float(self._cached_deep.get("disk_pct") or 0.0),
            "disk_rw_mbps": float(self._cached_deep.get("disk_rw_mbps") or 0.0),
            "disk_queue": int(self._cached_deep.get("disk_queue") or 0),
            "disk_free_gb": self._cached_deep.get("disk_free_gb"),
            "disk_total_gb": self._cached_deep.get("disk_total_gb"),
            "fan_rpm": self._cached_deep.get("fan_rpm"),
            "lenovo_fan_mode": self._cached_deep.get("lenovo_fan_mode"),
            "lenovo_cooling_on": self._cached_deep.get("lenovo_cooling_on"),
            "battery_pct": pwr["battery_pct"],
            "on_ac": pwr["on_ac"],
            "battery_saver": pwr["battery_saver"],
            "battery_health": self._cached_battery_health,
            "fg_pid": fg["pid"],
            "fg_process": fg["process_name"],
            "fg_window": fg["window_title"],
            "fg_category": classify_foreground_process(fg["process_name"]),
            "active_profile": active_profile,
            "failsafe_active": failsafe_active,
            "top_processes": self._cached_deep.get("top_processes") or [],
        }
```

### `agent/web_server.py`

```python
"""Servidor HTTP do painel de controle do IA-HARD (porta padrão 8765)."""

from __future__ import annotations

import argparse
from http.server import ThreadingHTTPServer
from typing import Any

from agent.ai_engine import IAHardAgent
from agent.auth import AuthManager
from agent.config import AGENT_HOST, AGENT_PORT, BASE_DIR
from agent.http_base import SecureHTTPHandler, wrap_server_tls

UI_DIR = BASE_DIR / "agent_ui"


def make_handler(agent: IAHardAgent, auth: AuthManager) -> type[SecureHTTPHandler]:
    class AgentHTTPHandler(SecureHTTPHandler):
        app_title = "IA-HARD"
        app_subtitle = "Controlador Térmico e de Desempenho"
        ui_dir = UI_DIR

        def handle_get(self, path: str, user: str) -> bool:
            if path == "/api/state":
                st = agent.get_full_state()
                st["auth_user"] = user
                self.send_json(st)
                return True
            if path == "/api/health":
                self.send_json({"ok": True, "auth_user": user, "health": agent.latest_health})
                return True
            if path == "/api/db/status":
                self.send_json({"ok": True, "db_security": agent.storage.get_security_status()})
                return True
            return False

        def handle_post(self, path: str, user: str, body: dict[str, Any]) -> bool:
            def _run_ram_opt() -> dict[str, Any]:
                res = agent.perf.optimize_ram_now(fg_pid=int(agent.latest_sample.get("fg_pid") or 0))
                agent.step(force_deep=True, force_health=True)
                return res

            routes: dict[str, Any] = {
                "/api/profile": lambda: agent.set_profile(str(body.get("profile_id") or ""), manual=bool(body.get("manual", True))),
                "/api/auto_mode": lambda: agent.set_auto_mode(bool(body.get("enabled", True))),
                "/api/dry_run": lambda: agent.set_dry_run(bool(body.get("enabled", True))),
                "/api/approval": lambda: agent.approve_action(int(body.get("id") or 0), bool(body.get("approve", False)), str(body.get("note") or "")),
                "/api/factory_reset": lambda: agent.guardrails.restore_factory_defaults(execute=body.get("execute")),
                "/api/unlock_turbo_request": lambda: agent.cooling.request_unlock_turbo_boost_ui(),
                "/api/benchmark/start": lambda: agent.benchmarks.start_capture(str(body.get("phase") or "optimized"), agent.active_profile_id),
                "/api/benchmark/finish": lambda: agent.benchmarks.finish_capture(str(body.get("notes") or "")),
                "/api/refresh": lambda: {"ok": True, "sample": agent.step(force_deep=True, force_health=True)},
                "/api/optimize_ram": _run_ram_opt,
                "/api/db/verify": lambda: agent.storage.verify_integrity(),
                "/api/db/backup": lambda: agent.storage.export_encrypted_backup(actor=user),
                "/api/db/rotate_key": lambda: agent.storage.rotate_dek(actor=user),
            }

            handler_fn = routes.get(path)
            if handler_fn is None:
                return False
            self.send_json(handler_fn())
            return True

    AgentHTTPHandler.auth = auth
    return AgentHTTPHandler


def run_server(
    host: str = AGENT_HOST,
    port: int = AGENT_PORT,
    dry_run: bool = True,
    auto_mode: bool = True,
    use_https: bool = False,
) -> None:
    agent = IAHardAgent(dry_run=dry_run, auto_mode=auto_mode)
    auth = AuthManager(storage=agent.storage)
    agent.start_background_loop()
    server = ThreadingHTTPServer((host, port), make_handler(agent, auth))
    scheme = "https" if use_https else "http"
    if use_https:
        wrap_server_tls(server)

    print(f"[IA-HARD] {scheme}://{host}:{port} | Dry-Run: {dry_run} | Admin OS: {agent.latest_sample.get('is_admin')}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[IA-HARD] Encerrando...")
    finally:
        agent.stop_background_loop()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Servidor web do IA-HARD")
    parser.add_argument("--host", default=AGENT_HOST)
    parser.add_argument("--port", type=int, default=AGENT_PORT)
    parser.add_argument("--live", action="store_true", help="Inicia fora do modo Dry-Run")
    parser.add_argument("--https", action="store_true", help="Ativa HTTPS local (certificado em data/tls)")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, dry_run=not args.live, use_https=args.https)
```

### `agent/win32_native.py`

```python
"""Integração direta com APIs Win32 (ctypes) e execução controlada de comandos Windows."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .config import (
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_PROCTHROTTLEMAX,
    POWERCFG_PROCTHROTTLEMIN,
    POWERCFG_SUB_PROCESSOR,
)

log = logging.getLogger(__name__)

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
psapi = ctypes.windll.psapi


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def run_command(args: list[str], timeout: int = 10) -> tuple[bool, str, str]:
    """Executa um comando sem shell e devolve (sucesso, stdout, stderr)."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Falha ao executar %s: %s", args[0] if args else "", exc)
        return False, "", str(exc)


def run_powershell(script: str, timeout: int = 12) -> tuple[bool, str, str]:
    """Roda um bloco PowerShell em UTF-8 sem carregar perfil do usuário."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        f"[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; {script}",
    ]
    return run_command(cmd, timeout=timeout)


def build_powercfg_commands(
    scheme: str,
    max_ac: int,
    max_dc: int,
    min_ac: int,
    min_dc: int,
    boost_ac: int | None = None,
    boost_dc: int | None = None,
    activate_first: bool = False,
) -> list[list[str]]:
    """Monta a sequência de comandos powercfg para ajustar limites de CPU em AC e bateria."""
    commands: list[list[str]] = []
    if activate_first:
        commands.append(["powercfg", "/setactive", scheme])
    commands.extend(
        [
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(max_ac)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(max_dc)],
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(min_ac)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(min_dc)],
        ]
    )
    if boost_ac is not None:
        commands.append(["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost_ac)])
    if boost_dc is not None:
        commands.append(["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost_dc)])
    commands.append(["powercfg", "/setactive", scheme])
    return commands


def build_lenovo_fan_script(fan_mode: int, cooling_boost: int, silent: bool = False) -> str:
    """Gera comando PowerShell para alterar modo SmartFan/FanCooling na interface WMI Lenovo."""
    err_act = "SilentlyContinue" if silent else "Stop"
    calls = (
        f"Invoke-CimMethod -InputObject $gz -MethodName SetSmartFanMode -Arguments @{{Data={fan_mode}}} -ErrorAction {err_act} | Out-Null; "
        f"Invoke-CimMethod -InputObject $gz -MethodName SetFanCooling -Arguments @{{Data={cooling_boost}}} -ErrorAction {err_act} | Out-Null"
    )
    query = f"$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction {err_act} | Select-Object -First 1"
    return f"{query}; if ($gz) {{ {calls} }}" if silent else f"{query}; {calls}"


def _ft_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class NativeCpuTracker:
    """Mede uso de CPU pelo delta de GetSystemTimes sem precisar abrir processos."""

    def __init__(self) -> None:
        self._prev_idle = 0
        self._prev_kernel = 0
        self._prev_user = 0
        self._initialized = False

    def sample_percent(self) -> float:
        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0

        idle_i, kernel_i, user_i = _ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user)
        if not self._initialized:
            self._prev_idle, self._prev_kernel, self._prev_user = idle_i, kernel_i, user_i
            self._initialized = True
            return 0.0

        d_idle = idle_i - self._prev_idle
        d_kernel = kernel_i - self._prev_kernel
        d_user = user_i - self._prev_user
        self._prev_idle, self._prev_kernel, self._prev_user = idle_i, kernel_i, user_i

        total = d_kernel + d_user
        if total <= 0:
            return 0.0
        busy = max(0, total - d_idle)
        return round(min(100.0, (busy / total) * 100.0), 1)


def get_memory_info() -> dict[str, Any]:
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        return {
            "used_pct": 0.0,
            "total_mb": 0.0,
            "avail_mb": 0.0,
            "used_mb": 0.0,
            "commit_gb": 0.0,
            "commit_limit_gb": 0.0,
        }
    total_mb = mem.ullTotalPhys / (1024 * 1024)
    avail_mb = mem.ullAvailPhys / (1024 * 1024)
    commit_limit_gb = mem.ullTotalPageFile / (1024 ** 3)
    commit_used_gb = (mem.ullTotalPageFile - mem.ullAvailPageFile) / (1024 ** 3)
    return {
        "used_pct": round(float(mem.dwMemoryLoad), 1),
        "total_mb": round(total_mb, 1),
        "avail_mb": round(avail_mb, 1),
        "used_mb": round(total_mb - avail_mb, 1),
        "commit_gb": round(commit_used_gb, 2),
        "commit_limit_gb": round(commit_limit_gb, 2),
    }


def get_power_status() -> dict[str, Any]:
    sps = SYSTEM_POWER_STATUS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return {"on_ac": True, "battery_pct": None, "battery_saver": False, "life_seconds": None}
    return {
        "on_ac": sps.ACLineStatus == 1,
        "battery_pct": None if sps.BatteryLifePercent == 255 else int(sps.BatteryLifePercent),
        "battery_saver": sps.SystemStatusFlag == 1,
        "life_seconds": None if sps.BatteryLifeTime == 0xFFFFFFFF else int(sps.BatteryLifeTime),
    }


def _get_process_image_name(pid: int) -> str | None:
    if pid <= 4:
        return "System"
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf_size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
            return Path(buf.value).name
        return None
    finally:
        kernel32.CloseHandle(handle)


def get_foreground_app() -> dict[str, Any]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"pid": 0, "process_name": "desktop", "window_title": ""}

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

    title_len = user32.GetWindowTextLengthW(hwnd)
    title = ""
    if title_len > 0:
        buf = ctypes.create_unicode_buffer(min(title_len + 1, 256))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value.strip()

    return {
        "pid": int(pid.value),
        "process_name": _get_process_image_name(pid.value) or f"pid_{pid.value}",
        "window_title": title,
    }


def set_process_priority(pid: int, priority_class: int) -> tuple[bool, str]:
    if pid <= 4 or pid == os.getpid():
        return False, "PID protegido"
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, f"Sem permissão para abrir PID {pid} (erro Win32 {kernel32.GetLastError()})"
    try:
        if not kernel32.SetPriorityClass(handle, priority_class):
            return False, f"Falha SetPriorityClass (erro Win32 {kernel32.GetLastError()})"
        return True, "Prioridade ajustada"
    finally:
        kernel32.CloseHandle(handle)


def set_process_affinity(pid: int, mask: int) -> tuple[bool, str]:
    if pid <= 4 or pid == os.getpid() or mask <= 0:
        return False, "PID ou máscara inválida"
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, f"Sem permissão para afinidade no PID {pid}"
    try:
        if not kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(mask)):
            return False, f"Falha SetProcessAffinityMask (erro Win32 {kernel32.GetLastError()})"
        return True, f"Afinidade definida para 0x{mask:X}"
    finally:
        kernel32.CloseHandle(handle)


def trim_process_working_set(pid: int) -> tuple[bool, str]:
    """Pede ao Windows para liberar páginas ociosas de RAM do processo sem fechá-lo."""
    if pid <= 4 or pid == os.getpid():
        return False, "PID protegido"
    handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, "Acesso negado"
    try:
        ok = bool(psapi.EmptyWorkingSet(handle))
        return (True, "Working set otimizado") if ok else (False, "Falha EmptyWorkingSet")
    finally:
        kernel32.CloseHandle(handle)
```

### `agent_ui/app.js`

```javascript
let currentState = null;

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
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => { el.style.display = 'none'; }, 4200);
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

function drawChart(history) {
  const svg = document.getElementById('trend-svg');
  if (!history || history.length < 2) {
    svg.innerHTML = '<text x="16" y="88" fill="#64748b" font-size="13">Coletando série histórica...</text>';
    return;
  }
  const W = 600, H = 170, pad = 12;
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

  if (st.machine_label) {
    document.getElementById('hw-subtitle').textContent = st.machine_label;
  }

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
  ab.innerHTML = !alerts.length
    ? '<div class="list-item"><strong class="text-ok">Tudo saudável:</strong> nenhuma peça próxima do limite crítico.</div>'
    : alerts.map((a) => `
      <div class="list-item alert-${esc(a.severity)}">
        <div class="row-between">
          <strong>${esc(a.component)}</strong>
          <span class="pill ${a.severity === 'alta' ? 'danger' : 'warn'}">${esc(a.urgency)}</span>
        </div>
        <div class="mt-xs">${esc(a.headline)}</div>
        <div class="muted mt-xs">${esc(a.detail)}</div>
        <div class="text-hint">Sugestão: ${esc(a.suggested_part)}</div>
      </div>
    `).join('');

  const uv = st.undervolt_advisory || {};
  document.getElementById('undervolt-box').innerHTML = `
    <div class="row-between">
      <strong>${esc(uv.cpu || 'CPU')}</strong>
      <span class="pill warn">${esc(uv.status_badge || 'N/D')}</span>
    </div>
    <div class="muted mt-sm">${esc(uv.explanation || '')}</div>
  `;

  const apps = st.approvals_pending || [];
  const apb = document.getElementById('approvals-box');
  apb.innerHTML = !apps.length
    ? '<div class="muted">Nenhuma ação crítica aguardando sua aprovação no momento.</div>'
    : apps.map((a) => {
      const aid = Number(a.id) || 0;
      return `
        <div class="list-item alert-media">
          <strong>#${aid} — ${esc(a.title)}</strong>
          <div class="muted mt-xs">${esc(a.description)}</div>
          <div class="code-preview">${esc(a.command_preview || '')}</div>
          <div class="btn-group mt-sm">
            <button class="ok-btn" onclick="resolveApproval(${aid}, true)">Aprovar e Executar</button>
            <button class="danger-btn" onclick="resolveApproval(${aid}, false)">Rejeitar</button>
          </div>
        </div>
      `;
    }).join('');

  const b = st.benchmarks || {};
  const base = b.latest_baseline;
  const opt = b.latest_optimized;
  const d = b.deltas || {};
  document.getElementById('bench-box').innerHTML = `
    <div class="list-item">
      <div><strong>Captura ativa:</strong> ${b.active_capture ? `${esc(b.active_capture.toUpperCase())} (${Number(b.active_samples) || 0} amostras)` : 'Nenhuma'}</div>
      <div class="muted mt-xs">
        <strong>Antes (Baseline):</strong> ${base ? `Temp média ${esc(base.avg_temp_c ?? '--')} °C | RAM ${esc(base.avg_ram_pct ?? '--')}% | Clock ${esc(base.avg_cpu_freq_mhz ?? '--')} MHz` : 'Sem registro'}
      </div>
      <div class="muted mt-xs">
        <strong>Depois (Otimizado):</strong> ${opt ? `Temp média ${esc(opt.avg_temp_c ?? '--')} °C | RAM ${esc(opt.avg_ram_pct ?? '--')}% | Clock ${esc(opt.avg_cpu_freq_mhz ?? '--')} MHz` : 'Execute uma captura otimizada para comparar'}
      </div>
      ${d.avg_temp_delta_c != null ? `<div class="text-delta">Delta Térmico: ${d.avg_temp_delta_c > 0 ? '+' : ''}${esc(d.avg_temp_delta_c)} °C | Delta RAM: ${esc(d.avg_ram_delta_pct ?? '--')}%</div>` : ''}
    </div>
  `;

  const procs = (t.top_processes || []).slice(0, 8);
  document.getElementById('proc-tbody').innerHTML = procs.map((p) => `
    <tr>
      <td>${esc(p.name)}</td>
      <td class="muted">${Number(p.pid) || 0}</td>
      <td class="${p.cpu_pct >= 15 ? 'text-danger' : ''}">${esc(p.cpu_pct)}%</td>
      <td class="${p.ram_mb >= 400 ? 'text-warn' : 'muted'}">${esc(p.ram_mb)}</td>
    </tr>
  `).join('');

  const acts = (st.recent_actions || []).slice(0, 12);
  document.getElementById('actions-box').innerHTML = acts.map((a) => `
    <div class="list-item compact">
      <div class="row-between">
        <strong>${esc(a.action_name)}</strong>
        <span class="pill ${a.execution_mode === 'dry_run' ? 'warn' : a.status === 'blocked' ? 'danger' : 'ok'}">${esc(a.execution_mode)} / ${esc(a.status)}</span>
      </div>
      <div class="muted mt-xs">${esc(a.reason || '')}</div>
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
      <div class="list-item audit-item">
        <div class="row-between">
          <strong>${esc(ev.event_type)}</strong>
          <span class="muted">v${Number(ev.key_version) || 1} • #${esc(ev.record_hash_short)}</span>
        </div>
        <div class="muted audit-meta">Ator: ${esc(ev.actor)} • ${esc((ev.ts || '').slice(0, 19).replace('T', ' '))} UTC</div>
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
  showToast('Modo IA-HARD Adaptativa ativado.');
  fetchState();
}

async function toggleDryRun() {
  if (!currentState) return;
  const next = !currentState.dry_run;
  if (!next && !confirm('Desativar Modo Simulação (Dry-Run) e aplicar otimizações seguras?')) return;
  await apiPost('/api/dry_run', { enabled: next });
  showToast(next ? 'Modo Simulação (Dry-Run) ATIVADO.' : 'Modo ATIVO habilitado.');
  fetchState();
}

async function factoryReset() {
  const sim = currentState?.dry_run;
  const msg = sim
    ? 'Executar SIMULAÇÃO da Restauração Padrão de Fábrica?'
    : 'Restaurar todas as configurações de energia/ventoinha para o Padrão de Fábrica salvo?';
  if (!confirm(msg)) return;
  const r = await apiPost('/api/factory_reset', { execute: !sim });
  showToast(r.simulated ? 'Simulação registrada nos logs.' : (r.ok ? 'Padrão de Fábrica restaurado!' : 'Restauração parcial (verifique privilégio Admin).'));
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
  showToast(`Captura '${phase}' iniciada. Aguarde 30–60s e finalize.`);
  fetchState();
}

async function finishBench() {
  const r = await apiPost('/api/benchmark/finish', { notes: 'Captura via painel web' });
  showToast(r.ok ? 'Sessão comparativa salva.' : (r.error || 'Erro'));
  fetchState();
}

async function forceRefresh() {
  await apiPost('/api/refresh', {});
  fetchState();
}

async function optimizeRamNow() {
  showToast('Compactando memória ociosa...');
  const r = await apiPost('/api/optimize_ram', {});
  showToast(r.ok ? `RAM: ${r.before.used_pct}% -> ${r.after.used_pct}% (+${r.freed_mb} MB livres em ${r.trimmed_processes} processos)` : (r.error || 'Erro'));
  fetchState();
}

async function verifyDbIntegrity() {
  const r = await apiPost('/api/db/verify', {});
  showToast(
    r.ok
      ? `Integridade VÁLIDA: HMAC (${r.audit_chain_entries}) + AEAD (${r.aead_records_verified} registros).`
      : `ALERTA DE INTEGRIDADE: ${(r.errors || []).join('; ')}`
  );
}

async function backupDb() {
  const r = await apiPost('/api/db/backup', {});
  showToast(r.ok ? `Backup salvo: ${r.file} (${(r.size_bytes / 1024).toFixed(1)} KB)` : (r.error || 'Erro no backup'));
  fetchState();
}

async function rotateDbKey() {
  if (!confirm('Rotacionar a chave DEK do banco para a próxima versão?')) return;
  const r = await apiPost('/api/db/rotate_key', {});
  showToast(r.ok ? `Chave DEK rotacionada para v${r.active_key_version}.` : (r.error || 'Erro'));
  fetchState();
}

async function fetchState() {
  try {
    const res = await fetch('/api/state');
    if (res.status === 401) {
      window.location.href = '/login';
      return;
    }
    render(await res.json());
  } catch (e) {
    // Reconexão automática no próximo tick
  }
}

fetchState();
setInterval(fetchState, 3000);
```

### `agent_ui/index.html`

```html
<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>IA-HARD — Controlador Térmico e de Desempenho</title>
  <link rel="stylesheet" href="/static/styles.css">
  <script src="/static/app.js" defer></script>
</head>
<body>
<div class="container">
  <header>
    <div class="brand">
      <h1>IA-HARD <span id="badge-mode" class="pill warn">SIMULAÇÃO</span></h1>
      <div class="sub" id="hw-subtitle">Carregando especificações do hardware...</div>
    </div>
    <div class="pill-row">
      <span id="badge-admin" class="pill warn">Usuário Padrão</span>
      <span id="badge-failsafe" class="pill ok">Failsafe 85 °C: OK</span>
      <span id="badge-power" class="pill info">Tomada AC</span>
      <a class="btn-link" href="http://127.0.0.1:8788" target="_blank">Abrir IA-HARD Studio &rarr;</a>
      <a class="btn-link danger-btn" href="/logout">Sair (admin)</a>
    </div>
  </header>

  <div id="ai-banner" class="banner">
    <div>
      <div class="kpi-label">Decisão do Motor IA-HARD em Tempo Real</div>
      <div id="ai-reasoning" class="ai-reasoning">Carregando telemetria...</div>
    </div>
    <div class="btn-group">
      <button class="ok-btn" onclick="optimizeRamNow()">Otimizar RAM Agora</button>
      <button id="btn-dryrun" onclick="toggleDryRun()">Alternar Simulação / Ativo</button>
      <button class="danger-btn" onclick="factoryReset()">Restaurar Padrão de Fábrica</button>
    </div>
  </div>

  <div class="grid-kpi">
    <div class="card">
      <div class="kpi-label">Temperatura Térmica</div>
      <div class="kpi-val" id="kpi-temp">-- °C</div>
      <div class="kpi-meta" id="kpi-temp-src">Sensor ACPI</div>
      <div class="bar"><span id="bar-temp" class="bar-fill-ok"></span></div>
    </div>
    <div class="card">
      <div class="kpi-label">CPU &amp; Turbo Boost</div>
      <div class="kpi-val" id="kpi-cpu">-- %</div>
      <div class="kpi-meta" id="kpi-cpu-meta">-- MHz • ~-- W est.</div>
      <div class="bar"><span id="bar-cpu" class="bar-fill-cpu"></span></div>
    </div>
    <div class="card">
      <div class="kpi-label">Memória RAM</div>
      <div class="kpi-val" id="kpi-ram">-- %</div>
      <div class="kpi-meta" id="kpi-ram-meta">Livres: -- MB | Commit: -- GB</div>
      <div class="bar"><span id="bar-ram" class="bar-fill-ram"></span></div>
    </div>
    <div class="card">
      <div class="kpi-label">GPU &amp; Disco</div>
      <div class="kpi-val" id="kpi-gpu">-- %</div>
      <div class="kpi-meta" id="kpi-disk-meta">Disco: --% • Livre: -- GB</div>
      <div class="bar"><span id="bar-gpu" class="bar-fill-gpu"></span></div>
    </div>
    <div class="card">
      <div class="kpi-label">Saúde Geral do Hardware</div>
      <div class="kpi-val" id="kpi-health">-- /100</div>
      <div class="kpi-meta" id="kpi-bat-meta">Bateria: --% • Saúde: --%</div>
      <div class="bar"><span id="bar-health" class="bar-fill-ok"></span></div>
    </div>
  </div>

  <div class="grid-main">
    <div class="card">
      <h2>
        <span>Perfis Dinâmicos &amp; Fluxo Ideal</span>
        <span id="fg-pill" class="pill info">App em foco: --</span>
      </h2>
      <div class="btn-group mb-md">
        <button id="btn-auto" onclick="setAutoMode(true)">IA-HARD Adaptativa (Auto)</button>
        <button id="btn-quiet" onclick="setProfile('quiet')">Frio / Silencioso</button>
        <button id="btn-balanced" onclick="setProfile('balanced')">Equilibrado (Fluxo Ideal)</button>
        <button id="btn-performance" onclick="setProfile('performance')">Desempenho Máximo</button>
      </div>
      <div class="chart-box">
        <svg id="trend-svg" viewBox="0 0 600 170" preserveAspectRatio="none"></svg>
      </div>
      <div class="row-between mt-sm muted">
        <span><span class="legend-rose">■</span> Temperatura (°C) &nbsp; <span class="legend-cyan">■</span> CPU (%) &nbsp; <span class="legend-amber">■</span> RAM (%)</span>
        <span id="profile-limits">Limites: AC --% / Bateria --%</span>
      </div>
    </div>

    <div class="card">
      <h2>
        <span>Alertas de Limite &amp; Troca de Peças</span>
        <button onclick="forceRefresh()" class="btn-sm">Atualizar</button>
      </h2>
      <div id="alerts-box"><div class="muted">Avaliando componentes...</div></div>

      <h2 class="mt-md">Diagnóstico Assistido de Undervolt</h2>
      <div id="undervolt-box" class="list-item"></div>
    </div>
  </div>

  <div class="grid-main">
    <div class="card">
      <h2>
        <span>Aprovação Humana (Human-in-the-Loop)</span>
        <button onclick="requestUnlockTurbo()" class="btn-sm">Propor Desbloquear Turbo Boost UI</button>
      </h2>
      <div id="approvals-box"><div class="muted">Nenhuma ação sensível pendente.</div></div>

      <h2 class="mt-md">Comparativo Antes vs. Depois (Logs)</h2>
      <div class="btn-group mb-sm">
        <button onclick="startBench('baseline')">Capturar Baseline (Antes)</button>
        <button onclick="startBench('optimized')">Capturar Otimizado (Depois)</button>
        <button class="ok-btn" onclick="finishBench()">Finalizar Captura</button>
      </div>
      <div id="bench-box" class="muted">Carregando comparativo...</div>
    </div>

    <div class="card">
      <h2>Processos Ativos &amp; Vilões de Calor</h2>
      <table>
        <thead><tr><th>Processo</th><th>PID</th><th>CPU %</th><th>RAM MB</th></tr></thead>
        <tbody id="proc-tbody"></tbody>
      </table>
      <h2 class="mt-md">Log Recente do IA-HARD (Simulação &amp; Ações)</h2>
      <div id="actions-box" class="scroll-actions"></div>
    </div>
  </div>

  <div class="card db-card">
    <h2>
      <span>Cofre de Banco de Dados Seguro (Criptografia Ponta a Ponta)</span>
      <span id="db-badge" class="pill ok">AES-256-GCM • Envelope + HMAC</span>
    </h2>
    <div class="db-header-row">
      <div id="db-meta" class="muted">Carregando status criptográfico...</div>
      <div class="btn-group">
        <button class="ok-btn" onclick="verifyDbIntegrity()">Verificar Integridade (HMAC/AEAD)</button>
        <button onclick="backupDb()">Exportar Backup Criptografado (.encvault)</button>
        <button onclick="rotateDbKey()">Rotacionar Chave DEK</button>
      </div>
    </div>
    <div id="db-audit-box" class="db-audit-grid"></div>
  </div>
</div>
<div id="toast" class="toast"></div>
</body>
</html>
```

### `agent_ui/styles.css`

```css
:root {
  --bg: #0b101b;
  --panel: #111827;
  --panel-2: #162033;
  --border: rgba(148, 163, 184, 0.14);
  --text: #f1f5f9;
  --muted: #94a3b8;
  --cyan: #38bdf8;
  --emerald: #10b981;
  --amber: #f59e0b;
  --rose: #f43f5e;
  --indigo: #818cf8;
}

* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

body {
  font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
  background: radial-gradient(circle at top right, #162440 0%, var(--bg) 52%);
  color: var(--text);
  min-height: 100vh;
  padding: 20px;
  line-height: 1.45;
}

.container {
  max-width: 1380px;
  margin: 0 auto;
}

header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 14px;
  padding: 18px 22px;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 16px;
  margin-bottom: 18px;
}

.brand h1 {
  font-size: 1.25rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  display: flex;
  align-items: center;
  gap: 10px;
}

.brand .sub {
  color: var(--muted);
  font-size: 0.84rem;
  margin-top: 3px;
}

.pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.pill {
  font-size: 0.76rem;
  font-weight: 600;
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--panel-2);
  color: var(--text);
}

.pill.ok {
  background: rgba(16, 185, 129, 0.14);
  border-color: rgba(16, 185, 129, 0.4);
  color: #6ee7b7;
}

.pill.warn {
  background: rgba(245, 158, 11, 0.15);
  border-color: rgba(245, 158, 11, 0.45);
  color: #fcd34d;
}

.pill.danger {
  background: rgba(244, 63, 94, 0.18);
  border-color: rgba(244, 63, 94, 0.55);
  color: #fda4af;
}

.pill.info {
  background: rgba(56, 189, 248, 0.14);
  border-color: rgba(56, 189, 248, 0.4);
  color: #7dd3fc;
}

.banner {
  padding: 14px 18px;
  border-radius: 12px;
  margin-bottom: 16px;
  border: 1px solid var(--border);
  background: var(--panel-2);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.banner.failsafe {
  background: rgba(244, 63, 94, 0.2);
  border-color: var(--rose);
}

.banner strong {
  color: #fff;
}

.grid-kpi {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 14px;
  margin-bottom: 18px;
}

.card {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 16px 18px;
}

.kpi-label {
  font-size: 0.78rem;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.kpi-val {
  font-size: 1.9rem;
  font-weight: 700;
  margin: 6px 0 4px;
  letter-spacing: -0.03em;
}

.kpi-meta {
  font-size: 0.8rem;
  color: var(--muted);
}

.bar {
  height: 7px;
  background: rgba(148, 163, 184, 0.15);
  border-radius: 999px;
  overflow: hidden;
  margin-top: 10px;
}

.bar > span {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.35s ease;
}

.grid-main {
  display: grid;
  grid-template-columns: 1.35fr 1fr;
  gap: 16px;
  margin-bottom: 16px;
}

@media (max-width: 980px) {
  .grid-main {
    grid-template-columns: 1fr;
  }
}

h2 {
  font-size: 0.98rem;
  font-weight: 600;
  margin-bottom: 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.btn-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

button,
a.btn-link {
  cursor: pointer;
  border: 1px solid var(--border);
  background: var(--panel-2);
  color: var(--text);
  padding: 8px 13px;
  border-radius: 10px;
  font-size: 0.82rem;
  font-weight: 600;
  transition: all 0.15s ease;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

button:hover,
a.btn-link:hover {
  border-color: var(--cyan);
  background: rgba(56, 189, 248, 0.12);
}

button.active {
  background: rgba(56, 189, 248, 0.22);
  border-color: var(--cyan);
  color: #e0f2fe;
}

button.danger-btn,
a.btn-link.danger-btn {
  border-color: rgba(244, 63, 94, 0.45);
  color: #fda4af;
}

button.danger-btn:hover,
a.btn-link.danger-btn:hover {
  background: rgba(244, 63, 94, 0.2);
  border-color: var(--rose);
}

button.ok-btn {
  border-color: rgba(16, 185, 129, 0.45);
  color: #6ee7b7;
}

button.ok-btn:hover {
  background: rgba(16, 185, 129, 0.2);
  border-color: var(--emerald);
}

.chart-box {
  width: 100%;
  height: 185px;
  background: rgba(15, 23, 42, 0.55);
  border-radius: 10px;
  padding: 8px;
  border: 1px solid var(--border);
}

svg {
  width: 100%;
  height: 100%;
  display: block;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82rem;
}

th,
td {
  text-align: left;
  padding: 8px 6px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.1);
}

th {
  color: var(--muted);
  font-weight: 600;
  font-size: 0.74rem;
  text-transform: uppercase;
}

.list-item {
  padding: 11px 13px;
  border-radius: 10px;
  background: rgba(22, 32, 51, 0.7);
  border: 1px solid var(--border);
  margin-bottom: 9px;
  font-size: 0.84rem;
}

.list-item.alert-alta {
  border-left: 4px solid var(--rose);
}

.list-item.alert-media {
  border-left: 4px solid var(--amber);
}

.code-preview {
  font-family: Consolas, monospace;
  font-size: 0.75rem;
  color: #cbd5e1;
  background: #070b14;
  padding: 7px 9px;
  border-radius: 8px;
  margin-top: 6px;
  white-space: pre-wrap;
  word-break: break-all;
}

.muted {
  color: var(--muted);
  font-size: 0.82rem;
}

.toast {
  position: fixed;
  bottom: 20px;
  right: 20px;
  background: #1e293b;
  border: 1px solid var(--cyan);
  padding: 12px 16px;
  border-radius: 12px;
  font-size: 0.85rem;
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.45);
  display: none;
  max-width: 420px;
  z-index: 99;
}

.db-card {
  margin-top: 16px;
}

.db-header-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}

.db-audit-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 8px;
}

.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.ai-reasoning {
  margin-top: 3px;
  font-weight: 600;
}

.btn-sm {
  padding: 5px 10px;
  font-size: 0.76rem;
}

.mt-xs { margin-top: 3px; }
.mt-sm { margin-top: 6px; }
.mt-md { margin-top: 14px; }
.mb-sm { margin-bottom: 10px; }
.mb-md { margin-bottom: 14px; }

.legend-rose { color: var(--rose); }
.legend-cyan { color: var(--cyan); }
.legend-amber { color: var(--amber); }
.text-ok { color: #6ee7b7; }
.text-warn { color: #fcd34d; }
.text-danger { color: #fda4af; }
.text-hint { margin-top: 5px; font-size: 0.78rem; color: #7dd3fc; }
.text-delta { margin-top: 5px; color: #6ee7b7; font-weight: 600; }

.bar-fill-ok { width: 0%; background: var(--emerald); }
.bar-fill-cpu { width: 0%; background: var(--cyan); }
.bar-fill-ram { width: 0%; background: var(--amber); }
.bar-fill-gpu { width: 0%; background: var(--indigo); }

.scroll-actions {
  max-height: 210px;
  overflow-y: auto;
}

.list-item.compact {
  padding: 8px 10px;
}

.list-item.audit-item {
  margin: 0;
  padding: 8px 10px;
  font-size: 0.78rem;
}

.audit-meta {
  font-size: 0.74rem;
  margin-top: 2px;
}
```

### `ze_assistant/__init__.py`

```python
"""Assistente de voz 'Zé' acoplado ao núcleo IA-HARD (Windows 11, alvo 8 GB RAM)."""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "1.0.0"
```

### `ze_assistant/brain.py`

```python
"""Cérebro 2 níveis do assistente Zé:

Nível 1: Roteador rápido local (0 LLM, latência < 5ms, não consome cota diária).
Nível 2: Gemini API com Function Calling + fallback automático para Groq (em erro 429/503)
         com trava diária persistente de chamadas.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import unicodedata
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

from .config import ZeConfig
from .tools import ZeToolkit

log = logging.getLogger(__name__)

_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

_SYSTEM_PROMPT = (
    "Você é o Zé, assistente de voz pessoal acoplado ao sistema IA-HARD no Windows 11 (notebook com 8 GB de RAM). "
    "Responda em português do Brasil de forma natural, direta e concisa (1 a 3 frases curtas, fáceis de ouvir em voz alta, sem listas longas nem markdown). "
    "Aja de forma autônoma usando Function Calling sempre que o usuário pedir uma ação no computador: "
    "quando pedir para abrir qualquer site, página ou pesquisar na web (mesmo nunca citado antes), deduza a URL oficial (https://...) ou termo de busca e chame open_url; "
    "quando pedir para abrir o Explorador de Arquivos ou entrar em qualquer pasta ou arquivo local, chame open_path; "
    "quando pedir para abrir qualquer programa ou aplicativo, chame open_app; "
    "quando pedir para iniciar ou abrir o Candivest (ou Candinvest), chame start_candivest; "
    "para atalhos de mídia, volume, área de trabalho, alternar janela, bloquear tela ou Win+E, chame run_shortcut; "
    "use também as demais ferramentas para status do PC, liberar RAM, esfriar CPU, fechar apps, manipular arquivos, rodar PowerShell/CMD ou ler/gravar notas no Obsidian. "
    "Se uma ferramenta retornar cancelled=true, apenas confirme educadamente que a ação foi cancelada."
)


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


@dataclass
class BrainReply:
    text: str
    route: str  # "local" | "gemini" | "groq_fallback" | "quota_blocked" | "error"
    should_exit: bool = False


class DailyQuotaLimiter:
    """Trava diária de chamadas de LLM persistida em data/ze_quota.json."""

    def __init__(self, path: Path, daily_limit: int) -> None:
        self.path = path
        self.daily_limit = max(1, daily_limit)
        self._lock = threading.Lock()
        self._state = self._load()

    def _today(self) -> str:
        return date.today().isoformat()

    def _fresh_state(self) -> dict[str, Any]:
        return {
            "date": self._today(),
            "llm_calls": 0,
            "gemini_calls": 0,
            "groq_fallback_calls": 0,
            "local_zero_llm_calls": 0,
        }

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._fresh_state()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("date") != self._today():
                return self._fresh_state()
            return data
        except (OSError, json.JSONDecodeError):
            return self._fresh_state()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("Falha ao salvar cota diária: %s", exc)

    def _rollover_if_needed(self) -> None:
        if self._state.get("date") != self._today():
            self._state = self._fresh_state()

    def can_call_llm(self) -> bool:
        with self._lock:
            self._rollover_if_needed()
            return int(self._state.get("llm_calls", 0)) < self.daily_limit

    def record_llm_call(self, provider: str) -> None:
        with self._lock:
            self._rollover_if_needed()
            self._state["llm_calls"] = int(self._state.get("llm_calls", 0)) + 1
            if provider == "gemini":
                self._state["gemini_calls"] = int(self._state.get("gemini_calls", 0)) + 1
            elif provider == "groq_fallback":
                self._state["groq_fallback_calls"] = int(self._state.get("groq_fallback_calls", 0)) + 1
            self._save()

    def record_local_call(self) -> None:
        with self._lock:
            self._rollover_if_needed()
            self._state["local_zero_llm_calls"] = int(self._state.get("local_zero_llm_calls", 0)) + 1
            self._save()

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            self._rollover_if_needed()
            used = int(self._state.get("llm_calls", 0))
            return {
                "date": self._state["date"],
                "used": used,
                "limit": self.daily_limit,
                "remaining": max(0, self.daily_limit - used),
                "gemini_calls": int(self._state.get("gemini_calls", 0)),
                "groq_fallback_calls": int(self._state.get("groq_fallback_calls", 0)),
                "local_zero_llm_calls": int(self._state.get("local_zero_llm_calls", 0)),
            }


class ZeBrain:
    """Roteador de 2 níveis (Local 0-LLM + Gemini/Groq com Function Calling)."""

    def __init__(self, config: ZeConfig, toolkit: ZeToolkit) -> None:
        self.config = config
        self.toolkit = toolkit
        self.quota = DailyQuotaLimiter(config.quota_path, config.daily_llm_limit)
        self._history: deque[dict[str, str]] = deque(maxlen=8)
        self._client = httpx.Client(timeout=25.0)
        self._tool_decls = toolkit.get_tool_declarations()

    def process(self, user_text: str) -> BrainReply:
        text = (user_text or "").strip()
        if not text:
            return BrainReply(text="", route="local")

        # NÍVEL 1: Comandos rápidos locais (0 LLM)
        local_reply = self._try_local_route(text)
        if local_reply is not None:
            self.quota.record_local_call()
            return local_reply

        # NÍVEL 2: Conversa + Function Calling via Gemini API (com fallback Groq em erro 429)
        if not self.quota.can_call_llm():
            q = self.quota.get_summary()
            return BrainReply(
                text=(
                    f"Trava diária atingida: já usei {q['used']} de {q['limit']} chamadas de IA hoje. "
                    "Os comandos rápidos locais como status, liberar RAM, esfriar CPU e abrir apps continuam funcionando normalmente."
                ),
                route="quota_blocked",
            )

        reply = self._call_llm_with_fallback(text)
        if reply.route in {"gemini", "groq_fallback"} and reply.text:
            self._history.append({"role": "user", "content": text})
            self._history.append({"role": "assistant", "content": reply.text})
        return reply

    # ------------------------------------------------------------------
    # NÍVEL 1: Roteador Rápido Local (0 LLM)
    # ------------------------------------------------------------------
    def _try_local_route(self, raw_text: str) -> BrainReply | None:
        n = _norm(raw_text)

        # Encerrar assistente
        if re.fullmatch(r"(desligar|encerrar|fechar|sair do|tchau|ate mais)\s*(ze)?", n) or n in {"sair", "encerrar", "tchau"}:
            return BrainReply(text="Beleza, encerrando o Zé. O núcleo IA-HARD continua seguro.", route="local", should_exit=True)

        # Hora / data
        if re.search(r"\b(que horas sao|me diz a hora|que hora e|horas agora)\b", n):
            now = datetime.now()
            return BrainReply(text=f"Agora são {now.strftime('%H:%M')}.", route="local")
        if re.search(r"\b(que dia e hoje|qual a data|data de hoje)\b", n):
            now = datetime.now()
            return BrainReply(text=f"Hoje é {now.strftime('%d/%m/%Y')}.", route="local")

        # Cota diária do Zé
        if re.search(r"\b(cota|limite diario|quantas chamadas|uso da api)\b", n):
            q = self.quota.get_summary()
            return BrainReply(
                text=(
                    f"Hoje foram {q['used']} de {q['limit']} chamadas de IA "
                    f"({q['gemini_calls']} no Gemini, {q['groq_fallback_calls']} no fallback Groq) "
                    f"e {q['local_zero_llm_calls']} comandos locais sem gastar API."
                ),
                route="local",
            )

        # Liberar RAM
        if re.search(r"\b(libera|liberar|limpa|limpar|otimiza|otimizar|alivia|aliviar)\b.*\b(ram|memoria)\b", n):
            res = self.toolkit.liberar_ram()
            return BrainReply(
                text=(
                    f"RAM aliviada: liberei {res['freed_mb']} megabytes em {res['trimmed_processes']} processos. "
                    f"Uso foi de {res['ram_before_pct']}% para {res['ram_after_pct']}%."
                ),
                route="local",
            )

        # Esfriar CPU / Modo Frio
        if re.search(r"\b(esfria|esfriar|resfria|resfriar|abaixa a temperatura|modo frio|modo silencioso)\b", n):
            aggressive = bool(re.search(r"\b(maximo|urgente|forte|agora|tudo|emergencia)\b", n))
            res = self.toolkit.esfriar_cpu(aggressive=aggressive)
            temp_part = f" Temperatura atual em {res['temp_c']:.0f} graus." if res.get("temp_c") is not None else ""
            return BrainReply(text=f"Modo frio ativado.{temp_part} {res['note']}", route="local")

        # Troca de perfil térmico
        if re.search(r"\b(modo equilibrado|perfil equilibrado|fluxo ideal)\b", n):
            self.toolkit.set_thermal_profile("balanced")
            return BrainReply(text="Perfil do IA-HARD alterado para Modo Equilibrado.", route="local")
        if re.search(r"\b(modo desempenho|desempenho maximo|modo performance|modo jogo|modo turbo)\b", n):
            self.toolkit.set_thermal_profile("performance")
            return BrainReply(text="Perfil do IA-HARD alterado para Modo Desempenho Máximo.", route="local")
        if re.search(r"\b(modo automatico|perfil automatico|modo adaptativo)\b", n):
            self.toolkit.set_thermal_profile("auto")
            return BrainReply(text="Modo adaptativo automático do IA-HARD ativado.", route="local")

        # Ativar/desativar modo real (Dry-Run)
        if re.search(r"\b(ativar modo real|sair do dry run|desativar simulacao)\b", n):
            res = self.toolkit.set_dry_run_mode(False)
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            return BrainReply(text="Modo real ativado no IA-HARD. As otimizações agora são aplicadas no sistema.", route="local")
        if re.search(r"\b(ativar simulacao|modo simulacao|ativar dry run)\b", n):
            self.toolkit.set_dry_run_mode(True)
            return BrainReply(text="Modo simulação ativado no IA-HARD.", route="local")

        # Saúde das peças
        if re.search(r"\b(saude do pc|saude das pecas|saude do hardware|relatorio de saude|desgaste)\b", n):
            h = self.toolkit.get_health_report()
            alerts = h.get("alerts") or []
            alert_txt = f" Alerta principal: {alerts[0]['headline']}." if alerts else " Sem alertas críticos no momento."
            return BrainReply(
                text=f"Saúde geral do hardware em {h.get('overall_score', '--')} de 100.{alert_txt}",
                route="local",
            )

        # Status / Temperatura / RAM / CPU / Bateria
        if re.search(r"\b(status|como ta o pc|como esta o pc|temperatura|quanta ram|uso de ram|uso de cpu|bateria)\b", n):
            st = self.toolkit.get_system_status()
            temp_txt = f"{st['temp_c']:.0f} graus" if st.get("temp_c") is not None else "sem leitura de sensor"
            bat_txt = (
                f"na tomada com {st['battery_pct']}% de bateria"
                if st.get("on_ac")
                else f"na bateria em {st['battery_pct']}%"
            )
            return BrainReply(
                text=(
                    f"CPU em {st['cpu_pct']}% e {temp_txt}, RAM em {st['ram_used_pct']}% "
                    f"com {st['ram_avail_mb']:.0f} megabytes livres, {bat_txt}. "
                    f"Perfil {st['active_profile_name']}."
                ),
                route="local",
            )
        # Iniciar Candivest / Candinvest (0 LLM)
        if (
            re.search(
                r"\b(inicia|iniciar|abre|abrir|roda|rodar|executa|executar|sobe|subir|liga|ligar|carrega|carregar|lanca|lancar|comeca|comecar)\b.*\b(cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)\b",
                n,
            )
            or re.fullmatch(r"(?:o\s+)?(?:cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)", n)
        ):
            res = self.toolkit.start_candivest()
            if res.get("ok"):
                return BrainReply(
                    text="Iniciando o Candivest. O painel vai abrir no navegador em instantes.",
                    route="local",
                )
            return BrainReply(
                text=res.get("error") or "Não consegui iniciar o Candivest.",
                route="local",
            )

        # Atalhos de mídia e sistema (0 LLM)
        if re.search(r"\b(troca|trocar|pula|pular|passa|passar|muda|mudar|proxima)\b.*\b(musica|faixa|som)\b|\b(proxima musica|pula essa)\b", n):
            self.toolkit.run_shortcut("next")
            return BrainReply(text="Passando para a próxima música.", route="local")
        if re.search(r"\b(volta|voltar|anterior)\b.*\b(musica|faixa)\b|\b(musica anterior)\b", n):
            self.toolkit.run_shortcut("previous")
            return BrainReply(text="Voltando para a música anterior.", route="local")
        if re.search(r"\b(pausa|pausar|parar|para|toca|tocar|continua|continuar|despausa|despausar)\b.*\b(musica|som|video)\b", n):
            self.toolkit.run_shortcut("play_pause")
            return BrainReply(text="Feito.", route="local")
        if re.search(r"\b(aumenta|aumentar|sobe|subir)\b.*\b(volume|som)\b", n):
            self.toolkit.run_shortcut("vol_up", steps=5)
            return BrainReply(text="Volume aumentado.", route="local")
        if re.search(r"\b(abaixa|abaixar|diminui|diminuir|baixa|baixar)\b.*\b(volume|som)\b", n):
            self.toolkit.run_shortcut("vol_down", steps=5)
            return BrainReply(text="Volume diminuído.", route="local")
        if re.search(r"\b(muta|mutar|mudo|tira o som|tirar o som|silencia|silenciar)\b", n):
            self.toolkit.run_shortcut("mute")
            return BrainReply(text="Áudio alternado para mudo.", route="local")
        if re.search(r"\b(minimiza tudo|minimizar tudo|mostrar area de trabalho|mostra a area de trabalho|ir para area de trabalho)\b", n):
            self.toolkit.run_shortcut("show_desktop")
            return BrainReply(text="Mostrando a área de trabalho.", route="local")
        if re.search(r"\b(troca de janela|trocar de janela|muda de janela|mudar de janela|alt tab)\b", n):
            self.toolkit.run_shortcut("alt_tab")
            return BrainReply(text="Alternando janela.", route="local")
        if re.search(r"\b(bloqueia|bloquear|tranca|trancar)\b.*\b(tela|pc|computador|notebook)\b", n):
            self.toolkit.run_shortcut("lock_pc")
            return BrainReply(text="Bloqueando o computador.", route="local")

        # Fechar aplicativo (com confirmação obrigatória por voz)
        m_close = re.match(r"^(?:fecha|fechar|encerra|encerrar|mata|matar)\s+(?:o|a|os|as)?\s*(.+)$", n)
        if m_close and not re.search(r"\b(ze|assistente)\b", m_close.group(1)):
            target = m_close.group(1).strip(" .!?")
            force = "forca" in n or "forcado" in n
            res = self.toolkit.close_app(target, force=force)
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            if res.get("ok"):
                return BrainReply(text=f"Fechado: {res['target']}.", route="local")
            return BrainReply(text=res.get("error") or res.get("output") or f"Não consegui fechar {target}.", route="local")

        # Focar janela já aberta (não intercepta pedidos de pasta/site/arquivo)
        m_focus = re.match(r"^(?:foca|focar|vai pro|vai para o|vai pra|mostra|mostrar)\s+(?:o|a|no|na)?\s*(.+)$", n)
        if m_focus and not re.search(r"\b(status|saude|notas|arquivos|arquivo|pasta|site|explorador)\b", m_focus.group(1)):
            target = m_focus.group(1).strip(" .!?")
            res = self.toolkit.focus_window(target)
            if res.get("ok"):
                return BrainReply(text=f"Focando em {res['process']}.", route="local")

        # Listar janelas abertas
        if re.search(r"\b(quais janelas|janelas abertas|apps abertos|aplicativos abertos)\b", n):
            res = self.toolkit.list_open_windows()
            names = list(dict.fromkeys(w["process"].replace(".exe", "") for w in res["windows"]))[:6]
            return BrainReply(
                text=f"Você tem {res['count']} janelas abertas, incluindo: {', '.join(names)}." if names else "Nenhuma janela aberta detectada.",
                route="local",
            )

        return None

    # ------------------------------------------------------------------
    # NÍVEL 2: Gemini API + Fallback Groq (429 / 503 / indisponível)
    # ------------------------------------------------------------------
    def _call_llm_with_fallback(self, user_text: str) -> BrainReply:
        gemini_err: str | None = None

        if self.config.gemini_api_key:
            try:
                answer = self._run_gemini_loop(user_text)
                self.quota.record_llm_call("gemini")
                return BrainReply(text=answer, route="gemini")
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                gemini_err = f"Gemini HTTP {status}"
                if status in {429, 500, 502, 503, 504}:
                    log.warning("Gemini retornou HTTP %s — acionando fallback automático Groq.", status)
                else:
                    log.warning("Erro Gemini HTTP %s: %s", status, exc.response.text[:300])
            except Exception as exc:
                gemini_err = str(exc)
                log.warning("Falha na chamada Gemini (%s) — tentando fallback Groq.", exc)
        else:
            gemini_err = "GEMINI_API_KEY ausente"

        if self.config.groq_api_key:
            try:
                answer = self._run_groq_loop(user_text)
                self.quota.record_llm_call("groq_fallback")
                return BrainReply(text=answer, route="groq_fallback")
            except Exception as exc:
                log.error("Falha também no fallback Groq: %s", exc)
                return BrainReply(
                    text="Não consegui falar com o Gemini nem com o fallback Groq agora. Tente de novo ou use um comando local.",
                    route="error",
                )

        return BrainReply(
            text=f"Não consegui usar a IA na nuvem ({gemini_err}) e a GROQ_API_KEY não está configurada.",
            route="error",
        )

    def _run_gemini_loop(self, user_text: str) -> str:
        url = f"{_GEMINI_BASE_URL}/{self.config.gemini_model}:generateContent"
        headers = {
            "x-goog-api-key": self.config.gemini_api_key,
            "Content-Type": "application/json",
        }

        contents: list[dict[str, Any]] = []
        for msg in self._history:
            role = "user" if msg["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        contents.append({"role": "user", "parts": [{"text": user_text}]})

        for _step in range(4):
            payload = {
                "systemInstruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
                "contents": contents,
                "tools": [{"functionDeclarations": self._tool_decls}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 450},
            }
            resp = self._client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

            candidates = data.get("candidates") or []
            if not candidates:
                return "Não recebi resposta do modelo."

            model_content = candidates[0].get("content") or {}
            parts = model_content.get("parts") or []
            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]

            if not fn_calls:
                texts = [p.get("text", "") for p in parts if "text" in p]
                return " ".join(t.strip() for t in texts if t.strip()) or "Feito."

            contents.append({"role": "model", "parts": parts})
            response_parts = []
            for call in fn_calls:
                fname = str(call.get("name") or "")
                fargs = call.get("args") or {}
                result = self.toolkit.execute(fname, fargs)
                response_parts.append(
                    {
                        "functionResponse": {
                            "name": fname,
                            "response": result,
                        }
                    }
                )
            contents.append({"role": "user", "parts": response_parts})

        return "Concluí as ações solicitadas."

    def _run_groq_loop(self, user_text: str) -> str:
        headers = {
            "Authorization": f"Bearer {self.config.groq_api_key}",
            "Content-Type": "application/json",
        }
        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": d["name"],
                    "description": d["description"],
                    "parameters": d["parameters"],
                },
            }
            for d in self._tool_decls
        ]

        messages: list[dict[str, Any]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
        messages.extend(self._history)
        messages.append({"role": "user", "content": user_text})

        for _step in range(4):
            payload = {
                "model": self.config.groq_model,
                "messages": messages,
                "tools": openai_tools,
                "tool_choice": "auto",
                "temperature": 0.4,
                "max_tokens": 450,
            }
            resp = self._client.post(_GROQ_CHAT_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return str(msg.get("content") or "Feito.").strip()

            messages.append(msg)
            for tc in tool_calls:
                fn = tc.get("function") or {}
                fname = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    fargs = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    fargs = {}
                result = self.toolkit.execute(fname, fargs)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "name": fname,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

        return "Concluí as ações solicitadas."

    def close(self) -> None:
        self._client.close()
```

### `ze_assistant/config.py`

```python
"""Configuração e carregamento de variáveis de ambiente (.env) do assistente Zé."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from agent.config import BASE_DIR, DATA_DIR

ENV_PATH = BASE_DIR / ".env"
QUOTA_PATH = DATA_DIR / "ze_quota.json"

DEFAULT_WAKE_WORDS: tuple[str, ...] = (
    "ei zé",
    "ei ze",
    "oi zé",
    "oi ze",
    "fala zé",
    "fala ze",
    "e ai zé",
    "e aí zé",
    "hey zé",
    "hey ze",
    "zé",
    "ze",
)

# Pastas bloqueadas antes de qualquer envio de conteúdo do Obsidian para APIs externas
DEFAULT_SENSITIVE_OBSIDIAN_DIRS: frozenset[str] = frozenset(
    {
        ".obsidian",
        ".trash",
        ".git",
        "privado",
        "private",
        "senhas",
        "passwords",
        "password",
        "financeiro",
        "financas",
        "finanças",
        "banco",
        "bancos",
        "segredos",
        "secrets",
        "pessoal",
        "personal",
        "diario",
        "diário",
        "medico",
        "médico",
        "saude",
        "saúde",
        "chaves",
        "keys",
        "documentos-pessoais",
        "cpf",
        "backup",
        "backups",
    }
)


def _load_dotenv_file(path: Path) -> None:
    """Carrega .env usando python-dotenv ou parser nativo ultraleve como fallback."""
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=path, override=False)
        return
    except ImportError:
        pass

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class ZeConfig:
    gemini_api_key: str
    groq_api_key: str
    obsidian_vault_path: Path | None
    gemini_model: str
    groq_model: str
    groq_stt_model: str
    tts_voice: str
    tts_rate: str
    daily_llm_limit: int
    vad_rms_threshold: float
    sample_rate: int
    sensitive_obsidian_dirs: frozenset[str]
    quota_path: Path
    wake_words: tuple[str, ...] = DEFAULT_WAKE_WORDS


def load_ze_config(env_path: Path = ENV_PATH) -> ZeConfig:
    _load_dotenv_file(env_path)

    vault_raw = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()
    vault_path = Path(vault_raw).expanduser().resolve() if vault_raw else None

    extra_sensitive = os.getenv("ZE_SENSITIVE_OBSIDIAN_DIRS", "").strip()
    sensitive_dirs = set(DEFAULT_SENSITIVE_OBSIDIAN_DIRS)
    if extra_sensitive:
        for item in extra_sensitive.split(","):
            cleaned = item.strip().lower()
            if cleaned:
                sensitive_dirs.add(cleaned)

    def _int_env(name: str, default: int) -> int:
        try:
            return max(1, int(os.getenv(name, str(default)).strip()))
        except ValueError:
            return default

    def _float_env(name: str, default: float) -> float:
        try:
            return max(0.001, float(os.getenv(name, str(default)).strip()))
        except ValueError:
            return default

    return ZeConfig(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        obsidian_vault_path=vault_path,
        gemini_model=os.getenv("ZE_GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        groq_model=os.getenv("ZE_GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
        groq_stt_model=os.getenv("ZE_GROQ_STT_MODEL", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo",
        tts_voice=os.getenv("ZE_TTS_VOICE", "pt-BR-AntonioNeural").strip() or "pt-BR-AntonioNeural",
        tts_rate=os.getenv("ZE_TTS_RATE", "+5%").strip() or "+5%",
        daily_llm_limit=_int_env("ZE_DAILY_LLM_LIMIT", 120),
        vad_rms_threshold=_float_env("ZE_VAD_RMS_THRESHOLD", 0.015),
        sample_rate=_int_env("ZE_SAMPLE_RATE", 16000),
        sensitive_obsidian_dirs=frozenset(sensitive_dirs),
        quota_path=QUOTA_PATH,
    )
```

### `ze_assistant/main.py`

```python
"""Ponto de entrada do assistente de voz 'Zé' acoplado ao núcleo IA-HARD."""

from __future__ import annotations

import argparse
import logging
import threading

from agent.ai_engine import IAHardAgent

from .brain import ZeBrain
from .config import load_ze_config
from .tools import ZeToolkit
from .voice_io import VoiceIO


def _configure_logging(debug: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def run_ze(
    live: bool = False,
    text_mode: bool = False,
    ptt_mode: bool = False,
    tts_enabled: bool = True,
    start_agent_loop: bool = True,
) -> None:
    config = load_ze_config()
    agent = IAHardAgent(dry_run=not live, auto_mode=True)
    if start_agent_loop:
        agent.start_background_loop()

    voice = VoiceIO(config=config, tts_enabled=tts_enabled, text_mode=text_mode, ptt_mode=ptt_mode)
    toolkit = ZeToolkit(agent=agent, config=config, confirm_fn=voice.ask_voice_confirmation)
    brain = ZeBrain(config=config, toolkit=toolkit)
    stop_event = threading.Event()

    q = brain.quota.get_summary()
    mode_label = "TEXTO" if text_mode else ("PUSH-TO-TALK" if ptt_mode else "WAKE WORD ('Zé' / 'Ei Zé')")
    print("\n" + "=" * 72)
    print(f" IA-HARD + Assistente Zé  |  Entrada: {mode_label}")
    print(f" IA-HARD: {'ATIVO' if live else 'DRY-RUN (Seguro)'}  |  Cota IA hoje: {q['used']}/{q['limit']}")
    print(f" Gemini: {'OK' if config.gemini_api_key else 'NÃO CONFIGURADO'}  |  Groq: {'OK' if config.groq_api_key else 'NÃO CONFIGURADO'}")
    print(f" Obsidian Vault: {config.obsidian_vault_path or 'NÃO CONFIGURADO'}")
    print("=" * 72)

    if not text_mode and not config.groq_api_key:
        print("[AVISO] GROQ_API_KEY não configurada no .env — STT por voz requer Groq Whisper. Use --text ou configure .env.")

    voice.speak("Zé pronto e conectado ao IA-HARD. Pode chamar.")

    try:
        while not stop_event.is_set():
            command = voice.listen_for_wake_and_command(stop_event=stop_event)
            if command is None:
                break
            if not command.strip():
                continue

            reply = brain.process(command)
            if reply.text:
                print(f"[{reply.route}] ", end="")
                voice.speak(reply.text)
            if reply.should_exit:
                break
    except KeyboardInterrupt:
        print("\n[Zé] Interrompido pelo usuário.")
    finally:
        stop_event.set()
        voice.close()
        brain.close()
        if start_agent_loop:
            agent.stop_background_loop()
        print("[Zé] Encerrado.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Assistente de voz Zé acoplado ao IA-HARD")
    parser.add_argument("--live", action="store_true", help="Inicia o IA-HARD fora do modo Dry-Run")
    parser.add_argument("--text", action="store_true", help="Modo texto no terminal (sem microfone)")
    parser.add_argument("--ptt", action="store_true", help="Modo Push-to-Talk (aperte Enter para falar)")
    parser.add_argument("--no-tts", action="store_true", help="Desativa saída de voz (apenas texto)")
    parser.add_argument(
        "--no-agent-loop",
        action="store_true",
        help="Não inicia loop de telemetria em background (use se o agent.web_server já estiver rodando)",
    )
    parser.add_argument("--debug", action="store_true", help="Ativa logs detalhados")
    args = parser.parse_args()

    _configure_logging(debug=args.debug)
    run_ze(
        live=args.live,
        text_mode=args.text,
        ptt_mode=args.ptt,
        tts_enabled=not args.no_tts,
        start_agent_loop=not args.no_agent_loop,
    )


if __name__ == "__main__":
    main()
```

### `ze_assistant/tools.py`

```python
"""Ferramentas do assistente Zé acopladas ao IA-HARD, controle do Windows 11 e Obsidian Vault.

Regras de segurança aplicadas em todas as ferramentas:
- Núcleo IA-HARD preservado (usa IAHardAgent, SafetyGuardrails, AgentStorage e win32_native).
- Ações destrutivas exigem confirmação obrigatória por voz antes da execução.
- Conteúdo do Obsidian e de arquivos passa por filtro de pastas sensíveis e redação de segredos
  antes de qualquer retorno para APIs externas (Gemini / Groq).
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import subprocess
import unicodedata
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus

from agent.ai_engine import IAHardAgent
from agent.config import PROTECTED_PROCESSES
from agent.win32_native import is_admin, run_command, run_powershell

from .config import ZeConfig

log = logging.getLogger(__name__)

ConfirmationCallback = Callable[[str], tuple[bool, str]]

# Mapeamento de nomes falados comuns -> executável / comando no Windows 11
APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "brave": "brave",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "obsidian": "obsidian://open",
    "bloco de notas": "notepad.exe",
    "notepad": "notepad.exe",
    "calculadora": "calc.exe",
    "calc": "calc.exe",
    "explorador": "explorer.exe",
    "arquivos": "explorer.exe",
    "explorer": "explorer.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "cmd": "cmd.exe",
    "prompt": "cmd.exe",
    "gerenciador de tarefas": "taskmgr.exe",
    "configuracoes": "ms-settings:",
    "configurações": "ms-settings:",
    "spotify": "spotify",
    "discord": "discord",
    "whatsapp": "whatsapp:",
    "paint": "mspaint.exe",
    "word": "winword",
    "excel": "excel",
}

# Arquivos que nunca podem ser lidos e enviados para APIs externas
_SENSITIVE_FILE_NAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        "secure_vault.db",
        "vault.dpapi",
        "auth.json",
        "id_rsa",
        "id_ed25519",
    }
)
_SENSITIVE_FILE_EXTS = frozenset({".dpapi", ".key", ".pem", ".pfx", ".p12", ".jks", ".kdbx", ".encvault"})

# Padrões de dados sensíveis redigidos antes de enviar texto para Gemini / Groq
_SECRET_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----.*?-----END [A-Z ]+PRIVATE KEY-----", re.DOTALL), "[CHAVE_PRIVADA_REDIGIDA]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{30,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z\-_]{20,}|ghp_[0-9A-Za-z]{20,})\b"), "[API_KEY_REDIGIDA]"),
    (re.compile(r"(?i)\b(senha|password|passwd|token|secret|api_key|apikey|pin)\s*[:=]\s*[^\s,;]+"), r"\1: [REDIGIDO]"),
    (re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"), "[CPF_REDIGIDO]"),
    (re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"), "[CARTAO_REDIGIDO]"),
)

# Comandos catastróficos bloqueados permanentemente no PowerShell/CMD
_CATASTROPHIC_SHELL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(format|diskpart|bcdedit|cipher\s+/w|sdelete)\b"),
    re.compile(r"(?i)\b(remove-item|rm|del|rd|rmdir)\b.*(\b[a-z]:\\($|\s|windows|program files|users\b)|-recurse\s+-force\s+/)"),
    re.compile(r"(?i)\breg\s+delete\s+hk(lm|cr)\\(system|software|sam|security)\b"),
    re.compile(r"(?i)\b(stop-computer|restart-computer|shutdown\s+/[sr])\b"),
)

_PROTECTED_DIRS = ("c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata")


def _normalize_query(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


def sanitize_for_api(text: str) -> str:
    """Mascara chaves, senhas, CPFs e cartões antes de o conteúdo sair para APIs externas."""
    redacted = text
    for pattern, repl in _SECRET_REDACTION_PATTERNS:
        redacted = pattern.sub(repl, redacted)
    return redacted


def _enumerate_visible_windows() -> list[dict[str, Any]]:
    """Lista janelas visíveis usando apenas Win32 ctypes (zero dependências pesadas)."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    windows: list[dict[str, Any]] = []

    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _get_exe_name(pid: int) -> str:
        if pid <= 4:
            return "System"
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return f"pid_{pid}"
        try:
            size = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(512)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            return f"pid_{pid}"
        finally:
            kernel32.CloseHandle(handle)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(min(length + 1, 256))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value.strip()
        if not title:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "process": _get_exe_name(int(pid.value)),
                "title": title,
            }
        )
        return True

    user32.EnumWindows(enum_proc_t(_callback), 0)
    return windows


class ZeToolkit:
    """Conjunto de ferramentas executáveis pelo roteador local e por Function Calling."""

    def __init__(
        self,
        agent: IAHardAgent,
        config: ZeConfig,
        confirm_fn: ConfirmationCallback,
    ) -> None:
        self.agent = agent
        self.config = config
        self.confirm_fn = confirm_fn

    def _confirm_destructive(self, action_type: str, summary: str, cmd_preview: str = "") -> tuple[bool, str]:
        approved, heard = self.confirm_fn(summary)
        self.agent.storage.log_action(
            "voice_confirm",
            action_type,
            summary[:140],
            "approved" if approved else "rejected",
            f"Resposta por voz: {heard}",
            cmd_preview,
        )
        if not approved:
            return False, f"Ação cancelada por segurança ({heard})."
        return True, heard

    # ------------------------------------------------------------------
    # 1. Funções do núcleo IA-HARD
    # ------------------------------------------------------------------
    def get_system_status(self) -> dict[str, Any]:
        sample = self.agent.step(force_deep=False, force_health=False)
        st = self.agent.get_full_state()
        health = st.get("health") or {}
        return {
            "ok": True,
            "temp_c": sample.get("temp_c"),
            "cpu_pct": sample.get("cpu_pct"),
            "cpu_freq_mhz": sample.get("cpu_freq_mhz"),
            "gpu_pct": sample.get("gpu_pct"),
            "ram_used_pct": sample.get("ram_used_pct"),
            "ram_avail_mb": sample.get("ram_avail_mb"),
            "ram_total_mb": sample.get("ram_total_mb"),
            "disk_free_gb": sample.get("disk_free_gb"),
            "on_ac": sample.get("on_ac"),
            "battery_pct": sample.get("battery_pct"),
            "fg_process": sample.get("fg_process"),
            "active_profile": st["active_profile"]["id"],
            "active_profile_name": st["active_profile"]["name"],
            "auto_mode": st["auto_mode"],
            "dry_run": st["dry_run"],
            "failsafe_active": st["failsafe"]["active"],
            "is_admin": st["is_admin"],
            "health_score": health.get("overall_score"),
            "health_status": health.get("overall_status"),
        }

    def get_health_report(self) -> dict[str, Any]:
        self.agent.step(force_deep=True, force_health=True)
        h = self.agent.latest_health or {}
        alerts = [
            {"component": a.get("component"), "severity": a.get("severity"), "headline": a.get("headline")}
            for a in (h.get("replacement_alerts") or [])
        ]
        return {
            "ok": True,
            "overall_score": h.get("overall_score"),
            "overall_status": h.get("overall_status"),
            "alerts": alerts[:5],
            "villains_count": len(self.agent.latest_villains),
            "io_findings": self.agent.latest_io_findings[:3],
        }

    def liberar_ram(self) -> dict[str, Any]:
        fg_pid = int(self.agent.latest_sample.get("fg_pid") or 0)
        res = self.agent.perf.optimize_ram_now(fg_pid=fg_pid)
        self.agent.step(force_deep=False, force_health=False)
        return {
            "ok": bool(res.get("ok")),
            "freed_mb": res.get("freed_mb", 0.0),
            "trimmed_processes": res.get("trimmed_processes", 0),
            "ram_before_pct": (res.get("before") or {}).get("used_pct"),
            "ram_after_pct": (res.get("after") or {}).get("used_pct"),
            "avail_after_mb": (res.get("after") or {}).get("avail_mb"),
        }

    def esfriar_cpu(self, aggressive: bool = False) -> dict[str, Any]:
        """Esfria a CPU via IA-HARD + powercfg (Modo Frio / Silencioso ou resfriamento forte)."""
        res = self.agent.set_profile("quiet", manual=True)
        if aggressive:
            on_ac = bool(self.agent.latest_sample.get("on_ac", True))
            res["failsafe_power"] = self.agent.flow.apply_power_profile(
                self.agent.active_profile, on_ac=on_ac, failsafe=True, force=True
            )
            res["failsafe_fan"] = self.agent.flow.apply_lenovo_fan_curve(
                self.agent.active_profile, self.agent.latest_sample.get("temp_c"), failsafe=True
            )
        return {
            "ok": bool(res.get("ok")),
            "profile": "quiet",
            "aggressive": aggressive,
            "dry_run": self.agent.guardrails.dry_run,
            "is_admin": is_admin(),
            "temp_c": self.agent.latest_sample.get("temp_c"),
            "note": (
                "IA-HARD está em modo Simulação (Dry-Run); diga 'ativar modo real' para aplicar powercfg de fato."
                if self.agent.guardrails.dry_run and not aggressive
                else "Limites de CPU via powercfg e perfil frio aplicados."
            ),
        }

    def set_thermal_profile(self, profile_id: str) -> dict[str, Any]:
        pid = (profile_id or "").strip().lower()
        if pid == "auto":
            return self.agent.set_auto_mode(True)
        if pid not in {"quiet", "balanced", "performance"}:
            return {"ok": False, "error": "Perfil inválido. Use: quiet, balanced, performance ou auto."}
        res = self.agent.set_profile(pid, manual=True)
        return {
            "ok": bool(res.get("ok")),
            "profile": pid,
            "dry_run": self.agent.guardrails.dry_run,
            "auto_mode": self.agent.auto_mode,
        }

    def set_dry_run_mode(self, enabled: bool) -> dict[str, Any]:
        if not enabled:
            ok, msg = self._confirm_destructive(
                "disable_dry_run",
                "desativar o modo simulação do IA-HARD e aplicar alterações reais de energia e processos",
            )
            if not ok:
                return {"ok": False, "cancelled": True, "message": msg}
        return self.agent.set_dry_run(bool(enabled))

    def restore_factory_defaults(self) -> dict[str, Any]:
        ok, msg = self._confirm_destructive(
            "factory_reset",
            "restaurar o plano de energia powercfg e ventoinha para o padrão de fábrica",
            "powercfg /setactive <snapshot_original>",
        )
        if not ok:
            return {"ok": False, "cancelled": True, "message": msg}
        return self.agent.guardrails.restore_factory_defaults(execute=True)

    # ------------------------------------------------------------------
    # 2. Controle de Apps e Janelas (Windows 11)
    # ------------------------------------------------------------------
    def list_open_windows(self) -> dict[str, Any]:
        wins = _enumerate_visible_windows()
        compact = [{"pid": w["pid"], "process": w["process"], "title": w["title"][:80]} for w in wins[:25]]
        return {"ok": True, "count": len(wins), "windows": compact}
    def _find_windows_shortcut(self, query: str) -> Path | None:
        needle = _normalize_query(query)
        if not needle:
            return None

        search_dirs = [
            Path.home() / "Desktop",
            Path("<CAMINHO_DO_PROJETO>/Desktop"),
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path("C:/ProgramData/Microsoft/Windows/Start Menu/Programs"),
        ]
        exts = {".lnk", ".url", ".bat"}
        partial_match: Path | None = None

        for folder in search_dirs:
            if not folder.exists():
                continue
            try:
                for item in folder.rglob("*"):
                    if not item.is_file() or item.suffix.lower() not in exts:
                        continue
                    stem = _normalize_query(item.stem)
                    if stem == needle:
                        return item
                    if partial_match is None and needle in stem:
                        partial_match = item
            except OSError:
                continue
        return partial_match

    def run_shortcut(self, action: str, steps: int = 5) -> dict[str, Any]:
        """Executa atalhos de mídia e teclado nativos do Windows 11."""
        user32 = ctypes.windll.user32
        act = (action or "").strip().lower()

        def _tap(vk: int, repeat: int = 1) -> None:
            for _ in range(max(1, min(repeat, 15))):
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, 0x0002, 0)

        def _combo(mod_vk: int, key_vk: int) -> None:
            user32.keybd_event(mod_vk, 0, 0, 0)
            user32.keybd_event(key_vk, 0, 0, 0)
            user32.keybd_event(key_vk, 0, 0x0002, 0)
            user32.keybd_event(mod_vk, 0, 0x0002, 0)

        if act == "next":
            _tap(0xB0)
        elif act == "previous":
            _tap(0xB1)
        elif act == "play_pause":
            _tap(0xB3)
        elif act == "mute":
            _tap(0xAD)
        elif act == "vol_up":
            _tap(0xAF, steps)
        elif act == "vol_down":
            _tap(0xAE, steps)
        elif act == "show_desktop":
            _combo(0x5B, 0x44)  # Win + D
        elif act == "win_e":
            _combo(0x5B, 0x45)  # Win + E
        elif act == "alt_tab":
            _combo(0x12, 0x09)  # Alt + Tab
        elif act == "lock_pc":
            user32.LockWorkStation()
        else:
            return {"ok": False, "error": f"Atalho desconhecido: {action}"}

        self.agent.storage.log_action("voice_tool", "run_shortcut", f"Atalho: {act}", "applied", "")
        return {"ok": True, "action": act}

    def open_url(self, url_or_search: str) -> dict[str, Any]:
        """Abre uma URL no navegador padrão ou realiza uma busca no Google."""
        raw = (url_or_search or "").strip()
        if not raw:
            return {"ok": False, "error": "Informe uma URL ou termo para buscar."}

        if raw.lower().startswith(("http://", "https://")):
            target = raw
        elif " " not in raw and "." in raw and not raw.startswith("."):
            target = f"https://{raw}"
        else:
            target = f"https://www.google.com/search?q={quote_plus(raw)}"

        try:
            os.startfile(target)  # type: ignore[attr-defined]
            self.agent.storage.log_action("voice_tool", "open_url", f"Abrir URL: {raw[:100]}", "applied", target)
            return {"ok": True, "url": target, "query": raw}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui abrir '{target}': {exc}"}

    def open_path(self, query: str = "") -> dict[str, Any]:
        """Abre o Explorador de Arquivos ou localiza e abre qualquer pasta/arquivo do usuário."""
        raw = (query or "").strip()
        norm = _normalize_query(raw)

        if not norm or norm in {"arquivos", "explorador", "explorador de arquivos", "explorer", "meus arquivos"}:
            try:
                subprocess.Popen(["explorer.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.agent.storage.log_action("voice_tool", "open_path", "Abrir Explorador de Arquivos", "applied", "explorer.exe")
                return {"ok": True, "path": "explorer.exe", "query": raw}
            except OSError as exc:
                return {"ok": False, "error": f"Não consegui abrir o Explorador de Arquivos: {exc}"}

        # Caminho direto já existente
        direct = Path(raw).expanduser()
        if direct.exists():
            try:
                os.startfile(str(direct))  # type: ignore[attr-defined]
                self.agent.storage.log_action("voice_tool", "open_path", f"Abrir {raw}", "applied", str(direct))
                return {"ok": True, "path": str(direct), "is_dir": direct.is_dir(), "query": raw}
            except OSError as exc:
                return {"ok": False, "error": f"Não consegui abrir '{direct}': {exc}"}

        home = Path.home()
        folder_aliases: dict[str, Path] = {
            "desktop": home / "Desktop",
            "area de trabalho": home / "Desktop",
            "downloads": home / "Downloads",
            "download": home / "Downloads",
            "documents": home / "Documents",
            "documentos": home / "Documents",
            "pictures": home / "Pictures",
            "imagens": home / "Pictures",
            "fotos": home / "Pictures",
            "videos": home / "Videos",
            "music": home / "Music",
            "musicas": home / "Music",
            "musica": home / "Music",
            "home": home,
            "usuario": home,
        }
        alias_target = folder_aliases.get(norm)
        if alias_target and alias_target.exists():
            try:
                os.startfile(str(alias_target))  # type: ignore[attr-defined]
                self.agent.storage.log_action("voice_tool", "open_path", f"Abrir {raw}", "applied", str(alias_target))
                return {"ok": True, "path": str(alias_target), "is_dir": True, "query": raw}
            except OSError as exc:
                return {"ok": False, "error": f"Não consegui abrir '{alias_target}': {exc}"}

        ignored_dirs = {".git", ".venv", "node_modules", "appdata"}
        search_roots = [
            home / "Desktop",
            home / "Downloads",
            home / "Documents",
            home / "Pictures",
            home / "Videos",
            home / "Music",
            home,
        ]
        visited_dirs: set[str] = set()
        exact_dir: Path | None = None
        exact_file: Path | None = None
        partial_dir: Path | None = None
        partial_file: Path | None = None

        def _scan(folder: Path, depth: int) -> None:
            nonlocal exact_dir, exact_file, partial_dir, partial_file
            if depth > 3 or exact_dir is not None:
                return
            try:
                key_dir = str(folder.resolve()).lower()
            except OSError:
                key_dir = str(folder).lower()
            if key_dir in visited_dirs:
                return
            visited_dirs.add(key_dir)

            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError:
                return

            subdirs: list[Path] = []
            for entry in entries:
                name_low = entry.name.lower()
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir and name_low in ignored_dirs:
                    continue

                entry_path = Path(entry.path)
                name_norm = _normalize_query(entry.name)
                stem_norm = _normalize_query(entry_path.stem) if not is_dir else name_norm

                if name_norm == norm or stem_norm == norm:
                    if is_dir:
                        exact_dir = entry_path
                        return
                    if exact_file is None:
                        exact_file = entry_path
                elif norm in name_norm:
                    if is_dir and partial_dir is None:
                        partial_dir = entry_path
                    elif not is_dir and partial_file is None:
                        partial_file = entry_path

                if is_dir and depth < 3:
                    subdirs.append(entry_path)

            for sub in subdirs:
                _scan(sub, depth + 1)
                if exact_dir is not None:
                    return

        for root in search_roots:
            if root.exists():
                _scan(root, 1)
                if exact_dir is not None:
                    break

        match = exact_dir or exact_file or partial_dir or partial_file
        if match is None:
            return {"ok": False, "error": f"Não encontrei nenhuma pasta ou arquivo correspondente a '{raw}'."}

        try:
            os.startfile(str(match))  # type: ignore[attr-defined]
            self.agent.storage.log_action("voice_tool", "open_path", f"Abrir {raw}", "applied", str(match))
            return {"ok": True, "path": str(match), "is_dir": match.is_dir(), "query": raw}
        except OSError as exc:
            return {"ok": False, "error": f"Encontrei '{match}', mas não consegui abrir: {exc}"}

    def start_candivest(self) -> dict[str, Any]:
        """Inicia o servidor e abre o painel web do Candivest."""
        custom_dir = os.getenv("CANDIVEST_DIR", "").strip()
        candivest_dir = Path(custom_dir).expanduser() if custom_dir else (Path.home() / "Desktop" / "Candivest")
        ps1_path = candivest_dir / "abrir-candivest.ps1"
        cmd_path = candivest_dir / "Abrir Candivest.cmd"
        lnk_path = Path.home() / "Desktop" / "Abrir Candivest.lnk"

        try:
            if ps1_path.exists():
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-WindowStyle",
                        "Hidden",
                        "-File",
                        str(ps1_path),
                    ],
                    cwd=str(candivest_dir),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                target = str(ps1_path)
            elif cmd_path.exists():
                os.startfile(str(cmd_path))  # type: ignore[attr-defined]
                target = str(cmd_path)
            elif lnk_path.exists():
                os.startfile(str(lnk_path))  # type: ignore[attr-defined]
                target = str(lnk_path)
            else:
                return {
                    "ok": False,
                    "error": f"Não encontrei o inicializador do Candivest em '{candivest_dir}'.",
                }

            self.agent.storage.log_action(
                "voice_tool", "start_candivest", "Iniciar Candivest", "applied", f"Alvo: {target}"
            )
            return {"ok": True, "app": "Candivest", "target": target, "url": "http://localhost:8080"}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui iniciar o Candivest: {exc}"}

    def open_app(self, app_name: str) -> dict[str, Any]:
        raw = (app_name or "").strip()
        if not raw:
            return {"ok": False, "error": "Informe o nome do aplicativo ou caminho."}

        norm = _normalize_query(raw)
        if re.fullmatch(r"(?:abrir\s+)?(?:cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)", norm):
            return self.start_candivest()

        key = raw.lower()
        target = APP_ALIASES.get(key) or APP_ALIASES.get(norm) or raw

        try:
            if target.startswith(("http://", "https://", "obsidian://", "ms-settings:", "whatsapp:")):
                os.startfile(target)  # type: ignore[attr-defined]
            elif Path(target).exists():
                os.startfile(str(Path(target)))  # type: ignore[attr-defined]
            else:
                shortcut = self._find_windows_shortcut(raw)
                if shortcut is not None:
                    target = str(shortcut)
                    os.startfile(target)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(
                        ["cmd", "/c", "start", "", target],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            self.agent.storage.log_action("voice_tool", "open_app", f"Abrir {raw}", "applied", f"Alvo: {target}")
            return {"ok": True, "app": raw, "target": target}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui abrir '{raw}': {exc}"}
            
    def focus_window(self, query: str) -> dict[str, Any]:
        q = (query or "").strip().lower()
        if not q:
            return {"ok": False, "error": "Informe o nome da janela ou aplicativo para focar."}

        wins = _enumerate_visible_windows()
        match = next(
            (w for w in wins if q in w["title"].lower() or q in w["process"].lower()),
            None,
        )
        if not match:
            return {"ok": False, "error": f"Nenhuma janela aberta encontrada para '{query}'."}

        user32 = ctypes.windll.user32
        hwnd = match["hwnd"]
        # SW_RESTORE = 9
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        return {"ok": True, "focused_title": match["title"], "process": match["process"], "pid": match["pid"]}

    def close_app(self, target: str, force: bool = False) -> dict[str, Any]:
        q = (target or "").strip()
        if not q:
            return {"ok": False, "error": "Informe o aplicativo ou janela a fechar."}

        q_low = q.lower()
        alias_exe = APP_ALIASES.get(q_low, q_low)
        exe_candidate = alias_exe if alias_exe.endswith(".exe") else f"{alias_exe}.exe"

        if q_low in PROTECTED_PROCESSES or exe_candidate in PROTECTED_PROCESSES:
            return {"ok": False, "error": f"Bloqueado por segurança: '{q}' é um processo protegido do Windows."}

        # Procura processo correspondente nas janelas abertas
        wins = _enumerate_visible_windows()
        matched_procs = sorted(
            {
                w["process"]
                for w in wins
                if q_low in w["process"].lower() or q_low in w["title"].lower() or exe_candidate == w["process"].lower()
            }
        )
        image_name = matched_procs[0] if matched_procs else exe_candidate
        if image_name.lower() in PROTECTED_PROCESSES:
            return {"ok": False, "error": f"Bloqueado por segurança: '{image_name}' é um processo protegido."}

        cmd = ["taskkill", "/IM", image_name]
        if force:
            cmd.append("/F")

        approved, msg = self._confirm_destructive(
            "close_app",
            f"fechar o aplicativo {image_name}" + (" de forma forçada" if force else ""),
            " ".join(cmd),
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        ok, out, err = run_command(cmd, timeout=10)
        return {"ok": ok, "target": image_name, "output": out or err}

    # ------------------------------------------------------------------
    # 3. Arquivos locais (com travas de segurança)
    # ------------------------------------------------------------------
    def _is_sensitive_file(self, path: Path) -> bool:
        low_name = path.name.lower()
        if low_name in _SENSITIVE_FILE_NAMES or path.suffix.lower() in _SENSITIVE_FILE_EXTS:
            return True
        lowered_parts = {p.lower() for p in path.parts}
        return bool(lowered_parts & self.config.sensitive_obsidian_dirs)

    def _resolve_user_path(self, raw_path: str) -> Path:
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            p = Path.home() / "Desktop" / p
        return p.resolve()

    def list_files(self, path: str = "", pattern: str = "*") -> dict[str, Any]:
        target = self._resolve_user_path(path) if path else (Path.home() / "Desktop")
        if not target.exists() or not target.is_dir():
            return {"ok": False, "error": f"Pasta não encontrada: {target}"}

        entries = []
        for item in sorted(target.glob(pattern or "*"))[:40]:
            if item.name.lower() in self.config.sensitive_obsidian_dirs:
                continue
            entries.append({"name": item.name, "is_dir": item.is_dir()})
        return {"ok": True, "directory": str(target), "count": len(entries), "items": entries}

    def read_text_file(self, path: str, max_chars: int = 3000) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"Arquivo não encontrado: {target}"}
        if self._is_sensitive_file(target):
            return {"ok": False, "error": "Leitura bloqueada: arquivo ou pasta sensível protegida antes da API."}

        text = target.read_text(encoding="utf-8", errors="replace")[: max(200, min(max_chars, 6000))]
        return {"ok": True, "path": str(target), "content": sanitize_for_api(text)}

    def write_text_file(self, path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        low_str = str(target).lower()
        if any(low_str.startswith(d) for d in _PROTECTED_DIRS):
            return {"ok": False, "error": "Bloqueado: não é permitido gravar em diretórios do sistema."}
        if self._is_sensitive_file(target):
            return {"ok": False, "error": "Bloqueado: arquivo sensível protegido."}

        if target.exists():
            if not overwrite:
                return {"ok": False, "error": f"O arquivo '{target.name}' já existe. Use overwrite=true para substituir."}
            approved, msg = self._confirm_destructive(
                "overwrite_file",
                f"sobrescrever o arquivo {target.name}",
                f"write {target}",
            )
            if not approved:
                return {"ok": False, "cancelled": True, "message": msg}

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self.agent.storage.log_action("voice_tool", "write_file", f"Gravar {target.name}", "applied", str(target))
        return {"ok": True, "path": str(target), "bytes": len(content.encode("utf-8"))}

    def delete_file(self, path: str) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        low_str = str(target).lower()
        if any(low_str.startswith(d) for d in _PROTECTED_DIRS):
            return {"ok": False, "error": "Bloqueado: diretórios do sistema são protegidos."}
        if not target.exists():
            return {"ok": False, "error": f"Arquivo não encontrado: {target}"}
        if target.is_dir():
            return {"ok": False, "error": "Por segurança, exclusão recursiva de pastas não é permitida por voz."}

        approved, msg = self._confirm_destructive(
            "delete_file",
            f"apagar permanentemente o arquivo {target.name}",
            f"del {target}",
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        target.unlink()
        return {"ok": True, "deleted": str(target)}

    # ------------------------------------------------------------------
    # 4. PowerShell / CMD sob demanda (sempre com confirmação por voz)
    # ------------------------------------------------------------------
    def run_shell_command(self, command: str, shell: str = "powershell") -> dict[str, Any]:
        cmd_text = (command or "").strip()
        if not cmd_text:
            return {"ok": False, "error": "Comando vazio."}

        for pattern in _CATASTROPHIC_SHELL_PATTERNS:
            if pattern.search(cmd_text):
                return {"ok": False, "error": "Comando bloqueado pela trava de segurança contra ações catastróficas."}

        shell_norm = "cmd" if (shell or "").strip().lower() == "cmd" else "powershell"
        approved, msg = self._confirm_destructive(
            "run_shell_command",
            f"executar no {shell_norm}: {cmd_text[:120]}",
            f"{shell_norm}: {cmd_text}",
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        if shell_norm == "cmd":
            ok, out, err = run_command(["cmd", "/c", cmd_text], timeout=15)
        else:
            ok, out, err = run_powershell(cmd_text, timeout=15)

        output = sanitize_for_api((out or err or "Sem saída.")[:2500])
        return {"ok": ok, "shell": shell_norm, "output": output}

    # ------------------------------------------------------------------
    # 5. Obsidian Vault (.md) com filtro estrito de pastas sensíveis
    # ------------------------------------------------------------------
    def _resolve_obsidian_note(self, relpath: str) -> tuple[Path | None, str]:
        vault = self.config.obsidian_vault_path
        if vault is None or not vault.exists():
            return None, "OBSIDIAN_VAULT_PATH não configurado ou pasta inexistente no .env."

        cleaned = (relpath or "").strip().lstrip("/\\")
        if not cleaned:
            return None, "Informe o nome ou caminho relativo da nota .md."
        if not cleaned.lower().endswith(".md"):
            cleaned += ".md"

        candidate = (vault / cleaned).resolve()
        try:
            rel = candidate.relative_to(vault)
        except ValueError:
            return None, "Caminho inválido: tentativa de sair da pasta OBSIDIAN_VAULT_PATH."

        if any(part.lower() in self.config.sensitive_obsidian_dirs for part in rel.parts):
            return None, f"Bloqueado por privacidade: a nota '{rel.as_posix()}' está em pasta sensível."

        return candidate, ""

    def _is_sensitive_relpath(self, rel: Path) -> bool:
        return any(part.lower() in self.config.sensitive_obsidian_dirs for part in rel.parts)

    def obsidian_list_notes(self, subfolder: str = "", query: str = "") -> dict[str, Any]:
        vault = self.config.obsidian_vault_path
        if vault is None or not vault.exists():
            return {"ok": False, "error": "OBSIDIAN_VAULT_PATH não configurado ou pasta inexistente."}

        base = (vault / subfolder.strip().lstrip("/\\")).resolve() if subfolder else vault
        try:
            rel_base = base.relative_to(vault)
        except ValueError:
            return {"ok": False, "error": "Subpasta fora do Obsidian Vault."}
        if self._is_sensitive_relpath(rel_base):
            return {"ok": False, "error": "Pasta bloqueada pelo filtro de privacidade do Obsidian."}
        if not base.exists():
            return {"ok": False, "error": f"Subpasta não encontrada: {subfolder}"}

        q = (query or "").strip().lower()
        notes: list[str] = []
        for md in sorted(base.rglob("*.md")):
            rel = md.relative_to(vault)
            if self._is_sensitive_relpath(rel):
                continue
            rel_str = rel.as_posix()
            if q and q not in rel_str.lower():
                continue
            notes.append(rel_str)
            if len(notes) >= 40:
                break
        return {"ok": True, "vault": str(vault), "count": len(notes), "notes": notes}

    def obsidian_read_note(self, note: str, max_chars: int = 3500) -> dict[str, Any]:
        target, err = self._resolve_obsidian_note(note)
        if err or target is None:
            return {"ok": False, "error": err}

        if not target.exists():
            # Busca pelo nome do arquivo no vault ignorando pastas sensíveis
            vault = self.config.obsidian_vault_path
            assert vault is not None
            needle = target.name.lower()
            found = next(
                (
                    p
                    for p in vault.rglob("*.md")
                    if p.name.lower() == needle and not self._is_sensitive_relpath(p.relative_to(vault))
                ),
                None,
            )
            if not found:
                return {"ok": False, "error": f"Nota '{note}' não encontrada no Obsidian."}
            target = found

        raw = target.read_text(encoding="utf-8", errors="replace")[: max(200, min(max_chars, 6000))]
        # Filtra dados sensíveis antes de retornar o texto para a API do Gemini/Groq
        safe_content = sanitize_for_api(raw)
        rel = target.relative_to(self.config.obsidian_vault_path)  # type: ignore[arg-type]
        return {"ok": True, "note": rel.as_posix(), "content": safe_content}

    def obsidian_write_note(self, note: str, content: str, mode: str = "append") -> dict[str, Any]:
        target, err = self._resolve_obsidian_note(note)
        if err or target is None:
            return {"ok": False, "error": err}

        mode_norm = (mode or "append").strip().lower()
        if mode_norm not in {"append", "create", "overwrite"}:
            return {"ok": False, "error": "Modo inválido. Use: append, create ou overwrite."}

        if mode_norm == "create" and target.exists():
            return {"ok": False, "error": f"A nota '{target.name}' já existe. Use mode='append' ou 'overwrite'."}

        if mode_norm == "overwrite" and target.exists():
            approved, msg = self._confirm_destructive(
                "obsidian_overwrite",
                f"sobrescrever toda a nota {target.name} no Obsidian",
                f"overwrite {target}",
            )
            if not approved:
                return {"ok": False, "cancelled": True, "message": msg}

        target.parent.mkdir(parents=True, exist_ok=True)
        if mode_norm == "append" and target.exists():
            with target.open("a", encoding="utf-8") as fh:
                fh.write("\n" + content.strip() + "\n")
        else:
            target.write_text(content, encoding="utf-8")

        rel = target.relative_to(self.config.obsidian_vault_path)  # type: ignore[arg-type]
        self.agent.storage.log_action("voice_tool", "obsidian_write", f"Obsidian ({mode_norm}): {rel.as_posix()}", "applied", "")
        return {"ok": True, "note": rel.as_posix(), "mode": mode_norm}

    # ------------------------------------------------------------------
    # Dispatcher & Declarações JSON Schema (Gemini + Groq Function Calling)
    # ------------------------------------------------------------------
    def execute(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        params = args or {}
        dispatch: dict[str, Callable[..., dict[str, Any]]] = {
            "get_system_status": lambda: self.get_system_status(),
            "get_health_report": lambda: self.get_health_report(),
            "liberar_ram": lambda: self.liberar_ram(),
            "esfriar_cpu": lambda: self.esfriar_cpu(aggressive=bool(params.get("aggressive", False))),
            "set_thermal_profile": lambda: self.set_thermal_profile(str(params.get("profile_id", ""))),
            "set_dry_run_mode": lambda: self.set_dry_run_mode(bool(params.get("enabled", True))),
            "restore_factory_defaults": lambda: self.restore_factory_defaults(),
            "list_open_windows": lambda: self.list_open_windows(),
            "open_app": lambda: self.open_app(str(params.get("app_name", ""))),
            "start_candivest": lambda: self.start_candivest(),
            "open_path": lambda: self.open_path(str(params.get("query", ""))),
            "open_url": lambda: self.open_url(str(params.get("url_or_search", ""))),
            "run_shortcut": lambda: self.run_shortcut(str(params.get("action", "")), int(params.get("steps", 5))),
            "focus_window": lambda: self.focus_window(str(params.get("query", ""))),
            "close_app": lambda: self.close_app(str(params.get("target", "")), force=bool(params.get("force", False))),
            "list_files": lambda: self.list_files(str(params.get("path", "")), str(params.get("pattern", "*"))),
            "read_text_file": lambda: self.read_text_file(str(params.get("path", "")), int(params.get("max_chars", 3000))),
            "write_text_file": lambda: self.write_text_file(
                str(params.get("path", "")), str(params.get("content", "")), overwrite=bool(params.get("overwrite", False))
            ),
            "delete_file": lambda: self.delete_file(str(params.get("path", ""))),
            "run_shell_command": lambda: self.run_shell_command(
                str(params.get("command", "")), str(params.get("shell", "powershell"))
            ),
            "obsidian_list_notes": lambda: self.obsidian_list_notes(
                str(params.get("subfolder", "")), str(params.get("query", ""))
            ),
            "obsidian_read_note": lambda: self.obsidian_read_note(str(params.get("note", ""))),
            "obsidian_write_note": lambda: self.obsidian_write_note(
                str(params.get("note", "")), str(params.get("content", "")), str(params.get("mode", "append"))
            ),
        }
        fn = dispatch.get(name)
        if fn is None:
            return {"ok": False, "error": f"Ferramenta desconhecida: {name}"}
        try:
            return fn()
        except Exception as exc:
            log.exception("Erro ao executar ferramenta '%s'", name)
            return {"ok": False, "error": f"Erro em {name}: {exc}"}

    @staticmethod
    def get_tool_declarations() -> list[dict[str, Any]]:
        """Declarações de Function Calling compatíveis com Gemini API e adaptáveis para Groq/OpenAI."""
        return [
            {
                "name": "get_system_status",
                "description": "Obtém telemetria atual do IA-HARD: temperatura da CPU, uso de CPU, RAM livre/usada, GPU, bateria, perfil térmico e app em foco.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_health_report",
                "description": "Obtém o score de saúde do hardware e alertas de desgaste/upgrade do IA-HARD.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "liberar_ram",
                "description": "Libera memória RAM de forma segura (EmptyWorkingSet) sem fechar aplicativos abertos.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "esfriar_cpu",
                "description": "Esfria a CPU reduzindo teto de clock e Turbo Boost via powercfg e perfil silencioso do IA-HARD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "aggressive": {
                            "type": "boolean",
                            "description": "Se true, força teto térmico de emergência (70% AC / 60% bateria e ventoinha máxima).",
                        }
                    },
                },
            },
            {
                "name": "set_thermal_profile",
                "description": "Altera o perfil térmico do IA-HARD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "profile_id": {
                            "type": "string",
                            "enum": ["quiet", "balanced", "performance", "auto"],
                            "description": "Perfil desejado: quiet, balanced, performance ou auto.",
                        }
                    },
                    "required": ["profile_id"],
                },
            },
            {
                "name": "set_dry_run_mode",
                "description": "Ativa ou desativa o modo simulação (Dry-Run) do IA-HARD. Desativar exige confirmação por voz.",
                "parameters": {
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean"}},
                    "required": ["enabled"],
                },
            },
            {
                "name": "restore_factory_defaults",
                "description": "Restaura powercfg e ventoinha para o padrão de fábrica salvo no cofre do IA-HARD (exige confirmação por voz).",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "list_open_windows",
                "description": "Lista as janelas e aplicativos atualmente abertos no Windows.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "open_app",
                "description": "Abre um programa ou aplicativo instalado no Windows (ex: chrome, vscode, obsidian, spotify, discord, calculadora, bloco de notas).",
                "parameters": {
                    "type": "object",
                    "properties": {"app_name": {"type": "string", "description": "Nome do aplicativo ou executável."}},
                    "required": ["app_name"],
                },
            },
            {
                "name": "start_candivest",
                "description": "Inicia o aplicativo Candivest (Candinvest): sobe o servidor local se ainda não estiver rodando e abre o painel no navegador.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "open_path",
                "description": "Abre o Explorador de Arquivos (quando query for vazio, 'arquivos' ou 'explorador') ou localiza e abre qualquer pasta ou arquivo nas pastas do usuário (Desktop, Downloads, Documents, Pictures, Videos, Music, Home).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Nome da pasta, arquivo, caminho ou vazio/'explorador' para abrir o Explorador de Arquivos.",
                        }
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "open_url",
                "description": "Abre qualquer URL http:// ou https:// diretamente no navegador padrão, ou faz uma busca no Google quando recebe texto comum.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url_or_search": {
                            "type": "string",
                            "description": "URL completa (ex: https://youtube.com) ou termo de pesquisa.",
                        }
                    },
                    "required": ["url_or_search"],
                },
            },
            {
                "name": "run_shortcut",
                "description": "Executa atalhos de mídia e teclado no Windows (trocar música, pausar, volume, mudo, mostrar área de trabalho, abrir Explorador com Win+E, alternar janela ou bloquear tela).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["next", "previous", "play_pause", "mute", "vol_up", "vol_down", "show_desktop", "win_e", "alt_tab", "lock_pc"],
                            "description": "Atalho desejado.",
                        },
                        "steps": {
                            "type": "integer",
                            "description": "Quantidade de passos para vol_up ou vol_down (padrão: 5, cerca de 10%).",
                        },
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "focus_window",
                "description": "Traz uma janela aberta para o primeiro plano buscando pelo título ou nome do processo.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "Parte do título ou nome do app."}},
                    "required": ["query"],
                },
            },
            {
                "name": "close_app",
                "description": "Fecha um aplicativo/processo aberto (exige confirmação obrigatória por voz).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Nome do aplicativo ou processo."},
                        "force": {"type": "boolean", "description": "Se true, encerra forçadamente (/F)."},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "list_files",
                "description": "Lista arquivos e pastas em um diretório (padrão: Desktop).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Caminho da pasta (vazio = Desktop)."},
                        "pattern": {"type": "string", "description": "Filtro glob, ex: *.txt ou *."},
                    },
                },
            },
            {
                "name": "read_text_file",
                "description": "Lê conteúdo de um arquivo de texto comum (arquivos sensíveis são bloqueados).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "Caminho do arquivo."}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_text_file",
                "description": "Cria ou sobrescreve um arquivo de texto. Sobrescrever exige confirmação por voz.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "delete_file",
                "description": "Apaga um arquivo (exige confirmação obrigatória por voz).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "run_shell_command",
                "description": "Executa comando PowerShell ou CMD sob demanda (exige confirmação obrigatória por voz).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Comando a executar."},
                        "shell": {"type": "string", "enum": ["powershell", "cmd"]},
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "obsidian_list_notes",
                "description": "Lista notas .md no Obsidian Vault (pastas sensíveis são ocultadas automaticamente).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "subfolder": {"type": "string", "description": "Subpasta opcional dentro do vault."},
                        "query": {"type": "string", "description": "Termo de filtro no nome da nota."},
                    },
                },
            },
            {
                "name": "obsidian_read_note",
                "description": "Lê uma nota .md do Obsidian Vault com filtro de privacidade.",
                "parameters": {
                    "type": "object",
                    "properties": {"note": {"type": "string", "description": "Nome ou caminho relativo da nota .md."}},
                    "required": ["note"],
                },
            },
            {
                "name": "obsidian_write_note",
                "description": "Cria, adiciona texto (append) ou sobrescreve uma nota .md no Obsidian Vault.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "note": {"type": "string", "description": "Nome ou caminho relativo da nota .md."},
                        "content": {"type": "string", "description": "Conteúdo Markdown a gravar."},
                        "mode": {"type": "string", "enum": ["append", "create", "overwrite"]},
                    },
                    "required": ["note", "content"],
                },
            },
        ]
```

### `ze_assistant/voice_io.py`

```python
"""Entrada e saída de voz ultraleve para Windows 11 (alvo 8 GB RAM).

- Captura via sounddevice (sem PyAudio) com VAD local por energia RMS.
- Wake word "Zé" / "Ei Zé" usando VAD local + transcrição ultrarrápida Groq Whisper.
- STT via Groq Whisper API (em memória, sem gravar WAV em disco).
- TTS via edge-tts em streaming (decodificação progressiva por sentença com miniaudio + sounddevice,
  com fallback nativo Win32 winmm.dll se miniaudio não estiver instalado).
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import logging
import os
import queue
import re
import tempfile
import threading
import time
import unicodedata
import wave
from collections import deque
from typing import Callable

import httpx
import numpy as np

from .config import ZeConfig

log = logging.getLogger(__name__)

_GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_STT_PROMPT_HINT = (
    "Ei Zé, Zé, IA-HARD, Candivest, Candinvest, iniciar Candivest, liberar RAM, esfriar CPU, status, Obsidian, abrir, fechar, "
    "confirmar, cancelar, troca a música, próxima música, pula essa, música anterior, "
    "pausa a música, continua a música, aumenta o volume, abaixa o volume, mutar, mudo, "
    "minimiza tudo, troca de janela, bloqueia a tela, Chrome, Spotify, YouTube."
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def extract_wake_command(transcript: str, wake_words: tuple[str, ...]) -> tuple[bool, str]:
    """Detecta 'Zé' / 'Ei Zé' no início ou início próximo da fala e devolve (ativou, comando_restante)."""
    raw = (transcript or "").strip()
    if not raw:
        return False, ""

    norm = _strip_accents(raw).lower()
    # Ordena das expressões mais longas para as mais curtas para consumir "ei ze" antes de "ze"
    ordered = sorted({_strip_accents(w).lower() for w in wake_words}, key=len, reverse=True)

    for wake in ordered:
        pattern = rf"^(?:[,\s.!?;:-]*)(?:{re.escape(wake)})(?:\b|[,\s.!?;:-]+)"
        match = re.match(pattern, norm)
        if match:
            remainder = raw[match.end() :].lstrip(" ,.!?;:-")
            return True, remainder

    # Também aceita "ei zé" no meio de frase curta (ex: "ô ei zé libera a ram")
    for wake in ("ei ze", "oi ze", "fala ze", "hey ze"):
        idx = norm.find(wake)
        if 0 <= idx <= 12:
            remainder = raw[idx + len(wake) :].lstrip(" ,.!?;:-")
            return True, remainder

    return False, ""


def _pcm16_to_wav_bytes(samples: np.ndarray, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.astype(np.int16).tobytes())
    return buf.getvalue()


def _clean_text_for_tts(text: str) -> str:
    cleaned = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"#+\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class GroqWhisperSTT:
    """Cliente HTTP leve para transcrição de áudio via Groq Whisper API."""

    def __init__(self, api_key: str, model: str = "whisper-large-v3-turbo", timeout: float = 15.0) -> None:
        self.api_key = api_key
        self.model = model
        self._client = httpx.Client(timeout=timeout)

    def transcribe_wav(self, wav_bytes: bytes, language: str = "pt") -> str:
        if not self.api_key:
            raise RuntimeError("GROQ_API_KEY não configurada no arquivo .env.")
        if not wav_bytes:
            return ""

        headers = {"Authorization": f"Bearer {self.api_key}"}
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        data = {
            "model": self.model,
            "language": language,
            "response_format": "json",
            "temperature": "0",
            "prompt": _STT_PROMPT_HINT,
        }
        resp = self._client.post(_GROQ_STT_URL, headers=headers, files=files, data=data)
        resp.raise_for_status()
        payload = resp.json()
        return str(payload.get("text") or "").strip()

    def close(self) -> None:
        self._client.close()


class EdgeTTSStreamer:
    """TTS em streaming via edge-tts com reprodução de baixa latência e baixo uso de RAM."""

    def __init__(self, voice: str = "pt-BR-AntonioNeural", rate: str = "+5%", enabled: bool = True) -> None:
        self.voice = voice
        self.rate = rate
        self.enabled = enabled
        self._stop_flag = threading.Event()
        self._speak_lock = threading.Lock()

    def stop(self) -> None:
        self._stop_flag.set()

    def play_chime(self, freq_hz: float = 660.0, duration_sec: float = 0.09) -> None:
        """Bip curto sintetizado em memória para feedback instantâneo de escuta/confirmação."""
        if not self.enabled:
            return
        try:
            import sounddevice as sd

            sr = 24000
            t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False)
            fade = np.linspace(1.0, 0.0, len(t))
            tone = (0.14 * np.sin(2.0 * np.pi * freq_hz * t) * fade).astype(np.float32)
            sd.play(tone, samplerate=sr, blocking=True)
        except Exception:
            pass

    def speak(self, text: str) -> None:
        """Sintetiza e reproduz o texto em streaming por sentença (menor latência inicial)."""
        clean = _clean_text_for_tts(text)
        if not clean:
            return
        if not self.enabled:
            print(f"[Zé]: {clean}")
            return

        with self._speak_lock:
            self._stop_flag.clear()
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(clean) if s.strip()]
            if not sentences:
                return
            try:
                asyncio.run(self._speak_sentences_async(sentences))
            except RuntimeError:
                # Fallback se já houver event loop ativo na thread
                loop = asyncio.new_event_loop()
                try:
                    loop.run_until_complete(self._speak_sentences_async(sentences))
                finally:
                    loop.close()
            except Exception as exc:
                log.warning("Falha no TTS streaming: %s", exc)
                print(f"[Zé]: {clean}")

    async def _speak_sentences_async(self, sentences: list[str]) -> None:
        import edge_tts

        audio_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=3)
        player_thread = threading.Thread(
            target=self._playback_worker,
            args=(audio_queue,),
            name="ZeTTSPlayer",
            daemon=True,
        )
        player_thread.start()

        try:
            for sentence in sentences:
                if self._stop_flag.is_set():
                    break
                buf = bytearray()
                communicate = edge_tts.Communicate(sentence, voice=self.voice, rate=self.rate)
                async for chunk in communicate.stream():
                    if self._stop_flag.is_set():
                        break
                    if chunk.get("type") == "audio":
                        buf.extend(chunk["data"])
                if buf and not self._stop_flag.is_set():
                    audio_queue.put(bytes(buf))
        finally:
            audio_queue.put(None)
            player_thread.join(timeout=60.0)

    def _playback_worker(self, audio_queue: queue.Queue[bytes | None]) -> None:
        while True:
            mp3_bytes = audio_queue.get()
            if mp3_bytes is None:
                break
            if self._stop_flag.is_set():
                continue
            self._play_mp3_bytes(mp3_bytes)

    def _play_mp3_bytes(self, mp3_bytes: bytes) -> None:
        # Caminho 1 (preferencial): decodificação em memória via miniaudio + sounddevice
        try:
            import miniaudio
            import sounddevice as sd

            decoded = miniaudio.decode(
                mp3_bytes,
                output_format=miniaudio.SampleFormat.SIGNED16,
                nchannels=1,
                sample_rate=24000,
            )
            pcm = np.frombuffer(decoded.samples, dtype=np.int16)
            chunk_size = 4800  # ~200 ms por bloco para permitir interrupção imediata
            with sd.OutputStream(samplerate=24000, channels=1, dtype="int16") as stream:
                for i in range(0, len(pcm), chunk_size):
                    if self._stop_flag.is_set():
                        break
                    stream.write(pcm[i : i + chunk_size])
            return
        except ImportError:
            pass
        except Exception as exc:
            log.debug("Fallback de reprodução MP3 (miniaudio falhou: %s)", exc)

        # Caminho 2 (fallback zero-dependência no Windows): Win32 winmm.dll MCI
        self._play_mp3_winmm(mp3_bytes)

    def _play_mp3_winmm(self, mp3_bytes: bytes) -> None:
        winmm = ctypes.windll.winmm
        alias = f"ze_tts_{int(time.monotonic() * 1000) % 100000}"
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp.write(mp3_bytes)
                tmp_path = tmp.name
            winmm.mciSendStringW(f'open "{tmp_path}" type mpegvideo alias {alias}', None, 0, None)
            winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
        finally:
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


class SoundDeviceListener:
    """Captura de microfone via sounddevice (sem PyAudio) com VAD por energia RMS."""

    def __init__(self, config: ZeConfig) -> None:
        self.sample_rate = config.sample_rate
        self.rms_threshold = config.vad_rms_threshold
        self.block_ms = 50
        self.block_frames = int(self.sample_rate * self.block_ms / 1000)

    def record_utterance(
        self,
        max_duration_sec: float = 9.0,
        silence_duration_sec: float = 0.9,
        wait_for_speech_timeout_sec: float | None = None,
        stop_event: threading.Event | None = None,
    ) -> bytes | None:
        """Aguarda início da fala (VAD RMS) e grava até silêncio ou limite de tempo. Retorna WAV em memória."""
        import sounddevice as sd

        pre_roll_blocks = max(1, int(0.35 / (self.block_ms / 1000.0)))
        silence_blocks_needed = max(1, int(silence_duration_sec / (self.block_ms / 1000.0)))
        max_speech_blocks = max(1, int(max_duration_sec / (self.block_ms / 1000.0)))

        pre_roll: deque[np.ndarray] = deque(maxlen=pre_roll_blocks)
        captured: list[np.ndarray] = []
        audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=64)

        def _callback(indata: np.ndarray, frames: int, time_info: object, status: object) -> None:
            if status:
                log.debug("sounddevice status: %s", status)
            try:
                audio_q.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        speaking = False
        silent_blocks = 0
        speech_blocks = 0
        started_waiting = time.monotonic()

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.block_frames,
            callback=_callback,
        ):
            while True:
                if stop_event and stop_event.is_set():
                    return None
                if (
                    not speaking
                    and wait_for_speech_timeout_sec is not None
                    and (time.monotonic() - started_waiting) >= wait_for_speech_timeout_sec
                ):
                    return None

                try:
                    block = audio_q.get(timeout=0.15)
                except queue.Empty:
                    continue

                rms = float(np.sqrt(np.mean((block.astype(np.float32) / 32768.0) ** 2)))

                if not speaking:
                    pre_roll.append(block)
                    if rms >= self.rms_threshold:
                        speaking = True
                        captured.extend(pre_roll)
                        speech_blocks = 1
                        silent_blocks = 0
                else:
                    captured.append(block)
                    speech_blocks += 1
                    if rms < self.rms_threshold * 0.75:
                        silent_blocks += 1
                    else:
                        silent_blocks = 0

                    if silent_blocks >= silence_blocks_needed or speech_blocks >= max_speech_blocks:
                        break

        # Descarta ruídos muito curtos (<0.25s de fala útil)
        if speech_blocks < 5 or not captured:
            return None

        pcm = np.concatenate(captured)
        return _pcm16_to_wav_bytes(pcm, self.sample_rate)


class VoiceIO:
    """Fachada unificada de entrada/saída de voz (Wake Word + STT + TTS + Confirmação)."""

    def __init__(
        self,
        config: ZeConfig,
        tts_enabled: bool = True,
        text_mode: bool = False,
        ptt_mode: bool = False,
    ) -> None:
        self.config = config
        self.text_mode = text_mode
        self.ptt_mode = ptt_mode
        self.stt = GroqWhisperSTT(config.groq_api_key, model=config.groq_stt_model)
        self.tts = EdgeTTSStreamer(voice=config.tts_voice, rate=config.tts_rate, enabled=(tts_enabled and not text_mode))
        self.listener = SoundDeviceListener(config)

    def speak(self, text: str) -> None:
        print(f"Zé: {text}")
        if not self.text_mode:
            self.tts.speak(text)

    def listen_for_wake_and_command(
        self,
        stop_event: threading.Event | None = None,
        on_wake: Callable[[], None] | None = None,
    ) -> str | None:
        """Escuta continuamente pela wake word 'Zé' / 'Ei Zé' e devolve o comando transcrito."""
        if self.text_mode:
            try:
                raw = input("\nVocê> ").strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if not raw:
                return ""
            woke, rem = extract_wake_command(raw, self.config.wake_words)
            return rem if (woke and rem) else raw

        if self.ptt_mode:
            try:
                input("\n[Enter para falar com o Zé] ")
            except (EOFError, KeyboardInterrupt):
                return None
            self.tts.play_chime(740.0, 0.07)
            wav = self.listener.record_utterance(
                max_duration_sec=10.0,
                silence_duration_sec=1.0,
                wait_for_speech_timeout_sec=8.0,
                stop_event=stop_event,
            )
            if not wav:
                return ""
            try:
                return self.stt.transcribe_wav(wav)
            except Exception as exc:
                log.warning("Erro STT Groq: %s", exc)
                return ""

        # Modo Wake Word contínuo (VAD local -> Groq Whisper)
        wav = self.listener.record_utterance(
            max_duration_sec=6.0,
            silence_duration_sec=0.8,
            wait_for_speech_timeout_sec=None,
            stop_event=stop_event,
        )
        if not wav:
            return ""

        try:
            transcript = self.stt.transcribe_wav(wav)
        except Exception as exc:
            log.warning("Falha na transcrição STT: %s", exc)
            return ""

        if not transcript:
            return ""

        woke, inline_command = extract_wake_command(transcript, self.config.wake_words)
        if not woke:
            log.debug("Ignorado (sem wake word): %s", transcript)
            return ""

        if on_wake:
            on_wake()

        if inline_command:
            print(f"\nVocê (wake): {inline_command}")
            return inline_command

        # Usuário disse apenas "Ei Zé" — responde rápido e captura o comando completo
        self.tts.play_chime(780.0, 0.08)
        self.speak("Tô ouvindo.")
        cmd_wav = self.listener.record_utterance(
            max_duration_sec=10.0,
            silence_duration_sec=1.0,
            wait_for_speech_timeout_sec=7.0,
            stop_event=stop_event,
        )
        if not cmd_wav:
            return ""
        try:
            cmd_text = self.stt.transcribe_wav(cmd_wav)
        except Exception as exc:
            log.warning("Falha STT no comando pós-wake: %s", exc)
            return ""
        if cmd_text:
            print(f"\nVocê: {cmd_text}")
        return cmd_text

    def ask_voice_confirmation(self, action_summary: str) -> tuple[bool, str]:
        """Confirmação obrigatória por voz para ações destrutivas."""
        prompt = (
            f"Atenção. Ação destrutiva solicitada: {action_summary}. "
            "Diga 'sim, confirmar' para executar ou 'cancelar' para abortar."
        )
        self.tts.play_chime(520.0, 0.12)
        self.speak(prompt)

        if self.text_mode:
            try:
                answer = input("Confirmação [sim/nao]> ").strip()
            except (EOFError, KeyboardInterrupt):
                return False, "cancelado"
        else:
            wav = self.listener.record_utterance(
                max_duration_sec=5.0,
                silence_duration_sec=0.85,
                wait_for_speech_timeout_sec=8.0,
            )
            if not wav:
                return False, "sem resposta por voz"
            try:
                answer = self.stt.transcribe_wav(wav)
            except Exception as exc:
                log.warning("Erro STT na confirmação: %s", exc)
                return False, "erro na transcrição da confirmação"
            print(f"Confirmação ouvida: {answer}")

        norm = _strip_accents(answer).lower().strip()
        negatives = ("nao", "cancela", "cancelar", "aborta", "abortar", "para", "pare", "negativo")
        if any(re.search(rf"\b{w}\b", norm) for w in negatives):
            return False, answer

        affirmatives = ("sim", "confirma", "confirmar", "confirmo", "autorizo", "pode", "executa", "executar", "ok")
        if any(re.search(rf"\b{w}\b", norm) for w in affirmatives):
            return True, answer

        return False, answer or "resposta ambígua"

    def close(self) -> None:
        self.tts.stop()
        self.stt.close()
```

### `scripts/launch_agent.bat`

```bat
@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================================
echo   IA-HARD - Modo Seguro (Simulacao / Dry-Run)
echo   Painel Web: http://127.0.0.1:8765
echo ============================================================
start "" http://127.0.0.1:8765
py -m agent.web_server
pause
```

### `scripts/launch_agent_admin.bat`

```bat
@echo off
chcp 65001 >nul
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permissao de Administrador ^(UAC^) para controles Lenovo WMI e powercfg...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0.."
echo ============================================================
echo   IA-HARD [ADMINISTRADOR] - Inicia em DRY-RUN seguro
echo   Desbloqueia leitura/controle Lenovo GameZone WMI e powercfg
echo   Painel Web: http://127.0.0.1:8765
echo ============================================================
start "" http://127.0.0.1:8765
py -m agent.web_server
pause
```

### `scripts/launch_cli.bat`

```bat
@echo off
chcp 65001 >nul
cd /d "%~dp0.."
py -m agent.cli
pause
```

### `scripts/launch_ze_admin.bat`

```bat
@echo off
chcp 65001 >nul
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0.."
py -m ze_assistant.main %*
pause
```

### `scripts/phase1_diagnostics.py`

```python
"""Diagnóstico somente leitura de hardware, sensores e interfaces de controle (Fase 1)."""

from __future__ import annotations

import json
import platform
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.config import (
    DATA_DIR,
    DIAGNOSTICS_PATH,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_PROCTHROTTLEMAX,
    POWERCFG_PROCTHROTTLEMIN,
)
from agent.storage import utc_now_iso
from agent.telemetry import parse_battery_xml
from agent.win32_native import is_admin, run_command, run_powershell


def _run_ps_json(script: str, timeout: int = 20) -> dict[str, Any]:
    """Executa PowerShell somente leitura e tenta converter stdout para JSON."""
    ok, stdout, stderr = run_powershell(script, timeout=timeout)
    parsed: Any = None
    if stdout:
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            parsed = stdout
    return {"ok": ok, "data": parsed, "raw": stdout, "error": stderr or None}


def collect_system_hardware() -> dict[str, Any]:
    ps = r"""
    $os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, OSArchitecture, TotalVisibleMemorySize, FreePhysicalMemory
    $cs = Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, SystemFamily, SystemSKUNumber, TotalPhysicalMemory, NumberOfLogicalProcessors, NumberOfProcessors
    $board = Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer, Product, Version
    $bios = Get-CimInstance Win32_BIOS | Select-Object Manufacturer, SMBIOSBIOSVersion, ReleaseDate
    $cpu = @(Get-CimInstance Win32_Processor | Select-Object Name, Manufacturer, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed, CurrentClockSpeed, L2CacheSize, L3CacheSize, SocketDesignation, VirtualizationFirmwareEnabled)
    $gpus = @(Get-CimInstance Win32_VideoController | Select-Object Name, AdapterCompatibility, DriverVersion, AdapterRAM, Status, PNPDeviceID)
    $ramModules = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Manufacturer, PartNumber, Capacity, Speed, ConfiguredClockSpeed, DeviceLocator, SMBIOSMemoryType)
    $disks = @(Get-CimInstance Win32_DiskDrive | Select-Object Model, InterfaceType, MediaType, Size, Status, FirmwareRevision)
    $logical = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | Select-Object DeviceID, VolumeName, Size, FreeSpace)
    $batteries = @(Get-CimInstance Win32_Battery | Select-Object Name, Status, BatteryStatus, EstimatedChargeRemaining, EstimatedRunTime, DesignVoltage)
    [PSCustomObject]@{
        os = $os
        computer = $cs
        baseboard = $board
        bios = $bios
        cpu = $cpu
        gpus = $gpus
        ram_modules = $ramModules
        disks = $disks
        logical_disks = $logical
        batteries = $batteries
    } | ConvertTo-Json -Depth 5 -Compress
    """
    res = _run_ps_json(ps, timeout=20)
    return res["data"] if isinstance(res["data"], dict) else {"error": res.get("error"), "raw": res.get("raw")}


def collect_battery_report(data_dir: Path) -> dict[str, Any]:
    xml_path = data_dir / "battery_report.xml"
    data_dir.mkdir(parents=True, exist_ok=True)
    _, _, err = run_command(["powercfg", "/batteryreport", "/xml", "/output", str(xml_path)], timeout=15)
    if not xml_path.exists():
        return {"available": False, "error": err or "battery_report_failed"}

    try:
        return {"available": True, "batteries": parse_battery_xml(xml_path)}
    except (OSError, ET.ParseError, ValueError) as exc:
        return {"available": False, "error": str(exc)}


def probe_thermal_and_fan_sensors() -> dict[str, Any]:
    ps = r"""
    $report = [ordered]@{}

    try {
        $tz = @(Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | ForEach-Object {
            [PSCustomObject]@{
                instance = $_.InstanceName
                temp_c = [math]::Round(($_.CurrentTemperature / 10.0) - 273.15, 1)
                critical_c = if ($_.CriticalTripPoint) { [math]::Round(($_.CriticalTripPoint / 10.0) - 273.15, 1) } else { $null }
            }
        })
        $report.acpi_thermal_zones = @{ accessible = $true; count = $tz.Count; zones = $tz }
    } catch {
        $report.acpi_thermal_zones = @{ accessible = $false; error = $_.Exception.Message }
    }

    try {
        $perfTz = @(Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop | ForEach-Object {
            [PSCustomObject]@{
                name = $_.Name
                temp_c = if ($_.HighPrecisionTemperature) { [math]::Round(($_.HighPrecisionTemperature / 10.0) - 273.15, 1) } else { [math]::Round($_.Temperature - 273.15, 1) }
                throttle_reasons = $_.ThrottleReasons
                percent_passive_limit = $_.PercentPassiveLimit
            }
        })
        $report.perf_thermal_zones = @{ accessible = $true; count = $perfTz.Count; zones = $perfTz }
    } catch {
        $report.perf_thermal_zones = @{ accessible = $false; error = $_.Exception.Message }
    }

    try {
        $procPerf = @(Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" -ErrorAction Stop | Select-Object Name, PercentProcessorUtility, PercentProcessorPerformance, ProcessorFrequency, PercentProcessorTime)
        $report.cpu_perf_counters = @{ accessible = $true; sample = $procPerf }
    } catch {
        $report.cpu_perf_counters = @{ accessible = $false; error = $_.Exception.Message }
    }

    try {
        $gpuSum = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction Stop | Measure-Object -Property UtilizationPercentage -Sum
        $report.gpu_perf_counters = @{ accessible = $true; utilization_percent = [math]::Min(100, [math]::Round($gpuSum.Sum, 1)); engines = $gpuSum.Count }
    } catch {
        $report.gpu_perf_counters = @{ accessible = $false; error = $_.Exception.Message }
    }

    foreach ($ns in @("root\LibreHardwareMonitor", "root\OpenHardwareMonitor")) {
        $key = $ns.Replace("root\", "").ToLower()
        try {
            $sensors = @(Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction Stop | Select-Object Name, SensorType, Value, Identifier)
            $report[$key] = @{ accessible = $true; sensor_count = $sensors.Count }
        } catch {
            $report[$key] = @{ accessible = $false; error = $_.Exception.Message }
        }
    }

    # Lenovo WMI GameZone / SmartFan detection
    $lenovo = [ordered]@{ detected = $false; accessible_now = $false; methods = @(); error = $null }
    try {
        $gzClass = Get-CimClass -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop
        $lenovo.detected = $true
        $lenovo.methods = @($gzClass.CimClassMethods.Name | Where-Object { $_ -match "Temp|Fan|Thermal|SmartFan|Power|Cpu|Gpu" })
        try {
            $inst = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop
            $lenovo.accessible_now = [bool]$inst
        } catch {
            $lenovo.error = $_.Exception.Message
        }
    } catch {}
    $report.lenovo_wmi = $lenovo

    $report | ConvertTo-Json -Depth 6 -Compress
    """
    res = _run_ps_json(ps, timeout=20)
    sensors = res["data"] if isinstance(res["data"], dict) else {"error": res.get("error")}

    nvidia_path = shutil.which("nvidia-smi")
    if not nvidia_path and Path(r"C:\Windows\System32\nvidia-smi.exe").exists():
        nvidia_path = r"C:\Windows\System32\nvidia-smi.exe"
    sensors["nvidia_smi"] = {"available": bool(nvidia_path), "path": nvidia_path}
    return sensors


def probe_power_and_controls() -> dict[str, Any]:
    _, plans_out, _ = run_command(["powercfg", "/list"], timeout=15)
    _, active_out, _ = run_command(["powercfg", "/getactivescheme"], timeout=15)
    proc_ok, proc_out, _ = run_command(["powercfg", "/query", "SCHEME_CURRENT", "SUB_PROCESSOR"], timeout=15)
    _, sleep_out, _ = run_command(["powercfg", "/a"], timeout=15)
    stdout_low = proc_out.lower()
    return {
        "power_plans_raw": plans_out,
        "active_scheme": active_out,
        "processor_subgroup_accessible": proc_ok,
        "processor_knobs_visible": {
            "max_processor_state": POWERCFG_PROCTHROTTLEMAX in stdout_low,
            "min_processor_state": POWERCFG_PROCTHROTTLEMIN in stdout_low,
            "system_cooling_policy": "94d3a615-a299-4a57-a6a4-6f8113be2477" in stdout_low,
            "perf_boost_mode_turbo": POWERCFG_PERFBOOSTMODE in stdout_low,
            "max_processor_frequency": "75b0ae3f-bce0-45a7-8c89-c9611c25e100" in stdout_low,
        },
        "modern_standby_s0ix": "s0" in sleep_out.lower(),
        "python_executable": sys.executable,
        "python_version": platform.python_version(),
    }


def check_undervolt_and_lock_hints(hw: dict[str, Any]) -> dict[str, Any]:
    ps = r"""
    $dg = $null
    try {
        $dg = Get-CimInstance -ClassName Win32_DeviceGuard -Namespace root\Microsoft\Windows\DeviceGuard -ErrorAction Stop | Select-Object VirtualizationBasedSecurityStatus
    } catch {}
    $hvci = $null
    try {
        $hvci = (Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity" -ErrorAction Stop).Enabled
    } catch {}
    [PSCustomObject]@{ device_guard = $dg; hvci_enabled = $hvci } | ConvertTo-Json -Depth 4 -Compress
    """
    res = _run_ps_json(ps, timeout=10)
    sec = res["data"] if isinstance(res["data"], dict) else {}

    cpu_name = ""
    cpu_obj = hw.get("cpu")
    if isinstance(cpu_obj, list) and cpu_obj:
        cpu_name = str(cpu_obj[0].get("Name", ""))
    elif isinstance(cpu_obj, dict):
        cpu_name = str(cpu_obj.get("Name", ""))

    vbs_running = isinstance(sec.get("device_guard"), dict) and sec["device_guard"].get("VirtualizationBasedSecurityStatus") == 2
    hvci_on = sec.get("hvci_enabled") == 1

    cpu_low = cpu_name.lower()
    is_intel_locked_h = ("intel" in cpu_low) and ("13420h" in cpu_low or ("h" in cpu_low.split("-")[-1] and "hx" not in cpu_low))

    undervolt_supported = False
    reasons = []
    if is_intel_locked_h:
        reasons.append(
            f"CPU '{cpu_name}' pertence à família Intel Core H (não-HX) com bloqueio de voltagem no firmware (Plundervolt/OC Lock)."
        )
    if vbs_running or hvci_on:
        reasons.append(
            "VBS / HVCI (Isolamento de Núcleo do Windows 11) está ATIVO, bloqueando escrita direta em registradores MSR."
        )
    if not reasons:
        reasons.append("Nenhum bloqueio evidente detectado; ainda assim, undervolt exige validação manual com aprovação humana.")

    return {
        "cpu_name": cpu_name,
        "vbs_running": vbs_running,
        "hvci_enabled": hvci_on,
        "undervolt_software_supported": undervolt_supported,
        "recommended_safe_alternatives": [
            "Controle dinâmico de Turbo Boost via powercfg (GUID be337238-0d82-4146-a960-4f3749d470c7)",
            "Limitação inteligente de Estado Máximo do Processador (PROCTHROTTLEMAX) em tarefas leves",
            "Perfis Térmicos nativos Lenovo WMI (LENOVO_GAMEZONE_DATA: Quiet / Balanced / Performance) com privilégio de Administrador",
            "Contenção automática de processos em segundo plano que elevam CPU/RAM",
        ],
        "assessment": reasons,
    }


def run_full_diagnostics(output_path: Path | None = None) -> dict[str, Any]:
    base_dir = output_path.parent if output_path else DATA_DIR
    hw = collect_system_hardware()
    battery = collect_battery_report(base_dir)
    sensors = probe_thermal_and_fan_sensors()
    controls = probe_power_and_controls()
    locks = check_undervolt_and_lock_hints(hw)

    report = {
        "timestamp_utc": utc_now_iso(),
        "host": platform.node(),
        "os_python": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python_version": platform.python_version(),
        },
        "is_admin": is_admin(),
        "hardware": hw,
        "battery_report": battery,
        "sensors": sensors,
        "controls": controls,
        "security_and_locks": locks,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return report


if __name__ == "__main__":
    result = run_full_diagnostics(DIAGNOSTICS_PATH)
    print(f"Diagnostico Fase 1 salvo em: {DIAGNOSTICS_PATH}")
    print(f"Modelo: {result.get('hardware', {}).get('computer', {}).get('SystemFamily')} ({result.get('hardware', {}).get('computer', {}).get('Model')})")
    cpus = result.get("hardware", {}).get("cpu") or []
    if cpus:
        print(f"CPU: {cpus[0].get('Name')}")
    print(f"Admin: {result.get('is_admin')} | Lenovo WMI detectado: {result.get('sensors', {}).get('lenovo_wmi', {}).get('detected')}")
```

