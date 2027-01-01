"""Cliente MCP assíncrono encapsulado em ponte síncrona thread-safe para o assistente Zé.

Responsabilidades:
- Inicia e mantém uma sessão `stdio` persistente com `ze_assistant/mcp_obsidian_server.py` em uma thread dedicada
  (sem conflitar com `asyncio.run()` usado pelo `edge-tts` na thread principal).
- Descobre dinamicamente as ferramentas expostas pelo servidor (`session.list_tools()`) e converte seus
  JSON Schemas automaticamente para o formato unificado de Function Calling / Tool Calling usado pelo Zé
  (compatível simultaneamente com Gemini REST `v1beta` e Groq OpenAI Chat Completions).
- Executa chamadas de ferramentas via protocolo MCP (`session.call_tool`) com reconexão automática.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from agent.config import BASE_DIR

log = logging.getLogger(__name__)

DEFAULT_MCP_SERVER_SCRIPT = BASE_DIR / "ze_assistant" / "mcp_obsidian_server.py"

# Chaves permitidas no subconjunto OpenAPI 3.0 aceito simultaneamente por Gemini v1beta e Groq/OpenAI
_ALLOWED_SCHEMA_KEYS: frozenset[str] = frozenset(
    {"type", "description", "properties", "required", "items", "enum"}
)


def _sanitize_json_schema_node(node: Any, defs: dict[str, Any]) -> dict[str, Any]:
    """Converte um nó JSON Schema Draft 2020-12 (Pydantic/FastMCP) para o formato aceito por Gemini e Groq."""
    if not isinstance(node, dict):
        return {"type": "string"}

    # Resolve referências locais ($ref -> #/$defs/Nome ou #/definitions/Nome)
    if "$ref" in node:
        ref = str(node["$ref"])
        ref_name = ref.rsplit("/", 1)[-1]
        resolved = copy.deepcopy(defs.get(ref_name, {"type": "string"}))
        if "description" in node and "description" not in resolved:
            resolved["description"] = node["description"]
        return _sanitize_json_schema_node(resolved, defs)

    # Trata uniões anuláveis (ex: Optional[str] -> anyOf: [{"type": "string"}, {"type": "null"}])
    for union_key in ("anyOf", "oneOf"):
        if union_key in node and isinstance(node[union_key], list):
            non_null = [
                opt
                for opt in node[union_key]
                if isinstance(opt, dict) and opt.get("type") != "null"
            ]
            chosen = copy.deepcopy(non_null[0]) if non_null else {"type": "string"}
            if "description" in node and "description" not in chosen:
                chosen["description"] = node["description"]
            return _sanitize_json_schema_node(chosen, defs)

    clean: dict[str, Any] = {}
    raw_type = node.get("type")
    if isinstance(raw_type, list):
        non_null_types = [t for t in raw_type if t != "null"]
        clean["type"] = str(non_null_types[0]) if non_null_types else "string"
    elif isinstance(raw_type, str):
        clean["type"] = raw_type

    if "description" in node and node["description"]:
        clean["description"] = str(node["description"])

    if "enum" in node and isinstance(node["enum"], list):
        clean["enum"] = list(node["enum"])

    if "properties" in node and isinstance(node["properties"], dict):
        clean.setdefault("type", "object")
        clean["properties"] = {
            str(prop_name): _sanitize_json_schema_node(prop_schema, defs)
            for prop_name, prop_schema in node["properties"].items()
        }
        if "required" in node and isinstance(node["required"], list):
            valid_req = [
                str(r) for r in node["required"] if str(r) in clean["properties"]
            ]
            if valid_req:
                clean["required"] = valid_req

    if "items" in node:
        clean.setdefault("type", "array")
        if isinstance(node["items"], dict):
            clean["items"] = _sanitize_json_schema_node(node["items"], defs)
        elif isinstance(node["items"], list) and node["items"]:
            clean["items"] = _sanitize_json_schema_node(node["items"][0], defs)
        else:
            clean["items"] = {"type": "string"}

    if "type" not in clean:
        clean["type"] = "object" if "properties" in clean else "string"

    if clean["type"] == "object" and "properties" not in clean:
        clean["properties"] = {}

    return {k: v for k, v in clean.items() if k in _ALLOWED_SCHEMA_KEYS}


def mcp_tool_to_ze_declaration(mcp_tool: Any) -> dict[str, Any]:
    """Converte um objeto `mcp.types.Tool` (ou dict equivalente) em declaração de Function Calling do Zé."""
    if isinstance(mcp_tool, dict):
        name = str(mcp_tool.get("name") or "").strip()
        description = str(mcp_tool.get("description") or "").strip()
        raw_schema = (
            mcp_tool.get("input_schema")
            or mcp_tool.get("inputSchema")
            or {"type": "object", "properties": {}}
        )
    else:
        name = str(getattr(mcp_tool, "name", "") or "").strip()
        description = str(getattr(mcp_tool, "description", "") or "").strip()
        raw_schema = (
            getattr(mcp_tool, "input_schema", None)
            or getattr(mcp_tool, "inputSchema", None)
            or {"type": "object", "properties": {}}
        )

    defs: dict[str, Any] = {}
    if isinstance(raw_schema, dict):
        for defs_key in ("$defs", "definitions"):
            if isinstance(raw_schema.get(defs_key), dict):
                defs.update(raw_schema[defs_key])

    parameters = _sanitize_json_schema_node(raw_schema, defs)
    if parameters.get("type") != "object":
        parameters = {"type": "object", "properties": {}}

    return {
        "name": name,
        "description": description or f"Ferramenta MCP {name}.",
        "parameters": parameters,
    }


class ObsidianMCPClient:
    """Gerencia o ciclo de vida do processo `mcp_obsidian_server.py` via protocolo MCP `stdio`."""

    def __init__(
        self,
        vault_path: Path | None = None,
        server_script: Path = DEFAULT_MCP_SERVER_SCRIPT,
        python_executable: str | None = None,
        startup_timeout: float = 20.0,
    ) -> None:
        self.vault_path = vault_path
        self.server_script = Path(server_script).resolve()
        self.python_executable = python_executable or sys.executable
        self.startup_timeout = startup_timeout

        self._lock = threading.RLock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._session: Any = None
        self._shutdown_event: asyncio.Event | None = None
        self._ready_event = threading.Event()
        self._startup_error: BaseException | None = None
        self._tool_declarations: list[dict[str, Any]] = []
        self._tool_names: set[str] = set()
        self._closed = False

    def _build_server_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if self.vault_path is not None:
            env["OBSIDIAN_VAULT_PATH"] = str(self.vault_path)
        return env

    def _is_connected_unlocked(self) -> bool:
        return (
            self._session is not None
            and self._loop is not None
            and self._thread is not None
            and self._thread.is_alive()
        )

    def _ensure_connected(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._is_connected_unlocked():
                return True
            self._cleanup_thread_unlocked()

            if not self.server_script.exists():
                log.warning("Script MCP não encontrado em '%s'.", self.server_script)
                return False

            self._ready_event.clear()
            self._startup_error = None
            self._thread = threading.Thread(
                target=self._thread_main,
                name="ZeObsidianMCPClient",
                daemon=True,
            )
            self._thread.start()

            if not self._ready_event.wait(timeout=self.startup_timeout):
                log.error("Timeout ao iniciar servidor MCP '%s'.", self.server_script.name)
                self._cleanup_thread_unlocked()
                return False

            if self._startup_error is not None or self._session is None:
                log.error("Falha ao inicializar sessão MCP Obsidian: %s", self._startup_error)
                self._cleanup_thread_unlocked()
                return False

            return True

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._session_runner())
        except BaseException as exc:
            if not self._ready_event.is_set():
                self._startup_error = exc
                self._ready_event.set()
            else:
                log.debug("Sessão MCP encerrada: %s", exc)
        finally:
            self._session = None
            self._shutdown_event = None
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            finally:
                loop.close()
                self._loop = None

    async def _session_runner(self) -> None:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        server_params = StdioServerParameters(
            command=self.python_executable,
            args=["-u", str(self.server_script)],
            env=self._build_server_env(),
            cwd=str(self.server_script.parent),
        )

        # Importante: entrar e sair de stdio_client e ClientSession na MESMA Task evita
        # erros de cancel scope do anyio durante o encerramento.
        async with stdio_client(server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools_result = await session.list_tools()
                raw_tools = getattr(tools_result, "tools", []) or []

                decls = [mcp_tool_to_ze_declaration(t) for t in raw_tools]
                decls = [d for d in decls if d.get("name")]

                self._tool_declarations = decls
                self._tool_names = {d["name"] for d in decls}
                self._session = session
                self._shutdown_event = asyncio.Event()
                self._ready_event.set()

                await self._shutdown_event.wait()

    def list_tool_declarations(self) -> list[dict[str, Any]]:
        """Retorna as ferramentas do servidor MCP já convertidas para Function Calling do Zé."""
        if not self._ensure_connected():
            return []
        return copy.deepcopy(self._tool_declarations)

    def has_tool(self, name: str) -> bool:
        if not name:
            return False
        if not self._tool_names and not self._closed:
            self._ensure_connected()
        return name in self._tool_names

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """Executa uma ferramenta remota no servidor MCP via JSON-RPC sobre stdio."""
        with self._lock:
            if not self._ensure_connected():
                return {
                    "ok": False,
                    "error": "Servidor MCP do Obsidian indisponível no momento.",
                }
            loop = self._loop
            session = self._session

        assert loop is not None and session is not None
        try:
            fut = asyncio.run_coroutine_threadsafe(
                session.call_tool(name, arguments or {}),
                loop,
            )
            call_result = fut.result(timeout=timeout)
        except Exception as exc:
            log.warning("Erro na chamada MCP '%s' (%s) — tentando reconectar 1x.", name, exc)
            with self._lock:
                self._cleanup_thread_unlocked()
                if not self._ensure_connected():
                    return {"ok": False, "error": f"Falha ao comunicar com servidor MCP: {exc}"}
                loop = self._loop
                session = self._session
            assert loop is not None and session is not None
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    session.call_tool(name, arguments or {}),
                    loop,
                )
                call_result = fut.result(timeout=timeout)
            except Exception as retry_exc:
                return {"ok": False, "error": f"Erro ao executar ferramenta MCP '{name}': {retry_exc}"}

        is_err = bool(
            getattr(call_result, "is_error", False)
            or getattr(call_result, "isError", False)
        )
        blocks = getattr(call_result, "content", None) or []
        texts: list[str] = []
        for block in blocks:
            txt = getattr(block, "text", None)
            if txt is not None:
                texts.append(str(txt))
            elif isinstance(block, dict) and "text" in block:
                texts.append(str(block["text"]))

        joined = "\n".join(t for t in texts if t).strip()
        if is_err:
            return {"ok": False, "error": joined or f"Erro retornado pela ferramenta MCP '{name}'."}

        if joined:
            try:
                parsed = json.loads(joined)
                if isinstance(parsed, dict):
                    parsed.setdefault("ok", "error" not in parsed)
                    return parsed
            except json.JSONDecodeError:
                pass

        structured = getattr(call_result, "structured_content", None) or getattr(
            call_result, "structuredContent", None
        )
        if isinstance(structured, dict):
            out = dict(structured)
            out.setdefault("ok", "error" not in out)
            return out

        return {"ok": True, "result": joined}

    def _cleanup_thread_unlocked(self) -> None:
        loop = self._loop
        shutdown_ev = self._shutdown_event
        thread = self._thread

        if loop is not None and shutdown_ev is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(shutdown_ev.set)
            except RuntimeError:
                pass

        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)

        self._session = None
        self._shutdown_event = None
        self._thread = None
        self._loop = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cleanup_thread_unlocked()
