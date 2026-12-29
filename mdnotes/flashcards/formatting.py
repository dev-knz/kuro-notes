"""Formatação leve e segura (Markdown básico, código e cloze) para texto de flashcards."""

from __future__ import annotations

import html
import re

from ..theme import MONO_FONT, Palette, is_dark_theme

_FENCE_OPEN_RE = re.compile(r"^```[ \t]*([A-Za-z0-9_+-]*)[ \t]*$")
_FENCE_CLOSE_RE = re.compile(r"^```[ \t]*$")
_UL_LINE_RE = re.compile(r"^[ \t]*[-•][ \t]+(.+)$")
_OL_LINE_RE = re.compile(r"^[ \t]*\d+\.[ \t]+(.+)$")

_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_CLOZE_RE = re.compile(r"\{\{c\d+::(.+?)\}\}")
_BOLD_RE = re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\s|\*)([^\n*]+?)(?<!\s)\*(?!\*)")
_STRIKE_RE = re.compile(r"~~(?!\s)(.+?)(?<!\s)~~")
_HIGHLIGHT_RE = re.compile(r"==(?!\s)(.+?)(?<!\s)==")

_ESCAPED_DOUBLE_COLON = "\x01ESC_DC\x01"


def _split_cloze_body(body: str) -> tuple[str, str | None]:
    """Separa o conteúdo interno de `{{cN::...}}` em `(resposta, dica)`.

    - Dois-pontos simples (`:`) são livres na resposta (ex.: `10:30`, URLs, slices).
    - `::` literal na resposta pode ser escapado como `\\::` (ou ficar dentro de crases).
    - Quando houver `::` não escapado, usa `rsplit("::", 1)` para extrair a dica final.
    """
    protected = body.replace(r"\::", _ESCAPED_DOUBLE_COLON)
    if "::" in protected:
        answer_part, hint_part = protected.rsplit("::", 1)
        answer = answer_part.replace(_ESCAPED_DOUBLE_COLON, "::")
        hint = hint_part.replace(_ESCAPED_DOUBLE_COLON, "::")
        return answer, hint
    return protected.replace(_ESCAPED_DOUBLE_COLON, "::"), None


def has_card_formatting(text: str) -> bool:
    """Retorna True se o texto contém sintaxe de formatação (Markdown, código, lista ou cloze)."""
    if not text:
        return False
    if (
        _INLINE_CODE_RE.search(text)
        or _CLOZE_RE.search(text)
        or _BOLD_RE.search(text)
        or _ITALIC_RE.search(text)
        or _STRIKE_RE.search(text)
        or _HIGHLIGHT_RE.search(text)
    ):
        return True
    for line in text.splitlines():
        if _FENCE_OPEN_RE.match(line) or _UL_LINE_RE.match(line) or _OL_LINE_RE.match(line):
            return True
    return False


def strip_card_formatting(text: str) -> str:
    """Remove marcadores de formatação para resumos limpos em tabelas e diálogos."""
    if not text:
        return ""
    out_lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if not in_fence and _FENCE_OPEN_RE.match(line):
            in_fence = True
            continue
        if in_fence:
            if _FENCE_CLOSE_RE.match(line):
                in_fence = False
                continue
            out_lines.append(line)
            continue
        ul = _UL_LINE_RE.match(line)
        if ul:
            line = ul.group(1)
        else:
            ol = _OL_LINE_RE.match(line)
            if ol:
                line = ol.group(1)
        out_lines.append(line)

    cleaned = "\n".join(out_lines)
    cleaned = _CLOZE_RE.sub(lambda m: _split_cloze_body(m.group(1))[0], cleaned)
    cleaned = _INLINE_CODE_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _BOLD_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _ITALIC_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _STRIKE_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _HIGHLIGHT_RE.sub(lambda m: m.group(1), cleaned)
    return cleaned


def _theme_tokens(palette: Palette | None) -> dict[str, str]:
    is_dark = palette is not None and is_dark_theme(palette)
    return {
        "code_bg": palette.sidebar_bg if palette is not None else "#f2f1ee",
        "code_fg": palette.text_strong if palette is not None else "#2a2925",
        "code_border": palette.border if palette is not None else "#e2e0da",
        "hl_bg": "#4b4122" if is_dark else "#f5ebc6",
        "hl_fg": "#f3e7b8" if is_dark else "#2a2925",
        "cloze_bg": "#27384a" if is_dark else "#e6eff7",
        "cloze_fg": "#7fb0e0" if is_dark else "#2f5f8f",
        "cloze_reveal_bg": "#243b32" if is_dark else "#e3f2ec",
        "cloze_reveal_fg": "#74c2a2" if is_dark else "#2d6e56",
        "mono_font": MONO_FONT.replace('"', "'"),
    }


def _render_inline(raw_text: str, tokens: dict[str, str], *, reveal_cloze: bool) -> str:
    """Converte formatação inline escapando HTML previamente para segurança."""
    placeholders: list[str] = []

    def _stash(html_fragment: str) -> str:
        key = f"\x00PH{len(placeholders)}\x00"
        placeholders.append(html_fragment)
        return key

    # 1. Protege código inline primeiro (não aplica bold/italic dentro de crases)
    def _replace_code(match: re.Match[str]) -> str:
        content = html.escape(match.group(1))
        return _stash(
            f"<code style=\"font-family:{tokens['mono_font']}; font-size:0.9em; "
            f"background-color:{tokens['code_bg']}; color:{tokens['code_fg']}; "
            f'padding:1px 4px; border-radius:4px;">{content}</code>'
        )

    work = _INLINE_CODE_RE.sub(_replace_code, raw_text)

    # 2. Protege omissões cloze {{c1::resposta}} ou {{c1::resposta::dica}}
    def _replace_cloze(match: re.Match[str]) -> str:
        raw_answer, raw_hint = _split_cloze_body(match.group(1))
        answer = html.escape(raw_answer.strip())
        hint = html.escape(raw_hint.strip()) if raw_hint and raw_hint.strip() else "…"
        if reveal_cloze:
            return _stash(
                f"<span style=\"background-color:{tokens['cloze_reveal_bg']}; "
                f"color:{tokens['cloze_reveal_fg']}; font-weight:600; "
                f'padding:1px 5px; border-radius:4px;">{answer}</span>'
            )
        return _stash(
            f"<span style=\"background-color:{tokens['cloze_bg']}; "
            f"color:{tokens['cloze_fg']}; font-weight:600; "
            f'padding:1px 6px; border-radius:4px;">[{hint}]</span>'
        )

    work = _CLOZE_RE.sub(_replace_cloze, work)

    # 3. Escapa todo o restante antes de inserir tags seguras
    work = html.escape(work)

    # 4. Aplica formatação inline restante
    work = _BOLD_RE.sub(r"<b>\1</b>", work)
    work = _ITALIC_RE.sub(r"<i>\1</i>", work)
    work = _STRIKE_RE.sub(r"<s>\1</s>", work)
    work = _HIGHLIGHT_RE.sub(
        lambda m: (
            f"<span style=\"background-color:{tokens['hl_bg']}; "
            f"color:{tokens['hl_fg']}; padding:0px 3px; border-radius:3px;\">"
            f"{m.group(1)}</span>"
        ),
        work,
    )

    for idx in range(len(placeholders) - 1, -1, -1):
        work = work.replace(f"\x00PH{idx}\x00", placeholders[idx])
    return work


def render_card_html(
    text: str,
    *,
    palette: Palette | None = None,
    reveal_cloze: bool = True,
) -> str:
    """Converte o texto de um flashcard em HTML seguro compatível com `QLabel`."""
    if not text:
        return ""
    tokens = _theme_tokens(palette)
    lines = text.splitlines()
    blocks: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]

        # Bloco de código cercado por ```
        if _FENCE_OPEN_RE.match(line):
            code_lines: list[str] = []
            i += 1
            while i < n and not _FENCE_CLOSE_RE.match(lines[i]):
                code_lines.append(lines[i])
                i += 1
            if i < n and _FENCE_CLOSE_RE.match(lines[i]):
                i += 1
            escaped_code = html.escape("\n".join(code_lines))
            blocks.append(
                f"<pre style=\"margin:6px 0; padding:8px 10px; "
                f"background-color:{tokens['code_bg']}; color:{tokens['code_fg']}; "
                f"border:1px solid {tokens['code_border']}; border-radius:6px; "
                f"font-family:{tokens['mono_font']}; font-size:0.86em; "
                f'white-space:pre-wrap;">{escaped_code}</pre>'
            )
            continue

        # Lista com marcadores (- item)
        if _UL_LINE_RE.match(line):
            items: list[str] = []
            while i < n:
                m = _UL_LINE_RE.match(lines[i])
                if not m:
                    break
                items.append(
                    f'<li style="margin:2px 0;">'
                    f"{_render_inline(m.group(1), tokens, reveal_cloze=reveal_cloze)}</li>"
                )
                i += 1
            blocks.append(f'<ul style="margin:4px 0 4px 18px; padding:0;">{"".join(items)}</ul>')
            continue

        # Lista numerada (1. item)
        if _OL_LINE_RE.match(line):
            items = []
            while i < n:
                m = _OL_LINE_RE.match(lines[i])
                if not m:
                    break
                items.append(
                    f'<li style="margin:2px 0;">'
                    f"{_render_inline(m.group(1), tokens, reveal_cloze=reveal_cloze)}</li>"
                )
                i += 1
            blocks.append(f'<ol style="margin:4px 0 4px 18px; padding:0;">{"".join(items)}</ol>')
            continue

        # Linha em branco -> separador leve
        if not line.strip():
            blocks.append('<div style="height:6px;"></div>')
            i += 1
            continue

        # Parágrafo normal (agrupa linhas consecutivas simples com <br/>)
        para_lines: list[str] = []
        while i < n:
            cur = lines[i]
            if (
                not cur.strip()
                or _FENCE_OPEN_RE.match(cur)
                or _UL_LINE_RE.match(cur)
                or _OL_LINE_RE.match(cur)
            ):
                break
            para_lines.append(_render_inline(cur, tokens, reveal_cloze=reveal_cloze))
            i += 1
        blocks.append(f'<p style="margin:0 0 4px 0;">{"<br/>".join(para_lines)}</p>')

    return "".join(blocks)
