"""Geometria, hit-testing e helpers da ferramenta Fita de Oclusão (`Tape`)."""

from __future__ import annotations

import math

from ..drawing_model import (
    DEFAULT_TAPE_COLOR,
    DEFAULT_TAPE_WIDTH,
    MAX_TAPE_WIDTH,
    MIN_TAPE_WIDTH,
    TAPE_STYLE_SOLID,
    TAPE_STYLE_STRIPED,
    TAPE_STYLES,
    OcclusionTape,
    new_tape_id,
    normalize_tape_color,
    normalize_tape_width,
)

# Comprimento mínimo em px de cena para criar uma nova fita (abaixo disso trata-se como clique curto)
TAPE_MIN_DRAG_PX: float = 10.0

# 3 espessuras úteis: texto fino de PDF (P), linha padrão (M), escrita alta/fórmulas/linhas duplas (G)
TAPE_WIDTH_PRESETS: dict[str, float] = {
    "small": 14.0,
    "medium": 28.0,
    "large": 60.0,
}

# 5 cores foscas pensadas para estudo (areia/creme, grafite suave, azul suave, verde-sálvia, âmbar)
TAPE_COLOR_PRESETS: tuple[str, ...] = (
    "#d9ccb4",
    "#9ca3af",
    "#93b7d6",
    "#9dc2a8",
    "#e0b878",
)


def lock_tape_endpoint(
    p0: tuple[float, float],
    p1: tuple[float, float],
) -> tuple[float, float]:
    """Trava o traço da fita em horizontal (0°) ou vertical (90°) quando Shift está pressionado."""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    if abs(dx) >= abs(dy):
        return (p1[0], p0[1])
    return (p0[0], p1[1])


def tape_length(p0: tuple[float, float], p1: tuple[float, float]) -> float:
    """Comprimento euclidiano da linha central da fita."""
    return math.hypot(p1[0] - p0[0], p1[1] - p0[1])


def tape_axis(
    p0: tuple[float, float],
    p1: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Retorna `(ux, uy, nx, ny)` — vetor unitário ao longo da fita e normal perpendicular."""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return (1.0, 0.0, 0.0, 1.0)
    ux = dx / length
    uy = dy / length
    return (ux, uy, -uy, ux)


def tape_corners(
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
) -> list[tuple[float, float]]:
    """Retorna os 4 cantos do retângulo orientado da fita no sentido horário."""
    _ux, _uy, nx, ny = tape_axis(p0, p1)
    hw = max(MIN_TAPE_WIDTH, float(width)) * 0.5
    return [
        (round(p0[0] - nx * hw, 2), round(p0[1] - ny * hw, 2)),
        (round(p1[0] - nx * hw, 2), round(p1[1] - ny * hw, 2)),
        (round(p1[0] + nx * hw, 2), round(p1[1] + ny * hw, 2)),
        (round(p0[0] + nx * hw, 2), round(p0[1] + ny * hw, 2)),
    ]


def tape_serrated_polygon(
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
    *,
    tooth_depth: float | None = None,
    tooth_count: int | None = None,
) -> list[tuple[float, float]]:
    """Retorna o polígono orientado da fita com pontas discretamente serrilhadas em `p0` e `p1`."""
    length = tape_length(p0, p1)
    if length < 1e-4:
        return []
    ux, uy, nx, ny = tape_axis(p0, p1)
    w = max(MIN_TAPE_WIDTH, float(width))
    hw = w * 0.5
    # Dentes proporcionais nas extremidades (limitados para nunca cruzar o meio de fitas curtas)
    count = max(2, int(tooth_count)) if tooth_count is not None else max(3, min(9, int(round(w / 6.5))))
    raw_depth = float(tooth_depth) if tooth_depth is not None else max(1.8, min(5.5, w * 0.12))
    depth = min(raw_depth, length * 0.22)

    pts: list[tuple[float, float]] = []

    # Borda superior: de p0 até p1 (em -hw)
    # Ponta direita (em p1): serrilhado de -hw até +hw
    steps = count * 2
    for i in range(steps + 1):
        frac = -1.0 + 2.0 * (i / steps)
        # Vales recuados para dentro em índices ímpares
        along = length - (depth if (i % 2 == 1) else 0.0)
        perp = frac * hw
        pts.append((round(p0[0] + ux * along + nx * perp, 2), round(p0[1] + uy * along + ny * perp, 2)))

    # Ponta esquerda (em p0): serrilhado de +hw até -hw
    for i in range(steps + 1):
        frac = 1.0 - 2.0 * (i / steps)
        along = depth if (i % 2 == 1) else 0.0
        perp = frac * hw
        pts.append((round(p0[0] + ux * along + nx * perp, 2), round(p0[1] + uy * along + ny * perp, 2)))

    return pts


def tape_bounding_box(
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
    *,
    pad: float = 0.0,
) -> tuple[float, float, float, float]:
    """Retorna `(min_x, min_y, max_x, max_y)` da fita em coordenadas de página."""
    corners = tape_corners(p0, p1, width)
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    extra = max(0.0, float(pad))
    return (min(xs) - extra, min(ys) - extra, max(xs) + extra, max(ys) + extra)


def tape_contains_point(
    tape: OcclusionTape,
    point: tuple[float, float],
    *,
    tolerance: float = 4.0,
) -> bool:
    """Hit-testing exato no referencial orientado da fita."""
    length = tape_length(tape.p0, tape.p1)
    if length < 1e-4:
        return math.hypot(point[0] - tape.p0[0], point[1] - tape.p0[1]) <= tape.width * 0.5 + tolerance
    ux, uy, nx, ny = tape_axis(tape.p0, tape.p1)
    rx = point[0] - tape.p0[0]
    ry = point[1] - tape.p0[1]
    along = rx * ux + ry * uy
    perp = rx * nx + ry * ny
    tol = max(0.0, float(tolerance))
    return (-tol <= along <= length + tol) and (abs(perp) <= tape.width * 0.5 + tol)


def tape_intersects_circle(
    tape: OcclusionTape,
    center: tuple[float, float],
    radius: float,
) -> bool:
    """Verifica interseção entre a caixa orientada da fita e um círculo (usado pela borracha)."""
    r = max(0.0, float(radius))
    length = tape_length(tape.p0, tape.p1)
    hw = tape.width * 0.5
    if length < 1e-4:
        return math.hypot(center[0] - tape.p0[0], center[1] - tape.p0[1]) <= hw + r
    ux, uy, nx, ny = tape_axis(tape.p0, tape.p1)
    rx = center[0] - tape.p0[0]
    ry = center[1] - tape.p0[1]
    along = rx * ux + ry * uy
    perp = rx * nx + ry * ny
    clamped_along = max(0.0, min(length, along))
    clamped_perp = max(-hw, min(hw, perp))
    return math.hypot(along - clamped_along, perp - clamped_perp) <= r


def serialize_tape(tape: OcclusionTape) -> dict:
    """Helper funcional para serializar uma `OcclusionTape`."""
    return tape.to_dict()


def deserialize_tape(data: object) -> OcclusionTape:
    """Helper funcional para desserializar uma `OcclusionTape`."""
    return OcclusionTape.from_dict(data)


__all__ = [
    "DEFAULT_TAPE_COLOR",
    "DEFAULT_TAPE_WIDTH",
    "MAX_TAPE_WIDTH",
    "MIN_TAPE_WIDTH",
    "TAPE_COLOR_PRESETS",
    "TAPE_MIN_DRAG_PX",
    "TAPE_STYLES",
    "TAPE_STYLE_SOLID",
    "TAPE_STYLE_STRIPED",
    "TAPE_WIDTH_PRESETS",
    "OcclusionTape",
    "deserialize_tape",
    "lock_tape_endpoint",
    "new_tape_id",
    "normalize_tape_color",
    "normalize_tape_width",
    "serialize_tape",
    "tape_axis",
    "tape_bounding_box",
    "tape_contains_point",
    "tape_corners",
    "tape_intersects_circle",
    "tape_length",
    "tape_serrated_polygon",
]
