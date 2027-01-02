"""Analisador e Programador Clean Code ativo com backup, validação e rollback.

- Modo somente leitura (``analyze_clean_code``): funciona sempre, mesmo com o
  "Modo Faz Tudo" desligado. Detecta duplicidades, funções longas, arquivos
  extensos e code smells comuns.
- Modo ativo (``refactor_clean_code``): só executa quando o "Modo Faz Tudo"
  estiver ATIVO. Faz backup datado em ``data/backups/<projeto>_<timestamp>/``,
  gera a refatoração Clean Code via provedor ativo em ``llm_providers.py``,
  valida automaticamente (``python -m py_compile`` / ``node --check``) e
  restaura o backup na hora se a validação falhar.
- Rollback imediato (``rollback_last_refactor``): restaura os arquivos do
  último backup registrado no manifesto.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from agent.config import DATA_DIR
from agent.win32_native import hidden_subprocess_flags

from .config import ZeConfig
from .llm_providers import ProviderSpec, get_provider_manager

log = logging.getLogger(__name__)

BACKUPS_DIR = DATA_DIR / "backups"
LAST_REFACTOR_MANIFEST = BACKUPS_DIR / "last_refactor.json"
_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

_CODE_EXTS = frozenset({".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"})
_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
        ".next",
        ".pytest_cache",
        ".mypy_cache",
        "backups",
    }
)
_SENSITIVE_NAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        "auth.json",
        "id_rsa",
        "id_ed25519",
    }
)
_SENSITIVE_EXTS = frozenset({".pem", ".key", ".pfx", ".p12", ".kdbx", ".dpapi", ".encvault"})


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


def _compact_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _norm(text))


def _is_sensitive_file(path: Path) -> bool:
    low = path.name.lower()
    if low in _SENSITIVE_NAMES or low.startswith(".env."):
        return True
    if path.suffix.lower() in _SENSITIVE_EXTS:
        return True
    return False


def _discover_projects() -> list[Path]:
    """Localiza pastas de projetos no Desktop (até 2 níveis) e no diretório atual."""
    desktop = Path.home() / "Desktop"
    projects: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        if not rp.is_dir():
            return
        key = str(rp).lower()
        if key not in seen:
            seen.add(key)
            projects.append(rp)

    _add(Path.cwd())
    if desktop.exists():
        try:
            for child in sorted(desktop.iterdir()):
                if not child.is_dir() or child.name.lower() in _IGNORED_DIRS or child.name.startswith("."):
                    continue
                _add(child)
                try:
                    for sub in sorted(child.iterdir()):
                        if sub.is_dir() and sub.name.lower() not in _IGNORED_DIRS and not sub.name.startswith("."):
                            if (sub / ".git").exists() or (sub / "package.json").exists() or (sub / "requirements.txt").exists():
                                _add(sub)
                except OSError:
                    continue
        except OSError:
            pass
    return projects


def resolve_project_dir(project_name: str) -> tuple[Path | None, list[str]]:
    """Resolve o diretório de um projeto pelo nome falado ou caminho direto."""
    raw = (project_name or "").strip().strip('"').strip("'")
    if raw:
        direct = Path(raw).expanduser()
        if direct.is_dir():
            return direct.resolve(), [direct.name]

    projects = _discover_projects()
    names = [p.name for p in projects]
    if not raw:
        return Path.cwd().resolve(), names

    norm_q = _norm(raw)
    key_q = _compact_key(raw)
    alt_keys = {key_q}
    if key_q in {"candinvest", "candivest", "candiveste"}:
        alt_keys.update({"candinvest", "candivest"})

    for proj in projects:
        if _norm(proj.name) == norm_q or _compact_key(proj.name) in alt_keys:
            return proj, names

    if len(key_q) >= 3:
        for proj in projects:
            pk = _compact_key(proj.name)
            if key_q in pk or pk in key_q:
                return proj, names

    return None, names


def resolve_target_file(project_dir: Path, target_file: str) -> Path | None:
    """Resolve ``target_file`` de forma segura dentro de ``project_dir``."""
    raw = (target_file or "").strip().strip('"').strip("'")
    if not raw:
        return None

    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = project_dir / raw
    try:
        resolved = candidate.resolve()
        proj_resolved = project_dir.resolve()
    except OSError:
        return None

    # Garante que o arquivo pertence ao projeto alvo
    if resolved != proj_resolved and proj_resolved not in resolved.parents:
        return None
    if resolved.is_file():
        return resolved

    # Busca por nome de arquivo único dentro do projeto (ex: "brain.py" -> "ze_assistant/brain.py")
    needle = raw.replace("\\", "/").lower()
    matches: list[Path] = []
    for item in project_dir.rglob("*"):
        if any(part.lower() in _IGNORED_DIRS for part in item.parts):
            continue
        if not item.is_file():
            continue
        rel = item.relative_to(project_dir).as_posix().lower()
        if rel == needle or item.name.lower() == needle or rel.endswith("/" + needle):
            matches.append(item.resolve())
    if len(matches) == 1:
        return matches[0]
    return None


def _collect_project_code_files(project_dir: Path, max_files: int = 80) -> list[Path]:
    files: list[Path] = []
    for item in sorted(project_dir.rglob("*")):
        if any(part.lower() in _IGNORED_DIRS for part in item.parts):
            continue
        if not item.is_file() or item.suffix.lower() not in _CODE_EXTS:
            continue
        if _is_sensitive_file(item):
            continue
        files.append(item)
        if len(files) >= max_files:
            break
    return files


def _find_duplicate_blocks(lines: list[str], window: int = 6) -> list[dict[str, Any]]:
    """Detecta blocos repetidos de código (normalizando espaços) no mesmo arquivo."""
    normalized: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, start=1):
        stripped = re.sub(r"\s+", " ", line.strip())
        if not stripped or stripped.startswith(("#", "//", "/*", "*", '"""', "'''")):
            continue
        normalized.append((idx, stripped))

    if len(normalized) < window * 2:
        return []

    seen: dict[str, list[int]] = defaultdict(list)
    for i in range(len(normalized) - window + 1):
        chunk = "\n".join(text for _, text in normalized[i : i + window])
        if len(chunk) < 80:
            continue
        digest = hashlib.sha1(chunk.encode("utf-8")).hexdigest()[:12]
        start_line = normalized[i][0]
        if not seen[digest] or (start_line - seen[digest][-1]) >= window:
            seen[digest].append(start_line)

    duplicates: list[dict[str, Any]] = []
    for positions in seen.values():
        if len(positions) >= 2:
            duplicates.append({"lines": positions[:6], "occurrences": len(positions)})
    return duplicates[:10]


def _analyze_python_file(path: Path, source: str) -> dict[str, Any]:
    lines = source.splitlines()
    smells: list[str] = []
    long_functions: list[dict[str, Any]] = []
    duplicate_blocks = _find_duplicate_blocks(lines)

    if len(lines) > 500:
        smells.append(f"Arquivo extenso ({len(lines)} linhas) — considere dividir responsabilidades.")

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        smells.append(f"Erro de sintaxe na linha {exc.lineno}: {exc.msg}")
        return {
            "file": path.name,
            "lines": len(lines),
            "smells": smells,
            "long_functions": long_functions,
            "duplicate_blocks": duplicate_blocks,
        }

    bare_excepts = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
            fn_len = max(1, end_ln - node.lineno + 1)
            arg_count = len(node.args.args) + len(node.args.kwonlyargs)
            if fn_len > 60:
                long_functions.append({"name": node.name, "lineno": node.lineno, "lines": fn_len})
            if arg_count > 6:
                smells.append(f"Função '{node.name}' (L{node.lineno}) tem {arg_count} parâmetros.")
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            bare_excepts += 1

    if bare_excepts:
        smells.append(f"{bare_excepts} bloco(s) 'except:' genérico(s) sem tipo de exceção.")
    if duplicate_blocks:
        smells.append(f"{len(duplicate_blocks)} bloco(s) de código duplicado(s) detectado(s).")
    if long_functions:
        top_fns = ", ".join(f"{f['name']} ({f['lines']}L)" for f in long_functions[:4])
        smells.append(f"Funções longas (>60 linhas): {top_fns}.")

    return {
        "file": path.name,
        "lines": len(lines),
        "smells": smells,
        "long_functions": long_functions[:10],
        "duplicate_blocks": duplicate_blocks,
    }


def _analyze_generic_file(path: Path, source: str) -> dict[str, Any]:
    lines = source.splitlines()
    smells: list[str] = []
    duplicate_blocks = _find_duplicate_blocks(lines)

    if len(lines) > 500:
        smells.append(f"Arquivo extenso ({len(lines)} linhas).")
    if duplicate_blocks:
        smells.append(f"{len(duplicate_blocks)} bloco(s) de código duplicado(s) detectado(s).")
    todo_count = sum(1 for ln in lines if re.search(r"\b(TODO|FIXME|HACK)\b", ln))
    if todo_count >= 3:
        smells.append(f"{todo_count} marcadores TODO/FIXME/HACK pendentes.")

    return {
        "file": path.name,
        "lines": len(lines),
        "smells": smells,
        "long_functions": [],
        "duplicate_blocks": duplicate_blocks,
    }


def _strip_code_fences(raw_text: str) -> str:
    text = (raw_text or "").strip()
    m = re.search(r"```(?:[a-zA-Z0-9_+-]+)?\s*\n(.*?)```", text, flags=re.DOTALL)
    if m:
        return m.group(1).rstrip() + "\n"
    return text.rstrip() + "\n" if text else ""


def validate_code_file(path: Path) -> tuple[bool, str]:
    """Valida sintaxe após edição (``py_compile`` para ``.py``, ``node --check`` para ``.js``)."""
    ext = path.suffix.lower()
    creationflags = hidden_subprocess_flags()

    if ext == ".py":
        proc = subprocess.run(
            [sys.executable, "-m", "py_compile", str(path)],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=creationflags,
        )
        if proc.returncode == 0:
            return True, "py_compile OK"
        err = (proc.stderr or proc.stdout or "Falha no py_compile").strip()
        return False, err[:400]

    if ext in {".js", ".mjs", ".cjs"}:
        node_bin = shutil.which("node")
        if not node_bin:
            return True, "node indisponível no PATH (validação pulada)"
        proc = subprocess.run(
            [node_bin, "--check", str(path)],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=creationflags,
        )
        if proc.returncode == 0:
            return True, "node --check OK"
        err = (proc.stderr or proc.stdout or "Falha no node --check").strip()
        return False, err[:400]

    return True, f"Sem validador nativo para {ext}"


class CodeReviewer:
    """Análise Clean Code (somente leitura) + Refatoração ativa com backup e rollback."""

    def __init__(self, config: ZeConfig) -> None:
        self.config = config
        self.providers = get_provider_manager(config)
        self._client = httpx.Client(timeout=60.0)

    def close(self) -> None:
        self._client.close()

    # ------------------------------------------------------------------
    # 1. Análise somente leitura (sempre disponível)
    # ------------------------------------------------------------------
    def analyze_clean_code(self, project_name: str, target_file: str = "") -> dict[str, Any]:
        proj_dir, available = resolve_project_dir(project_name)
        if proj_dir is None:
            avail_txt = f" Projetos disponíveis: {', '.join(available[:8])}." if available else ""
            return {
                "ok": False,
                "error": f"Não encontrei o projeto '{project_name}'.{avail_txt}",
                "available_projects": available[:10],
            }

        files_to_scan: list[Path] = []
        if target_file:
            resolved = resolve_target_file(proj_dir, target_file)
            if resolved is None:
                return {
                    "ok": False,
                    "project": proj_dir.name,
                    "error": f"Arquivo '{target_file}' não encontrado no projeto '{proj_dir.name}'.",
                }
            if _is_sensitive_file(resolved):
                return {"ok": False, "error": "Arquivo confidencial bloqueado por segurança."}
            files_to_scan = [resolved]
        else:
            files_to_scan = _collect_project_code_files(proj_dir, max_files=60)

        reports: list[dict[str, Any]] = []
        total_smells = 0
        total_dups = 0
        for fpath in files_to_scan:
            try:
                src = fpath.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rep = _analyze_python_file(fpath, src) if fpath.suffix.lower() == ".py" else _analyze_generic_file(fpath, src)
            rep["relative_path"] = fpath.relative_to(proj_dir).as_posix()
            if rep["smells"] or target_file:
                reports.append(rep)
            total_smells += len(rep["smells"])
            total_dups += len(rep["duplicate_blocks"])

        reports.sort(key=lambda r: (len(r["duplicate_blocks"]), len(r["smells"]), r["lines"]), reverse=True)
        top_reports = reports[:8]

        if not top_reports or total_smells == 0:
            spoken = (
                f"Analisei {len(files_to_scan)} arquivo(s) em {proj_dir.name} e não encontrei "
                "duplicidades relevantes nem code smells críticos."
            )
        else:
            lead = top_reports[0]
            spoken = (
                f"Analisei {len(files_to_scan)} arquivo(s) em {proj_dir.name}: encontrei {total_smells} ponto(s) "
                f"de melhoria e {total_dups} bloco(s) duplicado(s). Destaque em {lead['relative_path']} "
                f"({'; '.join(lead['smells'][:2])})."
            )

        return {
            "ok": True,
            "mode": "read_only",
            "project": proj_dir.name,
            "scanned_files": len(files_to_scan),
            "total_smells": total_smells,
            "total_duplicates": total_dups,
            "findings": top_reports,
            "spoken_text": spoken,
        }

    # ------------------------------------------------------------------
    # 2. Backup e Rollback
    # ------------------------------------------------------------------
    def _create_backup(self, project_dir: Path, files: list[Path], instruction: str) -> dict[str, Any]:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_proj = re.sub(r"[^a-zA-Z0-9_-]+", "_", project_dir.name).strip("_") or "projeto"
        backup_dir = BACKUPS_DIR / f"{safe_proj}_{ts}"
        backup_dir.mkdir(parents=True, exist_ok=True)

        entries: list[dict[str, str]] = []
        for fpath in files:
            rel = fpath.relative_to(project_dir).as_posix()
            dest = backup_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fpath, dest)
            entries.append(
                {
                    "original_path": str(fpath.resolve()),
                    "relative_path": rel,
                    "backup_path": str(dest.resolve()),
                }
            )

        manifest = {
            "timestamp": ts,
            "project": project_dir.name,
            "project_dir": str(project_dir.resolve()),
            "backup_dir": str(backup_dir.resolve()),
            "instruction": instruction,
            "files": entries,
        }
        (backup_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
        LAST_REFACTOR_MANIFEST.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return manifest

    @staticmethod
    def _restore_manifest(manifest: dict[str, Any]) -> list[str]:
        restored: list[str] = []
        for entry in manifest.get("files") or []:
            bkp = Path(entry["backup_path"])
            orig = Path(entry["original_path"])
            if bkp.is_file():
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bkp, orig)
                restored.append(entry.get("relative_path") or orig.name)
        return restored

    def rollback_last_refactor(self) -> dict[str, Any]:
        """Desfaz imediatamente a última refatoração restaurando os arquivos do backup."""
        if not LAST_REFACTOR_MANIFEST.is_file():
            return {
                "ok": False,
                "error": "Não há nenhuma refatoração recente registrada para desfazer.",
            }
        try:
            manifest = json.loads(LAST_REFACTOR_MANIFEST.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": f"Falha ao ler manifesto de backup: {exc}"}

        restored = self._restore_manifest(manifest)
        if not restored:
            return {"ok": False, "error": "Os arquivos do último backup não foram encontrados no disco."}

        proj = manifest.get("project") or "projeto"
        spoken = (
            f"Rollback concluído no projeto {proj}: restaurei {', '.join(restored[:4])} "
            f"a partir do backup {manifest.get('timestamp')}."
        )
        return {
            "ok": True,
            "project": proj,
            "backup_dir": manifest.get("backup_dir"),
            "restored_files": restored,
            "spoken_text": spoken,
        }

    # ------------------------------------------------------------------
    # 3. Chamada ao provedor ativo em llm_providers.py para refatoração
    # ------------------------------------------------------------------
    def _request_clean_code_refactor(
        self,
        rel_path: str,
        source: str,
        analysis: dict[str, Any],
        instruction: str,
    ) -> tuple[bool, str, str]:
        candidates = self.providers.get_ordered_candidates()
        if not candidates:
            return False, "", "Nenhum provedor de IA configurado no .env para gerar refatoração."

        smells_summary = "; ".join(analysis.get("smells") or ["Melhorar legibilidade e remover duplicidades."])
        sys_prompt = (
            "Você é um engenheiro especialista em Clean Code. "
            "Refatore o arquivo fornecido removendo duplicações, extraindo helpers limpos e melhorando legibilidade, "
            "PRESERVANDO 100% do comportamento, assinaturas públicas, imports necessários e compatibilidade. "
            "Retorne APENAS o código-fonte completo final dentro de um único bloco de código markdown, sem explicações extras."
        )
        user_prompt = (
            f"Arquivo: {rel_path}\n"
            f"Achados estáticos: {smells_summary}\n"
            f"Instrução adicional: {instruction or 'Aplicar Clean Code, remover duplicidades e manter comportamento idêntico.'}\n\n"
            f"Código atual:\n```\n{source}\n```"
        )

        last_err = "Falha desconhecida ao chamar provedor LLM."
        for spec, model_id, api_key in candidates:
            try:
                if spec.protocol == "gemini":
                    raw = self._call_gemini_refactor(model_id, api_key, sys_prompt, user_prompt)
                else:
                    raw = self._call_openai_compat_refactor(spec, model_id, api_key, sys_prompt, user_prompt)
                code = _strip_code_fences(raw)
                if len(code.strip()) < max(20, int(len(source.strip()) * 0.2)):
                    last_err = f"Resposta de {spec.provider_id} parece truncada ou vazia."
                    continue
                self.providers.clear_cooldown(spec.provider_id)
                return True, code, f"{spec.provider_id}:{model_id}"
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429:
                    self.providers.mark_rate_limited(spec.provider_id, cooldown_sec=60.0)
                last_err = f"{spec.provider_id} HTTP {exc.response.status_code}"
            except Exception as exc:
                last_err = f"{spec.provider_id}: {exc}"

        return False, "", last_err

    def _call_gemini_refactor(self, model_id: str, api_key: str, sys_prompt: str, user_prompt: str) -> str:
        url = f"{_GEMINI_BASE_URL}/{model_id}:generateContent"
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.15, "maxOutputTokens": 8192},
        }
        resp = self._client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        parts = (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
        return "\n".join(str(p.get("text", "")) for p in parts if "text" in p)

    def _call_openai_compat_refactor(
        self, spec: ProviderSpec, model_id: str, api_key: str, sys_prompt: str, user_prompt: str
    ) -> str:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            **dict(spec.extra_headers),
        }
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if model_id.lower().startswith(("o1", "o3", "o4", "gpt-5")):
            payload["max_completion_tokens"] = 8192
        else:
            payload["temperature"] = 0.15
            payload["max_tokens"] = 8192
        resp = self._client.post(spec.chat_url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        msg = ((data.get("choices") or [{}])[0]).get("message") or {}
        return str(msg.get("content") or "")

    # ------------------------------------------------------------------
    # 4. Refatoração Clean Code ativa (exige full_control_mode=True)
    # ------------------------------------------------------------------
    def refactor_clean_code(
        self,
        project_name: str,
        target_file: str,
        instruction: str = "",
        full_control_mode: bool = False,
    ) -> dict[str, Any]:
        if not full_control_mode:
            return {
                "ok": False,
                "requires_full_control": True,
                "error": "Modo Faz Tudo desligado.",
                "spoken_text": (
                    "Para refatorar e editar código automaticamente, ative primeiro o botão Modo Faz Tudo no painel."
                ),
            }

        proj_dir, available = resolve_project_dir(project_name)
        if proj_dir is None:
            avail_txt = f" Projetos disponíveis: {', '.join(available[:8])}." if available else ""
            return {
                "ok": False,
                "error": f"Não encontrei o projeto '{project_name}'.{avail_txt}",
                "available_projects": available[:10],
            }

        resolved = resolve_target_file(proj_dir, target_file)
        if resolved is None:
            return {
                "ok": False,
                "project": proj_dir.name,
                "error": f"Arquivo '{target_file}' não encontrado dentro do projeto '{proj_dir.name}'.",
            }
        if _is_sensitive_file(resolved):
            return {"ok": False, "error": "Refatoração bloqueada em arquivo confidencial."}
        if resolved.stat().st_size > 200_000:
            return {
                "ok": False,
                "error": "Arquivo muito grande (>200 KB) para refatoração integral segura em uma passada.",
            }

        original_source = resolved.read_text(encoding="utf-8", errors="replace")
        rel_path = resolved.relative_to(proj_dir).as_posix()
        analysis = (
            _analyze_python_file(resolved, original_source)
            if resolved.suffix.lower() == ".py"
            else _analyze_generic_file(resolved, original_source)
        )

        manifest = self._create_backup(proj_dir, [resolved], instruction=instruction)

        ok_llm, new_code, provider_used = self._request_clean_code_refactor(
            rel_path=rel_path,
            source=original_source,
            analysis=analysis,
            instruction=instruction,
        )
        if not ok_llm:
            return {
                "ok": False,
                "project": proj_dir.name,
                "file": rel_path,
                "backup_dir": manifest["backup_dir"],
                "error": f"Falha ao gerar refatoração: {provider_used}",
            }

        try:
            resolved.write_text(new_code, encoding="utf-8")
        except OSError as exc:
            self._restore_manifest(manifest)
            return {"ok": False, "error": f"Falha ao gravar arquivo refatorado (backup restaurado): {exc}"}

        valid_ok, valid_msg = validate_code_file(resolved)
        if not valid_ok:
            self._restore_manifest(manifest)
            return {
                "ok": False,
                "rolled_back": True,
                "project": proj_dir.name,
                "file": rel_path,
                "backup_dir": manifest["backup_dir"],
                "validation_error": valid_msg,
                "error": f"Validação falhou após refatoração ({valid_msg}). Backup restaurado automaticamente.",
                "spoken_text": (
                    f"A validação de {resolved.name} falhou após a refatoração, então restaurei o backup "
                    f"automaticamente para proteger seu projeto."
                ),
            }

        after_lines = len(new_code.splitlines())
        before_lines = len(original_source.splitlines())
        spoken = (
            f"Refatoração Clean Code aplicada em {rel_path} do projeto {proj_dir.name} "
            f"({before_lines} para {after_lines} linhas) e validada com sucesso. "
            "Backup salvo caso queira desfazer."
        )
        return {
            "ok": True,
            "project": proj_dir.name,
            "file": rel_path,
            "provider": provider_used,
            "backup_dir": manifest["backup_dir"],
            "validation": valid_msg,
            "lines_before": before_lines,
            "lines_after": after_lines,
            "smells_before": analysis.get("smells") or [],
            "spoken_text": spoken,
        }
