"""Geradores paramétricos de formas geométricas e conectores com seta para o canvas vetorial."""

from __future__ import annotations

import math

SHAPE_AUTO = "auto"
SHAPE_ARROW_ORTHO = "arrow_ortho"
SHAPE_ARROW_CURVE = "arrow_curve"
SHAPE_RECT = "rect"
SHAPE_ELLIPSE = "ellipse"
SHAPE_TRIANGLE = "triangle"
SHAPE_DIAMOND = "diamond"
SHAPE_ROUNDED_RECT = "rounded_rect"

PARAMETRIC_SHAPES: tuple[str, ...] = (
    SHAPE_ARROW_ORTHO,
    SHAPE_ARROW_CURVE,
    SHAPE_RECT,
    SHAPE_ELLIPSE,
    SHAPE_TRIANGLE,
    SHAPE_DIAMOND,
    SHAPE_ROUNDED_RECT,
)

ALL_SHAPE_KINDS: tuple[str, ...] = (SHAPE_AUTO, *PARAMETRIC_SHAPES)

# Distância mínima em px de cena para confirmar uma forma (ignora micro-arrastos acidentais)
SHAPE_MIN_DRAG_PX: float = 6.0

_UNIFORM_PRESSURE: float = 0.5


def _sample_segment(
    a: tuple[float, float],
    b: tuple[float, float],
    *,
    step: float = 6.0,
) -> list[tuple[float, float]]:
    """Subdivide um segmento reto mantendo quinas nítidas no renderizador quadrático."""
    ax, ay = a
    bx, by = b
    dist = math.hypot(bx - ax, by - ay)
    if dist < 1e-4:
        return [a]
    n = max(2, min(48, int(math.ceil(dist / max(step, 2.0)))))
    # Pontos extras muito próximos das extremidades garantem quinas vivas no quadTo
    out: list[tuple[float, float]] = [a]
    if dist > 2.0:
        eps = min(0.6 / dist, 0.08)
        out.append((ax + (bx - ax) * eps, ay + (by - ay) * eps))
    for i in range(1, n):
        t = i / n
        out.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    if dist > 2.0:
        eps = min(0.6 / dist, 0.08)
        out.append((bx - (bx - ax) * eps, by - (by - ay) * eps))
    out.append(b)
    return out


def _sample_polyline(
    vertices: list[tuple[float, float]],
    *,
    closed: bool = False,
) -> list[tuple[float, float, float]]:
    """Converte vértices em polilinha amostrada com pressão uniforme para `Stroke`."""
    if len(vertices) < 2:
        return [(x, y, _UNIFORM_PRESSURE) for x, y in vertices]
    pts: list[tuple[float, float]] = []
    segs = list(zip(vertices, vertices[1:]))
    if closed and vertices[-1] != vertices[0]:
        segs.append((vertices[-1], vertices[0]))
    for idx, (a, b) in enumerate(segs):
        sampled = _sample_segment(a, b)
        if idx > 0 and pts:
            sampled = sampled[1:]
        pts.extend(sampled)
    return [(round(x, 2), round(y, 2), _UNIFORM_PRESSURE) for x, y in pts]


def _apply_aspect_lock(
    kind: str,
    p0: tuple[float, float],
    p1: tuple[float, float],
) -> tuple[float, float]:
    """Trava proporção 1:1 (formas) ou ângulos 0°/45°/90° (conectores) quando Shift está ativo."""
    x0, y0 = p0
    x1, y1 = p1
    dx = x1 - x0
    dy = y1 - y0
    if kind in (SHAPE_ARROW_ORTHO, SHAPE_ARROW_CURVE):
        if abs(dx) >= 2.0 * abs(dy):
            return (x1, y0)
        if abs(dy) >= 2.0 * abs(dx):
            return (x0, y1)
        side = max(abs(dx), abs(dy))
        return (x0 + (side if dx >= 0 else -side), y0 + (side if dy >= 0 else -side))
    side = max(abs(dx), abs(dy))
    return (x0 + (side if dx >= 0 else -side), y0 + (side if dy >= 0 else -side))


def _circle_points(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    *,
    start_angle: float = 0.0,
    steps: int = 48,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        theta = start_angle + (2.0 * math.pi * i) / steps
        pts.append((cx + rx * math.cos(theta), cy + ry * math.sin(theta)))
    return pts


def _arrowhead_vertices(
    tip: tuple[float, float],
    angle: float,
    *,
    head_len: float,
    half_angle_rad: float = math.radians(28.0),
) -> list[tuple[float, float]]:
    tx, ty = tip
    left = (
        tx - head_len * math.cos(angle - half_angle_rad),
        ty - head_len * math.sin(angle - half_angle_rad),
    )
    right = (
        tx - head_len * math.cos(angle + half_angle_rad),
        ty - head_len * math.sin(angle + half_angle_rad),
    )
    return [tip, left, tip, right]


def _append_sampled_chain(
    dest: list[tuple[float, float]],
    vertices: list[tuple[float, float]],
) -> None:
    for a, b in zip(vertices, vertices[1:]):
        seg = _sample_segment(a, b)
        if dest:
            seg = seg[1:]
        dest.extend(seg)


def _generate_rect(left: float, top: float, right: float, bottom: float) -> list[tuple[float, float, float]]:
    return _sample_polyline(
        [(left, top), (right, top), (right, bottom), (left, bottom)],
        closed=True,
    )


def _generate_ellipse(left: float, top: float, right: float, bottom: float) -> list[tuple[float, float, float]]:
    cx = 0.5 * (left + right)
    cy = 0.5 * (top + bottom)
    rx = max(0.5, 0.5 * (right - left))
    ry = max(0.5, 0.5 * (bottom - top))
    perimeter = math.pi * (3.0 * (rx + ry) - math.sqrt(max(0.0, (3.0 * rx + ry) * (rx + 3.0 * ry))))
    steps = max(32, min(96, int(round(perimeter / 5.0))))
    pts = _circle_points(cx, cy, rx, ry, steps=steps)
    return [(round(x, 2), round(y, 2), _UNIFORM_PRESSURE) for x, y in pts]


def _generate_triangle(left: float, top: float, right: float, bottom: float) -> list[tuple[float, float, float]]:
    cx = 0.5 * (left + right)
    return _sample_polyline(
        [(cx, top), (right, bottom), (left, bottom)],
        closed=True,
    )


def _generate_diamond(left: float, top: float, right: float, bottom: float) -> list[tuple[float, float, float]]:
    cx = 0.5 * (left + right)
    cy = 0.5 * (top + bottom)
    return _sample_polyline(
        [(cx, top), (right, cy), (cx, bottom), (left, cy)],
        closed=True,
    )


def _generate_rounded_rect(
    left: float, top: float, right: float, bottom: float
) -> list[tuple[float, float, float]]:
    w = max(1.0, right - left)
    h = max(1.0, bottom - top)
    r = min(w, h) * 0.22
    r = max(2.0, min(r, 26.0, w * 0.45, h * 0.45))

    arc_steps = 8
    pts: list[tuple[float, float]] = []

    def _arc(cx: float, cy: float, a0: float, a1: float) -> None:
        for i in range(arc_steps + 1):
            t = a0 + (a1 - a0) * (i / arc_steps)
            p = (cx + r * math.cos(t), cy + r * math.sin(t))
            if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 0.2:
                pts.append(p)

    # Topo-esquerdo -> topo-direito -> baixo-direito -> baixo-esquerdo (horário)
    _arc(left + r, top + r, math.pi, 1.5 * math.pi)
    _append_sampled_chain(pts, [(left + r, top), (right - r, top)])
    _arc(right - r, top + r, 1.5 * math.pi, 2.0 * math.pi)
    _append_sampled_chain(pts, [(right, top + r), (right, bottom - r)])
    _arc(right - r, bottom - r, 0.0, 0.5 * math.pi)
    _append_sampled_chain(pts, [(right - r, bottom), (left + r, bottom)])
    _arc(left + r, bottom - r, 0.5 * math.pi, math.pi)
    _append_sampled_chain(pts, [(left, bottom - r), (left, top + r)])
    if pts:
        pts.append(pts[0])
    return [(round(x, 2), round(y, 2), _UNIFORM_PRESSURE) for x, y in pts]


def _generate_arrow_ortho(
    p0: tuple[float, float],
    p1: tuple[float, float],
    *,
    stroke_width: float,
    origin_dot: bool = True,
) -> list[tuple[float, float, float]]:
    x0, y0 = p0
    x1, y1 = p1
    dx = x1 - x0
    dy = y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1e-3:
        return [(round(x0, 2), round(y0, 2), _UNIFORM_PRESSURE)]

    head_len = max(9.0, min(18.0, stroke_width * 4.2, dist * 0.42))
    dot_r = max(2.4, min(4.8, stroke_width * 1.15)) if (origin_dot and dist > 16.0) else 0.0

    # Caminho ortogonal em Z (ou reta se quase colinear): sai na direção dominante
    if abs(dx) >= abs(dy):
        if abs(dy) < 4.0:
            path_verts = [(x0, y0), (x1, y1)]
            start_angle = math.atan2(dy, dx)
            end_angle = start_angle
        else:
            mx = 0.5 * (x0 + x1)
            path_verts = [(x0, y0), (mx, y0), (mx, y1), (x1, y1)]
            start_angle = 0.0 if dx >= 0 else math.pi
            end_angle = 0.0 if dx >= 0 else math.pi
    else:
        if abs(dx) < 4.0:
            path_verts = [(x0, y0), (x1, y1)]
            start_angle = math.atan2(dy, dx)
            end_angle = start_angle
        else:
            my = 0.5 * (y0 + y1)
            path_verts = [(x0, y0), (x0, my), (x1, my), (x1, y1)]
            start_angle = 0.5 * math.pi if dy >= 0 else -0.5 * math.pi
            end_angle = 0.5 * math.pi if dy >= 0 else -0.5 * math.pi

    pts: list[tuple[float, float]] = []
    if dot_r > 0.0:
        pts.extend(_circle_points(x0, y0, dot_r, dot_r, start_angle=start_angle, steps=16))
        # Começa a haste exatamente na borda do círculo de origem
        path_verts[0] = (x0 + dot_r * math.cos(start_angle), y0 + dot_r * math.sin(start_angle))

    _append_sampled_chain(pts, path_verts)
    _append_sampled_chain(pts, _arrowhead_vertices((x1, y1), end_angle, head_len=head_len))
    return [(round(x, 2), round(y, 2), _UNIFORM_PRESSURE) for x, y in pts]


def _generate_arrow_curve(
    p0: tuple[float, float],
    p1: tuple[float, float],
    *,
    stroke_width: float,
    origin_dot: bool = True,
) -> list[tuple[float, float, float]]:
    x0, y0 = p0
    x1, y1 = p1
    dx = x1 - x0
    dy = y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1e-3:
        return [(round(x0, 2), round(y0, 2), _UNIFORM_PRESSURE)]

    head_len = max(9.0, min(18.0, stroke_width * 4.2, dist * 0.42))
    dot_r = max(2.4, min(4.8, stroke_width * 1.15)) if (origin_dot and dist > 16.0) else 0.0

    # Curva cúbica suave em S: tangentes iniciais/finais alinhadas ao eixo dominante
    if abs(dx) >= abs(dy):
        start_angle = 0.0 if dx >= 0 else math.pi
        end_angle = start_angle
        sx = x0 + (dot_r * math.cos(start_angle) if dot_r > 0.0 else 0.0)
        sy = y0 + (dot_r * math.sin(start_angle) if dot_r > 0.0 else 0.0)
        ctrl = max(abs(x1 - sx) * 0.5, 12.0) * (1.0 if dx >= 0 else -1.0)
        c1 = (sx + ctrl, sy)
        c2 = (x1 - ctrl, y1)
    else:
        start_angle = 0.5 * math.pi if dy >= 0 else -0.5 * math.pi
        end_angle = start_angle
        sx = x0 + (dot_r * math.cos(start_angle) if dot_r > 0.0 else 0.0)
        sy = y0 + (dot_r * math.sin(start_angle) if dot_r > 0.0 else 0.0)
        ctrl = max(abs(y1 - sy) * 0.5, 12.0) * (1.0 if dy >= 0 else -1.0)
        c1 = (sx, sy + ctrl)
        c2 = (x1, y1 - ctrl)

    pts: list[tuple[float, float]] = []
    if dot_r > 0.0:
        pts.extend(_circle_points(x0, y0, dot_r, dot_r, start_angle=start_angle, steps=16))

    steps = max(20, min(64, int(round(dist / 5.0))))
    for i in range(steps + 1):
        t = i / steps
        u = 1.0 - t
        bx = u**3 * sx + 3 * u**2 * t * c1[0] + 3 * u * t**2 * c2[0] + t**3 * x1
        by = u**3 * sy + 3 * u**2 * t * c1[1] + 3 * u * t**2 * c2[1] + t**3 * y1
        if not pts or math.hypot(bx - pts[-1][0], by - pts[-1][1]) > 0.15:
            pts.append((bx, by))

    # Tangente final real da curva cúbica em t=1: 3 * (p1 - c2)
    tx_dir = x1 - c2[0]
    ty_dir = y1 - c2[1]
    if math.hypot(tx_dir, ty_dir) > 1e-4:
        end_angle = math.atan2(ty_dir, tx_dir)

    _append_sampled_chain(pts, _arrowhead_vertices((x1, y1), end_angle, head_len=head_len))
    return [(round(x, 2), round(y, 2), _UNIFORM_PRESSURE) for x, y in pts]


def generate_shape_points(
    kind: str,
    p0: tuple[float, float],
    p1: tuple[float, float],
    *,
    stroke_width: float = 2.6,
    lock_aspect: bool = False,
    origin_dot: bool = True,
) -> list[tuple[float, float, float]]:
    """Gera a lista de pontos `(x, y, pressure)` para a forma ou conector paramétrico `kind`."""
    if kind == SHAPE_AUTO or math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 1e-4:
        return []
    end = _apply_aspect_lock(kind, p0, p1) if lock_aspect else p1
    if kind == SHAPE_ARROW_ORTHO:
        return _generate_arrow_ortho(p0, end, stroke_width=stroke_width, origin_dot=origin_dot)
    if kind == SHAPE_ARROW_CURVE:
        return _generate_arrow_curve(p0, end, stroke_width=stroke_width, origin_dot=origin_dot)

    left = min(p0[0], end[0])
    right = max(p0[0], end[0])
    top = min(p0[1], end[1])
    bottom = max(p0[1], end[1])

    if kind == SHAPE_RECT:
        return _generate_rect(left, top, right, bottom)
    if kind == SHAPE_ELLIPSE:
        return _generate_ellipse(left, top, right, bottom)
    if kind == SHAPE_TRIANGLE:
        return _generate_triangle(left, top, right, bottom)
    if kind == SHAPE_DIAMOND:
        return _generate_diamond(left, top, right, bottom)
    if kind == SHAPE_ROUNDED_RECT:
        return _generate_rounded_rect(left, top, right, bottom)
    return _generate_rect(left, top, right, bottom)
