"""Testes unitários para o Modo Foco, indicador compacto de status e barra de abas plana."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QEnterEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton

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
        self.assertEqual(dv.focus_mode_btn.toolTip(), "Focus mode (F11)")

        win.set_language(i18n.LANG_PT_BR)
        self.assertEqual(dv.focus_mode_btn.toolTip(), "Modo Foco (F11)")

        win.set_focus_mode(True)
        self.assertEqual(dv.focus_mode_btn.toolTip(), "Sair do Modo Foco (F11)")

    def test_pill_nav_switching_text_only_and_topbar_redesign(self) -> None:
        workspace = self.root / "ws_pill"
        workspace.mkdir()
        win = self._make_window(workspace)
        win.resize(1440, 760)
        self.app.processEvents()

        # Controle segmentado em pílula: texto curto sem ícones dentro dos botões
        for btn in (win.notes_tab_btn, win.calendar_tab_btn, win.flashcards_tab_btn):
            self.assertTrue(btn.icon().isNull())
            self.assertTrue(btn.text().strip())

        # Alternância Notes | Calendar | Flashcards
        self.assertEqual(win.central_stack.currentIndex(), 0)
        win.calendar_tab_btn.click()
        self.app.processEvents()
        self.assertEqual(win.central_stack.currentIndex(), 1)
        self.assertTrue(win.calendar_tab_btn.isChecked())

        win.flashcards_tab_btn.click()
        self.app.processEvents()
        self.assertEqual(win.central_stack.currentIndex(), 2)
        self.assertTrue(win.flashcards_tab_btn.isChecked())

        win.notes_tab_btn.click()
        self.app.processEvents()
        self.assertEqual(win.central_stack.currentIndex(), 0)
        self.assertTrue(win.notes_tab_btn.isChecked())

        # Create card é ícone flat com tooltip; abas horizontais ocultas no topo
        self.assertEqual(win.create_card_btn.text(), "")
        self.assertFalse(win.create_card_btn.icon().isNull())
        self.assertTrue(win.create_card_btn.toolTip().strip())
        self.assertTrue(win.inline_tab_host.isHidden())

        # Linha Search notes... + Ctrl+P removida da sidebar esquerda
        self.assertFalse(hasattr(win.sidebar, "search_input"))
        self.assertFalse(hasattr(win.sidebar, "search_shortcut_badge"))

        # CommandBar ampla (28px, max 480px, >=300px em janela larga), alinhada à esquerda e sem separador rígido
        self.assertEqual(win.command_bar.height(), 28)
        self.assertEqual(win.command_bar.maximumWidth(), 480)
        self.assertGreaterEqual(win.command_bar.width(), 300)
        self.assertLessEqual(win.command_bar.width(), 480)
        self.assertFalse(hasattr(win.command_bar, "sep"))
        self.assertTrue(bool(win.command_bar.path_label.alignment() & Qt.AlignmentFlag.AlignLeft))
        self.assertFalse(win.command_bar.shortcut_hint_label.isHidden())

        # Separação de contraste entre pasta `/` (muted) e nome do arquivo (text_strong) com escape HTML
        win.command_bar.set_document_title("portugues / <anotacao>")
        self.app.processEvents()
        path_html = win.command_bar.path_label.text()
        self.assertIn("portugues / ", path_html)
        self.assertIn("&lt;anotacao&gt;", path_html)
        self.assertIn(theme.palette(theme.LIGHT).muted, path_html)
        self.assertIn(theme.palette(theme.LIGHT).text_strong, path_html)
        win.command_bar.set_document_title("")

        # Centralização geométrica da CommandBar na TopBar em janela larga
        topbar_center = win.topbar.rect().center().x()
        cmd_center = win.command_bar.mapTo(win.topbar, win.command_bar.rect().center()).x()
        self.assertLessEqual(abs(cmd_center - topbar_center), 4)

        # Abas planas em Iosevka (sem fundo de pílula nem cartão branco) com rótulos em minúsculas
        # e indicador inferior rente à divisória da TopBar nos 3 temas
        for btn in (win.notes_tab_btn, win.calendar_tab_btn, win.flashcards_tab_btn):
            self.assertEqual(btn.text(), btn.text().lower())
            self.assertEqual(btn.height(), 43)
        self.assertEqual(win.view_tab_bar.height(), 43)

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            tab_bar_block = _extract_qss_block(qss, "QFrame#ViewTabBar")
            tab_btn_block = _extract_qss_block(qss, "QPushButton#ViewTabBtn")
            tab_checked_block = _extract_qss_block(qss, "QPushButton#ViewTabBtn:checked")
            cmd_bar_block = _extract_qss_block(qss, "QFrame#TopCommandBar")
            cmd_path_block = _extract_qss_block(qss, "QLabel#CommandBarPathLabel")
            qs_card_block = _extract_qss_block(qss, "QFrame#QuickSwitcherCard")
            qs_input_focus = _extract_qss_block(qss, "QLineEdit#QuickSwitcherInput:focus")
            qs_scroll = _extract_qss_block(qss, "QListWidget#QuickSwitcherList QScrollBar:vertical")

            self.assertIn("background: transparent;", tab_bar_block)
            self.assertIn("border: none;", tab_bar_block)
            self.assertIn("Iosevka", tab_btn_block)
            self.assertIn("border-bottom: 2px solid transparent;", tab_btn_block)
            self.assertIn("background: transparent;", tab_checked_block)
            self.assertIn("border-bottom: 2px solid", tab_checked_block)
            self.assertNotIn("#FFFFFF", tab_checked_block)
            self.assertNotIn("#2B5B84", tab_checked_block)
            self.assertIn("border: 1px solid rgba(", cmd_bar_block)
            self.assertIn("border-radius: 6px;", cmd_bar_block)
            self.assertIn("Iosevka", cmd_path_block)
            self.assertIn("QPushButton#CommandBarMainBtn", qss)
            self.assertIn("border-radius: 12px;", qs_card_block)
            self.assertIn("border: none;", qs_input_focus)
            self.assertNotIn("border-color:", qs_input_focus)
            self.assertIn("width: 4px;", qs_scroll)

    def test_command_bar_quick_switcher_and_open_docs_menu(self) -> None:
        workspace = self.root / "ws_cmd"
        workspace.mkdir()
        win = self._make_window(workspace)

        # Sem documento aberto: exibe placeholder
        self.assertEqual(win.command_bar.document_title, "")
        self.assertEqual(
            win.command_bar.main_btn.text(), i18n.tr("topbar.command_placeholder")
        )

        p1 = storage.create_note(workspace, "Calculo")
        p2 = storage.create_note(workspace, "Fisica")
        p3 = storage.create_note(workspace, "Quimica")

        # Abre 2 notas; command bar mostra o título da nota ativa
        win.open_note(p1)
        win.open_note(p2)
        self.app.processEvents()
        self.assertEqual(win.command_bar.document_title, "Fisica")

        # Clicar na command bar abre o Quick Switcher e permite filtrar/abrir p3
        win.command_bar.main_btn.click()
        self.app.processEvents()
        self.assertTrue(win.quick_switcher.isVisible())
        win.quick_switcher.search_input.setText("Quimica")
        self.app.processEvents()
        self.assertGreaterEqual(win.quick_switcher.results_list.count(), 1)
        win.quick_switcher._activate_item(win.quick_switcher.results_list.item(0))
        self.app.processEvents()
        self.assertIsNotNone(win.active_pane.current)
        self.assertEqual(win.active_pane.current.resolve(), p3.resolve())
        self.assertEqual(win.command_bar.document_title, "Quimica")

        # Menu ▾ lista documentos abertos, alterna para Calculo e fecha Fisica
        menu = win._create_open_docs_menu()
        item_btns = menu.findChildren(QPushButton, "DocsMenuItemBtn")
        item_labels = [b.text() for b in item_btns]
        self.assertEqual(item_labels, ["Calculo", "Fisica", "Quimica"])

        # Alterna para Calculo pelo botão do menu
        calc_btn = next(b for b in item_btns if b.text() == "Calculo")
        calc_btn.click()
        self.app.processEvents()
        self.assertEqual(win.active_pane.current.resolve(), p1.resolve())
        self.assertEqual(win.command_bar.document_title, "Calculo")

        # Fecha Fisica pelo botão × inline no menu e confirma que passa para Recentes
        menu2 = win._create_open_docs_menu()
        close_btns = menu2.findChildren(QToolButton, "DocsMenuCloseBtn")
        self.assertEqual(len(close_btns), 3)
        close_btns[1].click()  # Fecha Fisica
        self.app.processEvents()
        remaining = [p.resolve() for p in win.active_pane.tab_bar.paths()]
        self.assertNotIn(p2.resolve(), remaining)
        self.assertIn(p1.resolve(), remaining)
        self.assertIn(p3.resolve(), remaining)

        menu3 = win._create_open_docs_menu()
        recent_texts = [a.text() for a in menu3.actions()]
        self.assertIn("Fisica", recent_texts)

    def test_draw_toolbar_has_no_duplicate_export_button_and_topbar_i18n_parity(self) -> None:
        workspace = self.root / "ws_export_dedup"
        workspace.mkdir()
        draw_path = workspace / "Caderno.taedraw"
        draw_path.write_text(dumps_document([]), encoding="utf-8")

        win = self._make_window(workspace)
        win.open_note(draw_path)
        self.app.processEvents()

        dv = win.active_pane.drawing_view
        self.assertFalse(hasattr(dv, "export_pdf_btn"))
        self.assertTrue(hasattr(win, "export_btn"))
        self.assertFalse(win.export_btn.isHidden())

        expected_keys = (
            "topbar.command_placeholder",
            "topbar.command_tooltip",
            "topbar.docs_menu_tooltip",
            "topbar.docs_menu.open_header",
            "topbar.docs_menu.recent_header",
            "topbar.docs_menu.close_doc",
            "topbar.docs_menu.empty",
            "topbar.quick_switcher_placeholder",
            "topbar.quick_switcher_empty",
        )
        for key in expected_keys:
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])
            self.assertTrue(i18n.TRANSLATIONS[i18n.LANG_EN][key].strip())
            self.assertTrue(i18n.TRANSLATIONS[i18n.LANG_PT_BR][key].strip())

    def test_quick_switcher_deduplicates_and_disambiguates_same_stem_files(self) -> None:
        from mdnotes.command_bar import _PATH_ROLE

        workspace = self.root / "ws_qs_dedup"
        sub = workspace / "lei8112"
        sub.mkdir(parents=True)
        md_file = storage.create_note(sub, "constituicao")
        draw_file = sub / "constituicao.taedraw"
        draw_file.write_text(dumps_document([]), encoding="utf-8")
        unique_file = storage.create_note(sub, "artigos")

        win = self._make_window(workspace)
        # Passa md_file duplicado em open_docs + ambos os arquivos no workspace
        win.quick_switcher.open_for_workspace(
            workspace,
            open_docs=[md_file, md_file.resolve()],
            palette=theme.palette(theme.LIGHT),
        )
        self.app.processEvents()

        items = [
            win.quick_switcher.results_list.item(i)
            for i in range(win.quick_switcher.results_list.count())
        ]
        paths = [Path(it.data(_PATH_ROLE)).resolve() for it in items]
        labels = [it.text() for it in items]

        # Nenhuma entrada duplicada pelo caminho resolvido
        self.assertEqual(len(paths), len(set(paths)))
        self.assertIn(md_file.resolve(), paths)
        self.assertIn(draw_file.resolve(), paths)
        self.assertIn(unique_file.resolve(), paths)

        # Arquivos com mesmo stem na mesma pasta mostram pista da extensão (.md vs .taedraw)
        md_label = labels[paths.index(md_file.resolve())]
        draw_label = labels[paths.index(draw_file.resolve())]
        unique_label = labels[paths.index(unique_file.resolve())]
        self.assertIn(".md", md_label)
        self.assertIn(".taedraw", draw_label)
        self.assertNotEqual(md_label, draw_label)
        self.assertNotIn(".md", unique_label)

    def test_quick_switcher_command_palette_mode_and_ctrl_shift_p(self) -> None:
        from mdnotes.command_bar import _COMMAND_ROLE, _HEADER_ROLE, _PATH_ROLE

        workspace = self.root / "ws_palette"
        workspace.mkdir()
        note_path = storage.create_note(workspace, "dark_notes")

        win = self._make_window(workspace)
        win.set_theme(theme.LIGHT)
        self.app.processEvents()

        # 1. Atalho Ctrl+Shift+P registrado e abre popup já preenchido com '>'
        shortcuts = [
            sc.key().toString()
            for sc in win.findChildren(QShortcut)
            if sc.key() == QKeySequence("Ctrl+Shift+P")
        ]
        self.assertTrue(shortcuts)

        win.open_command_palette()
        self.app.processEvents()
        self.assertTrue(win.quick_switcher.isVisible())
        self.assertEqual(win.quick_switcher.search_input.text(), ">")
        self.assertTrue(win.quick_switcher.footer_hint_label.isHidden())
        self.assertGreaterEqual(win.quick_switcher.results_list.count(), 10)
        # Todos os itens em modo '>' são comandos (nenhum arquivo misturado)
        for i in range(win.quick_switcher.results_list.count()):
            it = win.quick_switcher.results_list.item(i)
            self.assertIsNotNone(it.data(_COMMAND_ROLE))
            self.assertIsNone(it.data(_PATH_ROLE))

        # 2. Filtra '> dark' e executa troca de tema para DARK
        win.quick_switcher.search_input.setText("> dark")
        self.app.processEvents()
        self.assertGreaterEqual(win.quick_switcher.results_list.count(), 1)
        dark_item = next(
            win.quick_switcher.results_list.item(i)
            for i in range(win.quick_switcher.results_list.count())
            if win.quick_switcher.results_list.item(i).data(_COMMAND_ROLE).command_id == "theme.dark"
        )
        win.quick_switcher._activate_item(dark_item)
        self.app.processEvents()
        self.assertEqual(win.theme_name, theme.DARK)

        # 3. Filtra '> config' e abre Configurações
        win.open_command_palette()
        win.quick_switcher.search_input.setText("> config")
        self.app.processEvents()
        self.assertGreaterEqual(win.quick_switcher.results_list.count(), 1)
        win.quick_switcher._activate_item(win.quick_switcher.results_list.currentItem())
        self.app.processEvents()
        self.assertIsNotNone(getattr(win, "_settings_overlay", None))
        self.assertTrue(win._settings_overlay.isVisible())
        win._settings_overlay.close()
        self.app.processEvents()

        # 4. Modo normal (Ctrl+P) com busca vazia exibe dica '> for commands' / '> para comandos'
        win.open_quick_switcher()
        self.app.processEvents()
        self.assertFalse(win.quick_switcher.footer_hint_label.isHidden())
        self.assertEqual(
            win.quick_switcher.footer_hint_label.text(),
            i18n.tr("topbar.quick_switcher_commands_hint"),
        )

        # 5. Sem '>', buscar 'dark' mostra o arquivo dark_notes + seção Comandos abaixo
        win.quick_switcher.search_input.setText("dark")
        self.app.processEvents()
        items = [
            win.quick_switcher.results_list.item(i)
            for i in range(win.quick_switcher.results_list.count())
        ]
        file_paths = [Path(it.data(_PATH_ROLE)).resolve() for it in items if it.data(_PATH_ROLE)]
        has_header = any(bool(it.data(_HEADER_ROLE)) for it in items)
        has_cmd = any(it.data(_COMMAND_ROLE) is not None for it in items)
        self.assertIn(note_path.resolve(), file_paths)
        self.assertTrue(has_header)
        self.assertTrue(has_cmd)
        win.quick_switcher.close()

        # 6. Paridade i18n en / pt_BR para todas as chaves de comandos
        cmd_keys = (
            "topbar.quick_switcher_commands_header",
            "topbar.quick_switcher_commands_hint",
            "topbar.quick_switcher_commands_empty",
            "cmd.theme_toggle",
            "cmd.theme_light",
            "cmd.theme_dark",
            "cmd.theme_blue",
            "cmd.open_settings",
            "cmd.lang_en",
            "cmd.lang_pt_br",
            "cmd.new_note",
            "cmd.new_drawing",
            "cmd.new_infinite",
            "cmd.toggle_sidebar",
            "cmd.toggle_right_sidebar",
            "cmd.toggle_focus_mode",
            "cmd.tab_notes",
            "cmd.tab_calendar",
            "cmd.tab_flashcards",
            "cmd.export_pdf",
        )
        for key in cmd_keys:
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])
            self.assertTrue(i18n.TRANSLATIONS[i18n.LANG_EN][key].strip())
            self.assertTrue(i18n.TRANSLATIONS[i18n.LANG_PT_BR][key].strip())


if __name__ == "__main__":
    unittest.main()
