"""Testes unitários do motor puro `mdnotes/flashcard_io.py` (.apkg, .csv, .tsv)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from mdnotes.flashcard_io import (
    FlashcardIOError,
    ImportedCard,
    UnsupportedApkgFormatError,
    clean_anki_html,
    export_delimited,
    extract_cloze_front_back,
    import_apkg,
    import_delimited,
    import_flashcards_file,
)


def _build_anki_sqlite(
    db_path: Path,
    *,
    decks: dict[str, dict[str, object]],
    models: dict[str, dict[str, object]],
    notes: list[tuple[int, int, str, str]],
    cards: list[tuple[int, int, int]],
) -> bytes:
    """Cria um banco SQLite mínimo compatível com Anki (`col`, `notes`, `cards`)."""
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path))
        conn.executescript(
            """
            CREATE TABLE col (
                id INTEGER PRIMARY KEY,
                crt INTEGER NOT NULL,
                decks TEXT NOT NULL,
                models TEXT NOT NULL
            );
            CREATE TABLE notes (
                id INTEGER PRIMARY KEY,
                mid INTEGER NOT NULL,
                tags TEXT NOT NULL,
                flds TEXT NOT NULL
            );
            CREATE TABLE cards (
                id INTEGER PRIMARY KEY,
                nid INTEGER NOT NULL,
                did INTEGER NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO col (id, crt, decks, models) VALUES (1, 1700000000, ?, ?)",
            (json.dumps(decks), json.dumps(models)),
        )
        conn.executemany(
            "INSERT INTO notes (id, mid, tags, flds) VALUES (?, ?, ?, ?)",
            notes,
        )
        conn.executemany(
            "INSERT INTO cards (id, nid, did) VALUES (?, ?, ?)",
            cards,
        )
        conn.commit()
    finally:
        if conn is not None:
            conn.close()
    return db_path.read_bytes()


def _write_apkg(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


class FlashcardIOTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_clean_anki_html_and_cloze_extraction(self) -> None:
        raw = (
            "<style>.x{color:red}</style>"
            "<script>alert(1)</script>"
            "<div>Art. 5&ordm; &amp; caput<br>Linha 2</div>"
            "<p>Paragrafo</p>"
            "<ul><li>Item A</li><li>Item B</li></ul>"
            "[sound:audio1.mp3]"
            '<img src="foo.png" alt="Diagrama"><img src="bare.png">'
        )
        cleaned = clean_anki_html(raw)
        self.assertNotIn("<script>", cleaned)
        self.assertNotIn("alert(1)", cleaned)
        self.assertNotIn("[sound:", cleaned)
        self.assertNotIn("<img", cleaned)
        self.assertIn("Art. 5º & caput", cleaned)
        self.assertIn("Linha 2", cleaned)
        self.assertIn("Paragrafo", cleaned)
        self.assertIn("- Item A", cleaned)
        self.assertIn("[Diagrama]", cleaned)

        front, back = extract_cloze_front_back(
            "A capital do Brasil é {{c1::Brasília::cidade}}.",
            "Inaugurada em 1960",
        )
        self.assertEqual(front, "A capital do Brasil é [cidade].")
        self.assertEqual(back, "A capital do Brasil é Brasília.\n\nInaugurada em 1960")

    def test_import_apkg_anki2_html_tags_cloze_multideck_and_dedup(self) -> None:
        db_bytes = _build_anki_sqlite(
            self.root / "src.sqlite",
            decks={
                "10": {"id": 10, "name": "Direito::Administrativo"},
                "20": {"id": 20, "name": "Informatica"},
            },
            models={
                "100": {"id": 100, "name": "Basic", "type": 0},
                "200": {"id": 200, "name": "Cloze", "type": 1},
            },
            notes=[
                (1, 100, " lei8112 concurso ", "O que &eacute; <b>LIMPE</b>?\x1fLegalidade<br>Impessoalidade[sound:a.mp3]"),
                (2, 100, " lei8112 ", "O que é LIMPE?\x1fLegalidade\nImpessoalidade"),  # duplicata do 1
                (3, 200, " redes ", "O protocolo {{c1::TCP}} garante entrega.\x1fCamada de transporte"),
                (4, 100, "", "Só frente sem verso\x1f"),  # vazio -> skipped_empty
            ],
            cards=[
                (1001, 1, 10),
                (1002, 2, 10),
                (1003, 3, 20),
                (1004, 4, 20),
            ],
        )
        apkg = _write_apkg(self.root / "estudo.apkg", {"collection.anki2": db_bytes})

        report = import_apkg(apkg, skip_duplicates=True)
        self.assertEqual(report.format, "apkg")
        self.assertEqual(report.imported, 2)
        self.assertEqual(report.duplicates, 1)
        self.assertEqual(report.skipped_empty, 1)
        self.assertEqual(report.decks_summary, {"Direito / Administrativo": 1, "Informatica": 1})

        c0, c1 = report.cards
        self.assertEqual(c0.deck, "Direito / Administrativo")
        self.assertEqual(c0.front, "O que é LIMPE?")
        self.assertEqual(c0.back, "Legalidade\nImpessoalidade")
        self.assertEqual(c0.tags, "lei8112, concurso")

        self.assertEqual(c1.deck, "Informatica")
        self.assertEqual(c1.front, "O protocolo [...] garante entrega.")
        self.assertEqual(c1.back, "O protocolo TCP garante entrega.\n\nCamada de transporte")
        self.assertEqual(c1.tags, "redes")

        # Sem deduplicação, importa o duplicado também
        report_all = import_apkg(apkg, skip_duplicates=False)
        self.assertEqual(report_all.imported, 3)
        self.assertEqual(report_all.duplicates, 0)

    def test_import_apkg_prefers_anki21_over_anki2(self) -> None:
        old_db = _build_anki_sqlite(
            self.root / "old.sqlite",
            decks={"1": {"id": 1, "name": "Old"}},
            models={"1": {"id": 1, "type": 0}},
            notes=[(1, 1, "", "Antigo\x1fResp antiga")],
            cards=[(1, 1, 1)],
        )
        new_db = _build_anki_sqlite(
            self.root / "new.sqlite",
            decks={"1": {"id": 1, "name": "Novo"}},
            models={"1": {"id": 1, "type": 0}},
            notes=[(1, 1, "", "Atual\x1fResp atual")],
            cards=[(1, 1, 1)],
        )
        apkg = _write_apkg(
            self.root / "both.apkg",
            {"collection.anki2": old_db, "collection.anki21": new_db},
        )
        report = import_apkg(apkg)
        self.assertEqual(report.imported, 1)
        self.assertEqual(report.cards[0].deck, "Novo")
        self.assertEqual(report.cards[0].front, "Atual")

    def test_import_apkg_anki21b_only_and_stub_raise_typed_error(self) -> None:
        apkg_only = _write_apkg(
            self.root / "modern_only.apkg",
            {"collection.anki21b": b"\x28\xb5\x2f\xfdFAKEZSTD"},
        )
        with self.assertRaises(UnsupportedApkgFormatError) as ctx:
            import_apkg(apkg_only)
        self.assertIn("anki21b", str(ctx.exception).lower())

        stub_db = _build_anki_sqlite(
            self.root / "stub.sqlite",
            decks={"1": {"id": 1, "name": "Default"}},
            models={"1": {"id": 1, "type": 0}},
            notes=[(1, 1, "", "Please update to the latest Anki version\x1fStub")],
            cards=[(1, 1, 1)],
        )
        apkg_stub = _write_apkg(
            self.root / "modern_stub.apkg",
            {"collection.anki21b": b"\x28\xb5\x2f\xfdFAKEZSTD", "collection.anki2": stub_db},
        )
        with self.assertRaises(UnsupportedApkgFormatError):
            import_apkg(apkg_stub)

    def test_import_apkg_rejects_invalid_zip_and_zip_slip(self) -> None:
        bad = self.root / "corrupt.apkg"
        bad.write_bytes(b"not a zip at all")
        with self.assertRaises(FlashcardIOError):
            import_apkg(bad)

        slip = _write_apkg(
            self.root / "slip.apkg",
            {"../escape.txt": b"evil", "collection.anki2": b"SQLite format 3\x00"},
        )
        with self.assertRaises(FlashcardIOError) as ctx:
            import_apkg(slip)
        self.assertIn("zip-slip", str(ctx.exception).lower())

    def test_import_csv_tsv_bom_semicolon_multiline_and_roundtrip_export(self) -> None:
        # CSV com BOM UTF-8, ponto-e-vírgula (Excel PT-BR), cabeçalho e célula multilinha
        csv_path = self.root / "excel_ptbr.csv"
        csv_text = (
            "frente;verso;baralho;tags\n"
            '"O que é\ncontrole interno?";"Art. 74 CF\nPoderes";Constitucional;cf88, controle\n'
            '"O que é\ncontrole interno?";"Art. 74 CF\nPoderes";Constitucional;cf88\n'
            "Sem verso;;Constitucional;\n"
        )
        csv_path.write_bytes(csv_text.encode("utf-8-sig"))

        rep = import_delimited(csv_path, skip_duplicates=True)
        self.assertEqual(rep.format, "csv")
        self.assertEqual(rep.delimiter, ";")
        self.assertEqual(rep.imported, 1)
        self.assertEqual(rep.duplicates, 1)
        self.assertEqual(rep.skipped_empty, 1)
        self.assertEqual(rep.cards[0].deck, "Constitucional")
        self.assertEqual(rep.cards[0].front, "O que é\ncontrole interno?")
        self.assertEqual(rep.cards[0].back, "Art. 74 CF\nPoderes")
        self.assertEqual(rep.cards[0].tags, "cf88, controle")

        # Exporta em TSV (com coluna deck) e reimporta verificando roundtrip exato
        tsv_out = self.root / "roundtrip.tsv"
        exported = export_delimited(
            [
                ImportedCard(front="Pergunta 1", back="Resposta 1", deck="Deck A", tags="t1, t2"),
                ImportedCard(front="Pergunta 2", back="Linha 1\nLinha 2", deck="Deck B", tags=""),
            ],
            tsv_out,
            include_deck=True,
        )
        self.assertEqual(exported, 2)
        self.assertTrue(tsv_out.resolve().is_file())

        rep_tsv = import_flashcards_file(tsv_out)
        self.assertEqual(rep_tsv.format, "tsv")
        self.assertEqual(rep_tsv.delimiter, "\t")
        self.assertEqual(rep_tsv.imported, 2)
        self.assertEqual(rep_tsv.cards[0].deck, "Deck A")
        self.assertEqual(rep_tsv.cards[1].back, "Linha 1\nLinha 2")

        # Arquivo binário inválido levanta erro amigável
        bin_csv = self.root / "invalid.csv"
        bin_csv.write_bytes(b"\x00\xff\xfe\x81\x8d")
        with self.assertRaises(FlashcardIOError):
            import_delimited(bin_csv)


class FlashcardIOUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self._widgets: list[object] = []

    def tearDown(self) -> None:
        for w in self._widgets:
            if hasattr(w, "cleanup"):
                w.cleanup()
            if hasattr(w, "close"):
                w.close()
            if hasattr(w, "deleteLater"):
                w.deleteLater()
        self._app.processEvents()
        self._tmp.cleanup()

    def test_import_apkg_csv_preview_cancel_anki21b_and_export_csv_tsv(self) -> None:
        from unittest.mock import patch

        from mdnotes import i18n, theme
        from mdnotes.flashcards import FlashcardsWidget

        widget = FlashcardsWidget(workspace=self.root)
        self._widgets.append(widget)
        widget.apply_theme(theme.palette(theme.BLUE))
        widget.show()
        self._app.processEvents()

        # 1) Import .apkg com pré-visualização: cancelar NÃO altera o store
        db_bytes = _build_anki_sqlite(
            self.root / "ui.sqlite",
            decks={"1": {"id": 1, "name": "Direito"}},
            models={"1": {"id": 1, "type": 0}},
            notes=[
                (1, 1, " tag1 ", "Pergunta 1\x1fResposta 1"),
                (2, 1, " tag2 ", "Pergunta 2\x1fResposta 2"),
            ],
            cards=[(1, 1, 1), (2, 2, 1)],
        )
        apkg = _write_apkg(self.root / "ui.apkg", {"collection.anki2": db_bytes})

        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(apkg), "")):
            widget.prompt_import_decks()
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_open)
        self.assertTrue(widget.overlay.import_preview_box.isVisible())
        self.assertFalse(widget.overlay.import_delim_container.isVisible())
        widget.overlay.dismiss()
        self._app.processEvents()
        self.assertEqual(widget.store.list_decks(), [])

        # Confirmar grava os cards e atualiza tabela
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(apkg), "")):
            widget.prompt_import_decks()
        self._app.processEvents()
        self.assertTrue(widget.overlay.submit_import())
        self._app.processEvents()
        decks = widget.store.list_decks()
        self.assertEqual(len(decks), 1)
        self.assertEqual(decks[0].name, "Direito")
        self.assertEqual(decks[0].total_count, 2)

        # 2) Import .csv com override de delimitador (;) e amostra visível
        csv_file = self.root / "lista.csv"
        csv_file.write_text("frente;verso;tags\nQ3;A3;prova\n", encoding="utf-8-sig")
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(csv_file), "")):
            widget.prompt_import_decks()
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_open)
        self.assertTrue(widget.overlay.import_delim_container.isVisible())
        self.assertEqual(widget.overlay.import_delim_combo.currentData(), ";")
        self.assertTrue(widget.overlay.submit_import())
        self._app.processEvents()
        self.assertEqual(len(widget.store.list_decks()), 2)

        # 3) Erro anki21b mostra aviso claro sem alterar baralhos
        bad_apkg = _write_apkg(
            self.root / "only21b.apkg",
            {"collection.anki21b": b"\x28\xb5\x2f\xfdFAKE"},
        )
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(bad_apkg), "")):
            widget.prompt_import_decks()
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_open)
        self.assertIn("anki21b", widget.overlay.confirm_message_label.text().lower())
        widget.overlay.dismiss()
        self.assertEqual(len(widget.store.list_decks()), 2)

        # 4) Exportar .csv e .tsv
        csv_out = self.root / "exported.csv"
        tsv_out = self.root / "exported.tsv"
        with patch(
            "PySide6.QtWidgets.QFileDialog.getSaveFileName",
            return_value=(str(csv_out), "CSV (*.csv)"),
        ):
            widget.prompt_export_decks(deck_id=decks[0].id)
        self.assertTrue(csv_out.resolve().is_file())
        self.assertIn("Pergunta 1", csv_out.read_text(encoding="utf-8"))

        with patch(
            "PySide6.QtWidgets.QFileDialog.getSaveFileName",
            return_value=(str(tsv_out), "TSV (*.tsv)"),
        ):
            widget.prompt_export_decks(deck_id=decks[0].id)
        self.assertTrue(tsv_out.resolve().is_file())
        self.assertIn("Pergunta 1\tResposta 1", tsv_out.read_text(encoding="utf-8"))

        # 5) Paridade en / pt_BR e 3 temas
        for key in (
            "flashcards.import.title",
            "flashcards.import.delimiter",
            "flashcards.import.skip_duplicates",
            "flashcards.export.filter_tsv",
        ):
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            self.assertIn("QFrame#FlashcardsImportPreviewBox", qss)


if __name__ == "__main__":
    unittest.main()
