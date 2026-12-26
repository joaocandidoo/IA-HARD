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
   - `ze_assistant/market_tv.py` — Módulo de **mercado financeiro 100% no Nível 1 local (ZERO gasto de tokens de LLM)** integrado aos dados públicos do TradingView (`scanner.tradingview.com` + `tradingview-ta`, com fallback sob demanda via `yfinance`), respondendo com templates naturais prontos para `edge-tts`: resumo do mercado (Ibovespa, Dólar e S&P 500), maior alta líquida da B3 no dia e cotação + recomendação técnica de qualquer ação da B3.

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
