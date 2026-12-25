"""Testes de navegação em PDFs e cadernos (.taedraw): salto direto, miniaturas, sumário e busca."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from mdnotes import theme
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import (
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    DrawingPage,
    Stroke,
    dumps_document,
)
from mdnotes.pdf_engine import PdfDocumentCache, create_pdf_notebook_pages
from mdnotes.pdf_nav import (
    PageNavInfo,
    PdfNavDrawer,
    extract_notebook_toc,
    search_notebook_pdf,
)
from mdnotes.window import MainWindow


def _make_sample_pdf_with_toc(
    path: Path,
    page_texts: list[str],
    toc: list[list] | None = None,
) -> Path:
    doc = fitz.open()
    for text in page_texts:
        page = doc.new_page(width=595.0, height=842.0)
        y = 100
        for line in text.splitlines():
            page.insert_text((72, y), line, fontsize=16)
            y += 28
    if toc:
        doc.set_toc(toc)
    doc.save(str(path))
    doc.close()
    return path


def _pages_to_nav_infos(pages: list[DrawingPage]) -> list[PageNavInfo]:
    return [
        PageNavInfo(
            index=i,
            page_id=p.page_id,
            is_pdf=(p.type == PAGE_TYPE_PDF),
            pdf_path=p.pdf_path,
            pdf_page_index=p.pdf_page_index,
            width=p.width,
            height=p.height,
            background=p.background or "blank",
            background_color=p.background_color,
            has_annotations=bool(p.strokes or p.images),
        )
        for i, p in enumerate(pages)
    ]


class PdfNavEngineTests(unittest.TestCase):
    """Testa extração de sumário, busca de texto e cache de miniaturas."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # Registrado primeiro: roda por último (LIFO), depois de cache.close_all
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.pdf_path = _make_sample_pdf_with_toc(
            self.root / "lei.pdf",
            [
                "Artigo 1 - Principios Gerais\nDireito administrativo basico.",
                "Artigo 2 - Atos Administrativos\nConceito de ato administrativo.",
                "Artigo 3 - Poderes\nPoder de policia e poder disciplinar.",
                "Artigo 4 - Licenciamento\nAto administrativo vinculado.",
            ],
            toc=[
                [1, "Capítulo 1 - Princípios", 1],
                [2, "Seção 1.1 - Atos", 2],
                [1, "Capítulo 2 - Licenciamento", 4],
            ],
        )

    def test_get_toc_and_mapping_with_inserted_blank_page(self) -> None:
        cache = PdfDocumentCache()
        self.addCleanup(cache.close_all)
        raw_toc = cache.get_toc(self.pdf_path)
        self.assertEqual(len(raw_toc), 3)
        self.assertEqual(raw_toc[0], (1, "Capítulo 1 - Princípios", 0))
        self.assertEqual(raw_toc[1], (2, "Seção 1.1 - Atos", 1))
        self.assertEqual(raw_toc[2], (1, "Capítulo 2 - Licenciamento", 3))

        # Simula uma folha em branco inserida antes das páginas do PDF
        pdf_pages = create_pdf_notebook_pages(self.pdf_path, "lei.pdf")
        pages = [DrawingPage(page_id="blank-0", type=PAGE_TYPE_BLANK)] + pdf_pages
        infos = _pages_to_nav_infos(pages)

        entries = extract_notebook_toc(infos, cache, self.root)
        self.assertEqual(len(entries), 3)
        # Cada capítulo deve apontar para o índice real no caderno (+1 por causa da página em branco)
        self.assertEqual([e.page_index for e in entries], [1, 2, 4])
        self.assertEqual([e.level for e in entries], [1, 2, 1])

    def test_search_page_and_search_notebook_pdf(self) -> None:
        cache = PdfDocumentCache()
        self.addCleanup(cache.close_all)
        rects = cache.search_page(self.pdf_path, 1, "administrativo")
        self.assertGreaterEqual(len(rects), 1)
        for nx0, ny0, nx1, ny1 in rects:
            self.assertGreaterEqual(nx0, 0.0)
            self.assertLessEqual(nx1, 1.0)
            self.assertGreater(nx1, nx0)
            self.assertGreater(ny1, ny0)

        pdf_pages = create_pdf_notebook_pages(self.pdf_path, "lei.pdf")
        infos = _pages_to_nav_infos(pdf_pages)
        matches = search_notebook_pdf(infos, cache, self.root, "administrativo")
        # Ocorrências nas páginas 0, 1 e 3 (0-based)
        matched_pages = sorted({m.page_index for m in matches})
        self.assertEqual(matched_pages, [0, 1, 3])

        # Busca vazia retorna lista vazia
        self.assertEqual(search_notebook_pdf(infos, cache, self.root, "   "), [])

    def test_thumbnail_render_and_cache(self) -> None:
        cache = PdfDocumentCache()
        self.addCleanup(cache.close_all)
        pix1 = cache.render_thumbnail(self.pdf_path, 0, target_width=120, invert_colors=False)
        self.assertFalse(pix1.isNull())
        self.assertEqual(pix1.width(), 120)

        # Segunda chamada deve reutilizar o cache
        pix2 = cache.render_thumbnail(self.pdf_path, 0, target_width=120, invert_colors=False)
        self.assertEqual(pix1.cacheKey(), pix2.cacheKey())


class DrawingViewPdfNavTests(unittest.TestCase):
    """Testa UI integrada: salto direto de página, drawer de miniaturas/sumário e barra Ctrl+F."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.pdf_path = _make_sample_pdf_with_toc(
            self.root / "apostila.pdf",
            [
                "Introducao ao Direito Constitucional\nConstituicao Federal",
                "Direitos Fundamentais\nArtigo quinto da Constituicao",
                "Organizacao do Estado\nUniao, Estados e Municipios",
                "Poder Executivo\nConstituicao e competencias",
            ],
            toc=[
                [1, "Introdução", 1],
                [1, "Direitos Fundamentais", 2],
                [2, "Organização do Estado", 3],
                [1, "Poder Executivo", 4],
            ],
        )
        self.taedraw_path = self.root / "apostila.taedraw"
        pages = create_pdf_notebook_pages(self.pdf_path, "apostila.pdf")
        self.taedraw_path.write_text(dumps_document(background="blank", pages=pages), encoding="utf-8")

        self.view = DrawingView()
        self.view.resize(1100, 720)
        self.view.show()
        self.view.load_file(self.taedraw_path)
        self.app.processEvents()

    def tearDown(self) -> None:
        self.view.close()
        self._tmp.cleanup()

    def test_direct_page_jump_buttons_and_inline_input(self) -> None:
        self.assertEqual(self.view.canvas.current_page_index, 0)
        self.assertEqual(self.view.page_label.text(), "1 / 4")
        self.assertIn("Page 1 of 4", self.view.page_label.toolTip())
        self.assertFalse(self.view.prev_page_btn.isEnabled())
        self.assertTrue(self.view.next_page_btn.isEnabled())

        # Botões próxima / anterior
        self.view.next_page_btn.click()
        self.app.processEvents()
        self.assertEqual(self.view.canvas.current_page_index, 1)
        self.assertTrue(self.view.prev_page_btn.isEnabled())

        self.view.prev_page_btn.click()
        self.app.processEvents()
        self.assertEqual(self.view.canvas.current_page_index, 0)

        # Clique em "Página X de Y" (ou Ctrl+G) abre campo inline
        self.view.page_label.click()
        self.app.processEvents()
        self.assertTrue(self.view.page_jump_input.isVisible())
        self.assertFalse(self.view.page_label.isVisible())

        self.view.page_jump_input.setText("3")
        self.view.page_jump_input.returnPressed.emit()
        self.app.processEvents()
        self.assertEqual(self.view.canvas.current_page_index, 2)
        self.assertTrue(self.view.page_label.isVisible())
        self.assertFalse(self.view.page_jump_input.isVisible())

        # Número fora do limite faz clamp para última página
        self.view.start_page_jump()
        self.view.page_jump_input.setText("999")
        self.view.page_jump_input.returnPressed.emit()
        self.app.processEvents()
        self.assertEqual(self.view.canvas.current_page_index, 3)
        self.assertFalse(self.view.next_page_btn.isEnabled())

        # Esc cancela sem mudar de página
        self.view.start_page_jump()
        self.view.page_jump_input.setText("1")
        esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        self.app.sendEvent(self.view.page_jump_input, esc)
        self.app.processEvents()
        self.assertEqual(self.view.canvas.current_page_index, 3)
        self.assertTrue(self.view.page_label.isVisible())

    def test_nav_drawer_thumbnails_annotations_and_toc(self) -> None:
        self.assertFalse(self.view.pdf_nav_drawer.isVisible())

        # Abre drawer pelo botão da barra
        self.view.nav_drawer_btn.click()
        self.app.processEvents()
        self.assertTrue(self.view.pdf_nav_drawer.isVisible())
        self.assertEqual(self.view.pdf_nav_drawer.thumbs_list.count(), 4)

        # Renderização lazy de miniatura
        self.view.pdf_nav_drawer.ensure_thumbnail_rendered(0)
        item0 = self.view.pdf_nav_drawer.thumbs_list.item(0)
        self.assertFalse(item0.icon().isNull())
        self.assertEqual(item0.text(), "1")

        # Adiciona anotação na página 2 (índice 1) e verifica indicador visual
        page_item1 = self.view.canvas._pages[1]
        self.view.canvas.add_stroke(
            Stroke("s-ann", "blue", 3.0, False, [(40.0, 40.0, 0.7), (120.0, 80.0, 0.8)]),
            page_id=page_item1.page_id,
        )
        self.view._refresh_nav_drawer_annotations()
        self.app.processEvents()
        item1 = self.view.pdf_nav_drawer.thumbs_list.item(1)
        self.assertIn("•", item1.text())
        self.assertIn("anotações", item1.toolTip())

        # Alterna para aba Sumário e clica em capítulo
        self.view.pdf_nav_drawer.set_active_tab(PdfNavDrawer.TAB_TOC)
        self.app.processEvents()
        self.assertEqual(self.view.pdf_nav_drawer.toc_list.count(), 4)
        self.assertTrue(self.view.pdf_nav_drawer.toc_list.isVisible())

        toc_item = self.view.pdf_nav_drawer.toc_list.item(3)  # Poder Executivo -> pág 4 (idx 3)
        self.view.pdf_nav_drawer._on_toc_clicked(toc_item)
        self.app.processEvents()
        self.assertEqual(self.view.canvas.current_page_index, 3)

        # Volta para miniaturas
        self.view.pdf_nav_drawer.set_active_tab(PdfNavDrawer.TAB_THUMBS)
        self.app.processEvents()
        self.assertTrue(self.view.pdf_nav_drawer.thumbs_list.isVisible())

        # No modo tela infinita, o drawer e controles de página são ocultados
        inf_path = self.root / "infinito.taedraw"
        inf_path.write_text(dumps_document(background="blank", mode="infinite"), encoding="utf-8")
        self.view.load_file(inf_path)
        self.app.processEvents()
        self.assertFalse(self.view.pdf_nav_drawer.isVisible())
        self.assertFalse(self.view.nav_drawer_btn.isVisible())
        self.assertFalse(self.view.prev_page_btn.isVisible())
        self.assertFalse(self.view.next_page_btn.isVisible())

    def test_pdf_search_bar_highlights_and_navigation(self) -> None:
        # Abre barra de busca (Ctrl+F)
        opened = self.view.open_pdf_search()
        self.app.processEvents()
        self.assertTrue(opened)
        self.assertTrue(self.view.pdf_search_bar.isVisible())

        # Digita termo presente nas páginas 0, 1 e 3
        self.view.pdf_search_bar.query_input.setText("Constituicao")
        self.view._execute_pending_pdf_search()
        self.app.processEvents()
        self.assertEqual(len(self.view._pdf_search_matches), 3)
        self.assertEqual(self.view.pdf_search_bar.count_label.text(), "1/3")
        self.assertEqual(len(self.view.canvas._search_highlight_items), 3)
        self.assertEqual(self.view.canvas.current_page_index, 0)

        # Próxima ocorrência -> página 1
        self.view.next_pdf_search_match()
        self.app.processEvents()
        self.assertEqual(self.view.pdf_search_bar.count_label.text(), "2/3")
        self.assertEqual(self.view.canvas.current_page_index, 1)

        # Próxima ocorrência -> página 3
        self.view.next_pdf_search_match()
        self.app.processEvents()
        self.assertEqual(self.view.pdf_search_bar.count_label.text(), "3/3")
        self.assertEqual(self.view.canvas.current_page_index, 3)

        # Wrap-around volta para 1/3
        self.view.next_pdf_search_match()
        self.app.processEvents()
        self.assertEqual(self.view.pdf_search_bar.count_label.text(), "1/3")
        self.assertEqual(self.view.canvas.current_page_index, 0)

        # Anterior faz wrap-around para 3/3
        self.view.prev_pdf_search_match()
        self.app.processEvents()
        self.assertEqual(self.view.pdf_search_bar.count_label.text(), "3/3")

        # Termo inexistente
        self.view.pdf_search_bar.query_input.setText("termo_que_nao_existe_xyz")
        self.view._execute_pending_pdf_search()
        self.app.processEvents()
        self.assertEqual(self.view.pdf_search_bar.count_label.text(), "0/0")
        self.assertEqual(len(self.view.canvas._search_highlight_items), 0)

        # Fechar limpa destaques e oculta a barra
        self.view.close_pdf_search()
        self.app.processEvents()
        self.assertFalse(self.view.pdf_search_bar.isVisible())
        self.assertEqual(len(self.view.canvas._search_highlight_items), 0)

    def test_search_ignored_on_blank_notebook_and_themes(self) -> None:
        blank_path = self.root / "rascunho.taedraw"
        blank_path.write_text(dumps_document(background="blank"), encoding="utf-8")
        self.view.load_file(blank_path)
        self.app.processEvents()

        # Caderno sem PDF não abre busca PDF
        self.assertFalse(self.view.open_pdf_search())
        self.assertFalse(self.view.pdf_search_bar.isVisible())

        # Renderiza nos temas claro e escuro sem erro
        for name in (theme.LIGHT, theme.DARK):
            palette = theme.palette(name)
            self.app.setStyleSheet(theme.stylesheet(palette))
            self.view.apply_theme(palette)
            self.app.processEvents()
            pix = self.view.grab()
            self.assertFalse(pix.isNull())

    def test_main_window_ctrl_f_routes_to_pdf_search(self) -> None:
        win = MainWindow()
        try:
            win.resize(1200, 760)
            win.show()
            win.set_folder(self.root)
            win.open_note(self.taedraw_path)
            self.app.processEvents()

            win.open_find_bar()
            self.app.processEvents()
            self.assertTrue(win.drawing_view.pdf_search_bar.isVisible())
            self.assertFalse(win.find_bar.isVisible())
        finally:
            from PySide6.QtCore import QCoreApplication, QEvent

            win.drawing_view.cleanup()
            win.flashcards_view.cleanup()
            win.editor.cleanup()
            win._closing = True
            win.close()
            win.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_search_highlights_reposition_after_relayout_pages(self) -> None:
        self.view.load_file(self.taedraw_path)
        self.app.processEvents()

        self.assertTrue(self.view.open_pdf_search())
        self.view.pdf_search_bar.query_input.setText("Constituicao")
        self.view._execute_pending_pdf_search()
        self.app.processEvents()
        self.assertGreaterEqual(len(self.view.canvas._search_highlight_items), 2)

        # Captura posição do destaque da página 2 (índice 1)
        page1_before_y = self.view.canvas._pages[1].pos().y()
        hl_before_y = self.view.canvas._search_highlight_items[1].rect().y()

        # Altera a altura da página 1 (índice 0) e executa _relayout_pages()
        delta_h = 250.0
        self.view.canvas._pages[0].page.height += delta_h
        self.view.canvas._relayout_pages()

        page1_after_y = self.view.canvas._pages[1].pos().y()
        hl_after_y = self.view.canvas._search_highlight_items[1].rect().y()
        self.assertAlmostEqual(page1_after_y - page1_before_y, delta_h, delta=0.5)
        self.assertAlmostEqual(hl_after_y - hl_before_y, delta_h, delta=0.5)

    def test_pdf_search_debounces_rapid_input(self) -> None:
        from unittest import mock

        from mdnotes.drawing import view as view_mod

        self.assertTrue(self.view.open_pdf_search())
        with mock.patch.object(
            view_mod, "search_notebook_pdf", wraps=view_mod.search_notebook_pdf
        ) as search_spy:
            self.view.pdf_search_bar.query_input.setText("C")
            self.view.pdf_search_bar.query_input.setText("Con")
            self.view.pdf_search_bar.query_input.setText("Constituicao")
            self.app.processEvents()
            # Timer de debounce deve estar ativo e a busca ainda não executada sincronamente
            self.assertTrue(self.view._pdf_search_timer.isActive())
            self.assertEqual(search_spy.call_count, 0)

            # Ao disparar o timer (ou pressionar Enter), executa apenas uma busca para o termo final
            self.view._execute_pending_pdf_search()
            self.assertEqual(search_spy.call_count, 1)
            self.assertEqual(len(self.view._pdf_search_matches), 3)


if __name__ == "__main__":
    unittest.main()
