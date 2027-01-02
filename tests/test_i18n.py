"""Testes de internacionalização (i18n): idioma padrão inglês, paridade de chaves e troca ao vivo."""

from __future__ import annotations

import ast
import os
import re
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from mdnotes import i18n
from mdnotes.settings_dialog import SETTINGS_TAB_GENERAL, SETTINGS_TAB_SHORTCUTS
from mdnotes.window import MainWindow

_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z0-9_]+\}")

_UI_METHOD_CALLS = frozenset(
    {
        "setToolTip",
        "setPlaceholderText",
        "setStatusTip",
        "setWindowTitle",
        "setText",
        "setWhatsThis",
        "addAction",
        "addTab",
        "setTabText",
        "set_slot_title",
        "_tool_button",
        "set_full_text",
    }
)
_UI_WIDGET_CTORS = frozenset(
    {
        "QLabel",
        "QPushButton",
        "QCheckBox",
        "QAction",
        "QRadioButton",
        "QToolButton",
    }
)
_PT_DIACRITIC_RE = re.compile(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]")
_PT_SHORTCUT_OR_RE = re.compile(r"\s+ou\s+", re.IGNORECASE)
_PT_UI_WORDS_RE = re.compile(
    r"\b(?:"
    r"recolher|expandir|mostrar|ocultar|fechar|abrir|salvar|excluir|remover|apagar|"
    r"cancelar|confirmar|criar|adicionar|editar|renomear|mover|copiar|colar|limpar|duplicar|"
    r"resetar|escolher|atualizar|ordenado|somente\s+leitura|"
    r"buscar|pesquisar|filtrar|selecionar|alternar|ativar|desativar|silenciar|"
    r"reiniciar|iniciar|pausar|retomar|pular|zerar|aumentar|diminuir|exportar|importar|"
    r"anterior|proximo|hoje|amanha|ontem|semana|mes|ano|dia|dias|hora|horas|minuto|minutos|"
    r"nota|notas|tarefa|tarefas|pasta|pastas|caderno|cadernos|desenho|desenhos|pagina|paginas|"
    r"baralho|baralhos|atalho|atalhos|configuracoes|preferencias|idioma|tema|claro|escuro|"
    r"caneta|borracha|laco|fita|giz|papel|grade|pauta|fundo|cor|cores|espessura|tamanho|"
    r"barra\s+lateral|tela\s+dividida|modo\s+foco|quadro\s+infinito|clique\s+para|"
    r"digite|nenhum|nenhuma|vazio|vazia|sem\s+resultados|carregando|aguarde|erro\s+ao"
    r")\b",
    re.IGNORECASE,
)

# Exceções legítimas (arquivo relativo com '/', string exata).
# Mantenha estritamente mínimo e justificado por comentário.
_PT_UI_ALLOWLIST: frozenset[tuple[str, str]] = frozenset()


def _extract_literal_strings(node: ast.AST) -> list[str]:
    """Extrai strings literais de constantes, f-strings, concatenações (+) e ternários."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        parts = [
            v.value
            for v in node.values
            if isinstance(v, ast.Constant) and isinstance(v.value, str)
        ]
        return ["".join(parts)] if parts else []
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _extract_literal_strings(node.left) + _extract_literal_strings(node.right)
    if isinstance(node, ast.IfExp):
        return _extract_literal_strings(node.body) + _extract_literal_strings(node.orelse)
    return []


def _looks_like_pt_br_ui_text(text: str) -> bool:
    if not text or not text.strip():
        return False
    return bool(
        _PT_DIACRITIC_RE.search(text)
        or _PT_SHORTCUT_OR_RE.search(text)
        or _PT_UI_WORDS_RE.search(text)
    )


def _find_pt_br_ui_literals_in_source(source: str, rel_path: str) -> list[tuple[int, str, str]]:
    """Retorna lista de (linha, chamada_ui, texto) para literais pt_BR em chamadas de UI."""
    tree = ast.parse(source, filename=rel_path)
    violations: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        call_name: str | None = None
        if isinstance(node.func, ast.Attribute) and node.func.attr in _UI_METHOD_CALLS:
            call_name = node.func.attr
        elif isinstance(node.func, ast.Name) and node.func.id in _UI_WIDGET_CTORS:
            call_name = node.func.id
        if call_name is None:
            continue
        for arg in list(node.args) + [kw.value for kw in node.keywords]:
            for literal in _extract_literal_strings(arg):
                if (rel_path, literal) in _PT_UI_ALLOWLIST:
                    continue
                if _looks_like_pt_br_ui_text(literal):
                    violations.append((node.lineno, call_name, literal))
    return violations


class I18nModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)

    def tearDown(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)

    def test_default_language_is_english(self) -> None:
        self.assertEqual(i18n.DEFAULT_LANGUAGE, "en")
        self.assertEqual(i18n.get_language(), "en")
        self.assertEqual(i18n.tr("nav.notes"), "Notes")
        self.assertEqual(i18n.tr("settings.title"), "Settings")
        self.assertEqual(i18n.tr("page.section.style"), "Page style")

    def test_full_key_and_placeholder_parity_between_en_and_pt_br(self) -> None:
        en_keys = set(i18n.TRANSLATIONS[i18n.LANG_EN].keys())
        pt_keys = set(i18n.TRANSLATIONS[i18n.LANG_PT_BR].keys())
        self.assertTrue(en_keys, "Dicionário 'en' não pode estar vazio")
        self.assertEqual(
            en_keys,
            pt_keys,
            msg=(
                f"Chaves divergentes entre 'en' e 'pt_BR': "
                f"só em en={sorted(en_keys - pt_keys)}, só em pt_BR={sorted(pt_keys - en_keys)}"
            ),
        )

        for key in sorted(en_keys):
            en_val = i18n.TRANSLATIONS[i18n.LANG_EN][key]
            pt_val = i18n.TRANSLATIONS[i18n.LANG_PT_BR][key]
            self.assertTrue(en_val.strip(), msg=f"Valor vazio em 'en' para '{key}'")
            self.assertTrue(pt_val.strip(), msg=f"Valor vazio em 'pt_BR' para '{key}'")
            en_ph = set(_PLACEHOLDER_RE.findall(en_val))
            pt_ph = set(_PLACEHOLDER_RE.findall(pt_val))
            self.assertEqual(
                en_ph,
                pt_ph,
                msg=f"Placeholders divergentes na chave '{key}': en={en_ph}, pt_BR={pt_ph}",
            )

    def test_no_hardcoded_pt_br_ui_literals_outside_i18n(self) -> None:
        """Trava estática (AST): bloqueia literais em pt_BR em chamadas de UI fora de i18n.py."""
        repo_root = Path(__file__).resolve().parent.parent
        mdnotes_dir = repo_root / "mdnotes"
        found: list[str] = []
        for py_path in sorted(mdnotes_dir.rglob("*.py")):
            if py_path.name == "i18n.py":
                continue
            rel = py_path.relative_to(repo_root).as_posix()
            source = py_path.read_text(encoding="utf-8")
            for lineno, call_name, literal in _find_pt_br_ui_literals_in_source(source, rel):
                snippet = literal.replace("\n", "\\n")
                found.append(f"{rel}:{lineno} [{call_name}] -> {snippet!r}")
        self.assertEqual(
            found,
            [],
            msg=(
                "Literais em pt_BR encontrados fora de mdnotes/i18n.py "
                "(mova para i18n.tr(...) ou justifique em _PT_UI_ALLOWLIST):\n  "
                + "\n  ".join(found)
            ),
        )

    def test_ast_guard_detects_pt_br_and_allows_english(self) -> None:
        sample = (
            'btn.setToolTip("Recolher painel (Ctrl+1 ou Ctrl+2)")\n'
            'lbl = QLabel(f"Página {n} (com anotações)")\n'
            'ok_btn.setText("Salvar")\n'
            'en_lbl = QLabel("No notes or tasks in this folder")\n'
            'en_btn = QPushButton("Open a note or drawing")\n'
        )
        hits = _find_pt_br_ui_literals_in_source(sample, "mdnotes/sample.py")
        self.assertEqual(len(hits), 3)
        self.assertEqual([h[1] for h in hits], ["setToolTip", "QLabel", "setText"])

    def test_normalize_language_and_formatting(self) -> None:
        self.assertEqual(i18n.normalize_language(None), "en")
        self.assertEqual(i18n.normalize_language(""), "en")
        self.assertEqual(i18n.normalize_language("en-US"), "en")
        self.assertEqual(i18n.normalize_language("fr"), "en")
        self.assertEqual(i18n.normalize_language("pt"), "pt_BR")
        self.assertEqual(i18n.normalize_language("pt-BR"), "pt_BR")
        self.assertEqual(i18n.normalize_language("pt_BR"), "pt_BR")

        self.assertEqual(
            i18n.tr("sidebar.new_folder_in_tooltip", language="en", name="Math"),
            'New folder in "Math" (Ctrl+Shift+N)',
        )
        self.assertEqual(
            i18n.tr("sidebar.new_folder_in_tooltip", language="pt_BR", name="Math"),
            'Nova pasta em "Math" (Ctrl+Shift+N)',
        )

    def test_study_stats_i18n_keys_and_no_pt_leak_in_en(self) -> None:
        required_keys = (
            "calendar.mode.calendar",
            "calendar.mode.stats",
            "palette.cmd.study_stats",
            "stats.period.7d",
            "stats.period.30d",
            "stats.period.all",
            "stats.heatmap.all",
            "stats.heatmap.focus",
            "stats.heatmap.reviews",
            "stats.kpi.focus",
            "stats.kpi.reviews",
            "stats.kpi.accuracy",
            "stats.kpi.streak",
            "stats.section.heatmap",
            "stats.section.subjects",
            "stats.section.decks",
            "stats.section.forecast",
            "stats.overdue",
            "stats.today",
            "stats.general",
            "stats.page_title",
            "stats.readiness.kicker",
            "stats.readiness.word",
            "stats.readiness.above",
            "stats.readiness.on",
            "stats.readiness.below",
            "stats.readiness.empty",
            "stats.cta.review",
            "stats.cta.caught_up",
            "stats.cta.pace",
            "stats.kpi.done_today",
            "stats.kpi.best_short",
            "stats.kpi.active_time",
            "stats.section.consistency",
            "stats.consistency.week_progress",
            "stats.weekday.lower.0",
            "stats.weekday.lower.6",
            "stats.section.upcoming",
            "stats.forecast.summary_with_peak",
            "stats.forecast.summary_no_peak",
            "stats.forecast.summary_empty",
            "stats.section.decks_upper",
            "stats.section.subjects_upper",
            "stats.deck.recall_suffix",
            "stats.due_suffix_short",
            "stats.footer.saved_locally",
        )
        pt_markers = (
            "estatísticas",
            "calendário",
            "sequência",
            "atrasados",
            "revisões",
            "matéria",
            "baralho",
            "hoje",
            "prontidão",
            "acerto",
            "constância",
            "salvo localmente",
        )
        for key in required_keys:
            en_val = i18n.tr(key, language=i18n.LANG_EN)
            pt_val = i18n.tr(key, language=i18n.LANG_PT_BR)
            self.assertNotEqual(en_val, key)
            self.assertNotEqual(pt_val, key)
            en_low = en_val.casefold()
            for marker in pt_markers:
                self.assertNotIn(marker, en_low, msg=f"PT-BR leak '{marker}' in EN key '{key}': {en_val!r}")
            self.assertNotIn("due", pt_val.casefold(), msg=f"EN leak 'due' in PT-BR key '{key}': {pt_val!r}")

        from datetime import date

        sample_day = date(2027, 1, 12)
        self.assertEqual(i18n.format_short_date(sample_day, language=i18n.LANG_EN), "Jan 12")
        self.assertEqual(i18n.format_short_date(sample_day, language=i18n.LANG_PT_BR), "12/01")

    def test_flashcards_study_and_editor_i18n_keys_no_pt_leak_in_en(self) -> None:
        required_keys = (
            "flashcards.study.remaining_one",
            "flashcards.study.remaining_other",
            "flashcards.study.more_tooltip",
            "flashcards.study.edit_tooltip",
            "flashcards.study.delete_card",
            "flashcards.study.delete_card_title",
            "flashcards.study.delete_card_confirm",
            "flashcards.study.delete_confirm_btn",
            "flashcards.study.show_answer_label",
            "flashcards.study.key_space",
            "flashcards.study.difficult_title",
            "flashcards.rate.again",
            "flashcards.rate.hard",
            "flashcards.rate.good",
            "flashcards.rate.easy",
            "flashcards.rate.tooltip",
            "flashcards.card.edit_title",
            "flashcards.card.new_title",
            "flashcards.card.quick_title",
            "flashcards.card.mode_edit",
            "flashcards.card.mode_preview",
            "flashcards.card.deck_label",
            "flashcards.card.in_deck",
            "flashcards.card.front_header",
            "flashcards.card.back_header",
            "flashcards.card.image_btn",
            "flashcards.card.swap_tooltip",
            "flashcards.card.tags_label",
            "flashcards.card.tags_placeholder",
            "flashcards.card.shortcuts_hint",
            "flashcards.card.cancel",
            "flashcards.card.save",
            "flashcards.card.add",
            "flashcards.card.create_card",
        )
        pt_markers = (
            "editar",
            "baralho",
            "frente",
            "verso",
            "imagem",
            "inverter",
            "cancelar",
            "salvar",
            "excluir",
            "errei",
            "difícil",
            "fácil",
            "espaço",
            "restante",
            "atalho",
        )
        for key in required_keys:
            en_val = i18n.tr(key, language=i18n.LANG_EN)
            pt_val = i18n.tr(key, language=i18n.LANG_PT_BR)
            self.assertNotEqual(en_val, key)
            self.assertNotEqual(pt_val, key)
            en_low = en_val.casefold()
            for marker in pt_markers:
                self.assertNotIn(
                    marker,
                    en_low,
                    msg=f"PT-BR leak '{marker}' in EN key '{key}': {en_val!r}",
                )

    def test_today_onboarding_and_profile_i18n_keys_no_pt_leak_or_location_in_en(self) -> None:
        today_keys = [
            key
            for key in i18n.TRANSLATIONS[i18n.LANG_EN]
            if key.startswith(("today.", "onboarding.", "settings.profile."))
            or key in ("nav.today", "nav.today_tooltip", "settings.tab.profile", "settings.section.profile_goals")
        ]
        self.assertGreaterEqual(len(today_keys), 45)
        pt_markers = (
            "bom dia",
            "boa tarde",
            "boa noite",
            "hoje",
            "sequência",
            "revisão",
            "baralho",
            "tarefa",
            "rascunho",
            "caderno",
            "configurações",
            "pular",
            "começar",
            "perfil",
            "metas",
            "concurso",
        )
        forbidden_sample_tokens = ("lucas", "ufms", "campo grande", "dourados", "mato grosso")
        for key in today_keys:
            en_val = i18n.tr(key, language=i18n.LANG_EN)
            pt_val = i18n.tr(key, language=i18n.LANG_PT_BR)
            self.assertNotEqual(en_val, key)
            self.assertNotEqual(pt_val, key)
            en_low = en_val.casefold()
            pt_low = pt_val.casefold()
            for marker in pt_markers:
                self.assertNotIn(
                    marker,
                    en_low,
                    msg=f"PT-BR leak '{marker}' in EN key '{key}': {en_val!r}",
                )
            for sample in forbidden_sample_tokens:
                self.assertNotIn(sample, en_low, msg=f"Hardcoded sample '{sample}' in EN '{key}'")
                self.assertNotIn(sample, pt_low, msg=f"Hardcoded sample '{sample}' in PT '{key}'")

    def test_editor_placeholder_i18n_and_retranslate(self) -> None:
        from mdnotes.editor import WEB_DIR, EditorView

        css_path = (WEB_DIR / "editor.css").resolve()
        css_text = css_path.read_text(encoding="utf-8")
        self.assertIn("var(--editor-placeholder", css_text)
        self.assertNotIn("Comece a escrever ou digite / para comandos", css_text)

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            en_payload = EditorView.editor_i18n_payload()
            self.assertEqual(en_payload["lang"], "en")
            self.assertEqual(en_payload["placeholder"], "Start writing or type / for commands…")
            self.assertEqual(en_payload["sourcePlaceholder"], "Write plain Markdown…")
            self.assertEqual(en_payload["emptyMessage"], "No note open")
            self.assertNotIn("Comece", en_payload["placeholder"])

            i18n.set_language(i18n.LANG_PT_BR)
            pt_payload = EditorView.editor_i18n_payload()
            self.assertEqual(pt_payload["lang"], "pt-BR")
            self.assertEqual(
                pt_payload["placeholder"], "Comece a escrever ou digite / para comandos…"
            )
            self.assertEqual(pt_payload["sourcePlaceholder"], "Escreva em Markdown puro…")
            self.assertEqual(pt_payload["emptyMessage"], "Nenhuma nota aberta")
        finally:
            i18n.set_language(prev_lang)

    def test_editor_slash_command_menu_i18n_and_filtering(self) -> None:
        from mdnotes.editor import EditorView

        slash_ids = (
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
        pt_leaks = ("Título", "Lista", "Citação", "Bloco", "Tabela", "Divisor", "Cabeçalho")

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            en_slash = EditorView.editor_i18n_payload()["slash"]
            self.assertEqual(set(en_slash.keys()), set(slash_ids))
            self.assertEqual(en_slash["h1"]["label"], "Heading 1")
            self.assertEqual(en_slash["bullet"]["label"], "Bulleted list")
            self.assertEqual(en_slash["task"]["label"], "Task list")
            self.assertEqual(en_slash["quote"]["label"], "Quote")
            self.assertEqual(en_slash["code"]["label"], "Code block")
            self.assertEqual(en_slash["table"]["label"], "Table")
            self.assertEqual(en_slash["hr"]["label"], "Divider")
            for item in en_slash.values():
                for leak in pt_leaks:
                    self.assertNotIn(leak, item["label"])
                    self.assertNotIn(leak, item["desc"])

            i18n.set_language(i18n.LANG_PT_BR)
            pt_slash = EditorView.editor_i18n_payload()["slash"]
            self.assertEqual(set(pt_slash.keys()), set(slash_ids))
            self.assertEqual(pt_slash["h1"]["label"], "Título 1")
            self.assertEqual(pt_slash["bullet"]["label"], "Lista com marcadores")
            self.assertEqual(pt_slash["task"]["label"], "Lista de tarefas")
            self.assertEqual(pt_slash["quote"]["label"], "Citação")
            self.assertEqual(pt_slash["code"]["label"], "Bloco de código")
            self.assertEqual(pt_slash["table"]["label"], "Tabela")
            self.assertEqual(pt_slash["hr"]["label"], "Divisor")
        finally:
            i18n.set_language(prev_lang)


class I18nSettingsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)

    def tearDown(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)

    def test_language_switcher_updates_ui_live_and_persists_in_qsettings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = str(Path(tmp) / "i18n_prefs.ini")
            settings = QSettings(settings_path, QSettings.Format.IniFormat)

            win = MainWindow(settings=settings)
            win.resize(1100, 720)
            win.show()
            self._app.processEvents()

            # 1. Idioma padrão inicial é Inglês ("en")
            self.assertEqual(win.language, "en")
            self.assertEqual(win.notes_tab_btn.text(), "notes")
            self.assertEqual(win.calendar_tab_btn.text(), "calendar")
            self.assertEqual(win.flashcards_tab_btn.text(), "flashcards")
            self.assertEqual(win.create_card_btn.text(), "")
            self.assertIn("Create flashcard", win.create_card_btn.toolTip())
            self.assertEqual(win.command_bar.main_btn.text(), "Search notes…")
            self.assertIn("Quick switcher", win.command_bar.main_btn.toolTip())
            self.assertEqual(win.sidebar.new_note_action.text(), "New note")
            self.assertEqual(win.sidebar.new_drawing_action.text(), "New drawing")
            self.assertEqual(win.sidebar.new_infinite_action.text(), "Infinite canvas")
            self.assertEqual(win.right_sidebar.tasks_title.text(), "Tasks")
            self.assertEqual(win.calendar_view.today_btn.text(), "Today")
            self.assertEqual(win.calendar_view.month_stats_badge.text(), "no tasks")
            self.assertEqual(
                [lbl.text() for lbl in win.calendar_view._weekday_labels],
                ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
            )
            self.assertEqual(
                win.calendar_view.day_task_input.placeholderText(), "Add task… (Enter)"
            )
            self.assertTrue(win.calendar_view.day_subtitle_label.text().startswith("Today · "))
            self.assertEqual(win.flashcards_view.new_deck_action.text(), "New deck")
            self.assertEqual(
                [
                    win.flashcards_view.deck_table.horizontalHeaderItem(c).text()
                    for c in range(6)
                ],
                ["deck", "new", "learning", "review", "total", "actions"],
            )

            # Abre SettingsDialog e confirma estado inicial em inglês
            win.open_settings()
            self._app.processEvents()
            dlg = win._settings_overlay
            self.assertTrue(dlg.is_open)
            self.assertEqual(dlg.title_label.text(), "Settings")
            self.assertEqual(dlg.tab_buttons[SETTINGS_TAB_GENERAL].text(), "General")
            self.assertEqual(dlg.tab_buttons[SETTINGS_TAB_SHORTCUTS].text(), "Shortcuts")
            self.assertTrue(dlg.language_buttons[i18n.LANG_EN].isChecked())
            self.assertFalse(dlg.language_buttons[i18n.LANG_PT_BR].isChecked())
            # Nenhum corte nos rótulos English | Português
            for lang_code, btn in dlg.language_buttons.items():
                self.assertGreaterEqual(
                    btn.width(),
                    btn.sizeHint().width(),
                    msg=f"Botão de idioma '{lang_code}' cortado: width={btn.width()} < sizeHint={btn.sizeHint().width()}",
                )
            self.assertTrue(dlg.cursor_preview.preview_text().startswith("Preview · "))

            # Tooltips e navegação da DrawingView em inglês
            dv = win.drawing_view
            self.assertEqual(dv.pen_btn.toolTip(), "Pen (P / B)")
            self.assertEqual(dv.eraser_btn.toolTip(), "Eraser (E)")
            self.assertEqual(dv.undo_btn.toolTip(), "Undo (Ctrl+Z)")
            self.assertEqual(dv.page_label.text(), "1 / 1")
            self.assertIn("Page 1 of 1", dv.page_label.toolTip())
            self.assertGreaterEqual(dv.page_label.minimumWidth(), 40)
            self.assertFalse(hasattr(dv, "export_pdf_btn"))
            self.assertIn("Export note", win.export_btn.toolTip())
            dv._sync_mode_ui()
            self.assertEqual(dv.reset_zoom_btn.toolTip(), "Reset zoom (Ctrl+0)")
            self.assertNotIn("  (", dv.reset_zoom_btn.toolTip())
            self.assertEqual(dv.pdf_nav_drawer.thumbs_tab_btn.text(), "Thumbnails")
            self.assertEqual(dv.pdf_nav_drawer.toc_tab_btn.text(), "Outline")
            self.assertEqual(dv.pdf_nav_drawer.close_btn.toolTip(), "Close panel")

            # Popover da caneta em inglês
            pp = dv.pen_popover
            self.assertEqual(pp._title_label.text(), "Pen")
            self.assertEqual(pp.reset_btn.text(), "Reset")
            self.assertEqual(pp._width_label.text(), "Thickness")
            self.assertEqual(pp._sensitivity_label.text(), "Pressure sensitivity")
            self.assertEqual(pp._curve_label.text(), "Pressure curve")
            self.assertEqual(
                [lbl.text() for lbl in pp._curve_hint_labels],
                ["Soft", "Neutral", "Firm"],
            )
            self.assertEqual(pp._smoothing_label.text(), "Stabilization")
            self.assertEqual(
                [pp.smoothing_preset_btns[k].text() for k in ("Baixa", "Média", "Alta")],
                ["Low", "Medium", "High"],
            )
            self.assertEqual(pp._shape_snap_title_label.text(), "Auto-snap shapes")
            self.assertEqual(pp._shape_snap_hint_label.text(), "Hold tip at the end of a stroke")
            self.assertEqual(pp._scribble_erase_title_label.text(), "Scratch to erase")
            self.assertEqual(pp._scribble_erase_hint_label.text(), "Scribble zigzag over strokes")
            self.assertEqual(pp._side_button_title_label.text(), "Side button as eraser")
            self.assertEqual(pp._side_button_hint_label.text(), "Hold stylus button to erase")

            # 2. Alterna para Português no SettingsDialog -> atualização imediata em toda a UI
            dlg.language_buttons[i18n.LANG_PT_BR].click()
            self._app.processEvents()

            self.assertEqual(win.language, "pt_BR")
            self.assertEqual(settings.value(i18n.SETTINGS_LANGUAGE_KEY, "", str), "pt_BR")
            self.assertEqual(dlg.title_label.text(), "Configurações")
            self.assertEqual(dlg.tab_buttons[SETTINGS_TAB_GENERAL].text(), "Geral")
            self.assertEqual(dlg.tab_buttons[SETTINGS_TAB_SHORTCUTS].text(), "Atalhos")
            self.assertTrue(dlg.cursor_preview.preview_text().startswith("Prévia · "))
            self.assertEqual(win.notes_tab_btn.text(), "notas")
            self.assertEqual(win.calendar_tab_btn.text(), "calendário")
            self.assertEqual(win.create_card_btn.text(), "")
            self.assertIn("Criar flashcard", win.create_card_btn.toolTip())
            self.assertEqual(win.command_bar.main_btn.text(), "Buscar notas…")
            self.assertEqual(win.sidebar.new_note_action.text(), "Nova nota")
            self.assertEqual(win.sidebar.new_drawing_action.text(), "Novo desenho")
            self.assertEqual(win.sidebar.new_infinite_action.text(), "Quadro infinito")
            self.assertEqual(win.right_sidebar.tasks_title.text(), "Tarefas")
            self.assertEqual(win.calendar_view.today_btn.text(), "Hoje")
            self.assertEqual(win.calendar_view.month_stats_badge.text(), "sem tarefas")
            self.assertEqual(
                [lbl.text() for lbl in win.calendar_view._weekday_labels],
                ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"],
            )
            self.assertEqual(
                win.calendar_view.day_task_input.placeholderText(), "Marcar tarefa… (Enter)"
            )
            self.assertTrue(win.calendar_view.day_subtitle_label.text().startswith("Hoje · "))
            self.assertEqual(win.flashcards_view.new_deck_action.text(), "Novo baralho")
            self.assertEqual(
                [
                    win.flashcards_view.deck_table.horizontalHeaderItem(c).text()
                    for c in range(6)
                ],
                ["baralho", "novos", "aprender", "revisar", "total", "ações"],
            )
            self.assertEqual(dv.page_popover._title_label.text(), "Página")
            self.assertEqual(dv.page_popover.pattern_btns["plain"].text(), "Lisa")
            self.assertEqual(dv.pdf_nav_drawer.thumbs_tab_btn.text(), "Miniaturas")
            self.assertEqual(dv.pdf_nav_drawer.toc_tab_btn.text(), "Sumário")
            self.assertEqual(dv.pdf_nav_drawer.close_btn.toolTip(), "Fechar painel")
            dv._sync_mode_ui()
            self.assertEqual(dv.reset_zoom_btn.toolTip(), "Resetar zoom (Ctrl+0)")
            self.assertNotIn("  (", dv.reset_zoom_btn.toolTip())
            self.assertEqual(pp._title_label.text(), "Caneta")
            self.assertEqual(pp.reset_btn.text(), "Padrão")
            self.assertEqual(pp._width_label.text(), "Espessura")
            self.assertEqual(pp._sensitivity_label.text(), "Sensibilidade à pressão")
            self.assertEqual(pp._curve_label.text(), "Curva de pressão")
            self.assertEqual(
                [lbl.text() for lbl in pp._curve_hint_labels],
                ["Macia", "Neutra", "Firme"],
            )
            self.assertEqual(pp._smoothing_label.text(), "Estabilização")
            self.assertEqual(
                [pp.smoothing_preset_btns[k].text() for k in ("Baixa", "Média", "Alta")],
                ["Baixa", "Média", "Alta"],
            )
            self.assertEqual(pp._shape_snap_title_label.text(), "Ajuste automático de formas")
            self.assertEqual(pp._shape_snap_hint_label.text(), "Segurar a ponta ao final do traço")
            self.assertEqual(pp._scribble_erase_title_label.text(), "Riscar para apagar")
            self.assertEqual(pp._scribble_erase_hint_label.text(), "Rabiscar em zigue-zague sobre traços")
            self.assertEqual(pp._side_button_title_label.text(), "Botão lateral como borracha")
            self.assertEqual(pp._side_button_hint_label.text(), "Segurar botão da caneta para apagar")
            self.assertIn("Caneta", dv.pen_btn.toolTip())
            self.assertIn("Borracha", dv.eraser_btn.toolTip())
            self.assertIn("Desfazer", dv.undo_btn.toolTip())
            self.assertEqual(dv.page_label.text(), "1 / 1")
            self.assertIn("Página 1 de 1", dv.page_label.toolTip())

            # 3. Nova instância de MainWindow restaura "pt_BR" de QSettings
            win.close()
            win.deleteLater()
            self._app.processEvents()

            settings2 = QSettings(settings_path, QSettings.Format.IniFormat)
            win2 = MainWindow(settings=settings2)
            self.assertEqual(win2.language, "pt_BR")
            self.assertEqual(win2.notes_tab_btn.text(), "notas")
            self.assertEqual(win2.sidebar.new_note_action.text(), "Nova nota")
            self.assertEqual(win2.drawing_view.pen_popover._title_label.text(), "Caneta")

            # 4. Alterna de volta para English
            win2.open_settings()
            self._app.processEvents()
            win2._settings_overlay.language_buttons[i18n.LANG_EN].click()
            self._app.processEvents()
            self.assertEqual(win2.language, "en")
            self.assertEqual(settings2.value(i18n.SETTINGS_LANGUAGE_KEY, "", str), "en")
            self.assertEqual(win2.notes_tab_btn.text(), "notes")
            self.assertEqual(win2.drawing_view.page_popover._title_label.text(), "Page")
            self.assertEqual(win2.drawing_view.page_popover.pattern_btns["plain"].text(), "Blank")
            self.assertEqual(win2.drawing_view.pen_popover._title_label.text(), "Pen")
            self.assertEqual(win2.drawing_view.pen_popover.reset_btn.text(), "Reset")
            self.assertEqual(win2.drawing_view.page_label.text(), "1 / 1")
            self.assertIn("Page 1 of 1", win2.drawing_view.page_label.toolTip())

            win2.close()
            win2.deleteLater()
            self._app.processEvents()

    def test_right_sidebar_toggle_and_neighbor_tooltips_i18n(self) -> None:
        """Tooltip do toggle da barra lateral direita e vizinhos não vazam pt_BR em inglês."""
        from mdnotes.tooltip import split_tooltip_shortcut
        from mdnotes.window import MainWindow

        pt_leaks = ("Recolher", "Expandir", "barra lateral", "Tarefas", " ou ")

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = str(Path(tmp) / "tooltip_i18n.ini")
            settings = QSettings(settings_path, QSettings.Format.IniFormat)
            win = MainWindow(settings=settings)
            win.resize(1100, 720)
            win.show()
            self._app.processEvents()

            try:
                # 1. Em inglês: barra direita expandida
                self.assertEqual(win.language, i18n.LANG_EN)
                self.assertFalse(win.right_sidebar.isHidden())
                tip_expanded_en = win.right_toggle_btn.toolTip()
                label_en, shortcut_en = split_tooltip_shortcut(tip_expanded_en)
                self.assertIn("Collapse", label_en)
                self.assertEqual(shortcut_en, "Ctrl+Shift+\\ or Ctrl+Alt+B")
                for leaked in pt_leaks:
                    self.assertNotIn(leaked, tip_expanded_en)
                    self.assertNotIn(leaked, shortcut_en)

                # Vizinhos da topbar e painel direito em inglês
                self.assertIn("Toggle left sidebar", win.toggle_btn.toolTip())
                self.assertIn("Split view", win.split_btn.toolTip())
                self.assertNotIn("Som do Pomodoro", win.right_sidebar.sound_toggle_btn.toolTip())
                self.assertEqual(win.right_sidebar.reset_btn.toolTip(), "Reset timer")
                self.assertEqual(win.right_sidebar.add_task_btn.toolTip(), "Add task")

                # 2. Em inglês: recolhe a barra direita -> estado Expand também em inglês
                win.right_toggle_btn.click()
                self._app.processEvents()
                self.assertTrue(win.right_sidebar.isHidden())
                tip_collapsed_en = win.right_toggle_btn.toolTip()
                label_col_en, shortcut_col_en = split_tooltip_shortcut(tip_collapsed_en)
                self.assertIn("Expand", label_col_en)
                self.assertEqual(shortcut_col_en, "Ctrl+Shift+\\ or Ctrl+Alt+B")
                for leaked in pt_leaks:
                    self.assertNotIn(leaked, tip_collapsed_en)
                    self.assertNotIn(leaked, shortcut_col_en)

                # 3. Troca ao vivo para pt_BR via set_language / retranslate_ui
                win.set_language(i18n.LANG_PT_BR)
                self._app.processEvents()
                tip_collapsed_pt = win.right_toggle_btn.toolTip()
                label_col_pt, shortcut_col_pt = split_tooltip_shortcut(tip_collapsed_pt)
                self.assertIn("Expandir barra lateral direita", label_col_pt)
                self.assertIn("Pomodoro e Tarefas", label_col_pt)
                self.assertEqual(shortcut_col_pt, "Ctrl+Shift+\\ ou Ctrl+Alt+B")
                self.assertIn("Mostrar/ocultar barra lateral", win.toggle_btn.toolTip())
                self.assertEqual(win.right_sidebar.reset_btn.toolTip(), "Reiniciar timer")
                self.assertEqual(win.right_sidebar.add_task_btn.toolTip(), "Adicionar tarefa")

                # Expande em pt_BR -> muda para Recolher mantendo conector "ou"
                win.right_toggle_btn.click()
                self._app.processEvents()
                self.assertFalse(win.right_sidebar.isHidden())
                tip_expanded_pt = win.right_toggle_btn.toolTip()
                label_exp_pt, shortcut_exp_pt = split_tooltip_shortcut(tip_expanded_pt)
                self.assertIn("Recolher barra lateral direita", label_exp_pt)
                self.assertEqual(shortcut_exp_pt, "Ctrl+Shift+\\ ou Ctrl+Alt+B")
            finally:
                win.close()
                win.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
