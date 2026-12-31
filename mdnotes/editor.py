"""Área de edição: QWebEngineView hospedando o editor Milkdown local."""

from __future__ import annotations

import json
import sys
from pathlib import Path, PureWindowsPath
from typing import Callable
from urllib.parse import unquote

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QColor, QDesktopServices
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMenu

from . import i18n

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_PATH = (WEB_DIR / "index.html").resolve()
INDEX_URL = QUrl.fromLocalFile(str(INDEX_PATH))


class _Bridge(QObject):
    """Objeto exposto ao JavaScript como `bridge`."""

    saveRequested = Signal(str, str)
    pageReady = Signal()
    linkRequested = Signal(str)
    tagRequested = Signal(str)
    imagePasteRequested = Signal(str, str)
    metaUpdated = Signal(dict)
    formatStateChanged = Signal(dict)
    createFlashcardRequested = Signal(str)

    @Slot(str, str)
    def save(self, doc_id: str, markdown: str) -> None:
        self.saveRequested.emit(doc_id, markdown)

    @Slot()
    def ready(self) -> None:
        self.pageReady.emit()

    @Slot(str)
    def openLink(self, url: str) -> None:  # noqa: N802 (nome usado pelo JS)
        self.linkRequested.emit(url)

    @Slot(str)
    def openTag(self, tag: str) -> None:  # noqa: N802 (nome usado pelo JS)
        self.tagRequested.emit(tag or "")

    @Slot(str, str)
    def saveImage(self, data_url: str, filename: str) -> None:  # noqa: N802
        self.imagePasteRequested.emit(data_url, filename)

    @Slot(str)
    def createFlashcard(self, text: str) -> None:  # noqa: N802
        self.createFlashcardRequested.emit(text or "")

    @Slot(str)
    def updateMeta(self, payload: str) -> None:  # noqa: N802
        try:
            data = json.loads(payload)
            if isinstance(data, dict):
                self.metaUpdated.emit(data)
        except ValueError:
            pass

    @Slot(str)
    def updateFormatState(self, payload: str) -> None:  # noqa: N802
        try:
            data = json.loads(payload)
            if isinstance(data, dict):
                self.formatStateChanged.emit(data)
        except ValueError:
            pass


class _Page(QWebEnginePage):
    """Impede que a página navegue para fora do editor e roteia cliques em links."""

    def __init__(self, editor_view: "EditorView") -> None:
        super().__init__(editor_view)
        self._editor_view = editor_view

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
        if url.isLocalFile():
            try:
                if Path(url.toLocalFile()).resolve() == INDEX_PATH:
                    return True
            except OSError:
                if url.path() == INDEX_URL.path():
                    return True
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            if not getattr(self._editor_view, "_cleaned", False):
                self._editor_view._open_link(url.toString())
        return False

    def createWindow(self, _type):  # links com target=_blank
        return None

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:
        if getattr(self._editor_view, "_cleaned", False):
            return
        self._editor_view._on_js_console_message(level, message, line, source)
        if level != QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel:
            print(f"[editor] {source}:{line}: {message}", file=sys.stderr)


class EditorView(QWebEngineView):
    """Encapsula a comunicação Python <-> editor JS.

    Sinais:
        saveRequested(path, markdown): o editor pediu para salvar (auto-save).
        imagePasteRequested(data_url, filename): imagem colada/arrastada no editor.
        noteLinkClicked(href): link interno para outra nota (.md) clicado no editor.
        tagClicked(tag): `#tag` clicada no editor.
        metaUpdated(meta): estatísticas (palavras, caracteres, dirty, sumário).
        exportPdfRequested(): pedido de exportação PDF via menu de contexto.
        exportHtmlRequested(): pedido de exportação HTML via menu de contexto.
        createFlashcardRequested(selected_text): pedido de criação rápida de flashcard.
    """

    saveRequested = Signal(str, str)
    imagePasteRequested = Signal(str, str)
    noteLinkClicked = Signal(str)
    tagClicked = Signal(str)
    metaUpdated = Signal(dict)
    formatStateChanged = Signal(dict)
    exportPdfRequested = Signal()
    exportHtmlRequested = Signal()
    createFlashcardRequested = Signal(str)
    consoleMessage = Signal(int, str, int, str)
    ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._ready = False
        self._cleaned = False
        self._read_only = False
        self._split_mode = False
        self._queue: list[str] = []
        self._theme = "light"
        self._base_url: str | None = None
        self._bg = QColor("#f7f6f2")
        self._pdf_callbacks: dict[str, Callable[[bool], None]] = {}

        page = _Page(self)
        self.setPage(page)

        s = page.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.SpatialNavigationEnabled, False)

        self._bridge = _Bridge(self)
        self._bridge.saveRequested.connect(self._on_bridge_save)
        self._bridge.pageReady.connect(self._on_page_ready)
        self._bridge.linkRequested.connect(self._open_link)
        self._bridge.tagRequested.connect(self.tagClicked)
        self._bridge.imagePasteRequested.connect(self._on_bridge_image_paste)
        self._bridge.metaUpdated.connect(self.metaUpdated)
        self._bridge.formatStateChanged.connect(self.formatStateChanged)
        self._bridge.createFlashcardRequested.connect(self.createFlashcardRequested)
        self._channel = QWebChannel(page)
        self._channel.registerObject("bridge", self._bridge)
        page.setWebChannel(self._channel)

        page.renderProcessTerminated.connect(self._on_render_crash)
        if hasattr(page, "pdfPrintingFinished"):
            page.pdfPrintingFinished.connect(self._on_pdf_finished)
        self.loadStarted.connect(self._on_load_started)

        page.setBackgroundColor(self._bg)
        self.load(INDEX_URL)

    def _on_js_console_message(self, level, message: str, line: int, source: str) -> None:
        if self._cleaned:
            return
        self.consoleMessage.emit(int(level.value) if hasattr(level, "value") else int(level), str(message), int(line), str(source))

    def _on_bridge_save(self, doc_id: str, markdown: str) -> None:
        if self._cleaned or self._read_only:
            return
        self.saveRequested.emit(doc_id, markdown)

    def _on_bridge_image_paste(self, data_url: str, filename: str) -> None:
        if self._cleaned or self._read_only:
            return
        self.imagePasteRequested.emit(data_url, filename)

    def cleanup(self) -> None:
        """Libera canal e página WebEngine de forma idempotente antes da destruição."""
        if self._cleaned:
            return
        self._cleaned = True
        self._ready = False
        self._queue.clear()
        self._pdf_callbacks.clear()
        self.blockSignals(True)
        try:
            self._bridge.blockSignals(True)
            self._channel.deregisterObject(self._bridge)
        except RuntimeError:
            pass
        try:
            self.loadStarted.disconnect(self._on_load_started)
        except (RuntimeError, TypeError):
            pass
        try:
            self.stop()
        except RuntimeError:
            pass
        page = self.page()
        if page is not None:
            try:
                page.renderProcessTerminated.disconnect(self._on_render_crash)
            except (RuntimeError, TypeError):
                pass
            if hasattr(page, "pdfPrintingFinished"):
                try:
                    page.pdfPrintingFinished.disconnect(self._on_pdf_finished)
                except (RuntimeError, TypeError):
                    pass
            try:
                page.setWebChannel(None)
            except RuntimeError:
                pass
            try:
                page.deleteLater()
            except RuntimeError:
                pass
            app = QCoreApplication.instance()
            if app is not None:
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    # ------------------------------------------------------------------ #
    # Infra                                                              #
    # ------------------------------------------------------------------ #

    def _on_load_started(self) -> None:
        self._ready = False

    @staticmethod
    def editor_i18n_payload() -> dict:
        lang = i18n.get_language()
        return {
            "lang": "pt-BR" if lang == i18n.LANG_PT_BR else "en",
            "placeholder": i18n.tr("editor.placeholder"),
            "sourcePlaceholder": i18n.tr("editor.source_placeholder"),
            "emptyMessage": i18n.tr("editor.empty_message"),
            "emptyHint": i18n.tr("editor.empty_hint"),
            "toolbar": {
                "bold": i18n.tr("editor.toolbar.bold"),
                "italic": i18n.tr("editor.toolbar.italic"),
                "strike": i18n.tr("editor.toolbar.strike"),
                "highlight": i18n.tr("editor.toolbar.highlight"),
                "code": i18n.tr("editor.toolbar.code"),
                "link": i18n.tr("editor.toolbar.link"),
                "flashcard": i18n.tr("editor.toolbar.flashcard"),
                "linkPlaceholder": i18n.tr("editor.toolbar.link_placeholder"),
                "linkApply": i18n.tr("editor.toolbar.link_apply"),
                "linkRemove": i18n.tr("editor.toolbar.link_remove"),
            },
            "code": {
                "langTooltip": i18n.tr("editor.code.lang_tooltip"),
                "plaintext": i18n.tr("editor.code.plaintext"),
                "copy": i18n.tr("editor.code.copy"),
                "copyTooltip": i18n.tr("editor.code.copy_tooltip"),
            },
            "table": {
                "rowBefore": i18n.tr("editor.table.row_before"),
                "rowBeforeTooltip": i18n.tr("editor.table.row_before_tooltip"),
                "rowAfter": i18n.tr("editor.table.row_after"),
                "rowAfterTooltip": i18n.tr("editor.table.row_after_tooltip"),
                "colBefore": i18n.tr("editor.table.col_before"),
                "colBeforeTooltip": i18n.tr("editor.table.col_before_tooltip"),
                "colAfter": i18n.tr("editor.table.col_after"),
                "colAfterTooltip": i18n.tr("editor.table.col_after_tooltip"),
                "alignLeft": i18n.tr("editor.table.align_left"),
                "alignCenter": i18n.tr("editor.table.align_center"),
                "alignRight": i18n.tr("editor.table.align_right"),
                "delRow": i18n.tr("editor.table.del_row"),
                "delRowTooltip": i18n.tr("editor.table.del_row_tooltip"),
                "delCol": i18n.tr("editor.table.del_col"),
                "delColTooltip": i18n.tr("editor.table.del_col_tooltip"),
                "delTable": i18n.tr("editor.table.del_table"),
                "delTableTooltip": i18n.tr("editor.table.del_table_tooltip"),
            },
            "slash": {
                item_id: {
                    "label": i18n.tr(f"editor.slash.{item_id}.label"),
                    "desc": i18n.tr(f"editor.slash.{item_id}.desc"),
                }
                for item_id in (
                    "h1",
                    "h2",
                    "h3",
                    "bullet",
                    "ordered",
                    "task",
                    "quote",
                    "code",
                    "table",
                    "hr",
                )
            },
        }

    def retranslate_ui(self) -> None:
        self._call("setI18n", self.editor_i18n_payload())

    def _on_page_ready(self) -> None:
        self._ready = True
        self.page().runJavaScript(f"editorAPI.setTheme({json.dumps(self._theme)})")
        self.page().runJavaScript(f"editorAPI.setI18n({json.dumps(self.editor_i18n_payload())})")
        if self._base_url:
            self.page().runJavaScript(f"editorAPI.setBaseUrl({json.dumps(self._base_url)})")
        if self._read_only:
            self.page().runJavaScript("editorAPI.setReadOnly(true)")
        if self._split_mode:
            self.page().runJavaScript("editorAPI.setSplitMode(true)")
        queued, self._queue = self._queue, []
        for script in queued:
            self.page().runJavaScript(script)
        self.ready.emit()

    def _on_render_crash(self, *_args) -> None:
        print("[editor] processo de renderização terminou; recarregando", file=sys.stderr)
        self.load(INDEX_URL)

    def _on_pdf_finished(self, file_path: str, success: bool) -> None:
        cb = self._pdf_callbacks.pop(file_path, None)
        if cb is not None:
            cb(bool(success))

    def _call(self, func: str, *args) -> None:
        script = f"editorAPI.{func}({', '.join(json.dumps(a) for a in args)})"
        if self._ready:
            self.page().runJavaScript(script)
        else:
            self._queue.append(script)

    def _open_link(self, href: str) -> None:
        raw = (href or "").strip()
        if not raw or raw.startswith("#"):
            return

        url = QUrl(raw)
        scheme = url.scheme().lower()
        if scheme in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
            return

        # Link local ou relativo: verifica se aponta para nota (.md), PDF (.pdf) ou caderno (.taedraw)
        clean_path = unquote(raw.split("#", 1)[0].split("?", 1)[0]).strip()
        vault_exts = (".md", ".pdf", ".taedraw")
        if scheme == "file":
            local_file = url.toLocalFile()
            if local_file.lower().endswith(vault_exts) or not Path(local_file).suffix:
                self.noteLinkClicked.emit(local_file)
                return
            QDesktopServices.openUrl(url)
            return

        if clean_path.lower().endswith(vault_exts) or not PureWindowsPath(clean_path).suffix:
            self.noteLinkClicked.emit(clean_path)
            return

        if url.isRelative() and self._base_url:
            url = QUrl(self._base_url).resolved(url)
        if url.isValid():
            QDesktopServices.openUrl(url)

    # ------------------------------------------------------------------ #
    # API                                                                #
    # ------------------------------------------------------------------ #

    @property
    def is_ready(self) -> bool:
        return self._ready

    def load_document(
        self,
        path: Path,
        markdown: str,
        focus: bool = False,
        preserve_scroll: bool = False,
    ) -> None:
        self.set_base_dir(path.parent)
        if focus:
            self.setFocus()
        if preserve_scroll:
            self._call("load", str(path), markdown, focus, True)
        else:
            self._call("load", str(path), markdown, focus)

    def insert_image(self, src: str, alt: str = "") -> None:
        self._call("insertImage", src, alt)

    def toggle_source_mode(self) -> None:
        self._call("toggleSourceMode")

    def set_source_mode(self, enabled: bool) -> None:
        self._call("setSourceMode", bool(enabled))

    def scroll_to_heading(self, index: int) -> None:
        self._call("scrollToHeading", int(index))

    def scroll_position(self) -> float:
        try:
            return float(self.page().scrollPosition().y())
        except Exception:  # noqa: BLE001
            return 0.0

    def set_scroll_position(self, y: float) -> None:
        val = max(0.0, float(y))
        if self._ready and val > 0.0:
            self.page().runJavaScript(f"window.scrollTo(0, {val});")

    def export_pdf(
        self,
        target_path: Path,
        callback: Callable[[bool], None] | None = None,
    ) -> None:
        file_str = str(target_path)
        if callback is not None:
            self._pdf_callbacks[file_str] = callback
        self.page().printToPdf(file_str)

    def export_html(
        self,
        target_path: Path,
        title: str,
        callback: Callable[[bool], None] | None = None,
        *,
        author: str = "",
    ) -> None:
        if not self._ready:
            if callback:
                callback(False)
            return

        def _done(body_html) -> None:
            try:
                css = (WEB_DIR / "editor.css").read_text(encoding="utf-8")
            except OSError:
                css = ""
            import html as _html

            safe_theme = _html.escape(str(self._theme), quote=True)
            safe_title = _html.escape(str(title), quote=True)
            clean_author = str(author or "").strip()
            author_meta = (
                f'  <meta name="author" content="{_html.escape(clean_author, quote=True)}">\n'
                if clean_author
                else ""
            )
            html_doc = (
                "<!DOCTYPE html>\n"
                f'<html lang="pt-BR" data-theme="{safe_theme}">\n'
                "<head>\n"
                '  <meta charset="utf-8">\n'
                '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
                f"{author_meta}"
                f"  <title>{safe_title}</title>\n"
                f"  <style>{css}</style>\n"
                "</head>\n"
                "<body>\n"
                '  <main class="page">\n'
                '    <div class="editor"><div class="ProseMirror">\n'
                f"{body_html or ''}\n"
                "    </div></div>\n"
                "  </main>\n"
                "</body>\n"
                "</html>\n"
            )
            try:
                target_path.write_text(html_doc, encoding="utf-8")
                if callback:
                    callback(True)
            except OSError:
                if callback:
                    callback(False)

        self.page().runJavaScript("editorAPI.getRenderedHtml()", 0, _done)

    def find_in_page(self, query: str, backward: bool = False) -> None:
        if not query:
            self.findText("")
            return
        flags = (
            QWebEnginePage.FindFlag.FindBackward
            if backward
            else QWebEnginePage.FindFlag(0)
        )
        self.findText(query, flags)

    def show_empty(self, message: str | None = None) -> None:
        self._call("showEmpty", message)

    def set_doc_id(self, path: Path) -> None:
        self._call("setDocId", str(path))

    def focus_editor(self) -> None:
        self.setFocus()
        self._call("focus")

    def set_theme(self, name: str, background: str) -> None:
        self._theme = name
        self._bg = QColor(background)
        self.page().setBackgroundColor(self._bg)
        if self._ready:
            self._call("setTheme", name)

    def set_base_dir(self, folder: Path) -> None:
        base_posix = folder.resolve().as_posix()
        url = QUrl.fromLocalFile(base_posix if base_posix.endswith("/") else f"{base_posix}/").toString()
        self._base_url = url
        if self._ready:
            self._call("setBaseUrl", url)

    @property
    def read_only(self) -> bool:
        return self._read_only

    def set_read_only(self, read_only: bool) -> None:
        next_val = bool(read_only)
        if next_val == self._read_only:
            return
        self._read_only = next_val
        self._call("setReadOnly", next_val)

    def apply_format(self, cmd: str, value: object = None) -> None:
        if self._read_only:
            return
        if value is None:
            self._call("format", str(cmd))
        else:
            self._call("format", str(cmd), value)

    def set_split_mode(self, enabled: bool) -> None:
        next_val = bool(enabled)
        if next_val == self._split_mode:
            return
        self._split_mode = next_val
        self._call("setSplitMode", next_val)

    def set_link_targets(self, targets: list[dict[str, str]]) -> None:
        """Envia ao editor a lista de alvos do vault para autocomplete `[[` e status de links."""
        self._call("setLinkTargets", list(targets))

    def flush(self, callback: Callable[[dict | None], None]) -> None:
        """Obtém do editor alterações ainda não salvas e chama `callback`.

        O callback recebe {"id": caminho, "markdown": texto} ou None.
        """
        if self._read_only or not self._ready:
            callback(None)
            return

        def _done(result) -> None:
            data = None
            if isinstance(result, str) and result:
                try:
                    data = json.loads(result)
                except ValueError:
                    data = None
            elif isinstance(result, dict):
                data = result
            callback(data if isinstance(data, dict) and data.get("id") else None)

        self.page().runJavaScript("JSON.stringify(editorAPI.flush())", 0, _done)

    def get_selected_text(self, callback: Callable[[str], None]) -> None:
        """Extrai o texto atualmente selecionado no editor e repassa ao `callback`."""
        direct = (self.selectedText() or "").strip()
        if direct:
            callback(direct)
            return
        if not self._ready:
            callback("")
            return

        def _done(result) -> None:
            callback(str(result).strip() if isinstance(result, str) else "")

        self.page().runJavaScript("editorAPI.getSelectedText()", 0, _done)

    # ------------------------------------------------------------------ #
    # Menu de contexto enxuto (edição + modo código + exportação)        #
    # ------------------------------------------------------------------ #

    def _build_context_menu(self) -> QMenu:
        WA = QWebEnginePage.WebAction
        menu = QMenu(self)
        selected_text = (self.selectedText() or "").strip()
        if selected_text:
            flashcard_action = QAction(i18n.tr("editor.ctx.create_flashcard"), menu)
            flashcard_action.triggered.connect(
                lambda _=False, txt=selected_text: self.createFlashcardRequested.emit(txt)
            )
            menu.addAction(flashcard_action)
            menu.addSeparator()

        mutating_actions = {WA.Undo, WA.Redo, WA.Cut, WA.Paste, WA.PasteAndMatchStyle}
        entries = [
            (WA.Undo, i18n.tr("editor.ctx.undo")),
            (WA.Redo, i18n.tr("editor.ctx.redo")),
            None,
            (WA.Cut, i18n.tr("editor.ctx.cut")),
            (WA.Copy, i18n.tr("editor.ctx.copy")),
            (WA.Paste, i18n.tr("editor.ctx.paste")),
            (WA.PasteAndMatchStyle, i18n.tr("editor.ctx.paste_plain")),
            None,
            (WA.SelectAll, i18n.tr("editor.ctx.select_all")),
        ]
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            web_action, label = entry
            source = self.pageAction(web_action)
            action = QAction(label, menu)
            enabled = source.isEnabled() and not (self._read_only and web_action in mutating_actions)
            action.setEnabled(enabled)
            action.setShortcut(source.shortcut())
            action.triggered.connect(lambda _=False, wa=web_action: self.triggerPageAction(wa))
            menu.addAction(action)

        menu.addSeparator()
        src_action = QAction(i18n.tr("editor.ctx.toggle_source"), menu)
        src_action.triggered.connect(self.toggle_source_mode)
        menu.addAction(src_action)

        pdf_action = QAction(i18n.tr("editor.ctx.export_pdf"), menu)
        pdf_action.triggered.connect(self.exportPdfRequested)
        menu.addAction(pdf_action)

        html_action = QAction(i18n.tr("editor.ctx.export_html"), menu)
        html_action.triggered.connect(self.exportHtmlRequested)
        menu.addAction(html_action)
        return menu

    def contextMenuEvent(self, event) -> None:
        menu = self._build_context_menu()
        menu.exec(event.globalPos())
