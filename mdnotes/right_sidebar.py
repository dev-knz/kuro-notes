"""Barra lateral direita: Timer Pomodoro com anel circular e Lista de Tarefas persistente."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable

from PySide6.QtCore import QDate, QEvent, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .backlinks_panel import BacklinksPanel
from .calculator_widget import StudyCalculatorWidget
from .pomodoro_sound import POMODORO_SOUND_ENABLED_KEY, PomodoroChimePlayer
from .tasks import TaskStore, format_day_heading, format_short_date_badge, parse_iso_date
from .theme import DARK, Palette, create_mono_font

TASK_ID_ROLE = Qt.ItemDataRole.UserRole

TOOL_POMODORO = "pomodoro"
TOOL_TASKS = "tasks"
TOOL_CALCULATOR = "calculator"
TOOL_CONNECTIONS = "connections"
RIGHT_SIDEBAR_TOOL_KEY = "ui/right_sidebar_tool"

MODE_FOCUS = "focus"
MODE_SHORT_BREAK = "short_break"
MODE_LONG_BREAK = "long_break"

DEFAULT_DURATIONS: dict[str, int] = {
    MODE_FOCUS: 25,
    MODE_SHORT_BREAK: 5,
    MODE_LONG_BREAK: 15,
}

MODE_LABELS: dict[str, str] = {
    MODE_FOCUS: "Foco",
    MODE_SHORT_BREAK: "Pausa curta",
    MODE_LONG_BREAK: "Pausa longa",
}

MODE_ACCENTS_LIGHT: dict[str, str] = {
    MODE_FOCUS: "#c45544",
    MODE_SHORT_BREAK: "#3f846b",
    MODE_LONG_BREAK: "#4a749c",
}

MODE_ACCENTS_DARK: dict[str, str] = {
    MODE_FOCUS: "#e07a6a",
    MODE_SHORT_BREAK: "#63ab8f",
    MODE_LONG_BREAK: "#709cc7",
}


def mode_accent_color(mode: str, palette: Palette | None) -> str:
    is_dark = palette is not None and palette.name == DARK
    table = MODE_ACCENTS_DARK if is_dark else MODE_ACCENTS_LIGHT
    return table.get(mode, table[MODE_FOCUS])


class _PomodoroRingDial(QWidget):
    """Mostrador circular minimalista com arco de progresso suave e indicadores de ciclo."""

    def __init__(
        self,
        time_label: QLabel,
        status_label: QLabel,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFixedSize(136, 136)
        self._progress: float = 0.0
        self._running: bool = False
        self._mode: str = MODE_FOCUS
        self._completed_cycles: int = 0
        self._palette: Palette | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 28, 16, 32)
        layout.setSpacing(1)
        layout.addStretch(1)
        layout.addWidget(status_label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(time_label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

    def set_state(
        self,
        *,
        mode: str,
        progress: float,
        running: bool,
        completed_cycles: int,
        palette: Palette | None,
    ) -> None:
        self._mode = mode
        self._progress = max(0.0, min(1.0, progress))
        self._running = running
        self._completed_cycles = max(0, completed_cycles)
        self._palette = palette
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        cx = w / 2.0
        cy = h / 2.0
        radius = min(w, h) / 2.0 - 8.0
        rect = QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0)

        track_hex = self._palette.hover if self._palette else "#ecebe8"
        border_hex = self._palette.border if self._palette else "#e8e7e3"
        accent_hex = mode_accent_color(self._mode, self._palette)

        # Halo interno sutil
        inner_bg = QColor(track_hex)
        inner_bg.setAlpha(55)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(inner_bg)
        painter.drawEllipse(QPointF(cx, cy), radius - 4.0, radius - 4.0)

        # Trilho circular
        track_pen = QPen(QColor(border_hex), 4.5)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(rect)

        # Arco de progresso (sentido horário a partir de 12h)
        accent_color = QColor(accent_hex)
        if not self._running and self._progress <= 0.0:
            # No estado inicial em repouso, desenha um anel translúcido suave + marcador no topo
            idle_color = QColor(accent_color)
            idle_color.setAlpha(50)
            idle_pen = QPen(idle_color, 4.5)
            painter.setPen(idle_pen)
            painter.drawEllipse(rect)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent_color)
            painter.drawEllipse(QPointF(cx, cy - radius), 2.8, 2.8)
        else:
            arc_pen = QPen(accent_color, 4.5)
            arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            span_deg = max(4.0, self._progress * 360.0)
            painter.drawArc(rect, int(90 * 16), int(-span_deg * 16))

        # 4 pontos indicadores de ciclo na parte inferior do mostrador
        dots_total = 4
        if self._completed_cycles > 0 and self._completed_cycles % 4 == 0 and self._mode == MODE_LONG_BREAK:
            filled_dots = 4
        else:
            filled_dots = self._completed_cycles % 4

        dot_spacing = 10.0
        start_x = cx - (dot_spacing * (dots_total - 1)) / 2.0
        dot_y = cy + 31.0

        for i in range(dots_total):
            dx = start_x + i * dot_spacing
            is_active_dot = i == filled_dots and self._mode == MODE_FOCUS and self._running
            if i < filled_dots:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent_color)
                painter.drawEllipse(QPointF(dx, dot_y), 3.0, 3.0)
            elif is_active_dot:
                active_pen = QPen(accent_color, 1.4)
                painter.setPen(active_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(dx, dot_y), 3.0, 3.0)
            else:
                empty_color = QColor(border_hex)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(empty_color)
                painter.drawEllipse(QPointF(dx, dot_y), 2.5, 2.5)

        painter.end()


class TaskRowWidget(QWidget):
    """Linha individual da lista de tarefas com checkbox, texto editável, etiqueta de data opcional e botão excluir."""

    toggled = Signal(str)
    renamed = Signal(str, str)
    deleted = Signal(str)

    def __init__(
        self,
        task_id: str,
        text: str,
        done: bool,
        palette: Palette | None,
        date_badge: str | None = None,
        date_tooltip: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.task_id = task_id
        self._text = text
        self._done = done
        self._palette = palette

        self.check_btn = QToolButton(self)
        self.check_btn.setIconSize(QSize(15, 15))
        self.check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_btn.setToolTip(i18n.tr("tasks.toggle_tooltip"))
        self.check_btn.clicked.connect(lambda: self.toggled.emit(self.task_id))

        self.label = QLabel(text, self)
        self.label.setObjectName("TaskItemLabelDone" if done else "TaskItemLabel")
        self.label.setToolTip(f"{text} ({date_tooltip})" if date_tooltip else text)
        self.label.setWordWrap(False)
        self.label.setMinimumWidth(24)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.label.installEventFilter(self)

        self.editor = QLineEdit(text, self)
        self.editor.setObjectName("TaskInlineEdit")
        self.editor.hide()
        self.editor.editingFinished.connect(self._commit_edit)
        self.editor.installEventFilter(self)

        self.date_label: QLabel | None = None
        if date_badge:
            self.date_label = QLabel(date_badge, self)
            self.date_label.setObjectName("TaskDateBadge")
            if date_tooltip:
                self.date_label.setToolTip(date_tooltip)

        self.delete_btn = QToolButton(self)
        self.delete_btn.setIconSize(QSize(13, 13))
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.setToolTip(i18n.tr("tasks.delete_tooltip"))
        self.delete_btn.clicked.connect(lambda: self.deleted.emit(self.task_id))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(6)
        layout.addWidget(self.check_btn)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.editor, 1)
        if self.date_label is not None:
            layout.addWidget(self.date_label)
        layout.addWidget(self.delete_btn)

        self.apply_theme(palette)

    def apply_theme(self, palette: Palette | None) -> None:
        self._palette = palette
        muted = palette.muted if palette else "#8f8e8a"
        text_color = palette.text_strong if palette else "#37352f"
        check_icon = "check_square" if self._done else "square"
        check_color = muted if self._done else text_color
        self.check_btn.setIcon(icons.icon(check_icon, check_color))
        self.delete_btn.setIcon(icons.icon("close", muted))
        self.label.setObjectName("TaskItemLabelDone" if self._done else "TaskItemLabel")
        if palette:
            strike = "line-through" if self._done else "none"
            fg = palette.muted if self._done else palette.text
            self.label.setStyleSheet(
                f"color: {fg}; text-decoration: {strike}; background: transparent;"
            )

    def start_edit(self) -> None:
        self.editor.setText(self._text)
        self.label.hide()
        if self.date_label is not None:
            self.date_label.hide()
        self.editor.show()
        self.editor.setFocus()
        self.editor.selectAll()

    def _cancel_edit(self) -> None:
        self.editor.hide()
        self.label.show()
        if self.date_label is not None:
            self.date_label.show()

    def _commit_edit(self) -> None:
        if not self.editor.isVisible():
            return
        new_text = self.editor.text().strip()
        self.editor.hide()
        self.label.show()
        if self.date_label is not None:
            self.date_label.show()
        if new_text and new_text != self._text:
            self._text = new_text
            self.label.setText(new_text)
            self.label.setToolTip(new_text)
            self.renamed.emit(self.task_id, new_text)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.label and event.type() == QEvent.Type.MouseButtonDblClick:
            self.start_edit()
            return True
        if obj is self.editor and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._cancel_edit()
                return True
        return super().eventFilter(obj, event)


_TaskRowWidget = TaskRowWidget


class RightSidebar(QFrame):
    """Painel lateral direito com abas compactas para Pomodoro, Tarefas e Calculadora."""

    pomodoroPhaseFinished = Signal(str, int)  # (modo_encerrado, ciclos_concluidos)
    pomodoroTick = Signal(str, int, bool)     # (modo_atual, segundos_restantes, rodando)
    pomodoroCollapsedChanged = Signal(bool)
    pomodoroSoundEnabledChanged = Signal(bool)
    activeToolChanged = Signal(str)           # TOOL_POMODORO | TOOL_TASKS | TOOL_CALCULATOR
    tasksChanged = Signal()
    openDateInCalendarRequested = Signal(str)  # data ISO 'YYYY-MM-DD'

    def __init__(
        self,
        settings: QSettings | None = None,
        task_store: TaskStore | None = None,
        parent: QWidget | None = None,
        monotonic: Callable[[], float] | None = None,
        chime_player: PomodoroChimePlayer | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("RightSidebar")
        self.setMinimumWidth(236)
        self._settings = settings if settings is not None else QSettings()
        self._palette: Palette | None = None
        self._pending_select_id: str | None = None
        self._monotonic: Callable[[], float] = monotonic if monotonic is not None else time.monotonic

        # Estado do Pomodoro
        self._mode: str = MODE_FOCUS
        self._durations: dict[str, int] = self._load_durations()
        self._completed_cycles: int = max(0, int(self._settings.value("pomodoroCycles", 0)))
        self._total_seconds: int = self._durations[self._mode] * 60
        self._remaining_seconds: int = self._total_seconds
        self._running: bool = False
        self._phase_end_monotonic: float | None = None
        self._pomodoro_collapsed: bool = bool(
            self._settings.value("ui/pomodoro_collapsed", False, bool)
        )
        self._sound_enabled: bool = bool(
            self._settings.value(POMODORO_SOUND_ENABLED_KEY, True, bool)
        )
        self._chime_player: PomodoroChimePlayer = (
            chime_player if chime_player is not None else PomodoroChimePlayer(self)
        )

        raw_tool = str(
            self._settings.value(RIGHT_SIDEBAR_TOOL_KEY, TOOL_POMODORO, str) or TOOL_POMODORO
        ).lower()
        self._active_tool: str = (
            raw_tool
            if raw_tool in (TOOL_POMODORO, TOOL_TASKS, TOOL_CALCULATOR, TOOL_CONNECTIONS)
            else TOOL_POMODORO
        )

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._on_tick)

        # Estado das Tarefas (compartilhado com o Calendário via TaskStore)
        self._task_store = (
            task_store
            if task_store is not None
            else TaskStore(settings=self._settings)
        )
        self._task_store.subscribe(self._on_store_tasks_changed)

        self._build_ui()
        self._apply_pomodoro_collapsed_state(save=False)
        self._update_sound_button_ui()
        self.set_active_tool(self._active_tool, persist=False)
        self.retranslate_ui()
        self._rebuild_tasks_ui()

    # ------------------------------------------------------------------ #
    # Construção da interface                                            #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        # ---- Barra superior compacta de abas só com ícones (Timer | Tarefas | Calc | Conexões) + recolher ----
        self.tool_tab_bar = QFrame(self)
        self.tool_tab_bar.setObjectName("RightToolTabBar")
        self.tool_tab_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.tab_pomodoro_btn = QPushButton("", self.tool_tab_bar)
        self.tab_tasks_btn = QPushButton("", self.tool_tab_bar)
        self.tab_calc_btn = QPushButton("", self.tool_tab_bar)
        self.tab_connections_btn = QPushButton("", self.tool_tab_bar)
        self._tool_buttons: dict[str, QPushButton] = {
            TOOL_POMODORO: self.tab_pomodoro_btn,
            TOOL_TASKS: self.tab_tasks_btn,
            TOOL_CALCULATOR: self.tab_calc_btn,
            TOOL_CONNECTIONS: self.tab_connections_btn,
        }
        tab_bar_layout = QHBoxLayout(self.tool_tab_bar)
        tab_bar_layout.setContentsMargins(2, 2, 2, 2)
        tab_bar_layout.setSpacing(2)
        for tool_key, btn in self._tool_buttons.items():
            btn.setObjectName("RightToolTabBtn")
            btn.setCheckable(True)
            btn.setFixedHeight(28)
            btn.setMinimumWidth(28)
            btn.setIconSize(QSize(15, 15))
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, t=tool_key: self.set_active_tool(t))
            tab_bar_layout.addWidget(btn, 1)

        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(10, 8, 10, 8)
        top_bar.setSpacing(0)
        top_bar.addWidget(self.tool_tab_bar, 1)

        top_divider = QFrame(self)
        top_divider.setObjectName("SidebarDivider")

        # ---- Faixa discreta de 1 linha quando o Pomodoro está ativo em outra aba ----
        self.pomo_mini_bar = QFrame(self)
        self.pomo_mini_bar.setObjectName("PomodoroMiniBar")
        self.pomo_mini_bar.setFixedHeight(30)

        self.pomo_mini_mode_label = QLabel("Foco", self.pomo_mini_bar)
        self.pomo_mini_mode_label.setObjectName("PomodoroMiniMode")
        self.pomo_mini_mode_label.setMinimumWidth(0)

        self.pomo_mini_time_label = QLabel("25:00", self.pomo_mini_bar)
        self.pomo_mini_time_label.setObjectName("PomodoroMiniTime")
        self.pomo_mini_time_label.setFont(create_mono_font(pixel_size=12, weight=QFont.Weight.DemiBold))

        self.pomo_mini_toggle_btn = QToolButton(self.pomo_mini_bar)
        self.pomo_mini_toggle_btn.setObjectName("PomodoroMiniBtn")
        self.pomo_mini_toggle_btn.setFixedSize(22, 22)
        self.pomo_mini_toggle_btn.setIconSize(QSize(12, 12))
        self.pomo_mini_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pomo_mini_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pomo_mini_toggle_btn.clicked.connect(self.toggle_pomodoro)

        mini_layout = QHBoxLayout(self.pomo_mini_bar)
        mini_layout.setContentsMargins(10, 0, 8, 0)
        mini_layout.setSpacing(6)
        mini_layout.addWidget(self.pomo_mini_mode_label)
        mini_layout.addWidget(self.pomo_mini_time_label)
        mini_layout.addStretch(1)
        mini_layout.addWidget(self.pomo_mini_toggle_btn)
        self.pomo_mini_bar.hide()

        # ---- Página 1: Pomodoro ----
        self.pomo_page = QWidget(self)
        self.pomo_title = QLabel("Pomodoro", self.pomo_page)
        self.pomo_title.setObjectName("PanelTitle")
        self.pomo_title.setMinimumWidth(0)
        self.pomo_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.sound_toggle_btn = QToolButton(self.pomo_page)
        self.sound_toggle_btn.setObjectName("PomodoroSoundBtn")
        self.sound_toggle_btn.setFixedSize(24, 24)
        self.sound_toggle_btn.setIconSize(QSize(13, 13))
        self.sound_toggle_btn.setCheckable(True)
        self.sound_toggle_btn.setChecked(self._sound_enabled)
        self.sound_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sound_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.sound_toggle_btn.clicked.connect(self.toggle_pomodoro_sound)

        self.reset_cycles_btn = QToolButton(self.pomo_page)
        self.reset_cycles_btn.setFixedSize(24, 24)
        self.reset_cycles_btn.setIconSize(QSize(13, 13))
        self.reset_cycles_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_cycles_btn.setToolTip(i18n.tr("pomodoro.reset_cycles_tooltip"))
        self.reset_cycles_btn.clicked.connect(self.reset_pomodoro_cycles)

        pomo_actions = QHBoxLayout()
        pomo_actions.setContentsMargins(0, 0, 0, 0)
        pomo_actions.setSpacing(4)
        pomo_actions.addWidget(self.sound_toggle_btn)
        pomo_actions.addWidget(self.reset_cycles_btn)

        pomo_header = QHBoxLayout()
        pomo_header.setContentsMargins(12, 8, 10, 6)
        pomo_header.setSpacing(6)
        pomo_header.addWidget(self.pomo_title, 1)
        pomo_header.addLayout(pomo_actions)

        # Cartão principal do Pomodoro
        self.pomo_card = QFrame(self.pomo_page)
        self.pomo_card.setObjectName("PomodoroCard")

        # Barra segmentada de modo (Foco | Pausa | Longa) dentro do cartão
        self.mode_bar = QFrame(self.pomo_card)
        self.mode_bar.setObjectName("PomodoroModeBar")
        self.focus_mode_btn = QPushButton(i18n.tr("pomodoro.mode.focus"), self.mode_bar)
        self.short_break_btn = QPushButton(i18n.tr("pomodoro.mode.short_break"), self.mode_bar)
        self.long_break_btn = QPushButton(i18n.tr("pomodoro.mode.long_break"), self.mode_bar)
        self._mode_buttons: dict[str, QPushButton] = {
            MODE_FOCUS: self.focus_mode_btn,
            MODE_SHORT_BREAK: self.short_break_btn,
            MODE_LONG_BREAK: self.long_break_btn,
        }
        mode_bar_layout = QHBoxLayout(self.mode_bar)
        mode_bar_layout.setContentsMargins(2, 2, 2, 2)
        mode_bar_layout.setSpacing(2)
        for mode_key, btn in self._mode_buttons.items():
            btn.setObjectName("PomodoroModeBtn")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, m=mode_key: self.set_pomodoro_mode(m))
            mode_bar_layout.addWidget(btn, 1)

        # Mostrador circular com botões laterais -1m / +1m
        self.minus_min_btn = QToolButton(self.pomo_card)
        self.minus_min_btn.setObjectName("PomodoroAdjustBtn")
        self.minus_min_btn.setFixedSize(26, 26)
        self.minus_min_btn.setIconSize(QSize(13, 13))
        self.minus_min_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minus_min_btn.setToolTip(i18n.tr("pomodoro.minus_min_tooltip"))
        self.minus_min_btn.clicked.connect(lambda: self.adjust_pomodoro_minutes(-1))

        self.status_label = QLabel(i18n.tr("pomodoro.status.ready"), self.pomo_card)
        self.status_label.setObjectName("PomodoroStatus")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.time_label = QLabel("25:00", self.pomo_card)
        self.time_label.setObjectName("PomodoroTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_label.setFont(create_mono_font(pixel_size=24, weight=QFont.Weight.Bold))

        self.dial = _PomodoroRingDial(
            time_label=self.time_label,
            status_label=self.status_label,
            parent=self.pomo_card,
        )

        self.plus_min_btn = QToolButton(self.pomo_card)
        self.plus_min_btn.setObjectName("PomodoroAdjustBtn")
        self.plus_min_btn.setFixedSize(26, 26)
        self.plus_min_btn.setIconSize(QSize(13, 13))
        self.plus_min_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plus_min_btn.setToolTip(i18n.tr("pomodoro.plus_min_tooltip"))
        self.plus_min_btn.clicked.connect(lambda: self.adjust_pomodoro_minutes(+1))

        dial_row = QHBoxLayout()
        dial_row.setContentsMargins(0, 2, 0, 2)
        dial_row.setSpacing(4)
        dial_row.addStretch(1)
        dial_row.addWidget(self.minus_min_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        dial_row.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignCenter)
        dial_row.addWidget(self.plus_min_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        dial_row.addStretch(1)

        # Mantém QProgressBar sincronizada (oculta, para compatibilidade programática)
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setObjectName("PomodoroProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()

        # Controles inferiores: Reiniciar | Iniciar/Pausar | Pular
        self.reset_btn = QToolButton(self.pomo_card)
        self.reset_btn.setObjectName("PomodoroIconBtn")
        self.reset_btn.setFixedSize(30, 30)
        self.reset_btn.setIconSize(QSize(14, 14))
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setToolTip(i18n.tr("pomodoro.reset_tooltip"))
        self.reset_btn.clicked.connect(self.reset_pomodoro)

        self.start_pause_btn = QPushButton(i18n.tr("pomodoro.btn.start"), self.pomo_card)
        self.start_pause_btn.setObjectName("PomodoroPrimaryBtn")
        self.start_pause_btn.setFixedHeight(30)
        self.start_pause_btn.setMinimumWidth(0)
        self.start_pause_btn.setIconSize(QSize(13, 13))
        self.start_pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_pause_btn.clicked.connect(self.toggle_pomodoro)

        self.skip_btn = QToolButton(self.pomo_card)
        self.skip_btn.setObjectName("PomodoroIconBtn")
        self.skip_btn.setFixedSize(30, 30)
        self.skip_btn.setIconSize(QSize(14, 14))
        self.skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_btn.setToolTip(i18n.tr("pomodoro.skip_tooltip"))
        self.skip_btn.clicked.connect(self.skip_pomodoro_phase)

        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(2, 0, 2, 2)
        controls_row.setSpacing(6)
        controls_row.addWidget(self.reset_btn)
        controls_row.addWidget(self.start_pause_btn, 1)
        controls_row.addWidget(self.skip_btn)

        self.cycle_badge = QLabel(i18n.tr("pomodoro.cycles_many", count=0), self.pomo_card)
        self.cycle_badge.setObjectName("PanelBadge")
        self.cycle_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cycle_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.cycle_badge.setToolTip(i18n.tr("pomodoro.cycles_tooltip"))

        card_layout = QVBoxLayout(self.pomo_card)
        card_layout.setContentsMargins(8, 10, 8, 10)
        card_layout.setSpacing(8)
        card_layout.addWidget(self.mode_bar)
        card_layout.addLayout(dial_row)
        card_layout.addLayout(controls_row)
        card_layout.addWidget(self.cycle_badge, 0, Qt.AlignmentFlag.AlignHCenter)

        self.pomo_body = QWidget(self.pomo_page)
        card_wrap = QHBoxLayout(self.pomo_body)
        card_wrap.setContentsMargins(8, 0, 8, 12)
        card_wrap.addWidget(self.pomo_card)

        pomo_page_layout = QVBoxLayout(self.pomo_page)
        pomo_page_layout.setContentsMargins(0, 0, 0, 0)
        pomo_page_layout.setSpacing(0)
        pomo_page_layout.addLayout(pomo_header)
        pomo_page_layout.addWidget(self.pomo_body)
        pomo_page_layout.addStretch(1)

        # ---- Página 2: Lista de Tarefas ----
        self.tasks_section = QWidget(self)
        self.tasks_title = QLabel(i18n.tr("tasks.title"), self.tasks_section)
        self.tasks_title.setObjectName("PanelTitle")
        self.tasks_title.setMinimumWidth(0)
        self.tasks_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.tasks_badge = QLabel("0/0", self.tasks_section)
        self.tasks_badge.setObjectName("PanelBadge")
        self.tasks_badge.setToolTip(i18n.tr("tasks.badge_tooltip"))

        self.clear_done_btn = QToolButton(self.tasks_section)
        self.clear_done_btn.setFixedSize(24, 24)
        self.clear_done_btn.setIconSize(QSize(14, 14))
        self.clear_done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_done_btn.setToolTip(i18n.tr("tasks.clear_done_tooltip"))
        self.clear_done_btn.clicked.connect(self.clear_completed_tasks)

        tasks_header = QHBoxLayout()
        tasks_header.setContentsMargins(12, 8, 10, 6)
        tasks_header.setSpacing(6)
        tasks_header.addWidget(self.tasks_title, 1)
        tasks_header.addWidget(self.tasks_badge)
        tasks_header.addWidget(self.clear_done_btn)

        self.task_input = QLineEdit(self.tasks_section)
        self.task_input.setObjectName("TaskInput")
        self.task_input.setMinimumWidth(0)
        self.task_input.setPlaceholderText(i18n.tr("tasks.input_placeholder"))
        self.task_input.returnPressed.connect(self._on_add_task_submitted)

        self.add_task_btn = QToolButton(self.tasks_section)
        self.add_task_btn.setFixedSize(26, 26)
        self.add_task_btn.setIconSize(QSize(15, 15))
        self.add_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_task_btn.setToolTip(i18n.tr("tasks.add_tooltip"))
        self.add_task_btn.clicked.connect(self._on_add_task_submitted)

        input_row = QHBoxLayout()
        input_row.setContentsMargins(10, 0, 10, 6)
        input_row.setSpacing(4)
        input_row.addWidget(self.task_input, 1)
        input_row.addWidget(self.add_task_btn)

        self.task_list = QListWidget(self.tasks_section)
        self.task_list.setObjectName("TaskList")
        self.task_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.task_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.task_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.task_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.task_list.customContextMenuRequested.connect(self._show_task_context_menu)
        self.task_list.installEventFilter(self)

        self.empty_tasks_label = QLabel(i18n.tr("tasks.empty"), self.tasks_section)
        self.empty_tasks_label.setObjectName("EmptyListLabel")
        self.empty_tasks_label.hide()

        tasks_section_layout = QVBoxLayout(self.tasks_section)
        tasks_section_layout.setContentsMargins(0, 0, 0, 0)
        tasks_section_layout.setSpacing(0)
        tasks_section_layout.addLayout(tasks_header)
        tasks_section_layout.addLayout(input_row)
        tasks_section_layout.addWidget(self.empty_tasks_label)
        tasks_section_layout.addWidget(self.task_list, 1)

        # ---- Página 3: Mini Calculadora de Estudos ----
        self.calc_page = QWidget(self)
        self.calculator = StudyCalculatorWidget(settings=self._settings, parent=self.calc_page)
        self.calculator.collapse_btn.hide()
        calc_page_layout = QVBoxLayout(self.calc_page)
        calc_page_layout.setContentsMargins(0, 0, 0, 0)
        calc_page_layout.setSpacing(0)
        calc_page_layout.addWidget(self.calculator, 1)

        # ---- Página 4: Conexões (Tags, Backlinks, Links de saída e Mini Grafo) ----
        self.backlinks_panel = BacklinksPanel(self)

        # ---- Stack de ferramentas (exibe apenas uma por vez) ----
        self.tool_stack = QStackedWidget(self)
        self.tool_stack.addWidget(self.pomo_page)
        self.tool_stack.addWidget(self.tasks_section)
        self.tool_stack.addWidget(self.calc_page)
        self.tool_stack.addWidget(self.backlinks_panel)
        self._tool_pages: dict[str, QWidget] = {
            TOOL_POMODORO: self.pomo_page,
            TOOL_TASKS: self.tasks_section,
            TOOL_CALCULATOR: self.calc_page,
            TOOL_CONNECTIONS: self.backlinks_panel,
        }

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top_bar)
        layout.addWidget(top_divider)
        layout.addWidget(self.pomo_mini_bar)
        layout.addWidget(self.tool_stack, 1)

    @property
    def active_tool(self) -> str:
        return self._active_tool

    def set_active_tool(self, tool: str, *, persist: bool = True) -> None:
        if tool not in self._tool_pages:
            return
        changed = tool != self._active_tool
        self._active_tool = tool
        self.tool_stack.setCurrentWidget(self._tool_pages[tool])
        for key, btn in self._tool_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key == tool)
            btn.blockSignals(False)
        if persist:
            self._settings.setValue(RIGHT_SIDEBAR_TOOL_KEY, tool)
        self._update_pomo_mini_bar()
        if changed:
            self.activeToolChanged.emit(tool)

    def _update_pomo_mini_bar(self) -> None:
        is_paused_midway = 0 < self._remaining_seconds < self._total_seconds
        show_mini = self._active_tool != TOOL_POMODORO and (self._running or is_paused_midway)
        self.pomo_mini_bar.setVisible(show_mini)
        mode_key = {
            MODE_FOCUS: "pomodoro.mode.focus",
            MODE_SHORT_BREAK: "pomodoro.mode.short_break",
            MODE_LONG_BREAK: "pomodoro.mode.long_break",
        }.get(self._mode, "pomodoro.mode.focus")
        self.pomo_mini_mode_label.setText(i18n.tr(mode_key))
        self.pomo_mini_time_label.setText(self.format_remaining_time())
        accent = mode_accent_color(self._mode, self._palette)
        icon_name = "pause" if self._running else "play"
        self.pomo_mini_toggle_btn.setIcon(icons.icon(icon_name, accent, size=12))
        self.pomo_mini_toggle_btn.setToolTip(
            i18n.tr("pomodoro.btn.pause") if self._running else i18n.tr("pomodoro.btn.resume")
        )

    # ------------------------------------------------------------------ #
    # Lógica do Timer Pomodoro                                           #
    # ------------------------------------------------------------------ #

    def _load_durations(self) -> dict[str, int]:
        durations = dict(DEFAULT_DURATIONS)
        raw = self._settings.value("pomodoroDurations", "", str)
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    for k in DEFAULT_DURATIONS:
                        if k in parsed:
                            durations[k] = max(1, min(120, int(parsed[k])))
            except (ValueError, TypeError):
                pass
        return durations

    def _save_durations(self) -> None:
        self._settings.setValue("pomodoroDurations", json.dumps(self._durations))

    def _save_cycles(self) -> None:
        self._settings.setValue("pomodoroCycles", self._completed_cycles)

    @property
    def pomodoro_mode(self) -> str:
        return self._mode

    @property
    def remaining_seconds(self) -> int:
        return self._remaining_seconds

    @property
    def is_pomodoro_running(self) -> bool:
        return self._running

    @property
    def completed_cycles(self) -> int:
        return self._completed_cycles

    def pomodoro_duration_minutes(self, mode: str = MODE_FOCUS) -> int:
        return int(self._durations.get(mode, DEFAULT_DURATIONS.get(mode, 25)))

    @property
    def is_pomodoro_collapsed(self) -> bool:
        return self._pomodoro_collapsed

    @property
    def is_pomodoro_sound_enabled(self) -> bool:
        return self._sound_enabled

    def set_pomodoro_sound_enabled(self, enabled: bool, *, persist: bool = True) -> None:
        next_val = bool(enabled)
        changed = next_val != self._sound_enabled
        self._sound_enabled = next_val
        if persist:
            self._settings.setValue(POMODORO_SOUND_ENABLED_KEY, next_val)
        self._update_sound_button_ui()
        if changed:
            self.pomodoroSoundEnabledChanged.emit(next_val)

    def toggle_pomodoro_sound(self) -> None:
        self.set_pomodoro_sound_enabled(not self._sound_enabled, persist=True)

    def play_pomodoro_chime(self) -> bool:
        return self._chime_player.play()

    def _update_sound_button_ui(self) -> None:
        color = self._palette.muted if self._palette else "#8f8e8a"
        icon_name = "volume_on" if self._sound_enabled else "volume_off"
        self.sound_toggle_btn.blockSignals(True)
        self.sound_toggle_btn.setChecked(self._sound_enabled)
        self.sound_toggle_btn.blockSignals(False)
        self.sound_toggle_btn.setIcon(icons.icon(icon_name, color, size=13))
        self.sound_toggle_btn.setToolTip(
            i18n.tr("pomodoro.sound_on_tooltip")
            if self._sound_enabled
            else i18n.tr("pomodoro.sound_off_tooltip")
        )

    def set_pomodoro_collapsed(self, collapsed: bool) -> None:
        self._pomodoro_collapsed = bool(collapsed)
        self._apply_pomodoro_collapsed_state(save=True)

    def toggle_pomodoro_collapsed(self) -> None:
        self.set_pomodoro_collapsed(not self._pomodoro_collapsed)

    def _apply_pomodoro_collapsed_state(self, *, save: bool) -> None:
        self.pomo_body.setVisible(not self._pomodoro_collapsed)
        if save:
            self._settings.setValue("ui/pomodoro_collapsed", self._pomodoro_collapsed)
        self.pomodoroCollapsedChanged.emit(self._pomodoro_collapsed)

    def format_remaining_time(self) -> str:
        mins, secs = divmod(max(0, self._remaining_seconds), 60)
        return f"{mins:02d}:{secs:02d}"

    def set_pomodoro_mode(self, mode: str) -> None:
        if mode not in DEFAULT_DURATIONS:
            return
        self._timer.stop()
        self._running = False
        self._phase_end_monotonic = None
        self._mode = mode
        self._total_seconds = self._durations[mode] * 60
        self._remaining_seconds = self._total_seconds
        self._update_pomodoro_ui()
        self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)

    def toggle_pomodoro(self) -> None:
        if self._running:
            self.pause_pomodoro()
        else:
            self.start_pomodoro()

    def start_pomodoro(self) -> None:
        if self._remaining_seconds <= 0:
            self._total_seconds = self._durations[self._mode] * 60
            self._remaining_seconds = self._total_seconds
        self._running = True
        self._phase_end_monotonic = self._monotonic() + self._remaining_seconds
        self._timer.start()
        self._update_pomodoro_ui()
        self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)

    def pause_pomodoro(self) -> None:
        if self._running and self._phase_end_monotonic is not None:
            raw_rem = self._phase_end_monotonic - self._monotonic()
            self._remaining_seconds = max(0, min(self._remaining_seconds, math.ceil(raw_rem)))
        self._running = False
        self._phase_end_monotonic = None
        self._timer.stop()
        self._update_pomodoro_ui()
        self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)

    def reset_pomodoro(self) -> None:
        self._running = False
        self._phase_end_monotonic = None
        self._timer.stop()
        self._total_seconds = self._durations[self._mode] * 60
        self._remaining_seconds = self._total_seconds
        self._update_pomodoro_ui()
        self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)

    def adjust_pomodoro_minutes(self, delta_minutes: int) -> None:
        current_mins = self._durations[self._mode]
        new_mins = max(1, min(120, current_mins + delta_minutes))
        if new_mins == current_mins and self._remaining_seconds == self._total_seconds:
            return
        self._durations[self._mode] = new_mins
        self._save_durations()
        if not self._running:
            self._total_seconds = new_mins * 60
            self._remaining_seconds = self._total_seconds
        else:
            self._total_seconds = max(60, self._total_seconds + delta_minutes * 60)
            self._remaining_seconds = max(1, self._remaining_seconds + delta_minutes * 60)
            self._phase_end_monotonic = self._monotonic() + self._remaining_seconds
        self._update_pomodoro_ui()
        self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)

    def skip_pomodoro_phase(self) -> None:
        next_mode = self._next_mode_for(self._mode, self._completed_cycles)
        self.set_pomodoro_mode(next_mode)

    def reset_pomodoro_cycles(self) -> None:
        self._completed_cycles = 0
        self._save_cycles()
        self._update_pomodoro_ui()

    @staticmethod
    def _next_mode_for(current_mode: str, completed_cycles: int) -> str:
        if current_mode == MODE_FOCUS:
            return MODE_LONG_BREAK if (completed_cycles > 0 and completed_cycles % 4 == 0) else MODE_SHORT_BREAK
        return MODE_FOCUS

    def _on_tick(self) -> None:
        if self._running and self._phase_end_monotonic is not None:
            now_mono = self._monotonic()
            raw_remaining = self._phase_end_monotonic - now_mono
            if raw_remaining <= 0.0:
                new_remaining = 0
            else:
                computed = math.ceil(raw_remaining)
                if computed >= self._remaining_seconds:
                    new_remaining = self._remaining_seconds - 1
                    self._phase_end_monotonic = now_mono + max(0, new_remaining)
                else:
                    new_remaining = computed
        else:
            new_remaining = self._remaining_seconds - 1

        if new_remaining > 0:
            self._remaining_seconds = new_remaining
            self._update_pomodoro_ui()
            self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)
            return

        # Etapa concluída
        self._remaining_seconds = 0
        self._running = False
        self._phase_end_monotonic = None
        self._timer.stop()
        finished_mode = self._mode
        if finished_mode == MODE_FOCUS:
            self._completed_cycles += 1
            self._save_cycles()

        if self._sound_enabled:
            self._chime_player.play()
        next_mode = self._next_mode_for(finished_mode, self._completed_cycles)
        self._mode = next_mode
        self._total_seconds = self._durations[next_mode] * 60
        self._remaining_seconds = self._total_seconds
        self._update_pomodoro_ui(just_finished=finished_mode)
        self.pomodoroPhaseFinished.emit(finished_mode, self._completed_cycles)
        self.pomodoroTick.emit(self._mode, self._remaining_seconds, self._running)

    def retranslate_ui(self) -> None:
        self.tab_pomodoro_btn.setText("")
        self.tab_pomodoro_btn.setAccessibleName(i18n.tr("right_sidebar.tab.timer"))
        self.tab_pomodoro_btn.setToolTip(i18n.tr("right_sidebar.tab.timer_tooltip"))
        self.tab_tasks_btn.setText("")
        self.tab_tasks_btn.setAccessibleName(i18n.tr("right_sidebar.tab.tasks"))
        self.tab_tasks_btn.setToolTip(i18n.tr("right_sidebar.tab.tasks_tooltip"))
        self.tab_calc_btn.setText("")
        self.tab_calc_btn.setAccessibleName(i18n.tr("right_sidebar.tab.calc"))
        self.tab_calc_btn.setToolTip(i18n.tr("right_sidebar.tab.calc_tooltip"))
        self.tab_connections_btn.setText("")
        self.tab_connections_btn.setAccessibleName(i18n.tr("connections.title"))
        self.tab_connections_btn.setToolTip(i18n.tr("connections.tab_tooltip"))
        self.pomo_title.setText(i18n.tr("pomodoro.title"))
        self.focus_mode_btn.setText(i18n.tr("pomodoro.mode.focus"))
        self.short_break_btn.setText(i18n.tr("pomodoro.mode.short_break"))
        self.long_break_btn.setText(i18n.tr("pomodoro.mode.long_break"))
        self.reset_cycles_btn.setToolTip(i18n.tr("pomodoro.reset_cycles_tooltip"))
        self.minus_min_btn.setToolTip(i18n.tr("pomodoro.minus_min_tooltip"))
        self.plus_min_btn.setToolTip(i18n.tr("pomodoro.plus_min_tooltip"))
        self.reset_btn.setToolTip(i18n.tr("pomodoro.reset_tooltip"))
        self.skip_btn.setToolTip(i18n.tr("pomodoro.skip_tooltip"))
        self.cycle_badge.setToolTip(i18n.tr("pomodoro.cycles_tooltip"))
        self._update_sound_button_ui()
        self.tasks_title.setText(i18n.tr("tasks.title"))
        self.tasks_badge.setToolTip(i18n.tr("tasks.badge_tooltip"))
        self.clear_done_btn.setToolTip(i18n.tr("tasks.clear_done_tooltip"))
        self.add_task_btn.setToolTip(i18n.tr("tasks.add_tooltip"))
        self.empty_tasks_label.setText(i18n.tr("tasks.empty"))
        self.task_input.setPlaceholderText(i18n.tr("tasks.input_placeholder"))
        for i in range(self.task_list.count()):
            widget = self.task_list.itemWidget(self.task_list.item(i))
            if isinstance(widget, TaskRowWidget):
                widget.check_btn.setToolTip(i18n.tr("tasks.toggle_tooltip"))
                widget.delete_btn.setToolTip(i18n.tr("tasks.delete_tooltip"))
        self.calculator.retranslate_ui()
        self.backlinks_panel.retranslate_ui()
        self._update_pomodoro_ui()

    def _update_pomodoro_ui(self, just_finished: str | None = None) -> None:
        for mode_key, btn in self._mode_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(mode_key == self._mode)
            btn.blockSignals(False)

        self.time_label.setText(self.format_remaining_time())
        cycles_key = "pomodoro.cycles_one" if self._completed_cycles == 1 else "pomodoro.cycles_many"
        self.cycle_badge.setText(i18n.tr(cycles_key, count=self._completed_cycles))

        total = max(1, self._total_seconds)
        elapsed = max(0, min(total, total - self._remaining_seconds))
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(elapsed)

        progress_ratio = elapsed / float(total)
        self.dial.set_state(
            mode=self._mode,
            progress=progress_ratio,
            running=self._running,
            completed_cycles=self._completed_cycles,
            palette=self._palette,
        )

        accent = mode_accent_color(self._mode, self._palette)
        color = self._palette.text_strong if self._palette else "#37352f"
        if self._running:
            self.start_pause_btn.setText(i18n.tr("pomodoro.btn.pause"))
            self.start_pause_btn.setIcon(icons.icon("pause", accent))
            if self._mode == MODE_FOCUS:
                self.status_label.setText(i18n.tr("pomodoro.status.focusing"))
            elif self._mode == MODE_SHORT_BREAK:
                self.status_label.setText(i18n.tr("pomodoro.status.short_break"))
            else:
                self.status_label.setText(i18n.tr("pomodoro.status.long_break"))
        else:
            is_paused_midway = 0 < self._remaining_seconds < self._total_seconds
            self.start_pause_btn.setText(
                i18n.tr("pomodoro.btn.resume") if is_paused_midway else i18n.tr("pomodoro.btn.start")
            )
            self.start_pause_btn.setIcon(icons.icon("play", accent if is_paused_midway else color))
            if just_finished == MODE_FOCUS:
                self.status_label.setText(i18n.tr("pomodoro.status.focus_done"))
            elif just_finished in (MODE_SHORT_BREAK, MODE_LONG_BREAK):
                self.status_label.setText(i18n.tr("pomodoro.status.break_done"))
            elif is_paused_midway:
                self.status_label.setText(i18n.tr("pomodoro.status.paused"))
            elif self._mode == MODE_FOCUS:
                self.status_label.setText(i18n.tr("pomodoro.status.ready"))
            elif self._mode == MODE_SHORT_BREAK:
                self.status_label.setText(i18n.tr("pomodoro.mode_label.short_break"))
            else:
                self.status_label.setText(i18n.tr("pomodoro.mode_label.long_break"))
        self._update_pomo_mini_bar()

    # ------------------------------------------------------------------ #
    # Lógica da Lista de Tarefas                                         #
    # ------------------------------------------------------------------ #

    def _on_store_tasks_changed(self) -> None:
        select_id, self._pending_select_id = self._pending_select_id, None
        self._rebuild_tasks_ui(select_id=select_id)
        self.tasksChanged.emit()

    def tasks(self) -> list[dict]:
        return self._task_store.tasks()

    def focus_task_input(self) -> None:
        self.set_active_tool(TOOL_TASKS)
        self.task_input.setFocus()
        self.task_input.selectAll()

    def _on_add_task_submitted(self) -> None:
        text = self.task_input.text().strip()
        if not text:
            return
        self.task_input.clear()
        self.add_task(text)

    def add_task(self, text: str, done: bool = False, date: str | QDate | None = None) -> dict | None:
        task = self._task_store.add_task(text, done=done, date=date)
        if task is not None:
            self._select_task_item(task["id"])
        return task

    def toggle_task(self, task_id: str) -> None:
        self._pending_select_id = task_id
        self._task_store.toggle_task(task_id)

    def rename_task(self, task_id: str, new_text: str) -> None:
        self._pending_select_id = task_id
        self._task_store.rename_task(task_id, new_text)

    def set_task_date(self, task_id: str, date: str | QDate | None) -> None:
        self._pending_select_id = task_id
        self._task_store.set_task_date(task_id, date)

    def delete_task(self, task_id: str) -> None:
        self._task_store.delete_task(task_id)

    def move_task(self, task_id: str, delta: int) -> None:
        self._pending_select_id = task_id
        self._task_store.move_task(task_id, delta)

    def clear_completed_tasks(self) -> None:
        self._task_store.clear_completed_tasks()

    def _select_task_item(self, task_id: str) -> None:
        for i in range(self.task_list.count()):
            item = self.task_list.item(i)
            if item.data(TASK_ID_ROLE) == task_id:
                self.task_list.setCurrentItem(item)
                return

    def _rebuild_tasks_ui(self, select_id: str | None = None) -> None:
        current_id = select_id
        if current_id is None and self.task_list.currentItem() is not None:
            current_id = self.task_list.currentItem().data(TASK_ID_ROLE)

        scroll = self.task_list.verticalScrollBar().value()
        self.task_list.clear()

        all_tasks = self._task_store.tasks()
        # Exibe pendentes primeiro e concluídas abaixo, preservando a ordem relativa
        ordered = [t for t in all_tasks if not t["done"]] + [
            t for t in all_tasks if t["done"]
        ]

        today = QDate.currentDate()
        for task in ordered:
            item = QListWidgetItem(self.task_list)
            item.setData(TASK_ID_ROLE, task["id"])
            iso_date = task.get("date")
            badge = format_short_date_badge(iso_date, today=today) if iso_date else None
            qdate = parse_iso_date(iso_date) if iso_date else None
            date_tip = format_day_heading(qdate) if qdate is not None else None
            row = TaskRowWidget(
                task_id=task["id"],
                text=task["text"],
                done=task["done"],
                palette=self._palette,
                date_badge=badge,
                date_tooltip=date_tip,
                parent=self.task_list,
            )
            row.toggled.connect(self.toggle_task)
            row.renamed.connect(self.rename_task)
            row.deleted.connect(self.delete_task)
            item.setSizeHint(QSize(0, max(30, row.sizeHint().height())))
            self.task_list.addItem(item)
            self.task_list.setItemWidget(item, row)
            if current_id and task["id"] == current_id:
                self.task_list.setCurrentItem(item)

        self.task_list.verticalScrollBar().setValue(scroll)

        total = len(all_tasks)
        done_count = sum(1 for t in all_tasks if t["done"])
        self.tasks_badge.setText(f"{done_count}/{total}")
        self.clear_done_btn.setEnabled(done_count > 0)
        self.empty_tasks_label.setVisible(total == 0)

    def _show_task_context_menu(self, pos) -> None:
        item = self.task_list.itemAt(pos)
        menu = QMenu(self)
        all_tasks = self._task_store.tasks()

        if item is not None:
            task_id = item.data(TASK_ID_ROLE)
            task = next((t for t in all_tasks if t["id"] == task_id), None)
            row = self.task_list.itemWidget(item)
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
                    edit_act = menu.addAction(
                        self._icon("pencil"), i18n.tr("calendar.ctx.edit_task")
                    )
                    edit_act.setShortcut("F2")
                    edit_act.triggered.connect(row.start_edit)

                menu.addSeparator()
                today_iso = QDate.currentDate().toString("yyyy-MM-dd")
                task_date = task.get("date")
                if task_date:
                    view_cal = menu.addAction(
                        self._icon("calendar"), i18n.tr("tasks.ctx.view_in_calendar")
                    )
                    view_cal.triggered.connect(
                        lambda _=False, d=task_date: self.openDateInCalendarRequested.emit(d)
                    )
                    if task_date != today_iso:
                        to_today = menu.addAction(
                            self._icon("calendar_plus"), i18n.tr("calendar.ctx.move_today")
                        )
                        to_today.triggered.connect(lambda: self.set_task_date(task_id, today_iso))
                    clear_date = menu.addAction(
                        self._icon("close"), i18n.tr("tasks.ctx.remove_calendar_date")
                    )
                    clear_date.triggered.connect(lambda: self.set_task_date(task_id, None))
                else:
                    sched_today = menu.addAction(
                        self._icon("calendar_plus"), i18n.tr("tasks.ctx.schedule_today")
                    )
                    sched_today.triggered.connect(lambda: self.set_task_date(task_id, today_iso))

                menu.addSeparator()
                up_act = menu.addAction(self._icon("chevron_up"), i18n.tr("tasks.ctx.move_up"))
                up_act.triggered.connect(lambda: self.move_task(task_id, -1))
                down_act = menu.addAction(
                    self._icon("chevron_down"), i18n.tr("tasks.ctx.move_down")
                )
                down_act.triggered.connect(lambda: self.move_task(task_id, +1))

                menu.addSeparator()
                del_act = menu.addAction(self._icon("trash"), i18n.tr("calendar.ctx.delete_task"))
                del_act.setShortcut("Del")
                del_act.triggered.connect(lambda: self.delete_task(task_id))

        if any(t["done"] for t in all_tasks):
            if not menu.isEmpty():
                menu.addSeparator()
            clear_act = menu.addAction(self._icon("trash"), i18n.tr("tasks.clear_done_tooltip"))
            clear_act.triggered.connect(self.clear_completed_tasks)

        if not menu.isEmpty():
            menu.exec(self.task_list.viewport().mapToGlobal(pos))

    def eventFilter(self, obj, event) -> bool:
        if (
            obj is self.pomo_title
            and event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.toggle_pomodoro_collapsed()
            return True
        if obj is self.task_list and event.type() == QEvent.Type.KeyPress:
            item = self.task_list.currentItem()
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
                    row = self.task_list.itemWidget(item)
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
        self.tab_pomodoro_btn.setIcon(icons.icon("timer", p.text, size=15))
        self.tab_tasks_btn.setIcon(icons.icon("check_square", p.text, size=15))
        self.tab_calc_btn.setIcon(icons.icon("grid", p.text, size=15))
        self.tab_connections_btn.setIcon(icons.icon("link", p.text, size=15))
        self._update_sound_button_ui()
        self.reset_cycles_btn.setIcon(icons.icon("rotate_ccw", p.muted))
        self.minus_min_btn.setIcon(icons.icon("minus", p.muted))
        self.plus_min_btn.setIcon(icons.icon("plus", p.muted))
        self.reset_btn.setIcon(icons.icon("rotate_ccw", p.muted))
        self.skip_btn.setIcon(icons.icon("skip_forward", p.muted))
        self.add_task_btn.setIcon(icons.icon("plus", p.muted))
        self.clear_done_btn.setIcon(icons.icon("trash", p.muted))
        self._update_pomodoro_ui()
        for i in range(self.task_list.count()):
            item = self.task_list.item(i)
            row = self.task_list.itemWidget(item)
            if isinstance(row, _TaskRowWidget):
                row.apply_theme(p)
        self.calculator.apply_theme(p)
        self.backlinks_panel.apply_theme(p)
