"""Popovers e controles auxiliares da barra de ferramentas do canvas vetorial."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import icons
from ..drawing_model import (
    DEFAULT_GRID_SPACING,
    GRID_SPACING_PRESETS,
    HIGHLIGHTER_ALPHA,
    PAPER_COLOR_PRESETS,
    PAPER_CREAM_GOODNOTES,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    normalize_background_color,
    normalize_grid_spacing,
)
from ..theme import Palette

BACKGROUND_LABELS = {
    "plain": "Fundo liso",
    "dots": "Fundo pontilhado",
    "lines": "Fundo pautado",
    "grid": "Fundo quadriculado",
}


def _swatch_icon(color_hex: str, border_hex: str | None = None) -> QIcon:
    pm = QPixmap(32, 32)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if border_hex:
        painter.setPen(QPen(QColor(border_hex), 0.9))
    else:
        painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(QRectF(2.2, 2.2, 11.6, 11.6))
    painter.end()
    return QIcon(pm)


def _color_wheel_icon(border_hex: str) -> QIcon:
    """Ícone discreto em anel arco-íris para abrir o seletor de cores HSV."""
    pm = QPixmap(36, 36)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QConicalGradient(9.0, 9.0, 90.0)
    stops = (
        (0.0, "#d46a6a"),
        (1.0 / 6.0, "#d9a24e"),
        (2.0 / 6.0, "#5ba87f"),
        (3.0 / 6.0, "#4ca6b8"),
        (4.0 / 6.0, "#5a82c2"),
        (5.0 / 6.0, "#9672c4"),
        (1.0, "#d46a6a"),
    )
    for pos, hx in stops:
        grad.setColorAt(pos, QColor(hx))

    painter.setPen(QPen(QBrush(grad), 2.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(3.0, 3.0, 12.0, 12.0))

    # Contorno sutil no centro para destacar o anel em ambos os temas
    border_col = QColor(border_hex)
    border_col.setAlpha(150)
    painter.setPen(QPen(border_col, 0.75))
    painter.drawEllipse(QRectF(1.7, 1.7, 14.6, 14.6))

    painter.end()
    return QIcon(pm)


def _width_icon(color_hex: str, width: float, highlighter: bool) -> QIcon:
    pm = QPixmap(48, 36)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = QColor(color_hex)
    if highlighter:
        color.setAlphaF(max(HIGHLIGHTER_ALPHA, 0.45))
    cap = Qt.PenCapStyle.FlatCap if highlighter else Qt.PenCapStyle.RoundCap
    painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, cap))
    painter.drawLine(4, 9, 20, 9)
    painter.end()
    return QIcon(pm)


def _size_dot_icon(color_hex: str, dot_radius: float, border_hex: str) -> QIcon:
    """Ícone circular com ponto central proporcional à espessura (estilo StarNotes)."""
    pm = QPixmap(40, 40)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ring_col = QColor(border_hex)
    ring_col.setAlpha(155)
    painter.setPen(QPen(ring_col, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(2.0, 2.0, 16.0, 16.0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(QPointF(10.0, 10.0), dot_radius, dot_radius)
    painter.end()
    return QIcon(pm)


def _pen_dropdown_icon(pen_color: str, chevron_color: str) -> QIcon:
    """Ícone da caneta (18px) acompanhado de uma setinha sutil indicando o popover de ajustes."""
    pm = QPixmap(52, 36)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen_pm = icons.icon("pen", pen_color, size=18).pixmap(QSize(18, 18))
    painter.drawPixmap(0, 0, pen_pm)
    chev_pen = QPen(
        QColor(chevron_color),
        1.5,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(chev_pen)
    painter.drawLine(QPointF(19.5, 8.2), QPointF(22.0, 10.8))
    painter.drawLine(QPointF(22.0, 10.8), QPointF(24.5, 8.2))
    painter.end()
    return QIcon(pm)


def _widget_contains_global(widget: QWidget, global_pos: QPoint) -> bool:
    if not widget.isVisible():
        return False
    return widget.rect().contains(widget.mapFromGlobal(global_pos))


class _ColorSlotButton(QToolButton):
    """Bolinha de cor da barra flutuante com suporte a duplo clique para editar o slot."""

    doubleClicked = Signal()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def _theme_paper_swatch_icon(border_hex: str) -> QIcon:
    """Ícone de amostra dividida (claro/escuro) para o preset 'Padrão do Tema'."""
    pm = QPixmap(32, 32)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    rect = QRectF(2.2, 2.2, 11.6, 11.6)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(PAPER_LIGHT_DEFAULT))
    painter.drawPie(rect, 90 * 16, 180 * 16)
    painter.setBrush(QColor(PAPER_DARK_DEFAULT))
    painter.drawPie(rect, -90 * 16, 180 * 16)
    painter.setPen(QPen(QColor(border_hex), 0.9))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(rect)
    painter.end()
    return QIcon(pm)


class PageStylePopover(QFrame):
    """Menu flutuante embutido (QFrame filho, sem Qt.Popup) para padrão da folha, espaçamento e cor do papel."""

    patternSelected = Signal(str)       # "plain", "dots", "lines", "grid"
    gridSpacingSelected = Signal(int)   # 32, 48, 64 (px lógicos)
    paperColorSelected = Signal(object) # str | None (None = padrão do tema)
    customColorRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PagePopover")
        self.setFixedWidth(244)
        self._border_hex = "#d8d7d2"
        self._current_pattern = "dots"
        self._current_grid_spacing = DEFAULT_GRID_SPACING
        self._current_paper_color: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        self._title_label = QLabel("Página", self)
        self._title_label.setObjectName("PagePopoverTitle")
        layout.addWidget(self._title_label)

        pat_label = QLabel("Estilo da folha", self)
        pat_label.setObjectName("PenPopoverLabel")
        layout.addWidget(pat_label)

        pat_grid = QGridLayout()
        pat_grid.setContentsMargins(0, 0, 0, 0)
        pat_grid.setSpacing(4)
        self.pattern_btns: dict[str, QToolButton] = {}
        pat_items = (
            ("plain", "Lisa"),
            ("dots", "Pontilhada"),
            ("lines", "Pautada"),
            ("grid", "Quadriculada"),
        )
        for idx, (key, text) in enumerate(pat_items):
            btn = QToolButton(self)
            btn.setObjectName("PenPresetBtn")
            btn.setText(text)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, k=key: self.patternSelected.emit(k))
            self.pattern_btns[key] = btn
            pat_grid.addWidget(btn, idx // 2, idx % 2)
        layout.addLayout(pat_grid)

        spacing_divider = QFrame(self)
        spacing_divider.setObjectName("PenPopoverDivider")
        layout.addWidget(spacing_divider)

        spacing_hdr = QHBoxLayout()
        spacing_hdr.setContentsMargins(0, 0, 0, 0)
        spacing_hdr.setSpacing(6)
        spacing_lbl = QLabel("Espaçamento", self)
        spacing_lbl.setObjectName("PenPopoverLabel")
        self.spacing_value_label = QLabel(f"{DEFAULT_GRID_SPACING} px", self)
        self.spacing_value_label.setObjectName("PenPopoverValue")
        self.spacing_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        spacing_hdr.addWidget(spacing_lbl)
        spacing_hdr.addStretch(1)
        spacing_hdr.addWidget(self.spacing_value_label)
        layout.addLayout(spacing_hdr)

        spacing_row = QHBoxLayout()
        spacing_row.setContentsMargins(0, 0, 0, 0)
        spacing_row.setSpacing(4)
        self.spacing_btns: dict[int, QToolButton] = {}
        for label, spacing_val in GRID_SPACING_PRESETS:
            btn = QToolButton(self)
            btn.setObjectName("PenPresetBtn")
            btn.setText(label)
            btn.setToolTip(f"{label} ({spacing_val} px)")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, s=spacing_val: self.gridSpacingSelected.emit(s))
            self.spacing_btns[spacing_val] = btn
            spacing_row.addWidget(btn, 1)
        layout.addLayout(spacing_row)

        divider = QFrame(self)
        divider.setObjectName("PenPopoverDivider")
        layout.addWidget(divider)

        color_hdr = QHBoxLayout()
        color_hdr.setContentsMargins(0, 0, 0, 0)
        color_hdr.setSpacing(6)
        color_lbl = QLabel("Cor do papel", self)
        color_lbl.setObjectName("PenPopoverLabel")
        self.paper_color_value_label = QLabel("Tema", self)
        self.paper_color_value_label.setObjectName("PenPopoverValue")
        self.paper_color_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        color_hdr.addWidget(color_lbl)
        color_hdr.addStretch(1)
        color_hdr.addWidget(self.paper_color_value_label)
        layout.addLayout(color_hdr)

        swatch_row = QHBoxLayout()
        swatch_row.setContentsMargins(0, 0, 0, 0)
        swatch_row.setSpacing(4)
        self.paper_preset_btns: dict[str, QToolButton] = {}
        preset_tips = {
            "Tema": "Padrão do tema (acompanha claro / escuro)",
            "Creme": f"Papel creme ({PAPER_CREAM_GOODNOTES.upper()})",
            "Branco": f"Branco puro ({PAPER_LIGHT_DEFAULT.upper()})",
            "Escuro": f"Papel escuro ({PAPER_DARK_DEFAULT.upper()})",
        }
        for label, color_val in PAPER_COLOR_PRESETS:
            btn = QToolButton(self)
            btn.setObjectName("DrawToolBtn")
            btn.setAutoRaise(True)
            btn.setCheckable(True)
            btn.setIconSize(QSize(16, 16))
            btn.setToolTip(preset_tips[label])
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, c=color_val: self.paperColorSelected.emit(c))
            self.paper_preset_btns[label] = btn
            swatch_row.addWidget(btn)

        self.custom_color_btn = QToolButton(self)
        self.custom_color_btn.setObjectName("DrawToolBtn")
        self.custom_color_btn.setAutoRaise(True)
        self.custom_color_btn.setCheckable(True)
        self.custom_color_btn.setIconSize(QSize(16, 16))
        self.custom_color_btn.setToolTip("Cor personalizada (#HEX / seletor)")
        self.custom_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.custom_color_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.custom_color_btn.clicked.connect(self.customColorRequested.emit)
        swatch_row.addWidget(self.custom_color_btn)
        swatch_row.addStretch(1)
        layout.addLayout(swatch_row)

        self._refresh_icons()
        self.sync_state(
            self._current_pattern,
            self._current_paper_color,
            grid_spacing=self._current_grid_spacing,
        )

    def _refresh_icons(self) -> None:
        b = self._border_hex
        for label, color_val in PAPER_COLOR_PRESETS:
            btn = self.paper_preset_btns[label]
            if color_val is None:
                btn.setIcon(_theme_paper_swatch_icon(b))
            else:
                btn.setIcon(_swatch_icon(color_val, b))
        self.custom_color_btn.setIcon(_color_wheel_icon(b))

    def apply_theme(self, p: Palette) -> None:
        self._border_hex = p.border
        self._refresh_icons()
        self.update()

    def sync_state(
        self,
        pattern: str,
        paper_color: str | None,
        *,
        grid_spacing: int = DEFAULT_GRID_SPACING,
        is_infinite: bool = False,
    ) -> None:
        self._current_pattern = pattern
        self._current_grid_spacing = normalize_grid_spacing(grid_spacing)
        self._current_paper_color = normalize_background_color(paper_color)
        self._title_label.setText("Quadro Infinito" if is_infinite else "Página")

        for key, btn in self.pattern_btns.items():
            btn.setChecked(key == pattern)

        for spacing_val, btn in self.spacing_btns.items():
            btn.setChecked(spacing_val == self._current_grid_spacing)
        self.spacing_value_label.setText(f"{self._current_grid_spacing} px")

        matched_label: str | None = None
        for label, val in PAPER_COLOR_PRESETS:
            is_match = val == self._current_paper_color
            self.paper_preset_btns[label].setChecked(is_match)
            if is_match:
                matched_label = label

        is_custom = self._current_paper_color is not None and matched_label is None
        self.custom_color_btn.setChecked(is_custom)
        if matched_label is not None:
            self.paper_color_value_label.setText(matched_label)
        elif self._current_paper_color is not None:
            self.paper_color_value_label.setText(self._current_paper_color.upper())
        else:
            self.paper_color_value_label.setText("Tema")
        self.adjustSize()

