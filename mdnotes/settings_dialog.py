"""Overlay modal in-window de Configurações (Ctrl+,).

Usa um `QWidget` filho sobre a `MainWindow` com backdrop escuro semitransparente
para evitar problemas de foco/empilhamento de popups em compositores Wayland (ex.: Niri).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeyEvent, QKeySequence, QMouseEvent, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons, theme
from .drawing.canvas import (
    DEFAULT_PEN_CURSOR,
    ERASER_DOT_COLOR,
    PEN_CURSOR_CROSS,
    PEN_CURSOR_DOT,
    PEN_CURSOR_RING,
    PEN_CURSOR_STYLES,
)
from .drawing_model import PAPER_CREAM_GOODNOTES, PAPER_LIGHT_DEFAULT, normalize_background_color
from .theme import Palette

SETTINGS_TAB_GENERAL = "general"
SETTINGS_TAB_SHORTCUTS = "shortcuts"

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

SHORTCUT_ITEMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("settings.shortcut.quick_search", ("Ctrl+P",)),
    ("settings.shortcut.split_view", ("Ctrl+\\",)),
    ("settings.shortcut.close_tab", ("Ctrl+W",)),
    ("settings.shortcut.switch_tabs", ("Ctrl+Tab", "Ctrl+Shift+Tab")),
    ("settings.shortcut.new_note", ("Ctrl+N",)),
    ("settings.shortcut.new_drawing", ("Ctrl+Shift+D",)),
    ("settings.shortcut.undo_redo", ("Ctrl+Z", "Ctrl+Shift+Z")),
    ("settings.shortcut.find", ("Ctrl+F",)),
    ("settings.shortcut.quick_card", ("Ctrl+Shift+F",)),
    ("settings.shortcut.toggle_sidebar", ("Ctrl+Shift+B",)),
    ("settings.shortcut.toggle_theme", ("Ctrl+Shift+L",)),
    ("settings.shortcut.open_settings", ("Ctrl+,",)),
)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class _ThemeSwatchPreview(QWidget):
    """Miniatura vetorial de amostra visual para o card de tema (papel creme ou ardósia)."""

    def __init__(self, theme_key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme_key = theme_key
        self.setFixedHeight(52)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        if self._theme_key == theme.BLUE:
            bg = QColor("#1E2B38")
            sidebar = QColor("#2C3E50")
            border = QColor("#394F65")
            line_strong = QColor("#E6EEF5")
            line_muted = QColor("#6BA3D6")
            paper_card = QColor("#243444")
        elif self._theme_key == theme.DARK:
            bg = QColor("#1E2128")
            sidebar = QColor("#181A1F")
            border = QColor("#2E3340")
            line_strong = QColor("#E6E9EF")
            line_muted = QColor("#6C7E96")
            paper_card = QColor("#262A33")
        else:
            bg = QColor("#FAF6EE")
            sidebar = QColor("#F1EFE9")
            border = QColor("#DCD9D0")
            line_strong = QColor("#37352F")
            line_muted = QColor("#B6B2A8")
            paper_card = QColor("#FFFFFF")

        # Fundo principal da miniatura
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(QBrush(bg))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        # Mini barra lateral esquerda
        sidebar_w = rect.width() * 0.28
        sb_rect = QRectF(rect.left() + 1.0, rect.top() + 1.0, sidebar_w, rect.height() - 2.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(sidebar))
        painter.drawRoundedRect(sb_rect, 6.0, 6.0)
        painter.setPen(QPen(border, 1.0))
        painter.drawLine(
            QPointF(rect.left() + sidebar_w, rect.top() + 1.0),
            QPointF(rect.left() + sidebar_w, rect.bottom() - 1.0),
        )

        # Itens simulados na barra lateral
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(line_muted))
        for idx, frac in enumerate((0.55, 0.72, 0.45)):
            y = rect.top() + 11.0 + idx * 10.0
            painter.drawRoundedRect(
                QRectF(rect.left() + 7.0, y, (sidebar_w - 14.0) * frac, 3.2),
                1.6,
                1.6,
            )

        # Área de folha/documento à direita
        content_left = rect.left() + sidebar_w + 9.0
        content_w = max(20.0, rect.right() - content_left - 9.0)
        page_rect = QRectF(content_left, rect.top() + 7.0, content_w, rect.height() - 14.0)
        painter.setBrush(QBrush(paper_card))
        painter.setPen(QPen(border, 0.8))
        painter.drawRoundedRect(page_rect, 4.0, 4.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(line_strong))
        painter.drawRoundedRect(
            QRectF(page_rect.left() + 7.0, page_rect.top() + 7.0, content_w * 0.48, 3.8),
            1.9,
            1.9,
        )
        painter.setBrush(QBrush(line_muted))
        painter.drawRoundedRect(
            QRectF(page_rect.left() + 7.0, page_rect.top() + 16.0, content_w * 0.72, 2.8),
            1.4,
            1.4,
        )
        painter.drawRoundedRect(
            QRectF(page_rect.left() + 7.0, page_rect.top() + 23.0, content_w * 0.56, 2.8),
            1.4,
            1.4,
        )
        painter.end()


class _ThemeOptionCard(QPushButton):
    """Card visual selecionável de tema com amostra, ícone sol/lua e badge de seleção."""

    def __init__(self, theme_key: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme_key = theme_key
        self._label_text = label
        self.setObjectName("SettingsThemeCard")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 8)
        layout.setSpacing(7)

        self.preview = _ThemeSwatchPreview(theme_key, self)
        layout.addWidget(self.preview)

        footer = QHBoxLayout()
        footer.setContentsMargins(2, 0, 2, 0)
        footer.setSpacing(6)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(14, 14)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.name_label = QLabel(label, self)
        self.name_label.setObjectName("SettingsThemeCardTitle")
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.check_badge = QLabel(self)
        self.check_badge.setObjectName("SettingsThemeCheckBadge")
        self.check_badge.setFixedSize(16, 16)
        self.check_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.check_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.check_badge.hide()

        footer.addWidget(self.icon_label)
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
        icon_name = "moon" if theme.is_dark_theme(self.theme_key) else "sun"
        icon_color = p.text_strong if self.isChecked() else p.muted
        self.icon_label.setPixmap(icons.icon(icon_name, icon_color, size=13).pixmap(QSize(13, 13)))
        check_color = "#FFFFFF" if p.name == theme.LIGHT else p.text_strong
        self.check_badge.setPixmap(icons.icon("check", check_color, size=10, stroke=2.4).pixmap(QSize(10, 10)))


class CursorPreviewWidget(QFrame):
    """Pré-visualização ao vivo do formato do cursor (Ponto / Cruz / Círculo) sobre papel creme."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsCursorPreview")
        self.setFixedHeight(58)
        self._cursor_style: str = DEFAULT_PEN_CURSOR

    @property
    def cursor_style(self) -> str:
        return self._cursor_style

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
        return i18n.tr("settings.cursor.preview", language=language, label=i18n.tr(cursor_key, language=language))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)

        # Fundo creme do papel com linhas sutis de caderno
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(PAPER_CREAM_GOODNOTES)))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        grid_pen = QPen(QColor("#E7E2D6"), 0.8)
        painter.setPen(grid_pen)
        step = 14.0
        y = rect.top() + step
        while y < rect.bottom() - 2.0:
            painter.drawLine(QPointF(rect.left() + 8.0, y), QPointF(rect.right() - 8.0, y))
            y += step

        # Traço ilustrativo suave levando até o cursor
        cx = rect.center().x()
        cy = rect.center().y()
        stroke_pen = QPen(QColor("#2563EB"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(stroke_pen)
        painter.drawLine(QPointF(cx - 56.0, cy + 7.0), QPointF(cx - 24.0, cy - 3.0))
        painter.drawLine(QPointF(cx - 24.0, cy - 3.0), QPointF(cx - 4.0, cy + 1.0))

        # Desenha o formato real do cursor no centro
        center = QPointF(cx + 2.0, cy)
        if self._cursor_style == PEN_CURSOR_DOT:
            painter.setBrush(QBrush(QColor(ERASER_DOT_COLOR)))
            painter.setPen(QPen(QColor(255, 255, 255, 230), 1.4))
            painter.drawEllipse(center, 3.0, 3.0)
        elif self._cursor_style == PEN_CURSOR_RING:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 230), 1.5))
            painter.drawEllipse(center, 9.2, 9.2)
            painter.setPen(QPen(QColor(20, 20, 20, 230), 1.3))
            painter.drawEllipse(center, 8.2, 8.2)
        else:
            # Cruz de precisão
            arm = 7.0
            painter.setPen(QPen(QColor(255, 255, 255, 220), 2.6))
            painter.drawLine(QPointF(center.x() - arm, center.y()), QPointF(center.x() + arm, center.y()))
            painter.drawLine(QPointF(center.x(), center.y() - arm), QPointF(center.x(), center.y() + arm))
            painter.setPen(QPen(QColor("#1F2328"), 1.2))
            painter.drawLine(QPointF(center.x() - arm, center.y()), QPointF(center.x() + arm, center.y()))
            painter.drawLine(QPointF(center.x(), center.y() - arm), QPointF(center.x(), center.y() + arm))

        # Rótulo discreto no canto direito da amostra
        painter.setPen(QColor("#85837C"))
        font = painter.font()
        font.setPointSizeF(8.5)
        painter.setFont(font)
        painter.drawText(
            rect.adjusted(10.0, 4.0, -10.0, -4.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
            self.preview_text(),
        )
        painter.end()


class SettingsOverlay(QWidget):
    """Card modal de Configurações embutido na janela principal."""

    themeSelected = Signal(str)
    languageSelected = Signal(str)
    penCursorSelected = Signal(str)
    defaultPaperColorSelected = Signal(str)
    minimapVisibilityToggled = Signal(bool)
    pomodoroSoundToggled = Signal(bool)
    pomodoroSoundTestRequested = Signal()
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
        self._palette: Palette | None = None
        self._previous_focus: QWidget | None = None
        self._active_tab: str = SETTINGS_TAB_GENERAL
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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)

        self.panel = QFrame(self)
        self.panel.setObjectName("SettingsCard")
        self.panel.setFixedWidth(480)

        card_layout = QVBoxLayout(self.panel)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Cabeçalho limpo com título, subtítulo e botão fechar circular
        header_wrap = QWidget(self.panel)
        header_layout = QHBoxLayout(header_wrap)
        header_layout.setContentsMargins(22, 18, 18, 14)
        header_layout.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.title_label = QLabel(header_wrap)
        self.title_label.setObjectName("SettingsModalTitle")
        self.subtitle_label = QLabel(header_wrap)
        self.subtitle_label.setObjectName("SettingsModalSubtitle")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)
        header_layout.addLayout(title_col, 1)

        self.close_btn = QToolButton(header_wrap)
        self.close_btn.setObjectName("SettingsCloseBtn")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setIconSize(QSize(14, 14))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.dismiss)
        header_layout.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        card_layout.addWidget(header_wrap)

        divider = QFrame(self.panel)
        divider.setObjectName("SettingsDivider")
        divider.setFixedHeight(1)
        card_layout.addWidget(divider)

        # Corpo com navegação segmentada (General | Shortcuts) + páginas
        body = QWidget(self.panel)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(22, 14, 22, 20)
        body_layout.setSpacing(16)

        nav_bar = QFrame(body)
        nav_bar.setObjectName("SettingsNavBar")
        nav_layout = QHBoxLayout(nav_bar)
        nav_layout.setContentsMargins(3, 3, 3, 3)
        nav_layout.setSpacing(3)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self.tab_buttons: dict[str, QPushButton] = {}
        for tab_key in (SETTINGS_TAB_GENERAL, SETTINGS_TAB_SHORTCUTS):
            btn = QPushButton("", nav_bar)
            btn.setObjectName("SettingsNavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=tab_key: self.set_tab(k))
            self._nav_group.addButton(btn)
            self.tab_buttons[tab_key] = btn
            nav_layout.addWidget(btn, 1)
        body_layout.addWidget(nav_bar)

        self.pages = QStackedWidget(body)
        self.pages.setObjectName("SettingsPages")
        self._general_page = self._build_general_page()
        self._shortcuts_page = self._build_shortcuts_page()
        self.pages.addWidget(self._general_page)
        self.pages.addWidget(self._shortcuts_page)
        body_layout.addWidget(self.pages)

        card_layout.addWidget(body)

        row.addWidget(self.panel)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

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

    def _build_general_page(self) -> QWidget:
        page = QWidget(self.panel)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(14)

        # 1. Seção Aparência (Tema) — 2 cards visuais
        theme_section = QVBoxLayout()
        theme_section.setSpacing(8)
        self._theme_section_lbl = QLabel(page)
        self._theme_section_lbl.setObjectName("SettingsSectionLabel")
        theme_section.addWidget(self._theme_section_lbl)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(10)
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        self.theme_buttons: dict[str, QPushButton] = {}
        for key, label_key in THEME_OPTIONS:
            card = _ThemeOptionCard(key, i18n.tr(label_key), page)
            card.clicked.connect(lambda _checked=False, k=key: self.themeSelected.emit(k))
            self._theme_group.addButton(card)
            self.theme_buttons[key] = card
            theme_row.addWidget(card, 1)
        theme_section.addLayout(theme_row)
        layout.addLayout(theme_section)

        # 2. Seção Idioma — segmented control (English | Português)
        lang_section = QVBoxLayout()
        lang_section.setSpacing(8)
        self._language_section_lbl = QLabel(page)
        self._language_section_lbl.setObjectName("SettingsSectionLabel")
        lang_section.addWidget(self._language_section_lbl)

        lang_row = QHBoxLayout()
        lang_row.setContentsMargins(0, 0, 0, 0)
        lang_row.setSpacing(10)
        lang_text_col = QVBoxLayout()
        lang_text_col.setSpacing(1)
        self._language_title_lbl = QLabel(page)
        self._language_title_lbl.setObjectName("SettingsRowTitle")
        self._language_desc_lbl = QLabel(page)
        self._language_desc_lbl.setObjectName("SettingsHintLabel")
        self._language_desc_lbl.setWordWrap(True)
        lang_text_col.addWidget(self._language_title_lbl)
        lang_text_col.addWidget(self._language_desc_lbl)
        lang_row.addLayout(lang_text_col, 1)

        self.language_seg_bar = QFrame(page)
        self.language_seg_bar.setObjectName("SettingsSegmentBar")
        self.language_seg_bar.setMinimumWidth(186)
        self.language_seg_bar.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        lang_seg_layout = QHBoxLayout(self.language_seg_bar)
        lang_seg_layout.setContentsMargins(3, 3, 3, 3)
        lang_seg_layout.setSpacing(3)
        self._language_group = QButtonGroup(self)
        self._language_group.setExclusive(True)
        self.language_buttons: dict[str, QPushButton] = {}
        for lang_code, lang_label in i18n.LANGUAGE_OPTIONS:
            btn = QPushButton(lang_label, self.language_seg_bar)
            btn.setObjectName("SettingsSegmentBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.adjustSize()
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, code=lang_code: self._on_language_clicked(code))
            self._language_group.addButton(btn)
            self.language_buttons[lang_code] = btn
            lang_seg_layout.addWidget(btn)
        lang_row.addWidget(self.language_seg_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        lang_section.addLayout(lang_row)
        layout.addLayout(lang_section)

        # 3. Seção Cursor da Caneta e Borracha — segmented control + prévia ao vivo
        cursor_section = QVBoxLayout()
        cursor_section.setSpacing(8)
        self._cursor_section_lbl = QLabel(page)
        self._cursor_section_lbl.setObjectName("SettingsSectionLabel")
        cursor_section.addWidget(self._cursor_section_lbl)

        seg_bar = QFrame(page)
        seg_bar.setObjectName("SettingsSegmentBar")
        seg_layout = QHBoxLayout(seg_bar)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(3)

        self._cursor_group = QButtonGroup(self)
        self._cursor_group.setExclusive(True)
        self.cursor_buttons: dict[str, QPushButton] = {}
        for key, label_key in PEN_CURSOR_OPTIONS:
            btn = QPushButton(i18n.tr(label_key), seg_bar)
            btn.setObjectName("SettingsSegmentBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_cursor_clicked(k))
            self._cursor_group.addButton(btn)
            self.cursor_buttons[key] = btn
            seg_layout.addWidget(btn, 1)
        cursor_section.addWidget(seg_bar)

        self.cursor_preview = CursorPreviewWidget(page)
        cursor_section.addWidget(self.cursor_preview)

        self._cursor_hint_lbl = QLabel(page)
        self._cursor_hint_lbl.setObjectName("SettingsHintLabel")
        self._cursor_hint_lbl.setWordWrap(True)
        cursor_section.addWidget(self._cursor_hint_lbl)
        layout.addLayout(cursor_section)

        # 4. Seção Caderno e Escrita — preferências reais persistidas
        notebook_section = QVBoxLayout()
        notebook_section.setSpacing(10)
        self._notebook_section_lbl = QLabel(page)
        self._notebook_section_lbl.setObjectName("SettingsSectionLabel")
        notebook_section.addWidget(self._notebook_section_lbl)

        # Cor padrão do papel (Cream / Pure white)
        paper_row = QHBoxLayout()
        paper_row.setContentsMargins(0, 0, 0, 0)
        paper_row.setSpacing(10)
        paper_text_col = QVBoxLayout()
        paper_text_col.setSpacing(1)
        self._paper_title_lbl = QLabel(page)
        self._paper_title_lbl.setObjectName("SettingsRowTitle")
        self._paper_desc_lbl = QLabel(page)
        self._paper_desc_lbl.setObjectName("SettingsHintLabel")
        paper_text_col.addWidget(self._paper_title_lbl)
        paper_text_col.addWidget(self._paper_desc_lbl)
        paper_row.addLayout(paper_text_col, 1)

        paper_seg = QFrame(page)
        paper_seg.setObjectName("SettingsSegmentBar")
        paper_seg_layout = QHBoxLayout(paper_seg)
        paper_seg_layout.setContentsMargins(3, 3, 3, 3)
        paper_seg_layout.setSpacing(3)
        self._paper_group = QButtonGroup(self)
        self._paper_group.setExclusive(True)
        self.paper_buttons: dict[str, QPushButton] = {}
        for hex_color, label_key in PAPER_COLOR_OPTIONS:
            btn = QPushButton(i18n.tr(label_key), paper_seg)
            btn.setObjectName("SettingsSegmentBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, c=hex_color: self.defaultPaperColorSelected.emit(c)
            )
            self._paper_group.addButton(btn)
            self.paper_buttons[hex_color] = btn
            paper_seg_layout.addWidget(btn)
        paper_row.addWidget(paper_seg)
        notebook_section.addLayout(paper_row)

        # Mostrar minimapa em desenhos infinitos
        minimap_row = QHBoxLayout()
        minimap_row.setContentsMargins(0, 2, 0, 0)
        minimap_row.setSpacing(10)
        minimap_text_col = QVBoxLayout()
        minimap_text_col.setSpacing(1)
        self._minimap_title_lbl = QLabel(page)
        self._minimap_title_lbl.setObjectName("SettingsRowTitle")
        self._minimap_desc_lbl = QLabel(page)
        self._minimap_desc_lbl.setObjectName("SettingsHintLabel")
        minimap_text_col.addWidget(self._minimap_title_lbl)
        minimap_text_col.addWidget(self._minimap_desc_lbl)
        minimap_row.addLayout(minimap_text_col, 1)

        self.minimap_toggle = QCheckBox(page)
        self.minimap_toggle.setObjectName("SettingsToggleCheck")
        self.minimap_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minimap_toggle.toggled.connect(self.minimapVisibilityToggled.emit)
        minimap_row.addWidget(self.minimap_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        notebook_section.addLayout(minimap_row)

        # Som ao finalizar Pomodoro + botão discreto "Test sound"
        pomo_sound_row = QHBoxLayout()
        pomo_sound_row.setContentsMargins(0, 2, 0, 0)
        pomo_sound_row.setSpacing(8)
        pomo_text_col = QVBoxLayout()
        pomo_text_col.setSpacing(1)
        self._pomo_title_lbl = QLabel(page)
        self._pomo_title_lbl.setObjectName("SettingsRowTitle")
        self._pomo_desc_lbl = QLabel(page)
        self._pomo_desc_lbl.setObjectName("SettingsHintLabel")
        pomo_text_col.addWidget(self._pomo_title_lbl)
        pomo_text_col.addWidget(self._pomo_desc_lbl)
        pomo_sound_row.addLayout(pomo_text_col, 1)

        self.test_pomodoro_sound_btn = QPushButton("", page)
        self.test_pomodoro_sound_btn.setObjectName("SettingsInlineBtn")
        self.test_pomodoro_sound_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_pomodoro_sound_btn.clicked.connect(self.pomodoroSoundTestRequested.emit)
        pomo_sound_row.addWidget(self.test_pomodoro_sound_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.pomodoro_sound_toggle = QCheckBox(page)
        self.pomodoro_sound_toggle.setObjectName("SettingsToggleCheck")
        self.pomodoro_sound_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pomodoro_sound_toggle.toggled.connect(self.pomodoroSoundToggled.emit)
        pomo_sound_row.addWidget(self.pomodoro_sound_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        notebook_section.addLayout(pomo_sound_row)

        layout.addLayout(notebook_section)
        return page

    def _build_shortcuts_page(self) -> QWidget:
        page = QWidget(self.panel)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(8)

        scroll = QScrollArea(page)
        scroll.setObjectName("SettingsShortcutsScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(360)

        container = QWidget(scroll)
        container.setObjectName("SettingsShortcutsContainer")
        rows_layout = QVBoxLayout(container)
        rows_layout.setContentsMargins(0, 0, 4, 0)
        rows_layout.setSpacing(6)

        self._shortcut_desc_labels: list[tuple[str, QLabel]] = []
        for desc_key, keys in SHORTCUT_ITEMS:
            row_frame = QFrame(container)
            row_frame.setObjectName("SettingsShortcutRow")
            row_layout = QHBoxLayout(row_frame)
            row_layout.setContentsMargins(10, 7, 10, 7)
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
        layout.addWidget(scroll)
        return page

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
        target = SETTINGS_TAB_SHORTCUTS if tab_key == SETTINGS_TAB_SHORTCUTS else SETTINGS_TAB_GENERAL
        self._active_tab = target
        for key, btn in self.tab_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key == target)
            btn.blockSignals(False)
        self.pages.setCurrentWidget(
            self._shortcuts_page if target == SETTINGS_TAB_SHORTCUTS else self._general_page
        )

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
        self.subtitle_label.setText(t("settings.subtitle"))
        self.close_btn.setToolTip(t("settings.close_tooltip"))
        self.tab_buttons[SETTINGS_TAB_GENERAL].setText(t("settings.tab.general"))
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

        for desc_key, lbl in self._shortcut_desc_labels:
            lbl.setText(t(desc_key))

    def sync_state(
        self,
        *,
        theme_name: str,
        pen_cursor: str,
        language: str | None = None,
        default_paper_color: str | None = PAPER_CREAM_GOODNOTES,
        minimap_visible: bool = True,
        pomodoro_sound_enabled: bool = True,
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

    def open_settings(
        self,
        *,
        theme_name: str,
        pen_cursor: str,
        language: str | None = None,
        default_paper_color: str | None = PAPER_CREAM_GOODNOTES,
        minimap_visible: bool = True,
        pomodoro_sound_enabled: bool = True,
    ) -> None:
        self.retranslate_ui(language)
        self.sync_state(
            theme_name=theme_name,
            language=language,
            pen_cursor=pen_cursor,
            default_paper_color=default_paper_color,
            minimap_visible=minimap_visible,
            pomodoro_sound_enabled=pomodoro_sound_enabled,
        )
        self._previous_focus = QApplication.focusWidget()
        if self._host is not None:
            self.setGeometry(self._host.rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)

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
        for btn in self.theme_buttons.values():
            if isinstance(btn, _ThemeOptionCard):
                btn.apply_theme(p)
        for widget in (
            self,
            self.panel,
            self.cursor_preview,
            self.language_seg_bar,
            *self.tab_buttons.values(),
            *self.language_buttons.values(),
            *self.cursor_buttons.values(),
            *self.paper_buttons.values(),
            self.minimap_toggle,
            self.test_pomodoro_sound_btn,
            self.pomodoro_sound_toggle,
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
    # Eventos: backdrop, redimensionamento e Esc                         #
    # ------------------------------------------------------------------ #

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 115))
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self.panel.geometry().contains(pos):
                self.dismiss()
                event.accept()
                return
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._host and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._host.rect())
            if self.is_open:
                self.raise_()
        return super().eventFilter(obj, event)


SettingsDialog = SettingsOverlay
