"""Overlay modal embutido na janela (in-window) para a aba Flashcards.

Substitui `QDialog`, `QInputDialog` e `QMessageBox` por um `QWidget` filho
posicionado sobre a janela principal com backdrop semitransparente, evitando
problemas de empilhamento/foco em compositores Wayland (ex.: Niri).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons
from ..theme import BLUE, Palette, create_mono_font, create_ui_font, is_dark_theme
from .formatting import has_card_formatting, render_card_html, strip_card_formatting
from .scheduler import DEFAULT_EASE_FACTOR
from .store import (
    SUPPORTED_IMAGE_EXTENSIONS,
    Card,
    Deck,
    FlashcardStore,
    FlashcardStoreError,
    StudyStatistics,
)


def _resolve_host(owner: QWidget) -> QWidget:
    top = owner.window()
    return top if top is not None else owner


def _create_modal_serif_font(pixel_size: int = 24) -> QFont:
    """Cria fonte serifada editorial segura (Windows offscreen) compartilhada com Statistics/Calendar."""
    from ..stats_widgets import resolve_editorial_serif_family

    font = QFont(resolve_editorial_serif_family())
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setWeight(QFont.Weight.Normal)
    font.setItalic(False)
    font.setPixelSize(pixel_size)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.3)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _summarize_card_front(card: Card, *, max_len: int = 72) -> str:
    """Retorna um resumo em linha única da frente do card para a lista de difíceis."""
    plain = strip_card_formatting(card.front or "")
    single = " ".join(plain.split())
    if not single:
        return "[Imagem]" if card.front_image else "(sem texto)"
    if len(single) <= max_len:
        return single
    return single[: max_len - 1].rstrip() + "…"


class _MasteryBarWidget(QWidget):
    """Barra horizontal proporcional (Novos / Em aprendizagem / Consolidados) sem libs externas."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._new_count = 0
        self._learning_count = 0
        self._consolidated_count = 0
        self._is_dark = False
        self.setFixedHeight(12)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_counts(self, new_count: int, learning_count: int, consolidated_count: int) -> None:
        self._new_count = max(0, int(new_count))
        self._learning_count = max(0, int(learning_count))
        self._consolidated_count = max(0, int(consolidated_count))
        self.update()

    def set_dark(self, is_dark: bool) -> None:
        if self._is_dark != bool(is_dark):
            self._is_dark = bool(is_dark)
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        radius = rect.height() / 2.0
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)

        track_color = QColor("#2e3340" if self._is_dark else "#e2e0d8")
        painter.fillRect(rect, track_color)

        total = self._new_count + self._learning_count + self._consolidated_count
        if total > 0:
            segments = (
                (self._new_count, QColor("#60a5fa" if self._is_dark else "#2563eb")),
                (self._learning_count, QColor("#fbbf24" if self._is_dark else "#d97706")),
                (self._consolidated_count, QColor("#4ade80" if self._is_dark else "#16a34a")),
            )
            x = 0.0
            width = rect.width()
            for idx, (count, color) in enumerate(segments):
                if count <= 0:
                    continue
                seg_w = (width - x) if idx == len(segments) - 1 else (width * (count / total))
                if seg_w > 0:
                    painter.fillRect(QRectF(x, 0.0, seg_w, rect.height()), color)
                    x += seg_w

        painter.end()


def _first_supported_image_url(source: QMimeData | None) -> Path | None:
    if source is None or not source.hasUrls():
        return None
    for url in source.urls():
        if not url.isLocalFile():
            continue
        candidate = Path(url.toLocalFile())
        if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS:
            return candidate
    return None


class _ImagePastePlainTextEdit(QPlainTextEdit):
    """Campo de texto multilinha que intercepta colagem/arraste de imagens mantendo texto normal."""

    imagePasted = Signal(object)  # QImage
    imageFilePasted = Signal(object)  # Path

    def canInsertFromMimeData(self, source: QMimeData) -> bool:
        if source.hasImage() or _first_supported_image_url(source) is not None:
            return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:
        img_file = _first_supported_image_url(source)
        if img_file is not None:
            self.imageFilePasted.emit(img_file)
            return
        if source.hasImage():
            raw = source.imageData()
            img = raw.toImage() if isinstance(raw, QPixmap) else raw
            if isinstance(img, QImage) and not img.isNull():
                self.imagePasted.emit(QImage(img))
                return
        super().insertFromMimeData(source)


class _AdaptiveStackedWidget(QStackedWidget):
    """QStackedWidget cujo sizeHint acompanha apenas a página ativa, sem herdar altura de páginas ocultas."""

    def sizeHint(self) -> QSize:
        cur = self.currentWidget()
        return cur.sizeHint() if cur is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        cur = self.currentWidget()
        return cur.minimumSizeHint() if cur is not None else super().minimumSizeHint()

    def hasHeightForWidth(self) -> bool:
        cur = self.currentWidget()
        return cur.hasHeightForWidth() if cur is not None else super().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:
        cur = self.currentWidget()
        if cur is not None and cur.hasHeightForWidth():
            return cur.heightForWidth(width)
        return self.sizeHint().height()


class _DeckChipComboBox(QComboBox):
    """QComboBox estilo chip que abraça o texto atual com padding simétrico e desenha seta ▾ sutil."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chevron_color = QColor("#3B5268")
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(1)
        self.setFixedHeight(26)
        self.currentIndexChanged.connect(lambda _idx: self.sync_chip_width())

    def set_chevron_color(self, color_hex: str) -> None:
        self._chevron_color = QColor(color_hex)
        self.update()

    def sync_chip_width(self) -> None:
        text = self.currentText()
        self.ensurePolished()
        fm = QFontMetrics(self.font())
        text_w = fm.horizontalAdvance(text) if text else 48
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        probe_w = 260
        opt.rect = QRect(0, 0, probe_w, max(26, self.height()))
        st = self.style()
        if st is not None:
            edit_rect = st.subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                opt,
                QStyle.SubControl.SC_ComboBoxEditField,
                self,
            )
            overhead = max(42, probe_w - edit_rect.width()) if edit_rect.width() > 0 else 44
        else:
            overhead = 44
        # +8px de folga para subpixel/antialiasing; limita a 260px com elipse em nomes muito longos
        target = max(84, min(260, text_w + overhead + 8))
        if self.width() != target:
            self.setFixedWidth(target)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.sync_chip_width()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.sync_chip_width()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(self._chevron_color, 1.35)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx = float(self.width()) - 13.0
        cy = float(self.height()) * 0.5 + 0.5
        path = QPainterPath()
        path.moveTo(QPointF(cx - 3.2, cy - 1.6))
        path.lineTo(QPointF(cx, cy + 1.8))
        path.lineTo(QPointF(cx + 3.2, cy - 1.6))
        painter.drawPath(path)
        painter.end()


class FlashcardModalOverlay(QWidget):
    """Overlay modal in-window reutilizável (editor de card, prompt de texto, confirmação e aviso)."""

    closed = Signal()

    _PAGE_CARD = 0
    _PAGE_TEXT = 1
    _PAGE_CONFIRM = 2
    _PAGE_EXPORT = 3
    _PAGE_IMPORT = 4
    _PAGE_STATS = 5
    _PAGE_FREE_REVIEW = 6

    def __init__(
        self,
        owner: QWidget,
        store: FlashcardStore | None = None,
    ) -> None:
        host = _resolve_host(owner)
        super().__init__(host)
        self.setObjectName("FlashcardsModalOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

        self._owner = owner
        self._host: QWidget = host
        self._store: FlashcardStore | None = store
        self._palette: Palette | None = None
        self._previous_focus: QWidget | None = None

        self._front_image_state: str | Path | QImage | None = None
        self._back_image_state: str | Path | QImage | None = None
        self._preview_mode: bool = False
        self._last_edit_side: str = "front"
        self._current_stats: StudyStatistics | None = None
        self._card_modal_kind: str = "new"  # "edit" | "new" | "quick"
        self._card_decks: list[tuple[int, str]] = []
        self._source_ref_label: str = ""

        self._card_submit_cb: Callable[[int, str, str, str, str, str], str | None] | None = None
        self._card_quick_submit_cb: (
            Callable[[int, str, str, str, str, str, str, int | None], str | None] | None
        ) = None
        self._quick_create_deck_cb: Callable[[str], Deck | str] | None = None
        self._source_path_pending: str = ""
        self._source_page_pending: int | None = None
        self._text_submit_cb: Callable[[str], str | None] | None = None
        self._confirm_cb: Callable[[], None] | None = None
        self._export_submit_cb: Callable[[int | None], None] | None = None
        self._import_submit_cb: Callable[[int | None, str], str | None] | None = None
        self._free_review_submit_cb: Callable[[int | None, str | None, bool], str | None] | None = None
        self._stats_train_cb: Callable[[list[Card]], None] | None = None
        self._cancel_cb: Callable[[], None] | None = None

        self._build_ui()
        self._host.installEventFilter(self)
        self.hide()

    # ------------------------------------------------------------------ #
    # Construção do painel central                                       #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        self.panel = QFrame(self)
        self.panel.setObjectName("FlashcardsModalPanel")
        self.panel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        self.panel.installEventFilter(self)

        panel_layout = QVBoxLayout(self.panel)
        self._panel_layout = panel_layout
        panel_layout.setContentsMargins(20, 18, 20, 18)
        panel_layout.setSpacing(14)

        # Cabeçalho em QGridLayout: esquerda (título + chip), centro absoluto (Edit|Preview), direita (fechar)
        hdr = QGridLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setHorizontalSpacing(0)
        hdr.setVerticalSpacing(0)

        left_lay = QHBoxLayout()
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(10)

        self.title_label = QLabel("", self.panel)
        self.title_label.setObjectName("FlashcardsModalTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self.deck_combo = _DeckChipComboBox(self.panel)
        self.deck_combo.setObjectName("FlashcardsDeckChipCombo")
        self.deck_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.deck_combo.setToolTip(i18n.tr("flashcards.card.deck_label"))
        self.deck_combo.installEventFilter(self)
        self.deck_combo.hide()

        self.quick_new_deck_btn = QToolButton(self.panel)
        self.quick_new_deck_btn.setObjectName("FlashcardsQuickDeckBtn")
        self.quick_new_deck_btn.setText(i18n.tr("flashcards.card.new_deck_short"))
        self.quick_new_deck_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_new_deck_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.quick_new_deck_btn.setToolTip(i18n.tr("flashcards.card.new_deck_tooltip"))
        self.quick_new_deck_btn.clicked.connect(lambda: self._toggle_quick_deck_row())
        self.quick_new_deck_btn.hide()

        left_lay.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        left_lay.addWidget(self.deck_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        left_lay.addWidget(self.quick_new_deck_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        left_lay.addStretch(1)

        self.card_mode_toggle_frame = QFrame(self.panel)
        self.card_mode_toggle_frame.setObjectName("FlashcardsModeToggle")
        self.card_mode_toggle_frame.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        toggle_lay = QHBoxLayout(self.card_mode_toggle_frame)
        toggle_lay.setContentsMargins(3, 3, 3, 3)
        toggle_lay.setSpacing(2)

        self.edit_mode_btn = QPushButton(
            i18n.tr("flashcards.card.mode_edit"), self.card_mode_toggle_frame
        )
        self.edit_mode_btn.setObjectName("FlashcardsModeToggleBtn")
        self.edit_mode_btn.setCheckable(True)
        self.edit_mode_btn.setChecked(True)
        self.edit_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_mode_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.edit_mode_btn.setToolTip(i18n.tr("flashcards.card.mode_edit_tooltip"))
        self.edit_mode_btn.clicked.connect(lambda: self.set_card_preview_mode(False))

        self.preview_mode_btn = QPushButton(
            i18n.tr("flashcards.card.mode_preview"), self.card_mode_toggle_frame
        )
        self.preview_mode_btn.setObjectName("FlashcardsModeToggleBtn")
        self.preview_mode_btn.setCheckable(True)
        self.preview_mode_btn.setChecked(False)
        self.preview_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_mode_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preview_mode_btn.setToolTip(i18n.tr("flashcards.card.mode_preview_tooltip"))
        self.preview_mode_btn.clicked.connect(lambda: self.set_card_preview_mode(True))

        toggle_lay.addWidget(self.edit_mode_btn)
        toggle_lay.addWidget(self.preview_mode_btn)
        self.card_mode_toggle_frame.hide()

        self.close_btn = QToolButton(self.panel)
        self.close_btn.setIconSize(QSize(15, 15))
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip(i18n.tr("flashcards.card.close_tooltip"))
        self.close_btn.clicked.connect(self.dismiss)

        hdr.addLayout(left_lay, 0, 0, Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.card_mode_toggle_frame, 0, 0, Qt.AlignmentFlag.AlignCenter)
        hdr.addWidget(
            self.close_btn, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.card_mode_toggle_frame.raise_()
        self.close_btn.raise_()
        panel_layout.addLayout(hdr)

        self.card_header_divider = QFrame(self.panel)
        self.card_header_divider.setObjectName("FlashcardsModalHairline")
        self.card_header_divider.setFixedHeight(1)
        self.card_header_divider.hide()
        panel_layout.addWidget(self.card_header_divider)

        self.pages = _AdaptiveStackedWidget(self.panel)
        self.pages.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.pages.addWidget(self._build_card_page())
        self.pages.addWidget(self._build_text_page())
        self.pages.addWidget(self._build_confirm_page())
        self.pages.addWidget(self._build_export_page())
        self.pages.addWidget(self._build_import_page())
        self.pages.addWidget(self._build_stats_page())
        self.pages.addWidget(self._build_free_review_page())
        panel_layout.addWidget(self.pages, 1)

        for ctrl in (
            self.close_btn,
            self.card_cancel_btn,
            self.card_save_btn,
            self.text_cancel_btn,
            self.text_save_btn,
            self.confirm_cancel_btn,
            self.confirm_ok_btn,
            self.export_cancel_btn,
            self.export_ok_btn,
            self.import_cancel_btn,
            self.import_ok_btn,
            self.stats_train_difficult_btn,
            self.stats_close_btn,
            self.free_review_cancel_btn,
            self.free_review_start_btn,
        ):
            ctrl.installEventFilter(self)

    def _build_image_preview_bar(
        self, parent: QWidget, side: str
    ) -> tuple[QFrame, QLabel, QLabel, QToolButton]:
        bar = QFrame(parent)
        bar.setObjectName("FlashcardsImagePreviewBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(6, 5, 6, 5)
        lay.setSpacing(8)

        thumb = QLabel(bar)
        thumb.setObjectName("FlashcardsImageThumb")
        thumb.setFixedSize(78, 46)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)

        info = QLabel("", bar)
        info.setObjectName("FlashcardsSubtitle")
        info.setWordWrap(False)

        remove_btn = QToolButton(bar)
        remove_btn.setIconSize(QSize(13, 13))
        remove_btn.setFixedSize(26, 26)
        remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        remove_btn.setToolTip(
            i18n.tr(
                "flashcards.card.remove_front_image_tooltip"
                if side == "front"
                else "flashcards.card.remove_back_image_tooltip"
            )
        )
        remove_btn.clicked.connect(lambda _=False, s=side: self.clear_side_image(s))

        lay.addWidget(thumb)
        lay.addWidget(info, 1)
        lay.addWidget(remove_btn)
        bar.hide()
        return bar, thumb, info, remove_btn

    def _build_format_buttons(
        self, parent: QWidget, side: str, *, include_cloze: bool
    ) -> dict[str, QToolButton]:
        specs: list[tuple[str, str, str]] = [
            ("bold", "B", "flashcards.card.fmt.bold"),
            ("italic", "I", "flashcards.card.fmt.italic"),
            ("code", "</>", "flashcards.card.fmt.code"),
            ("highlight", "==", "flashcards.card.fmt.highlight"),
        ]
        if include_cloze:
            specs.append(("cloze", "[…]", "flashcards.card.fmt.cloze"))

        buttons: dict[str, QToolButton] = {}
        for kind, label, tip_key in specs:
            btn = QToolButton(parent)
            btn.setObjectName("FlashcardsFormatBtn")
            btn.setText(label)
            btn.setFixedHeight(22)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(i18n.tr(tip_key))
            btn.clicked.connect(lambda _=False, s=side, k=kind: self.apply_text_format(s, k))
            buttons[kind] = btn
        return buttons

    def _build_card_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Linha inline de criação rápida de baralho (visível apenas no modal rápido)
        self.quick_deck_row = QWidget(page)
        quick_deck_lay = QHBoxLayout(self.quick_deck_row)
        quick_deck_lay.setContentsMargins(0, 4, 0, 4)
        quick_deck_lay.setSpacing(6)
        self.quick_deck_input = QLineEdit(self.quick_deck_row)
        self.quick_deck_input.setObjectName("SidebarSearch")
        self.quick_deck_input.setPlaceholderText(i18n.tr("flashcards.card.new_deck_placeholder"))
        self.quick_deck_input.installEventFilter(self)
        self.quick_deck_input.returnPressed.connect(self.create_quick_deck)
        self.quick_deck_create_btn = QPushButton(
            i18n.tr("flashcards.card.create_btn"), self.quick_deck_row
        )
        self.quick_deck_create_btn.setObjectName("FlashcardsSecondaryBtn")
        self.quick_deck_create_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_deck_create_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.quick_deck_create_btn.clicked.connect(self.create_quick_deck)
        quick_deck_lay.addWidget(self.quick_deck_input, 1)
        quick_deck_lay.addWidget(self.quick_deck_create_btn)
        self.quick_deck_row.hide()
        layout.addWidget(self.quick_deck_row)

        # Corpo alternável entre Editar (0) e Preview (1) em 2 colunas abertas
        self.card_body_stack = QStackedWidget(page)
        self.card_body_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        # ---- Página 0: Editar (2 colunas abertas com divisor vertical + botão ⇄) ----
        self.card_edit_body = QWidget(self.card_body_stack)
        self.card_edit_body.setObjectName("FlashcardsCardInner")
        edit_split = QHBoxLayout(self.card_edit_body)
        edit_split.setContentsMargins(0, 6, 0, 4)
        edit_split.setSpacing(0)

        # Coluna esquerda: FRONT (QUESTION)
        front_col = QWidget(self.card_edit_body)
        front_col.setObjectName("FlashcardsCardInner")
        front_col_lay = QVBoxLayout(front_col)
        front_col_lay.setContentsMargins(0, 4, 20, 4)
        front_col_lay.setSpacing(10)

        front_hdr = QHBoxLayout()
        front_hdr.setContentsMargins(0, 0, 0, 0)
        front_hdr.setSpacing(3)
        self._front_col_label = QLabel(i18n.tr("flashcards.card.front_header"), front_col)
        self._front_col_label.setObjectName("FlashcardsCardFaceLabel")
        self.front_format_buttons = self._build_format_buttons(
            front_col, "front", include_cloze=True
        )
        self.front_add_image_btn = QPushButton(i18n.tr("flashcards.card.image_btn"), front_col)
        self.front_add_image_btn.setObjectName("FlashcardsImageBtn")
        self.front_add_image_btn.setIconSize(QSize(13, 13))
        self.front_add_image_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.front_add_image_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.front_add_image_btn.setToolTip(i18n.tr("flashcards.card.front_image_tooltip"))
        self.front_add_image_btn.clicked.connect(lambda: self.choose_image_file("front"))
        front_hdr.addWidget(self._front_col_label, 1)
        for btn in self.front_format_buttons.values():
            front_hdr.addWidget(btn)
        front_hdr.addSpacing(2)
        front_hdr.addWidget(self.front_add_image_btn)
        front_col_lay.addLayout(front_hdr)

        self.front_edit = _ImagePastePlainTextEdit(front_col)
        self.front_edit.setObjectName("FlashcardsOpenFrontEdit")
        self.front_edit.viewport().setAutoFillBackground(False)
        self.front_edit.setFont(_create_modal_serif_font(18))
        self.front_edit.setPlaceholderText(i18n.tr("flashcards.card.front_placeholder"))
        self.front_edit.setMinimumHeight(140)
        self.front_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.front_edit.installEventFilter(self)
        self.front_edit.imagePasted.connect(lambda img: self.set_side_image("front", img))
        self.front_edit.imageFilePasted.connect(lambda p: self.set_side_image("front", p))
        front_col_lay.addWidget(self.front_edit, 1)

        (
            self.front_image_bar,
            self.front_image_thumb,
            self.front_image_info,
            self.front_remove_image_btn,
        ) = self._build_image_preview_bar(front_col, "front")
        front_col_lay.addWidget(self.front_image_bar)

        # Divisor vertical central hairline 1px com botão ícone ⇄ discreto
        center_div = QWidget(self.card_edit_body)
        center_div.setObjectName("FlashcardsCardInner")
        center_div.setFixedWidth(26)
        center_lay = QVBoxLayout(center_div)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(6)

        div_top = QFrame(center_div)
        div_top.setObjectName("FlashcardsSplitDivider")
        div_top.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        self.swap_sides_btn = QToolButton(center_div)
        self.swap_sides_btn.setObjectName("FlashcardsSplitSwapBtn")
        self.swap_sides_btn.setText("⇄")
        self.swap_sides_btn.setFixedSize(24, 24)
        self.swap_sides_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.swap_sides_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.swap_sides_btn.setToolTip(i18n.tr("flashcards.card.swap_tooltip"))
        self.swap_sides_btn.clicked.connect(self.swap_card_sides)

        div_bottom = QFrame(center_div)
        div_bottom.setObjectName("FlashcardsSplitDivider")
        div_bottom.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        center_lay.addWidget(div_top, 1, Qt.AlignmentFlag.AlignHCenter)
        center_lay.addWidget(self.swap_sides_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        center_lay.addWidget(div_bottom, 1, Qt.AlignmentFlag.AlignHCenter)

        # Coluna direita: BACK
        back_col = QWidget(self.card_edit_body)
        back_col.setObjectName("FlashcardsCardInner")
        back_col_lay = QVBoxLayout(back_col)
        back_col_lay.setContentsMargins(20, 4, 0, 4)
        back_col_lay.setSpacing(10)

        back_hdr = QHBoxLayout()
        back_hdr.setContentsMargins(0, 0, 0, 0)
        back_hdr.setSpacing(3)
        self._back_col_label = QLabel(i18n.tr("flashcards.card.back_header"), back_col)
        self._back_col_label.setObjectName("FlashcardsCardFaceLabel")
        self.back_format_buttons = self._build_format_buttons(
            back_col, "back", include_cloze=False
        )
        self.back_add_image_btn = QPushButton(i18n.tr("flashcards.card.image_btn"), back_col)
        self.back_add_image_btn.setObjectName("FlashcardsImageBtn")
        self.back_add_image_btn.setIconSize(QSize(13, 13))
        self.back_add_image_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_add_image_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.back_add_image_btn.setToolTip(i18n.tr("flashcards.card.back_image_tooltip"))
        self.back_add_image_btn.clicked.connect(lambda: self.choose_image_file("back"))
        back_hdr.addWidget(self._back_col_label, 1)
        for btn in self.back_format_buttons.values():
            back_hdr.addWidget(btn)
        back_hdr.addSpacing(2)
        back_hdr.addWidget(self.back_add_image_btn)
        back_col_lay.addLayout(back_hdr)

        self.back_edit = _ImagePastePlainTextEdit(back_col)
        self.back_edit.setObjectName("FlashcardsOpenBackEdit")
        self.back_edit.viewport().setAutoFillBackground(False)
        self.back_edit.setPlaceholderText(i18n.tr("flashcards.card.back_placeholder"))
        self.back_edit.setMinimumHeight(140)
        self.back_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.back_edit.installEventFilter(self)
        self.back_edit.imagePasted.connect(lambda img: self.set_side_image("back", img))
        self.back_edit.imageFilePasted.connect(lambda p: self.set_side_image("back", p))
        back_col_lay.addWidget(self.back_edit, 1)

        (
            self.back_image_bar,
            self.back_image_thumb,
            self.back_image_info,
            self.back_remove_image_btn,
        ) = self._build_image_preview_bar(back_col, "back")
        back_col_lay.addWidget(self.back_image_bar)

        edit_split.addWidget(front_col, 1)
        edit_split.addWidget(center_div, 0)
        edit_split.addWidget(back_col, 1)

        # ---- Página 1: Preview (2 colunas espelhadas com renderização editorial) ----
        self.card_preview_body = QScrollArea(self.card_body_stack)
        self.card_preview_body.setObjectName("FlashcardsCardScroll")
        self.card_preview_body.setFrameShape(QFrame.Shape.NoFrame)
        self.card_preview_body.setWidgetResizable(True)
        self.card_preview_body.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.card_preview_body.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        self.card_preview_card = QFrame()
        self.card_preview_card.setObjectName("FlashcardsCardInner")
        self.card_preview_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_preview_card.setToolTip(i18n.tr("flashcards.card.preview_click_tooltip"))
        self.card_preview_card.installEventFilter(self)

        prev_split = QHBoxLayout(self.card_preview_card)
        prev_split.setContentsMargins(0, 10, 0, 10)
        prev_split.setSpacing(0)

        prev_left = QWidget(self.card_preview_card)
        prev_left.setObjectName("FlashcardsCardInner")
        prev_left_lay = QVBoxLayout(prev_left)
        prev_left_lay.setContentsMargins(0, 0, 22, 0)
        prev_left_lay.setSpacing(10)

        self._prev_front_face = QLabel(i18n.tr("flashcards.front"), prev_left)
        self._prev_front_face.setObjectName("FlashcardsCardFaceLabel")

        self.preview_front_label = QLabel("", prev_left)
        self.preview_front_label.setObjectName("FlashcardsCardPrompt")
        self.preview_front_label.setFont(_create_modal_serif_font(20))
        self.preview_front_label.setWordWrap(True)
        self.preview_front_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.preview_front_label.installEventFilter(self)

        self.preview_front_image = QLabel(prev_left)
        self.preview_front_image.setObjectName("FlashcardsStudyImage")
        self.preview_front_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_front_image.installEventFilter(self)
        self.preview_front_image.hide()

        prev_left_lay.addWidget(self._prev_front_face)
        prev_left_lay.addWidget(self.preview_front_label)
        prev_left_lay.addWidget(self.preview_front_image)
        prev_left_lay.addStretch(1)

        prev_divider = QFrame(self.card_preview_card)
        prev_divider.setObjectName("FlashcardsSplitDivider")
        prev_divider.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        prev_right = QWidget(self.card_preview_card)
        prev_right.setObjectName("FlashcardsCardInner")
        prev_right_lay = QVBoxLayout(prev_right)
        prev_right_lay.setContentsMargins(22, 0, 0, 0)
        prev_right_lay.setSpacing(10)

        self._prev_back_face = QLabel(i18n.tr("flashcards.back"), prev_right)
        self._prev_back_face.setObjectName("FlashcardsCardFaceLabel")

        self.preview_back_label = QLabel("", prev_right)
        self.preview_back_label.setObjectName("FlashcardsCardAnswer")
        self.preview_back_label.setWordWrap(True)
        self.preview_back_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.preview_back_label.installEventFilter(self)

        self.preview_back_image = QLabel(prev_right)
        self.preview_back_image.setObjectName("FlashcardsStudyImage")
        self.preview_back_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_back_image.installEventFilter(self)
        self.preview_back_image.hide()

        prev_right_lay.addWidget(self._prev_back_face)
        prev_right_lay.addWidget(self.preview_back_label)
        prev_right_lay.addWidget(self.preview_back_image)
        prev_right_lay.addStretch(1)

        prev_split.addWidget(prev_left, 1)
        prev_split.addWidget(prev_divider, 0)
        prev_split.addWidget(prev_right, 1)

        self.card_preview_body.setWidget(self.card_preview_card)

        self.card_body_stack.addWidget(self.card_edit_body)
        self.card_body_stack.addWidget(self.card_preview_body)
        layout.addWidget(self.card_body_stack, 1)

        self.card_error_label = QLabel("", page)
        self.card_error_label.setObjectName("FlashcardsModalError")
        self.card_error_label.setWordWrap(True)
        self.card_error_label.hide()
        layout.addWidget(self.card_error_label)

        footer_divider = QFrame(page)
        footer_divider.setObjectName("FlashcardsModalHairline")
        footer_divider.setFixedHeight(1)
        layout.addWidget(footer_divider)

        # Rodapé enxuto: Tags + vínculo opcional + atalhos à esquerda; Cancel + Save card à direita
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 4, 0, 0)
        footer_row.setSpacing(16)

        footer_left = QVBoxLayout()
        footer_left.setContentsMargins(0, 0, 0, 0)
        footer_left.setSpacing(4)

        tags_row = QHBoxLayout()
        tags_row.setContentsMargins(0, 0, 0, 0)
        tags_row.setSpacing(6)
        self._tags_label = QLabel(i18n.tr("flashcards.card.tags_label"), page)
        self._tags_label.setObjectName("FlashcardsTagsInlineLabel")
        self._tags_label.setToolTip(i18n.tr("flashcards.card.tags_tooltip"))
        self.tags_edit = QLineEdit(page)
        self.tags_edit.setObjectName("FlashcardsTagsInlineEdit")
        self.tags_edit.setPlaceholderText(i18n.tr("flashcards.card.tags_placeholder"))
        self.tags_edit.setToolTip(i18n.tr("flashcards.card.tags_tooltip"))
        self.tags_edit.installEventFilter(self)
        tags_row.addWidget(self._tags_label)
        tags_row.addWidget(self.tags_edit, 1)
        footer_left.addLayout(tags_row)

        self.link_source_checkbox = QCheckBox(i18n.tr("flashcards.card.link_source"), page)
        self.link_source_checkbox.setObjectName("FlashcardsSourceCheck")
        self.link_source_checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link_source_checkbox.setChecked(True)
        self.link_source_checkbox.installEventFilter(self)
        self.link_source_checkbox.hide()
        footer_left.addWidget(self.link_source_checkbox)

        self.card_hint_label = QLabel(i18n.tr("flashcards.card.shortcuts_hint"), page)
        self.card_hint_label.setObjectName("FlashcardsSubtitle")
        footer_left.addWidget(self.card_hint_label)

        footer_right = QHBoxLayout()
        footer_right.setContentsMargins(0, 0, 0, 0)
        footer_right.setSpacing(10)

        self.card_cancel_btn = QPushButton(i18n.tr("flashcards.card.cancel"), page)
        self.card_cancel_btn.setObjectName("FlashcardsGhostCancelBtn")
        self.card_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_cancel_btn.clicked.connect(self.dismiss)

        self.card_save_btn = QPushButton(i18n.tr("flashcards.card.save"), page)
        self.card_save_btn.setObjectName("FlashcardsModalSaveBtn")
        self.card_save_btn.setFixedHeight(36)
        self.card_save_btn.setMinimumWidth(112)
        self.card_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_save_btn.clicked.connect(self.submit_card)

        footer_right.addWidget(self.card_cancel_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        footer_right.addWidget(self.card_save_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        footer_row.addLayout(footer_left, 1)
        footer_row.addLayout(footer_right, 0)
        layout.addLayout(footer_row)
        return page

    def _build_text_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.text_prompt_label = QLabel("", page)
        self.text_prompt_label.setObjectName("PanelTitle")
        layout.addWidget(self.text_prompt_label)

        self.text_input = QLineEdit(page)
        self.text_input.setObjectName("SidebarSearch")
        self.text_input.installEventFilter(self)
        self.text_input.returnPressed.connect(self.submit_text)
        layout.addWidget(self.text_input)

        self.text_error_label = QLabel("", page)
        self.text_error_label.setObjectName("FlashcardsModalError")
        self.text_error_label.setWordWrap(True)
        self.text_error_label.hide()
        layout.addWidget(self.text_error_label)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 8, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.text_cancel_btn = QPushButton(i18n.tr("dialog.cancel"), page)
        self.text_cancel_btn.setObjectName("FlashcardsSecondaryBtn")
        self.text_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text_cancel_btn.clicked.connect(self.dismiss)

        self.text_save_btn = QPushButton(i18n.tr("dialog.confirm"), page)
        self.text_save_btn.setObjectName("FlashcardsPrimaryBtn")
        self.text_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text_save_btn.clicked.connect(self.submit_text)

        btn_row.addWidget(self.text_cancel_btn)
        btn_row.addWidget(self.text_save_btn)
        layout.addLayout(btn_row)
        return page

    def _build_confirm_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        self.confirm_message_label = QLabel("", page)
        self.confirm_message_label.setObjectName("FlashcardsCardAnswer")
        self.confirm_message_label.setWordWrap(True)
        self.confirm_message_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.confirm_message_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum
        )
        layout.addWidget(self.confirm_message_label)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.confirm_cancel_btn = QPushButton(i18n.tr("dialog.cancel"), page)
        self.confirm_cancel_btn.setObjectName("FlashcardsSecondaryBtn")
        self.confirm_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_cancel_btn.clicked.connect(self.dismiss)

        self.confirm_ok_btn = QPushButton(i18n.tr("dialog.confirm"), page)
        self.confirm_ok_btn.setObjectName("FlashcardsPrimaryBtn")
        self.confirm_ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_ok_btn.clicked.connect(self.submit_confirm)

        btn_row.addWidget(self.confirm_cancel_btn)
        btn_row.addWidget(self.confirm_ok_btn)
        layout.addLayout(btn_row)
        return page

    def _build_export_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self._export_deck_lbl = QLabel(i18n.tr("flashcards.export.deck_label"), page)
        self._export_deck_lbl.setObjectName("PanelTitle")
        layout.addWidget(self._export_deck_lbl)

        self.export_deck_combo = QComboBox(page)
        self.export_deck_combo.installEventFilter(self)
        layout.addWidget(self.export_deck_combo)

        self._export_hint_lbl = QLabel(i18n.tr("flashcards.export.format_hint"), page)
        self._export_hint_lbl.setObjectName("FlashcardsSubtitle")
        self._export_hint_lbl.setWordWrap(True)
        layout.addWidget(self._export_hint_lbl)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.export_cancel_btn = QPushButton(i18n.tr("dialog.cancel"), page)
        self.export_cancel_btn.setObjectName("FlashcardsSecondaryBtn")
        self.export_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_cancel_btn.clicked.connect(self.dismiss)

        self.export_ok_btn = QPushButton(i18n.tr("flashcards.export.choose_file"), page)
        self.export_ok_btn.setObjectName("FlashcardsPrimaryBtn")
        self.export_ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_ok_btn.clicked.connect(self.submit_export)

        btn_row.addWidget(self.export_cancel_btn)
        btn_row.addWidget(self.export_ok_btn)
        layout.addLayout(btn_row)
        return page

    def _build_import_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.import_summary_label = QLabel("", page)
        self.import_summary_label.setObjectName("FlashcardsSubtitle")
        self.import_summary_label.setWordWrap(True)
        layout.addWidget(self.import_summary_label)

        self.import_counts_label = QLabel("", page)
        self.import_counts_label.setObjectName("FlashcardsSubtitle")
        self.import_counts_label.setWordWrap(True)
        self.import_counts_label.hide()
        layout.addWidget(self.import_counts_label)

        self._import_deck_lbl = QLabel(i18n.tr("flashcards.import.dest_deck"), page)
        self._import_deck_lbl.setObjectName("PanelTitle")
        layout.addWidget(self._import_deck_lbl)

        self.import_deck_combo = QComboBox(page)
        self.import_deck_combo.installEventFilter(self)
        layout.addWidget(self.import_deck_combo)

        self.import_delim_container = QWidget(page)
        delim_lay = QHBoxLayout(self.import_delim_container)
        delim_lay.setContentsMargins(0, 0, 0, 0)
        delim_lay.setSpacing(8)
        self._import_delim_lbl = QLabel(i18n.tr("flashcards.import.delimiter"), self.import_delim_container)
        self._import_delim_lbl.setObjectName("PanelTitle")
        self.import_delim_combo = QComboBox(self.import_delim_container)
        self.import_delim_combo.addItem(i18n.tr("flashcards.import.delim_auto"), None)
        self.import_delim_combo.addItem(i18n.tr("flashcards.import.delim_comma"), ",")
        self.import_delim_combo.addItem(i18n.tr("flashcards.import.delim_semicolon"), ";")
        self.import_delim_combo.addItem(i18n.tr("flashcards.import.delim_tab"), "\t")
        self.import_delim_combo.installEventFilter(self)
        self.import_delim_combo.currentIndexChanged.connect(self._on_import_delim_changed)
        delim_lay.addWidget(self._import_delim_lbl)
        delim_lay.addWidget(self.import_delim_combo, 1)
        self.import_delim_container.hide()
        layout.addWidget(self.import_delim_container)

        self._import_dup_lbl = QLabel(i18n.tr("flashcards.import.duplicates_label"), page)
        self._import_dup_lbl.setObjectName("PanelTitle")
        layout.addWidget(self._import_dup_lbl)

        self.import_duplicate_combo = QComboBox(page)
        self.import_duplicate_combo.addItem(i18n.tr("flashcards.import.skip_duplicates"), "skip")
        self.import_duplicate_combo.addItem(i18n.tr("flashcards.import.update_duplicates"), "update")
        self.import_duplicate_combo.installEventFilter(self)
        layout.addWidget(self.import_duplicate_combo)

        self.import_skip_dups_check = QCheckBox(i18n.tr("flashcards.import.skip_duplicates"), page)
        self.import_skip_dups_check.setChecked(True)
        self.import_skip_dups_check.toggled.connect(self._on_import_skip_dups_toggled)
        self.import_skip_dups_check.hide()
        layout.addWidget(self.import_skip_dups_check)

        self._import_preview_lbl = QLabel("", page)
        self._import_preview_lbl.setObjectName("PanelTitle")
        self._import_preview_lbl.hide()
        layout.addWidget(self._import_preview_lbl)

        self.import_preview_box = QFrame(page)
        self.import_preview_box.setObjectName("FlashcardsImportPreviewBox")
        self._import_preview_layout = QVBoxLayout(self.import_preview_box)
        self._import_preview_layout.setContentsMargins(10, 8, 10, 8)
        self._import_preview_layout.setSpacing(4)
        self.import_preview_box.hide()
        layout.addWidget(self.import_preview_box)

        self.import_error_label = QLabel("", page)
        self.import_error_label.setObjectName("FlashcardsModalError")
        self.import_error_label.setWordWrap(True)
        self.import_error_label.hide()
        layout.addWidget(self.import_error_label)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.import_cancel_btn = QPushButton(i18n.tr("flashcards.import.cancel"), page)
        self.import_cancel_btn.setObjectName("FlashcardsSecondaryBtn")
        self.import_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_cancel_btn.clicked.connect(self.dismiss)

        self.import_ok_btn = QPushButton(i18n.tr("flashcards.import.confirm"), page)
        self.import_ok_btn.setObjectName("FlashcardsPrimaryBtn")
        self.import_ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_ok_btn.clicked.connect(self.submit_import)

        btn_row.addWidget(self.import_cancel_btn)
        btn_row.addWidget(self.import_ok_btn)
        layout.addLayout(btn_row)
        self._import_delim_cb: Callable[[str | None, bool], None] | None = None
        return page

    def _build_free_review_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.free_review_subtitle = QLabel(i18n.tr("flashcards.free_review.subtitle"), page)
        self.free_review_subtitle.setObjectName("FlashcardsSubtitle")
        self.free_review_subtitle.setWordWrap(True)
        layout.addWidget(self.free_review_subtitle)

        self._free_review_deck_lbl = QLabel(i18n.tr("flashcards.free_review.scope"), page)
        self._free_review_deck_lbl.setObjectName("PanelTitle")
        layout.addWidget(self._free_review_deck_lbl)

        self.free_review_deck_combo = QComboBox(page)
        self.free_review_deck_combo.installEventFilter(self)
        self.free_review_deck_combo.currentIndexChanged.connect(self._update_free_review_count)
        layout.addWidget(self.free_review_deck_combo)

        self._free_review_tag_lbl = QLabel(i18n.tr("flashcards.free_review.by_tag"), page)
        self._free_review_tag_lbl.setObjectName("PanelTitle")
        layout.addWidget(self._free_review_tag_lbl)

        self.free_review_tag_combo = QComboBox(page)
        self.free_review_tag_combo.installEventFilter(self)
        self.free_review_tag_combo.currentIndexChanged.connect(self._update_free_review_count)
        layout.addWidget(self.free_review_tag_combo)

        self.free_review_shuffle_check = QCheckBox(i18n.tr("flashcards.free_review.shuffle"), page)
        self.free_review_shuffle_check.setChecked(True)
        layout.addWidget(self.free_review_shuffle_check)

        self.free_review_count_label = QLabel("", page)
        self.free_review_count_label.setObjectName("FlashcardsSubtitle")
        layout.addWidget(self.free_review_count_label)

        self.free_review_error_label = QLabel("", page)
        self.free_review_error_label.setObjectName("FlashcardsModalError")
        self.free_review_error_label.setWordWrap(True)
        self.free_review_error_label.hide()
        layout.addWidget(self.free_review_error_label)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.free_review_cancel_btn = QPushButton(i18n.tr("flashcards.import.cancel"), page)
        self.free_review_cancel_btn.setObjectName("FlashcardsSecondaryBtn")
        self.free_review_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.free_review_cancel_btn.clicked.connect(self.dismiss)

        self.free_review_start_btn = QPushButton(i18n.tr("flashcards.free_review.start"), page)
        self.free_review_start_btn.setObjectName("FlashcardsPrimaryBtn")
        self.free_review_start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.free_review_start_btn.clicked.connect(self.submit_free_review)

        btn_row.addWidget(self.free_review_cancel_btn)
        btn_row.addWidget(self.free_review_start_btn)
        layout.addLayout(btn_row)
        self._free_review_count_fn: Callable[[int | None, str | None], int] | None = None
        return page

    def _build_stats_page(self) -> QWidget:
        page = QWidget(self.panel)
        page.setObjectName("FlashcardsCardInner")
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.stats_scroll = QScrollArea(page)
        self.stats_scroll.setObjectName("FlashcardsCardScroll")
        self.stats_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.stats_scroll.setWidgetResizable(True)
        self.stats_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        body = QWidget()
        body.setObjectName("FlashcardsCardInner")
        self._stats_body = body
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 6, 0)
        body_lay.setSpacing(14)

        # ---- Bloco 1: Resumo geral de domínio ----
        mastery_card = QFrame(body)
        mastery_card.setObjectName("FlashcardsStatsCard")
        mastery_lay = QVBoxLayout(mastery_card)
        mastery_lay.setContentsMargins(16, 14, 16, 14)
        mastery_lay.setSpacing(10)

        mastery_hdr = QHBoxLayout()
        mastery_hdr.setContentsMargins(0, 0, 0, 0)
        mastery_hdr.setSpacing(8)
        self._stats_mastery_title = QLabel(i18n.tr("flashcards.stats.overall_mastery"), mastery_card)
        self._stats_mastery_title.setObjectName("FlashcardsStatsSectionTitle")
        self.stats_retention_badge = QLabel(i18n.tr("flashcards.stats.retention_empty"), mastery_card)
        self.stats_retention_badge.setObjectName("FlashcardsStatsBadge")
        self.stats_retention_badge.setToolTip(i18n.tr("flashcards.stats.retention_tooltip"))
        mastery_hdr.addWidget(self._stats_mastery_title, 1)
        mastery_hdr.addWidget(self.stats_retention_badge)
        mastery_lay.addLayout(mastery_hdr)

        self.stats_mastery_bar = _MasteryBarWidget(mastery_card)
        mastery_lay.addWidget(self.stats_mastery_bar)

        legend_row = QHBoxLayout()
        legend_row.setContentsMargins(0, 0, 0, 0)
        legend_row.setSpacing(18)

        self.stats_new_legend = QLabel("", mastery_card)
        self.stats_new_legend.setObjectName("FlashcardsStatsLegend")
        self.stats_learning_legend = QLabel("", mastery_card)
        self.stats_learning_legend.setObjectName("FlashcardsStatsLegend")
        self.stats_consolidated_legend = QLabel("", mastery_card)
        self.stats_consolidated_legend.setObjectName("FlashcardsStatsLegend")

        legend_row.addWidget(self.stats_new_legend)
        legend_row.addWidget(self.stats_learning_legend)
        legend_row.addWidget(self.stats_consolidated_legend)
        legend_row.addStretch(1)
        mastery_lay.addLayout(legend_row)
        body_lay.addWidget(mastery_card)

        # ---- Bloco 2: Desempenho por baralho ----
        decks_card = QFrame(body)
        decks_card.setObjectName("FlashcardsStatsCard")
        decks_lay = QVBoxLayout(decks_card)
        decks_lay.setContentsMargins(16, 14, 16, 14)
        decks_lay.setSpacing(10)

        decks_hdr = QHBoxLayout()
        decks_hdr.setContentsMargins(0, 0, 0, 0)
        decks_hdr.setSpacing(8)
        self._stats_decks_title = QLabel(i18n.tr("flashcards.stats.by_deck"), decks_card)
        self._stats_decks_title.setObjectName("FlashcardsStatsSectionTitle")
        self._stats_decks_hint = QLabel(
            i18n.tr("flashcards.stats.sorted_by_difficulty"), decks_card
        )
        self._stats_decks_hint.setObjectName("FlashcardsSubtitle")
        decks_hdr.addWidget(self._stats_decks_title)
        decks_hdr.addWidget(self._stats_decks_hint, 1)
        decks_lay.addLayout(decks_hdr)

        self.stats_deck_table = QTableWidget(0, 5, decks_card)
        self.stats_deck_table.setObjectName("FlashcardsStatsTable")
        self.stats_deck_table.setHorizontalHeaderLabels(
            ["Baralho", "Cards", "Facilidade", "Acerto", "Erros"]
        )
        self.stats_deck_table.verticalHeader().setVisible(False)
        self.stats_deck_table.verticalHeader().setDefaultSectionSize(36)
        self.stats_deck_table.setShowGrid(False)
        self.stats_deck_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.stats_deck_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.stats_deck_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stats_deck_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.stats_deck_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        d_hdr = self.stats_deck_table.horizontalHeader()
        d_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 76), (2, 104), (3, 92), (4, 76)):
            d_hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.stats_deck_table.setColumnWidth(col, width)
            hdr_item = self.stats_deck_table.horizontalHeaderItem(col)
            if hdr_item is not None:
                hdr_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        d_name_hdr = self.stats_deck_table.horizontalHeaderItem(0)
        if d_name_hdr is not None:
            d_name_hdr.setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )

        self.stats_decks_empty_label = QLabel(i18n.tr("flashcards.stats.no_decks"), decks_card)
        self.stats_decks_empty_label.setObjectName("FlashcardsStatsEmpty")
        self.stats_decks_empty_label.hide()

        decks_lay.addWidget(self.stats_deck_table)
        decks_lay.addWidget(self.stats_decks_empty_label)
        body_lay.addWidget(decks_card)

        # ---- Bloco 3: Cards mais difíceis (Top 10) ----
        diff_card = QFrame(body)
        diff_card.setObjectName("FlashcardsStatsCard")
        diff_lay = QVBoxLayout(diff_card)
        diff_lay.setContentsMargins(16, 14, 16, 14)
        diff_lay.setSpacing(10)

        diff_hdr = QHBoxLayout()
        diff_hdr.setContentsMargins(0, 0, 0, 0)
        diff_hdr.setSpacing(8)
        self._stats_diff_title = QLabel(i18n.tr("flashcards.stats.hardest_cards"), diff_card)
        self._stats_diff_title.setObjectName("FlashcardsStatsSectionTitle")

        self.stats_train_difficult_btn = QPushButton(
            i18n.tr("flashcards.stats.practice_hard"), diff_card
        )
        self.stats_train_difficult_btn.setObjectName("FlashcardsPrimaryBtn")
        self.stats_train_difficult_btn.setIconSize(QSize(13, 13))
        self.stats_train_difficult_btn.setFixedHeight(32)
        self.stats_train_difficult_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stats_train_difficult_btn.setToolTip(
            i18n.tr("flashcards.stats.practice_hard_tooltip")
        )
        self.stats_train_difficult_btn.clicked.connect(self.submit_train_difficult)

        diff_hdr.addWidget(self._stats_diff_title, 1)
        diff_hdr.addWidget(self.stats_train_difficult_btn)
        diff_lay.addLayout(diff_hdr)

        self.stats_difficult_table = QTableWidget(0, 4, diff_card)
        self.stats_difficult_table.setObjectName("FlashcardsStatsTable")
        self.stats_difficult_table.setHorizontalHeaderLabels(
            ["Baralho", "Frente", "Erros", "Facilidade"]
        )
        self.stats_difficult_table.verticalHeader().setVisible(False)
        self.stats_difficult_table.verticalHeader().setDefaultSectionSize(36)
        self.stats_difficult_table.setShowGrid(False)
        self.stats_difficult_table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.stats_difficult_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.stats_difficult_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stats_difficult_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        c_hdr = self.stats_difficult_table.horizontalHeader()
        c_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.stats_difficult_table.setColumnWidth(0, 176)
        c_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col, width in ((2, 76), (3, 104)):
            c_hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.stats_difficult_table.setColumnWidth(col, width)
            hdr_item = self.stats_difficult_table.horizontalHeaderItem(col)
            if hdr_item is not None:
                hdr_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        for col in (0, 1):
            hdr_item = self.stats_difficult_table.horizontalHeaderItem(col)
            if hdr_item is not None:
                hdr_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                )

        self.stats_difficult_empty_label = QLabel(
            i18n.tr("flashcards.stats.no_hard_cards"), diff_card
        )
        self.stats_difficult_empty_label.setObjectName("FlashcardsStatsEmpty")
        self.stats_difficult_empty_label.hide()

        diff_lay.addWidget(self.stats_difficult_table)
        diff_lay.addWidget(self.stats_difficult_empty_label)
        body_lay.addWidget(diff_card)

        self.stats_scroll.setWidget(body)
        layout.addWidget(self.stats_scroll, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(8)
        self._stats_hint_lbl = QLabel(i18n.tr("flashcards.stats.sm2_footer"), page)
        self._stats_hint_lbl.setObjectName("FlashcardsSubtitle")
        self.stats_close_btn = QPushButton(i18n.tr("dialog.close"), page)
        self.stats_close_btn.setObjectName("FlashcardsSecondaryBtn")
        self.stats_close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stats_close_btn.clicked.connect(self.dismiss)
        footer.addWidget(self._stats_hint_lbl, 1)
        footer.addWidget(self.stats_close_btn)
        layout.addLayout(footer)
        return page

    # ------------------------------------------------------------------ #
    # Sincronização com janela host e tema                               #
    # ------------------------------------------------------------------ #

    def _sync_host(self) -> None:
        new_host = _resolve_host(self._owner)
        if new_host is not self._host:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
            self._host = new_host
            self.setParent(new_host)
            self._host.installEventFilter(self)
        self.setGeometry(self._host.rect())

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        is_blue = p.name == BLUE
        is_dark = is_dark_theme(p)
        chip_fg = "#B8D8F8" if is_blue else ("#B4CCE4" if is_dark else "#3B5268")
        self.deck_combo.set_chevron_color(chip_fg)
        self.close_btn.setIcon(icons.icon("close", p.muted))
        self.front_add_image_btn.setIcon(icons.icon("image_plus", p.muted))
        self.back_add_image_btn.setIcon(icons.icon("image_plus", p.muted))
        self.front_remove_image_btn.setIcon(icons.icon("trash", p.muted))
        self.back_remove_image_btn.setIcon(icons.icon("trash", p.muted))
        self.stats_train_difficult_btn.setIcon(
            icons.icon("play", p.text_strong if is_blue else p.input_bg)
        )
        self.stats_mastery_bar.set_dark(is_dark)
        if self._preview_mode:
            self._refresh_card_preview()
        if (
            self.is_open
            and self.pages.currentIndex() == self._PAGE_STATS
            and self._current_stats is not None
        ):
            self._render_statistics(self._current_stats)
        self.update()

    def cleanup(self) -> None:
        try:
            self._host.removeEventFilter(self)
        except RuntimeError:
            pass
        self._clear_callbacks()
        self.clear_side_image("front")
        self.clear_side_image("back")
        self.hide()

    def _clear_callbacks(self) -> None:
        self._card_submit_cb = None
        self._card_quick_submit_cb = None
        self._quick_create_deck_cb = None
        self._source_path_pending = ""
        self._source_page_pending = None
        self._text_submit_cb = None
        self._confirm_cb = None
        self._export_submit_cb = None
        self._import_submit_cb = None
        self._stats_train_cb = None
        self._cancel_cb = None

    def retranslate_ui(self) -> None:
        """Atualiza todos os rótulos, tooltips e placeholders do overlay ao trocar idioma ao vivo."""
        self.deck_combo.setToolTip(i18n.tr("flashcards.card.deck_label"))
        self.quick_new_deck_btn.setText(i18n.tr("flashcards.card.new_deck_short"))
        self.quick_new_deck_btn.setToolTip(i18n.tr("flashcards.card.new_deck_tooltip"))
        self.quick_deck_input.setPlaceholderText(i18n.tr("flashcards.card.new_deck_placeholder"))
        self.quick_deck_create_btn.setText(i18n.tr("flashcards.card.create_btn"))
        self.edit_mode_btn.setText(i18n.tr("flashcards.card.mode_edit"))
        self.edit_mode_btn.setToolTip(i18n.tr("flashcards.card.mode_edit_tooltip"))
        self.preview_mode_btn.setText(i18n.tr("flashcards.card.mode_preview"))
        self.preview_mode_btn.setToolTip(i18n.tr("flashcards.card.mode_preview_tooltip"))
        self.close_btn.setToolTip(i18n.tr("flashcards.card.close_tooltip"))

        self._front_col_label.setText(i18n.tr("flashcards.card.front_header"))
        self._back_col_label.setText(i18n.tr("flashcards.card.back_header"))
        self.front_edit.setPlaceholderText(i18n.tr("flashcards.card.front_placeholder"))
        self.back_edit.setPlaceholderText(i18n.tr("flashcards.card.back_placeholder"))
        self.front_add_image_btn.setText(i18n.tr("flashcards.card.image_btn"))
        self.front_add_image_btn.setToolTip(i18n.tr("flashcards.card.front_image_tooltip"))
        self.back_add_image_btn.setText(i18n.tr("flashcards.card.image_btn"))
        self.back_add_image_btn.setToolTip(i18n.tr("flashcards.card.back_image_tooltip"))
        self.front_remove_image_btn.setToolTip(
            i18n.tr("flashcards.card.remove_front_image_tooltip")
        )
        self.back_remove_image_btn.setToolTip(
            i18n.tr("flashcards.card.remove_back_image_tooltip")
        )
        self.swap_sides_btn.setToolTip(i18n.tr("flashcards.card.swap_tooltip"))

        fmt_tips = {
            "bold": "flashcards.card.fmt.bold",
            "italic": "flashcards.card.fmt.italic",
            "code": "flashcards.card.fmt.code",
            "highlight": "flashcards.card.fmt.highlight",
            "cloze": "flashcards.card.fmt.cloze",
        }
        for group in (self.front_format_buttons, self.back_format_buttons):
            for kind, btn in group.items():
                btn.setToolTip(i18n.tr(fmt_tips[kind]))

        self.card_preview_card.setToolTip(i18n.tr("flashcards.card.preview_click_tooltip"))
        self._prev_front_face.setText(i18n.tr("flashcards.front"))
        self._prev_back_face.setText(i18n.tr("flashcards.back"))
        self._tags_label.setText(i18n.tr("flashcards.card.tags_label"))
        self._tags_label.setToolTip(i18n.tr("flashcards.card.tags_tooltip"))
        self.tags_edit.setPlaceholderText(i18n.tr("flashcards.card.tags_placeholder"))
        self.tags_edit.setToolTip(i18n.tr("flashcards.card.tags_tooltip"))
        if self._source_ref_label:
            self.link_source_checkbox.setText(
                i18n.tr("flashcards.card.link_source_ref", ref=self._source_ref_label)
            )
        else:
            self.link_source_checkbox.setText(i18n.tr("flashcards.card.link_source"))
        self.card_hint_label.setText(i18n.tr("flashcards.card.shortcuts_hint"))
        self.card_cancel_btn.setText(i18n.tr("flashcards.card.cancel"))
        if self._card_modal_kind == "edit":
            self.card_save_btn.setText(i18n.tr("flashcards.card.save"))
            if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
                self.title_label.setText(i18n.tr("flashcards.card.edit_title"))
        elif self._card_modal_kind == "quick":
            self.card_save_btn.setText(i18n.tr("flashcards.card.create_card"))
            if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
                self.title_label.setText(i18n.tr("flashcards.card.quick_title"))
        else:
            self.card_save_btn.setText(i18n.tr("flashcards.card.add"))
            if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
                self.title_label.setText(i18n.tr("flashcards.card.new_title"))

        # Atualiza o prefixo "in {deck}" / "em {deck}" no chip de baralho
        for idx, (_did, dname) in enumerate(self._card_decks):
            if idx < self.deck_combo.count():
                self.deck_combo.setItemText(
                    idx, i18n.tr("flashcards.card.in_deck", deck=dname)
                )
        self.deck_combo.sync_chip_width()

        self.text_cancel_btn.setText(i18n.tr("dialog.cancel"))
        self.confirm_cancel_btn.setText(i18n.tr("dialog.cancel"))
        self.export_cancel_btn.setText(i18n.tr("dialog.cancel"))
        self._export_deck_lbl.setText(i18n.tr("flashcards.export.deck_label"))
        self._export_hint_lbl.setText(i18n.tr("flashcards.export.format_hint"))
        self.export_ok_btn.setText(i18n.tr("flashcards.export.choose_file"))
        self._import_dup_lbl.setText(i18n.tr("flashcards.import.duplicates_label"))
        if self.import_duplicate_combo.count() >= 2:
            self.import_duplicate_combo.setItemText(0, i18n.tr("flashcards.import.skip_duplicates"))
            self.import_duplicate_combo.setItemText(
                1, i18n.tr("flashcards.import.update_duplicates")
            )
        self._stats_mastery_title.setText(i18n.tr("flashcards.stats.overall_mastery"))
        self.stats_retention_badge.setToolTip(i18n.tr("flashcards.stats.retention_tooltip"))
        self._stats_decks_title.setText(i18n.tr("flashcards.stats.by_deck"))
        self._stats_decks_hint.setText(i18n.tr("flashcards.stats.sorted_by_difficulty"))
        self.stats_decks_empty_label.setText(i18n.tr("flashcards.stats.no_decks"))
        self._stats_diff_title.setText(i18n.tr("flashcards.stats.hardest_cards"))
        self.stats_train_difficult_btn.setText(i18n.tr("flashcards.stats.practice_hard"))
        self.stats_train_difficult_btn.setToolTip(
            i18n.tr("flashcards.stats.practice_hard_tooltip")
        )
        self.stats_difficult_empty_label.setText(i18n.tr("flashcards.stats.no_hard_cards"))
        self._stats_hint_lbl.setText(i18n.tr("flashcards.stats.sm2_footer"))
        self.stats_close_btn.setText(i18n.tr("dialog.close"))
        self.import_cancel_btn.setText(i18n.tr("flashcards.import.cancel"))
        self.free_review_cancel_btn.setText(i18n.tr("flashcards.import.cancel"))

        if self._preview_mode:
            self._refresh_card_preview()

    def _open_page(self, page_index: int, title: str, focus_widget: QWidget) -> None:
        self._previous_focus = QApplication.focusWidget()
        self._sync_host()
        is_card_page = page_index == self._PAGE_CARD
        self.title_label.setText(title)
        if is_card_page:
            self.title_label.setObjectName("FlashcardsModalEditorialTitle")
            self.title_label.setFont(_create_modal_serif_font(24))
            self._panel_layout.setContentsMargins(28, 20, 28, 18)
            self._panel_layout.setSpacing(12)
        else:
            self.title_label.setObjectName("FlashcardsModalTitle")
            self.title_label.setFont(create_ui_font())
            self._panel_layout.setContentsMargins(20, 18, 20, 18)
            self._panel_layout.setSpacing(14)
        st = self.title_label.style()
        if st is not None:
            st.unpolish(self.title_label)
            st.polish(self.title_label)

        self.deck_combo.setVisible(is_card_page)
        if is_card_page:
            self.deck_combo.sync_chip_width()
        else:
            self.quick_new_deck_btn.hide()
        self.card_mode_toggle_frame.setVisible(is_card_page)
        self.card_header_divider.setVisible(is_card_page)

        for idx in range(self.pages.count()):
            page = self.pages.widget(idx)
            if idx == page_index:
                page.setMinimumHeight(0)
                page.setMaximumHeight(16777215)
                v_pol = (
                    QSizePolicy.Policy.Expanding
                    if is_card_page
                    else QSizePolicy.Policy.Maximum
                )
                page.setSizePolicy(QSizePolicy.Policy.Expanding, v_pol)
            else:
                page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
                page.setMinimumHeight(0)
                page.setMaximumHeight(0)

        self.pages.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding if is_card_page else QSizePolicy.Policy.Maximum,
        )
        self.pages.setCurrentIndex(page_index)
        self._update_panel_dimensions(page_index)
        self.show()
        self._update_panel_dimensions(page_index)
        self.raise_()
        focus_widget.setFocus()
        QTimer.singleShot(0, self._recenter_if_open)

    def _recenter_if_open(self) -> None:
        if not self.is_open:
            return
        self._update_panel_dimensions(self.pages.currentIndex())

    def _position_panel(self) -> None:
        """Centraliza o painel horizontal e verticalmente na largura/altura total visível do overlay."""
        host_rect = self._host.rect()
        if self.geometry() != host_rect:
            self.setGeometry(host_rect)
        pw = self.panel.width()
        ph = self.panel.height()
        x = max(0, (self.width() - pw) // 2)
        y = max(0, (self.height() - ph) // 2)
        if self.panel.x() != x or self.panel.y() != y:
            self.panel.move(x, y)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.is_open:
            self._position_panel()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._position_panel()

    def _update_panel_dimensions(self, page_index: int) -> None:
        self.setGeometry(self._host.rect())
        avail_w = max(320, self._host.width() - 48)
        avail_h = max(360, self._host.height() - 48)
        max_h: int | None = None
        if page_index == self._PAGE_CARD:
            responsive_w = int(self._host.width() * 0.86)
            target_w = min(1120, max(560, min(avail_w, responsive_w)))
            responsive_h = int(self._host.height() * 0.78)
            target_h = min(720, max(440, min(avail_h, responsive_h)))
            self.panel.setFixedWidth(target_w)
            self.panel.setFixedHeight(target_h)
            self.pages.setMaximumHeight(16777215)
        elif page_index == self._PAGE_STATS:
            responsive_w = int(self._host.width() * 0.90)
            target_w = min(860, max(320, min(avail_w, responsive_w)))
            max_h = max(460, int(self._host.height() * 0.80))
            self.panel.setFixedWidth(target_w)
            self.panel.setMinimumHeight(0)
            self.panel.setMaximumHeight(max_h)
            pages_max_h = max(340, max_h - 76)
            self.pages.setMaximumHeight(pages_max_h)
            if self._stats_body is not None:
                if self._stats_body.layout() is not None:
                    self._stats_body.layout().activate()
                ideal_scroll_h = self._stats_body.sizeHint().height() + 8
                self.stats_scroll.setMinimumHeight(
                    min(ideal_scroll_h, max(240, pages_max_h - 46))
                )
        else:
            target_w = min(420, avail_w)
            self.panel.setFixedWidth(target_w)
            self.panel.setMinimumHeight(0)
            self.panel.setMaximumHeight(16777215)
            cur_page = self.pages.currentWidget()
            if cur_page is not None:
                content_w = max(200, target_w - 40)
                if cur_page.hasHeightForWidth():
                    cur_h = cur_page.heightForWidth(content_w)
                else:
                    cur_h = cur_page.sizeHint().height()
                self.pages.setMaximumHeight(max(1, cur_h))

        cur_page = self.pages.currentWidget()
        if cur_page is not None and cur_page.layout() is not None:
            cur_page.layout().invalidate()
            cur_page.adjustSize()
        if self.pages.layout() is not None:
            self.pages.layout().invalidate()
        if self.panel.layout() is not None:
            self.panel.layout().invalidate()
            self.panel.layout().activate()
        self.pages.updateGeometry()
        self.panel.updateGeometry()
        if page_index == self._PAGE_CARD:
            self.panel.resize(target_w, target_h)
        else:
            self.panel.adjustSize()
            hint_h = self.panel.sizeHint().height()
            if max_h is not None:
                hint_h = min(max_h, hint_h)
            else:
                hint_h = min(avail_h, hint_h)
            self.panel.resize(target_w, max(1, hint_h))
        if self.panel.layout() is not None:
            self.panel.layout().activate()
        self._position_panel()

    def _finish_close(self, *, cancelled: bool) -> None:
        cancel_cb = self._cancel_cb if cancelled else None
        self._clear_callbacks()
        self._front_image_state = None
        self._back_image_state = None
        self.hide()
        prev = self._previous_focus
        self._previous_focus = None
        if prev is not None and prev is not self and not prev.isHidden():
            try:
                prev.setFocus()
            except RuntimeError:
                pass
        if cancel_cb is not None:
            cancel_cb()
        self.closed.emit()

    @property
    def is_open(self) -> bool:
        return not self.isHidden()

    def dismiss(self) -> None:
        """Fecha e cancela o modal atual sem travar a UI."""
        if not self.is_open:
            return
        self._finish_close(cancelled=True)

    # ------------------------------------------------------------------ #
    # Anexo e colagem de imagens na Frente e no Verso                    #
    # ------------------------------------------------------------------ #

    def _side_widgets(self, side: str) -> tuple[QFrame, QLabel, QLabel]:
        if side == "front":
            return self.front_image_bar, self.front_image_thumb, self.front_image_info
        return self.back_image_bar, self.back_image_thumb, self.back_image_info

    def _get_side_state(self, side: str) -> str | Path | QImage | None:
        return self._front_image_state if side == "front" else self._back_image_state

    def _set_side_state(self, side: str, value: str | Path | QImage | None) -> None:
        if side == "front":
            self._front_image_state = value
        else:
            self._back_image_state = value

    def has_side_image(self, side: str) -> bool:
        state = self._get_side_state(side)
        if state is None:
            return False
        if isinstance(state, str):
            return bool(state.strip())
        return True

    def clear_side_image(self, side: str) -> None:
        self._set_side_state(side, None)
        bar, thumb, info = self._side_widgets(side)
        thumb.clear()
        info.clear()
        bar.hide()
        if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
            self._update_panel_dimensions(self._PAGE_CARD)

    def set_side_image(self, side: str, source: str | Path | QImage | None) -> bool:
        """Define a imagem pendente/atual de `front` ou `back` e atualiza a miniatura."""
        if source is None or (isinstance(source, str) and not source.strip()):
            self.clear_side_image(side)
            return True

        bar, thumb, info = self._side_widgets(side)
        pix = QPixmap()
        label_text = ""

        if isinstance(source, str):
            rel = source.strip()
            resolved = (
                self._store.resolve_media_path(rel)
                if self._store is not None
                else None
            )
            if resolved is not None and resolved.is_file():
                pix = QPixmap(str(resolved))
            if not pix.isNull():
                label_text = f"{Path(rel).name} ({pix.width()}×{pix.height()})"
            else:
                label_text = i18n.tr(
                    "flashcards.card.img_missing_suffix", name=Path(rel).name
                )
            self._set_side_state(side, rel)
        elif isinstance(source, Path):
            if not source.is_file():
                self.card_error_label.setText(i18n.tr("flashcards.card.err_img_missing"))
                self.card_error_label.show()
                return False
            if source.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
                self.card_error_label.setText(i18n.tr("flashcards.card.err_img_format"))
                self.card_error_label.show()
                return False
            pix = QPixmap(str(source))
            if pix.isNull():
                self.card_error_label.setText(i18n.tr("flashcards.card.err_img_load"))
                self.card_error_label.show()
                return False
            label_text = f"{source.name} ({pix.width()}×{pix.height()})"
            self._set_side_state(side, source)
        elif isinstance(source, QImage):
            if source.isNull():
                self.card_error_label.setText(i18n.tr("flashcards.card.err_img_clipboard"))
                self.card_error_label.show()
                return False
            detached = QImage(source)
            pix = QPixmap.fromImage(detached)
            label_text = i18n.tr(
                "flashcards.card.img_pasted", w=detached.width(), h=detached.height()
            )
            self._set_side_state(side, detached)
        else:
            return False

        if not pix.isNull():
            scaled = pix.scaled(
                72,
                40,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            thumb.setPixmap(scaled)
        else:
            thumb.clear()
            thumb.setText("—")

        info.setText(label_text)
        info.setToolTip(label_text)
        bar.show()
        self.card_error_label.hide()
        if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
            self._update_panel_dimensions(self._PAGE_CARD)
        return True

    def choose_image_file(self, side: str) -> bool:
        start_dir = (
            str(self._store.workspace)
            if self._store is not None and self._store.workspace is not None
            else ""
        )
        file_str, _ = QFileDialog.getOpenFileName(
            self._host,
            i18n.tr("flashcards.card.select_image_title"),
            start_dir,
            i18n.tr("flashcards.card.select_image_filter"),
        )
        if not file_str:
            return False
        return self.set_side_image(side, Path(file_str))

    def paste_image_from_clipboard(self, side: str) -> bool:
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        mime = clipboard.mimeData()
        img_file = _first_supported_image_url(mime)
        if img_file is not None:
            return self.set_side_image(side, img_file)
        if mime is not None and mime.hasImage():
            img = clipboard.image()
            if img.isNull():
                raw = mime.imageData()
                img = raw.toImage() if isinstance(raw, QPixmap) else raw
            if isinstance(img, QImage) and not img.isNull():
                return self.set_side_image(side, img)
        img = clipboard.image()
        if not img.isNull():
            return self.set_side_image(side, img)
        return False

    # ------------------------------------------------------------------ #
    # Modo Pré-visualização (Edit | Preview)                             #
    # ------------------------------------------------------------------ #

    @property
    def is_card_preview_mode(self) -> bool:
        return self._preview_mode

    def _resolve_pending_pixmap(self, state: str | Path | QImage | None) -> QPixmap:
        if state is None:
            return QPixmap()
        if isinstance(state, str):
            rel = state.strip()
            if not rel or self._store is None:
                return QPixmap()
            resolved = self._store.resolve_media_path(rel)
            if resolved is not None and resolved.is_file():
                return QPixmap(str(resolved))
            return QPixmap()
        if isinstance(state, Path):
            return QPixmap(str(state)) if state.is_file() else QPixmap()
        if isinstance(state, QImage):
            return QPixmap.fromImage(state) if not state.isNull() else QPixmap()
        return QPixmap()

    def _set_preview_face_text(
        self,
        label: QLabel,
        raw_text: str,
        *,
        reveal_cloze: bool,
        has_image: bool,
        empty_placeholder: str,
    ) -> None:
        text = raw_text.strip()
        if text:
            if has_card_formatting(text):
                label.setTextFormat(Qt.TextFormat.RichText)
                label.setText(
                    render_card_html(
                        text, palette=self._palette, reveal_cloze=reveal_cloze
                    )
                )
            else:
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setText(text)
            label.show()
        elif not has_image:
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(empty_placeholder)
            label.show()
        else:
            label.setText("")
            label.hide()

    def _set_preview_face_image(
        self, label: QLabel, state: str | Path | QImage | None
    ) -> bool:
        pix = self._resolve_pending_pixmap(state)
        if pix.isNull():
            label.clear()
            label.hide()
            return False
        max_w = max(200, (self.panel.width() // 2) - 64)
        max_h = 200
        if pix.width() > max_w or pix.height() > max_h:
            scaled = pix.scaled(
                max_w,
                max_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            scaled = pix
        label.setPixmap(scaled)
        label.show()
        return True

    def _refresh_card_preview(self) -> None:
        has_front_img = self._set_preview_face_image(
            self.preview_front_image, self._front_image_state
        )
        has_back_img = self._set_preview_face_image(
            self.preview_back_image, self._back_image_state
        )
        self._set_preview_face_text(
            self.preview_front_label,
            self.front_edit.toPlainText(),
            reveal_cloze=False,
            has_image=has_front_img,
            empty_placeholder=i18n.tr("flashcards.card.preview_empty_front"),
        )
        self._set_preview_face_text(
            self.preview_back_label,
            self.back_edit.toPlainText(),
            reveal_cloze=True,
            has_image=has_back_img,
            empty_placeholder=i18n.tr("flashcards.card.preview_empty_back"),
        )

    def set_card_preview_mode(
        self, enabled: bool, *, focus_side: str | None = None
    ) -> None:
        enabled = bool(enabled)
        if enabled:
            if not self._preview_mode:
                locked_h = self.card_body_stack.height()
                if locked_h > 0:
                    self.card_body_stack.setFixedHeight(locked_h)
            self._preview_mode = True
            self._refresh_card_preview()
            self.card_body_stack.setCurrentWidget(self.card_preview_body)
        else:
            self._preview_mode = False
            self.card_body_stack.setCurrentWidget(self.card_edit_body)
            self.card_body_stack.setMinimumHeight(0)
            self.card_body_stack.setMaximumHeight(16777215)

        self.edit_mode_btn.blockSignals(True)
        self.preview_mode_btn.blockSignals(True)
        self.edit_mode_btn.setChecked(not self._preview_mode)
        self.preview_mode_btn.setChecked(self._preview_mode)
        self.edit_mode_btn.blockSignals(False)
        self.preview_mode_btn.blockSignals(False)

        if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
            if self._preview_mode:
                self.setFocus()
            else:
                target_side = focus_side or self._last_edit_side
                target_edit = self.back_edit if target_side == "back" else self.front_edit
                target_edit.setFocus()

    def toggle_card_preview_mode(self) -> None:
        self.set_card_preview_mode(not self._preview_mode)

    # ------------------------------------------------------------------ #
    # APIs de abertura                                                   #
    # ------------------------------------------------------------------ #

    def swap_card_sides(self) -> None:
        """Troca o conteúdo (texto e imagens) entre os campos Frente e Verso."""
        front_txt = self.front_edit.toPlainText()
        back_txt = self.back_edit.toPlainText()
        front_img = self._front_image_state
        back_img = self._back_image_state
        self.front_edit.setPlainText(back_txt)
        self.back_edit.setPlainText(front_txt)
        self.set_side_image("front", back_img)
        self.set_side_image("back", front_img)
        if self._preview_mode:
            self._refresh_card_preview()

    def _toggle_quick_deck_row(self, show: bool | None = None) -> None:
        target = self.quick_deck_row.isHidden() if show is None else bool(show)
        self.quick_deck_row.setVisible(target)
        if target:
            self.quick_deck_input.setFocus()
            self.quick_deck_input.selectAll()
        if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
            self._update_panel_dimensions(self._PAGE_CARD)

    def create_quick_deck(self) -> bool:
        """Cria um novo baralho inline dentro do modal rápido e seleciona-o no combo."""
        if self._quick_create_deck_cb is None:
            return False
        name = self.quick_deck_input.text().strip()
        if not name:
            self.card_error_label.setText(i18n.tr("flashcards.card.err_no_deck_name"))
            self.card_error_label.show()
            self.quick_deck_input.setFocus()
            return False
        result = self._quick_create_deck_cb(name)
        if isinstance(result, str):
            self.card_error_label.setText(result)
            self.card_error_label.show()
            self.quick_deck_input.setFocus()
            return False
        # Adiciona ou seleciona o baralho retornado
        existing_idx = self.deck_combo.findData(result.id)
        if existing_idx < 0:
            self._card_decks.append((result.id, result.name))
            self.deck_combo.addItem(
                i18n.tr("flashcards.card.in_deck", deck=result.name), result.id
            )
            existing_idx = self.deck_combo.count() - 1
        self.deck_combo.setCurrentIndex(existing_idx)
        self.deck_combo.sync_chip_width()
        self.quick_deck_input.clear()
        self.quick_deck_row.hide()
        self.card_error_label.hide()
        if self.is_open and self.pages.currentIndex() == self._PAGE_CARD:
            self._update_panel_dimensions(self._PAGE_CARD)
        self.front_edit.setFocus()
        return True

    def open_card_editor(
        self,
        decks: list[Deck],
        *,
        selected_deck_id: int | None = None,
        card: Card | None = None,
        on_submit: Callable[[int, str, str, str, str, str], str | None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._card_submit_cb = on_submit
        self._cancel_cb = on_cancel
        self._last_edit_side = "front"
        self._card_modal_kind = "edit" if card is not None else "new"
        self._source_ref_label = ""
        self.set_card_preview_mode(False)

        self.quick_new_deck_btn.hide()
        self.quick_deck_row.hide()
        self.quick_deck_input.clear()
        self.link_source_checkbox.hide()
        self.link_source_checkbox.setChecked(False)

        self.deck_combo.clear()
        self._card_decks = [(d.id, d.name) for d in decks]
        target_deck_id = card.deck_id if card is not None else selected_deck_id
        selected_idx = 0
        for idx, deck in enumerate(decks):
            self.deck_combo.addItem(
                i18n.tr("flashcards.card.in_deck", deck=deck.name), deck.id
            )
            if target_deck_id is not None and deck.id == target_deck_id:
                selected_idx = idx
        if decks:
            self.deck_combo.setCurrentIndex(selected_idx)

        self.front_edit.setPlainText(card.front if card is not None else "")
        self.back_edit.setPlainText(card.back if card is not None else "")
        self.tags_edit.setText(card.tags if card is not None else "")
        self.set_side_image("front", card.front_image if card is not None else None)
        self.set_side_image("back", card.back_image if card is not None else None)
        self.card_error_label.hide()
        self.retranslate_ui()

        title = (
            i18n.tr("flashcards.card.edit_title")
            if card is not None
            else i18n.tr("flashcards.card.new_title")
        )
        self._open_page(self._PAGE_CARD, title, self.front_edit)

    def open_quick_card_editor(
        self,
        decks: list[Deck],
        *,
        selected_deck_id: int | None = None,
        initial_front: str = "",
        initial_back: str = "",
        initial_tags: str = "",
        initial_front_image: str | Path | QImage | None = None,
        initial_back_image: str | Path | QImage | None = None,
        source_path: str = "",
        source_page: int | None = None,
        source_label: str = "",
        suggested_new_deck_name: str = "",
        on_create_deck: Callable[[str], Deck | str] | None = None,
        on_submit: Callable[[int, str, str, str, str, str, str, int | None], str | None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        """Abre o modal rápido de criação de flashcard a partir de uma nota, desenho ou PDF."""
        self._clear_callbacks()
        self._card_quick_submit_cb = on_submit
        self._quick_create_deck_cb = on_create_deck
        self._source_path_pending = source_path.strip()
        self._source_page_pending = source_page if self._source_path_pending else None
        self._cancel_cb = on_cancel
        self._last_edit_side = "front"
        self._card_modal_kind = "quick"
        self.set_card_preview_mode(False)

        self.deck_combo.clear()
        self._card_decks = [(d.id, d.name) for d in decks]
        selected_idx = 0
        for idx, deck in enumerate(decks):
            self.deck_combo.addItem(
                i18n.tr("flashcards.card.in_deck", deck=deck.name), deck.id
            )
            if selected_deck_id is not None and deck.id == selected_deck_id:
                selected_idx = idx
        if decks:
            self.deck_combo.setCurrentIndex(selected_idx)

        can_create_deck = on_create_deck is not None
        self.quick_new_deck_btn.setVisible(can_create_deck)
        self.quick_deck_input.setText(suggested_new_deck_name if not decks else "")
        self.quick_deck_row.setVisible(can_create_deck and not decks)

        self.front_edit.setPlainText(initial_front)
        self.back_edit.setPlainText(initial_back)
        self.tags_edit.setText(initial_tags.strip())
        self.set_side_image("front", initial_front_image)
        self.set_side_image("back", initial_back_image)

        if self._source_path_pending:
            note_stem = Path(self._source_path_pending).stem
            if self._source_path_pending.lower().endswith(".md"):
                ref = (
                    f"{source_label} · [[{note_stem}]]"
                    if source_label and source_label != note_stem
                    else f"[[{note_stem}]]"
                )
            else:
                ref = source_label or note_stem
            self._source_ref_label = ref
            self.link_source_checkbox.setText(
                i18n.tr("flashcards.card.link_source_ref", ref=ref)
            )
            self.link_source_checkbox.setToolTip(self._source_path_pending)
            self.link_source_checkbox.setChecked(True)
            self.link_source_checkbox.show()
        else:
            self._source_ref_label = ""
            self.link_source_checkbox.setChecked(False)
            self.link_source_checkbox.hide()

        self.card_error_label.hide()
        self.retranslate_ui()

        has_front_prefill = bool(initial_front) or self.has_side_image("front")
        has_back_prefill = bool(initial_back) or self.has_side_image("back")
        focus_widget: QWidget = (
            self.quick_deck_input
            if (can_create_deck and not decks)
            else (self.back_edit if (has_front_prefill and not has_back_prefill) else self.front_edit)
        )
        self._open_page(
            self._PAGE_CARD, i18n.tr("flashcards.card.quick_title"), focus_widget
        )

    def open_text_prompt(
        self,
        title: str,
        label: str,
        *,
        text: str = "",
        placeholder: str = "",
        confirm_label: str = "Salvar",
        on_submit: Callable[[str], str | None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._text_submit_cb = on_submit
        self._cancel_cb = on_cancel

        self.text_prompt_label.setText(label)
        self.text_input.setPlaceholderText(placeholder)
        self.text_input.setText(text)
        self.text_input.selectAll()
        self.text_error_label.hide()
        self.text_save_btn.setText(confirm_label)

        self._open_page(self._PAGE_TEXT, title, self.text_input)

    def open_confirm(
        self,
        title: str,
        message: str,
        *,
        confirm_label: str | None = None,
        danger: bool = False,
        on_confirm: Callable[[], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._confirm_cb = on_confirm
        self._cancel_cb = on_cancel

        self.confirm_message_label.setText(message)
        self.confirm_cancel_btn.setText(i18n.tr("dialog.cancel"))
        self.confirm_cancel_btn.show()
        self.confirm_ok_btn.setText(
            confirm_label if confirm_label is not None else i18n.tr("dialog.confirm")
        )
        self.confirm_ok_btn.setObjectName(
            "FlashcardsDangerBtn" if danger else "FlashcardsPrimaryBtn"
        )
        st = self.confirm_ok_btn.style()
        if st is not None:
            st.unpolish(self.confirm_ok_btn)
            st.polish(self.confirm_ok_btn)

        self._open_page(self._PAGE_CONFIRM, title, self.confirm_ok_btn)

    def open_notice(
        self,
        title: str,
        message: str,
        *,
        button_label: str | None = None,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._confirm_cb = on_close
        self._cancel_cb = on_close

        self.confirm_message_label.setText(message)
        self.confirm_cancel_btn.hide()
        self.confirm_ok_btn.setText(
            button_label if button_label is not None else i18n.tr("dialog.ok")
        )
        self.confirm_ok_btn.setObjectName("FlashcardsPrimaryBtn")
        st = self.confirm_ok_btn.style()
        if st is not None:
            st.unpolish(self.confirm_ok_btn)
            st.polish(self.confirm_ok_btn)

        self._open_page(self._PAGE_CONFIRM, title, self.confirm_ok_btn)

    def open_export_prompt(
        self,
        decks: list[Deck],
        *,
        selected_deck_id: int | None = None,
        on_submit: Callable[[int | None], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._export_submit_cb = on_submit
        self._cancel_cb = on_cancel

        self.export_deck_combo.clear()
        total_cards = sum(d.total_count for d in decks)
        card_word = "card" if total_cards == 1 else "cards"
        self.export_deck_combo.addItem(f"Todos os baralhos ({total_cards} {card_word})", None)

        select_idx = 0
        for idx, deck in enumerate(decks, start=1):
            word = "card" if deck.total_count == 1 else "cards"
            self.export_deck_combo.addItem(f"{deck.name} ({deck.total_count} {word})", deck.id)
            if selected_deck_id is not None and deck.id == selected_deck_id:
                select_idx = idx
        self.export_deck_combo.setCurrentIndex(select_idx)

        self._open_page(self._PAGE_EXPORT, "Exportar baralhos", self.export_deck_combo)

    def update_import_preview(
        self,
        *,
        summary_text: str | None = None,
        counts_text: str = "",
        preview_samples: Sequence[tuple[str, str]] = (),
        error_text: str = "",
    ) -> None:
        if summary_text is not None:
            self.import_summary_label.setText(summary_text)
        if counts_text:
            self.import_counts_label.setText(counts_text)
            self.import_counts_label.show()
        else:
            self.import_counts_label.hide()

        while self._import_preview_layout.count():
            item = self._import_preview_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        samples = list(preview_samples)[:5]
        if samples:
            self._import_preview_lbl.setText(
                i18n.tr("flashcards.import.preview_label", count=len(samples))
            )
            self._import_preview_lbl.show()
            for front, back in samples:
                f_line = " ".join(front.split())
                b_line = " ".join(back.split())
                if len(f_line) > 42:
                    f_line = f_line[:41].rstrip() + "…"
                if len(b_line) > 42:
                    b_line = b_line[:41].rstrip() + "…"
                row_lbl = QLabel(f"{f_line}  →  {b_line}", self.import_preview_box)
                row_lbl.setObjectName("FlashcardsImportPreviewRow")
                self._import_preview_layout.addWidget(row_lbl)
            self.import_preview_box.show()
        else:
            self._import_preview_lbl.hide()
            self.import_preview_box.hide()

        if error_text:
            self.import_error_label.setText(error_text)
            self.import_error_label.show()
        else:
            self.import_error_label.hide()

    def _on_import_delim_changed(self, _index: int) -> None:
        if self._import_delim_cb is not None:
            delim = self.import_delim_combo.currentData()
            self._import_delim_cb(delim, self.import_skip_dups_check.isChecked())

    def _on_import_skip_dups_toggled(self, checked: bool) -> None:
        self.import_duplicate_combo.blockSignals(True)
        self.import_duplicate_combo.setCurrentIndex(0 if checked else 1)
        self.import_duplicate_combo.blockSignals(False)
        if self._import_delim_cb is not None:
            delim = self.import_delim_combo.currentData()
            self._import_delim_cb(delim, checked)

    def open_import_prompt(
        self,
        summary_text: str,
        auto_label: str,
        decks: list[Deck],
        *,
        on_submit: Callable[[int | None, str], str | None],
        on_cancel: Callable[[], None] | None = None,
        show_delimiter: bool = False,
        current_delimiter: str | None = None,
        counts_text: str = "",
        preview_samples: Sequence[tuple[str, str]] = (),
        use_skip_checkbox: bool = False,
        on_options_changed: Callable[[str | None, bool], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._import_submit_cb = on_submit
        self._cancel_cb = on_cancel
        self._import_delim_cb = None

        self._import_deck_lbl.setText(i18n.tr("flashcards.import.dest_deck"))
        self._import_delim_lbl.setText(i18n.tr("flashcards.import.delimiter"))
        self.import_delim_combo.setItemText(0, i18n.tr("flashcards.import.delim_auto"))
        self.import_delim_combo.setItemText(1, i18n.tr("flashcards.import.delim_comma"))
        self.import_delim_combo.setItemText(2, i18n.tr("flashcards.import.delim_semicolon"))
        self.import_delim_combo.setItemText(3, i18n.tr("flashcards.import.delim_tab"))
        self.import_skip_dups_check.setText(i18n.tr("flashcards.import.skip_duplicates"))
        self.import_cancel_btn.setText(i18n.tr("flashcards.import.cancel"))
        self.import_ok_btn.setText(i18n.tr("flashcards.import.confirm"))

        self.import_summary_label.setText(summary_text)
        self.import_deck_combo.clear()
        self.import_deck_combo.addItem(auto_label, None)
        for deck in decks:
            self.import_deck_combo.addItem(deck.name, deck.id)
        self.import_deck_combo.setCurrentIndex(0)

        self.import_delim_combo.blockSignals(True)
        delim_idx = 0
        if current_delimiter is not None:
            for idx in range(self.import_delim_combo.count()):
                if self.import_delim_combo.itemData(idx) == current_delimiter:
                    delim_idx = idx
                    break
        self.import_delim_combo.setCurrentIndex(delim_idx)
        self.import_delim_combo.blockSignals(False)
        self.import_delim_container.setVisible(show_delimiter)

        self.import_duplicate_combo.setCurrentIndex(0)
        self.import_skip_dups_check.blockSignals(True)
        self.import_skip_dups_check.setChecked(True)
        self.import_skip_dups_check.blockSignals(False)
        self.import_skip_dups_check.setVisible(use_skip_checkbox)
        self._import_dup_lbl.setVisible(not use_skip_checkbox)
        self.import_duplicate_combo.setVisible(not use_skip_checkbox)

        self.update_import_preview(
            summary_text=summary_text,
            counts_text=counts_text,
            preview_samples=preview_samples,
            error_text="",
        )
        self._import_delim_cb = on_options_changed

        self._open_page(
            self._PAGE_IMPORT,
            i18n.tr("flashcards.import.title"),
            self.import_deck_combo,
        )

    def _render_statistics(self, stats: StudyStatistics) -> None:
        is_blue = self._palette is not None and self._palette.name == BLUE
        is_dark = self._palette is not None and is_dark_theme(self._palette)
        col_new = "#7CC2FA" if is_blue else ("#60a5fa" if is_dark else "#2563eb")
        col_learn = "#E0B96A" if is_blue else ("#fbbf24" if is_dark else "#d97706")
        col_cons = "#76C7A3" if is_blue else ("#4ade80" if is_dark else "#16a34a")
        col_difficult = "#E0B96A" if is_blue else ("#fbbf24" if is_dark else "#b45309")
        col_ok = "#76C7A3" if is_blue else ("#4ade80" if is_dark else "#15803d")
        col_muted = self._palette.muted if self._palette else "#8f8e8a"

        # Bloco 1: Domínio geral + Retenção
        self.stats_mastery_bar.set_dark(is_dark)
        self.stats_mastery_bar.set_counts(
            stats.new_cards,
            stats.learning_cards,
            stats.consolidated_cards,
        )
        if stats.retention_rate is not None:
            rev_key = (
                "flashcards.stats.review_one"
                if stats.total_reviews == 1
                else "flashcards.stats.review_many"
            )
            rev_word = i18n.tr(rev_key)
            pct_str = (
                f"{stats.retention_rate:.1f}%".replace(".", ",")
                if i18n.get_language() == i18n.LANG_PT_BR
                else f"{stats.retention_rate:.1f}%"
            )
            self.stats_retention_badge.setText(
                i18n.tr(
                    "flashcards.stats.retention_value",
                    rate=pct_str,
                    reviews=stats.total_reviews,
                    unit=rev_word,
                )
            )
        else:
            self.stats_retention_badge.setText(i18n.tr("flashcards.stats.retention_empty"))

        total = stats.total_cards

        def _pct(val: int) -> str:
            if total <= 0:
                return "0%"
            return f"{round((val / total) * 100)}%"

        self.stats_new_legend.setTextFormat(Qt.TextFormat.RichText)
        self.stats_new_legend.setText(
            f'<span style="color:{col_new}; font-weight:700;">●</span> '
            f'Novos: <b>{stats.new_cards}</b> '
            f'<span style="color:{col_muted};">({_pct(stats.new_cards)})</span>'
        )
        self.stats_learning_legend.setTextFormat(Qt.TextFormat.RichText)
        self.stats_learning_legend.setText(
            f'<span style="color:{col_learn}; font-weight:700;">●</span> '
            f'Em aprendizagem: <b>{stats.learning_cards}</b> '
            f'<span style="color:{col_muted};">({_pct(stats.learning_cards)})</span>'
        )
        self.stats_consolidated_legend.setTextFormat(Qt.TextFormat.RichText)
        self.stats_consolidated_legend.setText(
            f'<span style="color:{col_cons}; font-weight:700;">●</span> '
            f'Consolidados: <b>{stats.consolidated_cards}</b> '
            f'<span style="color:{col_muted};">({_pct(stats.consolidated_cards)})</span>'
        )

        ui_font = create_ui_font()
        ui_font.setPixelSize(13)
        ui_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        ui_font_bold = create_ui_font()
        ui_font_bold.setPixelSize(13)
        ui_font_bold.setWeight(QFont.Weight.DemiBold)
        ui_font_bold.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        mono_bold = create_mono_font(pixel_size=13, weight=QFont.Weight.DemiBold)
        mono_bold.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        mono_reg = create_mono_font(pixel_size=13, weight=QFont.Weight.Normal)
        mono_reg.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        row_h = 36

        # Bloco 2: Desempenho por baralho (ordenado por dificuldade)
        self.stats_deck_table.setRowCount(0)
        if not stats.deck_stats:
            self.stats_deck_table.hide()
            self.stats_decks_empty_label.show()
        else:
            self.stats_decks_empty_label.hide()
            self.stats_deck_table.show()
            for row_idx, ds in enumerate(stats.deck_stats):
                self.stats_deck_table.insertRow(row_idx)
                self.stats_deck_table.setRowHeight(row_idx, row_h)

                is_difficult_deck = (
                    ds.total_cards > 0 and ds.avg_ease_factor < DEFAULT_EASE_FACTOR
                )

                name_item = QTableWidgetItem(ds.deck_name)
                name_item.setData(Qt.ItemDataRole.UserRole, ds.deck_id)
                name_item.setFont(ui_font_bold if is_difficult_deck else ui_font)
                if is_difficult_deck:
                    name_item.setForeground(QColor(col_difficult))
                self.stats_deck_table.setItem(row_idx, 0, name_item)

                cards_item = QTableWidgetItem(str(ds.total_cards))
                cards_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                cards_item.setFont(mono_reg)
                self.stats_deck_table.setItem(row_idx, 1, cards_item)

                ease_text = f"{ds.avg_ease_factor:.2f}" if ds.total_cards > 0 else "—"
                ease_item = QTableWidgetItem(ease_text)
                ease_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                ease_item.setFont(mono_bold if is_difficult_deck else mono_reg)
                if is_difficult_deck:
                    ease_item.setForeground(QColor(col_difficult))
                elif ds.total_cards == 0:
                    ease_item.setForeground(QColor(col_muted))
                self.stats_deck_table.setItem(row_idx, 2, ease_item)

                acc_text = (
                    f"{ds.accuracy_rate:.0f}%" if ds.accuracy_rate is not None else "—"
                )
                acc_item = QTableWidgetItem(acc_text)
                acc_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                acc_item.setFont(mono_reg)
                if ds.accuracy_rate is None:
                    acc_item.setForeground(QColor(col_muted))
                elif ds.accuracy_rate < 60.0:
                    acc_item.setForeground(QColor(col_difficult))
                elif ds.accuracy_rate >= 85.0:
                    acc_item.setForeground(QColor(col_ok))
                self.stats_deck_table.setItem(row_idx, 3, acc_item)

                lapses_item = QTableWidgetItem(str(ds.total_lapses))
                lapses_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                lapses_item.setFont(mono_bold if ds.total_lapses > 0 else mono_reg)
                if ds.total_lapses > 0:
                    lapses_item.setForeground(QColor(col_difficult))
                else:
                    lapses_item.setForeground(QColor(col_muted))
                self.stats_deck_table.setItem(row_idx, 4, lapses_item)

            visible_rows = min(len(stats.deck_stats), 5)
            header_h = max(34, self.stats_deck_table.horizontalHeader().sizeHint().height())
            self.stats_deck_table.setFixedHeight(header_h + visible_rows * row_h + 4)

        # Bloco 3: Cards mais difíceis (Top 10)
        self.stats_difficult_table.setRowCount(0)
        has_difficult = bool(stats.difficult_cards)
        self.stats_train_difficult_btn.setEnabled(has_difficult)
        self.stats_train_difficult_btn.setCursor(
            Qt.CursorShape.PointingHandCursor if has_difficult else Qt.CursorShape.ArrowCursor
        )
        if not has_difficult:
            self.stats_difficult_table.hide()
            self.stats_difficult_empty_label.show()
        else:
            self.stats_difficult_empty_label.hide()
            self.stats_difficult_table.show()
            for row_idx, card in enumerate(stats.difficult_cards):
                self.stats_difficult_table.insertRow(row_idx)
                self.stats_difficult_table.setRowHeight(row_idx, row_h)

                deck_item = QTableWidgetItem(card.deck_name)
                deck_item.setData(Qt.ItemDataRole.UserRole, card.id)
                deck_item.setFont(ui_font)
                deck_item.setForeground(QColor(col_muted))
                self.stats_difficult_table.setItem(row_idx, 0, deck_item)

                front_summary = _summarize_card_front(card, max_len=88)
                front_item = QTableWidgetItem(front_summary)
                front_item.setFont(ui_font)
                front_item.setToolTip(card.front or front_summary)
                self.stats_difficult_table.setItem(row_idx, 1, front_item)

                lapses_item = QTableWidgetItem(str(card.lapses))
                lapses_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                lapses_item.setFont(mono_bold if card.lapses > 0 else mono_reg)
                lapses_item.setForeground(
                    QColor(col_difficult if card.lapses > 0 else col_muted)
                )
                self.stats_difficult_table.setItem(row_idx, 2, lapses_item)

                ease_item = QTableWidgetItem(f"{card.ease_factor:.2f}")
                ease_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                ease_item.setFont(
                    mono_bold if card.ease_factor < DEFAULT_EASE_FACTOR else mono_reg
                )
                if card.ease_factor < DEFAULT_EASE_FACTOR:
                    ease_item.setForeground(QColor(col_difficult))
                self.stats_difficult_table.setItem(row_idx, 3, ease_item)

            visible_rows = min(len(stats.difficult_cards), 6)
            header_h = max(
                34, self.stats_difficult_table.horizontalHeader().sizeHint().height()
            )
            self.stats_difficult_table.setFixedHeight(header_h + visible_rows * row_h + 4)

    def open_statistics(
        self,
        stats: StudyStatistics,
        *,
        on_train_difficult: Callable[[list[Card]], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._current_stats = stats
        self._stats_train_cb = on_train_difficult
        self._cancel_cb = on_cancel
        self._render_statistics(stats)
        focus_target = (
            self.stats_train_difficult_btn
            if self.stats_train_difficult_btn.isEnabled()
            else self.stats_close_btn
        )
        self._open_page(self._PAGE_STATS, "Estatísticas de Estudo", focus_target)

    # ------------------------------------------------------------------ #
    # Submissão e validação                                              #
    # ------------------------------------------------------------------ #

    def _persist_pending_image(
        self, state: str | Path | QImage | None, newly_saved: list[str]
    ) -> str:
        if state is None:
            return ""
        if isinstance(state, str):
            return state.strip()
        if self._store is None:
            raise FlashcardStoreError(i18n.tr("flashcards.card.err_no_workspace"))
        saved_rel = self._store.save_media_image(state)
        newly_saved.append(saved_rel)
        return saved_rel

    def submit_card(self) -> bool:
        if self.deck_combo.count() == 0:
            if (
                self._quick_create_deck_cb is not None
                and self.quick_deck_input.text().strip()
            ):
                if not self.create_quick_deck():
                    return False
            else:
                self.card_error_label.setText(i18n.tr("flashcards.card.err_no_deck"))
                self.card_error_label.show()
                if not self.quick_deck_row.isHidden():
                    self.quick_deck_input.setFocus()
                return False
        front = self.front_edit.toPlainText().strip()
        back = self.back_edit.toPlainText().strip()
        if not front and not self.has_side_image("front"):
            self.card_error_label.setText(i18n.tr("flashcards.card.err_empty_front"))
            self.card_error_label.show()
            self.front_edit.setFocus()
            return False
        if not back and not self.has_side_image("back"):
            self.card_error_label.setText(i18n.tr("flashcards.card.err_empty_back"))
            self.card_error_label.show()
            self.back_edit.setFocus()
            return False

        newly_saved: list[str] = []
        try:
            front_img = self._persist_pending_image(self._front_image_state, newly_saved)
            back_img = self._persist_pending_image(self._back_image_state, newly_saved)
        except FlashcardStoreError as exc:
            if newly_saved and self._store is not None:
                self._store._delete_if_unreferenced(newly_saved)
            self.card_error_label.setText(str(exc))
            self.card_error_label.show()
            return False

        deck_id = int(self.deck_combo.currentData())
        tags = self.tags_edit.text().strip()
        if self._card_quick_submit_cb is not None:
            link_enabled = (
                not self.link_source_checkbox.isHidden()
                and self.link_source_checkbox.isChecked()
            )
            linked_path = self._source_path_pending if link_enabled else ""
            linked_page = self._source_page_pending if (link_enabled and linked_path) else None
            error = self._card_quick_submit_cb(
                deck_id,
                front,
                back,
                tags,
                front_img,
                back_img,
                linked_path,
                linked_page,
            )
            if error:
                if newly_saved and self._store is not None:
                    self._store._delete_if_unreferenced(newly_saved)
                self.card_error_label.setText(error)
                self.card_error_label.show()
                return False
        elif self._card_submit_cb is not None:
            error = self._card_submit_cb(deck_id, front, back, tags, front_img, back_img)
            if error:
                if newly_saved and self._store is not None:
                    self._store._delete_if_unreferenced(newly_saved)
                self.card_error_label.setText(error)
                self.card_error_label.show()
                return False
        self._finish_close(cancelled=False)
        return True

    def submit_text(self) -> bool:
        value = self.text_input.text().strip()
        if not value:
            self.text_error_label.setText(i18n.tr("flashcards.card.err_empty_name"))
            self.text_error_label.show()
            self.text_input.setFocus()
            return False
        if self._text_submit_cb is not None:
            error = self._text_submit_cb(value)
            if error:
                self.text_error_label.setText(error)
                self.text_error_label.show()
                self.text_input.setFocus()
                return False
        self._finish_close(cancelled=False)
        return True

    def submit_confirm(self) -> None:
        cb = self._confirm_cb
        self._finish_close(cancelled=False)
        if cb is not None:
            cb()

    def submit_export(self) -> None:
        cb = self._export_submit_cb
        deck_data = self.export_deck_combo.currentData()
        deck_id = int(deck_data) if deck_data is not None else None
        self._finish_close(cancelled=False)
        if cb is not None:
            cb(deck_id)

    def submit_import(self) -> bool:
        deck_data = self.import_deck_combo.currentData()
        target_deck_id = int(deck_data) if deck_data is not None else None
        dup_mode = str(self.import_duplicate_combo.currentData() or "skip")
        if self._import_submit_cb is not None:
            error = self._import_submit_cb(target_deck_id, dup_mode)
            if error:
                self.import_error_label.setText(error)
                self.import_error_label.show()
                return False
        self._finish_close(cancelled=False)
        return True

    def _update_free_review_count(self, _index: int = 0) -> None:
        if self._free_review_count_fn is None:
            return
        deck_data = self.free_review_deck_combo.currentData()
        deck_id = int(deck_data) if deck_data is not None else None
        tag_data = self.free_review_tag_combo.currentData()
        tag = str(tag_data) if tag_data else None
        count = self._free_review_count_fn(deck_id, tag)
        self.free_review_count_label.setText(i18n.tr("flashcards.free_review.count", count=count))
        self.free_review_start_btn.setEnabled(count > 0)
        self.free_review_error_label.hide()

    def open_free_review_prompt(
        self,
        decks: list[Deck],
        tags: list[str],
        *,
        count_fn: Callable[[int | None, str | None], int],
        on_submit: Callable[[int | None, str | None, bool], str | None],
        selected_deck_id: int | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._clear_callbacks()
        self._free_review_submit_cb = on_submit
        self._free_review_count_fn = count_fn
        self._cancel_cb = on_cancel

        self.free_review_subtitle.setText(i18n.tr("flashcards.free_review.subtitle"))
        self._free_review_deck_lbl.setText(i18n.tr("flashcards.free_review.scope"))
        self._free_review_tag_lbl.setText(i18n.tr("flashcards.free_review.by_tag"))
        self.free_review_shuffle_check.setText(i18n.tr("flashcards.free_review.shuffle"))
        self.free_review_cancel_btn.setText(i18n.tr("flashcards.import.cancel"))
        self.free_review_start_btn.setText(i18n.tr("flashcards.free_review.start"))

        self.free_review_deck_combo.blockSignals(True)
        self.free_review_deck_combo.clear()
        self.free_review_deck_combo.addItem(i18n.tr("flashcards.free_review.all_decks"), None)
        sel_idx = 0
        for idx, deck in enumerate(decks, start=1):
            self.free_review_deck_combo.addItem(f"{deck.name} ({deck.total_count})", deck.id)
            if selected_deck_id is not None and deck.id == selected_deck_id:
                sel_idx = idx
        self.free_review_deck_combo.setCurrentIndex(sel_idx)
        self.free_review_deck_combo.blockSignals(False)

        self.free_review_tag_combo.blockSignals(True)
        self.free_review_tag_combo.clear()
        self.free_review_tag_combo.addItem(i18n.tr("flashcards.free_review.all_tags"), None)
        for tag in tags:
            self.free_review_tag_combo.addItem(f"#{tag}", tag)
        self.free_review_tag_combo.setCurrentIndex(0)
        self.free_review_tag_combo.blockSignals(False)

        self.free_review_shuffle_check.setChecked(True)
        self.free_review_error_label.hide()
        self._update_free_review_count()

        self._open_page(
            self._PAGE_FREE_REVIEW,
            i18n.tr("flashcards.free_review.title"),
            self.free_review_deck_combo,
        )

    def submit_free_review(self) -> bool:
        deck_data = self.free_review_deck_combo.currentData()
        deck_id = int(deck_data) if deck_data is not None else None
        tag_data = self.free_review_tag_combo.currentData()
        tag = str(tag_data) if tag_data else None
        shuffle = self.free_review_shuffle_check.isChecked()
        if self._free_review_submit_cb is not None:
            error = self._free_review_submit_cb(deck_id, tag, shuffle)
            if error:
                self.free_review_error_label.setText(error)
                self.free_review_error_label.show()
                return False
        self._finish_close(cancelled=False)
        return True

    def submit_train_difficult(self) -> None:
        cb = self._stats_train_cb
        cards = (
            list(self._current_stats.difficult_cards)
            if self._current_stats is not None
            else []
        )
        if not cards:
            return
        self._finish_close(cancelled=False)
        if cb is not None:
            cb(cards)

    # ------------------------------------------------------------------ #
    # Eventos: backdrop, redimensionamento e atalhos                     #
    # ------------------------------------------------------------------ #

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 115))
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self.panel.geometry().contains(pos):
                self.dismiss()
                event.accept()
                return
        event.accept()

    def _focusable_modal_widgets(self) -> list[QWidget]:
        """Retorna os controles focáveis visíveis da página modal ativa em ordem de tabulação."""
        page_idx = self.pages.currentIndex()
        if page_idx == self._PAGE_CARD:
            if self._preview_mode:
                candidates: list[QWidget] = [
                    self.deck_combo,
                    self.quick_deck_input,
                    self.tags_edit,
                    self.link_source_checkbox,
                    self.card_cancel_btn,
                    self.card_save_btn,
                    self.close_btn,
                ]
            else:
                candidates = [
                    self.deck_combo,
                    self.quick_deck_input,
                    self.front_edit,
                    self.back_edit,
                    self.tags_edit,
                    self.link_source_checkbox,
                    self.card_cancel_btn,
                    self.card_save_btn,
                    self.close_btn,
                ]
        elif page_idx == self._PAGE_TEXT:
            candidates = [
                self.text_input,
                self.text_cancel_btn,
                self.text_save_btn,
                self.close_btn,
            ]
        elif page_idx == self._PAGE_EXPORT:
            candidates = [
                self.export_deck_combo,
                self.export_cancel_btn,
                self.export_ok_btn,
                self.close_btn,
            ]
        elif page_idx == self._PAGE_IMPORT:
            candidates = [
                self.import_deck_combo,
                self.import_duplicate_combo,
                self.import_cancel_btn,
                self.import_ok_btn,
                self.close_btn,
            ]
        elif page_idx == self._PAGE_STATS:
            candidates = [
                self.stats_train_difficult_btn,
                self.stats_close_btn,
                self.close_btn,
            ]
        else:
            candidates = [
                self.confirm_cancel_btn,
                self.confirm_ok_btn,
                self.close_btn,
            ]
        return [
            w
            for w in candidates
            if w.isEnabled()
            and not w.isHidden()
            and bool(w.focusPolicy() & Qt.FocusPolicy.TabFocus)
        ]

    def _cycle_focus(self, forward: bool) -> bool:
        """Mantém o foco circulando exclusivamente entre os controles internos do modal."""
        widgets = self._focusable_modal_widgets()
        if not widgets:
            return False
        current = QApplication.focusWidget()
        if current not in widgets:
            current = next((w for w in widgets if w.hasFocus()), None)
        if current in widgets:
            idx = (widgets.index(current) + (1 if forward else -1)) % len(widgets)
        else:
            idx = 0 if forward else len(widgets) - 1
        reason = (
            Qt.FocusReason.TabFocusReason
            if forward
            else Qt.FocusReason.BacktabFocusReason
        )
        widgets[idx].setFocus(reason)
        return True

    def focusNextPrevChild(self, next: bool) -> bool:
        if self.is_open:
            return self._cycle_focus(next)
        return super().focusNextPrevChild(next)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not bool(
            mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ):
            forward = key == Qt.Key.Key_Tab and not bool(
                mods & Qt.KeyboardModifier.ShiftModifier
            )
            if self._cycle_focus(forward):
                event.accept()
                return
        if (
            self.pages.currentIndex() == self._PAGE_CARD
            and bool(mods & Qt.KeyboardModifier.ControlModifier)
            and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            self.submit_card()
            event.accept()
            return
        if (
            self.pages.currentIndex() == self._PAGE_CARD
            and bool(mods & Qt.KeyboardModifier.ControlModifier)
            and not bool(mods & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier))
            and key == Qt.Key.Key_P
        ):
            self.toggle_card_preview_mode()
            event.accept()
            return
        super().keyPressEvent(event)

    def apply_text_format(self, side: str, kind: str) -> None:
        """Envolve a seleção (ou insere marcador) de formatação básica no campo da frente/verso."""
        edit = self.front_edit if side == "front" else self.back_edit
        cursor = edit.textCursor()
        selected = cursor.selectedText().replace("\u2029", "\n")

        if kind == "bold":
            prefix, suffix, placeholder = "**", "**", i18n.tr("flashcards.card.fmt_ph.bold")
        elif kind == "italic":
            prefix, suffix, placeholder = "*", "*", i18n.tr("flashcards.card.fmt_ph.italic")
        elif kind == "code":
            if "\n" in selected:
                prefix, suffix, placeholder = "```\n", "\n```", i18n.tr("flashcards.card.fmt_ph.code")
            else:
                prefix, suffix, placeholder = "`", "`", i18n.tr("flashcards.card.fmt_ph.code")
        elif kind == "highlight":
            prefix, suffix, placeholder = "==", "==", i18n.tr("flashcards.card.fmt_ph.highlight")
        elif kind == "cloze":
            prefix, suffix, placeholder = "{{c1::", "}}", i18n.tr("flashcards.card.fmt_ph.cloze")
        else:
            return

        cursor.beginEditBlock()
        if selected:
            if (
                len(selected) > len(prefix) + len(suffix)
                and selected.startswith(prefix)
                and selected.endswith(suffix)
            ):
                inner = selected[len(prefix) : len(selected) - len(suffix)]
                start = cursor.selectionStart()
                cursor.insertText(inner)
                cursor.setPosition(start)
                cursor.setPosition(start + len(inner), QTextCursor.MoveMode.KeepAnchor)
            else:
                start = cursor.selectionStart()
                cursor.insertText(f"{prefix}{selected}{suffix}")
                cursor.setPosition(start + len(prefix))
                cursor.setPosition(
                    start + len(prefix) + len(selected), QTextCursor.MoveMode.KeepAnchor
                )
        else:
            pos = cursor.position()
            cursor.insertText(f"{prefix}{placeholder}{suffix}")
            cursor.setPosition(pos + len(prefix))
            cursor.setPosition(
                pos + len(prefix) + len(placeholder), QTextCursor.MoveMode.KeepAnchor
            )
        cursor.endEditBlock()
        edit.setTextCursor(cursor)
        edit.setFocus()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._host and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._host.rect())
            if self.is_open:
                self._update_panel_dimensions(self.pages.currentIndex())
                self.raise_()
        elif obj is self.panel and event.type() == QEvent.Type.Resize and self.is_open:
            self._position_panel()
        elif event.type() == QEvent.Type.FocusIn:
            if obj is self.front_edit:
                self._last_edit_side = "front"
            elif obj is self.back_edit:
                self._last_edit_side = "back"
        elif (
            event.type() == QEvent.Type.MouseButtonRelease
            and self.is_open
            and self._preview_mode
            and obj
            in (
                self.card_preview_card,
                self.preview_front_label,
                self.preview_front_image,
                self.preview_back_label,
                self.preview_back_image,
            )
        ):
            if event.button() == Qt.MouseButton.LeftButton:
                target_side = (
                    "back"
                    if obj in (self.preview_back_label, self.preview_back_image)
                    else "front"
                )
                self.set_card_preview_mode(False, focus_side=target_side)
                return True
        elif event.type() == QEvent.Type.KeyPress and self.is_open:
            key = event.key()
            mods = event.modifiers()
            if key == Qt.Key.Key_Escape:
                self.dismiss()
                return True
            if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not bool(
                mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
            ):
                forward = key == Qt.Key.Key_Tab and not bool(
                    mods & Qt.KeyboardModifier.ShiftModifier
                )
                if self._cycle_focus(forward):
                    return True
            if (
                self.pages.currentIndex() == self._PAGE_CARD
                and bool(mods & Qt.KeyboardModifier.ControlModifier)
                and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            ):
                self.submit_card()
                return True
            if (
                self.pages.currentIndex() == self._PAGE_CARD
                and bool(mods & Qt.KeyboardModifier.ControlModifier)
                and not bool(
                    mods & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier)
                )
                and key == Qt.Key.Key_P
            ):
                self.toggle_card_preview_mode()
                return True
            if self.pages.currentIndex() == self._PAGE_CARD and obj in (
                self.front_edit,
                self.back_edit,
            ):
                side = "front" if obj is self.front_edit else "back"
                ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
                shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                alt = bool(mods & Qt.KeyboardModifier.AltModifier)
                if ctrl and not alt:
                    if not shift and key == Qt.Key.Key_B:
                        self.apply_text_format(side, "bold")
                        return True
                    if not shift and key == Qt.Key.Key_I:
                        self.apply_text_format(side, "italic")
                        return True
                    if not shift and key == Qt.Key.Key_E:
                        self.apply_text_format(side, "code")
                        return True
                    if not shift and key == Qt.Key.Key_H:
                        self.apply_text_format(side, "highlight")
                        return True
                    if shift and key == Qt.Key.Key_C:
                        self.apply_text_format(side, "cloze")
                        return True
                if event.matches(QKeySequence.StandardKey.Paste) or (
                    ctrl and not shift and key == Qt.Key.Key_V
                ):
                    if self.paste_image_from_clipboard(side):
                        return True
        return super().eventFilter(obj, event)
