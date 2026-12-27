"""Barra vertical flutuante contextual na borda direita do viewport de desenho."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons
from ..theme import BLUE, DARK, Palette
from .shapes import (
    SHAPE_ARROW_CURVE,
    SHAPE_ARROW_ORTHO,
    SHAPE_AUTO,
    SHAPE_DIAMOND,
    SHAPE_ELLIPSE,
    SHAPE_RECT,
    SHAPE_ROUNDED_RECT,
    SHAPE_TRIANGLE,
)
from .tape import DEFAULT_TAPE_COLOR, TAPE_COLOR_PRESETS

CONTEXT_DOCK_WIDTH = 46
CONTEXT_DOCK_RIGHT_MARGIN = 14
ERASER_SIZE_ORDER: tuple[str, ...] = ("small", "medium", "large")
TAPE_WIDTH_ORDER: tuple[str, ...] = ("small", "medium", "large")
TAPE_WIDTH_I18N_KEYS: dict[str, str] = {
    "small": "draw.tape.size_small",
    "medium": "draw.tape.size_medium",
    "large": "draw.tape.size_large",
}
TAPE_COLOR_I18N_KEYS: tuple[str, ...] = (
    "draw.tape.color_sand",
    "draw.tape.color_slate",
    "draw.tape.color_blue",
    "draw.tape.color_sage",
    "draw.tape.color_amber",
)
WIDTH_PRESET_ORDER: tuple[str, ...] = ("thin", "medium", "thick")
SHAPE_CONNECTOR_ORDER: tuple[str, ...] = (SHAPE_AUTO, SHAPE_ARROW_ORTHO, SHAPE_ARROW_CURVE)
SHAPE_PRIMITIVE_ORDER: tuple[str, ...] = (
    SHAPE_RECT,
    SHAPE_ELLIPSE,
    SHAPE_TRIANGLE,
    SHAPE_DIAMOND,
    SHAPE_ROUNDED_RECT,
)
SHAPE_ICON_NAMES: dict[str, str] = {
    SHAPE_AUTO: "shapes",
    SHAPE_ARROW_ORTHO: "shape_arrow_ortho",
    SHAPE_ARROW_CURVE: "shape_arrow_curve",
    SHAPE_RECT: "shape_rect",
    SHAPE_ELLIPSE: "shape_ellipse",
    SHAPE_TRIANGLE: "shape_triangle",
    SHAPE_DIAMOND: "shape_diamond",
    SHAPE_ROUNDED_RECT: "shape_rounded_rect",
}
SHAPE_I18N_KEYS: dict[str, str] = {
    SHAPE_AUTO: "draw.shape.auto",
    SHAPE_ARROW_ORTHO: "draw.shape.arrow_ortho",
    SHAPE_ARROW_CURVE: "draw.shape.arrow_curve",
    SHAPE_RECT: "draw.shape.rect",
    SHAPE_ELLIPSE: "draw.shape.ellipse",
    SHAPE_TRIANGLE: "draw.shape.triangle",
    SHAPE_DIAMOND: "draw.shape.diamond",
    SHAPE_ROUNDED_RECT: "draw.shape.rounded_rect",
}


def _tape_width_bar_icon(bar_height: float, color: str) -> QIcon:
    """Ícone minimalista de faixa horizontal para os 3 presets de largura da fita."""
    dpr = 2.0
    size = 18
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    bh = max(2.2, min(12.0, float(bar_height)))
    y = (size - bh) * 0.5
    painter.drawRoundedRect(QRectF(2.5, y, size - 5.0, bh), min(2.0, bh * 0.4), min(2.0, bh * 0.4))
    painter.end()
    return QIcon(pm)


def _thickness_lines_icon(active_color: str, muted_color: str, active_idx: int) -> QIcon:
    """Ícone com 3 linhas horizontais empilhadas (fina, média, grossa) destacando a ativa."""
    pm = QPixmap(44, 44)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    specs = (
        (5.5, 1.3),
        (11.0, 2.3),
        (17.0, 3.4),
    )
    for idx, (y, width) in enumerate(specs):
        col = QColor(active_color if idx == active_idx else muted_color)
        if idx != active_idx:
            col.setAlpha(125)
        pen = QPen(col, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(4.0, y), QPointF(18.0, y))
    painter.end()
    return QIcon(pm)


def _swatch_dot_icon(fill_hex: str, border_hex: str) -> QIcon:
    """Bolinha de cor limpa para os presets rápidos da barra vertical."""
    pm = QPixmap(44, 44)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    bcol = QColor(border_hex)
    bcol.setAlpha(115)
    painter.setPen(QPen(bcol, 0.9))
    painter.setBrush(QColor(fill_hex))
    painter.drawEllipse(QRectF(3.0, 3.0, 16.0, 16.0))
    painter.end()
    return QIcon(pm)


def _dashed_plus_icon(color: str) -> QIcon:
    """Botão circular tracejado com `+` no canto superior direito para cor customizada."""
    pm = QPixmap(48, 48)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    col = QColor(color)
    dash_pen = QPen(col, 1.4, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap)
    dash_pen.setDashPattern([2.4, 2.6])
    painter.setPen(dash_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(3.5, 4.5, 16.0, 16.0))

    # Pequeno '+' no canto superior direito
    plus_pen = QPen(col, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(plus_pen)
    painter.drawLine(QPointF(17.5, 3.5), QPointF(17.5, 9.5))
    painter.drawLine(QPointF(14.5, 6.5), QPointF(20.5, 6.5))
    painter.end()
    return QIcon(pm)


def _eraser_toggles_icon(color: str) -> QIcon:
    """Ícone com dois pequenos toggles empilhados para opções da borracha."""
    pm = QPixmap(44, 44)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    col = QColor(color)
    pen = QPen(col, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    # Toggle superior (ligado à direita)
    painter.drawRoundedRect(QRectF(4.0, 4.0, 14.0, 6.2), 3.1, 3.1)
    painter.setBrush(col)
    painter.drawEllipse(QPointF(14.6, 7.1), 1.8, 1.8)
    # Toggle inferior (ligado à esquerda)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(4.0, 12.2, 14.0, 6.2), 3.1, 3.1)
    painter.setBrush(col)
    painter.drawEllipse(QPointF(7.4, 15.3), 1.8, 1.8)
    painter.end()
    return QIcon(pm)


def _eraser_mode_dropdown_icon(color: str, chevron_color: str) -> QIcon:
    """Ícone compacto de borracha acompanhado de setinha `▾` para o seletor de modo."""
    pm = QPixmap(60, 44)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    tool_pm = icons.icon("eraser", color, size=18).pixmap(QSize(18, 18))
    painter.drawPixmap(1, 2, tool_pm)
    chev_pen = QPen(
        QColor(chevron_color),
        1.4,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(chev_pen)
    painter.drawLine(QPointF(22.0, 10.0), QPointF(24.5, 12.5))
    painter.drawLine(QPointF(24.5, 12.5), QPointF(27.0, 10.0))
    painter.end()
    return QIcon(pm)


def _eraser_size_icon(
    diameter_px: float,
    *,
    active: bool,
    ring_color: str,
    accent_color: str,
    dark: bool,
) -> QIcon:
    """Círculo quadriculado proporcional ao tamanho da borracha, contido dentro de 28×28."""
    box = 28.0
    pm = QPixmap(int(box * 2), int(box * 2))
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    r = diameter_px / 2.0
    cx = box / 2.0
    cy = box / 2.0
    circle_rect = QRectF(cx - r, cy - r, diameter_px, diameter_px)

    # Padrão quadriculado sutil recortado no círculo
    clip = QPainterPath()
    clip.addEllipse(circle_rect)
    painter.save()
    painter.setClipPath(clip)
    cell = 3.5
    light_sq = QColor("#FFFFFF") if not dark else QColor("#D5DCE6")
    dark_sq = QColor("#E2DFD6") if not dark else QColor("#9AA5B8")
    painter.fillRect(circle_rect, light_sq)
    x0 = circle_rect.left()
    y0 = circle_rect.top()
    cols = int(diameter_px / cell) + 2
    rows = int(diameter_px / cell) + 2
    for row in range(rows):
        for col in range(cols):
            if (row + col) % 2 == 1:
                painter.fillRect(QRectF(x0 + col * cell, y0 + row * cell, cell, cell), dark_sq)
    painter.restore()

    # Borda de destaque (nítida quando ativa, sutil quando inativa)
    if active:
        border_pen = QPen(QColor(accent_color), 2.0)
    else:
        bcol = QColor(ring_color)
        bcol.setAlpha(155)
        border_pen = QPen(bcol, 1.3)
    painter.setPen(border_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(circle_rect)
    painter.end()
    return QIcon(pm)


class ContextThicknessPopover(QFrame):
    """Popover compacto para escolher entre os 3 presets de espessura (fina / média / grossa)."""

    widthPresetSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ContextDockPopover")
        self._palette: Palette | None = None
        self._active_key: str = "medium"

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 32))
        self.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(3)

        self.buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for key in WIDTH_PRESET_ORDER:
            btn = QPushButton(self)
            btn.setObjectName("ContextDockPopoverBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, k=key: self._on_pick(k))
            self._group.addButton(btn)
            self.buttons[key] = btn
            layout.addWidget(btn)

        self.retranslate_ui()
        self.hide()

    def _on_pick(self, key: str) -> None:
        self.set_active_preset(key)
        self.widthPresetSelected.emit(key)
        self.hide()

    def set_active_preset(self, key: str | None) -> None:
        self._active_key = key if key in self.buttons else ""
        self._group.setExclusive(False)
        for k, btn in self.buttons.items():
            btn.setChecked(k == self._active_key)
        self._group.setExclusive(True)

    def retranslate_ui(self) -> None:
        self.buttons["thin"].setText(i18n.tr("draw.context.width_thin"))
        self.buttons["medium"].setText(i18n.tr("draw.context.width_medium"))
        self.buttons["thick"].setText(i18n.tr("draw.context.width_thick"))
        self.adjustSize()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        eff = self.graphicsEffect()
        if isinstance(eff, QGraphicsDropShadowEffect):
            eff.setColor(QColor(0, 0, 0, 56 if p.name in (DARK, BLUE) else 26))


class EraserModePopover(QFrame):
    """Popover de seleção de modo real da borracha (traço inteiro / apenas marca-texto)."""

    highlighterOnlyChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ContextDockPopover")
        self._palette: Palette | None = None

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 32))
        self.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(3)

        self.whole_stroke_btn = QPushButton(self)
        self.whole_stroke_btn.setObjectName("ContextDockPopoverBtn")
        self.whole_stroke_btn.setCheckable(True)
        self.whole_stroke_btn.setChecked(True)
        self.whole_stroke_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.whole_stroke_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.whole_stroke_btn.clicked.connect(lambda _=False: self._pick(False))

        self.highlighter_only_btn = QPushButton(self)
        self.highlighter_only_btn.setObjectName("ContextDockPopoverBtn")
        self.highlighter_only_btn.setCheckable(True)
        self.highlighter_only_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.highlighter_only_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.highlighter_only_btn.clicked.connect(lambda _=False: self._pick(True))

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.addButton(self.whole_stroke_btn)
        self._group.addButton(self.highlighter_only_btn)

        layout.addWidget(self.whole_stroke_btn)
        layout.addWidget(self.highlighter_only_btn)
        self.retranslate_ui()
        self.hide()

    def _pick(self, hl_only: bool) -> None:
        self.set_highlighter_only(hl_only)
        self.highlighterOnlyChanged.emit(hl_only)
        self.hide()

    def set_highlighter_only(self, hl_only: bool) -> None:
        self.whole_stroke_btn.setChecked(not hl_only)
        self.highlighter_only_btn.setChecked(bool(hl_only))

    def retranslate_ui(self) -> None:
        self.whole_stroke_btn.setText(i18n.tr("draw.eraser.mode_stroke"))
        self.highlighter_only_btn.setText(i18n.tr("draw.eraser.mode_highlighter_only"))
        self.adjustSize()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        eff = self.graphicsEffect()
        if isinstance(eff, QGraphicsDropShadowEffect):
            eff.setColor(QColor(0, 0, 0, 56 if p.name in (DARK, BLUE) else 26))


class EraserOptionsPopover(QFrame):
    """Popover com as opções reais de apagamento existentes no Kuro Notes."""

    highlighterOnlyToggled = Signal(bool)
    scribbleEraseToggled = Signal(bool)
    sideButtonEraserToggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ContextDockPopover")
        self._palette: Palette | None = None

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 32))
        self.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        self._hl_label, self.highlighter_only_check = self._add_toggle_row(
            layout, self.highlighterOnlyToggled
        )
        self._scribble_label, self.scribble_erase_check = self._add_toggle_row(
            layout, self.scribbleEraseToggled
        )
        self._side_label, self.side_button_check = self._add_toggle_row(
            layout, self.sideButtonEraserToggled
        )

        self.retranslate_ui()
        self.hide()

    def _add_toggle_row(
        self, parent_layout: QVBoxLayout, signal: Signal
    ) -> tuple[QLabel, QCheckBox]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        lbl = QLabel(self)
        lbl.setObjectName("ContextDockOptionLabel")
        chk = QCheckBox(self)
        chk.setObjectName("SettingsToggleCheck")
        chk.setCursor(Qt.CursorShape.PointingHandCursor)
        chk.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        chk.toggled.connect(signal.emit)
        row.addWidget(lbl, 1)
        row.addWidget(chk, 0, Qt.AlignmentFlag.AlignRight)
        parent_layout.addLayout(row)
        return lbl, chk

    def sync_state(
        self,
        *,
        highlighter_only: bool,
        scribble_erase: bool,
        side_button_eraser: bool,
    ) -> None:
        for chk, val in (
            (self.highlighter_only_check, highlighter_only),
            (self.scribble_erase_check, scribble_erase),
            (self.side_button_check, side_button_eraser),
        ):
            chk.blockSignals(True)
            chk.setChecked(bool(val))
            chk.blockSignals(False)

    def retranslate_ui(self) -> None:
        self._hl_label.setText(i18n.tr("draw.eraser.mode_highlighter_only"))
        self._scribble_label.setText(i18n.tr("pen.scribble_erase.title"))
        self._side_label.setText(i18n.tr("pen.side_button_eraser.title"))
        self.adjustSize()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        eff = self.graphicsEffect()
        if isinstance(eff, QGraphicsDropShadowEffect):
            eff.setColor(QColor(0, 0, 0, 56 if p.name in (DARK, BLUE) else 26))


class ContextualToolDock(QFrame):
    """Pílula vertical flutuante contextual (modo Escrita ou modo Borracha) ancorada à direita."""

    penClicked = Signal()
    highlighterClicked = Signal()
    chalkClicked = Signal()
    thicknessClicked = Signal()
    colorSlotSelected = Signal(int)
    customColorClicked = Signal()

    eraserModeClicked = Signal()
    eraserOptionsClicked = Signal()
    eraserSizeSelected = Signal(str)

    shapeKindSelected = Signal(str)
    shapeColorClicked = Signal()

    tapeWidthSelected = Signal(str)
    tapeColorSelected = Signal(str)
    tapeCustomColorClicked = Signal()
    tapeRevealAllClicked = Signal()
    tapeHideAllClicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DrawingContextDock")
        self.setFixedWidth(CONTEXT_DOCK_WIDTH)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 26))
        self.setGraphicsEffect(shadow)

        self._palette: Palette | None = None
        self._mode: str = "hidden"  # "writing" | "eraser" | "shapes" | "tape" | "hidden"
        self._active_writing_tool: str = "pen"  # "pen" | "highlighter" | "chalk"
        self._active_width_preset: str = "medium"
        self._quick_slot_indices: tuple[int, ...] = (0, 1, 4, 2, 5)
        self._quick_slot_colors: list[str] = [
            "#1c1c1a",
            "#2563eb",
            "#dc2626",
            "#16a34a",
            "#7c3aed",
        ]
        self._active_color_slot: int = 0
        self._eraser_size: str = "medium"
        self._eraser_highlighter_only: bool = False
        self._active_shape_kind: str = SHAPE_AUTO
        self._shape_color_hex: str = "#1c1c1a"
        self._tape_width_preset: str = "medium"
        self._tape_color_hex: str = DEFAULT_TAPE_COLOR

        root = QVBoxLayout(self)
        root.setContentsMargins(5, 8, 5, 8)
        root.setSpacing(0)

        # ---- Modo Escrita (Caneta / Marca-texto / Giz + Espessura + 5 Cores + '+') ----
        self._writing_widget = QWidget(self)
        self._writing_widget.setObjectName("ContextDockModeBody")
        w_col = QVBoxLayout(self._writing_widget)
        w_col.setContentsMargins(0, 0, 0, 0)
        w_col.setSpacing(4)
        w_col.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.pen_btn = self._make_btn(checkable=True, size=34, icon_size=20)
        self.pen_btn.clicked.connect(self.penClicked.emit)
        self.highlighter_btn = self._make_btn(checkable=True, size=34, icon_size=20)
        self.highlighter_btn.clicked.connect(self.highlighterClicked.emit)
        self.chalk_btn = self._make_btn(checkable=True, size=34, icon_size=20)
        self.chalk_btn.clicked.connect(self.chalkClicked.emit)

        w_col.addWidget(self.pen_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        w_col.addWidget(self.highlighter_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        w_col.addWidget(self.chalk_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        w_col.addWidget(self._divider(self._writing_widget), 0, Qt.AlignmentFlag.AlignHCenter)

        self.thickness_btn = self._make_btn(checkable=False, size=34, icon_size=22)
        self.thickness_btn.clicked.connect(self.thicknessClicked.emit)
        w_col.addWidget(self.thickness_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self.color_swatch_btns: list[QToolButton] = []
        for slot_pos in range(5):
            btn = self._make_btn(checkable=True, size=28, icon_size=20)
            btn.setObjectName("ContextDockColorBtn")
            btn.clicked.connect(
                lambda _=False, pos=slot_pos: self.colorSlotSelected.emit(
                    self._quick_slot_indices[pos]
                )
            )
            self.color_swatch_btns.append(btn)
            w_col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self.custom_color_btn = self._make_btn(checkable=False, size=30, icon_size=22)
        self.custom_color_btn.clicked.connect(self.customColorClicked.emit)
        w_col.addWidget(self.custom_color_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        # ---- Modo Borracha (Modo + Opções + 3 tamanhos quadriculados) ----
        self._eraser_widget = QWidget(self)
        self._eraser_widget.setObjectName("ContextDockModeBody")
        e_col = QVBoxLayout(self._eraser_widget)
        e_col.setContentsMargins(0, 0, 0, 0)
        e_col.setSpacing(5)
        e_col.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.eraser_mode_btn = self._make_btn(checkable=False, size=34, icon_size=22)
        self.eraser_mode_btn.setIconSize(QSize(30, 22))
        self.eraser_mode_btn.clicked.connect(self.eraserModeClicked.emit)

        self.eraser_options_btn = self._make_btn(checkable=False, size=34, icon_size=22)
        self.eraser_options_btn.clicked.connect(self.eraserOptionsClicked.emit)

        e_col.addWidget(self.eraser_mode_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        e_col.addWidget(self.eraser_options_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        e_col.addWidget(self._divider(self._eraser_widget), 0, Qt.AlignmentFlag.AlignHCenter)

        self.eraser_size_btns: dict[str, QToolButton] = {}
        self._eraser_size_group = QButtonGroup(self)
        self._eraser_size_group.setExclusive(True)
        for key in ERASER_SIZE_ORDER:
            btn = self._make_btn(checkable=True, size=34, icon_size=28)
            btn.setObjectName("ContextDockEraserSizeBtn")
            btn.clicked.connect(lambda _=False, k=key: self.eraserSizeSelected.emit(k))
            self._eraser_size_group.addButton(btn)
            self.eraser_size_btns[key] = btn
            e_col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        # ---- Modo Formas (Auto + 2 conectores | 5 formas | espessura + 1 cor ativa) ----
        self._shapes_widget = QWidget(self)
        self._shapes_widget.setObjectName("ContextDockModeBody")
        s_col = QVBoxLayout(self._shapes_widget)
        s_col.setContentsMargins(0, 0, 0, 0)
        s_col.setSpacing(3)
        s_col.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.shape_btns: dict[str, QToolButton] = {}
        self._shape_group = QButtonGroup(self)
        self._shape_group.setExclusive(True)

        for kind in SHAPE_CONNECTOR_ORDER:
            btn = self._make_btn(checkable=True, size=28, icon_size=18)
            btn.clicked.connect(lambda _=False, k=kind: self.shapeKindSelected.emit(k))
            self._shape_group.addButton(btn)
            self.shape_btns[kind] = btn
            s_col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        s_col.addWidget(self._divider(self._shapes_widget), 0, Qt.AlignmentFlag.AlignHCenter)

        for kind in SHAPE_PRIMITIVE_ORDER:
            btn = self._make_btn(checkable=True, size=28, icon_size=18)
            btn.clicked.connect(lambda _=False, k=kind: self.shapeKindSelected.emit(k))
            self._shape_group.addButton(btn)
            self.shape_btns[kind] = btn
            s_col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        s_col.addWidget(self._divider(self._shapes_widget), 0, Qt.AlignmentFlag.AlignHCenter)

        self.shape_thickness_btn = self._make_btn(checkable=False, size=28, icon_size=20)
        self.shape_thickness_btn.clicked.connect(self.thicknessClicked.emit)
        s_col.addWidget(self.shape_thickness_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self.shape_color_btn = self._make_btn(checkable=True, size=28, icon_size=20)
        self.shape_color_btn.setObjectName("ContextDockColorBtn")
        self.shape_color_btn.setChecked(True)
        self.shape_color_btn.clicked.connect(self._on_shape_color_clicked)
        s_col.addWidget(self.shape_color_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        # ---- Modo Fita de Oclusão (3 larguras + 5 cores foscas + '+' + Mostrar/Ocultar todas) ----
        self._tape_widget = QWidget(self)
        self._tape_widget.setObjectName("ContextDockModeBody")
        t_col = QVBoxLayout(self._tape_widget)
        t_col.setContentsMargins(0, 0, 0, 0)
        t_col.setSpacing(3)
        t_col.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self._tape_size_group = QButtonGroup(self)
        self._tape_size_group.setExclusive(True)
        self.tape_size_btns: dict[str, QToolButton] = {}
        for key in TAPE_WIDTH_ORDER:
            btn = self._make_btn(checkable=True, size=26, icon_size=18)
            btn.clicked.connect(lambda _=False, k=key: self.tapeWidthSelected.emit(k))
            self._tape_size_group.addButton(btn)
            self.tape_size_btns[key] = btn
            t_col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        t_col.addWidget(self._divider(self._tape_widget), 0, Qt.AlignmentFlag.AlignHCenter)

        self.tape_color_btns: list[QToolButton] = []
        for col_hex in TAPE_COLOR_PRESETS:
            btn = self._make_btn(checkable=True, size=24, icon_size=18)
            btn.setObjectName("ContextDockColorBtn")
            btn.clicked.connect(lambda _=False, c=col_hex: self.tapeColorSelected.emit(c))
            self.tape_color_btns.append(btn)
            t_col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self.tape_custom_color_btn = self._make_btn(checkable=False, size=24, icon_size=18)
        self.tape_custom_color_btn.clicked.connect(self.tapeCustomColorClicked.emit)
        t_col.addWidget(self.tape_custom_color_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        t_col.addWidget(self._divider(self._tape_widget), 0, Qt.AlignmentFlag.AlignHCenter)

        self.tape_reveal_all_btn = self._make_btn(checkable=False, size=26, icon_size=17)
        self.tape_reveal_all_btn.clicked.connect(self.tapeRevealAllClicked.emit)
        t_col.addWidget(self.tape_reveal_all_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self.tape_hide_all_btn = self._make_btn(checkable=False, size=26, icon_size=17)
        self.tape_hide_all_btn.clicked.connect(self.tapeHideAllClicked.emit)
        t_col.addWidget(self.tape_hide_all_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        root.addWidget(self._writing_widget)
        root.addWidget(self._eraser_widget)
        root.addWidget(self._shapes_widget)
        root.addWidget(self._tape_widget)

        self._writing_widget.hide()
        self._eraser_widget.hide()
        self._shapes_widget.hide()
        self._tape_widget.hide()
        self.retranslate_ui()
        self.hide()

    def _on_shape_color_clicked(self) -> None:
        # Mantém o anel sutil sempre ativo na bolinha de cor única do modo Formas
        self.shape_color_btn.blockSignals(True)
        self.shape_color_btn.setChecked(True)
        self.shape_color_btn.blockSignals(False)
        self.shapeColorClicked.emit()

    def _make_btn(self, *, checkable: bool, size: int, icon_size: int) -> QToolButton:
        btn = QToolButton(self)
        btn.setObjectName("ContextDockBtn")
        btn.setAutoRaise(True)
        btn.setCheckable(checkable)
        btn.setFixedSize(size, size)
        btn.setIconSize(QSize(icon_size, icon_size))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return btn

    def _divider(self, parent: QWidget) -> QFrame:
        line = QFrame(parent)
        line.setObjectName("ContextDockDivider")
        line.setFrameShape(QFrame.Shape.NoFrame)
        line.setFixedSize(26, 1)
        return line

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        norm = mode if mode in ("writing", "eraser", "shapes", "tape") else "hidden"
        self._mode = norm
        self._writing_widget.setVisible(norm == "writing")
        self._eraser_widget.setVisible(norm == "eraser")
        self._shapes_widget.setVisible(norm == "shapes")
        self._tape_widget.setVisible(norm == "tape")
        if norm == "hidden":
            self.hide()
        else:
            self.adjustSize()
            self.show()
            self.raise_()

    def sync_writing_state(
        self,
        *,
        active_tool: str,
        width_preset: str | None,
        quick_colors: list[str],
        quick_slot_indices: tuple[int, ...],
        active_slot_index: int,
        quick_tooltips: list[str] | None = None,
    ) -> None:
        self._active_writing_tool = active_tool
        self._active_width_preset = width_preset or "medium"
        self._quick_slot_indices = quick_slot_indices
        self._quick_slot_colors = list(quick_colors[: len(self.color_swatch_btns)])
        self._active_color_slot = active_slot_index

        for btn, checked in (
            (self.pen_btn, active_tool == "pen"),
            (self.highlighter_btn, active_tool == "highlighter"),
            (self.chalk_btn, active_tool == "chalk"),
        ):
            btn.blockSignals(True)
            btn.setChecked(checked)
            btn.blockSignals(False)

        for pos, btn in enumerate(self.color_swatch_btns):
            slot_idx = self._quick_slot_indices[pos] if pos < len(self._quick_slot_indices) else -1
            btn.blockSignals(True)
            btn.setChecked(slot_idx == active_slot_index)
            btn.blockSignals(False)
            if quick_tooltips is not None and pos < len(quick_tooltips):
                btn.setToolTip(quick_tooltips[pos])

        self._refresh_icons()

    def sync_eraser_state(self, *, size_preset: str, highlighter_only: bool) -> None:
        self._eraser_size = size_preset if size_preset in ERASER_SIZE_ORDER else "medium"
        self._eraser_highlighter_only = bool(highlighter_only)
        for key, btn in self.eraser_size_btns.items():
            btn.blockSignals(True)
            btn.setChecked(key == self._eraser_size)
            btn.blockSignals(False)
        self._update_eraser_mode_tooltip()
        self._refresh_icons()

    def sync_shapes_state(
        self,
        *,
        shape_kind: str,
        width_preset: str | None,
        active_color_hex: str,
    ) -> None:
        self._active_shape_kind = shape_kind if shape_kind in self.shape_btns else SHAPE_AUTO
        self._active_width_preset = width_preset or "medium"
        self._shape_color_hex = active_color_hex
        for kind, btn in self.shape_btns.items():
            btn.blockSignals(True)
            btn.setChecked(kind == self._active_shape_kind)
            btn.blockSignals(False)
        self.shape_color_btn.blockSignals(True)
        self.shape_color_btn.setChecked(True)
        self.shape_color_btn.blockSignals(False)
        self._refresh_icons()

    def sync_tape_state(
        self,
        *,
        width_preset: str,
        active_color_hex: str,
    ) -> None:
        self._tape_width_preset = width_preset if width_preset in TAPE_WIDTH_ORDER else "medium"
        self._tape_color_hex = active_color_hex.lower()
        for key, btn in self.tape_size_btns.items():
            btn.blockSignals(True)
            btn.setChecked(key == self._tape_width_preset)
            btn.blockSignals(False)
        for col_hex, btn in zip(TAPE_COLOR_PRESETS, self.tape_color_btns):
            btn.blockSignals(True)
            btn.setChecked(col_hex.lower() == self._tape_color_hex)
            btn.blockSignals(False)
        self._refresh_icons()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        eff = self.graphicsEffect()
        if isinstance(eff, QGraphicsDropShadowEffect):
            eff.setColor(QColor(0, 0, 0, 56 if p.name in (DARK, BLUE) else 26))
        self._refresh_icons()

    def _update_eraser_mode_tooltip(self) -> None:
        mode_name = (
            i18n.tr("draw.eraser.mode_highlighter_only")
            if self._eraser_highlighter_only
            else i18n.tr("draw.eraser.mode_stroke")
        )
        self.eraser_mode_btn.setToolTip(i18n.tr("draw.eraser.mode_tooltip", mode=mode_name))

    def retranslate_ui(self) -> None:
        self.pen_btn.setToolTip(i18n.tr("draw.tool.pen"))
        self.highlighter_btn.setToolTip(i18n.tr("draw.tool.highlighter"))
        self.chalk_btn.setToolTip(i18n.tr("drawing.tool.chalk"))
        self.thickness_btn.setToolTip(i18n.tr("draw.context.thickness_tooltip"))
        self.custom_color_btn.setToolTip(i18n.tr("draw.context.custom_color_tooltip"))
        self._update_eraser_mode_tooltip()
        self.eraser_options_btn.setToolTip(i18n.tr("draw.eraser.options_tooltip"))
        self.eraser_size_btns["small"].setToolTip(i18n.tr("draw.eraser.size_small"))
        self.eraser_size_btns["medium"].setToolTip(i18n.tr("draw.eraser.size_medium"))
        self.eraser_size_btns["large"].setToolTip(i18n.tr("draw.eraser.size_large"))
        for kind, btn in self.shape_btns.items():
            btn.setToolTip(i18n.tr(SHAPE_I18N_KEYS[kind]))
        self.shape_thickness_btn.setToolTip(i18n.tr("draw.context.thickness_tooltip"))
        self.shape_color_btn.setToolTip(i18n.tr("draw.shape.color_tooltip"))
        for key, btn in self.tape_size_btns.items():
            btn.setToolTip(i18n.tr(TAPE_WIDTH_I18N_KEYS[key]))
        for key, btn in zip(TAPE_COLOR_I18N_KEYS, self.tape_color_btns):
            btn.setToolTip(i18n.tr(key))
        self.tape_custom_color_btn.setToolTip(i18n.tr("draw.tape.color_custom"))
        self.tape_reveal_all_btn.setToolTip(i18n.tr("draw.tape.reveal_all"))
        self.tape_hide_all_btn.setToolTip(i18n.tr("draw.tape.hide_all"))

    def _refresh_icons(self) -> None:
        p = self._palette
        strong = p.text_strong if p else "#1c1c1a"
        muted = p.muted if p else "#686762"
        border = p.border if p else "#d8d6ce"
        is_dark = bool(p and p.name in (DARK, BLUE))
        accent = (
            "#E6F1FF"
            if (p and p.name == BLUE)
            else ("#7B98BA" if (p and p.name == DARK) else (p.accent if p else "#2b5b84"))
        )

        self.pen_btn.setIcon(
            icons.icon(
                "pen",
                accent if self._active_writing_tool == "pen" else strong,
                size=20,
                stroke=1.9,
            )
        )
        self.highlighter_btn.setIcon(
            icons.icon(
                "highlighter",
                accent if self._active_writing_tool == "highlighter" else strong,
                size=20,
                stroke=1.9,
            )
        )
        self.chalk_btn.setIcon(
            icons.icon(
                "chalk",
                accent if self._active_writing_tool == "chalk" else strong,
                size=20,
                stroke=1.9,
            )
        )

        w_idx = (
            WIDTH_PRESET_ORDER.index(self._active_width_preset)
            if self._active_width_preset in WIDTH_PRESET_ORDER
            else 1
        )
        thickness_ic = _thickness_lines_icon(strong, muted, w_idx)
        self.thickness_btn.setIcon(thickness_ic)
        self.shape_thickness_btn.setIcon(thickness_ic)

        for pos, btn in enumerate(self.color_swatch_btns):
            col_hex = (
                self._quick_slot_colors[pos] if pos < len(self._quick_slot_colors) else strong
            )
            btn.setIcon(_swatch_dot_icon(col_hex, border))
        self.custom_color_btn.setIcon(_dashed_plus_icon(muted))

        for kind, btn in self.shape_btns.items():
            btn.setIcon(
                icons.icon(
                    SHAPE_ICON_NAMES[kind],
                    accent if kind == self._active_shape_kind else strong,
                    size=18,
                    stroke=1.8,
                )
            )
        self.shape_color_btn.setIcon(_swatch_dot_icon(self._shape_color_hex, border))

        tape_bar_heights = {"small": 2.5, "medium": 5.5, "large": 11.0}
        for key, btn in self.tape_size_btns.items():
            btn.setIcon(
                _tape_width_bar_icon(
                    tape_bar_heights[key],
                    accent if key == self._tape_width_preset else strong,
                )
            )
        for col_hex, btn in zip(TAPE_COLOR_PRESETS, self.tape_color_btns):
            btn.setIcon(_swatch_dot_icon(col_hex, border))
        self.tape_custom_color_btn.setIcon(_dashed_plus_icon(muted))
        self.tape_reveal_all_btn.setIcon(icons.icon("eye", strong, size=17, stroke=1.8))
        self.tape_hide_all_btn.setIcon(icons.icon("eye_off", strong, size=17, stroke=1.8))

        self.eraser_mode_btn.setIcon(_eraser_mode_dropdown_icon(strong, muted))
        self.eraser_options_btn.setIcon(_eraser_toggles_icon(strong))

        diameters = {"small": 13.0, "medium": 18.0, "large": 23.0}
        for key, btn in self.eraser_size_btns.items():
            btn.setIcon(
                _eraser_size_icon(
                    diameters[key],
                    active=(key == self._eraser_size),
                    ring_color=muted,
                    accent_color=accent,
                    dark=is_dark,
                )
            )
