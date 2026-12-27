"""Barra de abas de documentos abertos por painel (DocumentTabBar / DocumentTabItem)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from . import i18n, icons, storage, theme

GRAPH_LOCAL_TAB_PATH = Path("__kuro_graph__/local")
GRAPH_GLOBAL_TAB_PATH = Path("__kuro_graph__/global")


def is_graph_tab_path(path: Path | None) -> bool:
    return path in (GRAPH_LOCAL_TAB_PATH, GRAPH_GLOBAL_TAB_PATH)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _resolve_key(path: Path) -> Path:
    if is_graph_tab_path(path):
        return path
    try:
        return path.resolve()
    except OSError:
        return path


def _doc_icon_name(path: Path) -> str:
    if is_graph_tab_path(path):
        return "graph"
    if storage.is_pdf(path):
        return "file_pdf"
    if storage.is_paged_document(path):
        return "file_book"
    if storage.is_drawing(path):
        return "pen"
    return "file"


def _short_tab_label(path: Path) -> str:
    if path == GRAPH_GLOBAL_TAB_PATH:
        return i18n.tr("graph.tab_global")
    if path == GRAPH_LOCAL_TAB_PATH:
        return i18n.tr("graph.local_title")
    return path.stem or path.name


def _relative_tooltip(path: Path, workspace: Path | None) -> str:
    if is_graph_tab_path(path):
        return _short_tab_label(path)
    if workspace is not None:
        try:
            return path.resolve().relative_to(workspace.resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return str(path)


class _ElidedTabLabel(QLabel):
    """Título de aba com elide à direita preservando `text()` integral."""

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        rect = self.contentsRect()
        elided = QFontMetrics(self.font()).elidedText(
            self.text(),
            Qt.TextElideMode.ElideRight,
            max(0, rect.width()),
        )
        style = self.style()
        flags = int(self.alignment() | Qt.AlignmentFlag.AlignVCenter)
        if style is not None:
            style.drawItemText(
                painter,
                rect,
                flags,
                self.palette(),
                self.isEnabled(),
                elided,
                self.foregroundRole(),
            )
        else:
            painter.drawText(rect, flags, elided)
        painter.end()


class DocumentTabItem(QFrame):
    """Aba individual de documento dentro da DocumentTabBar de um painel."""

    clicked = Signal(Path)
    closeRequested = Signal(Path)
    pressed = Signal()

    def __init__(
        self,
        path: Path,
        *,
        workspace: Path | None = None,
        palette: theme.Palette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.path: Path = _resolve_key(path)
        self._workspace: Path | None = workspace
        self._palette: theme.Palette = palette if palette is not None else theme.palette(theme.LIGHT)
        self._active: bool = False
        self._hovered: bool = False
        self._dirty: bool = False
        self._read_only: bool = False

        self.setObjectName("DocumentTab")
        self.setProperty("active", False)
        self.setProperty("hovered", False)
        self.setProperty("dirty", False)
        self.setProperty("readOnly", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(34)
        self.setMinimumWidth(124)
        self.setMaximumWidth(210)

        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("DocumentTabIcon")
        self.icon_label.setFixedSize(14, 14)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.title_label = _ElidedTabLabel(_short_tab_label(self.path), self)
        self.title_label.setObjectName("DocumentTabTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.title_label.setMinimumWidth(24)

        self.read_only_badge = QLabel("Somente leitura", self)
        self.read_only_badge.setObjectName("DocumentTabReadOnlyBadge")
        self.read_only_badge.setToolTip(
            "Este arquivo já está aberto para edição no outro painel; "
            "as alterações salvas lá são refletidas aqui automaticamente."
        )
        self.read_only_badge.hide()

        self.dirty_dot = QFrame(self)
        self.dirty_dot.setObjectName("DocumentTabDirtyDot")
        self.dirty_dot.setFixedSize(6, 6)
        self.dirty_dot.setToolTip("Alterações pendentes de salvamento")
        self.dirty_dot.hide()

        self.close_btn = QToolButton(self)
        self.close_btn.setObjectName("DocumentTabCloseBtn")
        self.close_btn.setAutoRaise(True)
        self.close_btn.setIconSize(QSize(11, 11))
        self.close_btn.setFixedSize(18, 18)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_btn.setToolTip("Fechar aba  (Ctrl+W)")
        close_sp = self.close_btn.sizePolicy()
        close_sp.setRetainSizeWhenHidden(True)
        self.close_btn.setSizePolicy(close_sp)
        self.close_btn.clicked.connect(lambda _=False: self.closeRequested.emit(self.path))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 8, 4)
        layout.setSpacing(6)
        layout.addWidget(self.icon_label)
        layout.addWidget(self.title_label, 1)
        layout.addWidget(self.read_only_badge)
        layout.addWidget(self.dirty_dot)
        layout.addWidget(self.close_btn)

        self._refresh_tooltip()
        self._refresh_icons()
        self._sync_close_visibility()

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    @property
    def is_read_only(self) -> bool:
        return self._read_only

    def set_path(self, path: Path) -> None:
        self.path = _resolve_key(path)
        self.title_label.setText(_short_tab_label(self.path))
        self._refresh_tooltip()
        self._refresh_icons()

    def set_workspace(self, workspace: Path | None) -> None:
        self._workspace = workspace
        self._refresh_tooltip()

    def set_custom_label(self, label: str) -> None:
        self.title_label.setText(label)
        self.setToolTip(label)

    def set_active(self, active: bool) -> None:
        val = bool(active)
        if val == self._active:
            return
        self._active = val
        self.setProperty("active", val)
        self._refresh_icons()
        self._sync_close_visibility()
        _repolish(self)
        _repolish(self.title_label)

    def set_dirty(self, dirty: bool) -> None:
        val = bool(dirty) and not self._read_only
        if val == self._dirty:
            return
        self._dirty = val
        self.setProperty("dirty", val)
        self.dirty_dot.setVisible(val)
        _repolish(self)

    def set_read_only(self, read_only: bool) -> None:
        val = bool(read_only)
        if val == self._read_only:
            return
        self._read_only = val
        if val:
            self._dirty = False
            self.dirty_dot.hide()
            self.setProperty("dirty", False)
        self.setProperty("readOnly", val)
        self.read_only_badge.setVisible(val)
        _repolish(self)

    def apply_theme(self, p: theme.Palette) -> None:
        self._palette = p
        self._refresh_icons()
        _repolish(self)
        _repolish(self.title_label)
        _repolish(self.read_only_badge)
        _repolish(self.dirty_dot)
        _repolish(self.close_btn)

    def _refresh_tooltip(self) -> None:
        rel = _relative_tooltip(self.path, self._workspace)
        self.setToolTip(rel)
        self.title_label.setToolTip(rel)

    def _refresh_icons(self) -> None:
        p = self._palette
        icon_color = p.text_strong if self._active else p.muted
        doc_ic = icons.icon(_doc_icon_name(self.path), icon_color, size=13)
        self.icon_label.setPixmap(doc_ic.pixmap(QSize(13, 13)))
        close_color = p.text if (self._active or self._hovered) else p.muted
        self.close_btn.setIcon(icons.icon("close", close_color, size=11, stroke=1.8))

    def _sync_close_visibility(self) -> None:
        self.close_btn.setVisible(self._active or self._hovered)

    def enterEvent(self, event: QEvent) -> None:
        self._hovered = True
        self.setProperty("hovered", True)
        self._sync_close_visibility()
        self._refresh_icons()
        _repolish(self)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.setProperty("hovered", False)
        self._sync_close_visibility()
        self._refresh_icons()
        _repolish(self)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.pressed.emit()
        if event.button() == Qt.MouseButton.MiddleButton:
            self.closeRequested.emit(self.path)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.path)
            event.accept()
            return
        super().mousePressEvent(event)


class DocumentTabBar(QWidget):
    """Linha horizontal de abas de documentos abertos pertencente a um único DocumentPane."""

    tabSelected = Signal(Path)
    tabCloseRequested = Signal(Path)
    interacted = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DocumentTabBar")
        self.setProperty("inline", False)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(34)

        self._tabs: list[DocumentTabItem] = []
        self._active_path: Path | None = None
        self._workspace: Path | None = None
        self._palette: theme.Palette = theme.palette(theme.LIGHT)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("DocumentTabScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setMinimumWidth(0)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._container = QWidget(self._scroll)
        self._container.setObjectName("DocumentTabContainer")
        self._container_layout = QHBoxLayout(self._container)
        self._container_layout.setContentsMargins(0, 0, 0, 0)
        self._container_layout.setSpacing(2)
        self._container_layout.addStretch(1)

        self._scroll.setWidget(self._container)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._scroll)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 34)

    def set_inline_mode(self, inline: bool) -> None:
        is_inline = bool(inline)
        if bool(self.property("inline")) == is_inline:
            return
        self.setProperty("inline", is_inline)
        self._container_layout.setContentsMargins(0, 0, 0, 0)
        _repolish(self)
        for tab in self._tabs:
            _repolish(tab)

    # ------------------------------------------------------------------ #
    # Consultas                                                          #
    # ------------------------------------------------------------------ #

    def count(self) -> int:
        return len(self._tabs)

    def paths(self) -> list[Path]:
        return [tab.path for tab in self._tabs]

    def active_path(self) -> Path | None:
        return self._active_path

    def index_of(self, path: Path | None) -> int:
        if path is None:
            return -1
        target = _resolve_key(path)
        for idx, tab in enumerate(self._tabs):
            if tab.path == target:
                return idx
        return -1

    def tab_at(self, index: int) -> DocumentTabItem | None:
        if 0 <= index < len(self._tabs):
            return self._tabs[index]
        return None

    def tab_for(self, path: Path | None) -> DocumentTabItem | None:
        idx = self.index_of(path)
        return self._tabs[idx] if idx >= 0 else None

    def active_tab(self) -> DocumentTabItem | None:
        return self.tab_for(self._active_path)

    def next_path(self, step: int = 1) -> Path | None:
        """Retorna o caminho da próxima aba (ou anterior se step < 0) de forma cíclica."""
        if len(self._tabs) < 2:
            return None
        cur_idx = self.index_of(self._active_path)
        if cur_idx < 0:
            return self._tabs[0].path
        next_idx = (cur_idx + step) % len(self._tabs)
        return self._tabs[next_idx].path

    # ------------------------------------------------------------------ #
    # Mutações                                                           #
    # ------------------------------------------------------------------ #

    def add_tab(self, path: Path, *, activate: bool = False) -> DocumentTabItem:
        """Adiciona uma aba se ainda não existir; opcionalmente a seleciona."""
        existing = self.tab_for(path)
        if existing is not None:
            if activate:
                self.set_active(existing.path)
            return existing

        item = DocumentTabItem(
            path,
            workspace=self._workspace,
            palette=self._palette,
            parent=self._container,
        )
        item.clicked.connect(self._on_item_clicked)
        item.closeRequested.connect(self._on_item_close_requested)
        item.pressed.connect(self.interacted)

        insert_pos = max(0, self._container_layout.count() - 1)  # antes do stretch
        self._container_layout.insertWidget(insert_pos, item)
        self._tabs.append(item)

        if activate:
            self.set_active(item.path)
        return item

    def add_or_activate(self, path: Path) -> DocumentTabItem:
        return self.add_tab(path, activate=True)

    def set_active(self, path: Path | None) -> None:
        target = _resolve_key(path) if path is not None else None
        matched_item: DocumentTabItem | None = None
        for tab in self._tabs:
            is_target = target is not None and tab.path == target
            tab.set_active(is_target)
            if is_target:
                matched_item = tab
        self._active_path = matched_item.path if matched_item is not None else None
        if matched_item is not None:
            self._scroll.ensureWidgetVisible(matched_item, 16, 0)

    def remove_tab(self, path: Path) -> Path | None:
        """Remove a aba de `path` e retorna o caminho da aba vizinha recomendada (ou None)."""
        idx = self.index_of(path)
        if idx < 0:
            return self._active_path

        was_active = self._active_path == self._tabs[idx].path
        item = self._tabs.pop(idx)
        self._container_layout.removeWidget(item)
        item.hide()
        item.deleteLater()

        if not self._tabs:
            self._active_path = None
            return None

        if was_active:
            next_idx = min(idx, len(self._tabs) - 1)
            next_path = self._tabs[next_idx].path
            self.set_active(next_path)
            return next_path

        return self._active_path

    def clear(self) -> None:
        while self._tabs:
            item = self._tabs.pop()
            self._container_layout.removeWidget(item)
            item.hide()
            item.deleteLater()
        self._active_path = None

    def set_dirty(self, path: Path | None, dirty: bool) -> None:
        item = self.tab_for(path)
        if item is not None:
            item.set_dirty(dirty)

    def set_read_only(self, path: Path | None, read_only: bool) -> None:
        target = _resolve_key(path) if path is not None else None
        for tab in self._tabs:
            if target is not None and tab.path == target:
                tab.set_read_only(read_only)
            elif tab.is_read_only:
                tab.set_read_only(False)

    def set_tab_label(self, path: Path, label: str) -> None:
        item = self.tab_for(path)
        if item is not None:
            item.set_custom_label(label)

    def relocate_path(self, old_path: Path, new_path: Path, *, is_dir: bool = False) -> None:
        """Atualiza caminhos de abas após renomear ou mover arquivo/pasta."""
        old_key = _resolve_key(old_path)
        new_key = _resolve_key(new_path)
        for tab in self._tabs:
            if is_graph_tab_path(tab.path):
                continue
            updated: Path | None = None
            if tab.path == old_key:
                updated = new_key
            elif is_dir and tab.path.is_relative_to(old_key):
                updated = _resolve_key(new_key / tab.path.relative_to(old_key))
            if updated is not None:
                was_active = self._active_path == tab.path
                tab.set_path(updated)
                if was_active:
                    self._active_path = tab.path

    def remove_matching(self, target: Path, *, is_dir: bool = False) -> Path | None:
        """Remove abas correspondentes a `target` (ou contidas nele, se pasta)."""
        target_key = _resolve_key(target)
        to_remove = [
            tab.path
            for tab in self._tabs
            if tab.path == target_key or (is_dir and tab.path.is_relative_to(target_key))
        ]
        next_active = self._active_path
        for p in to_remove:
            next_active = self.remove_tab(p)
        return next_active

    def prune_missing(self) -> list[Path]:
        """Remove abas cujos arquivos não existem mais no disco."""
        removed: list[Path] = []
        for p in list(self.paths()):
            if is_graph_tab_path(p):
                continue
            if not p.is_file():
                self.remove_tab(p)
                removed.append(p)
        return removed

    def set_workspace(self, folder: Path | None) -> None:
        self._workspace = folder
        for tab in self._tabs:
            tab.set_workspace(folder)

    def apply_theme(self, p: theme.Palette) -> None:
        self._palette = p
        for tab in self._tabs:
            tab.apply_theme(p)
        _repolish(self)

    # ------------------------------------------------------------------ #
    # Eventos                                                            #
    # ------------------------------------------------------------------ #

    def _on_item_clicked(self, path: Path) -> None:
        self.interacted.emit()
        self.tabSelected.emit(path)

    def _on_item_close_requested(self, path: Path) -> None:
        self.interacted.emit()
        self.tabCloseRequested.emit(path)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.interacted.emit()
        super().mousePressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        bar = self._scroll.horizontalScrollBar()
        if bar is not None and bar.maximum() > 0:
            pixel = event.pixelDelta()
            px = pixel.x() or pixel.y()
            if px:
                bar.setValue(bar.value() - px)
                event.accept()
                return
            delta = event.angleDelta().x() or event.angleDelta().y()
            if delta:
                bar.setValue(bar.value() - delta // 2)
                event.accept()
                return
        super().wheelEvent(event)
