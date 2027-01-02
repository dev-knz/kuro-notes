"""Widget minimalista de Mini Calculadora de Estudos para a barra lateral direita."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .calculator import ANGLE_DEG, ANGLE_RAD, CalcError, CalcResult, evaluate_expression
from .theme import Palette

MAX_HISTORY_ITEMS = 30
COMPACT_VISIBLE_HISTORY = 3
HISTORY_ROW_HEIGHT = 18
MAX_HISTORY_HEIGHT = 65

CALC_MODE_BASIC = "basic"
CALC_MODE_BIT = "bit"
CALC_MODE_SCI = "sci"

_CONTINUATION_OPERATORS = {
    "+",
    "-",
    "*",
    "/",
    "^",
    "!",
    " AND ",
    " OR ",
    " XOR ",
    " << ",
    " >> ",
}


class _ElidingButton(QPushButton):
    """Botão que elide textos longos sem expandir a largura mínima da barra lateral."""

    def __init__(
        self,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        parent: QWidget | None = None,
        font_size_tiers: tuple[int, ...] | None = None,
    ) -> None:
        super().__init__(parent)
        self._full_text: str = ""
        self._elide_mode = elide_mode
        self._font_size_tiers = font_size_tiers
        self._current_font_px: int | None = None
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self._refresh_elided_text()

    def full_text(self) -> str:
        return self._full_text

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(24, hint.height())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_elided_text()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_elided_text()

    def _effective_width(self) -> int:
        w = self.width()
        parent = self.parentWidget()
        if w <= 100 and parent is not None and parent.width() > w:
            w = parent.width()
        return w

    def _refresh_elided_text(self) -> None:
        icon_pad = (self.iconSize().width() + 6) if not self.icon().isNull() else 0
        avail = max(24, self._effective_width() - 12 - icon_pad)

        if self._font_size_tiers:
            chosen_px = self._font_size_tiers[-1]
            rendered: str | None = None
            base_font = self.font()
            for px in self._font_size_tiers:
                test_font = QFont(base_font)
                test_font.setPixelSize(px)
                fm = QFontMetrics(test_font)
                if fm.horizontalAdvance(self._full_text) <= avail:
                    chosen_px = px
                    rendered = self._full_text
                    break
            if rendered is None:
                test_font = QFont(base_font)
                test_font.setPixelSize(chosen_px)
                rendered = QFontMetrics(test_font).elidedText(
                    self._full_text, self._elide_mode, avail
                )
            if chosen_px != self._current_font_px:
                self._current_font_px = chosen_px
                prop_val = "" if chosen_px == self._font_size_tiers[0] else str(chosen_px)
                self.setProperty("calcBasePx", prop_val)
                st = self.style()
                if st is not None:
                    st.unpolish(self)
                    st.polish(self)
            super().setText(rendered)
            return

        elided = self.fontMetrics().elidedText(self._full_text, self._elide_mode, avail)
        super().setText(elided)


class _CalcHistoryScrollArea(QScrollArea):
    """Área rolável compacta do histórico (altura limitada para não engolir o espaço extra)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._preferred_height: int = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setMaximumHeight(MAX_HISTORY_HEIGHT)

    def set_preferred_height(self, height: int) -> None:
        self._preferred_height = max(0, min(MAX_HISTORY_HEIGHT, height))
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        return QSize(120, self._preferred_height)

    def minimumSizeHint(self) -> QSize:
        return QSize(40, self.minimumHeight())


class StudyCalculatorWidget(QWidget):
    """Card retrátil de calculadora de estudos com conversão BIN/HEX e histórico."""

    evaluated = Signal(object)  # CalcResult
    collapsedChanged = Signal(bool)

    def __init__(
        self,
        settings: QSettings | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings()
        self._palette: Palette | None = None
        self._collapsed: bool = bool(
            self._settings.value("calculatorCollapsed", False, bool)
        )
        raw_mode = str(self._settings.value("calculatorMode", "", str) or "").lower()
        if raw_mode in (CALC_MODE_BASIC, CALC_MODE_BIT, CALC_MODE_SCI):
            self._calc_mode: str = raw_mode
        else:
            legacy_bit = bool(self._settings.value("calculatorBitwise", False, bool))
            self._calc_mode = CALC_MODE_BIT if legacy_bit else CALC_MODE_BASIC

        raw_angle = str(
            self._settings.value("calculatorAngleMode", ANGLE_RAD, str) or ANGLE_RAD
        ).lower()
        self._angle_mode: str = raw_angle if raw_angle in (ANGLE_RAD, ANGLE_DEG) else ANGLE_RAD

        self._just_evaluated: bool = False
        self._last_result_value: int | float | None = None
        self._last_result_formatted: str | None = None
        self._history: list[tuple[str, str]] = []
        self._current_bin: str | None = None
        self._current_hex: str | None = None

        self._bin_feedback_timer = QTimer(self)
        self._bin_feedback_timer.setSingleShot(True)
        self._bin_feedback_timer.timeout.connect(self._restore_bin_label)

        self._hex_feedback_timer = QTimer(self)
        self._hex_feedback_timer.setSingleShot(True)
        self._hex_feedback_timer.timeout.connect(self._restore_hex_label)

        self._build_ui()
        self._apply_collapsed_state(save=False)
        self._apply_mode_state(save=False)
        self._apply_angle_mode_state(save=False)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.title_label.setText(i18n.tr("calc.title"))
        self.title_label.setToolTip(i18n.tr("calc.toggle_collapse_tooltip"))
        self.bitwise_toggle_btn.setToolTip(i18n.tr("calc.bitwise_tooltip"))
        self.scientific_toggle_btn.setToolTip(i18n.tr("calc.scientific_tooltip"))
        self.backspace_btn.setToolTip(i18n.tr("calc.backspace_tooltip"))
        if "C" in self.keypad_buttons:
            self.keypad_buttons["C"].setToolTip(i18n.tr("calc.clear_tooltip"))
        if "=" in self.keypad_buttons:
            self.keypad_buttons["="].setToolTip(i18n.tr("calc.eval_tooltip"))
        for label, key in getattr(self, "_sci_tooltip_keys", {}).items():
            btn = self.scientific_buttons.get(label)
            if btn is not None:
                btn.setToolTip(i18n.tr(key))
        self.collapse_btn.setToolTip(
            i18n.tr("calc.expand_tooltip")
            if self._collapsed
            else i18n.tr("calc.collapse_tooltip")
        )
        self.angle_mode_btn.setToolTip(
            i18n.tr("calc.angle_deg_tooltip")
            if self._angle_mode == ANGLE_DEG
            else i18n.tr("calc.angle_rad_tooltip")
        )
        self._restore_bin_label()
        self._restore_hex_label()
        self._rebuild_history_ui()

    # ------------------------------------------------------------------ #
    # Construção da interface                                            #
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        # Cabeçalho seguindo exatamente a hierarquia de Pomodoro e Tarefas
        self.title_label = QLabel(i18n.tr("calc.title"))
        self.title_label.setObjectName("PanelTitle")
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title_label.setToolTip(i18n.tr("calc.toggle_collapse_tooltip"))
        self.title_label.installEventFilter(self)

        self.bitwise_toggle_btn = QPushButton("BIT")
        self.bitwise_toggle_btn.setObjectName("CalcModeToggle")
        self.bitwise_toggle_btn.setCheckable(True)
        self.bitwise_toggle_btn.setChecked(self._calc_mode == CALC_MODE_BIT)
        self.bitwise_toggle_btn.setFixedSize(34, 20)
        self.bitwise_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bitwise_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bitwise_toggle_btn.setToolTip(i18n.tr("calc.bitwise_tooltip"))
        self.bitwise_toggle_btn.toggled.connect(self.set_bitwise_visible)

        self.scientific_toggle_btn = QPushButton("SCI")
        self.scientific_toggle_btn.setObjectName("CalcModeToggle")
        self.scientific_toggle_btn.setCheckable(True)
        self.scientific_toggle_btn.setChecked(self._calc_mode == CALC_MODE_SCI)
        self.scientific_toggle_btn.setFixedSize(34, 20)
        self.scientific_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scientific_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scientific_toggle_btn.setToolTip(i18n.tr("calc.scientific_tooltip"))
        self.scientific_toggle_btn.toggled.connect(self.set_scientific_visible)

        self.collapse_btn = QToolButton()
        self.collapse_btn.setFixedSize(24, 24)
        self.collapse_btn.setIconSize(QSize(14, 14))
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.collapse_btn.clicked.connect(self.toggle_collapsed)

        self._header_widget = QWidget(self)
        header = QHBoxLayout(self._header_widget)
        header.setContentsMargins(12, 8, 10, 6)
        header.setSpacing(4)
        header.addWidget(self.title_label, 1)
        header.addWidget(self.bitwise_toggle_btn)
        header.addWidget(self.scientific_toggle_btn)
        header.addWidget(self.collapse_btn)

        # Card principal compacto ancorado no topo (sem esticar verticalmente)
        self.card = QFrame()
        self.card.setObjectName("CalcCard")
        self.card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        # Histórico rolável compacto (altura limitada para 2–3 contas)
        self.history_container = _CalcHistoryScrollArea(self.card)
        self.history_container.setObjectName("CalcHistoryScroll")
        self.history_container.setFrameShape(QFrame.Shape.NoFrame)
        self.history_container.setWidgetResizable(True)
        self.history_container.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_container.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._history_content = QWidget(self.history_container)
        self._history_content.setObjectName("CalcHistoryContent")
        self._history_layout = QVBoxLayout(self._history_content)
        self._history_layout.setContentsMargins(0, 0, 0, 0)
        self._history_layout.setSpacing(1)
        self._history_layout.addStretch(1)

        self.history_buttons: list[_ElidingButton] = []
        for idx in range(MAX_HISTORY_ITEMS):
            hbtn = _ElidingButton(Qt.TextElideMode.ElideLeft, self._history_content)
            hbtn.setObjectName("CalcHistoryItem")
            hbtn.setFixedHeight(HISTORY_ROW_HEIGHT)
            hbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            hbtn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            hbtn.clicked.connect(lambda _=False, i=idx: self._on_history_clicked(i))
            hbtn.hide()
            self._history_layout.addWidget(hbtn)
            self.history_buttons.append(hbtn)

        self.history_container.setWidget(self._history_content)
        self.history_container.hide()

        # Visor numérico + botão apagar com altura fixa confortável (58px)
        self.display = QLineEdit(self.card)
        self.display.setObjectName("CalcDisplay")
        self.display.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.display.setPlaceholderText("0")
        self.display.setMinimumWidth(0)
        self.display.setFixedHeight(58)
        self.display.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.display.textEdited.connect(self._on_display_edited)
        self.display.installEventFilter(self)

        self.backspace_btn = QToolButton(self.card)
        self.backspace_btn.setObjectName("CalcBackspaceBtn")
        self.backspace_btn.setFixedSize(36, 58)
        self.backspace_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.backspace_btn.setIconSize(QSize(15, 15))
        self.backspace_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backspace_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.backspace_btn.setToolTip(i18n.tr("calc.backspace_tooltip"))
        self.backspace_btn.clicked.connect(self._on_backspace)

        display_row = QHBoxLayout()
        display_row.setContentsMargins(0, 0, 0, 0)
        display_row.setSpacing(5)
        display_row.addWidget(self.display, 1)
        display_row.addWidget(self.backspace_btn)

        # Feedback discreto de erro (sem cor vermelha)
        self.error_label = QLabel("", self.card)
        self.error_label.setObjectName("CalcErrorLabel")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.error_label.hide()

        # Conversão instantânea BIN / HEX empilhada em duas linhas para evitar cortes em 16/32 bits
        self.base_row_widget = QWidget(self.card)
        base_layout = QVBoxLayout(self.base_row_widget)
        base_layout.setContentsMargins(0, 0, 0, 0)
        base_layout.setSpacing(3)

        self.bin_btn = _ElidingButton(
            Qt.TextElideMode.ElideRight,
            self.base_row_widget,
            font_size_tiers=(10, 9, 8, 7),
        )
        self.bin_btn.setObjectName("CalcBaseBtn")
        self.bin_btn.setFixedHeight(21)
        self.bin_btn.setIconSize(QSize(10, 10))
        self.bin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bin_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bin_btn.clicked.connect(self.copy_bin)

        self.hex_btn = _ElidingButton(
            Qt.TextElideMode.ElideRight,
            self.base_row_widget,
            font_size_tiers=(10, 9, 8, 7),
        )
        self.hex_btn.setObjectName("CalcBaseBtn")
        self.hex_btn.setFixedHeight(21)
        self.hex_btn.setIconSize(QSize(10, 10))
        self.hex_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hex_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hex_btn.clicked.connect(self.copy_hex)

        base_layout.addWidget(self.bin_btn)
        base_layout.addWidget(self.hex_btn)
        self._restore_bin_label()
        self._restore_hex_label()
        self.base_row_widget.setVisible(False)

        # Linha opcional de operações bitwise (AND, OR, XOR, <<, >>)
        self.bitwise_row_widget = QWidget(self.card)
        self.bitwise_row_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        bit_layout = QHBoxLayout(self.bitwise_row_widget)
        bit_layout.setContentsMargins(0, 0, 0, 0)
        bit_layout.setSpacing(4)
        self.bitwise_buttons: dict[str, QPushButton] = {}
        for label, token in (
            ("AND", " AND "),
            ("OR", " OR "),
            ("XOR", " XOR "),
            ("<<", " << "),
            (">>", " >> "),
        ):
            btn = QPushButton(label, self.bitwise_row_widget)
            btn.setObjectName("CalcBitBtn")
            btn.setMinimumWidth(0)
            btn.setFixedHeight(32)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, t=token: self._on_token_clicked(t))
            bit_layout.addWidget(btn, 1)
            self.bitwise_buttons[label] = btn

        # Painel científico compacto (2 linhas x 5 colunas: sin/cos/tan/log/ln + RAD/DEG, √, π, e, !)
        self.scientific_row_widget = QWidget(self.card)
        self.scientific_row_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        sci_layout = QGridLayout(self.scientific_row_widget)
        sci_layout.setContentsMargins(0, 0, 0, 0)
        sci_layout.setSpacing(4)
        self.scientific_buttons: dict[str, QPushButton] = {}
        self._sci_tooltip_keys: dict[str, str] = {}

        sci_row_0 = (
            ("sin", "sin(", "calc.sci.sin"),
            ("cos", "cos(", "calc.sci.cos"),
            ("tan", "tan(", "calc.sci.tan"),
            ("log", "log(", "calc.sci.log"),
            ("ln", "ln(", "calc.sci.ln"),
        )
        for col, (label, token, tip_key) in enumerate(sci_row_0):
            btn = QPushButton(label, self.scientific_row_widget)
            btn.setObjectName("CalcSciBtn")
            btn.setMinimumWidth(0)
            btn.setFixedHeight(32)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(i18n.tr(tip_key))
            btn.clicked.connect(lambda _=False, t=token: self._on_token_clicked(t))
            sci_layout.addWidget(btn, 0, col)
            self.scientific_buttons[label] = btn
            self._sci_tooltip_keys[label] = tip_key

        self.angle_mode_btn = QPushButton("RAD", self.scientific_row_widget)
        self.angle_mode_btn.setObjectName("CalcAngleBtn")
        self.angle_mode_btn.setMinimumWidth(0)
        self.angle_mode_btn.setFixedHeight(32)
        self.angle_mode_btn.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        self.angle_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.angle_mode_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.angle_mode_btn.clicked.connect(self.toggle_angle_mode)
        sci_layout.addWidget(self.angle_mode_btn, 1, 0)

        sci_row_1 = (
            ("√", "√(", "calc.sci.sqrt"),
            ("π", "π", "calc.sci.pi"),
            ("e", "e", "calc.sci.e"),
            ("!", "!", "calc.sci.fact"),
        )
        for col_offset, (label, token, tip_key) in enumerate(sci_row_1, start=1):
            btn = QPushButton(label, self.scientific_row_widget)
            btn.setObjectName("CalcSciBtn")
            btn.setMinimumWidth(0)
            btn.setFixedHeight(32)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(i18n.tr(tip_key))
            btn.clicked.connect(lambda _=False, t=token: self._on_token_clicked(t))
            sci_layout.addWidget(btn, 1, col_offset)
            self.scientific_buttons[label] = btn
            self._sci_tooltip_keys[label] = tip_key

        for c in range(5):
            sci_layout.setColumnStretch(c, 1)

        # Teclado numérico compacto (4 colunas x 5 linhas, altura fixa de 40px por tecla)
        keypad = QGridLayout()
        keypad.setContentsMargins(0, 0, 0, 0)
        keypad.setSpacing(5)

        self.keypad_buttons: dict[str, QPushButton] = {}
        rows: list[list[tuple[str, str, str]]] = [
            [("C", "CLEAR", "CalcOpBtn"), ("(", "(", "CalcOpBtn"), (")", ")", "CalcOpBtn"), ("÷", "/", "CalcOpBtn")],
            [("7", "7", "CalcDigitBtn"), ("8", "8", "CalcDigitBtn"), ("9", "9", "CalcDigitBtn"), ("×", "*", "CalcOpBtn")],
            [("4", "4", "CalcDigitBtn"), ("5", "5", "CalcDigitBtn"), ("6", "6", "CalcDigitBtn"), ("−", "-", "CalcOpBtn")],
            [("1", "1", "CalcDigitBtn"), ("2", "2", "CalcDigitBtn"), ("3", "3", "CalcDigitBtn"), ("+", "+", "CalcOpBtn")],
            [("^", "^", "CalcOpBtn"), ("0", "0", "CalcDigitBtn"), (".", ".", "CalcDigitBtn"), ("=", "EVAL", "CalcEqualsBtn")],
        ]

        for r_idx, row_spec in enumerate(rows):
            for c_idx, (label, action, obj_name) in enumerate(row_spec):
                btn = QPushButton(label, self.card)
                btn.setObjectName(obj_name)
                btn.setMinimumWidth(0)
                btn.setFixedHeight(40)
                btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                if action == "CLEAR":
                    btn.setToolTip(i18n.tr("calc.clear_tooltip"))
                    btn.clicked.connect(self.clear)
                elif action == "EVAL":
                    btn.setToolTip(i18n.tr("calc.eval_tooltip"))
                    btn.clicked.connect(self.evaluate)
                else:
                    btn.clicked.connect(lambda _=False, t=action: self._on_token_clicked(t))
                keypad.addWidget(btn, r_idx, c_idx)
                self.keypad_buttons[label] = btn

        for c in range(4):
            keypad.setColumnStretch(c, 1)

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(9, 8, 9, 9)
        card_layout.setSpacing(6)
        card_layout.addWidget(self.history_container, 0)
        card_layout.addLayout(display_row, 0)
        card_layout.addWidget(self.error_label, 0)
        card_layout.addWidget(self.base_row_widget, 0)
        card_layout.addWidget(self.bitwise_row_widget, 0)
        card_layout.addWidget(self.scientific_row_widget, 0)
        card_layout.addLayout(keypad, 0)

        self.card_wrap_widget = QWidget(self)
        card_wrap = QHBoxLayout(self.card_wrap_widget)
        card_wrap.setContentsMargins(10, 0, 10, 10)
        card_wrap.setSpacing(0)
        card_wrap.addWidget(self.card)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._header_widget)
        root_layout.addWidget(self.card_wrap_widget, 0)
        root_layout.addStretch(1)

    # ------------------------------------------------------------------ #
    # Propriedades e estado retrátil / modos BIT e SCI                   #
    # ------------------------------------------------------------------ #

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    @property
    def calc_mode(self) -> str:
        return self._calc_mode

    @property
    def is_bitwise_visible(self) -> bool:
        return self._calc_mode == CALC_MODE_BIT

    @property
    def is_scientific_visible(self) -> bool:
        return self._calc_mode == CALC_MODE_SCI

    @property
    def angle_mode(self) -> str:
        return self._angle_mode

    @property
    def current_bin(self) -> str | None:
        return self._current_bin

    @property
    def current_hex(self) -> str | None:
        return self._current_hex

    def history(self) -> list[tuple[str, str]]:
        return list(self._history)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self._apply_collapsed_state(save=True)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def _apply_collapsed_state(self, *, save: bool) -> None:
        self.card_wrap_widget.setVisible(not self._collapsed)
        self.bitwise_toggle_btn.setVisible(not self._collapsed)
        self.scientific_toggle_btn.setVisible(not self._collapsed)
        self.collapse_btn.setToolTip(
            i18n.tr("calc.expand_tooltip")
            if self._collapsed
            else i18n.tr("calc.collapse_tooltip")
        )
        self._update_collapse_icon()
        if self._collapsed:
            header_h = max(30, self._header_widget.sizeHint().height())
            self.setMinimumHeight(header_h)
            self.setMaximumHeight(header_h)
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        else:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.updateGeometry()
        if save:
            self._settings.setValue("calculatorCollapsed", self._collapsed)
        self.collapsedChanged.emit(self._collapsed)

    def set_calc_mode(self, mode: str) -> None:
        normalized = mode.lower()
        if normalized not in (CALC_MODE_BASIC, CALC_MODE_BIT, CALC_MODE_SCI):
            return
        self._calc_mode = normalized
        self._apply_mode_state(save=True)

    def set_bitwise_visible(self, visible: bool) -> None:
        if visible:
            self.set_calc_mode(CALC_MODE_BIT)
        elif self._calc_mode == CALC_MODE_BIT:
            self.set_calc_mode(CALC_MODE_BASIC)

    def set_scientific_visible(self, visible: bool) -> None:
        if visible:
            self.set_calc_mode(CALC_MODE_SCI)
        elif self._calc_mode == CALC_MODE_SCI:
            self.set_calc_mode(CALC_MODE_BASIC)

    def _apply_mode_state(self, *, save: bool) -> None:
        is_bit = self._calc_mode == CALC_MODE_BIT
        is_sci = self._calc_mode == CALC_MODE_SCI
        self.base_row_widget.setVisible(is_bit)
        self.bitwise_row_widget.setVisible(is_bit)
        self.scientific_row_widget.setVisible(is_sci)

        if self.bitwise_toggle_btn.isChecked() != is_bit:
            self.bitwise_toggle_btn.blockSignals(True)
            self.bitwise_toggle_btn.setChecked(is_bit)
            self.bitwise_toggle_btn.blockSignals(False)

        if self.scientific_toggle_btn.isChecked() != is_sci:
            self.scientific_toggle_btn.blockSignals(True)
            self.scientific_toggle_btn.setChecked(is_sci)
            self.scientific_toggle_btn.blockSignals(False)

        self.updateGeometry()
        if save:
            self._settings.setValue("calculatorMode", self._calc_mode)
            self._settings.setValue("calculatorBitwise", is_bit)

    def set_angle_mode(self, mode: str) -> None:
        normalized = mode.lower()
        if normalized not in (ANGLE_RAD, ANGLE_DEG):
            return
        self._angle_mode = normalized
        self._apply_angle_mode_state(save=True)
        self._update_live_bases()

    def toggle_angle_mode(self) -> None:
        next_mode = ANGLE_DEG if self._angle_mode == ANGLE_RAD else ANGLE_RAD
        self.set_angle_mode(next_mode)

    def _apply_angle_mode_state(self, *, save: bool) -> None:
        is_deg = self._angle_mode == ANGLE_DEG
        self.angle_mode_btn.setText("DEG" if is_deg else "RAD")
        self.angle_mode_btn.setToolTip(
            i18n.tr("calc.angle_deg_tooltip")
            if is_deg
            else i18n.tr("calc.angle_rad_tooltip")
        )
        if save:
            self._settings.setValue("calculatorAngleMode", self._angle_mode)

    def focus_display(self) -> None:
        if self._collapsed:
            self.set_collapsed(False)
        self.display.setFocus()
        self.display.selectAll()

    # ------------------------------------------------------------------ #
    # Interação com visor, teclado, histórico e conversão de bases       #
    # ------------------------------------------------------------------ #

    def clear(self) -> None:
        self._just_evaluated = False
        self._last_result_value = None
        self._last_result_formatted = None
        self.display.clear()
        self._clear_error()
        self._set_bases(None, None)

    def _on_backspace(self) -> None:
        self._just_evaluated = False
        self._clear_error()
        self.display.backspace()
        self._sync_chained_result_state()
        self._update_live_bases()

    def _on_token_clicked(self, token: str) -> None:
        self._clear_error()
        if self._just_evaluated:
            if token in _CONTINUATION_OPERATORS:
                # Continua a partir do resultado anterior
                self.display.setCursorPosition(len(self.display.text()))
            else:
                # Novo dígito/função/constante inicia nova conta
                self.display.clear()
                self._last_result_value = None
                self._last_result_formatted = None
            self._just_evaluated = False

        if token in {"+", "-", "*", "/"}:
            insertion = f" {token} "
        else:
            insertion = token
        self.display.insert(insertion)
        self._sync_chained_result_state()
        self._update_live_bases()

    def _on_display_edited(self, _text: str) -> None:
        self._just_evaluated = False
        self._clear_error()
        self._sync_chained_result_state()
        self._update_live_bases()

    def _sync_chained_result_state(self) -> None:
        """Mantém o valor bruto apenas enquanto o texto do visor preserva o prefixo do último resultado."""
        if self._last_result_formatted is None:
            return
        text = self.display.text().lstrip()
        prefix = self._last_result_formatted
        if not text.startswith(prefix):
            self._last_result_value = None
            self._last_result_formatted = None
            return
        rest = text[len(prefix):]
        if rest and (rest[0].isdigit() or rest[0] == "."):
            self._last_result_value = None
            self._last_result_formatted = None

    def _resolve_expression_for_eval(self, raw: str) -> str:
        """Substitui o prefixo formatado do último resultado pelo valor bruto de ponto flutuante."""
        if self._last_result_value is None or not self._last_result_formatted:
            return raw
        prefix = self._last_result_formatted
        if not raw.startswith(prefix):
            return raw
        rest = raw[len(prefix):]
        if rest and (rest[0].isdigit() or rest[0] == "."):
            return raw
        return f"{repr(self._last_result_value)}{rest}"

    def evaluate(self) -> CalcResult | None:
        raw = self.display.text().strip()
        if not raw:
            self._clear_error()
            self._set_bases(None, None)
            return None
        expr_to_eval = self._resolve_expression_for_eval(raw)
        try:
            result = evaluate_expression(expr_to_eval, angle_mode=self._angle_mode)
        except CalcError as exc:
            self._show_error(str(exc))
            self._set_bases(None, None)
            return None

        self._clear_error()
        self._just_evaluated = True
        self._last_result_value = result.value
        self._last_result_formatted = result.formatted
        self.display.setText(result.formatted)
        self.display.setCursorPosition(len(result.formatted))
        self._set_bases(result.bin_str, result.hex_str)

        # Registra no histórico quando houve uma expressão diferente do resultado puro
        if raw != result.formatted:
            self._push_history(raw, result.formatted)
        self.evaluated.emit(result)
        return result

    def _push_history(self, expression: str, formatted_result: str) -> None:
        entry = (expression, formatted_result)
        if self._history and self._history[-1] == entry:
            return
        self._history.append(entry)
        if len(self._history) > MAX_HISTORY_ITEMS:
            self._history = self._history[-MAX_HISTORY_ITEMS:]
        self._rebuild_history_ui()

    def _rebuild_history_ui(self) -> None:
        if not self._history:
            self.history_container.hide()
            self.history_container.setMinimumHeight(0)
            self.history_container.setMaximumHeight(MAX_HISTORY_HEIGHT)
            self.history_container.set_preferred_height(0)
            return
        visible_rows = min(len(self._history), COMPACT_VISIBLE_HISTORY)
        compact_h = min(MAX_HISTORY_HEIGHT, visible_rows * (HISTORY_ROW_HEIGHT + 1) + 2)
        min_h = min(compact_h, HISTORY_ROW_HEIGHT + 3)
        self.history_container.setMinimumHeight(min_h)
        self.history_container.setMaximumHeight(compact_h)
        self.history_container.set_preferred_height(compact_h)
        self.history_container.show()
        for idx, btn in enumerate(self.history_buttons):
            if idx < len(self._history):
                expr, res = self._history[idx]
                btn.set_full_text(f"{expr} = {res}")
                btn.setToolTip(i18n.tr("calc.history_reinsert_tooltip", expr=expr, res=res))
                btn.show()
            else:
                btn.hide()
        QTimer.singleShot(0, self._scroll_history_to_bottom)

    def _scroll_history_to_bottom(self) -> None:
        bar = self.history_container.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    def _on_history_clicked(self, index: int) -> None:
        if not (0 <= index < len(self._history)):
            return
        _expr, value_text = self._history[index]
        self._clear_error()
        if self._just_evaluated:
            self.display.setText(value_text)
            self.display.setCursorPosition(len(value_text))
            self._just_evaluated = False
        else:
            self.display.insert(value_text)
        self._update_live_bases()

    def _update_live_bases(self) -> None:
        raw = self.display.text().strip()
        if not raw:
            self._set_bases(None, None)
            return
        try:
            res = evaluate_expression(raw, angle_mode=self._angle_mode)
        except CalcError:
            self._set_bases(None, None)
            return
        self._set_bases(res.bin_str, res.hex_str)

    def _set_bases(self, bin_str: str | None, hex_str: str | None) -> None:
        self._current_bin = bin_str
        self._current_hex = hex_str
        self._bin_feedback_timer.stop()
        self._hex_feedback_timer.stop()

        self._restore_bin_label()
        self._restore_hex_label()
        self.base_row_widget.setVisible(self.is_bitwise_visible)

    def _restore_bin_label(self) -> None:
        if self._current_bin is None:
            self.bin_btn.set_full_text("BIN —")
            self.bin_btn.setToolTip(i18n.tr("calc.bin_empty_tooltip"))
            self.bin_btn.setIcon(QIcon())
            self.bin_btn.setCursor(Qt.CursorShape.ArrowCursor)
            return
        self.bin_btn.set_full_text(f"BIN {self._current_bin}")
        self.bin_btn.setToolTip(i18n.tr("calc.copy_value_tooltip", value=self._current_bin))
        self.bin_btn.setIcon(self._muted_icon("copy"))
        self.bin_btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def _restore_hex_label(self) -> None:
        if self._current_hex is None:
            self.hex_btn.set_full_text("HEX —")
            self.hex_btn.setToolTip(i18n.tr("calc.hex_empty_tooltip"))
            self.hex_btn.setIcon(QIcon())
            self.hex_btn.setCursor(Qt.CursorShape.ArrowCursor)
            return
        self.hex_btn.set_full_text(f"HEX {self._current_hex}")
        self.hex_btn.setToolTip(i18n.tr("calc.copy_value_tooltip", value=self._current_hex))
        self.hex_btn.setIcon(self._muted_icon("copy"))
        self.hex_btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def copy_bin(self) -> None:
        if self._current_bin is None:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._current_bin)
        self.bin_btn.set_full_text(i18n.tr("calc.bin_copied"))
        self.bin_btn.setIcon(self._strong_icon("check"))
        self._bin_feedback_timer.start(1100)

    def copy_hex(self) -> None:
        if self._current_hex is None:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._current_hex)
        self.hex_btn.set_full_text(i18n.tr("calc.hex_copied"))
        self.hex_btn.setIcon(self._strong_icon("check"))
        self._hex_feedback_timer.start(1100)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def _clear_error(self) -> None:
        if self.error_label.isVisible():
            self.error_label.clear()
            self.error_label.hide()

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "title_label", None) and event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                self.toggle_collapsed()
                return True
        if obj is getattr(self, "display", None) and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) or event.text() == "=":
                self.evaluate()
                return True
            if key == Qt.Key.Key_Escape:
                self.clear()
                return True
            if key == Qt.Key.Key_Up and self._history:
                if not self.display.text().strip() or self._just_evaluated:
                    last_expr = self._history[-1][0]
                    self.display.setText(last_expr)
                    self.display.setCursorPosition(len(last_expr))
                    self._just_evaluated = False
                    self._update_live_bases()
                    return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ #
    # Tema                                                               #
    # ------------------------------------------------------------------ #

    def _muted_icon(self, name: str):
        color = self._palette.muted if self._palette else "#8f8e8a"
        return icons.icon(name, color)

    def _strong_icon(self, name: str):
        color = self._palette.text_strong if self._palette else "#37352f"
        return icons.icon(name, color)

    def _update_collapse_icon(self) -> None:
        icon_name = "chevron_up" if self._collapsed else "chevron_down"
        self.collapse_btn.setIcon(self._muted_icon(icon_name))

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._update_collapse_icon()
        self.backspace_btn.setIcon(icons.icon("backspace", palette.muted))
        if self._current_bin is not None and not self._bin_feedback_timer.isActive():
            self.bin_btn.setIcon(icons.icon("copy", palette.muted))
        if self._current_hex is not None and not self._hex_feedback_timer.isActive():
            self.hex_btn.setIcon(icons.icon("copy", palette.muted))
