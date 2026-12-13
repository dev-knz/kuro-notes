"""Testes unitários para importação e exportação de flashcards (JSON e CSV/TXT Anki)."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mdnotes.flashcards.scheduler import (
    DEFAULT_EASE_FACTOR,
    STATE_NEW,
    STATE_REVIEW,
    Rating,
)
from mdnotes.flashcards.store import FlashcardStore, FlashcardStoreError
from mdnotes.flashcards.transfer import (
    DUPLICATE_SKIP,
    DUPLICATE_UPDATE,
    export_decks,
    import_decks,
    parse_import_file,
)


class FlashcardsTransferTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws_src = self.root / "ws_src"
        self.ws_dst = self.root / "ws_dst"
        self.ws_src.mkdir()
        self.ws_dst.mkdir()
        self.now = datetime(2026, 12, 13, 15, 0, 0, tzinfo=timezone.utc)
        self.store = FlashcardStore(self.ws_src)
        self.dst_store = FlashcardStore(self.ws_dst)

    def tearDown(self) -> None:
        self.store.close()
        self.dst_store.close()
        self._tmp.cleanup()

    def test_json_export_and_import_preserves_sm2_progress_single_deck(self) -> None:
        deck = self.store.create_deck("Biologia", now=self.now)
        c1 = self.store.create_card(
            deck.id,
            "O que é mitose?",
            "Divisão celular equacional.",
            "biologia, celular",
            now=self.now,
        )
        c2 = self.store.create_card(
            deck.id,
            "O que é ATP?",
            "Adenosina trifosfato.",
            "bioquimica",
            now=self.now,
        )
        # Gradua c1 com Easy (4 dias, ease 2.65, reps=1) e depois Good (6 dias, reps=2)
        c1_rev = self.store.review_card(c1.id, Rating.EASY, now=self.now)
        c1_rev = self.store.review_card(
            c1_rev.id, Rating.GOOD, now=self.now + timedelta(days=4)
        )

        out_path = self.root / "biologia.json"
        exp = export_decks(self.store, out_path, deck_id=deck.id, now=self.now)
        self.assertEqual(exp.format, "json")
        self.assertEqual(exp.deck_count, 1)
        self.assertEqual(exp.card_count, 2)
        self.assertTrue(out_path.is_file())

        raw = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["deck"], "Biologia")
        self.assertEqual(len(raw["cards"]), 2)
        first = raw["cards"][0]
        for key in ("front", "back", "tags", "due_date", "interval", "ease_factor", "repetitions"):
            self.assertIn(key, first)

        # Importa em workspace limpo preservando progresso
        res = import_decks(self.dst_store, out_path, now=self.now)
        self.assertEqual(res.imported, 2)
        self.assertEqual(res.updated, 0)
        self.assertEqual(res.skipped_duplicates, 0)
        self.assertEqual(res.decks_created, ("Biologia",))

        dst_deck = self.dst_store.get_deck_by_name("Biologia", now=self.now)
        self.assertIsNotNone(dst_deck)
        assert dst_deck is not None
        cards = self.dst_store.list_cards(deck_id=dst_deck.id)
        self.assertEqual(len(cards), 2)

        imp_c1 = next(c for c in cards if c.front == c1.front)
        imp_c2 = next(c for c in cards if c.front == c2.front)

        self.assertEqual(imp_c1.state, STATE_REVIEW)
        self.assertEqual(imp_c1.interval, c1_rev.interval)
        self.assertAlmostEqual(imp_c1.ease_factor, c1_rev.ease_factor, places=4)
        self.assertEqual(imp_c1.repetitions, c1_rev.repetitions)
        self.assertEqual(imp_c1.due_at, c1_rev.due_at)
        self.assertEqual(imp_c1.tags, "biologia, celular")

        self.assertEqual(imp_c2.state, STATE_NEW)
        self.assertEqual(imp_c2.repetitions, 0)
        self.assertEqual(imp_c2.interval, 0.0)

    def test_json_export_and_import_all_decks(self) -> None:
        d1 = self.store.create_deck("Algoritmos", now=self.now)
        d2 = self.store.create_deck("História", now=self.now)
        self.store.create_card(d1.id, "Big-O busca binária?", "O(log n)", "cs", now=self.now)
        self.store.create_card(d2.id, "Independência do Brasil?", "1822", "brasil", now=self.now)

        backup_path = self.root / "backup-completo.json"
        exp = export_decks(self.store, backup_path, deck_id=None, now=self.now)
        self.assertEqual(exp.deck_count, 2)
        self.assertEqual(exp.card_count, 2)

        res = import_decks(self.dst_store, backup_path, now=self.now)
        self.assertEqual(res.imported, 2)
        self.assertEqual(set(res.decks_created), {"Algoritmos", "História"})
        self.assertEqual(len(self.dst_store.list_decks(now=self.now)), 2)

    def test_json_import_without_or_with_invalid_schedule_initializes_as_new(self) -> None:
        payload = {
            "deck": "Química",
            "cards": [
                {
                    "front": "Símbolo do ouro?",
                    "back": "Au",
                    "tags": ["elementos", "metais"],
                },
                {
                    "front": "Símbolo da prata?",
                    "back": "Ag",
                    "tags": "elementos",
                    "due_date": "data-invalida",
                    "interval": -5,
                    "ease_factor": 0.5,
                    "repetitions": -1,
                },
                {
                    "front": "Água?",
                    "back": "H2O",
                    "due_date": "2026-12-20T12:00:00Z",
                    "interval": 7,
                    "ease_factor": 2.4,
                    "repetitions": 2,
                },
            ],
        }
        src_path = self.root / "quimica.json"
        src_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        res = import_decks(self.dst_store, src_path, now=self.now)
        self.assertEqual(res.imported, 3)

        deck = self.dst_store.get_deck_by_name("Química", now=self.now)
        assert deck is not None
        cards = {c.front: c for c in self.dst_store.list_cards(deck_id=deck.id)}

        # Sem metadados -> novo pronto para revisão
        au = cards["Símbolo do ouro?"]
        self.assertEqual(au.state, STATE_NEW)
        self.assertEqual(au.interval, 0.0)
        self.assertEqual(au.ease_factor, DEFAULT_EASE_FACTOR)
        self.assertEqual(au.repetitions, 0)
        self.assertEqual(au.tags, "elementos, metais")

        # Metadados inválidos -> fallback seguro para novo
        ag = cards["Símbolo da prata?"]
        self.assertEqual(ag.state, STATE_NEW)
        self.assertEqual(ag.interval, 0.0)
        self.assertEqual(ag.ease_factor, DEFAULT_EASE_FACTOR)
        self.assertEqual(ag.repetitions, 0)

        # Metadados válidos sem campo 'state' -> inferido como review
        h2o = cards["Água?"]
        self.assertEqual(h2o.state, STATE_REVIEW)
        self.assertEqual(h2o.interval, 7.0)
        self.assertAlmostEqual(h2o.ease_factor, 2.4, places=4)
        self.assertEqual(h2o.repetitions, 2)
        self.assertEqual(h2o.due_at, datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc))

    def test_csv_export_anki_compatible_utf8(self) -> None:
        deck = self.store.create_deck("Português", now=self.now)
        self.store.create_card(
            deck.id,
            'Qual o plural de "cidadão"?',
            "Cidadãos, com acento circunflexo.",
            "gramática, ortografia",
            now=self.now,
        )
        self.store.create_card(
            deck.id,
            "Linha 1\nLinha 2",
            "Resposta multilinha",
            "",
            now=self.now,
        )

        csv_path = self.root / "portugues.csv"
        exp = export_decks(self.store, csv_path, deck_id=deck.id, fmt="csv", now=self.now)
        self.assertEqual(exp.format, "csv")
        self.assertEqual(exp.card_count, 2)

        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))

        self.assertEqual(rows[0], ["front", "back", "tags"])
        self.assertEqual(
            rows[1],
            ['Qual o plural de "cidadão"?', "Cidadãos, com acento circunflexo.", "gramática, ortografia"],
        )
        self.assertEqual(rows[2], ["Linha 1\nLinha 2", "Resposta multilinha", ""])

    def test_csv_and_txt_import_delimiters_comma_semicolon_and_tab(self) -> None:
        # 1. Vírgula com cabeçalho e campos entre aspas
        comma_file = self.root / "Geografia.csv"
        comma_file.write_text(
            'front,back,tags\n'
            '"Capital do Brasil, DF?",Brasília,"geografia, brasil"\n'
            'Maior rio do Brasil?,Amazonas,hidrografia\n',
            encoding="utf-8",
        )
        r_comma = import_decks(self.dst_store, comma_file, now=self.now)
        self.assertEqual(r_comma.imported, 2)
        self.assertEqual(r_comma.decks_created, ("Geografia",))

        geo_deck = self.dst_store.get_deck_by_name("Geografia", now=self.now)
        assert geo_deck is not None
        geo_cards = self.dst_store.list_cards(deck_id=geo_deck.id)
        self.assertEqual(geo_cards[0].front, "Capital do Brasil, DF?")
        self.assertEqual(geo_cards[0].tags, "geografia, brasil")
        self.assertEqual(geo_cards[0].state, STATE_NEW)

        # 2. Ponto-e-vírgula (estilo Excel PT-BR) com cabeçalho em português
        semi_file = self.root / "Fisica.csv"
        semi_file.write_text(
            "frente;verso;tags\n"
            "2ª Lei de Newton;F = m · a;mecanica\n"
            "Velocidade da luz;~300.000 km/s;optica, fisica\n",
            encoding="utf-8-sig",
        )
        r_semi = import_decks(self.dst_store, semi_file, now=self.now)
        self.assertEqual(r_semi.imported, 2)
        self.assertEqual(r_semi.decks_created, ("Fisica",))

        fis_deck = self.dst_store.get_deck_by_name("Fisica", now=self.now)
        assert fis_deck is not None
        fis_cards = self.dst_store.list_cards(deck_id=fis_deck.id)
        self.assertEqual(fis_cards[0].back, "F = m · a")
        self.assertEqual(fis_cards[1].tags, "optica, fisica")

        # 3. Tabulação (\t) com diretivas padrão de exportação do Anki (.txt)
        tab_file = self.root / "export_anki.txt"
        tab_file.write_text(
            "#separator:tab\n"
            "#html:false\n"
            "#deck:Anatomia\n"
            "Maior osso do corpo humano?\tFêmur\tanatomia\n"
            "Quantas câmaras tem o coração?\t4 câmaras\tcardiologia\n",
            encoding="utf-8",
        )
        r_tab = import_decks(self.dst_store, tab_file, now=self.now)
        self.assertEqual(r_tab.imported, 2)
        self.assertEqual(r_tab.decks_created, ("Anatomia",))

        anat_deck = self.dst_store.get_deck_by_name("Anatomia", now=self.now)
        assert anat_deck is not None
        anat_cards = self.dst_store.list_cards(deck_id=anat_deck.id)
        self.assertEqual(len(anat_cards), 2)
        self.assertEqual(anat_cards[0].front, "Maior osso do corpo humano?")
        self.assertEqual(anat_cards[0].back, "Fêmur")
        self.assertEqual(anat_cards[0].state, STATE_NEW)

        # 4. Tabulação (\t) sem diretivas e sem cabeçalho
        tab_plain = self.root / "Vocabulario.txt"
        tab_plain.write_text(
            "Apple\tMaçã\tingles\n"
            "Book\tLivro\tingles\n",
            encoding="utf-8",
        )
        r_plain = import_decks(self.dst_store, tab_plain, now=self.now)
        self.assertEqual(r_plain.imported, 2)
        self.assertEqual(r_plain.decks_created, ("Vocabulario",))

    def test_import_target_deck_and_duplicate_skip_and_update(self) -> None:
        existing = self.dst_store.create_deck("Meu Baralho", now=self.now)
        orig = self.dst_store.create_card(
            existing.id,
            "Pergunta A",
            "Resposta antiga",
            "antiga",
            now=self.now,
        )

        # Arquivo com 1 duplicata contra DB, 1 card novo e 1 duplicata interna
        csv_file = self.root / "lote.csv"
        csv_file.write_text(
            "front,back,tags\n"
            "Pergunta A,Resposta nova,nova\n"
            "Pergunta B,Resposta B,tagB\n"
            "Pergunta B,Resposta B duplicada,tagB2\n",
            encoding="utf-8",
        )

        # Modo SKIP: ignora Pergunta A (já existe) e a 2ª Pergunta B (duplicata no arquivo)
        r_skip = import_decks(
            self.dst_store,
            csv_file,
            target_deck_id=existing.id,
            on_duplicate=DUPLICATE_SKIP,
            now=self.now,
        )
        self.assertEqual(r_skip.imported, 1)
        self.assertEqual(r_skip.updated, 0)
        self.assertEqual(r_skip.skipped_duplicates, 2)
        self.assertEqual(r_skip.target_decks, ("Meu Baralho",))

        reloaded_a = self.dst_store.get_card(orig.id)
        assert reloaded_a is not None
        self.assertEqual(reloaded_a.back, "Resposta antiga")

        # Modo UPDATE: atualiza Pergunta A e Pergunta B sem criar duplicatas
        r_upd = import_decks(
            self.dst_store,
            csv_file,
            target_deck_id=existing.id,
            on_duplicate=DUPLICATE_UPDATE,
            now=self.now,
        )
        self.assertEqual(r_upd.imported, 0)
        self.assertEqual(r_upd.updated, 3)
        self.assertEqual(r_upd.skipped_duplicates, 0)

        cards = {c.front: c for c in self.dst_store.list_cards(deck_id=existing.id)}
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards["Pergunta A"].back, "Resposta nova")
        self.assertEqual(cards["Pergunta A"].tags, "nova")
        self.assertEqual(cards["Pergunta B"].back, "Resposta B duplicada")
        self.assertEqual(cards["Pergunta B"].tags, "tagB2")

    def test_invalid_files_raise_store_error(self) -> None:
        empty_file = self.root / "vazio.csv"
        empty_file.write_text("   \n", encoding="utf-8")
        with self.assertRaises(FlashcardStoreError):
            parse_import_file(empty_file)

        bad_json = self.root / "quebrado.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        with self.assertRaises(FlashcardStoreError):
            parse_import_file(bad_json)

        missing = self.root / "nao_existe.json"
        with self.assertRaises(FlashcardStoreError):
            import_decks(self.dst_store, missing)


class FlashcardsImportExportUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self._widgets: list[object] = []

    def tearDown(self) -> None:
        for w in reversed(self._widgets):
            if hasattr(w, "cleanup"):
                w.cleanup()
            if hasattr(w, "close"):
                w.close()
        self._app.processEvents()
        self._tmp.cleanup()

    def test_widget_export_and_import_flows_with_toast(self) -> None:
        from PySide6.QtWidgets import QMainWindow

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        host = QMainWindow()
        host.resize(1100, 720)
        widget = FlashcardsWidget(workspace=self.ws, parent=host)
        self._widgets.extend([widget, host])
        host.setCentralWidget(widget)
        widget.apply_theme(theme.palette(theme.DARK))
        host.show()
        self._app.processEvents()

        # Sem baralhos: Importar habilitado, Exportar desabilitado
        self.assertTrue(widget.import_btn.isEnabled())
        self.assertFalse(widget.export_btn.isEnabled())

        # Cria baralho e card
        deck = widget.store.create_deck("Linux")
        widget.store.create_card(deck.id, "Comando listar arquivos?", "ls", "cli")
        widget.refresh()
        self.assertTrue(widget.export_btn.isEnabled())

        # 1. Exportar via botão do cabeçalho -> overlay -> QFileDialog (.json)
        out_json = self.root / "linux_backup.json"
        widget.prompt_export_decks()
        self.assertTrue(widget.overlay.is_open)
        self.assertEqual(widget.overlay.pages.currentIndex(), widget.overlay._PAGE_EXPORT)

        with patch(
            "mdnotes.flashcards.widget.QFileDialog.getSaveFileName",
            return_value=(str(out_json), "Backup completo JSON (*.json)"),
        ):
            widget.overlay.submit_export()
        self._app.processEvents()

        self.assertTrue(out_json.is_file())
        self.assertFalse(widget.toast_frame.isHidden())
        self.assertIn("JSON", widget.toast_message)

        # 2. Exportar baralho específico em CSV sem extensão (deve completar .csv pelo filtro)
        out_csv_no_ext = self.root / "linux_anki"
        with patch(
            "mdnotes.flashcards.widget.QFileDialog.getSaveFileName",
            return_value=(str(out_csv_no_ext), "CSV compatível com Anki (*.csv)"),
        ):
            widget.prompt_export_decks(deck_id=deck.id)
        self._app.processEvents()

        expected_csv = out_csv_no_ext.with_suffix(".csv")
        self.assertTrue(expected_csv.is_file())
        self.assertIn("CSV", widget.toast_message)

        # 3. Importar CSV com 1 duplicata e 1 card novo em baralho existente
        import_csv = self.root / "novos_linux.csv"
        import_csv.write_text(
            "front;back;tags\n"
            "Comando listar arquivos?;ls -la;cli\n"
            "Comando mostrar diretório atual?;pwd;cli\n",
            encoding="utf-8",
        )
        with patch(
            "mdnotes.flashcards.widget.QFileDialog.getOpenFileName",
            return_value=(str(import_csv), "CSV / Anki (*.csv *.txt)"),
        ):
            widget.prompt_import_decks()
        self._app.processEvents()

        self.assertTrue(widget.overlay.is_open)
        self.assertEqual(widget.overlay.pages.currentIndex(), widget.overlay._PAGE_IMPORT)

        # Seleciona o baralho existente "Linux" e modo "skip" (padrão)
        idx = widget.overlay.import_deck_combo.findData(deck.id)
        self.assertGreaterEqual(idx, 1)
        widget.overlay.import_deck_combo.setCurrentIndex(idx)
        self.assertTrue(widget.overlay.submit_import())
        self._app.processEvents()

        self.assertFalse(widget.overlay.is_open)
        self.assertEqual(len(widget.store.list_cards(deck_id=deck.id)), 2)
        self.assertFalse(widget.toast_frame.isHidden())
        self.assertIn("1 card importado", widget.toast_message)
        self.assertIn("1 duplicata ignorada", widget.toast_message)


if __name__ == "__main__":
    unittest.main()
