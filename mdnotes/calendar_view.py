"""Aba de Calendário minimalista integrada à paleta do Kuro Notes com marcação de tarefas por dia."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QPoint, QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, storage
from .activity_tracker import ActiveStudyTracker
from .flashcards.store import DeckReviewSummary, FlashcardStore
from .pomodoro_log import FocusSummary, PomodoroLogStore, format_focus_duration
from .right_sidebar import TASK_ID_ROLE, TaskRowWidget
from .study_stats_panel import StudyStatsPanel
from .tasks import (
    TaskStore,
    format_day_heading,
    format_month_year,
    normalize_iso_date,
    parse_iso_date,
    qdate_weekday_sunday_zero,
)
from .theme import DARK, Palette

# Cores sutis de destaque harmônicas com o restante do aplicativo (Pomodoro / Notion)
_TODAY_ACCENT_LIGHT = "#c45544"
_TODAY_ACCENT_DARK = "#e07a6a"
_PENDING_DOT_LIGHT = "#4a749c"
_PENDING_DOT_DARK = "#709cc7"
_DONE_DOT_LIGHT = "#3f846b"
_DONE_DOT_DARK = "#63ab8f"
_FLASHCARD_ACCENT_LIGHT = "#7a5ea8"
_FLASHCARD_ACCENT_DARK = "#a78fd0"
_DAILY_NOTE_DOT_LIGHT = "#c2823a"
_DAILY_NOTE_DOT_DARK = "#dfa45b"


def _accent_colors(palette: Palette | None) -> tuple[str, str, str]:
    is_dark = palette is not None and palette.name == DARK
    if is_dark:
        return _TODAY_ACCENT_DARK, _PENDING_DOT_DARK, _DONE_DOT_DARK
    return _TODAY_ACCENT_LIGHT, _PENDING_DOT_LIGHT, _DONE_DOT_LIGHT


def _flashcard_accent_color(palette: Palette | None) -> str:
    is_dark = palette is not None and palette.name == DARK
    return _FLASHCARD_ACCENT_DARK if is_dark else _FLASHCARD_ACCENT_LIGHT


def _daily_note_dot_color(palette: Palette | None) -> str:
    is_dark = palette is not None and palette.name == DARK
    return _DAILY_NOTE_DOT_DARK if is_dark else _DAILY_NOTE_DOT_LIGHT


def format_cell_review_label(reviews: list[DeckReviewSummary]) -> str:
    """Formata o rótulo compacto exibido na célula do calendário para revisões de flashcards."""
    total = sum(r.count for r in reviews)
    if total <= 0:
        return ""
    if len(reviews) == 1:
        return f"{reviews[0].deck_name} · {total}"
    unit = "card" if total == 1 else "cards"
    return f"{total} {unit}"


def format_deck_review_row(summary: DeckReviewSummary) -> str:
    """Formata o texto da linha de um baralho na seção de revisões do dia."""
    unit = "card" if summary.count == 1 else "cards"
    return f"{summary.deck_name} — {summary.count} {unit}"


class _DatePickerDialog(QDialog):
    """Diálogo compacto para escolher uma nova data para uma tarefa."""

    def __init__(self, initial: QDate, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Alterar data da tarefa")
        self.setModal(True)
        self.setFixedWidth(280)

        label = QLabel("Escolha o dia no calendário:")
        self.date_edit = QDateEdit(initial, self)
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if ok_btn is not None:
            ok_btn.setText("Salvar")
        if cancel_btn is not None:
            cancel_btn.setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(label)
        layout.addWidget(self.date_edit)
        layout.addWidget(buttons)

    def selected_date(self) -> QDate:
        return self.date_edit.date()


class _CalendarDayCell(QWidget):
    """Célula de dia do calendário mensal com renderização limpa de tarefas agendadas."""

    dateSelected = Signal(QDate)
    dayClicked = Signal(QDate)
    dateActivated = Signal(QDate)
    contextMenuRequested = Signal(QDate, QPoint)

    def __init__(self, row: int, col: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._row = row
        self._col = col
        self._date: QDate = QDate.currentDate()
        self._in_month: bool = True
        self._is_today: bool = False
        self._is_selected: bool = False
        self._hovered: bool = False
        self._has_daily_note: bool = False
        self._focus_minutes: int = 0
        self._tasks: list[dict] = []
        self._reviews: list[DeckReviewSummary] = []
        self._palette: Palette | None = None

        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(46, 52)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)

    @property
    def date(self) -> QDate:
        return QDate(self._date)

    @property
    def reviews(self) -> list[DeckReviewSummary]:
        return list(self._reviews)

    @property
    def has_daily_note(self) -> bool:
        return self._has_daily_note

    @property
    def focus_minutes(self) -> int:
        return self._focus_minutes

    def set_data(
        self,
        *,
        date: QDate,
        in_month: bool,
        is_today: bool,
        is_selected: bool,
        tasks: list[dict],
        reviews: list[DeckReviewSummary] | None = None,
        has_daily_note: bool = False,
        focus_minutes: int = 0,
        palette: Palette | None,
    ) -> None:
        self._date = QDate(date)
        self._in_month = in_month
        self._is_today = is_today
        self._is_selected = is_selected
        self._has_daily_note = bool(has_daily_note)
        self._focus_minutes = max(0, int(focus_minutes))
        self._tasks = list(tasks)
        self._reviews = list(reviews or [])
        self._palette = palette
        self._update_tooltip()
        self.update()

    def set_palette(self, palette: Palette | None) -> None:
        self._palette = palette
        self.update()

    def _update_tooltip(self) -> None:
        lines = [format_day_heading(self._date)]
        if self._has_daily_note:
            iso = self._date.toString("yyyy-MM-dd")
            lines.append(f"Nota do dia: {storage.DAILY_NOTES_DIR_NAME}/{iso}{storage.NOTE_SUFFIX}")
        if self._focus_minutes > 0:
            lines.append(
                i18n.tr(
                    "calendar.tooltip.focus_time",
                    duration=format_focus_duration(self._focus_minutes),
                )
            )
        if self._tasks:
            for t in self._tasks[:8]:
                mark = "☑" if t["done"] else "☐"
                lines.append(f"{mark} {t['text']}")
            if len(self._tasks) > 8:
                lines.append(f"+{len(self._tasks) - 8} mais…")
        if self._reviews:
            lines.append("Revisões de Flashcards:")
            for summary in self._reviews[:6]:
                lines.append(f"• {format_deck_review_row(summary)}")
            if len(self._reviews) > 6:
                lines.append(f"+{len(self._reviews) - 6} baralhos…")
        if not self._tasks and not self._reviews and not self._has_daily_note and not self._focus_minutes:
            lines.append("Clique para abrir ou criar a nota do dia")
        self.setToolTip("\n".join(lines))

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.dateSelected.emit(QDate(self._date))
            self.dayClicked.emit(QDate(self._date))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.dateActivated.emit(QDate(self._date))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _on_context_menu(self, pos: QPoint) -> None:
        self.dateSelected.emit(QDate(self._date))
        self.contextMenuRequested.emit(QDate(self._date), self.mapToGlobal(pos))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        p = self._palette
        bg_in = QColor(p.input_bg if p else "#ffffff")
        bg_out = QColor(p.sidebar_bg if p else "#f1efe9")
        hover_c = QColor(p.hover if p else "#eae8e1")
        selected_c = QColor(p.selected if p else "#e2dfd7")
        border_c = QColor(p.border if p else "#e2e0d8")
        accent_c = QColor(p.accent if p else "#8c9aa8")
        text_c = QColor(p.text if p else "#37352f")
        text_strong_c = QColor(p.text_strong if p else "#262521")
        muted_c = QColor(p.muted if p else "#85837c")
        today_hex, pending_hex, done_hex = _accent_colors(p)
        today_c = QColor(today_hex)
        pending_c = QColor(pending_hex)
        done_c = QColor(done_hex)

        w = float(self.width())
        h = float(self.height())
        full_rect = QRectF(0, 0, w, h)

        # Arredonda apenas os cantos inferiores externos do cartão da grade
        if self._row == 5 and self._col in (0, 6):
            r = 11.0
            clip = QPainterPath()
            if self._col == 0:
                clip.moveTo(0, 0)
                clip.lineTo(w, 0)
                clip.lineTo(w, h)
                clip.lineTo(r, h)
                clip.quadTo(0, h, 0, h - r)
                clip.closeSubpath()
            else:
                clip.moveTo(0, 0)
                clip.lineTo(w, 0)
                clip.lineTo(w, h - r)
                clip.quadTo(w, h, w - r, h)
                clip.lineTo(0, h)
                clip.closeSubpath()
            painter.setClipPath(clip)

        # Fundo da célula
        if self._is_selected:
            fill = selected_c
        elif self._hovered:
            fill = hover_c
        elif self._in_month:
            fill = bg_in
        else:
            fill = bg_out
        painter.fillRect(full_rect, fill)

        # Linhas divisórias da grade (1px fino, sem duplicação)
        grid_pen = QPen(border_c, 1.0)
        painter.setPen(grid_pen)
        if self._col < 6:
            painter.drawLine(QPointF(w - 0.5, 0), QPointF(w - 0.5, h))
        if self._row < 5:
            painter.drawLine(QPointF(0, h - 0.5), QPointF(w, h - 0.5))

        # Destaque sutil na célula selecionada
        if self._is_selected:
            sel_pen = QPen(accent_c, 1.5)
            painter.setPen(sel_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 5.0, 5.0)

        # Número do dia (topo esquerdo)
        day_str = str(self._date.day())
        day_font = QFont(self.font())
        day_font.setPointSizeF(9.0)
        day_font.setWeight(
            QFont.Weight.DemiBold if (self._is_today or self._is_selected) else QFont.Weight.Medium
        )
        painter.setFont(day_font)

        badge_size = 21.0
        badge_rect = QRectF(6.0, 5.0, badge_size, badge_size)
        if self._is_today:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(today_c)
            painter.drawEllipse(badge_rect)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, day_str)
        else:
            if not self._in_month:
                day_color = QColor(muted_c)
                day_color.setAlpha(140)
            elif self._is_selected:
                day_color = text_strong_c
            else:
                day_color = text_c
            painter.setPen(day_color)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, day_str)

        # Indicador sutil de nota diária existente (Daily/YYYY-MM-DD.md)
        if self._has_daily_note:
            note_dot = QColor(_daily_note_dot_color(p))
            if not self._in_month:
                note_dot.setAlpha(135)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(note_dot)
            painter.drawEllipse(QPointF(badge_rect.right() + 5.0, badge_rect.center().y()), 2.5, 2.5)

        # Contador compacto de tarefas (topo direito)
        total = len(self._tasks)
        if total > 0:
            done_count = sum(1 for t in self._tasks if t["done"])
            all_done = done_count == total
            count_font = QFont(self.font())
            count_font.setPointSizeF(7.8)
            count_font.setWeight(QFont.Weight.Medium)
            painter.setFont(count_font)
            count_color = done_c if all_done else muted_c
            painter.setPen(count_color)
            count_rect = QRectF(badge_rect.right() + 2.0, 5.0, w - badge_rect.right() - 9.0, badge_size)
            painter.drawText(
                count_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                f"{done_count}/{total}",
            )

        # Espaço reservado na base para o indicador discreto de revisões de flashcards
        has_reviews = bool(self._reviews)
        fc_h = 15.0
        fc_bottom_margin = 4.0
        fc_y = h - fc_h - fc_bottom_margin
        bottom_reserve = (fc_h + fc_bottom_margin + 3.0) if has_reviews else 5.0

        # Tarefas agendadas dentro da célula
        if total > 0:
            ordered = [t for t in self._tasks if not t["done"]] + [
                t for t in self._tasks if t["done"]
            ]
            top_y = 30.0
            row_h = 18.0
            gap = 3.0
            avail_h = h - top_y - bottom_reserve
            max_slots = int((avail_h + gap) // (row_h + gap))

            if max_slots <= 0:
                # Modo compacto: apenas pontinhos indicadores
                dots = min(total, 5)
                dot_r = 2.6
                spacing = 8.0
                dx = 9.0
                if has_reviews:
                    dy = min(top_y + 3.5, fc_y - 4.5)
                else:
                    dy = max(top_y + 4.0, h - 9.0)
                if dy >= top_y - 1.0:
                    painter.setPen(Qt.PenStyle.NoPen)
                    for i in range(dots):
                        painter.setBrush(done_c if ordered[i]["done"] else pending_c)
                        painter.drawEllipse(QPointF(dx + i * spacing, dy), dot_r, dot_r)
            else:
                overflow = total > max_slots
                visible_count = (max_slots - 1) if overflow else total
                pill_font = QFont(self.font())
                pill_font.setPointSizeF(8.2)
                pill_font_done = QFont(pill_font)
                pill_font_done.setStrikeOut(True)

                y = top_y
                pill_x = 4.0
                pill_w = max(12.0, w - 8.0)

                for task in ordered[:visible_count]:
                    is_done = bool(task["done"])
                    pill_rect = QRectF(pill_x, y, pill_w, row_h)

                    if is_done:
                        pill_bg = QColor(bg_out if self._is_selected else hover_c)
                        pill_bg.setAlpha(135)
                    else:
                        pill_bg = QColor(bg_in if self._is_selected else hover_c)
                        pill_bg.setAlpha(220)

                    painter.setPen(QPen(border_c, 0.8))
                    painter.setBrush(pill_bg)
                    painter.drawRoundedRect(pill_rect, 4.0, 4.0)

                    # Ponto de status à esquerda
                    dot_color = QColor(done_c if is_done else pending_c)
                    if is_done:
                        dot_color.setAlpha(175)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(dot_color)
                    painter.drawEllipse(QPointF(pill_x + 6.0, y + row_h / 2.0), 2.2, 2.2)

                    # Texto truncado da tarefa
                    text_rect = QRectF(pill_x + 11.0, y, max(4.0, pill_w - 14.0), row_h)
                    use_font = pill_font_done if is_done else pill_font
                    painter.setFont(use_font)
                    fm = QFontMetrics(use_font)
                    elided = fm.elidedText(
                        task["text"],
                        Qt.TextElideMode.ElideRight,
                        int(text_rect.width()),
                    )
                    painter.setPen(muted_c if is_done else text_c)
                    painter.drawText(
                        text_rect,
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        elided,
                    )
                    y += row_h + gap

                if overflow:
                    rem = total - visible_count
                    more_font = QFont(self.font())
                    more_font.setPointSizeF(7.8)
                    more_font.setWeight(QFont.Weight.Medium)
                    painter.setFont(more_font)
                    painter.setPen(muted_c)
                    more_rect = QRectF(pill_x + 3.0, y, pill_w - 4.0, row_h)
                    painter.drawText(
                        more_rect,
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        f"+{rem} mais",
                    )

        # Indicador discreto de revisões de flashcards na base da célula
        if has_reviews and fc_y >= badge_rect.bottom() + 2.0:
            label_text = format_cell_review_label(self._reviews)
            if label_text:
                is_dark = p is not None and p.name == DARK
                fc_color = QColor(_flashcard_accent_color(p))
                fc_bg = QColor(fc_color)
                fc_bg.setAlpha(34 if is_dark else 24)
                fc_border = QColor(fc_color)
                fc_border.setAlpha(60 if is_dark else 46)
                fc_text_color = QColor(fc_color)
                if not self._in_month:
                    fc_bg.setAlpha(18 if is_dark else 14)
                    fc_border.setAlpha(32)
                    fc_text_color.setAlpha(165)

                fc_x = 4.0
                fc_w = max(12.0, w - 8.0)
                fc_rect = QRectF(fc_x, fc_y, fc_w, fc_h)
                painter.setPen(QPen(fc_border, 0.75))
                painter.setBrush(fc_bg)
                painter.drawRoundedRect(fc_rect, 3.5, 3.5)

                # Pequena barra vertical à esquerda (diferencia visualmente das tarefas)
                bar_rect = QRectF(fc_x + 4.5, fc_y + 3.5, 2.0, fc_h - 7.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fc_text_color)
                painter.drawRoundedRect(bar_rect, 1.0, 1.0)

                fc_font = QFont(self.font())
                fc_font.setPointSizeF(7.6)
                fc_font.setWeight(QFont.Weight.Medium)
                painter.setFont(fc_font)
                fm = QFontMetrics(fc_font)

                fc_text_rect = QRectF(fc_x + 9.5, fc_y, max(4.0, fc_w - 12.5), fc_h)
                avail_text_w = int(fc_text_rect.width())
                if len(self._reviews) == 1 and fm.horizontalAdvance(label_text) > avail_text_w:
                    suffix = f" · {self._reviews[0].count}"
                    suffix_w = fm.horizontalAdvance(suffix)
                    if avail_text_w > suffix_w + 10:
                        elided_deck = fm.elidedText(
                            self._reviews[0].deck_name,
                            Qt.TextElideMode.ElideRight,
                            avail_text_w - suffix_w,
                        )
                        elided_fc = f"{elided_deck}{suffix}"
                    else:
                        elided_fc = fm.elidedText(
                            label_text,
                            Qt.TextElideMode.ElideRight,
                            avail_text_w,
                        )
                else:
                    elided_fc = fm.elidedText(
                        label_text,
                        Qt.TextElideMode.ElideRight,
                        avail_text_w,
                    )

                painter.setPen(fc_text_color)
                painter.drawText(
                    fc_text_rect,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    elided_fc,
                )

        painter.end()


class _ReviewDeckRowWidget(QWidget):
    """Linha compacta de um baralho com revisões agendadas no painel lateral do dia."""

    reviewRequested = Signal(int)  # deck_id

    def __init__(
        self,
        summary: DeckReviewSummary,
        palette: Palette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.deck_id = summary.deck_id
        self.summary = summary
        self._palette = palette

        self.label = QLabel(format_deck_review_row(summary), self)
        self.label.setObjectName("CalendarReviewDeckLabel")
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if summary.overdue_count > 0:
            unit = "atrasado" if summary.overdue_count == 1 else "atrasados"
            self.label.setToolTip(
                f"{format_deck_review_row(summary)} ({summary.overdue_count} {unit})"
            )
        else:
            self.label.setToolTip(format_deck_review_row(summary))

        self.review_btn = QPushButton(i18n.tr("calendar.review_btn"), self)
        self.review_btn.setObjectName("CalendarReviewBtn")
        self.review_btn.setIconSize(QSize(11, 11))
        self.review_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.review_btn.setToolTip(f'Iniciar revisão de "{summary.deck_name}" na aba Flashcards')
        self.review_btn.clicked.connect(lambda: self.reviewRequested.emit(self.deck_id))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 4, 3)
        layout.setSpacing(6)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.review_btn, 0)

        self.apply_theme(palette)

    def apply_theme(self, palette: Palette | None) -> None:
        self._palette = palette
        color = _flashcard_accent_color(palette)
        self.review_btn.setIcon(icons.icon("play", color))


class CalendarView(QWidget):
    """Visualização mensal do calendário com painel de tarefas do dia selecionado."""

    dateSelected = Signal(str)  # data ISO 'YYYY-MM-DD'
    dailyNoteRequested = Signal(str)  # data ISO 'YYYY-MM-DD'
    studyDeckRequested = Signal(int)  # deck_id
    startDueReviewRequested = Signal()

    def __init__(
        self,
        settings: QSettings | None = None,
        task_store: TaskStore | None = None,
        flashcard_store: FlashcardStore | None = None,
        workspace_folder: Path | None = None,
        pomodoro_log: PomodoroLogStore | None = None,
        activity_tracker: ActiveStudyTracker | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarView")
        self._settings = settings if settings is not None else QSettings()
        self._task_store = (
            task_store
            if task_store is not None
            else TaskStore(settings=self._settings)
        )
        self._flashcard_store: FlashcardStore | None = flashcard_store
        self._workspace_folder: Path | None = workspace_folder
        self._pomodoro_log: PomodoroLogStore | None = (
            pomodoro_log
            if pomodoro_log is not None
            else (PomodoroLogStore(workspace_folder) if workspace_folder is not None else None)
        )
        self._owns_pomodoro_log: bool = pomodoro_log is None
        self._activity_tracker: ActiveStudyTracker | None = (
            activity_tracker
            if activity_tracker is not None
            else (ActiveStudyTracker(workspace_folder) if workspace_folder is not None else None)
        )
        self._owns_activity_tracker: bool = activity_tracker is None
        self._daily_note_dates: set[str] = set()
        self._focus_minutes_by_date: dict[str, int] = {}
        self._reviews_cache: dict[str, list[DeckReviewSummary]] = {}
        self._review_now: datetime | None = None
        self._palette: Palette | None = None

        today = QDate.currentDate()
        self._selected_date: QDate = QDate(today)
        self._display_year: int = today.year()
        self._display_month: int = today.month()
        self._pending_select_id: str | None = None

        self._cells: list[_CalendarDayCell] = []
        self._build_ui()
        self._task_store.subscribe(self._on_tasks_changed)
        self._refresh_all()
        self.retranslate_ui()

    # ------------------------------------------------------------------ #
    # Construção da interface                                            #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        # ---- Coluna Principal: Cabeçalho + Grade Mensal ----
        main_pane = QWidget(self)
        main_pane.setObjectName("CalendarMainPane")
        main_pane.setMinimumWidth(340)

        self.month_label = QLabel("")
        self.month_label.setObjectName("CalendarMonthTitle")

        self.month_stats_badge = QLabel("")
        self.month_stats_badge.setObjectName("PanelBadge")

        self.today_btn = QPushButton("Hoje")
        self.today_btn.setObjectName("CalendarNavBtn")
        self.today_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.today_btn.setToolTip("Ir para a data de hoje")
        self.today_btn.clicked.connect(self._on_today_clicked)

        self.prev_month_btn = QToolButton()
        self.prev_month_btn.setObjectName("CalendarIconBtn")
        self.prev_month_btn.setFixedSize(28, 28)
        self.prev_month_btn.setIconSize(QSize(15, 15))
        self.prev_month_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_month_btn.setToolTip("Mês anterior")
        self.prev_month_btn.clicked.connect(self.prev_month)

        self.next_month_btn = QToolButton()
        self.next_month_btn.setObjectName("CalendarIconBtn")
        self.next_month_btn.setFixedSize(28, 28)
        self.next_month_btn.setIconSize(QSize(15, 15))
        self.next_month_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_month_btn.setToolTip("Próximo mês")
        self.next_month_btn.clicked.connect(self.next_month)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(2, 0, 2, 10)
        header_row.setSpacing(8)
        header_row.addWidget(self.month_label)
        header_row.addWidget(self.month_stats_badge)
        header_row.addStretch(1)
        header_row.addWidget(self.today_btn)
        header_row.addWidget(self.prev_month_btn)
        header_row.addWidget(self.next_month_btn)

        # Cartão da grade mensal
        self.grid_card = QFrame()
        self.grid_card.setObjectName("CalendarGridCard")
        grid_card_layout = QVBoxLayout(self.grid_card)
        grid_card_layout.setContentsMargins(1, 1, 1, 1)
        grid_card_layout.setSpacing(0)

        weekday_bar = QFrame()
        weekday_bar.setObjectName("CalendarWeekdayBar")
        weekday_layout = QHBoxLayout(weekday_bar)
        weekday_layout.setContentsMargins(0, 8, 0, 8)
        weekday_layout.setSpacing(0)
        self._weekday_labels: list[QLabel] = []
        for idx in range(7):
            lbl = QLabel(i18n.tr(f"calendar.weekday.{idx}"))
            lbl.setObjectName("CalendarWeekday")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._weekday_labels.append(lbl)
            weekday_layout.addWidget(lbl, 1)

        days_container = QWidget()
        days_grid = QGridLayout(days_container)
        days_grid.setContentsMargins(0, 0, 0, 0)
        days_grid.setSpacing(0)
        for row in range(6):
            days_grid.setRowStretch(row, 1)
            for col in range(7):
                if row == 0:
                    days_grid.setColumnStretch(col, 1)
                cell = _CalendarDayCell(row, col, days_container)
                cell.dateSelected.connect(self._on_cell_selected)
                cell.dayClicked.connect(self._on_cell_clicked)
                cell.dateActivated.connect(self._on_cell_activated)
                cell.contextMenuRequested.connect(self._show_cell_context_menu)
                days_grid.addWidget(cell, row, col)
                self._cells.append(cell)

        grid_card_layout.addWidget(weekday_bar)
        grid_card_layout.addWidget(days_container, 1)

        # Faixa compacta de resumo semanal (foco Pomodoro + flashcards revisados)
        self.weekly_summary_bar = QFrame(main_pane)
        self.weekly_summary_bar.setObjectName("CalendarSummaryBar")
        summary_layout = QVBoxLayout(self.weekly_summary_bar)
        summary_layout.setContentsMargins(12, 7, 12, 7)
        summary_layout.setSpacing(3)

        self.summary_today_label = QLabel("", self.weekly_summary_bar)
        self.summary_today_label.setObjectName("CalendarSummaryMetric")

        self.summary_week_label = QLabel("", self.weekly_summary_bar)
        self.summary_week_label.setObjectName("CalendarSummaryMetric")

        self.summary_flashcards_label = QLabel("", self.weekly_summary_bar)
        self.summary_flashcards_label.setObjectName("CalendarSummaryMeta")

        summary_top_row = QHBoxLayout()
        summary_top_row.setContentsMargins(0, 0, 0, 0)
        summary_top_row.setSpacing(14)
        summary_top_row.addWidget(self.summary_today_label)
        summary_top_row.addWidget(self.summary_week_label)
        summary_top_row.addWidget(self.summary_flashcards_label)
        summary_top_row.addStretch(1)

        self.summary_targets_label = QLabel("", self.weekly_summary_bar)
        self.summary_targets_label.setObjectName("CalendarSummaryTargets")
        self.summary_targets_label.setWordWrap(True)
        self.summary_targets_label.hide()

        summary_layout.addLayout(summary_top_row)
        summary_layout.addWidget(self.summary_targets_label)

        main_layout = QVBoxLayout(main_pane)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addLayout(header_row)
        main_layout.addWidget(self.grid_card, 1)
        main_layout.addSpacing(8)
        main_layout.addWidget(self.weekly_summary_bar, 0)

        # ---- Painel Lateral do Dia Selecionado ----
        self.day_panel = QFrame(self)
        self.day_panel.setObjectName("CalendarDayPanel")
        self.day_panel.setMinimumWidth(235)

        self.day_title_label = QLabel("")
        self.day_title_label.setObjectName("CalendarDayTitle")
        self.day_title_label.setWordWrap(True)

        self.day_subtitle_label = QLabel("")
        self.day_subtitle_label.setObjectName("CalendarDaySubtitle")

        self.day_badge = QLabel("0/0")
        self.day_badge.setObjectName("PanelBadge")
        self.day_badge.setToolTip("Tarefas concluídas / total neste dia")

        self.clear_day_done_btn = QToolButton()
        self.clear_day_done_btn.setIconSize(QSize(14, 14))
        self.clear_day_done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_day_done_btn.setToolTip("Limpar tarefas concluídas deste dia")
        self.clear_day_done_btn.clicked.connect(self.clear_completed_for_selected_date)

        day_title_col = QVBoxLayout()
        day_title_col.setContentsMargins(0, 0, 0, 0)
        day_title_col.setSpacing(2)
        day_title_col.addWidget(self.day_title_label)
        day_title_col.addWidget(self.day_subtitle_label)

        day_header = QHBoxLayout()
        day_header.setContentsMargins(14, 12, 10, 10)
        day_header.setSpacing(6)
        day_header.addLayout(day_title_col, 1)
        day_header.addWidget(self.day_badge, 0, Qt.AlignmentFlag.AlignTop)
        day_header.addWidget(self.clear_day_done_btn, 0, Qt.AlignmentFlag.AlignTop)

        divider = QFrame()
        divider.setObjectName("SidebarDivider")

        self.day_task_input = QLineEdit()
        self.day_task_input.setObjectName("TaskInput")
        self.day_task_input.setPlaceholderText(i18n.tr("calendar.add_task_placeholder"))
        self.day_task_input.returnPressed.connect(self._on_add_day_task_submitted)

        self.day_add_btn = QToolButton()
        self.day_add_btn.setIconSize(QSize(15, 15))
        self.day_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.day_add_btn.setToolTip(i18n.tr("calendar.add_task_tooltip"))
        self.day_add_btn.clicked.connect(self._on_add_day_task_submitted)

        input_row = QHBoxLayout()
        input_row.setContentsMargins(10, 10, 10, 6)
        input_row.setSpacing(4)
        input_row.addWidget(self.day_task_input, 1)
        input_row.addWidget(self.day_add_btn)

        self.empty_day_label = QLabel("Nenhuma tarefa marcada para este dia")
        self.empty_day_label.setObjectName("EmptyListLabel")
        self.empty_day_label.setWordWrap(True)
        self.empty_day_label.hide()

        self.day_task_list = QListWidget()
        self.day_task_list.setObjectName("TaskList")
        self.day_task_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.day_task_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.day_task_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.day_task_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.day_task_list.customContextMenuRequested.connect(self._show_day_task_context_menu)
        self.day_task_list.installEventFilter(self)

        self.schedule_existing_btn = QPushButton("Agendar tarefa existente…")
        self.schedule_existing_btn.setObjectName("SidebarAction")
        self.schedule_existing_btn.setIconSize(QSize(14, 14))
        self.schedule_existing_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.schedule_existing_btn.setToolTip(
            "Vincular uma tarefa sem data da barra lateral a este dia"
        )
        self.schedule_existing_btn.clicked.connect(self._show_schedule_existing_menu)

        day_footer = QHBoxLayout()
        day_footer.setContentsMargins(8, 4, 8, 8)
        day_footer.addWidget(self.schedule_existing_btn)

        # ---- Seção compacta "Revisões de Flashcards" ----
        self.reviews_divider = QFrame(self.day_panel)
        self.reviews_divider.setObjectName("SidebarDivider")

        self.reviews_section = QFrame(self.day_panel)
        self.reviews_section.setObjectName("CalendarReviewsSection")
        reviews_layout = QVBoxLayout(self.reviews_section)
        reviews_layout.setContentsMargins(10, 8, 10, 8)
        reviews_layout.setSpacing(6)

        self.reviews_title_label = QLabel("Revisões de Flashcards", self.reviews_section)
        self.reviews_title_label.setObjectName("CalendarReviewsTitle")

        self.day_reviews_badge = QLabel("0", self.reviews_section)
        self.day_reviews_badge.setObjectName("PanelBadge")
        self.day_reviews_badge.setToolTip("Total de cards com revisão agendada neste dia")

        reviews_hdr = QHBoxLayout()
        reviews_hdr.setContentsMargins(2, 0, 0, 0)
        reviews_hdr.setSpacing(6)
        reviews_hdr.addWidget(self.reviews_title_label, 1)
        reviews_hdr.addWidget(self.day_reviews_badge, 0)

        self.empty_reviews_label = QLabel("Nenhuma revisão agendada", self.reviews_section)
        self.empty_reviews_label.setObjectName("CalendarReviewsEmpty")
        self.empty_reviews_label.setWordWrap(True)

        self.day_reviews_list = QListWidget(self.reviews_section)
        self.day_reviews_list.setObjectName("CalendarReviewsList")
        self.day_reviews_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.day_reviews_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.day_reviews_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.day_reviews_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.day_reviews_list.setMaximumHeight(136)
        self.day_reviews_list.hide()

        reviews_layout.addLayout(reviews_hdr)
        reviews_layout.addWidget(self.empty_reviews_label)
        reviews_layout.addWidget(self.day_reviews_list)

        day_layout = QVBoxLayout(self.day_panel)
        day_layout.setContentsMargins(0, 0, 0, 0)
        day_layout.setSpacing(0)
        day_layout.addLayout(day_header)
        day_layout.addWidget(divider)
        day_layout.addLayout(input_row)
        day_layout.addWidget(self.empty_day_label)
        day_layout.addWidget(self.day_task_list, 1)
        day_layout.addLayout(day_footer)
        day_layout.addWidget(self.reviews_divider)
        day_layout.addWidget(self.reviews_section)

        # ---- Divisor horizontal entre Grade e Painel do Dia ----
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setHandleWidth(12)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(main_pane)
        self.splitter.addWidget(self.day_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([580, 245])

        # ---- Switcher discreto Calendário · Estatísticas ----
        self.mode_bar = QFrame(self)
        self.mode_bar.setObjectName("CalendarModeBar")
        mode_lay = QHBoxLayout(self.mode_bar)
        mode_lay.setContentsMargins(2, 0, 2, 8)
        mode_lay.setSpacing(14)

        self.calendar_mode_btn = QPushButton("Calendar", self.mode_bar)
        self.calendar_mode_btn.setObjectName("CalendarModeBtn")
        self.calendar_mode_btn.setCheckable(True)
        self.calendar_mode_btn.setChecked(True)
        self.calendar_mode_btn.setFlat(True)
        self.calendar_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calendar_mode_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.calendar_mode_btn.clicked.connect(self.show_calendar_mode)

        self.stats_mode_btn = QPushButton("Statistics", self.mode_bar)
        self.stats_mode_btn.setObjectName("CalendarModeBtn")
        self.stats_mode_btn.setCheckable(True)
        self.stats_mode_btn.setChecked(False)
        self.stats_mode_btn.setFlat(True)
        self.stats_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stats_mode_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stats_mode_btn.clicked.connect(self.show_statistics_mode)

        mode_lay.addWidget(self.calendar_mode_btn)
        mode_lay.addWidget(self.stats_mode_btn)
        mode_lay.addStretch(1)

        # ---- Painel de Estatísticas e Heatmap ----
        self.stats_panel = StudyStatsPanel(
            pomodoro_log=self._pomodoro_log,
            flashcard_store=self._flashcard_store,
            activity_tracker=self._activity_tracker,
            parent=self,
        )
        self.stats_panel.dayClicked.connect(self._on_stats_day_clicked)
        self.stats_panel.start_due_review_requested.connect(self.startDueReviewRequested.emit)
        self.stats_panel.mount_period_bar_in(mode_lay)
        self.stats_panel.period_bar.hide()

        self._mode_stack = QStackedWidget(self)
        self._mode_stack.addWidget(self.splitter)
        self._mode_stack.addWidget(self.stats_panel)
        self._mode_stack.setCurrentWidget(self.splitter)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(16, 10, 16, 16)
        root_layout.setSpacing(4)
        root_layout.addWidget(self.mode_bar, 0)
        root_layout.addWidget(self._mode_stack, 1)

    # ------------------------------------------------------------------ #
    # Alternância Calendário <-> Estatísticas                            #
    # ------------------------------------------------------------------ #

    @property
    def active_mode(self) -> str:
        return "stats" if self._mode_stack.currentWidget() is self.stats_panel else "calendar"

    def show_calendar_mode(self) -> None:
        self._mode_stack.setCurrentWidget(self.splitter)
        self.calendar_mode_btn.setChecked(True)
        self.stats_mode_btn.setChecked(False)
        self.stats_panel.period_bar.hide()

    def show_statistics_mode(self) -> None:
        self.stats_panel.set_stores(
            pomodoro_log=self._pomodoro_log,
            flashcard_store=self._flashcard_store,
            activity_tracker=self._activity_tracker,
        )
        self._mode_stack.setCurrentWidget(self.stats_panel)
        self.calendar_mode_btn.setChecked(False)
        self.stats_mode_btn.setChecked(True)
        self.stats_panel.period_bar.show()
        self.stats_panel.refresh(now=self._review_now)

    def refresh_statistics(self, *, now: datetime | None = None) -> None:
        self.stats_panel._pomodoro_log = self._pomodoro_log
        self.stats_panel._flashcard_store = self._flashcard_store
        self.stats_panel._activity_tracker = self._activity_tracker
        ref = now if now is not None else self._review_now
        self.stats_panel.refresh(now=ref)

    def _on_stats_day_clicked(self, clicked_day: date) -> None:
        if isinstance(clicked_day, date):
            self.select_date(clicked_day.isoformat())
        self.show_calendar_mode()

    # ------------------------------------------------------------------ #
    # Navegação e seleção de datas                                       #
    # ------------------------------------------------------------------ #

    @property
    def selected_date(self) -> QDate:
        return QDate(self._selected_date)

    @property
    def selected_iso_date(self) -> str:
        return self._selected_date.toString("yyyy-MM-dd")

    @property
    def displayed_year(self) -> int:
        return self._display_year

    @property
    def displayed_month(self) -> int:
        return self._display_month

    def select_date(self, date: QDate | str) -> None:
        qdate = date if isinstance(date, QDate) else parse_iso_date(date)
        if qdate is None or not qdate.isValid():
            return
        self._selected_date = QDate(qdate)
        self._display_year = qdate.year()
        self._display_month = qdate.month()
        self._refresh_all()
        self.dateSelected.emit(self.selected_iso_date)

    def go_to_today(self) -> None:
        self.select_date(QDate.currentDate())

    def _on_today_clicked(self) -> None:
        self.go_to_today()
        self.dailyNoteRequested.emit(self.selected_iso_date)

    def prev_month(self) -> None:
        first = QDate(self._display_year, self._display_month, 1).addMonths(-1)
        self._display_year = first.year()
        self._display_month = first.month()
        self._refresh_grid()

    def next_month(self) -> None:
        first = QDate(self._display_year, self._display_month, 1).addMonths(1)
        self._display_year = first.year()
        self._display_month = first.month()
        self._refresh_grid()

    def focus_task_input(self) -> None:
        self.day_task_input.setFocus()
        self.day_task_input.selectAll()

    def _on_cell_selected(self, date: QDate) -> None:
        self.select_date(date)

    def _on_cell_clicked(self, date: QDate) -> None:
        if date.isValid():
            self.dailyNoteRequested.emit(date.toString("yyyy-MM-dd"))

    def _on_cell_activated(self, date: QDate) -> None:
        self.select_date(date)
        self.focus_task_input()

    # ------------------------------------------------------------------ #
    # Operações de tarefas no calendário                                 #
    # ------------------------------------------------------------------ #

    def tasks_for_date(self, date: QDate | str) -> list[dict]:
        return self._task_store.tasks_for_date(date)

    def add_task_for_selected_date(self, text: str, done: bool = False) -> dict | None:
        task = self._task_store.add_task(text, done=done, date=self._selected_date)
        if task is not None:
            self._select_day_task_item(task["id"])
        return task

    def add_task_for_date(self, date: QDate | str, text: str, done: bool = False) -> dict | None:
        iso = normalize_iso_date(date)
        if not iso:
            return None
        return self._task_store.add_task(text, done=done, date=iso)

    def toggle_task(self, task_id: str) -> None:
        self._pending_select_id = task_id
        self._task_store.toggle_task(task_id)

    def rename_task(self, task_id: str, new_text: str) -> None:
        self._pending_select_id = task_id
        self._task_store.rename_task(task_id, new_text)

    def reschedule_task(self, task_id: str, new_date: QDate | str | None) -> None:
        self._task_store.set_task_date(task_id, new_date)

    def delete_task(self, task_id: str) -> None:
        self._task_store.delete_task(task_id)

    def clear_completed_for_selected_date(self) -> int:
        return self._task_store.clear_completed_tasks(date=self._selected_date)

    def _on_add_day_task_submitted(self) -> None:
        text = self.day_task_input.text().strip()
        if not text:
            return
        self.day_task_input.clear()
        self.add_task_for_selected_date(text)

    def _on_tasks_changed(self) -> None:
        select_id, self._pending_select_id = self._pending_select_id, None
        self._refresh_all(select_task_id=select_id)

    # ------------------------------------------------------------------ #
    # Previsão de revisões de Flashcards                                 #
    # ------------------------------------------------------------------ #

    def set_flashcard_store(self, store: FlashcardStore | None) -> None:
        self._flashcard_store = store
        self.stats_panel._flashcard_store = store
        self.refresh_flashcard_reviews()

    def refresh_flashcard_reviews(self, *, now: datetime | None = None) -> None:
        if now is not None:
            self._review_now = now
        self._refresh_all()
        if self.active_mode == "stats":
            self.refresh_statistics(now=self._review_now)

    def reviews_for_date(self, date: QDate | str) -> list[DeckReviewSummary]:
        iso = normalize_iso_date(date)
        if not iso:
            return []
        return list(self._reviews_cache.get(iso, []))

    def _reload_reviews_cache(self) -> None:
        if self._flashcard_store is None:
            self._reviews_cache = {}
            return
        self._reviews_cache = self._flashcard_store.scheduled_reviews_by_date(
            now=self._review_now
        )

    # ------------------------------------------------------------------ #
    # Notas diárias (Daily Notes)                                        #
    # ------------------------------------------------------------------ #

    def set_workspace(self, folder: Path | None) -> None:
        self._workspace_folder = folder
        if self._owns_pomodoro_log:
            if folder is None:
                self._pomodoro_log = None
            elif self._pomodoro_log is None:
                self._pomodoro_log = PomodoroLogStore(folder)
            else:
                self._pomodoro_log.set_workspace(folder)
        self.stats_panel._pomodoro_log = self._pomodoro_log
        if self._owns_activity_tracker:
            if folder is None:
                self._activity_tracker = None
            elif self._activity_tracker is None:
                self._activity_tracker = ActiveStudyTracker(folder)
            else:
                self._activity_tracker.set_workspace(folder)
        self.stats_panel._activity_tracker = self._activity_tracker
        self._reload_daily_notes_cache()
        self._reload_focus_cache()
        self._refresh_grid()
        self._refresh_weekly_summary()
        if self.active_mode == "stats":
            self.refresh_statistics(now=self._review_now)

    def set_pomodoro_log(self, store: PomodoroLogStore | None) -> None:
        self._pomodoro_log = store
        self._owns_pomodoro_log = False
        self.stats_panel._pomodoro_log = store
        self.refresh_study_summary()

    def refresh_study_summary(self, *, now: datetime | None = None) -> None:
        if now is not None:
            self._review_now = now
        self._reload_focus_cache()
        self._refresh_grid()
        self._refresh_weekly_summary()
        if self.active_mode == "stats":
            self.refresh_statistics(now=self._review_now)

    def focus_minutes_for_date(self, date: QDate | str) -> int:
        iso = normalize_iso_date(date)
        if not iso:
            return 0
        return self._focus_minutes_by_date.get(iso, 0)

    def _reload_focus_cache(self) -> None:
        if self._pomodoro_log is None:
            self._focus_minutes_by_date = {}
            return
        self._focus_minutes_by_date = self._pomodoro_log.minutes_by_date()

    def refresh_daily_notes(self) -> None:
        self._reload_daily_notes_cache()
        self._refresh_grid()

    def has_daily_note(self, date: QDate | str) -> bool:
        iso = normalize_iso_date(date)
        if not iso:
            return False
        return iso in self._daily_note_dates

    def _reload_daily_notes_cache(self) -> None:
        self._daily_note_dates = storage.list_daily_note_dates(self._workspace_folder)

    # ------------------------------------------------------------------ #
    # Atualização visual                                                 #
    # ------------------------------------------------------------------ #

    def _refresh_all(self, select_task_id: str | None = None) -> None:
        self._reload_reviews_cache()
        self._reload_daily_notes_cache()
        self._reload_focus_cache()
        self._refresh_grid()
        self._refresh_day_panel(select_task_id=select_task_id)
        self._refresh_weekly_summary()

    def _refresh_weekly_summary(self) -> None:
        summary_today = self._review_now.date() if self._review_now is not None else None
        summary = (
            self._pomodoro_log.summarize(days=7, top_n=3, today=summary_today)
            if self._pomodoro_log is not None
            else FocusSummary()
        )
        today_unit = (
            i18n.tr("calendar.summary.cycle_one")
            if summary.today_cycles == 1
            else i18n.tr("calendar.summary.cycle_many")
        )
        week_unit = (
            i18n.tr("calendar.summary.cycle_one")
            if summary.week_cycles == 1
            else i18n.tr("calendar.summary.cycle_many")
        )
        self.summary_today_label.setText(
            i18n.tr(
                "calendar.summary.today",
                duration=format_focus_duration(summary.today_minutes),
                cycles=summary.today_cycles,
                unit=today_unit,
            )
        )
        self.summary_week_label.setText(
            i18n.tr(
                "calendar.summary.week",
                duration=format_focus_duration(summary.week_minutes),
                cycles=summary.week_cycles,
                unit=week_unit,
            )
        )

        if self._flashcard_store is not None:
            fc_today, fc_week = self._flashcard_store.reviewed_counts(
                days=7,
                today=summary_today,
                now=self._review_now,
            )
            self.summary_flashcards_label.setText(
                i18n.tr("calendar.summary.flashcards", today=fc_today, week=fc_week)
            )
            self.summary_flashcards_label.show()
        else:
            self.summary_flashcards_label.hide()

        if summary.top_targets:
            parts = [
                f"{name} ({format_focus_duration(mins)})"
                for name, mins in summary.top_targets
            ]
            self.summary_targets_label.setText(
                i18n.tr("calendar.summary.top_targets", targets=" · ".join(parts))
            )
            self.summary_targets_label.show()
        else:
            self.summary_targets_label.setText("")
            self.summary_targets_label.hide()

    def _refresh_grid(self) -> None:
        self.month_label.setText(format_month_year(self._display_year, self._display_month))

        first_of_month = QDate(self._display_year, self._display_month, 1)
        leading_days = qdate_weekday_sunday_zero(first_of_month)
        grid_start = first_of_month.addDays(-leading_days)

        today = QDate.currentDate()
        grouped = self._task_store.tasks_by_date()

        month_total = 0
        month_done = 0
        month_prefix = f"{self._display_year:04d}-{self._display_month:02d}-"
        for iso, items in grouped.items():
            if iso.startswith(month_prefix):
                month_total += len(items)
                month_done += sum(1 for t in items if t["done"])

        if month_total == 0:
            self.month_stats_badge.setText(i18n.tr("calendar.no_month_tasks"))
        else:
            unit = (
                i18n.tr("calendar.month_task_one")
                if month_total == 1
                else i18n.tr("calendar.month_task_many")
            )
            self.month_stats_badge.setText(f"{month_done}/{month_total} {unit}")

        for idx, cell in enumerate(self._cells):
            cell_date = grid_start.addDays(idx)
            iso = cell_date.toString("yyyy-MM-dd")
            in_month = (
                cell_date.year() == self._display_year
                and cell_date.month() == self._display_month
            )
            cell.set_data(
                date=cell_date,
                in_month=in_month,
                is_today=(cell_date == today),
                is_selected=(cell_date == self._selected_date),
                tasks=grouped.get(iso, []),
                reviews=self._reviews_cache.get(iso, []),
                has_daily_note=(iso in self._daily_note_dates),
                focus_minutes=self._focus_minutes_by_date.get(iso, 0),
                palette=self._palette,
            )

    def _select_day_task_item(self, task_id: str) -> None:
        for i in range(self.day_task_list.count()):
            item = self.day_task_list.item(i)
            if item.data(TASK_ID_ROLE) == task_id:
                self.day_task_list.setCurrentItem(item)
                return

    def _refresh_day_panel(self, select_task_id: str | None = None) -> None:
        today = QDate.currentDate()
        self.day_title_label.setText(format_day_heading(self._selected_date))
        delta = today.daysTo(self._selected_date)
        if delta == 0:
            subtitle = f"{i18n.tr('calendar.today')} · {self._selected_date.year()}"
        elif delta == 1:
            subtitle = f"{i18n.tr('calendar.tomorrow')} · {self._selected_date.year()}"
        elif delta == -1:
            subtitle = f"{i18n.tr('calendar.yesterday')} · {self._selected_date.year()}"
        else:
            subtitle = str(self._selected_date.year())
        self.day_subtitle_label.setText(subtitle)

        current_id = select_task_id
        if current_id is None and self.day_task_list.currentItem() is not None:
            current_id = self.day_task_list.currentItem().data(TASK_ID_ROLE)

        scroll = self.day_task_list.verticalScrollBar().value()
        self.day_task_list.clear()

        day_tasks = self._task_store.tasks_for_date(self._selected_date)
        ordered = [t for t in day_tasks if not t["done"]] + [
            t for t in day_tasks if t["done"]
        ]

        for task in ordered:
            item = QListWidgetItem(self.day_task_list)
            item.setData(TASK_ID_ROLE, task["id"])
            row = TaskRowWidget(
                task_id=task["id"],
                text=task["text"],
                done=task["done"],
                palette=self._palette,
                parent=self.day_task_list,
            )
            row.toggled.connect(self.toggle_task)
            row.renamed.connect(self.rename_task)
            row.deleted.connect(self.delete_task)
            item.setSizeHint(QSize(0, max(30, row.sizeHint().height())))
            self.day_task_list.addItem(item)
            self.day_task_list.setItemWidget(item, row)
            if current_id and task["id"] == current_id:
                self.day_task_list.setCurrentItem(item)

        self.day_task_list.verticalScrollBar().setValue(scroll)

        total = len(day_tasks)
        done_count = sum(1 for t in day_tasks if t["done"])
        self.day_badge.setText(f"{done_count}/{total}")
        self.clear_day_done_btn.setEnabled(done_count > 0)
        self.empty_day_label.setVisible(total == 0)

        undated_pending = [t for t in self._task_store.undated_tasks() if not t["done"]]
        self.schedule_existing_btn.setVisible(bool(undated_pending))

        self._refresh_day_reviews_section()

    def _refresh_day_reviews_section(self) -> None:
        day_reviews = self._reviews_cache.get(self.selected_iso_date, [])
        total_cards = sum(r.count for r in day_reviews)

        self.day_reviews_list.clear()
        total_h = 0
        for summary in day_reviews:
            item = QListWidgetItem(self.day_reviews_list)
            row = _ReviewDeckRowWidget(
                summary=summary,
                palette=self._palette,
                parent=self.day_reviews_list,
            )
            row.reviewRequested.connect(self.studyDeckRequested.emit)
            row_h = max(30, row.sizeHint().height())
            item.setSizeHint(QSize(0, row_h))
            self.day_reviews_list.addItem(item)
            self.day_reviews_list.setItemWidget(item, row)
            total_h += row_h + 2

        self.day_reviews_badge.setText(str(total_cards))
        has_reviews = bool(day_reviews)
        self.empty_reviews_label.setVisible(not has_reviews)
        self.day_reviews_list.setVisible(has_reviews)
        if has_reviews:
            self.day_reviews_list.setFixedHeight(min(136, max(34, total_h + 2)))

    # ------------------------------------------------------------------ #
    # Menus de contexto e teclado                                        #
    # ------------------------------------------------------------------ #

    def _show_cell_context_menu(self, date: QDate, global_pos: QPoint) -> None:
        menu = QMenu(self)
        note_act = menu.addAction(self._icon("file"), i18n.tr("calendar.open_daily_note"))
        note_act.triggered.connect(
            lambda _=False, d=QDate(date): self.dailyNoteRequested.emit(d.toString("yyyy-MM-dd"))
        )
        add_act = menu.addAction(self._icon("plus"), i18n.tr("calendar.add_task_tooltip"))
        add_act.triggered.connect(lambda: (self.select_date(date), self.focus_task_input()))

        if date != QDate.currentDate():
            today_act = menu.addAction(self._icon("calendar"), i18n.tr("calendar.today_tooltip"))
            today_act.triggered.connect(self.go_to_today)

        day_tasks = self._task_store.tasks_for_date(date)
        if any(t["done"] for t in day_tasks):
            menu.addSeparator()
            clear_act = menu.addAction(self._icon("trash"), "Limpar concluídas deste dia")
            clear_act.triggered.connect(
                lambda _=False, d=QDate(date): self._task_store.clear_completed_tasks(date=d)
            )

        menu.exec(global_pos)

    def _show_schedule_existing_menu(self) -> None:
        undated = [t for t in self._task_store.undated_tasks() if not t["done"]]
        if not undated:
            return
        menu = QMenu(self)
        for task in undated:
            label = task["text"]
            if len(label) > 42:
                label = label[:41] + "…"
            act = menu.addAction(self._icon("calendar_plus"), label)
            act.triggered.connect(
                lambda _=False, tid=task["id"]: self.reschedule_task(tid, self._selected_date)
            )
        pos = self.schedule_existing_btn.mapToGlobal(self.schedule_existing_btn.rect().topLeft())
        menu.exec(pos)

    def _prompt_reschedule_task(self, task_id: str) -> None:
        dlg = _DatePickerDialog(self._selected_date, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_date = dlg.selected_date()
            self.reschedule_task(task_id, new_date)
            self.select_date(new_date)

    def _show_day_task_context_menu(self, pos: QPoint) -> None:
        item = self.day_task_list.itemAt(pos)
        menu = QMenu(self)
        day_tasks = self._task_store.tasks_for_date(self._selected_date)

        if item is not None:
            task_id = item.data(TASK_ID_ROLE)
            task = next((t for t in day_tasks if t["id"] == task_id), None)
            row = self.day_task_list.itemWidget(item)
            if task is not None:
                toggle_label = "Reabrir tarefa" if task["done"] else "Marcar como concluída"
                toggle_act = menu.addAction(
                    self._icon("check_square" if not task["done"] else "square"),
                    toggle_label,
                )
                toggle_act.triggered.connect(lambda: self.toggle_task(task_id))

                if isinstance(row, TaskRowWidget):
                    edit_act = menu.addAction(self._icon("pencil"), "Editar tarefa")
                    edit_act.setShortcut("F2")
                    edit_act.triggered.connect(row.start_edit)

                menu.addSeparator()
                today = QDate.currentDate()
                if self._selected_date != today:
                    to_today = menu.addAction(self._icon("calendar"), "Mover para hoje")
                    to_today.triggered.connect(lambda: self.reschedule_task(task_id, today))

                next_day = self._selected_date.addDays(1)
                to_next = menu.addAction(self._icon("chevron_right"), "Adiar para o dia seguinte")
                to_next.triggered.connect(lambda: self.reschedule_task(task_id, next_day))

                pick_date = menu.addAction(self._icon("calendar_plus"), "Alterar data…")
                pick_date.triggered.connect(lambda: self._prompt_reschedule_task(task_id))

                unschedule = menu.addAction(
                    self._icon("close"), "Remover data (manter em Tarefas)"
                )
                unschedule.triggered.connect(lambda: self.reschedule_task(task_id, None))

                menu.addSeparator()
                del_act = menu.addAction(self._icon("trash"), "Excluir tarefa")
                del_act.setShortcut("Del")
                del_act.triggered.connect(lambda: self.delete_task(task_id))

        if any(t["done"] for t in day_tasks):
            if not menu.isEmpty():
                menu.addSeparator()
            clear_act = menu.addAction(self._icon("trash"), "Limpar concluídas deste dia")
            clear_act.triggered.connect(self.clear_completed_for_selected_date)

        if not menu.isEmpty():
            menu.exec(self.day_task_list.viewport().mapToGlobal(pos))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.day_task_list and event.type() == QEvent.Type.KeyPress:
            item = self.day_task_list.currentItem()
            if item is not None:
                task_id = item.data(TASK_ID_ROLE)
                key = event.key()
                if key == Qt.Key.Key_Space:
                    self.toggle_task(task_id)
                    return True
                if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                    self.delete_task(task_id)
                    return True
                if key == Qt.Key.Key_F2:
                    row = self.day_task_list.itemWidget(item)
                    if isinstance(row, TaskRowWidget):
                        row.start_edit()
                    return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ #
    # Tema                                                               #
    # ------------------------------------------------------------------ #

    def _icon(self, name: str):
        color = self._palette.muted if self._palette else "#8f8e8a"
        return icons.icon(name, color)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.prev_month_btn.setIcon(icons.icon("chevron_left", p.muted))
        self.next_month_btn.setIcon(icons.icon("chevron_right", p.muted))
        self.clear_day_done_btn.setIcon(icons.icon("trash", p.muted))
        self.day_add_btn.setIcon(icons.icon("plus", p.muted))
        self.schedule_existing_btn.setIcon(icons.icon("calendar_plus", p.muted))
        for cell in self._cells:
            cell.set_palette(p)
        for i in range(self.day_task_list.count()):
            item = self.day_task_list.item(i)
            row = self.day_task_list.itemWidget(item)
            if isinstance(row, TaskRowWidget):
                row.apply_theme(p)
        for i in range(self.day_reviews_list.count()):
            item = self.day_reviews_list.item(i)
            row = self.day_reviews_list.itemWidget(item)
            if isinstance(row, _ReviewDeckRowWidget):
                row.apply_theme(p)
        self.stats_panel.apply_theme(p)

    def retranslate_ui(self) -> None:
        self.calendar_mode_btn.setText(i18n.tr("calendar.mode.calendar"))
        self.stats_mode_btn.setText(i18n.tr("calendar.mode.stats"))
        self.today_btn.setText(i18n.tr("calendar.today"))
        self.today_btn.setToolTip(i18n.tr("calendar.today_tooltip"))
        self.prev_month_btn.setToolTip(i18n.tr("calendar.prev_month_tooltip"))
        self.next_month_btn.setToolTip(i18n.tr("calendar.next_month_tooltip"))
        for idx, lbl in enumerate(self._weekday_labels):
            lbl.setText(i18n.tr(f"calendar.weekday.{idx}"))
        self.day_task_input.setPlaceholderText(i18n.tr("calendar.add_task_placeholder"))
        self.day_add_btn.setToolTip(i18n.tr("calendar.add_task_tooltip"))
        self.empty_day_label.setText(i18n.tr("calendar.empty_day"))
        self.schedule_existing_btn.setText(i18n.tr("calendar.schedule_existing"))
        self.reviews_title_label.setText(i18n.tr("calendar.reviews_title"))
        self.empty_reviews_label.setText(i18n.tr("calendar.empty_reviews"))
        self._refresh_grid()
        self._refresh_day_panel()
        self._refresh_weekly_summary()
        self.stats_panel.retranslate_ui()
