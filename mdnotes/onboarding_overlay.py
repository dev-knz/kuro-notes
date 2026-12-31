"""Overlay editorial in-window de onboarding de primeiro uso (pulável, zero QDialog).

Permite configurar opcionalmente nome de exibição, meta/prova com data-alvo e
meta diária de Pomodoros em uma única etapa compacta.
"""

from __future__ import annotations

from PySide6.QtCore import QDate, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent, QKeySequence, QMouseEvent, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import i18n, theme
from .profile_store import (
    DEFAULT_POMODORO_GOAL,
    MAX_POMODORO_GOAL,
    MIN_POMODORO_GOAL,
    ProfileData,
    clamp_pomodoro_goal,
    normalize_iso_date_str,
)
from .stats_widgets import create_editorial_straight_serif_font
from .theme import Palette

ONBOARDING_TARGET_WIDTH = 480
ONBOARDING_MARGIN = 24


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class OnboardingOverlay(QWidget):
    """Overlay modal in-window editorial de primeiro uso (pulável, com focus trap)."""

    completed = Signal(dict)
    skipped = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        theme_name: str = theme.LIGHT,
        language: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("OnboardingOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._host: QWidget | None = parent
        self._palette: Palette = theme.palette(theme_name)
        self._previous_focus: QWidget | None = None
        self._language: str = (
            i18n.normalize_language(language) if language is not None else i18n.get_language()
        )

        self._build_ui()

        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        esc.activated.connect(self.skip)

        if self._host is not None:
            self._host.installEventFilter(self)
        self.hide()

    def _build_ui(self) -> None:
        self.panel = QFrame(self)
        self.panel.setObjectName("OnboardingCard")
        self.panel.installEventFilter(self)

        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(0)

        self.eyebrow_label = QLabel(self.panel)
        self.eyebrow_label.setObjectName("OnboardingEyebrow")
        layout.addWidget(self.eyebrow_label)
        layout.addSpacing(6)

        self.title_label = QLabel(self.panel)
        self.title_label.setObjectName("OnboardingTitle")
        self.title_label.setFont(create_editorial_straight_serif_font(26))
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        layout.addSpacing(6)

        self.subtitle_label = QLabel(self.panel)
        self.subtitle_label.setObjectName("OnboardingSubtitle")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)
        layout.addSpacing(20)

        # 1. Name
        self.name_label = QLabel(self.panel)
        self.name_label.setObjectName("OnboardingFieldLabel")
        layout.addWidget(self.name_label)
        layout.addSpacing(6)

        self.name_input = QLineEdit(self.panel)
        self.name_input.setObjectName("OnboardingInput")
        self.name_input.setMaxLength(80)
        layout.addWidget(self.name_input)
        layout.addSpacing(14)

        # 2. Next goal / exam + optional date
        self.goal_label = QLabel(self.panel)
        self.goal_label.setObjectName("OnboardingFieldLabel")
        layout.addWidget(self.goal_label)
        layout.addSpacing(6)

        self.goal_input = QLineEdit(self.panel)
        self.goal_input.setObjectName("OnboardingInput")
        self.goal_input.setMaxLength(120)
        layout.addWidget(self.goal_input)
        layout.addSpacing(8)

        date_row = QHBoxLayout()
        date_row.setContentsMargins(0, 0, 0, 0)
        date_row.setSpacing(10)
        self.date_check = QCheckBox("", self.panel)
        self.date_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.date_check.toggled.connect(self._on_date_toggled)
        date_row.addWidget(self.date_check, 0, Qt.AlignmentFlag.AlignVCenter)

        self.date_edit = QDateEdit(self.panel)
        self.date_edit.setObjectName("OnboardingDateEdit")
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setDate(QDate.currentDate().addDays(30))
        self.date_edit.setEnabled(False)
        date_row.addWidget(self.date_edit, 0, Qt.AlignmentFlag.AlignVCenter)
        date_row.addStretch(1)
        layout.addLayout(date_row)
        layout.addSpacing(16)

        # 3. Daily Pomodoro target
        pomo_row = QHBoxLayout()
        pomo_row.setContentsMargins(0, 0, 0, 0)
        pomo_row.setSpacing(12)
        self.pomodoro_label = QLabel(self.panel)
        self.pomodoro_label.setObjectName("OnboardingFieldLabel")
        pomo_row.addWidget(self.pomodoro_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.pomodoro_spin = QSpinBox(self.panel)
        self.pomodoro_spin.setObjectName("OnboardingSpinBox")
        self.pomodoro_spin.setRange(MIN_POMODORO_GOAL, MAX_POMODORO_GOAL)
        self.pomodoro_spin.setValue(DEFAULT_POMODORO_GOAL)
        self.pomodoro_spin.setFixedWidth(74)
        pomo_row.addWidget(self.pomodoro_spin, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(pomo_row)
        layout.addSpacing(22)

        # Hairline divider
        divider = QFrame(self.panel)
        divider.setObjectName("TodayFooterDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addSpacing(16)

        # Footer buttons
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(10)

        self.skip_btn = QPushButton("", self.panel)
        self.skip_btn.setObjectName("OnboardingSkipBtn")
        self.skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_btn.clicked.connect(self.skip)
        footer_row.addWidget(self.skip_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        footer_row.addStretch(1)

        self.start_btn = QPushButton("", self.panel)
        self.start_btn.setObjectName("OnboardingPrimaryBtn")
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.submit)
        footer_row.addWidget(self.start_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addLayout(footer_row)

        self.retranslate_ui(self._language)
        self.apply_theme(self._palette)
        self._install_focus_trap_filters()

    @property
    def is_open(self) -> bool:
        return self.isVisible()

    def _on_date_toggled(self, checked: bool) -> None:
        self.date_edit.setEnabled(bool(checked))

    def _update_panel_dimensions(self) -> None:
        if self._host is not None:
            host_rect = self._host.rect()
            if host_rect.width() > 0 and host_rect.height() > 0:
                if self.geometry() != host_rect:
                    self.setGeometry(host_rect)
        avail_w = self.width() if self.width() > 0 else ONBOARDING_TARGET_WIDTH + 2 * ONBOARDING_MARGIN
        target_w = max(340, min(ONBOARDING_TARGET_WIDTH, avail_w - 2 * ONBOARDING_MARGIN))
        self.panel.setFixedWidth(target_w)
        self.panel.adjustSize()
        self._position_panel()

    def _position_panel(self) -> None:
        if self._host is not None:
            host_rect = self._host.rect()
            if host_rect.width() > 0 and host_rect.height() > 0 and self.geometry() != host_rect:
                self.setGeometry(host_rect)
        pw = self.panel.width()
        ph = self.panel.height()
        x = max(0, (self.width() - pw) // 2)
        y = max(0, (self.height() - ph) // 2)
        if self.panel.x() != x or self.panel.y() != y:
            self.panel.move(x, y)

    def _recenter_if_open(self) -> None:
        if self.is_open:
            self._update_panel_dimensions()

    def open_onboarding(
        self,
        profile: ProfileData | None = None,
        *,
        language: str | None = None,
    ) -> None:
        self.retranslate_ui(language)
        if profile is not None:
            self.name_input.setText(profile.display_name)
            self.goal_input.setText(profile.milestone_title)
            iso = normalize_iso_date_str(profile.milestone_date)
            if iso:
                qdate = QDate.fromString(iso, Qt.DateFormat.ISODate)
                if qdate.isValid():
                    self.date_edit.setDate(qdate)
                self.date_check.setChecked(True)
                self.date_edit.setEnabled(True)
            else:
                self.date_check.setChecked(False)
                self.date_edit.setEnabled(False)
            self.pomodoro_spin.setValue(clamp_pomodoro_goal(profile.daily_pomodoro_goal))
        else:
            self.name_input.clear()
            self.goal_input.clear()
            self.date_check.setChecked(False)
            self.date_edit.setEnabled(False)
            self.pomodoro_spin.setValue(DEFAULT_POMODORO_GOAL)

        self._previous_focus = QApplication.focusWidget()
        self._update_panel_dimensions()
        self.show()
        self.raise_()
        self._update_panel_dimensions()
        self.name_input.setFocus(Qt.FocusReason.PopupFocusReason)
        QTimer.singleShot(0, self._recenter_if_open)

    def _close_overlay(self) -> None:
        if not self.isVisible():
            return
        self.hide()
        prev = self._previous_focus
        self._previous_focus = None
        if prev is not None:
            try:
                if prev.isVisible():
                    prev.setFocus()
            except RuntimeError:
                pass

    def skip(self) -> None:
        if not self.isVisible():
            return
        self._close_overlay()
        self.skipped.emit()

    def submit(self) -> None:
        if not self.isVisible():
            return
        payload: dict[str, object] = {
            "display_name": self.name_input.text().strip(),
            "milestone_title": self.goal_input.text().strip(),
            "milestone_date": (
                self.date_edit.date().toString("yyyy-MM-dd")
                if self.date_check.isChecked()
                else ""
            ),
            "daily_pomodoro_goal": int(self.pomodoro_spin.value()),
            "onboarding_completed": True,
        }
        self._close_overlay()
        self.completed.emit(payload)

    def retranslate_ui(self, language: str | None = None) -> None:
        lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
        self._language = lang
        t = lambda key: i18n.tr(key, lang)  # noqa: E731

        self.eyebrow_label.setText(t("onboarding.eyebrow"))
        self.title_label.setText(t("onboarding.title"))
        self.subtitle_label.setText(t("onboarding.subtitle"))
        self.name_label.setText(t("onboarding.name.label"))
        self.name_input.setPlaceholderText(t("onboarding.name.placeholder"))
        self.goal_label.setText(t("onboarding.goal.label"))
        self.goal_input.setPlaceholderText(t("onboarding.goal.placeholder"))
        self.date_check.setText(t("onboarding.goal.date_toggle"))
        self.pomodoro_label.setText(t("onboarding.pomodoro.label"))
        self.skip_btn.setText(t("onboarding.skip"))
        self.start_btn.setText(t("onboarding.start"))

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        for widget in (
            self,
            self.panel,
            self.eyebrow_label,
            self.title_label,
            self.subtitle_label,
            self.name_input,
            self.goal_input,
            self.date_check,
            self.date_edit,
            self.pomodoro_spin,
            self.skip_btn,
            self.start_btn,
        ):
            _repolish(widget)

    def cleanup(self) -> None:
        if self._host is not None:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
        self.hide()

    # ------------------------------------------------------------------ #
    # Focus trap interno                                                 #
    # ------------------------------------------------------------------ #

    def _install_focus_trap_filters(self) -> None:
        for w in (
            self.name_input,
            self.goal_input,
            self.date_check,
            self.date_edit,
            self.pomodoro_spin,
            self.skip_btn,
            self.start_btn,
        ):
            w.installEventFilter(self)
            if isinstance(w, (QSpinBox, QDateEdit)):
                le = w.lineEdit()
                if le is not None:
                    le.installEventFilter(self)

    def _focusable_modal_widgets(self) -> list[QWidget]:
        candidates: list[QWidget] = [
            self.name_input,
            self.goal_input,
            self.date_check,
            self.date_edit,
            self.pomodoro_spin,
            self.skip_btn,
            self.start_btn,
        ]
        return [
            w
            for w in candidates
            if w.isEnabled()
            and not w.isHidden()
            and bool(w.focusPolicy() & Qt.FocusPolicy.TabFocus)
        ]

    def _cycle_focus(self, forward: bool) -> bool:
        widgets = self._focusable_modal_widgets()
        if not widgets:
            return False
        current = QApplication.focusWidget()
        if current not in widgets and current is not None and current.parentWidget() in widgets:
            current = current.parentWidget()
        if current not in widgets:
            current = next((w for w in widgets if w.hasFocus()), None)
        if current in widgets:
            idx = (widgets.index(current) + (1 if forward else -1)) % len(widgets)
        else:
            idx = 0 if forward else len(widgets) - 1
        reason = (
            Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason
        )
        widgets[idx].setFocus(reason)
        return True

    def focusNextPrevChild(self, next: bool) -> bool:
        if self.is_open:
            return self._cycle_focus(next)
        return super().focusNextPrevChild(next)

    # ------------------------------------------------------------------ #
    # Eventos: backdrop, redimensionamento e Esc                         #
    # ------------------------------------------------------------------ #

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 115))
        painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_panel_dimensions()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self.panel.geometry().contains(pos):
                self.skip()
                event.accept()
                return
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Escape:
            self.skip()
            event.accept()
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not bool(
            mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ):
            forward = key == Qt.Key.Key_Tab and not bool(
                mods & Qt.KeyboardModifier.ShiftModifier
            )
            if self._cycle_focus(forward):
                event.accept()
                return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._host and event.type() == QEvent.Type.Resize:
            self._update_panel_dimensions()
            if self.is_open:
                self.raise_()
        elif obj is self.panel and event.type() == QEvent.Type.Resize and self.is_open:
            self._position_panel()
        elif (
            self.is_open
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab)
            and not bool(
                event.modifiers()
                & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
            )
        ):
            forward = event.key() == Qt.Key.Key_Tab and not bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            if self._cycle_focus(forward):
                event.accept()
                return True
        return super().eventFilter(obj, event)
