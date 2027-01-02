"""Cliente MCP dinâmico e sob demanda para o "Modo Faz Tudo" do assistente Zé.

Lê servidores externos de ``data/mcp_servers.json`` no formato compatível com
Antigravity / Claude Desktop:

    {
      "mcpServers": {
        "nome": {
          "command": "...",
          "args": ["..."],
          "env": {"CHAVE": "VALOR"}
        },
        "remoto": {
          "url": "http://127.0.0.1:8000/sse"
        }
      }
    }

Mantém um event loop ``asyncio`` em uma thread dedicada em segundo plano enquanto
o "Modo Faz Tudo" estiver ativo, preservando as sessões abertas e encerrando
todos os subprocessos de forma limpa ao desativar.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import threading
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from agent.config import DATA_DIR
from agent.win32_native import hidden_subprocess_flags

log = logging.getLogger(__name__)

_WINDOWS_NO_WINDOW_PATCHED = False

DEFAULT_MCP_CONFIG_PATH = DATA_DIR / "mcp_servers.json"

DEFAULT_MCP_CONFIG_TEMPLATE: dict[str, Any] = {
    "_comment": (
        "Configure servidores MCP externos no formato padrao Antigravity / Claude Desktop. "
        "Exemplo stdio: {\"command\": \"npx\", \"args\": [\"-y\", \"@modelcontextprotocol/server-filesystem\", \"C:\\\\caminho\"]}. "
        "Exemplo SSE: {\"url\": \"http://127.0.0.1:8000/sse\"}."
    ),
    "mcpServers": {},
}


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", (name or "").strip()).strip("_")
    return cleaned or "server"


def _resolve_command(command: str, env: dict[str, str] | None = None) -> str:
    """Resolve executáveis no Windows (caminho completo ou .cmd/.exe via shutil.which)."""
    raw = (command or "").strip().strip('"')
    if not raw:
        return raw
    if Path(raw).is_file():
        return raw
    search_path = (env or {}).get("PATH") or os.environ.get("PATH")
    resolved = shutil.which(raw, path=search_path)
    if resolved:
        return resolved
    if os.name == "nt" and not Path(raw).suffix:
        for ext in (".cmd", ".exe", ".bat"):
            candidate = shutil.which(f"{raw}{ext}", path=search_path)
            if candidate:
                return candidate
    return raw


def _ensure_windows_no_window_patch() -> None:
    """Garante CREATE_NO_WINDOW ao iniciar subprocessos stdio MCP no Windows (sem piscar console)."""
    global _WINDOWS_NO_WINDOW_PATCHED
    if os.name != "nt" or _WINDOWS_NO_WINDOW_PATCHED:
        return
    if not hidden_subprocess_flags():
        return
    try:
        import anyio

        orig_open_process = anyio.open_process

        async def _open_process_no_window(*args: Any, **kwargs: Any) -> Any:
            kwargs["creationflags"] = hidden_subprocess_flags(int(kwargs.get("creationflags") or 0))
            return await orig_open_process(*args, **kwargs)

        anyio.open_process = _open_process_no_window  # type: ignore[assignment]
        _WINDOWS_NO_WINDOW_PATCHED = True
    except Exception as exc:
        log.debug("Não foi possível aplicar CREATE_NO_WINDOW em anyio.open_process: %s", exc)


def _get_safe_errlog(stack: AsyncExitStack) -> Any:
    """Retorna um stream de stderr válido mesmo executando via pythonw.exe (sem console)."""
    err = sys.stderr
    if err is not None:
        try:
            if err.fileno() >= 0:
                return err
        except Exception:
            pass
    return stack.enter_context(open(os.devnull, "w", encoding="utf-8"))


def ensure_mcp_config_file(config_path: Path | None = None) -> Path:
    """Garante a existência de ``data/mcp_servers.json`` com modelo inicial válido."""
    path = Path(config_path) if config_path else DEFAULT_MCP_CONFIG_PATH
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(DEFAULT_MCP_CONFIG_TEMPLATE, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return path


def read_mcp_config_text(config_path: Path | None = None) -> str:
    """Retorna o conteúdo textual atual de ``data/mcp_servers.json``."""
    path = ensure_mcp_config_file(config_path)
    return path.read_text(encoding="utf-8")


def load_mcp_config(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Carrega e retorna o dicionário ``mcpServers`` de ``data/mcp_servers.json``."""
    path = ensure_mcp_config_file(config_path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Falha ao ler %s: %s", path, exc)
        return {}

    if not isinstance(raw, dict):
        return {}
    servers = raw.get("mcpServers")
    if not isinstance(servers, dict):
        return {}

    valid: dict[str, dict[str, Any]] = {}
    for srv_name, srv_cfg in servers.items():
        if not isinstance(srv_name, str) or srv_name.startswith("_"):
            continue
        if not isinstance(srv_cfg, dict):
            continue
        if srv_cfg.get("disabled") is True:
            continue
        if srv_cfg.get("command") or srv_cfg.get("url"):
            valid[srv_name] = srv_cfg
    return valid


def save_mcp_config(json_text: str, config_path: Path | None = None) -> dict[str, Any]:
    """Valida e salva o JSON de configuração de servidores MCP em ``data/mcp_servers.json``."""
    path = Path(config_path) if config_path else DEFAULT_MCP_CONFIG_PATH
    text = (json_text or "").strip()
    if not text:
        return {"ok": False, "error": "O texto JSON está vazio."}

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"JSON inválido na linha {exc.lineno}, coluna {exc.colno}: {exc.msg}"}

    if not isinstance(parsed, dict):
        return {"ok": False, "error": "A raiz do JSON deve ser um objeto com a chave 'mcpServers'."}

    servers = parsed.get("mcpServers")
    if not isinstance(servers, dict):
        return {"ok": False, "error": "O JSON precisa conter o objeto 'mcpServers'."}

    for srv_name, srv_cfg in servers.items():
        if isinstance(srv_name, str) and srv_name.startswith("_"):
            continue
        if not isinstance(srv_cfg, dict):
            return {"ok": False, "error": f"Servidor '{srv_name}' deve ser um objeto JSON."}
        has_cmd = isinstance(srv_cfg.get("command"), str) and bool(srv_cfg["command"].strip())
        has_url = isinstance(srv_cfg.get("url"), str) and bool(srv_cfg["url"].strip())
        if not has_cmd and not has_url:
            return {
                "ok": False,
                "error": f"Servidor '{srv_name}' precisa definir 'command' (stdio) ou 'url' (SSE).",
            }
        if "args" in srv_cfg and not isinstance(srv_cfg["args"], list):
            return {"ok": False, "error": f"Campo 'args' do servidor '{srv_name}' deve ser uma lista."}
        if "env" in srv_cfg and not isinstance(srv_cfg["env"], dict):
            return {"ok": False, "error": f"Campo 'env' do servidor '{srv_name}' deve ser um objeto."}

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(parsed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"Falha ao gravar {path}: {exc}"}

    active_names = [
        k for k, v in servers.items()
        if isinstance(k, str) and not k.startswith("_") and isinstance(v, dict) and v.get("disabled") is not True
    ]
    return {
        "ok": True,
        "path": str(path),
        "servers": active_names,
        "count": len(active_names),
    }


def _sanitize_schema_for_llm(schema: Any) -> dict[str, Any]:
    """Normaliza JSON Schema de tools MCP para compatibilidade com Gemini e OpenAI/Groq."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}

    def _clean(node: Any) -> Any:
        if isinstance(node, list):
            return [_clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        allowed = {"type", "description", "properties", "required", "items", "enum"}
        for key, val in node.items():
            if key not in allowed:
                continue
            if key == "type" and isinstance(val, list):
                non_null = [t for t in val if t != "null"]
                out["type"] = non_null[0] if non_null else "string"
            elif key == "properties" and isinstance(val, dict):
                out["properties"] = {str(pk): _clean(pv) for pk, pv in val.items()}
            elif key == "items":
                out["items"] = _clean(val)
            elif key == "required" and isinstance(val, list):
                out["required"] = [str(r) for r in val]
            else:
                out[key] = val
        if "properties" in out and "type" not in out:
            out["type"] = "object"
        if out.get("type") == "array" and "items" not in out:
            out["items"] = {"type": "string"}
        return out

    cleaned = _clean(schema)
    if not isinstance(cleaned, dict):
        return {"type": "object", "properties": {}}
    cleaned.setdefault("type", "object")
    if cleaned["type"] == "object":
        cleaned.setdefault("properties", {})
    return cleaned


def _extract_mcp_result(result: Any) -> dict[str, Any]:
    """Converte o objeto ``CallToolResult`` do SDK oficial ``mcp`` em dict serializável."""
    is_error = bool(getattr(result, "isError", False))
    structured = getattr(result, "structuredContent", None)
    text_parts: list[str] = []
    media_parts: list[dict[str, Any]] = []

    for block in getattr(result, "content", None) or []:
        btype = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
        text_val = getattr(block, "text", None) if not isinstance(block, dict) else block.get("text")
        if text_val is not None:
            text_parts.append(str(text_val))
        elif btype == "image":
            mime = getattr(block, "mimeType", "image/png")
            data = getattr(block, "data", "")
            media_parts.append({"type": "image", "mime_type": mime, "bytes_b64": len(str(data or ""))})
        else:
            media_parts.append({"type": str(btype or "unknown"), "repr": str(block)[:300]})

    combined = "\n".join(p for p in text_parts if p).strip()
    if combined:
        try:
            parsed = json.loads(combined)
            if isinstance(parsed, dict):
                parsed.setdefault("ok", not is_error)
                return parsed
        except json.JSONDecodeError:
            pass

    payload: dict[str, Any] = {
        "ok": not is_error,
        "output": combined or ("Ferramenta executada sem saída textual." if not is_error else "Erro na ferramenta MCP."),
    }
    if isinstance(structured, dict):
        payload["structured"] = structured
    if media_parts:
        payload["media"] = media_parts
    if is_error:
        payload["error"] = payload["output"]
    return payload


class MCPBridgeManager:
    """Gerencia conexões persistentes com servidores MCP externos em um event loop dedicado."""

    def __init__(
        self,
        config_path: Path | None = None,
        connect_timeout: float = 20.0,
        call_timeout: float = 45.0,
    ) -> None:
        self.config_path = ensure_mcp_config_file(config_path)
        self.connect_timeout = float(connect_timeout)
        self.call_timeout = float(call_timeout)

        self._lock = threading.RLock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._active: bool = False
        self._abort_event = threading.Event()

        # Estado pertencente ao event loop
        self._server_stacks: dict[str, AsyncExitStack] = {}
        self._sessions: dict[str, Any] = {}
        self._errors: dict[str, str] = {}
        self._configured_names: list[str] = []
        # prefixed_name -> (server_name, original_tool_name, declaration_dict)
        self._tool_registry: dict[str, tuple[str, str, dict[str, Any]]] = {}

    # ------------------------------------------------------------------
    # Ciclo de vida do event loop dedicado em thread em segundo plano
    # ------------------------------------------------------------------
    def _ensure_loop_started(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                return self._loop

            ready = threading.Event()
            holder: dict[str, asyncio.AbstractEventLoop] = {}

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                holder["loop"] = loop
                ready.set()
                try:
                    loop.run_forever()
                finally:
                    try:
                        pending = asyncio.all_tasks(loop)
                        for task in pending:
                            task.cancel()
                        if pending:
                            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    except Exception:
                        pass
                    loop.close()

            t = threading.Thread(target=_runner, name="ZeMCPBridgeLoop", daemon=True)
            t.start()
            ready.wait(timeout=5.0)
            self._loop = holder["loop"]
            self._thread = t
            return self._loop

    def _run_coro(self, coro: Any, timeout: float | None = None) -> Any:
        loop = self._ensure_loop_started()
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return fut.result(timeout=timeout)
        except Exception:
            fut.cancel()
            raise

    # ------------------------------------------------------------------
    # Conexão / Desconexão sob demanda (Modo Faz Tudo)
    # ------------------------------------------------------------------
    async def _connect_one_server(self, srv_name: str, srv_cfg: dict[str, Any]) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        stack = AsyncExitStack()
        try:
            url = str(srv_cfg.get("url") or "").strip()
            if url:
                from mcp.client.sse import sse_client

                headers = srv_cfg.get("headers") if isinstance(srv_cfg.get("headers"), dict) else None
                read_stream, write_stream = await stack.enter_async_context(
                    sse_client(url, headers=headers)
                )
            else:
                _ensure_windows_no_window_patch()
                raw_command = str(srv_cfg.get("command") or "").strip()
                args = [str(a) for a in (srv_cfg.get("args") or [])]
                env = dict(os.environ)
                extra_env = srv_cfg.get("env")
                if isinstance(extra_env, dict):
                    for k, v in extra_env.items():
                        env[str(k)] = str(v)
                command = _resolve_command(raw_command, env=env)
                cwd = str(srv_cfg.get("cwd")).strip() if srv_cfg.get("cwd") else None
                params = StdioServerParameters(command=command, args=args, env=env, cwd=cwd)
                errlog = _get_safe_errlog(stack)
                read_stream, write_stream = await stack.enter_async_context(
                    stdio_client(params, errlog=errlog)
                )

            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            await asyncio.wait_for(session.initialize(), timeout=self.connect_timeout)
            tools_resp = await asyncio.wait_for(session.list_tools(), timeout=self.connect_timeout)

            srv_slug = _slugify(srv_name)
            discovered: dict[str, tuple[str, str, dict[str, Any]]] = {}
            for tool in getattr(tools_resp, "tools", None) or []:
                orig_name = str(getattr(tool, "name", "") or "").strip()
                if not orig_name:
                    continue
                prefixed = f"mcp__{srv_slug}__{_slugify(orig_name)}"
                desc = str(getattr(tool, "description", "") or f"Ferramenta MCP {orig_name} ({srv_name})").strip()
                input_schema = getattr(tool, "inputSchema", None) or {}
                decl = {
                    "name": prefixed,
                    "description": f"[MCP:{srv_name}] {desc[:240]}",
                    "parameters": _sanitize_schema_for_llm(input_schema),
                }
                discovered[prefixed] = (srv_name, orig_name, decl)

            self._server_stacks[srv_name] = stack
            self._sessions[srv_name] = session
            self._tool_registry.update(discovered)
            log.info("MCP conectado: %s (%d ferramentas)", srv_name, len(discovered))
        except Exception:
            try:
                await stack.aclose()
            except Exception:
                pass
            raise

    async def _connect_all_async(self, servers: dict[str, dict[str, Any]]) -> None:
        await self._disconnect_all_async()
        self._configured_names = list(servers.keys())
        self._errors = {}
        self._tool_registry = {}

        for srv_name, srv_cfg in servers.items():
            if self._abort_event.is_set():
                self._errors[srv_name] = "Conexão abortada pelo usuário."
                break
            try:
                await asyncio.wait_for(
                    self._connect_one_server(srv_name, srv_cfg),
                    timeout=self.connect_timeout + 5.0,
                )
            except Exception as exc:
                self._errors[srv_name] = f"{type(exc).__name__}: {exc}"
                log.error("Falha ao conectar servidor MCP '%s': %s", srv_name, exc)

    async def _disconnect_all_async(self) -> None:
        stacks = list(self._server_stacks.items())
        self._server_stacks.clear()
        self._sessions.clear()
        self._tool_registry.clear()

        for srv_name, stack in reversed(stacks):
            try:
                await asyncio.wait_for(stack.aclose(), timeout=8.0)
            except Exception as exc:
                log.debug("Erro ao encerrar servidor MCP '%s': %s", srv_name, exc)

    def connect_all(self) -> dict[str, Any]:
        """Conecta em todos os servidores configurados em ``data/mcp_servers.json``."""
        with self._lock:
            self._abort_event.clear()
            servers = load_mcp_config(self.config_path)
            self._active = True
            if not servers:
                self._configured_names = []
                self._errors = {}
                self._tool_registry = {}
                return self.get_status()

            total_timeout = max(25.0, (self.connect_timeout + 6.0) * max(1, len(servers)))
            try:
                self._run_coro(self._connect_all_async(servers), timeout=total_timeout)
            except Exception as exc:
                self._errors["_bridge"] = f"{type(exc).__name__}: {exc}"
                log.warning("Erro ao conectar ponte MCP: %s", exc)
            return self.get_status()

    def disconnect_all(self) -> dict[str, Any]:
        """Encerra todas as sessões e subprocessos MCP de forma limpa."""
        with self._lock:
            self._abort_event.set()
            self._active = False
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                try:
                    self._run_coro(self._disconnect_all_async(), timeout=15.0)
                except Exception as exc:
                    log.debug("Erro ao desconectar servidores MCP: %s", exc)
            else:
                self._server_stacks.clear()
                self._sessions.clear()
                self._tool_registry.clear()
            self._errors.clear()
            return self.get_status()

    def close(self) -> None:
        """Desconecta tudo e encerra o event loop da thread em segundo plano."""
        self.disconnect_all()
        with self._lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    def abort_current_action(self) -> None:
        """Sinaliza cancelamento para chamadas MCP em andamento."""
        self._abort_event.set()

    def reset_abort(self) -> None:
        self._abort_event.clear()

    # ------------------------------------------------------------------
    # Introspecção e Execução de Ferramentas
    # ------------------------------------------------------------------
    def get_status(self) -> dict[str, Any]:
        with self._lock:
            connected = sorted(self._sessions.keys())
            tools = sorted(self._tool_registry.keys())
            disk_servers = list(load_mcp_config(self.config_path).keys())
            all_names: list[str] = []
            for name in (*disk_servers, *self._configured_names, *connected, *self._errors.keys()):
                if name and not name.startswith("_") and name not in all_names:
                    all_names.append(name)

            tools_by_server: dict[str, list[dict[str, str]]] = {n: [] for n in all_names}
            for pref_name, (srv_name, orig_name, decl) in sorted(self._tool_registry.items()):
                tools_by_server.setdefault(srv_name, []).append(
                    {
                        "name": orig_name,
                        "prefixed": pref_name,
                        "description": str(decl.get("description") or "").replace(f"[MCP:{srv_name}] ", "", 1),
                    }
                )

            servers_detail = []
            for srv_name in all_names:
                is_conn = srv_name in self._sessions
                err_msg = self._errors.get(srv_name, "")
                status = "connected" if is_conn else ("error" if err_msg else "disconnected")
                servers_detail.append(
                    {
                        "name": srv_name,
                        "connected": is_conn,
                        "status": status,
                        "error": err_msg,
                        "tools": tools_by_server.get(srv_name, []),
                    }
                )

            return {
                "ok": True,
                "active": self._active,
                "config_path": str(self.config_path),
                "configured_servers": all_names,
                "connected_servers": connected,
                "servers": servers_detail,
                "tool_count": len(tools),
                "tools": tools,
                "errors": dict(self._errors),
            }

    def list_tools(self) -> list[dict[str, Any]]:
        """Retorna as declarações de ferramentas MCP no formato usado pelo ``brain.py``."""
        with self._lock:
            if not self._active:
                return []
            return [entry[2] for entry in self._tool_registry.values()]

    def has_tool(self, prefixed_name: str) -> bool:
        with self._lock:
            return self._active and prefixed_name in self._tool_registry

    async def _call_tool_async(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        timeout: float,
        abort_flag: threading.Event | None,
    ) -> dict[str, Any]:
        session = self._sessions.get(server_name)
        if session is None:
            return {"ok": False, "error": f"Servidor MCP '{server_name}' não está conectado."}

        task = asyncio.create_task(session.call_tool(tool_name, arguments=arguments or {}))
        deadline = asyncio.get_running_loop().time() + max(1.0, float(timeout))
        try:
            while not task.done():
                if self._abort_event.is_set() or (abort_flag is not None and abort_flag.is_set()):
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                    return {
                        "ok": False,
                        "cancelled": True,
                        "message": f"Execução da ferramenta MCP '{tool_name}' cancelada.",
                    }
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                    return {
                        "ok": False,
                        "error": f"Timeout ({timeout:.0f}s) ao executar '{tool_name}' no servidor MCP '{server_name}'.",
                    }
                await asyncio.wait({task}, timeout=min(0.15, remaining))

            result = task.result()
            return _extract_mcp_result(result)
        except asyncio.CancelledError:
            return {
                "ok": False,
                "cancelled": True,
                "message": f"Execução da ferramenta MCP '{tool_name}' cancelada.",
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Falha na ferramenta MCP '{server_name}.{tool_name}': {exc}",
            }

    def call_tool(
        self,
        prefixed_name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float | None = None,
        abort_flag: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Executa uma ferramenta MCP pelo nome prefixado ``mcp__<servidor>__<tool>``."""
        with self._lock:
            if not self._active:
                return {
                    "ok": False,
                    "requires_full_control": True,
                    "error": "Modo Faz Tudo desligado. Ative o botão 'Modo Faz Tudo' no painel para usar ferramentas MCP.",
                }
            entry = self._tool_registry.get(prefixed_name)
            if entry is None:
                return {"ok": False, "error": f"Ferramenta MCP não encontrada: {prefixed_name}"}
            server_name, tool_name, _decl = entry

        if self._abort_event.is_set() or (abort_flag is not None and abort_flag.is_set()):
            return {"ok": False, "cancelled": True, "message": "Ação abortada antes de executar."}

        eff_timeout = float(timeout or self.call_timeout)
        try:
            return self._run_coro(
                self._call_tool_async(server_name, tool_name, arguments or {}, eff_timeout, abort_flag),
                timeout=eff_timeout + 5.0,
            )
        except TimeoutError:
            return {
                "ok": False,
                "error": f"Timeout ({eff_timeout:.0f}s) aguardando resposta de '{prefixed_name}'.",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Erro ao chamar '{prefixed_name}': {exc}"}
