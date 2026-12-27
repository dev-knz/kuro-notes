"""Motor incremental de índice de links (`[[wikilinks]]`), backlinks e `#tags` (Python puro)."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote

from . import storage

NODE_TYPE_NOTE = "md"
NODE_TYPE_PDF = "pdf"
NODE_TYPE_DRAWING = "drawing"
NODE_TYPE_UNRESOLVED = "unresolved"
UNRESOLVED_PREFIX = "unresolved:"

_INDEXED_SUFFIXES = frozenset({".md", ".pdf", ".taedraw"})
_SKIP_DIR_NAMES = frozenset({".git", ".trash", "__pycache__", "node_modules", "assets"})

_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\[\]\n]+)\]\]")
_MDLINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\n]+)\)")
_INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")
_URL_RE = re.compile(r"(?:https?|file|mailto):[^\s)\]>\"']+", re.IGNORECASE)
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^\s*#{1,6}(?:\s|$)")
_TAG_RE = re.compile(
    r"(?:^|(?<=[\s(\[,;]))#([A-Za-z\u00C0-\u024F][A-Za-z0-9_\-/\u00C0-\u024F]*)"
)
_HEX_COLOR_RE = re.compile(r"^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


@dataclass(frozen=True)
class GraphNode:
    """Nó do grafo de conhecimento (nota `.md`, `.pdf`, `.taedraw` autônomo ou ghost não criado)."""

    node_id: str
    title: str
    node_type: str
    path: Path | None = None
    tags: tuple[str, ...] = ()
    degree: int = 0


@dataclass(frozen=True)
class GraphEdge:
    """Aresta direcionada `source -> target`."""

    source: str
    target: str
    kind: str = "wikilink"


@dataclass(frozen=True)
class BacklinkEntry:
    """Referência de entrada (backlink) com linha e trecho curto de contexto."""

    source_id: str
    source_title: str
    source_path: Path
    line_number: int
    snippet: str
    raw_target: str
    section: str = ""


@dataclass(frozen=True)
class OutgoingLinkEntry:
    """Referência de saída de uma nota."""

    target_id: str
    target_title: str
    target_path: Path | None
    node_type: str
    resolved: bool
    raw_target: str
    alias: str = ""
    section: str = ""
    line_number: int = 1


@dataclass(frozen=True)
class GraphData:
    """Subgrafo local ou grafo global pronto para layout e renderização."""

    nodes: list[GraphNode]
    edges: list[GraphEdge]
    center_id: str | None = None


@dataclass(frozen=True)
class _RawLink:
    raw_target: str
    alias: str
    section: str
    line_number: int
    snippet: str
    kind: str  # "wikilink" | "markdown"


@dataclass
class _ParsedFile:
    node_id: str
    path: Path
    title: str
    node_type: str
    mtime_ns: int
    size: int
    links: list[_RawLink]
    tags: tuple[str, ...]


def _normalize_tag(raw: str) -> str | None:
    cleaned = raw.strip().lstrip("#").strip("/")
    if not cleaned:
        return None
    if _HEX_COLOR_RE.fullmatch(cleaned):
        return None
    if not cleaned[0].isalpha():
        return None
    return cleaned.casefold()


def _parse_frontmatter_tags(lines: list[str]) -> tuple[list[str], int]:
    """Extrai tags de um frontmatter YAML simples no início do arquivo e retorna `(tags, start_idx)`."""
    if not lines or lines[0].strip() != "---":
        return ([], 0)
    end_idx = -1
    for idx in range(1, min(len(lines), 120)):
        stripped = lines[idx].strip()
        if stripped in ("---", "..."):
            end_idx = idx
            break
    if end_idx < 0:
        return ([], 0)

    tags: list[str] = []
    i = 1
    while i < end_idx:
        line = lines[i]
        stripped = line.strip()
        if stripped.lower().startswith("tags:"):
            rest = stripped[5:].strip()
            if rest.startswith("[") and rest.endswith("]"):
                inner = rest[1:-1]
                for part in inner.split(","):
                    t = _normalize_tag(part.strip().strip("\"'"))
                    if t:
                        tags.append(t)
            elif rest:
                for part in re.split(r"[,\s]+", rest):
                    t = _normalize_tag(part.strip().strip("\"'"))
                    if t:
                        tags.append(t)
            else:
                j = i + 1
                while j < end_idx:
                    sub = lines[j].strip()
                    if sub.startswith("- "):
                        t = _normalize_tag(sub[2:].strip().strip("\"'"))
                        if t:
                            tags.append(t)
                        j += 1
                    elif not sub:
                        j += 1
                    else:
                        break
                i = j - 1
        i += 1
    return (tags, end_idx + 1)


def _mask_spans(line: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub(lambda m: " " * (m.end() - m.start()), line)


def _make_snippet(line: str, start: int, end: int, *, max_len: int = 110) -> str:
    text = line.strip()
    if len(text) <= max_len:
        return text
    lead = len(line) - len(line.lstrip())
    rel_s = max(0, start - lead)
    rel_e = max(rel_s, end - lead)
    half = max(20, (max_len - (rel_e - rel_s)) // 2)
    lo = max(0, rel_s - half)
    hi = min(len(text), rel_e + half)
    piece = text[lo:hi].strip()
    if lo > 0:
        piece = "…" + piece
    if hi < len(text):
        piece = piece + "…"
    return piece


_WIKILINK_MD_ESCAPE_RE = re.compile(r"\\([_*~#|!()\-])")


def _parse_wikilink_inner(inner: str) -> tuple[str, str, str] | None:
    """Interpreta `Alvo#Seção|Alias` -> `(target, section, alias)`."""
    unescaped = _WIKILINK_MD_ESCAPE_RE.sub(r"\1", inner)
    if "|" in unescaped:
        left, alias = unescaped.split("|", 1)
        alias = alias.strip()
    else:
        left, alias = unescaped, ""
    if "#" in left:
        target, section = left.split("#", 1)
        target = target.strip()
        section = section.strip()
    else:
        target, section = left.strip(), ""
    if not target:
        return None
    return (target, section, alias)


def parse_markdown_links_and_tags(text: str) -> tuple[list[_RawLink], tuple[str, ...]]:
    """Extrai wikilinks, links Markdown locais e `#tags` ignorando code blocks, inline code e URLs."""
    lines = text.splitlines()
    fm_tags, body_start = _parse_frontmatter_tags(lines)

    seen_tags: list[str] = []
    seen_tags_set: set[str] = set()
    for t in fm_tags:
        if t not in seen_tags_set:
            seen_tags_set.add(t)
            seen_tags.append(t)

    links: list[_RawLink] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for idx in range(body_start, len(lines)):
        raw_line = lines[idx]
        line_no = idx + 1

        fence_m = _FENCE_RE.match(raw_line)
        if fence_m:
            marker = fence_m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue

        masked_code = _mask_spans(raw_line, _INLINE_CODE_RE)

        # 1) [[wikilinks]]
        for m in _WIKILINK_RE.finditer(masked_code):
            parsed = _parse_wikilink_inner(m.group(1))
            if parsed is None:
                continue
            target, section, alias = parsed
            links.append(
                _RawLink(
                    raw_target=target,
                    alias=alias,
                    section=section,
                    line_number=line_no,
                    snippet=_make_snippet(raw_line, m.start(), m.end()),
                    kind="wikilink",
                )
            )

        # 2) Links Markdown relativos [label](href)
        for m in _MDLINK_RE.finditer(masked_code):
            label = m.group(1).strip()
            href = m.group(2).strip().strip("<>")
            if not href or href.startswith("#"):
                continue
            lower_href = href.lower()
            if lower_href.startswith(("http://", "https://", "mailto:", "data:", "file://")):
                continue
            if "#" in href:
                href_path, section = href.split("#", 1)
            else:
                href_path, section = href, ""
            href_path = unquote(href_path).strip()
            if not href_path:
                continue
            links.append(
                _RawLink(
                    raw_target=href_path,
                    alias=label,
                    section=section.strip(),
                    line_number=line_no,
                    snippet=_make_snippet(raw_line, m.start(), m.end()),
                    kind="markdown",
                )
            )

        # 3) #tags inline (ignora headings, URLs e cores hexadecimais)
        if _HEADING_RE.match(raw_line):
            continue
        masked_urls = _mask_spans(masked_code, _URL_RE)
        for m in _TAG_RE.finditer(masked_urls):
            tag = _normalize_tag(m.group(1))
            if tag and tag not in seen_tags_set:
                seen_tags_set.add(tag)
                seen_tags.append(tag)

    return (links, tuple(seen_tags))


def _node_type_for_path(path: Path) -> str | None:
    suf = path.suffix.lower()
    if suf == ".md":
        return NODE_TYPE_NOTE
    if suf == ".pdf":
        return NODE_TYPE_PDF
    if suf == ".taedraw":
        return NODE_TYPE_DRAWING
    return None


def _is_indexable_file(path: Path) -> bool:
    if path.suffix.lower() not in _INDEXED_SUFFIXES:
        return False
    if storage.is_companion_notebook(path):
        return False
    if path.name.startswith("."):
        return False
    return True


def _unresolved_id(raw_target: str) -> str:
    norm = raw_target.replace("\\", "/").strip().strip("/")
    if norm.lower().endswith(".md"):
        norm = norm[:-3]
    return f"{UNRESOLVED_PREFIX}{norm.casefold()}"


def _unresolved_title(raw_target: str) -> str:
    norm = raw_target.replace("\\", "/").strip().strip("/")
    p = PurePosixPath(norm)
    return p.stem if p.suffix.lower() == ".md" else (p.name or norm)


class LinkIndex:
    """Índice incremental de nós, links, backlinks e `#tags` para um vault local."""

    def __init__(self, root: Path | None = None) -> None:
        self._root: Path | None = root.resolve() if root is not None else None
        self._files: dict[str, _ParsedFile] = {}
        self._path_to_id: dict[Path, str] = {}
        self._stem_map: dict[str, list[str]] = {}
        self._outgoing: dict[str, list[OutgoingLinkEntry]] = {}
        self._backlinks: dict[str, list[BacklinkEntry]] = {}
        self._unresolved_titles: dict[str, str] = {}
        self._tag_to_nodes: dict[str, list[str]] = {}
        self._version: int = 0
        if self._root is not None:
            self.refresh()

    @property
    def version(self) -> int:
        return self._version

    @property
    def root(self) -> Path | None:
        return self._root

    def set_root(self, root: Path | None) -> None:
        resolved = root.resolve() if root is not None else None
        if resolved != self._root:
            self._root = resolved
            self._files.clear()
            self._path_to_id.clear()
        self.refresh()

    def _rel_id(self, path: Path) -> str | None:
        if self._root is None:
            return None
        try:
            rel = path.resolve().relative_to(self._root)
        except ValueError:
            return None
        return rel.as_posix()

    def _iter_vault_files(self) -> list[Path]:
        if self._root is None or not self._root.is_dir():
            return []
        found: list[Path] = []
        stack = [self._root]
        while stack:
            cur = stack.pop()
            try:
                entries = list(cur.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.is_dir():
                    if entry.name.startswith(".") or entry.name in _SKIP_DIR_NAMES:
                        continue
                    stack.append(entry)
                elif entry.is_file() and _is_indexable_file(entry):
                    found.append(entry.resolve())
        found.sort(key=lambda p: p.as_posix().casefold())
        return found

    def _parse_file(self, path: Path, node_id: str, *, content: str | None = None) -> _ParsedFile | None:
        node_type = _node_type_for_path(path)
        if node_type is None:
            return None
        try:
            st = path.stat()
            mtime_ns = st.st_mtime_ns
            size = st.st_size
        except OSError:
            return None

        if node_type == NODE_TYPE_NOTE:
            if content is None:
                try:
                    content = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    content = ""
            links, tags = parse_markdown_links_and_tags(content)
        else:
            links, tags = [], ()

        return _ParsedFile(
            node_id=node_id,
            path=path,
            title=path.stem,
            node_type=node_type,
            mtime_ns=mtime_ns,
            size=size,
            links=links,
            tags=tags,
        )

    def refresh(self) -> None:
        """Atualiza o índice incrementalmente lendo apenas arquivos novos ou modificados."""
        if self._root is None or not self._root.is_dir():
            self._files.clear()
            self._path_to_id.clear()
            self._rebuild_graph_maps()
            return

        current_ids: set[str] = set()
        for path in self._iter_vault_files():
            node_id = self._rel_id(path)
            if node_id is None:
                continue
            current_ids.add(node_id)
            cached = self._files.get(node_id)
            try:
                st = path.stat()
            except OSError:
                continue
            if cached is not None and cached.mtime_ns == st.st_mtime_ns and cached.size == st.st_size:
                continue
            parsed = self._parse_file(path, node_id)
            if parsed is not None:
                self._files[node_id] = parsed
                self._path_to_id[path] = node_id

        stale = [nid for nid in self._files if nid not in current_ids]
        for nid in stale:
            old = self._files.pop(nid)
            self._path_to_id.pop(old.path, None)

        self._rebuild_graph_maps()

    def update_file(self, path: Path, *, content: str | None = None) -> str | None:
        """Atualiza um único arquivo no índice e re-resolve arestas."""
        resolved = path.resolve()
        if not _is_indexable_file(resolved) or not resolved.is_file():
            self.remove_file(resolved)
            return None
        node_id = self._rel_id(resolved)
        if node_id is None:
            return None
        parsed = self._parse_file(resolved, node_id, content=content)
        if parsed is None:
            return None
        self._files[node_id] = parsed
        self._path_to_id[resolved] = node_id
        self._rebuild_graph_maps()
        return node_id

    def remove_file(self, path: Path) -> None:
        """Remove um arquivo (ou pasta inteira) do índice e re-resolve arestas."""
        resolved = path.resolve()
        nid = self._path_to_id.pop(resolved, None)
        if nid is not None:
            self._files.pop(nid, None)
        else:
            # Pode ser uma pasta removida: limpa quaisquer arquivos sob ela
            prefix = resolved.as_posix().rstrip("/") + "/"
            to_drop = [
                k for k, v in self._files.items() if v.path.as_posix().startswith(prefix)
            ]
            for k in to_drop:
                old = self._files.pop(k)
                self._path_to_id.pop(old.path, None)
        self._rebuild_graph_maps()

    def rename_or_move(self, old_path: Path, new_path: Path) -> None:
        """Atualiza o índice após renomear ou mover arquivo/pasta."""
        old_res = old_path.resolve()
        new_res = new_path.resolve()
        if new_res.is_dir():
            self.refresh()
            return
        self.remove_file(old_res)
        if new_res.is_file() and _is_indexable_file(new_res):
            self.update_file(new_res)

    def _resolve_target(self, source: _ParsedFile, raw_target: str) -> str | None:
        """Resolve um alvo relativo/stem para `node_id` existente no vault, ou `None`."""
        cleaned = raw_target.replace("\\", "/").strip()
        if not cleaned:
            return None
        # Trata caminhos relativos tipo ./ ou ../
        rel_posix = PurePosixPath(cleaned)
        if self._root is not None:
            candidates_dirs = [source.path.parent, self._root]
            for base_dir in candidates_dirs:
                try:
                    base_candidate = (base_dir / Path(*rel_posix.parts)).resolve()
                except OSError:
                    continue
                if base_candidate in self._path_to_id:
                    return self._path_to_id[base_candidate]
                if not rel_posix.suffix:
                    for suf in (".md", ".pdf", ".taedraw"):
                        with_suf = base_candidate.with_suffix(suf)
                        if with_suf in self._path_to_id:
                            return self._path_to_id[with_suf]

        # Match case-insensitive por caminho relativo completo
        lower_clean = cleaned.lstrip("./").casefold()
        for nid in self._files:
            if nid.casefold() == lower_clean or (
                not rel_posix.suffix and nid.casefold() == f"{lower_clean}.md"
            ):
                return nid

        # Fallback por stem (case-insensitive, determinístico)
        stem_key = PureWindowsPath(cleaned).stem.casefold() if "." in cleaned else cleaned.casefold()
        matches = self._stem_map.get(stem_key)
        if matches:
            return matches[0]
        # Também tenta nome completo (ex.: "aula.pdf" sem pasta)
        name_key = PurePosixPath(cleaned).name.casefold()
        for nid in sorted(self._files, key=lambda x: (len(x), x.casefold())):
            if PurePosixPath(nid).name.casefold() == name_key:
                return nid
        return None

    def _rebuild_graph_maps(self) -> None:
        # 1) Mapa de stem determinístico: prioriza .md, depois menor caminho, depois alfabético
        type_priority = {NODE_TYPE_NOTE: 0, NODE_TYPE_PDF: 1, NODE_TYPE_DRAWING: 2}
        stem_groups: dict[str, list[str]] = {}
        for nid, pf in self._files.items():
            key = pf.title.casefold()
            stem_groups.setdefault(key, []).append(nid)
        for key, nids in stem_groups.items():
            nids.sort(
                key=lambda n: (
                    type_priority.get(self._files[n].node_type, 9),
                    len(n),
                    n.casefold(),
                )
            )
        self._stem_map = stem_groups

        # 2) Mapa de tags -> nós
        tag_map: dict[str, list[str]] = {}
        for nid in sorted(self._files, key=lambda s: s.casefold()):
            for tag in self._files[nid].tags:
                tag_map.setdefault(tag, []).append(nid)
        self._tag_to_nodes = tag_map

        # 3) Arestas de saída e backlinks
        outgoing: dict[str, list[OutgoingLinkEntry]] = {nid: [] for nid in self._files}
        backlinks: dict[str, list[BacklinkEntry]] = {nid: [] for nid in self._files}
        unresolved_titles: dict[str, str] = {}

        for src_id in sorted(self._files, key=lambda s: s.casefold()):
            pf = self._files[src_id]
            for raw_link in pf.links:
                target_id = self._resolve_target(pf, raw_link.raw_target)
                if target_id is not None:
                    if target_id == src_id:
                        continue
                    target_pf = self._files[target_id]
                    outgoing[src_id].append(
                        OutgoingLinkEntry(
                            target_id=target_id,
                            target_title=target_pf.title,
                            target_path=target_pf.path,
                            node_type=target_pf.node_type,
                            resolved=True,
                            raw_target=raw_link.raw_target,
                            alias=raw_link.alias,
                            section=raw_link.section,
                            line_number=raw_link.line_number,
                        )
                    )
                    backlinks.setdefault(target_id, []).append(
                        BacklinkEntry(
                            source_id=src_id,
                            source_title=pf.title,
                            source_path=pf.path,
                            line_number=raw_link.line_number,
                            snippet=raw_link.snippet,
                            raw_target=raw_link.raw_target,
                            section=raw_link.section,
                        )
                    )
                else:
                    uid = _unresolved_id(raw_link.raw_target)
                    utitle = _unresolved_title(raw_link.raw_target)
                    unresolved_titles.setdefault(uid, utitle)
                    outgoing[src_id].append(
                        OutgoingLinkEntry(
                            target_id=uid,
                            target_title=utitle,
                            target_path=None,
                            node_type=NODE_TYPE_UNRESOLVED,
                            resolved=False,
                            raw_target=raw_link.raw_target,
                            alias=raw_link.alias,
                            section=raw_link.section,
                            line_number=raw_link.line_number,
                        )
                    )
                    backlinks.setdefault(uid, []).append(
                        BacklinkEntry(
                            source_id=src_id,
                            source_title=pf.title,
                            source_path=pf.path,
                            line_number=raw_link.line_number,
                            snippet=raw_link.snippet,
                            raw_target=raw_link.raw_target,
                            section=raw_link.section,
                        )
                    )

        self._outgoing = outgoing
        self._backlinks = backlinks
        self._unresolved_titles = unresolved_titles
        self._version += 1

    # ------------------------------------------------------------------ #
    # API de consulta                                                    #
    # ------------------------------------------------------------------ #

    def node_id_for_path(self, path: Path) -> str | None:
        return self._path_to_id.get(path.resolve())

    def path_for_node_id(self, node_id: str) -> Path | None:
        pf = self._files.get(node_id)
        return pf.path if pf is not None else None

    def get_node(self, node_id: str) -> GraphNode | None:
        pf = self._files.get(node_id)
        if pf is not None:
            return GraphNode(
                node_id=pf.node_id,
                title=pf.title,
                node_type=pf.node_type,
                path=pf.path,
                tags=pf.tags,
            )
        if node_id in self._unresolved_titles:
            return GraphNode(
                node_id=node_id,
                title=self._unresolved_titles[node_id],
                node_type=NODE_TYPE_UNRESOLVED,
                path=None,
                tags=(),
            )
        return None

    def all_linkable_targets(self) -> list[dict[str, str]]:
        """Lista ordenada de alvos do vault para autocomplete `[[` (sem sidecars `.taedraw`)."""
        out: list[dict[str, str]] = []
        for nid in sorted(self._files, key=lambda s: s.casefold()):
            pf = self._files[nid]
            # Para notas .md, o alvo preferido sem extensão fica limpo; PDFs/desenhos mantêm extensão
            link_text = nid[:-3] if pf.node_type == NODE_TYPE_NOTE and nid.lower().endswith(".md") else nid
            out.append(
                {
                    "id": nid,
                    "title": pf.title,
                    "target": link_text,
                    "type": pf.node_type,
                }
            )
        return out

    def outgoing(self, node_id: str) -> list[OutgoingLinkEntry]:
        return list(self._outgoing.get(node_id, ()))

    def backlinks(self, node_id: str) -> list[BacklinkEntry]:
        return list(self._backlinks.get(node_id, ()))

    def tags_for(self, node_id: str) -> list[str]:
        pf = self._files.get(node_id)
        return list(pf.tags) if pf is not None else []

    def notes_with_tag(self, tag: str) -> list[GraphNode]:
        norm = _normalize_tag(tag)
        if not norm:
            return []
        result: list[GraphNode] = []
        for nid in self._tag_to_nodes.get(norm, ()):
            node = self.get_node(nid)
            if node is not None:
                result.append(node)
        return result

    def all_tags(self) -> list[tuple[str, int]]:
        items = [(tag, len(nids)) for tag, nids in self._tag_to_nodes.items() if nids]
        items.sort(key=lambda pair: (-pair[1], pair[0]))
        return items

    def vault_stats(self) -> dict[str, object]:
        """Resumo de contagens do cofre (notas, PDFs, desenhos, ligações, órfãos e tags)."""
        notes = 0
        pdfs = 0
        drawings = 0
        total_links = 0
        orphans = 0
        for nid, pf in self._files.items():
            if pf.node_type == NODE_TYPE_NOTE:
                notes += 1
            elif pf.node_type == NODE_TYPE_PDF:
                pdfs += 1
            elif pf.node_type == NODE_TYPE_DRAWING:
                drawings += 1
            out_n = len(self._outgoing.get(nid, ()))
            in_n = len(self._backlinks.get(nid, ()))
            total_links += out_n
            if out_n == 0 and in_n == 0:
                orphans += 1
        return {
            "notes": notes,
            "pdfs": pdfs,
            "drawings": drawings,
            "links": total_links,
            "orphans": orphans,
            "tags": self.all_tags(),
        }

    def _all_unique_edges(self, *, include_unresolved: bool) -> list[GraphEdge]:
        seen: set[tuple[str, str]] = set()
        edges: list[GraphEdge] = []
        for src_id, entries in self._outgoing.items():
            for e in entries:
                if not include_unresolved and not e.resolved:
                    continue
                pair = (src_id, e.target_id)
                if pair in seen:
                    continue
                seen.add(pair)
                edges.append(GraphEdge(source=src_id, target=e.target_id))
        return edges

    def _matches_filters(
        self,
        node: GraphNode,
        *,
        tag_filter: str | None,
        search_query: str,
    ) -> bool:
        if tag_filter:
            norm_tag = _normalize_tag(tag_filter)
            if norm_tag:
                if not any(t == norm_tag or t.startswith(f"{norm_tag}/") for t in node.tags):
                    return False
        q = search_query.strip().casefold()
        if q:
            if q.startswith("#"):
                norm_q = _normalize_tag(q)
                if norm_q:
                    return any(t == norm_q or t.startswith(f"{norm_q}/") for t in node.tags)
                return False
            haystack = f"{node.title} {node.node_id} {' '.join(node.tags)}".casefold()
            if q not in haystack:
                return False
        return True

    def _finalize_graph(
        self,
        node_ids: set[str],
        all_edges: list[GraphEdge],
        *,
        center_id: str | None,
        include_orphans: bool,
        tag_filter: str | None,
        search_query: str,
    ) -> GraphData:
        # Filtra nós por tag/busca (preservando sempre o centro no modo local se existir)
        kept_ids: set[str] = set()
        for nid in node_ids:
            node = self.get_node(nid)
            if node is None:
                continue
            if nid == center_id or self._matches_filters(
                node, tag_filter=tag_filter, search_query=search_query
            ):
                kept_ids.add(nid)

        edges = [e for e in all_edges if e.source in kept_ids and e.target in kept_ids]
        degree_map: dict[str, int] = {nid: 0 for nid in kept_ids}
        for e in edges:
            degree_map[e.source] = degree_map.get(e.source, 0) + 1
            degree_map[e.target] = degree_map.get(e.target, 0) + 1

        if not include_orphans:
            kept_ids = {
                nid for nid in kept_ids if degree_map.get(nid, 0) > 0 or nid == center_id
            }
            edges = [e for e in edges if e.source in kept_ids and e.target in kept_ids]

        nodes: list[GraphNode] = []
        for nid in sorted(kept_ids, key=lambda s: s.casefold()):
            base = self.get_node(nid)
            if base is not None:
                nodes.append(
                    GraphNode(
                        node_id=base.node_id,
                        title=base.title,
                        node_type=base.node_type,
                        path=base.path,
                        tags=base.tags,
                        degree=degree_map.get(nid, 0),
                    )
                )
        return GraphData(nodes=nodes, edges=edges, center_id=center_id)

    def local_subgraph(
        self,
        center_id: str,
        *,
        depth: int = 1,
        include_unresolved: bool = True,
        include_orphans: bool = False,
        tag_filter: str | None = None,
        search_query: str = "",
    ) -> GraphData:
        """Retorna subgrafo local centrado em `center_id` até a profundidade `depth` (1..3)."""
        if self.get_node(center_id) is None:
            return GraphData(nodes=[], edges=[], center_id=None)

        max_depth = max(1, min(3, int(depth)))
        all_edges = self._all_unique_edges(include_unresolved=include_unresolved)
        adj: dict[str, set[str]] = {}
        for e in all_edges:
            adj.setdefault(e.source, set()).add(e.target)
            adj.setdefault(e.target, set()).add(e.source)

        visited: set[str] = {center_id}
        queue: deque[tuple[str, int]] = deque([(center_id, 0)])
        while queue:
            cur, dist = queue.popleft()
            if dist >= max_depth:
                continue
            for nxt in sorted(adj.get(cur, ()), key=lambda s: s.casefold()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, dist + 1))

        return self._finalize_graph(
            visited,
            all_edges,
            center_id=center_id,
            include_orphans=include_orphans,
            tag_filter=tag_filter,
            search_query=search_query,
        )

    def global_graph(
        self,
        *,
        include_unresolved: bool = True,
        include_orphans: bool = True,
        tag_filter: str | None = None,
        search_query: str = "",
    ) -> GraphData:
        """Retorna o grafo global de todo o vault respeitando os filtros ativos."""
        all_edges = self._all_unique_edges(include_unresolved=include_unresolved)
        node_ids: set[str] = set(self._files.keys())
        if include_unresolved:
            node_ids.update(self._unresolved_titles.keys())
        return self._finalize_graph(
            node_ids,
            all_edges,
            center_id=None,
            include_orphans=include_orphans,
            tag_filter=tag_filter,
            search_query=search_query,
        )
