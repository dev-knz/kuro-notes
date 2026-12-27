"""Popovers e controles auxiliares da barra de ferramentas do canvas vetorial."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons
from ..drawing_model import (
    DEFAULT_GRID_SPACING,
    GRID_SPACING_PRESETS,
    HIGHLIGHTER_ALPHA,
    PAPER_CHALKBOARD_GREEN,
    PAPER_COLOR_PRESETS,
    PAPER_CREAM_GOODNOTES,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    adaptive_pattern_color,
    normalize_background_color,
    normalize_grid_spacing,
)
from ..theme import DARK, Palette, create_mono_font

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
    """Ícone da caneta (20px) acompanhado de uma setinha sutil indicando o popover de ajustes."""
    return _tool_dropdown_icon("pen", pen_color, chevron_color)


def _chalk_dropdown_icon(chalk_color: str, chevron_color: str) -> QIcon:
    """Ícone do giz (20px) acompanhado de uma setinha sutil indicando o popover de ajustes."""
    return _tool_dropdown_icon("chalk", chalk_color, chevron_color)


def _tool_dropdown_icon(icon_name: str, tool_color: str, chevron_color: str) -> QIcon:
    pm = QPixmap(54, 40)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    tool_pm = icons.icon(icon_name, tool_color, size=20, stroke=1.9).pixmap(QSize(20, 20), 2.0)
    painter.drawPixmap(0, 0, tool_pm)
    chev_pen = QPen(
        QColor(chevron_color),
        1.4,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(chev_pen)
    painter.drawLine(QPointF(21.0, 9.2), QPointF(23.2, 11.4))
    painter.drawLine(QPointF(23.2, 11.4), QPointF(25.4, 9.2))
    painter.end()
    return QIcon(pm)


def _right_padded_icon(icon_name: str, color: str, size: int = 14, right_pad: int = 4) -> QIcon:
    """Ícone com pequeno respiro à direita para botões com texto ao lado."""
    w = size + right_pad
    pm = QPixmap(w * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    icon_pm = icons.icon(icon_name, color, size=size).pixmap(QSize(size, size))
    painter.drawPixmap(0, 0, icon_pm)
    painter.end()
    return QIcon(pm)


def _page_nav_icon(icon_name: str, active_color: str, size: int = 14) -> QIcon:
    """Ícone de navegação de página (< / >) com contraste pleno ativo e ~45% de opacidade quando desabilitado."""
    base_icon = icons.icon(icon_name, active_color, size=size, stroke=2.0)
    normal_pm = base_icon.pixmap(QSize(size, size))

    disabled_pm = QPixmap(normal_pm.size())
    disabled_pm.setDevicePixelRatio(normal_pm.devicePixelRatio())
    disabled_pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(disabled_pm)
    painter.setOpacity(0.45)
    painter.drawPixmap(0, 0, normal_pm)
    painter.end()

    result = QIcon()
    result.addPixmap(normal_pm, QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(normal_pm, QIcon.Mode.Active, QIcon.State.Off)
    result.addPixmap(disabled_pm, QIcon.Mode.Disabled, QIcon.State.Off)
    return result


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


def _pattern_preview_icon(
    pattern: str,
    paper_bg: str,
    pattern_color: str,
    border_hex: str,
) -> QIcon:
    """Desenha uma miniatura vetorial HiDPI do padrão de folha (lisa, pontos, pauta ou grade)."""
    w, h = 76, 34
    pm = QPixmap(w * 2, h * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
    clip_path = QPainterPath()
    clip_path.addRoundedRect(rect, 4.5, 4.5)

    painter.save()
    painter.setClipPath(clip_path)
    painter.fillRect(rect, QColor(paper_bg))

    line_col = QColor(pattern_color)
    if pattern == "dots":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line_col)
        for y in (7.5, 14.0, 20.5, 27.0):
            for x in range(8, w - 5, 8):
                painter.drawEllipse(QPointF(float(x), y), 0.95, 0.95)
    elif pattern == "lines":
        painter.setPen(QPen(line_col, 0.85))
        for y in (8.0, 14.5, 21.0, 27.5):
            painter.drawLine(QPointF(1.5, y), QPointF(w - 1.5, y))
    elif pattern == "grid":
        painter.setPen(QPen(line_col, 0.75))
        for y in (8.5, 17.0, 25.5):
            painter.drawLine(QPointF(1.5, y), QPointF(w - 1.5, y))
        for x in range(10, w - 4, 9):
            painter.drawLine(QPointF(float(x), 1.5), QPointF(float(x), h - 1.5))
    painter.restore()

    painter.setPen(QPen(QColor(border_hex), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(rect, 4.5, 4.5)
    painter.end()
    return QIcon(pm)


def _paper_swatch_icon(
    color_hex: str,
    border_hex: str,
    *,
    selected: bool = False,
    accent_hex: str = "#4F6D8A",
) -> QIcon:
    """Swatch circular de 22px com borda sutil de 1px e anel externo de destaque quando ativo."""
    pm = QPixmap(60, 60)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    if selected:
        painter.setPen(QPen(QColor(accent_hex), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(1.2, 1.2, 27.6, 27.6))

    circle = QRectF(4.0, 4.0, 22.0, 22.0)
    painter.setPen(QPen(QColor(border_hex), 1.0))
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(circle)
    painter.end()
    return QIcon(pm)


def _theme_paper_swatch_icon(
    border_hex: str,
    *,
    selected: bool = False,
    accent_hex: str = "#4F6D8A",
) -> QIcon:
    """Ícone de amostra dividida (claro/escuro) de 22px para o preset 'Padrão do Tema'."""
    pm = QPixmap(60, 60)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    if selected:
        painter.setPen(QPen(QColor(accent_hex), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(1.2, 1.2, 27.6, 27.6))

    rect = QRectF(4.0, 4.0, 22.0, 22.0)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(PAPER_LIGHT_DEFAULT))
    painter.drawPie(rect, 90 * 16, 180 * 16)
    painter.setBrush(QColor(PAPER_DARK_DEFAULT))
    painter.drawPie(rect, -90 * 16, 180 * 16)
    painter.setPen(QPen(QColor(border_hex), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(rect)
    painter.end()
    return QIcon(pm)


def _paper_color_wheel_icon(
    border_hex: str,
    *,
    selected: bool = False,
    accent_hex: str = "#4F6D8A",
) -> QIcon:
    """Swatch arco-íris de 22px para cor personalizada do papel com anel de destaque."""
    pm = QPixmap(60, 60)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    if selected:
        painter.setPen(QPen(QColor(accent_hex), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(1.2, 1.2, 27.6, 27.6))

    grad = QConicalGradient(15.0, 15.0, 90.0)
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

    painter.setPen(QPen(QBrush(grad), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(6.2, 6.2, 17.6, 17.6))

    painter.setPen(QPen(QColor(border_hex), 1.0))
    painter.drawEllipse(QRectF(4.0, 4.0, 22.0, 22.0))
    painter.end()
    return QIcon(pm)


class PageStylePopover(QFrame):
    """Menu flutuante embutido (QFrame filho, sem Qt.Popup) para padrão da folha, espaçamento e cor do papel."""

    patternSelected = Signal(str)       # "plain", "dots", "lines", "grid"
    gridSpacingSelected = Signal(int)   # 32, 48, 64 (px lógicos)
    paperColorSelected = Signal(object) # str | None (None = padrão do tema)
    customColorRequested = Signal()
    clearAnnotationsRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PagePopover")
        self.setFixedWidth(248)
        self._is_dark = False
        self._is_infinite = False
        self._border_hex = "#C8C4BA"
        self._accent_hex = "#4F6D8A"
        self._current_pattern = "dots"
        self._current_grid_spacing = DEFAULT_GRID_SPACING
        self._current_paper_color: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        self._title_label = QLabel(self)
        self._title_label.setObjectName("PagePopoverTitle")
        layout.addWidget(self._title_label)

        self.header_divider = QFrame(self)
        self.header_divider.setObjectName("PagePopoverDivider")
        layout.addWidget(self.header_divider)

        self._pat_section_label = QLabel(self)
        self._pat_section_label.setObjectName("PagePopoverSection")
        layout.addWidget(self._pat_section_label)

        pat_grid = QGridLayout()
        pat_grid.setContentsMargins(0, 0, 0, 0)
        pat_grid.setHorizontalSpacing(8)
        pat_grid.setVerticalSpacing(8)
        self.pattern_btns: dict[str, QToolButton] = {}
        pat_keys = ("plain", "dots", "lines", "grid")
        for idx, key in enumerate(pat_keys):
            btn = QToolButton(self)
            btn.setObjectName("PagePatternCard")
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(76, 34))
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, k=key: self.patternSelected.emit(k))
            self.pattern_btns[key] = btn
            pat_grid.addWidget(btn, idx // 2, idx % 2)
        layout.addLayout(pat_grid)

        spacing_divider = QFrame(self)
        spacing_divider.setObjectName("PagePopoverDivider")
        layout.addWidget(spacing_divider)

        spacing_hdr = QHBoxLayout()
        spacing_hdr.setContentsMargins(0, 0, 0, 0)
        spacing_hdr.setSpacing(6)
        self._spacing_section_label = QLabel(self)
        self._spacing_section_label.setObjectName("PagePopoverSection")
        self.spacing_value_label = QLabel(f"{DEFAULT_GRID_SPACING} px", self)
        self.spacing_value_label.setObjectName("PagePopoverMonoValue")
        self.spacing_value_label.setFont(create_mono_font(pixel_size=11))
        self.spacing_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        spacing_hdr.addWidget(self._spacing_section_label)
        spacing_hdr.addStretch(1)
        spacing_hdr.addWidget(self.spacing_value_label)
        layout.addLayout(spacing_hdr)

        self.spacing_seg_bar = QFrame(self)
        self.spacing_seg_bar.setObjectName("PageSegmentBar")
        seg_layout = QHBoxLayout(self.spacing_seg_bar)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)
        self.spacing_btns: dict[int, QPushButton] = {}
        for _label, spacing_val in GRID_SPACING_PRESETS:
            btn = QPushButton("", self.spacing_seg_bar)
            btn.setObjectName("PageSegmentBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, s=spacing_val: self.gridSpacingSelected.emit(s))
            self.spacing_btns[spacing_val] = btn
            seg_layout.addWidget(btn, 1)
        layout.addWidget(self.spacing_seg_bar)

        divider = QFrame(self)
        divider.setObjectName("PagePopoverDivider")
        layout.addWidget(divider)

        color_hdr = QHBoxLayout()
        color_hdr.setContentsMargins(0, 0, 0, 0)
        color_hdr.setSpacing(6)
        self._color_section_label = QLabel(self)
        self._color_section_label.setObjectName("PagePopoverSection")
        self.paper_color_value_label = QLabel(self)
        self.paper_color_value_label.setObjectName("PagePopoverMonoValue")
        self.paper_color_value_label.setFont(create_mono_font(pixel_size=11))
        self.paper_color_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        color_hdr.addWidget(self._color_section_label)
        color_hdr.addStretch(1)
        color_hdr.addWidget(self.paper_color_value_label)
        layout.addLayout(color_hdr)

        swatch_row = QHBoxLayout()
        swatch_row.setContentsMargins(0, 0, 0, 0)
        swatch_row.setSpacing(6)
        self.paper_preset_btns: dict[str, QToolButton] = {}
        for label, color_val in PAPER_COLOR_PRESETS:
            btn = QToolButton(self)
            btn.setObjectName("PageSwatchBtn")
            btn.setCheckable(True)
            btn.setFixedSize(30, 30)
            btn.setIconSize(QSize(30, 30))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, c=color_val: self.paperColorSelected.emit(c))
            self.paper_preset_btns[label] = btn
            swatch_row.addWidget(btn)

        self.custom_color_btn = QToolButton(self)
        self.custom_color_btn.setObjectName("PageSwatchBtn")
        self.custom_color_btn.setCheckable(True)
        self.custom_color_btn.setFixedSize(30, 30)
        self.custom_color_btn.setIconSize(QSize(30, 30))
        self.custom_color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.custom_color_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.custom_color_btn.clicked.connect(self.customColorRequested.emit)
        swatch_row.addWidget(self.custom_color_btn)
        swatch_row.addStretch(1)
        layout.addLayout(swatch_row)

        self._clear_divider = QFrame(self)
        self._clear_divider.setObjectName("ContextDockDivider")
        self._clear_divider.setFrameShape(QFrame.Shape.NoFrame)
        self._clear_divider.setFixedHeight(1)
        layout.addWidget(self._clear_divider)

        self.clear_annotations_btn = QPushButton("", self)
        self.clear_annotations_btn.setObjectName("PageClearAnnotationsBtn")
        self.clear_annotations_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_annotations_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_annotations_btn.setEnabled(False)
        self.clear_annotations_btn.clicked.connect(self.clearAnnotationsRequested.emit)
        layout.addWidget(self.clear_annotations_btn)

        self.retranslate_ui()
        self.sync_state(
            self._current_pattern,
            self._current_paper_color,
            grid_spacing=self._current_grid_spacing,
        )

    def set_clear_annotations_enabled(self, enabled: bool, *, tooltip: str = "") -> None:
        self.clear_annotations_btn.setEnabled(bool(enabled))
        self.clear_annotations_btn.setToolTip(tooltip)

    def retranslate_ui(self) -> None:
        self._title_label.setText(
            i18n.tr("page.title_infinite") if self._is_infinite else i18n.tr("page.title")
        )
        self._pat_section_label.setText(i18n.tr("page.section.style"))
        for key, btn in self.pattern_btns.items():
            btn.setText(i18n.tr(f"page.pattern.{key}"))

        self._spacing_section_label.setText(i18n.tr("page.section.spacing"))
        spacing_key_map = {32: "narrow", 48: "default", 64: "wide"}
        for spacing_val, btn in self.spacing_btns.items():
            lbl = i18n.tr(f"page.spacing.{spacing_key_map.get(spacing_val, 'default')}")
            btn.setText(lbl)
            btn.setToolTip(f"{lbl} ({spacing_val} px)")

        self._color_section_label.setText(i18n.tr("page.section.paper_color"))
        self.clear_annotations_btn.setText(i18n.tr("draw.action.clear_all_annotations"))
        preset_tips = {
            "Tema": i18n.tr("page.color.theme_tooltip"),
            "Creme": i18n.tr("page.color.cream_tooltip", hex=PAPER_CREAM_GOODNOTES.upper()),
            "Branco": i18n.tr("page.color.white_tooltip", hex=PAPER_LIGHT_DEFAULT.upper()),
            "Escuro": i18n.tr("page.color.dark_tooltip", hex=PAPER_DARK_DEFAULT.upper()),
            "Lousa": i18n.tr("page.color.chalkboard_tooltip", hex=PAPER_CHALKBOARD_GREEN.upper()),
        }
        for label, btn in self.paper_preset_btns.items():
            if label in preset_tips:
                btn.setToolTip(preset_tips[label])
        self.custom_color_btn.setToolTip(i18n.tr("page.color.custom_tooltip"))
        if self._current_paper_color is None:
            self.paper_color_value_label.setText(i18n.tr("page.color.theme"))
        self.adjustSize()

    def _effective_preview_paper(self) -> str:
        if self._current_paper_color is not None:
            return self._current_paper_color
        return PAPER_DARK_DEFAULT if self._is_dark else PAPER_LIGHT_DEFAULT

    def _refresh_icons(self) -> None:
        border = self._border_hex
        accent = self._accent_hex

        paper_bg = self._effective_preview_paper()
        pat_color = adaptive_pattern_color(paper_bg)
        for key, btn in self.pattern_btns.items():
            btn.setIcon(_pattern_preview_icon(key, paper_bg, pat_color, border))

        matched_label: str | None = None
        for label, color_val in PAPER_COLOR_PRESETS:
            is_selected = color_val == self._current_paper_color
            if is_selected:
                matched_label = label
            btn = self.paper_preset_btns[label]
            if color_val is None:
                btn.setIcon(_theme_paper_swatch_icon(border, selected=is_selected, accent_hex=accent))
            else:
                btn.setIcon(_paper_swatch_icon(color_val, border, selected=is_selected, accent_hex=accent))

        is_custom = self._current_paper_color is not None and matched_label is None
        self.custom_color_btn.setIcon(
            _paper_color_wheel_icon(border, selected=is_custom, accent_hex=accent)
        )

    def apply_theme(self, p: Palette) -> None:
        self._is_dark = p.name == DARK
        self._border_hex = "#4A5162" if self._is_dark else "#C8C4BA"
        self._accent_hex = "#7B98BA" if self._is_dark else "#4F6D8A"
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
        self._is_infinite = bool(is_infinite)
        self._current_grid_spacing = normalize_grid_spacing(grid_spacing)
        self._current_paper_color = normalize_background_color(paper_color)
        self._title_label.setText(
            i18n.tr("page.title_infinite") if self._is_infinite else i18n.tr("page.title")
        )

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
        if self._current_paper_color is not None:
            self.paper_color_value_label.setText(self._current_paper_color.upper())
        else:
            self.paper_color_value_label.setText(i18n.tr("page.color.theme"))
        self._refresh_icons()
        self.adjustSize()

