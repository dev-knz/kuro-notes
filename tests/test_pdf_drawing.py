"""Testes de cadernos multipágina (.taedraw), renderização PDF com PyMuPDF, sidebar e exportação anotada."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
from PySide6.QtCore import QPointF, QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from mdnotes import storage, theme
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import (
    DEFAULT_BLANK_PAGE_HEIGHT,
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    PAGE_WIDTH,
    DrawingImage,
    DrawingPage,
    PenSettings,
    Stroke,
    dumps_document,
    loads_document,
    resolve_color,
)
from mdnotes.pdf_engine import PdfDocumentCache, export_annotated_pdf
from mdnotes.sidebar import PATH_ROLE, Sidebar


def _make_sample_pdf(path: Path, page_texts: list[str]) -> Path:
    doc = fitz.open()
    for text in page_texts:
        page = doc.new_page(width=595.0, height=842.0)
        page.insert_text((72, 100), text, fontsize=18)
    doc.save(str(path))
    doc.close()
    return path


class MultiPageModelAndStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_legacy_v1_migration_and_multipage_roundtrip(self) -> None:
        # Formato v1 legado (página única com "tracos" e "imagens") migra automaticamente
        legacy_json = json.dumps(
            {
                "formato": "taedraw",
                "versao": 1,
                "fundo": "lines",
                "tracos": [
                    {
                        "id": "s1",
                        "cor": "ink",
                        "espessura_base": 3.4,
                        "is_highlighter": False,
                        "pontos": [[40.0, 1800.0, 0.7], [120.0, 1850.0, 0.8]],
                    }
                ],
                "imagens": [
                    {"id": "i1", "src": "assets/foto.png", "x": 10.0, "y": 20.0, "largura": 200.0, "altura": 100.0}
                ],
            }
        )
        migrated = loads_document(legacy_json)
        self.assertEqual(migrated.background, "lines")
        self.assertEqual(len(migrated.pages), 1)
        self.assertEqual(migrated.pages[0].type, PAGE_TYPE_BLANK)
        self.assertGreater(migrated.pages[0].height, DEFAULT_BLANK_PAGE_HEIGHT)
        self.assertEqual(len(migrated.pages[0].strokes), 1)
        self.assertEqual(len(migrated.pages[0].images), 1)
        self.assertEqual(len(migrated.strokes), 1)

        # Roundtrip multipágina (PDF + folha em branco + PDF) preservando coordenadas locais
        pages = [
            DrawingPage(
                page_id="p1",
                type=PAGE_TYPE_PDF,
                pdf_path="apostila.pdf",
                pdf_page_index=0,
                width=PAGE_WIDTH,
                height=1414.0,
                strokes=[Stroke("st1", "blue", 3.0, False, [(50.0, 60.0, 0.8), (150.0, 90.0, 0.9)])],
            ),
            DrawingPage(
                page_id="p2",
                type=PAGE_TYPE_BLANK,
                width=PAGE_WIDTH,
                height=DEFAULT_BLANK_PAGE_HEIGHT,
                background="lines",
                strokes=[Stroke("st2", "ink", 2.0, False, [(10.0, 20.0, 0.6), (80.0, 20.0, 0.6)])],
            ),
            DrawingPage(
                page_id="p3",
                type=PAGE_TYPE_PDF,
                pdf_path="apostila.pdf",
                pdf_page_index=1,
                width=PAGE_WIDTH,
                height=1414.0,
            ),
        ]
        raw = dumps_document(background="dots", pages=pages)
        parsed = loads_document(raw)
        self.assertEqual([p.page_id for p in parsed.pages], ["p1", "p2", "p3"])
        self.assertEqual([p.type for p in parsed.pages], [PAGE_TYPE_PDF, PAGE_TYPE_BLANK, PAGE_TYPE_PDF])
        self.assertEqual(parsed.pages[0].pdf_path, "apostila.pdf")
        self.assertEqual(parsed.pages[2].pdf_page_index, 1)
        self.assertEqual(len(parsed.pages[0].strokes), 1)
        self.assertEqual(len(parsed.pages[1].strokes), 1)
        self.assertEqual(len(parsed.strokes), 2)

    def test_pdf_storage_lifecycle_sidecar_rename_move_delete_and_orphans(self) -> None:
        pdf = _make_sample_pdf(self.root / "Edital.pdf", ["Pagina 1", "Pagina 2"])
        listed = storage.list_notes(self.root)
        self.assertIn(pdf, listed)

        # Cria caderno oculto vinculado ao PDF e garante que ele não polui a listagem
        companion = storage.ensure_pdf_notebook(pdf)
        self.assertTrue(companion.name.startswith("."))
        self.assertTrue(companion.is_file())
        self.assertNotIn(companion, storage.list_notes(self.root))
        self.assertEqual(storage.ensure_pdf_notebook(pdf), companion)

        # Cola uma imagem referenciada pelo caderno oculto e verifica proteção contra clean_orphan_assets
        rel_img = storage.save_image_bytes(self.root, b"PNGDATA", ext="png")
        orphan_img = storage.save_image_bytes(self.root, b"ORPHAN", ext="png")
        doc = loads_document(storage.read_note(companion))
        doc.pages[0].images.append(DrawingImage("im1", rel_img, 10.0, 10.0, 120.0, 80.0))
        storage.write_note(companion, dumps_document(background=doc.background, pages=doc.pages))

        removed_orphans = storage.clean_orphan_assets(self.root)
        self.assertEqual([p.name for p in removed_orphans], [Path(orphan_img).name])
        self.assertTrue((self.root / rel_img).is_file())

        # Renomear o PDF renomeia o caderno oculto e atualiza pdf_path interno
        renamed = storage.rename_note(pdf, "Edital 2026")
        self.assertEqual(renamed.name, "Edital 2026.pdf")
        new_companion = storage.pdf_annotation_path(renamed)
        self.assertFalse(companion.exists())
        self.assertTrue(new_companion.is_file())
        reloaded = loads_document(storage.read_note(new_companion))
        self.assertEqual(reloaded.pages[0].pdf_path, "Edital 2026.pdf")

        # Mover o PDF para uma subpasta move o caderno oculto e migra a imagem em assets/
        sub = storage.create_subfolder(self.root, "Concurso")
        moved = storage.move_item(renamed, sub)
        moved_companion = storage.pdf_annotation_path(moved)
        self.assertTrue(moved.is_file())
        self.assertTrue(moved_companion.is_file())
        self.assertFalse(new_companion.exists())
        self.assertTrue((sub / rel_img).is_file())
        self.assertFalse((self.root / rel_img).exists())

        # Excluir o PDF remove também o caderno oculto vinculado
        storage.delete_note(moved)
        self.assertFalse(moved.exists())
        self.assertFalse(moved_companion.exists())

    def test_export_pdf_keeps_open_strokes_open(self) -> None:
        # Traço aberto em "L" (caneta), traço aberto em "C" com pressão variável e marca-texto aberto em "L"
        l_pen = Stroke(
            "pen_l",
            "ink",
            4.0,
            False,
            [(100.0, 100.0, 0.7), (100.0, 300.0, 0.7), (300.0, 300.0, 0.7)],
        )
        c_pen_var = Stroke(
            "pen_c",
            "blue",
            4.0,
            False,
            [
                (500.0, 100.0, 0.2),
                (400.0, 140.0, 0.2),
                (400.0, 260.0, 0.9),
                (500.0, 300.0, 0.9),
            ],
        )
        l_hl = Stroke(
            "hl_l",
            "yellow",
            16.0,
            True,
            [(100.0, 500.0, 1.0), (100.0, 700.0, 1.0), (300.0, 700.0, 1.0)],
        )
        page = DrawingPage(
            page_id="p_open",
            type=PAGE_TYPE_BLANK,
            width=PAGE_WIDTH,
            height=DEFAULT_BLANK_PAGE_HEIGHT,
            background="blank",
            strokes=[l_pen, c_pen_var, l_hl],
        )

        out_pdf = self.root / "open_strokes.pdf"
        export_annotated_pdf([page], out_pdf, default_background="blank")

        doc = fitz.open(str(out_pdf))
        try:
            pdf_page = doc[0]
            raw_stream = pdf_page.read_contents().decode("latin1")
            # Nenhum operador PDF `h` (closepath) deve ser emitido para traços abertos
            self.assertNotIn("\nh\n", raw_stream)

            drawings = pdf_page.get_drawings()
            # 1 polyline do marca-texto + 1 polyline do L + runs do C com pressão variável
            self.assertGreaterEqual(len(drawings), 3)

            # Ordem no export: marca-texto primeiro, depois caneta
            hl_drawing = drawings[0]
            self.assertEqual(len(hl_drawing["items"]), 2)
            self.assertFalse(hl_drawing["closePath"])
            self.assertNotEqual(hl_drawing["items"][-1][2], hl_drawing["items"][0][1])

            l_drawing = drawings[1]
            self.assertEqual(len(l_drawing["items"]), 2)
            self.assertFalse(l_drawing["closePath"])
            self.assertEqual(l_drawing["lineCap"], (1, 1, 1))
            self.assertEqual(l_drawing["lineJoin"], 1.0)
            self.assertNotEqual(l_drawing["items"][-1][2], l_drawing["items"][0][1])

            # Todos os runs do traço em C juntos devem ter exatamente 3 segmentos (4 pontos - 1), sem fechamento
            c_drawings = drawings[2:]
            c_segments = sum(len(d["items"]) for d in c_drawings)
            self.assertEqual(c_segments, 3)
            for d in c_drawings:
                self.assertFalse(d["closePath"])
                self.assertEqual(d["lineCap"], (1, 1, 1))
                self.assertEqual(d["lineJoin"], 1.0)
                self.assertNotEqual(d["items"][-1][2], d["items"][0][1])
        finally:
            doc.close()


class PdfCanvasViewAndExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.view = DrawingView(use_opengl=False, autosave_ms=20, settings=self.settings)
        self.view.resize(960, 720)
        self.view.apply_theme(theme.palette(theme.LIGHT))
        self.view.show()
        self._app.processEvents()

    def tearDown(self) -> None:
        import gc

        self.view.close()
        self.view.deleteLater()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def test_pdf_lazy_cache_and_dark_mode_readability_with_inversion(self) -> None:
        pdf = _make_sample_pdf(self.root / "Apostila.pdf", ["Cap 1", "Cap 2", "Cap 3", "Cap 4", "Cap 5"])

        # Cache LRU respeita o limite máximo de pixmaps e gera renderização de alta nitidez (2.0x)
        cache = PdfDocumentCache(max_pixmaps=4)
        try:
            pm0 = cache.render_page(pdf, 0, scale=2.0, invert_colors=False)
            self.assertFalse(pm0.isNull())
            self.assertGreaterEqual(pm0.width(), 1100)  # 595 * 2.0 = 1190 px
            for idx in range(1, 5):
                self.assertFalse(cache.render_page(pdf, idx, scale=2.0).isNull())
            self.assertEqual(len(cache._pixmaps), 4)
        finally:
            cache.close_all()

        # Abre o PDF no DrawingView e desenha um traço "ink" na página PDF + insere folha em branco
        notebook = storage.ensure_pdf_notebook(pdf)
        self.view.load_file(notebook)
        self.assertEqual(self.view.canvas.page_count, 5)
        self.assertTrue(self.view.invert_pdf_btn.isVisible())
        self.assertEqual(self.view.page_label.text(), "1 / 5")
        self.assertIn("Page 1 of 5", self.view.page_label.toolTip())

        c = self.view.canvas
        c.set_pen_settings(PenSettings(espessura=3.4, suavizacao=0))
        c.begin_stroke(QPointF(120.0, 140.0), 0.7)
        c.extend_stroke(QPointF(240.0, 160.0), 0.7)
        pdf_stroke = c.end_stroke()
        self.assertIsNotNone(pdf_stroke)

        # Insere folha em branco seguindo o tema após a página 1 e desenha nela também
        self.view.set_paper_color(None, persist=False)
        blank_page = self.view.insert_blank_page_after_current()
        c.add_stroke(
            Stroke("blank_st", "ink", 3.4, False, [(80.0, 90.0, 0.7), (180.0, 90.0, 0.7)]),
            page_id=blank_page.page_id,
        )

        # No tema escuro SEM inversão: folha PDF continua clara (tinta escura) e folha em branco fica escura (tinta clara)
        self.view.apply_theme(theme.palette(theme.DARK))
        pdf_item = c._items[pdf_stroke.id]
        blank_item = c._items["blank_st"]
        self.assertEqual(pdf_item._qcolor.name(), QColor(resolve_color("ink", dark=False)).name())
        self.assertEqual(blank_item._qcolor.name(), QColor(resolve_color("ink", dark=True)).name())
        self.assertFalse(c.grab().isNull())

        # Ativando "Inverter cores do PDF": folha PDF fica escura e a tinta "ink" nela inverte para clara
        self.view.invert_pdf_btn.click()
        self.assertTrue(c.invert_pdf_colors)
        self.assertEqual(pdf_item._qcolor.name(), QColor(resolve_color("ink", dark=True)).name())
        self.assertFalse(c.grab().isNull())

    def test_insert_blank_page_preserves_local_coordinates_undo_redo_and_export_pdf(self) -> None:
        pdf = _make_sample_pdf(self.root / "ListaExercicios.pdf", ["Exercicio 1", "Exercicio 2"])
        notebook = storage.ensure_pdf_notebook(pdf)
        self.view.load_file(notebook)
        c = self.view.canvas
        self.assertEqual(c.page_count, 2)

        # Desenha um traço na página 1 e outro na página 2 (usando coordenadas de cena da página 2)
        c.set_pen_settings(PenSettings(espessura=3.4, suavizacao=0))
        c.begin_stroke(QPointF(100.0, 200.0), 0.7)
        c.extend_stroke(QPointF(260.0, 220.0), 0.8)
        c.end_stroke()

        # Também marca-texto na página 1 e imagem colada na página 1
        c.set_pen(16.0, True)
        c.begin_stroke(QPointF(90.0, 100.0), 1.0)
        c.extend_stroke(QPointF(300.0, 100.0), 1.0)
        c.end_stroke()
        c.set_pen(3.4, False)

        qimg = QImage(160, 90, QImage.Format.Format_ARGB32)
        qimg.fill(QColor("#3f6f9f"))
        pasted_img = self.view.insert_qimage(qimg, center=QPointF(500.0, 420.0))
        self.assertIsNotNone(pasted_img)

        p2_item = c._pages[1]
        p2_top_before = p2_item.pos().y()
        self.assertGreater(p2_top_before, 1000.0)
        c.begin_stroke(QPointF(150.0, p2_top_before + 180.0), 0.7)
        c.extend_stroke(QPointF(320.0, p2_top_before + 210.0), 0.7)
        st_p2 = c.end_stroke()
        self.assertIsNotNone(st_p2)
        self.assertAlmostEqual(st_p2.points[0][1], 180.0, delta=1.0)  # coordenada LOCAL na página 2!

        # Insere uma folha pautada em branco logo após a página 1 (índice 1)
        self.view.canvas.scroll_to_page(0)
        self.view.canvas.set_background("lines")
        self.view.add_page_btn.click()
        self.assertEqual(c.page_count, 3)
        self.assertEqual(c._pages[1].page.type, PAGE_TYPE_BLANK)
        self.assertEqual(self.view.page_label.text(), "2 / 3")
        self.assertIn("Page 2 of 3", self.view.page_label.toolTip())

        # Página 2 original foi deslocada para o índice 2, mantendo as coordenadas locais exatas do seu traço
        self.assertIs(c._pages[2], p2_item)
        self.assertGreater(p2_item.pos().y(), p2_top_before + 1000.0)
        self.assertAlmostEqual(c._items[st_p2.id].stroke.points[0][1], 180.0, delta=1.0)

        # Desenha um rascunho na página em branco recém-inserida
        blank_top = c._pages[1].pos().y()
        c.begin_stroke(QPointF(120.0, blank_top + 150.0), 0.75)
        c.extend_stroke(QPointF(380.0, blank_top + 260.0), 0.75)
        st_blank = c.end_stroke()
        self.assertIsNotNone(st_blank)
        self.assertAlmostEqual(st_blank.points[0][1], 150.0, delta=1.0)

        # Salva e recarrega o .taedraw multipágina verificando preservação completa
        self.assertTrue(self.view.flush())
        v2 = DrawingView(use_opengl=False, settings=self.settings)
        try:
            v2.load_file(notebook)
            self.assertEqual(v2.canvas.page_count, 3)
            exported_pages = v2.canvas.export_pages()
            self.assertEqual([p.type for p in exported_pages], [PAGE_TYPE_PDF, PAGE_TYPE_BLANK, PAGE_TYPE_PDF])
            self.assertEqual(len(exported_pages[0].strokes), 2)
            self.assertEqual(len(exported_pages[0].images), 1)
            self.assertEqual(len(exported_pages[1].strokes), 1)
            self.assertEqual(len(exported_pages[2].strokes), 1)
        finally:
            v2.close()
            v2.deleteLater()
            self._app.processEvents()

        # Exporta o caderno consolidado como um novo PDF anotado e valida via PyMuPDF
        out_pdf = self.root / "ListaExercicios-anotado.pdf"
        self.assertTrue(self.view.export_to_pdf(out_pdf))
        self.assertTrue(out_pdf.is_file())

        exported_doc = fitz.open(str(out_pdf))
        try:
            self.assertEqual(len(exported_doc), 3)
            self.assertIn("Exercicio 1", exported_doc[0].get_text())
            self.assertGreater(len(exported_doc[0].get_drawings()), 0)
            self.assertGreaterEqual(len(exported_doc[0].get_images()), 1)

            # Página 2 (em branco pautada inserida) tem linhas da pauta + traço desenhado
            self.assertGreater(len(exported_doc[1].get_drawings()), 0)

            self.assertIn("Exercicio 2", exported_doc[2].get_text())
            self.assertGreater(len(exported_doc[2].get_drawings()), 0)
        finally:
            exported_doc.close()

        # Ctrl+Z desfaz o traço da página em branco e depois a própria inserção da página
        self.view.undo()  # desfaz st_blank
        self.view.undo()  # desfaz insert_blank_page
        self.assertEqual(c.page_count, 2)
        self.view.redo()
        self.assertEqual(c.page_count, 3)

    def test_sidebar_displays_pdf_with_icon_and_hides_companion_taedraw(self) -> None:
        pdf = _make_sample_pdf(self.root / "Edital.pdf", ["Capa"])
        companion = storage.ensure_pdf_notebook(pdf)
        self.assertTrue(companion.is_file())

        sidebar = Sidebar()
        try:
            sidebar.apply_theme(theme.palette(theme.LIGHT), False)
            sidebar.set_folder(self.root)
            sidebar.set_notes(storage.list_notes(self.root), None)
            self.assertEqual(sidebar.tree.topLevelItemCount(), 1)
            item = sidebar.tree.topLevelItem(0)
            self.assertEqual(Path(item.data(0, PATH_ROLE)), pdf)
            self.assertEqual(item.text(0), "Edital")
            self.assertFalse(item.icon(0).isNull())
        finally:
            sidebar.close()
            sidebar.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
