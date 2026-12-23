"""Cache LRU de tiles `QPixmap` para padrões de fundo (pauta, grade e pontilhado)."""

from __future__ import annotations

import atexit
import math
from collections import OrderedDict

from PySide6.QtCore import QCoreApplication, QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QTransform

from ..drawing_model import DEFAULT_GRID_SPACING

PATTERN_SPACING = float(DEFAULT_GRID_SPACING)

_PATTERN_TILE_CACHE_MAX = 64
_PATTERN_TILE_DPR = 2.0
_PATTERN_TILE_CACHE: OrderedDict[tuple[str, str, str, int], QPixmap] = OrderedDict()
_PATTERN_TILE_HOOKED_APP_ID: int | None = None


def clear_pattern_tile_cache() -> None:
    """Esvazia o cache global de tiles `QPixmap` antes do encerramento do Qt."""
    _PATTERN_TILE_CACHE.clear()


atexit.register(clear_pattern_tile_cache)


def _ensure_pattern_cache_shutdown_hook() -> None:
    global _PATTERN_TILE_HOOKED_APP_ID
    app = QCoreApplication.instance()
    if app is None:
        return
    app_id = id(app)
    if _PATTERN_TILE_HOOKED_APP_ID != app_id:
        _PATTERN_TILE_HOOKED_APP_ID = app_id
        app.aboutToQuit.connect(clear_pattern_tile_cache)


def pattern_tile_pixmap(
    background_style: str,
    paper_hex: str,
    grid_hex: str,
    spacing: float = PATTERN_SPACING,
) -> QPixmap:
    """Retorna um tile `QPixmap` em cache LRU para pauta, grade ou pontilhado.

    Renderizado em 2x DPR com tamanho múltiplo exato do espaçamento (`spacing × spacing` lógicos,
    ex.: 96×96 px físicos para 48×48 lógicos) para nitidez em HiDPI/zoom, permitindo pintar
    qualquer região exposta com uma única chamada `fillRect(..., QBrush(tile))`.
    """
    _ensure_pattern_cache_shutdown_hook()
    step = max(4, int(round(float(spacing))))
    key = (background_style, paper_hex.lower(), grid_hex.lower(), step)
    cached = _PATTERN_TILE_CACHE.get(key)
    if cached is not None:
        _PATTERN_TILE_CACHE.move_to_end(key)
        return cached

    phys = int(round(step * _PATTERN_TILE_DPR))
    tile = QPixmap(phys, phys)
    tile.setDevicePixelRatio(_PATTERN_TILE_DPR)
    tile.fill(QColor(paper_hex))

    painter = QPainter(tile)
    grid = QColor(grid_hex)
    if background_style == "dots":
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grid)
        half = step / 2.0
        painter.drawEllipse(QPointF(half, half), 1.2, 1.2)
    elif background_style == "lines":
        painter.setPen(QPen(grid, 0.85))
        y = step - 0.5
        painter.drawLine(QPointF(0.0, y), QPointF(float(step), y))
    elif background_style == "grid":
        painter.setPen(QPen(grid, 0.85))
        half = (step / 2.0) - 0.5
        pos = step - 0.5
        for p in (half, pos):
            painter.drawLine(QPointF(0.0, p), QPointF(float(step), p))
            painter.drawLine(QPointF(p, 0.0), QPointF(p, float(step)))
    painter.end()

    _PATTERN_TILE_CACHE[key] = tile
    _PATTERN_TILE_CACHE.move_to_end(key)
    while len(_PATTERN_TILE_CACHE) > _PATTERN_TILE_CACHE_MAX:
        _PATTERN_TILE_CACHE.popitem(last=False)
    return tile


def draw_pixel_aligned_grid(
    painter: QPainter,
    exposed: QRectF,
    paper_hex: str,
    grid_hex: str,
    spacing: float = PATTERN_SPACING,
) -> None:
    """Desenha papel quadriculado com linhas alinhadas à grade física de pixels.

    Evita aliasing/moiré em zooms fracionários (ex.: 121%) onde tiles QPixmap
    fazem linhas alternadas aparecerem mais escuras ou mais grossas. Cada linha
    é desenhada em passada única, sem antialiasing, com QPen cosmética de 1px
    alinhada ao centro do pixel do dispositivo.
    """
    painter.fillRect(exposed, QColor(paper_hex))

    step = max(4, int(round(float(spacing))))
    cell = step / 2.0
    kx0 = math.ceil(exposed.left() / cell)
    kx1 = math.floor(exposed.right() / cell)
    ky0 = math.ceil(exposed.top() / cell)
    ky1 = math.floor(exposed.bottom() / cell)
    if kx0 > kx1 and ky0 > ky1:
        return

    xf = painter.worldTransform()
    grid_color = QColor(grid_hex)

    if xf.isRotating():
        painter.save()
        pen = QPen(grid_color, 1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        lines: list[QLineF] = []
        for k in range(kx0, kx1 + 1):
            x = k * cell
            lines.append(QLineF(x, exposed.top(), x, exposed.bottom()))
        for k in range(ky0, ky1 + 1):
            y = k * cell
            lines.append(QLineF(exposed.left(), y, exposed.right(), y))
        if lines:
            painter.drawLines(lines)
        painter.restore()
        return

    dev = painter.device()
    dpr = max(1.0, float(dev.devicePixelRatioF())) if dev is not None else 1.0
    dev_rect = xf.mapRect(exposed)
    sx, sy = xf.m11(), xf.m22()
    tx, ty = xf.dx(), xf.dy()
    x_min, x_max = dev_rect.left(), dev_rect.right()
    y_min, y_max = dev_rect.top(), dev_rect.bottom()

    lines = []
    for k in range(kx0, kx1 + 1):
        dev_x = (round((sx * (k * cell) + tx) * dpr) + 0.5) / dpr
        lines.append(QLineF(dev_x, y_min, dev_x, y_max))
    for k in range(ky0, ky1 + 1):
        dev_y = (round((sy * (k * cell) + ty) * dpr) + 0.5) / dpr
        lines.append(QLineF(x_min, dev_y, x_max, dev_y))

    if not lines:
        return

    painter.save()
    painter.setWorldTransform(QTransform())
    painter.setClipRect(dev_rect, Qt.ClipOperation.IntersectClip)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    pen = QPen(grid_color, 1.0)
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.drawLines(lines)
    painter.restore()

