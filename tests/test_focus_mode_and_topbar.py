"""Testes unitários para o Modo Foco, indicador compacto de status e barra de abas plana."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QSettings
from PySide6.QtGui import QEnterEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, storage, theme
from mdnotes.drawing_model import DrawingPage, Stroke, dumps_document
from mdnotes.window import MainWindow


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _extract_qss_block(qss: str, selector: str) -> str:
    pattern = re.compile(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    match = pattern.search(qss)
    return match.group(1) if match else ""


class FocusModeAndTopbarTests(unittest.TestCase):
    """Cobre Modo Foco, status compacto com tooltip, abas planas e paridade i18n."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def setUp(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._widgets: list = []

    def tearDown(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)
        for w in reversed(self._widgets):
            try:
                if hasattr(w, "flashcards_view"):
                    w.flashcards_view.cleanup()
                if hasattr(w, "drawing_view"):
                    w.drawing_view.cleanup()
                w.close()
                w.deleteLater()
            except Exception:
                pass
        self.app.processEvents()
        self._tmp.cleanup()

    def _make_window(self, workspace: Path) -> MainWindow:
        settings = QSettings(str(self.root / "focus_ui.ini"), QSettings.Format.IniFormat)
        win = MainWindow(settings=settings)
        win.resize(1100, 720)
        win.show()
        win.set_folder(workspace)
        self.app.processEvents()
        self._widgets.append(win)
        return win

    def test_focus_mode_toggle_hides_and_restores_topbar_keeping_drawing_toolbar_visible(self) -> None:
        workspace = self.root / "ws_focus"
        workspace.mkdir()
        draw_path = workspace / "Caderno.taedraw"
        draw_path.write_text(dumps_document([]), encoding="utf-8")

        win = self._make_window(workspace)
        win.open_note(draw_path)
        self.app.processEvents()

        dv = win.active_pane.drawing_view
        self.assertFalse(win.is_focus_mode)
        self.assertFalse(win.topbar.isHidden())
        self.assertFalse(dv._toolbar.isHidden())
        self.assertFalse(dv.focus_mode_btn.isHidden())
        self.assertFalse(dv.focus_mode_btn.isChecked())
        self.assertEqual(dv.focus_mode_btn.toolTip(), i18n.tr("draw.action.focus_mode"))

        # Ativa via botão na toolbar de desenho
        dv.focus_mode_btn.click()
        self.app.processEvents()

        self.assertTrue(win.is_focus_mode)
        self.assertTrue(win.topbar.isHidden())
        self.assertFalse(dv._toolbar.isHidden())
        self.assertFalse(dv.canvas.isHidden())
        self.assertTrue(dv.focus_mode_btn.isChecked())
        self.assertEqual(dv.focus_mode_btn.toolTip(), i18n.tr("draw.action.focus_mode_exit"))

        # Desativa via botão e restaura exatamente a faixa superior
        dv.focus_mode_btn.click()
        self.app.processEvents()

        self.assertFalse(win.is_focus_mode)
        self.assertFalse(win.topbar.isHidden())
        self.assertFalse(dv._toolbar.isHidden())
        self.assertFalse(dv.focus_mode_btn.isChecked())
        self.assertEqual(dv.focus_mode_btn.toolTip(), i18n.tr("draw.action.focus_mode"))

        # Atalho F11 está registrado e toggle_focus_mode alterna corretamente
        shortcuts = {sc.key().toString() for sc in win.findChildren(QShortcut)}
        self.assertIn(QKeySequence("F11").toString(), shortcuts)
        win.toggle_focus_mode()
        self.assertTrue(win.is_focus_mode)
        self.assertTrue(win.topbar.isHidden())
        win.toggle_focus_mode()
        self.assertFalse(win.is_focus_mode)
        self.assertFalse(win.topbar.isHidden())

    def test_compact_status_dot_hides_verbose_label_and_preserves_counts_in_tooltip(self) -> None:
        workspace = self.root / "ws_status"
        workspace.mkdir()
        draw_path = workspace / "Anotacoes.taedraw"
        strokes = [
            Stroke("s1", "ink", 2.0, False, [(10.0, 10.0, 0.7), (80.0, 40.0, 0.7)]),
            Stroke("s2", "blue", 2.5, False, [(20.0, 60.0, 0.8), (120.0, 90.0, 0.8)]),
        ]
        draw_path.write_text(
            dumps_document(pages=[DrawingPage(page_id="p1", strokes=strokes)]),
            encoding="utf-8",
        )

        win = self._make_window(workspace)
        win.open_note(draw_path)
        self.app.processEvents()

        self.assertIsNotNone(win.active_pane.current)
        self.assertEqual(win.active_pane.current.resolve(), draw_path.resolve())
        self.assertTrue(win.stats_label.isHidden())
        self.assertFalse(win.status_dot.isHidden())
        self.assertFalse(win.status_container.isHidden())
        self.assertEqual(win.status_dot.property("state"), "saved")
        self.assertIn("2", win.status_dot.toolTip())
        self.assertIn("Saved", win.status_dot.toolTip())
        self.assertEqual(win.status_container.toolTip(), win.status_dot.toolTip())

        # Estado "saving" (não salvo) altera a cor/propriedade e mantém contagem no tooltip
        win._on_drawing_meta(win.active_pane, 3897, True)
        self.assertTrue(win.stats_label.isHidden())
        self.assertEqual(win.status_dot.property("state"), "saving")
        self.assertIn("3897", win.status_dot.toolTip())

        # Status vazio oculta o ponto discreto
        win._set_topbar_status("", "")
        self.assertTrue(win.status_dot.isHidden())
        self.assertTrue(win.status_container.isHidden())

    def test_flat_tabs_min_width_close_hover_and_unified_theme_chrome(self) -> None:
        workspace = self.root / "ws_tabs"
        workspace.mkdir()
        p1 = storage.create_note(workspace, "Calculo Diferencial e Integral Completo")
        p2 = storage.create_note(workspace, "Algebra Linear")

        win = self._make_window(workspace)
        win.open_note(p1)
        win.open_note(p2)
        self.app.processEvents()

        bar = win.left_pane.tab_bar
        tab1 = bar.tab_for(p1)
        tab2 = bar.tab_for(p2)
        assert tab1 is not None and tab2 is not None

        self.assertGreaterEqual(tab1.minimumWidth(), 120)
        self.assertEqual(tab1.title_label.text(), "Calculo Diferencial e Integral Completo")
        self.assertEqual(tab1.path.resolve(), p1.resolve())
        self.assertEqual(tab2.path.resolve(), p2.resolve())

        # Botão de fechar visível apenas na aba ativa (tab2) ou no hover (tab1)
        self.assertTrue(tab2.is_active)
        self.assertFalse(tab2.close_btn.isHidden())
        self.assertFalse(tab1.is_active)
        self.assertTrue(tab1.close_btn.isHidden())

        tab1.enterEvent(QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10)))
        self.assertFalse(tab1.close_btn.isHidden())
        tab1.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertTrue(tab1.close_btn.isHidden())

        # Nos 3 temas (claro, escuro e azul-ardósia), TopBar e DrawToolbar usam o mesmo fundo
        # e a aba ativa usa pill neutra elevada (sem sublinhado azul nem bordas laterais pesadas).
        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            topbar_block = _extract_qss_block(qss, "QFrame#TopBar")
            draw_block = _extract_qss_block(qss, "QFrame#DrawToolbar")
            tab_active_block = _extract_qss_block(qss, 'QFrame#DocumentTab[active="true"]')

            tb_bg = re.search(r"background:\s*([^;]+);", topbar_block)
            dt_bg = re.search(r"background:\s*([^;]+);", draw_block)
            tab_bg = re.search(r"background:\s*([^;]+);", tab_active_block)
            self.assertIsNotNone(tb_bg, msg=f"TopBar sem background no tema {theme_name}")
            self.assertIsNotNone(dt_bg, msg=f"DrawToolbar sem background no tema {theme_name}")
            self.assertIsNotNone(tab_bg, msg=f"DocumentTab ativa sem background no tema {theme_name}")
            self.assertEqual(tb_bg.group(1).strip(), dt_bg.group(1).strip())
            self.assertNotEqual(tab_bg.group(1).strip(), tb_bg.group(1).strip())
            self.assertNotIn("border-left:", tab_active_block)
            self.assertNotIn("border-right:", tab_active_block)
            self.assertNotIn("border-bottom:", tab_active_block)
            self.assertIn("border-radius: 6px;", tab_active_block)
            self.assertIn("border: 1px solid ", tab_active_block)

    def test_focus_mode_i18n_parity_and_live_retranslate(self) -> None:
        for key in ("draw.action.focus_mode", "draw.action.focus_mode_exit"):
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])

        workspace = self.root / "ws_i18n_focus"
        workspace.mkdir()
        draw_path = workspace / "Quadro.taedraw"
        draw_path.write_text(dumps_document([]), encoding="utf-8")

        win = self._make_window(workspace)
        win.open_note(draw_path)
        self.app.processEvents()

        dv = win.active_pane.drawing_view
        self.assertEqual(dv.focus_mode_btn.toolTip(), "Focus mode — hide top bar  (F11)")

        win.set_language(i18n.LANG_PT_BR)
        self.assertEqual(dv.focus_mode_btn.toolTip(), "Modo Foco — ocultar barra superior  (F11)")

        win.set_focus_mode(True)
        self.assertEqual(
            dv.focus_mode_btn.toolTip(), "Sair do Modo Foco — mostrar barra superior  (F11)"
        )


if __name__ == "__main__":
    unittest.main()
