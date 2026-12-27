"""Widget nativo de grafo interativo (Local e Global) em QGraphicsView."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .graph_layout import compute_layout, step_layout
from .link_index import (
    NODE_TYPE_DRAWING,
    NODE_TYPE_PDF,
    NODE_TYPE_UNRESOLVED,
    GraphData,
    GraphNode,
    LinkIndex,
)
from .theme import BLUE, LIGHT, PALETTES, Palette, is_dark_theme

MODE_LOCAL = "local"
MODE_GLOBAL = "global"

_GRAPH_FONT_FAMILIES = [
    "Iosevka Nerd Font",
    "Iosevka",
    "JetBrains Mono",
    "Consolas",
    "monospace",
]


def _graph_label_font(pixel_size: int = 11) -> QFont:
    font = QFont()
    font.setFamilies(_GRAPH_FONT_FAMILIES)
    font.setPixelSize(pixel_size)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def _truncate_label(text: str, max_len: int = 20) -> str:
    clean = (text or "").strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3].rstrip() + "..."


class _GraphColors:
    """Paleta de renderização do grafo derivada do tema ativo."""

    def __init__(self, p: Palette) -> None:
        is_blue = p.name == BLUE
        is_dark = is_dark_theme(p)

        self.bg = QColor(p.editor_bg)
        self.accent = QColor(p.accent)
        if is_blue:
            self.node_md = QColor("#C6D8EE")
            self.node_pdf = QColor("#8EB5E0")
            self.node_drawing = QColor("#A9C7E8")
            self.node_ghost = QColor("#7C98BA")
            self.node_border = QColor("#1E304A")
            self.edge = QColor("#7CA0C9")
            self.edge.setAlphaF(0.28)
            self.edge_hi = QColor("#9AC5F4")
            self.edge_hi.setAlphaF(0.88)
            self.label = QColor("#D5E4F7")
            self.label_muted = QColor("#8CA8CB")
        elif is_dark:
            self.node_md = QColor("#C8CED8")
            self.node_pdf = QColor("#98A6BA")
            self.node_drawing = QColor("#ADB8C8")
            self.node_ghost = QColor("#6E7786")
            self.node_border = QColor("#1E2128")
            self.edge = QColor("#8A94A6")
            self.edge.setAlphaF(0.26)
            self.edge_hi = QColor("#DCE2EC")
            self.edge_hi.setAlphaF(0.85)
            self.label = QColor("#D6DCE6")
            self.label_muted = QColor("#8891A0")
        else:
            self.node_md = QColor("#353942")
            self.node_pdf = QColor("#4A5D73")
            self.node_drawing = QColor("#545B66")
            self.node_ghost = QColor("#8E8C84")
            self.node_border = QColor("#F7F6F2")
            self.edge = QColor("#6B6A64")
            self.edge.setAlphaF(0.26)
            self.edge_hi = QColor("#2B5B84")
            self.edge_hi.setAlphaF(0.85)
            self.label = QColor("#2B2D33")
            self.label_muted = QColor("#74726A")


class _EdgeItem(QGraphicsLineItem):
    def __init__(self, source_id: str, target_id: str, colors: _GraphColors) -> None:
        super().__init__()
        self.source_id = source_id
        self.target_id = target_id
        self._colors = colors
        self._highlighted = False
        self._dimmed = False
        self.setZValue(1.0)
        self._update_pen()

    def set_colors(self, colors: _GraphColors) -> None:
        self._colors = colors
        self._update_pen()

    def set_highlight_state(self, highlighted: bool, dimmed: bool) -> None:
        if self._highlighted == highlighted and self._dimmed == dimmed:
            return
        self._highlighted = highlighted
        self._dimmed = dimmed
        self._update_pen()

    def _update_pen(self) -> None:
        if self._highlighted:
            pen = QPen(self._colors.edge_hi, 1.45)
        elif self._dimmed:
            col = QColor(self._colors.edge)
            col.setAlphaF(0.07)
            pen = QPen(col, 0.9)
        else:
            pen = QPen(self._colors.edge, 1.0)
        pen.setCosmetic(True)
        self.setPen(pen)


class _NodeItem(QGraphicsItem):
    def __init__(
        self,
        node: GraphNode,
        degree: int,
        is_center: bool,
        colors: _GraphColors,
        callbacks: dict[str, Callable],
    ) -> None:
        super().__init__()
        self.node = node
        self.node_id = node.node_id
        self.degree = degree
        self.is_center = is_center
        self._colors = colors
        self._callbacks = callbacks

        self._radius = min(13.0, 5.5 + math.sqrt(max(0, degree)) * 2.1) + (2.0 if is_center else 0.0)
        self._hovered = False
        self._neighbor = False
        self._dimmed = False
        self._dragging = False
        self._zoom_level = 1.0
        self._label_text = _truncate_label(node.title, 20)
        self._full_label = (node.title or "").strip()
        self._font = _graph_label_font(11)

        self.setAcceptHoverEvents(True)
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(4.0 if is_center else 2.0)
        self.setToolTip(self._full_label)

    def set_colors(self, colors: _GraphColors) -> None:
        self._colors = colors
        self.update()

    def set_zoom_level(self, zoom: float) -> None:
        if abs(self._zoom_level - zoom) > 0.03:
            self._zoom_level = zoom
            self.update()

    def set_highlight_state(self, hovered: bool, neighbor: bool, dimmed: bool) -> None:
        if self._hovered == hovered and self._neighbor == neighbor and self._dimmed == dimmed:
            return
        self._hovered = hovered
        self._neighbor = neighbor
        self._dimmed = dimmed
        self.setZValue(10.0 if hovered else (4.5 if self.is_center else (3.0 if neighbor else 2.0)))
        self.update()

    def boundingRect(self) -> QRectF:
        r = self._radius + 4.0
        half_w = 120.0 if self._hovered else 82.0
        return QRectF(-max(r, half_w), -r, max(r, half_w) * 2.0, r * 2.0 + 22.0)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        hit_r = max(self._radius + 4.0, 11.0)
        path.addEllipse(QPointF(0.0, 0.0), hit_r, hit_r)
        return path

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ARG002
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._dimmed:
            painter.setOpacity(0.22)

        r = self._radius + (1.2 if self._hovered else 0.0)
        kind = self.node.node_type

        if self.is_center:
            fill = self._colors.accent
        elif kind == NODE_TYPE_PDF:
            fill = self._colors.node_pdf
        elif kind == NODE_TYPE_DRAWING:
            fill = self._colors.node_drawing
        elif kind == NODE_TYPE_UNRESOLVED:
            fill = self._colors.node_ghost
        else:
            fill = self._colors.node_md

        # Desenho do nó diferenciado por tipo (forma nítida sem borda pesada)
        if kind == NODE_TYPE_UNRESOLVED:
            pen = QPen(fill, 1.25, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QBrush(self._colors.bg))
            painter.drawEllipse(QPointF(0.0, 0.0), r, r)
        elif kind == NODE_TYPE_PDF:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(fill))
            rect = QRectF(-r * 0.90, -r * 0.90, r * 1.80, r * 1.80)
            painter.drawRoundedRect(rect, 2.4, 2.4)
        elif kind == NODE_TYPE_DRAWING:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(fill))
            d = r * 1.12
            poly = QPolygonF(
                [QPointF(0.0, -d), QPointF(d, 0.0), QPointF(0.0, d), QPointF(-d, 0.0)]
            )
            painter.drawPolygon(poly)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(fill))
            painter.drawEllipse(QPointF(0.0, 0.0), r, r)

        # Único anel hairline fino para nó central ou hover (sem duplo halo)
        if self.is_center or self._hovered:
            ring_col = QColor(self._colors.accent)
            ring_col.setAlphaF(0.55 if self._hovered else 0.36)
            ring_pen = QPen(ring_col, 1.0)
            ring_pen.setCosmetic(True)
            painter.setPen(ring_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0.0, 0.0), r + 3.2, r + 3.2)

        # Rótulo com fade suave em zoom afastado; exibe nome completo no hover
        show_label = self._hovered or self.is_center or self._neighbor or self._zoom_level >= 0.40
        if show_label:
            label_alpha = 1.0
            if not (self._hovered or self.is_center or self._neighbor):
                if self._zoom_level < 0.78:
                    t_fade = max(0.0, min(1.0, (self._zoom_level - 0.40) / 0.38))
                    label_alpha = 0.28 + 0.56 * t_fade
                else:
                    label_alpha = 0.86
            if label_alpha > 0.05:
                col = QColor(
                    self._colors.label
                    if (self._hovered or self.is_center or kind != NODE_TYPE_UNRESOLVED)
                    else self._colors.label_muted
                )
                col.setAlphaF(col.alphaF() * label_alpha)
                painter.setPen(col)
                painter.setFont(self._font)
                shown_text = self._full_label if self._hovered else self._label_text
                half_w = 116.0 if self._hovered else 78.0
                label_rect = QRectF(-half_w, r + 4.0, half_w * 2.0, 16.0)
                painter.drawText(
                    label_rect,
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    shown_text,
                )

        painter.restore()

    def hoverEnterEvent(self, event) -> None:
        self._callbacks["on_hover"](self.node_id)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self._callbacks["on_hover"](None)
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
                node = self.node
                cb = self._callbacks["on_open"]
                QTimer.singleShot(0, lambda: cb(node))
                event.accept()
                return
            self._dragging = True
            self._callbacks["on_drag_start"](self.node_id)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging:
            self._dragging = False
            self._callbacks["on_drag_end"](self.node_id)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            node = self.node
            cb = self._callbacks["on_open"]
            QTimer.singleShot(0, lambda: cb(node))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        self._callbacks["on_context_menu"](self.node, event.screenPos())
        event.accept()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and self._dragging:
            pt: QPointF = value
            self._callbacks["on_drag_move"](self.node_id, pt.x(), pt.y())
        return super().itemChange(change, value)


class _GraphCanvas(QGraphicsView):
    """Viewport QGraphicsView com pan, zoom centrado no cursor e atalhos F / R."""

    fitRequested = Signal()
    relayoutRequested = Signal()
    zoomChanged = Signal(float)

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setObjectName("GraphCanvas")
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(0, 0)
        self._zoom = 1.0

    def sizeHint(self) -> QSize:
        return QSize(220, 220)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)

    @property
    def zoom_level(self) -> float:
        return self._zoom

    def set_zoom_level(self, factor: float) -> None:
        self._zoom = max(0.18, min(4.0, factor))
        self.zoomChanged.emit(self._zoom)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        step = 1.14 if delta > 0 else (1.0 / 1.14)
        new_zoom = self._zoom * step
        if new_zoom < 0.18 or new_zoom > 4.0:
            event.accept()
            return
        self.scale(step, step)
        self._zoom = new_zoom
        self.zoomChanged.emit(self._zoom)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_F and not event.modifiers():
            self.fitRequested.emit()
            event.accept()
            return
        if key == Qt.Key.Key_R and not event.modifiers():
            self.relayoutRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class GraphView(QWidget):
    """Widget interativo de Grafo (Local / Global) com barra flutuante e modo preview."""

    nodeOpenRequested = Signal(str)
    nodeOpenToSideRequested = Signal(str)
    ghostCreateRequested = Signal(str, str)
    expandToTabRequested = Signal()
    expandToSideRequested = Signal()
    modeChanged = Signal(str)

    def __init__(self, preview: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("GraphViewPreview" if preview else "GraphView")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(0)
        self._preview = bool(preview)
        self._palette: Palette = PALETTES[LIGHT]
        self._colors = _GraphColors(self._palette)

        self._index: LinkIndex | None = None
        self._mode: str = MODE_LOCAL
        self._center_id: str | None = None
        self._depth: int = 1
        self._show_orphans: bool = True
        self._show_unresolved: bool = True
        self._filter_text: str = ""
        self._locked: bool = False

        self._graph_data = GraphData(nodes=[], edges=[])
        self._positions: dict[str, tuple[float, float]] = {}
        self._node_items: dict[str, _NodeItem] = {}
        self._edge_items: list[_EdgeItem] = []
        self._neighbors: dict[str, set[str]] = {}
        self._hovered_id: str | None = None
        self._dragged_id: str | None = None

        self._scene = QGraphicsScene(self)
        self._canvas = _GraphCanvas(self._scene, self)
        self._canvas.fitRequested.connect(self.fit_to_graph)
        self._canvas.relayoutRequested.connect(self.relayout)
        self._canvas.zoomChanged.connect(self._on_zoom_changed)

        self._relax_timer = QTimer(self)
        self._relax_timer.setInterval(30)
        self._relax_timer.timeout.connect(self._on_relax_step)
        self._relax_ticks = 0

        self._build_ui()
        self.apply_theme(self._palette)
        self.retranslate_ui()

    # ------------------------------------------------------------------ #
    # Construção de UI                                                   #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        if self._preview:
            self._header = QFrame(self)
            self._header.setObjectName("GraphPreviewHeader")
            h_lay = QHBoxLayout(self._header)
            h_lay.setContentsMargins(8, 4, 6, 4)
            h_lay.setSpacing(4)

            self._preview_title = QLabel(self._header)
            self._preview_title.setObjectName("GraphPreviewTitle")
            h_lay.addWidget(self._preview_title)
            h_lay.addStretch(1)

            self._expand_tab_btn = QToolButton(self._header)
            self._expand_tab_btn.setObjectName("GraphIconBtn")
            self._expand_tab_btn.setAutoRaise(True)
            self._expand_tab_btn.setFixedSize(22, 22)
            self._expand_tab_btn.clicked.connect(self.expandToTabRequested)
            h_lay.addWidget(self._expand_tab_btn)

            self._expand_side_btn = QToolButton(self._header)
            self._expand_side_btn.setObjectName("GraphIconBtn")
            self._expand_side_btn.setAutoRaise(True)
            self._expand_side_btn.setFixedSize(22, 22)
            self._expand_side_btn.clicked.connect(self.expandToSideRequested)
            h_lay.addWidget(self._expand_side_btn)

            root.addWidget(self._header)
        else:
            self._toolbar = QFrame(self)
            self._toolbar.setObjectName("GraphControlBar")
            t_lay = QHBoxLayout(self._toolbar)
            t_lay.setContentsMargins(14, 4, 12, 4)
            t_lay.setSpacing(10)

            # Abas planas Local / Global (mesma linguagem silenciosa da TopBar)
            self._local_btn = QPushButton(self._toolbar)
            self._local_btn.setObjectName("GraphModeTab")
            self._local_btn.setCheckable(True)
            self._local_btn.setChecked(True)
            self._local_btn.setFlat(True)
            self._local_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self._local_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._local_btn.clicked.connect(lambda: self.set_mode(MODE_LOCAL))
            t_lay.addWidget(self._local_btn)

            self._global_btn = QPushButton(self._toolbar)
            self._global_btn.setObjectName("GraphModeTab")
            self._global_btn.setCheckable(True)
            self._global_btn.setFlat(True)
            self._global_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self._global_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._global_btn.clicked.connect(lambda: self.set_mode(MODE_GLOBAL))
            t_lay.addWidget(self._global_btn)

            t_lay.addStretch(1)

            # Campo de busca plano compacto
            self._filter_edit = QLineEdit(self._toolbar)
            self._filter_edit.setObjectName("GraphFilterInput")
            self._filter_edit.setClearButtonEnabled(True)
            self._filter_edit.setFixedWidth(175)
            self._filter_edit.textChanged.connect(self._on_filter_text_changed)
            t_lay.addWidget(self._filter_edit)

            # Botão de filtros/ajustes (sliders) -> abre popover limpo
            self._filters_btn = QToolButton(self._toolbar)
            self._filters_btn.setObjectName("GraphGhostIconBtn")
            self._filters_btn.setAutoRaise(True)
            self._filters_btn.setFixedSize(26, 26)
            self._filters_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._filters_btn.clicked.connect(self._toggle_filters_popover)
            t_lay.addWidget(self._filters_btn)

            # Ação rápida Fit (apenas ícone discreto)
            self._fit_btn = QToolButton(self._toolbar)
            self._fit_btn.setObjectName("GraphGhostIconBtn")
            self._fit_btn.setAutoRaise(True)
            self._fit_btn.setFixedSize(26, 26)
            self._fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._fit_btn.clicked.connect(self.fit_to_graph)
            t_lay.addWidget(self._fit_btn)

            # Popover limpo com Depth, Orphans, Unresolved e Pin
            self._filters_popover = QFrame(
                self,
                Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint,
            )
            self._filters_popover.setObjectName("GraphFilterPopover")
            pop_lay = QVBoxLayout(self._filters_popover)
            pop_lay.setContentsMargins(10, 8, 10, 8)
            pop_lay.setSpacing(6)

            self._depth_wrap = QWidget(self._filters_popover)
            d_lay = QHBoxLayout(self._depth_wrap)
            d_lay.setContentsMargins(0, 0, 0, 2)
            d_lay.setSpacing(4)
            self._depth_label = QLabel(self._depth_wrap)
            self._depth_label.setObjectName("GraphBarLabel")
            d_lay.addWidget(self._depth_label)
            d_lay.addStretch(1)

            self._depth_btns: dict[int, QPushButton] = {}
            for d in (1, 2, 3):
                btn = QPushButton(str(d), self._depth_wrap)
                btn.setObjectName("GraphDepthBtn")
                btn.setCheckable(True)
                btn.setChecked(d == 1)
                btn.setFixedSize(24, 22)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _c=False, depth=d: self.set_depth(depth))
                d_lay.addWidget(btn)
                self._depth_btns[d] = btn
            pop_lay.addWidget(self._depth_wrap)

            self._orphans_btn = QPushButton(self._filters_popover)
            self._orphans_btn.setObjectName("GraphPopoverToggle")
            self._orphans_btn.setCheckable(True)
            self._orphans_btn.setChecked(True)
            self._orphans_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._orphans_btn.toggled.connect(self.set_show_orphans)
            pop_lay.addWidget(self._orphans_btn)

            self._unresolved_btn = QPushButton(self._filters_popover)
            self._unresolved_btn.setObjectName("GraphPopoverToggle")
            self._unresolved_btn.setCheckable(True)
            self._unresolved_btn.setChecked(True)
            self._unresolved_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._unresolved_btn.toggled.connect(self.set_show_unresolved)
            pop_lay.addWidget(self._unresolved_btn)

            self._lock_btn = QPushButton(self._filters_popover)
            self._lock_btn.setObjectName("GraphPopoverToggle")
            self._lock_btn.setCheckable(True)
            self._lock_btn.setChecked(False)
            self._lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._lock_btn.toggled.connect(self.set_locked)
            pop_lay.addWidget(self._lock_btn)

            root.addWidget(self._toolbar)

        # Viewport + rótulo de estado vazio / dica isolada sobrepostos
        self._canvas_wrap = QWidget(self)
        c_lay = QVBoxLayout(self._canvas_wrap)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(0)
        c_lay.addWidget(self._canvas, 1)

        self._empty_label = QLabel(self._canvas_wrap)
        self._empty_label.setObjectName("GraphEmptyLabel")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._empty_label.hide()

        self._isolated_hint_label = QLabel(self._canvas_wrap)
        self._isolated_hint_label.setObjectName("GraphIsolatedHint")
        self._isolated_hint_label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
        self._isolated_hint_label.setWordWrap(True)
        self._isolated_hint_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._isolated_hint_label.hide()

        root.addWidget(self._canvas_wrap, 1)

    def _toggle_filters_popover(self) -> None:
        if self._preview:
            return
        if self._filters_popover.isVisible():
            self._filters_popover.hide()
            return
        self._filters_popover.adjustSize()
        pos = self._filters_btn.mapToGlobal(self._filters_btn.rect().bottomRight())
        pop_w = self._filters_popover.sizeHint().width()
        self._filters_popover.move(pos.x() - pop_w, pos.y() + 4)
        self._filters_popover.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        rect = self._canvas_wrap.rect()
        self._empty_label.setGeometry(rect.adjusted(16, 16, -16, -16))
        self._isolated_hint_label.setGeometry(rect.adjusted(20, 0, -20, -22))
        if self._preview and self._node_items:
            self.fit_to_graph()

    # ------------------------------------------------------------------ #
    # Propriedades e API pública                                         #
    # ------------------------------------------------------------------ #

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def center_node_id(self) -> str | None:
        return self._center_id

    @property
    def depth(self) -> int:
        return self._depth

    @property
    def show_orphans(self) -> bool:
        return self._show_orphans

    @property
    def show_unresolved(self) -> bool:
        return self._show_unresolved

    @property
    def filter_text(self) -> str:
        return self._filter_text

    @property
    def is_locked(self) -> bool:
        return self._locked

    @property
    def node_ids(self) -> list[str]:
        return list(self._node_items.keys())

    @property
    def edge_count(self) -> int:
        return len(self._edge_items)

    def set_index(self, index: LinkIndex | None) -> None:
        self._index = index
        self.refresh(recompute_layout=True)

    def set_index_and_center(
        self,
        index: LinkIndex | None,
        center_id: str | None,
        *,
        force: bool = False,
    ) -> None:
        self._index = index
        if not self._locked or force:
            self._center_id = center_id
        self.refresh(recompute_layout=True)

    def set_mode(self, mode: str) -> None:
        norm = MODE_GLOBAL if mode == MODE_GLOBAL else MODE_LOCAL
        if self._preview:
            norm = MODE_LOCAL
        changed = norm != self._mode
        self._mode = norm
        if not self._preview:
            self._local_btn.blockSignals(True)
            self._global_btn.blockSignals(True)
            self._local_btn.setChecked(norm == MODE_LOCAL)
            self._global_btn.setChecked(norm == MODE_GLOBAL)
            self._local_btn.blockSignals(False)
            self._global_btn.blockSignals(False)
            self._depth_wrap.setVisible(norm == MODE_LOCAL)
            self._lock_btn.setVisible(norm == MODE_LOCAL)
            self._orphans_btn.setVisible(norm == MODE_GLOBAL)
        self.refresh(recompute_layout=True)
        if changed:
            self.modeChanged.emit(norm)

    def set_center_node(self, node_id: str | None, *, force: bool = False) -> None:
        if self._locked and not force:
            return
        if node_id == self._center_id and self._node_items:
            return
        self._center_id = node_id
        if self._mode == MODE_LOCAL:
            self.refresh(recompute_layout=True)
        else:
            # No modo global apenas atualiza o destaque do nó ativo
            self.refresh(recompute_layout=False)

    def set_depth(self, depth: int) -> None:
        clamped = max(1, min(3, int(depth)))
        self._depth = clamped
        if not self._preview:
            for d, btn in self._depth_btns.items():
                btn.blockSignals(True)
                btn.setChecked(d == clamped)
                btn.blockSignals(False)
        if self._mode == MODE_LOCAL:
            self.refresh(recompute_layout=True)

    def set_filter(self, text: str) -> None:
        clean = (text or "").strip()
        self._filter_text = clean
        if not self._preview and self._filter_edit.text() != clean:
            self._filter_edit.blockSignals(True)
            self._filter_edit.setText(clean)
            self._filter_edit.blockSignals(False)
        self.refresh(recompute_layout=True)

    def set_show_orphans(self, show: bool) -> None:
        val = bool(show)
        self._show_orphans = val
        if not self._preview and self._orphans_btn.isChecked() != val:
            self._orphans_btn.blockSignals(True)
            self._orphans_btn.setChecked(val)
            self._orphans_btn.blockSignals(False)
        self.refresh(recompute_layout=True)

    def set_show_unresolved(self, show: bool) -> None:
        val = bool(show)
        self._show_unresolved = val
        if not self._preview and self._unresolved_btn.isChecked() != val:
            self._unresolved_btn.blockSignals(True)
            self._unresolved_btn.setChecked(val)
            self._unresolved_btn.blockSignals(False)
        self.refresh(recompute_layout=True)

    def set_locked(self, locked: bool) -> None:
        val = bool(locked)
        self._locked = val
        if not self._preview and self._lock_btn.isChecked() != val:
            self._lock_btn.blockSignals(True)
            self._lock_btn.setChecked(val)
            self._lock_btn.blockSignals(False)

    def _on_filter_text_changed(self, text: str) -> None:
        self._filter_text = (text or "").strip()
        self.refresh(recompute_layout=True)

    # ------------------------------------------------------------------ #
    # Construção de cena e layout                                        #
    # ------------------------------------------------------------------ #

    def _query_graph_data(self) -> GraphData:
        if self._index is None:
            return GraphData(nodes=[], edges=[])
        raw = self._filter_text.strip()
        tag_filter: str | None = None
        search_query = ""
        if raw.startswith("#") and len(raw) > 1:
            tag_filter = raw[1:].strip()
        elif raw:
            search_query = raw

        if self._mode == MODE_LOCAL:
            if not self._center_id:
                return GraphData(nodes=[], edges=[])
            return self._index.local_subgraph(
                self._center_id,
                depth=1 if self._preview else self._depth,
                include_unresolved=self._show_unresolved,
                include_orphans=False,
                tag_filter=tag_filter,
                search_query=search_query,
            )
        return self._index.global_graph(
            include_unresolved=self._show_unresolved,
            include_orphans=self._show_orphans,
            tag_filter=tag_filter,
            search_query=search_query,
        )

    def refresh(self, *, recompute_layout: bool = True) -> None:
        self._relax_timer.stop()
        self._hovered_id = None
        self._dragged_id = None

        data = self._query_graph_data()
        self._graph_data = data
        self._scene.clear()
        self._node_items.clear()
        self._edge_items.clear()
        self._neighbors.clear()

        if not data.nodes:
            self._positions.clear()
            self._isolated_hint_label.hide()
            self._update_empty_label()
            return

        self._empty_label.hide()
        show_isolated = (
            not self._preview
            and self._mode == MODE_LOCAL
            and len(data.nodes) == 1
            and len(data.edges) == 0
        )
        if show_isolated:
            self._isolated_hint_label.setText(i18n.tr("graph.isolated_hint"))
            self._isolated_hint_label.setGeometry(self._canvas_wrap.rect().adjusted(20, 0, -20, -22))
            self._isolated_hint_label.show()
        else:
            self._isolated_hint_label.hide()

        node_ids = [n.node_id for n in data.nodes]
        edges = [(e.source, e.target) for e in data.edges]
        degree: dict[str, int] = {nid: 0 for nid in node_ids}
        for nid in node_ids:
            self._neighbors[nid] = set()
        for src, dst in edges:
            if src in degree and dst in degree:
                degree[src] += 1
                degree[dst] += 1
                self._neighbors[src].add(dst)
                self._neighbors[dst].add(src)

        if recompute_layout or not set(node_ids).issubset(self._positions.keys()):
            center = data.center_id if self._mode == MODE_LOCAL else None
            area_scale = 0.72 if self._preview else (1.0 if self._mode == MODE_LOCAL else 1.25)
            self._positions = compute_layout(
                node_ids,
                edges,
                center_id=center,
                area_scale=area_scale,
            )

        # Arestas primeiro (Z=1)
        for src, dst in edges:
            if src not in self._positions or dst not in self._positions:
                continue
            edge_item = _EdgeItem(src, dst, self._colors)
            p1 = self._positions[src]
            p2 = self._positions[dst]
            edge_item.setLine(p1[0], p1[1], p2[0], p2[1])
            self._scene.addItem(edge_item)
            self._edge_items.append(edge_item)

        callbacks = {
            "on_hover": self._on_node_hover,
            "on_open": self._on_node_open,
            "on_context_menu": self._on_node_context_menu,
            "on_drag_start": self._on_node_drag_start,
            "on_drag_move": self._on_node_drag_move,
            "on_drag_end": self._on_node_drag_end,
        }

        active_center = data.center_id or self._center_id
        for node in data.nodes:
            pos = self._positions.get(node.node_id, (0.0, 0.0))
            item = _NodeItem(
                node=node,
                degree=degree.get(node.node_id, 0),
                is_center=(node.node_id == active_center),
                colors=self._colors,
                callbacks=callbacks,
            )
            item.setPos(pos[0], pos[1])
            item.set_zoom_level(self._canvas.zoom_level)
            self._scene.addItem(item)
            self._node_items[node.node_id] = item

        self.fit_to_graph()

    def relayout(self) -> None:
        self._positions.clear()
        self.refresh(recompute_layout=True)

    def fit_to_graph(self) -> None:
        if not self._node_items:
            return
        rect = self._scene.itemsBoundingRect()
        if rect.isNull():
            return
        margin_x = 68.0 if self._preview else 88.0
        margin_y = 54.0 if self._preview else 72.0
        padded = rect.adjusted(-margin_x, -margin_y, margin_x, margin_y)
        self._scene.setSceneRect(padded.adjusted(-400.0, -400.0, 400.0, 400.0))
        self._canvas.resetTransform()
        self._canvas.fitInView(padded, Qt.AspectRatioMode.KeepAspectRatio)
        # Evita zoom excessivo quando há 1 ou 2 nós (preserva margem visual limpa)
        t = self._canvas.transform()
        scale = math.hypot(t.m11(), t.m12())
        max_fit = 0.92 if self._preview else 1.25
        if scale > max_fit:
            adj = max_fit / scale
            self._canvas.scale(adj, adj)
            scale = max_fit
        self._canvas.set_zoom_level(scale)

    def _on_zoom_changed(self, zoom: float) -> None:
        for item in self._node_items.values():
            item.set_zoom_level(zoom)

    def _update_empty_label(self) -> None:
        key = "graph.empty_filtered" if self._filter_text else "graph.empty"
        self._empty_label.setText(i18n.tr(key))
        self._empty_label.setGeometry(self._canvas_wrap.rect().adjusted(16, 16, -16, -16))
        self._empty_label.show()

    # ------------------------------------------------------------------ #
    # Interações de nó (hover, drag + relaxamento, clique, menu)         #
    # ------------------------------------------------------------------ #

    def _on_node_hover(self, node_id: str | None) -> None:
        self._hovered_id = node_id
        if node_id is None:
            for item in self._node_items.values():
                item.set_highlight_state(False, False, False)
            for edge in self._edge_items:
                edge.set_highlight_state(False, False)
            return

        adj = self._neighbors.get(node_id, set())
        for nid, item in self._node_items.items():
            is_h = nid == node_id
            is_nb = nid in adj
            item.set_highlight_state(is_h, is_nb, not (is_h or is_nb))
        for edge in self._edge_items:
            connected = edge.source_id == node_id or edge.target_id == node_id
            edge.set_highlight_state(connected, not connected)

    def _on_node_open(self, node: GraphNode) -> None:
        if node.node_type == NODE_TYPE_UNRESOLVED:
            self.ghostCreateRequested.emit(node.node_id, node.title)
        else:
            self.nodeOpenRequested.emit(node.node_id)

    def _on_node_context_menu(self, node: GraphNode, screen_pos) -> None:
        menu = QMenu(self)
        if node.node_type == NODE_TYPE_UNRESOLVED:
            act_create = menu.addAction(i18n.tr("graph.ctx.create_note"))
            act_create.triggered.connect(
                lambda: self.ghostCreateRequested.emit(node.node_id, node.title)
            )
        else:
            act_open = menu.addAction(i18n.tr("graph.ctx.open"))
            act_open.triggered.connect(lambda: self.nodeOpenRequested.emit(node.node_id))
            act_side = menu.addAction(i18n.tr("graph.ctx.open_side"))
            act_side.triggered.connect(lambda: self.nodeOpenToSideRequested.emit(node.node_id))
        menu.exec(screen_pos)

    def _on_node_drag_start(self, node_id: str) -> None:
        self._dragged_id = node_id
        self._relax_ticks = 0

    def _on_node_drag_move(self, node_id: str, x: float, y: float) -> None:
        self._positions[node_id] = (x, y)
        self._sync_edges()
        if len(self._node_items) > 1 and not self._relax_timer.isActive():
            self._relax_ticks = 8
            self._relax_timer.start()

    def _on_node_drag_end(self, node_id: str) -> None:
        if self._dragged_id == node_id:
            self._dragged_id = None
        if len(self._node_items) > 1:
            self._relax_ticks = 10
            self._relax_timer.start()

    def _on_relax_step(self) -> None:
        if not self._node_items or (self._dragged_id is None and self._relax_ticks <= 0):
            self._relax_timer.stop()
            return
        pinned = {self._dragged_id} if self._dragged_id else set()
        if self._mode == MODE_LOCAL and self._graph_data.center_id and self._graph_data.center_id != self._dragged_id:
            pinned.add(self._graph_data.center_id)
        node_ids = [n.node_id for n in self._graph_data.nodes]
        edges = [(e.source, e.target) for e in self._graph_data.edges]
        updated = step_layout(
            self._positions,
            node_ids,
            edges,
            pinned_ids=pinned,
            steps=2,
        )
        self._positions = updated
        for nid, (x, y) in updated.items():
            if nid == self._dragged_id:
                continue
            item = self._node_items.get(nid)
            if item is not None:
                item.setPos(x, y)
        self._sync_edges()
        if self._dragged_id is None:
            self._relax_ticks -= 1

    def _sync_edges(self) -> None:
        for edge in self._edge_items:
            p1 = self._positions.get(edge.source_id)
            p2 = self._positions.get(edge.target_id)
            if p1 and p2:
                edge.setLine(p1[0], p1[1], p2[0], p2[1])

    # ------------------------------------------------------------------ #
    # Tema e tradução                                                    #
    # ------------------------------------------------------------------ #

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = _GraphColors(palette)
        self._scene.setBackgroundBrush(QBrush(self._colors.bg))
        for item in self._node_items.values():
            item.set_colors(self._colors)
        for edge in self._edge_items:
            edge.set_colors(self._colors)
        if self._preview:
            self._expand_tab_btn.setIcon(icons.icon("maximize", palette.muted, 13))
            self._expand_side_btn.setIcon(icons.icon("split_horizontal", palette.muted, 13))
        else:
            self._filters_btn.setIcon(icons.icon("sliders", palette.muted, 14))
            self._fit_btn.setIcon(icons.icon("crosshair", palette.muted, 14))

    def retranslate_ui(self) -> None:
        if self._preview:
            self._preview_title.setText(i18n.tr("graph.local_title"))
            self._expand_tab_btn.setToolTip(i18n.tr("graph.action.open_tab"))
            self._expand_side_btn.setToolTip(i18n.tr("graph.action.open_side"))
        else:
            self._local_btn.setText(i18n.tr("graph.mode.local"))
            self._global_btn.setText(i18n.tr("graph.mode.global"))
            self._depth_label.setText(i18n.tr("graph.depth"))
            for d, btn in self._depth_btns.items():
                btn.setToolTip(i18n.tr("graph.depth_tooltip", depth=d))
            self._filter_edit.setPlaceholderText(i18n.tr("graph.filter_placeholder"))
            self._filters_btn.setToolTip(i18n.tr("graph.action.filters_tooltip"))
            self._orphans_btn.setText(i18n.tr("graph.toggle.orphans"))
            self._orphans_btn.setToolTip(i18n.tr("graph.toggle.orphans_tooltip"))
            self._unresolved_btn.setText(i18n.tr("graph.toggle.unresolved"))
            self._unresolved_btn.setToolTip(i18n.tr("graph.toggle.unresolved_tooltip"))
            self._lock_btn.setText(i18n.tr("graph.toggle.lock"))
            self._lock_btn.setToolTip(i18n.tr("graph.toggle.lock_tooltip"))
            self._fit_btn.setText("")
            self._fit_btn.setToolTip(i18n.tr("graph.action.fit_tooltip"))
            self._isolated_hint_label.setText(i18n.tr("graph.isolated_hint"))
        if self._empty_label.isVisible():
            self._update_empty_label()
