"""Popover flutuante de configurações da caneta (estilo GoodNotes) com preview de traço ao vivo."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .drawing.chalk import chalk_density_level, chalk_segment_width, make_chalk_pen
from .drawing.chalk_sound import (
    DEFAULT_CHALK_SOUND_ENABLED,
    DEFAULT_CHALK_SOUND_VOLUME,
    normalize_chalk_sound_volume,
)
from .drawing_model import (
    BRUSH_CHALK,
    BRUSH_PEN,
    DEFAULT_COLOR,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    PEN_WIDTH_MAX,
    PEN_WIDTH_MIN,
    OneEuroStrokeFilter,
    PenSettings,
    apply_pressure_curve,
    normalize_brush_style,
    resolve_color,
    segment_width_for_pressure,
    smooth_stroke_points,
)
from .theme import DARK, LIGHT, Palette
from .theme import palette as get_palette

_WIDTH_SCALE = 10  # slider inteiro [6..120] <-> [0.6..12.0] px
_PREVIEW_SAMPLES = 44
SMOOTHING_PRESETS: tuple[tuple[str, int], ...] = (
    ("Baixa", 20),
    ("Média", 45),
    ("Alta", 75),
)
_SMOOTHING_PRESET_I18N: dict[str, str] = {
    "Baixa": "pen.stabilization.low",
    "Média": "pen.stabilization.medium",
    "Alta": "pen.stabilization.high",
}


class StrokePreviewWidget(QWidget):
    """Área de preview ao vivo: curva senoidal sensível a espessura, pressão, curva gamma e estabilização."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PenStrokePreview")
        self.setFixedHeight(66)
        self._settings = PenSettings()
        self._color_token = DEFAULT_COLOR
        self._palette = get_palette(LIGHT)

    def set_pen_settings(self, settings: PenSettings) -> None:
        clamped = settings.clamped()
        if clamped != self._settings:
            self._settings = clamped
            self.update()

    def set_color(self, color_token: str) -> None:
        if color_token != self._color_token:
            self._color_token = color_token
            self.update()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def preview_points(self, rect: QRectF | None = None) -> list[tuple[float, float, float]]:
        """Gera a curva senoidal de preview passando pelo mesmo pipeline (pressão + 1€ Filter + Catmull-Rom) do canvas."""
        box = rect if rect is not None else QRectF(self.rect())
        pad_x = 18.0
        pad_y = 14.0
        w = max(20.0, box.width() - 2.0 * pad_x)
        h = max(16.0, box.height() - 2.0 * pad_y)
        cy = box.top() + box.height() / 2.0
        amp = h * 0.42

        s = self._settings
        raw_pts: list[tuple[float, float, float]] = []
        one_euro = OneEuroStrokeFilter.from_smoothing(s.suavizacao)

        for i in range(_PREVIEW_SAMPLES):
            t = i / (_PREVIEW_SAMPLES - 1)
            base_x = box.left() + pad_x + t * w
            # Onda senoidal com micro-tremor determinístico nas amostras brutas para evidenciar a estabilização
            envelope = math.sin(math.pi * t)
            jitter = envelope * (2.4 * math.sin(i * 2.35) + 1.2 * math.cos(i * 4.1))
            base_y = cy - amp * math.sin(2.0 * math.pi * t) + jitter

            # Perfil de pressão realista: leve nas pontas, forte nos picos e intermediário no centro
            raw_p = 0.14 + 0.84 * (envelope ** 0.7) * (0.58 + 0.42 * abs(math.sin(2.0 * math.pi * t)))
            eff_p = apply_pressure_curve(raw_p, s.sensibilidade_pressao, s.curva_gamma)

            fx, fy, fp = one_euro.filter(base_x, base_y, eff_p, timestamp=i * 0.01)
            raw_pts.append((fx, fy, fp))

        if s.suavizacao > 0:
            return smooth_stroke_points(raw_pts, s.suavizacao, min_distance=0.4)
        return raw_pts

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        dark = self._palette.name == DARK
        paper = QColor(PAPER_DARK_DEFAULT if dark else PAPER_LIGHT_DEFAULT)
        border = QColor(self._palette.border)
        dot_color = QColor("#313744" if dark else "#dfded9")

        bg_rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(paper)
        painter.drawRoundedRect(bg_rect, 8.0, 8.0)

        # Pontilhado sutil remetendo ao papel do canvas
        painter.setPen(QPen(dot_color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        step = 16
        x = step
        while x < self.width() - 6:
            y = step
            while y < self.height() - 6:
                painter.drawPoint(QPointF(float(x), float(y)))
                y += step
            x += step

        pts = self.preview_points(bg_rect)
        if len(pts) < 2:
            return

        ink = QColor(resolve_color(self._color_token, dark))
        width = self._settings.espessura
        if self._settings.brush == BRUSH_CHALK:
            for (x0, y0, p0), (x1, y1, p1) in zip(pts, pts[1:]):
                p_avg = 0.5 * (p0 + p1)
                chalk_pen = make_chalk_pen(
                    ink,
                    chalk_segment_width(width, p_avg),
                    chalk_density_level(p_avg),
                )
                painter.setPen(chalk_pen)
                painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
            return

        pen = QPen(ink)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        for (x0, y0, p0), (x1, y1, p1) in zip(pts, pts[1:]):
            pen.setWidthF(segment_width_for_pressure(width, 0.5 * (p0 + p1), highlighter=False))
            painter.setPen(pen)
            painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))


class ToggleSwitch(QCheckBox):
    """Interruptor deslizante minimalista (estilo GoodNotes) adaptado aos temas claro e escuro."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PenPopoverToggle")
        self.setFixedSize(34, 18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._palette = get_palette(LIGHT)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = self._palette
        checked = self.isChecked()

        track = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = track.height() / 2.0
        if checked:
            painter.setPen(QPen(QColor(p.accent), 1.0))
            painter.setBrush(QColor(p.accent))
        else:
            painter.setPen(QPen(QColor(p.border), 1.0))
            painter.setBrush(QColor(p.hover))
        painter.drawRoundedRect(track, radius, radius)

        knob_d = self.height() - 4.0
        knob_x = (self.width() - knob_d - 2.0) if checked else 2.0
        knob_rect = QRectF(knob_x, 2.0, knob_d, knob_d)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.input_bg if checked else p.text_strong))
        painter.drawEllipse(knob_rect)


class PenSettingsPopover(QFrame):
    """Menu flutuante de configurações da caneta ancorado abaixo do ícone da ferramenta."""

    settingsChanged = Signal(object)  # PenSettings
    chalkSoundToggled = Signal(bool)
    chalkSoundVolumeChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PenPopover")
        self.setFixedWidth(274)
        self._palette = get_palette(LIGHT)
        self._settings = PenSettings()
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

        # Seletor de estilo do traço (Caneta / Giz)
        brush_row = QHBoxLayout()
        brush_row.setContentsMargins(0, 0, 0, 0)
        brush_row.setSpacing(4)
        self.brush_style_btns: dict[str, QToolButton] = {}
        for style_key in (BRUSH_PEN, BRUSH_CHALK):
            btn = QToolButton(self)
            btn.setObjectName("PenPresetBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _=False, k=style_key: self._on_brush_style_selected(k))
            self.brush_style_btns[style_key] = btn
            brush_row.addWidget(btn, 1)
        self.brush_pen_btn = self.brush_style_btns[BRUSH_PEN]
        self.brush_chalk_btn = self.brush_style_btns[BRUSH_CHALK]
        layout.addLayout(brush_row)

        # Área de preview de traço ao vivo
        self.preview = StrokePreviewWidget(self)
        layout.addWidget(self.preview)

        # Sliders de configuração
        self.width_slider, self.width_value_label, self._width_label, _ = self._add_slider_section(
            layout,
            "",
            round(PEN_WIDTH_MIN * _WIDTH_SCALE),
            round(PEN_WIDTH_MAX * _WIDTH_SCALE),
        )
        self.sensitivity_slider, self.sensitivity_value_label, self._sensitivity_label, _ = (
            self._add_slider_section(
                layout,
                "",
                0,
                100,
            )
        )
        (
            self.curve_slider,
            self.curve_value_label,
            self._curve_label,
            self._curve_hint_labels,
        ) = self._add_slider_section(
            layout,
            "",
            -50,
            50,
            hints=("", "", ""),
        )
        self.smoothing_slider, self.smoothing_value_label, self._smoothing_label, _ = (
            self._add_slider_section(
                layout,
                "",
                0,
                100,
            )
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

        # Divisor + toggles de gestos inteligentes da caneta
        divider = QFrame(self)
        divider.setObjectName("PenPopoverDivider")
        layout.addWidget(divider)

        (
            self.shape_snap_toggle,
            self._shape_snap_title_label,
            self._shape_snap_hint_label,
        ) = self._add_toggle_row(layout, "", "", "")
        (
            self.scribble_erase_toggle,
            self._scribble_erase_title_label,
            self._scribble_erase_hint_label,
        ) = self._add_toggle_row(layout, "", "", "")
        (
            self.side_button_eraser_toggle,
            self._side_button_title_label,
            self._side_button_hint_label,
        ) = self._add_toggle_row(layout, "", "", "")

        # Divisor + controles de áudio dinâmico do giz
        chalk_divider = QFrame(self)
        chalk_divider.setObjectName("PenPopoverDivider")
        layout.addWidget(chalk_divider)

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

        self.width_slider.valueChanged.connect(self._on_controls_changed)
        self.sensitivity_slider.valueChanged.connect(self._on_controls_changed)
        self.curve_slider.valueChanged.connect(self._on_controls_changed)
        self.smoothing_slider.valueChanged.connect(self._on_controls_changed)
        self.shape_snap_toggle.toggled.connect(self._on_controls_changed)
        self.scribble_erase_toggle.toggled.connect(self._on_controls_changed)
        self.side_button_eraser_toggle.toggled.connect(self._on_controls_changed)
        self.chalk_sound_toggle.toggled.connect(self._on_chalk_sound_toggled)
        self.chalk_sound_volume_slider.valueChanged.connect(self._on_chalk_sound_volume_changed)

        self.retranslate_ui()
        self.set_pen_settings(self._settings, emit=False)
        self.set_chalk_sound_enabled(self._chalk_sound_enabled, emit=False)
        self.set_chalk_sound_volume(self._chalk_sound_volume, emit=False)
        self.apply_theme(self._palette)

    def retranslate_ui(self) -> None:
        self._title_label.setText(i18n.tr("pen.title"))
        self.reset_btn.setText(i18n.tr("pen.reset"))
        self.reset_btn.setToolTip(i18n.tr("pen.reset_tooltip"))

        self.brush_pen_btn.setText(i18n.tr("pen.brush.pen"))
        self.brush_pen_btn.setToolTip(i18n.tr("pen.brush.pen_tooltip"))
        self.brush_chalk_btn.setText(i18n.tr("pen.brush.chalk"))
        self.brush_chalk_btn.setToolTip(i18n.tr("pen.brush.chalk_tooltip"))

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

        self._shape_snap_title_label.setText(i18n.tr("pen.shape_snap.title"))
        self._shape_snap_hint_label.setText(i18n.tr("pen.shape_snap.hint"))
        self.shape_snap_toggle.setToolTip(i18n.tr("pen.shape_snap.tooltip"))

        self._scribble_erase_title_label.setText(i18n.tr("pen.scribble_erase.title"))
        self._scribble_erase_hint_label.setText(i18n.tr("pen.scribble_erase.hint"))
        self.scribble_erase_toggle.setToolTip(i18n.tr("pen.scribble_erase.tooltip"))

        self._side_button_title_label.setText(i18n.tr("pen.side_button_eraser.title"))
        self._side_button_hint_label.setText(i18n.tr("pen.side_button_eraser.hint"))
        self.side_button_eraser_toggle.setToolTip(i18n.tr("pen.side_button_eraser.tooltip"))

        self._chalk_sound_title_label.setText(i18n.tr("pen.chalk_sound.title"))
        self._chalk_sound_hint_label.setText(i18n.tr("pen.chalk_sound.hint"))
        self.chalk_sound_toggle.setToolTip(i18n.tr("pen.chalk_sound.tooltip"))
        self._chalk_sound_volume_label.setText(i18n.tr("pen.chalk_sound.volume"))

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

    def pen_settings(self) -> PenSettings:
        return self._settings

    def set_pen_settings(self, settings: PenSettings, emit: bool = False) -> None:
        clamped = settings.clamped()
        self._settings = clamped
        self._syncing = True
        try:
            self.width_slider.setValue(round(clamped.espessura * _WIDTH_SCALE))
            self.sensitivity_slider.setValue(clamped.sensibilidade_pressao)
            self.curve_slider.setValue(clamped.curva_gamma)
            self.smoothing_slider.setValue(clamped.suavizacao)
            self.shape_snap_toggle.setChecked(clamped.ajuste_formas)
            self.scribble_erase_toggle.setChecked(clamped.riscar_apagar)
            self.side_button_eraser_toggle.setChecked(clamped.botao_borracha)
            for style_key, btn in self.brush_style_btns.items():
                btn.setChecked(style_key == clamped.brush)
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
        self.preview.apply_theme(p)
        self.shape_snap_toggle.apply_theme(p)
        self.scribble_erase_toggle.apply_theme(p)
        self.side_button_eraser_toggle.apply_theme(p)
        self.chalk_sound_toggle.apply_theme(p)
        self.update()

    def reset_defaults(self) -> None:
        self.set_pen_settings(PenSettings(), emit=True)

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
        for style_key, btn in self.brush_style_btns.items():
            btn.setChecked(style_key == s.brush)

    def _on_brush_style_selected(self, style_key: str) -> None:
        norm = normalize_brush_style(style_key)
        for key, btn in self.brush_style_btns.items():
            btn.setChecked(key == norm)
        if self._syncing:
            return
        updated = PenSettings(
            espessura=self._settings.espessura,
            sensibilidade_pressao=self._settings.sensibilidade_pressao,
            curva_gamma=self._settings.curva_gamma,
            suavizacao=self._settings.suavizacao,
            ajuste_formas=self._settings.ajuste_formas,
            riscar_apagar=self._settings.riscar_apagar,
            botao_borracha=self._settings.botao_borracha,
            brush=norm,
        ).clamped()
        self._settings = updated
        self._update_value_labels()
        self.preview.set_pen_settings(updated)
        self.settingsChanged.emit(updated)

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
            ajuste_formas=self.shape_snap_toggle.isChecked(),
            riscar_apagar=self.scribble_erase_toggle.isChecked(),
            botao_borracha=self.side_button_eraser_toggle.isChecked(),
            brush=self._settings.brush,
        ).clamped()
        self._settings = updated
        self._update_value_labels()
        self.preview.set_pen_settings(updated)
        self.settingsChanged.emit(updated)
