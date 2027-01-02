"""Janela principal: barra lateral + editor, busca local, subpastas, sumário, exportação, auto-save e preferências."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path, PureWindowsPath

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QFileSystemWatcher,
    QPoint,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __app_name__, i18n, icons, storage, theme
from .activity_tracker import ActiveStudyTracker
from .calendar_view import CalendarView
from .command_bar import (
    CommandBar,
    PaletteCommand,
    QuickSwitcherPopup,
    build_open_docs_menu,
)
from .drawing.view import VIEW_STATE_PREFIX, DrawingView
from .drawing_model import DrawingFormatError, resolve_portable_path
from .editor import EditorView
from .flashcards import (
    FlashcardStoreError,
    FlashcardsWidget,
    suggest_deck_for_source,
    suggest_new_deck_name,
)
from .flashcards.overlay import FlashcardModalOverlay
from .graph_view import MODE_GLOBAL, MODE_LOCAL
from .link_index import LinkIndex
from .onboarding_overlay import OnboardingOverlay
from .pdf_engine import PdfEngineError
from .pomodoro_log import DEFAULT_TARGET, PomodoroLogStore
from .profile_store import ProfileStore
from .right_sidebar import MODE_FOCUS, TOOL_CONNECTIONS, RightSidebar
from .settings_dialog import SETTINGS_TAB_PROFILE, SettingsOverlay
from .sidebar import Sidebar
from .tasks import TaskStore
from .today_view import TodayView
from .tooltip import get_tooltip_controller
from .workspace_pane import (
    GRAPH_GLOBAL_TAB_PATH,
    GRAPH_LOCAL_TAB_PATH,
    DocumentPane,
    _file_stat_sig,
    is_graph_tab_path,
)

DEFAULT_SIDEBAR_WIDTH = 250
DEFAULT_RIGHT_SIDEBAR_WIDTH = 270
DEFAULT_FOLDER = Path.home() / "Notas"
SECONDARY_VIEW_STATE_PREFIX = "drawing/view_state_secondary/"
WORKSPACE_TABS_KEY = "workspaceTabs"

TAB_TODAY = "today"
TAB_NOTES = "notes"
TAB_CALENDAR = "calendar"
TAB_FLASHCARDS = "flashcards"


def _load_editor_document(
    editor,
    path: Path,
    text: str,
    *,
    focus: bool = False,
    preserve_scroll: bool = False,
) -> None:
    if preserve_scroll:
        try:
            editor.load_document(path, text, focus, preserve_scroll=True)
            return
        except TypeError:
            pass
    editor.load_document(path, text, focus)


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.settings = settings if settings is not None else QSettings()
        self.profile_store = ProfileStore(settings=self.settings)
        self.task_store = TaskStore(settings=self.settings)
        self._editor_cls = EditorView
        self.folder: Path | None = None
        self._active_tab: str = TAB_NOTES
        self._tooltip_controller = get_tooltip_controller()
        self.theme_name = self.settings.value("theme", theme.LIGHT, str)
        saved_lang = self.settings.value(i18n.SETTINGS_LANGUAGE_KEY, i18n.DEFAULT_LANGUAGE, str)
        self.language = i18n.set_language(saved_lang)
        self.sort_by = self.settings.value("sortOrder", "name", str)
        self.pinned: set[Path] = self._load_pinned()
        self._closing = False
        self._closing_split = False
        self._restoring_tabs = False
        self._focus_mode = False
        self._pre_focus_topbar_visible = True
        self._sidebar_width = int(self.settings.value("sidebarWidth", DEFAULT_SIDEBAR_WIDTH))
        self._right_sidebar_width = int(
            self.settings.value("rightSidebarWidth", DEFAULT_RIGHT_SIDEBAR_WIDTH)
        )
        self._sidebar_anim: QVariantAnimation | None = None
        self._ignore_file_events_until: float = 0.0
        self._recent_docs: list[Path] = self._load_recent_docs()
        self.link_index = LinkIndex()

        self.setWindowTitle(__app_name__)
        self.setMinimumSize(QSize(640, 420))

        self._build_ui()
        self._build_shortcuts()
        self._apply_theme()
        self.retranslate_ui()

        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_app_focus_changed)

        # Observa a pasta, subpastas e os arquivos abertos para refletir mudanças externas.
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_watched_directory_changed)
        self._watcher.fileChanged.connect(self._on_watched_file_changed)
        self._refresh_timer = QTimer(self, singleShot=True, interval=200)
        self._refresh_timer.timeout.connect(self._on_refresh_timer_timeout)
        self._file_reload_timer = QTimer(self, singleShot=True, interval=250)
        self._file_reload_timer.timeout.connect(self._check_external_file_change)
        self._passive_sync_timer = QTimer(self, singleShot=True, interval=180)
        self._passive_sync_timer.timeout.connect(self._flush_passive_sync)
        self._pending_passive_sync: tuple[DocumentPane, Path, str, bool] | None = None

        self._restore_geometry()

    # ------------------------------------------------------------------ #
    # Propriedades de compatibilidade e acesso aos painéis               #
    # ------------------------------------------------------------------ #

    @property
    def current(self) -> Path | None:
        return self.active_pane.current

    @current.setter
    def current(self, value: Path | None) -> None:
        self.active_pane.current = value

    @property
    def _editor_dirty(self) -> bool:
        return self.active_pane.editor_dirty

    @_editor_dirty.setter
    def _editor_dirty(self, value: bool) -> None:
        self.active_pane.editor_dirty = bool(value)

    @property
    def _source_mode(self) -> bool:
        return self.active_pane.source_mode

    @_source_mode.setter
    def _source_mode(self, value: bool) -> None:
        self.active_pane.source_mode = bool(value)

    @property
    def _headings(self) -> list[dict]:
        return self.active_pane.headings

    @_headings.setter
    def _headings(self, value: list[dict]) -> None:
        self.active_pane.headings = list(value)

    @property
    def _last_disk_text(self) -> str:
        return self.active_pane.last_disk_text

    @_last_disk_text.setter
    def _last_disk_text(self, value: str) -> None:
        self.active_pane.last_disk_text = value

    @property
    def is_split_open(self) -> bool:
        return not self.right_pane.isHidden()

    def _panes(self) -> tuple[DocumentPane, DocumentPane]:
        return (self.left_pane, self.right_pane)

    def _open_panes(self) -> tuple[DocumentPane, ...]:
        return (self.left_pane, self.right_pane) if self.is_split_open else (self.left_pane,)

    def _peer_pane(self, pane: DocumentPane) -> DocumentPane:
        return self.right_pane if pane is self.left_pane else self.left_pane

    def _active_editor(self) -> EditorView:
        return self.active_pane.editor

    def _active_drawing_view(self) -> DrawingView:
        return self.active_pane.drawing_view

    def _create_drawing_view(self, *, is_secondary: bool = False) -> DrawingView:
        prefix = SECONDARY_VIEW_STATE_PREFIX if is_secondary else VIEW_STATE_PREFIX
        view = DrawingView(settings=self.settings, view_state_prefix=prefix)
        view.set_focus_mode_active(self._focus_mode)
        view.focusModeToggled.connect(self.set_focus_mode)
        return view

    def _connect_pane(self, pane: DocumentPane) -> None:
        pane.activated.connect(self._on_pane_activated)
        pane.tabSelected.connect(self._on_pane_tab_selected)
        pane.tabCloseRequested.connect(self._on_pane_tab_close_requested)
        pane.renameRequested.connect(self._rename_pane)
        pane.saveRequested.connect(self._on_save_requested)
        pane.imagePasteRequested.connect(self._on_image_pasted)
        pane.noteLinkClicked.connect(self._on_note_link_clicked)
        pane.tagClicked.connect(self._on_tag_clicked)
        pane.graphNodeOpenRequested.connect(self._on_graph_node_open)
        pane.graphNodeOpenToSideRequested.connect(self._on_graph_node_open_to_side)
        pane.graphGhostCreateRequested.connect(self._on_graph_ghost_create)
        pane.graphModeChanged.connect(self._on_graph_mode_changed)
        pane.metaUpdated.connect(self._on_meta_updated)
        pane.exportPdfRequested.connect(lambda p: self.export_pdf(pane=p))
        pane.exportHtmlRequested.connect(lambda p: self.export_html(pane=p))
        pane.editorReady.connect(self._on_editor_ready)
        pane.drawingMetaChanged.connect(self._on_drawing_meta)
        pane.drawingAboutToSave.connect(self._on_drawing_about_to_save)
        pane.drawingSaved.connect(self._on_drawing_saved)
        pane.drawingSaveFailed.connect(self._on_drawing_save_failed)
        pane.pageCountMismatch.connect(self._on_page_count_mismatch)
        pane.createFlashcardRequested.connect(self._on_pane_create_flashcard)
        pane.createFlashcardImageRequested.connect(self._on_pane_create_flashcard_image)
        if pane.is_secondary:
            pane.closeRequested.connect(self.close_split_view)

    # ------------------------------------------------------------------ #
    # Construção da interface                                            #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        self.sidebar = Sidebar()
        self.sidebar.set_sort_order(self.sort_by)
        self.sidebar.set_pinned(self.pinned)
        self.sidebar.noteActivated.connect(self.open_note)
        self.sidebar.openToSideRequested.connect(self.open_note_to_side)
        self.sidebar.newNoteRequested.connect(self.new_note)
        self.sidebar.newDrawingRequested.connect(self.new_drawing)
        self.sidebar.newFolderRequested.connect(self.new_subfolder)
        self.sidebar.renameRequested.connect(self.rename_note)
        self.sidebar.renameFinished.connect(self._after_rename_editing)
        self.sidebar.deleteRequested.connect(self.delete_note)
        self.sidebar.newInfiniteDrawingRequested.connect(self.new_infinite_drawing)
        self.sidebar.moveRequested.connect(self.move_item)
        self.sidebar.pinToggleRequested.connect(self.toggle_pin)
        self.sidebar.sortOrderChanged.connect(self._on_sort_order_changed)
        self.sidebar.chooseFolderRequested.connect(self.choose_folder)
        self.sidebar.themeToggleRequested.connect(self.toggle_theme)
        self.sidebar.settingsRequested.connect(self.open_settings)
        self.sidebar.cleanAssetsRequested.connect(self.clean_orphan_assets)
        self.sidebar.exportPdfRequested.connect(self.export_pdf)
        self.sidebar.exportHtmlRequested.connect(self.export_html)

        # Barra superior minimalista (44px): pílula à esquerda, command bar centralizada, ícones flat à direita
        self.toggle_btn = QToolButton()
        self.toggle_btn.setObjectName("TopBarIconBtn")
        self.toggle_btn.setFixedSize(28, 28)
        self.toggle_btn.setIconSize(QSize(16, 16))
        self.toggle_btn.setToolTip(i18n.tr("topbar.left_sidebar_tooltip"))
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.clicked.connect(self.toggle_sidebar)

        # Seletor de navegação global plano em Iosevka com indicador inferior rente à divisória da TopBar
        self.view_tab_bar = QFrame()
        self.view_tab_bar.setObjectName("ViewTabBar")
        self.view_tab_bar.setFixedHeight(43)

        self.today_tab_btn = QPushButton(i18n.tr("nav.today").lower())
        self.today_tab_btn.setObjectName("ViewTabBtn")
        self.today_tab_btn.setCheckable(True)
        self.today_tab_btn.setChecked(False)
        self.today_tab_btn.setFixedHeight(43)
        self.today_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.today_tab_btn.setToolTip(i18n.tr("nav.today_tooltip"))
        self.today_tab_btn.clicked.connect(lambda: self.set_active_tab(TAB_TODAY))

        self.notes_tab_btn = QPushButton(i18n.tr("nav.notes").lower())
        self.notes_tab_btn.setObjectName("ViewTabBtn")
        self.notes_tab_btn.setCheckable(True)
        self.notes_tab_btn.setChecked(True)
        self.notes_tab_btn.setFixedHeight(43)
        self.notes_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.notes_tab_btn.setToolTip(i18n.tr("nav.notes_tooltip"))
        self.notes_tab_btn.clicked.connect(lambda: self.set_active_tab(TAB_NOTES))

        self.calendar_tab_btn = QPushButton(i18n.tr("nav.calendar").lower())
        self.calendar_tab_btn.setObjectName("ViewTabBtn")
        self.calendar_tab_btn.setCheckable(True)
        self.calendar_tab_btn.setFixedHeight(43)
        self.calendar_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calendar_tab_btn.setToolTip(i18n.tr("nav.calendar_tooltip"))
        self.calendar_tab_btn.clicked.connect(lambda: self.set_active_tab(TAB_CALENDAR))

        self.flashcards_tab_btn = QPushButton(i18n.tr("nav.flashcards").lower())
        self.flashcards_tab_btn.setObjectName("ViewTabBtn")
        self.flashcards_tab_btn.setCheckable(True)
        self.flashcards_tab_btn.setFixedHeight(43)
        self.flashcards_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.flashcards_tab_btn.setToolTip(i18n.tr("nav.flashcards_tooltip"))
        self.flashcards_tab_btn.clicked.connect(lambda: self.set_active_tab(TAB_FLASHCARDS))

        tab_bar_layout = QHBoxLayout(self.view_tab_bar)
        tab_bar_layout.setContentsMargins(0, 0, 0, 0)
        tab_bar_layout.setSpacing(6)
        tab_bar_layout.addWidget(self.today_tab_btn)
        tab_bar_layout.addWidget(self.notes_tab_btn)
        tab_bar_layout.addWidget(self.calendar_tab_btn)
        tab_bar_layout.addWidget(self.flashcards_tab_btn)

        # Barra de busca/comando centralizada (clique -> Quick Switcher, ▾ -> docs abertos/recentes)
        self.command_bar = CommandBar()
        self.command_bar.searchRequested.connect(self.open_quick_switcher)
        self.command_bar.docsMenuRequested.connect(self.show_open_docs_menu)

        self.quick_switcher = QuickSwitcherPopup(self)
        self.quick_switcher.documentSelected.connect(self._on_quick_switcher_selected)

        self.title_label = QLabel("")
        self.title_label.setObjectName("TitleLabel")

        self.status_dot = QFrame()
        self.status_dot.setObjectName("StatusDot")
        self.status_dot.setFrameShape(QFrame.Shape.NoFrame)
        self.status_dot.setFixedSize(6, 6)
        self.status_dot.setProperty("state", "saved")
        self.status_dot.hide()

        self.stats_label = QLabel("")
        self.stats_label.setObjectName("StatsLabel")
        self.stats_label.hide()

        self.status_container = QWidget()
        self.status_container.setObjectName("StatusIndicator")
        status_layout = QHBoxLayout(self.status_container)
        status_layout.setContentsMargins(4, 4, 4, 4)
        status_layout.setSpacing(0)
        status_layout.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_container.hide()

        self.toc_btn = QToolButton()
        self.toc_btn.setObjectName("TopBarIconBtn")
        self.toc_btn.setFixedSize(28, 28)
        self.toc_btn.setIconSize(QSize(15, 15))
        self.toc_btn.setToolTip(i18n.tr("topbar.toc_tooltip"))
        self.toc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toc_btn.clicked.connect(self.show_toc_menu)

        self.source_btn = QToolButton()
        self.source_btn.setObjectName("TopBarIconBtn")
        self.source_btn.setFixedSize(28, 28)
        self.source_btn.setIconSize(QSize(15, 15))
        self.source_btn.setCheckable(True)
        self.source_btn.setToolTip(i18n.tr("topbar.source_tooltip"))
        self.source_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.source_btn.clicked.connect(self.toggle_source_mode)

        self.export_btn = QToolButton()
        self.export_btn.setObjectName("TopBarIconBtn")
        self.export_btn.setFixedSize(28, 28)
        self.export_btn.setIconSize(QSize(15, 15))
        self.export_btn.setToolTip(i18n.tr("topbar.export_tooltip"))
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.clicked.connect(self.show_export_menu)

        self.create_card_btn = QToolButton()
        self.create_card_btn.setObjectName("CreateCardTopBtn")
        self.create_card_btn.setFixedSize(28, 28)
        self.create_card_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.create_card_btn.setIconSize(QSize(15, 15))
        self.create_card_btn.setToolTip(i18n.tr("topbar.create_card_tooltip"))
        self.create_card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.create_card_btn.clicked.connect(lambda: self.open_quick_flashcard_modal())

        self.split_btn = QToolButton()
        self.split_btn.setObjectName("SplitViewBtn")
        self.split_btn.setFixedSize(28, 28)
        self.split_btn.setIconSize(QSize(15, 15))
        self.split_btn.setCheckable(True)
        self.split_btn.setToolTip(i18n.tr("topbar.split_closed_tooltip"))
        self.split_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.split_btn.clicked.connect(self.toggle_split_view)

        self.right_toggle_btn = QToolButton()
        self.right_toggle_btn.setObjectName("RightSidebarToggleBtn")
        self.right_toggle_btn.setFixedSize(28, 28)
        self.right_toggle_btn.setProperty("pomodoroAlert", False)
        self.right_toggle_btn.setIconSize(QSize(16, 16))
        self.right_toggle_btn.setToolTip(
            i18n.tr("topbar.right_sidebar_collapse_tooltip", or_sep=i18n.tr("shortcut.or"))
        )
        self.right_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.right_toggle_btn.clicked.connect(self.toggle_right_sidebar)

        # Barra de busca local na nota aberta (Ctrl+F)
        self.find_bar = QFrame()
        self.find_bar.setObjectName("FindBar")
        self.find_bar.hide()

        self.find_input = QLineEdit()
        self.find_input.setObjectName("FindInput")
        self.find_input.setPlaceholderText(i18n.tr("topbar.find_placeholder"))
        self.find_input.setFixedWidth(160)
        self.find_input.textChanged.connect(
            lambda text: self._active_editor().find_in_page(text, False)
        )
        self.find_input.installEventFilter(self)

        self.find_prev_btn = QToolButton()
        self.find_prev_btn.setIconSize(QSize(14, 14))
        self.find_prev_btn.setToolTip(i18n.tr("topbar.find_prev_tooltip"))
        self.find_prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.find_prev_btn.clicked.connect(lambda: self._find_step(backward=True))

        self.find_next_btn = QToolButton()
        self.find_next_btn.setIconSize(QSize(14, 14))
        self.find_next_btn.setToolTip(i18n.tr("topbar.find_next_tooltip"))
        self.find_next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.find_next_btn.clicked.connect(lambda: self._find_step(backward=False))

        self.find_close_btn = QToolButton()
        self.find_close_btn.setIconSize(QSize(14, 14))
        self.find_close_btn.setToolTip(i18n.tr("topbar.find_close_tooltip"))
        self.find_close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.find_close_btn.clicked.connect(self.close_find_bar)

        find_layout = QHBoxLayout(self.find_bar)
        find_layout.setContentsMargins(6, 2, 4, 2)
        find_layout.setSpacing(2)
        find_layout.addWidget(self.find_input)
        find_layout.addWidget(self.find_prev_btn)
        find_layout.addWidget(self.find_next_btn)
        find_layout.addWidget(self.find_close_btn)

        # Controles exclusivos da aba de Notas na barra superior (todos ícones flat)
        self.title_label.hide()
        self.backlinks_count_btn = QPushButton("")
        self.backlinks_count_btn.setObjectName("BacklinksCountBtn")
        self.backlinks_count_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backlinks_count_btn.setToolTip(i18n.tr("connections.footer_tooltip"))
        self.backlinks_count_btn.clicked.connect(self.toggle_backlinks_panel)
        self.backlinks_count_btn.hide()

        self.editor_topbar_tools = QWidget()
        editor_tools_layout = QHBoxLayout(self.editor_topbar_tools)
        editor_tools_layout.setContentsMargins(0, 0, 0, 0)
        editor_tools_layout.setSpacing(2)
        editor_tools_layout.addWidget(self.backlinks_count_btn)
        editor_tools_layout.addWidget(self.status_container)
        editor_tools_layout.addWidget(self.create_card_btn)
        editor_tools_layout.addWidget(self.toc_btn)
        editor_tools_layout.addWidget(self.source_btn)
        editor_tools_layout.addWidget(self.export_btn)
        editor_tools_layout.addWidget(self.split_btn)
        editor_tools_layout.addWidget(self.find_bar)

        # Mantidos ocultos por padrão (gerenciador interno de abas continua ativo via menu ▾ / Ctrl+Tab)
        self.topbar_tabs_divider = QFrame()
        self.topbar_tabs_divider.setObjectName("TopBarDivider")
        self.topbar_tabs_divider.setFixedSize(17, 20)
        self.topbar_tabs_divider.hide()

        self.inline_tab_host = QWidget()
        self.inline_tab_host.setObjectName("InlineTabHost")
        self.inline_tab_host.setMinimumWidth(0)
        self.inline_tab_host.setFixedHeight(34)
        self._inline_tab_layout = QHBoxLayout(self.inline_tab_host)
        self._inline_tab_layout.setContentsMargins(0, 0, 0, 0)
        self._inline_tab_layout.setSpacing(0)
        self.inline_tab_host.hide()

        self.topbar_spacer = QWidget()
        self.topbar_spacer.hide()

        # Containers esquerdo e direito balanceados para centralização geométrica da CommandBar
        self.topbar_left_slot = QWidget()
        self.topbar_left_slot.setFixedHeight(43)
        self.topbar_left_slot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.topbar_left_content = QWidget(self.topbar_left_slot)
        self.topbar_left_content.setFixedHeight(43)
        left_content_layout = QHBoxLayout(self.topbar_left_content)
        left_content_layout.setContentsMargins(0, 0, 0, 0)
        left_content_layout.setSpacing(4)
        left_content_layout.addWidget(self.toggle_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        left_content_layout.addWidget(self.view_tab_bar, 0, Qt.AlignmentFlag.AlignBottom)

        left_slot_layout = QHBoxLayout(self.topbar_left_slot)
        left_slot_layout.setContentsMargins(0, 0, 0, 0)
        left_slot_layout.setSpacing(0)
        left_slot_layout.addWidget(self.topbar_left_content, 0, Qt.AlignmentFlag.AlignBottom)
        left_slot_layout.addStretch(1)

        self.topbar_right_slot = QWidget()
        self.topbar_right_slot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.topbar_right_content = QWidget(self.topbar_right_slot)
        right_content_layout = QHBoxLayout(self.topbar_right_content)
        right_content_layout.setContentsMargins(0, 0, 0, 0)
        right_content_layout.setSpacing(2)
        right_content_layout.addWidget(self.editor_topbar_tools)
        right_content_layout.addWidget(self.right_toggle_btn)

        right_slot_layout = QHBoxLayout(self.topbar_right_slot)
        right_slot_layout.setContentsMargins(0, 0, 0, 0)
        right_slot_layout.setSpacing(0)
        right_slot_layout.addStretch(1)
        right_slot_layout.addWidget(self.topbar_right_content, 0, Qt.AlignmentFlag.AlignVCenter)

        self.topbar = QFrame()
        self.topbar.setObjectName("TopBar")
        self.topbar.setFixedHeight(44)
        top_layout = QHBoxLayout(self.topbar)
        top_layout.setContentsMargins(6, 0, 6, 0)
        top_layout.setSpacing(4)
        top_layout.addWidget(self.topbar_left_slot, 1)
        top_layout.addWidget(self.command_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        top_layout.addWidget(self.topbar_right_slot, 1)

        # Área principal de documentos com suporte a Tela Dividida (QSplitter horizontal)
        self.left_pane = DocumentPane(
            "left",
            is_secondary=False,
            editor_factory=self._editor_cls,
            drawing_factory=lambda: self._create_drawing_view(is_secondary=False),
            eager_init=True,
        )
        self.right_pane = DocumentPane(
            "right",
            is_secondary=True,
            editor_factory=self._editor_cls,
            drawing_factory=lambda: self._create_drawing_view(is_secondary=True),
            eager_init=False,
        )
        self.right_pane.hide()
        self.active_pane: DocumentPane = self.left_pane
        self._connect_pane(self.left_pane)
        self._connect_pane(self.right_pane)
        self._sync_document_tab_bar_host()

        # Referências diretas ao painel primário (compatibilidade)
        self.editor = self.left_pane.editor
        self.drawing_view = self.left_pane.drawing_view

        self.workspace_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.workspace_splitter.setObjectName("WorkspaceSplitter")
        self.workspace_splitter.setMinimumWidth(0)
        self.workspace_splitter.setHandleWidth(1)
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.addWidget(self.left_pane)
        self.workspace_splitter.addWidget(self.right_pane)
        self.workspace_splitter.setStretchFactor(0, 1)
        self.workspace_splitter.setStretchFactor(1, 1)

        self.flashcards_view = FlashcardsWidget()
        self.flashcards_view.studyFinished.connect(self._on_flashcards_study_finished)
        self.flashcards_view.cardReviewed.connect(self._on_flashcard_reviewed)
        self.flashcards_view.openSourceRequested.connect(self.open_card_source)

        self.pomodoro_log = PomodoroLogStore()
        self.activity_tracker = ActiveStudyTracker()
        self._last_activity_ping_mono: float = 0.0
        self.calendar_view = CalendarView(
            settings=self.settings,
            task_store=self.task_store,
            flashcard_store=self.flashcards_view.store,
            pomodoro_log=self.pomodoro_log,
            activity_tracker=self.activity_tracker,
        )
        self.calendar_view.studyDeckRequested.connect(self.open_flashcard_deck_study)
        self.calendar_view.startDueReviewRequested.connect(self.open_flashcards_due_review)
        self.calendar_view.dailyNoteRequested.connect(self.open_daily_note)

        self.central_stack = QStackedWidget()
        self.central_stack.installEventFilter(self)
        self.central_stack.setMinimumWidth(0)
        self.central_stack.addWidget(self.workspace_splitter)
        self.central_stack.addWidget(self.calendar_view)
        self.central_stack.addWidget(self.flashcards_view)

        self.right_sidebar = RightSidebar(settings=self.settings, task_store=self.task_store)
        self.right_sidebar.openDateInCalendarRequested.connect(self.open_calendar_date)
        self.right_sidebar.pomodoroPhaseFinished.connect(self._on_pomodoro_phase_finished)
        self.right_sidebar.pomodoroTick.connect(self._on_pomodoro_tick)

        self.today_view = TodayView(
            profile_store=self.profile_store,
            task_store=self.task_store,
            flashcard_store=self.flashcards_view.store,
            pomodoro_log=self.pomodoro_log,
            activity_tracker=self.activity_tracker,
            focus_minutes_provider=lambda: self.right_sidebar.pomodoro_duration_minutes(MODE_FOCUS),
        )
        self.today_view.startDeckReviewRequested.connect(self.open_flashcard_deck_study)
        self.today_view.startUnifiedReviewRequested.connect(self.open_flashcards_due_review)
        self.today_view.openFlashcardsRequested.connect(
            lambda: self.set_active_tab(TAB_FLASHCARDS)
        )
        self.today_view.openDailyNoteRequested.connect(self.open_daily_note)
        self.today_view.openProfileSettingsRequested.connect(
            lambda: self.open_settings(tab=SETTINGS_TAB_PROFILE)
        )
        self.today_view.openPomodoroRequested.connect(self._open_pomodoro_from_today)
        self.today_view.dailyNoteFileChanged.connect(self._on_daily_note_file_changed_from_today)
        # Mantido no índice 3 para preservar compatibilidade com testes que validam índices 0/1/2
        self.central_stack.addWidget(self.today_view)
        bp = self.right_sidebar.backlinks_panel
        bp.nodeOpenRequested.connect(lambda nid: self._on_graph_node_open(self.active_pane, nid))
        bp.nodeOpenToSideRequested.connect(
            lambda nid: self._on_graph_node_open_to_side(self.active_pane, nid)
        )
        bp.ghostCreateRequested.connect(
            lambda nid, title: self._on_graph_ghost_create(self.active_pane, nid, title)
        )
        bp.tagClicked.connect(lambda tag: self._on_tag_clicked(self.active_pane, tag))
        bp.openGraphTabRequested.connect(lambda: self.open_graph(mode=MODE_LOCAL, to_side=False))
        bp.openGraphSideRequested.connect(lambda: self.open_graph(mode=MODE_LOCAL, to_side=True))
        self._pomodoro_alert_timer = QTimer(self)
        self._pomodoro_alert_timer.setSingleShot(True)
        self._pomodoro_alert_timer.setInterval(12000)
        self._pomodoro_alert_timer.timeout.connect(self._clear_pomodoro_alert)

        center = QWidget()
        center.setObjectName("Central")
        center.setMinimumWidth(0)
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)
        center_layout.addWidget(self.topbar)
        center_layout.addWidget(self.central_stack, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(True)
        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(center)
        self.splitter.addWidget(self.right_sidebar)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setCollapsible(1, False)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)

        self.setCentralWidget(self.splitter)
        self._modal_overlay = FlashcardModalOverlay(self, store=self.flashcards_view.store)
        self._settings_overlay = SettingsOverlay(self, language=self.language)
        self._settings_overlay.themeSelected.connect(self.set_theme)
        self._settings_overlay.languageSelected.connect(self.set_language)
        self._settings_overlay.penCursorSelected.connect(self._set_pen_cursor_style)
        self._settings_overlay.defaultPaperColorSelected.connect(self._set_default_paper_color)
        self._settings_overlay.minimapVisibilityToggled.connect(self._set_minimap_visible)
        self._settings_overlay.pomodoroSoundToggled.connect(
            self.right_sidebar.set_pomodoro_sound_enabled
        )
        self._settings_overlay.pomodoroSoundTestRequested.connect(
            self.right_sidebar.play_pomodoro_chime
        )
        self._settings_overlay.profileChanged.connect(self._on_profile_settings_changed)

        self._onboarding_overlay = OnboardingOverlay(
            self,
            theme_name=self.theme_name,
            language=self.language,
        )
        self._onboarding_overlay.completed.connect(self._on_onboarding_completed)
        self._onboarding_overlay.skipped.connect(self._on_onboarding_skipped)

    def _build_shortcuts(self) -> None:
        def sc(keys, slot):
            for key in keys if isinstance(keys, (list, tuple)) else [keys]:
                s = QShortcut(QKeySequence(key), self)
                s.setContext(Qt.ShortcutContext.WindowShortcut)
                s.activated.connect(slot)

        sc(QKeySequence.StandardKey.New, self.new_note)
        sc("Ctrl+Shift+N", self.new_subfolder)
        sc("Ctrl+Shift+D", self.new_drawing)
        sc(QKeySequence.StandardKey.Open, self.choose_folder)
        sc(QKeySequence.StandardKey.Save, self.save_now)
        sc(QKeySequence.StandardKey.Find, self.open_find_bar)
        sc("Ctrl+Shift+F", self._on_create_flashcard_shortcut)
        sc("Ctrl+P", self.focus_sidebar_search)
        sc("Ctrl+Shift+P", self.open_command_palette)
        sc("Ctrl+1", lambda: self.set_active_tab(TAB_NOTES))
        sc("Ctrl+2", lambda: self.set_active_tab(TAB_CALENDAR))
        sc("Ctrl+3", lambda: self.set_active_tab(TAB_FLASHCARDS))
        sc("Ctrl+4", lambda: self.set_active_tab(TAB_TODAY))
        sc("Ctrl+Shift+C", self.toggle_calendar_tab)
        sc("Ctrl+\\", self.toggle_split_view)
        sc("Ctrl+W", self._on_close_tab_shortcut)
        sc("Ctrl+Tab", lambda: self.cycle_active_pane_tab(+1))
        sc(["Ctrl+Shift+Tab", "Ctrl+Backtab"], lambda: self.cycle_active_pane_tab(-1))
        sc("Ctrl+Shift+B", self.toggle_sidebar)
        sc(["Ctrl+Shift+\\", "Ctrl+Alt+B"], self.toggle_right_sidebar)
        sc("Ctrl+Shift+T", self.focus_right_task_input)
        sc("Ctrl+Shift+L", self.toggle_theme)
        sc("Ctrl+,", self.open_settings)
        sc("Ctrl+/", self.toggle_source_mode)
        sc("Ctrl+Shift+O", self.show_toc_menu)
        sc("Ctrl+Shift+E", self.export_pdf)
        sc(["Ctrl+=", "Ctrl++"], lambda: self._zoom(+0.1))
        sc("Ctrl+-", lambda: self._zoom(-0.1))
        sc("Ctrl+0", lambda: self._zoom(None))
        sc("F11", self.toggle_focus_mode)

    # ------------------------------------------------------------------ #
    # Inicialização                                                      #
    # ------------------------------------------------------------------ #

    def start(self) -> None:
        """Chamado após a janela aparecer: carrega a pasta salva ou pergunta."""
        saved = self.settings.value("folder", "", str)
        folder = Path(saved).expanduser().resolve() if saved else None
        if folder is None or not folder.is_dir():
            folder = self._ask_folder(first_run=True) or DEFAULT_FOLDER
        self.set_folder(folder)
        if self.profile_store.profile.start_on_today:
            self.set_active_tab(TAB_TODAY)

    def _restore_geometry(self) -> None:
        geometry = self.settings.value("geometry")
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        else:
            self.resize(1280, 760)
        visible = self.settings.value("sidebarVisible", True, bool)
        if self.settings.contains("ui/right_sidebar_collapsed"):
            right_visible = not bool(
                self.settings.value("ui/right_sidebar_collapsed", False, bool)
            )
        else:
            right_visible = bool(self.settings.value("rightSidebarVisible", True, bool))
        self.sidebar.setVisible(visible)
        self.right_sidebar.setVisible(right_visible)
        left_w = self._sidebar_width if visible else 0
        right_w = self._right_sidebar_width if right_visible else 0
        center_w = max(400, self.width() - left_w - right_w)
        self.splitter.setSizes([left_w, center_w, right_w])
        self._update_toggle_icon()
        self._update_right_sidebar_toggle_tooltip(right_visible)
        zoom = float(self.settings.value("zoom", 1.0))
        self.left_pane.set_zoom_factor(zoom)
        self.right_pane.set_zoom_factor(zoom)

    def _load_pinned(self) -> set[Path]:
        raw = self.settings.value("pinnedNotes", [], list)
        if not isinstance(raw, list):
            return set()
        return {Path(p).expanduser().resolve() for p in raw if isinstance(p, str) and p}

    def _save_pinned(self) -> None:
        self.settings.setValue("pinnedNotes", sorted(str(p) for p in self.pinned))

    # ------------------------------------------------------------------ #
    # Alternância entre abas (Notas / Calendário / Flashcards)           #
    # ------------------------------------------------------------------ #

    @property
    def active_tab(self) -> str:
        return self._active_tab

    def set_active_tab(self, tab: str) -> None:
        if tab not in (TAB_TODAY, TAB_NOTES, TAB_CALENDAR, TAB_FLASHCARDS):
            return
        if tab != TAB_NOTES and self._active_tab == TAB_NOTES:
            self.save_now()
        if tab != TAB_TODAY and self._active_tab == TAB_TODAY:
            self.today_view.flush_scratchpad()
        self._active_tab = tab
        is_today = tab == TAB_TODAY
        is_notes = tab == TAB_NOTES
        is_calendar = tab == TAB_CALENDAR
        is_flashcards = tab == TAB_FLASHCARDS

        for btn, checked in (
            (self.today_tab_btn, is_today),
            (self.notes_tab_btn, is_notes),
            (self.calendar_tab_btn, is_calendar),
            (self.flashcards_tab_btn, is_flashcards),
        ):
            btn.blockSignals(True)
            btn.setChecked(checked)
            btn.blockSignals(False)

        if is_today:
            self.today_view.refresh()
            self.central_stack.setCurrentWidget(self.today_view)
        elif is_notes:
            self.central_stack.setCurrentWidget(self._notes_surface())
        elif is_calendar:
            self.calendar_view.refresh_flashcard_reviews()
            self.central_stack.setCurrentWidget(self.calendar_view)
        else:
            self.flashcards_view.refresh()
            self.central_stack.setCurrentWidget(self.flashcards_view)
            if self.flashcards_view.is_studying:
                self.flashcards_view.setFocus()

        self.editor_topbar_tools.setVisible(is_notes)
        self._sync_document_tab_bar_host()
        self._update_surface_controls()
        self._update_toggle_icon()
        self._balance_topbar()

    def _balance_topbar(self) -> None:
        """Centraliza geometricamente a CommandBar em janelas largas e encolhe suavemente nas estreitas."""
        if not hasattr(self, "topbar_left_slot") or not hasattr(self, "topbar_right_slot"):
            return
        if not self.topbar.isVisible():
            return
        if self.view_tab_bar.layout() is not None:
            self.view_tab_bar.layout().activate()
        if self.topbar_left_content.layout() is not None:
            self.topbar_left_content.layout().activate()
        left_w = self.topbar_left_content.sizeHint().width()
        right_w = self.topbar_right_content.sizeHint().width()
        total_w = self.topbar.width()
        if total_w <= 0:
            total_w = self.width()
        top_layout = self.topbar.layout()
        if top_layout is not None:
            margins = top_layout.contentsMargins()
            overhead = margins.left() + margins.right() + (2 * max(0, top_layout.spacing()))
        else:
            overhead = 20
        side_w = max(left_w, right_w)
        avail_center = total_w - (2 * side_w) - overhead
        self.command_bar.setMaximumWidth(480)
        if avail_center >= 300:
            self.topbar_left_slot.setMinimumWidth(side_w)
            self.topbar_right_slot.setMinimumWidth(side_w)
            self.command_bar.setMinimumWidth(min(480, max(300, avail_center)))
        elif avail_center >= 180:
            self.topbar_left_slot.setMinimumWidth(side_w)
            self.topbar_right_slot.setMinimumWidth(side_w)
            self.command_bar.setMinimumWidth(avail_center)
        else:
            self.topbar_left_slot.setMinimumWidth(left_w)
            self.topbar_right_slot.setMinimumWidth(right_w)
            narrow_w = max(168, min(480, total_w - left_w - right_w - overhead))
            self.command_bar.setMinimumWidth(narrow_w)

    def _sync_document_tab_bar_host(self) -> None:
        """Oculta a fileira de abas na TopBar por padrão, preservando o modelo interno e os headers do Split View."""
        if self.is_split_open:
            if self.left_pane.tab_bar.parent() is self.inline_tab_host:
                self._inline_tab_layout.removeWidget(self.left_pane.tab_bar)
            self.topbar_tabs_divider.hide()
            self.inline_tab_host.hide()
            self.left_pane.attach_tab_bar_to_header()
            self.right_pane.attach_tab_bar_to_header()
            return

        # Em painel único, mantém left_pane.tab_bar hospedada internamente (oculta) para Ctrl+Tab e menu ▾
        self.left_pane.detach_tab_bar_from_header()
        if self.left_pane.tab_bar.parent() is not self.inline_tab_host:
            self.left_pane.tab_bar.setParent(self.inline_tab_host)
            self._inline_tab_layout.addWidget(self.left_pane.tab_bar, 1)
        self.left_pane.tab_bar.set_inline_mode(True)
        self.left_pane.tab_bar.hide()
        self.topbar_tabs_divider.hide()
        self.inline_tab_host.hide()

    def _current_is_drawing(self, pane: DocumentPane | None = None) -> bool:
        target = pane if pane is not None else self.active_pane
        return target.is_drawing()

    def _notes_surface(self) -> QWidget:
        """Widget da aba Notas: container QSplitter com os painéis de documento."""
        return self.workspace_splitter

    def _update_surface_controls(self) -> None:
        """Ferramentas do editor Markdown (sumário, código, busca) não se aplicam a desenhos/PDFs."""
        is_draw = self._current_is_drawing()
        self.toc_btn.setVisible(not is_draw)
        self.source_btn.setVisible(not is_draw)
        self.export_btn.setVisible(True)
        self.split_btn.setVisible(True)
        self.create_card_btn.setVisible(self.active_pane.current is not None)
        if is_draw:
            self.find_bar.hide()
        self._balance_topbar()

    def _show_notes_surface(self, pane: DocumentPane | None = None) -> None:
        target = pane if pane is not None else self.active_pane
        target.show_surface()
        if target is self.active_pane:
            self._update_surface_controls()
        if self._active_tab == TAB_NOTES:
            self.central_stack.setCurrentWidget(self._notes_surface())

    def toggle_calendar_tab(self) -> None:
        target = TAB_NOTES if self._active_tab == TAB_CALENDAR else TAB_CALENDAR
        self.set_active_tab(target)

    def open_calendar_date(self, iso_date: str) -> None:
        self.calendar_view.select_date(iso_date)
        self.set_active_tab(TAB_CALENDAR)

    def open_daily_note(self, iso_date: str) -> Path | None:
        """Abre (ou cria com template) a nota diária `Daily/YYYY-MM-DD.md` no editor Markdown."""
        if not self.folder:
            return None
        try:
            expected_path = storage.daily_note_path(self.folder, iso_date)
            existed = expected_path.is_file()
            path = storage.ensure_daily_note(self.folder, iso_date)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(
                self, __app_name__, i18n.tr("dialog.err.open_daily", error=exc)
            )
            return None
        if not existed:
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                path,
            )
            self.calendar_view.refresh_daily_notes()
        self.open_note(path, focus=True)
        self.today_view.refresh()
        return path

    def open_flashcard_deck_study(self, deck_id: int) -> None:
        self.set_active_tab(TAB_FLASHCARDS)
        self.flashcards_view.start_study(deck_id)

    def open_flashcards_due_review(self) -> None:
        """Abre a aba Flashcards e inicia imediatamente a revisão dos cards pendentes."""
        self.set_active_tab(TAB_FLASHCARDS)
        self.flashcards_view.start_unified_study()

    def _on_flashcards_study_finished(self, _deck_id: int) -> None:
        self.calendar_view.refresh_flashcard_reviews()
        self.today_view.refresh()

    def _on_flashcard_reviewed(self, _card_id: int) -> None:
        self._record_study_activity(force=True)
        self.calendar_view.refresh_flashcard_reviews()
        self.today_view.refresh()

    def open_today_scratchpad(self) -> None:
        self.set_active_tab(TAB_TODAY)
        self.today_view.focus_scratchpad()

    def _open_pomodoro_from_today(self) -> None:
        if not self._right_sidebar_visible():
            self.toggle_right_sidebar()
        if self.right_sidebar.is_pomodoro_collapsed():
            self.right_sidebar.set_pomodoro_collapsed(False)

    def _on_daily_note_file_changed_from_today(self, path: Path) -> None:
        resolved = path.resolve()
        for pane in self._open_panes():
            if pane.current is not None and pane.current.resolve() == resolved and not pane.is_drawing():
                try:
                    fresh = storage.read_note(resolved)
                except OSError:
                    continue
                pane.last_disk_text = fresh
                _load_editor_document(pane.editor, resolved, fresh, focus=False, preserve_scroll=True)

    def _on_profile_settings_changed(self, payload: dict) -> None:
        self.profile_store.update_profile(
            display_name=str(payload.get("display_name") or ""),
            milestone_title=str(payload.get("milestone_title") or ""),
            milestone_detail=str(payload.get("milestone_detail") or ""),
            milestone_date=str(payload.get("milestone_date") or ""),
            daily_pomodoro_goal=int(payload.get("daily_pomodoro_goal") or 4),
            start_on_today=bool(payload.get("start_on_today", False)),
        )

    def open_onboarding(self) -> None:
        self._onboarding_overlay.open_onboarding(
            self.profile_store.profile,
            language=self.language,
        )

    def maybe_show_onboarding(self, *, interactive: bool = False) -> bool:
        """Exibe onboarding apenas em boot interativo limpo quando ainda não concluído."""
        if not interactive:
            return False
        if self.profile_store.profile.onboarding_completed:
            return False
        # Instalação pré-existente sem profile.json: marca concluído silenciosamente sem interromper
        if not self.profile_store.path.is_file() and bool(
            str(self.settings.value("folder", "", str) or "").strip()
        ):
            self.profile_store.update_profile(onboarding_completed=True)
            return False
        self.open_onboarding()
        return True

    def _on_onboarding_completed(self, payload: dict) -> None:
        self.profile_store.update_profile(
            display_name=str(payload.get("display_name") or ""),
            milestone_title=str(payload.get("milestone_title") or ""),
            milestone_date=str(payload.get("milestone_date") or ""),
            daily_pomodoro_goal=int(payload.get("daily_pomodoro_goal") or 4),
            onboarding_completed=True,
        )
        self.set_active_tab(TAB_TODAY)

    def _on_onboarding_skipped(self) -> None:
        self.profile_store.update_profile(onboarding_completed=True)

    def _current_study_subject(self) -> str:
        if self._active_tab == TAB_FLASHCARDS:
            deck_id = self.flashcards_view.active_deck_id
            if deck_id is not None:
                deck = self.flashcards_view.store.get_deck(deck_id)
                if deck is not None and deck.name.strip():
                    return deck.name.strip()
            return "Flashcards"
        current_path = self.active_pane.current
        if current_path is not None and self.folder is not None:
            try:
                rel = current_path.resolve().relative_to(self.folder.resolve())
                if len(rel.parts) >= 2:
                    return rel.parts[0]
            except (ValueError, OSError):
                pass
        return DEFAULT_TARGET

    def _record_study_activity(self, *, force: bool = False) -> None:
        if self._closing or self.folder is None:
            return
        if self._active_tab == TAB_CALENDAR and not force:
            return
        now_mono = time.monotonic()
        if not force and (now_mono - self._last_activity_ping_mono) < 2.0:
            return
        self._last_activity_ping_mono = now_mono
        self.activity_tracker.record_activity(self._current_study_subject())

    def open_study_statistics(self) -> None:
        self.set_active_tab(TAB_CALENDAR)
        self.calendar_view.show_statistics_mode()

    # ------------------------------------------------------------------ #
    # Ponte direta Notas / PDF -> Flashcards                             #
    # ------------------------------------------------------------------ #

    def _relative_source_path(self, path: Path | None) -> str:
        if path is None or self.folder is None:
            return ""
        try:
            return path.resolve().relative_to(self.folder.resolve()).as_posix()
        except (ValueError, OSError):
            return ""

    @staticmethod
    def _format_source_display(rel_path: str, page_1based: int | None) -> str:
        if not rel_path:
            return ""
        p = Path(rel_path)
        display = str(p.with_suffix("")).replace("\\", "/") if p.suffix else rel_path
        if page_1based is not None and page_1based > 0:
            return f"{display} · p. {page_1based}"
        return display

    def _focused_document_pane(self) -> DocumentPane | None:
        focus = QApplication.focusWidget()
        if focus is None:
            return self.active_pane
        for pane in self._open_panes():
            if focus is pane or pane.isAncestorOf(focus):
                return pane
        return None

    def _on_create_flashcard_shortcut(self) -> None:
        if self._active_tab != TAB_NOTES:
            return
        if self._modal_overlay.is_open or self._settings_overlay.is_open:
            return
        target = self._focused_document_pane()
        if target is None or target.current is None:
            return
        self.open_quick_flashcard_modal(pane=target)

    def _on_pane_create_flashcard(
        self,
        pane: DocumentPane,
        selected_text: str,
        page_1based: int,
    ) -> None:
        self.set_active_pane(pane)
        self.open_quick_flashcard_modal(
            pane=pane,
            selected_text=selected_text if selected_text else None,
            source_page=page_1based if page_1based > 0 else None,
        )

    def _on_pane_create_flashcard_image(
        self,
        pane: DocumentPane,
        selected_image,
        page_1based: int,
    ) -> None:
        self.set_active_pane(pane)
        self.open_quick_flashcard_modal(
            pane=pane,
            selected_text="",
            selected_image=selected_image,
            source_page=page_1based if page_1based > 0 else None,
        )

    def open_quick_flashcard_modal(
        self,
        pane: DocumentPane | None = None,
        *,
        selected_text: str | None = None,
        selected_image=None,
        source_page: int | None = None,
    ) -> None:
        """Abre o modal rápido de criação de flashcard sem sair do documento aberto."""
        if self.folder is None or self.flashcards_view.store.workspace is None:
            return
        target = pane if pane is not None else self.active_pane
        rel_path = self._relative_source_path(target.current)
        resolved_page: int | None = source_page
        if (
            resolved_page is None
            and target.current is not None
            and target.is_drawing()
            and target.is_initialized
        ):
            resolved_page = target.drawing_view.current_page_1based()

        if selected_image is not None:
            self._present_quick_flashcard_modal(
                selected_text=selected_text or "",
                selected_image=selected_image,
                source_path=rel_path,
                source_page=resolved_page,
            )
            return

        if selected_text is not None:
            self._present_quick_flashcard_modal(
                selected_text=selected_text,
                selected_image=None,
                source_path=rel_path,
                source_page=resolved_page,
            )
            return

        if target.is_drawing() and target.is_initialized:
            if target.drawing_view.canvas.has_stroke_selection:
                crop = target.drawing_view.selected_strokes_image(transparent=False)
                if not crop.isNull():
                    sel_page = target.drawing_view.canvas.selection_page_1based()
                    self._present_quick_flashcard_modal(
                        selected_text="",
                        selected_image=crop,
                        source_path=rel_path,
                        source_page=sel_page if sel_page is not None else resolved_page,
                    )
                    return
            extracted = target.drawing_view.selected_text()
            self._present_quick_flashcard_modal(
                selected_text=extracted,
                selected_image=None,
                source_path=rel_path,
                source_page=resolved_page,
            )
            return

        if (
            target.current is not None
            and target.is_initialized
            and hasattr(target.editor, "get_selected_text")
        ):
            target.editor.get_selected_text(
                lambda text: self._present_quick_flashcard_modal(
                    selected_text=text or "",
                    selected_image=None,
                    source_path=rel_path,
                    source_page=resolved_page,
                )
            )
            return

        self._present_quick_flashcard_modal(
            selected_text="",
            selected_image=None,
            source_path=rel_path,
            source_page=resolved_page,
        )

    def _present_quick_flashcard_modal(
        self,
        *,
        selected_text: str,
        selected_image=None,
        source_path: str,
        source_page: int | None,
    ) -> None:
        store = self.flashcards_view.store
        if store.workspace is None:
            return
        decks = store.list_decks()
        suggested_deck = suggest_deck_for_source(decks, source_path) if source_path else None
        suggested_name = suggest_new_deck_name(source_path) if source_path else ""
        source_label = self._format_source_display(source_path, source_page)

        def _create_deck(name: str):
            try:
                deck = store.create_deck(name)
            except FlashcardStoreError as exc:
                return str(exc)
            self.flashcards_view.refresh()
            self.calendar_view.refresh_flashcard_reviews()
            return deck

        from .flashcard_io import split_selection_to_flashcard
        from .pomodoro_log import extract_subject

        initial_front, initial_back = split_selection_to_flashcard(selected_text or "")
        subj = extract_subject(source_path) if source_path else ""
        suggested_tags = subj if subj and subj.casefold() not in ("geral", "general") else ""

        def _on_submit(
            deck_id: int,
            front: str,
            back: str,
            tags: str,
            front_img: str,
            back_img: str,
            linked_path: str,
            linked_page: int | None,
        ) -> str | None:
            try:
                card = store.create_card(
                    deck_id,
                    front,
                    back,
                    tags,
                    front_image=front_img,
                    back_image=back_img,
                    source_path=linked_path,
                    source_page=linked_page,
                )
            except FlashcardStoreError as exc:
                return str(exc)
            self.flashcards_view.refresh()
            self.calendar_view.refresh_flashcard_reviews()
            if hasattr(self.calendar_view, "refresh_study_stats"):
                self.calendar_view.refresh_study_stats()
            deck_title = card.deck_name or "baralho"
            self.statusBar().showMessage(
                i18n.tr("flashcards.card.saved_toast", deck=deck_title), 3500
            )
            return None

        self._modal_overlay.open_quick_card_editor(
            decks,
            selected_deck_id=suggested_deck.id if suggested_deck is not None else None,
            initial_front=initial_front,
            initial_back=initial_back,
            initial_tags=suggested_tags,
            initial_back_image=selected_image,
            source_path=source_path,
            source_page=source_page,
            source_label=source_label,
            suggested_new_deck_name=suggested_name,
            on_create_deck=_create_deck,
            on_submit=_on_submit,
        )

    def open_card_source(self, path: Path, page_1based: int = 0) -> None:
        """Abre na aba Notas o documento de origem vinculado a um flashcard (e a página, se PDF)."""
        if not path.is_file():
            self.statusBar().showMessage("Arquivo de origem não encontrado.", 3500)
            return
        self.set_active_tab(TAB_NOTES)
        target = self.active_pane

        def _after_open() -> None:
            if page_1based > 0 and target.is_drawing():
                target.drawing_view.jump_to_page_now(page_1based)

        self.open_note(path, focus=True, pane=target, on_loaded=_after_open)

    # ------------------------------------------------------------------ #
    # Tela Dividida (Split View) e rastreamento de foco entre painéis    #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _same_file(a: Path | None, b: Path | None) -> bool:
        if a is None or b is None:
            return False
        if is_graph_tab_path(a) or is_graph_tab_path(b):
            return a == b
        try:
            return a.resolve() == b.resolve()
        except OSError:
            return a == b

    def _panes_share_same_file(self) -> bool:
        if not self.is_split_open:
            return False
        return self._same_file(self.left_pane.current, self.right_pane.current)

    def _peer_holds_path(self, pane: DocumentPane, path: Path | None) -> bool:
        if not self.is_split_open or path is None:
            return False
        peer = self._peer_pane(pane)
        return self._same_file(peer.current, path)

    def _reconcile_duplicate_read_only(
        self,
        *,
        newly_loaded_pane: DocumentPane | None = None,
    ) -> None:
        """Mantém apenas um painel editável quando o mesmo arquivo está nos dois lados.

        - O painel original onde o arquivo já estava aberto permanece editável.
        - O painel duplicado entra em modo somente leitura (`read_only = True`).
        - Quando o outro painel fecha ou abre outro arquivo, o painel restante é promovido
          automaticamente de volta para editável (`read_only = False`).
        """
        if not self.is_split_open or not self._panes_share_same_file():
            for pane in self._panes():
                if pane.read_only:
                    self._flush_passive_sync(force_pane=pane)
                    pane.set_read_only(False)
                    self._refresh_pane_status_after_mode_change(pane)
            self._cancel_passive_sync()
            return

        if newly_loaded_pane is not None:
            ro_pane = newly_loaded_pane
            rw_pane = self._peer_pane(newly_loaded_pane)
        elif self.left_pane.read_only and not self.right_pane.read_only:
            ro_pane, rw_pane = self.left_pane, self.right_pane
        else:
            rw_pane, ro_pane = self.left_pane, self.right_pane

        if rw_pane.read_only:
            self._flush_passive_sync(force_pane=rw_pane)
        rw_pane.set_read_only(False)
        ro_pane.set_read_only(True)
        self._refresh_pane_status_after_mode_change(rw_pane)
        self._refresh_pane_status_after_mode_change(ro_pane)

    def _refresh_pane_status_after_mode_change(self, pane: DocumentPane) -> None:
        if pane.current is None:
            return
        if pane.is_drawing() and pane.is_initialized:
            self._on_drawing_meta(
                pane,
                pane.drawing_view.canvas.stroke_count,
                pane.drawing_view.is_dirty,
            )
        elif pane.read_only and pane.stats_text:
            base = pane.stats_text.split(" · ", 1)[0]
            text = f"{base} · {i18n.tr('topbar.status.readonly')}"
            pane.set_header_stats(text, pane.stats_tooltip)
            if pane is self.active_pane:
                self._set_topbar_status(text, pane.stats_tooltip)
        elif not pane.read_only and (
            pane.stats_text.endswith("· Somente leitura")
            or pane.stats_text.endswith("· Read-only")
        ):
            base = pane.stats_text.split(" · ", 1)[0]
            text = f"{base} · {i18n.tr('topbar.status.saved')}"
            pane.set_header_stats(text, pane.stats_tooltip)
            if pane is self.active_pane:
                self._set_topbar_status(text, pane.stats_tooltip)

    def _cancel_passive_sync(self) -> None:
        self._passive_sync_timer.stop()
        self._pending_passive_sync = None

    def _schedule_passive_sync(
        self,
        target_pane: DocumentPane,
        path: Path,
        text: str,
        *,
        is_drawing: bool,
    ) -> None:
        """Agenda atualização passiva (debounced) do painel somente leitura sem roubar foco."""
        if not self.is_split_open or not target_pane.read_only or not target_pane.is_initialized:
            return
        self._pending_passive_sync = (target_pane, path, text, is_drawing)
        self._passive_sync_timer.start()

    def _flush_passive_sync(self, *, force_pane: DocumentPane | None = None) -> None:
        """Aplica imediatamente a atualização passiva pendente no painel somente leitura."""
        pending = self._pending_passive_sync
        if pending is None:
            self._passive_sync_timer.stop()
            return
        target_pane, path, text, is_drawing = pending
        if force_pane is not None and target_pane is not force_pane:
            return
        self._passive_sync_timer.stop()
        self._pending_passive_sync = None

        if not target_pane.is_initialized:
            return
        if force_pane is None and (not self.is_split_open or not target_pane.read_only):
            return

        prev_focus = QApplication.focusWidget()
        if is_drawing:
            if not target_pane.is_drawing():
                return
            peer_path = target_pane.drawing_view.path
            if not self._same_file(peer_path, path):
                return
            if target_pane.drawing_view.last_text != text:
                try:
                    target_pane.drawing_view.reload_from_text(path, text)
                except (OSError, DrawingFormatError):
                    pass
        else:
            if target_pane.is_drawing() or not self._same_file(target_pane.current, path):
                return
            if target_pane.last_disk_text != text:
                target_pane.last_disk_text = text
                target_pane.current_file_sig = _file_stat_sig(path)
                target_pane.editor_dirty = False
                assert target_pane.current is not None
                _load_editor_document(
                    target_pane.editor,
                    target_pane.current,
                    text,
                    focus=False,
                    preserve_scroll=True,
                )
                target_pane.capture_markdown_cache(
                    path=target_pane.current,
                    markdown=text,
                    file_sig=target_pane.current_file_sig,
                )

        # Garante que a atualização passiva nunca roube o foco/cursor do painel editável
        if prev_focus is not None:
            try:
                if QApplication.focusWidget() is not prev_focus and prev_focus.isVisible():
                    prev_focus.setFocus()
            except RuntimeError:
                pass

    def _on_app_focus_changed(self, _old, new_widget) -> None:
        if self._closing or not self.is_split_open or new_widget is None:
            return
        try:
            if new_widget is self.right_pane or self.right_pane.isAncestorOf(new_widget):
                self.set_active_pane(self.right_pane)
            elif new_widget is self.left_pane or self.left_pane.isAncestorOf(new_widget):
                self.set_active_pane(self.left_pane)
        except RuntimeError:
            pass

    def _on_pane_activated(self, pane: DocumentPane) -> None:
        self.set_active_pane(pane)

    def _update_split_button(self) -> None:
        is_open = self.is_split_open
        self.split_btn.blockSignals(True)
        self.split_btn.setChecked(is_open)
        self.split_btn.blockSignals(False)
        self.split_btn.setToolTip(
            i18n.tr("topbar.split_open_tooltip")
            if is_open
            else i18n.tr("topbar.split_closed_tooltip")
        )

    @property
    def is_focus_mode(self) -> bool:
        return self._focus_mode

    def set_focus_mode(self, enabled: bool) -> None:
        """Ativa/desativa o Modo Foco ocultando apenas a faixa superior da janela."""
        target = bool(enabled)
        if target == self._focus_mode:
            return
        if target:
            self._pre_focus_topbar_visible = not self.topbar.isHidden()
            self._focus_mode = True
            self.topbar.hide()
        else:
            self._focus_mode = False
            self.topbar.setVisible(self._pre_focus_topbar_visible)
        self._sync_focus_mode_buttons()

    def toggle_focus_mode(self) -> None:
        self.set_focus_mode(not self._focus_mode)

    def _sync_focus_mode_buttons(self) -> None:
        for pane in self._panes():
            if pane.is_initialized:
                pane.drawing_view.set_focus_mode_active(self._focus_mode)

    def _set_topbar_status(self, text: str, tooltip: str = "") -> None:
        full_tip = f"{text}\n{tooltip}" if (text and tooltip and tooltip != text) else (text or tooltip)
        self.stats_label.setText(text)
        self.stats_label.setToolTip(full_tip)
        self.stats_label.hide()
        self.status_dot.setToolTip(full_tip)
        self.status_container.setToolTip(full_tip)
        if not text:
            self.status_dot.hide()
            self.status_container.hide()
            return
        lower = text.lower()
        if "somente leitura" in lower or "read-only" in lower:
            state = "readonly"
        elif "salvando" in lower or "editando" in lower or "saving" in lower:
            state = "saving"
        else:
            state = "saved"
        if self.status_dot.property("state") != state:
            self.status_dot.setProperty("state", state)
            style = self.status_dot.style()
            if style is not None:
                style.unpolish(self.status_dot)
                style.polish(self.status_dot)
        self.status_dot.show()
        self.status_container.show()

    def _sync_topbar_from_active_pane(self) -> None:
        pane = self.active_pane
        title = self._format_title(pane.current) if pane.current else ""
        self.title_label.setText(title)
        self.command_bar.set_document_title(title)
        self._set_topbar_status(pane.stats_text, pane.stats_tooltip)
        self.source_btn.blockSignals(True)
        self.source_btn.setChecked(pane.source_mode and not pane.is_drawing())
        self.source_btn.blockSignals(False)
        self._update_surface_controls()

    def set_active_pane(self, pane: DocumentPane, *, sync_sidebar: bool = True) -> None:
        if pane is self.right_pane and not self.is_split_open:
            return
        if pane is self.active_pane:
            self.left_pane.set_active(pane is self.left_pane)
            self.right_pane.set_active(pane is self.right_pane)
            return

        self.active_pane = pane
        self.left_pane.set_active(pane is self.left_pane)
        self.right_pane.set_active(pane is self.right_pane)
        self._sync_topbar_from_active_pane()
        if sync_sidebar:
            self.sidebar.select(pane.current if not is_graph_tab_path(pane.current) else None)
        self._sync_connected_knowledge()

    def _apply_equal_split_sizes(self) -> None:
        total = max(self.workspace_splitter.width(), self.central_stack.width(), 2)
        half = total // 2
        self.workspace_splitter.setSizes([half, max(1, total - half)])

    def open_split_view(self, path: Path | None = None, *, focus_right: bool = True) -> None:
        """Exibe o painel direito (50% / 50%) abrindo `path` ou duplicando a nota atual."""
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        was_open = self.is_split_open
        self.right_pane.ensure_initialized()
        if self.folder is not None:
            self.right_pane.set_workspace(self.folder)

        if not was_open:
            self.right_pane.show()
            self.left_pane.set_split_open(True)
            self.right_pane.set_split_open(True)
            self._sync_document_tab_bar_host()
            self._apply_equal_split_sizes()
            self._update_split_button()

        target_path = path
        if target_path is None and (not was_open or self.right_pane.current is None):
            target_path = self.left_pane.current

        if focus_right:
            self.set_active_pane(self.right_pane, sync_sidebar=(target_path is None))

        if target_path is not None:
            self.open_note(target_path, focus=focus_right, pane=self.right_pane)
        elif not was_open:
            self._show_empty(pane=self.right_pane)

    def open_note_to_side(self, path: Path, focus: bool = True) -> None:
        """Abre um arquivo diretamente no painel direito (ação 'Abrir ao lado')."""
        if path.is_dir():
            return
        self.open_split_view(path=path, focus_right=focus)

    def close_split_view(self) -> None:
        """Salva pendências do painel direito, oculta-o e restaura o painel esquerdo para 100%."""
        if not self.is_split_open or self._closing_split:
            return
        self._closing_split = True

        def _finish_close() -> None:
            self._closing_split = False
            # Se o painel direito era editável e o esquerdo era somente leitura, garante sincronização final
            if self.left_pane.read_only:
                self._flush_passive_sync(force_pane=self.left_pane)
            self._cancel_passive_sync()

            if self.right_pane.is_initialized:
                self.right_pane.set_read_only(False)
                self.right_pane.drawing_view.clear_document()
                if hasattr(self.right_pane.editor, "show_empty"):
                    self.right_pane.editor.show_empty(None)
            else:
                self.right_pane.set_read_only(False)
            self.right_pane.current = None
            self.right_pane.tab_bar.clear()
            self.right_pane.invalidate_tab_cache()
            self.right_pane.last_disk_text = ""
            self.right_pane.current_file_sig = None
            self.right_pane.editor_dirty = False
            self.right_pane.source_mode = False
            self.right_pane.headings = []
            self.right_pane.set_header_title("")
            self.right_pane.set_header_stats("")
            self.right_pane.hide()

            # Promove o painel esquerdo de volta para editável caso estivesse em somente leitura
            if self.left_pane.read_only:
                self.left_pane.set_read_only(False)
                self._refresh_pane_status_after_mode_change(self.left_pane)

            self.left_pane.set_split_open(False)
            self.right_pane.set_split_open(False)
            self._sync_document_tab_bar_host()
            self.active_pane = self.left_pane
            self.left_pane.set_active(True)
            self.right_pane.set_active(False)

            total = max(self.workspace_splitter.width(), self.central_stack.width(), 1)
            self.workspace_splitter.setSizes([total, 0])
            self._update_split_button()
            self._sync_topbar_from_active_pane()
            self.sidebar.select(self.left_pane.current)
            self._sync_watcher()
            self._save_workspace_tabs()
            self._focus_active_surface()

        self._flush_pane_then(self.right_pane, _finish_close)

    def toggle_split_view(self) -> None:
        """Alterna abertura e fechamento da Tela Dividida (Ctrl+\\)."""
        if self.is_split_open:
            self.close_split_view()
        else:
            self.open_split_view()

    # ------------------------------------------------------------------ #
    # Barra de Abas por Painel e persistência de sessão                  #
    # ------------------------------------------------------------------ #

    def _on_pane_tab_selected(self, pane: DocumentPane, path: Path) -> None:
        self.set_active_pane(pane, sync_sidebar=False)
        self.open_note(path, focus=True, pane=pane)

    def _on_pane_tab_close_requested(self, pane: DocumentPane, path: Path) -> None:
        self.close_tab(pane, path)

    def close_tab(self, pane: DocumentPane, path: Path) -> None:
        """Fecha a aba `path` em `pane`, salvando alterações pendentes e ativando a vizinha."""
        if pane.tab_bar.index_of(path) < 0:
            return

        if not self._same_file(pane.current, path):
            pane.tab_bar.remove_tab(path)
            pane.invalidate_tab_cache(path)
            self._save_workspace_tabs()
            return

        pane.open_request += 1
        request = pane.open_request

        def _do_close() -> None:
            if request != pane.open_request:
                return
            next_path = pane.tab_bar.remove_tab(path)
            while next_path is not None and not is_graph_tab_path(next_path) and not next_path.is_file():
                pane.invalidate_tab_cache(next_path)
                next_path = pane.tab_bar.remove_tab(next_path)
            if pane.is_initialized and pane.is_drawing():
                pane.drawing_view.clear_document()
            pane.invalidate_tab_cache(path)
            if next_path is not None:
                self._load(next_path, focus=(pane is self.active_pane), pane=pane)
            else:
                self._show_empty(pane=pane)
            self._save_workspace_tabs()

        self._flush_pane_then(pane, _do_close)

    def close_active_tab(self, pane: DocumentPane | None = None) -> None:
        target = pane if pane is not None else (self._focused_document_pane() or self.active_pane)
        if target.current is not None:
            self.close_tab(target, target.current)

    def _on_close_tab_shortcut(self) -> None:
        if self._active_tab != TAB_NOTES:
            return
        if self._modal_overlay.is_open or self._settings_overlay.is_open:
            return
        self.close_active_tab()

    def cycle_active_pane_tab(self, step: int = 1) -> None:
        """Alterna para a próxima aba (+1) ou anterior (-1) no painel focado/ativo."""
        if self._active_tab != TAB_NOTES:
            return
        if self._modal_overlay.is_open or self._settings_overlay.is_open:
            return
        target = self._focused_document_pane() or self.active_pane
        next_path = target.tab_bar.next_path(step)
        if next_path is not None:
            self.open_note(next_path, focus=True, pane=target)

    def _workspace_tabs_store(self) -> dict[str, dict]:
        raw = self.settings.value(WORKSPACE_TABS_KEY, "", str)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _serialize_pane_tabs(self, pane: DocumentPane) -> dict[str, object]:
        tabs: list[str] = []
        for p in pane.tab_bar.paths():
            if is_graph_tab_path(p):
                continue
            rel = self._relative_source_path(p)
            tabs.append(rel if rel else str(p))
        active = pane.tab_bar.active_path() or pane.current
        active_rel = ""
        if active is not None and not is_graph_tab_path(active):
            active_rel = self._relative_source_path(active) or str(active)
        return {"tabs": tabs, "active": active_rel}

    def _save_workspace_tabs(self) -> None:
        if self._restoring_tabs or self.folder is None:
            return
        store = self._workspace_tabs_store()
        key = str(self.folder.resolve())
        store[key] = {
            "left": self._serialize_pane_tabs(self.left_pane),
            "right": (
                self._serialize_pane_tabs(self.right_pane)
                if self.is_split_open
                else {"tabs": [], "active": ""}
            ),
            "splitOpen": bool(self.is_split_open and self.right_pane.tab_bar.count() > 0),
        }
        self.settings.setValue(
            WORKSPACE_TABS_KEY,
            json.dumps(store, ensure_ascii=False, separators=(",", ":")),
        )

    def _resolve_saved_tab_path(self, folder: Path, raw_entry: object) -> Path | None:
        if not isinstance(raw_entry, str) or not raw_entry.strip():
            return None
        resolved = resolve_portable_path(raw_entry.strip(), base_dir=folder)
        if resolved is None:
            return None
        try:
            cand = resolved.resolve()
        except OSError:
            return None
        if not cand.is_file():
            return None
        if not cand.is_relative_to(folder.resolve()):
            return None
        return cand

    def _load_saved_pane_tabs(self, folder: Path, raw_pane: object) -> tuple[list[Path], Path | None]:
        if not isinstance(raw_pane, dict):
            return [], None
        raw_tabs = raw_pane.get("tabs")
        tabs: list[Path] = []
        seen: set[Path] = set()
        if isinstance(raw_tabs, list):
            for entry in raw_tabs:
                cand = self._resolve_saved_tab_path(folder, entry)
                if cand is not None and cand not in seen:
                    seen.add(cand)
                    tabs.append(cand)
        active = self._resolve_saved_tab_path(folder, raw_pane.get("active"))
        if active is not None and active not in seen:
            tabs.append(active)
        if active is None and tabs:
            active = tabs[0]
        return tabs, active

    # ------------------------------------------------------------------ #
    # Desenhos (.taedraw): status e auto-save                            #
    # ------------------------------------------------------------------ #

    def _on_drawing_meta(self, pane: DocumentPane, strokes: int, dirty: bool) -> None:
        if not pane.is_drawing():
            return
        pane.tab_bar.set_dirty(pane.current, False if pane.read_only else bool(dirty))
        unit = (
            i18n.tr("topbar.unit.stroke_one")
            if strokes == 1
            else i18n.tr("topbar.unit.stroke_many")
        )
        if pane.read_only:
            state_str = i18n.tr("topbar.status.readonly")
        else:
            state_str = (
                i18n.tr("topbar.status.saving") if dirty else i18n.tr("topbar.status.saved")
            )
        text = f"{strokes} {unit} · {state_str}"
        pane.set_header_stats(text, "")
        if pane is self.active_pane:
            self._set_topbar_status(text, "")

    def _on_drawing_about_to_save(self, pane: DocumentPane) -> None:
        if pane.read_only:
            return
        self._ignore_file_events_until = time.monotonic() + 0.65

    def _on_drawing_saved(self, source_pane: DocumentPane, saved_path: Path, saved_text: str) -> None:
        """Atualiza passivamente (debounced) o painel somente leitura quando o editável conclui um salvamento."""
        if source_pane.read_only or not self.is_split_open:
            return
        peer = self._peer_pane(source_pane)
        if not peer.read_only or not peer.is_initialized or not peer.is_drawing():
            return
        if not self._same_file(peer.drawing_view.path, saved_path):
            return
        if peer.drawing_view.last_text == saved_text:
            return
        self._schedule_passive_sync(peer, saved_path, saved_text, is_drawing=True)

    def _on_page_count_mismatch(self, _pane: DocumentPane, saved: int, current: int) -> None:
        """Aviso discreto na barra de status: a paginação do e-book mudou desde a criação das anotações."""
        self.statusBar().showMessage(
            i18n.tr("dialog.ebook_pages_changed", current=current, saved=saved),
            12000,
        )

    def _on_drawing_save_failed(self, pane: DocumentPane, message: str) -> None:
        name = pane.current.name if pane.current else i18n.tr("storage.kind.drawing")
        self.statusBar().showMessage(
            i18n.tr("dialog.err.save_file", name=name, error=message), 8000
        )

    # ------------------------------------------------------------------ #
    # Busca rápida (Ctrl+P / CommandBar) e Menu de Documentos (▾)        #
    # ------------------------------------------------------------------ #

    def _load_recent_docs(self) -> list[Path]:
        raw = self.settings.value("ui/recent_docs", "", str) or ""
        if not raw:
            return []
        try:
            items = json.loads(raw)
        except ValueError:
            return []
        out: list[Path] = []
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, str) and entry:
                    out.append(Path(entry))
        return out[:15]

    def _record_recent_doc(self, path: Path | None) -> None:
        if path is None:
            return
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        self._recent_docs = [
            p for p in self._recent_docs if (p.resolve() if p.exists() else p) != resolved
        ]
        self._recent_docs.insert(0, resolved)
        self._recent_docs = self._recent_docs[:15]
        self.settings.setValue(
            "ui/recent_docs",
            json.dumps([str(p) for p in self._recent_docs]),
        )

    def _active_open_docs(self) -> list[Path]:
        tabs = list(self.active_pane.tab_bar.paths())
        if not tabs and self.active_pane.current is not None:
            return [self.active_pane.current]
        return tabs

    def focus_sidebar_search(self) -> None:
        self.open_quick_switcher()

    def open_command_palette(self) -> None:
        self.open_quick_switcher(initial_query=">")

    def _build_palette_commands(self) -> list[PaletteCommand]:
        cmds: list[PaletteCommand] = [
            PaletteCommand(
                command_id="theme.toggle",
                title=i18n.tr("cmd.theme_toggle"),
                callback=self.toggle_theme,
                keywords=("theme", "tema", "dark", "light", "escuro", "claro", "appearance"),
                shortcut="Ctrl+Shift+L",
                icon_name="sun" if theme.is_dark_theme(theme.palette(self.theme_name)) else "moon",
            ),
            PaletteCommand(
                command_id="theme.light",
                title=i18n.tr("cmd.theme_light"),
                callback=lambda: self.set_theme(theme.LIGHT),
                keywords=("theme", "tema", "light", "claro", "cream"),
                icon_name="sun",
            ),
            PaletteCommand(
                command_id="theme.dark",
                title=i18n.tr("cmd.theme_dark"),
                callback=lambda: self.set_theme(theme.DARK),
                keywords=("theme", "tema", "dark", "escuro", "night"),
                icon_name="moon",
            ),
            PaletteCommand(
                command_id="theme.blue",
                title=i18n.tr("cmd.theme_blue"),
                callback=lambda: self.set_theme(theme.BLUE),
                keywords=("theme", "tema", "blue", "slate", "azul", "ardosia", "ardósia"),
                icon_name="moon",
            ),
            PaletteCommand(
                command_id="settings.open",
                title=i18n.tr("cmd.open_settings"),
                callback=self.open_settings,
                keywords=("settings", "preferences", "config", "configuracoes", "configurações"),
                shortcut="Ctrl+,",
                icon_name="settings",
            ),
            PaletteCommand(
                command_id="language.en",
                title=i18n.tr("cmd.lang_en"),
                callback=lambda: self.set_language(i18n.LANG_EN),
                keywords=("language", "idioma", "english", "ingles", "inglês", "en"),
                icon_name="terminal",
            ),
            PaletteCommand(
                command_id="language.pt_br",
                title=i18n.tr("cmd.lang_pt_br"),
                callback=lambda: self.set_language(i18n.LANG_PT_BR),
                keywords=("language", "idioma", "portuguese", "portugues", "português", "pt"),
                icon_name="terminal",
            ),
            PaletteCommand(
                command_id="file.new_note",
                title=i18n.tr("cmd.new_note"),
                callback=self.new_note,
                keywords=("new", "note", "nova", "nota", "markdown", "create"),
                shortcut="Ctrl+N",
                icon_name="file",
            ),
            PaletteCommand(
                command_id="file.new_drawing",
                title=i18n.tr("cmd.new_drawing"),
                callback=self.new_drawing,
                keywords=("new", "drawing", "novo", "desenho", "caderno", "taedraw"),
                shortcut="Ctrl+Shift+D",
                icon_name="pen",
            ),
            PaletteCommand(
                command_id="file.new_infinite",
                title=i18n.tr("cmd.new_infinite"),
                callback=self.new_infinite_drawing,
                keywords=("new", "infinite", "canvas", "quadro", "infinito", "whiteboard"),
                icon_name="infinity",
            ),
            PaletteCommand(
                command_id="view.toggle_sidebar",
                title=i18n.tr("cmd.toggle_sidebar"),
                callback=self.toggle_sidebar,
                keywords=("sidebar", "left", "barra", "lateral", "esquerda", "toggle"),
                shortcut="Ctrl+Shift+B",
                icon_name="sidebar",
            ),
            PaletteCommand(
                command_id="view.toggle_right_sidebar",
                title=i18n.tr("cmd.toggle_right_sidebar"),
                callback=self.toggle_right_sidebar,
                keywords=("sidebar", "right", "pomodoro", "tasks", "tarefas", "calculadora", "direita"),
                shortcut="Ctrl+Shift+R",
                icon_name="sidebar_right",
            ),
            PaletteCommand(
                command_id="view.toggle_focus_mode",
                title=i18n.tr("cmd.toggle_focus_mode"),
                callback=self.toggle_focus_mode,
                keywords=("focus", "foco", "fullscreen", "zen", "tela cheia"),
                shortcut="F11",
                icon_name="maximize",
            ),
            PaletteCommand(
                command_id="nav.today",
                title=i18n.tr("cmd.go_to_today"),
                callback=lambda: self.set_active_tab(TAB_TODAY),
                keywords=("today", "hoje", "dashboard", "resumo", "tab", "aba"),
                shortcut="Ctrl+4",
                icon_name="calendar",
            ),
            PaletteCommand(
                command_id="today.scratchpad",
                title=i18n.tr("cmd.open_today_scratchpad"),
                callback=self.open_today_scratchpad,
                keywords=("today", "hoje", "scratchpad", "rascunho", "quick"),
                icon_name="pencil",
            ),
            PaletteCommand(
                command_id="onboarding.open",
                title=i18n.tr("cmd.open_onboarding"),
                callback=self.open_onboarding,
                keywords=("welcome", "onboarding", "setup", "profile", "perfil", "boas-vindas"),
                icon_name="settings",
            ),
            PaletteCommand(
                command_id="nav.notes",
                title=i18n.tr("cmd.tab_notes"),
                callback=lambda: self.set_active_tab(TAB_NOTES),
                keywords=("notes", "notas", "tab", "aba"),
                shortcut="Ctrl+1",
                icon_name="file",
            ),
            PaletteCommand(
                command_id="nav.calendar",
                title=i18n.tr("cmd.tab_calendar"),
                callback=lambda: self.set_active_tab(TAB_CALENDAR),
                keywords=("calendar", "calendario", "calendário", "agenda", "tab"),
                shortcut="Ctrl+2",
                icon_name="calendar",
            ),
            PaletteCommand(
                command_id="nav.flashcards",
                title=i18n.tr("cmd.tab_flashcards"),
                callback=lambda: self.set_active_tab(TAB_FLASHCARDS),
                keywords=("flashcards", "cards", "revisao", "revisão", "tab"),
                shortcut="Ctrl+3",
                icon_name="flashcards",
            ),
        ]
        if self.active_pane.current is not None:
            cmds.append(
                PaletteCommand(
                    command_id="export.pdf",
                    title=i18n.tr("cmd.export_pdf"),
                    callback=self.export_pdf,
                    keywords=("export", "exportar", "pdf", "download", "baixar"),
                    icon_name="download",
                )
            )
            if self.active_pane.is_drawing():
                from .drawing import TOOL_TAPE

                dv = self._active_drawing_view()
                if not dv.read_only:
                    cmds.append(
                        PaletteCommand(
                            command_id="draw.tool_tape",
                            title=i18n.tr("palette.cmd.tool_tape"),
                            callback=lambda v=dv: v.set_tool(TOOL_TAPE),
                            keywords=("tape", "fita", "occlusion", "oclusao", "oclusão", "hide", "cobrir", "estudo"),
                            shortcut="T",
                            icon_name="tape",
                        )
                    )
                cmds.append(
                    PaletteCommand(
                        command_id="draw.tape_reveal_all",
                        title=i18n.tr("palette.cmd.tape_reveal_all"),
                        callback=lambda v=dv: v.reveal_all_tapes_on_current_page(),
                        keywords=("tape", "fita", "reveal", "show", "mostrar", "revelar", "todas"),
                        icon_name="eye",
                    )
                )
                cmds.append(
                    PaletteCommand(
                        command_id="draw.tape_hide_all",
                        title=i18n.tr("palette.cmd.tape_hide_all"),
                        callback=lambda v=dv: v.hide_all_tapes_on_current_page(),
                        keywords=("tape", "fita", "hide", "ocultar", "cobrir", "todas"),
                        icon_name="eye_off",
                    )
                )
                if not dv.read_only:
                    cmds.append(
                        PaletteCommand(
                            command_id="draw.clear_all_annotations",
                            title=i18n.tr("palette.cmd.clear_all_annotations"),
                            callback=lambda v=dv: v.confirm_and_clear_all_annotations(),
                            keywords=(
                                "clear",
                                "limpar",
                                "apagar",
                                "annotations",
                                "anotacoes",
                                "anotações",
                                "pdf",
                                "reset",
                                "tudo",
                            ),
                            icon_name="trash",
                        )
                    )
        cmds.extend(
            [
                PaletteCommand(
                    command_id="graph.open_local",
                    title=i18n.tr("palette.cmd.graph_local"),
                    callback=lambda: self.open_graph(mode=MODE_LOCAL, to_side=False),
                    keywords=("graph", "grafo", "local", "links", "conexoes", "conexões", "obsidian"),
                    icon_name="graph",
                ),
                PaletteCommand(
                    command_id="graph.open_global",
                    title=i18n.tr("palette.cmd.graph_global"),
                    callback=lambda: self.open_graph(mode=MODE_GLOBAL, to_side=False),
                    keywords=("graph", "grafo", "global", "vault", "mapa", "conexoes", "conexões"),
                    icon_name="graph",
                ),
                PaletteCommand(
                    command_id="graph.open_side",
                    title=i18n.tr("palette.cmd.graph_side"),
                    callback=lambda: self.open_graph(mode=MODE_LOCAL, to_side=True),
                    keywords=("graph", "grafo", "side", "lado", "split", "dividida"),
                    icon_name="split_horizontal",
                ),
                PaletteCommand(
                    command_id="graph.toggle_backlinks",
                    title=i18n.tr("palette.cmd.toggle_backlinks"),
                    callback=self.toggle_backlinks_panel,
                    keywords=("backlinks", "links", "conexoes", "conexões", "tags", "panel", "painel"),
                    icon_name="link",
                ),
                PaletteCommand(
                    command_id="calendar.study_stats",
                    title=i18n.tr("palette.cmd.study_stats"),
                    callback=self.open_study_statistics,
                    keywords=(
                        "stats",
                        "statistics",
                        "estatisticas",
                        "estatísticas",
                        "heatmap",
                        "pomodoro",
                        "flashcards",
                        "study",
                        "estudo",
                        "calendar",
                        "calendario",
                        "calendário",
                    ),
                    icon_name="calendar",
                ),
                PaletteCommand(
                    command_id="editor.create_flashcard",
                    title=i18n.tr("palette.cmd.create_flashcard"),
                    callback=self._on_create_flashcard_shortcut,
                    keywords=(
                        "flashcard",
                        "card",
                        "create",
                        "criar",
                        "selection",
                        "selecao",
                        "seleção",
                        "anki",
                    ),
                    icon_name="plus",
                ),
            ]
        )
        for tag, _count in self.link_index.all_tags()[:12]:
            cmds.append(
                PaletteCommand(
                    command_id=f"graph.tag.{tag}",
                    title=i18n.tr("palette.cmd.tag_filter", tag=tag),
                    callback=lambda t=tag: self.open_graph(mode=MODE_GLOBAL, tag_filter=t),
                    keywords=("tag", f"#{tag}", tag, "graph", "grafo", "filter", "filtrar"),
                    icon_name="graph",
                )
            )
        return cmds

    def open_quick_switcher(self, *, initial_query: str = "") -> None:
        p = theme.palette(self.theme_name)
        self.quick_switcher.open_for_workspace(
            self.folder,
            open_docs=self._active_open_docs(),
            palette=p,
            commands=self._build_palette_commands(),
            initial_query=initial_query,
        )
        win_top_left = self.mapToGlobal(QPoint(0, 0))
        x = win_top_left.x() + (self.width() - self.quick_switcher.width()) // 2
        y = win_top_left.y() + max(62, int(self.height() * 0.11))
        self.quick_switcher.move(x, y)
        self.quick_switcher.show()
        self.quick_switcher.search_input.setFocus()

    def _on_quick_switcher_selected(self, path: Path) -> None:
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        self.open_note(path)

    def _create_open_docs_menu(self) -> QMenu:
        p = theme.palette(self.theme_name)
        return build_open_docs_menu(
            parent=self,
            open_docs=self._active_open_docs(),
            active_doc=self.active_pane.current,
            recent_docs=self._recent_docs,
            palette=p,
            on_select=self._on_quick_switcher_selected,
            on_close=lambda doc_path: self.close_tab(self.active_pane, doc_path),
        )

    def show_open_docs_menu(self) -> None:
        menu = self._create_open_docs_menu()
        pos = self.command_bar.mapToGlobal(self.command_bar.rect().bottomRight())
        menu_w = max(240, menu.sizeHint().width())
        menu.exec(QPoint(pos.x() - menu_w, pos.y() + 4))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._balance_topbar()

    def open_find_bar(self) -> None:
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        if self._current_is_drawing():
            self._active_drawing_view().open_pdf_search()
            return
        self.find_bar.show()
        self.find_input.setFocus()
        self.find_input.selectAll()
        if self.find_input.text():
            self._active_editor().find_in_page(self.find_input.text(), backward=False)

    def close_find_bar(self) -> None:
        self.find_bar.hide()
        for pane in self._open_panes():
            if pane.is_initialized and hasattr(pane.editor, "find_in_page"):
                pane.editor.find_in_page("")
        if self.current:
            self._active_editor().focus_editor()

    def _find_step(self, backward: bool = False) -> None:
        text = self.find_input.text()
        if text:
            self._active_editor().find_in_page(text, backward=backward)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and hasattr(self, "activity_tracker"):
            self.activity_tracker.set_window_active(self.isActiveWindow())

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if obj is getattr(self, "central_stack", None) and etype in (
            QEvent.Type.KeyPress,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Wheel,
            QEvent.Type.TabletPress,
        ):
            self._record_study_activity()
        if obj is self.find_input and etype == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.close_find_bar()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                backward = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self._find_step(backward=backward)
                return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ #
    # Metadados, Sumário (TOC), Modo Código-Fonte e Exportação           #
    # ------------------------------------------------------------------ #

    def _on_meta_updated(self, pane: DocumentPane, meta: dict) -> None:
        self._record_study_activity()
        if pane.is_drawing():
            return
        pane.editor_dirty = False if pane.read_only else bool(meta.get("dirty", False))
        pane.tab_bar.set_dirty(pane.current, pane.editor_dirty)
        pane.source_mode = bool(meta.get("sourceMode", False))
        pane.headings = list(meta.get("headings") or [])

        if pane is self.active_pane:
            self.source_btn.blockSignals(True)
            self.source_btn.setChecked(pane.source_mode)
            self.source_btn.blockSignals(False)

        if not pane.current:
            pane.set_header_stats("", "")
            if pane is self.active_pane:
                self._set_topbar_status("", "")
            return

        words = int(meta.get("words", 0))
        chars = int(meta.get("chars", 0))
        read_min = max(1, round(words / 200)) if words > 0 else 0
        if pane.read_only:
            state_str = i18n.tr("topbar.status.readonly")
        else:
            state_str = (
                i18n.tr("topbar.status.saving")
                if pane.editor_dirty
                else i18n.tr("topbar.status.saved")
            )
        word_unit = (
            i18n.tr("topbar.unit.word_one") if words == 1 else i18n.tr("topbar.unit.word_many")
        )
        stats_text = f"{words} {word_unit} · {state_str}"
        stats_tip = (
            f"{words} {word_unit} · {i18n.tr('topbar.chars_count', count=chars)}"
            + (f" · {i18n.tr('topbar.read_time', minutes=read_min)}" if read_min else "")
        )
        pane.set_header_stats(stats_text, stats_tip)
        if pane is self.active_pane:
            self._set_topbar_status(stats_text, stats_tip)

    def toggle_source_mode(self) -> None:
        if not self.current or self._current_is_drawing():
            self.source_btn.setChecked(False)
            return
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        self._active_editor().toggle_source_mode()

    def show_toc_menu(self) -> None:
        if not self.current or self._current_is_drawing():
            return
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        pane = self.active_pane
        menu = QMenu(self)
        if not pane.headings:
            empty = menu.addAction(i18n.tr("dialog.toc.empty"))
            empty.setEnabled(False)
        else:
            for h in pane.headings:
                level = max(1, min(6, int(h.get("level", 1))))
                text = str(h.get("text", "")).strip()
                idx = int(h.get("index", 0))
                indent = "    " * (level - 1)
                prefix = f"H{level}"
                act = menu.addAction(f"{indent}{prefix}  {text}")
                act.triggered.connect(
                    lambda _=False, i=idx, p=pane: p.editor.scroll_to_heading(i)
                )
        pos = self.toc_btn.mapToGlobal(self.toc_btn.rect().bottomLeft())
        menu.exec(pos)

    def show_export_menu(self) -> None:
        menu = QMenu(self)
        is_draw = self._current_is_drawing()
        has_note = self.current is not None and not is_draw
        p = theme.palette(self.theme_name)

        pdf_label = (
            i18n.tr("dialog.export.pdf_notebook_action")
            if is_draw
            else i18n.tr("dialog.export.pdf_note_action")
        )
        pdf_act = menu.addAction(icons.icon("download", p.muted), pdf_label)
        pdf_act.setShortcut("Ctrl+Shift+E")
        pdf_act.setEnabled(self.current is not None)
        pdf_act.triggered.connect(self.export_pdf)

        html_act = menu.addAction(
            icons.icon("code", p.muted), i18n.tr("dialog.export.html_note_action")
        )
        html_act.setEnabled(has_note)
        html_act.triggered.connect(self.export_html)

        menu.addSeparator()
        clean_act = menu.addAction(
            icons.icon("image_clean", p.muted),
            i18n.tr("dialog.export.clean_assets_action"),
        )
        clean_act.setEnabled(self.folder is not None)
        clean_act.triggered.connect(self.clean_orphan_assets)

        pos = self.export_btn.mapToGlobal(self.export_btn.rect().bottomLeft())
        menu.exec(pos)

    def export_pdf(self, pane: DocumentPane | None = None) -> None:
        target_pane = pane if pane is not None else self.active_pane
        current = target_pane.current
        if not current:
            return
        if target_pane.is_drawing():
            suggested = (
                f"{current.stem}-anotado" if storage.is_paged_document(current) else current.stem
            )
            target_pane.drawing_view.choose_and_export_pdf(suggested_stem=suggested)
            return
        default_target = str(current.with_suffix(".pdf"))
        target_str, _ = QFileDialog.getSaveFileName(
            self,
            i18n.tr("dialog.export.pdf_title"),
            default_target,
            i18n.tr("dialog.export.pdf_filter"),
        )
        if not target_str:
            return
        target = Path(target_str)
        if target.suffix.lower() != ".pdf":
            target = target.with_suffix(".pdf")

        def _do_export() -> None:
            def _finished(ok: bool) -> None:
                if not ok:
                    QMessageBox.warning(
                        self,
                        i18n.tr("dialog.export.pdf_error_title"),
                        i18n.tr("dialog.export.pdf_error_body", target=target),
                    )

            target_pane.editor.export_pdf(target, _finished)

        self._flush_pane_then(target_pane, _do_export)

    def export_html(self, pane: DocumentPane | None = None) -> None:
        target_pane = pane if pane is not None else self.active_pane
        current = target_pane.current
        if not current or target_pane.is_drawing():
            return
        default_target = str(current.with_suffix(".html"))
        target_str, _ = QFileDialog.getSaveFileName(
            self,
            i18n.tr("dialog.export.html_title"),
            default_target,
            i18n.tr("dialog.export.html_filter"),
        )
        if not target_str:
            return
        target = Path(target_str)
        if target.suffix.lower() not in (".html", ".htm"):
            target = target.with_suffix(".html")
        title = current.stem

        def _do_export() -> None:
            def _finished(ok: bool) -> None:
                if not ok:
                    QMessageBox.warning(
                        self,
                        i18n.tr("dialog.export.html_error_title"),
                        i18n.tr("dialog.export.html_error_body", target=target),
                    )

            target_pane.editor.export_html(
                target,
                title,
                _finished,
                author=self.profile_store.profile.display_name,
            )

        self._flush_pane_then(target_pane, _do_export)

    def clean_orphan_assets(self) -> None:
        if not self.folder:
            return
        folder = self.folder

        def _do_clean() -> None:
            orphans = storage.find_orphan_assets(folder)
            if not orphans:
                self._modal_overlay.open_notice(
                    i18n.tr("dialog.clean_assets.title"),
                    i18n.tr("dialog.clean_assets.none"),
                )
                return

            count = len(orphans)
            preview_limit = 8
            lines = [f"• {p.relative_to(folder).as_posix()}" for p in orphans[:preview_limit]]
            if count > preview_limit:
                lines.append(i18n.tr("dialog.clean_assets.more", count=count - preview_limit))
            confirm_key = (
                "dialog.clean_assets.confirm_plural"
                if count > 1
                else "dialog.clean_assets.confirm_singular"
            )
            message = i18n.tr(confirm_key, count=count, files="\n".join(lines))

            def _confirm_clean() -> None:
                removed = storage.clean_orphan_assets(folder)
                removed_count = len(removed)
                done_key = (
                    "dialog.clean_assets.done_plural"
                    if removed_count > 1
                    else "dialog.clean_assets.done_singular"
                )
                self.statusBar().showMessage(i18n.tr(done_key, count=removed_count), 6000)

            self._modal_overlay.open_confirm(
                i18n.tr("dialog.clean_assets.title"),
                message,
                confirm_label=i18n.tr("dialog.clean_assets.confirm_btn"),
                danger=True,
                on_confirm=_confirm_clean,
            )

        self._flush_then(_do_clean)

    # ------------------------------------------------------------------ #
    # Links internos entre notas (.md)                                   #
    # ------------------------------------------------------------------ #

    def _resolve_note_link(self, raw_href: str, pane: DocumentPane | None = None) -> Path | None:
        if not self.folder:
            return None
        href = re.sub(r"\\([_*~#|!()\-])", r"\1", raw_href.strip())
        if not href:
            return None

        target_pane = pane if pane is not None else self.active_pane
        base_dir = (
            target_pane.current.parent
            if (target_pane.current is not None and not is_graph_tab_path(target_pane.current))
            else self.folder
        )
        allowed_suffixes = {storage.NOTE_SUFFIX, storage.PDF_SUFFIX, storage.DRAW_SUFFIX}
        candidates: list[Path] = []
        for root in (base_dir, self.folder):
            resolved = resolve_portable_path(href, base_dir=root)
            if resolved is None:
                continue
            c = resolved.resolve()
            if c not in candidates:
                candidates.append(c)
            if not c.suffix:
                for suf in (storage.NOTE_SUFFIX, storage.PDF_SUFFIX, storage.DRAW_SUFFIX):
                    with_suf = c.with_suffix(suf)
                    if with_suf not in candidates:
                        candidates.append(with_suf)

        for cand in candidates:
            if (
                cand.is_file()
                and cand.suffix.lower() in allowed_suffixes
                and not storage.is_companion_notebook(cand)
            ):
                return cand

        # Busca por nome completo ou stem (case-insensitive) em toda a pasta de notas
        href_path = PureWindowsPath(href)
        target_name = href_path.name.casefold()
        target_stem = href_path.stem.casefold()
        has_explicit_ext = bool(href_path.suffix)
        for item in storage.list_notes(self.folder, recursive=True):
            if item.suffix.lower() not in allowed_suffixes or storage.is_companion_notebook(item):
                continue
            if item.name.casefold() == target_name:
                return item
            if not has_explicit_ext and item.suffix.lower() == storage.NOTE_SUFFIX and item.stem.casefold() == target_stem:
                return item

        return None

    def _on_note_link_clicked(self, pane: DocumentPane, raw_href: str) -> None:
        if not self.folder:
            return
        self.set_active_pane(pane, sync_sidebar=False)
        clean_href = re.sub(r"\\([_*~#|!()\-])", r"\1", raw_href.strip())
        resolved = self._resolve_note_link(clean_href, pane=pane)
        if resolved is not None and resolved.is_file():
            self.open_note(resolved, focus=True, pane=pane)
            return

        # Não finge que um .pdf / .taedraw inexistente é uma nota Markdown
        href_suffix = PureWindowsPath(clean_href).suffix.lower()
        if href_suffix and href_suffix != storage.NOTE_SUFFIX:
            missing_name = PureWindowsPath(clean_href).name or clean_href
            QTimer.singleShot(
                0,
                lambda: self._modal_overlay.open_notice(
                    i18n.tr("dialog.missing_file.title"),
                    i18n.tr("dialog.missing_file.body", name=missing_name),
                    on_close=pane.focus_surface,
                ),
            )
            return

        # Se a nota referenciada não existir, oferece criá-la no ModalOverlay temático (não-bloqueante)
        base_dir = (
            pane.current.parent
            if (pane.current is not None and not is_graph_tab_path(pane.current))
            else self.folder
        )
        raw_name = PureWindowsPath(clean_href).stem or clean_href
        try:
            clean_name = storage.validate_name(raw_name)
        except storage.NoteError:
            return

        def _create_linked() -> None:
            if not self.folder:
                return
            try:
                new_path = storage.create_note(base_dir, clean_name)
            except (storage.NoteError, OSError) as exc:
                self._modal_overlay.open_notice(
                    __app_name__,
                    i18n.tr("dialog.err.create_note", error=exc),
                    on_close=pane.focus_surface,
                )
                return
            self.link_index.update_file(new_path, content="")
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                new_path,
            )
            self._load(new_path, focus=True, pane=pane)

        QTimer.singleShot(
            0,
            lambda: self._modal_overlay.open_confirm(
                i18n.tr("dialog.missing_note.title"),
                i18n.tr("dialog.missing_note.body", name=clean_name),
                confirm_label=i18n.tr("dialog.missing_note.create"),
                on_confirm=lambda: self._flush_then(_create_linked),
                on_cancel=pane.focus_surface,
            ),
        )

    # ------------------------------------------------------------------ #
    # Pasta e monitoramento de arquivos                                  #
    # ------------------------------------------------------------------ #

    def _ask_folder(self, first_run: bool = False) -> Path | None:
        title = (
            i18n.tr("dialog.folder.choose_first")
            if first_run
            else i18n.tr("dialog.folder.choose")
        )
        start = str(self.folder or Path.home())
        chosen = QFileDialog.getExistingDirectory(self, title, start)
        return Path(chosen).expanduser().resolve() if chosen else None

    def choose_folder(self) -> None:
        folder = self._ask_folder()
        if folder and folder != self.folder:
            self._flush_then(lambda: self.set_folder(folder))

    def _watched_active_files(self) -> list[Path]:
        files: list[Path] = []
        seen: set[Path] = set()
        for pane in self._open_panes():
            watched = pane.watched_file()
            if watched and watched.is_file() and watched not in seen:
                seen.add(watched)
                files.append(watched)
        return files

    def _sync_watcher(self) -> None:
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        if self._watcher.files():
            self._watcher.removePaths(self._watcher.files())
        if self.folder and self.folder.is_dir():
            dirs = [str(d) for d in storage.iter_all_dirs(self.folder)]
            if dirs:
                self._watcher.addPaths(dirs)
        for watched in self._watched_active_files():
            self._watcher.addPath(str(watched))

    def _on_watched_directory_changed(self, _path_str: str) -> None:
        if time.monotonic() < self._ignore_file_events_until:
            return
        self._refresh_timer.start()

    def _on_refresh_timer_timeout(self) -> None:
        if time.monotonic() < self._ignore_file_events_until:
            return
        self._refresh_list()

    def _on_watched_file_changed(self, _path_str: str) -> None:
        existing = set(self._watcher.files())
        for watched in self._watched_active_files():
            if str(watched) not in existing:
                self._watcher.addPath(str(watched))
        if time.monotonic() < self._ignore_file_events_until:
            return
        self._file_reload_timer.start()

    def _check_external_file_change(self) -> None:
        if time.monotonic() < self._ignore_file_events_until:
            return
        prompted_paths: dict[Path, bool] = {}
        for pane in self._open_panes():
            if pane.is_drawing():
                self._check_external_drawing_change(pane)
                continue
            current = pane.current
            if not current or not current.is_file():
                continue
            try:
                disk_text = storage.read_note(current)
            except OSError:
                continue
            if disk_text == pane.last_disk_text:
                continue

            if not pane.editor_dirty:
                pane.last_disk_text = disk_text
                pane.current_file_sig = _file_stat_sig(current)
                _load_editor_document(pane.editor, current, disk_text, focus=False, preserve_scroll=True)
                pane.capture_markdown_cache(
                    path=current,
                    markdown=disk_text,
                    file_sig=pane.current_file_sig,
                )
                continue

            resolved = current.resolve()
            if resolved in prompted_paths:
                should_reload = prompted_paths[resolved]
            else:
                box = QMessageBox(self)
                box.setWindowTitle(i18n.tr("dialog.external_change.title"))
                box.setIcon(QMessageBox.Icon.Question)
                box.setText(i18n.tr("dialog.external_change.body", name=current.stem))
                reload_btn = box.addButton(
                    i18n.tr("dialog.external_change.reload"),
                    QMessageBox.ButtonRole.AcceptRole,
                )
                keep_btn = box.addButton(
                    i18n.tr("dialog.external_change.keep"),
                    QMessageBox.ButtonRole.RejectRole,
                )
                box.setDefaultButton(keep_btn)
                box.exec()
                should_reload = box.clickedButton() is reload_btn
                prompted_paths[resolved] = should_reload
            if should_reload:
                pane.last_disk_text = disk_text
                pane.current_file_sig = _file_stat_sig(current)
                _load_editor_document(pane.editor, current, disk_text, focus=False, preserve_scroll=True)
                pane.capture_markdown_cache(
                    path=current,
                    markdown=disk_text,
                    file_sig=pane.current_file_sig,
                )

    def _check_external_drawing_change(self, pane: DocumentPane) -> None:
        if not pane.is_initialized:
            return
        view = pane.drawing_view
        path = view.path
        if path is None or not path.is_file() or view.is_dirty:
            return
        try:
            disk_text = storage.read_note(path)
        except OSError:
            return
        if disk_text == view.last_text:
            return
        try:
            view.reload_from_text(path, disk_text)
        except (OSError, DrawingFormatError):
            pass

    def set_folder(self, folder: Path) -> None:
        folder = Path(folder).expanduser().resolve()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(
                self, __app_name__, i18n.tr("dialog.err.use_folder", error=exc)
            )
            return

        self._cancel_passive_sync()
        if self.is_split_open:
            if self.right_pane.is_initialized:
                self.right_pane.set_read_only(False)
                self.right_pane.drawing_view.clear_document()
                if hasattr(self.right_pane.editor, "show_empty"):
                    self.right_pane.editor.show_empty(None)
            else:
                self.right_pane.set_read_only(False)
            self.right_pane.current = None
            self.right_pane.tab_bar.clear()
            self.right_pane.last_disk_text = ""
            self.right_pane.editor_dirty = False
            self.right_pane.hide()
            self.left_pane.set_read_only(False)
            self.left_pane.set_split_open(False)
            self.right_pane.set_split_open(False)
            self._sync_document_tab_bar_host()
            self.active_pane = self.left_pane
            self.left_pane.set_active(True)
            self.right_pane.set_active(False)
            self._update_split_button()

        self.folder = folder
        self.left_pane.current = None
        self.left_pane.tab_bar.clear()
        self.right_pane.tab_bar.clear()
        self.left_pane.invalidate_tab_cache()
        self.right_pane.invalidate_tab_cache()
        storage.clear_search_cache()
        self._sync_watcher()
        self.settings.setValue("folder", str(folder))
        self.sidebar.set_folder(folder)
        self.left_pane.set_workspace(folder)
        self.right_pane.set_workspace(folder)
        self.flashcards_view.set_workspace(folder)
        self.pomodoro_log.set_workspace(folder)
        self.activity_tracker.set_workspace(folder)
        self.calendar_view.set_workspace(folder)
        self.calendar_view.refresh_flashcard_reviews()
        self.today_view.set_workspace(folder)
        self.setWindowTitle(f"{folder.name} — {__app_name__}")

        notes = storage.list_notes(folder, sort_by=self.sort_by, pinned=self.pinned)
        self.sidebar.set_notes(notes, None)

        saved_store = self._workspace_tabs_store()
        saved_ws = saved_store.get(str(folder.resolve()))
        left_tabs, left_active = self._load_saved_pane_tabs(
            folder,
            saved_ws.get("left") if isinstance(saved_ws, dict) else None,
        )
        right_tabs, right_active = self._load_saved_pane_tabs(
            folder,
            saved_ws.get("right") if isinstance(saved_ws, dict) else None,
        )
        restore_split = (
            isinstance(saved_ws, dict)
            and bool(saved_ws.get("splitOpen", False))
            and bool(right_tabs)
        )

        self._restoring_tabs = True
        try:
            if left_tabs:
                for p in left_tabs:
                    self.left_pane.tab_bar.add_tab(p, activate=False)
                assert left_active is not None
                self._load(left_active, pane=self.left_pane)
            else:
                last = self.settings.value("lastNote", "", str)
                target = Path(last).expanduser().resolve() if last else None
                if target not in notes:
                    target = notes[0] if notes else None
                if target:
                    self._load(target, pane=self.left_pane)
                else:
                    self._show_empty(pane=self.left_pane)

            if restore_split and right_active is not None:
                self.right_pane.ensure_initialized()
                self.right_pane.set_workspace(folder)
                self.right_pane.show()
                self.left_pane.set_split_open(True)
                self.right_pane.set_split_open(True)
                self._sync_document_tab_bar_host()
                self._apply_equal_split_sizes()
                self._update_split_button()
                for p in right_tabs:
                    self.right_pane.tab_bar.add_tab(p, activate=False)
                self._load(right_active, pane=self.right_pane)
                self.set_active_pane(self.left_pane, sync_sidebar=True)
        finally:
            self._restoring_tabs = False
        self._save_workspace_tabs()
        self.link_index.set_root(folder)
        self._sync_connected_knowledge()

    def _refresh_list(self) -> None:
        if not self.folder:
            return
        if not self.folder.is_dir():
            for pane in self._open_panes():
                pane.tab_bar.clear()
                self._show_empty(i18n.tr("dialog.folder.unavailable"), pane=pane)
            self.sidebar.set_notes([], None)
            self.link_index.set_root(None)
            self._sync_connected_knowledge()
            return
        self._sync_watcher()
        notes = storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned)
        tabs_changed = False
        for pane in self._open_panes():
            if pane.tab_bar.prune_missing():
                tabs_changed = True
            if pane.current and not is_graph_tab_path(pane.current) and pane.current not in notes:
                next_tab = pane.tab_bar.active_path()
                if next_tab is not None and (is_graph_tab_path(next_tab) or next_tab in notes):
                    self._load(next_tab, pane=pane)
                else:
                    self._show_empty(pane=pane)
        if tabs_changed:
            self._save_workspace_tabs()
        self.sidebar.set_notes(notes, self.current)
        self._sync_connected_knowledge(refresh_index=True)

    # ------------------------------------------------------------------ #
    # Abertura e salvamento                                              #
    # ------------------------------------------------------------------ #

    def _flush_pane_then(self, pane: DocumentPane, continuation) -> None:
        """Salva o que estiver pendente em um único painel editável e então continua."""
        if not pane.is_initialized or pane.read_only:
            continuation()
            return

        def done(result: dict | None) -> None:
            if result and not pane.read_only:
                self._write(Path(result["id"]), result["markdown"], source_pane=pane)
            continuation()

        pane.drawing_view.flush()
        pane.editor.flush(done)

    def _flush_then(self, continuation) -> None:
        """Salva o que estiver pendente em todos os painéis (ativo primeiro) e então continua."""
        primary = self.active_pane
        peer = self._peer_pane(primary)
        if not self.is_split_open or not peer.is_initialized or peer.read_only:
            self._flush_pane_then(primary, continuation)
            return

        def after_primary() -> None:
            self._flush_pane_then(peer, continuation)

        self._flush_pane_then(primary, after_primary)

    def _focus_active_surface(self) -> None:
        if self._active_tab != TAB_NOTES:
            return
        self.active_pane.focus_surface()

    def _prepare_pane_for_tab_switch(self, pane: DocumentPane, continuation) -> None:
        """Prepara `pane` para troca de aba sem bloquear a renderização da nova aba.

        - Em desenhos/PDFs: agenda `save_async()` em background se houver alterações e
          guarda a cena já hidratada no cache LRU em O(1).
        - Em Markdown: se não há alterações pendentes, captura o estado (zoom/scroll/modo)
          no cache LRU e troca imediatamente; se dirty, faz flush e atualiza o cache.
        """
        if not pane.is_initialized or pane.current is None:
            continuation()
            return
        if pane.is_drawing():
            pane.drawing_view.stash_current_document(save_async_if_dirty=not pane.read_only)
            continuation()
            return
        if pane.read_only or not pane.editor_dirty:
            pane.capture_markdown_cache()
            continuation()
            return

        leaving_path = pane.current

        def done(result: dict | None) -> None:
            if result and not pane.read_only:
                saved_path = Path(result["id"])
                saved_md = result["markdown"]
                self._write(saved_path, saved_md, source_pane=pane)
                pane.capture_markdown_cache(
                    path=saved_path,
                    markdown=saved_md,
                    file_sig=_file_stat_sig(saved_path),
                )
            else:
                pane.capture_markdown_cache(path=leaving_path)
            continuation()

        pane.editor.flush(done)

    def open_note(
        self,
        path: Path,
        focus: bool = False,
        pane: DocumentPane | None = None,
        on_loaded=None,
    ) -> None:
        if is_graph_tab_path(path):
            mode = MODE_GLOBAL if path == GRAPH_GLOBAL_TAB_PATH else MODE_LOCAL
            self.open_graph(mode=mode, pane=pane)
            if on_loaded is not None:
                on_loaded()
            return
        if path.is_dir():
            return
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        target = pane if pane is not None else self.active_pane
        if target is self.right_pane and not self.is_split_open:
            self.open_split_view(path=path, focus_right=focus)
            if on_loaded is not None:
                on_loaded()
            return
        if self._same_file(path, target.current):
            if target.current is not None:
                target.tab_bar.add_or_activate(target.current)
            if focus:
                target.focus_surface()
            if on_loaded is not None:
                on_loaded()
            return
        target.open_request += 1
        request = target.open_request

        def go() -> None:
            if request == target.open_request:
                self._load(path, focus, pane=target)
                if on_loaded is not None:
                    on_loaded()

        peer = self._peer_pane(target)
        peer_has_target = (
            self.is_split_open
            and peer.is_initialized
            and not peer.read_only
            and self._same_file(peer.current, path)
        )
        if peer_has_target:
            self._flush_pane_then(peer, lambda: self._prepare_pane_for_tab_switch(target, go))
        else:
            self._prepare_pane_for_tab_switch(target, go)

    def _format_title(self, path: Path) -> str:
        if self.folder and path.is_relative_to(self.folder):
            rel = path.relative_to(self.folder).with_suffix("")
            return " / ".join(rel.parts)
        return path.stem

    def _load_drawing(
        self,
        notebook_path: Path,
        display_path: Path | None = None,
        pane: DocumentPane | None = None,
    ) -> None:
        target = pane if pane is not None else self.active_pane
        shown = display_path if display_path is not None else notebook_path
        is_duplicate = self._peer_holds_path(target, shown)
        target.set_read_only(is_duplicate)
        try:
            target.drawing_view.load_file(
                notebook_path,
                use_cache=True,
                stash_previous=True,
            )
        except (OSError, DrawingFormatError) as exc:
            QMessageBox.warning(
                self, __app_name__, i18n.tr("dialog.err.open_notebook", error=exc)
            )
            self._refresh_list()
            return
        target.current = shown
        target.current_file_sig = _file_stat_sig(notebook_path)
        target.tab_bar.add_or_activate(shown)
        target.tab_bar.set_dirty(shown, False if target.read_only else target.drawing_view.is_dirty)
        target.last_disk_text = ""
        target.editor_dirty = False
        target.source_mode = False
        target.headings = []
        title = self._format_title(shown)
        target.set_header_title(title)
        self._reconcile_duplicate_read_only(newly_loaded_pane=target)
        self._sync_watcher()
        if target is self.left_pane:
            self.settings.setValue("lastNote", str(shown))
        self._record_recent_doc(shown)
        if target is self.active_pane:
            self.sidebar.select(shown)
            self.title_label.setText(title)
            self.command_bar.set_document_title(title)
        self._show_notes_surface(target)
        self._on_drawing_meta(
            target,
            target.drawing_view.canvas.stroke_count,
            target.drawing_view.is_dirty,
        )
        self._save_workspace_tabs()
        self._sync_connected_knowledge()

    def _load(self, path: Path, focus: bool = False, pane: DocumentPane | None = None) -> None:
        target = pane if pane is not None else self.active_pane
        if storage.is_paged_document(path):
            try:
                self._ignore_file_events_until = time.monotonic() + 0.65
                notebook = storage.ensure_pdf_notebook(path)
            except (OSError, PdfEngineError) as exc:
                QMessageBox.warning(
                    self, __app_name__, i18n.tr("dialog.err.open_document", error=exc)
                )
                self._refresh_list()
                return
            self._load_drawing(notebook, display_path=path, pane=target)
            return
        if storage.is_drawing(path):
            self._load_drawing(path, pane=target)
            return

        cached = target.get_cached_markdown(path)
        if cached is not None:
            text = cached.markdown
            sig = cached.file_sig
        else:
            target._md_cache_misses += 1
            try:
                text = storage.read_note(path)
            except OSError as exc:
                QMessageBox.warning(
                    self, __app_name__, i18n.tr("dialog.err.open_note", error=exc)
                )
                self._refresh_list()
                return
            sig = _file_stat_sig(path)

        is_duplicate = self._peer_holds_path(target, path)
        target.set_read_only(is_duplicate)
        if target.is_initialized and target.drawing_view.path is not None:
            target.drawing_view.stash_current_document(save_async_if_dirty=not target.read_only)
        target.current = path
        target.current_file_sig = sig
        target.tab_bar.add_or_activate(path)
        target.tab_bar.set_dirty(path, False)
        target.last_disk_text = text
        target.editor_dirty = False
        title = self._format_title(path)
        target.set_header_title(title)
        self._reconcile_duplicate_read_only(newly_loaded_pane=target)
        self._sync_watcher()
        if target is self.left_pane:
            self.settings.setValue("lastNote", str(path))
        self._record_recent_doc(path)
        if target is self.active_pane:
            self.sidebar.select(path)
            self.title_label.setText(title)
            self.command_bar.set_document_title(title)
        _load_editor_document(target.editor, path, text, focus=focus)
        if cached is not None:
            target.set_zoom_factor(cached.zoom_factor)
            if cached.source_mode and hasattr(target.editor, "set_source_mode"):
                target.editor.set_source_mode(True)
            if cached.scroll_y > 0.0 and hasattr(target.editor, "set_scroll_position"):
                target.editor.set_scroll_position(cached.scroll_y)
        else:
            target.capture_markdown_cache(path=path, markdown=text, file_sig=sig)
        self._show_notes_surface(target)
        self._save_workspace_tabs()
        self._sync_connected_knowledge()

    def _show_empty(self, message: str | None = None, pane: DocumentPane | None = None) -> None:
        target = pane if pane is not None else self.active_pane
        target.current = None
        target.current_file_sig = None
        target.tab_bar.set_active(None)
        target.last_disk_text = ""
        target.editor_dirty = False
        target.source_mode = False
        target.headings = []
        target.set_read_only(False)
        target.set_header_title("")
        target.set_header_stats("", "")
        self._reconcile_duplicate_read_only()
        if target is self.active_pane:
            self.title_label.setText("")
            self.command_bar.set_document_title("")
            self._set_topbar_status("", "")
            self.sidebar.select(None)
        if target.is_initialized:
            target.drawing_view.clear_document()
            if hasattr(target.editor, "show_empty"):
                target.editor.show_empty(message)
        self._show_notes_surface(target)
        self._sync_connected_knowledge()

    def _on_save_requested(self, pane: DocumentPane, doc_id: str, markdown: str) -> None:
        if pane.read_only:
            return
        self._write(Path(doc_id), markdown, source_pane=pane)

    def _write(
        self,
        path: Path,
        markdown: str,
        *,
        source_pane: DocumentPane | None = None,
    ) -> None:
        if self.folder is None:
            return
        if source_pane is not None and source_pane.read_only:
            return
        try:
            resolved_root = self.folder.resolve()
            resolved_path = path.resolve()
        except OSError:
            return
        if resolved_path == resolved_root or not resolved_path.is_relative_to(resolved_root):
            return
        if not resolved_path.is_file():
            return
        try:
            self._ignore_file_events_until = time.monotonic() + 0.65
            changed = storage.write_note(resolved_path, markdown)
            written_sig = _file_stat_sig(resolved_path)
            watched_files = set(self._watcher.files())
            for pane in self._open_panes():
                if pane.current is None or pane.is_drawing() or pane.is_graph():
                    if pane is not source_pane:
                        pane.invalidate_tab_cache(resolved_path)
                    continue
                if not self._same_file(pane.current, resolved_path):
                    if pane is not source_pane:
                        pane.invalidate_tab_cache(resolved_path)
                    continue
                if str(pane.current) not in watched_files:
                    self._watcher.addPath(str(pane.current))
                    watched_files.add(str(pane.current))
                if not pane.read_only:
                    pane.last_disk_text = markdown
                    pane.current_file_sig = written_sig
                    pane.capture_markdown_cache(
                        path=resolved_path,
                        markdown=markdown,
                        file_sig=written_sig,
                    )
                elif source_pane is not None and pane is not source_pane and pane.last_disk_text != markdown:
                    # Atualização passiva unidirecional (debounced) no painel somente leitura
                    self._schedule_passive_sync(pane, resolved_path, markdown, is_drawing=False)
            if changed and self.sort_by == "recent":
                self.sidebar.set_notes(
                    storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                    self.current,
                )
            self.link_index.update_file(resolved_path, content=markdown)
            self._sync_connected_knowledge()
        except OSError as exc:
            self.statusBar().showMessage(
                i18n.tr("dialog.err.save_file", name=path.name, error=exc), 8000
            )

    def save_now(self) -> None:
        self._flush_then(lambda: None)

    def _on_editor_ready(self, pane: DocumentPane) -> None:
        if (
            pane.editor_loaded_once
            and pane.current
            and not pane.is_graph()
            and pane.current.exists()
            and not pane.is_drawing()
        ):
            text = storage.read_note(pane.current)
            pane.last_disk_text = text
            _load_editor_document(pane.editor, pane.current, text)
        pane.editor_loaded_once = True
        self._push_link_targets_to_editors()

    def _on_image_pasted(self, pane: DocumentPane, data_url: str, filename: str) -> None:
        if pane.read_only or (not pane.current and not self.folder):
            return
        base_dir = pane.current.parent if pane.current else self.folder
        try:
            rel_path = storage.save_image(base_dir, data_url, filename)
        except (storage.NoteError, OSError) as exc:
            QMessageBox.warning(
                self, __app_name__, i18n.tr("dialog.err.save_image", error=exc)
            )
            return
        alt = Path(filename).stem if filename else "imagem"
        pane.editor.insert_image(rel_path, alt)

    # ------------------------------------------------------------------ #
    # Criar / renomear / mover / excluir / fixar / ordenar               #
    # ------------------------------------------------------------------ #

    def new_note(self, target_dir: Path | None = None) -> None:
        if not self.folder:
            return
        directory = (
            target_dir
            if isinstance(target_dir, Path) and target_dir.is_dir()
            else self.sidebar.target_directory()
        )

        def create() -> None:
            try:
                path = storage.create_note(directory)
            except OSError as exc:
                QMessageBox.warning(
                    self, __app_name__, i18n.tr("dialog.err.create_note", error=exc)
                )
                return
            pane = self.active_pane
            pane.open_request += 1
            self.set_active_tab(TAB_NOTES)
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                path,
            )
            self._load(path, pane=pane)
            self._ensure_sidebar_visible()
            self.sidebar.start_rename(path)

        self._flush_then(create)

    def new_drawing(self, target_dir: Path | None = None, *, mode: str = "paged") -> None:
        if not self.folder:
            return
        directory = (
            target_dir
            if isinstance(target_dir, Path) and target_dir.is_dir()
            else self.sidebar.target_directory()
        )

        def create() -> None:
            try:
                path = storage.create_drawing(
                    directory,
                    background_color=self._active_drawing_view().default_paper_color,
                    mode=mode,
                )
            except OSError as exc:
                QMessageBox.warning(
                    self, __app_name__, i18n.tr("dialog.err.create_drawing", error=exc)
                )
                return
            pane = self.active_pane
            pane.open_request += 1
            self.set_active_tab(TAB_NOTES)
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                path,
            )
            self._load(path, pane=pane)
            self._ensure_sidebar_visible()
            self.sidebar.start_rename(path)

        self._flush_then(create)

    def new_infinite_drawing(self, target_dir: Path | None = None) -> None:
        self.new_drawing(target_dir, mode="infinite")

    def new_subfolder(self, target_dir: Path | None = None) -> None:
        if not self.folder:
            return
        directory = (
            target_dir
            if isinstance(target_dir, Path) and target_dir.is_dir()
            else self.sidebar.target_directory()
        )

        def create_dir() -> None:
            try:
                sub = storage.create_subfolder(directory)
            except (storage.NoteError, OSError) as exc:
                QMessageBox.warning(
                    self, __app_name__, i18n.tr("dialog.err.create_folder", error=exc)
                )
                return
            self._sync_watcher()
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                self.current,
            )
            self._ensure_sidebar_visible()
            self.sidebar.start_rename(sub)

        self._flush_then(create_dir)

    def toggle_pin(self, path: Path) -> None:
        if path in self.pinned:
            self.pinned.discard(path)
        else:
            self.pinned.add(path)
        self._save_pinned()
        self.sidebar.set_pinned(self.pinned)
        if self.folder:
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                self.current,
            )

    def _on_sort_order_changed(self, sort_by: str) -> None:
        self.sort_by = sort_by
        self.settings.setValue("sortOrder", sort_by)

    def _rename_pane(self, pane: DocumentPane) -> None:
        if pane.current and not self.sidebar.is_renaming():
            self._ensure_sidebar_visible()
            self.sidebar.start_rename(pane.current)

    def _rename_current(self) -> None:
        self._rename_pane(self.active_pane)

    def _update_paths_after_relocate(self, old_path: Path, new_path: Path, was_dir: bool) -> None:
        """Atualiza referências de notas fixadas, flashcards e painéis abertos após renomear ou mover."""
        for pane in self._panes():
            pane.relocate_view_state(old_path, new_path)
        old_rel = self._relative_source_path(old_path)
        new_rel = self._relative_source_path(new_path)
        if old_rel and new_rel:
            self.flashcards_view.store.relocate_source_paths(old_rel, new_rel, is_dir=was_dir)
        if old_path in self.pinned:
            self.pinned.discard(old_path)
            self.pinned.add(new_path)
            self._save_pinned()
            self.sidebar.set_pinned(self.pinned)
        elif was_dir:
            updated_pins: set[Path] = set()
            for p in self.pinned:
                if p.is_relative_to(old_path):
                    updated_pins.add(new_path / p.relative_to(old_path))
                else:
                    updated_pins.add(p)
            self.pinned = updated_pins
            self._save_pinned()
            self.sidebar.set_pinned(self.pinned)

        for pane in self._panes():
            pane.tab_bar.relocate_path(old_path, new_path, is_dir=was_dir)
            pane.relocate_tab_cache(old_path, new_path, is_dir=was_dir)
        for pane in self._open_panes():
            if pane.current == old_path:
                self._retarget_pane(pane, new_path)
            elif was_dir and pane.current and pane.current.is_relative_to(old_path):
                self._retarget_pane(pane, new_path / pane.current.relative_to(old_path))
        self._save_workspace_tabs()

    def _retarget_pane(self, pane: DocumentPane, new_path: Path) -> None:
        """Atualiza o item aberto em `pane` (nota, desenho ou PDF) após renomear/mover."""
        pane.current = new_path
        if storage.is_paged_document(new_path):
            companion = storage.pdf_annotation_path(new_path)
            if companion.is_file():
                try:
                    pane.drawing_view.load_file(companion)
                except (OSError, DrawingFormatError):
                    pane.drawing_view.set_path(companion)
            else:
                pane.drawing_view.set_path(companion)
        elif storage.is_drawing(new_path):
            pane.drawing_view.set_path(new_path)
        else:
            pane.editor.set_doc_id(new_path)
            pane.editor.set_base_dir(new_path.parent)
        title = self._format_title(new_path)
        pane.set_header_title(title)
        if pane is self.active_pane:
            self.title_label.setText(title)
            self.command_bar.set_document_title(title)
        if pane is self.left_pane:
            self.settings.setValue("lastNote", str(new_path))

    def _retarget_current(self, new_path: Path) -> None:
        self._retarget_pane(self.active_pane, new_path)

    def _release_paged_handles(self, path: Path) -> None:
        """Fecha handles de documentos paginados abertos (evita WinError 32 no Windows).

        Chamado antes de renomear, mover ou excluir `path`; o cache reabre sob demanda.
        """
        if path.is_dir() or storage.is_paged_document(path):
            for pane in self._panes():
                pane.release_paged_handles()

    def rename_note(self, path: Path, new_name: str) -> None:
        def do_rename() -> None:
            was_dir = path.is_dir()
            self._release_paged_handles(path)
            try:
                new_path = storage.rename_note(path, new_name)
            except storage.NoteError as exc:
                QMessageBox.information(self, i18n.tr("dialog.rename.title"), str(exc))
                self._refresh_list()
                return
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    i18n.tr("dialog.rename.title"),
                    i18n.tr("dialog.rename.error_body", error=exc),
                )
                self._refresh_list()
                return

            self._update_paths_after_relocate(path, new_path, was_dir)
            self._sync_watcher()
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                self.current,
            )

        self._flush_then(do_rename)

    def move_item(self, path: Path, target_dir: Path) -> None:
        def do_move() -> None:
            was_dir = path.is_dir()
            self._release_paged_handles(path)
            try:
                new_path = storage.move_item(path, target_dir)
            except storage.NoteError as exc:
                QMessageBox.information(self, i18n.tr("dialog.move.title"), str(exc))
                self._refresh_list()
                return
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    i18n.tr("dialog.move.title"),
                    i18n.tr("dialog.move.error_body", error=exc),
                )
                self._refresh_list()
                return

            self._update_paths_after_relocate(path, new_path, was_dir)
            self._sync_watcher()
            self.sidebar.set_notes(
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned),
                self.current,
            )

        self._flush_then(do_move)

    def _after_rename_editing(self) -> None:
        self._focus_active_surface()

    def _build_delete_dialog(self, path: Path) -> tuple[QMessageBox, QPushButton]:
        is_dir = path.is_dir()
        label = path.name if is_dir else path.stem
        if is_dir:
            title_key = "dialog.delete.title_folder"
            info_key = "dialog.delete.info_folder"
        elif storage.is_paged_document(path):
            has_companion = storage.pdf_annotation_path(path).exists()
            if storage.is_pdf(path):
                title_key = "dialog.delete.title_pdf"
                info_key = (
                    "dialog.delete.info_pdf_with_notes"
                    if has_companion
                    else "dialog.delete.info_pdf"
                )
            else:
                title_key = "dialog.delete.title_ebook"
                info_key = (
                    "dialog.delete.info_ebook_with_notes"
                    if has_companion
                    else "dialog.delete.info_ebook"
                )
        elif storage.is_infinite_drawing(path):
            title_key = "dialog.delete.title_infinite"
            info_key = "dialog.delete.info_infinite"
        elif storage.is_drawing(path):
            title_key = "dialog.delete.title_drawing"
            info_key = "dialog.delete.info_drawing"
        elif path.suffix.lower() == ".md":
            title_key = "dialog.delete.title_note"
            info_key = "dialog.delete.info_note"
        else:
            title_key = "dialog.delete.title_item"
            info_key = "dialog.delete.info_item"

        box = QMessageBox(self)
        box.setWindowTitle(i18n.tr(title_key))
        box.setIcon(QMessageBox.Icon.NoIcon)
        box.setText(i18n.tr("dialog.delete.question", name=label))
        box.setInformativeText(i18n.tr(info_key))
        delete_btn = box.addButton(
            i18n.tr("dialog.delete.confirm"), QMessageBox.ButtonRole.DestructiveRole
        )
        box.addButton(i18n.tr("dialog.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(delete_btn)
        return box, delete_btn

    def delete_note(self, path: Path) -> None:
        is_dir = path.is_dir()
        box, delete_btn = self._build_delete_dialog(path)
        box.exec()
        if box.clickedButton() is not delete_btn:
            return

        def do_delete() -> None:
            notes = (
                storage.list_notes(self.folder, sort_by=self.sort_by, pinned=self.pinned)
                if self.folder
                else []
            )
            neighbor = None
            if not is_dir and path in notes:
                i = notes.index(path)
                rest = notes[:i] + notes[i + 1:]
                if rest:
                    neighbor = rest[min(i, len(rest) - 1)]
            self._release_paged_handles(path)
            try:
                storage.delete_note(path)
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    i18n.tr("dialog.delete.error_title"),
                    i18n.tr("dialog.delete.error_body", error=exc),
                )
                return

            if path in self.pinned:
                self.pinned.discard(path)
                self._save_pinned()
                self.sidebar.set_pinned(self.pinned)

            affected_panes: list[DocumentPane] = []
            for pane in self._open_panes():
                pane.tab_bar.remove_matching(path, is_dir=is_dir)
                pane.invalidate_tab_cache(path, is_dir=is_dir)
                if pane.current == path or (
                    is_dir and pane.current is not None and pane.current.is_relative_to(path)
                ):
                    pane.current = None
                    affected_panes.append(pane)

            self._sync_watcher()
            remaining = storage.list_notes(
                self.folder, sort_by=self.sort_by, pinned=self.pinned
            )
            self.sidebar.set_notes(remaining, self.current)
            for pane in affected_panes:
                next_tab = pane.tab_bar.active_path()
                if next_tab is not None and next_tab.exists():
                    self._load(next_tab, pane=pane)
                elif pane is self.left_pane:
                    target = (
                        neighbor
                        if (neighbor and neighbor.exists())
                        else (remaining[0] if remaining else None)
                    )
                    if target:
                        self._load(target, pane=pane)
                    else:
                        self._show_empty(pane=pane)
                else:
                    self._show_empty(pane=pane)
            self._save_workspace_tabs()

        self._flush_then(do_delete)

    # ------------------------------------------------------------------ #
    # Barras laterais retráteis (esquerda e direita)                     #
    # ------------------------------------------------------------------ #

    def _sidebar_visible(self) -> bool:
        sizes = self.splitter.sizes()
        return not self.sidebar.isHidden() and (
            not self.isVisible() or (bool(sizes) and sizes[0] > 0)
        )

    def toggle_sidebar(self) -> None:
        self._set_sidebar_visible(not self._sidebar_visible())

    def _ensure_sidebar_visible(self) -> None:
        if not self._sidebar_visible():
            self._set_sidebar_visible(True)

    def _set_sidebar_visible(self, show: bool) -> None:
        sizes = self.splitter.sizes()
        total = max(sum(sizes), self.width())
        right_w = (
            (sizes[2] if (len(sizes) > 2 and sizes[2] > 0) else self._right_sidebar_width)
            if self._right_sidebar_visible()
            else 0
        )
        if not show:
            current_w = sizes[0] if sizes else 0
            if current_w >= self.sidebar.minimumWidth():
                self._sidebar_width = current_w
            self.setUpdatesEnabled(False)
            self.sidebar.hide()
            self.splitter.setSizes([0, max(total - right_w, 1), right_w])
            self.setUpdatesEnabled(True)
            self._focus_active_surface()
        else:
            w = max(self._sidebar_width, self.sidebar.minimumWidth(), DEFAULT_SIDEBAR_WIDTH)
            self.setUpdatesEnabled(False)
            self.sidebar.show()
            self.splitter.setSizes([w, max(total - w - right_w, 1), right_w])
            self.setUpdatesEnabled(True)

    def _right_sidebar_visible(self) -> bool:
        sizes = self.splitter.sizes()
        return not self.right_sidebar.isHidden() and (
            not self.isVisible() or (len(sizes) > 2 and sizes[2] > 0)
        )

    def toggle_right_sidebar(self) -> None:
        self._set_right_sidebar_visible(not self._right_sidebar_visible())

    def _ensure_right_sidebar_visible(self) -> None:
        if not self._right_sidebar_visible():
            self._set_right_sidebar_visible(True)

    def focus_right_task_input(self) -> None:
        self._ensure_right_sidebar_visible()
        self.right_sidebar.focus_task_input()

    def _update_right_sidebar_toggle_tooltip(self, visible: bool | None = None) -> None:
        is_vis = self._right_sidebar_visible() if visible is None else bool(visible)
        key = (
            "topbar.right_sidebar_collapse_tooltip"
            if is_vis
            else "topbar.right_sidebar_expand_tooltip"
        )
        self.right_toggle_btn.setToolTip(i18n.tr(key, or_sep=i18n.tr("shortcut.or")))

    def _set_right_sidebar_visible(self, show: bool) -> None:
        sizes = self.splitter.sizes()
        total = max(sum(sizes), self.width())
        left_w = sizes[0] if self._sidebar_visible() else 0
        if not show:
            current_w = sizes[2] if len(sizes) > 2 else 0
            if current_w >= self.right_sidebar.minimumWidth():
                self._right_sidebar_width = current_w
            self.setUpdatesEnabled(False)
            self.right_sidebar.hide()
            self.splitter.setSizes([left_w, max(total - left_w, 1), 0])
            self.setUpdatesEnabled(True)
            self._focus_active_surface()
        else:
            self._clear_pomodoro_alert()
            w = max(
                self._right_sidebar_width,
                self.right_sidebar.minimumWidth(),
                DEFAULT_RIGHT_SIDEBAR_WIDTH,
            )
            self.setUpdatesEnabled(False)
            self.right_sidebar.show()
            self.splitter.setSizes([left_w, max(total - left_w - w, 1), w])
            self.setUpdatesEnabled(True)
        self.settings.setValue("ui/right_sidebar_collapsed", not show)
        self.settings.setValue("rightSidebarVisible", show)
        self._update_right_sidebar_toggle_tooltip(show)

    def _current_pomodoro_target(self) -> str:
        if self._active_tab == TAB_FLASHCARDS:
            deck_id = self.flashcards_view.active_deck_id
            if deck_id is not None:
                deck = self.flashcards_view.store.get_deck(deck_id)
                if deck is not None and deck.name.strip():
                    return deck.name.strip()
            if self.flashcards_view.is_unified_study:
                return "Flashcards"
        current_path = self.active_pane.current
        if current_path is not None:
            if self.folder is not None:
                try:
                    rel = current_path.resolve().relative_to(self.folder.resolve())
                    return rel.with_suffix("").as_posix()
                except ValueError:
                    pass
            return current_path.stem or DEFAULT_TARGET
        return DEFAULT_TARGET

    def _on_pomodoro_phase_finished(self, finished_mode: str, completed_cycles: int) -> None:
        if finished_mode == MODE_FOCUS:
            duration_minutes = self.right_sidebar.pomodoro_duration_minutes(MODE_FOCUS)
            self.pomodoro_log.record_focus_session(
                duration_minutes=duration_minutes,
                target=self._current_pomodoro_target(),
            )
            self.calendar_view.refresh_study_summary()
            self.today_view.refresh()
            unit = "ciclo" if completed_cycles == 1 else "ciclos"
            msg = f"Pomodoro concluído ({completed_cycles} {unit}) — hora de uma pausa!"
        else:
            msg = "Pausa concluída — pronto para voltar ao foco!"
        self.statusBar().showMessage(msg, 6000)
        self.right_toggle_btn.setProperty("pomodoroAlert", True)
        style = self.right_toggle_btn.style()
        if style is not None:
            style.unpolish(self.right_toggle_btn)
            style.polish(self.right_toggle_btn)
        self.right_toggle_btn.update()
        self._pomodoro_alert_timer.start()

    def _on_pomodoro_tick(self, _mode: str, _remaining: int, running: bool) -> None:
        if running and bool(self.right_toggle_btn.property("pomodoroAlert")):
            self._clear_pomodoro_alert()

    def _clear_pomodoro_alert(self) -> None:
        self._pomodoro_alert_timer.stop()
        if not bool(self.right_toggle_btn.property("pomodoroAlert")):
            return
        self.right_toggle_btn.setProperty("pomodoroAlert", False)
        style = self.right_toggle_btn.style()
        if style is not None:
            style.unpolish(self.right_toggle_btn)
            style.polish(self.right_toggle_btn)
        self.right_toggle_btn.update()

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        sizes = self.splitter.sizes()
        if self.sidebar.isVisible() and sizes and sizes[0] >= self.sidebar.minimumWidth():
            self._sidebar_width = sizes[0]
        if (
            self.right_sidebar.isVisible()
            and len(sizes) > 2
            and sizes[2] >= self.right_sidebar.minimumWidth()
        ):
            self._right_sidebar_width = sizes[2]

    def _update_toggle_icon(self) -> None:
        p = theme.palette(self.theme_name)
        is_dark = theme.is_dark_theme(self.theme_name)
        active_accent = "#7B98BA" if is_dark else p.accent
        action_color = p.muted if is_dark else p.text
        self.toggle_btn.setIcon(icons.icon("sidebar", action_color, size=16))
        self.command_bar.apply_theme(p)
        self.right_toggle_btn.setIcon(icons.icon("sidebar_right", action_color, size=16))
        self.toc_btn.setIcon(icons.icon("toc", action_color, size=15))
        self.source_btn.setIcon(
            icons.icon("code", active_accent if self.source_btn.isChecked() else action_color, size=15)
        )
        self.export_btn.setIcon(icons.icon("download", action_color, size=15))
        self.create_card_btn.setIcon(icons.icon("flashcards", action_color, size=15))
        self.split_btn.setIcon(
            icons.icon(
                "split_horizontal",
                active_accent if self.split_btn.isChecked() else action_color,
                size=15,
            )
        )
        self.find_prev_btn.setIcon(icons.icon("chevron_up", action_color))
        self.find_next_btn.setIcon(icons.icon("chevron_down", action_color))
        self.find_close_btn.setIcon(icons.icon("close", action_color))

    # ------------------------------------------------------------------ #
    # Tema e zoom                                                        #
    # ------------------------------------------------------------------ #

    def set_theme(self, theme_name: str) -> None:
        target = theme_name if theme_name in theme.PALETTES else theme.LIGHT
        if target == self.theme_name:
            return
        self.theme_name = target
        self.settings.setValue("theme", self.theme_name)
        self._apply_theme()

    def toggle_theme(self) -> None:
        self.set_theme(theme.DARK if self.theme_name == theme.LIGHT else theme.LIGHT)

    def _set_pen_cursor_style(self, style: str) -> None:
        self.left_pane.set_pen_cursor_style(style, persist=True)
        self.right_pane.set_pen_cursor_style(style, persist=False)

    def _set_default_paper_color(self, color: str) -> None:
        self.left_pane.set_default_paper_color_preference(color, persist=True)
        self.right_pane.set_default_paper_color_preference(color, persist=False)

    def _set_minimap_visible(self, visible: bool) -> None:
        self.left_pane.set_minimap_visible(visible, persist=True)
        self.right_pane.set_minimap_visible(visible, persist=False)

    def set_language(self, language: str) -> None:
        self.language = i18n.set_language(language)
        self.settings.setValue(i18n.SETTINGS_LANGUAGE_KEY, self.language)
        self.retranslate_ui()

    # ------------------------------------------------------------------ #
    # Conhecimento conectado (LinkIndex, Backlinks e Grafo)              #
    # ------------------------------------------------------------------ #

    def _node_id_for_path(self, path: Path | None) -> str | None:
        if path is None or self.folder is None or is_graph_tab_path(path):
            return None
        try:
            rel = path.resolve().relative_to(self.folder.resolve())
        except (ValueError, OSError):
            return None
        return rel.as_posix()

    def _path_for_node_id(self, node_id: str) -> Path | None:
        node = self.link_index.get_node(node_id)
        if node is not None and node.path is not None:
            return node.path
        if self.folder is None:
            return None
        cand = (self.folder / node_id).resolve()
        if cand.is_file():
            return cand
        return None

    def _active_document_node_id(self) -> str | None:
        if self.active_pane.current is not None and not is_graph_tab_path(self.active_pane.current):
            return self._node_id_for_path(self.active_pane.current)
        peer = self._peer_pane(self.active_pane)
        if self.is_split_open and peer.current is not None and not is_graph_tab_path(peer.current):
            return self._node_id_for_path(peer.current)
        return None

    def _push_link_targets_to_editors(self) -> None:
        targets = self.link_index.all_linkable_targets()
        for pane in self._open_panes():
            if pane.is_initialized and hasattr(pane.editor, "set_link_targets"):
                pane.editor.set_link_targets(targets)

    def _on_graph_mode_changed(self, _pane: DocumentPane, _mode: str) -> None:
        self._sync_connected_knowledge()

    def _sync_connected_knowledge(self, *, refresh_index: bool = False) -> None:
        if refresh_index:
            self.link_index.refresh()
        self._push_link_targets_to_editors()

        active_nid = self._active_document_node_id()
        active_is_graph = self.active_pane.is_graph()

        # Sincroniza abas de grafo abertas (título dinâmico na aba e CommandBar)
        for pane in self._open_panes():
            if not pane.is_initialized or pane._graph_view is None:
                continue
            gv = pane._graph_view
            gv.set_index(self.link_index)
            if gv.mode == MODE_LOCAL:
                if active_nid is not None:
                    gv.set_center_node(active_nid)
                center_id = gv.center_node_id
                center_node = self.link_index.get_node(center_id) if center_id else None
                label = (
                    i18n.tr("graph.tab_local", title=center_node.title)
                    if center_node is not None
                    else i18n.tr("graph.local_title")
                )
            else:
                label = i18n.tr("graph.tab_global")
            if pane.current is not None and is_graph_tab_path(pane.current):
                pane.tab_bar.set_tab_label(pane.current, label)
                pane.set_header_title(label)
                if pane is self.active_pane:
                    self.title_label.setText(label)
                    self.command_bar.set_document_title(label)

        # Painel de Conexões: mantém o nó em modo Local ou exibe Resumo do Cofre no Grafo Global
        panel_nid = active_nid
        if active_is_graph and panel_nid is None and self.active_pane._graph_view is not None:
            gv = self.active_pane._graph_view
            if gv.mode == MODE_LOCAL and gv.center_node_id and self.link_index.get_node(gv.center_node_id) is not None:
                panel_nid = gv.center_node_id

        self.right_sidebar.backlinks_panel.set_document(
            panel_nid,
            self.link_index,
            graph_active=active_is_graph,
        )

        # Indicador discreto de backlinks na barra superior da nota
        if active_nid is not None and not active_is_graph:
            count = len(self.link_index.backlinks(active_nid))
            if count == 0:
                self.backlinks_count_btn.hide()
            else:
                key = "connections.count.singular" if count == 1 else "connections.count.plural"
                self.backlinks_count_btn.setText(i18n.tr(key, count=count))
                self.backlinks_count_btn.setToolTip(i18n.tr("connections.footer_tooltip"))
                self.backlinks_count_btn.show()
        else:
            self.backlinks_count_btn.hide()

    def open_graph(
        self,
        *,
        mode: str = MODE_LOCAL,
        to_side: bool = False,
        tag_filter: str | None = None,
        pane: DocumentPane | None = None,
    ) -> None:
        """Abre o Grafo Local ou Global como aba no painel ativo ou em Split View."""
        if self._active_tab != TAB_NOTES:
            self.set_active_tab(TAB_NOTES)
        norm_mode = MODE_GLOBAL if mode == MODE_GLOBAL else MODE_LOCAL
        graph_path = GRAPH_GLOBAL_TAB_PATH if norm_mode == MODE_GLOBAL else GRAPH_LOCAL_TAB_PATH

        if to_side:
            if not self.is_split_open:
                self.open_split_view(path=graph_path, focus_right=True)
                if tag_filter:
                    self.right_pane.graph_view.set_filter(f"#{tag_filter}")
                return
            target = self.right_pane
        else:
            target = pane if pane is not None else self.active_pane

        if target is self.right_pane and not self.is_split_open:
            self.open_split_view(path=graph_path, focus_right=True)
            if tag_filter:
                self.right_pane.graph_view.set_filter(f"#{tag_filter}")
            return

        target.ensure_initialized()
        active_nid = self._active_document_node_id()
        target.current = graph_path
        target.set_read_only(False)
        target.tab_bar.add_or_activate(graph_path)
        target.tab_bar.set_dirty(graph_path, False)

        gv = target.graph_view
        gv.set_index(self.link_index)
        gv.set_mode(norm_mode)
        if norm_mode == MODE_LOCAL and active_nid is not None:
            gv.set_center_node(active_nid, force=True)
        if tag_filter is not None:
            gv.set_filter(f"#{tag_filter}" if tag_filter else "")

        title = (
            i18n.tr("graph.tab_global")
            if norm_mode == MODE_GLOBAL
            else (
                i18n.tr("graph.tab_local", title=self.link_index.get_node(active_nid).title)
                if active_nid and self.link_index.get_node(active_nid) is not None
                else i18n.tr("graph.local_title")
            )
        )
        target.tab_bar.set_tab_label(graph_path, title)
        target.set_header_title(title)
        target.show_surface()
        if target is self.active_pane:
            self.title_label.setText(title)
            self.command_bar.set_document_title(title)
        self._sync_connected_knowledge()

    def toggle_backlinks_panel(self) -> None:
        """Abre/alterna o painel de Conexões (Backlinks) na barra lateral direita."""
        if (
            self._right_sidebar_visible()
            and self.right_sidebar.active_tool == TOOL_CONNECTIONS
        ):
            self._set_right_sidebar_visible(False)
            return
        self.right_sidebar.set_active_tool(TOOL_CONNECTIONS)
        self._set_right_sidebar_visible(True)
        self._sync_connected_knowledge()

    def _on_graph_node_open(self, pane: DocumentPane, node_id: str) -> None:
        path = self._path_for_node_id(node_id)
        if path is None:
            return
        target = self.left_pane if (self.is_split_open and pane.is_graph() and pane is self.right_pane) else pane
        if target.is_graph() and self.is_split_open:
            target = self._peer_pane(target)
        self.set_active_pane(target, sync_sidebar=False)
        self.open_note(path, focus=True, pane=target)

    def _on_graph_node_open_to_side(self, _pane: DocumentPane, node_id: str) -> None:
        path = self._path_for_node_id(node_id)
        if path is None:
            return
        self.open_note_to_side(path, focus=True)

    def _on_graph_ghost_create(self, pane: DocumentPane, _node_id: str, title: str) -> None:
        target = self.left_pane if (self.is_split_open and pane.is_graph() and pane is self.right_pane) else pane
        self._on_note_link_clicked(target, title)

    def _on_tag_clicked(self, _pane: DocumentPane, tag: str) -> None:
        clean = (tag or "").lstrip("#").strip()
        if not clean:
            return
        self.open_graph(mode=MODE_GLOBAL, to_side=False, tag_filter=clean)

    def retranslate_ui(self) -> None:
        self.today_tab_btn.setText(i18n.tr("nav.today").lower())
        self.today_tab_btn.setToolTip(i18n.tr("nav.today_tooltip"))
        self.notes_tab_btn.setText(i18n.tr("nav.notes").lower())
        self.notes_tab_btn.setToolTip(i18n.tr("nav.notes_tooltip"))
        self.calendar_tab_btn.setText(i18n.tr("nav.calendar").lower())
        self.calendar_tab_btn.setToolTip(i18n.tr("nav.calendar_tooltip"))
        self.flashcards_tab_btn.setText(i18n.tr("nav.flashcards").lower())
        self.flashcards_tab_btn.setToolTip(i18n.tr("nav.flashcards_tooltip"))

        self.command_bar.retranslate_ui()
        self.quick_switcher.retranslate_ui()

        self.toggle_btn.setToolTip(i18n.tr("topbar.left_sidebar_tooltip"))
        self.backlinks_count_btn.setToolTip(i18n.tr("connections.footer_tooltip"))
        self.create_card_btn.setText("")
        self.create_card_btn.setToolTip(i18n.tr("topbar.create_card_tooltip"))
        self.toc_btn.setToolTip(i18n.tr("topbar.toc_tooltip"))
        self.source_btn.setToolTip(i18n.tr("topbar.source_tooltip"))
        self.export_btn.setToolTip(i18n.tr("topbar.export_tooltip"))
        self.split_btn.setToolTip(
            i18n.tr("topbar.split_open_tooltip")
            if self.is_split_open
            else i18n.tr("topbar.split_closed_tooltip")
        )
        self._update_right_sidebar_toggle_tooltip()
        self.find_input.setPlaceholderText(i18n.tr("topbar.find_placeholder"))
        self.find_prev_btn.setToolTip(i18n.tr("topbar.find_prev_tooltip"))
        self.find_next_btn.setToolTip(i18n.tr("topbar.find_next_tooltip"))
        self.find_close_btn.setToolTip(i18n.tr("topbar.find_close_tooltip"))

        self.sidebar.retranslate_ui()
        self.right_sidebar.retranslate_ui()
        self.today_view.retranslate_ui(self.language)
        self.calendar_view.retranslate_ui()
        self.flashcards_view.retranslate_ui()
        self._modal_overlay.retranslate_ui()
        self._settings_overlay.retranslate_ui(self.language)
        self._onboarding_overlay.retranslate_ui(self.language)
        for pane in self._panes():
            if pane.is_initialized:
                pane.retranslate_ui()
                pane.drawing_view.retranslate_ui()
        if self.active_pane.current is not None and self.active_pane.is_drawing():
            self._refresh_pane_status_after_mode_change(self.active_pane)
        self._sync_connected_knowledge()
        self._balance_topbar()

    def open_settings(self, *, tab: str | None = None) -> None:
        if self._settings_overlay.is_open and tab is None:
            self._settings_overlay.dismiss()
            return
        self._settings_overlay.open_settings(
            theme_name=self.theme_name,
            language=self.language,
            pen_cursor=self.drawing_view.pen_cursor_style,
            default_paper_color=self.drawing_view.default_paper_color,
            minimap_visible=self.drawing_view.minimap_user_visible,
            pomodoro_sound_enabled=self.right_sidebar.is_pomodoro_sound_enabled,
            profile=self.profile_store.profile,
            pomodoro_focus_minutes=self.right_sidebar.pomodoro_duration_minutes(MODE_FOCUS),
            tab=tab,
        )

    def _apply_theme(self) -> None:
        p = theme.palette(self.theme_name)
        app = QApplication.instance()
        app.setPalette(theme.qpalette(p))
        app.setStyleSheet(theme.stylesheet(p))
        if hasattr(self, "_tooltip_controller"):
            self._tooltip_controller.apply_theme(p)
            self._tooltip_controller.attach_tree(self)
        self.sidebar.apply_theme(p, theme.is_dark_theme(self.theme_name))
        self.right_sidebar.apply_theme(p)
        self.today_view.apply_theme(p)
        self.calendar_view.apply_theme(p)
        self.flashcards_view.apply_theme(p)
        self._modal_overlay.apply_theme(p)
        self._settings_overlay.apply_theme(p)
        self._onboarding_overlay.apply_theme(p)
        for pane in self._panes():
            pane.apply_theme(self.theme_name, p)
        self._update_toggle_icon()

    def _zoom(self, delta: float | None) -> None:
        if (
            self._active_tab == TAB_FLASHCARDS
            and self.flashcards_view.is_studying
            and self.flashcards_view.current_card is not None
            and self.flashcards_view.is_scratchpad_enabled
        ):
            if delta is None:
                self.flashcards_view.scratchpad.reset_view()
            elif delta > 0:
                self.flashcards_view.scratchpad.zoom_in()
            else:
                self.flashcards_view.scratchpad.zoom_out()
            return
        pane = self.active_pane
        if self._active_tab == TAB_NOTES and pane.is_drawing():
            if delta is None:
                pane.drawing_view.reset_zoom()
            else:
                pane.drawing_view.zoom_by(1.0 + delta)
            return
        factor = 1.0 if delta is None else pane.zoom_factor + delta
        factor = round(min(max(factor, 0.6), 2.0), 2)
        pane.set_zoom_factor(factor)
        if pane is self.left_pane:
            self.settings.setValue("zoom", factor)

    # ------------------------------------------------------------------ #
    # Encerramento                                                       #
    # ------------------------------------------------------------------ #

    def _save_ui_state(self) -> None:
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("sidebarVisible", self._sidebar_visible())
        self.settings.setValue("sidebarWidth", self._sidebar_width)
        right_visible = self._right_sidebar_visible()
        self.settings.setValue("ui/right_sidebar_collapsed", not right_visible)
        self.settings.setValue("rightSidebarVisible", right_visible)
        self.settings.setValue("rightSidebarWidth", self._right_sidebar_width)
        self._save_workspace_tabs()
        self.settings.sync()

    def cleanup(self) -> None:
        """Executa teardown síncrono e idempotente de timers, sinais globais e WebEngine."""
        if getattr(self, "_cleaned_up", False):
            return
        self._cleaned_up = True
        self._closing = True
        self._cancel_passive_sync()
        for timer_attr in (
            "_refresh_timer",
            "_file_reload_timer",
            "_passive_sync_timer",
            "_pomodoro_alert_timer",
            "_close_fallback_timer",
        ):
            timer = getattr(self, timer_attr, None)
            if timer is not None:
                try:
                    timer.stop()
                except RuntimeError:
                    pass
        app = QApplication.instance()
        if app is not None:
            try:
                app.focusChanged.disconnect(self._on_app_focus_changed)
            except (RuntimeError, TypeError):
                pass
        if hasattr(self, "today_view"):
            self.today_view.flush_scratchpad()
        if hasattr(self, "activity_tracker"):
            self.activity_tracker.flush()
        if hasattr(self, "_tooltip_controller"):
            self._tooltip_controller.hide_tooltip()
        if hasattr(self, "_settings_overlay"):
            self._settings_overlay.cleanup()
        if hasattr(self, "_onboarding_overlay"):
            self._onboarding_overlay.cleanup()
        for pane in self._panes():
            pane.cleanup()
        if hasattr(self, "flashcards_view"):
            self.flashcards_view.cleanup()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._closing:
            self.cleanup()
            event.accept()
            return
        event.ignore()
        self._save_ui_state()

        def finish() -> None:
            if getattr(self, "_cleaned_up", False):
                return
            self.cleanup()
            self.close()

        self._flush_then(finish)
        if not self._closing:
            fallback = getattr(self, "_close_fallback_timer", None)
            if fallback is None:
                fallback = QTimer(self)
                fallback.setSingleShot(True)
                self._close_fallback_timer = fallback
            try:
                fallback.timeout.disconnect()
            except (RuntimeError, TypeError):
                pass
            fallback.timeout.connect(finish)
            fallback.start(1500)
