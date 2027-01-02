"""Navegação avançada de PDFs e cadernos `.taedraw`: miniaturas lazy, sumário e busca flutuante."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .drawing_model import (
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    adaptive_pattern_color,
)
from .pdf_engine import PdfDocumentCache, resolve_pdf_path
from .theme import DARK, Palette

THUMB_WIDTH = 124
THUMB_MAX_HEIGHT = 166
DRAWER_WIDTH = 188
_THUMB_BUFFER_ROWS = 3

PAGE_INDEX_ROLE = Qt.ItemDataRole.UserRole


@dataclass(frozen=True)
class PageNavInfo:
    """Metadados leves de uma página do caderno para miniaturas, sumário e busca."""

    index: int
    page_id: str
    is_pdf: bool
    pdf_path: str | None
    pdf_page_index: int | None
    width: float
    height: float
    background: str
    background_color: str | None
    has_annotations: bool


@dataclass(frozen=True)
class TocEntry:
    """Item do sumário (TOC) embutido de um PDF mapeado para o índice da página no caderno."""

    level: int
    title: str
    page_index: int


@dataclass(frozen=True)
class PdfSearchMatch:
    """Ocorrência encontrada via PyMuPDF em uma página do caderno (retângulo normalizado 0..1)."""

    page_index: int
    rect_norm: tuple[float, float, float, float]


def extract_notebook_toc(
    pages: Sequence[PageNavInfo],
    pdf_cache: PdfDocumentCache,
    base_dir: Path | None = None,
) -> list[TocEntry]:
    """Extrai o sumário embutido dos PDFs referenciados no caderno e mapeia para índices locais."""
    pdf_to_notebook_map: dict[Path, dict[int, int]] = {}
    ordered_pdfs: list[Path] = []
    for info in pages:
        if not info.is_pdf or not info.pdf_path or info.pdf_page_index is None:
            continue
        resolved = resolve_pdf_path(info.pdf_path, base_dir=base_dir)
        if resolved is None:
            continue
        key = resolved.resolve()
        if key not in pdf_to_notebook_map:
            pdf_to_notebook_map[key] = {}
            ordered_pdfs.append(key)
        pdf_to_notebook_map[key].setdefault(int(info.pdf_page_index), info.index)

    entries: list[TocEntry] = []
    for pdf_path in ordered_pdfs:
        idx_map = pdf_to_notebook_map[pdf_path]
        for level, title, pdf_page_idx in pdf_cache.get_toc(pdf_path):
            notebook_idx = idx_map.get(pdf_page_idx)
            if notebook_idx is None:
                continue
            entries.append(TocEntry(level=level, title=title, page_index=notebook_idx))
    return entries


def search_notebook_pdf(
    pages: Sequence[PageNavInfo],
    pdf_cache: PdfDocumentCache,
    base_dir: Path | None,
    query: str,
) -> list[PdfSearchMatch]:
    """Busca `query` em todas as páginas PDF do caderno e retorna as ocorrências ordenadas."""
    needle = (query or "").strip()
    if not needle:
        return []
    matches: list[PdfSearchMatch] = []
    resolved_cache: dict[str, Path | None] = {}
    for info in pages:
        if not info.is_pdf or not info.pdf_path or info.pdf_page_index is None:
            continue
        if info.pdf_path not in resolved_cache:
            resolved = resolve_pdf_path(info.pdf_path, base_dir=base_dir)
            resolved_cache[info.pdf_path] = resolved.resolve() if resolved is not None else None
        pdf_path = resolved_cache[info.pdf_path]
        if pdf_path is None:
            continue
        rects = pdf_cache.search_page(pdf_path, int(info.pdf_page_index), needle)
        for rect in rects:
            matches.append(PdfSearchMatch(page_index=info.index, rect_norm=rect))
    return matches


def _compose_thumbnail(
    base_pm: QPixmap,
    *,
    has_annotations: bool,
    border_color: str,
    badge_color: str,
) -> QPixmap:
    """Desenha moldura discreta e indicador de anotações no canto superior direito da miniatura."""
    w = max(48, base_pm.width())
    h = max(48, base_pm.height())
    out = QPixmap(w, h)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.drawPixmap(0, 0, base_pm)
    painter.setPen(QPen(QColor(border_color), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0))
    if has_annotations:
        r = 5.0
        cx = w - 10.0
        cy = 10.0
        painter.setPen(QPen(QColor("#ffffff"), 1.5))
        painter.setBrush(QColor(badge_color))
        painter.drawEllipse(QRectF(cx - r, cy - r, r * 2.0, r * 2.0))
    painter.end()
    return out


def _render_blank_thumbnail(
    info: PageNavInfo,
    *,
    dark: bool,
) -> QPixmap:
    """Renderiza miniatura leve de uma página em branco/pautada/quadriculada/pontilhada."""
    ratio = max(0.5, min(2.0, info.height / max(info.width, 1.0)))
    w = THUMB_WIDTH
    h = min(THUMB_MAX_HEIGHT, max(72, round(w * ratio)))
    pm = QPixmap(w, h)
    paper_hex = info.background_color or (PAPER_DARK_DEFAULT if dark else PAPER_LIGHT_DEFAULT)
    pm.fill(QColor(paper_hex))

    bg = info.background
    if bg in ("lines", "grid", "dots"):
        pat_color = QColor(adaptive_pattern_color(paper_hex))
        painter = QPainter(pm)
        step = 10
        if bg in ("lines", "grid"):
            painter.setPen(QPen(pat_color, 0.6))
            for y in range(step, h, step):
                painter.drawLine(0, y, w, y)
            if bg == "grid":
                for x in range(step, w, step):
                    painter.drawLine(x, 0, x, h)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(pat_color)
            for y in range(step, h, step):
                for x in range(step, w, step):
                    painter.drawEllipse(QRectF(x - 0.7, y - 0.7, 1.4, 1.4))
        painter.end()
    return pm


def _placeholder_thumbnail(info: PageNavInfo, *, dark: bool, border_color: str) -> QPixmap:
    ratio = max(0.5, min(2.0, info.height / max(info.width, 1.0)))
    w = THUMB_WIDTH
    h = min(THUMB_MAX_HEIGHT, max(72, round(w * ratio)))
    pm = QPixmap(w, h)
    pm.fill(QColor("#2a2a29" if dark else "#f4f4f1"))
    painter = QPainter(pm)
    painter.setPen(QPen(QColor(border_color), 1.0))
    painter.drawRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0))
    painter.end()
    return pm


class PdfNavDrawer(QFrame):
    """Painel lateral retrátil (~188px) com abas de Miniaturas (lazy) e Sumário do PDF."""

    pageSelected = Signal(int)  # 0-based notebook page index
    closed = Signal()
    clearAllAnnotationsRequested = Signal()

    TAB_THUMBS = 0
    TAB_TOC = 1

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PdfNavDrawer")
        self.setFixedWidth(DRAWER_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        self._palette: Palette | None = None
        self._pages: list[PageNavInfo] = []
        self._toc_entries: list[TocEntry] = []
        self._pdf_cache: PdfDocumentCache | None = None
        self._base_dir: Path | None = None
        self._invert_pdf_colors: bool = False
        self._current_index: int = 0
        self._rendered_keys: dict[int, tuple] = {}

        self._lazy_timer = QTimer(self)
        self._lazy_timer.setSingleShot(True)
        self._lazy_timer.setInterval(25)
        self._lazy_timer.timeout.connect(self._render_visible_thumbnails)

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 8, 6, 8)
        root.setSpacing(6)

        # Cabeçalho com 2 abas (Miniaturas | Sumário) + botão fechar
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(3)

        self.thumbs_tab_btn = QPushButton("", self)
        self.thumbs_tab_btn.setObjectName("PdfNavTabBtn")
        self.thumbs_tab_btn.setCheckable(True)
        self.thumbs_tab_btn.setChecked(True)
        self.thumbs_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.thumbs_tab_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.thumbs_tab_btn.clicked.connect(lambda: self.set_active_tab(self.TAB_THUMBS))

        self.toc_tab_btn = QPushButton("", self)
        self.toc_tab_btn.setObjectName("PdfNavTabBtn")
        self.toc_tab_btn.setCheckable(True)
        self.toc_tab_btn.setChecked(False)
        self.toc_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toc_tab_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toc_tab_btn.clicked.connect(lambda: self.set_active_tab(self.TAB_TOC))

        self.actions_menu = QMenu(self)
        self.clear_all_annotations_action = QAction("", self)
        self.clear_all_annotations_action.setEnabled(False)
        self.clear_all_annotations_action.triggered.connect(
            self.clearAllAnnotationsRequested.emit
        )
        self.actions_menu.addAction(self.clear_all_annotations_action)

        self.actions_btn = QToolButton(self)
        self.actions_btn.setObjectName("PdfNavActionsBtn")
        self.actions_btn.setIconSize(QSize(13, 13))
        self.actions_btn.setFixedSize(22, 22)
        self.actions_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.actions_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.actions_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.actions_btn.setMenu(self.actions_menu)
        self.actions_btn.setStyleSheet("QToolButton::menu-indicator { image: none; }")

        self.close_btn = QToolButton(self)
        self.close_btn.setIconSize(QSize(13, 13))
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_btn.clicked.connect(self._on_close_clicked)

        hdr.addWidget(self.thumbs_tab_btn, 1)
        hdr.addWidget(self.toc_tab_btn, 1)
        hdr.addWidget(self.actions_btn)
        hdr.addWidget(self.close_btn)
        root.addLayout(hdr)

        self.stack = QStackedWidget(self)

        # Aba 0: Miniaturas
        self.thumbs_list = QListWidget(self.stack)
        self.thumbs_list.setObjectName("PdfThumbsList")
        self.thumbs_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.thumbs_list.setFlow(QListWidget.Flow.TopToBottom)
        self.thumbs_list.setWrapping(False)
        self.thumbs_list.setMovement(QListWidget.Movement.Static)
        self.thumbs_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.thumbs_list.setUniformItemSizes(False)
        self.thumbs_list.setSpacing(6)
        self.thumbs_list.setIconSize(QSize(THUMB_WIDTH, THUMB_MAX_HEIGHT))
        self.thumbs_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.thumbs_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.thumbs_list.itemClicked.connect(self._on_thumb_clicked)
        self.thumbs_list.verticalScrollBar().valueChanged.connect(self._schedule_lazy_render)
        self.stack.addWidget(self.thumbs_list)

        # Aba 1: Sumário (TOC)
        toc_page = QWidget(self.stack)
        toc_lay = QVBoxLayout(toc_page)
        toc_lay.setContentsMargins(0, 0, 0, 0)
        toc_lay.setSpacing(0)

        self.toc_list = QListWidget(toc_page)
        self.toc_list.setObjectName("PdfTocList")
        self.toc_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.toc_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.toc_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toc_list.itemClicked.connect(self._on_toc_clicked)

        self.toc_empty_label = QLabel("", toc_page)
        self.toc_empty_label.setObjectName("EmptyListLabel")
        self.toc_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toc_empty_label.setWordWrap(True)
        self.toc_empty_label.hide()

        toc_lay.addWidget(self.toc_list, 1)
        toc_lay.addWidget(self.toc_empty_label, 1)
        self.stack.addWidget(toc_page)

        root.addWidget(self.stack, 1)
        self.retranslate_ui()

    def set_clear_annotations_enabled(self, enabled: bool, *, tooltip: str = "") -> None:
        self.clear_all_annotations_action.setEnabled(bool(enabled))
        self.actions_btn.setToolTip(tooltip or i18n.tr("draw.action.page_actions"))

    def retranslate_ui(self) -> None:
        self.thumbs_tab_btn.setText(i18n.tr("pdf_nav.tab.thumbnails"))
        self.toc_tab_btn.setText(i18n.tr("pdf_nav.tab.outline"))
        self.actions_btn.setToolTip(i18n.tr("draw.action.page_actions"))
        self.clear_all_annotations_action.setText(i18n.tr("draw.action.clear_all_annotations"))
        self.close_btn.setToolTip(i18n.tr("pdf_nav.close_tooltip"))
        self.toc_empty_label.setText(i18n.tr("pdf_nav.toc_empty"))

    @property
    def active_tab(self) -> int:
        return self.stack.currentIndex()

    @property
    def toc_entries(self) -> list[TocEntry]:
        return list(self._toc_entries)

    def set_active_tab(self, index: int) -> None:
        tab = self.TAB_TOC if index == self.TAB_TOC else self.TAB_THUMBS
        self.stack.setCurrentIndex(tab)
        self.thumbs_tab_btn.blockSignals(True)
        self.toc_tab_btn.blockSignals(True)
        self.thumbs_tab_btn.setChecked(tab == self.TAB_THUMBS)
        self.toc_tab_btn.setChecked(tab == self.TAB_TOC)
        self.thumbs_tab_btn.blockSignals(False)
        self.toc_tab_btn.blockSignals(False)
        if tab == self.TAB_THUMBS and self.isVisible():
            self._schedule_lazy_render()

    def set_document_pages(
        self,
        pages: Sequence[PageNavInfo],
        *,
        pdf_cache: PdfDocumentCache,
        base_dir: Path | None = None,
        current_index: int = 0,
        invert_pdf_colors: bool = False,
    ) -> None:
        self._pages = list(pages)
        self._pdf_cache = pdf_cache
        self._base_dir = base_dir
        self._invert_pdf_colors = bool(invert_pdf_colors)
        self._current_index = max(0, min(int(current_index), max(0, len(self._pages) - 1)))
        self._rendered_keys.clear()

        dark = self._palette is not None and self._palette.name == DARK
        border_col = self._palette.border if self._palette else "#d9d8d3"

        self.thumbs_list.blockSignals(True)
        self.thumbs_list.clear()
        for info in self._pages:
            label = f"{info.index + 1} •" if info.has_annotations else str(info.index + 1)
            item = QListWidgetItem(label)
            item.setData(PAGE_INDEX_ROLE, info.index)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            item.setToolTip(
                i18n.tr("pdf.page_annotated_tooltip", num=info.index + 1)
                if info.has_annotations
                else i18n.tr("pdf.page_tooltip", num=info.index + 1)
            )
            ph = _placeholder_thumbnail(info, dark=dark, border_color=border_col)
            item.setIcon(QIcon(ph))
            item.setSizeHint(QSize(DRAWER_WIDTH - 24, ph.height() + 26))
            self.thumbs_list.addItem(item)
        if 0 <= self._current_index < self.thumbs_list.count():
            self.thumbs_list.setCurrentRow(self._current_index)
        self.thumbs_list.blockSignals(False)

        # Popula sumário embutido do PDF
        self._toc_entries = extract_notebook_toc(self._pages, pdf_cache, base_dir=base_dir)
        self.toc_list.blockSignals(True)
        self.toc_list.clear()
        if not self._toc_entries:
            self.toc_list.hide()
            self.toc_empty_label.show()
        else:
            self.toc_empty_label.hide()
            self.toc_list.show()
            for entry in self._toc_entries:
                indent = "  " * max(0, min(entry.level - 1, 4))
                item = QListWidgetItem(f"{indent}{entry.title}  ·  {entry.page_index + 1}")
                item.setData(PAGE_INDEX_ROLE, entry.page_index)
                item.setToolTip(
                    i18n.tr(
                        "pdf.outline_page_tooltip",
                        title=entry.title,
                        num=entry.page_index + 1,
                    )
                )
                self.toc_list.addItem(item)
        self.toc_list.blockSignals(False)

        if self.isVisible() and self.active_tab == self.TAB_THUMBS:
            self._render_visible_thumbnails()

    def set_current_page(self, index: int) -> None:
        if not self._pages:
            return
        idx = max(0, min(int(index), len(self._pages) - 1))
        self._current_index = idx
        if 0 <= idx < self.thumbs_list.count():
            self.thumbs_list.blockSignals(True)
            self.thumbs_list.setCurrentRow(idx)
            item = self.thumbs_list.item(idx)
            if item is not None and self.isVisible():
                self.thumbs_list.scrollToItem(item)
            self.thumbs_list.blockSignals(False)
            if self.isVisible() and self.active_tab == self.TAB_THUMBS:
                self._schedule_lazy_render()

    def update_annotations(self, annotated_flags: Sequence[bool]) -> None:
        """Atualiza apenas o marcador visual das páginas cujo estado de anotação mudou."""
        if len(annotated_flags) != len(self._pages):
            return
        for idx, flag in enumerate(annotated_flags):
            flag_b = bool(flag)
            info = self._pages[idx]
            if info.has_annotations == flag_b:
                continue
            self._pages[idx] = PageNavInfo(
                index=info.index,
                page_id=info.page_id,
                is_pdf=info.is_pdf,
                pdf_path=info.pdf_path,
                pdf_page_index=info.pdf_page_index,
                width=info.width,
                height=info.height,
                background=info.background,
                background_color=info.background_color,
                has_annotations=flag_b,
            )
            self._rendered_keys.pop(idx, None)
            item = self.thumbs_list.item(idx)
            if item is not None:
                item.setText(f"{idx + 1} •" if flag_b else str(idx + 1))
                item.setToolTip(
                    i18n.tr("pdf.page_annotated_tooltip", num=idx + 1)
                    if flag_b
                    else i18n.tr("pdf.page_tooltip", num=idx + 1)
                )
        if self.isVisible() and self.active_tab == self.TAB_THUMBS:
            self._schedule_lazy_render()

    def ensure_thumbnail_rendered(self, index: int) -> QPixmap:
        """Renderiza (se necessário) e aplica a miniatura da página `index`, retornando o `QPixmap`."""
        if not (0 <= index < len(self._pages)):
            return QPixmap()
        info = self._pages[index]
        dark = self._palette is not None and self._palette.name == DARK
        key = (
            info.page_id,
            self._invert_pdf_colors,
            info.has_annotations,
            dark,
            info.background,
            info.background_color,
        )
        item = self.thumbs_list.item(index)
        if self._rendered_keys.get(index) == key and item is not None:
            return item.icon().pixmap(QSize(THUMB_WIDTH, THUMB_MAX_HEIGHT))

        base_pm = QPixmap()
        if info.is_pdf and info.pdf_path and info.pdf_page_index is not None and self._pdf_cache is not None:
            resolved = resolve_pdf_path(info.pdf_path, base_dir=self._base_dir)
            if resolved is not None:
                base_pm = self._pdf_cache.render_thumbnail(
                    resolved,
                    int(info.pdf_page_index),
                    target_width=THUMB_WIDTH,
                    invert_colors=self._invert_pdf_colors,
                )
        if base_pm.isNull():
            base_pm = _render_blank_thumbnail(info, dark=dark)
        elif base_pm.height() > THUMB_MAX_HEIGHT:
            base_pm = base_pm.scaled(
                THUMB_WIDTH,
                THUMB_MAX_HEIGHT,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        border_col = self._palette.border if self._palette else "#d9d8d3"
        badge_col = "#6fa0d1" if dark else "#3f6f9f"
        composed = _compose_thumbnail(
            base_pm,
            has_annotations=info.has_annotations,
            border_color=border_col,
            badge_color=badge_col,
        )
        if item is not None:
            item.setIcon(QIcon(composed))
            item.setSizeHint(QSize(DRAWER_WIDTH - 24, composed.height() + 26))
        self._rendered_keys[index] = key
        return composed

    def _schedule_lazy_render(self, *_args) -> None:
        if self.isVisible() and self.active_tab == self.TAB_THUMBS:
            self._lazy_timer.start()

    def _render_visible_thumbnails(self) -> None:
        count = self.thumbs_list.count()
        if count <= 0:
            return
        vp = self.thumbs_list.viewport()
        top_item = self.thumbs_list.itemAt(12, 8)
        bot_item = self.thumbs_list.itemAt(12, max(8, vp.height() - 8))
        first = self.thumbs_list.row(top_item) if top_item is not None else max(0, self._current_index - 2)
        last = self.thumbs_list.row(bot_item) if bot_item is not None else min(count - 1, first + 5)
        lo = max(0, first - _THUMB_BUFFER_ROWS)
        hi = min(count - 1, last + _THUMB_BUFFER_ROWS)
        for idx in range(lo, hi + 1):
            self.ensure_thumbnail_rendered(idx)

    def _on_thumb_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(PAGE_INDEX_ROLE)
        if idx is not None:
            self.pageSelected.emit(int(idx))

    def _on_toc_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(PAGE_INDEX_ROLE)
        if idx is not None:
            self.pageSelected.emit(int(idx))

    def _on_close_clicked(self) -> None:
        self.hide()
        self.closed.emit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.active_tab == self.TAB_THUMBS:
            self._render_visible_thumbnails()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible() and self.active_tab == self.TAB_THUMBS:
            self._schedule_lazy_render()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.actions_btn.setIcon(icons.icon("trash", p.muted, size=13))
        self.close_btn.setIcon(icons.icon("close", p.muted, size=13))
        self._rendered_keys.clear()
        if self.isVisible() and self.active_tab == self.TAB_THUMBS:
            self._render_visible_thumbnails()


class PdfSearchBar(QFrame):
    """Barra flutuante compacta de busca no PDF (`Ctrl+F`) no canto superior direito do canvas."""

    queryChanged = Signal(str)
    nextRequested = Signal()
    prevRequested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PdfSearchBar")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 6, 5)
        lay.setSpacing(4)

        self.query_input = QLineEdit(self)
        self.query_input.setObjectName("PdfSearchInput")
        self.query_input.setPlaceholderText(i18n.tr("pdf.search.placeholder"))
        self.query_input.setFixedWidth(180)
        self.query_input.textChanged.connect(self.queryChanged.emit)
        self.query_input.installEventFilter(self)

        self.count_label = QLabel("0/0", self)
        self.count_label.setObjectName("PdfSearchCount")
        self.count_label.setMinimumWidth(38)
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.prev_btn = QToolButton(self)
        self.prev_btn.setObjectName("PdfSearchNavBtn")
        self.prev_btn.setIconSize(QSize(13, 13))
        self.prev_btn.setFixedSize(24, 24)
        self.prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.prev_btn.setToolTip(i18n.tr("pdf.search.prev_tooltip"))
        self.prev_btn.setEnabled(False)
        self.prev_btn.clicked.connect(self.prevRequested.emit)

        self.next_btn = QToolButton(self)
        self.next_btn.setObjectName("PdfSearchNavBtn")
        self.next_btn.setIconSize(QSize(13, 13))
        self.next_btn.setFixedSize(24, 24)
        self.next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.next_btn.setToolTip(i18n.tr("pdf.search.next_tooltip"))
        self.next_btn.setEnabled(False)
        self.next_btn.clicked.connect(self.nextRequested.emit)

        self.close_btn = QToolButton(self)
        self.close_btn.setObjectName("PdfSearchNavBtn")
        self.close_btn.setIconSize(QSize(13, 13))
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_btn.setToolTip(i18n.tr("pdf.search.close_tooltip"))
        self.close_btn.clicked.connect(self.close_bar)

        lay.addWidget(self.query_input)
        lay.addWidget(self.count_label)
        lay.addWidget(self.prev_btn)
        lay.addWidget(self.next_btn)
        lay.addWidget(self.close_btn)
        self.adjustSize()
        self.hide()

    def retranslate_ui(self) -> None:
        self.query_input.setPlaceholderText(i18n.tr("pdf.search.placeholder"))
        self.prev_btn.setToolTip(i18n.tr("pdf.search.prev_tooltip"))
        self.next_btn.setToolTip(i18n.tr("pdf.search.next_tooltip"))
        self.close_btn.setToolTip(i18n.tr("pdf.search.close_tooltip"))

    def query(self) -> str:
        return self.query_input.text()

    def open_and_focus(self) -> None:
        self.adjustSize()
        self.show()
        self.raise_()
        self.query_input.setFocus()
        self.query_input.selectAll()

    def close_bar(self) -> None:
        if not self.isHidden():
            self.hide()
        self.closed.emit()

    def set_match_status(self, current_1based: int, total: int) -> None:
        if total <= 0:
            self.count_label.setText("0/0")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
        else:
            self.count_label.setText(f"{current_1based}/{total}")
            self.prev_btn.setEnabled(True)
            self.next_btn.setEnabled(True)

    def apply_theme(self, p: Palette) -> None:
        self.prev_btn.setIcon(icons.icon("chevron_left", p.text_strong, size=13))
        self.next_btn.setIcon(icons.icon("chevron_right", p.text_strong, size=13))
        self.close_btn.setIcon(icons.icon("close", p.muted, size=13))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.query_input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.close_bar()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    self.prevRequested.emit()
                else:
                    self.nextRequested.emit()
                return True
        return super().eventFilter(obj, event)
