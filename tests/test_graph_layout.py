"""Testes unitários do solver determinístico de layout força-dirigida (Commit 2)."""

from __future__ import annotations

import math
import time
import unittest

from mdnotes.graph_layout import compute_layout, step_layout


class TestGraphLayout(unittest.TestCase):
    def test_empty_and_single_node(self) -> None:
        self.assertEqual(compute_layout([], []), {})
        self.assertEqual(compute_layout(["A.md"], []), {"A.md": (0.0, 0.0)})

    def test_determinism_and_local_center_pinned_at_origin(self) -> None:
        nodes = ["center.md", "n1.md", "n2.md", "n3.md", "n4.md"]
        edges = [
            ("center.md", "n1.md"),
            ("center.md", "n2.md"),
            ("center.md", "n3.md"),
            ("n3.md", "n4.md"),
        ]
        pos1 = compute_layout(nodes, edges, center_id="center.md")
        pos2 = compute_layout(list(reversed(nodes)), list(reversed(edges)), center_id="center.md")
        self.assertEqual(pos1, pos2)
        self.assertEqual(pos1["center.md"], (0.0, 0.0))

        for x, y in pos1.values():
            self.assertTrue(math.isfinite(x) and math.isfinite(y))

        # Nenhum par de nós deve ficar sobreposto exatamente no mesmo ponto
        coords = list(pos1.values())
        for i in range(len(coords)):
            for j in range(i + 1, len(coords)):
                self.assertGreater(
                    math.hypot(coords[i][0] - coords[j][0], coords[i][1] - coords[j][1]),
                    10.0,
                )

    def test_orphans_arranged_cleanly_around_connected_core(self) -> None:
        nodes = ["a", "b", "c", "orphan1", "orphan2", "orphan3"]
        edges = [("a", "b"), ("b", "c")]
        pos = compute_layout(nodes, edges)
        self.assertEqual(set(pos.keys()), set(nodes))
        for x, y in pos.values():
            self.assertTrue(math.isfinite(x) and math.isfinite(y))
            self.assertLess(math.hypot(x, y), 2000.0)

        # Órfãos ficam separados uns dos outros
        o_pts = [pos["orphan1"], pos["orphan2"], pos["orphan3"]]
        for i in range(len(o_pts)):
            for j in range(i + 1, len(o_pts)):
                self.assertGreater(
                    math.hypot(o_pts[i][0] - o_pts[j][0], o_pts[i][1] - o_pts[j][1]),
                    20.0,
                )

    def test_warm_start_and_pinning_keep_pinned_node_fixed(self) -> None:
        nodes = ["a", "b", "c"]
        edges = [("a", "b"), ("b", "c")]
        base = compute_layout(nodes, edges)
        moved = dict(base)
        moved["a"] = (240.0, -120.0)

        relaxed = step_layout(moved, nodes, edges, pinned_ids={"a"}, steps=5)
        self.assertEqual(relaxed["a"], (240.0, -120.0))
        self.assertNotEqual(relaxed["b"], base["b"])

    def test_200_nodes_performance_sanity(self) -> None:
        nodes = [f"note_{i:03d}.md" for i in range(200)]
        edges = [(nodes[i], nodes[(i + 1) % 160]) for i in range(160)]
        edges += [(nodes[i], nodes[(i * 7) % 160]) for i in range(0, 160, 4)]

        t0 = time.monotonic()
        pos = compute_layout(nodes, edges)
        elapsed = time.monotonic() - t0

        self.assertEqual(len(pos), 200)
        for x, y in pos.values():
            self.assertTrue(math.isfinite(x) and math.isfinite(y))
        self.assertLess(elapsed, 3.0, f"Layout de 200 nós levou {elapsed:.2f}s (limite 3.0s)")

    def test_forty_orphans_wide_spread_and_no_severe_label_overlap(self) -> None:
        nodes = [f"orphan_{i:02d}.md" for i in range(40)]
        pos = compute_layout(nodes, [])
        self.assertEqual(len(pos), 40)

        xs = [x for x, _ in pos.values()]
        ys = [y for _, y in pos.values()]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        # Deve aproveitar a largura horizontal (formato paisagem) e ter folga ampla
        self.assertGreater(span_x, 520.0)
        self.assertGreater(span_x, span_y * 1.15)

        # Nenhum par de órfãos deve ter sobreposição severa de rótulo (caixa < 95x34)
        coords = list(pos.values())
        severe_overlaps = 0
        for i in range(len(coords)):
            x1, y1 = coords[i]
            for j in range(i + 1, len(coords)):
                x2, y2 = coords[j]
                if abs(x2 - x1) < 95.0 and abs(y2 - y1) < 34.0:
                    severe_overlaps += 1
        self.assertEqual(severe_overlaps, 0, f"Detectadas {severe_overlaps} sobreposições severas de rótulo")


if __name__ == "__main__":
    unittest.main()
