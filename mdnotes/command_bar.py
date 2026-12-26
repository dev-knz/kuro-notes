"""Barra de comando centralizada da TopBar, menu de documentos abertos/recentes e Quick Switcher."""

from __future__ import annotations

import html
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from . import i18n, icons, storage
from .theme import Palette

_PATH_ROLE = Qt.ItemDataRole.UserRole
_COMMAND_ROLE = Qt.ItemDataRole.UserRole + 1
_SHORTCUT_ROLE = Qt.ItemDataRole.UserRole + 2
_HEADER_ROLE = Qt.ItemDataRole.UserRole + 3


@dataclass(frozen=True)
class PaletteCommand:
    """Ação executável pelo teclado no modo Command Palette (`>`) do Quick Switcher."""

    command_id: str
    title: str
    callback: Callable[[], None]
    keywords: tuple[str, ...] = ()
    shortcut: str = ""
    icon_name: str = "terminal"


class _CommandBarMainButton(QPushButton):
    """Botão principal da CommandBar cujo conteúdo visual é renderizado por labels filhos alinhados à esquerda."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._display_text: str = ""

    def set_display_text(self, text: str) -> None:
        self._display_text = text

    def text(self) -> str:
        return self._display_text


class CommandBar(QFrame):
    """Barra de busca/comando centralizada com caminho alinhado à esquerda, hint `Ctrl+P` e menu `▾`."""

    searchRequested = Signal()
    docsMenuRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopCommandBar")
        self.setFixedHeight(28)
        self.setMinimumWidth(180)
        self.setMaximumWidth(480)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._palette: Palette | None = None
        self._doc_title: str = ""

        self.main_btn = _CommandBarMainButton(self)
        self.main_btn.setObjectName("CommandBarMainBtn")
        self.main_btn.setMinimumWidth(0)
        self.main_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.main_btn.clicked.connect(self.searchRequested.emit)

        self.search_icon_label = QLabel(self.main_btn)
        self.search_icon_label.setObjectName("CommandBarSearchIcon")
        self.search_icon_label.setFixedSize(14, 14)
        self.search_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.search_icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.path_label = QLabel(self.main_btn)
        self.path_label.setObjectName("CommandBarPathLabel")
        self.path_label.setTextFormat(Qt.TextFormat.RichText)
        self.path_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.path_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        main_layout = QHBoxLayout(self.main_btn)
        main_layout.setContentsMargins(8, 0, 4, 0)
        main_layout.setSpacing(7)
        main_layout.addWidget(self.search_icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        main_layout.addWidget(self.path_label, 1)

        self.shortcut_hint_label = QLabel("Ctrl+P", self)
        self.shortcut_hint_label.setObjectName("CommandBarHintLabel")
        self.shortcut_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shortcut_hint_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )

        self.menu_btn = QToolButton(self)
        self.menu_btn.setObjectName("CommandBarMenuBtn")
        self.menu_btn.setFixedSize(22, 22)
        self.menu_btn.setIconSize(QSize(12, 12))
        self.menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.menu_btn.clicked.connect(self.docsMenuRequested.emit)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 4, 0)
        layout.setSpacing(4)
        layout.addWidget(self.main_btn, 1)
        layout.addWidget(self.shortcut_hint_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.menu_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.retranslate_ui()

    @property
    def document_title(self) -> str:
        return self._doc_title

    def set_document_title(self, title: str | None) -> None:
        self._doc_title = (title or "").strip()
        self.main_btn.setProperty("placeholder", not bool(self._doc_title))
        style = self.main_btn.style()
        if style is not None:
            style.unpolish(self.main_btn)
            style.polish(self.main_btn)
        self._refresh_elided_label()

    def _format_path_html(self, text: str, *, is_placeholder: bool) -> str:
        muted = self._palette.muted if self._palette else "#787772"
        strong = self._palette.text_strong if self._palette else "#1C1C1A"
        if is_placeholder:
            return f'<span style="color: {muted};">{html.escape(text)}</span>'
        if " / " in text:
            parent_part, name_part = text.rsplit(" / ", 1)
            return (
                f'<span style="color: {muted};">{html.escape(parent_part)} / </span>'
                f'<span style="color: {strong};">{html.escape(name_part)}</span>'
            )
        return f'<span style="color: {strong};">{html.escape(text)}</span>'

    def sizeHint(self) -> QSize:
        return QSize(480, 28)

    def _refresh_elided_label(self) -> None:
        is_placeholder = not bool(self._doc_title)
        raw = self._doc_title or i18n.tr("topbar.command_placeholder")
        w = self.width()
        show_hint = not self.isVisible() or w <= 0 or w >= 320
        self.shortcut_hint_label.setVisible(show_hint)
        if not self.isVisible() or w <= 0:
            shown = raw
        else:
            reserved = 100 if show_hint else 54
            est_avail = max(80, w - reserved)
            lbl_w = self.path_label.width() - 4
            avail = lbl_w if lbl_w >= est_avail - 24 else est_avail
            mode = (
                Qt.TextElideMode.ElideMiddle
                if (" / " in raw and not is_placeholder)
                else Qt.TextElideMode.ElideRight
            )
            shown = self.path_label.fontMetrics().elidedText(raw, mode, avail)
        self.main_btn.set_display_text(raw)
        self.path_label.setText(self._format_path_html(shown, is_placeholder=is_placeholder))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_elided_label()

    def retranslate_ui(self) -> None:
        self.main_btn.setToolTip(i18n.tr("topbar.command_tooltip"))
        self.menu_btn.setToolTip(i18n.tr("topbar.docs_menu_tooltip"))
        self._refresh_elided_label()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.search_icon_label.setPixmap(
            icons.icon("search", p.muted, size=13).pixmap(QSize(13, 13))
        )
        self.menu_btn.setIcon(icons.icon("chevron_down", p.muted, size=13))
        self._refresh_elided_label()


def build_open_docs_menu(
    *,
    parent: QWidget,
    open_docs: list[Path],
    active_doc: Path | None,
    recent_docs: list[Path],
    palette: Palette | None,
    on_select: Callable[[Path], None],
    on_close: Callable[[Path], None],
) -> QMenu:
    """Constrói o menu suspenso do botão `▾` listando documentos abertos e recentes."""
    menu = QMenu(parent)
    menu.setObjectName("OpenDocsMenu")
    icon_color = palette.muted if palette else "#686762"
    active_resolved = active_doc.resolve() if active_doc is not None else None
    open_resolved: set[Path] = set()

    if open_docs:
        header_act = menu.addAction(i18n.tr("topbar.docs_menu.open_header"))
        header_act.setEnabled(False)
        for doc_path in open_docs:
            try:
                res = doc_path.resolve()
            except OSError:
                res = doc_path
            open_resolved.add(res)
            is_active = active_resolved is not None and res == active_resolved

            row_widget = QWidget(menu)
            row_widget.setObjectName("DocsMenuRow")
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(6, 2, 6, 2)
            row_layout.setSpacing(4)

            select_btn = QPushButton(doc_path.stem, row_widget)
            select_btn.setObjectName("DocsMenuItemBtn")
            select_btn.setProperty("activeDoc", is_active)
            select_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            select_btn.setIcon(
                icons.icon("check" if is_active else "file", icon_color, size=13)
            )
            select_btn.setToolTip(str(doc_path))

            close_btn = QToolButton(row_widget)
            close_btn.setObjectName("DocsMenuCloseBtn")
            close_btn.setFixedSize(20, 20)
            close_btn.setIconSize(QSize(11, 11))
            close_btn.setIcon(icons.icon("close", icon_color, size=11))
            close_btn.setToolTip(i18n.tr("topbar.docs_menu.close_doc"))
            close_btn.setCursor(Qt.CursorShape.PointingHandCursor)

            def _trigger_select(_checked: bool = False, p: Path = doc_path) -> None:
                menu.close()
                on_select(p)

            def _trigger_close(_checked: bool = False, p: Path = doc_path) -> None:
                menu.close()
                on_close(p)

            select_btn.clicked.connect(_trigger_select)
            close_btn.clicked.connect(_trigger_close)

            row_layout.addWidget(select_btn, 1)
            row_layout.addWidget(close_btn, 0)

            wa = QWidgetAction(menu)
            wa.setDefaultWidget(row_widget)
            wa.setData(str(doc_path))
            menu.addAction(wa)

    filtered_recent: list[Path] = []
    for rec in recent_docs:
        if not rec.exists():
            continue
        try:
            res = rec.resolve()
        except OSError:
            res = rec
        if res not in open_resolved:
            filtered_recent.append(rec)
        if len(filtered_recent) >= 8:
            break

    if filtered_recent:
        if open_docs:
            menu.addSeparator()
        rec_header = menu.addAction(i18n.tr("topbar.docs_menu.recent_header"))
        rec_header.setEnabled(False)
        for rec in filtered_recent:
            act = menu.addAction(icons.icon("clock", icon_color, size=13), rec.stem)
            act.setToolTip(str(rec))
            act.setData(str(rec))
            act.triggered.connect(lambda _=False, p=rec: on_select(p))

    if not open_docs and not filtered_recent:
        empty_act = menu.addAction(i18n.tr("topbar.docs_menu.empty"))
        empty_act.setEnabled(False)

    return menu


class _QuickSwitcherItemDelegate(QStyledItemDelegate):
    """Renderiza itens do Quick Switcher com atalhos alinhados à direita em Iosevka e cabeçalhos de seção."""

    def __init__(self, popup: "QuickSwitcherPopup") -> None:
        super().__init__(popup)
        self._popup = popup

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        if index.data(_HEADER_ROLE):
            painter.save()
            font = QFont()
            font.setFamilies(["Iosevka Nerd Font", "Iosevka", "JetBrains Mono", "monospace"])
            font.setPixelSize(10)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            p = self._popup._palette
            color = QColor(p.muted if p else "#787772")
            color.setAlpha(185)
            painter.setPen(color)
            text_rect = option.rect.adjusted(10, 4, -10, -2)
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                str(index.data(Qt.ItemDataRole.DisplayRole) or "").upper(),
            )
            painter.restore()
            return

        super().paint(painter, option, index)

        shortcut = index.data(_SHORTCUT_ROLE)
        if shortcut:
            painter.save()
            font = QFont()
            font.setFamilies(["Iosevka Nerd Font", "Iosevka", "JetBrains Mono", "monospace"])
            font.setPixelSize(11)
            painter.setFont(font)
            p = self._popup._palette
            color = QColor(p.muted if p else "#787772")
            color.setAlpha(180)
            painter.setPen(color)
            hint_rect = option.rect.adjusted(10, 0, -12, 0)
            painter.drawText(
                hint_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                str(shortcut),
            )
            painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        base = super().sizeHint(option, index)
        if index.data(_HEADER_ROLE):
            return QSize(base.width(), 24)
        return base


class QuickSwitcherPopup(QDialog):
    """Overlay central leve estilo Raycast (Ctrl+P para arquivos, `>` / Ctrl+Shift+P para comandos)."""

    documentSelected = Signal(Path)
    commandExecuted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("QuickSwitcherDialog")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(484)
        self.setMaximumHeight(426)

        self._workspace: Path | None = None
        self._open_docs: list[Path] = []
        self._all_docs: list[Path] = []
        self._commands: list[PaletteCommand] = []
        self._palette: Palette | None = None

        self.card = QFrame(self)
        self.card.setObjectName("QuickSwitcherCard")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 42))
        self.card.setGraphicsEffect(shadow)

        self._search_icon = QLabel(self.card)
        self._search_icon.setFixedSize(16, 16)
        self._search_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.search_input = QLineEdit(self.card)
        self.search_input.setObjectName("QuickSwitcherInput")
        self.search_input.setFrame(False)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._refresh_results)
        self.search_input.installEventFilter(self)

        search_row = QHBoxLayout()
        search_row.setContentsMargins(14, 10, 12, 10)
        search_row.setSpacing(8)
        search_row.addWidget(self._search_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        search_row.addWidget(self.search_input, 1)

        self.divider = QFrame(self.card)
        self.divider.setObjectName("QuickSwitcherDivider")
        self.divider.setFrameShape(QFrame.Shape.NoFrame)
        self.divider.setFixedHeight(1)

        self.results_list = QListWidget(self.card)
        self.results_list.setObjectName("QuickSwitcherList")
        self.results_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results_list.setItemDelegate(_QuickSwitcherItemDelegate(self))
        self.results_list.itemActivated.connect(self._activate_item)
        self.results_list.itemClicked.connect(self._activate_item)

        self.empty_label = QLabel("", self.card)
        self.empty_label.setObjectName("EmptyListLabel")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()

        list_wrap = QVBoxLayout()
        list_wrap.setContentsMargins(6, 6, 6, 8)
        list_wrap.setSpacing(0)
        list_wrap.addWidget(self.empty_label)
        list_wrap.addWidget(self.results_list, 1)

        self.footer_divider = QFrame(self.card)
        self.footer_divider.setObjectName("QuickSwitcherDivider")
        self.footer_divider.setFrameShape(QFrame.Shape.NoFrame)
        self.footer_divider.setFixedHeight(1)

        self.footer_hint_label = QLabel("", self.card)
        self.footer_hint_label.setObjectName("QuickSwitcherFooterHint")
        self.footer_hint_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)
        card_layout.addLayout(search_row)
        card_layout.addWidget(self.divider)
        card_layout.addLayout(list_wrap, 1)
        card_layout.addWidget(self.footer_divider)
        card_layout.addWidget(self.footer_hint_label)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 16)
        outer.setSpacing(0)
        outer.addWidget(self.card, 1)

        self.retranslate_ui()

    def open_for_workspace(
        self,
        workspace: Path | None,
        *,
        open_docs: list[Path] | None = None,
        palette: Palette | None = None,
        commands: list[PaletteCommand] | None = None,
        initial_query: str = "",
    ) -> None:
        self._workspace = workspace
        self._open_docs = list(open_docs or [])
        self._commands = list(commands or [])
        self._palette = palette
        if workspace is not None and workspace.is_dir():
            self._all_docs = storage.list_notes(workspace, recursive=True, sort_by="recent")
        else:
            self._all_docs = list(self._open_docs)
        self.retranslate_ui()
        self.search_input.blockSignals(True)
        self.search_input.setText(initial_query)
        self.search_input.setCursorPosition(len(initial_query))
        self.search_input.blockSignals(False)
        self._refresh_results(initial_query)
        self.search_input.setFocus()

    def retranslate_ui(self) -> None:
        self.search_input.setPlaceholderText(i18n.tr("topbar.quick_switcher_placeholder"))
        self.empty_label.setText(i18n.tr("topbar.quick_switcher_empty"))
        self.footer_hint_label.setText(i18n.tr("topbar.quick_switcher_commands_hint"))

    @staticmethod
    def _dedup_paths(paths: list[Path]) -> list[Path]:
        seen: set[Path] = set()
        unique: list[Path] = []
        for p in paths:
            try:
                res = p.resolve()
            except OSError:
                res = p
            if res not in seen:
                seen.add(res)
                unique.append(p)
        return unique

    def _filter_commands(self, query: str) -> list[PaletteCommand]:
        if not self._commands:
            return []
        tokens = [t for t in query.casefold().split() if t]
        if not tokens:
            return list(self._commands)
        matched: list[PaletteCommand] = []
        for cmd in self._commands:
            haystack = " ".join(
                (cmd.title, *cmd.keywords, cmd.shortcut, cmd.command_id)
            ).casefold()
            if all(tok in haystack for tok in tokens):
                matched.append(cmd)
        return matched

    def _add_command_item(self, cmd: PaletteCommand, icon_color: str) -> None:
        icon_name = cmd.icon_name or "terminal"
        item = QListWidgetItem(icons.icon(icon_name, icon_color, size=14), cmd.title)
        item.setData(_COMMAND_ROLE, cmd)
        if cmd.shortcut:
            item.setData(_SHORTCUT_ROLE, cmd.shortcut)
        item.setToolTip(f"{cmd.title} ({cmd.shortcut})" if cmd.shortcut else cmd.title)
        self.results_list.addItem(item)

    def _add_section_header(self, title: str) -> None:
        header = QListWidgetItem(title)
        header.setData(_HEADER_ROLE, True)
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        self.results_list.addItem(header)

    def _first_selectable_row(self) -> int:
        for row in range(self.results_list.count()):
            item = self.results_list.item(row)
            if item is not None and not item.data(_HEADER_ROLE):
                return row
        return -1

    def _step_selection(self, delta: int) -> None:
        count = self.results_list.count()
        if count <= 0:
            return
        row = self.results_list.currentRow()
        for _ in range(count):
            nxt = row + delta
            if nxt < 0 or nxt >= count:
                return
            row = nxt
            item = self.results_list.item(row)
            if item is not None and not item.data(_HEADER_ROLE):
                self.results_list.setCurrentRow(row)
                return

    def _refresh_results(self, query: str) -> None:
        raw_q = query or ""
        q = raw_q.strip()
        icon_color = self._palette.muted if self._palette else "#686762"
        is_command_mode = q.startswith(">")

        self._search_icon.setPixmap(
            icons.icon("terminal" if is_command_mode else "search", icon_color, size=15).pixmap(
                QSize(15, 15)
            )
        )

        self.results_list.clear()

        if is_command_mode:
            cmd_query = q[1:].strip()
            for cmd in self._filter_commands(cmd_query):
                self._add_command_item(cmd, icon_color)
            self.empty_label.setText(i18n.tr("topbar.quick_switcher_commands_empty"))
            self.footer_divider.hide()
            self.footer_hint_label.hide()
        else:
            if q and self._workspace is not None and self._workspace.is_dir():
                raw_matches = sorted(
                    storage.search_notes(self._workspace, q),
                    key=lambda p: p.stem.lower(),
                )
            elif q:
                q_low = q.lower()
                raw_matches = [p for p in self._all_docs if q_low in p.stem.lower()]
            else:
                raw_matches = list(self._open_docs) + list(self._all_docs)

            matches = self._dedup_paths(raw_matches)[:30]

            # Detecta colisões de mesmo (stem, pasta) entre extensões diferentes (ex.: .md vs .taedraw)
            entries: list[tuple[Path, str]] = []
            key_counts: dict[tuple[str, str], int] = {}
            for doc_path in matches:
                rel_dir = ""
                if self._workspace is not None:
                    try:
                        rel = doc_path.resolve().relative_to(self._workspace.resolve())
                        if len(rel.parts) > 1:
                            rel_dir = " / ".join(rel.parts[:-1])
                    except ValueError:
                        pass
                key = (doc_path.stem.lower(), rel_dir.lower())
                key_counts[key] = key_counts.get(key, 0) + 1
                entries.append((doc_path, rel_dir))

            for doc_path, rel_dir in entries:
                key = (doc_path.stem.lower(), rel_dir.lower())
                is_ambiguous = key_counts.get(key, 0) > 1
                parts = [doc_path.stem]
                if rel_dir:
                    parts.append(rel_dir)
                if is_ambiguous and doc_path.suffix:
                    parts.append(doc_path.suffix.lower())
                label = "   ·   ".join(parts)
                icon_name = (
                    "file_pdf"
                    if storage.is_pdf(doc_path)
                    else ("pen" if storage.is_drawing(doc_path) else "file")
                )
                item = QListWidgetItem(icons.icon(icon_name, icon_color, size=14), label)
                item.setData(_PATH_ROLE, str(doc_path))
                item.setToolTip(str(doc_path))
                self.results_list.addItem(item)

            if q:
                cmd_matches = self._filter_commands(q)[:6]
                if cmd_matches:
                    self._add_section_header(i18n.tr("topbar.quick_switcher_commands_header"))
                    for cmd in cmd_matches:
                        self._add_command_item(cmd, icon_color)

            self.empty_label.setText(i18n.tr("topbar.quick_switcher_empty"))
            show_footer = (not q) and bool(self._commands)
            self.footer_divider.setVisible(show_footer)
            self.footer_hint_label.setVisible(show_footer)

        first_row = self._first_selectable_row()
        has_items = first_row >= 0
        self.results_list.setVisible(has_items)
        self.empty_label.setVisible(not has_items)
        if has_items:
            self.results_list.setCurrentRow(first_row)

    def _activate_item(self, item: QListWidgetItem | None) -> None:
        if item is None or item.data(_HEADER_ROLE):
            return
        cmd = item.data(_COMMAND_ROLE)
        if isinstance(cmd, PaletteCommand):
            self.accept()
            cmd.callback()
            self.commandExecuted.emit(cmd.command_id)
            return
        raw = item.data(_PATH_ROLE)
        if raw:
            self.accept()
            self.documentSelected.emit(Path(raw))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.search_input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate_item(self.results_list.currentItem())
                return True
            if key == Qt.Key.Key_Down:
                self._step_selection(1)
                return True
            if key == Qt.Key.Key_Up:
                self._step_selection(-1)
                return True
        return super().eventFilter(obj, event)
