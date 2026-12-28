"""Testes automatizados da integração MCP (FastMCP stdio) + Clipboard + Zé com o Obsidian."""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from ze_assistant.brain import ZeBrain
from ze_assistant.config import ZeConfig
from ze_assistant.mcp_client import ObsidianMCPClient
from ze_assistant.tools import ZeToolkit, select_tool_declarations


def _make_test_config(tmp_dir: Path, vault_dir: Path, gemini_key: str = "") -> ZeConfig:
    return ZeConfig(
        gemini_api_key=gemini_key,
        groq_api_key="",
        obsidian_vault_path=vault_dir,
        gemini_model="gemini-2.5-flash",
        groq_model="llama-3.3-70b-versatile",
        groq_stt_model="whisper-large-v3-turbo",
        tts_voice="pt-BR-AntonioNeural",
        tts_rate="+5%",
        daily_llm_limit=50,
        vad_rms_threshold=0.015,
        sample_rate=16000,
        sensitive_obsidian_dirs=frozenset({"privado", "senhas"}),
        quota_path=tmp_dir / "ze_quota_test.json",
    )


class TestObsidianMCPServerAndZeIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        self.vault_dir = self.tmp_root / "TestObsidianVault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)

        # Cria uma nota fora de Historico-IA para comprovar isolamento absoluto
        self.private_note = self.vault_dir / "NotaPessoalForaHistorico.md"
        self.private_note.write_text("SEGREDO_PRIVADO_COFRE_EXTERNO_X99182", encoding="utf-8")

        self.client = ObsidianMCPClient(vault_path=self.vault_dir)

    def tearDown(self) -> None:
        self.client.close()
        self._tmp.cleanup()

    def test_mcp_stdio_discovery_and_schema_conversion(self) -> None:
        decls = self.client.list_tool_declarations()
        by_name = {d["name"]: d for d in decls}

        self.assertIn("salvar_conversa", by_name)
        self.assertIn("buscar_conversas", by_name)
        self.assertIn("ler_conversa", by_name)

        # Garante que os schemas convertidos são aceitos por Gemini v1beta e Groq (sem $defs/title/additionalProperties)
        forbidden_keys = {"$schema", "$defs", "definitions", "title", "additionalProperties"}
        for name, decl in by_name.items():
            params = decl["parameters"]
            self.assertEqual(params["type"], "object", msg=name)
            self.assertTrue(forbidden_keys.isdisjoint(params.keys()), msg=f"Chave proibida na raiz de {name}")
            for prop_name, prop_schema in params["properties"].items():
                self.assertTrue(
                    forbidden_keys.isdisjoint(prop_schema.keys()),
                    msg=f"Chave proibida em {name}.{prop_name}: {prop_schema}",
                )

        salvar_props = by_name["salvar_conversa"]["parameters"]["properties"]
        self.assertEqual(set(salvar_props.keys()), {"titulo", "resumo", "conteudo_completo", "tags"})
        self.assertEqual(salvar_props["tags"]["type"], "array")
        self.assertEqual(salvar_props["tags"]["items"]["type"], "string")

    def test_salvar_buscar_ler_and_strict_path_traversal_protection(self) -> None:
        today = datetime.now().strftime("%Y-%m-%d")

        save_res = self.client.call_tool(
            "salvar_conversa",
            {
                "titulo": "Arquitetura RAG com FastAPI e Embeddings",
                "resumo": "Definimos chunking de 512 tokens e busca híbrida BM25 + vetorial.",
                "conteudo_completo": "Usuário: Como estruturar o RAG?\nGemini: Use chunking semântico de 512 tokens com FastAPI.",
                "tags": ["IA Generativa", "#RAG", "FastAPI"],
            },
        )
        self.assertTrue(save_res["ok"], msg=str(save_res))
        expected_name = f"{today}_arquitetura-rag-com-fastapi-e-embeddings.md"
        self.assertEqual(save_res["arquivo"], expected_name)

        saved_file = self.vault_dir / "Historico-IA" / expected_name
        self.assertTrue(saved_file.exists())
        raw_md = saved_file.read_text(encoding="utf-8")

        # Verifica frontmatter YAML obrigatório no topo + seções
        self.assertTrue(raw_md.startswith("---\n"))
        self.assertIn("data: ", raw_md)
        self.assertIn("origem: ", raw_md)
        self.assertIn("tags:\n  - IA-Generativa\n  - RAG\n  - FastAPI", raw_md)
        self.assertIn("## Resumo\n\nDefinimos chunking de 512 tokens", raw_md)
        self.assertIn("## Conteúdo Completo\n\nUsuário: Como estruturar o RAG?", raw_md)

        # Busca retorna apenas arquivo e trecho curto (e NUNCA notas de fora de Historico-IA)
        search_outside = self.client.call_tool("buscar_conversas", {"termo": "SEGREDO_PRIVADO_COFRE_EXTERNO_X99182"})
        self.assertTrue(search_outside["ok"])
        self.assertEqual(search_outside["total_encontrado"], 0)

        search_hit = self.client.call_tool("buscar_conversas", {"termo": "hibrida fastapi"})
        self.assertTrue(search_hit["ok"])
        self.assertEqual(search_hit["total_encontrado"], 1)
        item = search_hit["resultados"][0]
        self.assertEqual(item["arquivo"], expected_name)
        self.assertLessEqual(len(item["trecho"]), 260)

        # Leitura completa da nota salva dentro de Historico-IA
        read_res = self.client.call_tool("ler_conversa", {"nome_arquivo": expected_name})
        self.assertTrue(read_res["ok"])
        self.assertIn("chunking semântico de 512 tokens", read_res["conteudo"])

        # Bloqueio rigoroso de Path Traversal
        traversal_attempts = [
            "../NotaPessoalForaHistorico.md",
            "..\\NotaPessoalForaHistorico.md",
            "Historico-IA/../../NotaPessoalForaHistorico.md",
            "C:\\Windows\\win.ini",
            "subpasta/nota.md",
        ]
        for attempt in traversal_attempts:
            blocked = self.client.call_tool("ler_conversa", {"nome_arquivo": attempt})
            self.assertFalse(blocked["ok"], msg=f"Deveria bloquear traversal: {attempt}")
            self.assertNotIn("SEGREDO_PRIVADO_COFRE_EXTERNO_X99182", json.dumps(blocked))

    def test_ze_brain_clipboard_save_and_recall_flow(self) -> None:
        cfg = _make_test_config(self.tmp_root, self.vault_dir, gemini_key="fake_test_key")
        dummy_agent = MagicMock()
        toolkit = ZeToolkit(
            agent=dummy_agent,
            config=cfg,
            confirm_fn=lambda _: (True, "sim"),
            mcp_client=self.client,
        )
        brain = ZeBrain(config=cfg, toolkit=toolkit)
        try:
            # 1. Valida seleção de domínio para clipboard e perguntas sobre passado
            decls = toolkit.get_tool_declarations()
            sel_save = {d["name"] for d in select_tool_declarations("Zé, resume e salva o que eu copiei no Ctrl+C", decls)}
            self.assertEqual(sel_save, {"ler_clipboard", "salvar_conversa", "buscar_conversas", "ler_conversa"})

            sel_search = {d["name"] for d in select_tool_declarations("Busca nas minhas conversas antigas sobre Kubernetes", decls)}
            self.assertIn("buscar_conversas", sel_search)
            self.assertIn("ler_conversa", sel_search)
            self.assertNotIn("open_url", sel_search)

            # 2. Simula fluxo completo Nível 2: Clipboard (Ctrl+C) -> ler_clipboard -> salvar_conversa('[CLIPBOARD]')
            copied_chat = (
                "Usuário: Qual a diferença entre Deployment e StatefulSet no Kubernetes?\n"
                "Gemini Web: Deployment é ideal para workloads stateless, enquanto StatefulSet mantém identidade "
                "de rede estável e volumes persistentes dedicados por réplica (ex: bancos PostgreSQL)."
            )

            def _fake_gemini_save_Responses() -> list[MagicMock]:
                r1 = MagicMock()
                r1.raise_for_status.return_value = None
                r1.json.return_value = {
                    "candidates": [{"content": {"parts": [{"functionCall": {"name": "ler_clipboard", "args": {}}}]}}]
                }
                r2 = MagicMock()
                r2.raise_for_status.return_value = None
                r2.json.return_value = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "salvar_conversa",
                                            "args": {
                                                "titulo": "Deployment vs StatefulSet no Kubernetes",
                                                "resumo": "Deployment atende apps stateless; StatefulSet garante identidade fixa e storage dedicado para bancos.",
                                                "conteudo_completo": "[CLIPBOARD]",
                                                "tags": ["kubernetes", "devops"],
                                            },
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                }
                r3 = MagicMock()
                r3.raise_for_status.return_value = None
                r3.json.return_value = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": "Pronto! Resumi e salvei a conversa sobre Kubernetes na pasta Historico-IA do seu Obsidian."
                                    }
                                ]
                            }
                        }
                    ]
                }
                return [r1, r2, r3]

            with (
                patch("pyperclip.paste", return_value=copied_chat),
                patch.object(brain._client, "post", side_effect=_fake_gemini_save_Responses()),
            ):
                reply_save = brain.process("Zé, resume e salva no Obsidian essa conversa que tá no Ctrl+C")

            self.assertEqual(reply_save.route, "gemini")
            self.assertIn("Kubernetes", reply_save.text)

            hist_files = list((self.vault_dir / "Historico-IA").glob("*kubernetes*.md"))
            self.assertEqual(len(hist_files), 1)
            saved_content = hist_files[0].read_text(encoding="utf-8")
            self.assertTrue(re.match(r"^\d{4}-\d{2}-\d{2}_deployment-vs-statefulset-no-kubernetes\.md$", hist_files[0].name))
            # Comprova que [CLIPBOARD] foi substituído pelo texto completo copiado sem truncamento
            self.assertIn("volumes persistentes dedicados por réplica (ex: bancos PostgreSQL)", saved_content)

            # 3. Simula pergunta futura sobre assunto passado: buscar_conversas -> ler_conversa -> resposta
            saved_filename = hist_files[0].name

            def _fake_gemini_recall_responses() -> list[MagicMock]:
                r1 = MagicMock()
                r1.raise_for_status.return_value = None
                r1.json.return_value = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "buscar_conversas",
                                            "args": {"termo": "StatefulSet Kubernetes"},
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                }
                r2 = MagicMock()
                r2.raise_for_status.return_value = None
                r2.json.return_value = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "ler_conversa",
                                            "args": {"nome_arquivo": saved_filename},
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                }
                r3 = MagicMock()
                r3.raise_for_status.return_value = None
                r3.json.return_value = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": "Na conversa salva, vimos que o StatefulSet mantém identidade de rede estável e volumes dedicados para bancos como PostgreSQL."
                                    }
                                ]
                            }
                        }
                    ]
                }
                return [r1, r2, r3]

            with patch.object(brain._client, "post", side_effect=_fake_gemini_recall_responses()):
                reply_recall = brain.process("Busca nas conversas antigas o que vimos sobre StatefulSet no Kubernetes")

            self.assertEqual(reply_recall.route, "gemini")
            self.assertIn("StatefulSet", reply_recall.text)
        finally:
            brain.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
