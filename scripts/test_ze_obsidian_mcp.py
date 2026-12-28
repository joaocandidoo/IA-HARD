r"""Script rápido de validação da integração Zé + Clipboard (pyperclip) + Servidor MCP Obsidian.

Uso:
  1) Validação rápida no seu cofre real (cria uma nota de teste em Historico-IA, busca, lê e remove ao final):
     .\.venv\Scripts\python.exe scripts\test_ze_obsidian_mcp.py

  2) Manter a nota de teste dentro de Historico-IA para visualizá-la aberta no Obsidian:
     .\.venv\Scripts\python.exe scripts\test_ze_obsidian_mcp.py --keep
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pyperclip

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from ze_assistant.config import load_ze_config
from ze_assistant.mcp_client import ObsidianMCPClient
from ze_assistant.tools import ZeToolkit


def main() -> int:
    parser = argparse.ArgumentParser(description="Valida a integração Zé + Clipboard + MCP Obsidian (Historico-IA)")
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Mantém o arquivo de teste gerado dentro de Historico-IA no Obsidian em vez de apagá-lo ao final.",
    )
    args = parser.parse_args()

    cfg = load_ze_config()
    vault = cfg.obsidian_vault_path
    print("=" * 74)
    print(" TESTE DE INTEGRAÇÃO: Zé + Clipboard (pyperclip) + MCP Obsidian (stdio)")
    print(f" Cofre configurado: {vault}")
    print("=" * 74)

    if vault is None or not vault.exists():
        print("[ERRO] OBSIDIAN_VAULT_PATH não encontrado. Verifique o arquivo .env.")
        return 1

    client = ObsidianMCPClient(vault_path=vault)
    toolkit = ZeToolkit(
        agent=MagicMock(),
        config=cfg,
        confirm_fn=lambda _: (True, "sim"),
        mcp_client=client,
    )

    previous_clipboard: str | None = None
    created_file: Path | None = None

    try:
        # 1. Descoberta dinâmica de ferramentas MCP + conversão de JSON Schema
        mcp_decls = client.list_tool_declarations()
        tool_names = [d["name"] for d in mcp_decls]
        print(f"\n[1/5] Ferramentas MCP descobertas via stdio: {tool_names}")
        assert {"salvar_conversa", "buscar_conversas", "ler_conversa"}.issubset(tool_names)

        # 2. Simulação de Ctrl+C de uma conversa externa (restaurando o clipboard original do usuário depois)
        try:
            previous_clipboard = pyperclip.paste()
        except Exception:
            previous_clipboard = None

        sample_chat = (
            "Usuário: Como funciona a integração MCP do Zé com o Obsidian?\n"
            "Gemini: O Zé atua como cliente MCP conectado via stdio ao mcp_obsidian_server.py, "
            "salvando resumos com frontmatter YAML exclusivamente na subpasta Historico-IA."
        )
        pyperclip.copy(sample_chat)

        clip_res = toolkit.execute("ler_clipboard", {})
        assert clip_res["ok"], f"Falha no clipboard: {clip_res}"
        print(f"[2/5] Clipboard lido com sucesso via pyperclip ({clip_res['total_chars']} caracteres).")

        # 3. Salvamento via MCP na pasta exclusiva Historico-IA
        save_res = toolkit.execute(
            "salvar_conversa",
            {
                "titulo": "Teste Integracao MCP Ze Obsidian",
                "resumo": "Validação ponta a ponta do fluxo Clipboard + FastMCP stdio salvando em Historico-IA.",
                "conteudo_completo": "[CLIPBOARD]",
                "tags": ["mcp", "ze-assistant", "teste"],
            },
        )
        assert save_res["ok"], f"Falha ao salvar conversa: {save_res}"
        filename = save_res["arquivo"]
        created_file = vault / "Historico-IA" / filename
        print(f"[3/5] Nota criada com sucesso: {save_res['caminho_relativo']}")

        # 4. Busca por palavra-chave via MCP
        search_res = toolkit.execute("buscar_conversas", {"termo": "FastMCP stdio"})
        assert search_res["ok"] and search_res["total_encontrado"] >= 1, f"Falha na busca: {search_res}"
        found_names = [r["arquivo"] for r in search_res["resultados"]]
        assert filename in found_names, f"Arquivo {filename} não apareceu em {found_names}"
        print(f"[4/5] Busca MCP retornou {search_res['total_encontrado']} resultado(s): {found_names[:3]}")

        # 5. Leitura completa + teste de bloqueio contra Path Traversal
        read_res = toolkit.execute("ler_conversa", {"nome_arquivo": filename})
        assert read_res["ok"] and "frontmatter YAML" in read_res["conteudo"], "Conteúdo completo divergente"

        traversal_res = toolkit.execute("ler_conversa", {"nome_arquivo": "../segredo.md"})
        assert not traversal_res["ok"], "Path traversal deveria ter sido bloqueado!"
        print("[5/5] Leitura integral validada e bloqueio contra Path Traversal confirmado!")

        print("\n[SUCESSO] Integração Zé <-> MCP Obsidian operacional!")
        if args.keep and created_file and created_file.exists():
            print(f"Nota de teste mantida em: {created_file}")
        return 0
    finally:
        if previous_clipboard is not None:
            try:
                pyperclip.copy(previous_clipboard)
            except Exception:
                pass
        if not args.keep and created_file and created_file.exists():
            try:
                created_file.unlink()
                print(f"(Limpeza automática: nota temporária '{created_file.name}' removida. Use --keep para mantê-la no Obsidian.)")
            except OSError:
                pass
        toolkit.close()


if __name__ == "__main__":
    raise SystemExit(main())
