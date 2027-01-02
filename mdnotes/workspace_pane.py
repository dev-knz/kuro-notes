"""Painel individual de documento para a área de trabalho (suporta Tela Dividida)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, storage, theme
from .document_tabs import (
    GRAPH_GLOBAL_TAB_PATH,
    GRAPH_LOCAL_TAB_PATH,
    DocumentTabBar,
    DocumentTabItem,
    is_graph_tab_path,
)
from .drawing.view import DrawingView
from .editor import EditorView
from .graph_view import GraphView
from .markdown_format import MarkdownFormatBar

TAB_CACHE_MAX = 5

__all__ = [
    "CachedMarkdownState",
    "DocumentPane",
    "DocumentTabBar",
    "DocumentTabItem",
    "GRAPH_GLOBAL_TAB_PATH",
    "GRAPH_LOCAL_TAB_PATH",
    "TAB_CACHE_MAX",
    "is_graph_tab_path",
]


def _resolve_cache_key(path: Path) -> Path:
    if is_graph_tab_path(path):
        return path
    try:
        return path.resolve()
    except OSError:
        return path


def _file_stat_sig(path: Path | None) -> tuple[int, int] | None:
    if path is None or is_graph_tab_path(path):
        return None
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


@dataclass
class CachedMarkdownState:
    """Estado em memória (LRU) de uma aba Markdown aberta no painel."""

    path: Path
    markdown: str
    last_disk_text: str
    file_sig: tuple[int, int] | None
    source_mode: bool = False
    zoom_factor: float = 1.0
    scroll_y: float = 0.0
    headings: list[dict] = field(default_factory=list)
    stats_text: str = ""
    stats_tooltip: str = ""


def _repolish(widget: QWidget) -> None:
    """Força o Qt a reavaliar seletores QSS baseados em propriedades dinâmicas."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class DocumentPane(QFrame):
    """Encapsula um slot independente de documento (Editor Markdown + Canvas de Desenho/PDF).

    Cada painel mantém seu próprio estado de arquivo aberto, dirty, zoom, modo código-fonte,
    cabeçalhos de sumário e histórico de disco, permitindo trabalhar com dois documentos
    lado a lado (ou duas visões sincronizadas do mesmo arquivo).
    """

    activated = Signal(object)               # DocumentPane
    closeRequested = Signal()                # botão × no painel secundário
    tabSelected = Signal(object, Path)       # (pane, path)
    tabCloseRequested = Signal(object, Path) # (pane, path)
    renameRequested = Signal(object)         # DocumentPane (atalho F2)
    saveRequested = Signal(object, str, str) # (pane, doc_id, markdown)
    imagePasteRequested = Signal(object, str, str)
    noteLinkClicked = Signal(object, str)
    tagClicked = Signal(object, str)
    graphNodeOpenRequested = Signal(object, str)
    graphNodeOpenToSideRequested = Signal(object, str)
    graphGhostCreateRequested = Signal(object, str, str)
    graphModeChanged = Signal(object, str)
    metaUpdated = Signal(object, dict)
    exportPdfRequested = Signal(object)
    exportHtmlRequested = Signal(object)
    editorReady = Signal(object)
    drawingMetaChanged = Signal(object, int, bool)
    drawingAboutToSave = Signal(object)
    drawingSaved = Signal(object, Path, str)
    drawingSaveFailed = Signal(object, str)
    pageCountMismatch = Signal(object, int, int)
    createFlashcardRequested = Signal(object, str, int)         # (pane, selected_text, page_1based)
    createFlashcardImageRequested = Signal(object, object, int)  # (pane, QImage, page_1based)

    def __init__(
        self,
        pane_id: str,
        *,
        is_secondary: bool,
        editor_factory: Callable[[], EditorView],
        drawing_factory: Callable[[], DrawingView],
        eager_init: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.pane_id = pane_id
        self.is_secondary = is_secondary
        self._editor_factory = editor_factory
        self._drawing_factory = drawing_factory

        self.setObjectName("DocumentPane")
        self.setMinimumWidth(180)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setProperty("active", not is_secondary)
        self.setProperty("splitOpen", False)
        self.setProperty("readOnly", False)

        # Estado independente do documento aberto neste painel
        self.current: Path | None = None
        self.last_disk_text: str = ""
        self.editor_dirty: bool = False
        self.source_mode: bool = False
        self.headings: list[dict] = []
        self.stats_text: str = ""
        self.stats_tooltip: str = ""
        self.open_request: int = 0
        self.editor_loaded_once: bool = False
        self._read_only: bool = False
        self.current_file_sig: tuple[int, int] | None = None
        self._md_cache: OrderedDict[Path, CachedMarkdownState] = OrderedDict()
        self._md_cache_hits: int = 0
        self._md_cache_misses: int = 0

        # Preferências cacheadas para inicialização preguiçosa (painel secundário)
        self._workspace: Path | None = None
        self._theme_name: str = theme.LIGHT
        self._palette: theme.Palette | None = None
        self._zoom_factor: float = 1.0
        self._pen_cursor_style: str | None = None
        self._default_paper_color: str | None = None
        self._minimap_visible: bool | None = None

        self._editor: EditorView | None = None
        self._editor_container: QWidget | None = None
        self._format_bar: MarkdownFormatBar | None = None
        self._drawing_view: DrawingView | None = None
        self._graph_view: GraphView | None = None
        self._initialized: bool = False
        self._f2_shortcuts: list[QShortcut] = []

        # Cabeçalho do painel com barra de abas de documentos abertos
        self.header = QFrame(self)
        self.header.setObjectName("PaneHeader")
        self.header.setMinimumWidth(0)
        self.header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.header.setFixedHeight(34)
        self.header.installEventFilter(self)

        self.tab_bar = DocumentTabBar(self.header)
        self.tab_bar.tabSelected.connect(lambda p: self.tabSelected.emit(self, p))
        self.tab_bar.tabCloseRequested.connect(lambda p: self.tabCloseRequested.emit(self, p))
        self.tab_bar.interacted.connect(lambda: self.activated.emit(self))

        # Rótulo oculto mantido para compatibilidade programática
        self.header_title = QLabel(i18n.tr("editor.empty_message"), self.header)
        self.header_title.setObjectName("PaneTitle")
        self.header_title.hide()

        self._fallback_read_only_badge = QLabel(i18n.tr("topbar.status.readonly"), self.header)
        self._fallback_read_only_badge.setObjectName("PaneReadOnlyBadge")
        self._fallback_read_only_badge.setToolTip(i18n.tr("pane.read_only_tooltip"))
        self._fallback_read_only_badge.hide()

        self.header_stats = QLabel("", self.header)
        self.header_stats.setObjectName("PaneStats")
        self.header_stats.installEventFilter(self)
        self.header_stats.hide()

        self.create_card_btn = QToolButton(self.header)
        self.create_card_btn.setObjectName("PaneCreateCardBtn")
        self.create_card_btn.setText(i18n.tr("topbar.create_card"))
        self.create_card_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.create_card_btn.setIconSize(QSize(13, 13))
        self.create_card_btn.setFixedHeight(22)
        self.create_card_btn.setToolTip(i18n.tr("topbar.create_card_tooltip"))
        self.create_card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.create_card_btn.installEventFilter(self)
        self.create_card_btn.clicked.connect(
            lambda: self.createFlashcardRequested.emit(self, "", 0)
        )
        self.create_card_btn.hide()

        self._header_layout = QHBoxLayout(self.header)
        self._header_layout.setContentsMargins(0, 0, 6, 0)
        self._header_layout.setSpacing(6)
        self._header_layout.addWidget(self.tab_bar, 1)
        self._header_layout.addWidget(self.header_stats)
        self._header_layout.addWidget(self.create_card_btn)

        self.close_btn: QToolButton | None = None
        if self.is_secondary:
            self.close_btn = QToolButton(self.header)
            self.close_btn.setObjectName("PaneCloseBtn")
            self.close_btn.setIconSize(QSize(13, 13))
            self.close_btn.setFixedSize(QSize(22, 22))
            self.close_btn.setToolTip(i18n.tr("pane.close_split_tooltip"))
            self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.close_btn.clicked.connect(self.closeRequested)
            self._header_layout.addWidget(self.close_btn)

        self.surface_stack = QStackedWidget(self)
        self.surface_stack.setObjectName("PaneSurfaceStack")
        self.surface_stack.setMinimumWidth(0)
        self.surface_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.surface_stack, 1)

        if eager_init:
            self.ensure_initialized()

    def minimumSizeHint(self) -> QSize:
        return QSize(180, 120)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if bool(self.property("splitOpen")):
            self.header_stats.setVisible(self.width() >= 360)

    # ------------------------------------------------------------------ #
    # Inicialização e superfícies                                        #
    # ------------------------------------------------------------------ #

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    @property
    def editor(self) -> EditorView:
        self.ensure_initialized()
        assert self._editor is not None
        return self._editor

    @property
    def format_bar(self) -> MarkdownFormatBar:
        self.ensure_initialized()
        assert self._format_bar is not None
        return self._format_bar

    @property
    def drawing_view(self) -> DrawingView:
        self.ensure_initialized()
        assert self._drawing_view is not None
        return self._drawing_view

    @property
    def graph_view(self) -> GraphView:
        self.ensure_initialized()
        if self._graph_view is None:
            gv = GraphView(preview=False, parent=self.surface_stack)
            gv.nodeOpenRequested.connect(lambda nid: self.graphNodeOpenRequested.emit(self, nid))
            gv.nodeOpenToSideRequested.connect(
                lambda nid: self.graphNodeOpenToSideRequested.emit(self, nid)
            )
            gv.ghostCreateRequested.connect(
                lambda nid, title: self.graphGhostCreateRequested.emit(self, nid, title)
            )
            gv.modeChanged.connect(lambda mode: self.graphModeChanged.emit(self, mode))
            gv.installEventFilter(self)
            if self._palette is not None:
                gv.apply_theme(self._palette)
            gv.retranslate_ui()
            self._graph_view = gv
            self.surface_stack.addWidget(gv)
        return self._graph_view

    def is_graph(self) -> bool:
        return is_graph_tab_path(self.current)

    def ensure_initialized(self) -> None:
        """Instancia editor Markdown e canvas de desenho (sob demanda para o painel direito)."""
        if self._initialized:
            return
        self._initialized = True

        editor = self._editor_factory()
        drawing_view = self._drawing_factory()
        self._editor = editor
        self._drawing_view = drawing_view

        editor_container = QWidget(self.surface_stack)
        editor_container.setObjectName("MarkdownEditorContainer")
        format_bar = MarkdownFormatBar(editor_container)
        format_bar.formatRequested.connect(self._on_format_requested)
        format_bar.installEventFilter(self)
        format_bar.hide()

        ec_layout = QVBoxLayout(editor_container)
        ec_layout.setContentsMargins(0, 0, 0, 0)
        ec_layout.setSpacing(0)
        ec_layout.addWidget(format_bar)
        ec_layout.addWidget(editor, 1)

        self._editor_container = editor_container
        self._format_bar = format_bar

        self.surface_stack.addWidget(editor_container)
        self.surface_stack.addWidget(drawing_view)
        self.surface_stack.setCurrentWidget(editor_container)

        editor.saveRequested.connect(self._on_editor_save_requested)
        editor.imagePasteRequested.connect(self._on_editor_image_pasted)
        editor.noteLinkClicked.connect(lambda href: self.noteLinkClicked.emit(self, href))
        if hasattr(editor, "tagClicked"):
            editor.tagClicked.connect(lambda tag: self.tagClicked.emit(self, tag))
        editor.metaUpdated.connect(self._on_editor_meta_updated)
        if hasattr(editor, "formatStateChanged"):
            editor.formatStateChanged.connect(format_bar.apply_format_state)
        editor.exportPdfRequested.connect(lambda: self.exportPdfRequested.emit(self))
        editor.exportHtmlRequested.connect(lambda: self.exportHtmlRequested.emit(self))
        editor.ready.connect(lambda: self.editorReady.emit(self))
        if hasattr(editor, "createFlashcardRequested"):
            editor.createFlashcardRequested.connect(
                lambda text: self.createFlashcardRequested.emit(self, text, 0)
            )

        drawing_view.metaChanged.connect(
            lambda strokes, dirty: self.drawingMetaChanged.emit(self, strokes, dirty)
        )
        drawing_view.aboutToSave.connect(self._on_drawing_about_to_save)
        drawing_view.saved.connect(self._on_drawing_saved)
        drawing_view.saveFailed.connect(lambda msg: self.drawingSaveFailed.emit(self, msg))
        drawing_view.pageCountMismatch.connect(
            lambda saved, cur: self.pageCountMismatch.emit(self, saved, cur)
        )
        if hasattr(drawing_view, "createFlashcardRequested"):
            drawing_view.createFlashcardRequested.connect(
                lambda text, page: self.createFlashcardRequested.emit(self, text, page)
            )
        if hasattr(drawing_view, "createFlashcardImageRequested"):
            drawing_view.createFlashcardImageRequested.connect(
                lambda img, page: self.createFlashcardImageRequested.emit(self, img, page)
            )

        for target_widget in (editor, drawing_view):
            f2_sc = QShortcut(QKeySequence("F2"), target_widget)
            f2_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            f2_sc.activated.connect(lambda: self.renameRequested.emit(self))
            self._f2_shortcuts.append(f2_sc)
            target_widget.installEventFilter(self)

        if hasattr(drawing_view, "canvas"):
            drawing_view.canvas.installEventFilter(self)
            vp = drawing_view.canvas.viewport()
            if vp is not None:
                vp.installEventFilter(self)

        # Aplica estado acumulado antes da inicialização preguiçosa
        if self._workspace is not None:
            if hasattr(editor, "set_base_dir"):
                editor.set_base_dir(self._workspace)
            drawing_view.set_workspace(self._workspace)
        if self._palette is not None:
            drawing_view.apply_theme(self._palette)
            editor.set_theme(self._theme_name, self._palette.editor_bg)
            format_bar.apply_theme(self._palette)
        if hasattr(editor, "setZoomFactor"):
            editor.setZoomFactor(self._zoom_factor)
        if hasattr(editor, "set_split_mode"):
            editor.set_split_mode(bool(self.property("splitOpen")))
        if self._pen_cursor_style is not None:
            drawing_view.set_pen_cursor_style(self._pen_cursor_style, persist=False)
        if self._default_paper_color is not None:
            drawing_view.set_default_paper_color_preference(self._default_paper_color, persist=False)
        if self._minimap_visible is not None:
            drawing_view.toggle_minimap(self._minimap_visible, persist=False)
        if self._read_only:
            if hasattr(editor, "set_read_only"):
                editor.set_read_only(True)
            drawing_view.set_read_only(True)
        self._update_format_bar_visibility()

    def _on_format_requested(self, cmd: str, value: object) -> None:
        self.activated.emit(self)
        if self._read_only or self._editor is None:
            return
        if hasattr(self._editor, "apply_format"):
            self._editor.apply_format(cmd, value)

    def _update_format_bar_visibility(self) -> None:
        if self._format_bar is None:
            return
        show_bar = (
            self.current is not None
            and not self.is_drawing()
            and not self.is_graph()
            and not self._read_only
        )
        self._format_bar.setVisible(show_bar)

    def _on_editor_save_requested(self, doc_id: str, markdown: str) -> None:
        if self._read_only:
            return
        self.saveRequested.emit(self, doc_id, markdown)

    def _on_editor_image_pasted(self, data_url: str, filename: str) -> None:
        if self._read_only:
            return
        self.imagePasteRequested.emit(self, data_url, filename)

    def _on_drawing_about_to_save(self) -> None:
        if self._read_only:
            return
        self.drawingAboutToSave.emit(self)

    def _on_drawing_saved(self, path: Path, text: str) -> None:
        if self._read_only:
            return
        self.drawingSaved.emit(self, path, text)

    def _on_editor_meta_updated(self, *args) -> None:
        if len(args) == 1 and isinstance(args[0], dict):
            self.metaUpdated.emit(self, args[0])

    # ------------------------------------------------------------------ #
    # Estado visual, foco, somente leitura e metadados                   #
    # ------------------------------------------------------------------ #

    @property
    def read_only(self) -> bool:
        return self._read_only

    @property
    def read_only_badge(self) -> QLabel:
        active = self.tab_bar.active_tab()
        if active is not None:
            return active.read_only_badge
        return self._fallback_read_only_badge

    def set_read_only(self, read_only: bool) -> None:
        next_val = bool(read_only)
        changed = next_val != self._read_only
        self._read_only = next_val
        if next_val:
            self.editor_dirty = False
        self.tab_bar.set_read_only(self.current, next_val)
        self._fallback_read_only_badge.setVisible(next_val and self.tab_bar.active_tab() is None)
        if bool(self.property("readOnly")) != next_val:
            self.setProperty("readOnly", next_val)
            _repolish(self)
        if self._initialized:
            assert self._editor is not None and self._drawing_view is not None
            if hasattr(self._editor, "set_read_only"):
                self._editor.set_read_only(next_val)
            self._drawing_view.set_read_only(next_val)
        self._update_format_bar_visibility()
        if changed:
            self.read_only_badge.update()

    def is_drawing(self) -> bool:
        return self.current is not None and (
            storage.is_drawing(self.current) or storage.is_paged_document(self.current)
        )

    def watched_file(self) -> Path | None:
        if self.is_drawing() and self._drawing_view is not None and self._drawing_view.path is not None:
            return self._drawing_view.path
        return self.current

    def is_active(self) -> bool:
        return bool(self.property("active"))

    def set_active(self, active: bool) -> None:
        if bool(self.property("active")) == bool(active):
            return
        self.setProperty("active", bool(active))
        _repolish(self)
        _repolish(self.header_title)
        active_tab = self.tab_bar.active_tab()
        if active_tab is not None:
            _repolish(active_tab)

    def attach_tab_bar_to_header(self) -> None:
        """Restaura a barra de abas dentro do cabeçalho próprio deste painel."""
        if self.tab_bar.parent() is not self.header:
            self.tab_bar.setParent(self.header)
            self._header_layout.insertWidget(0, self.tab_bar, 1)
        self.tab_bar.set_inline_mode(False)
        self.tab_bar.show()
        self.header.setVisible(True)

    def detach_tab_bar_from_header(self) -> None:
        """Remove a barra de abas do cabeçalho do painel e oculta a faixa extra."""
        if self.tab_bar.parent() is self.header:
            self._header_layout.removeWidget(self.tab_bar)
        self.header.setVisible(False)

    def set_split_open(self, split_open: bool) -> None:
        is_split = bool(split_open)
        self.header.setVisible(is_split or self.tab_bar.parent() is self.header)
        self.header_stats.setVisible(is_split)
        self.create_card_btn.setVisible(is_split)
        if self._editor is not None and hasattr(self._editor, "set_split_mode"):
            self._editor.set_split_mode(is_split)
        if bool(self.property("splitOpen")) == is_split:
            return
        self.setProperty("splitOpen", is_split)
        _repolish(self)
        active_tab = self.tab_bar.active_tab()
        if active_tab is not None:
            _repolish(active_tab)

    def set_header_title(self, title: str) -> None:
        text = title.strip() if title else "Nenhuma nota aberta"
        self.header_title.setText(text)
        self.header_title.setToolTip(text if title else "")

    def set_header_stats(self, text: str, tooltip: str = "") -> None:
        self.stats_text = text
        self.stats_tooltip = tooltip
        self.header_stats.setText(text)
        self.header_stats.setToolTip(tooltip)

    def show_surface(self) -> None:
        if not self._initialized:
            return
        assert self._drawing_view is not None and self._editor_container is not None
        if self.is_graph():
            self.surface_stack.setCurrentWidget(self.graph_view)
        elif self.is_drawing():
            self.surface_stack.setCurrentWidget(self._drawing_view)
        else:
            self.surface_stack.setCurrentWidget(self._editor_container)
        self._update_format_bar_visibility()

    def focus_surface(self) -> None:
        if not self._initialized:
            return
        if self.is_graph() and self._graph_view is not None:
            self._graph_view.setFocus()
        elif self.is_drawing() and self._drawing_view is not None:
            self._drawing_view.canvas.setFocus()
        elif self.current is not None and self._editor is not None:
            self._editor.focus_editor()

    # ------------------------------------------------------------------ #
    # Zoom, workspace, tema e limpeza                                    #
    # ------------------------------------------------------------------ #

    @property
    def zoom_factor(self) -> float:
        if self._editor is not None and hasattr(self._editor, "zoomFactor"):
            try:
                return float(self._editor.zoomFactor())
            except (TypeError, ValueError):
                pass
        return self._zoom_factor

    def set_zoom_factor(self, factor: float) -> None:
        self._zoom_factor = float(factor)
        if self._editor is not None and hasattr(self._editor, "setZoomFactor"):
            self._editor.setZoomFactor(self._zoom_factor)

    def set_workspace(self, folder: Path | None) -> None:
        self._workspace = folder
        self.tab_bar.set_workspace(folder)
        if not self._initialized:
            return
        if self._editor is not None and hasattr(self._editor, "set_base_dir"):
            self._editor.set_base_dir(folder)
        if self._drawing_view is not None:
            self._drawing_view.set_workspace(folder)

    def set_pen_cursor_style(self, style: str, *, persist: bool = True) -> None:
        self._pen_cursor_style = style
        if self._drawing_view is not None:
            self._drawing_view.set_pen_cursor_style(style, persist=persist)

    def set_default_paper_color_preference(self, color: str, *, persist: bool = True) -> None:
        self._default_paper_color = color
        if self._drawing_view is not None:
            self._drawing_view.set_default_paper_color_preference(color, persist=persist)

    def set_minimap_visible(self, visible: bool, *, persist: bool = True) -> None:
        self._minimap_visible = bool(visible)
        if self._drawing_view is not None:
            self._drawing_view.toggle_minimap(bool(visible), persist=persist)

    def retranslate_ui(self) -> None:
        self._fallback_read_only_badge.setText(i18n.tr("topbar.status.readonly"))
        self._fallback_read_only_badge.setToolTip(i18n.tr("pane.read_only_tooltip"))
        self.create_card_btn.setText(i18n.tr("topbar.create_card"))
        self.create_card_btn.setToolTip(i18n.tr("topbar.create_card_tooltip"))
        if self.close_btn is not None:
            self.close_btn.setToolTip(i18n.tr("pane.close_split_tooltip"))
        tabs = getattr(self.tab_bar, "_tabs", ())
        for tab in tabs.values() if isinstance(tabs, dict) else tabs:
            tab.read_only_badge.setText(i18n.tr("topbar.status.readonly"))
            tab.read_only_badge.setToolTip(i18n.tr("pane.read_only_tooltip"))
            tab.dirty_dot.setToolTip(i18n.tr("pane.dirty_tooltip"))
            tab.close_btn.setToolTip(i18n.tr("pane.close_tab_tooltip"))
        if self._format_bar is not None:
            self._format_bar.retranslate_ui()
        if self._editor is not None and hasattr(self._editor, "retranslate_ui"):
            self._editor.retranslate_ui()
        if self._graph_view is not None:
            self._graph_view.retranslate_ui()

    def apply_theme(self, theme_name: str, p: theme.Palette) -> None:
        self._theme_name = theme_name
        self._palette = p
        self.tab_bar.apply_theme(p)
        self.create_card_btn.setIcon(icons.icon("flashcards", p.muted, size=13))
        if self.close_btn is not None:
            self.close_btn.setIcon(icons.icon("close", p.muted, size=13))
        if self._initialized:
            assert self._drawing_view is not None and self._editor is not None
            self._drawing_view.apply_theme(p)
            self._editor.set_theme(theme_name, p.editor_bg)
            if self._format_bar is not None:
                self._format_bar.apply_theme(p)
            if self._graph_view is not None:
                self._graph_view.apply_theme(p)
        _repolish(self)

    def capture_markdown_cache(
        self,
        *,
        path: Path | None = None,
        markdown: str | None = None,
        file_sig: tuple[int, int] | None = None,
    ) -> None:
        """Armazena ou atualiza no cache LRU (até 5 itens) o estado da aba Markdown."""
        target = path if path is not None else self.current
        if (
            target is None
            or is_graph_tab_path(target)
            or storage.is_drawing(target)
            or storage.is_paged_document(target)
        ):
            return
        key = _resolve_cache_key(target)
        text = markdown if markdown is not None else self.last_disk_text
        sig = file_sig if file_sig is not None else (
            self.current_file_sig if self.current_file_sig is not None else _file_stat_sig(key)
        )
        scroll_y = 0.0
        if self._editor is not None and hasattr(self._editor, "scroll_position"):
            try:
                scroll_y = float(self._editor.scroll_position())
            except (TypeError, ValueError):
                scroll_y = 0.0
        entry = CachedMarkdownState(
            path=key,
            markdown=text,
            last_disk_text=text,
            file_sig=sig,
            source_mode=self.source_mode,
            zoom_factor=float(self.zoom_factor),
            scroll_y=scroll_y,
            headings=list(self.headings),
            stats_text=self.stats_text,
            stats_tooltip=self.stats_tooltip,
        )
        self._md_cache.pop(key, None)
        self._md_cache[key] = entry
        while len(self._md_cache) > TAB_CACHE_MAX:
            self._md_cache.popitem(last=False)

    def get_cached_markdown(self, path: Path) -> CachedMarkdownState | None:
        """Retorna entrada válida do cache LRU se o arquivo no disco não foi alterado."""
        key = _resolve_cache_key(path)
        entry = self._md_cache.get(key)
        if entry is None:
            return None
        cur_sig = _file_stat_sig(key)
        if cur_sig is not None and entry.file_sig == cur_sig:
            self._md_cache.move_to_end(key)
            self._md_cache_hits += 1
            return entry
        self._md_cache.pop(key, None)
        return None

    def invalidate_tab_cache(self, path: Path | None = None, *, is_dir: bool = False) -> None:
        """Invalida o cache LRU de Markdown e de Desenho/PDF para `path` (ou tudo se None)."""
        if path is None:
            self._md_cache.clear()
            if self._drawing_view is not None:
                self._drawing_view.invalidate_cache()
            return
        target = _resolve_cache_key(path)
        for key in list(self._md_cache):
            if key == target or (is_dir and key.is_relative_to(target)):
                self._md_cache.pop(key, None)
        if self._drawing_view is not None:
            self._drawing_view.invalidate_cache(target, is_dir=is_dir)
            if not is_dir and storage.is_paged_document(target):
                self._drawing_view.invalidate_cache(storage.pdf_annotation_path(target))

    def relocate_tab_cache(self, old_path: Path, new_path: Path, *, is_dir: bool = False) -> None:
        """Migra entradas do cache LRU após renomear ou mover arquivo/pasta."""
        old_key = _resolve_cache_key(old_path)
        new_key = _resolve_cache_key(new_path)
        updated: list[tuple[Path, Path, CachedMarkdownState]] = []
        for key, entry in list(self._md_cache.items()):
            new_entry_path: Path | None = None
            if key == old_key:
                new_entry_path = new_key
            elif is_dir and key.is_relative_to(old_key):
                new_entry_path = _resolve_cache_key(new_key / key.relative_to(old_key))
            if new_entry_path is not None:
                updated.append((key, new_entry_path, entry))
        for old_k, new_k, entry in updated:
            self._md_cache.pop(old_k, None)
            entry.path = new_k
            self._md_cache[new_k] = entry
        if self._drawing_view is not None:
            self._drawing_view.relocate_cache(old_key, new_key, is_dir=is_dir)
            if not is_dir and storage.is_paged_document(new_key):
                self._drawing_view.relocate_cache(
                    storage.pdf_annotation_path(old_key),
                    storage.pdf_annotation_path(new_key),
                )

    def relocate_view_state(self, old_path: Path, new_path: Path) -> None:
        if self._drawing_view is not None:
            self._drawing_view.relocate_view_state(old_path, new_path)

    def release_paged_handles(self) -> None:
        if self._drawing_view is not None:
            self._drawing_view.canvas.pdf_cache.close_all()

    def cleanup(self) -> None:
        self._md_cache.clear()
        if not self._initialized:
            return
        if self._drawing_view is not None:
            self._drawing_view.cleanup()
        if self._editor is not None and hasattr(self._editor, "cleanup"):
            self._editor.cleanup()

    # ------------------------------------------------------------------ #
    # Detecção de clique para ativação do painel                         #
    # ------------------------------------------------------------------ #

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.activated.emit(self)
        super().mousePressEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress:
            if obj is not self.close_btn:
                self.activated.emit(self)
        return super().eventFilter(obj, event)
