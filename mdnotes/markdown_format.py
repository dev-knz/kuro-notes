"""Barra de formatação minimalista centralizada e helpers de formatação Markdown."""

from __future__ import annotations

import re

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QSizePolicy, QToolButton, QWidget

from . import i18n, icons
from .theme import Palette

VALID_ALIGNS = ("left", "center", "right", "justify")

_LINE_PREFIX_RE = re.compile(r"^(#{1,6}\s+|-\s+\[[ xX]\]\s+|[-*+]\s+|\d+\.\s+)")
_ALIGN_DIV_RE = re.compile(
    r'^\s*<div\s+align=["\']?(center|right|justify)["\']?[^>]*>([\s\S]*?)</div>\s*$',
    re.IGNORECASE,
)


# ---------------------------------------------------------------------- #
# Helpers puros de formatação Markdown (compatíveis com .md e HTML leve) #
# ---------------------------------------------------------------------- #


def toggle_inline_format(
    text: str,
    start: int,
    end: int,
    open_marker: str,
    close_marker: str | None = None,
) -> tuple[str, int, int]:
    """Aplica ou remove marcadores inline ao redor de `text[start:end]`."""
    close = open_marker if close_marker is None else close_marker
    s = max(0, min(len(text), start))
    e = max(s, min(len(text), end))
    selected = text[s:e]

    # Caso 1: a seleção já contém os marcadores internos
    if (
        len(selected) >= len(open_marker) + len(close)
        and selected.startswith(open_marker)
        and selected.endswith(close)
    ):
        inner = selected[len(open_marker) : len(selected) - len(close)]
        return text[:s] + inner + text[e:], s, s + len(inner)

    # Caso 2: os marcadores estão imediatamente fora da seleção
    if (
        s >= len(open_marker)
        and text[s - len(open_marker) : s] == open_marker
        and text[e : e + len(close)] == close
    ):
        new_text = text[: s - len(open_marker)] + selected + text[e + len(close) :]
        new_start = s - len(open_marker)
        return new_text, new_start, new_start + len(selected)

    wrapped = f"{open_marker}{selected}{close}"
    return text[:s] + wrapped + text[e:], s + len(open_marker), s + len(open_marker) + len(selected)


def toggle_bold(text: str, start: int, end: int) -> tuple[str, int, int]:
    return toggle_inline_format(text, start, end, "**")


def toggle_italic(text: str, start: int, end: int) -> tuple[str, int, int]:
    return toggle_inline_format(text, start, end, "*")


def toggle_underline(text: str, start: int, end: int) -> tuple[str, int, int]:
    return toggle_inline_format(text, start, end, "<u>", "</u>")


def toggle_strikethrough(text: str, start: int, end: int) -> tuple[str, int, int]:
    return toggle_inline_format(text, start, end, "~~")


def set_heading_level(line: str, level: int) -> str:
    """Converte a linha em parágrafo (`level=0`) ou título H1–H3."""
    stripped = _LINE_PREFIX_RE.sub("", line)
    if level <= 0:
        return stripped
    clamped = max(1, min(3, int(level)))
    return f"{'#' * clamped} {stripped}"


def toggle_list_prefix(line: str, prefix: str) -> str:
    """Aplica ou remove prefixo de lista (`- `, `1. `, `- [ ] `)."""
    if line.startswith(prefix):
        return line[len(prefix) :]
    stripped = _LINE_PREFIX_RE.sub("", line)
    return f"{prefix}{stripped}"


def set_alignment_tag(block: str, align: str) -> str:
    """Aplica `<div align="...">...</div>` (ou remove para `left`)."""
    target = (align or "left").strip().lower()
    m = _ALIGN_DIV_RE.match(block)
    inner = m.group(2).strip() if m else block.strip()
    if target not in ("center", "right", "justify"):
        return inner
    return f'<div align="{target}">\n\n{inner}\n\n</div>'


# ---------------------------------------------------------------------- #
# Widget: Barra de formatação minimalista centralizada                   #
# ---------------------------------------------------------------------- #


class MarkdownFormatBar(QFrame):
    """Faixa fina centralizada (36px) de formatação para notas Markdown."""

    formatRequested = Signal(str, object)  # (cmd, value)

    _BLOCK_KEYS: dict[str, str] = {
        "paragraph": "editor.format.paragraph",
        "h1": "editor.format.h1",
        "h2": "editor.format.h2",
        "h3": "editor.format.h3",
    }

    _ALIGN_ICONS: dict[str, str] = {
        "left": "align_left",
        "center": "align_center",
        "right": "align_right",
        "justify": "align_justify",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("EditorFormatBar")
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self._palette: Palette | None = None
        self._block_style: str = "paragraph"
        self._align: str = "left"

        # Grupo 1: ênfase inline (B, I, U, S)
        self.bold_btn = self._make_icon_btn("strong")
        self.italic_btn = self._make_icon_btn("emphasis")
        self.underline_btn = self._make_icon_btn("underline")
        self.strike_btn = self._make_icon_btn("strikethrough")

        # Grupo 2: dropdown Parágrafo ▾ (Parágrafo, H1, H2, H3)
        self.block_btn = QToolButton(self)
        self.block_btn.setObjectName("FormatBarDropdown")
        self.block_btn.setFixedHeight(28)
        self.block_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.block_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.block_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.block_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.block_menu = QMenu(self.block_btn)
        self.block_actions: dict[str, QAction] = {}
        for block_key in ("paragraph", "h1", "h2", "h3"):
            act = QAction("", self.block_menu)
            act.setCheckable(True)
            act.triggered.connect(lambda _=False, k=block_key: self._on_block_selected(k))
            self.block_menu.addAction(act)
            self.block_actions[block_key] = act
        self.block_btn.setMenu(self.block_menu)

        # Grupo 3: listas (marcadores, numerada, checklist)
        self.bullet_btn = self._make_icon_btn("bullet_list")
        self.ordered_btn = self._make_icon_btn("ordered_list")
        self.task_btn = self._make_icon_btn("task_list")

        # Grupo 4: dropdown de alinhamento (ícone dinâmico)
        self.align_btn = QToolButton(self)
        self.align_btn.setObjectName("FormatBarDropdown")
        self.align_btn.setFixedHeight(28)
        self.align_btn.setIconSize(QSize(15, 15))
        self.align_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.align_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.align_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.align_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.align_menu = QMenu(self.align_btn)
        self.align_actions: dict[str, QAction] = {}
        for align_key in VALID_ALIGNS:
            act = QAction("", self.align_menu)
            act.setCheckable(True)
            act.triggered.connect(lambda _=False, a=align_key: self._on_align_selected(a))
            self.align_menu.addAction(act)
            self.align_actions[align_key] = act
        self.align_btn.setMenu(self.align_menu)

        # Layout centralizado com gap 2px intra-grupo e 12px entre grupos (sem divisórias grossas)
        inline_group = QHBoxLayout()
        inline_group.setContentsMargins(0, 0, 0, 0)
        inline_group.setSpacing(2)
        inline_group.addWidget(self.bold_btn)
        inline_group.addWidget(self.italic_btn)
        inline_group.addWidget(self.underline_btn)
        inline_group.addWidget(self.strike_btn)

        list_group = QHBoxLayout()
        list_group.setContentsMargins(0, 0, 0, 0)
        list_group.setSpacing(2)
        list_group.addWidget(self.bullet_btn)
        list_group.addWidget(self.ordered_btn)
        list_group.addWidget(self.task_btn)

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 0, 12, 0)
        root.setSpacing(0)
        root.addStretch(1)
        root.addLayout(inline_group)
        root.addSpacing(12)
        root.addWidget(self.block_btn)
        root.addSpacing(12)
        root.addLayout(list_group)
        root.addSpacing(12)
        root.addWidget(self.align_btn)
        root.addStretch(1)

        self.retranslate_ui()
        self.apply_format_state({})

    def _make_icon_btn(self, cmd: str) -> QToolButton:
        btn = QToolButton(self)
        btn.setObjectName("FormatBarBtn")
        btn.setCheckable(True)
        btn.setFixedSize(28, 28)
        btn.setIconSize(QSize(15, 15))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(lambda _=False, c=cmd: self.formatRequested.emit(c, None))
        return btn

    def _on_block_selected(self, block_key: str) -> None:
        self._set_block_label(block_key)
        self.formatRequested.emit(block_key, None)

    def _on_align_selected(self, align_key: str) -> None:
        self._set_align_icon(align_key)
        self.formatRequested.emit("align", align_key)

    def _set_block_label(self, block_key: str) -> None:
        key = block_key if block_key in self._BLOCK_KEYS else "paragraph"
        self._block_style = key
        label = i18n.tr(self._BLOCK_KEYS[key])
        self.block_btn.setText(f"{label} ▾")
        for k, act in self.block_actions.items():
            act.setChecked(k == key)

    def _set_align_icon(self, align_key: str) -> None:
        key = align_key if align_key in self._ALIGN_ICONS else "left"
        self._align = key
        color = self._palette.text if self._palette else "#37352f"
        self.align_btn.setIcon(icons.icon(self._ALIGN_ICONS[key], color, size=15))
        for k, act in self.align_actions.items():
            act.setChecked(k == key)

    @property
    def current_block_style(self) -> str:
        return self._block_style

    @property
    def current_align(self) -> str:
        return self._align

    def apply_format_state(self, state: dict) -> None:
        """Sincroniza estado ativo dos botões a partir da seleção atual do editor."""
        pairs = (
            (self.bold_btn, bool(state.get("bold", False))),
            (self.italic_btn, bool(state.get("italic", False))),
            (self.underline_btn, bool(state.get("underline", False))),
            (self.strike_btn, bool(state.get("strike", False))),
            (self.bullet_btn, state.get("list") == "bullet_list"),
            (self.ordered_btn, state.get("list") == "ordered_list"),
            (self.task_btn, state.get("list") == "task_list"),
        )
        for btn, checked in pairs:
            btn.blockSignals(True)
            btn.setChecked(checked)
            btn.blockSignals(False)
        self._set_block_label(str(state.get("block", "paragraph") or "paragraph"))
        self._set_align_icon(str(state.get("align", "left") or "left"))

    def retranslate_ui(self) -> None:
        self.bold_btn.setToolTip(i18n.tr("editor.format.bold"))
        self.italic_btn.setToolTip(i18n.tr("editor.format.italic"))
        self.underline_btn.setToolTip(i18n.tr("editor.format.underline"))
        self.strike_btn.setToolTip(i18n.tr("editor.format.strike"))
        self.block_btn.setToolTip(i18n.tr("editor.format.block_tooltip"))
        self.bullet_btn.setToolTip(i18n.tr("editor.format.bullet_list"))
        self.ordered_btn.setToolTip(i18n.tr("editor.format.ordered_list"))
        self.task_btn.setToolTip(i18n.tr("editor.format.task_list"))
        self.align_btn.setToolTip(i18n.tr("editor.format.align_tooltip"))

        for key, tr_key in self._BLOCK_KEYS.items():
            self.block_actions[key].setText(i18n.tr(tr_key))
        self.align_actions["left"].setText(i18n.tr("editor.format.align_left"))
        self.align_actions["center"].setText(i18n.tr("editor.format.align_center"))
        self.align_actions["right"].setText(i18n.tr("editor.format.align_right"))
        self.align_actions["justify"].setText(i18n.tr("editor.format.align_justify"))
        self._set_block_label(self._block_style)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        color = p.text
        self.bold_btn.setIcon(icons.icon("format_bold", color, size=15))
        self.italic_btn.setIcon(icons.icon("format_italic", color, size=15))
        self.underline_btn.setIcon(icons.icon("format_underline", color, size=15))
        self.strike_btn.setIcon(icons.icon("format_strike", color, size=15))
        self.bullet_btn.setIcon(icons.icon("list_bullet", color, size=15))
        self.ordered_btn.setIcon(icons.icon("list_ordered", color, size=15))
        self.task_btn.setIcon(icons.icon("list_check", color, size=15))
        for align_key, icon_name in self._ALIGN_ICONS.items():
            self.align_actions[align_key].setIcon(icons.icon(icon_name, color, size=14))
        self._set_align_icon(self._align)
