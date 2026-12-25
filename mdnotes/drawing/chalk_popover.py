"""Popover flutuante exclusivo de configurações da ferramenta Giz (Chalk)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
)

from .. import i18n, icons
from ..drawing_model import (
    BRUSH_CHALK,
    PEN_WIDTH_MAX,
    PEN_WIDTH_MIN,
    PenSettings,
)
from ..pen_popover import (
    _SMOOTHING_PRESET_I18N,
    _WIDTH_SCALE,
    SMOOTHING_PRESETS,
    StrokePreviewWidget,
    ToggleSwitch,
)
from ..theme import LIGHT, Palette
from ..theme import palette as get_palette
from .chalk_sound import (
    DEFAULT_CHALK_SOUND_ENABLED,
    DEFAULT_CHALK_SOUND_VOLUME,
    normalize_chalk_sound_volume,
)

DEFAULT_CHALK_WIDTH = 5.5


def default_chalk_settings() -> PenSettings:
    """Retorna as configurações padrão independentes da ferramenta Giz."""
    return PenSettings(espessura=DEFAULT_CHALK_WIDTH, brush=BRUSH_CHALK).clamped()


def _as_chalk_settings(settings: PenSettings) -> PenSettings:
    c = settings.clamped()
    return PenSettings(
        espessura=c.espessura,
        sensibilidade_pressao=c.sensibilidade_pressao,
        curva_gamma=c.curva_gamma,
        suavizacao=c.suavizacao,
        ajuste_formas=c.ajuste_formas,
        riscar_apagar=c.riscar_apagar,
        botao_borracha=c.botao_borracha,
        brush=BRUSH_CHALK,
    ).clamped()


class ChalkSettingsPopover(QFrame):
    """Menu flutuante exclusivo da ferramenta Giz ancorado abaixo do botão de Giz."""

    settingsChanged = Signal(object)  # PenSettings (brush=BRUSH_CHALK)
    chalkSoundToggled = Signal(bool)
    chalkSoundVolumeChanged = Signal(int)
    testSoundRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PenPopover")
        self.setFixedWidth(274)
        self._palette = get_palette(LIGHT)
        self._settings = default_chalk_settings()
        self._chalk_sound_enabled: bool = DEFAULT_CHALK_SOUND_ENABLED
        self._chalk_sound_volume: int = DEFAULT_CHALK_SOUND_VOLUME
        self._syncing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        # Cabeçalho compacto
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)

        self._title_label = QLabel("", self)
        self._title_label.setObjectName("PenPopoverTitle")

        self.reset_btn = QToolButton(self)
        self.reset_btn.setObjectName("PenPopoverResetBtn")
        self.reset_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reset_btn.setIconSize(QSize(12, 12))
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset_btn.clicked.connect(self.reset_defaults)

        header.addWidget(self._title_label)
        header.addStretch(1)
        header.addWidget(self.reset_btn)
        layout.addLayout(header)

        # Área de preview texturizado de giz ao vivo
        self.preview = StrokePreviewWidget(self)
        layout.addWidget(self.preview)

        # Sliders de configuração independentes da Caneta
        self.width_slider, self.width_value_label, self._width_label, _ = self._add_slider_section(
            layout,
            "",
            round(PEN_WIDTH_MIN * _WIDTH_SCALE),
            round(PEN_WIDTH_MAX * _WIDTH_SCALE),
        )
        self.sensitivity_slider, self.sensitivity_value_label, self._sensitivity_label, _ = (
            self._add_slider_section(layout, "", 0, 100)
        )
        (
            self.curve_slider,
            self.curve_value_label,
            self._curve_label,
            self._curve_hint_labels,
        ) = self._add_slider_section(layout, "", -50, 50, hints=("", "", ""))
        self.smoothing_slider, self.smoothing_value_label, self._smoothing_label, _ = (
            self._add_slider_section(layout, "", 0, 100)
        )

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 2)
        preset_row.setSpacing(4)
        self.smoothing_preset_btns: dict[str, QToolButton] = {}
        for label, value in SMOOTHING_PRESETS:
            btn = QToolButton(self)
            btn.setObjectName("PenPresetBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, v=value: self.smoothing_slider.setValue(v))
            self.smoothing_preset_btns[label] = btn
            preset_row.addWidget(btn, 1)
        layout.addLayout(preset_row)

        # Divisor + gesto de apagar + controles de áudio dinâmico do giz
        divider = QFrame(self)
        divider.setObjectName("PenPopoverDivider")
        layout.addWidget(divider)

        (
            self.scribble_erase_toggle,
            self._scribble_erase_title_label,
            self._scribble_erase_hint_label,
        ) = self._add_toggle_row(layout, "", "", "")

        (
            self.chalk_sound_toggle,
            self._chalk_sound_title_label,
            self._chalk_sound_hint_label,
        ) = self._add_toggle_row(layout, "", "", "")

        (
            self.chalk_sound_volume_slider,
            self.chalk_sound_volume_value_label,
            self._chalk_sound_volume_label,
            _,
        ) = self._add_slider_section(layout, "", 0, 100)

        # Botão discreto para testar o som do giz imediatamente
        test_row = QHBoxLayout()
        test_row.setContentsMargins(0, 2, 0, 0)
        test_row.setSpacing(6)
        test_row.addStretch(1)
        self.test_sound_btn = QToolButton(self)
        self.test_sound_btn.setObjectName("PenPresetBtn")
        self.test_sound_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.test_sound_btn.setIconSize(QSize(12, 12))
        self.test_sound_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_sound_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.test_sound_btn.clicked.connect(self.testSoundRequested.emit)
        test_row.addWidget(self.test_sound_btn)
        layout.addLayout(test_row)

        self.width_slider.valueChanged.connect(self._on_controls_changed)
        self.sensitivity_slider.valueChanged.connect(self._on_controls_changed)
        self.curve_slider.valueChanged.connect(self._on_controls_changed)
        self.smoothing_slider.valueChanged.connect(self._on_controls_changed)
        self.scribble_erase_toggle.toggled.connect(self._on_controls_changed)
        self.chalk_sound_toggle.toggled.connect(self._on_chalk_sound_toggled)
        self.chalk_sound_volume_slider.valueChanged.connect(self._on_chalk_sound_volume_changed)

        self.retranslate_ui()
        self.set_chalk_settings(self._settings, emit=False)
        self.set_chalk_sound_enabled(self._chalk_sound_enabled, emit=False)
        self.set_chalk_sound_volume(self._chalk_sound_volume, emit=False)
        self.apply_theme(self._palette)

    def retranslate_ui(self) -> None:
        self._title_label.setText(i18n.tr("chalk.title"))
        self.reset_btn.setText(i18n.tr("chalk.reset"))
        self.reset_btn.setToolTip(i18n.tr("chalk.reset_tooltip"))

        self._width_label.setText(i18n.tr("pen.thickness"))
        self._sensitivity_label.setText(i18n.tr("pen.pressure_sensitivity"))
        self._curve_label.setText(i18n.tr("pen.pressure_curve"))
        if self._curve_hint_labels is not None:
            left_h, mid_h, right_h = self._curve_hint_labels
            left_h.setText(i18n.tr("pen.curve.soft"))
            mid_h.setText(i18n.tr("pen.curve.neutral"))
            right_h.setText(i18n.tr("pen.curve.firm"))
        self._smoothing_label.setText(i18n.tr("pen.stabilization"))

        for key, value in SMOOTHING_PRESETS:
            btn = self.smoothing_preset_btns.get(key)
            if btn is None:
                continue
            translated = i18n.tr(_SMOOTHING_PRESET_I18N[key])
            btn.setText(translated)
            btn.setToolTip(
                i18n.tr(
                    "pen.stabilization.preset_tooltip",
                    label=translated.lower(),
                    value=value,
                )
            )

        self._scribble_erase_title_label.setText(i18n.tr("chalk.scribble_erase.title"))
        self._scribble_erase_hint_label.setText(i18n.tr("chalk.scribble_erase.hint"))
        self.scribble_erase_toggle.setToolTip(i18n.tr("chalk.scribble_erase.tooltip"))
        self._chalk_sound_title_label.setText(i18n.tr("pen.chalk_sound.title"))
        self._chalk_sound_hint_label.setText(i18n.tr("pen.chalk_sound.hint"))
        self.chalk_sound_toggle.setToolTip(i18n.tr("pen.chalk_sound.tooltip"))
        self._chalk_sound_volume_label.setText(i18n.tr("pen.chalk_sound.volume"))
        self.test_sound_btn.setText(i18n.tr("chalk.sound.test"))
        self.test_sound_btn.setToolTip(i18n.tr("chalk.sound.test_tooltip"))

    def _add_toggle_row(
        self,
        parent_layout: QVBoxLayout,
        title_text: str,
        hint_text: str,
        tooltip: str,
    ) -> tuple[ToggleSwitch, QLabel, QLabel]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(8)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        lbl = QLabel(title_text, self)
        lbl.setObjectName("PenPopoverLabel")
        hint = QLabel(hint_text, self)
        hint.setObjectName("PenPopoverHint")
        text_col.addWidget(lbl)
        text_col.addWidget(hint)

        toggle = ToggleSwitch(self)
        toggle.setToolTip(tooltip)

        row.addLayout(text_col, 1)
        row.addWidget(toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        parent_layout.addLayout(row)
        return toggle, lbl, hint

    def _add_slider_section(
        self,
        parent_layout: QVBoxLayout,
        label_text: str,
        minimum: int,
        maximum: int,
        hints: tuple[str, str, str] | None = None,
    ) -> tuple[QSlider, QLabel, QLabel, tuple[QLabel, QLabel, QLabel] | None]:
        block = QVBoxLayout()
        block.setContentsMargins(0, 2, 0, 0)
        block.setSpacing(2)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        lbl = QLabel(label_text, self)
        lbl.setObjectName("PenPopoverLabel")
        val = QLabel("", self)
        val.setObjectName("PenPopoverValue")
        val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        row.addWidget(lbl)
        row.addStretch(1)
        row.addWidget(val)
        block.addLayout(row)

        slider = QSlider(Qt.Orientation.Horizontal, self)
        slider.setObjectName("PenSlider")
        slider.setRange(minimum, maximum)
        slider.setCursor(Qt.CursorShape.PointingHandCursor)
        slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        block.addWidget(slider)

        hint_labels: tuple[QLabel, QLabel, QLabel] | None = None
        if hints is not None:
            hint_row = QHBoxLayout()
            hint_row.setContentsMargins(0, 0, 0, 0)
            hint_row.setSpacing(4)
            left_h = QLabel(hints[0], self)
            mid_h = QLabel(hints[1], self)
            right_h = QLabel(hints[2], self)
            for h_lbl in (left_h, mid_h, right_h):
                h_lbl.setObjectName("PenPopoverHint")
            mid_h.setAlignment(Qt.AlignmentFlag.AlignCenter)
            right_h.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            hint_row.addWidget(left_h, 1)
            hint_row.addWidget(mid_h, 1)
            hint_row.addWidget(right_h, 1)
            block.addLayout(hint_row)
            hint_labels = (left_h, mid_h, right_h)

        parent_layout.addLayout(block)
        return slider, val, lbl, hint_labels

    def chalk_settings(self) -> PenSettings:
        return self._settings

    def set_chalk_settings(self, settings: PenSettings, emit: bool = False) -> None:
        clamped = _as_chalk_settings(settings)
        self._settings = clamped
        self._syncing = True
        try:
            self.width_slider.setValue(round(clamped.espessura * _WIDTH_SCALE))
            self.sensitivity_slider.setValue(clamped.sensibilidade_pressao)
            self.curve_slider.setValue(clamped.curva_gamma)
            self.smoothing_slider.setValue(clamped.suavizacao)
            self.scribble_erase_toggle.setChecked(clamped.riscar_apagar)
            self._update_value_labels()
        finally:
            self._syncing = False
        self.preview.set_pen_settings(clamped)
        if emit:
            self.settingsChanged.emit(clamped)

    def set_chalk_sound_enabled(self, enabled: bool, emit: bool = False) -> None:
        val = bool(enabled)
        self._chalk_sound_enabled = val
        self._syncing = True
        try:
            self.chalk_sound_toggle.setChecked(val)
            self.chalk_sound_volume_slider.setEnabled(val)
        finally:
            self._syncing = False
        if emit:
            self.chalkSoundToggled.emit(val)

    def set_chalk_sound_volume(self, volume: int, emit: bool = False) -> None:
        val = normalize_chalk_sound_volume(volume)
        self._chalk_sound_volume = val
        self._syncing = True
        try:
            self.chalk_sound_volume_slider.setValue(val)
            self.chalk_sound_volume_value_label.setText(f"{val}%")
        finally:
            self._syncing = False
        if emit:
            self.chalkSoundVolumeChanged.emit(val)

    def set_color(self, color_token: str) -> None:
        self.preview.set_color(color_token)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.reset_btn.setIcon(icons.icon("rotate_ccw", p.muted, size=12))
        self.test_sound_btn.setIcon(icons.icon("play", p.muted, size=11))
        self.preview.apply_theme(p)
        self.scribble_erase_toggle.apply_theme(p)
        self.chalk_sound_toggle.apply_theme(p)
        self.update()

    def reset_defaults(self) -> None:
        self.set_chalk_settings(default_chalk_settings(), emit=True)

    def _update_value_labels(self) -> None:
        s = self._settings
        self.width_value_label.setText(f"{s.espessura:.1f} px")
        self.sensitivity_value_label.setText(f"{s.sensibilidade_pressao}%")
        if s.curva_gamma > 0:
            self.curve_value_label.setText(f"+{s.curva_gamma}")
        else:
            self.curve_value_label.setText(str(s.curva_gamma))
        self.smoothing_value_label.setText(f"{s.suavizacao}%")
        for label, value in SMOOTHING_PRESETS:
            btn = self.smoothing_preset_btns.get(label)
            if btn is not None:
                btn.setChecked(s.suavizacao == value)

    def _on_chalk_sound_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._chalk_sound_enabled = bool(checked)
        self.chalk_sound_volume_slider.setEnabled(self._chalk_sound_enabled)
        self.chalkSoundToggled.emit(self._chalk_sound_enabled)

    def _on_chalk_sound_volume_changed(self, value: int) -> None:
        if self._syncing:
            return
        self._chalk_sound_volume = normalize_chalk_sound_volume(value)
        self.chalk_sound_volume_value_label.setText(f"{self._chalk_sound_volume}%")
        self.chalkSoundVolumeChanged.emit(self._chalk_sound_volume)

    def _on_controls_changed(self, _value: int | bool = 0) -> None:
        if self._syncing:
            return
        updated = PenSettings(
            espessura=self.width_slider.value() / _WIDTH_SCALE,
            sensibilidade_pressao=self.sensitivity_slider.value(),
            curva_gamma=self.curve_slider.value(),
            suavizacao=self.smoothing_slider.value(),
            ajuste_formas=self._settings.ajuste_formas,
            riscar_apagar=self.scribble_erase_toggle.isChecked(),
            botao_borracha=self._settings.botao_borracha,
            brush=BRUSH_CHALK,
        ).clamped()
        self._settings = updated
        self._update_value_labels()
        self.preview.set_pen_settings(updated)
        self.settingsChanged.emit(updated)
