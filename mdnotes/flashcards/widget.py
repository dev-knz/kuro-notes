"""Interface da aba Flashcards (Tela de Baralhos + Tela de Estudo SM-2)."""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeyEvent, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons
from ..flashcard_scratchpad import (
    SCRATCHPAD_COLOR_KEYS,
    TOOL_ERASER,
    TOOL_PEN,
    FlashcardScratchpad,
    resolve_scratchpad_colors,
)
from ..theme import BLUE, LIGHT, PALETTES, Palette, create_mono_font, is_dark_theme
from .browser import DECK_META_ROLE, CardBrowserWidget, DeckRowMeta, DeckTableItemDelegate
from .formatting import has_card_formatting, render_card_html
from .overlay import FlashcardModalOverlay
from .scheduler import (
    RATING_KEYS,
    Rating,
    preview_intervals,
    shuffle_study_queue,
)
from .store import Card, Deck, FlashcardStore, FlashcardStoreError
from .transfer import (
    export_decks,
    format_export_summary,
    format_import_summary,
    import_decks,
    parse_import_file,
    suggest_export_filename,
)

if TYPE_CHECKING:
    from ..study_stats import DeckMasteryStat

STUDY_LEARN_AHEAD_MINUTES = 20
STUDY_IMAGE_MAX_HEIGHT = 340
MAX_DECKS_CONTENT_WIDTH = 1020
DECK_ROW_HEIGHT = 64

_RATE_BTN_OBJECT_NAMES: dict[Rating, str] = {
    Rating.AGAIN: "FlashcardsRateAgain",
    Rating.HARD: "FlashcardsRateHard",
    Rating.GOOD: "FlashcardsRateGood",
    Rating.EASY: "FlashcardsRateEasy",
}


def _create_editorial_heading_font(pixel_size: int = 34) -> QFont:
    """Cria fonte serifada editorial vertical idêntica ao cabeçalho do Calendário."""
    from ..stats_widgets import resolve_editorial_serif_family

    font = QFont(resolve_editorial_serif_family())
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setWeight(QFont.Weight.Normal)
    font.setItalic(False)
    font.setPixelSize(pixel_size)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.35)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _make_solid_play_pixmap(color_hex: str, size: int = 10) -> QPixmap:
    """Desenha um triângulo de play preenchido nítido em HiDPI via QPainter."""
    px = QPixmap(size * 2, size * 2)
    px.setDevicePixelRatio(2.0)
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    s = float(size)
    tri = QPolygonF([QPointF(s * 0.25, s * 0.18), QPointF(s * 0.85, s * 0.5), QPointF(s * 0.25, s * 0.82)])
    painter.drawPolygon(tri)
    painter.end()
    return px


def _make_solid_play_icon(color_hex: str) -> QIcon:
    """Retorna QIcon de play preenchido nítido em HiDPI."""
    return QIcon(_make_solid_play_pixmap(color_hex, size=10))


class _SessionProgressBar(QWidget):
    """Microbarra horizontal fina (3px) em azul-ardósia indicando o progresso da sessão de estudo."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FlashcardsSessionProgressBar")
        self._completed: int = 0
        self._total: int = 0
        self._palette: Palette = PALETTES[LIGHT]
        self.setFixedHeight(3)
        self.setMinimumWidth(92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    @property
    def progress_ratio(self) -> float:
        if self._total <= 0:
            return 0.0
        return max(0.0, min(1.0, self._completed / self._total))

    def set_progress(self, completed: int, total: int) -> None:
        self._completed = max(0, int(completed))
        self._total = max(0, int(total))
        self.update()

    def set_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        r = h / 2.0

        is_blue = self._palette.name == BLUE
        is_dark = is_dark_theme(self._palette)
        track = (
            QColor(190, 216, 248, 42)
            if is_blue
            else (QColor(255, 255, 255, 26) if is_dark else QColor(28, 28, 26, 26))
        )
        fill = QColor("#89BBE8" if is_blue else ("#7FA5CC" if is_dark else "#4A6580"))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(0.0, 0.0, w, h, r, r)

        if self._total > 0:
            ratio = self.progress_ratio
            fill_w = w * ratio if ratio > 0.0 else min(10.0, w * 0.12)
            if fill_w > 0.0:
                painter.setBrush(fill)
                painter.drawRoundedRect(0.0, 0.0, min(w, fill_w), h, r, r)
        painter.end()


class _CardImageLabel(QLabel):
    """Exibe imagem do flashcard redimensionada proporcionalmente ao card de estudo."""

    def __init__(self, parent: QWidget | None = None, *, max_height: int = STUDY_IMAGE_MAX_HEIGHT) -> None:
        super().__init__(parent)
        self.setObjectName("FlashcardsStudyImage")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._source_pixmap: QPixmap = QPixmap()
        self._max_height: int = max_height
        self.hide()

    def has_image(self) -> bool:
        return not self._source_pixmap.isNull()

    def clear_image(self) -> None:
        self._source_pixmap = QPixmap()
        super().setPixmap(QPixmap())
        self.setText("")

    def set_image_path(self, path: Path | None, *, missing_text: str | None = None) -> bool:
        fallback = missing_text if missing_text is not None else i18n.tr("flashcards.study.image_missing")
        if path is None or not path.is_file():
            self._source_pixmap = QPixmap()
            super().setPixmap(QPixmap())
            self.setText(fallback)
            return False
        pix = QPixmap(str(path))
        if pix.isNull():
            self._source_pixmap = QPixmap()
            super().setPixmap(QPixmap())
            self.setText(fallback)
            return False
        self._source_pixmap = pix
        self.setText("")
        self.refresh_pixmap()
        return True

    def refresh_pixmap(self, max_width: int | None = None) -> None:
        if self._source_pixmap.isNull():
            return
        avail_w = max_width
        if avail_w is None:
            parent = self.parentWidget()
            avail_w = (parent.width() - 68) if (parent is not None and parent.width() > 140) else 560
        target_w = max(220, min(640, avail_w))
        if (
            self._source_pixmap.width() > target_w
            or self._source_pixmap.height() > self._max_height
        ):
            scaled = self._source_pixmap.scaled(
                target_w,
                self._max_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            scaled = self._source_pixmap
        super().setPixmap(scaled)


class FlashcardsWidget(QWidget):
    """Aba principal de Flashcards com visão de Baralhos e modo de Estudo SM-2."""

    studyFinished = Signal(int)            # deck_id (0 para sessão unificada)
    cardReviewed = Signal(int)             # card_id avaliado na revisão
    openSourceRequested = Signal(Path, int)  # (caminho_absoluto, página_1based_ou_0)

    def __init__(
        self,
        workspace: Path | None = None,
        store: FlashcardStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FlashcardsView")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.store = store if store is not None else FlashcardStore(workspace)
        self._palette: Palette | None = None
        self._decks: list[Deck] = []
        self._active_deck_id: int | None = None
        self._is_unified_study: bool = False
        self._is_difficult_study: bool = False
        self._is_cram_study: bool = False
        self._cram_scope_label: str = ""
        self._cram_total: int = 0
        self._cram_completed: int = 0
        self._session_initial_total: int = 0
        self._session_completed: int = 0
        self._study_queue: list[int] = []
        self._session_preserve_priority: bool = True
        self._current_card: Card | None = None
        self._scratchpad_card_id: int | None = None
        self._current_source_target: tuple[Path, int] | None = None
        self._answer_revealed: bool = False
        self._study_now: datetime | None = None  # opcional para testes determinísticos
        self._study_rng: random.Random | None = None  # opcional para testes determinísticos

        self.overlay = FlashcardModalOverlay(self, store=self.store)

        self._build_ui()
        self._update_scratchpad_color_swatches(PALETTES[LIGHT])
        self._retranslate_scratchpad_ui()
        self._sync_scratchpad_toolbar()
        self.refresh()

    # ------------------------------------------------------------------ #
    # Construção da interface                                            #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.stack = QStackedWidget(self)
        self.decks_page = self._build_decks_page()
        self.study_page = self._build_study_page()
        self.browser_page = CardBrowserWidget(
            store=self.store, overlay=self.overlay, parent=self
        )
        self.browser_page.backRequested.connect(self.show_decks)
        self.browser_page.cardsChanged.connect(self._on_browser_cards_changed)
        self.stack.addWidget(self.decks_page)
        self.stack.addWidget(self.study_page)
        self.stack.addWidget(self.browser_page)
        root_layout.addWidget(self.stack, 1)

        # Toast discreto no rodapé para feedback de importação/exportação
        self.toast_frame = QFrame(self)
        self.toast_frame.setObjectName("FlashcardsToast")
        toast_layout = QHBoxLayout(self.toast_frame)
        toast_layout.setContentsMargins(14, 8, 14, 8)
        toast_layout.setSpacing(8)
        self.toast_label = QLabel("", self.toast_frame)
        self.toast_label.setObjectName("FlashcardsToastLabel")
        toast_layout.addWidget(self.toast_label)
        self.toast_frame.hide()

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.toast_frame.hide)

    def _build_decks_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("FlashcardsDecksPage")
        outer_layout = QHBoxLayout(page)
        outer_layout.setContentsMargins(28, 28, 28, 22)
        outer_layout.setSpacing(0)
        outer_layout.addStretch(1)

        self._decks_container = QWidget(page)
        self._decks_container.setObjectName("FlashcardsDecksContainer")
        self._decks_container.setMaximumWidth(MAX_DECKS_CONTENT_WIDTH)
        self._decks_container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        outer_layout.addWidget(self._decks_container, 100)
        outer_layout.addStretch(1)

        layout = QVBoxLayout(self._decks_container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)

        # Cabeçalho editorial (1 único foco primário à direita)
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 2)
        hdr.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(3)

        self.title_label = QLabel(i18n.tr("flashcards.title"), self._decks_container)
        self.title_label.setObjectName("FlashcardsEditorialTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.title_label.setIndent(0)
        self.title_label.setFont(_create_editorial_heading_font(34))

        self.subtitle_label = QLabel("", self._decks_container)
        self.subtitle_label.setObjectName("FlashcardsSubtitle")
        self.subtitle_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.subtitle_label.setIndent(0)
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)

        self.study_due_btn = QPushButton(
            i18n.tr("flashcards.study_due", count=0), self._decks_container
        )
        self.study_due_btn.setObjectName("FlashcardsStudyDueBtn")
        self.study_due_btn.setFixedHeight(32)
        self.study_due_btn.setIconSize(QSize(10, 10))
        self.study_due_btn.setEnabled(False)
        self.study_due_btn.setCursor(Qt.CursorShape.ArrowCursor)
        self.study_due_btn.setToolTip(i18n.tr("flashcards.study_due_empty_tooltip"))
        self.study_due_btn.clicked.connect(lambda: self.start_unified_study())

        self.new_card_btn = QPushButton(i18n.tr("flashcards.new_card"), self._decks_container)
        self.new_card_btn.setObjectName("FlashcardsHeaderSecondaryBtn")
        self.new_card_btn.setFixedHeight(32)
        self.new_card_btn.setIconSize(QSize(13, 13))
        self.new_card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_card_btn.clicked.connect(lambda: self.prompt_new_card())

        self.browse_cards_btn = QPushButton(
            i18n.tr("flashcards.manage_cards"), self._decks_container
        )
        self.browse_cards_btn.setObjectName("FlashcardsHeaderSecondaryBtn")
        self.browse_cards_btn.setFixedHeight(32)
        self.browse_cards_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_cards_btn.setToolTip(i18n.tr("flashcards.manage_cards_tooltip"))
        self.browse_cards_btn.clicked.connect(lambda: self.show_browser())

        self.header_more_btn = QToolButton(self._decks_container)
        self.header_more_btn.setObjectName("FlashcardsMoreBtn")
        self.header_more_btn.setText("···")
        self.header_more_btn.setFixedSize(32, 32)
        self.header_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.header_more_btn.setToolTip(i18n.tr("flashcards.more_tooltip"))

        self.header_more_menu = QMenu(self.header_more_btn)
        self.header_more_menu.setObjectName("FlashcardsOverflowMenu")

        self.new_deck_action = QAction(i18n.tr("flashcards.new_deck"), self.header_more_menu)
        self.new_deck_action.triggered.connect(self.prompt_new_deck)
        self.header_more_menu.addAction(self.new_deck_action)

        self.free_review_action = QAction(
            i18n.tr("flashcards.free_review.btn"), self.header_more_menu
        )
        self.free_review_action.setEnabled(False)
        self.free_review_action.setToolTip(i18n.tr("flashcards.free_review.tooltip"))
        self.free_review_action.triggered.connect(lambda: self.prompt_free_review())
        self.header_more_menu.addAction(self.free_review_action)

        self.header_more_menu.addSeparator()

        self.import_action = QAction(i18n.tr("flashcards.import"), self.header_more_menu)
        self.import_action.setToolTip(i18n.tr("flashcards.import_tooltip"))
        self.import_action.triggered.connect(self.prompt_import_decks)
        self.header_more_menu.addAction(self.import_action)

        self.export_action = QAction(i18n.tr("flashcards.export"), self.header_more_menu)
        self.export_action.setToolTip(i18n.tr("flashcards.export_tooltip"))
        self.export_action.triggered.connect(lambda: self.prompt_export_decks())
        self.header_more_menu.addAction(self.export_action)

        self.header_more_menu.addSeparator()

        self.stats_action = QAction(i18n.tr("flashcards.stats"), self.header_more_menu)
        self.stats_action.setToolTip(i18n.tr("flashcards.stats_tooltip"))
        self.stats_action.triggered.connect(self.open_statistics)
        self.header_more_menu.addAction(self.stats_action)

        self.header_more_btn.setMenu(self.header_more_menu)

        hdr.addLayout(title_col, 1)
        hdr.addWidget(self.study_due_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.new_card_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.browse_cards_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.header_more_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(hdr)

        # Lista de baralhos
        self.deck_card = QFrame(self._decks_container)
        self.deck_card.setObjectName("FlashcardsDeckCard")
        card_layout = QVBoxLayout(self.deck_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        self.deck_table = QTableWidget(0, 6, self.deck_card)
        self.deck_table.setObjectName("FlashcardsDeckTable")
        self.deck_table.setFrameShape(QFrame.Shape.NoFrame)
        self.deck_table.viewport().setAutoFillBackground(False)
        self._deck_table_delegate = DeckTableItemDelegate(self.deck_table)
        self.deck_table.setItemDelegate(self._deck_table_delegate)
        self.deck_table.setHorizontalHeaderLabels(
            [
                i18n.tr("flashcards.col.deck"),
                i18n.tr("flashcards.col.new"),
                i18n.tr("flashcards.col.learning"),
                i18n.tr("flashcards.col.review"),
                i18n.tr("flashcards.col.total"),
                i18n.tr("flashcards.col.actions"),
            ]
        )
        self.deck_table.verticalHeader().setVisible(False)
        self.deck_table.verticalHeader().setDefaultSectionSize(DECK_ROW_HEIGHT)
        self.deck_table.setShowGrid(False)
        self.deck_table.setAlternatingRowColors(False)
        self.deck_table.setMouseTracking(True)
        self.deck_table.viewport().setMouseTracking(True)
        self.deck_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.deck_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.deck_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.deck_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.deck_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.deck_table.customContextMenuRequested.connect(self._on_deck_table_context_menu)
        self.deck_table.cellDoubleClicked.connect(self._on_deck_row_double_clicked)
        self.deck_table.installEventFilter(self)
        self.deck_table.viewport().installEventFilter(self)

        header = self.deck_table.horizontalHeader()
        header.setFixedHeight(32)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.deck_table.setColumnWidth(col, 88)
            hdr_item = self.deck_table.horizontalHeaderItem(col)
            if hdr_item is not None:
                hdr_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        baralho_hdr = self.deck_table.horizontalHeaderItem(0)
        if baralho_hdr is not None:
            baralho_hdr.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.deck_table.setColumnWidth(5, 148)
        actions_hdr = self.deck_table.horizontalHeaderItem(5)
        if actions_hdr is not None:
            actions_hdr.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )

        self.empty_decks_label = QLabel(
            i18n.tr("flashcards.empty_decks"),
            self.deck_card,
        )
        self.empty_decks_label.setObjectName("EmptyListLabel")
        self.empty_decks_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_decks_label.setMinimumHeight(180)
        self.empty_decks_label.hide()

        card_layout.addWidget(self.deck_table, 1)
        card_layout.addWidget(self.empty_decks_label, 1)
        layout.addWidget(self.deck_card, 1)

        # Rodapé silencioso
        self.footer_label = QLabel(i18n.tr("flashcards.subtitle"), self._decks_container)
        self.footer_label.setObjectName("FlashcardsEditorialFooter")
        self.footer_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.footer_label)

        layout.addSpacerItem(
            QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        )

        return page

    def _build_study_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("FlashcardsStudyPage")
        layout = QVBoxLayout(page)
        self._study_page_layout = layout
        layout.setContentsMargins(28, 18, 28, 22)
        layout.setSpacing(14)

        # Barra superior editorial do estudo (ocultável no modo expandido do rascunho)
        self.study_header_bar = QWidget(page)
        self.study_header_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        top = QHBoxLayout(self.study_header_bar)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(14)

        self.back_btn = QPushButton(i18n.tr("flashcards.decks"), self.study_header_bar)
        self.back_btn.setObjectName("FlashcardsStudyBackBtn")
        self.back_btn.setIconSize(QSize(13, 13))
        self.back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.back_btn.setToolTip(i18n.tr("flashcards.decks_tooltip"))
        self.back_btn.clicked.connect(self.show_decks)

        self.study_deck_label = QLabel("", self.study_header_bar)
        self.study_deck_label.setObjectName("FlashcardsStudyDeckTitle")
        self.study_deck_label.setFont(_create_editorial_heading_font(24))
        self.study_deck_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )

        # Direita: restante + microbarra fina azul-ardósia + pílula Free review + menu "···"
        remaining_col = QVBoxLayout()
        remaining_col.setContentsMargins(0, 0, 0, 0)
        remaining_col.setSpacing(4)

        self.study_remaining_label = QLabel(
            i18n.tr("flashcards.study.remaining_other", count=0), self.study_header_bar
        )
        self.study_remaining_label.setObjectName("FlashcardsStudyRemaining")
        self.study_remaining_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.study_remaining_label.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )

        self.study_progress_bar = _SessionProgressBar(self.study_header_bar)
        remaining_col.addWidget(self.study_remaining_label, 0, Qt.AlignmentFlag.AlignRight)
        remaining_col.addWidget(self.study_progress_bar)

        self.cram_mode_badge = QLabel(
            i18n.tr("flashcards.free_review.badge"), self.study_header_bar
        )
        self.cram_mode_badge.setObjectName("FlashcardsCramBadge")
        self.cram_mode_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.cram_mode_badge.hide()

        self.study_more_btn = QToolButton(self.study_header_bar)
        self.study_more_btn.setObjectName("FlashcardsStudyMoreBtn")
        self.study_more_btn.setText("···")
        self.study_more_btn.setFixedSize(28, 28)
        self.study_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.study_more_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.study_more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.study_more_btn.setToolTip(i18n.tr("flashcards.study.more_tooltip"))

        self.study_more_menu = QMenu(self.study_more_btn)
        self.study_more_menu.setObjectName("FlashcardsOverflowMenu")
        self.delete_card_action = QAction(
            i18n.tr("flashcards.study.delete_card"), self.study_more_menu
        )
        self.delete_card_action.setToolTip(i18n.tr("flashcards.study.delete_card_tooltip"))
        self.delete_card_action.triggered.connect(self.delete_current_card)
        self.study_more_menu.addAction(self.delete_card_action)
        self.study_more_btn.setMenu(self.study_more_menu)

        top.addWidget(self.back_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.study_deck_label, 1, Qt.AlignmentFlag.AlignVCenter)
        top.addLayout(remaining_col)
        top.addWidget(self.cram_mode_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.study_more_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.study_header_bar)

        # Área central do cartão (papel editorial)
        self._study_center_row = QHBoxLayout()
        self._study_center_row.addStretch(1)

        self.study_card_frame = QFrame(page)
        self.study_card_frame.setObjectName("FlashcardsStudyCard")
        self.study_card_frame.setMinimumWidth(420)
        self.study_card_frame.setMaximumWidth(760)
        self.study_card_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        card_scroll = QScrollArea(self.study_card_frame)
        self._study_card_scroll = card_scroll
        card_scroll.setObjectName("FlashcardsCardScroll")
        card_scroll.setFrameShape(QFrame.Shape.NoFrame)
        card_scroll.setWidgetResizable(True)
        card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        card_inner = QWidget()
        card_inner.setObjectName("FlashcardsCardInner")
        inner_layout = QVBoxLayout(card_inner)
        self._card_inner_layout = inner_layout
        inner_layout.setContentsMargins(32, 24, 32, 20)
        inner_layout.setSpacing(10)

        # Topo interno do cartão: FRONT (+ Voltar expandido / badge / tags) à esquerda; Sketch + Edit à direita
        card_hdr = QHBoxLayout()
        card_hdr.setContentsMargins(0, 0, 0, 0)
        card_hdr.setSpacing(8)

        self.expanded_back_btn = QPushButton(i18n.tr("flashcards.decks"), card_inner)
        self.expanded_back_btn.setObjectName("FlashcardsScratchToggleBtn")
        self.expanded_back_btn.setIconSize(QSize(13, 13))
        self.expanded_back_btn.setFixedHeight(26)
        self.expanded_back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expanded_back_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.expanded_back_btn.setToolTip(i18n.tr("flashcards.decks_tooltip"))
        self.expanded_back_btn.clicked.connect(self.show_decks)
        self.expanded_back_btn.hide()

        self.front_face_label = QLabel(i18n.tr("flashcards.front"), card_inner)
        self.front_face_label.setObjectName("FlashcardsCardFaceLabel")

        self.card_deck_badge = QLabel("", card_inner)
        self.card_deck_badge.setObjectName("FlashcardsDeckBadge")
        self.card_deck_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.card_deck_badge.hide()

        self.card_tags_label = QLabel("", card_inner)
        self.card_tags_label.setObjectName("FlashcardsTagBadge")
        self.card_tags_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.card_tags_label.hide()

        self._scratchpad_enabled: bool = True

        self.scratchpad_toggle_btn = QPushButton(
            i18n.tr("flashcards.scratchpad.toggle"), card_inner
        )
        self.scratchpad_toggle_btn.setObjectName("FlashcardsScratchToggleBtn")
        self.scratchpad_toggle_btn.setCheckable(True)
        self.scratchpad_toggle_btn.setChecked(True)
        self.scratchpad_toggle_btn.setIconSize(QSize(13, 13))
        self.scratchpad_toggle_btn.setFixedHeight(26)
        self.scratchpad_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_toggle_btn.toggled.connect(self.set_scratchpad_enabled)

        self.edit_card_btn = QPushButton(i18n.tr("flashcards.edit"), card_inner)
        self.edit_card_btn.setObjectName("FlashcardsCardGhostBtn")
        self.edit_card_btn.setIconSize(QSize(13, 13))
        self.edit_card_btn.setFixedHeight(26)
        self.edit_card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_card_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.edit_card_btn.setToolTip(i18n.tr("flashcards.study.edit_tooltip"))
        self.edit_card_btn.clicked.connect(self.prompt_edit_current_card)

        card_hdr.addWidget(self.expanded_back_btn, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        card_hdr.addWidget(self.front_face_label, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        card_hdr.addWidget(self.card_deck_badge, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        card_hdr.addWidget(self.card_tags_label, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        card_hdr.addStretch(1)
        card_hdr.addWidget(self.scratchpad_toggle_btn, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        card_hdr.addWidget(self.edit_card_btn, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.front_label = QLabel("", card_inner)
        self.front_label.setObjectName("FlashcardsCardPrompt")
        self.front_label.setFont(_create_editorial_heading_font(22))
        self.front_label.setWordWrap(True)
        self.front_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.front_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.front_image_label = _CardImageLabel(card_inner)

        self.back_section = QWidget(card_inner)
        self.back_section.setObjectName("FlashcardsBackSection")
        self.back_section.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        back_sec_lay = QVBoxLayout(self.back_section)
        back_sec_lay.setContentsMargins(0, 0, 0, 0)
        back_sec_lay.setSpacing(6)

        self.answer_divider = QFrame(self.back_section)
        self.answer_divider.setObjectName("FlashcardsScratchDivider")
        self.answer_divider.setFixedHeight(1)
        back_sec_lay.addWidget(self.answer_divider)

        self.back_face_label = QLabel(i18n.tr("flashcards.back"), self.back_section)
        self.back_face_label.setObjectName("FlashcardsCardFaceLabel")
        back_sec_lay.addWidget(self.back_face_label)

        self.back_scroll_area = QScrollArea(self.back_section)
        self.back_scroll_area.setObjectName("FlashcardsBackScroll")
        self.back_scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.back_scroll_area.setWidgetResizable(True)
        self.back_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.back_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.back_scroll_area.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )

        self._back_scroll_content = QWidget()
        self._back_scroll_content.setObjectName("FlashcardsCardInner")
        back_content_lay = QVBoxLayout(self._back_scroll_content)
        back_content_lay.setContentsMargins(0, 0, 4, 0)
        back_content_lay.setSpacing(8)

        self.back_label = QLabel("", self._back_scroll_content)
        self.back_label.setObjectName("FlashcardsCardAnswer")
        self.back_label.setWordWrap(True)
        self.back_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.back_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        back_content_lay.addWidget(self.back_label)

        self.back_image_label = _CardImageLabel(self._back_scroll_content)
        back_content_lay.addWidget(self.back_image_label)
        back_content_lay.addStretch(1)

        self.back_scroll_area.setWidget(self._back_scroll_content)
        back_sec_lay.addWidget(self.back_scroll_area)
        self.back_section.hide()

        # Área de rascunho manuscrito efêmero (abaixo da frente e, após revelar, abaixo do verso)
        self.scratchpad_container = QFrame(card_inner)
        self.scratchpad_container.setObjectName("FlashcardsScratchpadBox")
        self.scratchpad_container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.scratchpad_container.setMinimumHeight(180)
        sp_lay = QVBoxLayout(self.scratchpad_container)
        sp_lay.setContentsMargins(0, 8, 0, 0)
        sp_lay.setSpacing(4)

        self.scratchpad_divider = QFrame(self.scratchpad_container)
        self.scratchpad_divider.setObjectName("FlashcardsScratchDivider")
        self.scratchpad_divider.setFixedHeight(1)
        sp_lay.addWidget(self.scratchpad_divider)

        self.scratchpad = FlashcardScratchpad(self.scratchpad_container)
        self.scratchpad.setMinimumHeight(140)
        self.scratchpad.changed.connect(self._sync_scratchpad_toolbar)
        self.scratchpad.zoom_changed.connect(self._on_scratchpad_zoom_changed)
        sp_lay.addWidget(self.scratchpad, 1)

        # Micro-barra silenciosa e flat no rodapé interno do rascunho
        self.scratchpad_bar = QFrame(self.scratchpad_container)
        self.scratchpad_bar.setObjectName("FlashcardsScratchBar")
        sb_lay = QHBoxLayout(self.scratchpad_bar)
        sb_lay.setContentsMargins(2, 2, 2, 0)
        sb_lay.setSpacing(4)

        self.scratchpad_pen_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_pen_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_pen_btn.setCheckable(True)
        self.scratchpad_pen_btn.setChecked(True)
        self.scratchpad_pen_btn.setAutoRaise(True)
        self.scratchpad_pen_btn.setFixedSize(24, 24)
        self.scratchpad_pen_btn.setIconSize(QSize(13, 13))
        self.scratchpad_pen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_pen_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_pen_btn.clicked.connect(lambda: self.scratchpad.set_tool(TOOL_PEN))
        sb_lay.addWidget(self.scratchpad_pen_btn)

        self.scratchpad_eraser_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_eraser_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_eraser_btn.setCheckable(True)
        self.scratchpad_eraser_btn.setAutoRaise(True)
        self.scratchpad_eraser_btn.setFixedSize(24, 24)
        self.scratchpad_eraser_btn.setIconSize(QSize(13, 13))
        self.scratchpad_eraser_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_eraser_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_eraser_btn.clicked.connect(lambda: self.scratchpad.set_tool(TOOL_ERASER))
        sb_lay.addWidget(self.scratchpad_eraser_btn)

        sb_lay.addSpacing(4)
        self.scratchpad_color_btns: dict[str, QPushButton] = {}
        for ckey in SCRATCHPAD_COLOR_KEYS:
            cbtn = QPushButton("", self.scratchpad_bar)
            cbtn.setObjectName("FlashcardsScratchColorBtn")
            cbtn.setCheckable(True)
            cbtn.setChecked(ckey == self.scratchpad.color_key)
            cbtn.setFixedSize(16, 16)
            cbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            cbtn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            cbtn.clicked.connect(lambda _c=False, k=ckey: self.scratchpad.set_color_key(k))
            sb_lay.addWidget(cbtn)
            self.scratchpad_color_btns[ckey] = cbtn

        sb_lay.addStretch(1)

        # Controles discretos de zoom (− / 100% / +) e expansão de página
        self.scratchpad_zoom_out_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_zoom_out_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_zoom_out_btn.setAutoRaise(True)
        self.scratchpad_zoom_out_btn.setFixedSize(24, 24)
        self.scratchpad_zoom_out_btn.setIconSize(QSize(12, 12))
        self.scratchpad_zoom_out_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_zoom_out_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_zoom_out_btn.clicked.connect(self.scratchpad.zoom_out)
        sb_lay.addWidget(self.scratchpad_zoom_out_btn)

        self.scratchpad_zoom_reset_btn = QPushButton("100%", self.scratchpad_bar)
        self.scratchpad_zoom_reset_btn.setObjectName("FlashcardsScratchZoomBtn")
        self.scratchpad_zoom_reset_btn.setFlat(True)
        self.scratchpad_zoom_reset_btn.setFixedHeight(24)
        self.scratchpad_zoom_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_zoom_reset_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_zoom_reset_btn.clicked.connect(self._on_scratchpad_zoom_label_clicked)
        sb_lay.addWidget(self.scratchpad_zoom_reset_btn)

        self.scratchpad_zoom_in_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_zoom_in_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_zoom_in_btn.setAutoRaise(True)
        self.scratchpad_zoom_in_btn.setFixedSize(24, 24)
        self.scratchpad_zoom_in_btn.setIconSize(QSize(12, 12))
        self.scratchpad_zoom_in_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_zoom_in_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_zoom_in_btn.clicked.connect(self.scratchpad.zoom_in)
        sb_lay.addWidget(self.scratchpad_zoom_in_btn)

        self.scratchpad_expand_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_expand_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_expand_btn.setCheckable(True)
        self.scratchpad_expand_btn.setChecked(False)
        self.scratchpad_expand_btn.setAutoRaise(True)
        self.scratchpad_expand_btn.setFixedSize(24, 24)
        self.scratchpad_expand_btn.setIconSize(QSize(13, 13))
        self.scratchpad_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_expand_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_expand_btn.toggled.connect(self.set_scratchpad_expanded)
        sb_lay.addWidget(self.scratchpad_expand_btn)

        sb_lay.addSpacing(4)

        self.scratchpad_dots_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_dots_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_dots_btn.setCheckable(True)
        self.scratchpad_dots_btn.setChecked(True)
        self.scratchpad_dots_btn.setAutoRaise(True)
        self.scratchpad_dots_btn.setFixedSize(24, 24)
        self.scratchpad_dots_btn.setIconSize(QSize(13, 13))
        self.scratchpad_dots_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_dots_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_dots_btn.toggled.connect(self.scratchpad.set_show_dots)
        sb_lay.addWidget(self.scratchpad_dots_btn)

        self.scratchpad_undo_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_undo_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_undo_btn.setAutoRaise(True)
        self.scratchpad_undo_btn.setFixedSize(24, 24)
        self.scratchpad_undo_btn.setIconSize(QSize(13, 13))
        self.scratchpad_undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_undo_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_undo_btn.setEnabled(False)
        self.scratchpad_undo_btn.clicked.connect(self.scratchpad.undo)
        sb_lay.addWidget(self.scratchpad_undo_btn)

        self.scratchpad_clear_btn = QToolButton(self.scratchpad_bar)
        self.scratchpad_clear_btn.setObjectName("FlashcardsScratchBtn")
        self.scratchpad_clear_btn.setAutoRaise(True)
        self.scratchpad_clear_btn.setFixedSize(24, 24)
        self.scratchpad_clear_btn.setIconSize(QSize(13, 13))
        self.scratchpad_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scratchpad_clear_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scratchpad_clear_btn.setEnabled(False)
        self.scratchpad_clear_btn.clicked.connect(lambda: self.scratchpad.clear(keep_undo=True))
        sb_lay.addWidget(self.scratchpad_clear_btn)

        sp_lay.addWidget(self.scratchpad_bar)

        self.done_label = QLabel("", card_inner)
        self.done_label.setObjectName("FlashcardsCardPrompt")
        self.done_label.setWordWrap(True)
        self.done_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.done_label.hide()

        self.source_link_btn = QPushButton("", card_inner)
        self.source_link_btn.setObjectName("FlashcardsSourceLinkBtn")
        self.source_link_btn.setFlat(True)
        self.source_link_btn.setIconSize(QSize(13, 13))
        self.source_link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.source_link_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.source_link_btn.clicked.connect(self._on_open_source_clicked)
        self.source_link_btn.hide()

        source_footer_row = QHBoxLayout()
        source_footer_row.setContentsMargins(0, 6, 0, 0)
        source_footer_row.setSpacing(4)
        source_footer_row.addWidget(self.source_link_btn)
        source_footer_row.addStretch(1)

        self._card_filler = QWidget(card_inner)
        self._card_filler.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._card_filler.hide()

        inner_layout.addLayout(card_hdr)
        inner_layout.addWidget(self.front_label)
        inner_layout.addWidget(self.front_image_label)
        inner_layout.addSpacing(4)
        inner_layout.addWidget(self.back_section)
        inner_layout.addWidget(self.scratchpad_container, 1)
        inner_layout.addWidget(self._card_filler, 1)
        inner_layout.addWidget(self.done_label, 1)
        inner_layout.addLayout(source_footer_row)

        card_scroll.setWidget(card_inner)
        self._study_card_inner = card_inner
        frame_layout = QVBoxLayout(self.study_card_frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        frame_layout.addWidget(card_scroll)
        self.study_card_frame.installEventFilter(self)
        card_scroll.viewport().installEventFilter(self)
        card_inner.installEventFilter(self)

        self._study_center_row.addWidget(self.study_card_frame, 4)
        self._study_center_row.addStretch(1)
        layout.addLayout(self._study_center_row, 1)

        # Área inferior de ações (Show answer pill / 4 botões de avaliação / Concluído)
        self.action_stack = QStackedWidget(page)
        self.action_stack.setFixedHeight(64)

        # Estado 0: Pílula azul-ardósia "▶ Show answer [Space]"
        show_page = QWidget()
        show_layout = QHBoxLayout(show_page)
        show_layout.setContentsMargins(0, 6, 0, 0)
        show_layout.addStretch(1)

        self.show_answer_btn = QPushButton("", show_page)
        self.show_answer_btn.setObjectName("FlashcardsPrimaryPillBtn")
        self.show_answer_btn.setMinimumWidth(214)
        self.show_answer_btn.setFixedHeight(42)
        self.show_answer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_answer_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_answer_btn.setAccessibleName(i18n.tr("flashcards.show_answer"))
        self.show_answer_btn.clicked.connect(self.reveal_answer)

        pill_lay = QHBoxLayout(self.show_answer_btn)
        pill_lay.setContentsMargins(20, 0, 14, 0)
        pill_lay.setSpacing(8)
        pill_lay.addStretch(1)

        self._show_answer_play_icon = QLabel(self.show_answer_btn)
        self._show_answer_play_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._show_answer_play_icon.setPixmap(_make_solid_play_pixmap("#FFFFFF", size=10))
        self._show_answer_play_icon.setFixedSize(10, 10)
        self._show_answer_play_icon.setStyleSheet("background: transparent;")

        self.show_answer_text_label = QLabel(
            i18n.tr("flashcards.study.show_answer_label"), self.show_answer_btn
        )
        self.show_answer_text_label.setObjectName("FlashcardsPillText")
        self.show_answer_text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.show_answer_keycap_label = QLabel(
            i18n.tr("flashcards.study.key_space"), self.show_answer_btn
        )
        self.show_answer_keycap_label.setObjectName("FlashcardsKeycap")
        self.show_answer_keycap_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        pill_lay.addWidget(self._show_answer_play_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        pill_lay.addWidget(self.show_answer_text_label, 0, Qt.AlignmentFlag.AlignVCenter)
        pill_lay.addSpacing(2)
        pill_lay.addWidget(self.show_answer_keycap_label, 0, Qt.AlignmentFlag.AlignVCenter)
        pill_lay.addStretch(1)

        show_layout.addWidget(self.show_answer_btn)
        show_layout.addStretch(1)
        self.action_stack.addWidget(show_page)

        # Estado 1: 4 níveis de resposta SM-2 (1..4)
        rate_page = QWidget()
        rate_layout = QHBoxLayout(rate_page)
        rate_layout.setContentsMargins(0, 4, 0, 0)
        rate_layout.setSpacing(10)
        rate_layout.addStretch(1)

        self.rate_buttons: dict[Rating, QPushButton] = {}
        for rating in Rating:
            r_label = i18n.tr(f"flashcards.rate.{RATING_KEYS[rating]}")
            btn = QPushButton(f"{int(rating)} · {r_label}", rate_page)
            btn.setObjectName(_RATE_BTN_OBJECT_NAMES[rating])
            btn.setMinimumHeight(52)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(
                i18n.tr("flashcards.rate.tooltip", label=r_label, shortcut=int(rating))
            )
            btn.clicked.connect(lambda _=False, r=rating: self.rate_current_card(r))
            self.rate_buttons[rating] = btn
            rate_layout.addWidget(btn)

        rate_layout.addStretch(1)
        self.action_stack.addWidget(rate_page)

        # Estado 2: Sessão concluída
        done_page = QWidget()
        done_layout = QHBoxLayout(done_page)
        done_layout.setContentsMargins(0, 6, 0, 0)
        done_layout.setSpacing(10)
        done_layout.addStretch(1)

        self.done_back_btn = QPushButton(i18n.tr("flashcards.back_to_decks"), done_page)
        self.done_back_btn.setObjectName("FlashcardsSecondaryBtn")
        self.done_back_btn.setMinimumHeight(38)
        self.done_back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.done_back_btn.clicked.connect(self.show_decks)

        self.done_add_card_btn = QPushButton(i18n.tr("flashcards.new_card_in_deck"), done_page)
        self.done_add_card_btn.setObjectName("FlashcardsPrimaryBtn")
        self.done_add_card_btn.setMinimumHeight(38)
        self.done_add_card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.done_add_card_btn.clicked.connect(
            lambda: self.prompt_new_card(deck_id=self._active_deck_id)
        )

        done_layout.addWidget(self.done_back_btn)
        done_layout.addWidget(self.done_add_card_btn)
        done_layout.addStretch(1)
        self.action_stack.addWidget(done_page)

        layout.addWidget(self.action_stack)
        return page

    # ------------------------------------------------------------------ #
    # Estado público e ciclo de vida                                     #
    # ------------------------------------------------------------------ #

    @property
    def active_deck_id(self) -> int | None:
        return self._active_deck_id

    @property
    def current_card(self) -> Card | None:
        return self._current_card

    @property
    def is_answer_revealed(self) -> bool:
        return self._answer_revealed

    @property
    def is_studying(self) -> bool:
        return self.stack.currentWidget() is self.study_page

    @property
    def is_unified_study(self) -> bool:
        return self.is_studying and self._is_unified_study

    @property
    def is_difficult_study(self) -> bool:
        return self.is_studying and self._is_difficult_study

    @property
    def is_browsing(self) -> bool:
        return self.stack.currentWidget() is self.browser_page

    @property
    def is_scratchpad_enabled(self) -> bool:
        return self._scratchpad_enabled

    @property
    def is_scratchpad_expanded(self) -> bool:
        return self.scratchpad.is_expanded

    def _sync_back_section_height(self) -> None:
        if not self._answer_revealed or not self.back_section.isVisible():
            self.back_scroll_area.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self.back_scroll_area.setMinimumHeight(0)
            self.back_scroll_area.setMaximumHeight(0)
            self.back_scroll_area.verticalScrollBar().setValue(0)
            return

        # Largura efetiva real do conteúdo de BACK (evita subestimar ou superestimar quebras)
        vp_w = self.back_scroll_area.viewport().width()
        if vp_w > 120:
            avail_w = vp_w - 6
        else:
            margins = self._card_inner_layout.contentsMargins()
            frame_w = self.study_card_frame.width()
            if frame_w <= 120:
                frame_w = min(self.study_card_frame.maximumWidth(), max(420, self.width() - 64))
            avail_w = max(240, frame_w - margins.left() - margins.right() - 10)

        content_h = 0
        if self.back_label.isVisible():
            self.back_label.ensurePolished()
            h_for_w = self.back_label.heightForWidth(avail_w)
            lbl_h = h_for_w if h_for_w > 0 else self.back_label.sizeHint().height()
            content_h += max(22, lbl_h)
        if self.back_image_label.isVisible() and self.back_image_label.has_image():
            img_h = self.back_image_label.sizeHint().height()
            if content_h > 0:
                content_h += 8
            content_h += max(0, img_h)

        # Folga discreta para métricas subpixel/descendentes sem gerar scrollbar falsa
        needed_h = max(24, content_h + 8) if content_h > 0 else 0

        card_vp_h = self._study_card_scroll.viewport().height()
        if card_vp_h <= 120:
            card_vp_h = max(360, self.height() - 120)

        if self._scratchpad_enabled:
            # Teto proporcional (~40% da altura útil do card) preservando área de escrita e botões 1–4
            max_back_h = max(160, int(card_vp_h * 0.40))
        else:
            # Sem scratchpad, mostra todo o conteúdo sem criar scrollbar aninhada
            max_back_h = max(needed_h, card_vp_h)

        if needed_h <= max_back_h:
            self.back_scroll_area.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self.back_scroll_area.setMinimumHeight(needed_h)
            self.back_scroll_area.setMaximumHeight(needed_h)
            self.back_scroll_area.verticalScrollBar().setValue(0)
        else:
            self.back_scroll_area.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded
            )
            self.back_scroll_area.setMinimumHeight(max_back_h)
            self.back_scroll_area.setMaximumHeight(max_back_h)

    def _update_study_card_width(self) -> None:
        has_active_card = self.is_studying and self._current_card is not None
        expanded = (
            has_active_card and self._scratchpad_enabled and self.scratchpad.is_expanded
        )
        if expanded:
            self.study_header_bar.setVisible(False)
            self.expanded_back_btn.setVisible(True)
            self._study_page_layout.setContentsMargins(6, 6, 6, 6)
            self._study_page_layout.setSpacing(6)
            self._card_inner_layout.setContentsMargins(16, 12, 16, 10)
            self._card_inner_layout.setSpacing(8)
            self.action_stack.setFixedHeight(60)
            self.scratchpad_container.setMinimumHeight(240 if self._answer_revealed else 380)
            self.study_card_frame.setMaximumWidth(16777215)
            self._study_center_row.setStretch(0, 0)
            self._study_center_row.setStretch(1, 1)
            self._study_center_row.setStretch(2, 0)
        elif has_active_card and self._scratchpad_enabled:
            self.study_header_bar.setVisible(True)
            self.expanded_back_btn.setVisible(False)
            self._study_page_layout.setContentsMargins(28, 18, 28, 22)
            self._study_page_layout.setSpacing(14)
            self._card_inner_layout.setContentsMargins(32, 24, 32, 20)
            self._card_inner_layout.setSpacing(10)
            self.action_stack.setFixedHeight(64)
            self.scratchpad_container.setMinimumHeight(180)
            avail = self.width()
            target_max = int(max(780, min(1080, avail * 0.80))) if avail > 600 else 1080
            self.study_card_frame.setMaximumWidth(target_max)
            self._study_center_row.setStretch(0, 1)
            self._study_center_row.setStretch(1, 14)
            self._study_center_row.setStretch(2, 1)
        else:
            self.study_header_bar.setVisible(True)
            self.expanded_back_btn.setVisible(False)
            self._study_page_layout.setContentsMargins(28, 18, 28, 22)
            self._study_page_layout.setSpacing(14)
            self._card_inner_layout.setContentsMargins(32, 24, 32, 20)
            self._card_inner_layout.setSpacing(10)
            self.action_stack.setFixedHeight(64)
            self.study_card_frame.setMaximumWidth(720)
            self._study_center_row.setStretch(0, 1)
            self._study_center_row.setStretch(1, 4)
            self._study_center_row.setStretch(2, 1)
        self._sync_back_section_height()

    def set_scratchpad_enabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        self._scratchpad_enabled = flag
        if self.scratchpad_toggle_btn.isChecked() != flag:
            self.scratchpad_toggle_btn.blockSignals(True)
            self.scratchpad_toggle_btn.setChecked(flag)
            self.scratchpad_toggle_btn.blockSignals(False)
        has_active_card = self.is_studying and self._current_card is not None
        self.scratchpad_container.setVisible(has_active_card and flag)
        self._card_filler.setVisible(has_active_card and not flag)
        self._update_study_card_width()
        if self._answer_revealed:
            self.back_scroll_area.verticalScrollBar().setValue(0)
            QTimer.singleShot(0, self._sync_back_section_height)

    def toggle_scratchpad(self) -> None:
        self.set_scratchpad_enabled(not self._scratchpad_enabled)

    def set_scratchpad_expanded(self, expanded: bool) -> None:
        flag = bool(expanded)
        self.scratchpad.set_expanded(flag)
        self.scratchpad_container.setMinimumHeight(380 if flag else 180)
        if self.scratchpad_expand_btn.isChecked() != flag:
            self.scratchpad_expand_btn.blockSignals(True)
            self.scratchpad_expand_btn.setChecked(flag)
            self.scratchpad_expand_btn.blockSignals(False)
        self._update_scratchpad_expand_icon()
        self.scratchpad_expand_btn.setToolTip(
            i18n.tr(
                "flashcards.scratchpad.collapse_tooltip"
                if flag
                else "flashcards.scratchpad.expand_tooltip"
            )
        )
        self._update_study_card_width()
        if self._answer_revealed and self.back_section.isVisible():
            self.back_scroll_area.verticalScrollBar().setValue(0)
            QTimer.singleShot(0, self._ensure_back_visible)

    def _update_scratchpad_expand_icon(self) -> None:
        p = self._palette or PALETTES[LIGHT]
        icon_name = "minimize" if self.scratchpad.is_expanded else "maximize"
        self.scratchpad_expand_btn.setIcon(icons.icon(icon_name, p.muted, size=13))

    def _on_scratchpad_zoom_changed(self, zoom: float) -> None:
        self.scratchpad_zoom_reset_btn.setText(f"{round(zoom * 100)}%")

    def _on_scratchpad_zoom_label_clicked(self) -> None:
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.scratchpad.fit_to_strokes()
        else:
            self.scratchpad.reset_view()

    def _sync_scratchpad_toolbar(self) -> None:
        is_eraser = self.scratchpad.tool == TOOL_ERASER
        self.scratchpad_pen_btn.setChecked(not is_eraser)
        self.scratchpad_eraser_btn.setChecked(is_eraser)
        for ckey, btn in self.scratchpad_color_btns.items():
            btn.setChecked(not is_eraser and self.scratchpad.color_key == ckey)
        if self.scratchpad_dots_btn.isChecked() != self.scratchpad.show_dots:
            self.scratchpad_dots_btn.blockSignals(True)
            self.scratchpad_dots_btn.setChecked(self.scratchpad.show_dots)
            self.scratchpad_dots_btn.blockSignals(False)
        expanded = self.scratchpad.is_expanded
        self.scratchpad_container.setMinimumHeight(380 if expanded else 180)
        if self.scratchpad_expand_btn.isChecked() != expanded:
            self.scratchpad_expand_btn.blockSignals(True)
            self.scratchpad_expand_btn.setChecked(expanded)
            self.scratchpad_expand_btn.blockSignals(False)
            self._update_scratchpad_expand_icon()
            self.scratchpad_expand_btn.setToolTip(
                i18n.tr(
                    "flashcards.scratchpad.collapse_tooltip"
                    if expanded
                    else "flashcards.scratchpad.expand_tooltip"
                )
            )
            self._update_study_card_width()
        self.scratchpad_zoom_reset_btn.setText(f"{round(self.scratchpad.zoom * 100)}%")
        self.scratchpad_undo_btn.setEnabled(self.scratchpad.can_undo)
        self.scratchpad_clear_btn.setEnabled(not self.scratchpad.is_empty)

    def _update_scratchpad_color_swatches(self, p: Palette) -> None:
        colors = resolve_scratchpad_colors(p)
        ring = p.accent
        for ckey, btn in self.scratchpad_color_btns.items():
            hex_color = colors.get(ckey, p.text_strong)
            btn.setStyleSheet(
                "QPushButton#FlashcardsScratchColorBtn {"
                f"  background: {hex_color};"
                f"  border: 1.5px solid {p.border};"
                "  border-radius: 8px;"
                "  padding: 0px;"
                "}"
                "QPushButton#FlashcardsScratchColorBtn:hover {"
                f"  border-color: {p.text_strong};"
                "}"
                "QPushButton#FlashcardsScratchColorBtn:checked {"
                f"  border: 2px solid {ring};"
                "}"
            )

    def set_workspace(self, workspace: Path | None) -> None:
        """Alterna o banco SQLite para o workspace atual e retorna à visão de baralhos."""
        self.overlay.dismiss()
        self.store.set_workspace(workspace)
        self._active_deck_id = None
        self._is_unified_study = False
        self._is_difficult_study = False
        self._session_initial_total = 0
        self._session_completed = 0
        self._study_queue = []
        self._current_card = None
        self._answer_revealed = False
        self.scratchpad.clear()
        self.stack.setCurrentWidget(self.decks_page)
        self.refresh()

    def cleanup(self) -> None:
        """Fecha recursos SQLite e remove o overlay no encerramento da janela."""
        self._toast_timer.stop()
        self.toast_frame.hide()
        self.overlay.cleanup()
        self.store.close()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self._deck_table_delegate.set_theme(p)
        self.study_progress_bar.set_theme(p)
        is_blue = p.name == BLUE
        is_dark = is_dark_theme(p)
        pill_fg = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
        self._show_answer_play_icon.setPixmap(_make_solid_play_pixmap(pill_fg, size=10))
        self.new_card_btn.setIcon(icons.icon("plus", p.muted))
        self.new_deck_action.setIcon(icons.icon("plus", p.muted))
        self.free_review_action.setIcon(icons.icon("rotate_ccw", p.muted))
        self.import_action.setIcon(icons.icon("upload", p.muted))
        self.export_action.setIcon(icons.icon("download", p.muted))
        self.stats_action.setIcon(icons.icon("bar_chart", p.muted))
        self.back_btn.setIcon(icons.icon("chevron_left", p.muted, size=13))
        self.expanded_back_btn.setIcon(icons.icon("chevron_left", p.muted, size=13))
        self.edit_card_btn.setIcon(icons.icon("pencil", p.muted, size=13))
        self.delete_card_action.setIcon(icons.icon("trash", p.danger, size=13))
        self.source_link_btn.setIcon(icons.icon("file", p.muted, size=13))
        self.scratchpad_toggle_btn.setIcon(icons.icon("pen", p.muted, size=13))
        self.scratchpad_pen_btn.setIcon(icons.icon("pen", p.text, size=13))
        self.scratchpad_eraser_btn.setIcon(icons.icon("eraser", p.text, size=13))
        self.scratchpad_zoom_out_btn.setIcon(icons.icon("minus", p.muted, size=12))
        self.scratchpad_zoom_in_btn.setIcon(icons.icon("plus", p.muted, size=12))
        self._update_scratchpad_expand_icon()
        self.scratchpad_dots_btn.setIcon(icons.icon("grid", p.muted, size=13))
        self.scratchpad_undo_btn.setIcon(icons.icon("undo", p.muted, size=13))
        self.scratchpad_clear_btn.setIcon(icons.icon("trash", p.muted, size=13))
        self.scratchpad.apply_theme(p)
        self._update_scratchpad_color_swatches(p)
        self.overlay.apply_theme(p)
        self.browser_page.apply_theme(p)
        self.refresh()

    @property
    def is_cram_study(self) -> bool:
        return self.is_studying and self._is_cram_study

    @property
    def toast_message(self) -> str:
        return self.toast_label.text()

    def show_toast(self, message: str, *, duration_ms: int = 4000) -> None:
        """Exibe um aviso/toast discreto no rodapé da aba Flashcards."""
        self.toast_label.setText(message)
        self.toast_frame.adjustSize()
        self._position_toast()
        self.toast_frame.show()
        self.toast_frame.raise_()
        if duration_ms > 0:
            self._toast_timer.start(duration_ms)
        else:
            self._toast_timer.stop()

    def _position_toast(self) -> None:
        self.toast_frame.adjustSize()
        w = min(self.toast_frame.sizeHint().width(), max(200, self.width() - 48))
        h = self.toast_frame.sizeHint().height()
        x = max(24, (self.width() - w) // 2)
        y = max(16, self.height() - h - 22)
        self.toast_frame.setGeometry(x, y, w, h)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.is_studying:
            self._update_study_card_width()
        if not self.toast_frame.isHidden():
            self._position_toast()

    def show_decks(self) -> None:
        self.overlay.dismiss()
        self._active_deck_id = None
        self._is_unified_study = False
        self._is_difficult_study = False
        self._is_cram_study = False
        self._cram_scope_label = ""
        self._cram_total = 0
        self._cram_completed = 0
        self._session_initial_total = 0
        self._session_completed = 0
        self.cram_mode_badge.hide()
        self._study_queue = []
        self._current_card = None
        self._scratchpad_card_id = None
        self._answer_revealed = False
        self.scratchpad.clear()
        self._update_study_card_width()
        self.stack.setCurrentWidget(self.decks_page)
        self.refresh()
        self.setFocus()

    def show_browser(self, deck_id: int | None = None) -> None:
        """Abre a tela de gerenciamento de cards (opcionalmente filtrada por baralho)."""
        self.overlay.dismiss()
        self._active_deck_id = None
        self._is_unified_study = False
        self._is_difficult_study = False
        self._is_cram_study = False
        self._cram_scope_label = ""
        self._cram_total = 0
        self._cram_completed = 0
        self._session_initial_total = 0
        self._session_completed = 0
        self.cram_mode_badge.hide()
        self._study_queue = []
        self._current_card = None
        self._scratchpad_card_id = None
        self._answer_revealed = False
        self.scratchpad.clear()
        self._update_study_card_width()
        self.browser_page.open_for_deck(deck_id)
        self.stack.setCurrentWidget(self.browser_page)

    def _on_browser_cards_changed(self) -> None:
        self._decks = self.store.list_decks(now=self._study_now)
        self._populate_deck_table()

    def _update_session_progress(self, remaining: int) -> None:
        rem = max(0, int(remaining))
        key = "flashcards.study.remaining_one" if rem == 1 else "flashcards.study.remaining_other"
        self.study_remaining_label.setText(i18n.tr(key, count=rem))
        total = max(self._session_initial_total, rem + self._session_completed)
        if rem == 0 and total > 0:
            self.study_progress_bar.set_progress(total, total)
        else:
            self.study_progress_bar.set_progress(self._session_completed, total)

    def _update_study_counters(self, *, now: datetime | None = None) -> None:
        ref = now if now is not None else self._study_now
        if self._is_cram_study:
            remaining = len(self._study_queue) + (1 if self._current_card is not None else 0)
            self.study_deck_label.setText(
                self._cram_scope_label or i18n.tr("flashcards.free_review.badge")
            )
            self._update_session_progress(remaining)
            return
        if self._is_difficult_study:
            remaining = len(self._study_queue) + (1 if self._current_card is not None else 0)
            self.study_deck_label.setText(i18n.tr("flashcards.study.difficult_title"))
            self._update_session_progress(remaining)
            return
        if self._is_unified_study:
            decks = self._decks
            remaining = sum(d.due_total for d in decks)
            self.study_deck_label.setText(i18n.tr("flashcards.study_due_title"))
            self._update_session_progress(remaining)
            return
        if self._active_deck_id is not None:
            deck = self.store.get_deck(self._active_deck_id, now=ref)
            if deck is not None:
                self.study_deck_label.setText(deck.name)
                self._update_session_progress(deck.due_total)

    def refresh(self, *, now: datetime | None = None) -> None:
        """Atualiza a tabela de baralhos, o gerenciador ou a sessão de estudo ativa sem perder o card em curso."""
        ref = now if now is not None else self._study_now
        self._decks = self.store.list_decks(now=ref)
        self._populate_deck_table()
        if self.is_studying and (
            self._is_unified_study
            or self._is_difficult_study
            or self._active_deck_id is not None
        ):
            if self._current_card is not None:
                fresh = self.store.get_card(self._current_card.id)
                if fresh is not None:
                    self._current_card = fresh
                    self._update_study_counters(now=ref)
                    self._render_study_card(now=ref)
                    return
                self._scratchpad_card_id = None
                self.scratchpad.clear()
            self._load_next_card(now=ref)
        elif self.is_browsing:
            self.browser_page.refresh()

    # ------------------------------------------------------------------ #
    # Tabela de baralhos                                                 #
    # ------------------------------------------------------------------ #

    def _format_decks_summary(self) -> str:
        has_workspace = self.store.workspace is not None
        decks = self._decks if has_workspace else []
        deck_count = len(decks)
        card_count = sum(d.total_count for d in decks)
        due_count = sum(d.due_total for d in decks)
        decks_part = i18n.tr(
            "flashcards.summary.deck_one" if deck_count == 1 else "flashcards.summary.deck_other",
            count=deck_count,
        )
        cards_part = i18n.tr(
            "flashcards.summary.card_one" if card_count == 1 else "flashcards.summary.card_other",
            count=card_count,
        )
        due_part = i18n.tr("flashcards.summary.due_today", count=due_count)
        return f"{decks_part} · {cards_part} · {due_part}"

    def _update_study_due_button(self) -> None:
        has_workspace = self.store.workspace is not None
        total_due = sum(deck.due_total for deck in self._decks) if has_workspace else 0
        enabled = has_workspace and total_due > 0
        self.study_due_btn.setText(i18n.tr("flashcards.study_due", count=total_due))
        self.study_due_btn.setEnabled(enabled)
        self.study_due_btn.setCursor(
            Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor
        )
        self.study_due_btn.setToolTip(
            i18n.tr("flashcards.study_due_tooltip")
            if enabled
            else i18n.tr("flashcards.study_due_empty_tooltip")
        )
        p = self._palette or PALETTES[LIGHT]
        is_blue = p.name == BLUE
        is_dark = is_dark_theme(p)
        if enabled:
            icon_color = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
        else:
            icon_color = p.muted
        self.study_due_btn.setIcon(_make_solid_play_icon(icon_color))

    def _build_deck_row_meta(
        self,
        deck: Deck,
        mastery: DeckMasteryStat | None,
    ) -> DeckRowMeta:
        cards_label = i18n.tr(
            "flashcards.summary.card_one"
            if deck.total_count == 1
            else "flashcards.summary.card_other",
            count=deck.total_count,
        )
        mastered = mastery.mastered_count if mastery is not None else 0
        review_non_mastered = mastery.review_count if mastery is not None else 0
        learning = mastery.learning_count if mastery is not None else 0
        has_history = bool(mastery is not None and mastery.total_reviews > 0)

        if deck.total_count <= 0:
            subtitle = cards_label
        elif mastered > 0:
            pct = round((mastered / deck.total_count) * 100)
            mastery_str = i18n.tr("flashcards.row.mastered", pct=pct)
            subtitle = f"{cards_label} · {mastery_str}"
        elif deck.due_total > 0:
            due_str = i18n.tr("flashcards.row.due_now", count=deck.due_total)
            subtitle = f"{cards_label} · {due_str}"
        else:
            zero_due_str = i18n.tr("flashcards.row.zero_due")
            subtitle = f"{cards_label} · {zero_due_str}"

        return DeckRowMeta(
            subtitle=subtitle,
            total_cards=deck.total_count,
            mastered_count=mastered,
            review_count=review_non_mastered,
            learning_count=learning,
            has_history=has_history,
        )

    def _build_deck_row_menu(self, deck_id: int, parent: QWidget | None = None) -> QMenu:
        p = self._palette or PALETTES[LIGHT]
        menu = QMenu(parent or self)
        menu.setObjectName("FlashcardsOverflowMenu")

        manage_act = QAction(icons.icon("toc", p.muted), i18n.tr("flashcards.row.manage"), menu)
        manage_act.setToolTip(i18n.tr("flashcards.row.manage_tooltip"))
        manage_act.triggered.connect(lambda _=False, did=deck_id: self.show_browser(did))
        menu.addAction(manage_act)

        export_act = QAction(
            icons.icon("download", p.muted), i18n.tr("flashcards.row.export"), menu
        )
        export_act.setToolTip(i18n.tr("flashcards.row.export_tooltip"))
        export_act.triggered.connect(
            lambda _=False, did=deck_id: self.prompt_export_decks(deck_id=did)
        )
        menu.addAction(export_act)

        rename_act = QAction(icons.icon("pencil", p.muted), i18n.tr("flashcards.row.rename"), menu)
        rename_act.setToolTip(i18n.tr("flashcards.row.rename_tooltip"))
        rename_act.triggered.connect(lambda _=False, did=deck_id: self.prompt_rename_deck(did))
        menu.addAction(rename_act)

        menu.addSeparator()

        delete_act = QAction(
            icons.icon("trash", p.danger), i18n.tr("flashcards.row.delete"), menu
        )
        delete_act.setToolTip(i18n.tr("flashcards.row.delete_tooltip"))
        delete_act.triggered.connect(lambda _=False, did=deck_id: self.confirm_delete_deck(did))
        menu.addAction(delete_act)

        return menu

    def _populate_deck_table(self) -> None:
        has_workspace = self.store.workspace is not None
        has_decks = bool(self._decks)
        has_cards = any(d.total_count > 0 for d in self._decks)
        self.stats_action.setEnabled(has_workspace)
        self.import_action.setEnabled(has_workspace)
        self.export_action.setEnabled(has_workspace and has_decks)
        self.browse_cards_btn.setEnabled(has_workspace)
        self.new_deck_action.setEnabled(has_workspace)
        self.new_card_btn.setEnabled(has_workspace and has_decks)
        self.free_review_action.setEnabled(has_workspace and has_cards)
        self.header_more_btn.setEnabled(has_workspace)
        self.subtitle_label.setText(self._format_decks_summary())
        self._update_study_due_button()

        self._deck_table_delegate.set_hovered_row(-1)
        self.deck_table.setRowCount(0)
        if not self._decks:
            self.deck_table.hide()
            self.empty_decks_label.show()
            self.deck_card.setMaximumHeight(220)
            return

        self.empty_decks_label.hide()
        self.deck_table.show()
        header_h = self.deck_table.horizontalHeader().height() or 32
        self.deck_card.setMaximumHeight(header_h + len(self._decks) * DECK_ROW_HEIGHT + 4)

        mastery_by_deck: dict[int, DeckMasteryStat] = {}
        if has_workspace:
            from ..study_stats import build_deck_mastery

            all_cards = self.store.list_cards()
            review_logs = self.store.list_review_logs()
            ref_today = self._study_now.date() if self._study_now is not None else None
            for stat in build_deck_mastery(
                self._decks,
                review_logs,
                cards=all_cards,
                today=ref_today,
            ):
                mastery_by_deck[stat.deck_id] = stat

        p = self._palette or PALETTES[LIGHT]
        is_blue = p.name == BLUE
        is_dark = is_dark_theme(p)
        col_new = QColor("#B4CAE4" if is_blue else ("#A5AEBC" if is_dark else "#57554E"))
        col_learn = QColor("#E0B96A" if is_blue else ("#CFA968" if is_dark else "#9A7230"))
        col_rev = QColor("#89BBE8" if is_blue else ("#8BAFD1" if is_dark else "#3B6285"))
        col_total = QColor("#EAF1FA" if is_blue else ("#DCE1EA" if is_dark else "#2B2A27"))
        col_zero = QColor("#6F8CB0" if is_blue else ("#555C6A" if is_dark else "#B5B2AA"))
        play_icon_fg = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")

        font_active = create_mono_font(pixel_size=14, weight=QFont.Weight.DemiBold)
        font_total = create_mono_font(pixel_size=14, weight=QFont.Weight.Medium)
        font_zero = create_mono_font(pixel_size=14, weight=QFont.Weight.Normal)

        for row_idx, deck in enumerate(self._decks):
            self.deck_table.insertRow(row_idx)
            self.deck_table.setRowHeight(row_idx, DECK_ROW_HEIGHT)

            name_item = QTableWidgetItem(deck.name)
            name_item.setData(Qt.ItemDataRole.UserRole, deck.id)
            name_item.setData(
                DECK_META_ROLE,
                self._build_deck_row_meta(deck, mastery_by_deck.get(deck.id)),
            )
            self.deck_table.setItem(row_idx, 0, name_item)

            counts = (
                (1, deck.new_count, col_new, font_active),
                (2, deck.learning_count, col_learn, font_active),
                (3, deck.review_count, col_rev, font_active),
                (4, deck.total_count, col_total, font_total),
            )
            for col_idx, value, fg, active_font in counts:
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setFont(active_font if value > 0 else font_zero)
                item.setForeground(fg if value > 0 else col_zero)
                self.deck_table.setItem(row_idx, col_idx, item)

            # Ações da linha: Study (pílula sólida se due > 0; ghost se due == 0) + menu "···"
            actions_widget = QWidget(self.deck_table)
            actions_widget.setObjectName("FlashcardsActionsCell")
            act_layout = QHBoxLayout(actions_widget)
            act_layout.setContentsMargins(4, 0, 2, 0)
            act_layout.setSpacing(6)
            act_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)

            has_due = deck.due_total > 0
            study_btn = QPushButton(i18n.tr("flashcards.study_row_btn"), actions_widget)
            study_btn.setObjectName("FlashcardsStudyRowBtn")
            study_btn.setProperty("due", "true" if has_due else "false")
            study_btn.setFixedHeight(26)
            study_btn.setMinimumWidth(74 if has_due else 60)
            study_btn.setEnabled(True)
            study_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if has_due:
                study_btn.setIcon(_make_solid_play_icon(play_icon_fg))
                study_btn.setIconSize(QSize(9, 9))
                study_btn.setToolTip(i18n.tr("flashcards.study_row_tooltip"))
                study_btn.clicked.connect(lambda _=False, did=deck.id: self.start_study(did))
            else:
                study_btn.setToolTip(
                    i18n.tr("flashcards.study_row_free_tooltip")
                    if deck.total_count > 0
                    else i18n.tr("flashcards.study_row_empty_tooltip")
                )
                if deck.total_count > 0:
                    study_btn.clicked.connect(
                        lambda _=False, did=deck.id: self.start_free_review(deck_id=did)
                    )
                else:
                    study_btn.clicked.connect(lambda _=False, did=deck.id: self.start_study(did))

            row_more_btn = QToolButton(actions_widget)
            row_more_btn.setObjectName("FlashcardsRowMoreBtn")
            row_more_btn.setText("···")
            row_more_btn.setFixedSize(26, 26)
            row_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            row_more_btn.setToolTip(i18n.tr("flashcards.row.more_tooltip"))
            row_more_btn.setMenu(self._build_deck_row_menu(deck.id, parent=row_more_btn))

            act_layout.addWidget(study_btn)
            act_layout.addWidget(row_more_btn)
            self.deck_table.setItem(row_idx, 5, QTableWidgetItem(""))
            self.deck_table.setCellWidget(row_idx, 5, actions_widget)

    def _on_deck_row_double_clicked(self, row: int, _col: int) -> None:
        item = self.deck_table.item(row, 0)
        if item is not None:
            deck_id = int(item.data(Qt.ItemDataRole.UserRole))
            self.show_browser(deck_id)

    def _on_deck_table_context_menu(self, pos: QPoint) -> None:
        idx = self.deck_table.indexAt(pos)
        if not idx.isValid():
            return
        item = self.deck_table.item(idx.row(), 0)
        if item is None:
            return
        deck_id = int(item.data(Qt.ItemDataRole.UserRole))
        deck = self.store.get_deck(deck_id, now=self._study_now)
        if deck is None:
            return
        menu = QMenu(self)
        study_act = QAction(i18n.tr("flashcards.study_row_btn"), menu)
        study_act.setEnabled(deck.due_total > 0)
        study_act.triggered.connect(lambda: self.start_study(deck_id))
        menu.addAction(study_act)

        cram_act = QAction(i18n.tr("flashcards.ctx.free_review"), menu)
        cram_act.setEnabled(deck.total_count > 0)
        cram_act.triggered.connect(lambda: self.start_free_review(deck_id=deck_id))
        menu.addAction(cram_act)

        manage_act = QAction(i18n.tr("flashcards.manage_cards"), menu)
        manage_act.triggered.connect(lambda: self.show_browser(deck_id))
        menu.addAction(manage_act)

        menu.exec(self.deck_table.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ #
    # Importação e Exportação (JSON e CSV compatível com Anki)           #
    # ------------------------------------------------------------------ #

    def prompt_export_decks(self, *, deck_id: int | None = None) -> None:
        if self.store.workspace is None:
            return
        decks = self.store.list_decks(now=self._study_now)
        if not decks:
            self.overlay.open_notice(
                i18n.tr("flashcards.export"), i18n.tr("flashcards.export.no_decks")
            )
            return
        if deck_id is not None:
            self._choose_and_export(deck_id)
            return
        self.overlay.open_export_prompt(
            decks,
            on_submit=self._choose_and_export,
        )

    def _choose_and_export(self, deck_id: int | None) -> None:
        deck_name: str | None = None
        if deck_id is not None:
            deck = self.store.get_deck(deck_id, now=self._study_now)
            if deck is None:
                return
            deck_name = deck.name

        start_dir = self.store.workspace or Path.home()
        suggested = start_dir / suggest_export_filename(deck_name, "json")
        json_filter = i18n.tr("flashcards.export.filter_json")
        csv_filter = i18n.tr("flashcards.export.filter_csv")
        tsv_filter = i18n.tr("flashcards.export.filter_tsv")
        target_str, selected_filter = QFileDialog.getSaveFileName(
            self,
            i18n.tr("flashcards.export.single_title")
            if deck_name
            else i18n.tr("flashcards.export.title"),
            str(suggested),
            f"{json_filter};;{csv_filter};;{tsv_filter}",
        )
        if not target_str:
            return

        target = Path(target_str)
        suffix = target.suffix.lower()
        sel_low = (selected_filter or "").lower()
        if suffix == ".tsv":
            fmt = "tsv"
        elif suffix == ".csv":
            fmt = "csv"
        elif suffix == ".json":
            fmt = "json"
        elif "tsv" in sel_low:
            fmt = "tsv"
            target = target.with_suffix(".tsv")
        elif "csv" in sel_low:
            fmt = "csv"
            target = target.with_suffix(".csv")
        else:
            fmt = "json"
            target = target.with_suffix(".json")

        try:
            result = export_decks(
                self.store,
                target,
                deck_id=deck_id,
                fmt=fmt,
                now=self._study_now,
            )
        except FlashcardStoreError as exc:
            self.overlay.open_notice(i18n.tr("flashcards.export.error_title"), str(exc))
            return

        self.show_toast(format_export_summary(result, deck_name=deck_name))

    def prompt_import_decks(self) -> None:
        from ..flashcard_io import (
            FlashcardIOError,
            ImportReport,
            UnsupportedApkgFormatError,
            import_flashcards_file,
        )

        if self.store.workspace is None:
            return
        start_dir = str(self.store.workspace or Path.home())
        file_str, _ = QFileDialog.getOpenFileName(
            self,
            i18n.tr("flashcards.import.title"),
            start_dir,
            "Flashcards (*.apkg *.csv *.tsv *.json *.txt);;"
            "Anki (*.apkg);;"
            "CSV / TSV (*.csv *.tsv *.txt);;"
            "JSON (*.json);;"
            "All files (*)",
        )
        if not file_str:
            return

        source_path = Path(file_str)
        suffix = source_path.suffix.lower()

        # Backup JSON nativo preserva agendamentos SM-2 via transfer.py
        if suffix == ".json":
            try:
                preview = parse_import_file(source_path)
            except FlashcardStoreError as exc:
                self.overlay.open_notice(i18n.tr("flashcards.import.error_title"), str(exc))
                return

            if preview.card_count == 0:
                self.overlay.open_notice(
                    i18n.tr("flashcards.import.title"),
                    i18n.tr("flashcards.import.empty"),
                )
                return

            card_word = "card detectado" if preview.card_count == 1 else "cards detectados"
            summary_text = (
                f"{source_path.name} · {preview.format.upper()} · {preview.card_count} {card_word}"
            )
            if preview.is_multi_deck:
                auto_label = i18n.tr("flashcards.import.keep_original", count=len(preview.decks))
            else:
                auto_label = i18n.tr("flashcards.import.auto_create", name=preview.decks[0].name)

            samples: list[tuple[str, str]] = []
            for d in preview.decks:
                for c in d.cards:
                    samples.append((c.front, c.back))
                    if len(samples) >= 5:
                        break
                if len(samples) >= 5:
                    break

            decks = self.store.list_decks(now=self._study_now)

            def _on_submit_json(target_deck_id: int | None, dup_mode: str) -> str | None:
                try:
                    result = import_decks(
                        self.store,
                        source_path,
                        target_deck_id=target_deck_id,
                        on_duplicate=dup_mode,
                        now=self._study_now,
                    )
                except FlashcardStoreError as exc:
                    return str(exc)
                self.refresh()
                self.show_toast(format_import_summary(result))
                return None

            self.overlay.open_import_prompt(
                summary_text,
                auto_label,
                decks,
                on_submit=_on_submit_json,
                preview_samples=samples,
            )
            return

        # Fluxo .apkg / .csv / .tsv via motor puro mdnotes/flashcard_io.py
        decks = self.store.list_decks(now=self._study_now)
        deck_name_by_id = {d.id: d.name for d in decks}
        existing_keys: list[tuple[str, str, str]] = []
        for deck_obj in decks:
            for c in self.store.list_cards(deck_id=deck_obj.id):
                existing_keys.append((deck_obj.name, c.front, c.back))

        state: dict[str, object] = {"report": None, "delimiter": None, "skip_dups": True}

        def _parse(delim: str | None, skip_dups: bool) -> ImportReport:
            return import_flashcards_file(
                source_path,
                delimiter=delim,
                existing_keys=existing_keys,
                skip_duplicates=skip_dups,
            )

        try:
            report = _parse(None, True)
        except (UnsupportedApkgFormatError, FlashcardIOError) as exc:
            self.overlay.open_notice(i18n.tr("flashcards.import.error_title"), str(exc))
            return

        if report.imported == 0 and report.duplicates == 0:
            self.overlay.open_notice(
                i18n.tr("flashcards.import.title"),
                i18n.tr("flashcards.import.empty"),
            )
            return

        state["report"] = report
        state["delimiter"] = report.delimiter

        def _build_texts(rep: ImportReport) -> tuple[str, str, list[tuple[str, str]]]:
            summary = f"{source_path.name} · {rep.format.upper()}"
            counts = i18n.tr(
                "flashcards.import.counts",
                found=rep.imported,
                skipped=rep.skipped_empty + rep.skipped_unsupported,
                duplicates=rep.duplicates,
            )
            preview_rows = [(c.front, c.back) for c in rep.cards[:5]]
            return summary, counts, preview_rows

        summary_text, counts_text, preview_rows = _build_texts(report)
        deck_names = list(report.decks_summary.keys())
        if len(deck_names) > 1:
            auto_label = i18n.tr("flashcards.import.keep_original", count=len(deck_names))
        else:
            single_name = deck_names[0] if deck_names else (source_path.stem or "Importado")
            auto_label = i18n.tr("flashcards.import.auto_create", name=single_name)

        def _on_options_changed(delim: str | None, skip_dups: bool) -> None:
            state["delimiter"] = delim
            state["skip_dups"] = skip_dups
            try:
                rep = _parse(delim, skip_dups)
            except FlashcardIOError as exc:
                self.overlay.update_import_preview(error_text=str(exc))
                return
            state["report"] = rep
            s_txt, c_txt, p_rows = _build_texts(rep)
            self.overlay.update_import_preview(
                summary_text=s_txt,
                counts_text=c_txt,
                preview_samples=p_rows,
                error_text="",
            )

        def _on_submit_io(target_deck_id: int | None, dup_mode: str) -> str | None:
            skip_dups = dup_mode == "skip"
            try:
                final_rep = _parse(state["delimiter"], skip_dups)  # type: ignore[arg-type]
            except FlashcardIOError as exc:
                return str(exc)

            fixed_deck = (
                self.store.get_deck(target_deck_id, now=self._study_now)
                if target_deck_id is not None
                else None
            )
            imported_count = 0
            skipped_dups = final_rep.duplicates
            target_decks: list[str] = []
            seen_targets: set[str] = set()

            from .transfer import ImportResult, _map_anki_schedule

            for item in final_rep.cards:
                if fixed_deck is not None:
                    dest_deck = fixed_deck
                else:
                    dest_name = item.deck.strip() or source_path.stem or "Importado"
                    existing_d = self.store.get_deck_by_name(dest_name, now=self._study_now)
                    dest_deck = (
                        existing_d
                        if existing_d is not None
                        else self.store.create_deck(dest_name, now=self._study_now)
                    )

                if dest_deck.name not in seen_targets:
                    seen_targets.add(dest_deck.name)
                    target_decks.append(dest_deck.name)

                if skip_dups:
                    existing_c = self.store.find_card_by_front(dest_deck.id, item.front)
                    if existing_c is not None:
                        skipped_dups += 1
                        continue

                schedule = None
                if item.schedule_meta:
                    from datetime import timezone

                    crt_ts = item.schedule_meta.get("crt")
                    crt_dt = (
                        datetime.fromtimestamp(int(crt_ts), tz=timezone.utc)
                        if crt_ts
                        else None
                    )
                    schedule = _map_anki_schedule(
                        card_type=int(item.schedule_meta.get("type", 0) or 0),
                        queue=int(item.schedule_meta.get("queue", 0) or 0),
                        due=int(item.schedule_meta.get("due", 0) or 0),
                        ivl=int(item.schedule_meta.get("ivl", 0) or 0),
                        factor=int(item.schedule_meta.get("factor", 0) or 0),
                        reps=int(item.schedule_meta.get("reps", 0) or 0),
                        lapses=int(item.schedule_meta.get("lapses", 0) or 0),
                        crt_dt=crt_dt,
                    )

                self.store.create_card(
                    dest_deck.id,
                    item.front,
                    item.back,
                    item.tags,
                    schedule=schedule,
                    now=self._study_now,
                )
                imported_count += 1

            self.refresh()

            self.show_toast(
                format_import_summary(
                    ImportResult(
                        imported=imported_count,
                        skipped_duplicates=skipped_dups,
                        skipped_invalid=final_rep.skipped_empty + final_rep.skipped_unsupported,
                        target_decks=tuple(target_decks),
                    )
                )
            )
            return None

        del deck_name_by_id
        self.overlay.open_import_prompt(
            summary_text,
            auto_label,
            decks,
            on_submit=_on_submit_io,
            show_delimiter=(report.format in ("csv", "tsv")),
            current_delimiter=report.delimiter,
            counts_text=counts_text,
            preview_samples=preview_rows,
            use_skip_checkbox=True,
            on_options_changed=_on_options_changed,
        )

    # ------------------------------------------------------------------ #
    # CRUD interativo (via overlay modal in-window)                      #
    # ------------------------------------------------------------------ #

    def prompt_new_deck(self) -> None:
        if self.store.workspace is None:
            return

        def _on_submit(name: str) -> str | None:
            try:
                self.store.create_deck(name)
            except FlashcardStoreError as exc:
                return str(exc)
            self.refresh()
            return None

        self.overlay.open_text_prompt(
            i18n.tr("flashcards.deck.new_title"),
            i18n.tr("flashcards.deck.new_label"),
            placeholder=i18n.tr("flashcards.deck.new_placeholder"),
            confirm_label=i18n.tr("flashcards.deck.create_btn"),
            on_submit=_on_submit,
        )

    def prompt_rename_deck(self, deck_id: int) -> None:
        deck = self.store.get_deck(deck_id)
        if deck is None:
            return

        def _on_submit(new_name: str) -> str | None:
            if new_name == deck.name:
                return None
            try:
                self.store.rename_deck(deck_id, new_name)
            except FlashcardStoreError as exc:
                return str(exc)
            self.refresh()
            return None

        self.overlay.open_text_prompt(
            i18n.tr("flashcards.deck.rename_title"),
            i18n.tr("flashcards.deck.rename_label"),
            text=deck.name,
            confirm_label=i18n.tr("flashcards.deck.rename_btn"),
            on_submit=_on_submit,
        )

    @staticmethod
    def _format_delete_deck_message(deck_name: str, total_count: int) -> str:
        if total_count <= 0:
            return i18n.tr("flashcards.deck.delete_empty", name=deck_name)
        if total_count == 1:
            return i18n.tr("flashcards.deck.delete_one", name=deck_name)
        return i18n.tr("flashcards.deck.delete_many", name=deck_name, count=total_count)

    def confirm_delete_deck(self, deck_id: int) -> None:
        deck = self.store.get_deck(deck_id)
        if deck is None:
            return

        def _do_delete() -> None:
            self.store.delete_deck(deck_id)
            if self._active_deck_id == deck_id:
                self.show_decks()
            else:
                self.refresh()

        self.overlay.open_confirm(
            i18n.tr("flashcards.deck.delete_title"),
            self._format_delete_deck_message(deck.name, deck.total_count),
            confirm_label=i18n.tr("flashcards.study.delete_confirm_btn"),
            danger=True,
            on_confirm=_do_delete,
        )

    def prompt_new_card(self, *, deck_id: int | None = None) -> None:
        if self.store.workspace is None:
            return
        decks = self.store.list_decks()
        if not decks:
            self.overlay.open_notice(
                i18n.tr("flashcards.title"),
                i18n.tr("flashcards.deck.create_first_notice"),
            )
            return

        def _on_submit(
            chosen_deck_id: int,
            front: str,
            back: str,
            tags: str,
            front_image: str,
            back_image: str,
        ) -> str | None:
            try:
                self.store.create_card(
                    chosen_deck_id,
                    front,
                    back,
                    tags,
                    front_image=front_image,
                    back_image=back_image,
                )
            except FlashcardStoreError as exc:
                return str(exc)
            self.refresh()
            return None

        self.overlay.open_card_editor(
            decks,
            selected_deck_id=deck_id or self._active_deck_id,
            on_submit=_on_submit,
        )

    def prompt_edit_current_card(self) -> None:
        if self._current_card is None:
            return
        card_to_edit = self._current_card
        decks = self.store.list_decks()

        def _on_submit(
            chosen_deck_id: int,
            front: str,
            back: str,
            tags: str,
            front_image: str,
            back_image: str,
        ) -> str | None:
            try:
                updated = self.store.update_card(
                    card_to_edit.id,
                    deck_id=chosen_deck_id,
                    front=front,
                    back=back,
                    tags=tags,
                    front_image=front_image,
                    back_image=back_image,
                )
            except FlashcardStoreError as exc:
                return str(exc)
            if self._active_deck_id is not None and updated.deck_id != self._active_deck_id:
                self._load_next_card()
            else:
                self._current_card = updated
                self._render_study_card()
            return None

        self.overlay.open_card_editor(decks, card=card_to_edit, on_submit=_on_submit)

    def delete_current_card(self) -> None:
        if self._current_card is None:
            return
        card_id = self._current_card.id

        def _do_delete() -> None:
            self.store.delete_card(card_id)
            self.scratchpad.clear()
            self._load_next_card()

        self.overlay.open_confirm(
            i18n.tr("flashcards.study.delete_card_title"),
            i18n.tr("flashcards.study.delete_card_confirm"),
            confirm_label=i18n.tr("flashcards.study.delete_confirm_btn"),
            danger=True,
            on_confirm=_do_delete,
        )

    # ------------------------------------------------------------------ #
    # Estatísticas de Estudo                                             #
    # ------------------------------------------------------------------ #

    def open_statistics(self) -> None:
        """Abre o overlay modal com Estatísticas de Estudo SM-2."""
        if self.store.workspace is None:
            return
        stats = self.store.get_study_statistics(difficult_limit=10)
        self.overlay.open_statistics(
            stats,
            on_train_difficult=lambda cards: self.start_difficult_study(cards),
        )

    # ------------------------------------------------------------------ #
    # Sessão de Estudo SM-2                                              #
    # ------------------------------------------------------------------ #

    def start_study(self, deck_id: int, *, now: datetime | None = None) -> None:
        ref = now or self._study_now
        deck = self.store.get_deck(deck_id, now=ref)
        if deck is None:
            return
        self._is_unified_study = False
        self._is_difficult_study = False
        self._is_cram_study = False
        self.cram_mode_badge.hide()
        self._study_queue = []
        self._active_deck_id = deck_id
        self._session_initial_total = deck.due_total
        self._session_completed = 0
        self.scratchpad.clear()
        self.stack.setCurrentWidget(self.study_page)
        self._load_next_card(now=ref)
        self.setFocus()

    def start_unified_study(
        self,
        *,
        now: datetime | None = None,
        rng: random.Random | None = None,
        preserve_priority: bool = True,
    ) -> None:
        """Inicia uma sessão unificada e embaralhada com todos os cards pendentes de todos os baralhos."""
        if self.store.workspace is None:
            return
        ref = now if now is not None else self._study_now
        use_rng = rng if rng is not None else self._study_rng
        due = self.store.get_all_due_cards(
            now=ref,
            learn_ahead_minutes=0,
            shuffle=True,
            preserve_priority=preserve_priority,
            rng=use_rng,
        )
        if not due:
            due = self.store.get_all_due_cards(
                now=ref,
                learn_ahead_minutes=STUDY_LEARN_AHEAD_MINUTES,
                shuffle=True,
                preserve_priority=preserve_priority,
                rng=use_rng,
            )
        if not due:
            self.refresh(now=ref)
            return

        self._is_unified_study = True
        self._is_difficult_study = False
        self._is_cram_study = False
        self.cram_mode_badge.hide()
        self._active_deck_id = None
        self._session_preserve_priority = preserve_priority
        self._study_queue = [card.id for card in due]
        self._session_initial_total = len(due)
        self._session_completed = 0
        self.scratchpad.clear()
        self.stack.setCurrentWidget(self.study_page)
        self._load_next_card(now=ref, rng=use_rng)
        self.setFocus()

    def start_difficult_study(
        self,
        cards: Sequence[Card] | None = None,
        *,
        now: datetime | None = None,
    ) -> None:
        """Inicia uma sessão de revisão focada apenas nos cards difíceis selecionados."""
        if self.store.workspace is None:
            return
        ref = now if now is not None else self._study_now
        selected = list(cards) if cards is not None else self.store.get_difficult_cards(limit=10)
        if not selected:
            return

        self._is_unified_study = False
        self._is_difficult_study = True
        self._is_cram_study = False
        self.cram_mode_badge.hide()
        self._active_deck_id = None
        self._study_queue = [card.id for card in selected]
        self._session_initial_total = len(selected)
        self._session_completed = 0
        self.scratchpad.clear()
        self.stack.setCurrentWidget(self.study_page)
        self._load_next_card(now=ref)
        self.setFocus()

    def _collect_cram_cards(
        self,
        *,
        deck_id: int | None = None,
        tag: str | None = None,
    ) -> list[Card]:
        """Retorna todos os cards do escopo (inclusive maduros/futuros) sem alterar SM-2."""
        cards = self.store.list_cards(deck_id=deck_id)
        if not tag:
            return cards
        wanted = tag.strip().lstrip("#").casefold()
        if not wanted:
            return cards
        matched: list[Card] = []
        for card in cards:
            card_tags = {
                tok.strip().lstrip("#").casefold()
                for tok in card.tags.replace(";", ",").split(",")
                if tok.strip()
            }
            if wanted in card_tags:
                matched.append(card)
        return matched

    def _list_all_card_tags(self) -> list[str]:
        tags_map: dict[str, str] = {}
        for card in self.store.list_cards():
            for raw in card.tags.replace(";", ",").split(","):
                tok = raw.strip().lstrip("#").strip()
                if tok and tok.casefold() not in tags_map:
                    tags_map[tok.casefold()] = tok
        return sorted(tags_map.values(), key=str.casefold)

    def prompt_free_review(self, *, deck_id: int | None = None) -> None:
        """Abre diálogo compacto para iniciar Revisão Livre (Cram) por baralho ou #tag."""
        if self.store.workspace is None:
            return
        decks = self.store.list_decks(now=self._study_now)
        if not any(d.total_count > 0 for d in decks):
            self.overlay.open_notice(
                i18n.tr("flashcards.free_review.title"),
                i18n.tr("flashcards.free_review.empty"),
            )
            return
        tags = self._list_all_card_tags()

        def _count(did: int | None, tag_name: str | None) -> int:
            return len(self._collect_cram_cards(deck_id=did, tag=tag_name))

        def _on_submit(did: int | None, tag_name: str | None, shuffle: bool) -> str | None:
            started = self.start_free_review(deck_id=did, tag=tag_name, shuffle=shuffle)
            if not started:
                return i18n.tr("flashcards.free_review.empty")
            return None

        self.overlay.open_free_review_prompt(
            decks,
            tags,
            count_fn=_count,
            on_submit=_on_submit,
            selected_deck_id=deck_id,
        )

    def start_free_review(
        self,
        *,
        deck_id: int | None = None,
        tag: str | None = None,
        shuffle: bool = True,
        rng: random.Random | None = None,
    ) -> bool:
        """Inicia Revisão Livre / Pré-prova (Cram) sem alterar o agendamento SM-2."""
        if self.store.workspace is None:
            return False
        cards = self._collect_cram_cards(deck_id=deck_id, tag=tag)
        if not cards:
            return False

        card_ids = [c.id for c in cards]
        if shuffle:
            use_rng = rng if rng is not None else self._study_rng
            if use_rng is not None:
                use_rng.shuffle(card_ids)
            else:
                random.shuffle(card_ids)

        scope_parts: list[str] = []
        if deck_id is not None:
            deck = self.store.get_deck(deck_id, now=self._study_now)
            if deck is not None:
                scope_parts.append(deck.name)
        else:
            scope_parts.append(i18n.tr("flashcards.free_review.all_decks"))
        if tag:
            scope_parts.append(f"#{tag.strip().lstrip('#')}")

        self._is_unified_study = False
        self._is_difficult_study = False
        self._is_cram_study = True
        self._active_deck_id = deck_id
        self._cram_scope_label = " · ".join(scope_parts)
        self._cram_total = len(card_ids)
        self._cram_completed = 0
        self._session_initial_total = len(card_ids)
        self._session_completed = 0
        self._study_queue = card_ids
        self.scratchpad.clear()
        self.stack.setCurrentWidget(self.study_page)
        self._load_next_card(now=self._study_now)
        self.setFocus()
        return True

    def _load_next_cram_card(self, *, now: datetime | None = None) -> None:
        ref = now if now is not None else self._study_now
        self._decks = self.store.list_decks(now=ref)

        next_card: Card | None = None
        while self._study_queue:
            cid = self._study_queue.pop(0)
            candidate = self.store.get_card(cid)
            if candidate is not None:
                next_card = candidate
                break

        remaining_count = (1 if next_card is not None else 0) + len(self._study_queue)
        self.study_deck_label.setText(self._cram_scope_label or i18n.tr("flashcards.free_review.badge"))
        self.cram_mode_badge.setText(i18n.tr("flashcards.free_review.badge"))
        self.cram_mode_badge.show()
        self._update_session_progress(remaining_count)

        self._answer_revealed = False
        if next_card is None:
            self._current_card = None
            self._populate_deck_table()
            self._render_study_done(None)
            return

        self._current_card = next_card
        self._render_study_card(now=ref)

    def _load_next_difficult_card(self, *, now: datetime | None = None) -> None:
        ref = now if now is not None else self._study_now
        self._decks = self.store.list_decks(now=ref)

        next_card: Card | None = None
        while self._study_queue:
            cid = self._study_queue.pop(0)
            candidate = self.store.get_card(cid)
            if candidate is not None:
                next_card = candidate
                break

        remaining_count = (1 if next_card is not None else 0) + sum(
            1 for cid in self._study_queue if self.store.get_card(cid) is not None
        )
        self.study_deck_label.setText(i18n.tr("flashcards.study.difficult_title"))
        self._update_session_progress(remaining_count)

        self._answer_revealed = False
        if next_card is None:
            self._current_card = None
            self._populate_deck_table()
            self._render_study_done(None)
            self.studyFinished.emit(0)
            return

        self._current_card = next_card
        self._render_study_card(now=ref)

    def _load_next_unified_card(
        self,
        *,
        now: datetime | None = None,
        rng: random.Random | None = None,
    ) -> None:
        ref = now if now is not None else self._study_now
        use_rng = rng if rng is not None else self._study_rng
        decks = self.store.list_decks(now=ref)
        self._decks = decks
        total_due = sum(d.due_total for d in decks)

        self.study_deck_label.setText(i18n.tr("flashcards.study_due_title"))
        self._update_session_progress(total_due)

        # Prioriza cartões vencidos agora; se não houver, usa a janela learn-ahead
        due_pool = self.store.get_all_due_cards(now=ref, learn_ahead_minutes=0)
        if not due_pool:
            due_pool = self.store.get_all_due_cards(
                now=ref,
                learn_ahead_minutes=STUDY_LEARN_AHEAD_MINUTES,
            )
        due_by_id = {card.id: card for card in due_pool}

        next_card: Card | None = None
        while self._study_queue:
            cid = self._study_queue.pop(0)
            candidate = due_by_id.get(cid)
            if candidate is not None:
                next_card = candidate
                break

        if next_card is None and due_pool:
            refilled = shuffle_study_queue(
                due_pool,
                preserve_priority=self._session_preserve_priority,
                rng=use_rng,
            )
            self._study_queue = [card.id for card in refilled[1:]]
            next_card = refilled[0]

        self._answer_revealed = False
        if next_card is None:
            self._current_card = None
            self._populate_deck_table()
            self._render_study_done(None)
            self.studyFinished.emit(0)
            return

        self._current_card = next_card
        self._render_study_card(now=ref)

    def _load_next_card(
        self,
        *,
        now: datetime | None = None,
        rng: random.Random | None = None,
    ) -> None:
        if self._is_cram_study:
            self._load_next_cram_card(now=now)
            return
        if self._is_difficult_study:
            self._load_next_difficult_card(now=now)
            return
        if self._is_unified_study:
            self._load_next_unified_card(now=now, rng=rng)
            return
        if self._active_deck_id is None:
            return
        ref = now if now is not None else self._study_now
        deck = self.store.get_deck(self._active_deck_id, now=ref)
        if deck is None:
            self.show_decks()
            return

        self.study_deck_label.setText(deck.name)
        self._update_session_progress(deck.due_total)

        # Busca cartões vencidos agora; se não houver, inclui aprendendo dentro da janela learn-ahead
        due = self.store.get_due_cards(self._active_deck_id, now=ref, learn_ahead_minutes=0)
        if not due:
            due = self.store.get_due_cards(
                self._active_deck_id,
                now=ref,
                learn_ahead_minutes=STUDY_LEARN_AHEAD_MINUTES,
            )

        self._answer_revealed = False
        if not due:
            self._current_card = None
            self._decks = self.store.list_decks(now=ref)
            self._populate_deck_table()
            self._render_study_done(deck)
            self.studyFinished.emit(deck.id)
            return

        self._current_card = due[0]
        self._render_study_card(now=ref)

    def _set_card_face_text(self, label: QLabel, text: str, *, reveal_cloze: bool) -> None:
        if has_card_formatting(text):
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(
                render_card_html(text, palette=self._palette, reveal_cloze=reveal_cloze)
            )
        else:
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(text)

    @staticmethod
    def _format_source_link_label(source_path: str, source_page: int | None) -> str:
        rel = (source_path or "").strip()
        if not rel:
            return ""
        p = Path(rel)
        display = str(p.with_suffix("")).replace("\\", "/") if p.suffix else rel
        if source_page is not None and source_page > 0:
            return i18n.tr("flashcards.study.source_open_page", source=display, page=source_page)
        return i18n.tr("flashcards.study.source_open", source=display)

    def _on_open_source_clicked(self) -> None:
        if self._current_source_target is None:
            return
        resolved, page_1based = self._current_source_target
        self.openSourceRequested.emit(resolved, page_1based)

    def _render_study_card(self, *, now: datetime | None = None) -> None:
        card = self._current_card
        if card is None:
            return
        if self._scratchpad_card_id is not None and self._scratchpad_card_id != card.id:
            self.scratchpad.clear()
        self._scratchpad_card_id = card.id
        ref = now if now is not None else self._study_now
        avail_w = max(220, self.study_card_frame.width() - 68) if self.study_card_frame.width() > 140 else None

        self.done_label.hide()
        self.front_face_label.show()
        self._set_card_face_text(
            self.front_label, card.front, reveal_cloze=self._answer_revealed
        )
        self.front_label.setVisible(bool(card.front))

        if card.front_image:
            front_path = self.store.resolve_media_path(card.front_image)
            self.front_image_label.set_image_path(front_path)
            if avail_w is not None:
                self.front_image_label.refresh_pixmap(avail_w)
            self.front_image_label.show()
        else:
            self.front_image_label.clear_image()
            self.front_image_label.hide()

        if (self._is_unified_study or self._is_difficult_study) and card.deck_name:
            self.card_deck_badge.setText(card.deck_name)
            self.card_deck_badge.show()
        else:
            self.card_deck_badge.hide()

        if card.tags:
            self.card_tags_label.setText(card.tags)
            self.card_tags_label.show()
        else:
            self.card_tags_label.hide()

        display_back = card.back.rstrip("\r\n ")
        self._set_card_face_text(self.back_label, display_back, reveal_cloze=True)
        self.back_section.setVisible(self._answer_revealed)
        self.answer_divider.setVisible(self._answer_revealed)
        self.back_face_label.setVisible(self._answer_revealed)
        self.back_label.setVisible(self._answer_revealed and bool(display_back))
        self.back_scroll_area.verticalScrollBar().setValue(0)

        if self._answer_revealed and card.back_image:
            back_path = self.store.resolve_media_path(card.back_image)
            self.back_image_label.set_image_path(back_path)
            if avail_w is not None:
                self.back_image_label.refresh_pixmap(avail_w)
            self.back_image_label.show()
        else:
            self.back_image_label.clear_image()
            self.back_image_label.hide()

        resolved_source = (
            self.store.resolve_source_path(card.source_path) if card.source_path else None
        )
        if resolved_source is not None and resolved_source.is_file():
            page_num = int(card.source_page) if card.source_page else 0
            self._current_source_target = (resolved_source, page_num)
            self.source_link_btn.setText(
                self._format_source_link_label(card.source_path, card.source_page)
            )
            if page_num > 0:
                tip = i18n.tr(
                    "flashcards.study.source_tooltip_page",
                    source=card.source_path,
                    page=page_num,
                )
            else:
                tip = i18n.tr("flashcards.study.source_tooltip", source=card.source_path)
            self.source_link_btn.setToolTip(tip)
            self.source_link_btn.show()
        else:
            self._current_source_target = None
            self.source_link_btn.hide()

        self.scratchpad_toggle_btn.setVisible(True)
        self.scratchpad_toggle_btn.setEnabled(True)
        self.scratchpad_container.setVisible(self._scratchpad_enabled)
        self._card_filler.setVisible(not self._scratchpad_enabled)
        self._update_study_card_width()
        self.edit_card_btn.setVisible(True)
        self.edit_card_btn.setEnabled(True)
        self.delete_card_action.setEnabled(True)
        self.study_more_btn.setEnabled(True)

        if self._is_cram_study:
            cram_sublabels = {
                Rating.AGAIN: i18n.tr("flashcards.free_review.rate.again"),
                Rating.HARD: i18n.tr("flashcards.free_review.rate.hard"),
                Rating.GOOD: i18n.tr("flashcards.free_review.rate.good"),
                Rating.EASY: i18n.tr("flashcards.free_review.rate.easy"),
            }
            for rating, btn in self.rate_buttons.items():
                r_label = i18n.tr(f"flashcards.rate.{RATING_KEYS[rating]}")
                btn.setText(f"{int(rating)} · {r_label}\n{cram_sublabels[rating]}")
                btn.setToolTip(
                    i18n.tr("flashcards.rate.tooltip", label=r_label, shortcut=int(rating))
                )
        else:
            previews = preview_intervals(card.to_schedule_state(), now=ref)
            for rating, btn in self.rate_buttons.items():
                r_label = i18n.tr(f"flashcards.rate.{RATING_KEYS[rating]}")
                btn.setText(f"{int(rating)} · {r_label}\n{previews[rating]}")
                btn.setToolTip(
                    i18n.tr("flashcards.rate.tooltip", label=r_label, shortcut=int(rating))
                )

        self.action_stack.setCurrentIndex(1 if self._answer_revealed else 0)

    def _render_study_done(self, deck: Deck | None) -> None:
        self._current_source_target = None
        self.source_link_btn.hide()
        self.card_deck_badge.hide()
        self.card_tags_label.hide()
        self.front_face_label.hide()
        self.front_label.hide()
        self.front_image_label.clear_image()
        self.front_image_label.hide()
        self.back_section.hide()
        self.answer_divider.hide()
        self.back_face_label.hide()
        self.back_label.hide()
        self.back_image_label.clear_image()
        self.back_image_label.hide()
        self._scratchpad_card_id = None
        self.scratchpad.clear()
        self.scratchpad_toggle_btn.setVisible(False)
        self.scratchpad_toggle_btn.setEnabled(False)
        self.scratchpad_container.hide()
        self._card_filler.hide()
        self._update_study_card_width()
        self.edit_card_btn.setVisible(False)
        self.edit_card_btn.setEnabled(False)
        self.delete_card_action.setEnabled(False)
        self.study_more_btn.setEnabled(False)

        if deck is None and self._is_cram_study:
            self.done_label.setText(i18n.tr("flashcards.free_review.done"))
            self.done_add_card_btn.setVisible(False)
        elif deck is None and self._is_difficult_study:
            self.done_label.setText(i18n.tr("flashcards.study.done_difficult"))
            self.done_add_card_btn.setText(i18n.tr("flashcards.new_card"))
            self.done_add_card_btn.setVisible(bool(self._decks))
        elif deck is None:
            self.done_label.setText(i18n.tr("flashcards.study.done_unified"))
            self.done_add_card_btn.setText(i18n.tr("flashcards.new_card"))
            self.done_add_card_btn.setVisible(bool(self._decks))
        elif deck.total_count == 0:
            self.done_label.setText(
                i18n.tr("flashcards.study.done_empty_deck", deck=deck.name)
            )
            self.done_add_card_btn.setText(i18n.tr("flashcards.new_card_in_deck"))
            self.done_add_card_btn.setVisible(True)
        else:
            self.done_label.setText(
                i18n.tr("flashcards.study.done_deck", deck=deck.name)
            )
            self.done_add_card_btn.setText(i18n.tr("flashcards.new_card_in_deck"))
            self.done_add_card_btn.setVisible(True)
        self.done_label.show()
        self.action_stack.setCurrentIndex(2)

    def _step_deck_selection(self, delta: int) -> bool:
        """Move a seleção da tabela de baralhos para cima (-1) ou para baixo (+1)."""
        count = self.deck_table.rowCount()
        if count <= 0:
            return False
        cur = self.deck_table.currentRow()
        if cur < 0:
            target = 0 if delta > 0 else count - 1
        else:
            target = max(0, min(count - 1, cur + delta))
        self.deck_table.setCurrentCell(target, 0)
        self.deck_table.selectRow(target)
        item = self.deck_table.item(target, 0)
        if item is not None:
            self.deck_table.scrollToItem(item)
        return True

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "study_card_frame", None) and event.type() == QEvent.Type.Resize:
            avail_w = max(220, self.study_card_frame.width() - 68)
            if self.front_image_label.has_image():
                self.front_image_label.refresh_pixmap(avail_w)
            if self.back_image_label.has_image():
                self.back_image_label.refresh_pixmap(avail_w)
            if self._answer_revealed and self.back_section.isVisible():
                self._sync_back_section_height()
        elif (
            event.type() == QEvent.Type.Wheel
            and self.is_studying
            and self._current_card is not None
            and self._scratchpad_enabled
            and obj
            in (
                getattr(self, "study_card_frame", None),
                self._study_card_scroll.viewport()
                if hasattr(self, "_study_card_scroll")
                else None,
                getattr(self, "_study_card_inner", None),
            )
        ):
            mapped = self.scratchpad.mapFrom(obj, event.position().toPoint())
            pad_w = max(1, self.scratchpad.width())
            pad_h = max(1, self.scratchpad.height())
            if 0 <= mapped.x() <= pad_w and 0 <= mapped.y() <= pad_h:
                anchor = QPointF(float(mapped.x()), float(mapped.y()))
            else:
                anchor = QPointF(pad_w * 0.5, pad_h * 0.5)
            if self.scratchpad.handle_zoom_wheel(event, anchor=anchor):
                return True
        elif (
            hasattr(self, "deck_table")
            and obj is self.deck_table.viewport()
            and event.type() in (QEvent.Type.MouseMove, QEvent.Type.Leave)
        ):
            if event.type() == QEvent.Type.Leave:
                self._deck_table_delegate.set_hovered_row(-1)
            else:
                idx = self.deck_table.indexAt(event.position().toPoint())
                self._deck_table_delegate.set_hovered_row(idx.row() if idx.isValid() else -1)
        elif (
            obj is getattr(self, "deck_table", None)
            and event.type() == QEvent.Type.KeyPress
            and not self.overlay.is_open
            and not self.is_studying
            and not self.is_browsing
        ):
            key = event.key()
            mods = event.modifiers()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                delta = 1 if key == Qt.Key.Key_Down else -1
                if self._step_deck_selection(delta):
                    return True
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                row = self.deck_table.currentRow()
                if row >= 0:
                    self._on_deck_row_double_clicked(row, 0)
                    return True
            elif (
                mods == Qt.KeyboardModifier.NoModifier
                and key == Qt.Key.Key_B
                and self.store.workspace is not None
            ):
                self.show_browser()
                return True
        return super().eventFilter(obj, event)

    def _ensure_back_visible(self) -> None:
        if not self._answer_revealed or not self.back_section.isVisible():
            return
        self._sync_back_section_height()
        self._card_inner_layout.activate()
        self._study_card_scroll.ensureWidgetVisible(self.back_section, 0, 12)
        self.back_scroll_area.verticalScrollBar().setValue(0)

    def reveal_answer(self) -> None:
        if not self.is_studying or self._current_card is None or self._answer_revealed:
            return
        self._answer_revealed = True
        self._render_study_card()
        self._card_inner_layout.activate()
        QTimer.singleShot(0, self._ensure_back_visible)

    def rate_current_card(self, rating: Rating | int, *, now: datetime | None = None) -> None:
        if not self.is_studying or self._current_card is None or not self._answer_revealed:
            return
        ref = now if now is not None else self._study_now
        card_id = self._current_card.id
        rate = Rating(int(rating))
        if self._is_cram_study:
            if rate == Rating.AGAIN:
                insert_pos = min(len(self._study_queue), 2)
                self._study_queue.insert(insert_pos, card_id)
            else:
                self._cram_completed += 1
                self._session_completed += 1
        else:
            self.store.review_card(card_id, rate, now=ref)
            self.cardReviewed.emit(card_id)
            if (
                self._is_difficult_study
                and rate == Rating.AGAIN
                and card_id not in self._study_queue
            ):
                self._study_queue.append(card_id)
            elif rate != Rating.AGAIN:
                self._session_completed += 1
        self._scratchpad_card_id = None
        self.scratchpad.clear()
        self._load_next_card(now=ref)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        no_mods = mods == Qt.KeyboardModifier.NoModifier

        if self.overlay.is_open:
            if key == Qt.Key.Key_Escape:
                self.overlay.dismiss()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if self.is_browsing:
            if key == Qt.Key.Key_Escape:
                self.show_decks()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if not self.is_studying:
            if no_mods and key == Qt.Key.Key_B and self.store.workspace is not None:
                self.show_browser()
                event.accept()
                return
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                delta = 1 if key == Qt.Key.Key_Down else -1
                if self._step_deck_selection(delta):
                    event.accept()
                    return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.deck_table.currentRow() >= 0:
                self._on_deck_row_double_clicked(self.deck_table.currentRow(), 0)
                event.accept()
                return
            super().keyPressEvent(event)
            return

        # Modo de estudo ativo
        if key == Qt.Key.Key_Escape:
            if (
                self._current_card is not None
                and self._scratchpad_enabled
                and self.scratchpad.is_expanded
            ):
                self.set_scratchpad_expanded(False)
                event.accept()
                return
            self.show_decks()
            event.accept()
            return
        if no_mods and key == Qt.Key.Key_B:
            self.show_browser(self._active_deck_id)
            event.accept()
            return
        if self._current_card is not None:
            if no_mods and key == Qt.Key.Key_E:
                self.prompt_edit_current_card()
                event.accept()
                return
            if no_mods and key == Qt.Key.Key_D:
                self.toggle_scratchpad()
                event.accept()
                return
            if bool(mods & Qt.KeyboardModifier.ControlModifier) and self._scratchpad_enabled:
                if key == Qt.Key.Key_Z:
                    if self.scratchpad.undo():
                        event.accept()
                        return
                elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                    self.scratchpad.zoom_in()
                    event.accept()
                    return
                elif key == Qt.Key.Key_Minus:
                    self.scratchpad.zoom_out()
                    event.accept()
                    return
                elif key == Qt.Key.Key_0:
                    self.scratchpad.reset_view()
                    event.accept()
                    return
            if not self._answer_revealed and key in (
                Qt.Key.Key_Space,
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
            ):
                self.reveal_answer()
                event.accept()
                return
            if self._answer_revealed:
                key_map = {
                    Qt.Key.Key_1: Rating.AGAIN,
                    Qt.Key.Key_2: Rating.HARD,
                    Qt.Key.Key_3: Rating.GOOD,
                    Qt.Key.Key_4: Rating.EASY,
                }
                if key in key_map:
                    self.rate_current_card(key_map[key])
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _retranslate_scratchpad_ui(self) -> None:
        self.scratchpad_toggle_btn.setText(i18n.tr("flashcards.scratchpad.toggle"))
        self.scratchpad_toggle_btn.setToolTip(i18n.tr("flashcards.scratchpad.toggle_tooltip"))
        self.scratchpad_pen_btn.setToolTip(i18n.tr("flashcards.scratchpad.pen_tooltip"))
        self.scratchpad_eraser_btn.setToolTip(i18n.tr("flashcards.scratchpad.eraser_tooltip"))
        self.scratchpad_zoom_out_btn.setToolTip(i18n.tr("flashcards.scratchpad.zoom_out_tooltip"))
        self.scratchpad_zoom_reset_btn.setToolTip(
            i18n.tr("flashcards.scratchpad.zoom_reset_tooltip")
        )
        self.scratchpad_zoom_in_btn.setToolTip(i18n.tr("flashcards.scratchpad.zoom_in_tooltip"))
        self.scratchpad_expand_btn.setToolTip(
            i18n.tr(
                "flashcards.scratchpad.collapse_tooltip"
                if self.scratchpad.is_expanded
                else "flashcards.scratchpad.expand_tooltip"
            )
        )
        self.scratchpad_dots_btn.setToolTip(i18n.tr("flashcards.scratchpad.dots_tooltip"))
        self.scratchpad_undo_btn.setToolTip(i18n.tr("flashcards.scratchpad.undo_tooltip"))
        self.scratchpad_clear_btn.setToolTip(i18n.tr("flashcards.scratchpad.clear_tooltip"))
        for ckey, btn in self.scratchpad_color_btns.items():
            btn.setToolTip(i18n.tr(f"flashcards.scratchpad.color.{ckey}"))
        self.scratchpad.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.title_label.setText(i18n.tr("flashcards.title"))
        self.subtitle_label.setText(self._format_decks_summary())
        self.footer_label.setText(i18n.tr("flashcards.subtitle"))
        self.empty_decks_label.setText(i18n.tr("flashcards.empty_decks"))
        self.stats_action.setText(i18n.tr("flashcards.stats"))
        self.stats_action.setToolTip(i18n.tr("flashcards.stats_tooltip"))
        self.import_action.setText(i18n.tr("flashcards.import"))
        self.import_action.setToolTip(i18n.tr("flashcards.import_tooltip"))
        self.export_action.setText(i18n.tr("flashcards.export"))
        self.export_action.setToolTip(i18n.tr("flashcards.export_tooltip"))
        self.browse_cards_btn.setText(i18n.tr("flashcards.manage_cards"))
        self.browse_cards_btn.setToolTip(i18n.tr("flashcards.manage_cards_tooltip"))
        self.new_deck_action.setText(i18n.tr("flashcards.new_deck"))
        self.new_card_btn.setText(i18n.tr("flashcards.new_card"))
        self.free_review_action.setText(i18n.tr("flashcards.free_review.btn"))
        self.free_review_action.setToolTip(i18n.tr("flashcards.free_review.tooltip"))
        self.header_more_btn.setToolTip(i18n.tr("flashcards.more_tooltip"))
        self.cram_mode_badge.setText(i18n.tr("flashcards.free_review.badge"))
        self.study_more_btn.setToolTip(i18n.tr("flashcards.study.more_tooltip"))
        self.delete_card_action.setText(i18n.tr("flashcards.study.delete_card"))
        self.delete_card_action.setToolTip(i18n.tr("flashcards.study.delete_card_tooltip"))
        self.deck_table.setHorizontalHeaderLabels(
            [
                i18n.tr("flashcards.col.deck"),
                i18n.tr("flashcards.col.new"),
                i18n.tr("flashcards.col.learning"),
                i18n.tr("flashcards.col.review"),
                i18n.tr("flashcards.col.total"),
                i18n.tr("flashcards.col.actions"),
            ]
        )
        self.back_btn.setText(i18n.tr("flashcards.decks"))
        self.back_btn.setToolTip(i18n.tr("flashcards.decks_tooltip"))
        self.expanded_back_btn.setText(i18n.tr("flashcards.decks"))
        self.expanded_back_btn.setToolTip(i18n.tr("flashcards.decks_tooltip"))
        self.edit_card_btn.setText(i18n.tr("flashcards.edit"))
        self.edit_card_btn.setToolTip(i18n.tr("flashcards.study.edit_tooltip"))
        self.front_face_label.setText(i18n.tr("flashcards.front"))
        self.back_face_label.setText(i18n.tr("flashcards.back"))
        self.show_answer_btn.setAccessibleName(i18n.tr("flashcards.show_answer"))
        self.show_answer_text_label.setText(i18n.tr("flashcards.study.show_answer_label"))
        self.show_answer_keycap_label.setText(i18n.tr("flashcards.study.key_space"))
        self.done_back_btn.setText(i18n.tr("flashcards.back_to_decks"))
        self.done_add_card_btn.setText(i18n.tr("flashcards.new_card_in_deck"))
        self._retranslate_scratchpad_ui()
        self._update_study_due_button()
        self._populate_deck_table()
        if self.is_studying:
            self._update_study_counters()
            if self._current_card is not None:
                self._render_study_card()
        if hasattr(self.overlay, "retranslate_ui"):
            self.overlay.retranslate_ui()
        if hasattr(self, "browser_page") and hasattr(self.browser_page, "retranslate_ui"):
            self.browser_page.retranslate_ui()
