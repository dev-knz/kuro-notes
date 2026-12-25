"""Barra de comando centralizada da TopBar, menu de documentos abertos/recentes e Quick Switcher."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from . import i18n, icons, storage
from .theme import Palette

_PATH_ROLE = Qt.ItemDataRole.UserRole


class CommandBar(QFrame):
    """Barra de busca/comando centralizada com separador interno `|` e menu `▾`."""

    searchRequested = Signal()
    docsMenuRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopCommandBar")
        self.setFixedHeight(28)
        self.setMinimumWidth(180)
        self.setMaximumWidth(320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._palette: Palette | None = None
        self._doc_title: str = ""

        # Espaçador esquerdo discreto para compensar visualmente o botão ▾ à direita
        self._left_balance = QWidget(self)
        self._left_balance.setFixedWidth(22)
        self._left_balance.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.main_btn = QPushButton(self)
        self.main_btn.setObjectName("CommandBarMainBtn")
        self.main_btn.setIconSize(QSize(13, 13))
        self.main_btn.setMinimumWidth(0)
        self.main_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.main_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.main_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.main_btn.clicked.connect(self.searchRequested.emit)

        self.menu_btn = QToolButton(self)
        self.menu_btn.setObjectName("CommandBarMenuBtn")
        self.menu_btn.setFixedSize(22, 22)
        self.menu_btn.setIconSize(QSize(12, 12))
        self.menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.menu_btn.clicked.connect(self.docsMenuRequested.emit)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(2)
        layout.addWidget(self._left_balance, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.main_btn, 1)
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

    def _refresh_elided_label(self) -> None:
        raw = self._doc_title or i18n.tr("topbar.command_placeholder")
        avail = max(48, self.main_btn.width() - 24)
        if not self.isVisible() or self.main_btn.width() <= 0:
            self.main_btn.setText(raw)
        else:
            elided = self.main_btn.fontMetrics().elidedText(
                raw, Qt.TextElideMode.ElideRight, avail
            )
            self.main_btn.setText(elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_elided_label()

    def retranslate_ui(self) -> None:
        self.main_btn.setToolTip(i18n.tr("topbar.command_tooltip"))
        self.menu_btn.setToolTip(i18n.tr("topbar.docs_menu_tooltip"))
        self._refresh_elided_label()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.main_btn.setIcon(icons.icon("search", p.muted, size=14))
        self.menu_btn.setIcon(icons.icon("chevron_down", p.muted, size=13))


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


class QuickSwitcherPopup(QDialog):
    """Popup leve de busca rápida (Ctrl+P / clique na CommandBar)."""

    documentSelected = Signal(Path)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("QuickSwitcherDialog")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setFixedWidth(440)
        self.setMaximumHeight(360)

        self._workspace: Path | None = None
        self._open_docs: list[Path] = []
        self._all_docs: list[Path] = []
        self._palette: Palette | None = None

        self.search_input = QLineEdit(self)
        self.search_input.setObjectName("QuickSwitcherInput")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._refresh_results)
        self.search_input.installEventFilter(self)

        self.results_list = QListWidget(self)
        self.results_list.setObjectName("QuickSwitcherList")
        self.results_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results_list.itemActivated.connect(self._activate_item)
        self.results_list.itemClicked.connect(self._activate_item)

        self.empty_label = QLabel("", self)
        self.empty_label.setObjectName("EmptyListLabel")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self.search_input)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.results_list, 1)

        self.retranslate_ui()

    def open_for_workspace(
        self,
        workspace: Path | None,
        *,
        open_docs: list[Path] | None = None,
        palette: Palette | None = None,
    ) -> None:
        self._workspace = workspace
        self._open_docs = list(open_docs or [])
        self._palette = palette
        if workspace is not None and workspace.is_dir():
            self._all_docs = storage.list_notes(workspace, recursive=True, sort_by="recent")
        else:
            self._all_docs = list(self._open_docs)
        self.retranslate_ui()
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self._refresh_results("")
        self.search_input.setFocus()

    def retranslate_ui(self) -> None:
        self.search_input.setPlaceholderText(i18n.tr("topbar.quick_switcher_placeholder"))
        self.empty_label.setText(i18n.tr("topbar.quick_switcher_empty"))

    def _refresh_results(self, query: str) -> None:
        q = (query or "").strip()
        if q and self._workspace is not None and self._workspace.is_dir():
            matches = sorted(
                storage.search_notes(self._workspace, q),
                key=lambda p: p.stem.lower(),
            )
        elif q:
            q_low = q.lower()
            matches = [p for p in self._all_docs if q_low in p.stem.lower()]
        else:
            seen: set[Path] = set()
            matches = []
            for p in list(self._open_docs) + list(self._all_docs):
                try:
                    res = p.resolve()
                except OSError:
                    res = p
                if res not in seen:
                    seen.add(res)
                    matches.append(p)

        self.results_list.clear()
        icon_color = self._palette.muted if self._palette else "#686762"
        for doc_path in matches[:30]:
            label = doc_path.stem
            if self._workspace is not None:
                try:
                    rel = doc_path.resolve().relative_to(self._workspace.resolve())
                    if len(rel.parts) > 1:
                        label = f"{doc_path.stem}   ·   {' / '.join(rel.parts[:-1])}"
                except ValueError:
                    pass
            icon_name = (
                "file_pdf"
                if storage.is_pdf(doc_path)
                else ("pen" if storage.is_drawing(doc_path) else "file")
            )
            item = QListWidgetItem(icons.icon(icon_name, icon_color, size=14), label)
            item.setData(_PATH_ROLE, str(doc_path))
            item.setToolTip(str(doc_path))
            self.results_list.addItem(item)

        has_items = self.results_list.count() > 0
        self.results_list.setVisible(has_items)
        self.empty_label.setVisible(not has_items)
        if has_items:
            self.results_list.setCurrentRow(0)

    def _activate_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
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
            if key == Qt.Key.Key_Down and self.results_list.count() > 0:
                nxt = min(self.results_list.count() - 1, self.results_list.currentRow() + 1)
                self.results_list.setCurrentRow(nxt)
                return True
            if key == Qt.Key.Key_Up and self.results_list.count() > 0:
                prv = max(0, self.results_list.currentRow() - 1)
                self.results_list.setCurrentRow(prv)
                return True
        return super().eventFilter(obj, event)
