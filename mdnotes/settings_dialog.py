"""Overlay modal in-window de Configurações (Ctrl+,).

Usa um `QWidget` filho sobre a `MainWindow` com backdrop escuro semitransparente
para evitar problemas de foco/empilhamento de popups em compositores Wayland (ex.: Niri).
"""

from __future__ import annotations

from PySide6.QtCore import QDate, QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, theme
from .drawing.canvas import (
    DEFAULT_PEN_CURSOR,
    PEN_CURSOR_CROSS,
    PEN_CURSOR_DOT,
    PEN_CURSOR_RING,
    PEN_CURSOR_STYLES,
)
from .drawing_model import PAPER_CREAM_GOODNOTES, PAPER_LIGHT_DEFAULT, normalize_background_color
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

SETTINGS_TAB_GENERAL = "general"
SETTINGS_TAB_PROFILE = "profile"
SETTINGS_TAB_SHORTCUTS = "shortcuts"

SETTINGS_MODAL_TARGET_WIDTH = 900
SETTINGS_MODAL_TARGET_HEIGHT = 560
SETTINGS_MODAL_RAIL_WIDTH = 200
SETTINGS_MODAL_MARGIN = 24

THEME_OPTIONS: tuple[tuple[str, str], ...] = (
    (theme.LIGHT, "settings.theme.light"),
    (theme.DARK, "settings.theme.dark"),
    (theme.BLUE, "settings.theme.blue"),
)

PEN_CURSOR_OPTIONS: tuple[tuple[str, str], ...] = (
    (PEN_CURSOR_DOT, "settings.cursor.dot"),
    (PEN_CURSOR_CROSS, "settings.cursor.cross"),
    (PEN_CURSOR_RING, "settings.cursor.ring"),
)

PAPER_COLOR_OPTIONS: tuple[tuple[str, str], ...] = (
    (PAPER_CREAM_GOODNOTES, "settings.paper.cream"),
    (PAPER_LIGHT_DEFAULT, "settings.paper.white"),
)

SHORTCUT_GROUPS: tuple[tuple[str, tuple[tuple[str, tuple[str, ...]], ...]], ...] = (
    (
        "settings.shortcuts.group.navigation",
        (
            ("settings.shortcut.quick_search", ("Ctrl+P",)),
            ("settings.shortcut.split_view", ("Ctrl+\\",)),
            ("settings.shortcut.close_tab", ("Ctrl+W",)),
            ("settings.shortcut.switch_tabs", ("Ctrl+Tab", "Ctrl+Shift+Tab")),
        ),
    ),
    (
        "settings.shortcuts.group.editing",
        (
            ("settings.shortcut.new_note", ("Ctrl+N",)),
            ("settings.shortcut.new_drawing", ("Ctrl+Shift+D",)),
            ("settings.shortcut.undo_redo", ("Ctrl+Z", "Ctrl+Shift+Z")),
            ("settings.shortcut.find", ("Ctrl+F",)),
            ("settings.shortcut.quick_card", ("Ctrl+Shift+F",)),
        ),
    ),
    (
        "settings.shortcuts.group.workspace",
        (
            ("settings.shortcut.toggle_sidebar", ("Ctrl+Shift+B",)),
            ("settings.shortcut.toggle_theme", ("Ctrl+Shift+L",)),
            ("settings.shortcut.open_settings", ("Ctrl+,",)),
        ),
    ),
)

SHORTCUT_ITEMS: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
    item for _group_key, items in SHORTCUT_GROUPS for item in items
)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _make_hairline(parent: QWidget, *, vertical: bool = False) -> QFrame:
    line = QFrame(parent)
    if vertical:
        line.setObjectName("SettingsVerticalDivider")
        line.setFixedWidth(1)
    else:
        line.setObjectName("SettingsSectionDivider")
        line.setFixedHeight(1)
    return line


class _EditorialToggleSwitch(QCheckBox):
    """Toggle switch fino em pílula com indicador circular e azul-ardósia quando ativo."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsToggleCheck")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(36, 20)
        self._palette: Palette = theme.palette(theme.LIGHT)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(36, 20)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = self._palette
        is_blue = p.name == theme.BLUE
        is_dark = theme.is_dark_theme(p)
        checked = self.isChecked()

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = rect.height() / 2.0

        if checked:
            track_color = QColor("#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#4B637A"))
            knob_color = QColor("#0F1D30" if is_blue else "#FFFFFF")
            border_color = track_color
        else:
            track_color = QColor("#2A4262" if is_blue else ("#323744" if is_dark else "#DCD7CC"))
            knob_color = QColor("#DCE6F5" if is_blue else ("#D7DCE6" if is_dark else "#FCFBF8"))
            border_color = QColor(
                "#3B587F" if is_blue else ("#3E4556" if is_dark else "#CFC9BC")
            )

        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(QBrush(track_color))
        painter.drawRoundedRect(rect, radius, radius)

        knob_d = rect.height() - 5.0
        knob_y = rect.top() + 2.5
        knob_x = (rect.right() - knob_d - 2.5) if checked else (rect.left() + 2.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(knob_color))
        painter.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))
        painter.end()


class _ThemeSwatchPreview(QWidget):
    """Miniatura vetorial de amostra visual para o card de tema (Light, Dark ou Blue)."""

    def __init__(self, theme_key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme_key = theme_key
        self.setFixedHeight(62)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        if self._theme_key == theme.BLUE:
            bg = QColor("#1E304A")
            sidebar = QColor("#2B466C")
            border = QColor("#39577F")
            line_strong = QColor("#EAF1FA")
            line_muted = QColor("#74B0EA")
            paper_card = QColor("#243B5C")
        elif self._theme_key == theme.DARK:
            bg = QColor("#1E2128")
            sidebar = QColor("#181A1F")
            border = QColor("#2E3340")
            line_strong = QColor("#E6E9EF")
            line_muted = QColor("#6C7E96")
            paper_card = QColor("#262A33")
        else:
            bg = QColor("#FAF7F1")
            sidebar = QColor("#F1EEE6")
            border = QColor("#E2DDD3")
            line_strong = QColor("#37352F")
            line_muted = QColor("#B9B4A9")
            paper_card = QColor("#FFFFFF")

        painter.setPen(QPen(border, 1.0))
        painter.setBrush(QBrush(bg))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        sidebar_w = rect.width() * 0.27
        sb_rect = QRectF(rect.left() + 1.0, rect.top() + 1.0, sidebar_w, rect.height() - 2.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(sidebar))
        painter.drawRoundedRect(sb_rect, 6.0, 6.0)
        painter.setPen(QPen(border, 0.9))
        painter.drawLine(
            QPointF(rect.left() + sidebar_w, rect.top() + 1.0),
            QPointF(rect.left() + sidebar_w, rect.bottom() - 1.0),
        )

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(line_muted))
        for idx, frac in enumerate((0.52, 0.70, 0.44)):
            y = rect.top() + 14.0 + idx * 11.0
            painter.drawRoundedRect(
                QRectF(rect.left() + 8.0, y, (sidebar_w - 16.0) * frac, 3.2),
                1.6,
                1.6,
            )

        content_left = rect.left() + sidebar_w + 10.0
        content_w = max(24.0, rect.right() - content_left - 10.0)
        page_rect = QRectF(content_left, rect.top() + 8.0, content_w, rect.height() - 16.0)
        painter.setBrush(QBrush(paper_card))
        painter.setPen(QPen(border, 0.8))
        painter.drawRoundedRect(page_rect, 5.0, 5.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(line_strong))
        painter.drawRoundedRect(
            QRectF(page_rect.left() + 8.0, page_rect.top() + 9.0, content_w * 0.46, 3.8),
            1.9,
            1.9,
        )
        painter.setBrush(QBrush(line_muted))
        painter.drawRoundedRect(
            QRectF(page_rect.left() + 8.0, page_rect.top() + 19.0, content_w * 0.72, 2.8),
            1.4,
            1.4,
        )
        painter.drawRoundedRect(
            QRectF(page_rect.left() + 8.0, page_rect.top() + 27.0, content_w * 0.56, 2.8),
            1.4,
            1.4,
        )
        painter.end()


class _ThemeOptionCard(QPushButton):
    """Card visual selecionável de tema com amostra limpa e selo circular de check."""

    def __init__(self, theme_key: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme_key = theme_key
        self._label_text = label
        self.setObjectName("SettingsThemeCard")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(102)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 8)
        layout.setSpacing(7)

        self.preview = _ThemeSwatchPreview(theme_key, self)
        layout.addWidget(self.preview)

        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        footer.setSpacing(6)

        self.name_label = QLabel(label, self)
        self.name_label.setObjectName("SettingsThemeCardTitle")
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.check_badge = QLabel(self)
        self.check_badge.setObjectName("SettingsThemeCheckBadge")
        self.check_badge.setFixedSize(16, 16)
        self.check_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.check_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.check_badge.hide()

        footer.addWidget(self.name_label)
        footer.addStretch(1)
        footer.addWidget(self.check_badge)
        layout.addLayout(footer)

        self.toggled.connect(self._sync_checked_visuals)
        self._palette: Palette = theme.palette(theme.LIGHT)
        self._refresh_icons()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self._refresh_icons()
        _repolish(self)
        _repolish(self.name_label)
        _repolish(self.check_badge)

    def _sync_checked_visuals(self, checked: bool) -> None:
        self.check_badge.setVisible(bool(checked))
        self._refresh_icons()
        _repolish(self)
        _repolish(self.name_label)

    def _refresh_icons(self) -> None:
        p = self._palette
        is_blue = p.name == theme.BLUE
        check_color = "#0F1D30" if is_blue else ("#11151C" if theme.is_dark_theme(p) else "#FFFFFF")
        self.check_badge.setPixmap(
            icons.icon("check", check_color, size=10, stroke=2.4).pixmap(QSize(10, 10))
        )


class CursorPreviewWidget(QFrame):
    """Faixa discreta de pré-visualização do cursor (Dot / Crosshair / Circle) com traço em azul-ardósia."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsCursorPreview")
        self.setFixedHeight(48)
        self._cursor_style: str = DEFAULT_PEN_CURSOR
        self._palette: Palette = theme.palette(theme.LIGHT)

    @property
    def cursor_style(self) -> str:
        return self._cursor_style

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def set_cursor_style(self, style: str) -> None:
        norm = style if style in PEN_CURSOR_STYLES else DEFAULT_PEN_CURSOR
        if norm != self._cursor_style:
            self._cursor_style = norm
            self.update()

    def preview_text(self, language: str | None = None) -> str:
        key_map = {
            PEN_CURSOR_DOT: "settings.cursor.dot",
            PEN_CURSOR_CROSS: "settings.cursor.cross",
            PEN_CURSOR_RING: "settings.cursor.ring",
        }
        cursor_key = key_map.get(self._cursor_style, "settings.cursor.cross")
        return i18n.tr(
            "settings.cursor.preview",
            language=language,
            label=i18n.tr(cursor_key, language=language),
        )

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)

        p = self._palette
        is_blue = p.name == theme.BLUE
        is_dark = theme.is_dark_theme(p)

        bg_color = QColor("#1B2D47" if is_blue else ("#1A1E26" if is_dark else "#F6F3EC"))
        stroke_color = QColor("#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#556C82"))
        cursor_ink = QColor("#EAF1FA" if is_blue else ("#E6E9EF" if is_dark else "#4B637A"))
        cursor_halo = QColor("#1B2D47" if is_blue else ("#1A1E26" if is_dark else "#FFFFFF"))
        label_color = QColor("#8CA7C9" if is_blue else ("#8B95A5" if is_dark else "#8E8A82"))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(bg_color))
        painter.drawRoundedRect(rect, 9.0, 9.0)

        # Curva suave em azul-ardósia levando até a ponta do cursor
        cy = rect.center().y() + 1.0
        start_x = rect.left() + 26.0
        end_x = max(start_x + 80.0, rect.right() - 125.0)
        span = end_x - start_x

        path = QPainterPath(QPointF(start_x, cy + 5.0))
        path.cubicTo(
            QPointF(start_x + span * 0.34, cy - 11.0),
            QPointF(start_x + span * 0.68, cy + 12.0),
            QPointF(end_x, cy - 1.0),
        )
        stroke_pen = QPen(stroke_color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(stroke_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        # Formato real do cursor na extremidade do traço
        center = QPointF(end_x, cy - 1.0)
        if self._cursor_style == PEN_CURSOR_DOT:
            painter.setBrush(QBrush(cursor_ink))
            painter.setPen(QPen(cursor_halo, 1.4))
            painter.drawEllipse(center, 3.3, 3.3)
        elif self._cursor_style == PEN_CURSOR_RING:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(cursor_halo, 2.0))
            painter.drawEllipse(center, 8.2, 8.2)
            painter.setPen(QPen(cursor_ink, 1.3))
            painter.drawEllipse(center, 7.6, 7.6)
        else:
            arm = 6.5
            painter.setPen(QPen(cursor_halo, 2.4))
            painter.drawLine(
                QPointF(center.x() - arm, center.y()), QPointF(center.x() + arm, center.y())
            )
            painter.drawLine(
                QPointF(center.x(), center.y() - arm), QPointF(center.x(), center.y() + arm)
            )
            painter.setPen(QPen(cursor_ink, 1.25))
            painter.drawLine(
                QPointF(center.x() - arm, center.y()), QPointF(center.x() + arm, center.y())
            )
            painter.drawLine(
                QPointF(center.x(), center.y() - arm), QPointF(center.x(), center.y() + arm)
            )

        painter.setPen(label_color)
        font = painter.font()
        font.setPointSizeF(8.5)
        painter.setFont(font)
        painter.drawText(
            rect.adjusted(12.0, 4.0, -12.0, -5.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
            self.preview_text(),
        )
        painter.end()


class SettingsOverlay(QWidget):
    """Modal editorial de Configurações em duas colunas embutido na janela principal."""

    themeSelected = Signal(str)
    languageSelected = Signal(str)
    penCursorSelected = Signal(str)
    defaultPaperColorSelected = Signal(str)
    minimapVisibilityToggled = Signal(bool)
    pomodoroSoundToggled = Signal(bool)
    pomodoroSoundTestRequested = Signal()
    profileChanged = Signal(dict)
    closed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        theme_name: str = theme.LIGHT,
        language: str | None = None,
        pen_cursor: str = DEFAULT_PEN_CURSOR,
        default_paper_color: str | None = PAPER_CREAM_GOODNOTES,
        minimap_visible: bool = True,
        pomodoro_sound_enabled: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._host: QWidget | None = parent
        self._palette: Palette = theme.palette(theme_name)
        self._previous_focus: QWidget | None = None
        self._active_tab: str = SETTINGS_TAB_GENERAL
        self._syncing_profile: bool = False
        self._pomodoro_focus_minutes: int = 25
        self._language: str = (
            i18n.normalize_language(language) if language is not None else i18n.get_language()
        )

        self._build_ui(
            theme_name=theme_name,
            language=self._language,
            pen_cursor=pen_cursor,
            default_paper_color=default_paper_color,
            minimap_visible=minimap_visible,
            pomodoro_sound_enabled=pomodoro_sound_enabled,
        )

        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        esc.activated.connect(self.dismiss)

        if self._host is not None:
            self._host.installEventFilter(self)
        self.hide()

    def _build_ui(
        self,
        *,
        theme_name: str,
        language: str,
        pen_cursor: str,
        default_paper_color: str | None,
        minimap_visible: bool,
        pomodoro_sound_enabled: bool,
    ) -> None:
        self.panel = QFrame(self)
        self.panel.setObjectName("SettingsCard")
        self.panel.installEventFilter(self)

        panel_layout = QHBoxLayout(self.panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        # ---- Coluna esquerda: trilho editorial (título serifado + abas empilhadas) ----
        self.rail = QFrame(self.panel)
        self.rail.setObjectName("SettingsRail")
        self.rail.setFixedWidth(SETTINGS_MODAL_RAIL_WIDTH)

        rail_layout = QVBoxLayout(self.rail)
        rail_layout.setContentsMargins(20, 22, 16, 20)
        rail_layout.setSpacing(16)

        self.title_label = QLabel(self.rail)
        self.title_label.setObjectName("SettingsModalTitle")
        self.title_label.setFont(create_editorial_straight_serif_font(24))
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        rail_layout.addWidget(self.title_label)

        nav_col = QVBoxLayout()
        nav_col.setContentsMargins(0, 0, 0, 0)
        nav_col.setSpacing(4)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self.tab_buttons: dict[str, QPushButton] = {}
        for tab_key in (SETTINGS_TAB_GENERAL, SETTINGS_TAB_PROFILE, SETTINGS_TAB_SHORTCUTS):
            btn = QPushButton("", self.rail)
            btn.setObjectName("SettingsNavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _checked=False, k=tab_key: self.set_tab(k))
            self._nav_group.addButton(btn)
            self.tab_buttons[tab_key] = btn
            nav_col.addWidget(btn)
        rail_layout.addLayout(nav_col)
        rail_layout.addStretch(1)

        panel_layout.addWidget(self.rail)

        # 1 divisor vertical hairline 1px
        self._rail_divider = _make_hairline(self.panel, vertical=True)
        panel_layout.addWidget(self._rail_divider)

        # ---- Coluna direita: botão × fixo no topo + área de conteúdo com scroll suave ----
        right_pane = QWidget(self.panel)
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(28, 12, 14, 2)
        top_bar.setSpacing(0)
        top_bar.addStretch(1)

        self.close_btn = QToolButton(right_pane)
        self.close_btn.setObjectName("SettingsCloseBtn")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setIconSize(QSize(14, 14))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.close_btn.clicked.connect(self.dismiss)
        top_bar.addWidget(self.close_btn)
        right_layout.addLayout(top_bar)

        self.pages = QStackedWidget(right_pane)
        self.pages.setObjectName("SettingsPages")
        self._general_page = self._build_general_page()
        self._shortcuts_page = self._build_shortcuts_page()
        self._profile_page = self._build_profile_page()
        self.pages.addWidget(self._general_page)
        self.pages.addWidget(self._shortcuts_page)
        self.pages.addWidget(self._profile_page)
        right_layout.addWidget(self.pages, 1)

        panel_layout.addWidget(right_pane, 1)

        self._update_panel_dimensions()
        self.set_tab(SETTINGS_TAB_GENERAL)
        self.retranslate_ui(language)
        self.sync_state(
            theme_name=theme_name,
            language=language,
            pen_cursor=pen_cursor,
            default_paper_color=default_paper_color,
            minimap_visible=minimap_visible,
            pomodoro_sound_enabled=pomodoro_sound_enabled,
        )
        self.apply_theme(self._palette)
        self._install_focus_trap_filters()

    def _build_general_page(self) -> QWidget:
        scroll = QScrollArea(self.panel)
        scroll.setObjectName("SettingsContentScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        container = QWidget(scroll)
        container.setObjectName("SettingsContentContainer")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 2, 28, 22)
        layout.setSpacing(0)

        # ---- 1. APPEARANCE ----
        self._theme_section_lbl = QLabel(container)
        self._theme_section_lbl.setObjectName("SettingsSectionLabel")
        layout.addWidget(self._theme_section_lbl)
        layout.addSpacing(10)

        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(12)
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        self.theme_buttons: dict[str, QPushButton] = {}
        for key, label_key in THEME_OPTIONS:
            card = _ThemeOptionCard(key, i18n.tr(label_key), container)
            card.clicked.connect(lambda _checked=False, k=key: self.themeSelected.emit(k))
            self._theme_group.addButton(card)
            self.theme_buttons[key] = card
            theme_row.addWidget(card, 1)
        layout.addLayout(theme_row)

        layout.addSpacing(16)
        layout.addWidget(_make_hairline(container))
        layout.addSpacing(14)

        # ---- 2. LANGUAGE ----
        self._language_section_lbl = QLabel(container)
        self._language_section_lbl.setObjectName("SettingsSectionLabel")
        layout.addWidget(self._language_section_lbl)
        layout.addSpacing(8)

        lang_row = QHBoxLayout()
        lang_row.setContentsMargins(0, 0, 0, 0)
        lang_row.setSpacing(16)
        lang_text_col = QVBoxLayout()
        lang_text_col.setContentsMargins(0, 0, 0, 0)
        lang_text_col.setSpacing(2)
        self._language_title_lbl = QLabel(container)
        self._language_title_lbl.setObjectName("SettingsRowTitle")
        self._language_desc_lbl = QLabel(container)
        self._language_desc_lbl.setObjectName("SettingsHintLabel")
        self._language_desc_lbl.setWordWrap(True)
        lang_text_col.addWidget(self._language_title_lbl)
        lang_text_col.addWidget(self._language_desc_lbl)
        lang_row.addLayout(lang_text_col, 1)

        self.language_seg_bar = QFrame(container)
        self.language_seg_bar.setObjectName("SettingsSegmentBar")
        self.language_seg_bar.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        lang_seg_layout = QHBoxLayout(self.language_seg_bar)
        lang_seg_layout.setContentsMargins(3, 3, 3, 3)
        lang_seg_layout.setSpacing(2)
        self._language_group = QButtonGroup(self)
        self._language_group.setExclusive(True)
        self.language_buttons: dict[str, QPushButton] = {}
        for lang_code, lang_label in i18n.LANGUAGE_OPTIONS:
            btn = QPushButton(lang_label, self.language_seg_bar)
            btn.setObjectName("SettingsSegmentBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, code=lang_code: self._on_language_clicked(code)
            )
            self._language_group.addButton(btn)
            self.language_buttons[lang_code] = btn
            lang_seg_layout.addWidget(btn)
        lang_row.addWidget(self.language_seg_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(lang_row)

        layout.addSpacing(14)
        layout.addWidget(_make_hairline(container))
        layout.addSpacing(14)

        # ---- 3. PEN & ERASER CURSOR ----
        self._cursor_section_lbl = QLabel(container)
        self._cursor_section_lbl.setObjectName("SettingsSectionLabel")
        layout.addWidget(self._cursor_section_lbl)
        layout.addSpacing(8)

        cursor_row = QHBoxLayout()
        cursor_row.setContentsMargins(0, 0, 0, 0)
        cursor_row.setSpacing(16)
        cursor_text_col = QVBoxLayout()
        cursor_text_col.setContentsMargins(0, 0, 0, 0)
        cursor_text_col.setSpacing(2)
        self._cursor_title_lbl = QLabel(container)
        self._cursor_title_lbl.setObjectName("SettingsRowTitle")
        self._cursor_hint_lbl = QLabel(container)
        self._cursor_hint_lbl.setObjectName("SettingsHintLabel")
        self._cursor_hint_lbl.setWordWrap(True)
        cursor_text_col.addWidget(self._cursor_title_lbl)
        cursor_text_col.addWidget(self._cursor_hint_lbl)
        cursor_row.addLayout(cursor_text_col, 1)

        self.cursor_seg_bar = QFrame(container)
        self.cursor_seg_bar.setObjectName("SettingsSegmentBar")
        self.cursor_seg_bar.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        seg_layout = QHBoxLayout(self.cursor_seg_bar)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)

        self._cursor_group = QButtonGroup(self)
        self._cursor_group.setExclusive(True)
        self.cursor_buttons: dict[str, QPushButton] = {}
        for key, label_key in PEN_CURSOR_OPTIONS:
            btn = QPushButton(i18n.tr(label_key), self.cursor_seg_bar)
            btn.setObjectName("SettingsSegmentBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_cursor_clicked(k))
            self._cursor_group.addButton(btn)
            self.cursor_buttons[key] = btn
            seg_layout.addWidget(btn)
        cursor_row.addWidget(self.cursor_seg_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(cursor_row)

        layout.addSpacing(9)
        self.cursor_preview = CursorPreviewWidget(container)
        layout.addWidget(self.cursor_preview)

        layout.addSpacing(14)
        layout.addWidget(_make_hairline(container))
        layout.addSpacing(14)

        # ---- 4. NOTEBOOK & WRITING ----
        self._notebook_section_lbl = QLabel(container)
        self._notebook_section_lbl.setObjectName("SettingsSectionLabel")
        layout.addWidget(self._notebook_section_lbl)
        layout.addSpacing(10)

        # 4a. Default paper color
        paper_row = QHBoxLayout()
        paper_row.setContentsMargins(0, 0, 0, 0)
        paper_row.setSpacing(16)
        paper_text_col = QVBoxLayout()
        paper_text_col.setContentsMargins(0, 0, 0, 0)
        paper_text_col.setSpacing(2)
        self._paper_title_lbl = QLabel(container)
        self._paper_title_lbl.setObjectName("SettingsRowTitle")
        self._paper_desc_lbl = QLabel(container)
        self._paper_desc_lbl.setObjectName("SettingsHintLabel")
        self._paper_desc_lbl.setWordWrap(True)
        paper_text_col.addWidget(self._paper_title_lbl)
        paper_text_col.addWidget(self._paper_desc_lbl)
        paper_row.addLayout(paper_text_col, 1)

        self.paper_seg_bar = QFrame(container)
        self.paper_seg_bar.setObjectName("SettingsSegmentBar")
        self.paper_seg_bar.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        paper_seg_layout = QHBoxLayout(self.paper_seg_bar)
        paper_seg_layout.setContentsMargins(3, 3, 3, 3)
        paper_seg_layout.setSpacing(2)
        self._paper_group = QButtonGroup(self)
        self._paper_group.setExclusive(True)
        self.paper_buttons: dict[str, QPushButton] = {}
        for hex_color, label_key in PAPER_COLOR_OPTIONS:
            btn = QPushButton(i18n.tr(label_key), self.paper_seg_bar)
            btn.setObjectName("SettingsSegmentBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, c=hex_color: self.defaultPaperColorSelected.emit(c)
            )
            self._paper_group.addButton(btn)
            self.paper_buttons[hex_color] = btn
            paper_seg_layout.addWidget(btn)
        paper_row.addWidget(self.paper_seg_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(paper_row)
        layout.addSpacing(12)

        # 4b. Show minimap in drawings
        minimap_row = QHBoxLayout()
        minimap_row.setContentsMargins(0, 0, 0, 0)
        minimap_row.setSpacing(16)
        minimap_text_col = QVBoxLayout()
        minimap_text_col.setContentsMargins(0, 0, 0, 0)
        minimap_text_col.setSpacing(2)
        self._minimap_title_lbl = QLabel(container)
        self._minimap_title_lbl.setObjectName("SettingsRowTitle")
        self._minimap_desc_lbl = QLabel(container)
        self._minimap_desc_lbl.setObjectName("SettingsHintLabel")
        self._minimap_desc_lbl.setWordWrap(True)
        minimap_text_col.addWidget(self._minimap_title_lbl)
        minimap_text_col.addWidget(self._minimap_desc_lbl)
        minimap_row.addLayout(minimap_text_col, 1)

        self.minimap_toggle = _EditorialToggleSwitch(container)
        self.minimap_toggle.toggled.connect(self.minimapVisibilityToggled.emit)
        minimap_row.addWidget(self.minimap_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(minimap_row)
        layout.addSpacing(12)

        # 4c. Pomodoro completion sound + ghost "Test sound" button
        pomo_sound_row = QHBoxLayout()
        pomo_sound_row.setContentsMargins(0, 0, 0, 0)
        pomo_sound_row.setSpacing(10)
        pomo_text_col = QVBoxLayout()
        pomo_text_col.setContentsMargins(0, 0, 0, 0)
        pomo_text_col.setSpacing(2)
        self._pomo_title_lbl = QLabel(container)
        self._pomo_title_lbl.setObjectName("SettingsRowTitle")
        self._pomo_desc_lbl = QLabel(container)
        self._pomo_desc_lbl.setObjectName("SettingsHintLabel")
        self._pomo_desc_lbl.setWordWrap(True)
        pomo_text_col.addWidget(self._pomo_title_lbl)
        pomo_text_col.addWidget(self._pomo_desc_lbl)
        pomo_sound_row.addLayout(pomo_text_col, 1)

        self.test_pomodoro_sound_btn = QPushButton("", container)
        self.test_pomodoro_sound_btn.setObjectName("SettingsInlineBtn")
        self.test_pomodoro_sound_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_pomodoro_sound_btn.clicked.connect(self.pomodoroSoundTestRequested.emit)
        pomo_sound_row.addWidget(self.test_pomodoro_sound_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.pomodoro_sound_toggle = _EditorialToggleSwitch(container)
        self.pomodoro_sound_toggle.toggled.connect(self.pomodoroSoundToggled.emit)
        pomo_sound_row.addWidget(self.pomodoro_sound_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(pomo_sound_row)
        layout.addStretch(1)

        scroll.setWidget(container)
        return scroll

    def _build_profile_page(self) -> QWidget:
        scroll = QScrollArea(self.panel)
        scroll.setObjectName("SettingsProfileScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        container = QWidget(scroll)
        container.setObjectName("SettingsProfileContainer")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 2, 28, 22)
        layout.setSpacing(0)

        self._profile_section_lbl = QLabel(container)
        self._profile_section_lbl.setObjectName("SettingsSectionLabel")
        layout.addWidget(self._profile_section_lbl)
        layout.addSpacing(12)

        # ---- 1. Display name ----
        self._profile_name_title_lbl = QLabel(container)
        self._profile_name_title_lbl.setObjectName("SettingsRowTitle")
        self._profile_name_desc_lbl = QLabel(container)
        self._profile_name_desc_lbl.setObjectName("SettingsHintLabel")
        self._profile_name_desc_lbl.setWordWrap(True)
        layout.addWidget(self._profile_name_title_lbl)
        layout.addSpacing(2)
        layout.addWidget(self._profile_name_desc_lbl)
        layout.addSpacing(8)

        self.display_name_input = QLineEdit(container)
        self.display_name_input.setObjectName("SettingsLineEdit")
        self.display_name_input.setMaxLength(80)
        self.display_name_input.textChanged.connect(self._emit_profile_changed)
        layout.addWidget(self.display_name_input)

        layout.addSpacing(16)
        layout.addWidget(_make_hairline(container))
        layout.addSpacing(14)

        # ---- 2. Target milestone ----
        ms_header_row = QHBoxLayout()
        ms_header_row.setContentsMargins(0, 0, 0, 0)
        ms_header_row.setSpacing(10)
        ms_text_col = QVBoxLayout()
        ms_text_col.setContentsMargins(0, 0, 0, 0)
        ms_text_col.setSpacing(2)
        self._milestone_title_lbl = QLabel(container)
        self._milestone_title_lbl.setObjectName("SettingsRowTitle")
        self._milestone_desc_lbl = QLabel(container)
        self._milestone_desc_lbl.setObjectName("SettingsHintLabel")
        self._milestone_desc_lbl.setWordWrap(True)
        ms_text_col.addWidget(self._milestone_title_lbl)
        ms_text_col.addWidget(self._milestone_desc_lbl)
        ms_header_row.addLayout(ms_text_col, 1)

        self.milestone_clear_btn = QPushButton("", container)
        self.milestone_clear_btn.setObjectName("SettingsInlineBtn")
        self.milestone_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.milestone_clear_btn.clicked.connect(self._clear_milestone)
        ms_header_row.addWidget(self.milestone_clear_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(ms_header_row)
        layout.addSpacing(8)

        self.milestone_title_input = QLineEdit(container)
        self.milestone_title_input.setObjectName("SettingsLineEdit")
        self.milestone_title_input.setMaxLength(120)
        self.milestone_title_input.textChanged.connect(self._emit_profile_changed)
        layout.addWidget(self.milestone_title_input)
        layout.addSpacing(8)

        self.milestone_detail_input = QLineEdit(container)
        self.milestone_detail_input.setObjectName("SettingsLineEdit")
        self.milestone_detail_input.setMaxLength(160)
        self.milestone_detail_input.textChanged.connect(self._emit_profile_changed)
        layout.addWidget(self.milestone_detail_input)
        layout.addSpacing(8)

        date_row = QHBoxLayout()
        date_row.setContentsMargins(0, 0, 0, 0)
        date_row.setSpacing(10)
        self.milestone_date_check = QCheckBox("", container)
        self.milestone_date_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.milestone_date_check.toggled.connect(self._on_milestone_date_toggled)
        date_row.addWidget(self.milestone_date_check, 0, Qt.AlignmentFlag.AlignVCenter)

        self.milestone_date_edit = QDateEdit(container)
        self.milestone_date_edit.setObjectName("SettingsDateEdit")
        self.milestone_date_edit.setCalendarPopup(True)
        self.milestone_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.milestone_date_edit.setDate(QDate.currentDate().addDays(30))
        self.milestone_date_edit.setEnabled(False)
        self.milestone_date_edit.dateChanged.connect(self._emit_profile_changed)
        date_row.addWidget(self.milestone_date_edit, 0, Qt.AlignmentFlag.AlignVCenter)
        date_row.addStretch(1)
        layout.addLayout(date_row)

        layout.addSpacing(16)
        layout.addWidget(_make_hairline(container))
        layout.addSpacing(14)

        # ---- 3. Daily Pomodoro goal ----
        goal_row = QHBoxLayout()
        goal_row.setContentsMargins(0, 0, 0, 0)
        goal_row.setSpacing(12)
        goal_text_col = QVBoxLayout()
        goal_text_col.setContentsMargins(0, 0, 0, 0)
        goal_text_col.setSpacing(2)
        self._pomodoro_goal_title_lbl = QLabel(container)
        self._pomodoro_goal_title_lbl.setObjectName("SettingsRowTitle")
        self._pomodoro_goal_desc_lbl = QLabel(container)
        self._pomodoro_goal_desc_lbl.setObjectName("SettingsHintLabel")
        self._pomodoro_goal_desc_lbl.setWordWrap(True)
        goal_text_col.addWidget(self._pomodoro_goal_title_lbl)
        goal_text_col.addWidget(self._pomodoro_goal_desc_lbl)
        goal_row.addLayout(goal_text_col, 1)

        self.pomodoro_goal_equiv_lbl = QLabel(container)
        self.pomodoro_goal_equiv_lbl.setObjectName("SettingsHintLabel")
        goal_row.addWidget(self.pomodoro_goal_equiv_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self.pomodoro_goal_spin = QSpinBox(container)
        self.pomodoro_goal_spin.setObjectName("SettingsSpinBox")
        self.pomodoro_goal_spin.setRange(MIN_POMODORO_GOAL, MAX_POMODORO_GOAL)
        self.pomodoro_goal_spin.setValue(DEFAULT_POMODORO_GOAL)
        self.pomodoro_goal_spin.setFixedWidth(72)
        self.pomodoro_goal_spin.valueChanged.connect(self._on_pomodoro_goal_changed)
        goal_row.addWidget(self.pomodoro_goal_spin, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(goal_row)

        layout.addSpacing(16)
        layout.addWidget(_make_hairline(container))
        layout.addSpacing(14)

        # ---- 4. Start on Today ----
        start_row = QHBoxLayout()
        start_row.setContentsMargins(0, 0, 0, 0)
        start_row.setSpacing(16)
        start_text_col = QVBoxLayout()
        start_text_col.setContentsMargins(0, 0, 0, 0)
        start_text_col.setSpacing(2)
        self._start_today_title_lbl = QLabel(container)
        self._start_today_title_lbl.setObjectName("SettingsRowTitle")
        self._start_today_desc_lbl = QLabel(container)
        self._start_today_desc_lbl.setObjectName("SettingsHintLabel")
        self._start_today_desc_lbl.setWordWrap(True)
        start_text_col.addWidget(self._start_today_title_lbl)
        start_text_col.addWidget(self._start_today_desc_lbl)
        start_row.addLayout(start_text_col, 1)

        self.start_on_today_toggle = _EditorialToggleSwitch(container)
        self.start_on_today_toggle.toggled.connect(self._emit_profile_changed)
        start_row.addWidget(self.start_on_today_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(start_row)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def current_profile_dict(self) -> dict[str, object]:
        iso_date = (
            self.milestone_date_edit.date().toString("yyyy-MM-dd")
            if self.milestone_date_check.isChecked()
            else ""
        )
        return {
            "display_name": self.display_name_input.text().strip(),
            "milestone_title": self.milestone_title_input.text().strip(),
            "milestone_detail": self.milestone_detail_input.text().strip(),
            "milestone_date": iso_date,
            "daily_pomodoro_goal": int(self.pomodoro_goal_spin.value()),
            "start_on_today": bool(self.start_on_today_toggle.isChecked()),
        }

    def _update_pomodoro_goal_equiv_label(self) -> None:
        cycles = int(self.pomodoro_goal_spin.value())
        focus_min = max(1, int(self._pomodoro_focus_minutes))
        self.pomodoro_goal_equiv_lbl.setText(
            i18n.tr(
                "settings.profile.pomodoro_goal.equiv",
                self._language,
                minutes=cycles * focus_min,
                focus_min=focus_min,
            )
        )

    def _on_pomodoro_goal_changed(self, _value: int) -> None:
        self._update_pomodoro_goal_equiv_label()
        self._emit_profile_changed()

    def _on_milestone_date_toggled(self, checked: bool) -> None:
        self.milestone_date_edit.setEnabled(bool(checked))
        self._emit_profile_changed()

    def _clear_milestone(self) -> None:
        self._syncing_profile = True
        try:
            self.milestone_title_input.clear()
            self.milestone_detail_input.clear()
            self.milestone_date_check.setChecked(False)
            self.milestone_date_edit.setEnabled(False)
        finally:
            self._syncing_profile = False
        self._emit_profile_changed()

    def _emit_profile_changed(self, *_args) -> None:
        if self._syncing_profile:
            return
        self.profileChanged.emit(self.current_profile_dict())

    def _build_shortcuts_page(self) -> QWidget:
        scroll = QScrollArea(self.panel)
        scroll.setObjectName("SettingsShortcutsScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        container = QWidget(scroll)
        container.setObjectName("SettingsShortcutsContainer")
        rows_layout = QVBoxLayout(container)
        rows_layout.setContentsMargins(28, 2, 28, 22)
        rows_layout.setSpacing(0)

        self._shortcut_group_labels: list[tuple[str, QLabel]] = []
        self._shortcut_desc_labels: list[tuple[str, QLabel]] = []

        for group_idx, (group_key, items) in enumerate(SHORTCUT_GROUPS):
            if group_idx > 0:
                rows_layout.addSpacing(18)

            group_lbl = QLabel(i18n.tr(group_key), container)
            group_lbl.setObjectName("SettingsShortcutGroupLabel")
            self._shortcut_group_labels.append((group_key, group_lbl))
            rows_layout.addWidget(group_lbl)
            rows_layout.addSpacing(6)

            for item_idx, (desc_key, keys) in enumerate(items):
                if item_idx > 0:
                    rows_layout.addWidget(_make_hairline(container))

                row_frame = QFrame(container)
                row_frame.setObjectName("SettingsShortcutRow")
                row_layout = QHBoxLayout(row_frame)
                row_layout.setContentsMargins(0, 9, 0, 9)
                row_layout.setSpacing(8)

                desc_lbl = QLabel(i18n.tr(desc_key), row_frame)
                desc_lbl.setObjectName("SettingsShortcutDesc")
                self._shortcut_desc_labels.append((desc_key, desc_lbl))
                row_layout.addWidget(desc_lbl, 1)

                for idx, key_combo in enumerate(keys):
                    if idx > 0:
                        sep = QLabel("/", row_frame)
                        sep.setObjectName("SettingsHintLabel")
                        row_layout.addWidget(sep)
                    kbd = QLabel(key_combo, row_frame)
                    kbd.setObjectName("ShortcutKbd")
                    row_layout.addWidget(kbd)

                rows_layout.addWidget(row_frame)

        rows_layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    # ------------------------------------------------------------------ #
    # Dimensionamento e centralização real                               #
    # ------------------------------------------------------------------ #

    def _update_panel_dimensions(self) -> None:
        if self._host is not None:
            host_rect = self._host.rect()
            if host_rect.width() > 0 and host_rect.height() > 0:
                if self.geometry() != host_rect:
                    self.setGeometry(host_rect)
        avail_w = self.width() if self.width() > 0 else SETTINGS_MODAL_TARGET_WIDTH + 2 * SETTINGS_MODAL_MARGIN
        avail_h = self.height() if self.height() > 0 else SETTINGS_MODAL_TARGET_HEIGHT + 2 * SETTINGS_MODAL_MARGIN
        target_w = max(520, min(SETTINGS_MODAL_TARGET_WIDTH, avail_w - 2 * SETTINGS_MODAL_MARGIN))
        target_h = max(360, min(SETTINGS_MODAL_TARGET_HEIGHT, avail_h - 2 * SETTINGS_MODAL_MARGIN))
        if self.panel.width() != target_w or self.panel.height() != target_h:
            self.panel.setFixedSize(target_w, target_h)
        self._position_panel()

    def _position_panel(self) -> None:
        """Centraliza o painel horizontal e verticalmente na área total visível do overlay."""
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
        if not self.is_open:
            return
        self._update_panel_dimensions()

    # ------------------------------------------------------------------ #
    # API pública                                                        #
    # ------------------------------------------------------------------ #

    @property
    def is_open(self) -> bool:
        return self.isVisible()

    @property
    def active_tab(self) -> str:
        return self._active_tab

    def set_tab(self, tab_key: str) -> None:
        if tab_key == SETTINGS_TAB_SHORTCUTS:
            target = SETTINGS_TAB_SHORTCUTS
            page = self._shortcuts_page
        elif tab_key == SETTINGS_TAB_PROFILE:
            target = SETTINGS_TAB_PROFILE
            page = self._profile_page
        else:
            target = SETTINGS_TAB_GENERAL
            page = self._general_page
        self._active_tab = target
        for key, btn in self.tab_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key == target)
            btn.blockSignals(False)
        self.pages.setCurrentWidget(page)

    def _on_cursor_clicked(self, key: str) -> None:
        self.cursor_preview.set_cursor_style(key)
        self.penCursorSelected.emit(key)

    def _on_language_clicked(self, lang_code: str) -> None:
        norm = i18n.normalize_language(lang_code)
        self._language = norm
        i18n.set_language(norm)
        self.retranslate_ui(norm)
        self.languageSelected.emit(norm)

    def retranslate_ui(self, language: str | None = None) -> None:
        lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
        self._language = lang
        t = lambda key: i18n.tr(key, lang)  # noqa: E731

        self.title_label.setText(t("settings.title"))
        self.close_btn.setToolTip(t("settings.close_tooltip"))
        self.tab_buttons[SETTINGS_TAB_GENERAL].setText(t("settings.tab.general"))
        self.tab_buttons[SETTINGS_TAB_PROFILE].setText(t("settings.tab.profile"))
        self.tab_buttons[SETTINGS_TAB_SHORTCUTS].setText(t("settings.tab.shortcuts"))

        self._theme_section_lbl.setText(t("settings.section.appearance"))
        for key, label_key in THEME_OPTIONS:
            btn = self.theme_buttons[key]
            if isinstance(btn, _ThemeOptionCard):
                btn.name_label.setText(t(label_key))

        self._language_section_lbl.setText(t("settings.section.language"))
        self._language_title_lbl.setText(t("settings.language.title"))
        self._language_desc_lbl.setText(t("settings.language.desc"))

        self._cursor_section_lbl.setText(t("settings.section.cursor"))
        self._cursor_title_lbl.setText(t("settings.cursor.title"))
        for key, label_key in PEN_CURSOR_OPTIONS:
            self.cursor_buttons[key].setText(t(label_key))
        self._cursor_hint_lbl.setText(t("settings.cursor.hint"))
        self.cursor_preview.update()

        self._notebook_section_lbl.setText(t("settings.section.notebook"))
        self._paper_title_lbl.setText(t("settings.paper.title"))
        self._paper_desc_lbl.setText(t("settings.paper.desc"))
        for hex_color, label_key in PAPER_COLOR_OPTIONS:
            self.paper_buttons[hex_color].setText(t(label_key))

        self._minimap_title_lbl.setText(t("settings.minimap.title"))
        self._minimap_desc_lbl.setText(t("settings.minimap.desc"))
        self._pomo_title_lbl.setText(t("settings.pomodoro_sound.title"))
        self._pomo_desc_lbl.setText(t("settings.pomodoro_sound.desc"))
        self.test_pomodoro_sound_btn.setText(t("settings.pomodoro_sound.test"))

        # Profile & Goals tab
        self._profile_section_lbl.setText(t("settings.section.profile_goals"))
        self._profile_name_title_lbl.setText(t("settings.profile.name.title"))
        self._profile_name_desc_lbl.setText(t("settings.profile.name.desc"))
        self.display_name_input.setPlaceholderText(t("settings.profile.name.placeholder"))
        self._milestone_title_lbl.setText(t("settings.profile.milestone.title"))
        self._milestone_desc_lbl.setText(t("settings.profile.milestone.desc"))
        self.milestone_title_input.setPlaceholderText(
            t("settings.profile.milestone.title_placeholder")
        )
        self.milestone_detail_input.setPlaceholderText(
            t("settings.profile.milestone.detail_placeholder")
        )
        self.milestone_date_check.setText(t("settings.profile.milestone.date_toggle"))
        self.milestone_clear_btn.setText(t("settings.profile.milestone.clear"))
        self._pomodoro_goal_title_lbl.setText(t("settings.profile.pomodoro_goal.title"))
        self._pomodoro_goal_desc_lbl.setText(t("settings.profile.pomodoro_goal.desc"))
        self._update_pomodoro_goal_equiv_label()
        self._start_today_title_lbl.setText(t("settings.profile.start_on_today.title"))
        self._start_today_desc_lbl.setText(t("settings.profile.start_on_today.desc"))

        for group_key, lbl in self._shortcut_group_labels:
            lbl.setText(t(group_key))

        for desc_key, lbl in self._shortcut_desc_labels:
            lbl.setText(t(desc_key))

        for w in (
            *self.language_buttons.values(),
            *self.cursor_buttons.values(),
            *self.paper_buttons.values(),
            self.language_seg_bar,
            self.cursor_seg_bar,
            self.paper_seg_bar,
            self.test_pomodoro_sound_btn,
            self.milestone_clear_btn,
        ):
            w.updateGeometry()
            w.adjustSize()
        if self._general_page.layout() is not None:
            self._general_page.layout().activate()

    def sync_profile(
        self,
        profile: ProfileData | dict[str, object] | None,
        *,
        pomodoro_focus_minutes: int | None = None,
    ) -> None:
        if pomodoro_focus_minutes is not None:
            self._pomodoro_focus_minutes = max(1, int(pomodoro_focus_minutes))
        if profile is None:
            self._update_pomodoro_goal_equiv_label()
            return
        if isinstance(profile, dict):
            display_name = str(profile.get("display_name") or "").strip()
            ms_title = str(profile.get("milestone_title") or "").strip()
            ms_detail = str(profile.get("milestone_detail") or "").strip()
            ms_date = normalize_iso_date_str(profile.get("milestone_date"))
            pomo_goal = clamp_pomodoro_goal(
                profile.get("daily_pomodoro_goal", DEFAULT_POMODORO_GOAL)
            )
            start_on_today = bool(profile.get("start_on_today", False))
        else:
            display_name = profile.display_name
            ms_title = profile.milestone_title
            ms_detail = profile.milestone_detail
            ms_date = normalize_iso_date_str(profile.milestone_date)
            pomo_goal = clamp_pomodoro_goal(profile.daily_pomodoro_goal)
            start_on_today = bool(profile.start_on_today)

        self._syncing_profile = True
        try:
            self.display_name_input.setText(display_name)
            self.milestone_title_input.setText(ms_title)
            self.milestone_detail_input.setText(ms_detail)
            if ms_date:
                qdate = QDate.fromString(ms_date, Qt.DateFormat.ISODate)
                if qdate.isValid():
                    self.milestone_date_edit.setDate(qdate)
                self.milestone_date_check.setChecked(True)
                self.milestone_date_edit.setEnabled(True)
            else:
                self.milestone_date_check.setChecked(False)
                self.milestone_date_edit.setEnabled(False)
            self.pomodoro_goal_spin.setValue(pomo_goal)
            self.start_on_today_toggle.setChecked(start_on_today)
        finally:
            self._syncing_profile = False
        self._update_pomodoro_goal_equiv_label()

    def sync_state(
        self,
        *,
        theme_name: str,
        pen_cursor: str,
        language: str | None = None,
        default_paper_color: str | None = PAPER_CREAM_GOODNOTES,
        minimap_visible: bool = True,
        pomodoro_sound_enabled: bool = True,
        profile: ProfileData | dict[str, object] | None = None,
        pomodoro_focus_minutes: int | None = None,
    ) -> None:
        current_theme = theme_name if theme_name in theme.PALETTES else theme.LIGHT
        for key, btn in self.theme_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key == current_theme)
            btn.blockSignals(False)
            if isinstance(btn, _ThemeOptionCard):
                btn._sync_checked_visuals(key == current_theme)

        current_lang = (
            i18n.normalize_language(language) if language is not None else i18n.get_language()
        )
        self._language = current_lang
        for code, btn in self.language_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(code == current_lang)
            btn.blockSignals(False)

        current_cursor = pen_cursor if pen_cursor in PEN_CURSOR_STYLES else DEFAULT_PEN_CURSOR
        for key, btn in self.cursor_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key == current_cursor)
            btn.blockSignals(False)
        self.cursor_preview.set_cursor_style(current_cursor)

        norm_paper = normalize_background_color(default_paper_color)
        selected_paper = (
            PAPER_LIGHT_DEFAULT if norm_paper == PAPER_LIGHT_DEFAULT else PAPER_CREAM_GOODNOTES
        )
        for hex_color, btn in self.paper_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(hex_color == selected_paper)
            btn.blockSignals(False)

        self.minimap_toggle.blockSignals(True)
        self.minimap_toggle.setChecked(bool(minimap_visible))
        self.minimap_toggle.blockSignals(False)

        self.pomodoro_sound_toggle.blockSignals(True)
        self.pomodoro_sound_toggle.setChecked(bool(pomodoro_sound_enabled))
        self.pomodoro_sound_toggle.blockSignals(False)

        self.sync_profile(profile, pomodoro_focus_minutes=pomodoro_focus_minutes)

    def open_settings(
        self,
        *,
        theme_name: str,
        pen_cursor: str,
        language: str | None = None,
        default_paper_color: str | None = PAPER_CREAM_GOODNOTES,
        minimap_visible: bool = True,
        pomodoro_sound_enabled: bool = True,
        profile: ProfileData | dict[str, object] | None = None,
        pomodoro_focus_minutes: int | None = None,
        tab: str | None = None,
    ) -> None:
        if tab is not None:
            self.set_tab(tab)
        self.retranslate_ui(language)
        self.sync_state(
            theme_name=theme_name,
            language=language,
            pen_cursor=pen_cursor,
            default_paper_color=default_paper_color,
            minimap_visible=minimap_visible,
            pomodoro_sound_enabled=pomodoro_sound_enabled,
            profile=profile,
            pomodoro_focus_minutes=pomodoro_focus_minutes,
        )
        self._previous_focus = QApplication.focusWidget()
        self._update_panel_dimensions()
        self.show()
        self.raise_()
        self._update_panel_dimensions()
        self.tab_buttons[self._active_tab].setFocus(Qt.FocusReason.PopupFocusReason)
        QTimer.singleShot(0, self._recenter_if_open)

    def dismiss(self) -> None:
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
        self.closed.emit()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.close_btn.setIcon(icons.icon("close", p.muted, size=14))
        self.cursor_preview.apply_theme(p)
        self.minimap_toggle.apply_theme(p)
        self.pomodoro_sound_toggle.apply_theme(p)
        self.start_on_today_toggle.apply_theme(p)
        for btn in self.theme_buttons.values():
            if isinstance(btn, _ThemeOptionCard):
                btn.apply_theme(p)
        for widget in (
            self,
            self.panel,
            self.rail,
            self._rail_divider,
            self.title_label,
            self.close_btn,
            self.cursor_preview,
            self.language_seg_bar,
            self.cursor_seg_bar,
            self.paper_seg_bar,
            *self.tab_buttons.values(),
            *self.language_buttons.values(),
            *self.cursor_buttons.values(),
            *self.paper_buttons.values(),
            self.minimap_toggle,
            self.test_pomodoro_sound_btn,
            self.pomodoro_sound_toggle,
            self.display_name_input,
            self.milestone_title_input,
            self.milestone_detail_input,
            self.milestone_date_check,
            self.milestone_date_edit,
            self.milestone_clear_btn,
            self.pomodoro_goal_spin,
            self.start_on_today_toggle,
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
        all_controls: list[QWidget] = [
            *self.tab_buttons.values(),
            *self.theme_buttons.values(),
            *self.language_buttons.values(),
            *self.cursor_buttons.values(),
            *self.paper_buttons.values(),
            self.minimap_toggle,
            self.test_pomodoro_sound_btn,
            self.pomodoro_sound_toggle,
            self.display_name_input,
            self.milestone_clear_btn,
            self.milestone_title_input,
            self.milestone_detail_input,
            self.milestone_date_check,
            self.milestone_date_edit,
            self.pomodoro_goal_spin,
            self.start_on_today_toggle,
            self.close_btn,
        ]
        for w in all_controls:
            w.installEventFilter(self)
            if isinstance(w, (QSpinBox, QDateEdit)):
                le = w.lineEdit()
                if le is not None:
                    le.installEventFilter(self)

    @staticmethod
    def _active_group_button(buttons: dict[str, QPushButton]) -> QPushButton | None:
        for btn in buttons.values():
            if btn.isChecked() and btn.isEnabled() and not btn.isHidden():
                return btn
        for btn in buttons.values():
            if btn.isEnabled() and not btn.isHidden():
                return btn
        return None

    def _focusable_modal_widgets(self) -> list[QWidget]:
        """Retorna os controles focáveis visíveis do modal em ordem de tabulação."""
        candidates: list[QWidget] = []
        nav_btn = self._active_group_button(self.tab_buttons)
        if nav_btn is not None:
            candidates.append(nav_btn)
        if self._active_tab == SETTINGS_TAB_GENERAL:
            for group_map in (
                self.theme_buttons,
                self.language_buttons,
                self.cursor_buttons,
                self.paper_buttons,
            ):
                active = self._active_group_button(group_map)
                if active is not None:
                    candidates.append(active)
            candidates.extend(
                [
                    self.minimap_toggle,
                    self.test_pomodoro_sound_btn,
                    self.pomodoro_sound_toggle,
                ]
            )
        elif self._active_tab == SETTINGS_TAB_PROFILE:
            candidates.extend(
                [
                    self.display_name_input,
                    self.milestone_clear_btn,
                    self.milestone_title_input,
                    self.milestone_detail_input,
                    self.milestone_date_check,
                    self.milestone_date_edit,
                    self.pomodoro_goal_spin,
                    self.start_on_today_toggle,
                ]
            )
        candidates.append(self.close_btn)
        return [
            w
            for w in candidates
            if w.isEnabled()
            and not w.isHidden()
            and bool(w.focusPolicy() & Qt.FocusPolicy.TabFocus)
        ]

    def _cycle_focus(self, forward: bool) -> bool:
        """Mantém o foco circulando exclusivamente dentro do modal."""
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
                self.dismiss()
                event.accept()
                return
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Escape:
            self.dismiss()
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


SettingsDialog = SettingsOverlay
