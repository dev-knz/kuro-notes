"""Testes para migração de QSettings, temas, barra lateral, Pomodoro, tarefas e calendário."""

from __future__ import annotations

import contextlib
import gc
import io
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from mdnotes import __app_name__, __version__, storage, theme
from mdnotes.app import build_arg_parser, main, migrate_legacy_settings, open_startup_target
from mdnotes.calendar_view import CalendarView
from mdnotes.right_sidebar import (
    MODE_FOCUS,
    MODE_LONG_BREAK,
    MODE_SHORT_BREAK,
    TOOL_CALCULATOR,
    TOOL_POMODORO,
    TOOL_TASKS,
    RightSidebar,
)
from mdnotes.sidebar import PATH_ROLE, Sidebar
from mdnotes.tasks import TaskStore, format_day_heading, format_short_date_badge, normalize_iso_date


class AppAndUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._widgets: list[QWidget] = []

    def tearDown(self) -> None:
        for w in self._widgets:
            w.close()
            w.deleteLater()
        self._widgets.clear()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def _track(self, widget: QWidget):
        self._widgets.append(widget)
        return widget

    def test_migrate_legacy_settings(self) -> None:
        legacy_ini = self.root / "legacy.ini"
        target_ini = self.root / "target.ini"

        legacy = QSettings(str(legacy_ini), QSettings.Format.IniFormat)
        legacy.setValue("theme", "dark")
        legacy.setValue("sortOrder", "recent")
        legacy.sync()

        target = QSettings(str(target_ini), QSettings.Format.IniFormat)
        migrated = migrate_legacy_settings(target=target, legacy=legacy)
        self.assertTrue(migrated)
        self.assertEqual(target.value("theme"), "dark")
        self.assertEqual(target.value("sortOrder"), "recent")

        # Segunda chamada não deve sobrescrever configurações já migradas
        legacy.setValue("theme", "light")
        self.assertFalse(migrate_legacy_settings(target=target, legacy=legacy))
        self.assertEqual(target.value("theme"), "dark")

    def test_theme_palettes_and_stylesheet(self) -> None:
        light = theme.palette(theme.LIGHT)
        self.assertEqual(light.sidebar_bg, "#F0EEE8")
        self.assertEqual(light.editor_bg, "#f7f6f2")
        self.assertEqual(light.input_bg, "#ffffff")
        self.assertEqual(light.text_strong, "#181A1F")
        self.assertEqual(light.accent, "#2B5B84")
        self.assertEqual(light.border, "#DCD9D0")

        dark = theme.palette(theme.DARK)
        self.assertEqual(dark.sidebar_bg, "#181a1f")
        self.assertEqual(dark.editor_bg, "#1e2128")
        self.assertEqual(dark.input_bg, "#262a33")
        self.assertEqual(dark.border, "#2e3340")
        self.assertEqual(dark.text, "#e6e9ef")
        self.assertEqual(dark.muted, "#9aa3b2")

        for name in (theme.LIGHT, theme.DARK):
            p = theme.palette(name)
            qss = theme.stylesheet(p)
            self.assertIn("QTreeWidget#NoteTree", qss)
            self.assertIn("QLabel#StatsLabel", qss)
            self.assertIn("QFrame#RightSidebar", qss)
            self.assertIn("QListWidget#TaskList", qss)
            self.assertIn("QFrame#ViewTabBar", qss)
            view_tab_checked = qss.split("QPushButton#ViewTabBtn:checked {", 1)[1].split("}", 1)[0]
            doc_tab_base = qss.split("QFrame#DocumentTab {", 1)[1].split("}", 1)[0]
            doc_tab_active = qss.split('QFrame#DocumentTab[active="true"] {', 1)[1].split("}", 1)[0]
            tree_selected = qss.split(
                "QTreeWidget#NoteTree::item:selected,", 1
            )[1].split("}", 1)[0]
            self.assertNotIn("border-top:", view_tab_checked)
            self.assertIn("border-radius: 6px;", doc_tab_base)
            self.assertNotIn("border-bottom:", doc_tab_base)
            self.assertNotIn("border-right:", doc_tab_base)
            self.assertIn("border-radius: 6px;", doc_tab_active)
            self.assertIn("border: 1px solid ", doc_tab_active)
            self.assertNotIn("border-bottom:", doc_tab_active)
            self.assertNotIn("border-left:", doc_tab_active)
            self.assertNotIn("border-right:", doc_tab_active)
            self.assertNotIn("border-left:", tree_selected)
            self.assertIn("QWidget#CalendarView", qss)
            self.assertIn("QFrame#CalendarGridCard", qss)
            self.assertIn("QFrame#CalendarDayPanel", qss)
            self.assertIn("QLabel#TaskDateBadge", qss)
            self.assertIn("QFrame#CalcCard", qss)
            self.assertIn("QLineEdit#CalcDisplay", qss)
            self.assertIn("QPushButton#CalcBaseBtn", qss)
            self.assertIn("QPushButton#CalcHistoryItem", qss)
            calc_section = qss.split("Mini Calculadora de Estudos", 1)[1].split(
                "Aba de Calendário", 1
            )[0]
            self.assertNotIn(p.danger, calc_section)

    def test_sidebar_hoists_pinned_notes_above_subfolders(self) -> None:
        sub = storage.create_subfolder(self.root, "AlphaPasta")
        storage.create_note(self.root, "ZetaNota")
        n_sub_pinned = storage.create_note(sub, "Importante")

        sidebar = self._track(Sidebar())
        sidebar.set_folder(self.root)
        sidebar.set_pinned({n_sub_pinned})
        notes = storage.list_notes(self.root, pinned={n_sub_pinned})
        sidebar.set_notes(notes, n_sub_pinned)

        root_item = sidebar.tree.invisibleRootItem()
        self.assertGreaterEqual(root_item.childCount(), 3)
        # O primeiro item no topo absoluto da árvore deve ser a nota fixada
        first_child = root_item.child(0)
        self.assertEqual(Path(first_child.data(0, PATH_ROLE)), n_sub_pinned)
        self.assertIn("Importante", first_child.text(0))
        self.assertIn("AlphaPasta", first_child.text(0))

    def test_right_sidebar_pomodoro_timer_and_cycles(self) -> None:
        settings_ini = self.root / "right_pomo.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        panel = self._track(RightSidebar(settings=settings))
        panel.apply_theme(theme.palette(theme.LIGHT))
        self.assertEqual(panel.pomodoro_mode, MODE_FOCUS)
        self.assertEqual(panel.format_remaining_time(), "25:00")
        self.assertFalse(panel.is_pomodoro_running)

        # Ajustar minutos persiste a duração
        panel.adjust_pomodoro_minutes(+5)
        self.assertEqual(panel.format_remaining_time(), "30:00")

        # Iniciar, simular tick e pausar
        panel.start_pomodoro()
        self.assertTrue(panel.is_pomodoro_running)
        panel._on_tick()
        self.assertEqual(panel.remaining_seconds, 30 * 60 - 1)
        panel.pause_pomodoro()
        self.assertFalse(panel.is_pomodoro_running)

        # Concluir 4 ciclos de foco deve alternar para pausa curta (1..3) e pausa longa no 4º
        for expected_cycle in range(1, 5):
            panel.set_pomodoro_mode(MODE_FOCUS)
            panel._remaining_seconds = 1
            panel._on_tick()
            self.assertEqual(panel.completed_cycles, expected_cycle)
            expected_next = MODE_LONG_BREAK if expected_cycle == 4 else MODE_SHORT_BREAK
            self.assertEqual(panel.pomodoro_mode, expected_next)

        panel.reset_pomodoro_cycles()
        self.assertEqual(panel.completed_cycles, 0)

    def test_right_sidebar_task_list_crud_and_persistence(self) -> None:
        settings_ini = self.root / "right_tasks.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        panel = self._track(RightSidebar(settings=settings))
        t1 = panel.add_task("Estudar Markdown")
        t2 = panel.add_task("Revisar código")
        self.assertIsNotNone(t1)
        self.assertIsNotNone(t2)
        self.assertEqual(len(panel.tasks()), 2)
        self.assertEqual(panel.tasks_badge.text(), "0/2")

        # Concluir primeira tarefa e renomear segunda
        panel.toggle_task(t1["id"])
        panel.rename_task(t2["id"], "Revisar PR")
        self.assertEqual(panel.tasks_badge.text(), "1/2")

        # Recarregar em nova instância de RightSidebar deve restaurar estado salvo
        panel2 = self._track(RightSidebar(settings=settings))
        loaded = panel2.tasks()
        self.assertEqual(len(loaded), 2)
        by_id = {t["id"]: t for t in loaded}
        self.assertTrue(by_id[t1["id"]]["done"])
        self.assertEqual(by_id[t2["id"]]["text"], "Revisar PR")

        # Limpar tarefas concluídas
        panel2.clear_completed_tasks()
        self.assertEqual(len(panel2.tasks()), 1)
        self.assertEqual(panel2.tasks()[0]["id"], t2["id"])

        # Excluir tarefa restante
        panel2.delete_task(t2["id"])
        self.assertEqual(panel2.tasks(), [])

    def test_task_store_dates_and_formatting(self) -> None:
        settings_ini = self.root / "task_store_dates.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        self.assertEqual(normalize_iso_date("2026-12-01"), "2026-12-01")
        self.assertEqual(normalize_iso_date(QDate(2026, 12, 1)), "2026-12-01")
        self.assertIsNone(normalize_iso_date("invalida"))
        self.assertIsNone(normalize_iso_date(""))

        ref = QDate(2026, 12, 1)
        self.assertEqual(format_short_date_badge("2026-12-01", today=ref), "Today")
        self.assertEqual(format_short_date_badge("2026-12-02", today=ref), "Tomorrow")
        self.assertEqual(format_short_date_badge("2026-11-30", today=ref), "Yesterday")
        self.assertEqual(format_short_date_badge("2026-12-15", today=ref), "15 Dec")
        self.assertEqual(format_day_heading(QDate(2026, 12, 1)), "Tuesday, December 1")
        self.assertEqual(
            format_day_heading(QDate(2026, 12, 1), language="pt_BR"),
            "Terça, 1 de dezembro",
        )

        store = TaskStore(settings=settings)
        t_undated = store.add_task("Tarefa solta")
        t_day1 = store.add_task("Reunião", date="2026-12-10")
        t_day2 = store.add_task("Entrega", date="2026-12-11")
        self.assertEqual(len(store.undated_tasks()), 1)
        self.assertEqual(len(store.tasks_for_date("2026-12-10")), 1)
        self.assertEqual(t_undated["date"], None)
        self.assertEqual(t_day1["date"], "2026-12-10")

        # Concluir tarefas de dias diferentes e limpar somente um dia
        store.toggle_task(t_day1["id"])
        store.toggle_task(t_day2["id"])
        removed = store.clear_completed_tasks(date="2026-12-10")
        self.assertEqual(removed, 1)
        self.assertEqual(store.tasks_for_date("2026-12-10"), [])
        self.assertEqual(len(store.tasks_for_date("2026-12-11")), 1)

        # Persistência entre recargas
        store2 = TaskStore(settings=settings)
        self.assertEqual(len(store2.tasks()), 2)
        self.assertEqual(store2.tasks_for_date("2026-12-11")[0]["text"], "Entrega")

    def test_calendar_view_navigation_day_tasks_and_themes(self) -> None:
        settings_ini = self.root / "calendar_view.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)
        store = TaskStore(settings=settings)

        cal = self._track(CalendarView(settings=settings, task_store=store))
        cal.resize(920, 620)
        cal.apply_theme(theme.palette(theme.LIGHT))

        # Selecionar data específica e navegar entre meses
        cal.select_date(QDate(2026, 12, 15))
        self.assertEqual(cal.displayed_year, 2026)
        self.assertEqual(cal.displayed_month, 12)
        self.assertEqual(cal.month_label.text(), "December 2026")
        self.assertEqual(cal.selected_iso_date, "2026-12-15")

        cal.next_month()
        self.assertEqual((cal.displayed_year, cal.displayed_month), (2027, 1))
        self.assertEqual(cal.month_label.text(), "January 2027")
        cal.prev_month()
        self.assertEqual((cal.displayed_year, cal.displayed_month), (2026, 12))

        # Marcar várias tarefas no dia selecionado (incluindo overflow na célula)
        t1 = cal.add_task_for_selected_date("Planejar sprint")
        t2 = cal.add_task_for_selected_date("Escrever documentação")
        cal.add_task_for_selected_date("Revisar testes")
        t4 = cal.add_task_for_selected_date("Publicar release")
        self.assertEqual(cal.day_badge.text(), "0/4")
        self.assertEqual(cal.day_task_list.count(), 4)
        self.assertEqual(cal.month_stats_badge.text(), "0/4 tasks")

        # Concluir e renomear tarefa no dia
        cal.toggle_task(t1["id"])
        cal.rename_task(t2["id"], "Atualizar README")
        self.assertEqual(cal.day_badge.text(), "1/4")
        self.assertEqual(cal.month_stats_badge.text(), "1/4 tasks")

        # Reagendar tarefa para outro dia
        cal.reschedule_task(t4["id"], QDate(2026, 12, 20))
        self.assertEqual(len(cal.tasks_for_date("2026-12-15")), 3)
        self.assertEqual(len(cal.tasks_for_date("2026-12-20")), 1)
        self.assertEqual(cal.day_badge.text(), "1/3")

        # Renderizar offscreen em ambos os temas garante que paintEvent funciona sem erros
        cal.grab()
        cal.apply_theme(theme.palette(theme.DARK))
        cal.grab()

        # Limpar concluídas apenas do dia selecionado
        cal.clear_completed_for_selected_date()
        self.assertEqual(len(cal.tasks_for_date("2026-12-15")), 2)
        self.assertEqual(len(cal.tasks_for_date("2026-12-20")), 1)

        cal.go_to_today()
        self.assertEqual(cal.selected_date, QDate.currentDate())

    def test_calendar_and_right_sidebar_share_task_store(self) -> None:
        settings_ini = self.root / "shared_sync.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)
        store = TaskStore(settings=settings)

        sidebar = self._track(RightSidebar(settings=settings, task_store=store))
        cal = self._track(CalendarView(settings=settings, task_store=store))

        # Tarefa adicionada na barra lateral aparece como agendável no calendário
        undated = sidebar.add_task("Organizar pasta de notas")
        self.assertEqual(sidebar.tasks_badge.text(), "0/1")
        self.assertEqual(len(store.undated_tasks()), 1)

        # Tarefa marcada em um dia no calendário sincroniza imediatamente na barra lateral
        cal.select_date("2026-12-18")
        scheduled = cal.add_task_for_selected_date("Apresentação")
        self.assertEqual(sidebar.tasks_badge.text(), "0/2")
        self.assertEqual(sidebar.task_list.count(), 2)

        # Concluir na barra lateral reflete no calendário
        sidebar.toggle_task(scheduled["id"])
        self.assertEqual(cal.day_badge.text(), "1/1")

        # Agendar a tarefa sem data para o dia selecionado atualiza o calendário
        cal.reschedule_task(undated["id"], "2026-12-18")
        self.assertEqual(cal.day_badge.text(), "1/2")
        self.assertEqual(len(store.undated_tasks()), 0)

    def test_right_sidebar_study_calculator_ui_bases_history_and_collapse(self) -> None:
        settings_ini = self.root / "right_calc.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        panel = self._track(RightSidebar(settings=settings))
        panel.resize(270, 760)
        panel.apply_theme(theme.palette(theme.LIGHT))
        calc = panel.calculator

        self.assertFalse(calc.is_collapsed)
        self.assertFalse(calc.is_bitwise_visible)
        self.assertFalse(calc.bitwise_toggle_btn.isChecked())
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))
        self.assertEqual(calc.history(), [])

        # Ativar BIT com visor vazio exibe imediatamente BIN e HEX em estado placeholder
        calc.bitwise_toggle_btn.click()
        self.assertTrue(calc.is_bitwise_visible)
        self.assertTrue(calc.base_row_widget.isVisibleTo(calc))
        self.assertEqual(calc.bin_btn.full_text(), "BIN —")
        self.assertEqual(calc.hex_btn.full_text(), "HEX —")

        # Desativar BIT oculta novamente BIN e HEX
        calc.bitwise_toggle_btn.click()
        self.assertFalse(calc.is_bitwise_visible)
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        # No modo padrão (BIT desligado), resultado inteiro mantém BIN e HEX ocultos
        calc.display.setText("(1024 * 8) / 2")
        res = calc.evaluate()
        self.assertIsNotNone(res)
        self.assertEqual(calc.display.text(), "4096")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))
        self.assertEqual(calc.current_bin, "0b1000000000000")
        self.assertEqual(calc.current_hex, "0x1000")

        # Ativar BIT exibe imediatamente BIN e HEX com os valores calculados
        calc.bitwise_toggle_btn.click()
        self.assertTrue(calc.base_row_widget.isVisibleTo(calc))
        self.assertEqual(calc.bin_btn.full_text(), "BIN 0b1000000000000")
        self.assertEqual(calc.hex_btn.full_text(), "HEX 0x1000")

        # Clicar em BIN e HEX copia os valores exatos para a área de transferência
        calc.bin_btn.click()
        self.assertEqual(QApplication.clipboard().text(), "0b1000000000000")
        calc.hex_btn.click()
        self.assertEqual(QApplication.clipboard().text(), "0x1000")

        # Resultado decimal não inteiro limpa os valores mas mantém as barras em modo BIT
        calc.display.setText("7 / 2")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "3.5")
        self.assertIsNone(calc.current_bin)
        self.assertIsNone(calc.current_hex)
        self.assertTrue(calc.base_row_widget.isVisibleTo(calc))
        self.assertEqual(calc.bin_btn.full_text(), "BIN —")
        self.assertEqual(calc.hex_btn.full_text(), "HEX —")

        # Desativar BIT oculta novamente as barras BIN e HEX
        calc.bitwise_toggle_btn.click()
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        # Mais contas para verificar histórico rolável (acima de 3 itens)
        calc.display.setText("0xFF + 10")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "265")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        calc.display.setText("0b1010 * 2")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "20")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        history = calc.history()
        self.assertEqual(len(history), 4)
        self.assertEqual(
            history,
            [
                ("(1024 * 8) / 2", "4096"),
                ("7 / 2", "3.5"),
                ("0xFF + 10", "265"),
                ("0b1010 * 2", "20"),
            ],
        )
        self.assertTrue(calc.history_container.isVisibleTo(calc))

        # Clicar em item do histórico após avaliação substitui ou reinsere no meio da expressão
        calc.history_buttons[2].click()  # 265
        self.assertEqual(calc.display.text(), "265")
        calc.keypad_buttons["+"].click()
        calc.history_buttons[3].click()  # 20
        calc.keypad_buttons["="].click()
        self.assertEqual(calc.display.text(), "285")

        # Uso pelos botões da caneta + modo bitwise opcional
        calc.keypad_buttons["C"].click()
        self.assertEqual(calc.display.text(), "")
        calc.keypad_buttons["2"].click()
        calc.keypad_buttons["^"].click()
        calc.keypad_buttons["8"].click()
        calc.keypad_buttons["="].click()
        self.assertEqual(calc.display.text(), "256")
        self.assertEqual(calc.current_hex, "0x100")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        calc.bitwise_toggle_btn.click()
        self.assertTrue(calc.is_bitwise_visible)
        self.assertTrue(calc.base_row_widget.isVisibleTo(calc))
        self.assertTrue(calc.bitwise_row_widget.isVisibleTo(calc))
        calc.display.setText("0xFF")
        calc.bitwise_buttons["AND"].click()
        calc.display.insert("0x0F")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "15")
        self.assertEqual(calc.current_bin, "0b1111")

        # Números de 16 e 32 bits devem aparecer inteiros nas badges BIN/HEX sem corte com '...'
        app = QApplication.instance()
        app.setStyleSheet(theme.stylesheet(theme.palette(theme.LIGHT)))
        panel.set_active_tool(TOOL_CALCULATOR)
        panel.resize(270, 900)
        panel.show()
        app.processEvents()
        for expr, expected_bin, expected_hex in (
            ("0xFFFF", "BIN 0b1111111111111111", "HEX 0xFFFF"),
            ("0xFFFFFFFF", "BIN 0b11111111111111111111111111111111", "HEX 0xFFFFFFFF"),
        ):
            calc.display.setText(expr)
            calc.evaluate()
            app.processEvents()
            self.assertEqual(calc.bin_btn.text(), expected_bin)
            self.assertEqual(calc.hex_btn.text(), expected_hex)
            self.assertNotIn("…", calc.bin_btn.text())
            self.assertNotIn("...", calc.bin_btn.text())

        # Desativar BIT com painel visível oculta BIN/HEX e libera altura vertical
        bit_hint_h = calc.sizeHint().height()
        calc.bitwise_toggle_btn.click()
        app.processEvents()
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))
        self.assertLess(calc.sizeHint().height(), bit_hint_h)
        calc.bitwise_toggle_btn.click()
        app.processEvents()
        self.assertTrue(calc.base_row_widget.isVisibleTo(calc))
        self.assertEqual(calc.sizeHint().height(), bit_hint_h)

        # Números binários muito longos (64+ bits) não devem expandir a largura mínima da calculadora
        width_before = calc.minimumSizeHint().width()
        calc.display.setText("2^64")
        calc.evaluate()
        self.assertLessEqual(calc.minimumSizeHint().width(), 220)
        self.assertEqual(calc.minimumSizeHint().width(), width_before)

        # Redimensionamento vertical da barra mantém visor e teclas compactos (sem esticar)
        panel.resize(270, 420)
        app.processEvents()
        self.assertGreaterEqual(calc.display.height(), 56)
        self.assertLessEqual(calc.display.height(), 64)
        self.assertEqual(calc.backspace_btn.height(), calc.display.height())
        self.assertGreaterEqual(calc.keypad_buttons["7"].height(), 38)
        self.assertLessEqual(calc.keypad_buttons["7"].height(), 44)
        disp_h_before = calc.display.height()
        key_h_before = calc.keypad_buttons["7"].height()
        bit_h_before = calc.bitwise_buttons["AND"].height()

        panel.resize(270, 860)
        app.processEvents()
        self.assertLessEqual(calc.history_container.height(), 65)
        self.assertEqual(calc.display.height(), disp_h_before)
        self.assertEqual(calc.backspace_btn.height(), calc.display.height())
        self.assertEqual(calc.keypad_buttons["7"].height(), key_h_before)
        self.assertEqual(calc.bitwise_buttons["AND"].height(), bit_h_before)

        # Renderização em ambos os temas sem erros
        panel.grab()
        panel.apply_theme(theme.palette(theme.DARK))
        panel.grab()

        # Recolher calculadora e validar persistência em QSettings
        calc.collapse_btn.click()
        app.processEvents()
        self.assertTrue(calc.is_collapsed)
        self.assertFalse(calc.card_wrap_widget.isVisibleTo(calc))

        panel2 = self._track(RightSidebar(settings=settings))
        self.assertTrue(panel2.calculator.is_collapsed)
        self.assertTrue(panel2.calculator.is_bitwise_visible)
        panel2.calculator.toggle_collapsed()
        self.assertFalse(panel2.calculator.is_collapsed)
        self.assertTrue(panel2.calculator.base_row_widget.isVisibleTo(panel2.calculator))

    def test_right_sidebar_calculator_scientific_mode_and_deg_rad(self) -> None:
        settings_ini = self.root / "right_calc_sci.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        panel = self._track(RightSidebar(settings=settings))
        panel.resize(270, 900)
        panel.apply_theme(theme.palette(theme.LIGHT))
        calc = panel.calculator

        # Estado inicial: modo básico, radianos por padrão
        self.assertEqual(calc.calc_mode, "basic")
        self.assertFalse(calc.is_bitwise_visible)
        self.assertFalse(calc.is_scientific_visible)
        self.assertEqual(calc.angle_mode, "rad")
        self.assertEqual(calc.angle_mode_btn.text(), "RAD")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))
        self.assertFalse(calc.bitwise_row_widget.isVisibleTo(calc))
        self.assertFalse(calc.scientific_row_widget.isVisibleTo(calc))

        # Alterna para BIT e depois diretamente para SCI
        calc.bitwise_toggle_btn.click()
        self.assertTrue(calc.is_bitwise_visible)
        self.assertFalse(calc.is_scientific_visible)
        self.assertTrue(calc.base_row_widget.isVisibleTo(calc))
        self.assertTrue(calc.bitwise_row_widget.isVisibleTo(calc))
        self.assertFalse(calc.scientific_row_widget.isVisibleTo(calc))

        calc.scientific_toggle_btn.click()
        self.assertFalse(calc.is_bitwise_visible)
        self.assertTrue(calc.is_scientific_visible)
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))
        self.assertFalse(calc.bitwise_row_widget.isVisibleTo(calc))
        self.assertTrue(calc.scientific_row_widget.isVisibleTo(calc))
        self.assertFalse(calc.bitwise_toggle_btn.isChecked())
        self.assertTrue(calc.scientific_toggle_btn.isChecked())

        # Verifica todos os botões científicos solicitados
        for label in ("sin", "cos", "tan", "log", "ln", "√", "π", "e", "!"):
            self.assertIn(label, calc.scientific_buttons)

        # Avaliação via botões em modo RAD (padrão): sin(π / 2) = 1
        calc.scientific_buttons["sin"].click()
        calc.scientific_buttons["π"].click()
        calc.keypad_buttons["÷"].click()
        calc.keypad_buttons["2"].click()
        calc.keypad_buttons[")"].click()
        calc.keypad_buttons["="].click()
        self.assertEqual(calc.display.text(), "1")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        # Fatorial pós-fixo continuando a partir do resultado: 5 -> = -> ! -> = -> 120
        calc.keypad_buttons["5"].click()
        calc.keypad_buttons["="].click()
        calc.scientific_buttons["!"].click()
        self.assertEqual(calc.display.text(), "5!")
        calc.keypad_buttons["="].click()
        self.assertEqual(calc.display.text(), "120")
        self.assertFalse(calc.base_row_widget.isVisibleTo(calc))

        # ln(e) = 1 e √(81) = 9 e log(1000) = 3
        calc.scientific_buttons["ln"].click()
        calc.scientific_buttons["e"].click()
        calc.keypad_buttons[")"].click()
        calc.keypad_buttons["="].click()
        self.assertEqual(calc.display.text(), "1")

        calc.scientific_buttons["√"].click()
        calc.display.insert("81)")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "9")

        calc.scientific_buttons["log"].click()
        calc.display.insert("1000)")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "3")

        # Alterna para DEG e valida sin(30) = 0.5 e cos(90) = 0
        calc.angle_mode_btn.click()
        self.assertEqual(calc.angle_mode, "deg")
        self.assertEqual(calc.angle_mode_btn.text(), "DEG")

        calc.display.setText("sin(30)")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "0.5")

        calc.display.setText("cos(90)")
        calc.evaluate()
        self.assertEqual(calc.display.text(), "0")

        # Redimensionamento vertical mantém botões científicos compactos (sem esticar)
        app = QApplication.instance()
        panel.set_active_tool(TOOL_CALCULATOR)
        panel.resize(270, 480)
        panel.show()
        app.processEvents()
        sci_h_before = calc.scientific_buttons["sin"].height()
        panel.resize(270, 860)
        app.processEvents()
        self.assertLessEqual(calc.history_container.height(), 65)
        self.assertEqual(calc.scientific_buttons["sin"].height(), sci_h_before)
        self.assertLessEqual(calc.scientific_buttons["sin"].height(), 36)

        # Renderização em ambos os temas no modo científico
        panel.grab()
        panel.apply_theme(theme.palette(theme.DARK))
        panel.grab()

        # Persistência do modo SCI e DEG em QSettings
        panel2 = self._track(RightSidebar(settings=settings))
        self.assertEqual(panel2.calculator.calc_mode, "sci")
        self.assertTrue(panel2.calculator.is_scientific_visible)
        self.assertFalse(panel2.calculator.is_bitwise_visible)
        self.assertEqual(panel2.calculator.angle_mode, "deg")
        self.assertEqual(panel2.calculator.angle_mode_btn.text(), "DEG")

        # Clicar novamente em SCI recolhe a barra extra voltando ao modo básico
        panel2.calculator.scientific_toggle_btn.click()
        self.assertEqual(panel2.calculator.calc_mode, "basic")
        self.assertFalse(panel2.calculator.scientific_row_widget.isVisibleTo(panel2.calculator))

    def test_right_sidebar_tabs_mini_pomodoro_and_i18n_parity(self) -> None:
        from mdnotes import i18n

        settings_ini = self.root / "right_tabs.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)
        panel = self._track(RightSidebar(settings=settings))
        panel.apply_theme(theme.palette(theme.LIGHT))
        self.assertGreaterEqual(panel.minimumWidth(), 230)
        self.assertLessEqual(panel.minimumWidth(), 260)
        panel.resize(panel.minimumWidth(), 700)
        panel.show()
        self._app.processEvents()

        # 1) Padrão inicia na aba Timer (Pomodoro), seletores são apenas ícone com tooltip e accessibleName
        self.assertEqual(panel.active_tool, TOOL_POMODORO)
        self.assertIs(panel.tool_stack.currentWidget(), panel.pomo_page)
        self.assertTrue(panel.tab_pomodoro_btn.isChecked())
        self.assertFalse(panel.pomo_mini_bar.isVisible())
        self.assertEqual(panel.calculator.calc_mode, "basic")
        for btn in (panel.tab_pomodoro_btn, panel.tab_tasks_btn, panel.tab_calc_btn):
            self.assertEqual(btn.text(), "")
            self.assertFalse(btn.icon().isNull())
            self.assertTrue(btn.toolTip())
            self.assertTrue(btn.accessibleName())

        # 2) Alternância entre as 3 abas e persistência em QSettings
        panel.tab_tasks_btn.click()
        self.assertEqual(panel.active_tool, TOOL_TASKS)
        self.assertIs(panel.tool_stack.currentWidget(), panel.tasks_section)
        self.assertTrue(panel.tab_tasks_btn.isChecked())
        self.assertFalse(panel.pomo_mini_bar.isVisible())

        panel.tab_calc_btn.click()
        self.assertEqual(panel.active_tool, TOOL_CALCULATOR)
        self.assertIs(panel.tool_stack.currentWidget(), panel.calc_page)
        self.assertTrue(panel.tab_calc_btn.isChecked())
        self.assertFalse(panel.pomo_mini_bar.isVisible())

        panel2 = self._track(RightSidebar(settings=settings))
        self.assertEqual(panel2.active_tool, TOOL_CALCULATOR)
        self.assertIs(panel2.tool_stack.currentWidget(), panel2.calc_page)

        # 3) Abertura direta em Tarefas via focus_task_input (usado por Ctrl+Shift+T)
        panel.focus_task_input()
        self.assertEqual(panel.active_tool, TOOL_TASKS)
        self.assertIs(panel.tool_stack.currentWidget(), panel.tasks_section)

        # 4) Faixa compacta de 1 linha aparece quando Pomodoro está ativo em outra aba
        panel.set_active_tool(TOOL_POMODORO)
        panel.start_pomodoro()
        self.assertFalse(panel.pomo_mini_bar.isVisible())

        panel.set_active_tool(TOOL_TASKS)
        self._app.processEvents()
        self.assertTrue(panel.pomo_mini_bar.isVisible())
        self.assertEqual(panel.pomo_mini_time_label.text(), panel.format_remaining_time())

        # Pausar e retomar pela faixa compacta sem voltar para a aba Timer
        panel.pomo_mini_toggle_btn.click()
        self.assertFalse(panel.is_pomodoro_running)
        self.assertEqual(panel.active_tool, TOOL_TASKS)

        panel.pomo_mini_toggle_btn.click()
        self.assertTrue(panel.is_pomodoro_running)
        self.assertTrue(panel.pomo_mini_bar.isVisible())

        # Voltar para a aba Timer oculta a faixa compacta
        panel.set_active_tool(TOOL_POMODORO)
        self.assertFalse(panel.pomo_mini_bar.isVisible())
        panel.reset_pomodoro()

        # 5) Sem clipping horizontal na largura mínima nas 3 abas e sem botão redundante de fechar
        self.assertFalse(hasattr(panel, "collapse_sidebar_btn"))
        for tool_key in (TOOL_POMODORO, TOOL_TASKS, TOOL_CALCULATOR):
            panel.set_active_tool(tool_key)
            self._app.processEvents()
            self.assertLessEqual(
                panel.tool_tab_bar.geometry().right(),
                panel.width(),
            )

        # 6) Paridade de i18n para as novas chaves e título traduzido da Calculadora
        prev_lang = i18n.get_language()
        try:
            for key in (
                "right_sidebar.tab.timer",
                "right_sidebar.tab.timer_tooltip",
                "right_sidebar.tab.tasks",
                "right_sidebar.tab.tasks_tooltip",
                "right_sidebar.tab.calc",
                "right_sidebar.tab.calc_tooltip",
                "calc.title",
            ):
                self.assertIn(key, i18n.TRANSLATIONS["en"])
                self.assertIn(key, i18n.TRANSLATIONS["pt_BR"])
                self.assertTrue(i18n.TRANSLATIONS["en"][key])
                self.assertTrue(i18n.TRANSLATIONS["pt_BR"][key])

            i18n.set_language("en")
            panel.retranslate_ui()
            self.assertEqual(panel.calculator.title_label.text(), "Calculator")
            self.assertEqual(panel.tab_calc_btn.text(), "")
            self.assertEqual(panel.tab_calc_btn.toolTip(), "Study Calculator")

            i18n.set_language("pt_BR")
            panel.retranslate_ui()
            self.assertEqual(panel.calculator.title_label.text(), "Calculadora")
            self.assertEqual(panel.tab_calc_btn.text(), "")
            self.assertEqual(panel.tab_calc_btn.toolTip(), "Calculadora de Estudos")
        finally:
            i18n.set_language(prev_lang)

    def test_cli_version_flags(self) -> None:
        expected = f"{__app_name__} {__version__}"
        for flag in ("--version", "-V"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(SystemExit) as ctx:
                    main([flag])
            self.assertEqual(ctx.exception.code, 0)
            self.assertEqual(buf.getvalue().strip(), expected)

        parsed, extra = build_arg_parser().parse_known_args(["apontamentos.pdf"])
        self.assertEqual(parsed.path, "apontamentos.pdf")
        self.assertEqual(extra, [])

    def test_cli_open_startup_target_supports_pdf_md_taedraw_and_dir(self) -> None:
        class _DummyWindow:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def set_folder(self, folder: Path) -> None:
                self.calls.append(("set_folder", folder))

            def open_note(self, path: Path, focus: bool = False) -> None:
                self.calls.append(("open_note", path, focus))

            def start(self) -> None:
                self.calls.append(("start",))

        sub = self.root / "estudos"
        sub.mkdir()

        for filename in ("nota.md", "caderno.taedraw", "apostila.pdf", "SLIDES.PDF"):
            file_path = sub / filename
            file_path.write_bytes(b"%PDF-1.4\n" if filename.lower().endswith(".pdf") else b"ok")
            win = _DummyWindow()
            open_startup_target(win, str(file_path))
            self.assertEqual(
                win.calls,
                [
                    ("set_folder", sub.resolve()),
                    ("open_note", file_path.resolve(), True),
                ],
                msg=f"Falha ao abrir arquivo CLI: {filename}",
            )

        # Diretório abre diretamente a pasta
        win_dir = _DummyWindow()
        open_startup_target(win_dir, str(sub))
        self.assertEqual(win_dir.calls, [("set_folder", sub.resolve())])

        # Extensão não suportada ou ausência de caminho faz fallback para window.start()
        other = sub / "ignorado.txt"
        other.write_text("texto", encoding="utf-8")
        for raw in (str(other), None):
            win_fallback = _DummyWindow()
            open_startup_target(win_fallback, raw)
            self.assertEqual(win_fallback.calls, [("start",)])

    def test_right_sidebar_pomodoro_collapse_background_timer_and_persistence(self) -> None:
        settings_ini = self.root / "pomo_collapse.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        panel = self._track(RightSidebar(settings=settings))
        panel.resize(260, 620)
        panel.show()
        self._app.processEvents()

        # Sem seta de recolher (v) sobrando no cabeçalho do Pomodoro ou da Calculadora
        self.assertFalse(hasattr(panel, "pomo_collapse_btn"))
        self.assertTrue(panel.calculator.collapse_btn.isHidden())

        # Selo "0 cycles" fica abaixo do botão Start (fora da linha do título Pomodoro)
        self.assertIs(panel.cycle_badge.parentWidget(), panel.pomo_card)
        self.assertGreaterEqual(
            panel.cycle_badge.geometry().top(),
            panel.start_pause_btn.geometry().bottom(),
        )
        self.assertFalse(panel.is_pomodoro_collapsed)
        self.assertFalse(panel.pomo_body.isHidden())

        # Inicia o timer e recolhe programaticamente (mantendo compatibilidade da API)
        panel.toggle_pomodoro()
        self.assertTrue(panel.is_pomodoro_running)
        before_secs = panel.remaining_seconds

        panel.set_pomodoro_collapsed(True)
        self.assertTrue(panel.is_pomodoro_collapsed)
        self.assertTrue(panel.pomo_body.isHidden())
        self.assertTrue(settings.value("ui/pomodoro_collapsed", False, bool))

        # Timer continua rodando normalmente em segundo plano enquanto recolhido
        self.assertTrue(panel.is_pomodoro_running)
        panel._on_tick()
        self.assertEqual(panel.remaining_seconds, before_secs - 1)

        # Nova instância restaura estado recolhido do QSettings e expande via API
        panel2 = self._track(RightSidebar(settings=settings))
        self.assertTrue(panel2.is_pomodoro_collapsed)
        self.assertTrue(panel2.pomo_body.isHidden())

        panel2.set_pomodoro_collapsed(False)
        self.assertFalse(panel2.is_pomodoro_collapsed)
        self.assertFalse(panel2.pomo_body.isHidden())
        self.assertFalse(settings.value("ui/pomodoro_collapsed", True, bool))

    def test_main_window_right_sidebar_toggle_and_persistence(self) -> None:
        from unittest import mock

        from PySide6.QtCore import Signal

        from mdnotes import window as window_mod

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

        settings_ini = self.root / "right_sidebar_win.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)

        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            self.assertFalse(win.right_sidebar.isHidden())

            # Recolher pelo botão da barra superior (TopBar)
            win.right_toggle_btn.click()
            self.assertTrue(win.right_sidebar.isHidden())
            self.assertTrue(settings.value("ui/right_sidebar_collapsed", False, bool))
            self.assertIn("Expandir", win.right_toggle_btn.toolTip())

            # Nova janela deve restaurar o painel direito recolhido
            win2 = self._track(window_mod.MainWindow(settings=settings))
            self.assertTrue(win2.right_sidebar.isHidden())
            self.assertIn("Expandir", win2.right_toggle_btn.toolTip())

            # Restaurar com um clique no botão da barra superior
            win2.right_toggle_btn.click()
            self.assertFalse(win2.right_sidebar.isHidden())
            self.assertFalse(settings.value("ui/right_sidebar_collapsed", True, bool))
            self.assertIn("Recolher", win2.right_toggle_btn.toolTip())

            # Garante limpeza determinística do canvas embutido antes do teardown
            win.drawing_view.cleanup()
            win2.drawing_view.cleanup()

    def test_typography_hierarchy_and_sidebar_buttons_no_truncation(self) -> None:
        from PySide6.QtGui import QFont

        ui_font = theme.create_ui_font(10.0)
        self.assertEqual(ui_font.styleStrategy(), QFont.StyleStrategy.PreferAntialias)
        self.assertEqual(ui_font.families()[:3], ["Inter", "Noto Sans", "Segoe UI"])

        mono_font = theme.create_mono_font(pixel_size=28, weight=QFont.Weight.Bold)
        self.assertEqual(mono_font.styleStrategy(), QFont.StyleStrategy.PreferAntialias)
        self.assertTrue(mono_font.fixedPitch())
        self.assertIn("JetBrains Mono", mono_font.families())
        self.assertIn("Consolas", mono_font.families())

        qss = theme.stylesheet(theme.palette(theme.LIGHT))
        self.assertIn(theme.MONO_FONT, qss)
        self.assertIn("QLabel#ShortcutBadge", qss)
        self.assertIn("font-size: 12px;", qss)
        self.assertIn("font-size: 12.5px;", qss)
        self.assertIn("font-size: 11.5px;", qss)

        sidebar = self._track(Sidebar())
        sidebar.apply_theme(theme.palette(theme.LIGHT), False)
        sidebar.setStyleSheet(qss)
        sidebar.resize(sidebar.minimumWidth(), 600)
        sidebar.show()
        self._app.processEvents()

        self.assertFalse(hasattr(sidebar, "search_input"))
        self.assertFalse(hasattr(sidebar, "search_shortcut_badge"))
        self.assertEqual(sidebar.new_btn.text(), "")
        self.assertFalse(sidebar.new_btn.icon().isNull())
        self.assertGreaterEqual(
            sidebar.new_btn.width(),
            sidebar.new_btn.sizeHint().width(),
        )

    def test_load_bundled_fonts_registers_inter_and_jetbrains_mono(self) -> None:
        from PySide6.QtGui import QFontDatabase

        families = theme.load_bundled_fonts()
        self.assertTrue(families, "Nenhuma fonte embutida foi registrada")
        lower_families = {f.lower() for f in families}
        self.assertTrue(
            any("inter" in f for f in lower_families),
            f"Família Inter não encontrada em {families}",
        )
        self.assertTrue(
            any("jetbrains mono" in f for f in lower_families),
            f"Família JetBrains Mono não encontrada em {families}",
        )

        # Disponíveis no QFontDatabase após o registro
        db_families = {f.lower() for f in QFontDatabase.families()}
        self.assertTrue(any("inter" in f for f in db_families))
        self.assertTrue(any("jetbrains mono" in f for f in db_families))

        # Fallback silencioso quando diretório não existe ou contém arquivo inválido
        missing_dir = self.root / "nao_existe"
        self.assertEqual(theme.load_bundled_fonts(fonts_dir=missing_dir), [])
        bad_dir = self.root / "bad_fonts"
        bad_dir.mkdir()
        (bad_dir / "corrompida.ttf").write_bytes(b"not-a-ttf")
        self.assertEqual(theme.load_bundled_fonts(fonts_dir=bad_dir), [])

    def test_sidebar_empty_click_clears_selection_and_creates_in_root(self) -> None:
        from PySide6.QtCore import QPoint

        sub = storage.create_subfolder(self.root, "Estudos")
        root_note = storage.create_note(self.root, "Raiz")
        nested_note = storage.create_note(sub, "Aula")

        sidebar = self._track(Sidebar())
        sidebar.resize(260, 500)
        sidebar.set_folder(self.root)
        sidebar.set_notes(storage.list_notes(self.root), None)
        sidebar.show()
        self._app.processEvents()

        # Sem seleção inicial -> aponta para a raiz
        self.assertEqual(sidebar.target_directory(), self.root)
        self.assertTrue(sidebar.new_folder_btn.toolTip().startswith("New folder in root"))

        # Seleciona a subpasta "Estudos"
        sub_item = sidebar._item_for(sub)
        self.assertIsNotNone(sub_item)
        sidebar.tree.setCurrentItem(sub_item)
        self._app.processEvents()
        self.assertEqual(sidebar.target_directory(), sub)
        self.assertTrue(sidebar.new_folder_btn.toolTip().startswith('New folder in "Estudos"'))

        # Clica com botão esquerdo na área vazia abaixo dos itens da árvore
        vp = sidebar.tree.viewport()
        empty_pos = QPoint(10, vp.height() - 10)
        self.assertFalse(sidebar.tree.indexAt(empty_pos).isValid())
        press_ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(empty_pos),
            QPointF(vp.mapToGlobal(empty_pos)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(vp, press_ev)
        self._app.processEvents()

        self.assertIsNone(sidebar.tree.currentItem())
        self.assertEqual(sidebar.tree.selectedItems(), [])
        self.assertEqual(sidebar.target_directory(), self.root)
        self.assertTrue(sidebar.new_folder_btn.toolTip().startswith("New folder in root"))

        # Todos os botões de criação voltam a apontar para a raiz
        created_folders: list[Path] = []
        created_notes: list[Path] = []
        created_drawings: list[Path] = []
        created_inf: list[Path] = []
        sidebar.newFolderRequested.connect(created_folders.append)
        sidebar.newNoteRequested.connect(created_notes.append)
        sidebar.newDrawingRequested.connect(created_drawings.append)
        sidebar.newInfiniteDrawingRequested.connect(created_inf.append)

        sidebar.new_folder_btn.click()
        sidebar.new_note_action.trigger()
        sidebar.new_drawing_action.trigger()
        sidebar.new_infinite_action.trigger()

        self.assertEqual(created_folders, [self.root])
        self.assertEqual(created_notes, [self.root])
        self.assertEqual(created_drawings, [self.root])
        self.assertEqual(created_inf, [self.root])

        # Arquivo na raiz -> tooltip "New folder in root"
        sidebar.select(root_note)
        self.assertEqual(sidebar.target_directory(), self.root)
        self.assertTrue(sidebar.new_folder_btn.toolTip().startswith("New folder in root"))

        # Arquivo dentro da subpasta -> tooltip 'New folder in "Estudos"'
        sidebar.select(nested_note)
        self.assertEqual(sidebar.target_directory(), sub)
        self.assertTrue(sidebar.new_folder_btn.toolTip().startswith('New folder in "Estudos"'))

    def test_sidebar_compact_new_dropdown_menu_and_divider(self) -> None:
        sub = storage.create_subfolder(self.root, "Cadernos")

        sidebar = self._track(Sidebar())
        light_qss = theme.stylesheet(theme.palette(theme.LIGHT))
        dark_qss = theme.stylesheet(theme.palette(theme.DARK))
        sidebar.apply_theme(theme.palette(theme.LIGHT), is_dark=False)
        sidebar.setStyleSheet(light_qss)
        sidebar.resize(260, 500)
        sidebar.set_folder(self.root)
        sidebar.set_notes(storage.list_notes(self.root), None)
        sidebar.show()
        self._app.processEvents()

        # Botões empilhados e linha dedicada removidos; ícone "+" compacto no cabeçalho
        self.assertFalse(hasattr(sidebar, "new_drawing_btn"))
        self.assertFalse(hasattr(sidebar, "new_infinite_btn"))
        self.assertFalse(hasattr(sidebar, "actions_divider"))
        self.assertFalse(hasattr(sidebar, "rename_btn"))
        self.assertFalse(hasattr(sidebar, "delete_btn"))
        self.assertEqual(sidebar.new_btn.objectName(), "SidebarNewBtn")
        self.assertEqual(sidebar.new_btn.text(), "")
        self.assertFalse(sidebar.new_btn.icon().isNull())

        # Wordmark kuro-notes em minúsculas sem a logo antiga do monograma "T"
        self.assertEqual(sidebar.folder_label.text(), "kuro-notes")
        self.assertEqual(sidebar.folder_label.accessibleName(), "kuro-notes")
        self.assertIn("kuro-notes", sidebar.folder_label.toolTip())
        self.assertIn(str(self.root), sidebar.folder_label.toolTip())
        self.assertFalse(hasattr(sidebar, "brand_icon_label"))

        # Botão "+" no canto superior direito do cabeçalho, alinhado com marca e ícones
        header_center_y = sidebar.folder_label.geometry().center().y()
        for tool_btn in (sidebar.new_btn, sidebar.new_folder_btn, sidebar.sort_btn, sidebar.folder_btn):
            self.assertLessEqual(abs(tool_btn.geometry().center().y() - header_center_y), 3)
            self.assertEqual(tool_btn.width(), 26)
            self.assertEqual(tool_btn.height(), 26)
            self.assertEqual(tool_btn.iconSize().width(), 15)
            self.assertLess(tool_btn.geometry().bottom(), sidebar.tree.geometry().top())

        # Sem linha de busca redundante na sidebar; árvore fica diretamente abaixo do cabeçalho
        self.assertFalse(hasattr(sidebar, "search_input"))
        self.assertFalse(hasattr(sidebar, "search_shortcut_badge"))
        self.assertLessEqual(
            sidebar.tree.geometry().top() - sidebar.header_frame.geometry().bottom(),
            16,
        )
        self.assertIn("QToolButton#SidebarNewBtn", light_qss)
        self.assertIn("QFrame#StatusDot", light_qss)
        self.assertIn("QFrame#DrawToolbarDivider", light_qss)
        self.assertIn("#DCD9D0", light_qss)
        self.assertIn("#2E3340", dark_qss)
        self.assertIn("font-weight: 600;", light_qss)

        # Ícones da árvore usam tom monocromático/neutro suave
        draw_col, doc_col, md_col = sidebar._semantic_icon_colors()
        self.assertEqual({draw_col.lower(), doc_col.lower(), md_col.lower()}, {md_col.lower()})

        # Clicar no ícone "+" do cabeçalho abre o menu dropdown com as 3 opções estilizadas
        self.assertFalse(sidebar.new_menu.isVisible())
        sidebar.new_btn.click()
        self._app.processEvents()
        self.assertTrue(sidebar.new_menu.isVisible())
        self.assertEqual(
            [act.text() for act in sidebar.new_menu.actions()],
            ["New note", "New drawing", "Infinite canvas"],
        )
        for act in sidebar.new_menu.actions():
            self.assertFalse(act.icon().isNull())

        # Acionamento das três opções na raiz e em subpasta selecionada
        notes_req: list[Path] = []
        drawings_req: list[Path] = []
        infinite_req: list[Path] = []
        sidebar.newNoteRequested.connect(notes_req.append)
        sidebar.newDrawingRequested.connect(drawings_req.append)
        sidebar.newInfiniteDrawingRequested.connect(infinite_req.append)

        sidebar.new_note_action.trigger()
        sidebar.new_drawing_action.trigger()
        sidebar.new_infinite_action.trigger()
        sidebar.new_menu.close()
        self._app.processEvents()

        self.assertEqual(notes_req, [self.root])
        self.assertEqual(drawings_req, [self.root])
        self.assertEqual(infinite_req, [self.root])

        # Selecionando subpasta, as ações criam dentro dela
        sub_item = sidebar._item_for(sub)
        self.assertIsNotNone(sub_item)
        sidebar.tree.setCurrentItem(sub_item)
        self._app.processEvents()

        sidebar.new_btn.click()
        self._app.processEvents()
        self.assertTrue(sidebar.new_menu.isVisible())
        sidebar.new_note_action.trigger()
        sidebar.new_drawing_action.trigger()
        sidebar.new_infinite_action.trigger()
        sidebar.new_menu.close()

        self.assertEqual(notes_req, [self.root, sub])
        self.assertEqual(drawings_req, [self.root, sub])
        self.assertEqual(infinite_req, [self.root, sub])

    def test_sidebar_context_menu_empty_area_and_new_root_folder_option(self) -> None:
        from PySide6.QtCore import QPoint

        sub = storage.create_subfolder(self.root, "Projetos")
        nested_note = storage.create_note(sub, "Plano")

        sidebar = self._track(Sidebar())
        sidebar.resize(260, 500)
        sidebar.set_folder(self.root)
        sidebar.set_notes(storage.list_notes(self.root), nested_note)
        sidebar.show()
        self._app.processEvents()

        # Mesmo com item aninhado selecionado, menu na área vazia cria na raiz
        vp = sidebar.tree.viewport()
        empty_pos = QPoint(10, vp.height() - 10)
        self.assertIsNone(sidebar.tree.itemAt(empty_pos))

        folders: list[Path] = []
        notes: list[Path] = []
        drawings: list[Path] = []
        infinites: list[Path] = []
        sidebar.newFolderRequested.connect(folders.append)
        sidebar.newNoteRequested.connect(notes.append)
        sidebar.newDrawingRequested.connect(drawings.append)
        sidebar.newInfiniteDrawingRequested.connect(infinites.append)

        empty_menu = sidebar._build_context_menu(empty_pos)
        empty_actions = {act.text(): act for act in empty_menu.actions() if act.text()}
        for expected in ("New folder", "New note", "New drawing", "Infinite canvas"):
            self.assertIn(expected, empty_actions)

        empty_actions["New folder"].trigger()
        empty_actions["New note"].trigger()
        empty_actions["New drawing"].trigger()
        empty_actions["Infinite canvas"].trigger()

        self.assertEqual(folders, [self.root])
        self.assertEqual(notes, [self.root])
        self.assertEqual(drawings, [self.root])
        self.assertEqual(infinites, [self.root])

        # Menu de contexto na pasta "Projetos" oferece "New subfolder" e "New folder in root"
        sub_item = sidebar._item_for(sub)
        self.assertIsNotNone(sub_item)
        sub_pos = sidebar.tree.visualItemRect(sub_item).center()
        sub_menu = sidebar._build_context_menu(sub_pos)
        sub_actions = {act.text(): act for act in sub_menu.actions() if act.text()}
        self.assertIn("New subfolder", sub_actions)
        self.assertIn("New folder in root", sub_actions)

        folders.clear()
        sub_actions["New subfolder"].trigger()
        sub_actions["New folder in root"].trigger()
        self.assertEqual(folders, [sub, self.root])

        # Menu de contexto em nota aninhada também oferece "New folder in root"
        note_item = sidebar._item_for(nested_note)
        self.assertIsNotNone(note_item)
        note_pos = sidebar.tree.visualItemRect(note_item).center()
        note_menu = sidebar._build_context_menu(note_pos)
        note_actions = {act.text(): act for act in note_menu.actions() if act.text()}
        self.assertIn("New folder in root", note_actions)

        folders.clear()
        note_actions["New folder in root"].trigger()
        self.assertEqual(folders, [self.root])

    def test_main_window_write_blocks_path_traversal_and_export_html_escapes(self) -> None:
        from unittest import mock

        from PySide6.QtCore import Signal

        from mdnotes import window as window_mod
        from mdnotes.editor import EditorView

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

            def load_document(self, _path: Path, _md: str, focus: bool = False) -> None:
                pass

            def show_empty(self, _msg: str = "") -> None:
                pass

            def set_base_dir(self, _folder: Path | None) -> None:
                pass

        workspace = self.root / "ws"
        workspace.mkdir()
        inside = storage.create_note(workspace, "Interna")
        storage.write_note(inside, "original-interna")

        outside = self.root / "fora.md"
        outside.write_text("nao-alterar", encoding="utf-8")

        settings = QSettings(str(self.root / "sec_win.ini"), QSettings.Format.IniFormat)
        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            win.set_folder(workspace)

            # Tentativa de path traversal / arquivo fora da pasta aberta é ignorada
            win._write(outside, "hackeado")
            win._write(workspace / ".." / "fora.md", "hackeado2")
            self.assertEqual(outside.read_text(encoding="utf-8"), "nao-alterar")

            # Arquivo dentro da pasta aberta grava normalmente
            win._write(inside, "atualizada")
            self.assertEqual(inside.read_text(encoding="utf-8"), "atualizada")
            win.drawing_view.cleanup()

        # export_html escapa <title> e data-theme
        from types import SimpleNamespace

        html_out = self.root / "exported.html"
        fake_page = mock.Mock()
        fake_page.runJavaScript.side_effect = lambda _script, _world, cb: cb("<p>ok</p>")
        fake_editor = SimpleNamespace(
            _ready=True,
            _theme='light" onclick="alert(1)',
            page=lambda: fake_page,
        )

        results: list[bool] = []
        EditorView.export_html(fake_editor, html_out, 'Nota </title><script>alert(1)</script>', results.append)
        self.assertEqual(results, [True])
        exported = html_out.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", exported)
        self.assertIn("&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;", exported)
        self.assertIn('data-theme="light&quot; onclick=&quot;alert(1)"', exported)

    def test_clean_orphan_assets_requires_overlay_confirmation(self) -> None:
        from unittest import mock

        from PySide6.QtCore import Signal

        from mdnotes import window as window_mod

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

            def load(self, _doc_id: str, _md: str, _base_dir: Path, focus: bool = False) -> None:
                pass

            def show_empty(self, _msg: str = "") -> None:
                pass

            def set_base_dir(self, _folder: Path | None) -> None:
                pass

        workspace = self.root / "ws_orphans"
        workspace.mkdir()
        assets = workspace / "assets"
        assets.mkdir()
        orphan = assets / "sobra.png"
        orphan.write_bytes(b"PNGDATA")

        settings = QSettings(str(self.root / "orphan_win.ini"), QSettings.Format.IniFormat)
        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            win.set_folder(workspace)

            win.clean_orphan_assets()
            # Deve abrir overlay de confirmação e ainda NÃO apagar o arquivo
            self.assertTrue(win._modal_overlay.is_open)
            self.assertTrue(orphan.is_file())

            # Após confirmar no overlay, remove o arquivo órfão
            win._modal_overlay.confirm_ok_btn.click()
            self.assertFalse(win._modal_overlay.is_open)
            self.assertFalse(orphan.exists())
            win.drawing_view.cleanup()

    def test_close_event_cleans_up_drawing_view_and_task_store_syncs(self) -> None:
        from unittest import mock

        from PySide6.QtCore import Signal

        from mdnotes import window as window_mod
        from mdnotes.tasks import TaskStore

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

        settings = QSettings(str(self.root / "close_win.ini"), QSettings.Format.IniFormat)
        with mock.patch.object(settings, "sync", wraps=settings.sync) as spy_sync:
            store = TaskStore(settings=settings)
            store.add_task("Persistir imediatamente")
            self.assertGreaterEqual(spy_sync.call_count, 1)

        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            with mock.patch.object(
                win.drawing_view, "cleanup", wraps=win.drawing_view.cleanup
            ) as spy_cleanup:
                win.close()
                self._app.processEvents()
                self.assertGreaterEqual(spy_cleanup.call_count, 1)

    def test_f2_shortcut_is_widget_scoped_not_window_scoped(self) -> None:
        from unittest import mock

        from PySide6.QtCore import Signal
        from PySide6.QtGui import QShortcut

        from mdnotes import window as window_mod

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

        settings = QSettings(str(self.root / "f2_win.ini"), QSettings.Format.IniFormat)
        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            f2_shortcuts = [
                sc
                for sc in win.findChildren(QShortcut)
                if sc.key().toString() == "F2"
            ]
            self.assertEqual(len(f2_shortcuts), 2)
            for sc in f2_shortcuts:
                self.assertEqual(sc.context(), Qt.ShortcutContext.WidgetWithChildrenShortcut)
                self.assertIn(sc.parent(), (win.editor, win.drawing_view))
            win.drawing_view.cleanup()

    def test_pomodoro_monotonic_clock_prevents_drift(self) -> None:
        clock = [1000.0]
        settings = QSettings(str(self.root / "pomo_mono.ini"), QSettings.Format.IniFormat)
        panel = self._track(RightSidebar(settings=settings, monotonic=lambda: clock[0]))
        panel.set_pomodoro_mode(MODE_FOCUS)
        initial = panel.remaining_seconds

        panel.start_pomodoro()
        # Simula atraso/suspensão de 12.2 segundos no relógio monotônico
        clock[0] += 12.2
        panel._on_tick()
        self.assertEqual(panel.remaining_seconds, initial - 12)

        # Avança além do fim da etapa: deve concluir a etapa imediatamente
        clock[0] += initial + 5.0
        panel._on_tick()
        self.assertFalse(panel.is_pomodoro_running)
        self.assertEqual(panel.completed_cycles, 1)
        self.assertEqual(panel.pomodoro_mode, MODE_SHORT_BREAK)

    def test_sidebar_reuses_preloaded_notes_and_skips_identical_rebuild(self) -> None:
        from unittest import mock

        sub = storage.create_subfolder(self.root, "Subpasta")
        n1 = storage.create_note(self.root, "NotaRaiz")
        n2 = storage.create_note(sub, "NotaFilha")

        sidebar = self._track(Sidebar())
        sidebar.set_folder(self.root)
        notes = storage.list_notes(self.root, sort_by="name", pinned=set())

        with mock.patch.object(storage, "list_notes", wraps=storage.list_notes) as list_spy:
            sidebar.set_notes(notes, n1)
            # Não deve reescanear subpastas com storage.list_notes quando preloaded_notes é fornecido
            self.assertEqual(list_spy.call_count, 0)

        with mock.patch.object(sidebar.tree, "clear", wraps=sidebar.tree.clear) as clear_spy:
            # Mesma estrutura, apenas mudando seleção: não deve limpar/reconstruir a árvore
            sidebar.set_notes(notes, n2)
            self.assertEqual(clear_spy.call_count, 0)
            self.assertIsNotNone(sidebar.tree.currentItem())
            self.assertEqual(Path(sidebar.tree.currentItem().data(0, Qt.ItemDataRole.UserRole)), n2)

    def test_watcher_ignores_directory_changed_during_internal_save(self) -> None:
        import time
        from unittest import mock

        from PySide6.QtCore import Signal
        from PySide6.QtWidgets import QWidget

        import mdnotes.window as window_mod

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def __init__(self, parent=None) -> None:
                super().__init__(parent)

            def set_base_dir(self, _folder) -> None:
                pass

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

            def cleanup(self) -> None:
                pass

        settings = QSettings(str(self.root / "watcher_win.ini"), QSettings.Format.IniFormat)
        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            win._ignore_file_events_until = time.monotonic() + 5.0
            win._on_watched_directory_changed(str(self.root))
            self.assertFalse(win._refresh_timer.isActive())

            win._ignore_file_events_until = 0.0
            win._on_watched_directory_changed(str(self.root))
            self.assertTrue(win._refresh_timer.isActive())
            win._refresh_timer.stop()
            win.drawing_view.cleanup()

    def test_sidebar_wordmark_footer_and_continuous_tree_pill(self) -> None:
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem

        from mdnotes import i18n
        from mdnotes.sidebar import Sidebar

        workspace = self.root / "ws_sidebar_polish"
        workspace.mkdir()
        sub = workspace / "Matematica"
        sub.mkdir()
        root_note = storage.create_note(workspace, "Resumo")
        nested_note = storage.create_note(sub, "Derivadas")

        sidebar = self._track(Sidebar())
        sidebar.apply_theme(theme.palette(theme.LIGHT), False)
        sidebar.setStyleSheet(theme.stylesheet(theme.palette(theme.LIGHT)))
        sidebar.set_folder(workspace)
        sidebar.set_notes([root_note, nested_note], current=nested_note)
        sidebar.resize(260, 560)
        sidebar.show()
        self._app.processEvents()

        # 1. Wordmark "kuro-notes" em minúsculas com família Iosevka / monospace no QSS
        self.assertEqual(sidebar.folder_label.text(), "kuro-notes")
        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            folder_block = qss.split("QLabel#FolderLabel {", 1)[1].split("}", 1)[0]
            self.assertIn("Iosevka", folder_block)
            self.assertIn("monospace", folder_block)
            self.assertIn("font-weight: 500;", folder_block)

            # 2. Sem fundo/borda separados em QTreeWidget#NoteTree::branch e ::item
            branch_block = qss.split("QTreeWidget#NoteTree::branch,", 1)[1].split("}", 1)[0]
            self.assertIn("background: transparent;", branch_block)
            self.assertIn("border: none;", branch_block)
            item_sel_block = qss.split("QTreeWidget#NoteTree::item:selected,", 1)[1].split("}", 1)[0]
            self.assertIn("background: transparent;", item_sel_block)
            self.assertIn("border: none;", item_sel_block)

        # 3. 4 ações preservadas no cabeçalho com tamanho uniforme
        for btn in (sidebar.new_btn, sidebar.new_folder_btn, sidebar.sort_btn, sidebar.folder_btn):
            self.assertEqual(btn.size().width(), 26)
            self.assertEqual(btn.size().height(), 26)
            self.assertFalse(btn.icon().isNull())

        # 4. Rodapé somente ícones com paridade i18n (en / pt_BR)
        try:
            for lang in (i18n.LANG_EN, i18n.LANG_PT_BR):
                i18n.set_language(lang)
                sidebar.retranslate_ui()
                self.assertEqual(sidebar.theme_btn.text(), "")
                self.assertEqual(sidebar.settings_btn.text(), "")
                self.assertFalse(sidebar.theme_btn.icon().isNull())
                self.assertFalse(sidebar.settings_btn.icon().isNull())
                self.assertTrue(sidebar.theme_btn.toolTip().strip())
                self.assertTrue(sidebar.theme_btn.accessibleName().strip())
                self.assertTrue(sidebar.settings_btn.toolTip().strip())
                self.assertTrue(sidebar.settings_btn.accessibleName().strip())
        finally:
            i18n.set_language(i18n.DEFAULT_LANGUAGE)

        # 5. Pintura da pílula contínua (drawRow / drawBranches) na raiz e em subpasta
        nested_item = sidebar._item_for(nested_note)
        root_item = sidebar._item_for(root_note)
        assert nested_item is not None and root_item is not None
        self.assertEqual(Path(nested_item.data(0, Qt.ItemDataRole.UserRole)).resolve(), nested_note.resolve())
        self.assertEqual(Path(root_item.data(0, Qt.ItemDataRole.UserRole)).resolve(), root_note.resolve())

        tree = sidebar.tree
        for target_item in (root_item, nested_item):
            tree.setCurrentItem(target_item)
            self._app.processEvents()
            idx = tree.indexFromItem(target_item)
            rect = tree.visualRect(idx)
            self.assertGreater(rect.height(), 0)

            img = QImage(tree.viewport().width(), max(rect.bottom() + 8, 60), QImage.Format.Format_ARGB32)
            img.fill(QColor("#F7F6F2"))
            painter = QPainter(img)
            opt = QStyleOptionViewItem()
            opt.rect = rect
            tree.drawRow(painter, opt, idx)
            painter.end()

            # A pílula contínua cobre tanto a área esquerda (branch) quanto a área do item sem vão
            mid_y = rect.top() + rect.height() // 2
            left_pill_px = img.pixelColor(12, mid_y)
            right_pill_px = img.pixelColor(tree.viewport().width() - 12, mid_y)
            self.assertEqual(left_pill_px.name(), tree._selected_bg.name())
            self.assertEqual(right_pill_px.name(), tree._selected_bg.name())

    def test_modernized_rounded_tooltips_and_controller(self) -> None:
        from PySide6.QtCore import QEvent, QPoint
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QPushButton

        from mdnotes import i18n
        from mdnotes.tooltip import (
            RoundedToolTipController,
            format_tooltip_text,
            split_tooltip_shortcut,
        )

        # QSS de QToolTip harmonizado nos 3 temas com border-radius 6px, padding 4px 8px
        # e superfície grafite escura no tema Claro
        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            tip_block = qss.split("QToolTip {", 1)[1].split("}", 1)[0]
            self.assertIn("border-radius: 6px;", tip_block)
            self.assertIn("padding: 4px 8px;", tip_block)
            self.assertIn("font-size: 11.5px;", tip_block)
            self.assertIn("border: 1px solid rgba(", tip_block)
            if theme_name == theme.LIGHT:
                self.assertIn("#22252B", tip_block)

        # Tooltips curtos sem frases de tutorial longas nem espaços duplos
        for lang in (i18n.LANG_EN, i18n.LANG_PT_BR):
            for key, val in i18n.TRANSLATIONS[lang].items():
                self.assertNotIn("  (", val, msg=f"Espaço duplo em {lang}:{key}")
            for tool_key in ("draw.tool.pen", "drawing.tool.chalk", "draw.tool.eraser"):
                txt = i18n.TRANSLATIONS[lang][tool_key]
                self.assertNotIn("click again to adjust", txt.lower())
                self.assertNotIn("clique novamente para ajustar", txt.lower())

        self.assertEqual(format_tooltip_text("Pen  (P / B)"), "Pen (P / B)")
        self.assertEqual(split_tooltip_shortcut("Pen (P / B)"), ("Pen", "P / B"))
        self.assertEqual(split_tooltip_shortcut("Reset zoom (Ctrl+0)"), ("Reset zoom", "Ctrl+0"))
        self.assertEqual(split_tooltip_shortcut("Highlighter"), ("Highlighter", ""))

        btn = self._track(QPushButton("Chalk"))
        btn.setToolTip("Chalk (C)")
        btn.show()
        ctrl = RoundedToolTipController()
        try:
            ctrl.attach_widget(btn)
            for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
                ctrl.apply_theme(theme.palette(theme_name))
            ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(5, 5), QPoint(120, 120))
            self.assertTrue(ctrl.eventFilter(btn, ev))
            self.assertTrue(ctrl.bubble.isVisible())
            # Linha única: label e badge de atalho separados
            self.assertFalse(ctrl.bubble._label.wordWrap())
            self.assertEqual(ctrl.bubble._label.text(), "Chalk")
            self.assertTrue(ctrl.bubble._shortcut_label.isVisible())
            self.assertEqual(ctrl.bubble._shortcut_label.text(), "C")

            # Leave oculta a bolha
            ctrl.eventFilter(btn, QEvent(QEvent.Type.Leave))
            self.assertFalse(ctrl.bubble.isVisible())

            # suppressTooltip evita sobrepor popover aberto
            btn.setProperty("suppressTooltip", True)
            self.assertTrue(ctrl.eventFilter(btn, ev))
            self.assertFalse(ctrl.bubble.isVisible())
        finally:
            ctrl.uninstall()

    def test_sidebar_natural_sorting_guides_and_footer_divider(self) -> None:
        ws = self.root / "natural_sort_ws"
        ws.mkdir()
        # Pastas com números e letras misturados (case-insensitive)
        (ws / "z_folder").mkdir()
        (ws / "Aula 10").mkdir()
        (ws / "aula 2").mkdir()
        (ws / "Aula 1").mkdir()
        (ws / "v1.10").mkdir()
        (ws / "v1.2").mkdir()
        # Arquivos fora de ordem na raiz
        for name in ("10.md", "2.md", "1.md", "3.md", "Powershell.md", "anotacoes.md"):
            (ws / name).write_text(f"# {name}\n", encoding="utf-8")
        # Arquivos dentro de pasta expandida
        for name in ("10.md", "2.md", "1.md", "3.md"):
            (ws / "Aula 1" / name).write_text(f"# {name}\n", encoding="utf-8")

        sidebar = self._track(Sidebar())
        sidebar.apply_theme(theme.palette(theme.LIGHT), False)
        sidebar.set_sort_order("name")
        sidebar.set_folder(ws)
        sidebar.set_notes(storage.list_notes(ws, sort_by="name"), None)

        top_labels = [
            sidebar.tree.topLevelItem(i).text(0)
            for i in range(sidebar.tree.topLevelItemCount())
        ]
        # Pastas primeiro em ordem natural case-insensitive, depois arquivos em ordem natural
        self.assertEqual(
            top_labels,
            [
                "Aula 1",
                "aula 2",
                "Aula 10",
                "v1.2",
                "v1.10",
                "z_folder",
                "1",
                "2",
                "3",
                "10",
                "anotacoes",
                "Powershell",
            ],
        )

        # Filhos dentro da pasta também seguem ordem natural
        aula1_item = sidebar.tree.topLevelItem(0)
        child_labels = [aula1_item.child(i).text(0) for i in range(aula1_item.childCount())]
        self.assertEqual(child_labels, ["1", "2", "3", "10"])

        # Footer separado em QFrame#SidebarFooter com divisória 1px nos 3 temas e respiro no topo da árvore
        self.assertEqual(sidebar.footer_frame.objectName(), "SidebarFooter")
        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            idx_footer = qss.index("QFrame#SidebarFooter")
            self.assertIn("border-top: 1px solid", qss[idx_footer : idx_footer + 180])
            idx_tree = qss.index("QTreeWidget#NoteTree {")
            self.assertIn("padding: 6px 0 4px 0;", qss[idx_tree : idx_tree + 180])

    def test_slim_scrollbars_and_topbar_status_indicator(self) -> None:
        from mdnotes import i18n

        for theme_name, expected_dot in (
            (theme.LIGHT, "#7BA38A"),
            (theme.DARK, "#6D9C7E"),
            (theme.BLUE, "#78A88C"),
        ):
            qss = theme.stylesheet(theme.palette(theme_name))
            idx_sb = qss.index("\nQScrollBar:vertical {")
            sb_block = qss[idx_sb : idx_sb + 260]
            self.assertIn("background: transparent;", sb_block)
            self.assertIn("width: 5px;", sb_block)
            self.assertIn("border-radius: 2px;", sb_block)
            self.assertIn("QGraphicsView#DrawCanvas QScrollBar:horizontal {", qss)
            self.assertIn("QAbstractScrollArea::corner {", qss)

            idx_dot = qss.index("QFrame#StatusDot {")
            dot_block = qss[idx_dot : idx_dot + 160]
            self.assertIn(f"background: {expected_dot};", dot_block)

        prev_lang = i18n.get_language()
        try:
            i18n.set_language("en")
            self.assertEqual(i18n.tr("topbar.status.saved"), "Saved")
            self.assertEqual(i18n.tr("topbar.status.saving"), "Saving…")
            self.assertEqual(i18n.tr("topbar.status.readonly"), "Read-only")

            i18n.set_language("pt_BR")
            self.assertEqual(i18n.tr("topbar.status.saved"), "Salvo")
            self.assertEqual(i18n.tr("topbar.status.saving"), "Editando…")
            self.assertEqual(i18n.tr("topbar.status.readonly"), "Somente leitura")
        finally:
            i18n.set_language(prev_lang)

    def test_sidebar_folder_open_icons_active_guides_and_root_separation(self) -> None:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QFont, QImage, QPainter

        from mdnotes.sidebar import (
            ACTIVE_FOLDER_ROLE,
            ICON_NAME_ROLE,
            ROOT_FILES_START_ROLE,
        )

        ws = self.root / "sidebar_hierarchy_ws"
        ws.mkdir()
        folder_a = ws / "FolderA"
        folder_b = ws / "FolderB"
        folder_a.mkdir()
        folder_b.mkdir()
        child_a = folder_a / "inside_a.md"
        child_b = folder_b / "inside_b.md"
        root_file_1 = ws / "loose_1.md"
        root_file_2 = ws / "loose_2.md"
        for p in (child_a, child_b, root_file_1, root_file_2):
            p.write_text("# note\n", encoding="utf-8")

        sidebar = self._track(Sidebar())
        sidebar.resize(260, 500)
        sidebar.show()
        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            p = theme.palette(theme_name)
            sidebar.apply_theme(p, theme.is_dark_theme(p))
            # Guia ativa sempre com opacidade/contraste maior que a guia inativa
            self.assertGreater(
                sidebar.tree._active_guide_color.alpha(),
                sidebar.tree._guide_color.alpha(),
            )

        sidebar.apply_theme(theme.palette(theme.LIGHT), False)
        sidebar.set_folder(ws)
        sidebar.set_notes(storage.list_notes(ws, sort_by="name"), None)
        self._app.processEvents()

        # Indentação mais generosa (18-20px)
        self.assertGreaterEqual(sidebar.tree.indentation(), 18)
        self.assertLessEqual(sidebar.tree.indentation(), 20)

        item_a = sidebar.tree.topLevelItem(0)
        item_b = sidebar.tree.topLevelItem(1)
        item_root1 = sidebar.tree.topLevelItem(2)
        item_root2 = sidebar.tree.topLevelItem(3)

        # Pastas recolhidas usam 'folder'; ao expandir alternam para 'folder_open'
        self.assertEqual(item_a.data(0, ICON_NAME_ROLE), "folder")
        item_a.setExpanded(True)
        self._app.processEvents()
        self.assertEqual(item_a.data(0, ICON_NAME_ROLE), "folder_open")
        item_a.setExpanded(False)
        self._app.processEvents()
        self.assertEqual(item_a.data(0, ICON_NAME_ROLE), "folder")

        # Separação entre pastas da raiz e primeiro arquivo solto da raiz
        self.assertTrue(bool(item_root1.data(0, ROOT_FILES_START_ROLE)))
        self.assertFalse(bool(item_root2.data(0, ROOT_FILES_START_ROLE)))
        idx_r1 = sidebar.tree.indexFromItem(item_root1)
        idx_r2 = sidebar.tree.indexFromItem(item_root2)
        self.assertGreater(
            sidebar.tree.visualRect(idx_r1).height(),
            sidebar.tree.visualRect(idx_r2).height(),
        )

        # Selecionar filho de FolderA destaca FolderA como pasta ativa e expande com folder_open
        sidebar.select(child_a)
        self._app.processEvents()
        self.assertTrue(item_a.isExpanded())
        self.assertEqual(item_a.data(0, ICON_NAME_ROLE), "folder_open")
        self.assertTrue(bool(item_a.data(0, ACTIVE_FOLDER_ROLE)))
        self.assertFalse(bool(item_b.data(0, ACTIVE_FOLDER_ROLE)))
        self.assertEqual(item_a.font(0).weight(), QFont.Weight.DemiBold)
        self.assertEqual(item_b.font(0).weight(), QFont.Weight.Medium)
        self.assertTrue(sidebar._is_direct_active_folder(folder_a.resolve()))
        self.assertFalse(sidebar._is_direct_active_folder(folder_b.resolve()))

        # Guia vertical contínua pintada mesmo na linha selecionada do filho
        child_item = item_a.child(0)
        child_idx = sidebar.tree.indexFromItem(child_item)
        self.assertTrue(sidebar.tree._is_row_selected(child_idx))
        indent = sidebar.tree.indentation()
        img = QImage(indent * 2, 28, QImage.Format.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        sidebar.tree.drawBranches(painter, QRect(0, 0, indent, 28), child_idx)
        painter.end()
        gx = indent // 2
        self.assertGreater(img.pixelColor(gx, 14).alpha(), 0)


if __name__ == "__main__":
    unittest.main()
