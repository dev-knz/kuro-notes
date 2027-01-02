"""Gerenciador/Explorador de Flashcards (estilo 'Explorar' do Anki) e diálogo de edição."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QModelIndex, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons
from ..theme import BLUE, DARK, LIGHT, PALETTES, Palette, create_mono_font, create_ui_font, is_dark_theme
from .formatting import strip_card_formatting
from .overlay import FlashcardModalOverlay
from .scheduler import (
    MINUTES_PER_DAY,
    STATE_LEARNING,
    STATE_NEW,
    STATE_RELEARNING,
    ensure_utc,
    format_interval,
)
from .store import Card, FlashcardStore, FlashcardStoreError

if TYPE_CHECKING:
    from ..stats_widgets import StatsPalette

DECK_META_ROLE = int(Qt.ItemDataRole.UserRole) + 1


@dataclass(frozen=True)
class DeckRowMeta:
    """Metadados editoriais da linha de baralho (subtítulo e segmentos da microbarra)."""

    subtitle: str
    total_cards: int = 0
    mastered_count: int = 0
    review_count: int = 0
    learning_count: int = 0
    has_history: bool = False


class DeckTableItemDelegate(QStyledItemDelegate):
    """Pinta linhas da tabela de Flashcards sem bordas verticais, com microbarra de domínio."""

    MICROBAR_HEIGHT = 3.0
    MICROBAR_MAX_WIDTH = 156.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from ..stats_widgets import stats_colors

        self._palette: Palette = PALETTES[LIGHT]
        self._stats_colors: StatsPalette = stats_colors(self._palette)
        self._divider_color = QColor("#e2e0da")
        self._selected_bg = QColor(0, 0, 0, 11)
        self._hover_bg = QColor(0, 0, 0, 6)
        self._hovered_row: int = -1
        self._corner_radius = 0.0

    @property
    def divider_color(self) -> QColor:
        return self._divider_color

    def set_hovered_row(self, row: int) -> None:
        if row == self._hovered_row:
            return
        self._hovered_row = row
        parent = self.parent()
        if isinstance(parent, QAbstractItemView):
            parent.viewport().update()

    def set_theme(self, palette: Palette) -> None:
        from ..stats_widgets import stats_colors

        self._palette = palette
        self._stats_colors = stats_colors(palette)
        is_blue = palette.name == BLUE
        is_dark = is_dark_theme(palette)
        if is_blue:
            self._divider_color = QColor("#2B4468")
            self._selected_bg = QColor(116, 176, 234, 28)
            self._hover_bg = QColor(190, 216, 248, 16)
        elif is_dark:
            self._divider_color = QColor("#2A2E38")
            self._selected_bg = QColor(255, 255, 255, 14)
            self._hover_bg = QColor(255, 255, 255, 8)
        else:
            self._divider_color = QColor("#E8E5DE")
            self._selected_bg = QColor(38, 62, 86, 12)
            self._hover_bg = QColor(38, 62, 86, 7)

    @staticmethod
    def _effective_foreground(index: QModelIndex) -> QBrush | None:
        fg = index.data(Qt.ItemDataRole.ForegroundRole)
        if isinstance(fg, QBrush) and fg.style() != Qt.BrushStyle.NoBrush:
            return fg
        if isinstance(fg, QColor) and fg.isValid():
            return QBrush(fg)
        return None

    def _paint_deck_cell(
        self,
        painter: QPainter,
        rect: QRectF,
        title: str,
        meta: DeckRowMeta,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        left_pad = 0.0
        right_pad = 14.0
        avail_w = max(40.0, rect.width() - left_pad - right_pad)
        x = rect.left() + left_pad

        # 1) Nome do baralho (Inter Medium ~14.5px)
        name_font = create_ui_font()
        name_font.setPixelSize(14)
        name_font.setWeight(QFont.Weight.Medium)
        name_fm = QFontMetrics(name_font)
        elided_name = name_fm.elidedText(title, Qt.TextElideMode.ElideRight, int(avail_w))

        # 2) Subtítulo compacto abaixo
        sub_font = create_ui_font()
        sub_font.setPixelSize(11)
        sub_font.setWeight(QFont.Weight.Normal)
        sub_fm = QFontMetrics(sub_font)
        elided_sub = sub_fm.elidedText(meta.subtitle, Qt.TextElideMode.ElideRight, int(avail_w))

        block_h = 19.0 + 15.0 + 5.0 + self.MICROBAR_HEIGHT
        top_y = rect.top() + max(6.0, (rect.height() - block_h) * 0.5)

        painter.setFont(name_font)
        painter.setPen(QColor(self._palette.text_strong))
        painter.drawText(
            QRectF(x, top_y, avail_w, 19.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_name,
        )

        sub_y = top_y + 19.0
        painter.setFont(sub_font)
        painter.setPen(QColor(self._palette.muted))
        painter.drawText(
            QRectF(x, sub_y, avail_w, 15.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_sub,
        )

        # 3) Microbarra horizontal de progresso (3px, cantos arredondados)
        bar_y = sub_y + 15.0 + 5.0
        bar_w = min(self.MICROBAR_MAX_WIDTH, avail_w)
        bar_h = self.MICROBAR_HEIGHT
        radius = bar_h * 0.5
        track_rect = QRectF(x, bar_y, bar_w, bar_h)

        track_path = QPainterPath()
        track_path.addRoundedRect(track_rect, radius, radius)

        c = self._stats_colors
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(c.bar_track)
        painter.drawPath(track_path)

        # Baralho sem cards ou sem progresso/histórico exibe apenas a trilha neutra vazia
        has_progress = (
            meta.total_cards > 0
            and (meta.mastered_count > 0 or meta.review_count > 0 or meta.learning_count > 0)
        )
        if has_progress:
            painter.save()
            painter.setClipPath(track_path)
            segments = (
                (meta.mastered_count, c.mastered_fill),
                (meta.review_count, c.review_fill),
                (meta.learning_count, c.learning_fill),
            )
            sx = x
            for count, seg_color in segments:
                if count <= 0:
                    continue
                seg_w = bar_w * (count / meta.total_cards)
                painter.setBrush(seg_color)
                painter.drawRect(QRectF(sx, bar_y, seg_w + 0.5, bar_h))
                sx += seg_w
            painter.restore()

        painter.restore()

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        is_hovered = (index.row() == self._hovered_row) and not is_selected

        # Controlamos seleção e hover e removemos foco pontilhado para evitar bordas
        # quebradas e preservar cores semânticas (New/Learning/Review/Total/0).
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        opt.state &= ~QStyle.StateFlag.State_Selected
        opt.state &= ~QStyle.StateFlag.State_MouseOver

        model = index.model()
        row_count = model.rowCount() if model is not None else 0
        is_last_row = row_count > 0 and index.row() == row_count - 1

        fg_brush = self._effective_foreground(index)
        if fg_brush is not None:
            opt.palette.setBrush(QPalette.ColorRole.Text, fg_brush)
            opt.palette.setBrush(QPalette.ColorRole.HighlightedText, fg_brush)
        elif is_selected:
            opt.palette.setBrush(
                QPalette.ColorRole.Text,
                opt.palette.brush(QPalette.ColorRole.HighlightedText),
            )

        if is_selected:
            painter.save()
            painter.fillRect(opt.rect, self._selected_bg)
            painter.restore()
        elif is_hovered:
            painter.save()
            painter.fillRect(opt.rect, self._hover_bg)
            painter.restore()

        meta = index.data(DECK_META_ROLE) if index.column() == 0 else None
        if isinstance(meta, DeckRowMeta):
            title = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            self._paint_deck_cell(painter, QRectF(opt.rect), title, meta)
        else:
            super().paint(painter, opt, index)

        # Divisor horizontal hairline de 1px apenas entre linhas (nunca na última linha)
        if not is_last_row:
            painter.save()
            painter.setPen(QPen(self._divider_color, 1))
            y_line = opt.rect.bottom()
            painter.drawLine(opt.rect.left(), y_line, opt.rect.right(), y_line)
            painter.restore()


def summarize_one_line(text: str, max_chars: int = 80) -> str:
    """Compacta texto multilinha em 1 linha limpa para exibição na tabela."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max(1, max_chars - 1)].rstrip() + "…"


def format_next_review(card: Card, *, now: datetime | None = None) -> str:
    """Formata a coluna 'Próxima revisão' com base no estado SM-2 e vencimento do card."""
    if card.state == STATE_NEW:
        return "Novo"
    ref = ensure_utc(now)
    delta_secs = (card.due_at - ref).total_seconds()
    if delta_secs <= 0:
        return "Agora"
    delta_days = delta_secs / (MINUTES_PER_DAY * 60.0)
    if delta_days < 30.0:
        return f"Em {format_interval(delta_days)}"
    return card.due_at.astimezone().strftime("%d/%m/%Y")


class CardBrowserWidget(QWidget):
    """Visão 'Gerenciar cards' com filtro por baralho, busca em tempo real e ações por linha."""

    backRequested = Signal()
    cardsChanged = Signal()

    def __init__(
        self,
        store: FlashcardStore,
        overlay: FlashcardModalOverlay | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FlashcardsDecksPage")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.store = store
        self._owns_overlay = overlay is None
        self.overlay = (
            overlay if overlay is not None else FlashcardModalOverlay(self, store=self.store)
        )
        self._palette: Palette | None = None
        self._selected_deck_id: int | None = None
        self._cards: list[Card] = []
        self._now: datetime | None = None
        self._search_timer = QTimer(self, singleShot=True, interval=180)
        self._search_timer.timeout.connect(self._reload_cards)

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 20, 28, 24)
        layout.setSpacing(14)

        # Barra superior: Voltar + Filtro por baralho + Busca em tempo real + Novo card
        top = QHBoxLayout()
        top.setSpacing(10)

        self.back_btn = QPushButton(i18n.tr("flashcards.browser.back"), self)
        self.back_btn.setObjectName("FlashcardsSecondaryBtn")
        self.back_btn.setIconSize(QSize(14, 14))
        self.back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_btn.setToolTip(i18n.tr("flashcards.browser.back_tooltip"))
        self.back_btn.clicked.connect(self.backRequested.emit)

        self.deck_filter_combo = QComboBox(self)
        self.deck_filter_combo.setMinimumWidth(170)
        self.deck_filter_combo.currentIndexChanged.connect(self._on_deck_filter_changed)

        self.search_input = QLineEdit(self)
        self.search_input.setObjectName("SidebarSearch")
        self.search_input.setPlaceholderText(i18n.tr("flashcards.browser.search_placeholder"))
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_input.returnPressed.connect(self.flush_search)
        self.search_input.installEventFilter(self)

        self.count_label = QLabel("0 cards", self)
        self.count_label.setObjectName("PanelBadge")

        self.new_card_btn = QPushButton(i18n.tr("flashcards.browser.new_card"), self)
        self.new_card_btn.setObjectName("FlashcardsPrimaryBtn")
        self.new_card_btn.setIconSize(QSize(14, 14))
        self.new_card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_card_btn.clicked.connect(self.prompt_new_card)

        top.addWidget(self.back_btn)
        top.addWidget(self.deck_filter_combo)
        top.addWidget(self.search_input, 1)
        top.addWidget(self.count_label)
        top.addWidget(self.new_card_btn)
        layout.addLayout(top)

        # Card da tabela
        self.table_card = QFrame(self)
        self.table_card.setObjectName("FlashcardsDeckCard")
        card_layout = QVBoxLayout(self.table_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        self.cards_table = QTableWidget(0, 6, self.table_card)
        self.cards_table.setObjectName("FlashcardsDeckTable")
        self.cards_table.setFrameShape(QFrame.Shape.NoFrame)
        self.cards_table.viewport().setAutoFillBackground(False)
        self._table_delegate = DeckTableItemDelegate(self.cards_table)
        self.cards_table.setItemDelegate(self._table_delegate)
        self.cards_table.setHorizontalHeaderLabels(
            ["Frente", "Verso", "Baralho", "Tags", "Próxima revisão", "Ações"]
        )
        self.cards_table.verticalHeader().setVisible(False)
        self.cards_table.setShowGrid(False)
        self.cards_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.cards_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.cards_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cards_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.cards_table.cellDoubleClicked.connect(self._on_row_double_clicked)
        self.cards_table.installEventFilter(self)

        header = self.cards_table.horizontalHeader()
        header.setFixedHeight(36)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.cards_table.setColumnWidth(5, 112)

        self.empty_label = QLabel(
            i18n.tr("flashcards.browser.empty"),
            self.table_card,
        )
        self.empty_label.setObjectName("EmptyListLabel")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setMinimumHeight(180)
        self.empty_label.hide()

        card_layout.addWidget(self.cards_table, 1)
        card_layout.addWidget(self.empty_label, 1)
        layout.addWidget(self.table_card, 1)

    # ------------------------------------------------------------------ #
    # API pública                                                        #
    # ------------------------------------------------------------------ #

    @property
    def selected_deck_id(self) -> int | None:
        return self._selected_deck_id

    @property
    def visible_cards(self) -> list[Card]:
        return list(self._cards)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self._table_delegate.set_theme(p)
        self.back_btn.setIcon(icons.icon("chevron_left", p.muted))
        self.new_card_btn.setIcon(
            icons.icon("plus", p.text_strong if p.name == BLUE else p.input_bg)
        )
        self._reload_cards()

    def open_for_deck(self, deck_id: int | None = None, *, clear_search: bool = True) -> None:
        """Abre o navegador filtrado por um baralho específico (ou todos se `None`)."""
        self._search_timer.stop()
        self._selected_deck_id = deck_id
        if clear_search:
            self.search_input.blockSignals(True)
            self.search_input.clear()
            self.search_input.blockSignals(False)
        self.refresh()

    def refresh(self) -> None:
        """Recarrega o dropdown de baralhos e a tabela de cards."""
        self._search_timer.stop()
        decks = self.store.list_decks(now=self._now)
        self.new_card_btn.setEnabled(self.store.workspace is not None and bool(decks))

        self.deck_filter_combo.blockSignals(True)
        self.deck_filter_combo.clear()
        self.deck_filter_combo.addItem("Todos os baralhos", None)
        chosen_idx = 0
        for idx, deck in enumerate(decks, start=1):
            self.deck_filter_combo.addItem(f"{deck.name} ({deck.total_count})", deck.id)
            if self._selected_deck_id is not None and deck.id == self._selected_deck_id:
                chosen_idx = idx
        if chosen_idx == 0:
            self._selected_deck_id = None
        self.deck_filter_combo.setCurrentIndex(chosen_idx)
        self.deck_filter_combo.blockSignals(False)

        self._reload_cards()

    def _on_deck_filter_changed(self, _index: int) -> None:
        self._search_timer.stop()
        data = self.deck_filter_combo.currentData()
        self._selected_deck_id = int(data) if data is not None else None
        self._reload_cards()

    def _on_search_text_changed(self, text: str) -> None:
        if not text.strip():
            self._search_timer.stop()
            self._reload_cards()
            return
        self._search_timer.start()

    def flush_search(self) -> None:
        """Executa imediatamente uma busca pendente, cancelando o debounce."""
        self._search_timer.stop()
        self._reload_cards()

    def _reload_cards(self) -> None:
        self._search_timer.stop()
        query = self.search_input.text()
        self._cards = self.store.list_cards(
            deck_id=self._selected_deck_id,
            search_query=query,
        )
        n = len(self._cards)
        self.count_label.setText("1 card" if n == 1 else f"{n} cards")
        self._populate_table()

    def _populate_table(self) -> None:
        self.cards_table.setRowCount(0)
        if not self._cards:
            self.cards_table.hide()
            self.empty_label.show()
            return

        self.empty_label.hide()
        self.cards_table.show()

        is_blue = self._palette is not None and self._palette.name == BLUE
        is_dark = self._palette is not None and self._palette.name == DARK
        col_new = QColor("#7CC2FA" if is_blue else ("#6fa0d1" if is_dark else "#3f6f9f"))
        col_learn = QColor("#E0B96A" if is_blue else ("#d99a4e" if is_dark else "#c07a2c"))
        col_rev = QColor("#76C7A3" if is_blue else ("#63ab8f" if is_dark else "#3f846b"))
        col_muted = QColor(self._palette.muted if self._palette else "#8f8e8a")
        mono_font = create_mono_font(pixel_size=11)

        img_icon = icons.icon("image_clean", col_muted.name())

        for row_idx, card in enumerate(self._cards):
            self.cards_table.insertRow(row_idx)
            self.cards_table.setRowHeight(row_idx, 42)

            front_plain = strip_card_formatting(card.front)
            front_summary = summarize_one_line(front_plain) if front_plain else (
                "[Imagem]" if card.front_image else ""
            )
            front_item = QTableWidgetItem(front_summary)
            front_item.setData(Qt.ItemDataRole.UserRole, card.id)
            front_tip = front_plain or "[Imagem]"
            if card.front_image:
                front_item.setIcon(img_icon)
                if front_plain:
                    front_tip = f"{front_plain}\n[Imagem anexada]"
            front_item.setToolTip(front_tip)
            self.cards_table.setItem(row_idx, 0, front_item)

            back_plain = strip_card_formatting(card.back)
            back_summary = summarize_one_line(back_plain) if back_plain else (
                "[Imagem]" if card.back_image else ""
            )
            back_item = QTableWidgetItem(back_summary)
            back_tip = back_plain or "[Imagem]"
            if card.back_image:
                back_item.setIcon(img_icon)
                if back_plain:
                    back_tip = f"{back_plain}\n[Imagem anexada]"
            back_item.setToolTip(back_tip)
            back_item.setForeground(col_muted)
            self.cards_table.setItem(row_idx, 1, back_item)

            deck_item = QTableWidgetItem(card.deck_name)
            self.cards_table.setItem(row_idx, 2, deck_item)

            tags_item = QTableWidgetItem(card.tags or "—")
            tags_item.setFont(mono_font)
            tags_item.setForeground(col_muted)
            self.cards_table.setItem(row_idx, 3, tags_item)

            due_text = format_next_review(card, now=self._now)
            due_item = QTableWidgetItem(due_text)
            due_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            due_item.setFont(mono_font)
            if card.state == STATE_NEW:
                due_item.setForeground(col_new)
            elif card.state in (STATE_LEARNING, STATE_RELEARNING):
                due_item.setForeground(col_learn)
            else:
                due_item.setForeground(col_rev)
            self.cards_table.setItem(row_idx, 4, due_item)

            # Coluna Ações: Editar, Resetar progresso, Excluir
            actions_w = QWidget(self.cards_table)
            actions_w.setObjectName("FlashcardsActionsCell")
            act_layout = QHBoxLayout(actions_w)
            act_layout.setContentsMargins(6, 4, 6, 4)
            act_layout.setSpacing(4)

            edit_btn = QToolButton(actions_w)
            edit_btn.setIcon(icons.icon("pencil", col_muted.name()))
            edit_btn.setIconSize(QSize(13, 13))
            edit_btn.setFixedSize(26, 26)
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.setToolTip(i18n.tr("flashcards.browser.edit_tooltip"))
            edit_btn.clicked.connect(lambda _=False, cid=card.id: self.edit_card(cid))

            reset_btn = QToolButton(actions_w)
            reset_btn.setIcon(icons.icon("rotate_ccw", col_muted.name()))
            reset_btn.setIconSize(QSize(13, 13))
            reset_btn.setFixedSize(26, 26)
            reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reset_btn.setToolTip(i18n.tr("flashcards.browser.reset_tooltip"))
            reset_btn.clicked.connect(lambda _=False, cid=card.id: self.reset_card(cid))

            del_btn = QToolButton(actions_w)
            del_btn.setIcon(icons.icon("trash", col_muted.name()))
            del_btn.setIconSize(QSize(13, 13))
            del_btn.setFixedSize(26, 26)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip(i18n.tr("flashcards.browser.delete_tooltip"))
            del_btn.clicked.connect(lambda _=False, cid=card.id: self.delete_card(cid))

            act_layout.addWidget(edit_btn)
            act_layout.addWidget(reset_btn)
            act_layout.addWidget(del_btn)
            act_layout.addStretch(1)
            self.cards_table.setItem(row_idx, 5, QTableWidgetItem(""))
            self.cards_table.setCellWidget(row_idx, 5, actions_w)

    def _on_row_double_clicked(self, row: int, _col: int) -> None:
        item = self.cards_table.item(row, 0)
        if item is not None:
            self.edit_card(int(item.data(Qt.ItemDataRole.UserRole)))

    # ------------------------------------------------------------------ #
    # Ações sobre cards (via overlay modal in-window)                    #
    # ------------------------------------------------------------------ #

    def prompt_new_card(self) -> None:
        decks = self.store.list_decks(now=self._now)
        if not decks:
            self.overlay.open_notice(
                "Flashcards", "Crie um baralho antes de adicionar um novo card."
            )
            return

        def _on_submit(
            deck_id: int,
            front: str,
            back: str,
            tags: str,
            front_image: str,
            back_image: str,
        ) -> str | None:
            try:
                self.store.create_card(
                    deck_id,
                    front,
                    back,
                    tags,
                    front_image=front_image,
                    back_image=back_image,
                    now=self._now,
                )
            except FlashcardStoreError as exc:
                return str(exc)
            self.refresh()
            self.cardsChanged.emit()
            return None

        self.overlay.open_card_editor(
            decks,
            selected_deck_id=self._selected_deck_id,
            on_submit=_on_submit,
        )

    def edit_card(self, card_id: int) -> None:
        card = self.store.get_card(card_id)
        if card is None:
            return
        decks = self.store.list_decks(now=self._now)

        def _on_submit(
            deck_id: int,
            front: str,
            back: str,
            tags: str,
            front_image: str,
            back_image: str,
        ) -> str | None:
            try:
                self.store.update_card(
                    card_id,
                    deck_id=deck_id,
                    front=front,
                    back=back,
                    tags=tags,
                    front_image=front_image,
                    back_image=back_image,
                    now=self._now,
                )
            except FlashcardStoreError as exc:
                return str(exc)
            self.refresh()
            self.cardsChanged.emit()
            return None

        self.overlay.open_card_editor(decks, card=card, on_submit=_on_submit)

    def reset_card(self, card_id: int, *, confirm: bool = True) -> None:
        card = self.store.get_card(card_id)
        if card is None:
            return

        def _do_reset() -> None:
            try:
                self.store.reset_card_progress(card_id, now=self._now)
            except FlashcardStoreError as exc:
                self.overlay.open_notice("Flashcards", str(exc))
                return
            self.refresh()
            self.cardsChanged.emit()

        if not confirm:
            _do_reset()
            return

        preview = summarize_one_line(strip_card_formatting(card.front) or "[Imagem]", max_chars=60)
        self.overlay.open_confirm(
            "Resetar progresso",
            f'Resetar o progresso SM-2 do card "{preview}" para Novo?',
            confirm_label="Resetar",
            danger=False,
            on_confirm=_do_reset,
        )

    def delete_card(self, card_id: int, *, confirm: bool = True) -> None:
        card = self.store.get_card(card_id)
        if card is None:
            return

        def _do_delete() -> None:
            self.store.delete_card(card_id)
            self.refresh()
            self.cardsChanged.emit()

        if not confirm:
            _do_delete()
            return

        preview = summarize_one_line(strip_card_formatting(card.front) or "[Imagem]", max_chars=60)
        self.overlay.open_confirm(
            "Excluir card",
            f'Deseja excluir permanentemente o card "{preview}"?',
            confirm_label="Excluir",
            danger=True,
            on_confirm=_do_delete,
        )

    def _step_table_selection(self, delta: int) -> bool:
        """Move a seleção da tabela de cards para cima (-1) ou para baixo (+1)."""
        count = self.cards_table.rowCount()
        if count <= 0:
            return False
        cur = self.cards_table.currentRow()
        if cur < 0:
            target = 0 if delta > 0 else count - 1
        else:
            target = max(0, min(count - 1, cur + delta))
        self.cards_table.setCurrentCell(target, 0)
        self.cards_table.selectRow(target)
        item = self.cards_table.item(target, 0)
        if item is not None:
            self.cards_table.scrollToItem(item)
        return True

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and not self.overlay.is_open:
            key = event.key()
            if obj is self.search_input and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                delta = 1 if key == Qt.Key.Key_Down else -1
                if self._step_table_selection(delta):
                    self.cards_table.setFocus()
                    return True
            if obj is self.cards_table:
                if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                    delta = 1 if key == Qt.Key.Key_Down else -1
                    if self._step_table_selection(delta):
                        return True
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    row = self.cards_table.currentRow()
                    if row >= 0:
                        self._on_row_double_clicked(row, 0)
                        return True
                elif key == Qt.Key.Key_Escape:
                    self.backRequested.emit()
                    return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            if self.overlay.is_open:
                self.overlay.dismiss()
            else:
                self.backRequested.emit()
            event.accept()
            return
        if not self.overlay.is_open and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            delta = 1 if key == Qt.Key.Key_Down else -1
            if self._step_table_selection(delta):
                event.accept()
                return
        if (
            not self.overlay.is_open
            and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self.cards_table.currentRow() >= 0
        ):
            self._on_row_double_clicked(self.cards_table.currentRow(), 0)
            event.accept()
            return
        super().keyPressEvent(event)

    def retranslate_ui(self) -> None:
        self.back_btn.setText(i18n.tr("flashcards.browser.back"))
        self.back_btn.setToolTip(i18n.tr("flashcards.browser.back_tooltip"))
        self.search_input.setPlaceholderText(i18n.tr("flashcards.browser.search_placeholder"))
        self.new_card_btn.setText(i18n.tr("flashcards.browser.new_card"))
        self.empty_label.setText(i18n.tr("flashcards.browser.empty"))
        self.refresh()
