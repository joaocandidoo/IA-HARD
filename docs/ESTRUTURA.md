# Guia Rápido de Estrutura do Projeto

O projeto está dividido em **7 pastas organizadas por responsabilidade** (já mapeadas no workspace `thermal-ai-agent.code-workspace` do VS Code):

| Pasta | Responsabilidade |
|---|---|
| **`agent/`** | Núcleo do Agente de IA (`ai_engine.py`, `telemetry.py`, `flow_control.py`, `cooling_strategies.py`, `performance_optimizer.py`, `safety_guardrails.py`, `health_advisor.py`, `web_server.py`, `cli.py`) + Banco Seguro (`crypto_vault.py`, `storage.py`, `auth.py`) |
| **`agent_ui/`** | Painel Web leve do Agente de IA (`http://127.0.0.1:8765`) |
| **`reporter_app/`** | Programa separado **Hardware Intelligence Studio** (`http://127.0.0.1:8788`) com relatórios constantes |
| **`scripts/`** | Inicializadores `.bat` (padrão, Admin UAC, Relatórios, CLI) e diagnóstico de hardware (`phase1_diagnostics.py`) |
| **`tests/`** | Testes automatizados dos guardrails e da criptografia E2E (`AES-256-GCM`, `Scrypt`, `HMAC Chain`) |
| **`data/`** | Cofre criptografado `secure_vault.db`, proteção local `vault.dpapi`, backups `.encvault` e certificados TLS *(bloqueados no `.gitignore`)* |
| **`reports/`** | Relatórios periódicos gerados automaticamente em HTML/PDF, Markdown e JSON |
