"""Testes unitários do modelo, geometria e persistência da Fita de Oclusão (Commit 1)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from mdnotes import storage
from mdnotes.drawing.canvas import DrawingCanvas
from mdnotes.drawing.tape import (
    DEFAULT_TAPE_COLOR,
    DEFAULT_TAPE_WIDTH,
    TAPE_STYLE_SOLID,
    TAPE_STYLE_STRIPED,
    OcclusionTape,
    deserialize_tape,
    lock_tape_endpoint,
    new_tape_id,
    serialize_tape,
    tape_bounding_box,
    tape_contains_point,
    tape_intersects_circle,
    tape_serrated_polygon,
)
from mdnotes.drawing_model import (
    FORMAT_NAME,
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    DrawingFormatError,
    DrawingPage,
    dumps_document,
    loads_document,
)


class TestTapeModelAndGeometry(unittest.TestCase):
    def test_serialization_roundtrip_and_compact_json(self) -> None:
        t1 = OcclusionTape(
            id=new_tape_id(),
            p0=(40.0, 120.0),
            p1=(280.0, 120.0),
            width=22.0,
            color="#93b7d6",
            revealed=False,
        )
        t2 = OcclusionTape(
            id=new_tape_id(),
            p0=(300.0, 80.0),
            p1=(120.0, 200.0),
            width=34.0,
            color="#e0b878",
            revealed=True,
            style=TAPE_STYLE_SOLID,
        )
        page1 = DrawingPage(page_id="p1", type=PAGE_TYPE_BLANK, tapes=[t1])
        page2 = DrawingPage(page_id="p2", type=PAGE_TYPE_BLANK, tapes=[t2])
        page3 = DrawingPage(page_id="p3", type=PAGE_TYPE_BLANK, tapes=[])

        raw = dumps_document(pages=[page1, page2, page3])
        parsed = json.loads(raw)
        # Página sem fitas omite o campo "tapes" para manter JSON enxuto
        self.assertIn("tapes", parsed["pages"][0])
        self.assertIn("tapes", parsed["pages"][1])
        self.assertNotIn("tapes", parsed["pages"][2])
        # Estilo padrão omitido; estilo customizado preservado
        self.assertNotIn("style", parsed["pages"][0]["tapes"][0])
        self.assertEqual(parsed["pages"][1]["tapes"][0]["style"], TAPE_STYLE_SOLID)

        doc = loads_document(raw)
        self.assertEqual(len(doc.pages), 3)
        self.assertEqual(len(doc.tapes), 2)
        self.assertEqual(doc.pages[0].tapes[0], t1)
        self.assertEqual(doc.pages[1].tapes[0], t2)
        self.assertEqual(doc.pages[2].tapes, [])

        # Helpers funcionais
        self.assertEqual(deserialize_tape(serialize_tape(t1)), t1)

    def test_legacy_v1_and_v2_without_tapes_load_with_empty_list(self) -> None:
        legacy_v1 = json.dumps(
            {
                "formato": FORMAT_NAME,
                "versao": 1,
                "fundo": "ruled",
                "tracos": [],
            }
        )
        doc_v1 = loads_document(legacy_v1)
        self.assertEqual(len(doc_v1.pages), 1)
        self.assertEqual(doc_v1.pages[0].tapes, [])
        self.assertEqual(doc_v1.tapes, [])

        legacy_v2 = json.dumps(
            {
                "formato": FORMAT_NAME,
                "versao": 2,
                "fundo": "blank",
                "pages": [
                    {
                        "page_id": "legacy-p1",
                        "type": "blank",
                        "width": 794,
                        "height": 1123,
                        "strokes": [],
                    }
                ],
            }
        )
        doc_v2 = loads_document(legacy_v2)
        self.assertEqual(doc_v2.pages[0].tapes, [])
        self.assertEqual(doc_v2.tapes, [])

    def test_invalid_tape_data_raises_format_error(self) -> None:
        with self.assertRaises(DrawingFormatError):
            OcclusionTape.from_dict({"id": "bad", "p0": [float("nan"), 0], "p1": [10, 10]})
        # Valores fora de faixa são normalizados com segurança
        clamped = OcclusionTape.from_dict(
            {"id": "t_norm", "p0": [0, 0], "p1": [100, 0], "width": 999, "color": "not-a-hex"}
        )
        self.assertEqual(clamped.color, DEFAULT_TAPE_COLOR)
        self.assertLessEqual(clamped.width, 120.0)
        self.assertEqual(clamped.style, TAPE_STYLE_STRIPED)

    def test_shift_lock_horizontal_vertical_and_inverted_drags(self) -> None:
        # Quase horizontal -> trava 0° (mesmo Y)
        self.assertEqual(lock_tape_endpoint((100.0, 50.0), (260.0, 68.0)), (260.0, 50.0))
        # Arraste invertido horizontal (p1.x < p0.x)
        self.assertEqual(lock_tape_endpoint((260.0, 50.0), (100.0, 40.0)), (100.0, 50.0))
        # Quase vertical -> trava 90° (mesmo X)
        self.assertEqual(lock_tape_endpoint((100.0, 50.0), (112.0, 220.0)), (100.0, 220.0))
        # Arraste invertido vertical (p1.y < p0.y)
        self.assertEqual(lock_tape_endpoint((100.0, 220.0), (92.0, 50.0)), (100.0, 50.0))

    def test_serrated_polygon_bbox_and_oriented_hit_testing(self) -> None:
        # Fita inclinada e com arraste invertido
        tape = OcclusionTape(
            id="t_diag",
            p0=(220.0, 180.0),
            p1=(100.0, 100.0),
            width=24.0,
        )
        poly = tape_serrated_polygon(tape.p0, tape.p1, tape.width)
        self.assertGreaterEqual(len(poly), 14)

        min_x, min_y, max_x, max_y = tape_bounding_box(tape.p0, tape.p1, tape.width)
        self.assertLess(min_x, 100.0)
        self.assertGreater(max_x, 220.0)
        self.assertLess(min_y, 100.0)
        self.assertGreater(max_y, 180.0)

        # Centro exato da fita -> hit True
        self.assertTrue(tape_contains_point(tape, (160.0, 140.0)))
        # Ponto distante da diagonal (mas dentro do bbox AABB!) -> hit False
        self.assertFalse(tape_contains_point(tape, (220.0, 100.0), tolerance=2.0))
        # Interseção circular (borracha)
        self.assertTrue(tape_intersects_circle(tape, (160.0, 140.0), 8.0))
        self.assertFalse(tape_intersects_circle(tape, (220.0, 100.0), 8.0))

    def test_large_preset_progression_hit_testing_and_saved_width_preservation(self) -> None:
        from mdnotes.drawing.tape import TAPE_WIDTH_PRESETS

        small = TAPE_WIDTH_PRESETS["small"]
        medium = TAPE_WIDTH_PRESETS["medium"]
        large = TAPE_WIDTH_PRESETS["large"]

        self.assertLess(small, medium)
        self.assertGreaterEqual(large, 52.0)
        self.assertGreaterEqual(large, medium * 2.0)

        # Hit-testing e polígono serrilhado na largura Grande cobrem folgadamente ±26px do eixo
        wide_tape = OcclusionTape(
            id="t_wide",
            p0=(80.0, 200.0),
            p1=(320.0, 200.0),
            width=large,
        )
        poly = tape_serrated_polygon(wide_tape.p0, wide_tape.p1, wide_tape.width)
        self.assertGreaterEqual(len(poly), 20)
        min_x, min_y, max_x, max_y = tape_bounding_box(wide_tape.p0, wide_tape.p1, wide_tape.width)
        self.assertAlmostEqual(max_y - min_y, large, delta=1.0)
        self.assertTrue(tape_contains_point(wide_tape, (200.0, 200.0 - large * 0.45), tolerance=0.5))
        self.assertTrue(tape_contains_point(wide_tape, (200.0, 200.0 + large * 0.45), tolerance=0.5))
        self.assertFalse(tape_contains_point(wide_tape, (200.0, 200.0 + large * 0.65), tolerance=1.0))

        # Fitas já salvas em .taedraw com larguras antigas mantêm exatamente a largura gravada
        legacy_saved = dumps_document(
            pages=[
                DrawingPage(
                    page_id="p1",
                    type=PAGE_TYPE_BLANK,
                    tapes=[OcclusionTape(id="t_old", p0=(10.0, 20.0), p1=(120.0, 20.0), width=34.0)],
                )
            ]
        )
        reloaded = loads_document(legacy_saved)
        self.assertEqual(reloaded.pages[0].tapes[0].width, 34.0)


class TestTapePersistenceAcrossPagesAndSidecar(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_page_insert_and_remove_preserve_tapes_indices(self) -> None:
        canvas = DrawingCanvas(use_opengl=False)
        try:
            from mdnotes.drawing_model import Drawing

            t_p1 = OcclusionTape(id="t1", p0=(20.0, 40.0), p1=(180.0, 40.0), width=DEFAULT_TAPE_WIDTH)
            t_p2 = OcclusionTape(id="t2", p0=(30.0, 90.0), p1=(210.0, 90.0), width=30.0, revealed=True)
            p1 = DrawingPage(page_id="p1", type=PAGE_TYPE_BLANK, tapes=[t_p1])
            p2 = DrawingPage(page_id="p2", type=PAGE_TYPE_BLANK, tapes=[t_p2])
            canvas.load_document(Drawing(pages=[p1, p2]))

            # Insere nova página no meio (índice 1)
            mid = DrawingPage(page_id="p_mid", type=PAGE_TYPE_BLANK, tapes=[])
            canvas.insert_page(1, mid)
            exported = canvas.export_pages()
            self.assertEqual([p.page_id for p in exported], ["p1", "p_mid", "p2"])
            self.assertEqual(exported[0].tapes, [t_p1])
            self.assertEqual(exported[1].tapes, [])
            self.assertEqual(exported[2].tapes, [t_p2])

            # Remove p1 e verifica que snapshot retornado e p2 preservam suas fitas
            removed = canvas.remove_page("p1")
            self.assertIsNotNone(removed)
            idx, snap = removed
            self.assertEqual(idx, 0)
            self.assertEqual(snap.tapes, [t_p1])

            after = canvas.export_pages()
            self.assertEqual([p.page_id for p in after], ["p_mid", "p2"])
            self.assertEqual(after[1].tapes, [t_p2])
        finally:
            canvas.close()
            canvas.deleteLater()

    def test_pdf_sidecar_rename_and_move_preserve_tapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pdf_path = (root / "estudo.pdf").resolve()
            pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")
            sidecar = storage.pdf_annotation_path(pdf_path)

            tape = OcclusionTape(id="t_pdf", p0=(50.0, 100.0), p1=(260.0, 100.0), color="#9dc2a8")
            page = DrawingPage(
                page_id="pdf-0",
                type=PAGE_TYPE_PDF,
                pdf_path=pdf_path.name,
                pdf_page_index=0,
                tapes=[tape],
            )
            storage.write_note(sidecar, dumps_document(pages=[page], base_dir=root))

            # Renomeia o PDF e confere que o sidecar renomeado manteve a fita e atualizou pdf_path
            renamed_pdf = storage.rename_note(pdf_path, "estudo_renomeado").resolve()
            renamed_sidecar = storage.pdf_annotation_path(renamed_pdf).resolve()
            self.assertTrue(renamed_sidecar.is_file())
            doc_renamed = loads_document(storage.read_note(renamed_sidecar))
            self.assertEqual(doc_renamed.pages[0].pdf_path, "estudo_renomeado.pdf")
            self.assertEqual(doc_renamed.pages[0].tapes, [tape])

            # Move o PDF para subpasta e confere que o sidecar movido preservou a fita
            sub = (root / "sub").resolve()
            sub.mkdir()
            moved_pdf = storage.move_item(renamed_pdf, sub).resolve()
            moved_sidecar = storage.pdf_annotation_path(moved_pdf).resolve()
            self.assertTrue(moved_sidecar.is_file())
            self.assertEqual(moved_sidecar.parent.resolve(), sub)
            doc_moved = loads_document(storage.read_note(moved_sidecar))
            self.assertEqual(doc_moved.pages[0].tapes, [tape])


if __name__ == "__main__":
    unittest.main()
