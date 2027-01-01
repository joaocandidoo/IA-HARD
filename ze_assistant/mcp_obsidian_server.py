"""Servidor MCP local para integração segura do assistente Zé com o Obsidian.

Características:
- Usa o SDK oficial `mcp` em Python (`FastMCP` / `MCPServer` compatível com mcp 1.x e 2.x) via transporte `stdio`.
- Restringe 100% das leituras, buscas e gravações à subpasta `Historico-IA` dentro do cofre do Obsidian.
- Bloqueia rigorosamente qualquer tentativa de Path Traversal (`..`, `/`, `\\`, `:`, symlinks).
- Exponibiliza 3 ferramentas MCP:
  1. `salvar_conversa(titulo, resumo, conteudo_completo, tags)`
  2. `buscar_conversas(termo)`
  3. `ler_conversa(nome_arquivo)`
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

# Em transporte stdio, NADA além do JSON-RPC do protocolo MCP pode ir para stdout.
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("mcp_obsidian_server")

try:
    # SDK oficial mcp >= 2.0 (onde FastMCP foi renomeado para MCPServer mantendo a mesma API)
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    # Compatibilidade com SDK oficial mcp 1.x
    from mcp.server.fastmcp import FastMCP  # type: ignore[no-redef]

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"

# Caminho padrão do cofre do usuário (pode ser sobrescrito via OBSIDIAN_VAULT_PATH no .env ou ambiente)
DEFAULT_VAULT_PATH = Path(r"C:\Users\Joao Candido\Documents\Obsidian Vault")
HISTORICO_SUBFOLDER = "Historico-IA"

_MAX_SEARCH_RESULTS = 8
_MAX_SNIPPET_CHARS = 240

_PT_STOPWORDS: frozenset[str] = frozenset(
    {
        "de",
        "da",
        "do",
        "das",
        "dos",
        "em",
        "no",
        "na",
        "nos",
        "nas",
        "um",
        "uma",
        "uns",
        "umas",
        "para",
        "pra",
        "pro",
        "por",
        "com",
        "sem",
        "sobre",
        "que",
        "como",
        "qual",
        "quais",
        "conversa",
        "conversas",
        "nota",
        "notas",
        "historico",
        "obsidian",
    }
)


def _load_dotenv_if_needed(path: Path = ENV_PATH) -> None:
    """Carrega variáveis do .env caso OBSIDIAN_VAULT_PATH ainda não esteja no ambiente."""
    if os.getenv("OBSIDIAN_VAULT_PATH") or not path.exists():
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
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def get_vault_path() -> Path:
    """Retorna o caminho configurado para o cofre do Obsidian."""
    _load_dotenv_if_needed()
    raw = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_VAULT_PATH


def get_historico_dir(vault_override: Path | None = None) -> Path:
    """Garante que a subpasta exclusiva `Historico-IA` exista dentro do cofre e valida symlinks."""
    raw_vault = (vault_override or get_vault_path()).expanduser()
    if not raw_vault.exists() or not raw_vault.is_dir():
        raise FileNotFoundError(
            f"Cofre do Obsidian não encontrado em '{raw_vault}'. Verifique OBSIDIAN_VAULT_PATH."
        )

    vault_root = raw_vault.resolve()
    raw_hist = vault_root / HISTORICO_SUBFOLDER
    if raw_hist.exists() and raw_hist.is_symlink():
        raise PermissionError("Bloqueado por segurança: a pasta Historico-IA não pode ser um symlink.")

    raw_hist.mkdir(parents=True, exist_ok=True)
    hist_dir = raw_hist.resolve()

    try:
        rel = hist_dir.relative_to(vault_root)
    except ValueError as exc:
        raise PermissionError("Bloqueado por segurança: Historico-IA aponta para fora do cofre.") from exc

    if rel != Path(HISTORICO_SUBFOLDER) or hist_dir.parent != vault_root:
        raise PermissionError("Bloqueado por segurança: estrutura inválida para Historico-IA.")

    return hist_dir


def resolve_safe_note_path(nome_arquivo: str, vault_override: Path | None = None) -> Path:
    """Valida e resolve um nome de arquivo `.md` estritamente dentro de `Historico-IA`."""
    hist_dir = get_historico_dir(vault_override)
    raw = (nome_arquivo or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Nome de arquivo vazio ou inválido.")

    # Aceita opcionalmente o prefixo exato "Historico-IA/<arquivo>.md" vindo do LLM,
    # mas rejeita qualquer outro separador de diretório, drive ou '..'.
    prefix_fwd = f"{HISTORICO_SUBFOLDER.lower()}/"
    prefix_bwd = f"{HISTORICO_SUBFOLDER.lower()}\\"
    raw_low = raw.lower()
    if raw_low.startswith(prefix_fwd):
        raw = raw[len(prefix_fwd) :].strip()
    elif raw_low.startswith(prefix_bwd):
        raw = raw[len(prefix_bwd) :].strip()

    if (
        not raw
        or "/" in raw
        or "\\" in raw
        or ":" in raw
        or ".." in raw
        or raw in {".", ".."}
    ):
        raise PermissionError(
            "Acesso negado: tentativa de path traversal ou acesso fora da pasta exclusiva 'Historico-IA'."
        )

    if not raw.lower().endswith(".md"):
        raw = f"{raw}.md"

    raw_candidate = hist_dir / raw
    if raw_candidate.exists() and raw_candidate.is_symlink():
        raise PermissionError("Acesso negado: symlinks não são permitidos em Historico-IA.")

    candidate = raw_candidate.resolve()
    try:
        rel = candidate.relative_to(hist_dir)
    except ValueError as exc:
        raise PermissionError(
            "Acesso negado: o caminho resolvido escapa da pasta 'Historico-IA'."
        ) from exc

    if candidate.parent != hist_dir or len(rel.parts) != 1:
        raise PermissionError(
            "Acesso negado: subpastas ou caminhos fora de 'Historico-IA' são bloqueados."
        )

    return candidate


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _norm_search(text: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(text).lower()).strip()


def slugify_title(titulo: str, max_len: int = 60) -> str:
    """Converte um título livre em slug seguro `titulo-slug` para nome de arquivo."""
    ascii_text = _strip_accents(titulo or "").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if len(slug) > max_len:
        cut = slug[:max_len].rsplit("-", 1)[0]
        slug = (cut if len(cut) >= 12 else slug[:max_len]).strip("-")
    return slug or "conversa"


def sanitize_obsidian_tags(tags: list[str] | str | None) -> list[str]:
    """Normaliza tags para o padrão válido de YAML Frontmatter (Properties) do Obsidian."""
    if tags is None:
        raw_items: list[str] = []
    elif isinstance(tags, str):
        raw_items = [part for part in re.split(r"[,;]+", tags) if part.strip()]
    else:
        raw_items = [str(t) for t in tags if str(t).strip()]

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        tag = item.strip().lstrip("#").strip()
        tag = re.sub(r"\s+", "-", tag)
        tag = re.sub(r"[^\w\-/]", "", tag, flags=re.UNICODE).strip("-/")
        if not tag:
            continue
        # Obsidian exige pelo menos 1 caractere não numérico na tag
        if tag.isdigit():
            tag = f"ano-{tag}"
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(tag)

    if not cleaned:
        cleaned.append("historico-ia")
    return cleaned


def _yaml_quote(value: str) -> str:
    clean = re.sub(r"[\r\n]+", " ", (value or "").strip())
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _parse_note_metadata_and_sections(content: str) -> dict[str, Any]:
    """Extrai frontmatter básico (data, tags), título H1 e seção Resumo de uma nota."""
    meta_date = ""
    meta_tags: list[str] = []
    body = content

    if content.startswith("---"):
        end_idx = content.find("\n---", 3)
        if end_idx != -1:
            fm_text = content[3:end_idx].strip()
            body = content[end_idx + 4 :].lstrip()
            in_tags = False
            for line in fm_text.splitlines():
                stripped = line.strip()
                if stripped.lower().startswith("data:"):
                    meta_date = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                    in_tags = False
                elif stripped.lower().startswith("tags:"):
                    rest = stripped.split(":", 1)[1].strip()
                    if rest.startswith("[") and rest.endswith("]"):
                        meta_tags.extend(
                            t.strip().strip('"').strip("'")
                            for t in rest[1:-1].split(",")
                            if t.strip()
                        )
                        in_tags = False
                    elif rest:
                        meta_tags.append(rest.strip('"').strip("'"))
                        in_tags = False
                    else:
                        in_tags = True
                elif in_tags and stripped.startswith("- "):
                    meta_tags.append(stripped[2:].strip().strip('"').strip("'"))
                elif ":" in stripped:
                    in_tags = False

    title_match = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
    title = title_match.group(1).strip() if title_match else ""

    summary = ""
    sum_match = re.search(
        r"^##\s+Resumo\s*\n+(.*?)(?=^##\s+|\Z)",
        body,
        flags=re.MULTILINE | re.DOTALL,
    )
    if sum_match:
        summary = re.sub(r"\s+", " ", sum_match.group(1)).strip()

    full_section = body
    full_match = re.search(
        r"^##\s+Conte[uú]do\s+Completo\s*\n+(.*?)\Z",
        body,
        flags=re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    if full_match:
        full_section = full_match.group(1).strip()

    return {
        "data": meta_date,
        "tags": meta_tags,
        "titulo": title,
        "resumo": summary,
        "conteudo_limpo": full_section,
        "body": body,
    }


def _extract_relevant_snippet(content: str, resumo: str, query_norm: str, tokens: list[str]) -> str:
    """Extrai apenas um trecho curto relevante ao termo pesquisado para economizar tokens."""
    flat_body = re.sub(r"\s+", " ", content).strip()
    flat_norm = _strip_accents(flat_body).lower()

    hit_pos = -1
    hit_len = 0
    if query_norm and query_norm in flat_norm:
        hit_pos = flat_norm.find(query_norm)
        hit_len = len(query_norm)
    else:
        for tok in tokens:
            pos = flat_norm.find(tok)
            if pos != -1:
                hit_pos = pos
                hit_len = len(tok)
                break

    if hit_pos == -1:
        base = resumo or flat_body
        return (base[: _MAX_SNIPPET_CHARS - 3].rstrip() + "...") if len(base) > _MAX_SNIPPET_CHARS else base

    # Mapeia janela aproximada no texto original preservando acentuação
    half_window = max(40, (_MAX_SNIPPET_CHARS - hit_len) // 2)
    start = max(0, hit_pos - half_window)
    end = min(len(flat_body), hit_pos + hit_len + half_window)
    snippet = flat_body[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(flat_body):
        snippet = snippet + "..."
    return snippet[: _MAX_SNIPPET_CHARS + 6]


# ---------------------------------------------------------------------------
# Implementações puras (reutilizáveis nos testes e expostas via @mcp.tool)
# ---------------------------------------------------------------------------
def _salvar_conversa_impl(
    titulo: str,
    resumo: str,
    conteudo_completo: str,
    tags: list[str],
    *,
    vault_override: Path | None = None,
    origem: str = "Conversa Externa IA (Zé MCP)",
) -> dict[str, Any]:
    titulo_clean = re.sub(r"[\r\n]+", " ", (titulo or "").strip()) or "Conversa Salva"
    resumo_clean = (resumo or "").strip() or "Sem resumo informado."
    conteudo_clean = (conteudo_completo or "").strip() or resumo_clean
    safe_tags = sanitize_obsidian_tags(tags)

    now = datetime.now()
    date_prefix = now.strftime("%Y-%m-%d")
    iso_timestamp = now.strftime("%Y-%m-%dT%H:%M:%S")
    slug = slugify_title(titulo_clean)

    hist_dir = get_historico_dir(vault_override)
    base_filename = f"{date_prefix}_{slug}.md"
    target = resolve_safe_note_path(base_filename, vault_override)

    # Evita sobrescrever outra conversa salva no mesmo dia com título idêntico
    counter = 2
    while target.exists():
        candidate_name = f"{date_prefix}_{slug}-{counter}.md"
        target = resolve_safe_note_path(candidate_name, vault_override)
        counter += 1

    tags_yaml = "\n".join(f"  - {t}" for t in safe_tags)
    markdown_doc = (
        "---\n"
        f"data: {iso_timestamp}\n"
        f"origem: {_yaml_quote(origem)}\n"
        "tags:\n"
        f"{tags_yaml}\n"
        "---\n\n"
        f"# {titulo_clean}\n\n"
        "## Resumo\n\n"
        f"{resumo_clean}\n\n"
        "## Conteúdo Completo\n\n"
        f"{conteudo_clean}\n"
    )

    target.write_text(markdown_doc, encoding="utf-8")
    return {
        "ok": True,
        "arquivo": target.name,
        "caminho_relativo": f"{HISTORICO_SUBFOLDER}/{target.name}",
        "titulo": titulo_clean,
        "data": iso_timestamp,
        "tags": safe_tags,
    }


def _buscar_conversas_impl(
    termo: str,
    *,
    vault_override: Path | None = None,
) -> dict[str, Any]:
    hist_dir = get_historico_dir(vault_override)
    md_files = [
        p
        for p in hist_dir.iterdir()
        if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".md"
    ]
    if not md_files:
        return {
            "ok": True,
            "termo": termo,
            "total_encontrado": 0,
            "resultados": [],
            "mensagem": "Nenhuma conversa salva ainda na pasta Historico-IA.",
        }

    q_norm = _norm_search(termo or "")
    wildcard = q_norm in {"", "*", "todas", "todos", "tudo", "recentes", "ultimas", "historico"}
    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]+", q_norm)
        if len(tok) >= 2 and tok not in _PT_STOPWORDS
    ]
    if not tokens and q_norm and not wildcard:
        tokens = re.findall(r"[a-z0-9]+", q_norm)

    scored: list[tuple[int, float, dict[str, Any]]] = []
    for path in md_files:
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
            mtime = path.stat().st_mtime
        except OSError:
            continue

        parsed = _parse_note_metadata_and_sections(raw_text)
        fname_norm = _norm_search(path.stem)
        title_norm = _norm_search(parsed["titulo"])
        tags_norm = " ".join(_norm_search(t) for t in parsed["tags"])
        resumo_norm = _norm_search(parsed["resumo"])
        body_norm = _norm_search(parsed["conteudo_limpo"])

        if wildcard:
            score = 1
        else:
            score = 0
            if q_norm:
                if q_norm in title_norm or q_norm in fname_norm:
                    score += 8
                if q_norm in tags_norm:
                    score += 6
                if q_norm in resumo_norm:
                    score += 5
                elif q_norm in body_norm:
                    score += 3

            for tok in tokens:
                if tok in title_norm or tok in fname_norm:
                    score += 4
                if tok in tags_norm:
                    score += 3
                if tok in resumo_norm:
                    score += 2
                elif tok in body_norm:
                    score += 1

        if score <= 0:
            continue

        snippet = _extract_relevant_snippet(parsed["conteudo_limpo"], parsed["resumo"], q_norm, tokens)
        scored.append(
            (
                score,
                mtime,
                {
                    "arquivo": path.name,
                    "titulo": parsed["titulo"] or path.stem,
                    "data": parsed["data"],
                    "tags": parsed["tags"][:8],
                    "trecho": snippet,
                },
            )
        )

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    top_items = [item[2] for item in scored[:_MAX_SEARCH_RESULTS]]

    return {
        "ok": True,
        "termo": termo,
        "total_encontrado": len(scored),
        "resultados": top_items,
    }


def _ler_conversa_impl(
    nome_arquivo: str,
    *,
    vault_override: Path | None = None,
) -> dict[str, Any]:
    target = resolve_safe_note_path(nome_arquivo, vault_override)
    if not target.exists():
        # Fallback case-insensitive estritamente dentro de Historico-IA
        hist_dir = get_historico_dir(vault_override)
        needle_low = target.name.lower()
        stem_low = target.stem.lower()
        match = next(
            (
                p
                for p in sorted(hist_dir.iterdir(), reverse=True)
                if p.is_file()
                and not p.is_symlink()
                and p.suffix.lower() == ".md"
                and (p.name.lower() == needle_low or stem_low in p.stem.lower())
            ),
            None,
        )
        if match is None:
            return {
                "ok": False,
                "error": f"Conversa '{nome_arquivo}' não encontrada na pasta Historico-IA.",
            }
        target = resolve_safe_note_path(match.name, vault_override)

    content = target.read_text(encoding="utf-8", errors="replace")
    return {
        "ok": True,
        "arquivo": target.name,
        "caminho_relativo": f"{HISTORICO_SUBFOLDER}/{target.name}",
        "conteudo": content,
    }


# ---------------------------------------------------------------------------
# Instância FastMCP (stdio) e exposição das 3 ferramentas oficiais
# ---------------------------------------------------------------------------
mcp = FastMCP("Obsidian-Historico-IA")


@mcp.tool()
def salvar_conversa(
    titulo: str,
    resumo: str,
    conteudo_completo: str,
    tags: list[str],
) -> str:
    """Salva uma conversa resumida em Markdown na pasta exclusiva Historico-IA do Obsidian (formato YYYY-MM-DD_titulo-slug.md com frontmatter YAML)."""
    try:
        res = _salvar_conversa_impl(
            titulo=titulo,
            resumo=resumo,
            conteudo_completo=conteudo_completo,
            tags=tags,
        )
    except Exception as exc:
        res = {"ok": False, "error": str(exc)}
    return json.dumps(res, ensure_ascii=False)


@mcp.tool()
def buscar_conversas(termo: str) -> str:
    """Pesquisa conversas antigas por título, tags ou palavras-chave apenas na pasta Historico-IA do Obsidian, retornando nomes dos arquivos e trechos curtos relevantes."""
    try:
        res = _buscar_conversas_impl(termo=termo)
    except Exception as exc:
        res = {"ok": False, "error": str(exc)}
    return json.dumps(res, ensure_ascii=False)


@mcp.tool()
def ler_conversa(nome_arquivo: str) -> str:
    """Lê e retorna o conteúdo completo de uma nota específica da pasta Historico-IA do Obsidian."""
    try:
        res = _ler_conversa_impl(nome_arquivo=nome_arquivo)
    except Exception as exc:
        res = {"ok": False, "error": str(exc)}
    return json.dumps(res, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
