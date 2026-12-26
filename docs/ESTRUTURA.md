# Guia Rápido de Estrutura — IA-HARD

O projeto **IA-HARD** está dividido em **7 pastas organizadas por responsabilidade** (já mapeadas no workspace `IA-HARD.code-workspace` do VS Code):

| Pasta | Responsabilidade |
|---|---|
| **`agent/`** | Núcleo do **IA-HARD** (`ai_engine.py`, `telemetry.py`, `flow_control.py`, `cooling_strategies.py`, `performance_optimizer.py`, `safety_guardrails.py`, `health_advisor.py`, `web_server.py`, `cli.py`) + Banco Seguro (`crypto_vault.py`, `storage.py`, `auth.py`) |
| **`agent_ui/`** | Painel Web leve do **IA-HARD** (`http://127.0.0.1:8765`) |
| **`reporter_app/`** | Programa separado **IA-HARD Studio** (`http://127.0.0.1:8788`) com relatórios constantes |
| **`ze_assistant/`** | Assistente de voz **"Zé"** (`main.py`, `brain.py`, `tools.py`, `voice_io.py`, `config.py`, `market_tv.py`) com roteador Nível 1 (`0 LLM`, incluindo dados públicos do TradingView / B3) e Nível 2 (*Function Calling* Gemini/Groq + Obsidian) |
| **`scripts/`** | Inicializadores `.bat` (padrão, Admin UAC, Relatórios, CLI, Zé) e diagnóstico de hardware (`phase1_diagnostics.py`) |
| **`tests/`** | Testes automatizados dos guardrails, da criptografia E2E (`AES-256-GCM`, `Scrypt`, `HMAC Chain`) e do módulo financeiro Nível 1 (`test_market_tv.py`) |
| **`data/`** | Cofre criptografado `secure_vault.db`, proteção local `vault.dpapi`, backups `.encvault` e certificados TLS *(bloqueados no `.gitignore`)* |
| **`reports/`** | Relatórios periódicos gerados automaticamente em HTML/PDF, Markdown e JSON |
