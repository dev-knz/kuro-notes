"""Tela editorial Today do Kuro Notes.

Consolida saudação dinâmica, próximo baralho de Flashcards pendente, tarefas da
nota diária / calendário de hoje, contagem regressiva de meta, progresso de
Pomodoro e scratchpad diário persistido localmente — reutilizando o motor de
estatísticas, PomodoroLogStore, ActiveStudyTracker, FlashcardStore e TaskStore.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, storage, tasks, theme
from .activity_tracker import ActiveStudyTracker
from .flashcards.store import FlashcardStore
from .pomodoro_log import PomodoroLogStore, format_focus_duration
from .profile_store import (
    DailyNoteTask,
    ProfileStore,
    compute_milestone_countdown,
    estimate_review_minutes,
    greeting_period_for_hour,
    parse_daily_note_tasks,
    toggle_daily_note_task_in_markdown,
)
from .stats_widgets import create_editorial_straight_serif_font
from .study_stats import build_study_dashboard, deduplicate_study_time, to_local_date
from .tasks import MONTH_NAMES_EN, MONTH_NAMES_PT, MONTH_SHORT_EN, MONTH_SHORT_PT, TaskStore
from .theme import Palette

TODAY_MAX_CONTENT_WIDTH = 1040
TODAY_MAX_VISIBLE_TASKS = 5
SCRATCHPAD_DEBOUNCE_MS = 400


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _format_eyebrow_date(ref_date: date, lang: str) -> tuple[str, str]:
    qdate = QDate(ref_date.year, ref_date.month, ref_date.day)
    idx = tasks.qdate_weekday_sunday_zero(qdate)
    if lang == i18n.LANG_PT_BR:
        weekday = tasks.WEEKDAY_FULL_PT[idx].upper()
        month = MONTH_NAMES_PT[ref_date.month - 1].upper()
        return weekday, f"{ref_date.day} {month} {ref_date.year}"
    weekday = tasks.WEEKDAY_FULL_EN[idx].upper()
    month = MONTH_NAMES_EN[ref_date.month - 1].upper()
    return weekday, f"{ref_date.day} {month} {ref_date.year}"


def _format_milestone_date(iso_date: str, lang: str) -> str:
    try:
        dt = date.fromisoformat(iso_date)
    except ValueError:
        return ""
    if lang == i18n.LANG_PT_BR:
        month = MONTH_SHORT_PT[dt.month - 1]
        return f"{dt.day} {month} {dt.year}"
    month = MONTH_SHORT_EN[dt.month - 1]
    return f"{month} {dt.day}, {dt.year}"


def _format_relative_last_review(last_day: date | None, ref_today: date, lang: str) -> str:
    if last_day is None:
        return ""
    delta = (ref_today - last_day).days
    if delta <= 0:
        return i18n.tr("today.study.last_today", lang)
    if delta == 1:
        return i18n.tr("today.study.last_yesterday", lang)
    return i18n.tr("today.study.last_days_ago", lang, days=delta)


class _MilestoneDividerWidget(QWidget):
    """Divisor horizontal hairline 1px com micro-ponto azul-ardósia à esquerda."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(10)
        self._palette: Palette = theme.palette(theme.LIGHT)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = self._palette
        is_blue = p.name == theme.BLUE
        is_dark = theme.is_dark_theme(p)

        dot_color = QColor("#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#4B637A"))
        line_color = QColor(
            190, 216, 248, 36
        ) if is_blue else (
            QColor(255, 255, 255, 22) if is_dark else QColor(28, 28, 26, 24)
        )

        cy = self.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(dot_color))
        painter.drawEllipse(QRectF(0.0, cy - 2.0, 4.0, 4.0))

        painter.setPen(QPen(line_color, 1.0))
        painter.drawLine(8, int(cy), self.width(), int(cy))
        painter.end()


class _PomodoroPipsWidget(QWidget):
    """Fila de pips quadrados arredondados (preenchido azul-ardósia vs contorno hairline)."""

    _PIP_SIZE = 12
    _PIP_GAP = 6
    _MAX_PER_ROW = 8

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._completed: int = 0
        self._goal: int = 4
        self._palette: Palette = theme.palette(theme.LIGHT)
        self._update_height()

    def set_progress(self, completed: int, goal: int) -> None:
        self._completed = max(0, int(completed))
        self._goal = max(1, int(goal))
        self._update_height()
        self.update()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def _update_height(self) -> None:
        rows = (self._goal + self._MAX_PER_ROW - 1) // self._MAX_PER_ROW
        h = rows * self._PIP_SIZE + max(0, rows - 1) * self._PIP_GAP + 2
        self.setFixedHeight(h)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = self._palette
        is_blue = p.name == theme.BLUE
        is_dark = theme.is_dark_theme(p)

        fill_color = QColor("#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#455E78"))
        empty_border = QColor(
            190, 216, 248, 72
        ) if is_blue else (
            QColor(255, 255, 255, 52) if is_dark else QColor(28, 28, 26, 48)
        )

        size = float(self._PIP_SIZE)
        step = float(self._PIP_SIZE + self._PIP_GAP)
        for idx in range(self._goal):
            row = idx // self._MAX_PER_ROW
            col = idx % self._MAX_PER_ROW
            x = col * step + 0.5
            y = row * step + 0.5
            rect = QRectF(x, y, size - 1.0, size - 1.0)
            if idx < self._completed:
                painter.setPen(QPen(fill_color, 1.0))
                painter.setBrush(QBrush(fill_color))
            else:
                painter.setPen(QPen(empty_border, 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, 2.5, 2.5)
        painter.end()


class _ClickableFrame(QFrame):
    """Frame clicável discreto (usado para abrir o Pomodoro ao clicar no bloco de foco)."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class TodayView(QWidget):
    """Tela editorial Today com revisão de flashcards, tarefas diárias, meta, Pomodoro e scratchpad."""

    startDeckReviewRequested = Signal(int)
    startUnifiedReviewRequested = Signal()
    openFlashcardsRequested = Signal()
    openDailyNoteRequested = Signal(str)
    openProfileSettingsRequested = Signal()
    openPomodoroRequested = Signal()
    dailyNoteFileChanged = Signal(Path)

    def __init__(
        self,
        *,
        profile_store: ProfileStore,
        task_store: TaskStore,
        flashcard_store: FlashcardStore,
        pomodoro_log: PomodoroLogStore,
        activity_tracker: ActiveStudyTracker | None = None,
        focus_minutes_provider: Callable[[], int] | None = None,
        now_provider: Callable[[], datetime] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TodayView")

        self._profile_store = profile_store
        self._task_store = task_store
        self._flashcard_store = flashcard_store
        self._pomodoro_log = pomodoro_log
        self._activity_tracker = activity_tracker
        self._focus_minutes_provider = focus_minutes_provider or (lambda: 25)
        self._now_provider = now_provider or (lambda: datetime.now().astimezone())

        self._workspace: Path | None = None
        self._palette: Palette = theme.palette(theme.LIGHT)
        self._language: str = i18n.get_language()
        self._selected_deck_id: int | None = None
        self._current_today_iso: str = self._now_provider().date().isoformat()
        self._loading_scratchpad: bool = False
        self._task_checkboxes: list[QCheckBox] = []

        self._scratchpad_timer = QTimer(self)
        self._scratchpad_timer.setSingleShot(True)
        self._scratchpad_timer.setInterval(SCRATCHPAD_DEBOUNCE_MS)
        self._scratchpad_timer.timeout.connect(self._flush_scratchpad)

        self._build_ui()
        self._profile_store.subscribe(self.refresh)
        self._task_store.subscribe(self.refresh)
        self.apply_theme(self._palette)
        self.retranslate_ui(self._language)
        self.refresh()

    # ------------------------------------------------------------------ #
    # Construção do layout editorial                                     #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("TodayScroll")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.viewport().setObjectName("TodayScrollViewport")

        outer = QWidget(self.scroll_area)
        outer.setObjectName("TodayCanvas")
        outer_layout = QHBoxLayout(outer)
        outer_layout.setContentsMargins(36, 32, 36, 28)
        outer_layout.setSpacing(0)

        outer_layout.addStretch(0)

        self.content_column = QWidget(outer)
        self.content_column.setObjectName("TodayCanvas")
        self.content_column.setMaximumWidth(TODAY_MAX_CONTENT_WIDTH)
        self.content_column.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        col_layout = QVBoxLayout(self.content_column)
        col_layout.setContentsMargins(0, 0, 0, 0)
        col_layout.setSpacing(0)

        # ---- 1. Cabeçalho ----
        self.eyebrow_label = QLabel(self.content_column)
        self.eyebrow_label.setObjectName("TodayEyebrow")
        col_layout.addWidget(self.eyebrow_label)
        col_layout.addSpacing(8)

        self.greeting_label = QLabel(self.content_column)
        self.greeting_label.setObjectName("TodayGreeting")
        self.greeting_label.setFont(create_editorial_straight_serif_font(34))
        self.greeting_label.setWordWrap(True)
        col_layout.addWidget(self.greeting_label)
        col_layout.addSpacing(6)

        self.subtitle_label = QLabel(self.content_column)
        self.subtitle_label.setObjectName("TodaySubtitle")
        self.subtitle_label.setWordWrap(True)
        col_layout.addWidget(self.subtitle_label)
        col_layout.addSpacing(32)

        # ---- 2. Corpo em 2 colunas (58% / 42%) + 1 divisor vertical hairline ----
        self.body_container = QWidget(self.content_column)
        self.body_container.setObjectName("TodayCanvas")
        self.body_container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        body_row = QHBoxLayout(self.body_container)
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(26)

        self.left_column = QWidget(self.body_container)
        self.left_column.setObjectName("TodayCanvas")
        self.left_column.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        left_col = QVBoxLayout(self.left_column)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(0)

        # 2a. TODAY'S STUDY & PRACTICE
        self.study_section_lbl = QLabel(self.left_column)
        self.study_section_lbl.setObjectName("TodaySectionLabel")
        left_col.addWidget(self.study_section_lbl)
        left_col.addSpacing(12)

        self.study_card = QFrame(self.left_column)
        self.study_card.setObjectName("TodayStudyCard")
        self.study_card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        study_card_layout = QVBoxLayout(self.study_card)
        study_card_layout.setContentsMargins(24, 20, 24, 20)
        study_card_layout.setSpacing(0)

        self.study_deck_title_lbl = QLabel(self.study_card)
        self.study_deck_title_lbl.setObjectName("TodayDeckTitle")
        self.study_deck_title_lbl.setFont(create_editorial_straight_serif_font(22))
        self.study_deck_title_lbl.setWordWrap(True)
        study_card_layout.addWidget(self.study_deck_title_lbl)
        study_card_layout.addSpacing(6)

        self.study_pending_lbl = QLabel(self.study_card)
        self.study_pending_lbl.setObjectName("TodayMetaText")
        self.study_pending_lbl.setWordWrap(True)
        study_card_layout.addWidget(self.study_pending_lbl)
        study_card_layout.addSpacing(16)

        # Pílula azul-ardósia compacta com triângulo preenchido + texto + micro-chip `{n} cards`
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)

        self.start_review_btn = QPushButton(self.study_card)
        self.start_review_btn.setObjectName("TodayReviewBtn")
        self.start_review_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_review_btn.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
        )
        self.start_review_btn.clicked.connect(self._on_start_review_clicked)

        review_btn_layout = QHBoxLayout(self.start_review_btn)
        review_btn_layout.setContentsMargins(14, 0, 10, 0)
        review_btn_layout.setSpacing(7)

        self._review_play_icon_lbl = QLabel(self.start_review_btn)
        self._review_play_icon_lbl.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._review_play_icon_lbl.setFixedSize(10, 10)
        review_btn_layout.addWidget(self._review_play_icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self.review_btn_text_lbl = QLabel(self.start_review_btn)
        self.review_btn_text_lbl.setObjectName("TodayReviewBtnText")
        self.review_btn_text_lbl.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        review_btn_layout.addWidget(self.review_btn_text_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self.review_btn_badge_lbl = QLabel(self.start_review_btn)
        self.review_btn_badge_lbl.setObjectName("TodayReviewBadge")
        self.review_btn_badge_lbl.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        review_btn_layout.addWidget(self.review_btn_badge_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        btn_row.addWidget(self.start_review_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.open_flashcards_btn = QPushButton(self.study_card)
        self.open_flashcards_btn.setObjectName("TodayGhostBtn")
        self.open_flashcards_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_flashcards_btn.clicked.connect(self.openFlashcardsRequested.emit)
        self.open_flashcards_btn.hide()
        btn_row.addWidget(self.open_flashcards_btn, 0, Qt.AlignmentFlag.AlignLeft)

        btn_row.addStretch(1)
        study_card_layout.addLayout(btn_row)
        study_card_layout.addSpacing(14)

        self.study_footer_lbl = QLabel(self.study_card)
        self.study_footer_lbl.setObjectName("TodayMutedText")
        self.study_footer_lbl.setWordWrap(True)
        study_card_layout.addWidget(self.study_footer_lbl)

        left_col.addWidget(self.study_card)
        left_col.addSpacing(28)

        # 2b. DAILY NOTE · YYYY-MM-DD
        daily_header = QHBoxLayout()
        daily_header.setContentsMargins(0, 0, 0, 0)
        daily_header.setSpacing(8)

        self.daily_section_lbl = QLabel(self.left_column)
        self.daily_section_lbl.setObjectName("TodaySectionLabel")
        daily_header.addWidget(self.daily_section_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        self.daily_edit_icon_btn = QToolButton(self.left_column)
        self.daily_edit_icon_btn.setObjectName("TodayIconBtn")
        self.daily_edit_icon_btn.setFixedSize(24, 24)
        self.daily_edit_icon_btn.setIconSize(QSize(13, 13))
        self.daily_edit_icon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.daily_edit_icon_btn.clicked.connect(self._on_open_daily_note_clicked)
        daily_header.addWidget(self.daily_edit_icon_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        left_col.addLayout(daily_header)
        left_col.addSpacing(10)

        self.tasks_container = QWidget(self.left_column)
        self.tasks_container.setObjectName("TodayCanvas")
        self._tasks_layout = QVBoxLayout(self.tasks_container)
        self._tasks_layout.setContentsMargins(0, 0, 0, 0)
        self._tasks_layout.setSpacing(6)
        left_col.addWidget(self.tasks_container)

        self.daily_empty_lbl = QLabel(self.left_column)
        self.daily_empty_lbl.setObjectName("TodayMutedText")
        self.daily_empty_lbl.setWordWrap(True)
        left_col.addWidget(self.daily_empty_lbl)

        self.daily_more_lbl = QLabel(self.left_column)
        self.daily_more_lbl.setObjectName("TodayMutedText")
        self.daily_more_lbl.hide()
        left_col.addWidget(self.daily_more_lbl)

        left_col.addSpacing(14)

        daily_btn_row = QHBoxLayout()
        daily_btn_row.setContentsMargins(0, 0, 0, 0)
        self.open_daily_note_btn = QPushButton(self.left_column)
        self.open_daily_note_btn.setObjectName("TodayGhostBtn")
        self.open_daily_note_btn.setIconSize(QSize(13, 13))
        self.open_daily_note_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_daily_note_btn.clicked.connect(self._on_open_daily_note_clicked)
        daily_btn_row.addWidget(self.open_daily_note_btn, 0, Qt.AlignmentFlag.AlignLeft)
        daily_btn_row.addStretch(1)
        left_col.addLayout(daily_btn_row)
        left_col.addStretch(1)

        # Divisor vertical hairline 1px alinhado à altura real do bloco das 2 colunas
        self.vertical_divider = QFrame(self.body_container)
        self.vertical_divider.setObjectName("TodayVerticalDivider")
        self.vertical_divider.setFixedWidth(1)
        self.vertical_divider.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding
        )

        # ---- Coluna direita ----
        self.right_column = QWidget(self.body_container)
        self.right_column.setObjectName("TodayCanvas")
        self.right_column.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        right_col = QVBoxLayout(self.right_column)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        self.focus_section_lbl = QLabel(self.right_column)
        self.focus_section_lbl.setObjectName("TodaySectionLabel")
        right_col.addWidget(self.focus_section_lbl)
        right_col.addSpacing(14)

        # Milestone block
        self.milestone_title_lbl = QLabel(self.right_column)
        self.milestone_title_lbl.setObjectName("TodayMilestoneTitle")
        self.milestone_title_lbl.setFont(create_editorial_straight_serif_font(20))
        self.milestone_title_lbl.setWordWrap(True)
        right_col.addWidget(self.milestone_title_lbl)
        right_col.addSpacing(4)

        self.milestone_detail_lbl = QLabel(self.right_column)
        self.milestone_detail_lbl.setObjectName("TodayMutedText")
        self.milestone_detail_lbl.setWordWrap(True)
        right_col.addWidget(self.milestone_detail_lbl)

        self.milestone_setup_btn = QPushButton(self.right_column)
        self.milestone_setup_btn.setObjectName("TodayLinkBtn")
        self.milestone_setup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.milestone_setup_btn.clicked.connect(self.openProfileSettingsRequested.emit)
        self.milestone_setup_btn.hide()
        right_col.addWidget(self.milestone_setup_btn, 0, Qt.AlignmentFlag.AlignLeft)

        right_col.addSpacing(16)
        self.milestone_divider = _MilestoneDividerWidget(self.right_column)
        right_col.addWidget(self.milestone_divider)
        right_col.addSpacing(16)

        # Pomodoro Focus block
        self.pomodoro_block = _ClickableFrame(self.right_column)
        self.pomodoro_block.setObjectName("TodayCanvas")
        self.pomodoro_block.clicked.connect(self.openPomodoroRequested.emit)
        pomo_layout = QVBoxLayout(self.pomodoro_block)
        pomo_layout.setContentsMargins(0, 0, 0, 0)
        pomo_layout.setSpacing(0)

        self.pomodoro_title_lbl = QLabel(self.pomodoro_block)
        self.pomodoro_title_lbl.setObjectName("TodayPomodoroTitle")
        self.pomodoro_title_lbl.setFont(create_editorial_straight_serif_font(20))
        pomo_layout.addWidget(self.pomodoro_title_lbl)
        pomo_layout.addSpacing(4)

        self.pomodoro_cycles_lbl = QLabel(self.pomodoro_block)
        self.pomodoro_cycles_lbl.setObjectName("TodayMetaText")
        pomo_layout.addWidget(self.pomodoro_cycles_lbl)
        pomo_layout.addSpacing(2)

        self.pomodoro_focused_lbl = QLabel(self.pomodoro_block)
        self.pomodoro_focused_lbl.setObjectName("TodayMutedText")
        pomo_layout.addWidget(self.pomodoro_focused_lbl)
        pomo_layout.addSpacing(12)

        self.pomodoro_pips = _PomodoroPipsWidget(self.pomodoro_block)
        pomo_layout.addWidget(self.pomodoro_pips)

        right_col.addWidget(self.pomodoro_block)
        right_col.addSpacing(24)

        # SCRATCHPAD soft card
        self.scratchpad_card = QFrame(self.right_column)
        self.scratchpad_card.setObjectName("TodayScratchpadCard")
        self.scratchpad_card.setProperty("focused", False)
        self.scratchpad_card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.scratchpad_card.setMinimumHeight(156)
        sp_layout = QVBoxLayout(self.scratchpad_card)
        sp_layout.setContentsMargins(18, 14, 18, 14)
        sp_layout.setSpacing(8)

        self.scratchpad_section_lbl = QLabel(self.scratchpad_card)
        self.scratchpad_section_lbl.setObjectName("TodaySectionLabel")
        sp_layout.addWidget(self.scratchpad_section_lbl)

        self.scratchpad_edit = QPlainTextEdit(self.scratchpad_card)
        self.scratchpad_edit.setObjectName("TodayScratchpadEdit")
        self.scratchpad_edit.setFrameShape(QFrame.Shape.NoFrame)
        self.scratchpad_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.scratchpad_edit.setMinimumHeight(104)
        self.scratchpad_edit.setMaximumHeight(160)
        self.scratchpad_edit.setTabChangesFocus(True)
        self.scratchpad_edit.textChanged.connect(self._on_scratchpad_text_changed)
        self.scratchpad_edit.installEventFilter(self)
        sp_layout.addWidget(self.scratchpad_edit)

        right_col.addWidget(self.scratchpad_card)
        right_col.addStretch(1)

        body_row.addWidget(self.left_column, 58)
        body_row.addWidget(self.vertical_divider, 0)
        body_row.addWidget(self.right_column, 42)
        col_layout.addWidget(self.body_container, 0)

        col_layout.addSpacing(40)

        # ---- 3. Rodapé alinhado à mesma largura editorial acima de hairline 1px ----
        self.footer_divider = QFrame(self.content_column)
        self.footer_divider.setObjectName("TodayFooterDivider")
        self.footer_divider.setFixedHeight(1)
        col_layout.addWidget(self.footer_divider)
        col_layout.addSpacing(12)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(12)

        self.footer_left_lbl = QLabel(self.content_column)
        self.footer_left_lbl.setObjectName("TodayFooterLeft")
        footer_row.addWidget(self.footer_left_lbl, 1, Qt.AlignmentFlag.AlignLeft)

        self.footer_right_lbl = QLabel(self.content_column)
        self.footer_right_lbl.setObjectName("TodayFooterRight")
        footer_row.addWidget(self.footer_right_lbl, 0, Qt.AlignmentFlag.AlignRight)

        col_layout.addLayout(footer_row)
        col_layout.addStretch(1)

        outer_layout.addWidget(self.content_column, 1)
        outer_layout.addStretch(0)

        self.scroll_area.setWidget(outer)
        root_layout.addWidget(self.scroll_area, 1)

    # ------------------------------------------------------------------ #
    # API pública                                                        #
    # ------------------------------------------------------------------ #

    def set_workspace(self, workspace: Path | None) -> None:
        self._workspace = Path(workspace).expanduser().resolve() if workspace is not None else None
        self.refresh()

    def focus_scratchpad(self) -> None:
        self.scratchpad_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def flush_scratchpad(self) -> None:
        """Persiste imediatamente qualquer edição pendente no scratchpad."""
        if self._scratchpad_timer.isActive():
            self._scratchpad_timer.stop()
        self._flush_scratchpad()

    def retranslate_ui(self, language: str | None = None) -> None:
        self._language = (
            i18n.normalize_language(language) if language is not None else i18n.get_language()
        )
        t = lambda key, **kw: i18n.tr(key, self._language, **kw)  # noqa: E731

        self.study_section_lbl.setText(t("today.section.study"))
        self.review_btn_text_lbl.setText(t("today.study.start_review"))
        self.open_flashcards_btn.setText(t("today.study.open_flashcards"))
        self.daily_edit_icon_btn.setToolTip(t("today.daily.edit_tooltip"))
        self.open_daily_note_btn.setText(t("today.daily.open_btn"))
        self.daily_empty_lbl.setText(t("today.daily.empty"))
        self.focus_section_lbl.setText(t("today.section.focus"))
        self.milestone_setup_btn.setText(t("today.milestone.set_in_settings"))
        self.pomodoro_title_lbl.setText(t("today.pomodoro.title"))
        self.pomodoro_block.setToolTip(t("today.pomodoro.start_tooltip"))
        self.scratchpad_section_lbl.setText(t("today.section.scratchpad"))
        self.scratchpad_edit.setPlaceholderText(t("today.scratchpad.placeholder"))
        self.footer_right_lbl.setText(
            t("today.footer.saving")
            if self._scratchpad_timer.isActive()
            else t("today.footer.saved")
        )
        self.refresh()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        is_blue = p.name == theme.BLUE
        is_dark = theme.is_dark_theme(p)
        play_fg = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
        self._review_play_icon_lbl.setPixmap(
            icons.icon("play_filled", play_fg, size=10).pixmap(10, 10)
        )
        self.daily_edit_icon_btn.setIcon(icons.icon("pencil", p.muted, size=13))
        self.open_daily_note_btn.setIcon(icons.icon("pencil", p.muted, size=13))
        self.milestone_divider.apply_theme(p)
        self.pomodoro_pips.apply_theme(p)
        for widget in (
            self,
            self.scroll_area,
            self.study_card,
            self.scratchpad_card,
            self.start_review_btn,
            self.open_flashcards_btn,
            self.open_daily_note_btn,
            self.daily_edit_icon_btn,
            self.milestone_setup_btn,
            self.scratchpad_edit,
            *self._task_checkboxes,
        ):
            _repolish(widget)

    # ------------------------------------------------------------------ #
    # Atualização de dados reais                                         #
    # ------------------------------------------------------------------ #

    def refresh(self) -> None:
        now = self._now_provider()
        ref_today = now.date()
        today_iso = ref_today.isoformat()
        lang = self._language
        t = lambda key, **kw: i18n.tr(key, lang, **kw)  # noqa: E731
        profile = self._profile_store.profile

        # 1. Coleta dados reais compartilhados (Pomodoro + atividade + Flashcards)
        pomo_sessions = self._pomodoro_log.list_sessions()
        activity_segments = (
            self._activity_tracker.list_segments() if self._activity_tracker is not None else []
        )
        decks = self._flashcard_store.list_decks() if self._flashcard_store.db_path else []
        cards = self._flashcard_store.list_cards() if self._flashcard_store.db_path else []
        review_logs = (
            self._flashcard_store.list_review_logs() if self._flashcard_store.db_path else []
        )

        dashboard = build_study_dashboard(
            pomo_sessions,
            decks,
            cards,
            review_logs,
            activity_entries=activity_segments,
            period_days=30,
            heatmap_days=90,
            forecast_days=7,
            today=ref_today,
        )

        # 2. Cabeçalho: eyebrow + saudação por hora local
        streak = dashboard.heatmap.current_streak
        weekday_str, date_str = _format_eyebrow_date(ref_today, lang)
        eyebrow_key = "today.eyebrow.streak_one" if streak == 1 else "today.eyebrow.streak_other"
        self.eyebrow_label.setText(
            t(eyebrow_key, weekday=weekday_str, date=date_str, count=streak)
        )

        period = greeting_period_for_hour(now.hour)
        if profile.display_name:
            self.greeting_label.setText(
                t(f"today.greeting.{period}_named", name=profile.display_name)
            )
        else:
            self.greeting_label.setText(t(f"today.greeting.{period}"))

        # 3. Study & Practice card (seleciona baralho com maior número de cards pendentes)
        due_decks = [d for d in decks if d.due_total > 0]
        due_decks.sort(key=lambda d: (-d.due_total, d.name.casefold()))
        total_due_cards = sum(d.due_total for d in due_decks)

        if due_decks:
            top_deck = due_decks[0]
            self._selected_deck_id = top_deck.id
            pending_count = top_deck.due_total
            est_min = estimate_review_minutes(pending_count)
            self.study_deck_title_lbl.setText(top_deck.name)
            pending_key = (
                "today.study.pending_one" if pending_count == 1 else "today.study.pending_other"
            )
            self.study_pending_lbl.setText(t(pending_key, count=pending_count, minutes=est_min))
            badge_key = (
                "today.study.cards_badge_one"
                if pending_count == 1
                else "today.study.cards_badge_other"
            )
            self.review_btn_badge_lbl.setText(t(badge_key, count=pending_count))
            self.start_review_btn.show()
            self.open_flashcards_btn.hide()
            self._update_review_button_width()
        else:
            self._selected_deck_id = None
            self.study_deck_title_lbl.setText(t("today.study.caught_up_title"))
            self.study_pending_lbl.setText(t("today.study.caught_up_desc"))
            self.start_review_btn.hide()
            self.open_flashcards_btn.show()

        # Última revisão + retenção atual (reutilizando review_logs e dashboard.period_accuracy)
        last_review_day: date | None = None
        for log in review_logs:
            day = to_local_date(log.reviewed_at, assume_utc_if_naive=True)
            if day is not None and (last_review_day is None or day > last_review_day):
                last_review_day = day

        if last_review_day is None:
            self.study_footer_lbl.setText(t("today.study.no_reviews"))
        else:
            last_str = _format_relative_last_review(last_review_day, ref_today, lang)
            if dashboard.period_accuracy is not None:
                self.study_footer_lbl.setText(
                    t(
                        "today.study.last_review_recall",
                        last=last_str,
                        recall=int(round(dashboard.period_accuracy)),
                    )
                )
            else:
                self.study_footer_lbl.setText(t("today.study.last_review_only", last=last_str))

        # 4. Daily Note tasks + Calendar tasks de hoje
        self.daily_section_lbl.setText(t("today.section.daily_note", date=today_iso))
        pending_tasks_count = self._refresh_daily_tasks(today_iso)

        # Subtítulo dinâmico com singular/plural correto
        self.subtitle_label.setText(self._build_subtitle(total_due_cards, pending_tasks_count))

        # 5. Milestone countdown
        self._refresh_milestone(ref_today)

        # 6. Pomodoro Focus (ciclos hoje + tempo ativo deduplicado hoje)
        pomo_summary = self._pomodoro_log.summarize(days=1, today=ref_today)
        slices, _, _ = deduplicate_study_time(pomo_sessions, activity_segments)
        today_active_secs = sum(sl.duration_seconds for sl in slices if sl.day == ref_today)
        today_active_min = (
            max(1, int(round(today_active_secs / 60.0))) if today_active_secs >= 30 else 0
        )
        goal_cycles = profile.daily_pomodoro_goal
        focus_min = max(1, int(self._focus_minutes_provider()))
        goal_min = goal_cycles * focus_min

        self.pomodoro_cycles_lbl.setText(
            t("today.pomodoro.cycles", done=pomo_summary.today_cycles, goal=goal_cycles)
        )
        self.pomodoro_focused_lbl.setText(
            t(
                "today.pomodoro.focused",
                active=format_focus_duration(today_active_min),
                goal_min=goal_min,
            )
        )
        self.pomodoro_pips.set_progress(pomo_summary.today_cycles, goal_cycles)

        # 7. Scratchpad diário (recarrega ao trocar o dia ou quando não está editando)
        if today_iso != self._current_today_iso or not self.scratchpad_edit.hasFocus():
            self._current_today_iso = today_iso
            saved_pad = self._profile_store.get_scratchpad(today_iso)
            if self.scratchpad_edit.toPlainText() != saved_pad and not self._scratchpad_timer.isActive():
                self._loading_scratchpad = True
                try:
                    self.scratchpad_edit.setPlainText(saved_pad)
                finally:
                    self._loading_scratchpad = False

        # 8. Rodapé
        if profile.display_name:
            self.footer_left_lbl.setText(t("today.footer.named", name=profile.display_name))
        else:
            self.footer_left_lbl.setText(t("today.footer.local"))
        if not self._scratchpad_timer.isActive():
            self.footer_right_lbl.setText(t("today.footer.saved"))

    def _build_subtitle(self, cards_due: int, tasks_pending: int) -> str:
        t = lambda key, **kw: i18n.tr(key, self._language, **kw)  # noqa: E731
        if cards_due <= 0 and tasks_pending <= 0:
            return t("today.subtitle.all_caught_up")
        if cards_due > 0 and tasks_pending <= 0:
            key = (
                "today.subtitle.cards_only_one"
                if cards_due == 1
                else "today.subtitle.cards_only_other"
            )
            return t(key, count=cards_due)
        if cards_due <= 0 and tasks_pending > 0:
            key = (
                "today.subtitle.tasks_only_one"
                if tasks_pending == 1
                else "today.subtitle.tasks_only_other"
            )
            return t(key, count=tasks_pending)
        cards_part = t(
            "today.subtitle.cards_part_one" if cards_due == 1 else "today.subtitle.cards_part_other",
            count=cards_due,
        )
        tasks_part = t(
            "today.subtitle.tasks_part_one"
            if tasks_pending == 1
            else "today.subtitle.tasks_part_other",
            count=tasks_pending,
        )
        return t("today.subtitle.both", cards_part=cards_part, tasks_part=tasks_part)

    def _refresh_milestone(self, ref_today: date) -> None:
        profile = self._profile_store.profile
        t = lambda key, **kw: i18n.tr(key, self._language, **kw)  # noqa: E731

        title = profile.milestone_title.strip()
        detail = profile.milestone_detail.strip()
        iso_date = profile.milestone_date.strip()

        if not title and not iso_date:
            self.milestone_title_lbl.setText(t("today.milestone.empty_title"))
            self.milestone_detail_lbl.hide()
            self.milestone_setup_btn.show()
            return

        self.milestone_setup_btn.hide()
        display_title = title or t("settings.profile.milestone.title")
        delta = compute_milestone_countdown(iso_date, today=ref_today) if iso_date else None

        if delta is None:
            self.milestone_title_lbl.setText(display_title)
        elif delta > 1:
            self.milestone_title_lbl.setText(
                t("today.milestone.days_until_other", days=delta, title=display_title)
            )
        elif delta == 1:
            self.milestone_title_lbl.setText(
                t("today.milestone.days_until_one", days=1, title=display_title)
            )
        elif delta == 0:
            self.milestone_title_lbl.setText(t("today.milestone.today", title=display_title))
        else:
            ago = abs(delta)
            key = "today.milestone.passed_one" if ago == 1 else "today.milestone.passed_other"
            self.milestone_title_lbl.setText(t(key, title=display_title, days=ago))

        parts: list[str] = []
        if detail:
            parts.append(detail)
        if iso_date:
            formatted = _format_milestone_date(iso_date, self._language)
            if formatted:
                parts.append(formatted)
        if parts:
            self.milestone_detail_lbl.setText(" · ".join(parts))
            self.milestone_detail_lbl.show()
        else:
            self.milestone_detail_lbl.hide()

    def _clear_task_widgets(self) -> None:
        self._task_checkboxes.clear()
        while self._tasks_layout.count():
            item = self._tasks_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _refresh_daily_tasks(self, today_iso: str) -> int:
        self._clear_task_widgets()
        note_tasks: list[DailyNoteTask] = []
        note_path: Path | None = None
        if self._workspace is not None:
            candidate = storage.daily_note_path(self._workspace, today_iso)
            if candidate.is_file():
                note_path = candidate
                try:
                    note_tasks = parse_daily_note_tasks(storage.read_note(candidate))
                except OSError:
                    note_tasks = []

        calendar_tasks = self._task_store.tasks_for_date(today_iso)

        # Combina tarefas da nota diária (prioridade) + tarefas do calendário para hoje
        combined: list[tuple[str, str, bool, object]] = []
        for nt in note_tasks:
            combined.append(("note", nt.text, nt.done, nt.line_index))
        for ct in calendar_tasks:
            combined.append(("store", str(ct["text"]), bool(ct["done"]), str(ct["id"])))

        pending_total = sum(1 for _src, _txt, done, _ref in combined if not done)
        if not combined:
            self.tasks_container.hide()
            self.daily_empty_lbl.show()
            self.daily_more_lbl.hide()
            return 0

        self.daily_empty_lbl.hide()
        self.tasks_container.show()

        visible = combined[:TODAY_MAX_VISIBLE_TASKS]
        for src, text, done, ref in visible:
            cb = QCheckBox(text, self.tasks_container)
            cb.setObjectName("TodayTaskCheck")
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.setChecked(done)
            cb.setProperty("done", done)
            if src == "note" and note_path is not None:
                cb.toggled.connect(
                    lambda _checked, p=note_path, line_idx=int(ref): self._on_daily_note_task_toggled(
                        p, line_idx
                    )
                )
            else:
                cb.toggled.connect(
                    lambda _checked, task_id=str(ref): self._task_store.toggle_task(task_id)
                )
            self._tasks_layout.addWidget(cb)
            self._task_checkboxes.append(cb)
            _repolish(cb)

        extra = len(combined) - len(visible)
        if extra > 0:
            self.daily_more_lbl.setText(
                i18n.tr("today.daily.more_tasks", self._language, count=extra)
            )
            self.daily_more_lbl.show()
        else:
            self.daily_more_lbl.hide()

        return pending_total

    def _update_review_button_width(self) -> None:
        self.review_btn_text_lbl.adjustSize()
        self.review_btn_badge_lbl.adjustSize()
        layout = self.start_review_btn.layout()
        if layout is not None:
            layout.activate()
            hint = layout.sizeHint().width()
            self.start_review_btn.setFixedWidth(max(120, hint + 4))

    # ------------------------------------------------------------------ #
    # Interações                                                         #
    # ------------------------------------------------------------------ #

    def _on_start_review_clicked(self) -> None:
        if self._selected_deck_id is not None:
            self.startDeckReviewRequested.emit(self._selected_deck_id)
        else:
            self.startUnifiedReviewRequested.emit()

    def _on_open_daily_note_clicked(self) -> None:
        self.openDailyNoteRequested.emit(self._now_provider().date().isoformat())

    def _on_daily_note_task_toggled(self, note_path: Path, line_index: int) -> None:
        if not note_path.is_file():
            return
        try:
            current_md = storage.read_note(note_path)
            updated_md = toggle_daily_note_task_in_markdown(current_md, line_index)
            if updated_md != current_md:
                storage.write_note(note_path, updated_md)
                self.dailyNoteFileChanged.emit(note_path)
        except OSError:
            pass
        self.refresh()

    def _on_scratchpad_text_changed(self) -> None:
        if self._loading_scratchpad:
            return
        self.footer_right_lbl.setText(i18n.tr("today.footer.saving", self._language))
        self._scratchpad_timer.start()

    def _flush_scratchpad(self) -> None:
        text = self.scratchpad_edit.toPlainText()
        self._profile_store.set_scratchpad(text, self._current_today_iso, notify=False)
        self.footer_right_lbl.setText(i18n.tr("today.footer.saved", self._language))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.scratchpad_edit:
            if event.type() == QEvent.Type.FocusIn:
                self.scratchpad_card.setProperty("focused", True)
                _repolish(self.scratchpad_card)
            elif event.type() == QEvent.Type.FocusOut:
                self.scratchpad_card.setProperty("focused", False)
                _repolish(self.scratchpad_card)
                if self._scratchpad_timer.isActive():
                    self.flush_scratchpad()
        return super().eventFilter(obj, event)
