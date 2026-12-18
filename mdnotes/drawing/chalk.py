"""Textura procedural de giz (Chalk) em cache na memória e utilitários de renderização.

Gera uma única máscara de ruído multi-oitava (128×128, perfeitamente tileable) em memória
e deriva 8 níveis de densidade/porosidade modulados pela pressão da caneta:
- Pouca pressão: limiar mais alto e menor opacidade (traço mais falhado e poroso).
- Muita pressão: limiar mais baixo e maior opacidade (traço mais preenchido com micro-poros).
"""

from __future__ import annotations

import atexit
import random
from collections import OrderedDict

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QPixmap

from ..drawing_model import Stroke, segment_width_for_pressure

CHALK_MASK_SIZE = 128
CHALK_DENSITY_LEVELS = 8
CHALK_WIDTH_BOOST = 1.25  # giz tem ponta levemente mais larga/macia que caneta esferográfica
_CHALK_TEXTURE_CACHE_MAX = 128
_CHALK_SEED = 0xC4A1C5

_NOISE_FIELD: tuple[float, ...] | None = None
_ALPHA_MASK_IMAGES: dict[int, QImage] = {}
_TEXTURE_IMAGE_CACHE: OrderedDict[tuple[str, int], QImage] = OrderedDict()
_TEXTURE_PIXMAP_CACHE: OrderedDict[tuple[str, int], QPixmap] = OrderedDict()
_CHALK_HOOKED_APP_ID: int | None = None


def clear_chalk_texture_cache() -> None:
    """Esvazia o cache de QPixmaps do giz antes do encerramento do Qt."""
    _TEXTURE_PIXMAP_CACHE.clear()


atexit.register(clear_chalk_texture_cache)


def _ensure_chalk_shutdown_hook() -> None:
    global _CHALK_HOOKED_APP_ID
    app = QCoreApplication.instance()
    if app is None:
        return
    app_id = id(app)
    if _CHALK_HOOKED_APP_ID != app_id:
        _CHALK_HOOKED_APP_ID = app_id
        app.aboutToQuit.connect(clear_chalk_texture_cache)


def _periodic_value_grid(grid_size: int, rng: random.Random) -> list[float]:
    return [rng.random() for _ in range(grid_size * grid_size)]


def _sample_periodic_bilinear(grid: list[float], grid_size: int, u: float, v: float) -> float:
    gx = u * grid_size
    gy = v * grid_size
    x0 = int(gx) % grid_size
    y0 = int(gy) % grid_size
    x1 = (x0 + 1) % grid_size
    y1 = (y0 + 1) % grid_size
    fx = gx - int(gx)
    fy = gy - int(gy)
    # Smoothstep para evitar artefatos de grade
    sx = fx * fx * (3.0 - 2.0 * fx)
    sy = fy * fy * (3.0 - 2.0 * fy)

    v00 = grid[y0 * grid_size + x0]
    v10 = grid[y0 * grid_size + x1]
    v01 = grid[y1 * grid_size + x0]
    v11 = grid[y1 * grid_size + x1]
    top = v00 + sx * (v10 - v00)
    bot = v01 + sx * (v11 - v01)
    return top + sy * (bot - top)


def get_chalk_noise_field() -> tuple[float, ...]:
    """Retorna o campo de ruído tileable 128×128 em [0.0, 1.0], gerado uma única vez em memória."""
    global _NOISE_FIELD
    if _NOISE_FIELD is not None:
        return _NOISE_FIELD

    rng = random.Random(_CHALK_SEED)
    size = CHALK_MASK_SIZE
    coarse = _periodic_value_grid(24, rng)
    medium = _periodic_value_grid(48, rng)
    values: list[float] = [0.0] * (size * size)
    inv = 1.0 / size

    for y in range(size):
        v = y * inv
        row = y * size
        for x in range(size):
            u = x * inv
            n_coarse = _sample_periodic_bilinear(coarse, 24, u, v)
            n_medium = _sample_periodic_bilinear(medium, 48, u, v)
            n_fine = rng.random()
            # Mistura multi-escala: porosidade orgânica da lousa + grão fino de giz mineral
            combined = 0.28 * n_coarse + 0.34 * n_medium + 0.38 * n_fine
            # Micro-specks ocasionais reforçam o aspecto seco/arenoso
            if n_fine < 0.14:
                combined *= 0.45
            values[row + x] = min(1.0, max(0.0, combined))

    _NOISE_FIELD = tuple(values)
    return _NOISE_FIELD


def chalk_density_level(pressure: float) -> int:
    """Quantiza a pressão efetiva [0.0, 1.0] em um nível discreto de densidade [0..CHALK_DENSITY_LEVELS-1]."""
    p = max(0.0, min(1.0, float(pressure)))
    return min(CHALK_DENSITY_LEVELS - 1, max(0, int(round(p * (CHALK_DENSITY_LEVELS - 1)))))


def chalk_segment_width(base_width: float, effective_pressure: float) -> float:
    """Largura do traço de giz: mantém corpo mínimo legível mesmo com toque leve."""
    p = max(0.0, min(1.0, float(effective_pressure)))
    w = segment_width_for_pressure(base_width, 0.35 + 0.65 * p, highlighter=False)
    return max(1.2, w * CHALK_WIDTH_BOOST)


def chalk_alpha_mask_image(density_level: int) -> QImage:
    """Retorna a máscara de alfa 128×128 em cache para um nível de densidade [0..7]."""
    lvl = max(0, min(CHALK_DENSITY_LEVELS - 1, int(density_level)))
    cached = _ALPHA_MASK_IMAGES.get(lvl)
    if cached is not None:
        return cached

    noise = get_chalk_noise_field()
    size = CHALK_MASK_SIZE
    t = lvl / max(1, CHALK_DENSITY_LEVELS - 1)  # 0.0 (toque leve) .. 1.0 (pressão forte)

    # Pressão baixa: limiar alto (mais falhas) e opacidade mais suave.
    # Pressão alta: limiar baixo (mais preenchido) e opacidade encorpada, mantendo micro-poros.
    threshold = 0.58 - 0.44 * t
    softness = 0.24 - 0.06 * t
    max_alpha = 0.56 + 0.38 * t
    inv_soft = 1.0 / max(softness, 1e-4)

    buf = bytearray(size * size * 4)
    for idx, n in enumerate(noise):
        raw = (n - threshold) * inv_soft
        if raw <= 0.0:
            a = 0
        else:
            if raw >= 1.0:
                a_f = max_alpha
            else:
                # Smoothstep para bordas de grão naturais
                a_f = raw * raw * (3.0 - 2.0 * raw) * max_alpha
            a = int(round(a_f * 255.0))
        off = idx * 4
        # Format_ARGB32_Premultiplied em little-endian (BGRA): branco premultiplicado = (a, a, a, a)
        buf[off] = a
        buf[off + 1] = a
        buf[off + 2] = a
        buf[off + 3] = a

    img = QImage(
        bytes(buf),
        size,
        size,
        size * 4,
        QImage.Format.Format_ARGB32_Premultiplied,
    ).copy()
    _ALPHA_MASK_IMAGES[lvl] = img
    return img


def chalk_texture_image(color_hex: str, density_level: int) -> QImage:
    """Retorna um tile `QImage` colorido com textura de giz em cache LRU (seguro sem QPixmap)."""
    lvl = max(0, min(CHALK_DENSITY_LEVELS - 1, int(density_level)))
    key = (color_hex.lower(), lvl)
    cached = _TEXTURE_IMAGE_CACHE.get(key)
    if cached is not None:
        _TEXTURE_IMAGE_CACHE.move_to_end(key)
        return cached

    mask = chalk_alpha_mask_image(lvl)
    tinted = QImage(CHALK_MASK_SIZE, CHALK_MASK_SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    tinted.fill(QColor(color_hex))
    painter = QPainter(tinted)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.drawImage(0, 0, mask)
    painter.end()

    _TEXTURE_IMAGE_CACHE[key] = tinted
    _TEXTURE_IMAGE_CACHE.move_to_end(key)
    while len(_TEXTURE_IMAGE_CACHE) > _CHALK_TEXTURE_CACHE_MAX:
        _TEXTURE_IMAGE_CACHE.popitem(last=False)
    return tinted


def chalk_texture_pixmap(color_hex: str, density_level: int) -> QPixmap:
    """Retorna um tile `QPixmap` colorido com textura de giz em cache LRU para `QPainter` no canvas."""
    _ensure_chalk_shutdown_hook()
    lvl = max(0, min(CHALK_DENSITY_LEVELS - 1, int(density_level)))
    key = (color_hex.lower(), lvl)
    cached = _TEXTURE_PIXMAP_CACHE.get(key)
    if cached is not None:
        _TEXTURE_PIXMAP_CACHE.move_to_end(key)
        return cached

    pm = QPixmap.fromImage(chalk_texture_image(color_hex, lvl))
    _TEXTURE_PIXMAP_CACHE[key] = pm
    _TEXTURE_PIXMAP_CACHE.move_to_end(key)
    while len(_TEXTURE_PIXMAP_CACHE) > _CHALK_TEXTURE_CACHE_MAX:
        _TEXTURE_PIXMAP_CACHE.popitem(last=False)
    return pm


def make_chalk_pen(
    color: QColor | str,
    width: float,
    density_level: int,
    *,
    use_pixmap: bool = True,
) -> QPen:
    """Constrói um `QPen` com brush texturizado de giz para a largura e nível de densidade dados."""
    color_hex = color.name() if isinstance(color, QColor) else str(color)
    brush = (
        QBrush(chalk_texture_pixmap(color_hex, density_level))
        if use_pixmap
        else QBrush(chalk_texture_image(color_hex, density_level))
    )
    return QPen(
        brush,
        max(0.8, float(width)),
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )


def render_chalk_stroke_image(
    stroke: Stroke,
    color_hex: str,
    *,
    scale: float = 2.0,
) -> tuple[QRectF, QImage] | None:
    """Renderiza um traço de giz em um `QImage` transparente recortado ao bounding box (para exportação PDF)."""
    pts = stroke.points
    if not pts:
        return None

    max_w = chalk_segment_width(stroke.width, 1.0)
    pad = max_w * 0.75 + 2.0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    bounds = QRectF(
        min(xs) - pad,
        min(ys) - pad,
        max(xs) - min(xs) + 2.0 * pad,
        max(ys) - min(ys) + 2.0 * pad,
    )

    # Limita a dimensão máxima do raster para manter exportação rápida e leve em memória
    max_dim = 2048.0
    eff_scale = max(0.5, float(scale))
    longest = max(bounds.width(), bounds.height(), 1.0)
    if longest * eff_scale > max_dim:
        eff_scale = max_dim / longest

    img_w = max(2, int(round(bounds.width() * eff_scale)))
    img_h = max(2, int(round(bounds.height() * eff_scale)))
    image = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(eff_scale, eff_scale)
    painter.translate(-bounds.left(), -bounds.top())
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if len(pts) == 1:
        x, y, p = pts[0]
        pen = make_chalk_pen(
            color_hex,
            chalk_segment_width(stroke.width, p),
            chalk_density_level(p),
            use_pixmap=False,
        )
        painter.setPen(pen)
        painter.drawPoint(QPointF(x, y))
        painter.end()
        return bounds, image

    # Agrupa segmentos por (largura quantizada, nível de densidade) para fidelidade idêntica ao canvas
    buckets: dict[tuple[int, int], tuple[QPen, QPainterPath]] = {}
    last_key: tuple[int, int] | None = None

    def _get_bucket(w: float, lvl: int) -> tuple[tuple[int, int], QPainterPath]:
        w_key = max(1, int(round(w * 4.0)))
        key = (w_key, lvl)
        entry = buckets.get(key)
        if entry is None:
            path = QPainterPath()
            buckets[key] = (make_chalk_pen(color_hex, w_key / 4.0, lvl, use_pixmap=False), path)
            return key, path
        return key, entry[1]

    if len(pts) == 2:
        p_avg = 0.5 * (pts[0][2] + pts[1][2])
        _k, path = _get_bucket(chalk_segment_width(stroke.width, p_avg), chalk_density_level(p_avg))
        path.moveTo(pts[0][0], pts[0][1])
        path.lineTo(pts[1][0], pts[1][1])
    else:
        prev_x, prev_y = pts[0][0], pts[0][1]
        for i in range(1, len(pts) - 1):
            cx, cy, cp = pts[i]
            nx, ny, _np = pts[i + 1]
            mx, my = 0.5 * (cx + nx), 0.5 * (cy + ny)
            p_avg = 0.5 * (pts[i - 1][2] + cp)
            key, path = _get_bucket(chalk_segment_width(stroke.width, p_avg), chalk_density_level(p_avg))
            if key != last_key:
                path.moveTo(prev_x, prev_y)
            path.quadTo(cx, cy, mx, my)
            prev_x, prev_y = mx, my
            last_key = key

        lx, ly, lp = pts[-1]
        p_last = 0.5 * (pts[-2][2] + lp)
        key, path = _get_bucket(chalk_segment_width(stroke.width, p_last), chalk_density_level(p_last))
        if key != last_key:
            path.moveTo(prev_x, prev_y)
        path.lineTo(lx, ly)

    for pen, path in buckets.values():
        painter.setPen(pen)
        painter.drawPath(path)

    painter.end()
    return bounds, image
