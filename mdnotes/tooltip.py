"""Tooltips minimalistas em linha única com cantos 6px e badge sutil de atalho."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QHelpEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QWidget

from .theme import BLUE, DARK, LIGHT, MONO_FONT, Palette
from .theme import palette as get_palette

_DOUBLE_SPACE_PAREN_RE = re.compile(r"\s{2,}\(")
_SHORTCUT_SUFFIX_RE = re.compile(
    r"^(?P<label>.+?)\s+\((?P<shortcut>(?:"
    r"(?:Ctrl|Alt|Shift|Meta|Cmd)\+[^()]{1,24}"
    r"|F\d{1,2}"
    r"|Esc|Enter|Space|Tab|Delete|Del"
    r"|[A-Z0-9](?:\s*/\s*[A-Z0-9])?"
    r"))\)$"
)


def format_tooltip_text(text: str) -> str:
    """Remove espaços duplos antes de parênteses de atalhos (ex.: 'Pen  (P)' -> 'Pen (P)')."""
    return _DOUBLE_SPACE_PAREN_RE.sub(" (", (text or "").strip())


def split_tooltip_shortcut(text: str) -> tuple[str, str]:
    """Separa rótulo principal e atalho final (ex.: 'Pen (P / B)' -> ('Pen', 'P / B'))."""
    cleaned = format_tooltip_text(text)
    if not cleaned:
        return "", ""
    m = _SHORTCUT_SUFFIX_RE.match(cleaned)
    if m:
        return m.group("label").strip(), m.group("shortcut").strip()
    return cleaned, ""


def tooltip_colors_for_palette(p: Palette) -> tuple[QColor, QColor, QColor, QColor, QColor]:
    """Retorna (bg, border, text, keycap_bg, keycap_text) para Claro, Escuro e Azul-ardósia."""
    if p.name == BLUE:
        return (
            QColor("#243B5C"),
            QColor(190, 216, 248, 46),
            QColor("#EFF5FC"),
            QColor(255, 255, 255, 30),
            QColor("#C9DDF6"),
        )
    if p.name == DARK:
        return (
            QColor("#2B303B"),
            QColor(255, 255, 255, 26),
            QColor("#ECEFF4"),
            QColor(255, 255, 255, 24),
            QColor("#B6C0CF"),
        )
    # Tema Claro: superfície grafite escura suave com texto claro (sem caixa branca rígida)
    return (
        QColor("#22252B"),
        QColor(255, 255, 255, 20),
        QColor("#F4F5F7"),
        QColor(255, 255, 255, 30),
        QColor("#C9CFD9"),
    )


class _RoundedToolTipBubble(QWidget):
    """Janela flutuante translúcida em linha única com cantos 6px e keycap discreto."""

    RADIUS = 6.0
    PAD_X = 8
    PAD_Y = 4

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setObjectName("RoundedToolTipBubble")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        (
            self._bg_color,
            self._border_color,
            self._text_color,
            self._keycap_bg,
            self._keycap_text,
        ) = tooltip_colors_for_palette(get_palette(LIGHT))

        self._label = QLabel("", self)
        self._label.setObjectName("RoundedToolTipLabel")
        self._label.setWordWrap(False)
        font = QFont(self._label.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        self._label.setFont(font)

        self._shortcut_label = QLabel("", self)
        self._shortcut_label.setObjectName("RoundedToolTipShortcut")
        self._shortcut_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._shortcut_label.hide()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(self.PAD_X, self.PAD_Y, self.PAD_X, self.PAD_Y)
        lay.setSpacing(8)
        lay.addWidget(self._label, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self._shortcut_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._apply_label_style()

    def _apply_label_style(self) -> None:
        self._label.setStyleSheet(
            f"background: transparent; border: none; color: {self._text_color.name()}; "
            "font-size: 11.5px; font-weight: 400;"
        )
        kb = self._keycap_bg
        self._shortcut_label.setStyleSheet(
            f"background: rgba({kb.red()}, {kb.green()}, {kb.blue()}, {kb.alpha()}); "
            f"color: {self._keycap_text.name()}; "
            "border: none; border-radius: 4px; padding: 1px 5px; "
            f"font-family: {MONO_FONT}; font-size: 10.5px; font-weight: 500;"
        )

    def apply_theme(self, p: Palette) -> None:
        (
            self._bg_color,
            self._border_color,
            self._text_color,
            self._keycap_bg,
            self._keycap_text,
        ) = tooltip_colors_for_palette(p)
        self._apply_label_style()
        if self.isVisible():
            self.update()

    def show_at(self, global_pos: QPoint, text: str) -> None:
        label_text, shortcut = split_tooltip_shortcut(text)
        if not label_text:
            self.hide()
            return
        should_wrap = len(label_text) > 64 or "\n" in label_text
        self._label.setWordWrap(should_wrap)
        self._label.setMaximumWidth(420 if should_wrap else 16777215)
        self._label.setText(label_text)
        if shortcut:
            self._shortcut_label.setText(shortcut)
            self._shortcut_label.show()
            self._shortcut_label.adjustSize()
        else:
            self._shortcut_label.setText("")
            self._shortcut_label.hide()
        self._label.adjustSize()
        self.adjustSize()
        sz = self.sizeHint()
        x = global_pos.x() + 10
        y = global_pos.y() + 18

        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail: QRect = screen.availableGeometry()
            if x + sz.width() > avail.right() - 6:
                x = max(avail.left() + 6, avail.right() - sz.width() - 6)
            if y + sz.height() > avail.bottom() - 6:
                y = max(avail.top() + 6, global_pos.y() - sz.height() - 10)
        self.move(x, y)
        self.show()
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.fillPath(path, self._bg_color)
        painter.setPen(QPen(self._border_color, 1.0))
        painter.drawPath(path)
        painter.end()


_UNSAFE_CLASS_PREFIXES = ("QWebEngine", "QQuick", "RenderWidgetHost")


def _is_safe_tooltip_target(widget: QWidget) -> bool:
    cls_name = widget.metaObject().className()
    return not any(cls_name.startswith(pref) for pref in _UNSAFE_CLASS_PREFIXES)


class RoundedToolTipController(QObject):
    """Event filter seguro que substitui o QToolTip nativo por uma bolha minimalista em linha única."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bubble = _RoundedToolTipBubble()
        self._attached: set[int] = set()
        self._active = True

    @property
    def bubble(self) -> _RoundedToolTipBubble:
        return self._bubble

    def attach_widget(self, widget: QWidget) -> None:
        """Instala o filtro em um único QWidget seguro (evita QWebEngine/QQuick internos)."""
        if not self._active or not _is_safe_tooltip_target(widget):
            return
        wid = id(widget)
        if wid in self._attached:
            return
        self._attached.add(wid)
        widget.installEventFilter(self)
        widget.destroyed.connect(lambda _obj=None, w_id=wid: self._attached.discard(w_id))

    def attach_tree(self, root: QWidget) -> None:
        """Instala o filtro recursivamente em `root` e seus filhos QWidget seguros."""
        if not self._active or not _is_safe_tooltip_target(root):
            return
        self.attach_widget(root)
        for child in root.children():
            if isinstance(child, QWidget):
                self.attach_tree(child)

    def uninstall(self) -> None:
        self._active = False
        self._bubble.hide()
        self._attached.clear()
        self._bubble.close()

    def apply_theme(self, p: Palette) -> None:
        self._bubble.apply_theme(p)

    def hide_tooltip(self) -> None:
        if self._bubble.isVisible():
            self._bubble.hide()

    def _is_suppressed(self, widget: QWidget) -> bool:
        return bool(widget.property("suppressTooltip"))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not self._active:
            return False
        etype = event.type()
        if etype == QEvent.Type.ToolTip and isinstance(watched, QWidget):
            if self._is_suppressed(watched):
                self.hide_tooltip()
                return True
            tip = watched.toolTip()
            if not tip or not tip.strip():
                self.hide_tooltip()
                return False
            if isinstance(event, QHelpEvent):
                self._bubble.show_at(event.globalPos(), tip)
                return True
            return False
        if etype in (
            QEvent.Type.Leave,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.KeyPress,
            QEvent.Type.Wheel,
            QEvent.Type.WindowDeactivate,
            QEvent.Type.Hide,
        ):
            if watched is not self._bubble:
                self.hide_tooltip()
        return False


_GLOBAL_CONTROLLER: RoundedToolTipController | None = None
_GLOBAL_APP_ID: int | None = None


def get_tooltip_controller() -> RoundedToolTipController:
    """Retorna o controlador global de tooltips arredondados vinculado à QApplication atual."""
    global _GLOBAL_CONTROLLER, _GLOBAL_APP_ID
    app = QApplication.instance()
    app_id = id(app) if app is not None else None
    if _GLOBAL_CONTROLLER is None or _GLOBAL_APP_ID != app_id:
        _GLOBAL_CONTROLLER = RoundedToolTipController(app)
        _GLOBAL_APP_ID = app_id
        if app is not None:
            app.aboutToQuit.connect(_GLOBAL_CONTROLLER.uninstall)
    return _GLOBAL_CONTROLLER
