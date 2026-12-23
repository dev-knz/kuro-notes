"""Cache LRU de tiles `QPixmap` para padrões de fundo (pauta, grade e pontilhado)."""

from __future__ import annotations

import atexit
from collections import OrderedDict

from PySide6.QtCore import QCoreApplication, QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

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
