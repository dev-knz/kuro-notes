"""Testes reais de QWebEngineView para [[wikilinks]], #tags e guarda de erros de console JS (Commit 3)."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication

from mdnotes import i18n
from mdnotes.editor import EditorView


class TestEditorWikilinksAndConsoleGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _wait_until(self, predicate, timeout_s: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        self._app.processEvents()
        return bool(predicate())

    def _eval_js(self, editor: EditorView, script: str, timeout_s: float = 5.0):
        holder: list = []
        done = [False]

        def _cb(val) -> None:
            holder.append(val)
            done[0] = True

        editor.page().runJavaScript(script, _cb)
        self.assertTrue(self._wait_until(lambda: done[0], timeout_s=timeout_s), "Timeout em runJavaScript")
        return holder[0] if holder else None

    def test_wikilink_decorations_tags_source_roundtrip_autocomplete_and_zero_js_errors(self) -> None:
        prev_lang = i18n.get_language()
        errors: list[str] = []
        ready_flag = [False]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            note_path = (root / "Teste.md").resolve()
            note_path.write_text("", encoding="utf-8")

            editor = EditorView()
            error_level = int(QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel.value)
            editor.consoleMessage.connect(
                lambda lvl, msg, line, src: errors.append(f"{src}:{line}: {msg}")
                if lvl >= error_level
                else None
            )
            editor.ready.connect(lambda: ready_flag.__setitem__(0, True))
            editor.resize(900, 620)
            editor.show()
            try:
                self.assertTrue(self._wait_until(lambda: ready_flag[0], timeout_s=10.0), "Editor não ficou pronto")

                # Testa setI18n em en e pt_BR sem erros JS
                for lang in ("en", "pt_BR"):
                    i18n.set_language(lang)
                    editor.retranslate_ui()
                    self._app.processEvents()

                # Envia alvos do vault (sem sidecars)
                editor.set_link_targets(
                    [
                        {"id": "Nota Existente.md", "title": "Nota Existente", "target": "Nota Existente", "type": "md"},
                        {"id": "Apostila.pdf", "title": "Apostila", "target": "Apostila.pdf", "type": "pdf"},
                        {"id": "93_-Resolucao.pdf", "title": "93_-Resolucao", "target": "93_-Resolucao.pdf", "type": "pdf"},
                    ]
                )

                sample_md = "Veja [[Nota Existente]], [[93_-Resolucao.pdf]] fr e [[Faltando]] com #estudo e cor: #fff.\n"
                editor.load_document(note_path, sample_md)
                self.assertTrue(
                    self._wait_until(
                        lambda: self._eval_js(
                            editor,
                            "document.querySelectorAll('.kuro-wikilink').length >= 3",
                        )
                        is True,
                        timeout_s=6.0,
                    ),
                    "Decorações .kuro-wikilink não foram aplicadas",
                )

                dom_info = json.loads(
                    self._eval_js(
                        editor,
                        """JSON.stringify((() => {
                            const wls = Array.from(document.querySelectorAll('.kuro-wikilink')).map(el => ({
                                text: el.textContent,
                                target: el.getAttribute('data-wikilink-target'),
                                unresolved: el.classList.contains('is-unresolved'),
                            }));
                            const tags = Array.from(document.querySelectorAll('.kuro-tag')).map(el => el.getAttribute('data-tag'));
                            return { wls, tags };
                        })())""",
                    )
                )
                self.assertEqual(len(dom_info["wls"]), 3)
                self.assertEqual(dom_info["wls"][0]["target"], "Nota Existente")
                self.assertFalse(dom_info["wls"][0]["unresolved"])
                self.assertEqual(dom_info["wls"][1]["target"], "93_-Resolucao.pdf")
                self.assertFalse(dom_info["wls"][1]["unresolved"])
                self.assertEqual(dom_info["wls"][2]["target"], "Faltando")
                self.assertTrue(dom_info["wls"][2]["unresolved"])
                self.assertEqual(dom_info["tags"], ["estudo"])

                # Alterna para Markdown puro e volta, preservando [[...]] e #tag limpos (sem escape \_)
                editor.set_source_mode(True)
                self.assertTrue(
                    self._wait_until(
                        lambda: self._eval_js(editor, "!document.getElementById('source-editor').hidden") is True,
                        timeout_s=5.0,
                    )
                )
                src_val = self._eval_js(editor, "document.getElementById('source-editor').value")
                self.assertIn("[[Nota Existente]]", src_val)
                self.assertIn("[[93_-Resolucao.pdf]]", src_val)
                self.assertNotIn("93\\_-Resolucao.pdf", src_val)
                self.assertIn("#estudo", src_val)
                self.assertNotIn("kuro-wikilink", src_val)

                editor.set_source_mode(False)
                self.assertTrue(
                    self._wait_until(
                        lambda: self._eval_js(editor, "document.querySelectorAll('.kuro-wikilink').length >= 2") is True,
                        timeout_s=5.0,
                    )
                )

                # Abre popup de autocomplete [[ inserindo "[[Ap" no fim do documento
                editor.load_document(note_path, "Teste [[Ap", focus=True)
                self.assertTrue(
                    self._wait_until(
                        lambda: self._eval_js(
                            editor,
                            """(() => {
                                const pm = document.querySelector('.ProseMirror');
                                return Boolean(pm && pm.textContent.includes('[[Ap'));
                            })()""",
                        )
                        is True,
                        timeout_s=5.0,
                    )
                )
                # Posiciona cursor ao final para acionar checkWikilinkMenu
                self._eval_js(
                    editor,
                    """(() => {
                        const pm = document.querySelector('.ProseMirror');
                        if (!pm) return false;
                        pm.focus();
                        const sel = window.getSelection();
                        const range = document.createRange();
                        range.selectNodeContents(pm);
                        range.collapse(false);
                        sel.removeAllRanges();
                        sel.addRange(range);
                        document.dispatchEvent(new Event('selectionchange'));
                        pm.dispatchEvent(new KeyboardEvent('keyup', { key: 'p', bubbles: true }));
                        return true;
                    })()""",
                )
                self.assertTrue(
                    self._wait_until(
                        lambda: self._eval_js(
                            editor,
                            """(() => {
                                const m = document.getElementById('wikilink-menu');
                                return Boolean(m && !m.hidden && m.textContent.includes('Apostila'));
                            })()""",
                        )
                        is True,
                        timeout_s=5.0,
                    ),
                    "Popup de autocomplete #wikilink-menu não abriu com Apostila",
                )

                # Nenhuma exceção/erro JS de runtime tolerado em todo o ciclo
                self.assertEqual(errors, [], f"Erros de console JS detectados: {errors}")
            finally:
                i18n.set_language(prev_lang)
                editor.cleanup()
                editor.close()
                editor.deleteLater()


if __name__ == "__main__":
    unittest.main()
