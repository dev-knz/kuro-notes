"""Solver determinístico de layout força-dirigida (Fruchterman-Reingold, Python puro)."""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Iterable, Mapping, Sequence


def _deterministic_seed(node_ids: Sequence[str]) -> int:
    h = hashlib.blake2b(digest_size=8)
    for nid in sorted(node_ids):
        h.update(nid.encode("utf-8"))
        h.update(b"\x00")
    return int.from_bytes(h.digest(), "big")


def _initial_positions(
    connected_ids: list[str],
    *,
    center_id: str | None,
    initial_positions: Mapping[str, tuple[float, float]] | None,
    radius: float,
    rng: random.Random,
) -> dict[str, list[float]]:
    pos: dict[str, list[float]] = {}
    n = len(connected_ids)
    for idx, nid in enumerate(connected_ids):
        if nid == center_id:
            pos[nid] = [0.0, 0.0]
            continue
        if initial_positions is not None and nid in initial_positions:
            x, y = initial_positions[nid]
            if math.isfinite(x) and math.isfinite(y):
                pos[nid] = [float(x), float(y)]
                continue
        # Distribuição inicial determinística em espiral suave para evitar colisões exatas
        angle = (2.0 * math.pi * idx) / max(1, n) + rng.uniform(-0.12, 0.12)
        r = radius * (0.45 + 0.55 * math.sqrt((idx + 1) / max(1, n)))
        pos[nid] = [math.cos(angle) * r, math.sin(angle) * r]
    return pos


def _run_fr_steps(
    pos: dict[str, list[float]],
    connected_ids: list[str],
    edge_pairs: list[tuple[str, str]],
    *,
    pinned: set[str],
    k: float,
    iterations: int,
    initial_temp: float,
) -> None:
    n = len(connected_ids)
    if n <= 1 or iterations <= 0:
        return

    k2 = k * k
    inv_k = 1.0 / max(k, 1e-6)
    gravity = 0.055
    # Repulsão de longo alcance limitada para manter O(N²) rápido em 200+ nós
    cutoff = k * 5.5
    cutoff2 = cutoff * cutoff

    idx_map = {nid: i for i, nid in enumerate(connected_ids)}
    xs = [pos[nid][0] for nid in connected_ids]
    ys = [pos[nid][1] for nid in connected_ids]
    is_pinned = [nid in pinned for nid in connected_ids]
    edge_indices = [
        (idx_map[a], idx_map[b])
        for a, b in edge_pairs
        if a in idx_map and b in idx_map and a != b
    ]

    for step in range(iterations):
        temp = initial_temp * max(0.08, 1.0 - (step / max(1, iterations)))
        dx_acc = [0.0] * n
        dy_acc = [0.0] * n

        # 1) Repulsão entre pares
        for i in range(n):
            xi = xs[i]
            yi = ys[i]
            for j in range(i + 1, n):
                dx = xi - xs[j]
                dy = yi - ys[j]
                dist2 = dx * dx + dy * dy
                if dist2 > cutoff2:
                    continue
                if dist2 < 1.0:
                    # Perturbação determinística mínima se dois nós estiverem exatamente sobrepostos
                    dx = 0.7 if ((i + j) % 2 == 0) else -0.7
                    dy = 0.7 if (i % 2 == 0) else -0.7
                    dist2 = dx * dx + dy * dy
                dist = math.sqrt(dist2)
                force = k2 / dist
                fx = (dx / dist) * force
                fy = (dy / dist) * force
                dx_acc[i] += fx
                dy_acc[i] += fy
                dx_acc[j] -= fx
                dy_acc[j] -= fy

        # 2) Atração nas arestas
        for i, j in edge_indices:
            dx = xs[i] - xs[j]
            dy = ys[i] - ys[j]
            dist = math.hypot(dx, dy)
            if dist < 1e-4:
                continue
            force = (dist * dist) * inv_k
            fx = (dx / dist) * force
            fy = (dy / dist) * force
            dx_acc[i] -= fx
            dy_acc[i] -= fy
            dx_acc[j] += fx
            dy_acc[j] += fy

        # 3) Gravidade suave para o centro + amortecimento por temperatura
        for i in range(n):
            if is_pinned[i]:
                continue
            fx = dx_acc[i] - xs[i] * gravity
            fy = dy_acc[i] - ys[i] * gravity
            disp = math.hypot(fx, fy)
            if disp > 1e-6:
                scale = min(disp, temp) / disp
                xs[i] += fx * scale
                ys[i] += fy * scale

    for i, nid in enumerate(connected_ids):
        pos[nid][0] = xs[i]
        pos[nid][1] = ys[i]


def compute_layout(
    node_ids: Sequence[str],
    edges: Sequence[tuple[str, str]],
    *,
    center_id: str | None = None,
    initial_positions: Mapping[str, tuple[float, float]] | None = None,
    pinned_ids: Iterable[str] | None = None,
    iterations: int = 70,
    area_scale: float = 1.0,
) -> dict[str, tuple[float, float]]:
    """Calcula posições `(x, y)` determinísticas para os nós de um grafo local ou global."""
    unique_ids = sorted(dict.fromkeys(node_ids))
    if not unique_ids:
        return {}
    if len(unique_ids) == 1:
        only = unique_ids[0]
        if initial_positions is not None and only in initial_positions and only != center_id:
            x, y = initial_positions[only]
            if math.isfinite(x) and math.isfinite(y):
                return {only: (round(float(x), 2), round(float(y), 2))}
        return {only: (0.0, 0.0)}

    valid_set = set(unique_ids)
    clean_edges = [(a, b) for a, b in edges if a in valid_set and b in valid_set and a != b]

    degree: dict[str, int] = {nid: 0 for nid in unique_ids}
    for a, b in clean_edges:
        degree[a] += 1
        degree[b] += 1

    pinned = set(pinned_ids or ())
    if center_id is not None and center_id in valid_set:
        pinned.add(center_id)

    connected_ids = [
        nid for nid in unique_ids if degree[nid] > 0 or nid == center_id or nid in pinned
    ]
    orphan_ids = [nid for nid in unique_ids if nid not in set(connected_ids)]

    rng = random.Random(_deterministic_seed(unique_ids))
    k = max(84.0, min(148.0, 108.0 * max(0.5, float(area_scale))))
    init_radius = max(96.0, k * math.sqrt(max(1, len(connected_ids))) * 0.72)

    pos = _initial_positions(
        connected_ids,
        center_id=center_id,
        initial_positions=initial_positions,
        radius=init_radius,
        rng=rng,
    )

    eff_iters = int(iterations)
    if len(connected_ids) > 140:
        eff_iters = min(eff_iters, 36)
    elif len(connected_ids) > 80:
        eff_iters = min(eff_iters, 52)

    _run_fr_steps(
        pos,
        connected_ids,
        clean_edges,
        pinned=pinned,
        k=k,
        iterations=max(1, eff_iters),
        initial_temp=max(32.0, k * 0.72),
    )

    # Centraliza suavemente a massa conectada quando não há nó central fixado
    if connected_ids and center_id is None and not pinned:
        cx = sum(pos[nid][0] for nid in connected_ids) / len(connected_ids)
        cy = sum(pos[nid][1] for nid in connected_ids) / len(connected_ids)
        for nid in connected_ids:
            pos[nid][0] -= cx
            pos[nid][1] -= cy

    # Afastamento leve considerando caixas aproximadas de rótulos dos nós conectados
    if 1 < len(connected_ids) <= 220:
        _separate_label_boxes(pos, connected_ids, pinned=pinned, min_dx=118.0, min_dy=44.0, passes=6)

    result: dict[str, tuple[float, float]] = {
        nid: (round(pos[nid][0], 2), round(pos[nid][1], 2)) for nid in connected_ids
    }

    # Organiza nós órfãos (isolados) em anéis elípticos amplos aproveitando a largura horizontal
    if orphan_ids:
        max_rx = max((abs(x) for x, _y in result.values()), default=0.0)
        max_ry = max((abs(y) for _x, y in result.values()), default=0.0)
        aspect_x = 1.48
        ring_step_y = 78.0
        arc_spacing = 136.0

        base_ry = max(125.0, max_ry + 92.0, (max_rx + 120.0) / aspect_x) if result else 92.0
        placed = 0
        ring_idx = 0
        orphan_pos: dict[str, list[float]] = {}
        orphan_pinned: set[str] = set()

        while placed < len(orphan_ids):
            ry = base_ry + ring_idx * ring_step_y
            rx = ry * aspect_x
            # Perímetro aproximado da elipse (Ramanujan simplificado)
            perim = math.pi * (3.0 * (rx + ry) - math.sqrt(max(1.0, (3.0 * rx + ry) * (rx + 3.0 * ry))))
            capacity = max(6, int(perim // arc_spacing))
            count = min(capacity, len(orphan_ids) - placed)
            angle_offset = (ring_idx % 2) * (math.pi / max(1, count))
            for slot in range(count):
                nid = orphan_ids[placed + slot]
                if initial_positions is not None and nid in initial_positions:
                    ix, iy = initial_positions[nid]
                    if math.isfinite(ix) and math.isfinite(iy):
                        orphan_pos[nid] = [float(ix), float(iy)]
                        orphan_pinned.add(nid)
                        continue
                angle = (2.0 * math.pi * slot) / max(1, count) + angle_offset
                orphan_pos[nid] = [math.cos(angle) * rx, math.sin(angle) * ry]
            placed += count
            ring_idx += 1

        if 1 < len(orphan_ids) <= 220:
            _separate_label_boxes(
                orphan_pos,
                orphan_ids,
                pinned=orphan_pinned,
                min_dx=126.0,
                min_dy=48.0,
                passes=6,
            )

        for nid in orphan_ids:
            ox, oy = orphan_pos[nid]
            result[nid] = (round(ox, 2), round(oy, 2))

    return result


def _separate_label_boxes(
    pos: dict[str, list[float]],
    ids: Sequence[str],
    *,
    pinned: set[str],
    min_dx: float = 122.0,
    min_dy: float = 46.0,
    passes: int = 6,
) -> None:
    """Relaxamento leve para evitar sobreposição de rótulos horizontais entre nós vizinhos."""
    n = len(ids)
    for _ in range(passes):
        moved = False
        for i in range(n):
            a = ids[i]
            ax, ay = pos[a]
            a_pin = a in pinned
            for j in range(i + 1, n):
                b = ids[j]
                bx, by = pos[b]
                dx = bx - ax
                dy = by - ay
                adx = abs(dx)
                ady = abs(dy)
                if adx >= min_dx or ady >= min_dy:
                    continue
                b_pin = b in pinned
                if a_pin and b_pin:
                    continue
                # Empurra no eixo de menor penetração relativa
                pen_x = (min_dx - adx) / min_dx
                pen_y = (min_dy - ady) / min_dy
                if pen_x < pen_y:
                    push = (min_dx - adx) * 0.52
                    sx = 1.0 if dx >= 0.0 else -1.0
                    if not a_pin and not b_pin:
                        pos[a][0] -= sx * push * 0.5
                        pos[b][0] += sx * push * 0.5
                    elif a_pin:
                        pos[b][0] += sx * push
                    else:
                        pos[a][0] -= sx * push
                else:
                    push = (min_dy - ady) * 0.52
                    sy = 1.0 if dy >= 0.0 else -1.0
                    if not a_pin and not b_pin:
                        pos[a][1] -= sy * push * 0.5
                        pos[b][1] += sy * push * 0.5
                    elif a_pin:
                        pos[b][1] += sy * push
                    else:
                        pos[a][1] -= sy * push
                ax, ay = pos[a]
                moved = True
        if not moved:
            break


def step_layout(
    positions: Mapping[str, tuple[float, float]],
    node_ids: Sequence[str],
    edges: Sequence[tuple[str, str]],
    *,
    center_id: str | None = None,
    pinned_ids: Iterable[str] | None = None,
    temperature: float = 10.0,
    steps: int = 3,
    area_scale: float = 1.0,
) -> dict[str, tuple[float, float]]:
    """Executa poucos passos incrementais de relaxamento (ideal ao arrastar um nó com o mouse)."""
    unique_ids = sorted(dict.fromkeys(node_ids))
    if not unique_ids:
        return {}
    valid_set = set(unique_ids)
    clean_edges = [(a, b) for a, b in edges if a in valid_set and b in valid_set and a != b]
    pinned = set(pinned_ids or ())
    if center_id is not None and center_id in valid_set:
        pinned.add(center_id)

    rng = random.Random(_deterministic_seed(unique_ids))
    k = max(56.0, min(118.0, 76.0 * max(0.5, float(area_scale))))
    pos = _initial_positions(
        unique_ids,
        center_id=center_id,
        initial_positions=positions,
        radius=k,
        rng=rng,
    )
    # Preserva exatamente a posição do centro/pinados se já estavam em positions
    for pid in pinned:
        if pid in positions:
            pos[pid] = [float(positions[pid][0]), float(positions[pid][1])]

    _run_fr_steps(
        pos,
        unique_ids,
        clean_edges,
        pinned=pinned,
        k=k,
        iterations=max(1, int(steps)),
        initial_temp=max(2.0, float(temperature)),
    )
    return {nid: (round(pos[nid][0], 2), round(pos[nid][1], 2)) for nid in unique_ids}
