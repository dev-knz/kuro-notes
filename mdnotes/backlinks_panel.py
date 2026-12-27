"""Painel de Conexões (Tags, Backlinks, Links de saída e Mini Grafo Local)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .graph_view import MODE_LOCAL, GraphView
from .link_index import BacklinkEntry, LinkIndex, OutgoingLinkEntry
from .theme import LIGHT, PALETTES, Palette


def _clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            w.hide()
            w.deleteLater()
        sub = item.layout()
        if sub is not None:
            _clear_layout(sub)


class BacklinksPanel(QWidget):
    """Painel de conexões da nota ativa: Tags, Backlinks, Links de saída e Mini Grafo."""

    nodeOpenRequested = Signal(str)
    nodeOpenToSideRequested = Signal(str)
    ghostCreateRequested = Signal(str, str)
    tagClicked = Signal(str)
    openGraphTabRequested = Signal()
    openGraphSideRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BacklinksPanel")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(0)
        self._palette: Palette = PALETTES[LIGHT]
        self._node_id: str | None = None
        self._index: LinkIndex | None = None
        self._graph_active: bool = False
        self._last_render_key: tuple[str | None, int, bool] | None = None

        self._build_ui()
        self.apply_theme(self._palette)
        self.retranslate_ui()

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.setObjectName("BacklinksSplitter")
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)

        # Área rolável para Tags, Backlinks, Links de saída (ou Resumo do Cofre no modo Grafo)
        self._scroll = QScrollArea(self.splitter)
        self._scroll.setObjectName("BacklinksScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._scroll.setMinimumWidth(0)
        self._scroll.setMinimumHeight(140)

        self._body = QWidget(self._scroll)
        self._body.setObjectName("BacklinksBody")
        self._body.setMinimumWidth(0)
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(12, 12, 12, 12)
        self._body_lay.setSpacing(14)

        self._empty_doc_label = QLabel(self._body)
        self._empty_doc_label.setObjectName("ConnectionsEmptyLabel")
        self._empty_doc_label.setWordWrap(True)
        self._empty_doc_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._body_lay.addWidget(self._empty_doc_label)

        # ---- Seção: Resumo do Cofre (exibida quando aba ativa é Grafo Global) ----
        self._vault_section = QWidget(self._body)
        vault_lay = QVBoxLayout(self._vault_section)
        vault_lay.setContentsMargins(0, 0, 0, 0)
        vault_lay.setSpacing(6)
        self._vault_header = QLabel(self._vault_section)
        self._vault_header.setObjectName("ConnectionsSectionHeader")
        vault_lay.addWidget(self._vault_header)
        self._vault_stats_list = QVBoxLayout()
        self._vault_stats_list.setContentsMargins(0, 0, 0, 0)
        self._vault_stats_list.setSpacing(3)
        vault_lay.addLayout(self._vault_stats_list)
        self._vault_section.hide()
        self._body_lay.addWidget(self._vault_section)

        # ---- Seção: Tags ----
        self._tags_section = QWidget(self._body)
        tags_sec_lay = QVBoxLayout(self._tags_section)
        tags_sec_lay.setContentsMargins(0, 0, 0, 0)
        tags_sec_lay.setSpacing(6)
        self._tags_header = QLabel(self._tags_section)
        self._tags_header.setObjectName("ConnectionsSectionHeader")
        tags_sec_lay.addWidget(self._tags_header)
        self._tags_wrap = QWidget(self._tags_section)
        self._tags_rows = QVBoxLayout(self._tags_wrap)
        self._tags_rows.setContentsMargins(0, 0, 0, 0)
        self._tags_rows.setSpacing(4)
        tags_sec_lay.addWidget(self._tags_wrap)
        self._body_lay.addWidget(self._tags_section)

        # ---- Seção: Backlinks ----
        self._backlinks_section = QWidget(self._body)
        bl_sec_lay = QVBoxLayout(self._backlinks_section)
        bl_sec_lay.setContentsMargins(0, 0, 0, 0)
        bl_sec_lay.setSpacing(5)
        self._backlinks_header = QLabel(self._backlinks_section)
        self._backlinks_header.setObjectName("ConnectionsSectionHeader")
        bl_sec_lay.addWidget(self._backlinks_header)
        self._backlinks_list = QVBoxLayout()
        self._backlinks_list.setContentsMargins(0, 0, 0, 0)
        self._backlinks_list.setSpacing(2)
        bl_sec_lay.addLayout(self._backlinks_list)
        self._body_lay.addWidget(self._backlinks_section)

        # ---- Seção: Links de saída ----
        self._outgoing_section = QWidget(self._body)
        out_sec_lay = QVBoxLayout(self._outgoing_section)
        out_sec_lay.setContentsMargins(0, 0, 0, 0)
        out_sec_lay.setSpacing(5)
        self._outgoing_header = QLabel(self._outgoing_section)
        self._outgoing_header.setObjectName("ConnectionsSectionHeader")
        out_sec_lay.addWidget(self._outgoing_header)
        self._outgoing_list = QVBoxLayout()
        self._outgoing_list.setContentsMargins(0, 0, 0, 0)
        self._outgoing_list.setSpacing(2)
        out_sec_lay.addLayout(self._outgoing_list)
        self._body_lay.addWidget(self._outgoing_section)

        self._body_lay.addStretch(1)
        self._scroll.setWidget(self._body)

        # ---- Mini Grafo Local com proporção equilibrada (~44%) e mínimo confortável ----
        self.mini_graph = GraphView(preview=True, parent=self.splitter)
        self.mini_graph.setMinimumHeight(220)
        self.mini_graph.set_mode(MODE_LOCAL)
        self.mini_graph.nodeOpenRequested.connect(self.nodeOpenRequested)
        self.mini_graph.nodeOpenToSideRequested.connect(self.nodeOpenToSideRequested)
        self.mini_graph.ghostCreateRequested.connect(self.ghostCreateRequested)
        self.mini_graph.expandToTabRequested.connect(self.openGraphTabRequested)
        self.mini_graph.expandToSideRequested.connect(self.openGraphSideRequested)

        self.splitter.addWidget(self._scroll)
        self.splitter.addWidget(self.mini_graph)
        self.splitter.setStretchFactor(0, 56)
        self.splitter.setStretchFactor(1, 44)
        self.splitter.setSizes([340, 260])

        root.addWidget(self.splitter, 1)

    # ------------------------------------------------------------------ #
    # Atualização de dados                                               #
    # ------------------------------------------------------------------ #

    def set_document(
        self,
        node_id: str | None,
        index: LinkIndex | None,
        *,
        graph_active: bool = False,
        force: bool = False,
    ) -> None:
        key = (node_id, index.version if index is not None else -1, bool(graph_active))
        if not force and key == self._last_render_key:
            return
        self._last_render_key = key
        self._node_id = node_id
        self._index = index
        self._graph_active = bool(graph_active)
        self._rebuild()

    def _rebuild(self) -> None:
        _clear_layout(self._vault_stats_list)
        _clear_layout(self._tags_rows)
        _clear_layout(self._backlinks_list)
        _clear_layout(self._outgoing_list)

        has_doc = bool(self._node_id and self._index is not None)
        show_vault = not has_doc and self._graph_active and self._index is not None

        self._vault_section.setVisible(show_vault)
        # Nunca duplica o mini grafo quando a aba principal ativa já é um GraphView
        self.mini_graph.setVisible(not self._graph_active)

        if show_vault and self._index is not None:
            self._empty_doc_label.hide()
            self._backlinks_section.hide()
            self._outgoing_section.hide()
            stats = self._index.vault_stats()
            self._vault_header.setText(i18n.tr("connections.vault.title"))
            rows = [
                (i18n.tr("connections.vault.notes"), int(stats["notes"])),
                (i18n.tr("connections.vault.pdfs"), int(stats["pdfs"])),
                (i18n.tr("connections.vault.drawings"), int(stats["drawings"])),
                (i18n.tr("connections.vault.links"), int(stats["links"])),
                (i18n.tr("connections.vault.orphans"), int(stats["orphans"])),
            ]
            for label_txt, value in rows:
                row = QFrame(self._vault_section)
                row.setObjectName("ConnectionsStatRow")
                r_lay = QHBoxLayout(row)
                r_lay.setContentsMargins(6, 3, 6, 3)
                r_lay.setSpacing(6)
                lbl = QLabel(label_txt, row)
                lbl.setObjectName("ConnectionsStatLabel")
                val = QLabel(str(value), row)
                val.setObjectName("ConnectionsStatValue")
                r_lay.addWidget(lbl, 1)
                r_lay.addWidget(val, 0)
                self._vault_stats_list.addWidget(row)

            vault_tags = [tag for tag, _cnt in stats["tags"]]
            self._tags_section.setVisible(bool(vault_tags))
            if vault_tags:
                self._tags_header.setText(f"{i18n.tr('connections.vault.tags')} ({len(vault_tags)})")
                self._populate_tags(vault_tags)
            return

        if not has_doc or self._index is None or not self._node_id:
            self._empty_doc_label.setText(i18n.tr("connections.empty.no_note"))
            self._empty_doc_label.show()
            self._tags_section.hide()
            self._backlinks_section.hide()
            self._outgoing_section.hide()
            if not self._graph_active:
                self.mini_graph.set_index_and_center(self._index, None, force=True)
            return

        tags = self._index.tags_for(self._node_id)
        backlinks = self._index.backlinks(self._node_id)
        outgoing = self._index.outgoing(self._node_id)

        if not tags and not backlinks and not outgoing:
            self._empty_doc_label.setText(i18n.tr("connections.empty.none"))
            self._empty_doc_label.show()
            self._tags_section.hide()
            self._backlinks_section.hide()
            self._outgoing_section.hide()
        else:
            self._empty_doc_label.hide()
            self._update_section_headers(len(tags), len(backlinks), len(outgoing))
            self._tags_section.setVisible(bool(tags))
            self._backlinks_section.setVisible(bool(backlinks))
            self._outgoing_section.setVisible(bool(outgoing))
            if tags:
                self._populate_tags(tags)
            if backlinks:
                self._populate_backlinks(backlinks)
            if outgoing:
                self._populate_outgoing(outgoing)

        if not self._graph_active:
            self.mini_graph.set_index_and_center(self._index, self._node_id, force=True)

    def _update_section_headers(self, n_tags: int, n_bl: int, n_out: int) -> None:
        self._tags_header.setText(f"{i18n.tr('connections.section.tags')} ({n_tags})")
        self._backlinks_header.setText(f"{i18n.tr('connections.section.backlinks')} ({n_bl})")
        self._outgoing_header.setText(f"{i18n.tr('connections.section.outgoing')} ({n_out})")

    def _populate_tags(self, tags: list[str]) -> None:
        if not tags:
            lbl = QLabel(i18n.tr("connections.empty.tags"), self._tags_wrap)
            lbl.setObjectName("ConnectionsEmptyLabel")
            self._tags_rows.addWidget(lbl)
            return

        # Empilha em linhas de até 3 pills para caber sem estourar a largura do painel
        row_lay: QHBoxLayout | None = None
        for idx, tag in enumerate(tags):
            if idx % 3 == 0:
                row_lay = QHBoxLayout()
                row_lay.setContentsMargins(0, 0, 0, 0)
                row_lay.setSpacing(4)
                self._tags_rows.addLayout(row_lay)
            btn = QPushButton(f"#{tag}", self._tags_wrap)
            btn.setObjectName("ConnectionsTagPill")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(
                lambda _c=False, t=tag: QTimer.singleShot(0, lambda tag_val=t: self.tagClicked.emit(tag_val))
            )
            assert row_lay is not None
            row_lay.addWidget(btn)
            if idx % 3 == 2 or idx == len(tags) - 1:
                row_lay.addStretch(1)

    def _populate_backlinks(self, backlinks: list[BacklinkEntry]) -> None:
        if not backlinks:
            lbl = QLabel(i18n.tr("connections.empty.backlinks"), self._backlinks_section)
            lbl.setObjectName("ConnectionsEmptyLabel")
            self._backlinks_list.addWidget(lbl)
            return

        for entry in backlinks:
            card = QFrame(self._backlinks_section)
            card.setObjectName("ConnectionsItemCard")
            card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            card.setMinimumWidth(0)
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(7, 5, 6, 5)
            c_lay.setSpacing(2)

            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(4)

            title_btn = QPushButton(entry.source_title, card)
            title_btn.setObjectName("ConnectionsLinkBtn")
            title_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            title_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            title_btn.setMinimumWidth(0)
            title_btn.setToolTip(entry.source_title)
            title_btn.clicked.connect(
                lambda _c=False, nid=entry.source_id: QTimer.singleShot(
                    0, lambda target=nid: self.nodeOpenRequested.emit(target)
                )
            )
            top.addWidget(title_btn, 1)

            side_btn = QToolButton(card)
            side_btn.setObjectName("ConnectionsSideBtn")
            side_btn.setAutoRaise(True)
            side_btn.setFixedSize(20, 20)
            side_btn.setIcon(icons.icon("split_horizontal", self._palette.muted, 12))
            side_btn.setToolTip(i18n.tr("connections.open_side_tooltip"))
            side_btn.clicked.connect(
                lambda _c=False, nid=entry.source_id: QTimer.singleShot(
                    0, lambda target=nid: self.nodeOpenToSideRequested.emit(target)
                )
            )
            top.addWidget(side_btn)
            c_lay.addLayout(top)

            if entry.snippet:
                snip = QLabel(entry.snippet, card)
                snip.setObjectName("ConnectionsSnippetLabel")
                snip.setWordWrap(True)
                snip.setMinimumWidth(0)
                c_lay.addWidget(snip)

            self._backlinks_list.addWidget(card)

    def _populate_outgoing(self, outgoing: list[OutgoingLinkEntry]) -> None:
        if not outgoing:
            lbl = QLabel(i18n.tr("connections.empty.outgoing"), self._outgoing_section)
            lbl.setObjectName("ConnectionsEmptyLabel")
            self._outgoing_list.addWidget(lbl)
            return

        seen: set[str] = set()
        for entry in outgoing:
            if entry.target_id in seen:
                continue
            seen.add(entry.target_id)

            row = QFrame(self._outgoing_section)
            row.setObjectName("ConnectionsItemCard")
            row.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            row.setMinimumWidth(0)
            r_lay = QHBoxLayout(row)
            r_lay.setContentsMargins(7, 4, 6, 4)
            r_lay.setSpacing(4)

            label = entry.alias or entry.target_title
            btn = QPushButton(label, row)
            btn.setObjectName("ConnectionsLinkBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setMinimumWidth(0)
            btn.setToolTip(label)
            if entry.resolved:
                btn.clicked.connect(
                    lambda _c=False, nid=entry.target_id: QTimer.singleShot(
                        0, lambda target=nid: self.nodeOpenRequested.emit(target)
                    )
                )
            else:
                btn.setProperty("unresolved", True)
                btn.clicked.connect(
                    lambda _c=False, nid=entry.target_id, title=entry.target_title: QTimer.singleShot(
                        0, lambda t_id=nid, t_title=title: self.ghostCreateRequested.emit(t_id, t_title)
                    )
                )
            r_lay.addWidget(btn, 1)

            if not entry.resolved:
                badge = QLabel(i18n.tr("connections.badge.unresolved"), row)
                badge.setObjectName("ConnectionsUnresolvedBadge")
                r_lay.addWidget(badge)
            else:
                side_btn = QToolButton(row)
                side_btn.setObjectName("ConnectionsSideBtn")
                side_btn.setAutoRaise(True)
                side_btn.setFixedSize(20, 20)
                side_btn.setIcon(icons.icon("split_horizontal", self._palette.muted, 12))
                side_btn.setToolTip(i18n.tr("connections.open_side_tooltip"))
                side_btn.clicked.connect(
                    lambda _c=False, nid=entry.target_id: QTimer.singleShot(
                        0, lambda target=nid: self.nodeOpenToSideRequested.emit(target)
                    )
                )
                r_lay.addWidget(side_btn)

            self._outgoing_list.addWidget(row)

    # ------------------------------------------------------------------ #
    # Tema e tradução                                                    #
    # ------------------------------------------------------------------ #

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.mini_graph.apply_theme(palette)
        self._last_render_key = None
        self._rebuild()

    def retranslate_ui(self) -> None:
        self._empty_doc_label.setText(i18n.tr("connections.empty.no_note"))
        self.mini_graph.retranslate_ui()
        self._last_render_key = None
        self._rebuild()
