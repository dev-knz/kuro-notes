"""Aba de Calendário editorial minimalista integrada à paleta do Kuro Notes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QPoint, QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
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
from .stats_widgets import resolve_editorial_serif_family
from .study_stats_panel import StudyStatsPanel
from .tasks import (
    TaskStore,
    format_day_heading,
    format_day_heading_short,
    format_month_short,
    format_month_year,
    normalize_iso_date,
    parse_iso_date,
    qdate_weekday_monday_zero,
)
from .theme import (
    BLUE,
    CALENDAR_HAIRLINE,
    CALENDAR_OUT_OF_MONTH_BG,
    CALENDAR_PAPER_BG,
    Palette,
    create_ui_font,
    is_dark_theme,
)


@dataclass(frozen=True)
class _CalendarColors:
    """Paleta editorial minimalista para a grade e indicadores do calendário."""

    bg_in: QColor
    bg_out: QColor
    hover_bg: QColor
    selected_bg: QColor
    hairline: QColor
    day_text: QColor
    day_out_text: QColor
    today_circle: QColor
    today_text: QColor
    selected_ring: QColor
    daily_note_dot: QColor
    flashcard_today: QColor
    flashcard_text: QColor
    task_pending: QColor
    task_done: QColor
    task_text: QColor
    muted: QColor
    review_btn_fg: str


def _calendar_colors(palette: Palette | None) -> _CalendarColors:
    is_blue = palette is not None and palette.name == BLUE
    is_dark = is_dark_theme(palette)

    if is_blue:
        return _CalendarColors(
            bg_in=QColor("#1E304A"),
            bg_out=QColor("#192940"),
            hover_bg=QColor("#243A59"),
            selected_bg=QColor("#263E5F"),
            hairline=QColor(190, 216, 248, 36),
            day_text=QColor("#EAF1FA"),
            day_out_text=QColor("#8FA9CC"),
            today_circle=QColor("#7DB8F2"),
            today_text=QColor("#0F1D30"),
            selected_ring=QColor("#7DB8F2"),
            daily_note_dot=QColor("#7EA886"),
            flashcard_today=QColor("#9AC8F7"),
            flashcard_text=QColor("#91B7DF"),
            task_pending=QColor("#7DB8F2"),
            task_done=QColor("#7EA886"),
            task_text=QColor("#E3ECF8"),
            muted=QColor("#A3B9D6"),
            review_btn_fg="#0F1D30",
        )

    if is_dark:
        return _CalendarColors(
            bg_in=QColor("#1E2128"),
            bg_out=QColor("#1A1D23"),
            hover_bg=QColor("#252932"),
            selected_bg=QColor("#262C37"),
            hairline=QColor(255, 255, 255, 20),
            day_text=QColor("#E6E9EF"),
            day_out_text=QColor("#848E9F"),
            today_circle=QColor("#7FA5CC"),
            today_text=QColor("#11151C"),
            selected_ring=QColor("#7FA5CC"),
            daily_note_dot=QColor("#7FA380"),
            flashcard_today=QColor("#9EC0E2"),
            flashcard_text=QColor("#87A5C4"),
            task_pending=QColor("#7FA5CC"),
            task_done=QColor("#7FA380"),
            task_text=QColor("#DCE0E8"),
            muted=QColor("#9AA3B2"),
            review_btn_fg="#11151C",
        )

    # Claro — Papel Natural Editorial
    return _CalendarColors(
        bg_in=QColor(CALENDAR_PAPER_BG),
        bg_out=QColor(CALENDAR_OUT_OF_MONTH_BG),
        hover_bg=QColor("#F3EFE6"),
        selected_bg=QColor("#F2EEE4"),
        hairline=QColor(CALENDAR_HAIRLINE),
        day_text=QColor("#222222"),
        day_out_text=QColor("#87827B"),
        today_circle=QColor("#263E56"),
        today_text=QColor("#FFFFFF"),
        selected_ring=QColor("#263E56"),
        daily_note_dot=QColor("#718B72"),
        flashcard_today=QColor("#3E5975"),
        flashcard_text=QColor("#566E87"),
        task_pending=QColor("#4A6580"),
        task_done=QColor("#718B72"),
        task_text=QColor("#2B2B2B"),
        muted=QColor("#7C7872"),
        review_btn_fg="#FFFFFF",
    )


def _create_calendar_serif_font(
    pixel_size: int,
    *,
    weight: QFont.Weight = QFont.Weight.Normal,
) -> QFont:
    """Cria fonte serifada editorial vertical para títulos do calendário."""
    font = QFont(resolve_editorial_serif_family())
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setWeight(weight)
    font.setItalic(False)
    font.setPixelSize(pixel_size)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _make_solid_play_icon(color_hex: str) -> QIcon:
    """Desenha um triângulo de play sólido nítido em HiDPI para o botão Review."""
    px = QPixmap(20, 20)
    px.setDevicePixelRatio(2.0)
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    tri = QPolygonF([QPointF(2.5, 1.8), QPointF(8.5, 5.0), QPointF(2.5, 8.2)])
    painter.drawPolygon(tri)
    painter.end()
    return QIcon(px)


class _LegendDot(QWidget):
    """Micro-ponto circular desenhado via QPainter para a legenda do rodapé."""

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(8, 12)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(QPointF(self.width() / 2.0, self.height() / 2.0), 2.1, 2.1)
        painter.end()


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
        self.setWindowTitle(i18n.tr("calendar.reschedule_title"))
        self.setModal(True)
        self.setFixedWidth(280)

        label = QLabel(i18n.tr("calendar.reschedule_prompt"))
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
            ok_btn.setText(i18n.tr("dialog.save"))
        if cancel_btn is not None:
            cancel_btn.setText(i18n.tr("dialog.cancel"))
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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        colors = _calendar_colors(self._palette)
        w = float(self.width())
        h = float(self.height())
        full_rect = QRectF(0.0, 0.0, w, h)

        # Fundo natural de papel (creme suave no mês, areia sutil fora do mês)
        if self._hovered:
            fill = colors.hover_bg
        elif self._is_selected and not self._is_today:
            fill = colors.selected_bg
        elif self._in_month:
            fill = colors.bg_in
        else:
            fill = colors.bg_out
        painter.fillRect(full_rect, fill)

        # Apenas divisórias horizontais hairline entre semanas (ZERO linhas verticais)
        if self._row < 5:
            painter.setPen(QPen(colors.hairline, 1.0))
            painter.drawLine(QPointF(0.0, h - 0.5), QPointF(w, h - 0.5))

        left = 10.0
        top = 10.0

        # Rótulo do dia: primeiro dia fora do mês exibe mês abreviado ("30 Nov", "1 Jan")
        show_month_tag = (not self._in_month) and (
            (self._row == 0 and self._col == 0) or self._date.day() == 1
        )
        if show_month_tag:
            day_str = f"{self._date.day()} {format_month_short(self._date.month())}"
        else:
            day_str = str(self._date.day())

        day_font = create_ui_font(9.5)
        day_font.setPixelSize(12)
        day_font.setWeight(
            QFont.Weight.DemiBold
            if self._is_today
            else (QFont.Weight.Medium if self._in_month else QFont.Weight.Normal)
        )
        painter.setFont(day_font)

        day_row_h = 18.0
        numeral_center_y = top + day_row_h * 0.5

        if self._is_today:
            # Círculo pequeno em azul-ardósia com centro óptico alinhado aos dígitos vizinhos
            diameter = 26.0
            circle_x = max(4.0, left - 4.0)
            circle_y = max(3.0, numeral_center_y - diameter * 0.5)
            circle_rect = QRectF(circle_x, circle_y, diameter, diameter)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colors.today_circle)
            painter.drawEllipse(circle_rect)
            painter.setPen(colors.today_text)
            painter.drawText(circle_rect, Qt.AlignmentFlag.AlignCenter, str(self._date.day()))
            content_y = circle_rect.bottom() + 4.0
        else:
            day_color = colors.day_text if self._in_month else colors.day_out_text
            if self._is_selected and not show_month_tag:
                diameter = 24.0
                ring_y = max(3.0, numeral_center_y - diameter * 0.5)
                ring_rect = QRectF(max(4.0, left - 4.0), ring_y, diameter, diameter)
                ring_color = QColor(colors.selected_ring)
                ring_color.setAlpha(155)
                painter.setPen(QPen(ring_color, 1.1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(ring_rect)
                painter.setPen(day_color)
                painter.drawText(ring_rect, Qt.AlignmentFlag.AlignCenter, day_str)
                content_y = ring_rect.bottom() + 4.0
            else:
                day_rect = QRectF(left, top, max(12.0, w - left - 6.0), day_row_h)
                painter.setPen(day_color)
                painter.drawText(
                    day_rect,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    day_str,
                )
                content_y = day_rect.bottom() + 4.0

        y = content_y

        # Micro-ponto orgânico verde-sálvia logo abaixo do número para notas diárias
        if self._has_daily_note and y + 6.0 <= h - 3.0:
            note_dot = QColor(colors.daily_note_dot)
            if not self._in_month:
                note_dot.setAlpha(190)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(note_dot)
            painter.drawEllipse(QPointF(left + 3.0, y + 3.0), 2.3, 2.3)
            y += 10.0

        # Indicadores de flashcards: micro-tipografia pura, ZERO chips ou caixas
        if self._reviews and y + 12.0 <= h - 3.0:
            label_text = format_cell_review_label(self._reviews)
            if label_text:
                fc_font = create_ui_font(7.5)
                fc_font.setPixelSize(9)
                fc_font.setWeight(QFont.Weight.Normal)
                # Itálico elegante em Hoje ou contagens agregadas ("2 cards", "3 cards")
                fc_font.setItalic(self._is_today or len(self._reviews) > 1)
                painter.setFont(fc_font)
                fm = QFontMetrics(fc_font)

                fc_color = QColor(
                    colors.flashcard_today if self._is_today else colors.flashcard_text
                )
                if not self._in_month:
                    fc_color.setAlpha(220)

                fc_rect = QRectF(left, y, max(8.0, w - left - 6.0), 14.0)
                avail_w = int(fc_rect.width())
                if len(self._reviews) == 1 and fm.horizontalAdvance(label_text) > avail_w:
                    suffix = f" · {self._reviews[0].count}"
                    suffix_w = fm.horizontalAdvance(suffix)
                    if avail_w > suffix_w + 10:
                        elided_deck = fm.elidedText(
                            self._reviews[0].deck_name,
                            Qt.TextElideMode.ElideRight,
                            avail_w - suffix_w,
                        )
                        elided_fc = f"{elided_deck}{suffix}"
                    else:
                        elided_fc = fm.elidedText(
                            label_text,
                            Qt.TextElideMode.ElideRight,
                            avail_w,
                        )
                else:
                    elided_fc = fm.elidedText(
                        label_text,
                        Qt.TextElideMode.ElideRight,
                        avail_w,
                    )

                painter.setPen(fc_color)
                painter.drawText(
                    fc_rect,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    elided_fc,
                )
                y += 15.0

        # Tarefas agendadas em micro-tipografia limpa (sem pílulas ou caixas)
        total = len(self._tasks)
        if total > 0 and y + 12.0 <= h - 3.0:
            ordered = [t for t in self._tasks if not t["done"]] + [
                t for t in self._tasks if t["done"]
            ]
            row_h = 14.0
            gap = 2.0
            avail_h = h - y - 4.0
            max_slots = int((avail_h + gap) // (row_h + gap))

            if max_slots <= 0:
                dots = min(total, 4)
                painter.setPen(Qt.PenStyle.NoPen)
                for i in range(dots):
                    painter.setBrush(
                        colors.task_done if ordered[i]["done"] else colors.task_pending
                    )
                    painter.drawEllipse(QPointF(left + 3.0 + i * 7.0, y + 4.0), 2.0, 2.0)
            else:
                overflow = total > max_slots
                visible_count = (max_slots - 1) if overflow else total
                task_font = create_ui_font(8.0)
                task_font.setPixelSize(10)
                task_font_done = QFont(task_font)
                task_font_done.setStrikeOut(True)

                for task in ordered[:visible_count]:
                    is_done = bool(task["done"])
                    dot_color = QColor(colors.task_done if is_done else colors.task_pending)
                    if is_done:
                        dot_color.setAlpha(165)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(dot_color)
                    painter.drawEllipse(QPointF(left + 2.5, y + row_h / 2.0), 1.9, 1.9)

                    text_rect = QRectF(left + 8.0, y, max(4.0, w - left - 14.0), row_h)
                    use_font = task_font_done if is_done else task_font
                    painter.setFont(use_font)
                    fm = QFontMetrics(use_font)
                    elided = fm.elidedText(
                        task["text"],
                        Qt.TextElideMode.ElideRight,
                        int(text_rect.width()),
                    )
                    painter.setPen(colors.muted if is_done else colors.task_text)
                    painter.drawText(
                        text_rect,
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        elided,
                    )
                    y += row_h + gap

                if overflow:
                    rem = total - visible_count
                    more_font = create_ui_font(7.8)
                    more_font.setPixelSize(9)
                    painter.setFont(more_font)
                    painter.setPen(colors.muted)
                    more_rect = QRectF(left, y, max(8.0, w - left - 6.0), row_h)
                    painter.drawText(
                        more_rect,
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        f"+{rem}",
                    )

        painter.end()


class _ReviewDeckRowWidget(QWidget):
    """Linha limpa e arejada de um baralho com revisões agendadas no painel lateral."""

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

        self.label = QLabel(summary.deck_name, self)
        self.label.setObjectName("CalendarReviewDeckLabel")
        self.label.setWordWrap(True)
        self.label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        due_key = "calendar.card_due_one" if summary.count == 1 else "calendar.card_due_many"
        self.sub_label = QLabel(i18n.tr(due_key, count=summary.count), self)
        self.sub_label.setObjectName("CalendarReviewDeckSub")

        tooltip = format_deck_review_row(summary)
        if summary.overdue_count > 0:
            unit = "atrasado" if summary.overdue_count == 1 else "atrasados"
            tooltip = f"{tooltip} ({summary.overdue_count} {unit})"
        self.label.setToolTip(tooltip)
        self.sub_label.setToolTip(tooltip)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        text_col.addWidget(self.label)
        text_col.addWidget(self.sub_label)

        self.review_btn = QPushButton(i18n.tr("calendar.review_btn"), self)
        self.review_btn.setObjectName("CalendarReviewBtn")
        self.review_btn.setIconSize(QSize(10, 10))
        self.review_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.review_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.review_btn.setToolTip(
            i18n.tr("calendar.review_deck_tooltip", deck=summary.deck_name)
        )
        self.review_btn.clicked.connect(lambda: self.reviewRequested.emit(self.deck_id))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(10)
        layout.addLayout(text_col, 1)
        layout.addWidget(self.review_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.apply_theme(palette)

    def apply_theme(self, palette: Palette | None) -> None:
        self._palette = palette
        colors = _calendar_colors(palette)
        self.review_btn.setIcon(_make_solid_play_icon(colors.review_btn_fg))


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
        colors = _calendar_colors(self._palette)

        # ---- Coluna Principal: Cabeçalho Editorial + Grade Mensal + Rodapé ----
        main_pane = QWidget(self)
        main_pane.setObjectName("CalendarMainPane")
        main_pane.setMinimumWidth(360)

        self.month_label = QLabel("")
        self.month_label.setObjectName("CalendarMonthTitle")
        self.month_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.month_label.setIndent(0)
        month_font = _create_calendar_serif_font(34)
        month_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.45)
        self.month_label.setFont(month_font)

        self.month_stats_badge = QLabel("")
        self.month_stats_badge.setObjectName("CalendarMonthSubtitle")

        month_title_col = QVBoxLayout()
        month_title_col.setContentsMargins(0, 0, 0, 0)
        month_title_col.setSpacing(2)
        month_title_col.addWidget(self.month_label)
        month_title_col.addWidget(self.month_stats_badge)

        self.prev_month_btn = QToolButton()
        self.prev_month_btn.setObjectName("CalendarIconBtn")
        self.prev_month_btn.setFixedSize(26, 26)
        self.prev_month_btn.setIconSize(QSize(13, 13))
        self.prev_month_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_month_btn.setToolTip(i18n.tr("calendar.prev_month_tooltip"))
        self.prev_month_btn.clicked.connect(self.prev_month)

        self.today_btn = QPushButton(i18n.tr("calendar.today"))
        self.today_btn.setObjectName("CalendarNavBtn")
        self.today_btn.setFlat(True)
        self.today_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.today_btn.setToolTip(i18n.tr("calendar.today_tooltip"))
        self.today_btn.clicked.connect(self._on_today_clicked)

        self.next_month_btn = QToolButton()
        self.next_month_btn.setObjectName("CalendarIconBtn")
        self.next_month_btn.setFixedSize(26, 26)
        self.next_month_btn.setIconSize(QSize(13, 13))
        self.next_month_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_month_btn.setToolTip(i18n.tr("calendar.next_month_tooltip"))
        self.next_month_btn.clicked.connect(self.next_month)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(10, 10, 10, 12)
        header_row.setSpacing(6)
        header_row.addLayout(month_title_col)
        header_row.addStretch(1)
        header_row.addWidget(self.prev_month_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header_row.addWidget(self.today_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header_row.addWidget(self.next_month_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Grade mensal sem caixa/bordas externas
        self.grid_card = QFrame()
        self.grid_card.setObjectName("CalendarGridCard")
        grid_card_layout = QVBoxLayout(self.grid_card)
        grid_card_layout.setContentsMargins(0, 0, 0, 0)
        grid_card_layout.setSpacing(0)

        weekday_bar = QFrame()
        weekday_bar.setObjectName("CalendarWeekdayBar")
        weekday_layout = QHBoxLayout(weekday_bar)
        weekday_layout.setContentsMargins(0, 4, 0, 8)
        weekday_layout.setSpacing(0)
        self._weekday_labels: list[QLabel] = []
        for idx in range(7):
            lbl = QLabel(i18n.tr(f"calendar.weekday.{idx}"))
            lbl.setObjectName("CalendarWeekday")
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            lbl.setIndent(10)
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

        # Rodapé editorial com divisor horizontal fino, métricas à esquerda e legenda à direita
        self.weekly_summary_bar = QFrame(main_pane)
        self.weekly_summary_bar.setObjectName("CalendarSummaryBar")
        summary_layout = QVBoxLayout(self.weekly_summary_bar)
        summary_layout.setContentsMargins(10, 10, 10, 4)
        summary_layout.setSpacing(3)

        self.summary_active_label = QLabel("", self.weekly_summary_bar)
        self.summary_active_label.setObjectName("CalendarSummaryMetric")

        self._summary_sep_1 = QLabel("·", self.weekly_summary_bar)
        self._summary_sep_1.setObjectName("CalendarSummaryMeta")

        self.summary_today_label = QLabel("", self.weekly_summary_bar)
        self.summary_today_label.setObjectName("CalendarSummaryMetric")

        self._summary_sep_2 = QLabel("·", self.weekly_summary_bar)
        self._summary_sep_2.setObjectName("CalendarSummaryMeta")

        self.summary_week_label = QLabel("", self.weekly_summary_bar)
        self.summary_week_label.setObjectName("CalendarSummaryMetric")
        self.summary_week_label.hide()

        self.summary_flashcards_label = QLabel("", self.weekly_summary_bar)
        self.summary_flashcards_label.setObjectName("CalendarSummaryMeta")

        self._legend_note_dot = _LegendDot(colors.daily_note_dot, self.weekly_summary_bar)
        self.legend_daily_note_label = QLabel(
            i18n.tr("calendar.legend.daily_note"), self.weekly_summary_bar
        )
        self.legend_daily_note_label.setObjectName("CalendarLegendText")

        self._legend_fc_dot = _LegendDot(colors.flashcard_text, self.weekly_summary_bar)
        self.legend_flashcards_label = QLabel(
            i18n.tr("calendar.legend.flashcards"), self.weekly_summary_bar
        )
        self.legend_flashcards_label.setObjectName("CalendarLegendText")

        summary_top_row = QHBoxLayout()
        summary_top_row.setContentsMargins(0, 0, 0, 0)
        summary_top_row.setSpacing(8)
        summary_top_row.addWidget(self.summary_active_label)
        summary_top_row.addWidget(self._summary_sep_1)
        summary_top_row.addWidget(self.summary_today_label)
        summary_top_row.addWidget(self._summary_sep_2)
        summary_top_row.addWidget(self.summary_flashcards_label)
        summary_top_row.addStretch(1)
        summary_top_row.addWidget(self._legend_note_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        summary_top_row.addWidget(self.legend_daily_note_label)
        summary_top_row.addSpacing(8)
        summary_top_row.addWidget(self._legend_fc_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        summary_top_row.addWidget(self.legend_flashcards_label)

        self.summary_targets_label = QLabel("", self.weekly_summary_bar)
        self.summary_targets_label.setObjectName("CalendarSummaryTargets")
        self.summary_targets_label.setWordWrap(True)
        self.summary_targets_label.hide()

        summary_layout.addLayout(summary_top_row)
        summary_layout.addWidget(self.summary_targets_label)

        main_layout = QVBoxLayout(main_pane)
        main_layout.setContentsMargins(0, 0, 14, 0)
        main_layout.setSpacing(0)
        main_layout.addLayout(header_row)
        main_layout.addWidget(self.grid_card, 1)
        main_layout.addWidget(self.weekly_summary_bar, 0)

        # ---- Painel Lateral do Dia (Journal Inspector) ----
        self.day_panel = QFrame(self)
        self.day_panel.setObjectName("CalendarDayPanel")
        self.day_panel.setMinimumWidth(250)

        self.day_title_label = QLabel("")
        self.day_title_label.setObjectName("CalendarDayTitle")
        self.day_title_label.setFont(_create_calendar_serif_font(19))
        self.day_title_label.setWordWrap(True)

        self.day_subtitle_label = QLabel("")
        self.day_subtitle_label.setObjectName("CalendarDaySubtitle")

        self.day_badge = QLabel("0/0")
        self.day_badge.setObjectName("PanelBadge")
        self.day_badge.setToolTip(i18n.tr("calendar.day_badge_tooltip"))
        self.day_badge.hide()

        self.clear_day_done_btn = QToolButton()
        self.clear_day_done_btn.setObjectName("CalendarIconBtn")
        self.clear_day_done_btn.setIconSize(QSize(13, 13))
        self.clear_day_done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_day_done_btn.setToolTip(i18n.tr("calendar.clear_day_done_tooltip"))
        self.clear_day_done_btn.clicked.connect(self.clear_completed_for_selected_date)
        self.clear_day_done_btn.hide()

        day_title_col = QVBoxLayout()
        day_title_col.setContentsMargins(0, 0, 0, 0)
        day_title_col.setSpacing(3)
        day_title_col.addWidget(self.day_title_label)
        day_title_col.addWidget(self.day_subtitle_label)

        day_header = QHBoxLayout()
        day_header.setContentsMargins(0, 0, 0, 0)
        day_header.setSpacing(6)
        day_header.addLayout(day_title_col, 1)
        day_header.addWidget(self.day_badge, 0, Qt.AlignmentFlag.AlignTop)
        day_header.addWidget(self.clear_day_done_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.open_daily_note_btn = QPushButton(i18n.tr("calendar.open_daily_note"), self.day_panel)
        self.open_daily_note_btn.setObjectName("CalendarOpenNoteBtn")
        self.open_daily_note_btn.setFlat(True)
        self.open_daily_note_btn.setIconSize(QSize(13, 13))
        self.open_daily_note_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_daily_note_btn.clicked.connect(
            lambda: self.dailyNoteRequested.emit(self.selected_iso_date)
        )

        # Entrada de tarefa: linha horizontal fina única com + discreto no canto
        task_input_frame = QFrame(self.day_panel)
        task_input_frame.setObjectName("CalendarTaskInputRow")

        self.day_task_input = QLineEdit(task_input_frame)
        self.day_task_input.setObjectName("CalendarTaskInput")
        self.day_task_input.setPlaceholderText(i18n.tr("calendar.add_task_placeholder"))
        self.day_task_input.returnPressed.connect(self._on_add_day_task_submitted)

        self.day_add_btn = QToolButton(task_input_frame)
        self.day_add_btn.setObjectName("CalendarTaskAddBtn")
        self.day_add_btn.setIconSize(QSize(14, 14))
        self.day_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.day_add_btn.setToolTip(i18n.tr("calendar.add_task_tooltip"))
        self.day_add_btn.clicked.connect(self._on_add_day_task_submitted)

        input_row = QHBoxLayout(task_input_frame)
        input_row.setContentsMargins(0, 2, 0, 2)
        input_row.setSpacing(4)
        input_row.addWidget(self.day_task_input, 1)
        input_row.addWidget(self.day_add_btn)

        self.empty_day_label = QLabel(i18n.tr("calendar.empty_day_today"), self.day_panel)
        self.empty_day_label.setObjectName("CalendarEmptyDay")
        self.empty_day_label.setWordWrap(True)

        self.day_task_list = QListWidget(self.day_panel)
        self.day_task_list.setObjectName("TaskList")
        self.day_task_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.day_task_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.day_task_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.day_task_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.day_task_list.customContextMenuRequested.connect(self._show_day_task_context_menu)
        self.day_task_list.installEventFilter(self)
        self.day_task_list.hide()

        self.schedule_existing_btn = QPushButton(
            i18n.tr("calendar.schedule_existing"), self.day_panel
        )
        self.schedule_existing_btn.setObjectName("SidebarAction")
        self.schedule_existing_btn.setIconSize(QSize(13, 13))
        self.schedule_existing_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.schedule_existing_btn.setToolTip(i18n.tr("calendar.schedule_existing_tooltip"))
        self.schedule_existing_btn.clicked.connect(self._show_schedule_existing_menu)
        self.schedule_existing_btn.hide()

        # ---- Seção "FLASHCARD REVIEWS  (N)" ----
        self.reviews_divider = QFrame(self.day_panel)
        self.reviews_divider.setObjectName("CalendarHairline")

        self.reviews_section = QFrame(self.day_panel)
        self.reviews_section.setObjectName("CalendarReviewsSection")
        reviews_layout = QVBoxLayout(self.reviews_section)
        reviews_layout.setContentsMargins(0, 14, 0, 0)
        reviews_layout.setSpacing(8)

        self.reviews_title_label = QLabel(
            i18n.tr("calendar.reviews_title"), self.reviews_section
        )
        self.reviews_title_label.setObjectName("CalendarReviewsTitle")

        self.day_reviews_badge = QLabel("(0)", self.reviews_section)
        self.day_reviews_badge.setObjectName("CalendarReviewsCount")
        self.day_reviews_badge.setToolTip(i18n.tr("calendar.day_reviews_badge_tooltip"))

        reviews_hdr = QHBoxLayout()
        reviews_hdr.setContentsMargins(0, 0, 0, 2)
        reviews_hdr.setSpacing(6)
        reviews_hdr.addWidget(self.reviews_title_label, 1)
        reviews_hdr.addWidget(self.day_reviews_badge, 0)

        self.empty_reviews_label = QLabel(
            i18n.tr("calendar.empty_reviews"), self.reviews_section
        )
        self.empty_reviews_label.setObjectName("CalendarReviewsEmpty")
        self.empty_reviews_label.setWordWrap(True)

        self.day_reviews_list = QListWidget(self.reviews_section)
        self.day_reviews_list.setObjectName("CalendarReviewsList")
        self.day_reviews_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.day_reviews_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.day_reviews_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.day_reviews_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.day_reviews_list.hide()

        reviews_layout.addLayout(reviews_hdr)
        reviews_layout.addWidget(self.empty_reviews_label)
        reviews_layout.addWidget(self.day_reviews_list)

        day_layout = QVBoxLayout(self.day_panel)
        day_layout.setContentsMargins(20, 14, 18, 14)
        day_layout.setSpacing(0)
        day_layout.addLayout(day_header)
        day_layout.addSpacing(12)
        day_layout.addWidget(self.open_daily_note_btn, 0, Qt.AlignmentFlag.AlignLeft)
        day_layout.addSpacing(14)
        day_layout.addWidget(task_input_frame)
        day_layout.addSpacing(8)
        day_layout.addWidget(self.empty_day_label)
        day_layout.addWidget(self.day_task_list)
        day_layout.addWidget(self.schedule_existing_btn)
        day_layout.addSpacing(14)
        day_layout.addWidget(self.reviews_divider)
        day_layout.addWidget(self.reviews_section)
        day_layout.addStretch(1)

        # ---- Divisor horizontal entre Grade e Painel do Dia ----
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName("CalendarSplitter")
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(main_pane)
        self.splitter.addWidget(self.day_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([640, 265])

        # ---- Switcher discreto Calendário · Estatísticas ----
        self.mode_bar = QFrame(self)
        self.mode_bar.setObjectName("CalendarModeBar")
        mode_lay = QHBoxLayout(self.mode_bar)
        mode_lay.setContentsMargins(10, 0, 10, 8)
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
        root_layout.setContentsMargins(16, 10, 12, 10)
        root_layout.setSpacing(0)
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

    def _active_minutes_today(self, today_date: date) -> int:
        if self._activity_tracker is None:
            return 0
        today_iso = today_date.isoformat()
        total_secs = sum(
            seg.duration_seconds
            for seg in self._activity_tracker.list_segments(include_in_memory=True)
            if seg.date == today_iso
        )
        return max(0, int(round(total_secs / 60.0)))

    def _refresh_weekly_summary(self) -> None:
        summary_today = self._review_now.date() if self._review_now is not None else date.today()
        summary = (
            self._pomodoro_log.summarize(days=7, top_n=3, today=summary_today)
            if self._pomodoro_log is not None
            else FocusSummary()
        )
        active_mins = self._active_minutes_today(summary_today)
        self.summary_active_label.setText(
            i18n.tr("calendar.summary.active_today", duration=format_focus_duration(active_mins))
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
            self._summary_sep_2.show()
        else:
            self.summary_flashcards_label.hide()
            self._summary_sep_2.hide()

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
        leading_days = qdate_weekday_monday_zero(first_of_month)
        grid_start = first_of_month.addDays(-leading_days)

        today = QDate.currentDate()
        today_iso = today.toString("yyyy-MM-dd")
        grouped = self._task_store.tasks_by_date()

        month_total = 0
        month_done = 0
        month_prefix = f"{self._display_year:04d}-{self._display_month:02d}-"
        for iso, items in grouped.items():
            if iso.startswith(month_prefix):
                month_total += len(items)
                month_done += sum(1 for t in items if t["done"])

        if month_total == 0:
            task_summary = i18n.tr("calendar.no_month_tasks")
        else:
            unit = (
                i18n.tr("calendar.month_task_one")
                if month_total == 1
                else i18n.tr("calendar.month_task_many")
            )
            task_summary = f"{month_done}/{month_total} {unit}"

        today_reviews = self._reviews_cache.get(today_iso, [])
        today_review_total = sum(r.count for r in today_reviews)
        if today_review_total > 0:
            rev_key = (
                "calendar.reviews_today_one"
                if today_review_total == 1
                else "calendar.reviews_today_many"
            )
            rev_summary = i18n.tr(rev_key, count=today_review_total)
            self.month_stats_badge.setText(f"{task_summary} · {rev_summary}")
        else:
            self.month_stats_badge.setText(task_summary)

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
        self.day_title_label.setText(format_day_heading_short(self._selected_date))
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

        task_list_h = 0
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
            row_h = max(30, row.sizeHint().height())
            item.setSizeHint(QSize(0, row_h))
            self.day_task_list.addItem(item)
            self.day_task_list.setItemWidget(item, row)
            task_list_h += row_h + 2
            if current_id and task["id"] == current_id:
                self.day_task_list.setCurrentItem(item)

        self.day_task_list.verticalScrollBar().setValue(scroll)

        total = len(day_tasks)
        done_count = sum(1 for t in day_tasks if t["done"])
        self.day_badge.setText(f"{done_count}/{total}")
        self.day_badge.setVisible(total > 0)
        self.clear_day_done_btn.setEnabled(done_count > 0)
        self.clear_day_done_btn.setVisible(done_count > 0)

        self.empty_day_label.setText(
            i18n.tr("calendar.empty_day_today") if delta == 0 else i18n.tr("calendar.empty_day")
        )
        self.empty_day_label.setVisible(total == 0)
        self.day_task_list.setVisible(total > 0)
        if total > 0:
            self.day_task_list.setFixedHeight(min(220, max(34, task_list_h + 4)))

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
            row_h = max(44, row.sizeHint().height())
            item.setSizeHint(QSize(0, row_h))
            self.day_reviews_list.addItem(item)
            self.day_reviews_list.setItemWidget(item, row)
            total_h += row_h + 4

        self.day_reviews_badge.setText(f"({total_cards})")
        has_reviews = bool(day_reviews)
        self.empty_reviews_label.setVisible(not has_reviews)
        self.day_reviews_list.setVisible(has_reviews)
        if has_reviews:
            self.day_reviews_list.setFixedHeight(min(240, max(48, total_h + 4)))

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
            clear_act = menu.addAction(self._icon("trash"), i18n.tr("calendar.ctx.clear_day_done"))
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
                toggle_label = (
                    i18n.tr("calendar.ctx.reopen_task")
                    if task["done"]
                    else i18n.tr("calendar.ctx.complete_task")
                )
                toggle_act = menu.addAction(
                    self._icon("check_square" if not task["done"] else "square"),
                    toggle_label,
                )
                toggle_act.triggered.connect(lambda: self.toggle_task(task_id))

                if isinstance(row, TaskRowWidget):
                    edit_act = menu.addAction(self._icon("pencil"), i18n.tr("calendar.ctx.edit_task"))
                    edit_act.setShortcut("F2")
                    edit_act.triggered.connect(row.start_edit)

                menu.addSeparator()
                today = QDate.currentDate()
                if self._selected_date != today:
                    to_today = menu.addAction(
                        self._icon("calendar"), i18n.tr("calendar.ctx.move_today")
                    )
                    to_today.triggered.connect(lambda: self.reschedule_task(task_id, today))

                next_day = self._selected_date.addDays(1)
                to_next = menu.addAction(
                    self._icon("chevron_right"), i18n.tr("calendar.ctx.postpone_next_day")
                )
                to_next.triggered.connect(lambda: self.reschedule_task(task_id, next_day))

                pick_date = menu.addAction(
                    self._icon("calendar_plus"), i18n.tr("calendar.ctx.change_date")
                )
                pick_date.triggered.connect(lambda: self._prompt_reschedule_task(task_id))

                unschedule = menu.addAction(
                    self._icon("close"), i18n.tr("calendar.ctx.remove_date")
                )
                unschedule.triggered.connect(lambda: self.reschedule_task(task_id, None))

                menu.addSeparator()
                del_act = menu.addAction(self._icon("trash"), i18n.tr("calendar.ctx.delete_task"))
                del_act.setShortcut("Del")
                del_act.triggered.connect(lambda: self.delete_task(task_id))

        if any(t["done"] for t in day_tasks):
            if not menu.isEmpty():
                menu.addSeparator()
            clear_act = menu.addAction(self._icon("trash"), i18n.tr("calendar.ctx.clear_day_done"))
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
        colors = _calendar_colors(p)
        muted_hex = colors.muted.name()
        self.prev_month_btn.setIcon(icons.icon("chevron_left", muted_hex))
        self.next_month_btn.setIcon(icons.icon("chevron_right", muted_hex))
        self.open_daily_note_btn.setIcon(icons.icon("file", muted_hex))
        self.clear_day_done_btn.setIcon(icons.icon("trash", muted_hex))
        self.day_add_btn.setIcon(icons.icon("plus", muted_hex))
        self.schedule_existing_btn.setIcon(icons.icon("calendar_plus", muted_hex))
        self._legend_note_dot.set_color(colors.daily_note_dot)
        self._legend_fc_dot.set_color(colors.flashcard_text)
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
        self.day_badge.setToolTip(i18n.tr("calendar.day_badge_tooltip"))
        self.clear_day_done_btn.setToolTip(i18n.tr("calendar.clear_day_done_tooltip"))
        self.open_daily_note_btn.setText(i18n.tr("calendar.open_daily_note"))
        self.day_task_input.setPlaceholderText(i18n.tr("calendar.add_task_placeholder"))
        self.day_add_btn.setToolTip(i18n.tr("calendar.add_task_tooltip"))
        self.empty_day_label.setText(i18n.tr("calendar.empty_day"))
        self.schedule_existing_btn.setText(i18n.tr("calendar.schedule_existing"))
        self.schedule_existing_btn.setToolTip(i18n.tr("calendar.schedule_existing_tooltip"))
        self.reviews_title_label.setText(i18n.tr("calendar.reviews_title"))
        self.day_reviews_badge.setToolTip(i18n.tr("calendar.day_reviews_badge_tooltip"))
        self.empty_reviews_label.setText(i18n.tr("calendar.empty_reviews"))
        self.legend_daily_note_label.setText(i18n.tr("calendar.legend.daily_note"))
        self.legend_flashcards_label.setText(i18n.tr("calendar.legend.flashcards"))
        self._refresh_grid()
        self._refresh_day_panel()
        self._refresh_weekly_summary()
        self.stats_panel.retranslate_ui()
