"""Tooltips minimalistas e arredondados (8px) com suporte real a transparência em Linux/Wayland."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QHelpEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from .theme import BLUE, DARK, LIGHT, Palette
from .theme import palette as get_palette

_DOUBLE_SPACE_PAREN_RE = re.compile(r"\s{2,}\(")


def format_tooltip_text(text: str) -> str:
    """Remove espaços duplos antes de parênteses de atalhos (ex.: 'Pen  (P)' -> 'Pen (P)')."""
    cleaned = _DOUBLE_SPACE_PAREN_RE.sub(" (", (text or "").strip())
    return cleaned


def tooltip_colors_for_palette(p: Palette) -> tuple[QColor, QColor, QColor]:
    """Retorna (bg, border, text) harmonizados para Claro, Escuro e Azul-ardósia."""
    if p.name == BLUE:
        return (
            QColor("#243B5C"),
            QColor(190, 216, 248, 56),
            QColor("#EFF5FC"),
        )
    if p.name == DARK:
        return (
            QColor("#252A34"),
            QColor(255, 255, 255, 28),
            QColor("#E8ECF2"),
        )
    return (
        QColor("#FDFCF9"),
        QColor(28, 28, 26, 32),
        QColor("#1C1C1A"),
    )


class _RoundedToolTipBubble(QWidget):
    """Janela flutuante translúcida com cantos 8px realmente arredondados via QPainter."""

    RADIUS = 8.0
    PAD_X = 9
    PAD_Y = 5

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

        self._bg_color, self._border_color, self._text_color = tooltip_colors_for_palette(
            get_palette(LIGHT)
        )

        self._label = QLabel("", self)
        self._label.setObjectName("RoundedToolTipLabel")
        self._label.setWordWrap(True)
        self._label.setMaximumWidth(320)
        font = QFont(self._label.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        self._label.setFont(font)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(self.PAD_X, self.PAD_Y, self.PAD_X, self.PAD_Y)
        lay.setSpacing(0)
        lay.addWidget(self._label)
        self._apply_label_style()

    def _apply_label_style(self) -> None:
        self._label.setStyleSheet(
            f"background: transparent; border: none; color: {self._text_color.name()}; "
            "font-size: 11.5px; font-weight: 400;"
        )

    def apply_theme(self, p: Palette) -> None:
        self._bg_color, self._border_color, self._text_color = tooltip_colors_for_palette(p)
        self._apply_label_style()
        if self.isVisible():
            self.update()

    def show_at(self, global_pos: QPoint, text: str) -> None:
        formatted = format_tooltip_text(text)
        if not formatted:
            self.hide()
            return
        self._label.setText(formatted)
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
    """Event filter seguro que substitui o QToolTip nativo por uma bolha arredondada minimalista."""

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
