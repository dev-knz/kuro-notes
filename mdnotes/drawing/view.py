"""Visualização de um caderno de desenho (.taedraw): canvas + barra flutuante + desfazer/refazer + auto-save."""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEvent,
    QIODevice,
    QMimeData,
    QObject,
    QPoint,
    QPointF,
    QRunnable,
    QSettings,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QImage,
    QIntValidator,
    QKeyEvent,
    QKeySequence,
    QPixmap,
    QShortcut,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons, storage
from ..color_popover import ColorPickerPopover
from ..drawing_model import (
    BACKGROUNDS,
    BRUSH_CHALK,
    DEFAULT_BLANK_PAGE_HEIGHT,
    DEFAULT_GRID_SPACING,
    DEFAULT_PALETTE_SLOTS,
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    PAGE_WIDTH,
    PAPER_CREAM_GOODNOTES,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    WIDTH_HIGHLIGHTER,
    DrawingFormatError,
    DrawingImage,
    DrawingPage,
    PenSettings,
    Stroke,
    dumps_color_palette,
    dumps_document,
    loads_color_palette,
    loads_document,
    new_image_id,
    new_page_id,
    new_stroke_id,
    normalize_background_color,
    normalize_brush_style,
    normalize_grid_spacing,
    normalize_palette_slot,
)
from ..pdf_engine import PdfEngineError, export_annotated_pdf, resolve_pdf_path
from ..pdf_nav import PdfNavDrawer, PdfSearchBar, PdfSearchMatch, search_notebook_pdf
from ..pen_popover import PenSettingsPopover
from ..theme import BLUE, DARK, Palette
from .canvas import (
    DEFAULT_PEN_CURSOR,
    DOCK_LEFT_PADDING_PX,
    MIN_IMAGE_SIZE,
    PEN_CURSOR_SETTINGS_KEY,
    PEN_CURSOR_STYLES,
    TOOL_CHALK,
    TOOL_ERASER,
    TOOL_HAND,
    TOOL_INSERT_SPACE,
    TOOL_LASER,
    TOOL_LASSO,
    TOOL_PEN,
    TOOL_SELECT,
    TOOL_SHAPE,
    TOOL_TAPE,
    CanvasSceneSnapshot,
    DrawingCanvas,
)
from .chalk_popover import ChalkSettingsPopover, default_chalk_settings
from .chalk_sound import (
    CHALK_SOUND_ENABLED_KEY,
    CHALK_SOUND_VOLUME_KEY,
    DEFAULT_CHALK_SOUND_ENABLED,
    DEFAULT_CHALK_SOUND_VOLUME,
    normalize_chalk_sound_volume,
)
from .commands import (
    ClearAnnotationsResult,
    _ClearAllAnnotationsCommand,
    _ImageChangeCommand,
    _ImageTransformCommand,
    _PageInsertCommand,
    _PageRemoveCommand,
    _StrokeChangeCommand,
    _StrokeColorCommand,
    _StrokeGeometryCommand,
    _TapeChangeCommand,
)
from .context_dock import (
    CONTEXT_DOCK_RIGHT_MARGIN,
    ContextThicknessPopover,
    ContextualToolDock,
    EraserModePopover,
    EraserOptionsPopover,
)
from .minimap import InfiniteMinimap
from .popovers import (
    PageStylePopover,
    _chalk_dropdown_icon,
    _page_nav_icon,
    _pen_dropdown_icon,
    _right_padded_icon,
    _swatch_icon,
    _widget_contains_global,
)
from .preset_dock import (
    DEFAULT_PEN_PRESETS,
    PEN_DOCK_COLLAPSED_KEY,
    PEN_PRESET_TOOL_HIGHLIGHTER,
    PEN_PRESET_TOOL_PEN,
    PEN_PRESETS_SETTINGS_KEY,
    PenPreset,
    PenPresetDock,
    dumps_pen_presets,
    loads_pen_presets,
)
from .tape import DEFAULT_TAPE_COLOR, TAPE_WIDTH_PRESETS, OcclusionTape

AUTOSAVE_DEBOUNCE_MS = 700
VIEW_STATE_DEBOUNCE_MS = 300
VIEW_STATE_PREFIX = "viewState/"
DRAWING_TAB_CACHE_MAX = 2
PEN_SETTINGS_KEY = "drawingPenSettings"
CHALK_SETTINGS_KEY = "drawingChalkSettings"


def _resolve_cache_key(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _file_stat_sig(path: Path | None) -> tuple[int, int] | None:
    if path is None:
        return None
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


@dataclass
class _CachedDrawingEntry:
    path: Path
    snapshot: CanvasSceneSnapshot
    file_sig: tuple[int, int] | None
    last_text: str
    source_page_count: int | None
    dirty: bool
    doc_token: int
    change_revision: int
    saved_revision: int
COLOR_PALETTE_KEY = "drawingColorPalette"
DEFAULT_PAPER_COLOR_KEY = "drawingDefaultPaperColor"
MINIMAP_VISIBLE_KEY = "drawingMinimapVisible"
STROKES_CLIPBOARD_MIME = "application/x-taedraw-strokes"
_LEGACY_STROKES_CLIPBOARD_MIME = "application/x-taenotes-strokes"
TOOLBAR_COLOR_SLOT_INDICES: tuple[int, ...] = (0, 1, 4, 2, 5)
PEN_SIZE_PRESETS: dict[str, float] = {"thin": 1.6, "medium": 2.6, "thick": 4.2}
CHALK_SIZE_PRESETS: dict[str, float] = {"thin": 3.5, "medium": 5.5, "thick": 8.5}
HIGHLIGHTER_SIZE_PRESETS: dict[str, float] = {"thin": 10.0, "medium": 16.0, "thick": 24.0}

COLOR_LABELS = {
    "ink": "Preto / Branco (adapta ao tema)",
    "blue": "Azul",
    "green": "Verde",
    "orange": "Laranja",
    "red": "Vermelho",
    "purple": "Roxo",
}


@dataclass(frozen=True)
class _DrawingSaveSnapshot:
    """Snapshot imutável O(1) por traço para serialização e escrita em background."""

    doc_token: int
    revision: int
    path: Path
    background: str
    background_color: str | None
    mode: str
    pages: tuple[DrawingPage, ...]
    page_stroke_dicts: tuple[tuple[dict, ...], ...] = ()
    grid_spacing: int = DEFAULT_GRID_SPACING
    source_page_count: int | None = None


class _SaveRevisionTracker:
    """Controle thread-safe da revisão mais recente por documento para descartar saves obsoletos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_token = 0
        self._latest_by_token: dict[int, int] = {}

    def reset_document(self) -> int:
        with self._lock:
            self._next_token += 1
            token = self._next_token
            self._latest_by_token[token] = 0
            return token

    def mark_revision(self, doc_token: int, revision: int) -> None:
        with self._lock:
            cur = self._latest_by_token.get(doc_token, 0)
            if revision > cur:
                self._latest_by_token[doc_token] = revision

    def is_current(self, doc_token: int, revision: int) -> bool:
        with self._lock:
            return self._latest_by_token.get(doc_token) == revision


class _SaveWorkerSignals(QObject):
    finished = Signal(int, int, str, str)  # (doc_token, revision, text, error_msg)


class _AsyncSaveWorker(QRunnable):
    """Serializa JSON e grava atomicamente fora da thread da UI."""

    def __init__(
        self,
        snapshot: _DrawingSaveSnapshot,
        tracker: _SaveRevisionTracker,
        signals: _SaveWorkerSignals,
        on_done=None,
    ) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self._snapshot = snapshot
        self._tracker = tracker
        self._signals = signals
        self._on_done = on_done

    def _emit_finished(self, doc_token: int, revision: int, text: str, error_msg: str) -> None:
        try:
            self._signals.finished.emit(doc_token, revision, text, error_msg)
        except RuntimeError:
            pass  # receiver já destruído durante encerramento

    def run(self) -> None:
        try:
            snap = self._snapshot
            if not self._tracker.is_current(snap.doc_token, snap.revision):
                return
            if not snap.path.exists():
                return
            try:
                text = dumps_document(
                    background=snap.background,
                    pages=list(snap.pages),
                    background_color=snap.background_color,
                    mode=snap.mode,
                    base_dir=snap.path.parent,
                    page_stroke_dicts=snap.page_stroke_dicts or None,
                    grid_spacing=snap.grid_spacing,
                    source_page_count=snap.source_page_count,
                )
                # Checa novamente antes do I/O: revisão mais nova prevalece e evita sobrescrever dados recentes
                if not self._tracker.is_current(snap.doc_token, snap.revision):
                    return
                storage.write_note(snap.path, text)
            except OSError as exc:
                self._emit_finished(snap.doc_token, snap.revision, "", str(exc))
                return
            self._emit_finished(snap.doc_token, snap.revision, text, "")
        finally:
            if self._on_done is not None:
                self._on_done(self)


class _ResponsiveToolbar(QFrame):
    """Barra superior que permite encolhimento livre no QSplitter sem impor largura mínima rígida."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.height() if self.height() > 0 else 48)


class DrawingView(QWidget):
    """Área central para arquivos .taedraw."""

    metaChanged = Signal(int, bool)   # (nº de traços, tem alterações não salvas)
    aboutToSave = Signal()            # emitido imediatamente antes de gravar no disco
    saved = Signal(Path, str)         # (caminho salvo, texto JSON gravado)
    saveFailed = Signal(str)
    # (páginas salvas originalmente, páginas atuais) quando um e-book reflowable muda de paginação
    pageCountMismatch = Signal(int, int)
    createFlashcardRequested = Signal(str, int)  # (texto_selecionado, página_1based)
    createFlashcardImageRequested = Signal(object, int)  # (QImage_recorte, página_1based_ou_0)
    focusModeToggled = Signal(bool)

    def __init__(
        self,
        parent=None,
        use_opengl: bool = False,
        autosave_ms: int = AUTOSAVE_DEBOUNCE_MS,
        settings: QSettings | None = None,
        view_state_prefix: str = VIEW_STATE_PREFIX,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("DrawingView")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._settings = settings if settings is not None else QSettings()
        self._view_state_prefix = view_state_prefix
        self._read_only: bool = False
        self._focus_mode_active: bool = False
        self._tool_before_read_only: str = TOOL_PEN
        self._path: Path | None = None
        self._source_page_count: int | None = None
        self._palette: Palette | None = None
        self._extra_dirty = False
        self._last_text = ""
        self._needs_fit = False
        self._app_filter_installed = False
        self._pen_btn_arrow_clicked = False
        self._chalk_btn_arrow_clicked = False
        self._color_slots: list[str] = self._load_color_palette()
        self._pen_presets: list[PenPreset] = self._load_pen_presets()
        self._pen_preset_dock_enabled: bool = False
        self._active_color_slot: int = 0
        self._editing_color_slot: int = 0
        self._color_popover_mode: str = "slot"  # "slot" ou "paper"
        self._color_popover_anchor: QWidget | None = None
        self._palette_dirty: bool = False
        self._default_paper_color: str | None = self._load_default_paper_color()
        self._paper_pref_dirty: bool = False
        self._paste_repeat_count: int = 0
        self._last_copied_page_id: str | None = None
        self._minimap_user_visible: bool = bool(
            self._settings.value(MINIMAP_VISIBLE_KEY, True, bool)
        )

        # Pool dedicado (1 worker serializado) para auto-save assíncrono não-bloqueante
        self._save_pool = QThreadPool(self)
        self._save_pool.setMaxThreadCount(1)
        self._workers_lock = threading.Lock()
        self._active_workers: set[_AsyncSaveWorker] = set()
        self._save_signals = _SaveWorkerSignals(self)
        self._save_signals.finished.connect(
            self._on_async_save_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        self._revision_tracker = _SaveRevisionTracker()
        self._doc_token: int = self._revision_tracker.reset_document()
        self._change_revision: int = 0
        self._saved_revision: int = 0
        self._async_save_in_flight: bool = False
        self._deferred_save: bool = False
        self._file_sig: tuple[int, int] | None = None
        self._doc_cache: OrderedDict[Path, _CachedDrawingEntry] = OrderedDict()
        self._inflight_token_paths: dict[int, Path] = {}
        self._cache_hits: int = 0
        self._cache_misses: int = 0

        self.canvas = DrawingCanvas(self, use_opengl=use_opengl)
        self._undo = QUndoStack(self)
        self._save_timer = QTimer(self, singleShot=True, interval=autosave_ms)
        self._save_timer.timeout.connect(self.save_async)

        self.canvas.strokeAdded.connect(self._on_stroke_added)
        self.canvas.strokeEnded.connect(self._on_canvas_stroke_ended)
        self.canvas.strokesErased.connect(self._on_strokes_erased)
        self.canvas.strokesTransformed.connect(self._on_strokes_transformed)
        self.canvas.strokeSelectionChanged.connect(self._update_selection_bar)
        self.canvas.strokeCopyRequested.connect(self.copy_selected_strokes)
        self.canvas.strokeDuplicateRequested.connect(self.duplicate_selected_strokes)
        self.canvas.strokeDeleteRequested.connect(self.delete_selected_strokes)
        self.canvas.imageAdded.connect(self._on_image_added)
        self.canvas.imageRemoved.connect(self._on_image_removed)
        self.canvas.imageTransformed.connect(self._on_image_transformed)
        self.canvas.imageFilesDropped.connect(self._on_image_files_dropped)
        self.canvas.tapeAdded.connect(self._on_tape_added)
        self.canvas.tapesErased.connect(self._on_tapes_erased)
        self.canvas.tapeRevealedChanged.connect(self._on_tape_revealed_changed)
        self.canvas.tapesRevealedBatchChanged.connect(self._on_tapes_revealed_batch_changed)
        self.canvas.zoomChanged.connect(self._update_zoom_label)
        self.canvas.verticalScrollBar().valueChanged.connect(self._update_selection_bar)
        self.canvas.horizontalScrollBar().valueChanged.connect(self._update_selection_bar)
        self.canvas.verticalScrollBar().valueChanged.connect(self._refresh_minimap)
        self.canvas.horizontalScrollBar().valueChanged.connect(self._refresh_minimap)
        self.canvas.currentPageChanged.connect(self._on_current_page_changed)
        self.canvas.verticalScrollBar().rangeChanged.connect(self._position_context_dock)
        self.canvas.interactionStarted.connect(self.hide_pen_popover)
        self.canvas.interactionStarted.connect(self.hide_chalk_popover)
        self.canvas.interactionStarted.connect(self.hide_color_popover)
        self.canvas.interactionStarted.connect(self.hide_page_popover)
        self.canvas.interactionStarted.connect(self.hide_context_popovers)
        self.canvas.createFlashcardRequested.connect(self.createFlashcardRequested)
        self.canvas.createFlashcardImageRequested.connect(self.createFlashcardImageRequested)
        self._undo.indexChanged.connect(self._on_stack_changed)

        # Posição de leitura/viewport por documento (QSettings; não suja o arquivo)
        self._workspace: Path | None = None
        self._view_state_armed = False
        self._view_restore_token = 0
        self._pending_view_state: dict | None = None
        self._view_save_timer = QTimer(self, singleShot=True, interval=VIEW_STATE_DEBOUNCE_MS)
        self._view_save_timer.timeout.connect(self._save_view_state)
        self.canvas.zoomChanged.connect(self._schedule_view_state_save)
        self.canvas.verticalScrollBar().valueChanged.connect(self._schedule_view_state_save)
        self.canvas.horizontalScrollBar().valueChanged.connect(self._schedule_view_state_save)

        self._pdf_search_matches: list[PdfSearchMatch] = []
        self._pdf_search_index: int = -1
        self._pending_pdf_search_query: str = ""
        self._pdf_search_timer = QTimer(self, singleShot=True, interval=180)
        self._pdf_search_timer.timeout.connect(self._execute_pending_pdf_search)

        self.pdf_nav_drawer = PdfNavDrawer(self)
        self.pdf_nav_drawer.hide()
        self.pdf_nav_drawer.pageSelected.connect(self._on_nav_page_selected)
        self.pdf_nav_drawer.closed.connect(self._on_nav_drawer_closed)
        self.pdf_nav_drawer.clearAllAnnotationsRequested.connect(
            self.confirm_and_clear_all_annotations
        )

        self._build_toolbar()

        self._toolbar_divider = QFrame(self)
        self._toolbar_divider.setObjectName("DrawToolbarDivider")
        self._toolbar_divider.setFrameShape(QFrame.Shape.NoFrame)
        self._toolbar_divider.setFixedHeight(1)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._toolbar)
        root_layout.addWidget(self._toolbar_divider)

        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        body_layout.addWidget(self.pdf_nav_drawer)
        body_layout.addWidget(self.canvas, 1)
        root_layout.addLayout(body_layout, 1)

        self.pdf_search_bar = PdfSearchBar(self)
        self.pdf_search_bar.queryChanged.connect(self._on_pdf_search_query_changed)
        self.pdf_search_bar.nextRequested.connect(self.next_pdf_search_match)
        self.pdf_search_bar.prevRequested.connect(self.prev_pdf_search_match)
        self.pdf_search_bar.closed.connect(self.close_pdf_search)

        self._build_pen_preset_dock()
        self._build_context_tool_dock()
        self._build_selection_bar()
        self._build_minimap()
        self._build_pen_popover()
        self._build_chalk_popover()
        self._build_color_popover()
        self._build_page_popover()
        self._build_shortcuts()

        # Restaura preferências independentes da caneta, giz, cursor, som do giz e paleta de cores
        saved_pen = self._load_pen_settings()
        saved_chalk = self._load_chalk_settings()
        self.canvas.set_pen_settings(saved_pen)
        self.canvas.set_chalk_settings(saved_chalk)
        self.canvas.set_pen_cursor_style(self._load_pen_cursor_style())
        self.canvas.set_color(self._color_slots[self._active_color_slot])
        self.pen_popover.set_pen_settings(saved_pen, emit=False)
        self.pen_popover.set_color(self.canvas.color)
        self.chalk_popover.set_chalk_settings(saved_chalk, emit=False)
        self.chalk_popover.set_color(self.canvas.color)

        chalk_sound_enabled = self._load_chalk_sound_enabled()
        chalk_sound_volume = self._load_chalk_sound_volume()
        self.canvas.set_chalk_sound_enabled(chalk_sound_enabled)
        self.canvas.set_chalk_sound_volume(chalk_sound_volume)
        self.chalk_popover.set_chalk_sound_enabled(chalk_sound_enabled, emit=False)
        self.chalk_popover.set_chalk_sound_volume(chalk_sound_volume, emit=False)

        self._refresh_all_color_slot_buttons()
        self._current_page_1based = 1
        self._total_pages = 1
        self._sync_toolbar_state()
        self.retranslate_ui()
        self._sync_pdf_controls()
        self._on_current_page_changed(1, max(1, self.canvas.page_count))

    # ------------------------------------------------------------------ #
    # Barra de ferramentas flutuante                                     #
    # ------------------------------------------------------------------ #

    def _tool_button(
        self,
        tooltip: str,
        checkable: bool = True,
        cls: type[QToolButton] = QToolButton,
        parent: QWidget | None = None,
    ) -> QToolButton:
        btn = cls(parent if parent is not None else self._toolbar)
        btn.setObjectName("DrawToolBtn")
        btn.setAutoRaise(True)
        btn.setCheckable(checkable)
        btn.setToolTip(tooltip)
        btn.setIconSize(QSize(20, 20))
        btn.setFixedSize(34, 34)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return btn

    def _separator(self, parent: QWidget | None = None, *, height: int = 22) -> QFrame:
        sep = QFrame(parent if parent is not None else self._toolbar)
        sep.setObjectName("DrawToolbarSep")
        sep.setFixedSize(1, height)
        return sep

    def _toolbar_group(self) -> tuple[QFrame, QHBoxLayout]:
        group = QFrame(self._toolbar)
        group.setObjectName("DrawToolbarGroup")
        grp_layout = QHBoxLayout(group)
        grp_layout.setContentsMargins(0, 0, 0, 0)
        grp_layout.setSpacing(8)
        return group, grp_layout

    def _build_toolbar(self) -> None:
        self._toolbar = _ResponsiveToolbar(self)
        self._toolbar.setObjectName("DrawToolbar")
        self._toolbar.setFixedHeight(48)
        row = QHBoxLayout(self._toolbar)
        row.setContentsMargins(14, 4, 14, 4)
        row.setSpacing(14)
        row.addStretch(1)

        # Grupo 1: Ferramentas (Caneta, Marca-texto, Borracha, Laço, Espaço vertical, Selecionar imagem, Mão, Laser)
        self._tools_group_frame, tools_row = self._toolbar_group()
        self.pen_btn = self._tool_button(
            i18n.tr("draw.tool.pen"),
            parent=self._tools_group_frame,
        )
        self.pen_btn.setIconSize(QSize(27, 20))
        self.pen_btn.setFixedSize(38, 34)
        self.pen_btn.installEventFilter(self)

        # Marca-texto no grupo de ferramentas (espessuras fina/média/grossa ficam na barra contextual direita)
        self.width_btns: dict[str, QToolButton] = {}
        self._width_group = QButtonGroup(self)
        self._width_group.setExclusive(True)
        hl_btn = self._tool_button(
            i18n.tr("draw.tool.highlighter"),
            parent=self._tools_group_frame,
        )
        self._width_group.addButton(hl_btn)
        hl_btn.clicked.connect(lambda _=False: self.set_width_preset("highlighter"))
        self.width_btns["highlighter"] = hl_btn

        self.chalk_btn = self._tool_button(
            i18n.tr("drawing.tool.chalk"),
            parent=self._tools_group_frame,
        )
        self.chalk_btn.setIconSize(QSize(27, 20))
        self.chalk_btn.setFixedSize(38, 34)
        self.chalk_btn.installEventFilter(self)

        self.eraser_btn = self._tool_button(
            i18n.tr("draw.tool.eraser"),
            parent=self._tools_group_frame,
        )
        self.shape_btn = self._tool_button(
            i18n.tr("draw.tool.shapes"),
            parent=self._tools_group_frame,
        )
        self.tape_btn = self._tool_button(
            i18n.tr("draw.tool.tape"),
            parent=self._tools_group_frame,
        )
        self.lasso_btn = self._tool_button(
            i18n.tr("draw.tool.lasso"),
            parent=self._tools_group_frame,
        )
        self.insert_space_btn = self._tool_button(
            i18n.tr("draw.tool.insert_space"),
            parent=self._tools_group_frame,
        )
        self.select_btn = self._tool_button(
            i18n.tr("draw.tool.select"),
            parent=self._tools_group_frame,
        )
        self.hand_btn = self._tool_button(
            i18n.tr("draw.tool.hand"),
            parent=self._tools_group_frame,
        )
        self.laser_btn = self._tool_button(
            i18n.tr("draw.tool.laser"),
            parent=self._tools_group_frame,
        )
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        self._tool_group.addButton(self.pen_btn)
        self._tool_group.addButton(self.chalk_btn)
        self._tool_group.addButton(self.eraser_btn)
        self._tool_group.addButton(self.shape_btn)
        self._tool_group.addButton(self.tape_btn)
        self._tool_group.addButton(self.lasso_btn)
        self._tool_group.addButton(self.insert_space_btn)
        self._tool_group.addButton(self.select_btn)
        self._tool_group.addButton(self.hand_btn)
        self._tool_group.addButton(self.laser_btn)
        self.pen_btn.clicked.connect(self._on_pen_button_clicked)
        self.chalk_btn.clicked.connect(self._on_chalk_button_clicked)
        self.eraser_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_ERASER))
        self.shape_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_SHAPE))
        self.tape_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_TAPE))
        self.lasso_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_LASSO))
        self.insert_space_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_INSERT_SPACE))
        self.select_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_SELECT))
        self.hand_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_HAND))
        self.laser_btn.clicked.connect(lambda _=False: self.set_tool(TOOL_LASER))
        tools_row.addWidget(self.pen_btn)
        tools_row.addWidget(self.width_btns["highlighter"])
        tools_row.addWidget(self.chalk_btn)
        tools_row.addWidget(self.eraser_btn)
        tools_row.addWidget(self.shape_btn)
        tools_row.addWidget(self.tape_btn)
        tools_row.addWidget(self.lasso_btn)
        tools_row.addWidget(self.insert_space_btn)
        tools_row.addWidget(self.select_btn)
        tools_row.addWidget(self.hand_btn)
        tools_row.addWidget(self.laser_btn)
        row.addWidget(self._tools_group_frame)
        row.addWidget(self._separator())

        # Grupo 2: Imagem + Undo/Redo (cores e espessuras ficam exclusivamente na barra contextual direita)
        self._style_group_frame, style_row = self._toolbar_group()
        self.image_btn = self._tool_button(
            i18n.tr("draw.action.insert_image"),
            checkable=False,
            parent=self._style_group_frame,
        )
        self.image_btn.clicked.connect(self.choose_and_insert_image)
        self.undo_btn = self._tool_button(
            i18n.tr("draw.action.undo"),
            checkable=False,
            parent=self._style_group_frame,
        )
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn = self._tool_button(
            i18n.tr("draw.action.redo"),
            checkable=False,
            parent=self._style_group_frame,
        )
        self.redo_btn.clicked.connect(self.redo)
        style_row.addWidget(self.image_btn)
        style_row.addWidget(self.undo_btn)
        style_row.addWidget(self.redo_btn)
        row.addWidget(self._style_group_frame)
        row.addWidget(self._separator())

        # Grupo 3: Navegação de página, papel/grade, busca no PDF, exportar e zoom
        self._doc_group_frame, doc_row = self._toolbar_group()
        self.nav_drawer_btn = self._tool_button(
            i18n.tr("draw.action.nav_drawer"),
            checkable=True,
            parent=self._doc_group_frame,
        )
        self.nav_drawer_btn.toggled.connect(self.toggle_nav_drawer)

        self.add_page_btn = self._tool_button(
            i18n.tr("draw.action.add_page"),
            checkable=False,
            parent=self._doc_group_frame,
        )
        self.add_page_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.add_page_btn.setIconSize(QSize(18, 18))
        self.add_page_btn.clicked.connect(self.insert_blank_page_after_current)

        self.remove_page_btn = self._tool_button(
            i18n.tr("draw.action.remove_page"),
            checkable=False,
            parent=self._doc_group_frame,
        )
        self.remove_page_btn.setIconSize(QSize(15, 15))
        self.remove_page_btn.setEnabled(False)
        self.remove_page_btn.clicked.connect(lambda _=False: self.remove_current_page(confirm=True))

        self.prev_page_btn = QToolButton(self._doc_group_frame)
        self.prev_page_btn.setObjectName("DrawPageNavBtn")
        self.prev_page_btn.setAutoRaise(True)
        self.prev_page_btn.setFixedSize(22, 24)
        self.prev_page_btn.setIconSize(QSize(14, 14))
        self.prev_page_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_page_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.prev_page_btn.setToolTip(i18n.tr("draw.action.prev_page"))
        self.prev_page_btn.setEnabled(False)
        self.prev_page_btn.clicked.connect(self.go_prev_page)

        self.page_label = QToolButton(self._doc_group_frame)
        self.page_label.setObjectName("DrawPageLabel")
        self.page_label.setAutoRaise(True)
        self.page_label.setText("1 / 1")
        self.page_label.setMinimumWidth(40)
        self.page_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.page_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.page_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.page_label.setToolTip(i18n.tr("draw.page.counter_tooltip", current=1, total=1))
        self.page_label.clicked.connect(self.start_page_jump)

        self.page_jump_input = QLineEdit(self._doc_group_frame)
        self.page_jump_input.setObjectName("DrawPageJumpInput")
        self.page_jump_input.setFixedWidth(48)
        self.page_jump_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_jump_input.setValidator(QIntValidator(1, 99999, self.page_jump_input))
        self.page_jump_input.setToolTip(i18n.tr("draw.page.jump_input_tooltip"))
        self.page_jump_input.returnPressed.connect(self._commit_page_jump)
        self.page_jump_input.installEventFilter(self)
        self.page_jump_input.hide()

        self.next_page_btn = QToolButton(self._doc_group_frame)
        self.next_page_btn.setObjectName("DrawPageNavBtn")
        self.next_page_btn.setAutoRaise(True)
        self.next_page_btn.setFixedSize(22, 24)
        self.next_page_btn.setIconSize(QSize(14, 14))
        self.next_page_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_page_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.next_page_btn.setToolTip(i18n.tr("draw.action.next_page"))
        self.next_page_btn.setEnabled(False)
        self.next_page_btn.clicked.connect(self.go_next_page)

        self.bg_btn = self._tool_button(
            i18n.tr("page.section.style"),
            checkable=False,
            parent=self._doc_group_frame,
        )
        self.bg_btn.clicked.connect(self.toggle_page_popover)

        self.invert_pdf_btn = self._tool_button(
            i18n.tr("draw.action.invert_pdf"),
            checkable=True,
            parent=self._doc_group_frame,
        )
        self.invert_pdf_btn.toggled.connect(self.set_invert_pdf_colors)
        self.invert_pdf_btn.hide()

        self.pdf_search_btn = self._tool_button(
            i18n.tr("draw.action.pdf_search"),
            checkable=False,
            parent=self._doc_group_frame,
        )
        self.pdf_search_btn.clicked.connect(self.open_pdf_search)
        self.pdf_search_btn.hide()

        doc_row.addWidget(self.nav_drawer_btn)
        doc_row.addWidget(self.add_page_btn)
        doc_row.addWidget(self.remove_page_btn)
        page_nav_row = QHBoxLayout()
        page_nav_row.setContentsMargins(0, 0, 0, 0)
        page_nav_row.setSpacing(0)
        page_nav_row.addWidget(self.prev_page_btn)
        page_nav_row.addWidget(self.page_label)
        page_nav_row.addWidget(self.page_jump_input)
        page_nav_row.addWidget(self.next_page_btn)
        doc_row.addLayout(page_nav_row)
        self._page_sep = self._separator(self._doc_group_frame, height=14)
        doc_row.addWidget(self._page_sep)
        doc_row.addWidget(self.bg_btn)
        doc_row.addWidget(self.invert_pdf_btn)
        doc_row.addWidget(self.pdf_search_btn)
        row.addWidget(self._doc_group_frame)
        row.addStretch(1)

        self._view_group_frame, view_row = self._toolbar_group()
        self.reset_zoom_btn = QToolButton(self._view_group_frame)
        self.reset_zoom_btn.setObjectName("DrawZoomBtn")
        self.reset_zoom_btn.setAutoRaise(True)
        self.reset_zoom_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reset_zoom_btn.setIconSize(QSize(18, 14))
        self.reset_zoom_btn.setText("100%")
        self.reset_zoom_btn.setToolTip(i18n.tr("draw.action.reset_zoom"))
        self.reset_zoom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_zoom_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset_zoom_btn.clicked.connect(self.reset_zoom)

        self.focus_mode_btn = self._tool_button(
            i18n.tr("draw.action.focus_mode"),
            checkable=True,
            parent=self._view_group_frame,
        )
        self.focus_mode_btn.clicked.connect(
            lambda checked=False: self.focusModeToggled.emit(bool(checked))
        )
        view_row.addWidget(self.reset_zoom_btn)
        view_row.addWidget(self.focus_mode_btn)
        row.addWidget(self._view_group_frame)

        self._undo.canUndoChanged.connect(self.undo_btn.setEnabled)
        self._undo.canRedoChanged.connect(self.redo_btn.setEnabled)
        self.undo_btn.setEnabled(False)
        self.redo_btn.setEnabled(False)

    def _build_pen_preset_dock(self) -> None:
        self.pen_preset_dock = PenPresetDock(self)
        self.pen_preset_dock.set_presets(self._pen_presets)
        collapsed = bool(self._settings.value(PEN_DOCK_COLLAPSED_KEY, False, bool))
        self.pen_preset_dock.set_collapsed(collapsed, emit=False)
        self.pen_preset_dock.presetSelected.connect(self.apply_pen_preset)
        self.pen_preset_dock.savePresetRequested.connect(self.save_current_to_preset_slot)
        self.pen_preset_dock.resetPresetRequested.connect(self.reset_preset_slot)
        self.pen_preset_dock.collapsedChanged.connect(self._on_pen_dock_collapsed_changed)
        if not self._pen_preset_dock_enabled:
            self.pen_preset_dock.hide()
        else:
            self.pen_preset_dock.raise_()
        self._sync_canvas_left_padding()

    def _build_context_tool_dock(self) -> None:
        self.context_tool_dock = ContextualToolDock(self)
        self.context_thickness_popover = ContextThicknessPopover(self)
        self.eraser_mode_popover = EraserModePopover(self)
        self.eraser_options_popover = EraserOptionsPopover(self)

        self.context_tool_dock.penClicked.connect(self._on_context_pen_clicked)
        self.context_tool_dock.highlighterClicked.connect(
            lambda: self.set_width_preset("highlighter")
        )
        self.context_tool_dock.chalkClicked.connect(self._on_context_chalk_clicked)
        self.context_tool_dock.thicknessClicked.connect(self.toggle_context_thickness_popover)
        self.context_tool_dock.customColorClicked.connect(
            lambda: self._on_context_color_picker_clicked(self.context_tool_dock.custom_color_btn)
        )
        self.context_tool_dock.colorSlotSelected.connect(self._on_context_color_slot_clicked)

        self.context_tool_dock.eraserModeClicked.connect(self.toggle_eraser_mode_popover)
        self.context_tool_dock.eraserOptionsClicked.connect(self.toggle_eraser_options_popover)
        self.context_tool_dock.eraserSizeSelected.connect(self.set_eraser_size_preset)

        self.context_tool_dock.shapeKindSelected.connect(self.set_shape_kind)
        self.context_tool_dock.shapeColorClicked.connect(
            lambda: self._on_context_color_picker_clicked(self.context_tool_dock.shape_color_btn)
        )

        self.context_tool_dock.tapeWidthSelected.connect(self.set_tape_width_preset)
        self.context_tool_dock.tapeColorSelected.connect(self.set_tape_color)
        self.context_tool_dock.tapeCustomColorClicked.connect(
            self._on_context_tape_custom_color_clicked
        )
        self.context_tool_dock.tapeRevealAllClicked.connect(
            lambda: self.reveal_all_tapes_on_current_page()
        )
        self.context_tool_dock.tapeHideAllClicked.connect(
            lambda: self.hide_all_tapes_on_current_page()
        )

        self.context_thickness_popover.widthPresetSelected.connect(self.set_width_preset)
        self.eraser_mode_popover.highlighterOnlyChanged.connect(self.set_eraser_highlighter_only)
        self.eraser_options_popover.highlighterOnlyToggled.connect(self.set_eraser_highlighter_only)
        self.eraser_options_popover.scribbleEraseToggled.connect(self._on_eraser_scribble_toggled)
        self.eraser_options_popover.sideButtonEraserToggled.connect(
            self._on_eraser_side_button_toggled
        )

    def _on_context_pen_clicked(self) -> None:
        if self.canvas.tool == TOOL_PEN and not self.canvas.is_highlighter:
            self.toggle_pen_popover()
            return
        self.set_tool(TOOL_PEN)

    def _on_context_chalk_clicked(self) -> None:
        if self.canvas.tool == TOOL_CHALK:
            self.toggle_chalk_popover()
            return
        self.set_tool(TOOL_CHALK)

    def _on_context_color_slot_clicked(self, slot_idx: int) -> None:
        if slot_idx == self._active_color_slot:
            anchor = self.context_tool_dock.custom_color_btn
            for pos, idx in enumerate(self.context_tool_dock._quick_slot_indices):
                if idx == slot_idx and pos < len(self.context_tool_dock.color_swatch_btns):
                    anchor = self.context_tool_dock.color_swatch_btns[pos]
                    break
            self._on_context_color_picker_clicked(anchor)
            return
        self.select_color_slot(slot_idx)

    def _on_context_color_picker_clicked(self, anchor: QWidget) -> None:
        if (
            self.color_popover.isVisible()
            and self._color_popover_mode == "slot"
            and self._color_popover_anchor is anchor
        ):
            self.hide_color_popover()
            return
        self.open_color_popover(self._active_color_slot, anchor=anchor)

    def hide_context_popovers(self) -> None:
        for attr in (
            "context_thickness_popover",
            "eraser_mode_popover",
            "eraser_options_popover",
        ):
            pop = getattr(self, attr, None)
            if pop is not None and pop.isVisible():
                pop.hide()
        self._sync_app_event_filter()

    def _position_context_popover(self, pop: QWidget, anchor: QWidget) -> None:
        pop.adjustSize()
        dock = self.context_tool_dock
        anchor_mid = anchor.mapTo(self, QPoint(0, anchor.height() // 2))
        x = max(8, dock.x() - pop.width() - 8)
        min_y = self._toolbar.y() + self._toolbar.height() + 8
        max_y = max(min_y, self.height() - pop.height() - 8)
        y = max(min_y, min(anchor_mid.y() - pop.height() // 2, max_y))
        pop.move(x, y)
        pop.raise_()

    def _active_thickness_anchor(self) -> QWidget:
        dock = self.context_tool_dock
        return dock.shape_thickness_btn if dock.mode == "shapes" else dock.thickness_btn

    def toggle_context_thickness_popover(self) -> None:
        if self._read_only:
            return
        if self.context_thickness_popover.isVisible():
            self.context_thickness_popover.hide()
            self._sync_app_event_filter()
            return
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.eraser_mode_popover.hide()
        self.eraser_options_popover.hide()
        self._position_context_popover(
            self.context_thickness_popover, self._active_thickness_anchor()
        )
        self.context_thickness_popover.show()
        self.context_thickness_popover.raise_()
        self._sync_app_event_filter()

    def toggle_eraser_mode_popover(self) -> None:
        if self._read_only:
            return
        if self.eraser_mode_popover.isVisible():
            self.eraser_mode_popover.hide()
            self._sync_app_event_filter()
            return
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.context_thickness_popover.hide()
        self.eraser_options_popover.hide()
        self.eraser_mode_popover.set_highlighter_only(self.canvas.eraser_highlighter_only)
        self._position_context_popover(
            self.eraser_mode_popover, self.context_tool_dock.eraser_mode_btn
        )
        self.eraser_mode_popover.show()
        self.eraser_mode_popover.raise_()
        self._sync_app_event_filter()

    def toggle_eraser_options_popover(self) -> None:
        if self._read_only:
            return
        if self.eraser_options_popover.isVisible():
            self.eraser_options_popover.hide()
            self._sync_app_event_filter()
            return
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.context_thickness_popover.hide()
        self.eraser_mode_popover.hide()
        ps = self.canvas.pen_settings
        self.eraser_options_popover.sync_state(
            highlighter_only=self.canvas.eraser_highlighter_only,
            scribble_erase=ps.riscar_apagar,
            side_button_eraser=ps.botao_borracha,
        )
        self._position_context_popover(
            self.eraser_options_popover, self.context_tool_dock.eraser_options_btn
        )
        self.eraser_options_popover.show()
        self.eraser_options_popover.raise_()
        self._sync_app_event_filter()

    def set_eraser_size_preset(self, preset: str) -> None:
        if self._read_only:
            return
        self.canvas.set_eraser_size_preset(preset)
        self._sync_context_tool_dock()

    def set_eraser_highlighter_only(self, enabled: bool) -> None:
        if self._read_only:
            return
        self.canvas.set_eraser_highlighter_only(enabled)
        self._sync_context_tool_dock()

    def set_shape_kind(self, kind: str) -> None:
        if self._read_only:
            return
        self.canvas.set_shape_kind(kind)
        if self.canvas.tool != TOOL_SHAPE:
            self.set_tool(TOOL_SHAPE)
            return
        self._sync_context_tool_dock()

    def _on_eraser_scribble_toggled(self, enabled: bool) -> None:
        if self._read_only:
            return
        updated = replace(self.canvas.pen_settings, riscar_apagar=bool(enabled))
        self.canvas.set_pen_settings(updated)
        self._save_pen_settings(updated)
        if hasattr(self, "pen_popover"):
            self.pen_popover.set_pen_settings(updated, emit=False)
        self._sync_context_tool_dock()

    def _on_eraser_side_button_toggled(self, enabled: bool) -> None:
        if self._read_only:
            return
        updated = replace(self.canvas.pen_settings, botao_borracha=bool(enabled))
        self.canvas.set_pen_settings(updated)
        self._save_pen_settings(updated)
        if hasattr(self, "pen_popover"):
            self.pen_popover.set_pen_settings(updated, emit=False)
        self._sync_context_tool_dock()

    def _current_width_preset_key(self) -> str | None:
        is_pen = (self.canvas.tool == TOOL_PEN and not self.canvas.is_highlighter) or (
            self.canvas.tool == TOOL_SHAPE
        )
        is_hl = self.canvas.tool == TOOL_PEN and self.canvas.is_highlighter
        is_chalk = self.canvas.tool == TOOL_CHALK
        presets = (
            HIGHLIGHTER_SIZE_PRESETS
            if is_hl
            else (CHALK_SIZE_PRESETS if is_chalk else (PEN_SIZE_PRESETS if is_pen else None))
        )
        if presets is None:
            return None
        for k, w in presets.items():
            if abs(self.canvas.pen_width - w) < 0.15:
                return k
        return None

    def _sync_context_tool_dock(self) -> None:
        if not hasattr(self, "context_tool_dock"):
            return
        if self._read_only:
            self.hide_context_popovers()
            self.context_tool_dock.set_mode("hidden")
            return

        tool = self.canvas.tool
        if tool in (TOOL_PEN, TOOL_CHALK):
            if self.eraser_mode_popover.isVisible():
                self.eraser_mode_popover.hide()
            if self.eraser_options_popover.isVisible():
                self.eraser_options_popover.hide()
            active_tool = (
                "highlighter"
                if (tool == TOOL_PEN and self.canvas.is_highlighter)
                else ("chalk" if tool == TOOL_CHALK else "pen")
            )
            width_key = self._current_width_preset_key()
            quick_indices = tuple(TOOLBAR_COLOR_SLOT_INDICES)
            quick_colors: list[str] = []
            quick_tooltips: list[str] = []
            for i in quick_indices:
                if i < len(self._color_slots):
                    slot_val = self._color_slots[i]
                    quick_colors.append(self.resolve_palette_color(slot_val))
                    key_num = i + 1
                    if slot_val in COLOR_LABELS:
                        color_label = i18n.tr(f"draw.color.name.{slot_val}")
                        quick_tooltips.append(
                            i18n.tr("draw.color.slot", label=color_label, num=key_num)
                        )
                    else:
                        quick_tooltips.append(
                            i18n.tr("draw.color.slot_custom", hex=slot_val.upper(), num=key_num)
                        )
            self.context_tool_dock.sync_writing_state(
                active_tool=active_tool,
                width_preset=width_key,
                quick_colors=quick_colors,
                quick_slot_indices=quick_indices,
                active_slot_index=self._active_color_slot,
                quick_tooltips=quick_tooltips,
            )
            self.context_thickness_popover.set_active_preset(width_key)
            self.context_tool_dock.set_mode("writing")
            self._position_context_dock()
        elif tool == TOOL_ERASER:
            if self.context_thickness_popover.isVisible():
                self.context_thickness_popover.hide()
            self.context_tool_dock.sync_eraser_state(
                size_preset=self.canvas.eraser_size_preset,
                highlighter_only=self.canvas.eraser_highlighter_only,
            )
            self.eraser_mode_popover.set_highlighter_only(self.canvas.eraser_highlighter_only)
            ps = self.canvas.pen_settings
            self.eraser_options_popover.sync_state(
                highlighter_only=self.canvas.eraser_highlighter_only,
                scribble_erase=ps.riscar_apagar,
                side_button_eraser=ps.botao_borracha,
            )
            self.context_tool_dock.set_mode("eraser")
            self._position_context_dock()
        elif tool == TOOL_SHAPE:
            if self.eraser_mode_popover.isVisible():
                self.eraser_mode_popover.hide()
            if self.eraser_options_popover.isVisible():
                self.eraser_options_popover.hide()
            width_key = self._current_width_preset_key()
            active_hex = self.resolve_palette_color(self.canvas.color)
            self.context_tool_dock.sync_shapes_state(
                shape_kind=self.canvas.shape_kind,
                width_preset=width_key,
                active_color_hex=active_hex,
            )
            self.context_thickness_popover.set_active_preset(width_key)
            self.context_tool_dock.set_mode("shapes")
            self._position_context_dock()
        elif tool == TOOL_TAPE:
            self.hide_context_popovers()
            self.context_tool_dock.sync_tape_state(
                width_preset=self._tape_width_preset_key(),
                active_color_hex=self.canvas.tape_color,
            )
            self.context_tool_dock.set_mode("tape")
            self._position_context_dock()
        else:
            self.hide_context_popovers()
            self.context_tool_dock.set_mode("hidden")

    def _tape_width_preset_key(self) -> str:
        cur = self.canvas.tape_width
        return min(TAPE_WIDTH_PRESETS, key=lambda k: abs(TAPE_WIDTH_PRESETS[k] - cur))

    def set_tape_width_preset(self, key: str) -> None:
        if self._read_only or key not in TAPE_WIDTH_PRESETS:
            return
        self.canvas.set_tape_width(TAPE_WIDTH_PRESETS[key])
        self._sync_context_tool_dock()

    def set_tape_color(self, color_hex: str) -> None:
        if self._read_only:
            return
        self.canvas.set_tape_color(color_hex)
        self._sync_context_tool_dock()

    def _on_context_tape_custom_color_clicked(self) -> None:
        if self._read_only:
            return
        if self.color_popover.isVisible() and self._color_popover_mode == "tape":
            self.hide_color_popover()
            return
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_page_popover()
        self.hide_context_popovers()
        self._color_popover_mode = "tape"
        self._color_popover_anchor = self.context_tool_dock.tape_custom_color_btn
        self.color_popover.set_slot_title(i18n.tr("draw.tape.color_custom").rstrip("."))
        self.color_popover.set_color(self.canvas.tape_color, emit=False)
        self._reposition_color_popover()
        self.color_popover.show()
        self.color_popover.raise_()
        self._sync_app_event_filter()

    def _position_context_dock(self, *_args) -> None:
        if not hasattr(self, "context_tool_dock"):
            return
        dock = self.context_tool_dock
        if self._read_only or dock.mode == "hidden":
            dock.hide()
            return
        canvas_rect = (
            self.canvas.geometry()
            if hasattr(self, "canvas") and self.canvas.width() > 0
            else self.rect()
        )
        sb = self.canvas.verticalScrollBar() if hasattr(self, "canvas") else None
        sb_w = 0
        if sb is not None and sb.isVisible():
            sb_w = sb.width() if sb.width() > 0 else 6
        dock.adjustSize()
        right_edge = canvas_rect.x() + canvas_rect.width() - sb_w - CONTEXT_DOCK_RIGHT_MARGIN
        x = max(canvas_rect.x() + 8, right_edge - dock.width())
        min_y = canvas_rect.y() + 10
        max_y = max(min_y, canvas_rect.y() + canvas_rect.height() - dock.height() - 10)
        centered_y = canvas_rect.y() + (canvas_rect.height() - dock.height()) // 2
        y = max(min_y, min(centered_y, max_y))
        dock.move(x, y)
        if not dock.isVisible():
            dock.show()
        dock.raise_()
        if self.context_thickness_popover.isVisible():
            self._position_context_popover(
                self.context_thickness_popover, self._active_thickness_anchor()
            )
        if self.eraser_mode_popover.isVisible():
            self._position_context_popover(self.eraser_mode_popover, dock.eraser_mode_btn)
        if self.eraser_options_popover.isVisible():
            self._position_context_popover(self.eraser_options_popover, dock.eraser_options_btn)

    def _build_selection_bar(self) -> None:
        """Mini barra flutuante embutida (overlay QFrame, sem Qt.Popup) acima da caixa de seleção."""
        self.selection_bar = QFrame(self)
        self.selection_bar.setObjectName("SelectionActionBar")
        row = QHBoxLayout(self.selection_bar)
        row.setContentsMargins(5, 3, 5, 3)
        row.setSpacing(2)

        self.selection_color_btns: list[QToolButton] = []
        for idx in range(len(DEFAULT_PALETTE_SLOTS)):
            btn = QToolButton(self.selection_bar)
            btn.setObjectName("DrawToolBtn")
            btn.setAutoRaise(True)
            btn.setIconSize(QSize(14, 14))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, i=idx: self._on_selection_color_slot_clicked(i))
            self.selection_color_btns.append(btn)
            row.addWidget(btn)

        sep = QFrame(self.selection_bar)
        sep.setObjectName("DrawToolbarSep")
        sep.setFixedSize(1, 16)
        row.addWidget(sep)

        self.selection_copy_btn = QToolButton(self.selection_bar)
        self.selection_copy_btn.setObjectName("DrawToolBtn")
        self.selection_copy_btn.setAutoRaise(True)
        self.selection_copy_btn.setIconSize(QSize(14, 14))
        self.selection_copy_btn.setToolTip(i18n.tr("draw.selection.copy_tooltip"))
        self.selection_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.selection_copy_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.selection_copy_btn.clicked.connect(self.copy_selected_strokes)
        row.addWidget(self.selection_copy_btn)

        self.selection_duplicate_btn = QToolButton(self.selection_bar)
        self.selection_duplicate_btn.setObjectName("DrawToolBtn")
        self.selection_duplicate_btn.setAutoRaise(True)
        self.selection_duplicate_btn.setIconSize(QSize(14, 14))
        self.selection_duplicate_btn.setToolTip(i18n.tr("draw.selection.duplicate_tooltip"))
        self.selection_duplicate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.selection_duplicate_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.selection_duplicate_btn.clicked.connect(self.duplicate_selected_strokes)
        row.addWidget(self.selection_duplicate_btn)

        self.selection_flashcard_btn = QToolButton(self.selection_bar)
        self.selection_flashcard_btn.setObjectName("DrawToolBtn")
        self.selection_flashcard_btn.setAutoRaise(True)
        self.selection_flashcard_btn.setIconSize(QSize(14, 14))
        self.selection_flashcard_btn.setToolTip(i18n.tr("draw.selection.flashcard_tooltip"))
        self.selection_flashcard_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.selection_flashcard_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.selection_flashcard_btn.clicked.connect(self.request_flashcard_from_selection)
        row.addWidget(self.selection_flashcard_btn)

        self.selection_delete_btn = QToolButton(self.selection_bar)
        self.selection_delete_btn.setObjectName("DrawToolBtn")
        self.selection_delete_btn.setAutoRaise(True)
        self.selection_delete_btn.setIconSize(QSize(14, 14))
        self.selection_delete_btn.setToolTip(i18n.tr("draw.selection.delete_tooltip"))
        self.selection_delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.selection_delete_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.selection_delete_btn.clicked.connect(self.delete_selected_strokes)
        row.addWidget(self.selection_delete_btn)

        self.selection_bar.adjustSize()
        self.selection_bar.hide()

    def _on_selection_color_slot_clicked(self, slot_index: int) -> None:
        if 0 <= slot_index < len(self._color_slots):
            self.recolor_selected_strokes(self._color_slots[slot_index])

    def _update_selection_bar(self, *_args) -> None:
        if not hasattr(self, "selection_bar"):
            return
        if not self.canvas.has_stroke_selection or self.canvas.is_lasso_dragging:
            self.selection_bar.hide()
            return
        vp_rect = self.canvas.selection_viewport_rect()
        if vp_rect is None or vp_rect.isNull():
            self.selection_bar.hide()
            return

        vp = self.canvas.viewport()
        top_left = vp.mapTo(self, vp_rect.topLeft().toPoint())
        bottom_right = vp.mapTo(self, vp_rect.bottomRight().toPoint())
        # Oculta se a caixa estiver completamente fora da área visível
        if bottom_right.y() < 0 or top_left.y() > self.height() or bottom_right.x() < 0 or top_left.x() > self.width():
            self.selection_bar.hide()
            return

        self.selection_bar.adjustSize()
        bw = self.selection_bar.width()
        bh = self.selection_bar.height()
        cx = (top_left.x() + bottom_right.x()) // 2
        x = max(8, min(cx - bw // 2, max(8, self.width() - bw - 8)))

        toolbar_bottom = self._toolbar.y() + self._toolbar.height() + 8
        above_y = top_left.y() - bh - 10
        if above_y >= toolbar_bottom:
            y = above_y
        else:
            below_y = bottom_right.y() + 10
            y = min(below_y, max(toolbar_bottom, self.height() - bh - 8))
        y = max(8, min(y, max(8, self.height() - bh - 8)))

        self.selection_bar.move(x, y)
        self.selection_bar.show()
        self.selection_bar.raise_()

    def _build_minimap(self) -> None:
        self.minimap = InfiniteMinimap(self.canvas, self)
        self.minimap.hide()

        self.minimap_toggle_btn = QToolButton(self)
        self.minimap_toggle_btn.setObjectName("MinimapToggleBtn")
        self.minimap_toggle_btn.setCheckable(True)
        self.minimap_toggle_btn.setChecked(self._minimap_user_visible)
        self.minimap_toggle_btn.setFixedSize(28, 28)
        self.minimap_toggle_btn.setIconSize(QSize(14, 14))
        self.minimap_toggle_btn.setToolTip(
            i18n.tr("draw.minimap.hide")
            if self._minimap_user_visible
            else i18n.tr("draw.minimap.show")
        )
        self.minimap_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minimap_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.minimap_toggle_btn.toggled.connect(self.toggle_minimap)
        self.minimap_toggle_btn.hide()

    def _reposition_minimap(self) -> None:
        if not hasattr(self, "minimap") or not hasattr(self, "minimap_toggle_btn"):
            return
        margin = 14
        bx = max(8, self.width() - self.minimap_toggle_btn.width() - margin)
        by = max(8, self.height() - self.minimap_toggle_btn.height() - margin)
        self.minimap_toggle_btn.move(bx, by)
        mx = max(8, self.width() - self.minimap.width() - margin)
        my = max(8, by - self.minimap.height() - 6)
        self.minimap.move(mx, my)
        if self.minimap.isVisible():
            self.minimap.raise_()
        if self.minimap_toggle_btn.isVisible():
            self.minimap_toggle_btn.raise_()

    def _refresh_minimap(self, *_args) -> None:
        if hasattr(self, "minimap") and self.minimap.isVisible() and not self.minimap.is_dragging_minimap:
            self.minimap.update()

    def _invalidate_minimap_content(self) -> None:
        if hasattr(self, "minimap"):
            self.minimap.invalidate_content()

    @property
    def minimap_user_visible(self) -> bool:
        return self._minimap_user_visible

    def toggle_minimap(self, visible: bool | None = None, *, persist: bool = True) -> None:
        target = (not self._minimap_user_visible) if visible is None else bool(visible)
        self._minimap_user_visible = target
        if persist:
            self._settings.setValue(MINIMAP_VISIBLE_KEY, target)
        self.minimap_toggle_btn.blockSignals(True)
        self.minimap_toggle_btn.setChecked(target)
        self.minimap_toggle_btn.blockSignals(False)
        self.minimap_toggle_btn.setToolTip(
            i18n.tr("draw.minimap.hide") if target else i18n.tr("draw.minimap.show")
        )
        show_map = self.canvas.is_infinite and self._minimap_user_visible
        self.minimap.setVisible(show_map)
        self._reposition_minimap()
        if show_map:
            self.minimap.update()

    def _build_pen_popover(self) -> None:
        self.pen_popover = PenSettingsPopover(self)
        self.pen_popover.hide()
        self.pen_popover.settingsChanged.connect(self._on_pen_settings_changed)

    def _build_chalk_popover(self) -> None:
        self.chalk_popover = ChalkSettingsPopover(self)
        self.chalk_popover.hide()
        self.chalk_popover.settingsChanged.connect(self._on_chalk_settings_changed)
        self.chalk_popover.chalkSoundToggled.connect(self.set_chalk_sound_enabled)
        self.chalk_popover.chalkSoundVolumeChanged.connect(self.set_chalk_sound_volume)
        self.chalk_popover.testSoundRequested.connect(self.test_chalk_sound)

    def _build_color_popover(self) -> None:
        self.color_popover = ColorPickerPopover(self)
        self.color_popover.hide()
        self.color_popover.colorChanged.connect(self._on_popover_color_changed)
        self.color_popover.colorCommitted.connect(self._on_popover_color_committed)
        self.color_popover.resetRequested.connect(self._on_popover_color_reset)

    def _build_page_popover(self) -> None:
        self.page_popover = PageStylePopover(self)
        self.page_popover.hide()
        self.page_popover.patternSelected.connect(self.set_background)
        self.page_popover.gridSpacingSelected.connect(self.set_grid_spacing)
        self.page_popover.paperColorSelected.connect(self._on_paper_preset_selected)
        self.page_popover.customColorRequested.connect(self.open_paper_color_popover)
        self.page_popover.clearAnnotationsRequested.connect(
            self._on_page_popover_clear_annotations
        )

    _TOOL_SHORTCUT_MAP: dict[Qt.Key, str] = {
        Qt.Key.Key_P: TOOL_PEN,
        Qt.Key.Key_B: TOOL_PEN,
        Qt.Key.Key_C: TOOL_CHALK,
        Qt.Key.Key_E: TOOL_ERASER,
        Qt.Key.Key_S: TOOL_SHAPE,
        Qt.Key.Key_T: TOOL_TAPE,
        Qt.Key.Key_L: TOOL_LASSO,
        Qt.Key.Key_K: TOOL_LASER,
        Qt.Key.Key_H: TOOL_HAND,
        Qt.Key.Key_V: TOOL_SELECT,
        Qt.Key.Key_I: TOOL_INSERT_SPACE,
    }
    _COLOR_SLOT_KEYS: tuple[Qt.Key, ...] = (
        Qt.Key.Key_1,
        Qt.Key.Key_2,
        Qt.Key.Key_3,
        Qt.Key.Key_4,
        Qt.Key.Key_5,
        Qt.Key.Key_6,
    )

    def _build_shortcuts(self) -> None:
        for keys, slot in (
            ("Ctrl+Z", self.undo),
            ("Ctrl+Y", self.redo),
            ("Ctrl+Shift+Z", self.redo),
            ("Ctrl+C", self.copy_selected_strokes),
            ("Ctrl+D", self.duplicate_selected_strokes),
            ("Ctrl+V", self.paste_from_clipboard),
            ("Ctrl+G", self.start_page_jump),
            ("Ctrl+F", self.open_pdf_search),
        ):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)

    @staticmethod
    def _is_text_input_focused() -> bool:
        focus = QApplication.focusWidget()
        if focus is None:
            return False
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
            return True
        if isinstance(focus, QComboBox) and focus.isEditable():
            return True
        return False

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            not self._read_only
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and not event.isAutoRepeat()
            and not self._is_text_input_focused()
        ):
            key = Qt.Key(event.key())
            tool = self._TOOL_SHORTCUT_MAP.get(key)
            if tool is not None:
                self.set_tool(tool)
                event.accept()
                return
            if key in self._COLOR_SLOT_KEYS:
                idx = self._COLOR_SLOT_KEYS.index(key)
                if idx < len(self._color_slots):
                    self.select_color_slot(idx)
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _reposition_toolbar(self) -> None:
        if hasattr(self, "pen_popover") and self.pen_popover.isVisible():
            self._reposition_pen_popover()
        if hasattr(self, "chalk_popover") and self.chalk_popover.isVisible():
            self._reposition_chalk_popover()
        if hasattr(self, "color_popover") and self.color_popover.isVisible():
            self._reposition_color_popover()
        if hasattr(self, "page_popover") and self.page_popover.isVisible():
            self._reposition_page_popover()
        self._reposition_pdf_search_bar()
        self._update_selection_bar()
        self._reposition_minimap()
        self._position_pen_dock()
        self._position_context_dock()

    def _position_pen_dock(self) -> None:
        if not hasattr(self, "pen_preset_dock"):
            return
        if self._read_only or not self._pen_preset_dock_enabled:
            self.pen_preset_dock.hide()
            return
        canvas_left = self.canvas.x() if hasattr(self, "canvas") else 0
        canvas_top = self.canvas.y() if hasattr(self, "canvas") else 0
        x = canvas_left if self.pen_preset_dock.is_collapsed else canvas_left + 8
        toolbar_height = max(canvas_top, self._toolbar.y() + self._toolbar.height())
        min_y = toolbar_height + 8
        dock_h = self.pen_preset_dock.height()
        viewport_h = max(0, self.height() - toolbar_height)
        centered_y = toolbar_height + (viewport_h - dock_h) // 2
        max_y = max(min_y, self.height() - dock_h - 8)
        y = max(min_y, min(centered_y, max_y))
        self.pen_preset_dock.move(x, y)
        if not self.pen_preset_dock.isVisible():
            self.pen_preset_dock.show()
        self.pen_preset_dock.raise_()

    def _reposition_pen_preset_dock(self) -> None:
        self._position_pen_dock()

    def _reposition_pdf_search_bar(self) -> None:
        if not hasattr(self, "pdf_search_bar") or not self.pdf_search_bar.isVisible():
            return
        self.pdf_search_bar.adjustSize()
        canvas_left = self.canvas.x()
        canvas_w = self.canvas.width() if self.canvas.width() > 0 else self.width()
        x = max(canvas_left + 8, canvas_left + canvas_w - self.pdf_search_bar.width() - 12)
        y = self._toolbar.y() + self._toolbar.height() + 8
        self.pdf_search_bar.move(x, y)
        self.pdf_search_bar.raise_()

    def _reposition_pen_popover(self) -> None:
        self.pen_popover.adjustSize()
        anchor = self.pen_btn.mapTo(self, QPoint(0, self.pen_btn.height()))
        max_x = max(8, self.width() - self.pen_popover.width() - 8)
        x = max(8, min(anchor.x(), max_x))
        y = self._toolbar.y() + self._toolbar.height() + 6
        self.pen_popover.move(x, y)
        self.pen_popover.raise_()

    def _reposition_chalk_popover(self) -> None:
        self.chalk_popover.adjustSize()
        anchor = self.chalk_btn.mapTo(self, QPoint(0, self.chalk_btn.height()))
        max_x = max(8, self.width() - self.chalk_popover.width() - 8)
        x = max(8, min(anchor.x(), max_x))
        y = self._toolbar.y() + self._toolbar.height() + 6
        self.chalk_popover.move(x, y)
        self.chalk_popover.raise_()

    def _reposition_color_popover(self) -> None:
        self.color_popover.adjustSize()
        anchor = self._color_popover_anchor
        if anchor is None and self._color_popover_mode == "paper":
            anchor = self.bg_btn
        if anchor is None or not anchor.isVisible():
            if hasattr(self, "context_tool_dock") and self.context_tool_dock.isVisible():
                anchor = self.context_tool_dock.custom_color_btn
            else:
                anchor = self.pen_btn
        if (
            anchor is not None
            and hasattr(self, "context_tool_dock")
            and self.context_tool_dock.isAncestorOf(anchor)
        ):
            self._position_context_popover(self.color_popover, anchor)
            return
        anchor_center = anchor.mapTo(self, QPoint(anchor.width() // 2, anchor.height()))
        max_x = max(8, self.width() - self.color_popover.width() - 8)
        x = max(8, min(anchor_center.x() - self.color_popover.width() // 2, max_x))
        y = self._toolbar.y() + self._toolbar.height() + 6
        self.color_popover.move(x, y)
        self.color_popover.raise_()

    def _reposition_page_popover(self) -> None:
        self.page_popover.adjustSize()
        anchor = self.bg_btn.mapTo(self, QPoint(self.bg_btn.width() // 2, self.bg_btn.height()))
        max_x = max(8, self.width() - self.page_popover.width() - 8)
        x = max(8, min(anchor.x() - self.page_popover.width() // 2, max_x))
        y = self._toolbar.y() + self._toolbar.height() + 6
        self.page_popover.move(x, y)
        self.page_popover.raise_()

    def _sync_app_event_filter(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        need_filter = (
            (hasattr(self, "pen_popover") and self.pen_popover.isVisible())
            or (hasattr(self, "chalk_popover") and self.chalk_popover.isVisible())
            or (hasattr(self, "color_popover") and self.color_popover.isVisible())
            or (hasattr(self, "page_popover") and self.page_popover.isVisible())
            or (
                hasattr(self, "context_thickness_popover")
                and self.context_thickness_popover.isVisible()
            )
            or (hasattr(self, "eraser_mode_popover") and self.eraser_mode_popover.isVisible())
            or (hasattr(self, "eraser_options_popover") and self.eraser_options_popover.isVisible())
        )
        if need_filter and not self._app_filter_installed:
            app.installEventFilter(self)
            self._app_filter_installed = True
        elif not need_filter and self._app_filter_installed:
            app.removeEventFilter(self)
            self._app_filter_installed = False

    def show_pen_popover(self) -> None:
        self.hide_chalk_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.hide_context_popovers()
        self.pen_btn.setProperty("suppressTooltip", True)
        self.pen_popover.set_pen_settings(self.canvas.pen_settings, emit=False)
        self.pen_popover.set_color(self.canvas.color)
        self._reposition_pen_popover()
        self.pen_popover.show()
        self.pen_popover.raise_()
        self._sync_app_event_filter()

    def hide_pen_popover(self) -> None:
        self.pen_btn.setProperty("suppressTooltip", False)
        if self.pen_popover.isVisible():
            self.pen_popover.hide()
        self._sync_app_event_filter()

    def toggle_pen_popover(self) -> None:
        if self.pen_popover.isVisible():
            self.hide_pen_popover()
        else:
            self.show_pen_popover()

    def show_chalk_popover(self) -> None:
        self.hide_pen_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.hide_context_popovers()
        self.chalk_btn.setProperty("suppressTooltip", True)
        self.chalk_popover.set_chalk_settings(self.canvas.chalk_settings, emit=False)
        self.chalk_popover.set_chalk_sound_enabled(self.canvas.chalk_sound_enabled, emit=False)
        self.chalk_popover.set_chalk_sound_volume(self.canvas.chalk_sound_volume, emit=False)
        self.chalk_popover.set_color(self.canvas.color)
        self._reposition_chalk_popover()
        self.chalk_popover.show()
        self.chalk_popover.raise_()
        self._sync_app_event_filter()

    def hide_chalk_popover(self) -> None:
        self.chalk_btn.setProperty("suppressTooltip", False)
        if hasattr(self, "chalk_popover") and self.chalk_popover.isVisible():
            self.chalk_popover.hide()
        self._sync_app_event_filter()

    def toggle_chalk_popover(self) -> None:
        if self.chalk_popover.isVisible():
            self.hide_chalk_popover()
        else:
            self.show_chalk_popover()

    def _sync_page_popover_state(self) -> None:
        if not hasattr(self, "page_popover"):
            return
        self.page_popover.sync_state(
            self.canvas.background,
            self.canvas.background_color,
            grid_spacing=self.canvas.grid_spacing,
            is_infinite=self.canvas.is_infinite,
        )

    def _update_reset_zoom_tooltip(self) -> None:
        key = (
            "draw.action.reset_zoom_infinite"
            if self.canvas.is_infinite
            else "draw.action.reset_zoom"
        )
        self.reset_zoom_btn.setToolTip(i18n.tr(key))

    def _sync_mode_ui(self) -> None:
        is_inf = self.canvas.is_infinite
        self._page_sep.setVisible(not is_inf)
        self.nav_drawer_btn.setVisible(not is_inf)
        self.add_page_btn.setVisible(not is_inf)
        self.remove_page_btn.setVisible(not is_inf)
        self.prev_page_btn.setVisible(not is_inf)
        self.next_page_btn.setVisible(not is_inf)
        if is_inf:
            self._cancel_page_jump()
            self.page_label.setVisible(False)
            self.toggle_nav_drawer(False)
            self.close_pdf_search()
        else:
            self.page_label.setVisible(not self.page_jump_input.isVisible())
        self._update_reset_zoom_tooltip()
        if hasattr(self, "minimap_toggle_btn"):
            self.minimap_toggle_btn.setVisible(is_inf)
            self.minimap.setVisible(is_inf and self._minimap_user_visible)
            self._invalidate_minimap_content()
        self._sync_page_popover_state()
        self._reposition_toolbar()

    def show_page_popover(self) -> None:
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_color_popover()
        self.hide_context_popovers()
        self._sync_page_popover_state()
        self._reposition_page_popover()
        self.page_popover.show()
        self.page_popover.raise_()
        self._sync_app_event_filter()

    def hide_page_popover(self) -> None:
        if hasattr(self, "page_popover") and self.page_popover.isVisible():
            self.page_popover.hide()
        self._sync_app_event_filter()

    def toggle_page_popover(self) -> None:
        if self.page_popover.isVisible():
            self.hide_page_popover()
        else:
            self.show_page_popover()

    def open_color_popover(self, slot_index: int | None = None, anchor: QWidget | None = None) -> None:
        """Abre o seletor de cores HSV embutido (QFrame filho) logo abaixo da paleta."""
        idx = self._active_color_slot if slot_index is None else int(slot_index)
        if not (0 <= idx < len(self._color_slots)):
            idx = 0
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_page_popover()
        self.hide_context_popovers()
        self.select_color_slot(idx)
        self._color_popover_mode = "slot"
        self._editing_color_slot = idx

        resolved = self.resolve_palette_color(self._color_slots[idx])
        default_key = DEFAULT_PALETTE_SLOTS[idx]
        default_label = i18n.tr(f"draw.color.name.{default_key}")
        self.color_popover.set_slot_title(i18n.tr("color_popover.title"))
        self.color_popover.reset_btn.setToolTip(
            i18n.tr("color_popover.reset_color_tooltip", color=default_label)
        )
        self.color_popover.set_color(resolved, emit=False)

        if anchor is None and hasattr(self, "context_tool_dock"):
            anchor = self.context_tool_dock.custom_color_btn
        self._color_popover_anchor = anchor
        self._reposition_color_popover()
        self.color_popover.show()
        self.color_popover.raise_()
        self._sync_app_event_filter()

    def open_paper_color_popover(self) -> None:
        """Abre o seletor HSV embutido (QFrame filho) para escolher/colar cor #HEX do papel."""
        self.hide_pen_popover()
        self.hide_page_popover()
        self.hide_context_popovers()
        self._color_popover_mode = "paper"

        current_hex = self.canvas.background_color or (
            PAPER_DARK_DEFAULT if self._is_dark() else PAPER_LIGHT_DEFAULT
        )
        self.color_popover.set_slot_title(i18n.tr("color_popover.paper_title"))
        self.color_popover.reset_btn.setToolTip(i18n.tr("color_popover.reset_theme_tooltip"))
        self.color_popover.set_color(current_hex, emit=False)

        self._color_popover_anchor = self.bg_btn
        self._reposition_color_popover()
        self.color_popover.show()
        self.color_popover.raise_()
        self._sync_app_event_filter()

    def hide_color_popover(self) -> None:
        if hasattr(self, "color_popover") and self.color_popover.isVisible():
            self.color_popover.hex_input.clearFocus()
            self.color_popover.hide()
        self._flush_color_palette()
        self._flush_paper_color_pref()
        self._sync_app_event_filter()

    def _on_color_picker_button_clicked(self) -> None:
        if self.color_popover.isVisible() and self._color_popover_mode == "slot":
            self.hide_color_popover()
            return
        anchor = (
            self.context_tool_dock.custom_color_btn
            if hasattr(self, "context_tool_dock")
            else None
        )
        self.open_color_popover(self._active_color_slot, anchor=anchor)

    def _is_inside_palette_trigger(self, global_pos: QPoint) -> bool:
        if self._color_popover_mode == "paper" and _widget_contains_global(self.bg_btn, global_pos):
            return True
        if hasattr(self, "context_tool_dock"):
            dock = self.context_tool_dock
            if hasattr(dock, "active_color_btn") and _widget_contains_global(
                dock.active_color_btn, global_pos
            ):
                return True
            if _widget_contains_global(dock.custom_color_btn, global_pos):
                return True
            if _widget_contains_global(dock.shape_color_btn, global_pos):
                return True
            if _widget_contains_global(dock.tape_custom_color_btn, global_pos):
                return True
            if any(_widget_contains_global(btn, global_pos) for btn in dock.color_swatch_btns):
                return True
        return False

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if obj is getattr(self, "page_jump_input", None):
            if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self._cancel_page_jump()
                return True
            if etype == QEvent.Type.FocusOut:
                self._cancel_page_jump()
                return False
        if obj is self.pen_btn and etype == QEvent.Type.MouseButtonPress:
            self._pen_btn_arrow_clicked = event.position().x() >= (self.pen_btn.width() - 12)
            return False
        if obj is self.chalk_btn and etype == QEvent.Type.MouseButtonPress:
            self._chalk_btn_arrow_clicked = event.position().x() >= (self.chalk_btn.width() - 12)
            return False

        pen_popover = getattr(self, "pen_popover", None)
        if pen_popover is not None and pen_popover.isVisible():
            if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.TabletPress):
                global_pos = event.globalPosition().toPoint()
                if _widget_contains_global(pen_popover, global_pos):
                    return False
                if _widget_contains_global(self.pen_btn, global_pos):
                    return False
                if hasattr(self, "context_tool_dock") and _widget_contains_global(
                    self.context_tool_dock.pen_btn, global_pos
                ):
                    return False
                self.hide_pen_popover()
                return False
            if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.hide_pen_popover()
                return True
            if etype == QEvent.Type.WindowDeactivate:
                self.hide_pen_popover()

        chalk_popover = getattr(self, "chalk_popover", None)
        if chalk_popover is not None and chalk_popover.isVisible():
            if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.TabletPress):
                global_pos = event.globalPosition().toPoint()
                if _widget_contains_global(chalk_popover, global_pos):
                    return False
                if _widget_contains_global(self.chalk_btn, global_pos):
                    return False
                if hasattr(self, "context_tool_dock") and _widget_contains_global(
                    self.context_tool_dock.chalk_btn, global_pos
                ):
                    return False
                self.hide_chalk_popover()
                return False
            if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.hide_chalk_popover()
                return True
            if etype == QEvent.Type.WindowDeactivate:
                self.hide_chalk_popover()

        page_popover = getattr(self, "page_popover", None)
        if page_popover is not None and page_popover.isVisible():
            if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.TabletPress):
                global_pos = event.globalPosition().toPoint()
                if _widget_contains_global(page_popover, global_pos):
                    return False
                if _widget_contains_global(self.bg_btn, global_pos):
                    return False
                self.hide_page_popover()
                return False
            if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.hide_page_popover()
                return True
            if etype == QEvent.Type.WindowDeactivate:
                self.hide_page_popover()

        color_popover = getattr(self, "color_popover", None)
        if color_popover is not None and color_popover.isVisible():
            if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.TabletPress):
                global_pos = event.globalPosition().toPoint()
                if _widget_contains_global(color_popover, global_pos):
                    return False
                if self._is_inside_palette_trigger(global_pos):
                    return False
                self.hide_color_popover()
                return False
            if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.hide_color_popover()
                return True
            if etype == QEvent.Type.WindowDeactivate:
                self.hide_color_popover()

        if hasattr(self, "context_tool_dock"):
            dock = self.context_tool_dock
            for pop_attr, trigger_btn in (
                ("context_thickness_popover", self._active_thickness_anchor()),
                ("eraser_mode_popover", dock.eraser_mode_btn),
                ("eraser_options_popover", dock.eraser_options_btn),
            ):
                pop = getattr(self, pop_attr, None)
                if pop is not None and pop.isVisible():
                    if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.TabletPress):
                        global_pos = event.globalPosition().toPoint()
                        if _widget_contains_global(pop, global_pos):
                            return False
                        if _widget_contains_global(trigger_btn, global_pos):
                            return False
                        self.hide_context_popovers()
                        return False
                    if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                        self.hide_context_popovers()
                        return True
                    if etype == QEvent.Type.WindowDeactivate:
                        self.hide_context_popovers()

        return super().eventFilter(obj, event)

    def _update_zoom_label(self, _scale: float | None = None) -> None:
        self.reset_zoom_btn.setText(f"{self.canvas.zoom_percent()}%")
        self._reposition_toolbar()
        self._refresh_minimap()

    def minimumSizeHint(self) -> QSize:
        return QSize(180, 120)

    def _sync_compact_toolbar_layout(self) -> None:
        if not hasattr(self, "add_page_btn") or not hasattr(self, "reset_zoom_btn"):
            return
        narrow = self.width() > 0 and self.width() < 520
        btn_style = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if narrow
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.reset_zoom_btn.setToolButtonStyle(btn_style)
        if hasattr(self, "page_label") and hasattr(self, "page_jump_input"):
            if narrow and not self.page_jump_input.isVisible():
                self.page_label.hide()
            elif not narrow and not self.canvas.is_infinite and not self.page_jump_input.isVisible():
                self.page_label.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_zoom_label()
        self._sync_compact_toolbar_layout()
        self._position_pen_dock()
        self._position_context_dock()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reposition_toolbar()
        if self._needs_fit:
            self._needs_fit = False
            self.canvas.reset_view()
            if self.canvas.is_infinite:
                QTimer.singleShot(0, self.canvas.reset_view)
            if self._path is not None and not self._view_state_armed:
                token = self._view_restore_token
                QTimer.singleShot(0, lambda: self._apply_view_restore(token))

    def hideEvent(self, event) -> None:
        self.hide_pen_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.hide_context_popovers()
        self.selection_bar.hide()
        self.canvas.clear_laser()
        super().hideEvent(event)

    # ------------------------------------------------------------------ #
    # Posição de leitura por documento (QSettings)                       #
    # ------------------------------------------------------------------ #

    def set_workspace(self, folder: Path | None) -> None:
        """Define a raiz do workspace usada para indexar a posição de leitura de forma portátil."""
        self._workspace = Path(folder) if folder is not None else None

    def _view_state_key(self, path: Path | None = None) -> str | None:
        path = path if path is not None else self._path
        rel = self._relative_to_workspace(path)
        return None if rel is None else self._view_state_prefix + rel

    def _relative_to_workspace(self, path: Path | None) -> str | None:
        if path is None or self._workspace is None:
            return None
        try:
            return path.resolve().relative_to(self._workspace.resolve()).as_posix()
        except (ValueError, OSError):
            return None

    def _schedule_view_state_save(self, *_args) -> None:
        if self._view_state_armed and self._path is not None:
            self._view_save_timer.start()

    def _save_view_state(self) -> None:
        """Grava página/zoom (paginado) ou centro/zoom (infinito) sem tocar no arquivo do caderno."""
        self._view_save_timer.stop()
        if not self._view_state_armed:
            return
        key = self._view_state_key()
        if key is None:
            return
        canvas = self.canvas
        state: dict = {"zoom": float(canvas.scale_factor)}
        if canvas.is_infinite:
            center = canvas.visible_center_scene()
            state["center_x"] = float(center.x())
            state["center_y"] = float(center.y())
        else:
            state["page"] = int(canvas.current_page_index)
        self._settings.setValue(key, json.dumps(state))

    def _load_view_state(self, path: Path) -> dict | None:
        key = self._view_state_key(path)
        if key is None:
            return None
        raw = self._settings.value(key, None)
        if not isinstance(raw, str):
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _begin_view_restore(self, path: Path) -> None:
        """Desarma o salvamento e agenda a restauração para depois do layout inicial."""
        self._view_state_armed = False
        self._view_save_timer.stop()
        self._pending_view_state = self._load_view_state(path)
        self._view_restore_token += 1
        token = self._view_restore_token
        if self.isVisible():
            QTimer.singleShot(0, lambda: self._apply_view_restore(token))

    def _apply_view_restore(self, token: int) -> None:
        if token != self._view_restore_token or self._path is None:
            return
        state, self._pending_view_state = self._pending_view_state, None
        canvas = self.canvas
        if state:
            try:
                zoom = float(state["zoom"]) if "zoom" in state else None
                if canvas.is_infinite:
                    if zoom is not None:
                        canvas.set_zoom_scale(zoom)
                    if "center_x" in state and "center_y" in state:
                        canvas.centerOn(float(state["center_x"]), float(state["center_y"]))
                elif canvas.page_count > 0:
                    if zoom is not None:
                        canvas.set_zoom_scale(zoom)
                    page = max(0, min(int(state.get("page", 0)), canvas.page_count - 1))
                    canvas.scroll_to_page(page)
            except (TypeError, ValueError):
                pass
        self._view_state_armed = True

    def relocate_view_state(self, old_path: Path, new_path: Path) -> None:
        """Migra as posições salvas quando um item (ou pasta) é renomeado/movido na barra lateral."""
        self._save_view_state()
        self._view_save_timer.stop()
        pairs = [(old_path, new_path)]
        if storage.is_paged_document(new_path):
            pairs.append((storage.pdf_annotation_path(old_path), storage.pdf_annotation_path(new_path)))
        for old, new in pairs:
            old_rel = self._relative_to_workspace(old)
            new_rel = self._relative_to_workspace(new)
            if old_rel is not None and new_rel is not None:
                self._migrate_view_keys(old_rel, new_rel)
            if self._path is not None:
                try:
                    self._path = new / self._path.relative_to(old)
                except ValueError:
                    pass

    def _migrate_view_keys(self, old_rel: str, new_rel: str) -> None:
        prefix = self._view_state_prefix
        old_key = prefix + old_rel
        for key in self._settings.allKeys():
            if key == old_key:
                target = prefix + new_rel
            elif key.startswith(old_key + "/"):
                target = prefix + new_rel + key[len(old_key):]
            else:
                continue
            value = self._settings.value(key)
            self._settings.remove(key)
            self._settings.setValue(target, value)

    def cleanup(self) -> None:
        """Encerra timers, workers de salvamento, popovers, undo stack e cena do canvas."""
        self._save_view_state()
        self._save_timer.stop()
        self._pdf_search_timer.stop()
        self.flush()
        self._save_pool.waitForDone()
        self.hide_pen_popover()
        self.hide_chalk_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.canvas.chalk_sound_engine.cleanup()
        if self._app_filter_installed:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._app_filter_installed = False
        self.selection_bar.hide()
        self._undo.clear()
        self.invalidate_cache()
        self.canvas.cleanup()

    def closeEvent(self, event) -> None:
        self.cleanup()
        super().closeEvent(event)

    @property
    def read_only(self) -> bool:
        return self._read_only

    def set_read_only(self, read_only: bool) -> None:
        next_val = bool(read_only)
        if next_val == self._read_only:
            return
        self._read_only = next_val
        if next_val:
            if self.canvas.tool != TOOL_HAND:
                self._tool_before_read_only = self.canvas.tool
            self._save_timer.stop()
            self._deferred_save = False
            self.hide_pen_popover()
            self.hide_chalk_popover()
            self.hide_color_popover()
            self.hide_page_popover()
            self.hide_context_popovers()
            if hasattr(self, "pen_preset_dock"):
                self.pen_preset_dock.hide()
            if hasattr(self, "context_tool_dock"):
                self.context_tool_dock.set_mode("hidden")
            self.canvas.set_read_only(True)
            self._update_selection_bar()
            self._sync_toolbar_state()
        else:
            self.canvas.set_read_only(False)
            self.canvas.set_tool(self._tool_before_read_only or TOOL_PEN)
            self._sync_toolbar_state()
            self._sync_mode_ui()
            self._sync_pdf_controls()
            self._reposition_pen_preset_dock()
            self._position_context_dock()
            self._on_current_page_changed(self.canvas.current_page_index, self.canvas.page_count)

    def _apply_read_only_toolbar_state(self) -> None:
        editable = not self._read_only
        for btn in (
            self.pen_btn,
            self.chalk_btn,
            self.eraser_btn,
            self.shape_btn,
            self.tape_btn,
            self.lasso_btn,
            self.insert_space_btn,
            self.select_btn,
            self.laser_btn,
            self.image_btn,
            self.add_page_btn,
            self.bg_btn,
        ):
            btn.setEnabled(editable)
        for btn in self.width_btns.values():
            btn.setEnabled(editable)
        self.undo_btn.setEnabled(editable and self._undo.canUndo())
        self.redo_btn.setEnabled(editable and self._undo.canRedo())
        if not editable:
            self.remove_page_btn.setEnabled(False)
            if hasattr(self, "pen_preset_dock"):
                self.pen_preset_dock.hide()
            if hasattr(self, "context_tool_dock"):
                self.context_tool_dock.set_mode("hidden")
        self._sync_canvas_left_padding()
        self._sync_clear_annotations_actions()

    def _sync_toolbar_state(self) -> None:
        is_pen = self.canvas.tool == TOOL_PEN and not self.canvas.is_highlighter
        is_hl = self.canvas.tool == TOOL_PEN and self.canvas.is_highlighter
        is_chalk = self.canvas.tool == TOOL_CHALK

        self._tool_group.setExclusive(False)
        self.pen_btn.setChecked(is_pen)
        self.chalk_btn.setChecked(is_chalk)
        self.eraser_btn.setChecked(self.canvas.tool == TOOL_ERASER)
        self.shape_btn.setChecked(self.canvas.tool == TOOL_SHAPE)
        self.tape_btn.setChecked(self.canvas.tool == TOOL_TAPE)
        self.lasso_btn.setChecked(self.canvas.tool == TOOL_LASSO)
        self.insert_space_btn.setChecked(self.canvas.tool == TOOL_INSERT_SPACE)
        self.select_btn.setChecked(self.canvas.tool == TOOL_SELECT)
        self.hand_btn.setChecked(self.canvas.tool == TOOL_HAND)
        self.laser_btn.setChecked(self.canvas.tool == TOOL_LASER)
        self._tool_group.setExclusive(True)

        self._width_group.setExclusive(False)
        self.width_btns["highlighter"].setChecked(is_hl)
        self._width_group.setExclusive(True)

        self._refresh_tool_icons()
        self._sync_pen_preset_dock_state()
        self._apply_read_only_toolbar_state()
        self._sync_context_tool_dock()

    def _refresh_tool_icons(self) -> None:
        p = self._palette
        if p is None:
            return
        dark = p.name == DARK
        strong = p.text_strong
        accent = "#E6F1FF" if p.name == BLUE else ("#7B98BA" if dark else p.accent)
        is_pen = self.pen_btn.isChecked()
        is_chalk = self.chalk_btn.isChecked()
        is_hl = self.width_btns["highlighter"].isChecked()
        self.pen_btn.setIcon(_pen_dropdown_icon(accent if is_pen else strong, p.muted))
        self.chalk_btn.setIcon(_chalk_dropdown_icon(accent if is_chalk else strong, p.muted))
        self.width_btns["highlighter"].setIcon(
            icons.icon("highlighter", accent if is_hl else strong, size=20, stroke=1.9)
        )
        self.eraser_btn.setIcon(
            icons.icon("eraser", accent if self.eraser_btn.isChecked() else strong, size=20)
        )
        self.shape_btn.setIcon(
            icons.icon("shapes", accent if self.shape_btn.isChecked() else strong, size=20)
        )
        self.tape_btn.setIcon(
            icons.icon("tape", accent if self.tape_btn.isChecked() else strong, size=20)
        )
        self.lasso_btn.setIcon(
            icons.icon("lasso", accent if self.lasso_btn.isChecked() else strong, size=20)
        )
        self.insert_space_btn.setIcon(
            icons.icon(
                "vertical_space",
                accent if self.insert_space_btn.isChecked() else strong,
                size=20,
            )
        )
        self.select_btn.setIcon(
            icons.icon("pointer", accent if self.select_btn.isChecked() else strong, size=20)
        )
        self.hand_btn.setIcon(
            icons.icon("hand", accent if self.hand_btn.isChecked() else strong, size=20)
        )
        self.laser_btn.setIcon(
            icons.icon("laser", accent if self.laser_btn.isChecked() else strong, size=20)
        )

    # ------------------------------------------------------------------ #
    # Dock lateral de presets rápidos de caneta / marca-texto            #
    # ------------------------------------------------------------------ #

    @property
    def pen_presets(self) -> list[PenPreset]:
        return list(self._pen_presets)

    def _load_pen_presets(self) -> list[PenPreset]:
        raw = self._settings.value(PEN_PRESETS_SETTINGS_KEY, "", str)
        return loads_pen_presets(raw)

    def _save_pen_presets(self) -> None:
        self._settings.setValue(PEN_PRESETS_SETTINGS_KEY, dumps_pen_presets(self._pen_presets))
        self._settings.sync()

    @property
    def is_pen_preset_dock_visible(self) -> bool:
        return self._pen_preset_dock_enabled

    def set_pen_preset_dock_visible(self, visible: bool) -> None:
        """Ativa ou oculta a pílula lateral de presets sem destruir o widget."""
        self._pen_preset_dock_enabled = bool(visible)
        self._sync_canvas_left_padding()
        self._position_pen_dock()

    def _sync_canvas_left_padding(self) -> None:
        dock_expanded = (
            self._pen_preset_dock_enabled
            and hasattr(self, "pen_preset_dock")
            and not self._read_only
            and not self.pen_preset_dock.is_collapsed
        )
        self.canvas.set_left_dock_padding(DOCK_LEFT_PADDING_PX if dock_expanded else 0.0)

    def _on_pen_dock_collapsed_changed(self, collapsed: bool) -> None:
        self._settings.setValue(PEN_DOCK_COLLAPSED_KEY, bool(collapsed))
        self._settings.sync()
        self._sync_canvas_left_padding()
        self._position_pen_dock()

    def _sync_pen_preset_dock_state(self) -> None:
        if not hasattr(self, "pen_preset_dock"):
            return
        dark_surface = self.canvas.is_current_surface_dark()
        self.pen_preset_dock.set_dark_surface(dark_surface)
        if self.canvas.tool != TOOL_PEN:
            self.pen_preset_dock.set_active_index(None)
            return

        cur_tool = PEN_PRESET_TOOL_HIGHLIGHTER if self.canvas.is_highlighter else PEN_PRESET_TOOL_PEN
        cur_color = self.canvas.color
        cur_width = self.canvas.pen_width

        def _matches(preset: PenPreset) -> bool:
            if preset.tool != cur_tool:
                return False
            if abs(preset.width - cur_width) > 0.06:
                return False
            expected_token = preset.canvas_color_token(dark_surface=dark_surface)
            return cur_color == expected_token or cur_color == preset.color

        active = self.pen_preset_dock.active_index
        if active is not None and 0 <= active < len(self._pen_presets) and _matches(self._pen_presets[active]):
            self.pen_preset_dock.set_active_index(active)
            return

        matched: int | None = None
        for idx, preset in enumerate(self._pen_presets):
            if _matches(preset):
                matched = idx
                break
        self.pen_preset_dock.set_active_index(matched)

    def apply_pen_preset(self, slot_index: int) -> None:
        """Ativa ferramenta, cor e espessura de um dos 5 presets do dock lateral."""
        if self._read_only or not (0 <= slot_index < len(self._pen_presets)):
            return
        preset = self._pen_presets[slot_index]
        dark_surface = self.canvas.is_current_surface_dark()
        color_token = preset.canvas_color_token(dark_surface=dark_surface)
        is_hl = preset.tool == PEN_PRESET_TOOL_HIGHLIGHTER

        self.canvas.set_color(color_token)
        self.canvas.set_pen(preset.width, is_hl)
        self.canvas.set_tool(TOOL_PEN)
        if not is_hl:
            self.pen_popover.set_pen_settings(self.canvas.pen_settings, emit=False)
            self._save_pen_settings(self.canvas.pen_settings)
        self.pen_popover.set_color(color_token)
        if hasattr(self, "pen_preset_dock"):
            self.pen_preset_dock.set_active_index(slot_index)
        self._sync_toolbar_state()

    def save_current_to_preset_slot(self, slot_index: int) -> None:
        """Salva a configuração atual de caneta/marca-texto no slot informado e persiste em QSettings."""
        if self._read_only or not (0 <= slot_index < len(self._pen_presets)):
            return
        tool = PEN_PRESET_TOOL_HIGHLIGHTER if self.canvas.is_highlighter else PEN_PRESET_TOOL_PEN
        color = self.canvas.color
        width = round(float(self.canvas.pen_width), 2)
        updated = PenPreset(
            tool=tool,
            color=color,
            width=width,
            label=f"Preset {slot_index + 1}",
        )
        self._pen_presets[slot_index] = updated
        self._save_pen_presets()
        if hasattr(self, "pen_preset_dock"):
            self.pen_preset_dock.set_presets(self._pen_presets)
            self.pen_preset_dock.set_active_index(slot_index)
        self._sync_pen_preset_dock_state()

    def reset_preset_slot(self, slot_index: int) -> None:
        """Restaura um slot do dock para seu preset de estudo padrão e persiste em QSettings."""
        if self._read_only or not (0 <= slot_index < len(DEFAULT_PEN_PRESETS)):
            return
        self._pen_presets[slot_index] = DEFAULT_PEN_PRESETS[slot_index]
        self._save_pen_presets()
        if hasattr(self, "pen_preset_dock"):
            self.pen_preset_dock.set_presets(self._pen_presets)
        self._sync_pen_preset_dock_state()

    # ------------------------------------------------------------------ #
    # Preferências da caneta e paleta de cores (JSON em QSettings)       #
    # ------------------------------------------------------------------ #

    @property
    def color_slots(self) -> list[str]:
        return list(self._color_slots)

    @property
    def default_paper_color(self) -> str | None:
        return self._default_paper_color

    def set_default_paper_color_preference(self, color: str | None, *, persist: bool = True) -> None:
        """Atualiza a cor padrão do papel para novos cadernos sem alterar documentos já abertos."""
        norm = normalize_background_color(color)
        self._default_paper_color = norm
        if persist:
            self._save_default_paper_color()
            self._paper_pref_dirty = False

    def _is_dark(self) -> bool:
        return self._palette is not None and self._palette.name == DARK

    def _swatch_border_hex(self) -> str:
        return self._palette.border if self._palette is not None else "#d8d7d2"

    def _load_color_palette(self) -> list[str]:
        raw = self._settings.value(COLOR_PALETTE_KEY, "", str)
        return loads_color_palette(raw)

    def _save_color_palette(self) -> None:
        self._settings.setValue(COLOR_PALETTE_KEY, dumps_color_palette(self._color_slots))
        self._settings.sync()

    def _flush_color_palette(self) -> None:
        if self._palette_dirty:
            self._save_color_palette()
            self._palette_dirty = False

    def _load_default_paper_color(self) -> str | None:
        if not self._settings.contains(DEFAULT_PAPER_COLOR_KEY):
            return PAPER_CREAM_GOODNOTES
        raw = self._settings.value(DEFAULT_PAPER_COLOR_KEY, "", str)
        return normalize_background_color(raw)

    def _save_default_paper_color(self) -> None:
        self._settings.setValue(DEFAULT_PAPER_COLOR_KEY, self._default_paper_color or "")
        self._settings.sync()

    def _flush_paper_color_pref(self) -> None:
        if self._paper_pref_dirty:
            self._save_default_paper_color()
            self._paper_pref_dirty = False

    def resolve_palette_color(self, color: str) -> str:
        """Resolve uma cor da paleta (incluindo a cor adaptativa) conforme o fundo da página ativa."""
        return self.canvas.resolve_active_color(color)

    def _refresh_color_slot_button(self, slot_index: int) -> None:
        slot_val = self._color_slots[slot_index]
        resolved = self.resolve_palette_color(slot_val)
        icon = _swatch_icon(resolved, self._swatch_border_hex())
        color_key = f"draw.color.name.{slot_val}"
        if slot_val in COLOR_LABELS:
            color_label = i18n.tr(color_key)
            sel_tip = i18n.tr("draw.color.apply_selection", label=color_label)
        else:
            hex_upper = slot_val.upper()
            sel_tip = i18n.tr("draw.color.apply_selection", label=hex_upper)
        if hasattr(self, "selection_color_btns") and 0 <= slot_index < len(self.selection_color_btns):
            sel_btn = self.selection_color_btns[slot_index]
            sel_btn.setIcon(icon)
            sel_btn.setToolTip(sel_tip)

    def _refresh_all_color_slot_buttons(self) -> None:
        for idx in range(len(self._color_slots)):
            self._refresh_color_slot_button(idx)
        self._sync_context_tool_dock()

    def _on_popover_color_changed(self, color_hex: str) -> None:
        if self._color_popover_mode == "paper":
            self.set_paper_color(color_hex, persist=False)
            return
        if self._color_popover_mode == "tape":
            self.set_tape_color(color_hex)
            return
        # Atualiza em tempo real apenas em memória; persiste ao soltar mouse/caneta ou fechar o painel.
        self.set_slot_color(self._editing_color_slot, color_hex, persist=False)

    def _on_popover_color_committed(self, _color_hex: str) -> None:
        if self._color_popover_mode == "paper":
            self._flush_paper_color_pref()
            return
        if self._color_popover_mode == "tape":
            return
        self._flush_color_palette()

    def _on_popover_color_reset(self) -> None:
        if self._color_popover_mode == "paper":
            self.set_paper_color(None, persist=True)
            fallback_hex = PAPER_DARK_DEFAULT if self._is_dark() else PAPER_LIGHT_DEFAULT
            self.color_popover.set_color(fallback_hex, emit=False)
            return
        if self._color_popover_mode == "tape":
            self.set_tape_color(DEFAULT_TAPE_COLOR)
            self.color_popover.set_color(DEFAULT_TAPE_COLOR, emit=False)
            return
        idx = self._editing_color_slot
        if not (0 <= idx < len(self._color_slots)):
            return
        default_token = DEFAULT_PALETTE_SLOTS[idx]
        self.set_slot_color(idx, default_token, persist=True)
        self.color_popover.set_color(self.resolve_palette_color(default_token), emit=False)

    def _load_pen_cursor_style(self) -> str:
        raw = self._settings.value(PEN_CURSOR_SETTINGS_KEY, DEFAULT_PEN_CURSOR, str)
        return raw if raw in PEN_CURSOR_STYLES else DEFAULT_PEN_CURSOR

    @property
    def pen_cursor_style(self) -> str:
        return self.canvas.pen_cursor_style

    def set_pen_cursor_style(self, style: str, *, persist: bool = True) -> None:
        normalized = style if style in PEN_CURSOR_STYLES else DEFAULT_PEN_CURSOR
        self.canvas.set_pen_cursor_style(normalized)
        if persist:
            self._settings.setValue(PEN_CURSOR_SETTINGS_KEY, normalized)
            self._settings.sync()

    def _load_pen_settings(self) -> PenSettings:
        raw = self._settings.value(PEN_SETTINGS_KEY, "", str)
        return PenSettings.from_json(raw)

    def _save_pen_settings(self, settings: PenSettings) -> None:
        self._settings.setValue(PEN_SETTINGS_KEY, settings.to_json())
        self._settings.sync()

    def _on_pen_settings_changed(self, settings: PenSettings) -> None:
        self.canvas.set_pen(settings.espessura, False)
        self.canvas.set_pen_settings(settings)
        self.canvas.set_tool(TOOL_PEN)
        self._save_pen_settings(settings)
        self._sync_toolbar_state()

    def _load_chalk_settings(self) -> PenSettings:
        raw = self._settings.value(CHALK_SETTINGS_KEY, "", str)
        if not raw or not raw.strip():
            return default_chalk_settings()
        parsed = PenSettings.from_json(raw)
        return PenSettings(
            espessura=parsed.espessura,
            sensibilidade_pressao=parsed.sensibilidade_pressao,
            curva_gamma=parsed.curva_gamma,
            suavizacao=parsed.suavizacao,
            ajuste_formas=parsed.ajuste_formas,
            riscar_apagar=parsed.riscar_apagar,
            botao_borracha=parsed.botao_borracha,
            brush=BRUSH_CHALK,
        ).clamped()

    def _save_chalk_settings(self, settings: PenSettings) -> None:
        self._settings.setValue(CHALK_SETTINGS_KEY, settings.to_json())
        self._settings.sync()

    def _on_chalk_settings_changed(self, settings: PenSettings) -> None:
        self.canvas.set_chalk_settings(settings)
        self.canvas.set_tool(TOOL_CHALK)
        self._save_chalk_settings(self.canvas.chalk_settings)
        self._sync_toolbar_state()

    @property
    def brush_style(self) -> str:
        return self.canvas.brush_style

    def set_brush_style(self, brush: str) -> None:
        """Alterna entre Caneta (`pen`) e Giz (`chalk`) como ferramentas independentes."""
        if self._read_only:
            return
        norm = normalize_brush_style(brush)
        self.set_tool(TOOL_CHALK if norm == BRUSH_CHALK else TOOL_PEN)

    def _load_chalk_sound_enabled(self) -> bool:
        val = self._settings.value(CHALK_SOUND_ENABLED_KEY, DEFAULT_CHALK_SOUND_ENABLED)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.strip().lower() not in ("0", "false", "no", "off", "")
        return bool(val)

    def _load_chalk_sound_volume(self) -> int:
        raw = self._settings.value(CHALK_SOUND_VOLUME_KEY, DEFAULT_CHALK_SOUND_VOLUME)
        return normalize_chalk_sound_volume(raw, fallback=DEFAULT_CHALK_SOUND_VOLUME)

    @property
    def chalk_sound_enabled(self) -> bool:
        return self.canvas.chalk_sound_enabled

    def set_chalk_sound_enabled(self, enabled: bool, *, persist: bool = True) -> None:
        val = bool(enabled)
        self.canvas.set_chalk_sound_enabled(val)
        self.chalk_popover.set_chalk_sound_enabled(val, emit=False)
        if persist:
            self._settings.setValue(CHALK_SOUND_ENABLED_KEY, val)
            self._settings.sync()

    @property
    def chalk_sound_volume(self) -> int:
        return self.canvas.chalk_sound_volume

    def set_chalk_sound_volume(self, volume: int, *, persist: bool = True) -> None:
        val = normalize_chalk_sound_volume(volume)
        self.canvas.set_chalk_sound_volume(val)
        self.chalk_popover.set_chalk_sound_volume(val, emit=False)
        if persist:
            self._settings.setValue(CHALK_SOUND_VOLUME_KEY, val)
            self._settings.sync()

    def test_chalk_sound(self) -> bool:
        """Dispara um breve risco de teste para validar o áudio do giz no volume atual."""
        return self.canvas.chalk_sound_engine.play_test_burst()

    def _on_pen_button_clicked(self) -> None:
        was_pen = self.canvas.tool == TOOL_PEN and not self.canvas.is_highlighter
        arrow_clicked = self._pen_btn_arrow_clicked
        self._pen_btn_arrow_clicked = False

        if was_pen:
            self.toggle_pen_popover()
            return

        self.set_tool(TOOL_PEN)
        if arrow_clicked:
            self.show_pen_popover()

    def _on_chalk_button_clicked(self) -> None:
        was_chalk = self.canvas.tool == TOOL_CHALK
        arrow_clicked = self._chalk_btn_arrow_clicked
        self._chalk_btn_arrow_clicked = False

        if was_chalk:
            self.toggle_chalk_popover()
            return

        self.set_tool(TOOL_CHALK)
        if arrow_clicked:
            self.show_chalk_popover()

    # ------------------------------------------------------------------ #
    # Ferramentas                                                        #
    # ------------------------------------------------------------------ #

    def set_tool(self, tool: str) -> None:
        if self._read_only and tool != TOOL_HAND:
            return
        if tool != TOOL_PEN:
            self.hide_pen_popover()
        if tool != TOOL_CHALK:
            self.hide_chalk_popover()
        if tool not in (TOOL_PEN, TOOL_CHALK, TOOL_SHAPE, TOOL_TAPE, TOOL_LASER):
            self.hide_color_popover()
        if tool == TOOL_PEN and self.canvas.is_highlighter:
            self.canvas.set_pen(self.canvas.pen_settings.espessura, False)
        self.canvas.set_tool(tool)
        self._sync_toolbar_state()

    def select_color_slot(self, slot_index: int) -> None:
        """Seleciona um dos 6 slots rápidos da paleta na toolbar."""
        if self._read_only or not (0 <= slot_index < len(self._color_slots)):
            return
        self._active_color_slot = slot_index
        color = self._color_slots[slot_index]
        self.canvas.set_color(color)
        if self.canvas.tool not in (TOOL_LASER, TOOL_CHALK, TOOL_SHAPE):
            if self.canvas.tool != TOOL_PEN and self.canvas.is_highlighter:
                self.canvas.set_pen(self.canvas.pen_settings.espessura, False)
            self.canvas.set_tool(TOOL_PEN)
        self.pen_popover.set_color(color)
        self.chalk_popover.set_color(color)
        self._sync_toolbar_state()

    def set_slot_color(self, slot_index: int, color: str, *, persist: bool = True) -> None:
        """Personaliza a cor de um slot da paleta, atualiza o canvas e (opcionalmente) persiste."""
        if not (0 <= slot_index < len(self._color_slots)):
            return
        normalized = normalize_palette_slot(color, DEFAULT_PALETTE_SLOTS[slot_index])
        self._color_slots[slot_index] = normalized
        self._refresh_color_slot_button(slot_index)
        if persist:
            self._save_color_palette()
            self._palette_dirty = False
        else:
            self._palette_dirty = True
        if slot_index == self._active_color_slot:
            self.canvas.set_color(normalized)
            if self.canvas.tool not in (TOOL_LASER, TOOL_CHALK, TOOL_SHAPE):
                self.canvas.set_tool(TOOL_PEN)
            self.pen_popover.set_color(normalized)
            self.chalk_popover.set_color(normalized)
            self._sync_toolbar_state()

    def set_color(self, token: str) -> None:
        if (
            0 <= self._active_color_slot < len(self._color_slots)
            and self._color_slots[self._active_color_slot] != token
        ):
            for idx, val in enumerate(self._color_slots):
                if val == token:
                    self._active_color_slot = idx
                    break
        self.canvas.set_color(token)
        if self.canvas.tool not in (TOOL_LASER, TOOL_CHALK, TOOL_SHAPE):
            self.canvas.set_tool(TOOL_PEN)
        self.pen_popover.set_color(token)
        self.chalk_popover.set_color(token)
        self._sync_toolbar_state()

    def set_width_preset(self, key: str) -> None:
        if self._read_only:
            return
        if key == "highlighter":
            self.hide_chalk_popover()
            self.canvas.set_pen(WIDTH_HIGHLIGHTER, True)
            self.canvas.set_tool(TOOL_PEN)
            self._sync_toolbar_state()
            return

        if key in PEN_SIZE_PRESETS:
            if self.canvas.tool == TOOL_CHALK:
                cur = self.canvas.chalk_settings
                updated = PenSettings(
                    espessura=CHALK_SIZE_PRESETS[key],
                    sensibilidade_pressao=cur.sensibilidade_pressao,
                    curva_gamma=cur.curva_gamma,
                    suavizacao=cur.suavizacao,
                    ajuste_formas=cur.ajuste_formas,
                    riscar_apagar=cur.riscar_apagar,
                    botao_borracha=cur.botao_borracha,
                    brush=BRUSH_CHALK,
                ).clamped()
                self.canvas.set_chalk_settings(updated)
                self.chalk_popover.set_chalk_settings(self.canvas.chalk_settings, emit=False)
                self._save_chalk_settings(self.canvas.chalk_settings)
                self._sync_toolbar_state()
                return
            if self.canvas.tool == TOOL_PEN and self.canvas.is_highlighter:
                self.canvas.set_pen(HIGHLIGHTER_SIZE_PRESETS[key], True)
            else:
                self.canvas.set_pen(PEN_SIZE_PRESETS[key], False)
                self.pen_popover.set_pen_settings(self.canvas.pen_settings, emit=False)
                self._save_pen_settings(self.canvas.pen_settings)
            if self.canvas.tool != TOOL_SHAPE:
                self.canvas.set_tool(TOOL_PEN)
            self._sync_toolbar_state()

    def set_background(self, background: str) -> None:
        if self._read_only or background not in BACKGROUNDS:
            return
        if background != self.canvas.background:
            self.canvas.set_background(background)
            self._extra_dirty = True
            self._after_change()
        self._sync_page_popover_state()
        self._update_bg_tooltip()

    def set_grid_spacing(self, spacing: int) -> None:
        """Atualiza o espaçamento da pauta/grade/pontilhado no canvas e agenda gravação no documento."""
        if self._read_only:
            return
        norm = normalize_grid_spacing(spacing)
        if norm != self.canvas.grid_spacing:
            self.canvas.set_grid_spacing(norm)
            self._extra_dirty = True
            self._after_change()
        self._sync_page_popover_state()
        self._update_bg_tooltip()

    def set_paper_color(self, color: str | None, *, persist: bool = True) -> None:
        """Define a cor do papel do caderno atual e atualiza a preferência padrão global."""
        if self._read_only:
            return
        norm = normalize_background_color(color)
        self.canvas.set_background_color(norm)
        self._default_paper_color = norm
        if persist:
            self._save_default_paper_color()
            self._paper_pref_dirty = False
        else:
            self._paper_pref_dirty = True
        self._extra_dirty = True
        self._after_change()
        self._refresh_all_color_slot_buttons()
        self._sync_pen_preset_dock_state()
        self._sync_page_popover_state()
        self._update_bg_tooltip()

    def _on_paper_preset_selected(self, color: object) -> None:
        self.set_paper_color(color if isinstance(color, str) else None, persist=True)

    def cycle_background(self) -> None:
        idx = BACKGROUNDS.index(self.canvas.background)
        self.set_background(BACKGROUNDS[(idx + 1) % len(BACKGROUNDS)])

    def _update_bg_tooltip(self) -> None:
        bg_key = f"page.bg_label.{self.canvas.background}"
        bg_label = i18n.tr(bg_key)
        paper = self.canvas.background_color
        if paper == PAPER_CREAM_GOODNOTES:
            paper_label = i18n.tr("draw.bg.paper_cream")
        elif paper == PAPER_LIGHT_DEFAULT:
            paper_label = i18n.tr("draw.bg.paper_white")
        elif paper == PAPER_DARK_DEFAULT:
            paper_label = i18n.tr("draw.bg.paper_dark")
        elif paper is not None:
            paper_label = paper.upper()
        else:
            paper_label = i18n.tr("draw.bg.paper_theme")
        self.bg_btn.setToolTip(i18n.tr("draw.bg.tooltip", bg=bg_label, paper=paper_label))

    def undo(self) -> None:
        if self._read_only:
            return
        self._undo.undo()

    def redo(self) -> None:
        if self._read_only:
            return
        self._undo.redo()

    def zoom_by(self, factor: float) -> None:
        self.canvas.zoom_by(factor)

    def reset_zoom(self) -> None:
        self.canvas.reset_view(scroll_to_top=False)

    # ------------------------------------------------------------------ #
    # Imagens (colar Ctrl+V, escolher arquivo e arrastar)                #
    # ------------------------------------------------------------------ #

    def _place_image_item(
        self,
        rel_src: str,
        pixmap: QPixmap,
        center: QPointF | None = None,
    ) -> DrawingImage | None:
        if pixmap.isNull() or pixmap.width() <= 0 or pixmap.height() <= 0:
            return None
        target_scene = center if center is not None else self.canvas.visible_center_scene()
        page_id, local_center, page_w, page_h = self.canvas.scene_pos_to_page_local(target_scene)

        w = float(pixmap.width())
        h = float(pixmap.height())
        max_w = page_w * 0.72
        max_h = min(900.0, page_h * 0.75)
        scale = min(1.0, max_w / w, max_h / h)
        w = max(MIN_IMAGE_SIZE, w * scale)
        h = max(MIN_IMAGE_SIZE, h * scale)

        x = min(max(local_center.x() - w / 2.0, 16.0), max(16.0, page_w - w - 16.0))
        y = min(max(local_center.y() - h / 2.0, 16.0), max(16.0, page_h - h - 16.0))
        img = DrawingImage(id=new_image_id(), src=rel_src, x=x, y=y, width=w, height=h)
        self.canvas.insert_image(img, pixmap=pixmap, page_id=page_id)
        return img

    def insert_qimage(self, qimage: QImage, center: QPointF | None = None) -> DrawingImage | None:
        """Salva um QImage (ex.: print da área de transferência) em assets/ e insere no canvas."""
        if self._read_only or qimage.isNull() or self._path is None:
            return None
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        ok = qimage.save(buf, "PNG")
        buf.close()
        if not ok or ba.isEmpty():
            return None
        try:
            rel_src = storage.save_image_bytes(self._path.parent, bytes(ba), ext="png")
        except (OSError, storage.NoteError) as exc:
            self.saveFailed.emit(str(exc))
            return None
        return self._place_image_item(rel_src, QPixmap.fromImage(qimage), center=center)

    def insert_image_file(self, file_path: Path, center: QPointF | None = None) -> DrawingImage | None:
        """Copia um arquivo de imagem para assets/ e insere no canvas."""
        if self._read_only or self._path is None or not file_path.is_file():
            return None
        try:
            rel_src = storage.copy_image_file(self._path.parent, file_path)
        except (OSError, storage.NoteError) as exc:
            self.saveFailed.emit(str(exc))
            return None
        pm = QPixmap(str(self._path.parent / rel_src))
        return self._place_image_item(rel_src, pm, center=center)

    # ------------------------------------------------------------------ #
    # Ações da seleção do laço (cor, duplicar, excluir, copiar/colar)    #
    # ------------------------------------------------------------------ #

    def recolor_selected_strokes(self, color: str) -> bool:
        """Aplica `color` a todos os traços selecionados em um único comando desfazível."""
        if self._read_only:
            return False
        strokes = self.canvas.selected_strokes()
        if not strokes:
            return False
        old_colors = {s.id: s.color for s in strokes if s.color != color}
        if not old_colors:
            return False
        self.canvas.set_strokes_color({sid: color for sid in old_colors})
        self._undo.push(_StrokeColorCommand(self.canvas, old_colors, color))
        return True

    def duplicate_selected_strokes(self, offset_x: float = 20.0, offset_y: float = 20.0) -> list[Stroke]:
        """Duplica todos os traços selecionados levemente deslocados e seleciona a cópia (Ctrl+D)."""
        if self._read_only:
            return []
        strokes = self.canvas.selected_strokes()
        if not strokes:
            return []
        pid = self.canvas.selection_page_id or self.canvas.stroke_page_id(strokes[0].id)
        page_w, page_h, can_grow = self.canvas.page_dimensions(pid)

        all_pts = [pt for s in strokes for pt in s.points]
        if not all_pts:
            return []
        min_x = min(p[0] for p in all_pts)
        max_x = max(p[0] for p in all_pts)
        min_y = min(p[1] for p in all_pts)
        max_y = max(p[1] for p in all_pts)

        if self.canvas.is_infinite:
            dx = offset_x
            dy = offset_y
        else:
            dx = offset_x if (max_x + offset_x <= page_w) else max(-min_x, page_w - max_x)
            if can_grow or (max_y + offset_y <= page_h):
                dy = offset_y
            else:
                dy = max(-min_y, page_h - max_y)

        added: list[tuple[str, Stroke]] = []
        new_strokes: list[Stroke] = []
        for s in strokes:
            copy_stroke = Stroke(
                id=new_stroke_id(),
                color=s.color,
                width=s.width,
                highlighter=s.highlighter,
                points=[(x + dx, y + dy, p) for x, y, p in s.points],
                brush=s.brush,
            )
            self.canvas.add_stroke(copy_stroke, page_id=pid)
            added.append((pid, copy_stroke))
            new_strokes.append(copy_stroke)

        self._undo.push(_StrokeChangeCommand(self.canvas, added, [], "Duplicar seleção"))
        self.canvas.select_strokes([s.id for s in new_strokes], page_id=pid)
        return new_strokes

    def delete_selected_strokes(self) -> list[Stroke]:
        """Remove todos os traços selecionados em uma única ação desfazível (Delete / Backspace)."""
        if self._read_only:
            return []
        strokes = self.canvas.selected_strokes()
        if not strokes:
            return []
        removed: list[tuple[str, Stroke]] = []
        ids_to_remove = [(s.id, self.canvas.stroke_page_id(s.id)) for s in strokes]
        self.canvas.clear_stroke_selection()
        for sid, pid in ids_to_remove:
            removed_stroke = self.canvas.remove_stroke(sid)
            if removed_stroke is not None:
                removed.append((pid, removed_stroke))
        if not removed:
            return []
        self._undo.push(_StrokeChangeCommand(self.canvas, [], removed, "Excluir seleção"))
        return [s for _pid, s in removed]

    def selected_strokes_image(self, *, transparent: bool = False) -> QImage:
        """Renderiza os traços selecionados pelo laço em um `QImage` (com fundo limpo/adaptado por padrão)."""
        return self.canvas.render_selected_strokes_image(transparent=transparent)

    def request_flashcard_from_selection(self) -> bool:
        """Emite pedido de criação de flashcard com o recorte dos traços selecionados pelo laço."""
        img = self.selected_strokes_image(transparent=False)
        if img.isNull():
            return False
        page = self.canvas.selection_page_1based() or 0
        self.createFlashcardImageRequested.emit(img, page)
        return True

    def copy_selected_strokes(self) -> bool:
        """Copia os traços selecionados (vetorial + PNG transparente) ou texto PDF para o clipboard (Ctrl+C)."""
        strokes = self.canvas.selected_strokes()
        if not strokes:
            return self.canvas.copy_selected_pdf_text()
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        pid = self.canvas.selection_page_id or self.canvas.stroke_page_id(strokes[0].id)
        payload = {
            "page_id": pid,
            "source_doc": str(self._path) if self._path is not None else "",
            "strokes": [s.to_dict() for s in strokes],
        }
        mime = QMimeData()
        mime.setData(
            STROKES_CLIPBOARD_MIME,
            QByteArray(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
        )
        raster = self.canvas.render_selected_strokes_image(transparent=True)
        if not raster.isNull():
            mime.setImageData(raster)
            buf = QBuffer()
            if buf.open(QIODevice.OpenModeFlag.WriteOnly):
                if raster.save(buf, "PNG"):
                    mime.setData("image/png", buf.data())
                buf.close()
        clipboard.setMimeData(mime)
        self._paste_repeat_count = 0
        self._last_copied_page_id = pid
        return True

    def _paste_strokes_from_mime(
        self,
        mime: QMimeData,
        *,
        target_scene_pos: QPointF | None = None,
    ) -> bool:
        mime_key = None
        if mime.hasFormat(STROKES_CLIPBOARD_MIME):
            mime_key = STROKES_CLIPBOARD_MIME
        elif mime.hasFormat(_LEGACY_STROKES_CLIPBOARD_MIME):
            mime_key = _LEGACY_STROKES_CLIPBOARD_MIME
        if mime_key is None:
            return False
        try:
            raw = bytes(mime.data(mime_key)).decode("utf-8")
            parsed = json.loads(raw)
            raw_strokes = parsed.get("strokes", [])
            if not isinstance(raw_strokes, list) or not raw_strokes:
                return False
            source_strokes = [Stroke.from_dict(item) for item in raw_strokes]
            source_pid = str(parsed.get("page_id") or "")
            source_doc = str(parsed.get("source_doc") or "")
        except (UnicodeDecodeError, ValueError, TypeError, DrawingFormatError):
            return False

        all_pts = [pt for s in source_strokes for pt in s.points]
        if not all_pts:
            return False

        min_x = min(p[0] for p in all_pts)
        max_x = max(p[0] for p in all_pts)
        min_y = min(p[1] for p in all_pts)
        max_y = max(p[1] for p in all_pts)
        span_w = max_x - min_x
        span_h = max_y - min_y
        cx = 0.5 * (min_x + max_x)
        cy = 0.5 * (min_y + max_y)

        cursor_scene = (
            QPointF(target_scene_pos)
            if target_scene_pos is not None
            else self.canvas.cursor_scene_pos_if_hovered()
        )
        current_doc = str(self._path) if self._path is not None else ""

        if cursor_scene is not None:
            target_pid, local_center, page_w, page_h = self.canvas.scene_pos_to_page_local(cursor_scene)
            _, _, can_grow = self.canvas.page_dimensions(target_pid)
            self._paste_repeat_count = 0
            dx = local_center.x() - cx
            dy = local_center.y() - cy
        else:
            target_pid = self.canvas.page_id_at(self.canvas.current_page_index)
            page_w, page_h, can_grow = self.canvas.page_dimensions(target_pid)
            same_origin = target_pid == source_pid and (not source_doc or source_doc == current_doc)
            if same_origin:
                self._paste_repeat_count += 1
                step = 20.0 * self._paste_repeat_count
                dx = step
                dy = step
            else:
                # Outra página ou outro arquivo .taedraw: centraliza na viewport atual
                self._paste_repeat_count = 0
                center_scene = self.canvas.visible_center_scene()
                _pid, local_center, _pw, _ph = self.canvas.scene_pos_to_page_local(center_scene)
                if _pid != target_pid:
                    local_center = QPointF(page_w / 2.0, page_h / 2.0)
                dx = local_center.x() - cx
                dy = local_center.y() - cy

        # Clamp gentil dentro dos limites da página alvo (desativado no modo tela infinita)
        if not self.canvas.is_infinite:
            if span_w <= page_w:
                dx = min(max(dx, -min_x), page_w - max_x)
            else:
                dx = max(dx, -min_x)
            dy = max(dy, -min_y)
            if not can_grow and span_h <= page_h:
                dy = min(dy, page_h - max_y)

        added: list[tuple[str, Stroke]] = []
        new_ids: list[str] = []
        for s in source_strokes:
            pasted = Stroke(
                id=new_stroke_id(),
                color=s.color,
                width=s.width,
                highlighter=s.highlighter,
                points=[(x + dx, y + dy, p) for x, y, p in s.points],
                brush=s.brush,
            )
            self.canvas.add_stroke(pasted, page_id=target_pid)
            added.append((target_pid, pasted))
            new_ids.append(pasted.id)

        self._undo.push(_StrokeChangeCommand(self.canvas, added, [], "Colar traços"))
        if self.canvas.tool != TOOL_LASSO:
            self.set_tool(TOOL_LASSO)
        self.canvas.select_strokes(new_ids, page_id=target_pid)
        return True

    def paste_from_clipboard(self, *, target_scene_pos: QPointF | None = None) -> bool:
        """Cola traços selecionados ou imagem da área de transferência no canvas (Ctrl+V)."""
        if self._read_only:
            return False
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        mime = clipboard.mimeData()
        if mime is not None and self._paste_strokes_from_mime(
            mime, target_scene_pos=target_scene_pos
        ):
            return True
        if self._path is None:
            return False
        if mime is not None and mime.hasUrls():
            inserted = False
            base_center = self.canvas.visible_center_scene()
            offset = 0.0
            for url in mime.urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_file() and p.suffix.lower() in storage.IMAGE_SUFFIXES:
                        if self.insert_image_file(p, center=QPointF(base_center.x() + offset, base_center.y() + offset)):
                            inserted = True
                            offset += 24.0
            if inserted:
                return True
        if mime is not None and mime.hasImage():
            img = clipboard.image()
            if not img.isNull():
                return self.insert_qimage(img) is not None
        img = clipboard.image()
        if not img.isNull():
            return self.insert_qimage(img) is not None
        return False

    def choose_and_insert_image(self) -> None:
        if self._read_only or self._path is None:
            return
        self.hide_pen_popover()
        self.hide_color_popover()
        file_str, _ = QFileDialog.getOpenFileName(
            self,
            i18n.tr("dialog.insert_image.title"),
            str(self._path.parent),
            "Imagens (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.svg)",
        )
        if file_str:
            self.insert_image_file(Path(file_str))

    def _on_image_files_dropped(self, paths: list[Path], scene_pos: QPointF) -> None:
        offset = 0.0
        for p in paths:
            if self.insert_image_file(p, center=QPointF(scene_pos.x() + offset, scene_pos.y() + offset)):
                offset += 24.0

    # ------------------------------------------------------------------ #
    # Páginas e exportação PDF                                           #
    # ------------------------------------------------------------------ #

    def _on_current_page_changed(self, current: int, total: int) -> None:
        self._current_page_1based = current
        self._total_pages = total
        self.page_label.setText(i18n.tr("draw.page.counter_short", current=current, total=total))
        self.page_label.setToolTip(
            i18n.tr("draw.page.counter_tooltip", current=current, total=total)
        )
        if hasattr(self, "remove_page_btn"):
            self.remove_page_btn.setEnabled(not self._read_only and total > 1)
        if hasattr(self, "prev_page_btn"):
            self.prev_page_btn.setEnabled(current > 1)
        if hasattr(self, "next_page_btn"):
            self.next_page_btn.setEnabled(current < total)
        if hasattr(self, "pdf_nav_drawer"):
            self.pdf_nav_drawer.set_current_page(max(0, current - 1))
        if hasattr(self, "context_tool_dock"):
            self._refresh_all_color_slot_buttons()
        self._sync_page_popover_state()
        self._reposition_toolbar()

    def go_to_page(self, page_1based: int) -> None:
        """Pula diretamente para a página (1-based), limitando ao intervalo válido."""
        if self.canvas.is_infinite or self.canvas.page_count <= 0:
            return
        clamped = max(1, min(int(page_1based), self.canvas.page_count))
        self.canvas.scroll_to_page(clamped - 1)

    def jump_to_page_now(self, page_1based: int) -> None:
        """Pula para `page_1based` sobrepondo qualquer restauração pendente de página salva."""
        if self.canvas.is_infinite or self.canvas.page_count <= 0:
            return
        clamped = max(1, min(int(page_1based), self.canvas.page_count))
        self._view_restore_token += 1
        self._view_save_timer.stop()
        if self._needs_fit:
            self._pending_view_state = {"page": clamped - 1}
            self._view_state_armed = False
        else:
            self._pending_view_state = None
            self._view_state_armed = True
        self.go_to_page(clamped)

    def selected_text(self) -> str:
        """Retorna o texto atualmente selecionado em página PDF (ou string vazia)."""
        return self.canvas.selected_pdf_text()

    def current_page_1based(self) -> int | None:
        """Retorna a página atual (1-based) em documentos paginados/PDF, ou None se modo infinito."""
        if self.canvas.is_infinite or self.canvas.page_count <= 0:
            return None
        sel_page = self.canvas.selected_pdf_page_1based()
        if sel_page is not None:
            return sel_page
        return self.canvas.current_page_1based()

    def go_prev_page(self) -> None:
        self.go_to_page(self.canvas.current_page_index)

    def go_next_page(self) -> None:
        self.go_to_page(self.canvas.current_page_index + 2)

    def start_page_jump(self) -> None:
        """Abre a edição inline do número da página na barra (`Ctrl+G` ou clique em `Página X de Y`)."""
        if self.canvas.is_infinite or self.canvas.page_count <= 0:
            return
        self.hide_pen_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        current_1based = self.canvas.current_page_index + 1
        validator = self.page_jump_input.validator()
        if isinstance(validator, QIntValidator):
            validator.setRange(1, max(1, self.canvas.page_count))
        self.page_label.hide()
        self.page_jump_input.setText(str(current_1based))
        self.page_jump_input.show()
        self.page_jump_input.setFocus()
        self.page_jump_input.selectAll()
        self._reposition_toolbar()

    def _commit_page_jump(self) -> None:
        raw = self.page_jump_input.text().strip()
        self._cancel_page_jump()
        if raw.isdigit():
            self.go_to_page(int(raw))
        self.canvas.setFocus()

    def _cancel_page_jump(self) -> None:
        if hasattr(self, "page_jump_input") and self.page_jump_input.isVisible():
            self.page_jump_input.hide()
            if not self.canvas.is_infinite:
                self.page_label.show()
            self._reposition_toolbar()

    def toggle_nav_drawer(self, visible: bool | None = None) -> None:
        if self.canvas.is_infinite:
            visible = False
        target = (not self.pdf_nav_drawer.isVisible()) if visible is None else bool(visible)
        self.pdf_nav_drawer.setVisible(target)
        if hasattr(self, "nav_drawer_btn"):
            self.nav_drawer_btn.blockSignals(True)
            self.nav_drawer_btn.setChecked(target)
            self.nav_drawer_btn.blockSignals(False)
        if target:
            self._refresh_nav_drawer_pages()
        QTimer.singleShot(0, self._reposition_toolbar)

    def _on_nav_page_selected(self, page_index: int) -> None:
        self.canvas.scroll_to_page(page_index)

    def _on_nav_drawer_closed(self) -> None:
        if hasattr(self, "nav_drawer_btn"):
            self.nav_drawer_btn.blockSignals(True)
            self.nav_drawer_btn.setChecked(False)
            self.nav_drawer_btn.blockSignals(False)
        QTimer.singleShot(0, self._reposition_toolbar)

    def _refresh_nav_drawer_pages(self) -> None:
        if not hasattr(self, "pdf_nav_drawer"):
            return
        self.pdf_nav_drawer.set_document_pages(
            self.canvas.page_nav_infos(),
            pdf_cache=self.canvas.pdf_cache,
            base_dir=self.canvas.base_dir,
            current_index=self.canvas.current_page_index,
            invert_pdf_colors=self.canvas.invert_pdf_colors,
        )

    def _refresh_nav_drawer_annotations(self) -> None:
        if not hasattr(self, "pdf_nav_drawer"):
            return
        infos = self.canvas.page_nav_infos()
        if len(infos) != self.pdf_nav_drawer.thumbs_list.count():
            self._refresh_nav_drawer_pages()
            return
        self.pdf_nav_drawer.update_annotations([info.has_annotations for info in infos])

    def open_pdf_search(self) -> bool:
        """Abre a barra flutuante de busca (`Ctrl+F`) quando o documento contém páginas PDF."""
        if self.canvas.is_infinite or not self.canvas.has_pdf_pages:
            return False
        self.hide_pen_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        self.pdf_search_bar.open_and_focus()
        self._reposition_pdf_search_bar()
        if self.pdf_search_bar.query().strip():
            self._run_pdf_search(self.pdf_search_bar.query())
        return True

    def close_pdf_search(self) -> None:
        self._pdf_search_timer.stop()
        self._pending_pdf_search_query = ""
        self._pdf_search_matches.clear()
        self._pdf_search_index = -1
        self.canvas.clear_search_highlights()
        if hasattr(self, "pdf_search_bar"):
            self.pdf_search_bar.set_match_status(0, 0)
            if not self.pdf_search_bar.isHidden():
                self.pdf_search_bar.hide()

    def _on_pdf_search_query_changed(self, query: str) -> None:
        self._pending_pdf_search_query = query
        if not query.strip() or not self.canvas.has_pdf_pages:
            self._pdf_search_timer.stop()
            self._pdf_search_matches = []
            self._pdf_search_index = -1
            self.canvas.clear_search_highlights()
            self.pdf_search_bar.set_match_status(0, 0)
            return
        self._pdf_search_timer.start()

    def _execute_pending_pdf_search(self) -> None:
        self._pdf_search_timer.stop()
        self._run_pdf_search(self._pending_pdf_search_query)

    def _run_pdf_search(self, query: str) -> None:
        if not query.strip() or not self.canvas.has_pdf_pages:
            self._pdf_search_matches = []
            self._pdf_search_index = -1
            self.canvas.clear_search_highlights()
            self.pdf_search_bar.set_match_status(0, 0)
            return
        self._pdf_search_matches = search_notebook_pdf(
            self.canvas.page_nav_infos(),
            self.canvas.pdf_cache,
            self.canvas.base_dir,
            query,
        )
        if not self._pdf_search_matches:
            self._pdf_search_index = -1
            self.canvas.clear_search_highlights()
            self.pdf_search_bar.set_match_status(0, 0)
            return
        self._pdf_search_index = 0
        self._focus_pdf_search_match()

    def _focus_pdf_search_match(self) -> None:
        total = len(self._pdf_search_matches)
        if total <= 0 or not (0 <= self._pdf_search_index < total):
            self.canvas.clear_search_highlights()
            self.pdf_search_bar.set_match_status(0, 0)
            return
        self.pdf_search_bar.set_match_status(self._pdf_search_index + 1, total)
        self.canvas.set_search_highlights(
            self._pdf_search_matches, active_index=self._pdf_search_index
        )
        self.canvas.scroll_to_search_match(self._pdf_search_matches[self._pdf_search_index])

    def next_pdf_search_match(self) -> None:
        if self._pdf_search_timer.isActive():
            self._execute_pending_pdf_search()
            return
        if not self._pdf_search_matches:
            return
        self._pdf_search_index = (self._pdf_search_index + 1) % len(self._pdf_search_matches)
        self._focus_pdf_search_match()

    def prev_pdf_search_match(self) -> None:
        if self._pdf_search_timer.isActive():
            self._execute_pending_pdf_search()
            return
        if not self._pdf_search_matches:
            return
        self._pdf_search_index = (self._pdf_search_index - 1) % len(self._pdf_search_matches)
        self._focus_pdf_search_match()

    def _sync_pdf_controls(self) -> None:
        has_pdf = self.canvas.has_pdf_pages
        self.invert_pdf_btn.setVisible(has_pdf)
        self.pdf_search_btn.setVisible(has_pdf)
        self.invert_pdf_btn.blockSignals(True)
        self.invert_pdf_btn.setChecked(self.canvas.invert_pdf_colors)
        self.invert_pdf_btn.blockSignals(False)
        if not has_pdf:
            self.close_pdf_search()
        self._sync_clear_annotations_actions()
        self._reposition_toolbar()

    def set_invert_pdf_colors(self, invert: bool) -> None:
        self.canvas.set_invert_pdf_colors(bool(invert))
        self.invert_pdf_btn.blockSignals(True)
        self.invert_pdf_btn.setChecked(self.canvas.invert_pdf_colors)
        self.invert_pdf_btn.blockSignals(False)
        self._refresh_all_color_slot_buttons()
        self._refresh_nav_drawer_pages()

    def insert_blank_page_after_current(self) -> DrawingPage | None:
        """Insere uma nova folha em branco/pautada logo após a página atual (com suporte a Ctrl+Z)."""
        if self._read_only:
            return None
        self.hide_pen_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        insert_idx = self.canvas.current_page_index + 1
        paper_color = (
            self.canvas.background_color
            if self.canvas.background_color is not None
            else self._default_paper_color
        )
        page = DrawingPage(
            page_id=new_page_id(),
            type=PAGE_TYPE_BLANK,
            width=PAGE_WIDTH,
            height=DEFAULT_BLANK_PAGE_HEIGHT,
            background_color=paper_color,
        )
        self._undo.push(_PageInsertCommand(self.canvas, insert_idx, page))
        self._sync_pdf_controls()
        self._refresh_nav_drawer_pages()
        return page

    def _build_delete_page_dialog(self) -> tuple[QMessageBox, QWidget]:
        box = QMessageBox(self)
        box.setWindowTitle(i18n.tr("dialog.delete_page.title"))
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(i18n.tr("dialog.delete_page.body"))
        del_btn = box.addButton(
            i18n.tr("dialog.delete.confirm"), QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = box.addButton(i18n.tr("dialog.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        return box, del_btn

    def _confirm_delete_page(self) -> bool:
        box, del_btn = self._build_delete_page_dialog()
        box.exec()
        return box.clickedButton() is del_btn

    def remove_current_page(self, *, confirm: bool = True) -> bool:
        """Remove a página atual (desabilitado se houver apenas 1 página; pede confirmação se tiver traços)."""
        if self._read_only or self.canvas.page_count <= 1:
            return False
        cur = self.canvas.current_page_item()
        if cur is None:
            return False
        self.hide_pen_popover()
        self.hide_color_popover()
        self.hide_page_popover()
        has_content = (
            self.canvas.page_stroke_count(cur.page_id) > 0
            or self.canvas.page_image_count(cur.page_id) > 0
        )
        if confirm and has_content and not self._confirm_delete_page():
            return False
        self._undo.push(_PageRemoveCommand(self.canvas, cur.page_id))
        self._sync_pdf_controls()
        self._refresh_nav_drawer_pages()
        return True

    def annotation_summary(self, *, include_images: bool = False) -> ClearAnnotationsResult:
        """Retorna a contagem de páginas, traços, fitas e imagens anotáveis no documento atual."""
        strokes, tapes, images, pages_affected = self.canvas.collect_all_annotations(
            include_images=include_images
        )
        return ClearAnnotationsResult(
            pages_affected=pages_affected,
            strokes_removed=len(strokes),
            tapes_removed=len(tapes),
            images_removed=len(images),
        )

    def has_clearable_annotations(self, *, include_images: bool = False) -> bool:
        """Retorna True se houver ao menos um traço, fita (ou imagem se incluída) para limpar."""
        return self.annotation_summary(include_images=include_images).has_changes

    def clear_all_annotations(self, *, include_images: bool = False) -> ClearAnnotationsResult:
        """Remove todos os traços e fitas (e opcionalmente imagens) de todas as páginas em 1 único Undo."""
        if self._read_only:
            return ClearAnnotationsResult()
        strokes, tapes, images, pages_affected = self.canvas.collect_all_annotations(
            include_images=include_images
        )
        if not strokes and not tapes and not images:
            return ClearAnnotationsResult()
        self._undo.push(
            _ClearAllAnnotationsCommand(
                self.canvas,
                strokes,
                tapes,
                images,
                text="Limpar todas as anotações",
            )
        )
        self._refresh_nav_drawer_annotations()
        self._sync_pdf_controls()
        self._sync_clear_annotations_actions()
        return ClearAnnotationsResult(
            pages_affected=pages_affected,
            strokes_removed=len(strokes),
            tapes_removed=len(tapes),
            images_removed=len(images),
        )

    def _sync_clear_annotations_actions(self) -> None:
        has_any = self.has_clearable_annotations(include_images=True)
        enabled = (not self._read_only) and has_any
        if self._read_only:
            tip = i18n.tr("draw.action.clear_all_annotations_readonly")
        elif not has_any:
            tip = i18n.tr("draw.action.clear_all_annotations_empty")
        else:
            tip = i18n.tr("draw.action.clear_all_annotations")
        if hasattr(self, "pdf_nav_drawer"):
            self.pdf_nav_drawer.set_clear_annotations_enabled(enabled, tooltip=tip)
        if hasattr(self, "page_popover"):
            self.page_popover.set_clear_annotations_enabled(enabled, tooltip=tip)

    def _on_page_popover_clear_annotations(self) -> None:
        self.hide_page_popover()
        self.confirm_and_clear_all_annotations()

    def _build_clear_annotations_dialog(
        self,
        summary_no_img: ClearAnnotationsResult,
        summary_with_img: ClearAnnotationsResult,
    ) -> tuple[QMessageBox, object, object, QCheckBox | None]:
        """Constrói o diálogo localizado de confirmação para limpar todas as anotações."""
        is_pdf = self.canvas.has_pdf_pages
        title_key = (
            "dialog.clear_annotations.title_pdf"
            if is_pdf
            else "dialog.clear_annotations.title_notebook"
        )
        body_key = (
            "dialog.clear_annotations.body_pdf"
            if is_pdf
            else "dialog.clear_annotations.body_notebook"
        )

        parts: list[str] = []
        if summary_no_img.strokes_removed > 0:
            parts.append(
                i18n.tr("dialog.clear_annotations.count_strokes", n=summary_no_img.strokes_removed)
            )
        if summary_no_img.tapes_removed > 0:
            parts.append(
                i18n.tr("dialog.clear_annotations.count_tapes", n=summary_no_img.tapes_removed)
            )
        if not parts and summary_with_img.images_removed > 0:
            parts.append(
                i18n.tr("dialog.clear_annotations.count_images", n=summary_with_img.images_removed)
            )
        summary_text = ", ".join(parts)
        pages_count = (
            summary_no_img.pages_affected
            if summary_no_img.has_changes
            else summary_with_img.pages_affected
        )

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(i18n.tr(title_key))
        box.setText(i18n.tr(title_key))
        box.setInformativeText(i18n.tr(body_key, summary=summary_text, pages=pages_count))

        checkbox: QCheckBox | None = None
        if summary_with_img.images_removed > 0:
            checkbox = QCheckBox(
                i18n.tr(
                    "dialog.clear_annotations.include_images",
                    n=summary_with_img.images_removed,
                ),
                box,
            )
            checkbox.setChecked(False)
            box.setCheckBox(checkbox)

        clear_btn = box.addButton(
            i18n.tr("dialog.clear_annotations.btn_clear"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        cancel_btn = box.addButton(
            i18n.tr("dialog.clear_annotations.btn_cancel"),
            QMessageBox.ButtonRole.RejectRole,
        )
        box.setDefaultButton(cancel_btn)
        return (box, clear_btn, cancel_btn, checkbox)

    def confirm_and_clear_all_annotations(self) -> ClearAnnotationsResult:
        """Exibe confirmação localizada e limpa todas as anotações de forma reversível (Ctrl+Z)."""
        if self._read_only:
            return ClearAnnotationsResult()
        summary_no_img = self.annotation_summary(include_images=False)
        summary_with_img = self.annotation_summary(include_images=True)
        if not summary_with_img.has_changes:
            info = QMessageBox(self)
            info.setIcon(QMessageBox.Icon.Information)
            info.setWindowTitle(i18n.tr("dialog.clear_annotations.empty_title"))
            info.setText(i18n.tr("dialog.clear_annotations.empty_body"))
            info.addButton(
                i18n.tr("dialog.clear_annotations.btn_cancel"),
                QMessageBox.ButtonRole.AcceptRole,
            )
            info.exec()
            return ClearAnnotationsResult()

        box, clear_btn, _cancel_btn, checkbox = self._build_clear_annotations_dialog(
            summary_no_img, summary_with_img
        )
        box.exec()
        if box.clickedButton() is not clear_btn:
            return ClearAnnotationsResult()
        include_images = bool(checkbox.isChecked()) if checkbox is not None else False
        return self.clear_all_annotations(include_images=include_images)

    def export_to_pdf(self, target_path: Path) -> bool:
        """Exporta o caderno atual (páginas PDF + páginas em branco + imagens + traços) para `target_path`."""
        base_dir = self._path.parent if self._path is not None else None
        try:
            export_annotated_pdf(
                self.canvas.export_pages(),
                target_path,
                base_dir=base_dir,
                default_background=self.canvas.background,
                default_grid_spacing=self.canvas.grid_spacing,
            )
        except (PdfEngineError, OSError) as exc:
            self.saveFailed.emit(str(exc))
            return False
        return True

    def choose_and_export_pdf(self, suggested_stem: str | None = None) -> Path | None:
        """Abre diálogo para escolher destino e exporta o caderno atual como PDF anotado."""
        if self._path is None:
            return None
        self.hide_pen_popover()
        self.hide_color_popover()
        self.flush()
        stem = suggested_stem
        if not stem:
            name = self._path.name
            if storage.is_companion_notebook(self._path):
                stem = f"{Path(name[1: -len('.taedraw')]).stem}-anotado"
            else:
                stem = self._path.stem
        default_target = str(self._path.parent / f"{stem}.pdf")
        target_str, _ = QFileDialog.getSaveFileName(
            self,
            i18n.tr("dialog.export.pdf_notebook_title"),
            default_target,
            i18n.tr("dialog.export.pdf_filter"),
        )
        if not target_str:
            return None
        target = Path(target_str)
        if target.suffix.lower() != ".pdf":
            target = target.with_suffix(".pdf")
        if not self.export_to_pdf(target):
            QMessageBox.warning(
                self,
                i18n.tr("dialog.export.pdf_error_title"),
                i18n.tr("dialog.export.pdf_error_body", target=target),
            )
            return None
        return target

    # ------------------------------------------------------------------ #
    # Alterações e estado                                                #
    # ------------------------------------------------------------------ #

    def _on_stroke_added(self, stroke: Stroke) -> None:
        pid = self.canvas.stroke_page_id(stroke.id)
        self._undo.push(_StrokeChangeCommand(self.canvas, [(pid, stroke)], [], "Desenhar traço"))

    def _on_strokes_erased(self, strokes: list[Stroke]) -> None:
        page_map = self.canvas.last_erased_pages
        fallback = self.canvas.page_id_at(0)
        removed = [(page_map.get(s.id, fallback), s) for s in strokes]
        self._undo.push(_StrokeChangeCommand(self.canvas, [], removed, "Apagar traço"))

    def _on_strokes_transformed(
        self,
        changes: list[tuple[str, list[tuple[float, float, float]], list[tuple[float, float, float]]]],
        label: str,
    ) -> None:
        if changes:
            self._undo.push(_StrokeGeometryCommand(self.canvas, changes, label or "Transformar seleção"))

    def _on_image_added(self, image: DrawingImage) -> None:
        pid = self.canvas.image_page_id(image.id)
        self._undo.push(_ImageChangeCommand(self.canvas, image, pid, added=True, text="Inserir imagem"))

    def _on_image_removed(self, image: DrawingImage) -> None:
        pid = self.canvas.last_removed_image_page or self.canvas.page_id_at(0)
        self._undo.push(_ImageChangeCommand(self.canvas, image, pid, added=False, text="Remover imagem"))

    def _on_image_transformed(
        self,
        image_id: str,
        old_rect: tuple[float, float, float, float],
        new_rect: tuple[float, float, float, float],
    ) -> None:
        self._undo.push(_ImageTransformCommand(self.canvas, image_id, old_rect, new_rect))

    def _on_tape_added(self, tape: OcclusionTape) -> None:
        pid = self.canvas.tape_page_id(tape.id)
        self._undo.push(_TapeChangeCommand(self.canvas, [(pid, tape)], [], "Adicionar fita"))

    def _on_tapes_erased(self, tapes: list[OcclusionTape]) -> None:
        page_map = self.canvas.last_erased_tape_pages
        fallback = self.canvas.page_id_at(0)
        removed = [(page_map.get(t.id, fallback), t) for t in tapes]
        self._undo.push(_TapeChangeCommand(self.canvas, [], removed, "Apagar fita"))

    def _on_tape_revealed_changed(self, _tape_id: str, _revealed: bool) -> None:
        if self._read_only:
            return
        self._extra_dirty = True
        self._after_change()

    def _on_tapes_revealed_batch_changed(self, _changes: list[tuple[str, bool, bool]]) -> None:
        if self._read_only:
            return
        self._extra_dirty = True
        self._after_change()

    def reveal_all_tapes_on_current_page(self) -> int:
        """Revela todas as fitas da página atual (visual apenas em modo somente leitura)."""
        changes = self.canvas.set_page_tapes_revealed(
            None, True, emit_signal=not self._read_only
        )
        return len(changes)

    def hide_all_tapes_on_current_page(self) -> int:
        """Oculta todas as fitas da página atual (visual apenas em modo somente leitura)."""
        changes = self.canvas.set_page_tapes_revealed(
            None, False, emit_signal=not self._read_only
        )
        return len(changes)

    def _on_stack_changed(self, _index: int) -> None:
        self._after_change()

    def _after_change(self) -> None:
        if self._read_only:
            self._save_timer.stop()
            self._deferred_save = False
            return
        self._change_revision += 1
        self._revision_tracker.mark_revision(self._doc_token, self._change_revision)
        if self.is_dirty and self._path is not None:
            if self.canvas.has_active_stroke:
                self._deferred_save = True
                self._save_timer.stop()
            else:
                self._deferred_save = False
                self._save_timer.start()
        self._invalidate_minimap_content()
        self._refresh_nav_drawer_annotations()
        self._sync_clear_annotations_actions()
        self.metaChanged.emit(self.canvas.stroke_count, self.is_dirty)

    def _on_canvas_stroke_ended(self) -> None:
        """Reagenda o auto-save adiado assim que o traço ativo é finalizado."""
        if (
            not self._read_only
            and self._deferred_save
            and self.is_dirty
            and self._path is not None
            and not self.canvas.has_active_stroke
        ):
            self._deferred_save = False
            self._save_timer.start()

    @property
    def is_dirty(self) -> bool:
        if self._read_only:
            return False
        return (not self._undo.isClean()) or self._extra_dirty

    @property
    def path(self) -> Path | None:
        return self._path

    def set_path(self, path: Path) -> None:
        self._path = path
        self.canvas.set_base_dir(path.parent)

    @property
    def last_text(self) -> str:
        return self._last_text

    # ------------------------------------------------------------------ #
    # Persistência (auto-save assíncrono em QThreadPool + flush síncrono)#
    # ------------------------------------------------------------------ #

    def _capture_save_snapshot(self, path: Path, revision: int) -> _DrawingSaveSnapshot:
        """Extrai um snapshot imutável em O(1) por traço usando o cache serializado de cada `StrokeItem`."""
        exported = self.canvas.export_pages_with_cached_dicts()
        pages = tuple(meta for meta, _stroke_dicts in exported)
        page_stroke_dicts = tuple(stroke_dicts for _meta, stroke_dicts in exported)
        return _DrawingSaveSnapshot(
            doc_token=self._doc_token,
            revision=revision,
            path=path,
            background=self.canvas.background,
            background_color=self.canvas.background_color,
            mode=self.canvas.mode,
            pages=pages,
            page_stroke_dicts=page_stroke_dicts,
            grid_spacing=self.canvas.grid_spacing,
            source_page_count=self._source_page_count,
        )

    def save_async(self) -> bool:
        """Agenda serialização JSON e escrita atômica em background (QThreadPool) sem travar a UI."""
        self._save_timer.stop()
        if self._read_only:
            self._deferred_save = False
            return False
        path = self._path
        if path is None or not self.is_dirty:
            self._deferred_save = False
            return False
        if self.canvas.has_active_stroke:
            # Nunca concorre com escrita ativa da caneta: adia até `end_stroke`
            self._deferred_save = True
            return False
        self._deferred_save = False
        if not path.exists():
            return False  # arquivo removido/movido externamente: não recria

        if self._change_revision <= 0:
            self._change_revision = 1
        revision = self._change_revision
        self._revision_tracker.mark_revision(self._doc_token, revision)
        self._inflight_token_paths[self._doc_token] = _resolve_cache_key(path)
        snapshot = self._capture_save_snapshot(path, revision)

        self.aboutToSave.emit()
        self._async_save_in_flight = True
        worker = _AsyncSaveWorker(
            snapshot,
            self._revision_tracker,
            self._save_signals,
            on_done=self._release_save_worker,
        )
        with self._workers_lock:
            self._active_workers.add(worker)
        self._save_pool.start(worker)
        return True

    def _release_save_worker(self, worker: _AsyncSaveWorker) -> None:
        with self._workers_lock:
            self._active_workers.discard(worker)

    def _on_async_save_finished(self, doc_token: int, revision: int, text: str, error_msg: str) -> None:
        if doc_token != self._doc_token:
            cached_path = self._inflight_token_paths.get(doc_token)
            if cached_path is None:
                return
            if error_msg:
                self.saveFailed.emit(error_msg)
                return
            entry = self._doc_cache.get(cached_path)
            if entry is not None and entry.doc_token == doc_token:
                if revision > entry.saved_revision:
                    entry.saved_revision = revision
                    entry.last_text = text
                    entry.file_sig = _file_stat_sig(cached_path)
                if revision >= entry.change_revision:
                    entry.dirty = False
            self.saved.emit(cached_path, text)
            return
        if revision >= self._change_revision:
            self._async_save_in_flight = False
        if error_msg:
            self.saveFailed.emit(error_msg)
            return
        if revision > self._saved_revision:
            self._saved_revision = revision
            self._last_text = text
            if self._path is not None:
                self._file_sig = _file_stat_sig(self._path)
            if self._path is not None and not self._read_only:
                self.saved.emit(self._path, text)
        if revision == self._change_revision:
            self._undo.setClean()
            self._extra_dirty = False
            self.metaChanged.emit(self.canvas.stroke_count, False)

    def wait_for_async_saves(self, msecs: int = -1) -> bool:
        """Aguarda a conclusão de tarefas pendentes no pool de salvamento (útil em testes e troca de arquivo)."""
        return self._save_pool.waitForDone(msecs)

    def _evict_lru_cache_if_needed(self) -> None:
        while len(self._doc_cache) > DRAWING_TAB_CACHE_MAX:
            _old_key, evicted = self._doc_cache.popitem(last=False)
            DrawingCanvas.dispose_scene_snapshot(evicted.snapshot)

    def invalidate_cache(self, path: Path | None = None, *, is_dir: bool = False) -> None:
        """Remove uma ou todas as cenas hidratadas do cache LRU."""
        if path is None:
            while self._doc_cache:
                _k, entry = self._doc_cache.popitem(last=False)
                DrawingCanvas.dispose_scene_snapshot(entry.snapshot)
            return
        target = _resolve_cache_key(path)
        to_remove = [
            key
            for key in self._doc_cache
            if key == target or (is_dir and key.is_relative_to(target))
        ]
        for key in to_remove:
            entry = self._doc_cache.pop(key, None)
            if entry is not None:
                DrawingCanvas.dispose_scene_snapshot(entry.snapshot)

    def relocate_cache(self, old_path: Path, new_path: Path, *, is_dir: bool = False) -> None:
        """Atualiza chaves do cache LRU quando um arquivo ou pasta é renomeado/movido."""
        old_key = _resolve_cache_key(old_path)
        new_key = _resolve_cache_key(new_path)
        updated: list[tuple[Path, Path, _CachedDrawingEntry]] = []
        for key, entry in list(self._doc_cache.items()):
            new_entry_path: Path | None = None
            if key == old_key:
                new_entry_path = new_key
            elif is_dir and key.is_relative_to(old_key):
                new_entry_path = _resolve_cache_key(new_key / key.relative_to(old_key))
            if new_entry_path is not None:
                updated.append((key, new_entry_path, entry))
        for old_k, new_k, entry in updated:
            self._doc_cache.pop(old_k, None)
            entry.path = new_k
            entry.snapshot.base_dir = new_k.parent
            self._doc_cache[new_k] = entry

    def stash_current_document(self, *, save_async_if_dirty: bool = True) -> bool:
        """Guarda a cena atual já hidratada no cache LRU sem bloquear a UI."""
        path = self._path
        if path is None:
            return False
        if save_async_if_dirty and self.is_dirty and not self._read_only:
            self.save_async()
        self._save_view_state()
        self._view_state_armed = False
        self._view_restore_token += 1
        self._pending_view_state = None
        self._save_timer.stop()
        self._deferred_save = False

        key = _resolve_cache_key(path)
        snap = self.canvas.detach_scene_snapshot()
        entry = _CachedDrawingEntry(
            path=key,
            snapshot=snap,
            file_sig=self._file_sig if self._file_sig is not None else _file_stat_sig(key),
            last_text=self._last_text,
            source_page_count=self._source_page_count,
            dirty=bool(self.is_dirty and not self._read_only),
            doc_token=self._doc_token,
            change_revision=self._change_revision,
            saved_revision=self._saved_revision,
        )
        old_existing = self._doc_cache.pop(key, None)
        if old_existing is not None:
            DrawingCanvas.dispose_scene_snapshot(old_existing.snapshot)
        self._doc_cache[key] = entry
        self._evict_lru_cache_if_needed()

        self._path = None
        self._source_page_count = None
        self._file_sig = None
        prev_undo_blocked = self._undo.blockSignals(True)
        try:
            self._undo.clear()
            self._undo.setClean()
        finally:
            self._undo.blockSignals(prev_undo_blocked)
        self._extra_dirty = False
        self._last_text = ""
        self._change_revision = 0
        self._saved_revision = 0
        self._async_save_in_flight = False
        self.close_pdf_search()
        return True

    def load_file(
        self,
        path: Path,
        *,
        use_cache: bool = True,
        stash_previous: bool = False,
    ) -> bool:
        """Carrega um .taedraw (reutilizando o cache LRU quando inalterado no disco).

        Retorna True em cache hit e False em carregamento frio do disco.
        """
        key = _resolve_cache_key(path)
        if stash_previous and self._path is not None and _resolve_cache_key(self._path) != key:
            self.stash_current_document(save_async_if_dirty=True)

        if use_cache and key in self._doc_cache:
            entry = self._doc_cache.get(key)
            assert entry is not None
            cur_sig = _file_stat_sig(key)
            if entry.dirty or (cur_sig is not None and entry.file_sig == cur_sig):
                self._doc_cache.pop(key)
                self._cache_hits += 1
                self._save_timer.stop()
                self._deferred_save = False
                self._view_restore_token += 1
                self._pending_view_state = None
                self._path = path
                self._source_page_count = entry.source_page_count
                self._last_text = entry.last_text
                self._file_sig = cur_sig if cur_sig is not None else entry.file_sig
                self._doc_token = entry.doc_token
                self._change_revision = entry.change_revision
                self._saved_revision = entry.saved_revision
                self._async_save_in_flight = False
                prev_undo_blocked = self._undo.blockSignals(True)
                try:
                    self._undo.clear()
                    self._undo.setClean()
                finally:
                    self._undo.blockSignals(prev_undo_blocked)
                self._extra_dirty = entry.dirty
                self.canvas.restore_scene_snapshot(entry.snapshot)
                self._sync_mode_ui()
                self._sync_page_popover_state()
                self._refresh_all_color_slot_buttons()
                self._update_bg_tooltip()
                self._sync_toolbar_state()
                self._sync_pdf_controls()
                self.close_pdf_search()
                self._refresh_nav_drawer_pages()
                self._view_state_armed = True
                self.metaChanged.emit(self.canvas.stroke_count, self.is_dirty)
                return True
            stale = self._doc_cache.pop(key, None)
            if stale is not None:
                DrawingCanvas.dispose_scene_snapshot(stale.snapshot)

        self._cache_misses += 1
        text = storage.read_note(path)
        sig = _file_stat_sig(path)
        doc = loads_document(text)
        if not stash_previous:
            self._save_view_state()
        self._save_timer.stop()
        self._deferred_save = False
        self._doc_token = self._revision_tracker.reset_document()
        if not stash_previous:
            self._save_pool.waitForDone()
        self._change_revision = 0
        self._saved_revision = 0
        self._async_save_in_flight = False
        self._path = path
        self._file_sig = sig
        self._source_page_count = doc.source_page_count
        self.canvas.set_base_dir(path.parent)
        self.canvas.load_document(doc)
        self._undo.clear()
        self._undo.setClean()
        self._extra_dirty = False
        self._last_text = text
        self._sync_mode_ui()
        self._sync_page_popover_state()
        self._refresh_all_color_slot_buttons()
        self._update_bg_tooltip()
        self._sync_toolbar_state()
        self._sync_pdf_controls()
        self.close_pdf_search()
        self._refresh_nav_drawer_pages()
        if self.isVisible():
            self.canvas.reset_view()
        else:
            self._needs_fit = True
        self._begin_view_restore(path)
        self.metaChanged.emit(self.canvas.stroke_count, False)
        self._check_source_page_count(doc)
        return False

    def reload_from_text(self, path: Path, text: str) -> None:
        """Sincroniza passivamente o conteúdo do .taedraw preservando zoom e posição de leitura."""
        self.invalidate_cache(path)
        doc = loads_document(text)
        prev_zoom = float(self.canvas.scale_factor)
        prev_infinite = self.canvas.is_infinite
        prev_center = self.canvas.visible_center_scene() if prev_infinite else None
        prev_page = int(self.canvas.current_page_index) if not prev_infinite else 0

        self._save_timer.stop()
        self._deferred_save = False
        self._doc_token = self._revision_tracker.reset_document()
        self._save_pool.waitForDone()
        self._change_revision = 0
        self._saved_revision = 0
        self._async_save_in_flight = False
        self._path = path
        self._file_sig = _file_stat_sig(path)
        self._source_page_count = doc.source_page_count
        self.canvas.set_base_dir(path.parent)
        self.canvas.load_document(doc)
        self._undo.clear()
        self._undo.setClean()
        self._extra_dirty = False
        self._last_text = text
        self._sync_mode_ui()
        self._sync_page_popover_state()
        self._refresh_all_color_slot_buttons()
        self._update_bg_tooltip()
        self._sync_toolbar_state()
        self._sync_pdf_controls()
        self._refresh_nav_drawer_pages()
        self.canvas.set_zoom_scale(prev_zoom)
        if self.canvas.is_infinite and prev_center is not None:
            self.canvas.centerOn(prev_center)
        elif not self.canvas.is_infinite and self.canvas.page_count > 0:
            self.canvas.scroll_to_page(max(0, min(prev_page, self.canvas.page_count - 1)))
        self.metaChanged.emit(self.canvas.stroke_count, False)

    def _check_source_page_count(self, doc) -> None:
        """Avisa (sem bloquear) se o e-book reflowable foi reaberto com outra contagem de páginas."""
        expected = doc.source_page_count
        if expected is None:
            return
        for page in doc.pages:
            if page.type != PAGE_TYPE_PDF or not page.pdf_path:
                continue
            resolved = resolve_pdf_path(page.pdf_path, self.canvas.base_dir)
            if resolved is None:
                return
            current = self.canvas.pdf_cache.page_count(resolved)
            if current > 0 and current != expected:
                self.pageCountMismatch.emit(expected, current)
            return

    def clear_document(self) -> None:
        self._save_view_state()
        self._view_state_armed = False
        self._view_restore_token += 1
        self._pending_view_state = None
        self._save_timer.stop()
        self._deferred_save = False
        self._doc_token = self._revision_tracker.reset_document()
        self._save_pool.waitForDone()
        self._change_revision = 0
        self._saved_revision = 0
        self._async_save_in_flight = False
        self._path = None
        self._file_sig = None
        self._source_page_count = None
        self.canvas.set_base_dir(None)
        self.canvas.clear_strokes()
        self._undo.clear()
        self._undo.setClean()
        self._extra_dirty = False
        self._last_text = ""
        self._sync_mode_ui()
        self._refresh_all_color_slot_buttons()
        self._sync_pdf_controls()
        self.close_pdf_search()
        self._refresh_nav_drawer_pages()
        self.metaChanged.emit(0, False)

    def flush(self) -> bool:
        """Grava imediatamente de forma síncrona e atômica (Ctrl+S, troca de aba ou encerramento)."""
        self._save_timer.stop()
        self._deferred_save = False
        if self._read_only:
            self._save_pool.waitForDone()
            return True
        path = self._path
        if path is None:
            self._save_pool.waitForDone()
            return True

        # Se há alterações não salvas, invalida revisões antigas na fila antes de aguardar o pool
        if self.is_dirty:
            self._change_revision += 1
            self._revision_tracker.mark_revision(self._doc_token, self._change_revision)
        self._save_pool.waitForDone()
        self._async_save_in_flight = False

        if not self.is_dirty:
            return True
        if not path.exists():
            return True  # arquivo removido/movido externamente: não recria
        exported = self.canvas.export_pages_with_cached_dicts()
        text = dumps_document(
            background=self.canvas.background,
            pages=[meta for meta, _stroke_dicts in exported],
            background_color=self.canvas.background_color,
            mode=self.canvas.mode,
            base_dir=path.parent,
            page_stroke_dicts=[stroke_dicts for _meta, stroke_dicts in exported],
            grid_spacing=self.canvas.grid_spacing,
            source_page_count=self._source_page_count,
        )
        self.aboutToSave.emit()
        try:
            storage.write_note(path, text)
        except OSError as exc:
            self.saveFailed.emit(str(exc))
            return False
        self._last_text = text
        self._file_sig = _file_stat_sig(path)
        self._saved_revision = self._change_revision
        self._undo.setClean()
        self._extra_dirty = False
        self.metaChanged.emit(self.canvas.stroke_count, False)
        self.saved.emit(path, text)
        return True

    # ------------------------------------------------------------------ #
    # Tema                                                               #
    # ------------------------------------------------------------------ #

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.invalidate_cache()
        self.canvas.set_theme(p)
        dark = p.name == DARK
        strong = p.text_strong
        self._refresh_tool_icons()
        self.image_btn.setIcon(icons.icon("image_plus", strong, size=20))
        self.undo_btn.setIcon(icons.icon("undo", strong, size=20))
        self.redo_btn.setIcon(icons.icon("redo", strong, size=20))
        self.nav_drawer_btn.setIcon(icons.icon("thumbnails", strong, size=17))
        self.add_page_btn.setIcon(icons.icon("file_plus", strong, size=18))
        self.remove_page_btn.setIcon(icons.icon("trash", strong, size=16))
        self.prev_page_btn.setIcon(_page_nav_icon("chevron_left", strong, size=14))
        self.next_page_btn.setIcon(_page_nav_icon("chevron_right", strong, size=14))
        self.bg_btn.setIcon(icons.icon("grid", strong, size=20))
        self.invert_pdf_btn.setIcon(icons.icon("contrast", strong, size=20))
        self.pdf_search_btn.setIcon(icons.icon("search", strong, size=20))
        self.reset_zoom_btn.setIcon(_right_padded_icon("rotate_ccw", p.muted, size=14, right_pad=4))
        self._refresh_focus_mode_btn()
        self.selection_copy_btn.setIcon(icons.icon("copy", strong, size=14))
        self.selection_duplicate_btn.setIcon(icons.icon("copy_plus", strong, size=14))
        self.selection_flashcard_btn.setIcon(icons.icon("flashcards", strong, size=14))
        self.selection_delete_btn.setIcon(icons.icon("trash", strong, size=14))
        self._refresh_all_color_slot_buttons()
        self.pen_preset_dock.apply_theme(p)
        self._sync_pen_preset_dock_state()
        self.context_tool_dock.apply_theme(p)
        self.context_thickness_popover.apply_theme(p)
        self.eraser_mode_popover.apply_theme(p)
        self.eraser_options_popover.apply_theme(p)
        self._sync_context_tool_dock()
        self.pen_popover.apply_theme(p)
        self.chalk_popover.apply_theme(p)
        self.color_popover.apply_theme(p)
        self.page_popover.apply_theme(p)
        self.pdf_nav_drawer.apply_theme(p)
        self.pdf_search_bar.apply_theme(p)
        self.minimap.apply_theme(p)
        self.minimap_toggle_btn.setIcon(icons.icon("map", p.muted, size=14))
        if self.color_popover.isVisible():
            if self._color_popover_mode == "paper":
                cur_paper = self.canvas.background_color or (
                    PAPER_DARK_DEFAULT if dark else PAPER_LIGHT_DEFAULT
                )
                self.color_popover.set_color(cur_paper, emit=False)
            elif 0 <= self._editing_color_slot < len(self._color_slots):
                resolved = self.resolve_palette_color(self._color_slots[self._editing_color_slot])
                self.color_popover.set_color(resolved, emit=False)
        self._update_bg_tooltip()
        self._reposition_toolbar()

    def set_focus_mode_active(self, active: bool) -> None:
        self._focus_mode_active = bool(active)
        self._refresh_focus_mode_btn()

    def _refresh_focus_mode_btn(self) -> None:
        if not hasattr(self, "focus_mode_btn"):
            return
        self.focus_mode_btn.blockSignals(True)
        self.focus_mode_btn.setChecked(self._focus_mode_active)
        self.focus_mode_btn.blockSignals(False)
        self.focus_mode_btn.setToolTip(
            i18n.tr("draw.action.focus_mode_exit")
            if self._focus_mode_active
            else i18n.tr("draw.action.focus_mode")
        )
        p = self._palette
        color = (
            (p.text_strong if self._focus_mode_active else p.muted)
            if p is not None
            else "#686762"
        )
        icon_name = "minimize" if self._focus_mode_active else "maximize"
        self.focus_mode_btn.setIcon(icons.icon(icon_name, color, size=18))

    def retranslate_ui(self) -> None:
        self.pen_btn.setToolTip(i18n.tr("draw.tool.pen"))
        self.width_btns["highlighter"].setToolTip(i18n.tr("draw.tool.highlighter"))
        self.chalk_btn.setToolTip(i18n.tr("drawing.tool.chalk"))
        self.eraser_btn.setToolTip(i18n.tr("draw.tool.eraser"))
        self.shape_btn.setToolTip(i18n.tr("draw.tool.shapes"))
        self.tape_btn.setToolTip(i18n.tr("draw.tool.tape"))
        self.lasso_btn.setToolTip(i18n.tr("draw.tool.lasso"))
        self.insert_space_btn.setToolTip(i18n.tr("draw.tool.insert_space"))
        self.select_btn.setToolTip(i18n.tr("draw.tool.select"))
        self.hand_btn.setToolTip(i18n.tr("draw.tool.hand"))
        self.laser_btn.setToolTip(i18n.tr("draw.tool.laser"))

        self.image_btn.setToolTip(i18n.tr("draw.action.insert_image"))
        self.undo_btn.setToolTip(i18n.tr("draw.action.undo"))
        self.redo_btn.setToolTip(i18n.tr("draw.action.redo"))

        self.nav_drawer_btn.setToolTip(i18n.tr("draw.action.nav_drawer"))
        self.add_page_btn.setText("")
        self.add_page_btn.setToolTip(i18n.tr("draw.action.add_page"))
        self.remove_page_btn.setToolTip(i18n.tr("draw.action.remove_page"))
        self.prev_page_btn.setToolTip(i18n.tr("draw.action.prev_page"))
        self.next_page_btn.setToolTip(i18n.tr("draw.action.next_page"))
        cur_p = getattr(self, "_current_page_1based", 1)
        tot_p = getattr(self, "_total_pages", max(1, self.canvas.page_count))
        self.page_label.setText(i18n.tr("draw.page.counter_short", current=cur_p, total=tot_p))
        self.page_label.setToolTip(
            i18n.tr("draw.page.counter_tooltip", current=cur_p, total=tot_p)
        )
        self.page_jump_input.setToolTip(i18n.tr("draw.page.jump_input_tooltip"))

        self.invert_pdf_btn.setToolTip(i18n.tr("draw.action.invert_pdf"))
        self.pdf_search_btn.setToolTip(i18n.tr("draw.action.pdf_search"))
        self._update_reset_zoom_tooltip()
        self._refresh_focus_mode_btn()

        if hasattr(self, "selection_copy_btn"):
            self.selection_copy_btn.setToolTip(i18n.tr("draw.selection.copy_tooltip"))
            self.selection_duplicate_btn.setToolTip(i18n.tr("draw.selection.duplicate_tooltip"))
            self.selection_flashcard_btn.setToolTip(i18n.tr("draw.selection.flashcard_tooltip"))
            self.selection_delete_btn.setToolTip(i18n.tr("draw.selection.delete_tooltip"))
        if hasattr(self, "minimap"):
            self.minimap.retranslate_ui()
        if hasattr(self, "minimap_toggle_btn"):
            self.minimap_toggle_btn.setToolTip(
                i18n.tr("draw.minimap.hide")
                if self._minimap_user_visible
                else i18n.tr("draw.minimap.show")
            )
        if hasattr(self, "preset_dock"):
            self.preset_dock.retranslate_ui()
        if hasattr(self, "color_popover"):
            self.color_popover.retranslate_ui()
        if hasattr(self, "pdf_search_bar"):
            self.pdf_search_bar.retranslate_ui()

        self._refresh_all_color_slot_buttons()
        self.context_tool_dock.retranslate_ui()
        self.context_thickness_popover.retranslate_ui()
        self.eraser_mode_popover.retranslate_ui()
        self.eraser_options_popover.retranslate_ui()
        self.pen_popover.retranslate_ui()
        self.chalk_popover.retranslate_ui()
        self.page_popover.retranslate_ui()
        self.pdf_nav_drawer.retranslate_ui()
        self._sync_clear_annotations_actions()
        self._update_bg_tooltip()
        self._reposition_toolbar()
