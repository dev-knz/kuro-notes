"""Minimapa interativo para o modo Quadro Infinito (Infinite Canvas)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QTabletEvent
from PySide6.QtWidgets import QFrame, QToolButton

from .. import i18n
from ..theme import Palette

if TYPE_CHECKING:
    from .canvas import DrawingCanvas


class InfiniteMinimap(QFrame):
    """Minimapa discreto e interativo (overlay QFrame) no canto inferior direito do Quadro Infinito."""

    WIDTH = 176
    HEIGHT = 124
    PAD = 8.0
    MAP_MARGIN = 500.0
    MIN_MAP_WIDTH = 1600.0
    MIN_MAP_HEIGHT = 1200.0
    DEFAULT_EMPTY_BOUNDS = QRectF(-800.0, -600.0, 1600.0, 1200.0)
    MIN_ZOOM = 0.5
    MAX_ZOOM = 3.0
    ZOOM_STEP = 0.25

    def __init__(self, canvas: DrawingCanvas, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InfiniteMinimap")
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._canvas = canvas
        self._bg_hex = "#ffffff"
        self._border_hex = "#d8d7d2"
        self._muted_hex = "#8f8e8a"
        self._text_hex = "#2a2925"
        self._accent_hex = "#7c8ea0"
        self.is_dragging_minimap = False
        self._tablet_active = False
        self._minimap_zoom: float = 1.0
        self._drag_view_bounds: QRectF | None = None
        self._cached_bounds = QRectF(self.DEFAULT_EMPTY_BOUNDS)
        self._content_pixmap: QPixmap | None = None
        self._content_dirty = True

        # Botões minimalistas de zoom interno do minimapa (+ / -)
        self.zoom_in_btn = QToolButton(self)
        self.zoom_in_btn.setObjectName("MinimapZoomBtn")
        self.zoom_in_btn.setText("+")
        self.zoom_in_btn.setFixedSize(18, 18)
        self.zoom_in_btn.setToolTip(i18n.tr("draw.minimap.zoom_in_tooltip"))
        self.zoom_in_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_in_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_in_btn.clicked.connect(self.zoom_in)

        self.zoom_out_btn = QToolButton(self)
        self.zoom_out_btn.setObjectName("MinimapZoomBtn")
        self.zoom_out_btn.setText("−")
        self.zoom_out_btn.setFixedSize(18, 18)
        self.zoom_out_btn.setToolTip(i18n.tr("draw.minimap.zoom_out_tooltip"))
        self.zoom_out_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_out_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_out_btn.clicked.connect(self.zoom_out)

        self.zoom_in_btn.move(self.WIDTH - 23, 5)
        self.zoom_out_btn.move(self.WIDTH - 23, 25)
        self._sync_zoom_buttons()

    def retranslate_ui(self) -> None:
        self.zoom_in_btn.setToolTip(i18n.tr("draw.minimap.zoom_in_tooltip"))
        self.zoom_out_btn.setToolTip(i18n.tr("draw.minimap.zoom_out_tooltip"))

    @property
    def minimap_zoom(self) -> float:
        return self._minimap_zoom

    def _sync_zoom_buttons(self) -> None:
        self.zoom_in_btn.setEnabled(self._minimap_zoom < self.MAX_ZOOM - 1e-6)
        self.zoom_out_btn.setEnabled(self._minimap_zoom > self.MIN_ZOOM + 1e-6)

    def set_minimap_zoom(self, zoom: float) -> None:
        """Ajusta apenas o zoom interno do widget do minimapa (0.5x–3.0x), sem tocar no canvas."""
        clamped = round(min(max(float(zoom), self.MIN_ZOOM), self.MAX_ZOOM), 4)
        if abs(clamped - self._minimap_zoom) < 1e-6:
            return
        self._minimap_zoom = clamped
        self._sync_zoom_buttons()
        self.update()

    def zoom_in(self) -> None:
        self.set_minimap_zoom(self._minimap_zoom + self.ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_minimap_zoom(self._minimap_zoom - self.ZOOM_STEP)

    def apply_theme(self, p: Palette) -> None:
        self._bg_hex = p.input_bg
        self._border_hex = p.border
        self._muted_hex = p.muted
        self._text_hex = p.text_strong
        self._accent_hex = p.accent
        self.invalidate_content()

    def invalidate_content(self) -> None:
        """Marca o cache de miniatura dos traços como sujo (chamar apenas ao alterar traços/imagens/tema)."""
        self._content_dirty = True
        self.update()

    def map_bounds(self) -> QRectF:
        """Área base do minimapa a partir dos traços (+500px), mínimo 1600×1200px, independente do viewport."""
        content = self._canvas.content_bounding_rect()
        if content is not None and not content.isNull():
            m = self.MAP_MARGIN
            padded = content.adjusted(-m, -m, m, m)
            w = max(padded.width(), self.MIN_MAP_WIDTH)
            h = max(padded.height(), self.MIN_MAP_HEIGHT)
            cx, cy = padded.center().x(), padded.center().y()
            return QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
        return QRectF(self.DEFAULT_EMPTY_BOUNDS)

    def view_bounds(self) -> QRectF:
        """Retângulo de cena atualmente exibido pelo minimapa considerando `minimap_zoom`."""
        self._ensure_content_cache()
        if self._drag_view_bounds is not None:
            return QRectF(self._drag_view_bounds)
        base = self._cached_bounds
        z = self._minimap_zoom
        vw = base.width() / z
        vh = base.height() / z
        if z > 1.0 + 1e-6:
            # Em zoom > 1.0, centraliza o recorte na posição atual do viewport (limitado a base)
            vis = self._canvas.visible_scene_rect()
            if not vis.isNull():
                vc = vis.center()
                cx = min(max(vc.x(), base.left()), base.right())
                cy = min(max(vc.y(), base.top()), base.bottom())
            else:
                cx, cy = base.center().x(), base.center().y()
        else:
            cx, cy = base.center().x(), base.center().y()
        return QRectF(cx - vw / 2.0, cy - vh / 2.0, vw, vh)

    def _mapping(self, bounds: QRectF) -> tuple[float, float, float]:
        inner_w = max(1.0, self.width() - 2.0 * self.PAD)
        inner_h = max(1.0, self.height() - 2.0 * self.PAD)
        scale = min(inner_w / max(bounds.width(), 1.0), inner_h / max(bounds.height(), 1.0))
        ox = self.PAD + (inner_w - bounds.width() * scale) / 2.0
        oy = self.PAD + (inner_h - bounds.height() * scale) / 2.0
        return scale, ox, oy

    def _ensure_content_cache(self) -> None:
        if not self._content_dirty and self._content_pixmap is not None:
            return
        bounds = self.map_bounds()
        self._cached_bounds = bounds

        # Renderiza apenas a camada dos traços/imagens em coordenadas de `bounds` (reutilizável em qualquer zoom)
        dpr = 2.0
        pm_w, pm_h = 320, 240
        pm = QPixmap(int(pm_w * dpr), int(pm_h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        sx = pm_w / max(bounds.width(), 1.0)
        sy = pm_h / max(bounds.height(), 1.0)

        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        def to_pm(r: QRectF) -> QRectF:
            return QRectF(
                (r.left() - bounds.left()) * sx,
                (r.top() - bounds.top()) * sy,
                max(2.5, r.width() * sx),
                max(2.5, r.height() * sy),
            )

        content = self._canvas.content_bounding_rect()
        if content is not None and not content.isNull():
            c_rect = to_pm(content)
            c_fill = QColor(self._muted_hex)
            c_fill.setAlpha(24)
            c_pen = QPen(QColor(self._muted_hex), 1.2, Qt.PenStyle.DashLine)
            painter.setBrush(c_fill)
            painter.setPen(c_pen)
            painter.drawRoundedRect(c_rect, 3.0, 3.0)

            item_color = QColor(self._text_hex)
            item_color.setAlpha(120)
            painter.setBrush(item_color)
            painter.setPen(Qt.PenStyle.NoPen)
            for ir in self._canvas.minimap_item_rects():
                painter.drawRoundedRect(to_pm(ir), 1.2, 1.2)
        else:
            cx = (0.0 - bounds.left()) * sx
            cy = (0.0 - bounds.top()) * sy
            origin_c = QColor(self._muted_hex)
            origin_c.setAlpha(120)
            painter.setPen(QPen(origin_c, 1.4))
            painter.drawLine(QPointF(cx - 8.0, cy), QPointF(cx + 8.0, cy))
            painter.drawLine(QPointF(cx, cy - 8.0), QPointF(cx, cy + 8.0))

        painter.end()
        self._content_pixmap = pm
        self._content_dirty = False

    def scene_point_for_widget_pos(self, pos: QPointF) -> QPointF:
        vbounds = self.view_bounds()
        base = self._cached_bounds
        clamp_rect = base.united(vbounds)
        scale, ox, oy = self._mapping(vbounds)
        raw_x = vbounds.left() + (pos.x() - ox) / max(scale, 1e-6)
        raw_y = vbounds.top() + (pos.y() - oy) / max(scale, 1e-6)
        # Limita (clamp) dentro dos limites do minimapa para impedir arraste para o infinito vazio
        clamped_x = min(max(raw_x, clamp_rect.left()), clamp_rect.right())
        clamped_y = min(max(raw_y, clamp_rect.top()), clamp_rect.bottom())
        return QPointF(clamped_x, clamped_y)

    def _navigate_to(self, pos: QPointF) -> None:
        target = self.scene_point_for_widget_pos(pos)
        prev_dragging = self.is_dragging_minimap
        self.is_dragging_minimap = True
        try:
            self._canvas.pan_to_scene_point(target)
        finally:
            self.is_dragging_minimap = prev_dragging
        self.update()

    def _hits_zoom_button(self, pos: QPointF) -> bool:
        pt = pos.toPoint()
        return self.zoom_in_btn.geometry().contains(pt) or self.zoom_out_btn.geometry().contains(pt)

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy > 0:
            self.zoom_in()
        elif dy < 0:
            self.zoom_out()
        event.accept()

    def tabletEvent(self, event: QTabletEvent) -> None:
        if self._hits_zoom_button(event.position()):
            event.ignore()
            return
        event.accept()
        etype = event.type()
        if etype == QTabletEvent.Type.TabletPress:
            self._tablet_active = True
            self._drag_view_bounds = self.view_bounds()
            self.is_dragging_minimap = True
            self._navigate_to(event.position())
        elif etype == QTabletEvent.Type.TabletMove:
            if self._tablet_active and self.is_dragging_minimap:
                self._navigate_to(event.position())
        elif etype == QTabletEvent.Type.TabletRelease:
            self._tablet_active = False
            self.is_dragging_minimap = False
            self._drag_view_bounds = None
            self.update()

    def mousePressEvent(self, event) -> None:
        event.accept()
        if self._tablet_active:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_view_bounds = self.view_bounds()
            self.is_dragging_minimap = True
            self._navigate_to(event.position())

    def mouseMoveEvent(self, event) -> None:
        event.accept()
        if self._tablet_active:
            return
        if self.is_dragging_minimap:
            self._navigate_to(event.position())

    def mouseReleaseEvent(self, event) -> None:
        event.accept()
        if event.button() == Qt.MouseButton.LeftButton:
            self.is_dragging_minimap = False
            self._drag_view_bounds = None
            self.update()

    def paintEvent(self, _event) -> None:
        self._ensure_content_cache()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Fundo discreto e semitransparente
        bg = QColor(self._bg_hex)
        bg.setAlpha(220)
        border = QColor(self._border_hex)
        border.setAlpha(230)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.0))
        painter.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), 10.0, 10.0)

        vbounds = self.view_bounds()
        scale, ox, oy = self._mapping(vbounds)
        inner = QRectF(self.PAD, self.PAD, self.width() - 2.0 * self.PAD, self.height() - 2.0 * self.PAD)
        painter.setClipRect(inner)

        # Desenha a camada de traços em cache mapeada para o recorte/zoom atual do minimapa
        if self._content_pixmap is not None:
            base = self._cached_bounds
            dst = QRectF(
                ox + (base.left() - vbounds.left()) * scale,
                oy + (base.top() - vbounds.top()) * scale,
                base.width() * scale,
                base.height() * scale,
            )
            painter.drawPixmap(dst, self._content_pixmap, QRectF(self._content_pixmap.rect()))

        # Retângulo indicador da área atualmente visível no viewport
        vis = self._canvas.visible_scene_rect()
        if not vis.isNull():
            v_rect = QRectF(
                ox + (vis.left() - vbounds.left()) * scale,
                oy + (vis.top() - vbounds.top()) * scale,
                max(4.0, vis.width() * scale),
                max(4.0, vis.height() * scale),
            )
            v_fill = QColor(self._accent_hex)
            v_fill.setAlpha(46)
            v_border = QColor(self._accent_hex)
            v_border.setAlpha(235)
            painter.setBrush(v_fill)
            painter.setPen(QPen(v_border, 1.5))
            painter.drawRoundedRect(v_rect, 2.5, 2.5)

        painter.end()
