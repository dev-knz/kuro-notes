"""Testes unitários para a barra de formatação Markdown, coluna centralizada e i18n."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Signal
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication, QWidget

from mdnotes import i18n, storage, theme
from mdnotes.drawing.view import DrawingView
from mdnotes.markdown_format import (
    MarkdownFormatBar,
    set_alignment_tag,
    set_heading_level,
    toggle_bold,
    toggle_italic,
    toggle_list_prefix,
    toggle_strikethrough,
    toggle_underline,
)
from mdnotes.workspace_pane import DocumentPane

WEB_DIR = Path(__file__).resolve().parent.parent / "mdnotes" / "web"


class _StubMarkdownEditor(QWidget):
    saveRequested = Signal(str, str)
    imagePasteRequested = Signal(str, str)
    noteLinkClicked = Signal(str)
    metaUpdated = Signal(dict)
    formatStateChanged = Signal(dict)
    exportPdfRequested = Signal()
    exportHtmlRequested = Signal()
    ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.format_calls: list[tuple[str, object]] = []
        self.split_mode: bool = False
        self.read_only: bool = False
        self.theme_name: str = "light"

    def set_theme(self, name: str, _bg: str) -> None:
        self.theme_name = name

    def set_read_only(self, read_only: bool) -> None:
        self.read_only = bool(read_only)

    def set_split_mode(self, enabled: bool) -> None:
        self.split_mode = bool(enabled)

    def apply_format(self, cmd: str, value: object = None) -> None:
        self.format_calls.append((cmd, value))

    def set_base_dir(self, _folder: Path | None) -> None:
        pass

    def focus_editor(self) -> None:
        self.setFocus()


class MarkdownFormatBarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_inline_format_toggle_bold_italic_underline_and_strike(self) -> None:
        # Negrito: aplica e remove
        txt, s, e = toggle_bold("Olá mundo", 4, 9)
        self.assertEqual(txt, "Olá **mundo**")
        self.assertEqual(txt[s:e], "mundo")
        txt2, s2, e2 = toggle_bold(txt, s, e)
        self.assertEqual(txt2, "Olá mundo")
        self.assertEqual(txt2[s2:e2], "mundo")

        # Itálico: aplica e remove
        txt, s, e = toggle_italic("Olá mundo", 4, 9)
        self.assertEqual(txt, "Olá *mundo*")
        txt2, _, _ = toggle_italic(txt, s, e)
        self.assertEqual(txt2, "Olá mundo")

        # Sublinhado (<u>...</u>): aplica e remove
        txt, s, e = toggle_underline("Olá mundo", 4, 9)
        self.assertEqual(txt, "Olá <u>mundo</u>")
        self.assertEqual(txt[s:e], "mundo")
        txt2, s2, e2 = toggle_underline(txt, s, e)
        self.assertEqual(txt2, "Olá mundo")
        self.assertEqual(txt2[s2:e2], "mundo")

        # Tachado: aplica e remove
        txt, s, e = toggle_strikethrough("Olá mundo", 4, 9)
        self.assertEqual(txt, "Olá ~~mundo~~")
        txt2, _, _ = toggle_strikethrough(txt, s, e)
        self.assertEqual(txt2, "Olá mundo")

    def test_headings_lists_and_alignment_tags(self) -> None:
        self.assertEqual(set_heading_level("Título", 1), "# Título")
        self.assertEqual(set_heading_level("# Título", 2), "## Título")
        self.assertEqual(set_heading_level("## Título", 3), "### Título")
        self.assertEqual(set_heading_level("### Título", 0), "Título")

        self.assertEqual(toggle_list_prefix("Item", "- "), "- Item")
        self.assertEqual(toggle_list_prefix("- Item", "- "), "Item")
        self.assertEqual(toggle_list_prefix("Item", "1. "), "1. Item")
        self.assertEqual(toggle_list_prefix("Item", "- [ ] "), "- [ ] Item")
        self.assertEqual(toggle_list_prefix("- [ ] Item", "- [ ] "), "Item")

        # Alinhamento: center, right, justify e remoção ao voltar para left
        centered = set_alignment_tag("Texto centralizado", "center")
        self.assertEqual(centered, '<div align="center">\n\nTexto centralizado\n\n</div>')
        righted = set_alignment_tag(centered, "right")
        self.assertEqual(righted, '<div align="right">\n\nTexto centralizado\n\n</div>')
        justified = set_alignment_tag(righted, "justify")
        self.assertEqual(justified, '<div align="justify">\n\nTexto centralizado\n\n</div>')
        reset_left = set_alignment_tag(justified, "left")
        self.assertEqual(reset_left, "Texto centralizado")

    def test_preview_renders_underline_alignment_and_checklist_without_escaping(self) -> None:
        # 1) HTML gerado a partir de Markdown com <u>, <div align> e checklist
        doc = QTextDocument()
        doc.setHtml(
            '<div align="center"><p><b>Negrito</b> <i>Itálico</i> <u>Sublinhado</u></p></div>'
            '<ul><li><input type="checkbox"> Tarefa</li></ul>'
        )
        rendered = doc.toHtml()
        self.assertIn("text-decoration: underline", rendered)
        self.assertIn("align=\"center\"", rendered)
        self.assertNotIn("&lt;u&gt;", rendered)
        self.assertNotIn("&lt;div", rendered)

        # 2) O bundle JS do editor inclui o plugin de sublinhado e alinhamento (<u> e <div align>)
        editor_js = (WEB_DIR / "editor.js").read_text(encoding="utf-8")
        self.assertIn("align_block", editor_js)
        self.assertIn("ToggleUnderline", editor_js)
        self.assertIn("SetTextAlign", editor_js)
        self.assertIn("setSplitMode", editor_js)

    def test_centered_reading_column_and_theme_qss_specs(self) -> None:
        css = (WEB_DIR / "editor.css").read_text(encoding="utf-8")
        self.assertIn("--measure: 740px;", css)
        self.assertIn("margin: 0 auto;", css)
        self.assertIn("body.split-mode .page", css)
        self.assertIn('[data-theme="blue"]', css)
        self.assertIn(".ProseMirror u", css)
        self.assertIn('div[align="center"]', css)

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            self.assertIn("QFrame#EditorFormatBar", qss)
            self.assertIn("QToolButton#FormatBarBtn", qss)
            self.assertIn("QToolButton#FormatBarDropdown", qss)
            self.assertIn("border: none;", qss)

    def test_format_bar_widget_layout_actions_and_i18n_parity(self) -> None:
        bar = MarkdownFormatBar()
        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            bar.apply_theme(theme.palette(theme_name))
        self.assertEqual(bar.height(), 36)
        for btn in (
            bar.bold_btn,
            bar.italic_btn,
            bar.underline_btn,
            bar.strike_btn,
            bar.bullet_btn,
            bar.ordered_btn,
            bar.task_btn,
        ):
            self.assertEqual(btn.width(), 28)
            self.assertEqual(btn.height(), 28)
            self.assertFalse(btn.icon().isNull())

        emitted: list[tuple[str, object]] = []
        bar.formatRequested.connect(lambda cmd, val: emitted.append((cmd, val)))

        bar.bold_btn.click()
        bar.italic_btn.click()
        bar.underline_btn.click()
        bar.strike_btn.click()
        bar.block_actions["h2"].trigger()
        bar.bullet_btn.click()
        bar.ordered_btn.click()
        bar.task_btn.click()
        bar.align_actions["center"].trigger()
        bar.align_actions["justify"].trigger()

        self.assertEqual(
            emitted,
            [
                ("strong", None),
                ("emphasis", None),
                ("underline", None),
                ("strikethrough", None),
                ("h2", None),
                ("bullet_list", None),
                ("ordered_list", None),
                ("task_list", None),
                ("align", "center"),
                ("align", "justify"),
            ],
        )
        self.assertEqual(bar.current_block_style, "h2")
        self.assertEqual(bar.current_align, "justify")

        # Sincronização de estado ativo vindo do editor
        bar.apply_format_state(
            {
                "bold": True,
                "italic": False,
                "underline": True,
                "strike": False,
                "block": "h1",
                "list": "task_list",
                "align": "right",
            }
        )
        self.assertTrue(bar.bold_btn.isChecked())
        self.assertFalse(bar.italic_btn.isChecked())
        self.assertTrue(bar.underline_btn.isChecked())
        self.assertTrue(bar.task_btn.isChecked())
        self.assertEqual(bar.current_block_style, "h1")
        self.assertEqual(bar.current_align, "right")

        # Paridade de i18n em en e pt_BR
        prev_lang = i18n.get_language()
        try:
            keys = (
                "editor.format.bold",
                "editor.format.italic",
                "editor.format.underline",
                "editor.format.strike",
                "editor.format.block_tooltip",
                "editor.format.paragraph",
                "editor.format.h1",
                "editor.format.h2",
                "editor.format.h3",
                "editor.format.bullet_list",
                "editor.format.ordered_list",
                "editor.format.task_list",
                "editor.format.align_tooltip",
                "editor.format.align_left",
                "editor.format.align_center",
                "editor.format.align_right",
                "editor.format.align_justify",
            )
            for key in keys:
                self.assertIn(key, i18n.TRANSLATIONS["en"])
                self.assertIn(key, i18n.TRANSLATIONS["pt_BR"])
                self.assertTrue(i18n.TRANSLATIONS["en"][key])
                self.assertTrue(i18n.TRANSLATIONS["pt_BR"][key])

            i18n.set_language("en")
            bar.retranslate_ui()
            self.assertEqual(bar.bold_btn.toolTip(), "Bold (Ctrl+B)")
            self.assertEqual(bar.underline_btn.toolTip(), "Underline (Ctrl+U)")
            self.assertIn("Heading 1", bar.block_btn.text())

            i18n.set_language("pt_BR")
            bar.retranslate_ui()
            self.assertEqual(bar.bold_btn.toolTip(), "Negrito (Ctrl+B)")
            self.assertEqual(bar.underline_btn.toolTip(), "Sublinhado (Ctrl+U)")
            self.assertIn("Título 1", bar.block_btn.text())
        finally:
            i18n.set_language(prev_lang)
        bar.deleteLater()

    def test_document_pane_shows_format_bar_only_for_editable_markdown_and_syncs_split_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            md_path = storage.create_note(root, "Nota")
            draw_path = storage.create_drawing(root, "Caderno")

            pane = DocumentPane(
                "primary",
                is_secondary=False,
                editor_factory=_StubMarkdownEditor,
                drawing_factory=DrawingView,
                eager_init=True,
            )
            pane.apply_theme(theme.LIGHT, theme.palette(theme.LIGHT))

            # Sem documento aberto: barra oculta
            self.assertTrue(pane.format_bar.isHidden())

            # Nota Markdown aberta: barra visível e conectada ao editor
            pane.current = md_path.resolve()
            pane.show_surface()
            self.assertFalse(pane.format_bar.isHidden())

            pane.format_bar.underline_btn.click()
            pane.format_bar.align_actions["center"].trigger()
            self.assertEqual(
                pane.editor.format_calls,
                [("underline", None), ("align", "center")],
            )

            # Modo somente leitura oculta a barra
            pane.set_read_only(True)
            self.assertTrue(pane.format_bar.isHidden())
            pane.set_read_only(False)
            self.assertFalse(pane.format_bar.isHidden())

            # Split view sincroniza split_mode no editor
            pane.set_split_open(True)
            self.assertTrue(pane.editor.split_mode)
            pane.set_split_open(False)
            self.assertFalse(pane.editor.split_mode)

            # Caderno de desenho: barra oculta
            pane.current = draw_path.resolve()
            pane.show_surface()
            self.assertTrue(pane.format_bar.isHidden())

            pane.cleanup()
            pane.deleteLater()

    def test_editor_renders_div_align_blocks_without_raw_html_tags(self) -> None:
        import time

        from mdnotes.editor import EditorView

        sample_md = (
            '<div align="justify">\n'
            'Parágrafo justificado com **negrito** e `codigo`.\n\n'
            '- Item **um** com `pill`\n'
            '</div>\n\n'
            '<div align="center">Centralizado</div>\n\n'
            '<div align="right">Direita</div>\n\n'
            '<div align="left">Esquerda</div>\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp).resolve() / "alinhamento.md"
            note.write_text(sample_md, encoding="utf-8")

            view = EditorView()
            view.resize(900, 600)
            view.show()
            try:
                view.load_document(note, sample_md)

                result: dict[str, object] = {}
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    self._app.processEvents()
                    if view._ready:
                        box: list[object] = []

                        def _cb(val, b=box):
                            b.append(val)

                        view.page().runJavaScript(
                            """(() => {
                                const pm = document.querySelector('.ProseMirror');
                                if (!pm || !pm.innerText.includes('Parágrafo justificado')) return '';
                                return JSON.stringify({
                                    text: pm.innerText,
                                    html: pm.innerHTML,
                                    justifyCount: pm.querySelectorAll('div[align="justify"]').length,
                                    centerCount: pm.querySelectorAll('div[align="center"]').length,
                                    rightCount: pm.querySelectorAll('div[align="right"]').length,
                                    strongCount: pm.querySelectorAll('strong').length,
                                    codeCount: pm.querySelectorAll('code').length,
                                    liCount: pm.querySelectorAll('li').length,
                                });
                            })()""",
                            _cb,
                        )
                        t_cb = time.monotonic() + 0.5
                        while not box and time.monotonic() < t_cb:
                            self._app.processEvents()
                            time.sleep(0.01)
                        if box and isinstance(box[0], str) and box[0]:
                            import json

                            result = json.loads(box[0])
                            break
                    time.sleep(0.03)

                self.assertTrue(result, "EditorView não renderizou o documento dentro do timeout")
                rendered_text = str(result["text"])
                self.assertNotIn("<div", rendered_text.lower())
                self.assertNotIn("</div>", rendered_text.lower())
                self.assertIn("Parágrafo justificado", rendered_text)
                self.assertIn("Centralizado", rendered_text)
                self.assertIn("Direita", rendered_text)
                self.assertIn("Esquerda", rendered_text)
                self.assertEqual(result["justifyCount"], 1)
                self.assertEqual(result["centerCount"], 1)
                self.assertEqual(result["rightCount"], 1)
                self.assertGreaterEqual(int(result["strongCount"]), 2)
                self.assertGreaterEqual(int(result["codeCount"]), 2)
                self.assertGreaterEqual(int(result["liCount"]), 1)
            finally:
                view.cleanup()
                view.close()
                view.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
