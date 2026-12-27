"""Itens gráficos (`QGraphicsItem`) personalizados do canvas vetorial (`.taedraw`)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from ..drawing_model import (
    BACKGROUNDS,
    DEFAULT_COLOR,
    DEFAULT_GRID_SPACING,
    HIGHLIGHTER_ALPHA,
    PAGE_TYPE_PDF,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    TAPE_STYLE_STRIPED,
    DrawingImage,
    DrawingPage,
    OcclusionTape,
    Stroke,
    adaptive_pattern_color,
    is_dark_color,
    normalize_background_color,
    normalize_grid_spacing,
    resolve_color,
    segment_width_for_pressure,
)
from ..pdf_engine import PDF_RENDER_SCALE, PdfDocumentCache, resolve_pdf_path
from .chalk import chalk_density_level, chalk_segment_width, make_chalk_pen
from .tape import tape_bounding_box, tape_serrated_polygon
from .tiles import draw_pixel_aligned_grid, pattern_tile_pixmap

LASER_TRAIL_DURATION_S = 1.2      # duração do fade-out de cada segmento do rastro (1,2 s)
LASER_FALLBACK_LIGHT = "#0097b2"  # ciano de alto contraste no papel claro quando a cor ativa é "ink"
LASER_FALLBACK_DARK = "#22d3ee"   # ciano luminoso no papel escuro quando a cor ativa é "ink"
Z_PAGE = 0.0                      # container da página (filhos ficam acima ordenados por zValue)
Z_IMAGE = -10.0                   # imagens sempre atrás de marca-textos e tinta
Z_HIGHLIGHTER = 1.0               # marca-texto sempre abaixo da tinta normal
Z_PEN = 10.0                      # traços de caneta sempre acima do marca-texto
Z_TAPE = 30.0                     # fitas de oclusão sempre acima de PDF, imagens e tinta
Z_LASSO = 90.0                    # contorno de laço e caixa de seleção acima dos traços
Z_LASER = 100.0                   # rastro do laser sempre acima das páginas e traços
Z_LASER_DOT = 101.0               # ponto brilhante do laser acima do rastro
MIN_IMAGE_SIZE = 32.0             # dimensão mínima (em unidades de cena) ao redimensionar imagem
MIN_SELECTION_SIZE = 16.0         # dimensão mínima ao redimensionar seleção de traços
SELECTION_BOX_PAD = 6.0           # folga visual discreta da caixa delimitadora do laço
HANDLE_SIZE_PX = 9.0              # tamanho visual das alças de redimensionamento em pixels de tela
_EPS = 0.01  # QRectF nulo (largura/altura 0) é ignorado por united(); usa-se tamanho mínimo
_LIVE_BOUNDS_CHUNK = 48.0         # folga temporária durante o traço para evitar rebuild de BSP a cada ponto
_STROKE_CACHE_MAX_AREA = 1_200_000.0  # área máxima em px² de cena para ativar DeviceCoordinateCache
_WIDTH_QUANT_STEPS = 4.0          # quantização de largura em 0,25 px para agrupar segmentos em poucos QPainterPaths


class StrokeItem(QGraphicsPathItem):
    """Traço vetorial com largura variável conforme a pressão (ou semitransparente, no marca-texto)."""

    def __init__(
        self,
        stroke: Stroke,
        dark: bool,
        parent: QGraphicsItem | None = None,
        page_id: str = "",
    ) -> None:
        super().__init__(parent)
        self.stroke = stroke
        self.page_id = page_id
        self._dark = dark
        self._qcolor = QColor(resolve_color(stroke.color, dark))
        self._hl_pen = self._make_highlighter_pen()
        self._poly = QPainterPath()
        self._width_buckets: dict[tuple[int, int], tuple[QPen, QPainterPath]] = {}
        self._last_bucket_key: tuple[int, int] | None = None
        self._committed_x = 0.0
        self._committed_y = 0.0
        # Cauda viva (x0, y0, x1, y1, width, density_level) entre o último ponto médio consolidado e a ponta atual
        self._live_tail: tuple[float, float, float, float, float, int] | None = None
        self._min_x = 0.0
        self._max_x = 0.0
        self._min_y = 0.0
        self._max_y = 0.0
        self._bounds = QRectF()
        self._bounds_padded = False
        self._shape_cache: QPainterPath | None = None
        self._cached_dict: dict | None = None
        self._order = 0
        self._snap_pulse_alpha = 0.0
        self._snap_pulse_color = "#9aa7b4"
        self.setZValue(Z_HIGHLIGHTER if stroke.highlighter else Z_PEN)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self._rebuild_path()

    def _make_highlighter_pen(self) -> QPen:
        color = QColor(self._qcolor)
        color.setAlphaF(HIGHLIGHTER_ALPHA)
        return QPen(
            color,
            self.stroke.width,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.FlatCap,
            Qt.PenJoinStyle.RoundJoin,
        )

    def _make_pen_for_width(self, width: float) -> QPen:
        return QPen(
            self._qcolor,
            width,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )

    def _density_level_for_pressure(self, pressure: float) -> int:
        if not self.stroke.is_chalk:
            return -1
        return chalk_density_level(pressure)

    def _make_pen_for_bucket(self, width: float, density_level: int) -> QPen:
        if density_level >= 0:
            return make_chalk_pen(self._qcolor, width, density_level)
        return self._make_pen_for_width(width)

    def _bucket_for(self, width: float, density_level: int) -> tuple[tuple[int, int], QPainterPath]:
        w_key = max(1, int(round(width * _WIDTH_QUANT_STEPS)))
        key = (w_key, density_level)
        entry = self._width_buckets.get(key)
        if entry is None:
            path = QPainterPath()
            self._width_buckets[key] = (
                self._make_pen_for_bucket(w_key / _WIDTH_QUANT_STEPS, density_level),
                path,
            )
            return key, path
        return key, entry[1]

    # -- geometria ------------------------------------------------------ #

    def _tight_bounds(self) -> QRectF:
        return QRectF(
            self._min_x - _EPS,
            self._min_y - _EPS,
            max(self._max_x - self._min_x, 0.0) + 2 * _EPS,
            max(self._max_y - self._min_y, 0.0) + 2 * _EPS,
        )

    def _rebuild_width_buckets(self) -> None:
        self._width_buckets.clear()
        self._last_bucket_key = None
        pts = self.stroke.points
        if self.stroke.highlighter or len(pts) < 2:
            return

        # Caminho único quando todas as pressões caem no mesmo balde (ex.: monoline ou formas ajustadas)
        p0_avg = 0.5 * (pts[0][2] + pts[1][2])
        first_w_key = max(1, int(round(self.segment_width(p0_avg) * _WIDTH_QUANT_STEPS)))
        first_key = (first_w_key, self._density_level_for_pressure(p0_avg))
        uniform = True
        for i in range(1, len(pts) - 1):
            p_avg = 0.5 * (pts[i][2] + pts[i + 1][2])
            k = (
                max(1, int(round(self.segment_width(p_avg) * _WIDTH_QUANT_STEPS))),
                self._density_level_for_pressure(p_avg),
            )
            if k != first_key:
                uniform = False
                break
        if uniform:
            self._width_buckets[first_key] = (
                self._make_pen_for_bucket(first_key[0] / _WIDTH_QUANT_STEPS, first_key[1]),
                self._poly,
            )
            self._last_bucket_key = first_key
            return

        if len(pts) == 2:
            p_avg = 0.5 * (pts[0][2] + pts[1][2])
            w = self.segment_width(p_avg)
            key, path = self._bucket_for(w, self._density_level_for_pressure(p_avg))
            path.moveTo(pts[0][0], pts[0][1])
            path.lineTo(pts[1][0], pts[1][1])
            self._last_bucket_key = key
            return

        # Curvas quadráticas suaves distribuídas em poucos baldes de largura/densidade
        prev_x, prev_y = pts[0][0], pts[0][1]
        last_key: tuple[int, int] | None = None
        n = len(pts)
        for i in range(1, n - 1):
            cx, cy, cp = pts[i]
            nx, ny, np_ = pts[i + 1]
            mx, my = 0.5 * (cx + nx), 0.5 * (cy + ny)
            p_avg = 0.5 * (pts[i - 1][2] + cp)
            w = self.segment_width(p_avg)
            key, path = self._bucket_for(w, self._density_level_for_pressure(p_avg))
            if key != last_key:
                path.moveTo(prev_x, prev_y)
            path.quadTo(cx, cy, mx, my)
            prev_x, prev_y = mx, my
            last_key = key

        lx, ly, lp = pts[-1]
        p_last = 0.5 * (pts[-2][2] + lp)
        w_last = self.segment_width(p_last)
        key, path = self._bucket_for(w_last, self._density_level_for_pressure(p_last))
        if key != last_key:
            path.moveTo(prev_x, prev_y)
        path.lineTo(lx, ly)
        self._last_bucket_key = key

    def _rebuild_path(self) -> None:
        """Reconstrói o QPainterPath (com curvas quadráticas suaves), os baldes de largura e o bounding rect."""
        pts = self.stroke.points
        path = QPainterPath()
        self._live_tail = None
        if not pts:
            self._poly = path
            self._width_buckets.clear()
            self._last_bucket_key = None
            self._committed_x = 0.0
            self._committed_y = 0.0
            self._bounds = QRectF()
            self._bounds_padded = False
            self._shape_cache = None
            return

        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self._min_x, self._max_x = min(xs), max(xs)
        self._min_y, self._max_y = min(ys), max(ys)
        self._bounds = self._tight_bounds()
        self._bounds_padded = False

        path.moveTo(pts[0][0], pts[0][1])
        if len(pts) == 2:
            path.lineTo(pts[1][0], pts[1][1])
        elif len(pts) >= 3:
            for i in range(1, len(pts) - 1):
                cx, cy, _ = pts[i]
                nx, ny, _ = pts[i + 1]
                path.quadTo(cx, cy, 0.5 * (cx + nx), 0.5 * (cy + ny))
            path.lineTo(pts[-1][0], pts[-1][1])

        self._poly = path
        self._committed_x, self._committed_y = pts[-1][0], pts[-1][1]
        self._shape_cache = None
        self._rebuild_width_buckets()

    def invalidate_dict_cache(self) -> None:
        """Invalida o dicionário serializado em cache (ex.: ao mover, escalar ou recolorir)."""
        self._cached_dict = None

    def serialized_dict(self) -> dict:
        """Retorna o dicionário JSON em cache O(1) para o traço finalizado (computando sob demanda)."""
        if self._cached_dict is None:
            self._cached_dict = self.stroke.to_dict()
        return self._cached_dict

    def rebuild_from_points(self, points: list[tuple[float, float, float]] | tuple[tuple[float, float, float], ...]) -> None:
        """Substitui os pontos do traço (ex.: após Shape Snap ou transformação) e consolida o QPainterPath."""
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self._cached_dict = None
        self.prepareGeometryChange()
        self.stroke.points = list(points)
        self._rebuild_path()
        self.update()

    def commit_live_tail(self) -> None:
        """Consolida o último meio-segmento vivo no caminho quadrático sem alterar a geometria visível."""
        tail = self._live_tail
        if tail is None:
            return
        tx0, ty0, tx1, ty1, w_tail, density_tail = tail
        self._live_tail = None
        if not self.stroke.highlighter:
            self._poly.lineTo(tx1, ty1)
            key, bucket_path = self._bucket_for(w_tail, density_tail)
            if key != self._last_bucket_key:
                bucket_path.moveTo(tx0, ty0)
                self._last_bucket_key = key
            bucket_path.lineTo(tx1, ty1)
        self._committed_x = tx1
        self._committed_y = ty1
        self._shape_cache = None

    def freeze_for_snapshot(self) -> None:
        """Congela os pontos do traço em tupla imutável e atualiza o cache serializado."""
        if not isinstance(self.stroke.points, tuple):
            self.stroke.points = tuple(self.stroke.points)
        if self._cached_dict is None:
            self._cached_dict = self.stroke.to_dict()

    def finalize(self) -> None:
        """Consolida a cauda viva, congela pontos em tupla, armazena cache JSON e ativa cache em pixmap."""
        self.commit_live_tail()
        self.freeze_for_snapshot()
        if self._bounds_padded and self.stroke.points:
            self.prepareGeometryChange()
            self._bounds = self._tight_bounds()
            self._bounds_padded = False
        br = self.boundingRect()
        if not br.isEmpty() and (br.width() * br.height()) <= _STROKE_CACHE_MAX_AREA:
            self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        else:
            self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.update()

    def set_snap_pulse(self, alpha: float, color_hex: str | None = None) -> None:
        clamped = max(0.0, min(1.0, float(alpha)))
        was_active = self._snap_pulse_alpha > 0.0
        now_active = clamped > 0.0
        if now_active:
            self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        if was_active != now_active:
            self.prepareGeometryChange()
        self._snap_pulse_alpha = clamped
        if color_hex is not None:
            self._snap_pulse_color = color_hex
        self.update()

    def _pad(self) -> float:
        extra = 6.0 if self._snap_pulse_alpha > 0.0 else 2.0
        max_w = chalk_segment_width(self.stroke.width, 1.0) if self.stroke.is_chalk else self.stroke.width
        return max_w / 2.0 + extra

    def add_point(self, x: float, y: float, pressure: float) -> None:
        """Anexa um ponto com interpolação quadrática incremental por pontos médios em tempo real."""
        if self.cacheMode() != QGraphicsItem.CacheMode.NoCache:
            self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self._cached_dict = None
        pts = self.stroke.points
        if not isinstance(pts, list):
            pts = list(pts)
            self.stroke.points = pts
        n_before = len(pts)
        pts.append((x, y, pressure))
        self._shape_cache = None

        if n_before == 0:
            self._min_x = self._max_x = x
            self._min_y = self._max_y = y
            self.prepareGeometryChange()
            self._bounds = QRectF(
                x - _LIVE_BOUNDS_CHUNK,
                y - _LIVE_BOUNDS_CHUNK,
                2.0 * _LIVE_BOUNDS_CHUNK,
                2.0 * _LIVE_BOUNDS_CHUNK,
            )
            self._bounds_padded = True
            self._poly.moveTo(x, y)
            self._committed_x = x
            self._committed_y = y
            self._live_tail = None
            pad = self._pad()
            self.update(QRectF(x - pad, y - pad, 2 * pad, 2 * pad))
            return

        if x < self._min_x:
            self._min_x = x
        elif x > self._max_x:
            self._max_x = x
        if y < self._min_y:
            self._min_y = y
        elif y > self._max_y:
            self._max_y = y

        if (
            x < self._bounds.left()
            or x > self._bounds.right()
            or y < self._bounds.top()
            or y > self._bounds.bottom()
        ):
            self.prepareGeometryChange()
            self._bounds = QRectF(
                self._min_x - _LIVE_BOUNDS_CHUNK,
                self._min_y - _LIVE_BOUNDS_CHUNK,
                (self._max_x - self._min_x) + 2.0 * _LIVE_BOUNDS_CHUNK,
                (self._max_y - self._min_y) + 2.0 * _LIVE_BOUNDS_CHUNK,
            )
            self._bounds_padded = True

        pad = self._pad()
        if n_before == 1:
            p0 = pts[0]
            p_avg = 0.5 * (p0[2] + pressure)
            w = self.segment_width(p_avg)
            density = self._density_level_for_pressure(p_avg)
            if self.stroke.highlighter:
                # Mantém a cauda viva diretamente no _poly em O(1), sem clonar o caminho no paint().
                self._poly.quadTo(p0[0], p0[1], x, y)
            self._live_tail = (p0[0], p0[1], x, y, w, density)
            dirty = QRectF(QPointF(p0[0], p0[1]), QPointF(x, y)).normalized()
            dirty.adjust(-pad, -pad, pad, pad)
            self.update(dirty)
            return

        # A partir do 3º ponto, consolida a curva quadrática suave até o ponto médio (ctrl, novo)
        # e mantém apenas o último meio-segmento como cauda viva — idêntico ao caminho finalizado.
        prev_pt = pts[-3]
        cx, cy, cp = pts[-2]
        mx = 0.5 * (cx + x)
        my = 0.5 * (cy + y)
        old_cx, old_cy = self._committed_x, self._committed_y

        if self.stroke.highlighter:
            if self._live_tail is not None and self._poly.elementCount() >= 4:
                # Atualiza in-place os 3 elementos cúbicos equivalentes ao quadTo anterior e anexa a nova cauda.
                n_el = self._poly.elementCount()
                c1x = old_cx + (2.0 / 3.0) * (cx - old_cx)
                c1y = old_cy + (2.0 / 3.0) * (cy - old_cy)
                c2x = mx + (2.0 / 3.0) * (cx - mx)
                c2y = my + (2.0 / 3.0) * (cy - my)
                self._poly.setElementPositionAt(n_el - 3, c1x, c1y)
                self._poly.setElementPositionAt(n_el - 2, c2x, c2y)
                self._poly.setElementPositionAt(n_el - 1, mx, my)
            else:
                self._poly.quadTo(cx, cy, mx, my)
            self._poly.quadTo(mx, my, x, y)
        else:
            self._poly.quadTo(cx, cy, mx, my)
            p_seg = 0.5 * (prev_pt[2] + cp)
            w_seg = self.segment_width(p_seg)
            key, bucket_path = self._bucket_for(w_seg, self._density_level_for_pressure(p_seg))
            if key != self._last_bucket_key:
                bucket_path.moveTo(old_cx, old_cy)
                self._last_bucket_key = key
            bucket_path.quadTo(cx, cy, mx, my)

        self._committed_x = mx
        self._committed_y = my
        p_tail = 0.5 * (cp + pressure)
        w_tail = self.segment_width(p_tail)
        self._live_tail = (mx, my, x, y, w_tail, self._density_level_for_pressure(p_tail))

        # Envoltória convexa de {old_c, ctrl, novo} cobre integralmente a cauda anterior, o quadTo e a nova cauda
        d_min_x = min(old_cx, cx, x)
        d_max_x = max(old_cx, cx, x)
        d_min_y = min(old_cy, cy, y)
        d_max_y = max(old_cy, cy, y)
        dirty = QRectF(d_min_x, d_min_y, d_max_x - d_min_x, d_max_y - d_min_y)
        dirty.adjust(-pad, -pad, pad, pad)
        self.update(dirty)

    def _refresh_bucket_pens(self) -> None:
        for (w_key, density_level), (pen, path) in list(self._width_buckets.items()):
            if density_level >= 0:
                self._width_buckets[(w_key, density_level)] = (
                    make_chalk_pen(self._qcolor, w_key / _WIDTH_QUANT_STEPS, density_level),
                    path,
                )
            else:
                pen.setColor(self._qcolor)

    def set_dark(self, dark: bool) -> None:
        if dark != self._dark:
            self._dark = dark
            self._qcolor = QColor(resolve_color(self.stroke.color, dark))
            self._hl_pen = self._make_highlighter_pen()
            self._refresh_bucket_pens()
            self.update()

    def set_color(self, color: str) -> None:
        if color != self.stroke.color:
            self.stroke.color = color
            self._cached_dict = None
            self._qcolor = QColor(resolve_color(color, self._dark))
            self._hl_pen = self._make_highlighter_pen()
            self._refresh_bucket_pens()
            self.update()

    def boundingRect(self) -> QRectF:
        if not self.stroke.points:
            return QRectF()
        pad = self._pad()
        return self._bounds.adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:
        if self._shape_cache is None:
            radius = max(self.stroke.width, 10.0) / 2.0
            path = QPainterPath()
            pts = self.stroke.points
            if len(pts) == 1:
                path.addEllipse(QPointF(pts[0][0], pts[0][1]), radius, radius)
            elif pts:
                base = self._poly
                if self._live_tail is not None and not self.stroke.highlighter:
                    base = QPainterPath(self._poly)
                    base.lineTo(self._live_tail[2], self._live_tail[3])
                stroker = QPainterPathStroker()
                stroker.setWidth(radius * 2.0)
                stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
                stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                path = stroker.createStroke(base)
            self._shape_cache = path
        return self._shape_cache

    # -- renderização --------------------------------------------------- #

    def segment_width(self, pressure: float) -> float:
        if self.stroke.is_chalk:
            return chalk_segment_width(self.stroke.width, pressure)
        return segment_width_for_pressure(self.stroke.width, pressure, self.stroke.highlighter)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        pts = self.stroke.points
        if not pts:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._snap_pulse_alpha > 0.01 and len(pts) >= 2:
            halo = QColor(self._snap_pulse_color)
            halo.setAlphaF(0.42 * self._snap_pulse_alpha)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(
                QPen(
                    halo,
                    self.stroke.width + 6.0,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            painter.drawPath(self._poly)

        if self.stroke.highlighter:
            if len(pts) == 1:
                pen = QPen(self._hl_pen)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawPoint(QPointF(pts[0][0], pts[0][1]))
            else:
                painter.setPen(self._hl_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(self._poly)
            return

        if len(pts) == 1:
            p0 = pts[0][2]
            pen = self._make_pen_for_bucket(
                self.segment_width(p0),
                self._density_level_for_pressure(p0),
            )
            painter.setPen(pen)
            painter.drawPoint(QPointF(pts[0][0], pts[0][1]))
            return

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for pen, path in self._width_buckets.values():
            painter.setPen(pen)
            painter.drawPath(path)

        if self._live_tail is not None:
            tx0, ty0, tx1, ty1, w_tail, density_tail = self._live_tail
            w_key = max(1, int(round(w_tail * _WIDTH_QUANT_STEPS)))
            key = (w_key, density_tail)
            entry = self._width_buckets.get(key)
            tail_pen = (
                entry[0]
                if entry is not None
                else self._make_pen_for_bucket(w_key / _WIDTH_QUANT_STEPS, density_tail)
            )
            painter.setPen(tail_pen)
            painter.drawLine(QPointF(tx0, ty0), QPointF(tx1, ty1))


class CanvasImageItem(QGraphicsItem):
    """Imagem colada/inserida no canvas, sempre posicionada atrás da tinta e do marca-texto."""

    def __init__(
        self,
        image: DrawingImage,
        pixmap: QPixmap,
        parent: QGraphicsItem | None = None,
        page_id: str = "",
    ) -> None:
        super().__init__(parent)
        self.image = image
        self.page_id = page_id
        self._pixmap = pixmap
        self._selected = False
        self._accent = "#9aa7b4"
        self._border = "#d6d5d0"
        self._input_bg = "#ffffff"
        self._muted = "#8f8e8a"
        self.setZValue(Z_IMAGE)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def rect(self) -> QRectF:
        return QRectF(self.image.x, self.image.y, self.image.width, self.image.height)

    def set_rect(self, rect: QRectF) -> None:
        self.prepareGeometryChange()
        self.image.x = float(rect.x())
        self.image.y = float(rect.y())
        self.image.width = max(MIN_IMAGE_SIZE, float(rect.width()))
        self.image.height = max(MIN_IMAGE_SIZE, float(rect.height()))
        self.update()

    def set_selected(self, selected: bool) -> None:
        if selected != self._selected:
            self.prepareGeometryChange()
            self._selected = selected
            self.update()

    def set_theme_colors(self, accent: str, border: str, input_bg: str, muted: str) -> None:
        self._accent = accent
        self._border = border
        self._input_bg = input_bg
        self._muted = muted
        self.update()

    def corner_points(self) -> dict[str, QPointF]:
        r = self.rect()
        return {
            "tl": r.topLeft(),
            "tr": r.topRight(),
            "bl": r.bottomLeft(),
            "br": r.bottomRight(),
        }

    def hit_handle(self, scene_pos: QPointF, scale_factor: float) -> str | None:
        if not self._selected:
            return None
        tol = max(8.0, 13.0 / max(scale_factor, 1e-6))
        for name, pt in self.corner_points().items():
            if abs(scene_pos.x() - pt.x()) <= tol and abs(scene_pos.y() - pt.y()) <= tol:
                return name
        return None

    def boundingRect(self) -> QRectF:
        pad = 24.0 if self._selected else 2.0
        return self.rect().adjusted(-pad, -pad, pad, pad)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        r = self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if not self._pixmap.isNull():
            painter.drawPixmap(r, self._pixmap, QRectF(self._pixmap.rect()))
        else:
            painter.setBrush(QColor(self._input_bg))
            pen = QPen(QColor(self._border), 1.5, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawRoundedRect(r, 6.0, 6.0)
            painter.setPen(QColor(self._muted))
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, "Imagem não encontrada")

        if self._selected:
            border_pen = QPen(QColor(self._accent), 1.6, Qt.PenStyle.SolidLine)
            border_pen.setCosmetic(True)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(r)

            scale = max(painter.worldTransform().m11(), 0.2)
            hs = HANDLE_SIZE_PX / scale
            half = hs / 2.0
            handle_pen = QPen(QColor(self._accent), 1.6)
            handle_pen.setCosmetic(True)
            painter.setPen(handle_pen)
            painter.setBrush(QColor(self._input_bg))
            for pt in self.corner_points().values():
                painter.drawRoundedRect(QRectF(pt.x() - half, pt.y() - half, hs, hs), hs * 0.25, hs * 0.25)


PAGE_BORDER_LIGHT = "#D2CFC7"
PAGE_BORDER_DARK = "#2E3340"


class PageItem(QGraphicsItem):
    """Container visual de uma página individual (folha em branco/pautada ou página de PDF com renderização lazy)."""

    def __init__(
        self,
        page: DrawingPage,
        pdf_cache: PdfDocumentCache,
        base_dir: Path | None,
        default_bg: str,
        dark: bool,
        paper: str,
        grid: str,
        muted: str,
        invert_pdf: bool,
        default_bg_color: str | None = None,
        default_grid_spacing: int = DEFAULT_GRID_SPACING,
    ) -> None:
        super().__init__()
        self.page = page
        self._pdf_cache = pdf_cache
        self._base_dir = base_dir
        self._default_bg = default_bg
        self._default_bg_color = normalize_background_color(default_bg_color)
        self._default_grid_spacing = normalize_grid_spacing(default_grid_spacing)
        self._dark = dark
        self._paper = paper
        self._grid = grid
        self._muted = muted
        self._invert_pdf = invert_pdf
        self._infinite = False
        self.setZValue(Z_PAGE)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)

        self._has_page_shadow: bool = True
        self._sync_shadow()

    @property
    def has_page_shadow(self) -> bool:
        return self._has_page_shadow

    def _sync_shadow(self) -> None:
        next_val = not self._infinite
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, next_val)
        if next_val != self._has_page_shadow:
            self.prepareGeometryChange()
            self._has_page_shadow = next_val

    @property
    def page_id(self) -> str:
        return self.page.page_id

    @property
    def is_pdf(self) -> bool:
        return self.page.type == PAGE_TYPE_PDF

    def effective_paper_color(self) -> str:
        """Cor real do papel desta página (páginas PDF mantêm renderização original)."""
        if self.is_pdf:
            return PAPER_DARK_DEFAULT if (self._dark and self._invert_pdf) else PAPER_LIGHT_DEFAULT
        custom = self.page.background_color or self._default_bg_color
        return custom if custom is not None else self._paper

    def effective_grid_color(self) -> str:
        """Cor adaptativa das linhas/pontos/grade conforme luminância do papel."""
        if self.is_pdf:
            return self._grid
        custom = self.page.background_color or self._default_bg_color
        return adaptive_pattern_color(custom) if custom is not None else self._grid

    def is_dark_surface(self) -> bool:
        """Retorna True quando a superfície da página é escura (para contraste automático da tinta)."""
        if self.is_pdf:
            return self._dark and self._invert_pdf
        return is_dark_color(self.effective_paper_color())

    def effective_background(self) -> str:
        return self.page.background if self.page.background in BACKGROUNDS else self._default_bg

    def effective_grid_spacing(self) -> int:
        if self.page.grid_spacing is not None:
            return normalize_grid_spacing(self.page.grid_spacing)
        return self._default_grid_spacing

    def set_base_dir(self, base_dir: Path | None) -> None:
        self._base_dir = base_dir
        if self.is_pdf:
            self.update()

    def set_default_background(self, background: str) -> None:
        if background != self._default_bg:
            self._default_bg = background
            if not self.is_pdf:
                self.update()

    def set_default_background_color(self, bg_color: str | None) -> None:
        norm = normalize_background_color(bg_color)
        if not self.is_pdf:
            self._default_bg_color = norm
            self.page.background_color = norm
            self.update()

    def set_default_grid_spacing(self, spacing: int) -> None:
        norm = normalize_grid_spacing(spacing)
        if not self.is_pdf:
            changed = norm != self._default_grid_spacing or (
                self.page.grid_spacing is not None and self.page.grid_spacing != norm
            )
            self._default_grid_spacing = norm
            if self.page.grid_spacing is not None:
                self.page.grid_spacing = norm
            if changed:
                self.update()

    def set_theme_colors(self, dark: bool, paper: str, grid: str, muted: str) -> None:
        self._dark = dark
        self._paper = paper
        self._grid = grid
        self._muted = muted
        self._sync_shadow()
        self.update()

    def set_invert_pdf(self, invert: bool) -> None:
        if invert != self._invert_pdf:
            self._invert_pdf = invert
            if self.is_pdf:
                self.update()

    def set_infinite_mode(self, flag: bool) -> None:
        val = bool(flag)
        if val != self._infinite:
            self._infinite = val
            self._sync_shadow()
            self.update()

    def set_height(self, height: float) -> None:
        h = max(200.0, float(height))
        if abs(h - self.page.height) > 0.5:
            self.prepareGeometryChange()
            self.page.height = h
            self.update()

    def set_size(self, width: float, height: float) -> None:
        w = max(200.0, float(width))
        h = max(200.0, float(height))
        if abs(w - self.page.width) > 0.5 or abs(h - self.page.height) > 0.5:
            self.prepareGeometryChange()
            self.page.width = w
            self.page.height = h
            self.update()

    def boundingRect(self) -> QRectF:
        if self._has_page_shadow:
            return QRectF(-1.0, -1.0, self.page.width + 5.0, self.page.height + 6.0)
        return QRectF(0.0, 0.0, self.page.width, self.page.height)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(0.0, 0.0, self.page.width, self.page.height)
        return path

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if self._infinite:
            return
        bounds = self.boundingRect()
        if option.exposedRect.intersected(bounds).isEmpty():
            return

        rect = QRectF(0.0, 0.0, self.page.width, self.page.height)
        if self._has_page_shadow:
            # Sombra vetorial leve (sem QGraphicsDropShadowEffect/rasterização offscreen)
            outer_shadow = QColor(0, 0, 0, 30) if self._dark else QColor(28, 25, 20, 10)
            inner_shadow = QColor(0, 0, 0, 48) if self._dark else QColor(28, 25, 20, 18)
            painter.fillRect(QRectF(2.0, 3.0, self.page.width + 1.0, self.page.height + 1.0), outer_shadow)
            painter.fillRect(QRectF(1.0, 2.0, self.page.width, self.page.height), inner_shadow)

        exposed = option.exposedRect.intersected(rect)
        if not exposed.isEmpty():
            if self.is_pdf:
                bg_color = QColor(
                    PAPER_DARK_DEFAULT if (self._dark and self._invert_pdf) else PAPER_LIGHT_DEFAULT
                )
                painter.fillRect(exposed, bg_color)
                resolved = resolve_pdf_path(self.page.pdf_path, self._base_dir)
                pm = QPixmap()
                if resolved is not None and self.page.pdf_page_index is not None:
                    pm = self._pdf_cache.render_page(
                        resolved,
                        self.page.pdf_page_index,
                        scale=PDF_RENDER_SCALE,
                        invert_colors=(self._dark and self._invert_pdf),
                    )
                if not pm.isNull():
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                    painter.drawPixmap(rect, pm, QRectF(pm.rect()))
                else:
                    painter.setPen(QColor(self._muted))
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "PDF não encontrado")
            else:
                paper_hex = self.effective_paper_color()
                grid_hex = self.effective_grid_color()
                bg = self.effective_background()
                if bg == "grid":
                    draw_pixel_aligned_grid(
                        painter, exposed, paper_hex, grid_hex, self.effective_grid_spacing()
                    )
                elif bg in ("dots", "lines"):
                    tile = pattern_tile_pixmap(bg, paper_hex, grid_hex, self.effective_grid_spacing())
                    painter.fillRect(exposed, QBrush(tile))
                else:
                    painter.fillRect(exposed, QColor(paper_hex))

        border_color = QColor(255, 255, 255, 22) if self._dark else QColor(28, 25, 20, 26)
        border_pen = QPen(border_color, 1.0)
        border_pen.setCosmetic(True)
        painter.setPen(border_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)


def _blend_with_white(color: QColor, factor: float) -> QColor:
    f = max(0.0, min(1.0, float(factor)))
    inv = 1.0 - f
    return QColor(
        round(color.red() * inv + 255.0 * f),
        round(color.green() * inv + 255.0 * f),
        round(color.blue() * inv + 255.0 * f),
        color.alpha(),
    )


def _laser_color_for(color_token: str, dark_surface: bool) -> QColor:
    """Retorna uma cor luminosa de alto contraste para o laser baseada na paleta ativa."""
    if color_token == DEFAULT_COLOR:
        return QColor(LASER_FALLBACK_DARK if dark_surface else LASER_FALLBACK_LIGHT)
    base = QColor(resolve_color(color_token, dark_surface))
    h, s, v, _ = base.getHsvF()
    if h < 0.0:
        return QColor(LASER_FALLBACK_DARK if dark_surface else LASER_FALLBACK_LIGHT)
    boosted_s = min(1.0, s * 1.35 + 0.15)
    boosted_v = min(1.0, v * 1.15 + 0.08)
    return QColor.fromHsvF(h, boosted_s, boosted_v, 1.0)


class LaserSegmentItem(QGraphicsItem):
    """Traço contínuo efêmero da ponteira laser com halo suave e núcleo nítido."""

    def __init__(
        self,
        path: QPainterPath,
        color: QColor,
        base_width: float,
        created_ts: float,
        duration_s: float = LASER_TRAIL_DURATION_S,
    ) -> None:
        super().__init__()
        self._path = QPainterPath(path)
        self._color = QColor(color)
        self._base_width = max(1.0, float(base_width))
        self.created_ts = float(created_ts)
        self.duration_s = max(0.05, float(duration_s))

        halo_w = self._base_width * 4.0  # ~10 px para núcleo de 2,5 px
        core_w = self._base_width        # ~2,5 px

        halo_c = QColor(self._color)
        halo_c.setAlphaF(0.20)
        core_c = QColor(self._color)
        core_c.setAlphaF(0.90)

        cap = Qt.PenCapStyle.RoundCap
        join = Qt.PenJoinStyle.RoundJoin
        self._pens = (
            QPen(halo_c, halo_w, Qt.PenStyle.SolidLine, cap, join),
            QPen(core_c, core_w, Qt.PenStyle.SolidLine, cap, join),
        )
        self._pad = halo_w / 2.0 + 2.0
        self._bounds = self._path.boundingRect().adjusted(-self._pad, -self._pad, self._pad, self._pad)
        self.setZValue(Z_LASER)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def line_to(self, pt: QPointF) -> None:
        self.prepareGeometryChange()
        self._path.lineTo(pt)
        self._bounds = self._path.boundingRect().adjusted(-self._pad, -self._pad, self._pad, self._pad)
        self.update()

    def quad_to(self, ctrl: QPointF, end: QPointF) -> None:
        self.prepareGeometryChange()
        self._path.quadTo(ctrl, end)
        self._bounds = self._path.boundingRect().adjusted(-self._pad, -self._pad, self._pad, self._pad)
        self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for pen in self._pens:
            painter.setPen(pen)
            painter.drawPath(self._path)


class LaserDotItem(QGraphicsItem):
    """Ponto brilhante principal da ponteira laser na posição atual do cursor/caneta."""

    def __init__(self, color: QColor, core_radius: float) -> None:
        super().__init__()
        self._color = QColor(color)
        self._core_radius = max(1.5, float(core_radius))
        self._outer_radius = self._core_radius * 3.2
        self._brush = self._make_brush()
        pad = self._outer_radius + 2.0
        self._bounds = QRectF(-pad, -pad, 2.0 * pad, 2.0 * pad)
        self.setZValue(Z_LASER_DOT)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def _make_brush(self) -> QBrush:
        grad = QRadialGradient(QPointF(0.0, 0.0), self._outer_radius)
        hot = _blend_with_white(self._color, 0.72)
        hot.setAlpha(245)
        mid = QColor(self._color)
        mid.setAlpha(220)
        soft = QColor(self._color)
        soft.setAlpha(90)
        edge = QColor(self._color)
        edge.setAlpha(0)
        grad.setColorAt(0.0, QColor(255, 255, 255, 255))
        grad.setColorAt(0.20, hot)
        grad.setColorAt(0.36, mid)
        grad.setColorAt(0.62, soft)
        grad.setColorAt(1.0, edge)
        return QBrush(grad)

    def set_color(self, color: QColor) -> None:
        if color != self._color:
            self._color = QColor(color)
            self._brush = self._make_brush()
            self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._brush)
        r = self._outer_radius
        painter.drawEllipse(QRectF(-r, -r, 2.0 * r, 2.0 * r))


class LassoPathItem(QGraphicsItem):
    """Contorno tracejado fechado automaticamente durante o desenho da seleção por laço."""

    def __init__(self, accent: str, parent: QGraphicsItem | None = None) -> None:
        super().__init__(parent)
        self._accent = accent
        self._points: list[QPointF] = []
        self._path = QPainterPath()
        self._bounds = QRectF()
        self.setZValue(Z_LASSO)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    @property
    def points(self) -> list[QPointF]:
        return self._points

    def add_point(self, pt: QPointF) -> None:
        p = QPointF(pt)
        self.prepareGeometryChange()
        self._points.append(p)
        path = QPainterPath()
        if self._points:
            path.moveTo(self._points[0])
            for q in self._points[1:]:
                path.lineTo(q)
            if len(self._points) >= 3:
                path.closeSubpath()
        self._path = path
        self._bounds = path.boundingRect().adjusted(-8.0, -8.0, 8.0, 8.0) if self._points else QRectF()
        self.update()

    def closed_path(self) -> QPainterPath:
        path = QPainterPath()
        if len(self._points) >= 3:
            path.addPolygon(QPolygonF(self._points))
            path.closeSubpath()
        return path

    def set_accent(self, accent: str) -> None:
        if accent != self._accent:
            self._accent = accent
            self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if len(self._points) < 2:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor(self._accent)
        fill = QColor(accent)
        fill.setAlpha(22)
        pen = QPen(accent, 1.6, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(fill if len(self._points) >= 3 else Qt.BrushStyle.NoBrush)
        painter.drawPath(self._path)


class StrokeSelectionBoxItem(QGraphicsItem):
    """Caixa delimitadora discreta com alças de redimensionamento proporcional ao redor de traços selecionados."""

    def __init__(
        self,
        rect: QRectF,
        accent: str,
        input_bg: str,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._rect = QRectF(rect)
        self._accent = accent
        self._input_bg = input_bg
        self.setZValue(Z_LASSO)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def rect(self) -> QRectF:
        return QRectF(self._rect)

    def set_rect(self, rect: QRectF) -> None:
        self.prepareGeometryChange()
        self._rect = QRectF(rect)
        self.update()

    def set_theme_colors(self, accent: str, input_bg: str) -> None:
        self._accent = accent
        self._input_bg = input_bg
        self.update()

    def corner_points(self) -> dict[str, QPointF]:
        r = self._rect
        return {
            "tl": r.topLeft(),
            "tr": r.topRight(),
            "bl": r.bottomLeft(),
            "br": r.bottomRight(),
        }

    def hit_handle(self, local_pos: QPointF, scale_factor: float) -> str | None:
        tol = max(8.0, 13.0 / max(scale_factor, 1e-6))
        for name, pt in self.corner_points().items():
            if abs(local_pos.x() - pt.x()) <= tol and abs(local_pos.y() - pt.y()) <= tol:
                return name
        return None

    def boundingRect(self) -> QRectF:
        pad = 24.0
        return self._rect.adjusted(-pad, -pad, pad, pad)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        r = self._rect
        if r.isNull():
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor(self._accent)
        fill = QColor(accent)
        fill.setAlpha(14)

        border_pen = QPen(accent, 1.4, Qt.PenStyle.DashLine)
        border_pen.setCosmetic(True)
        painter.setPen(border_pen)
        painter.setBrush(fill)
        painter.drawRect(r)

        scale = max(painter.worldTransform().m11(), 0.2)
        hs = HANDLE_SIZE_PX / scale
        half = hs / 2.0
        handle_pen = QPen(accent, 1.5)
        handle_pen.setCosmetic(True)
        painter.setPen(handle_pen)
        painter.setBrush(QColor(self._input_bg))
        for pt in self.corner_points().values():
            painter.drawRoundedRect(
                QRectF(pt.x() - half, pt.y() - half, hs, hs),
                hs * 0.28,
                hs * 0.28,
            )


class SpaceGuideItem(QGraphicsItem):
    """Linha guia horizontal pontilhada exibida durante o gesto de Abrir / Fechar Espaço Vertical."""

    def __init__(
        self,
        page_width: float,
        start_y: float,
        accent: str,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._page_width = float(page_width)
        self._start_y = float(start_y)
        self._dy = 0.0
        self._accent = accent
        self.setZValue(Z_LASSO)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def set_delta(self, dy: float) -> None:
        if abs(dy - self._dy) > 1e-4:
            self.prepareGeometryChange()
            self._dy = float(dy)
            self.update()

    def set_accent(self, accent: str) -> None:
        if accent != self._accent:
            self._accent = accent
            self.update()

    def boundingRect(self) -> QRectF:
        y0 = min(self._start_y, self._start_y + self._dy) - 6.0
        y1 = max(self._start_y, self._start_y + self._dy) + 6.0
        return QRectF(0.0, y0, self._page_width, max(12.0, y1 - y0))

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor(self._accent)
        cur_y = self._start_y + self._dy

        if abs(self._dy) > 1.0:
            band = QColor(accent)
            band.setAlpha(18)
            top = min(self._start_y, cur_y)
            painter.fillRect(QRectF(0.0, top, self._page_width, abs(self._dy)), band)

            ref_color = QColor(accent)
            ref_color.setAlpha(115)
            ref_pen = QPen(ref_color, 1.1, Qt.PenStyle.DotLine)
            ref_pen.setCosmetic(True)
            painter.setPen(ref_pen)
            painter.drawLine(QPointF(0.0, self._start_y), QPointF(self._page_width, self._start_y))

        main_pen = QPen(accent, 1.8, Qt.PenStyle.DotLine)
        main_pen.setCosmetic(True)
        painter.setPen(main_pen)
        painter.drawLine(QPointF(0.0, cur_y), QPointF(self._page_width, cur_y))


class TapeItem(QGraphicsItem):
    """Fita de oclusão renderizada acima do PDF, imagens e traços (Z_TAPE)."""

    def __init__(
        self,
        tape: OcclusionTape,
        page_id: str = "",
        *,
        preview: bool = False,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self.tape = tape
        self.page_id = page_id
        self._preview = bool(preview)
        self._poly = QPolygonF()
        self._shape_path = QPainterPath()
        self._bounds = QRectF()
        self.setZValue(Z_TAPE)
        self.rebuild_geometry()

    def rebuild_geometry(self) -> None:
        self.prepareGeometryChange()
        pts = tape_serrated_polygon(self.tape.p0, self.tape.p1, self.tape.width)
        self._poly = QPolygonF([QPointF(x, y) for x, y in pts])
        path = QPainterPath()
        if not self._poly.isEmpty():
            path.addPolygon(self._poly)
            path.closeSubpath()
        self._shape_path = path
        min_x, min_y, max_x, max_y = tape_bounding_box(
            self.tape.p0, self.tape.p1, self.tape.width, pad=4.0
        )
        self._bounds = QRectF(min_x, min_y, max(1.0, max_x - min_x), max(1.0, max_y - min_y))
        self.update()

    def set_geometry(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        *,
        width: float | None = None,
    ) -> None:
        self.tape.p0 = (round(float(p0[0]), 2), round(float(p0[1]), 2))
        self.tape.p1 = (round(float(p1[0]), 2), round(float(p1[1]), 2))
        if width is not None:
            self.tape.width = float(width)
        self.rebuild_geometry()

    def set_revealed(self, revealed: bool) -> None:
        flag = bool(revealed)
        if self.tape.revealed != flag:
            self.tape.revealed = flag
            self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def shape(self) -> QPainterPath:
        return self._shape_path

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if self._poly.isEmpty():
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        base = QColor(self.tape.color)
        if not base.isValid():
            base = QColor("#d9ccb4")

        if self.tape.revealed:
            # Estado revelado: preenchimento translúcido (~14%) + contorno tracejado nítido
            fill = QColor(base)
            fill.setAlpha(36)
            border = QColor(base).darker(135) if not is_dark_color(base.name()) else QColor(base).lighter(145)
            border.setAlpha(155)
            pen = QPen(border, 1.35, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setBrush(QBrush(fill))
            painter.setPen(pen)
            painter.drawPolygon(self._poly)
        else:
            # Estado oculto: preenchimento fosco opaco bloqueando totalmente o conteúdo abaixo
            fill = QColor(base)
            fill.setAlpha(218 if self._preview else 255)
            border = QColor(base).darker(122) if not is_dark_color(base.name()) else QColor(base).lighter(130)
            border.setAlpha(210 if self._preview else 235)
            painter.setBrush(QBrush(fill))
            pen = QPen(border, 1.1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawPolygon(self._poly)

            # Textura diagonal fosca bem sutil (estilo fita adesiva de estudo)
            if self.tape.style == TAPE_STYLE_STRIPED:
                painter.save()
                painter.setClipPath(self._shape_path)
                stripe = QColor(0, 0, 0, 18) if not is_dark_color(base.name()) else QColor(255, 255, 255, 22)
                stripe_brush = QBrush(stripe, Qt.BrushStyle.BDiagPattern)
                painter.fillRect(self._bounds, stripe_brush)
                painter.restore()
        painter.restore()


