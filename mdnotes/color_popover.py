"""Painel flutuante embutido de seleção de cor personalizada (Gradiente HSV em cache + Matiz + HEX + Swatches)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTabletEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, icons
from .drawing_model import normalize_hex_color
from .theme import LIGHT, Palette
from .theme import palette as get_palette

# Swatches sóbrios de alto contraste para leitura e anotações (sem tons vermelhos berrantes).
PRESET_SWATCHES: tuple[tuple[str, str], ...] = (
    ("Grafite", "#2a2925"),
    ("Ardósia", "#5b6770"),
    ("Azul cobalto", "#2e5fa1"),
    ("Ciano", "#0e7c86"),
    ("Verde esmeralda", "#2d7d63"),
    ("Âmbar", "#b87324"),
    ("Roxo", "#6f52a3"),
)

_POPOVER_WIDTH = 250
_SV_HEIGHT = 132
_HUE_HEIGHT = 22
_HUE_TRACK_HEIGHT = 10.0
_HUE_HANDLE_RADIUS = 7.0
_DEFAULT_HUE = 210.0


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _clamp_hue(deg: float) -> float:
    d = float(deg)
    if d < 0.0:
        return 0.0
    if d > 360.0:
        return 360.0
    return d


def _hsv_to_qcolor(hue_deg: float, sat: float, val: float) -> QColor:
    h_norm = (_clamp_hue(hue_deg) % 360.0) / 360.0
    return QColor.fromHsvF(h_norm, _clamp01(sat), _clamp01(val), 1.0)


class SatValPicker(QWidget):
    """Área 2D de Saturação (eixo X) e Valor/Brilho (eixo Y) com gradiente em cache QPixmap."""

    satValChanged = Signal(float, float)
    interactionFinished = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ColorSatValPicker")
        self.setFixedHeight(_SV_HEIGHT)
        self.setMinimumWidth(180)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, False)

        self._hue: float = _DEFAULT_HUE
        self._sat: float = 0.6
        self._val: float = 0.65
        self._dragging = False
        self._palette = get_palette(LIGHT)
        self._gradient_cache: QPixmap | None = None
        self._cache_key: tuple[int, int, float, float] | None = None
        self._cache_builds: int = 0

    def hue(self) -> float:
        return self._hue

    def saturation(self) -> float:
        return self._sat

    def value(self) -> float:
        return self._val

    def set_hue(self, hue_deg: float) -> None:
        clamped = _clamp_hue(hue_deg)
        if abs(clamped - self._hue) > 1e-6:
            self._hue = clamped
            self._invalidate_cache()
            self.update()

    def set_sat_val(self, sat: float, val: float) -> None:
        ns = _clamp01(sat)
        nv = _clamp01(val)
        if abs(ns - self._sat) > 1e-6 or abs(nv - self._val) > 1e-6:
            self._sat = ns
            self._val = nv
            self.update()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def _invalidate_cache(self) -> None:
        self._gradient_cache = None
        self._cache_key = None

    def _canvas_rect(self) -> QRectF:
        return QRectF(1.0, 1.0, max(1.0, self.width() - 2.0), max(1.0, self.height() - 2.0))

    def _ensure_gradient_cache(self) -> QPixmap:
        w = max(1, self.width())
        h = max(1, self.height())
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (w, h, round(dpr, 2), round(self._hue, 3))
        if self._gradient_cache is not None and self._cache_key == key:
            return self._gradient_cache

        pm = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        rect = self._canvas_rect()
        clip = QPainterPath()
        clip.addRoundedRect(rect, 8.0, 8.0)

        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setClipPath(clip)

        # Camada 1: gradiente horizontal branco -> matiz puro (Saturação 0 -> 1)
        pure_hue = _hsv_to_qcolor(self._hue, 1.0, 1.0)
        sat_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.top())
        sat_grad.setColorAt(0.0, QColor(255, 255, 255))
        sat_grad.setColorAt(1.0, pure_hue)
        p.fillRect(rect, sat_grad)

        # Camada 2: gradiente vertical transparente -> preto (Brilho/Valor 1 -> 0)
        val_grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        val_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        val_grad.setColorAt(1.0, QColor(0, 0, 0, 255))
        p.fillRect(rect, val_grad)
        p.end()

        self._gradient_cache = pm
        self._cache_key = key
        self._cache_builds += 1
        return pm

    def resizeEvent(self, event) -> None:
        self._invalidate_cache()
        super().resizeEvent(event)

    def _update_from_pos(self, pos: QPointF) -> None:
        rect = self._canvas_rect()
        sat = _clamp01((pos.x() - rect.left()) / max(1.0, rect.width()))
        val = _clamp01(1.0 - (pos.y() - rect.top()) / max(1.0, rect.height()))
        if abs(sat - self._sat) > 1e-6 or abs(val - self._val) > 1e-6:
            self._sat = sat
            self._val = val
            self.update()
            self.satValChanged.emit(self._sat, self._val)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_from_pos(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging or (event.buttons() & Qt.MouseButton.LeftButton):
            self._update_from_pos(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._update_from_pos(event.position())
            self.interactionFinished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def tabletEvent(self, event: QTabletEvent) -> None:
        etype = event.type()
        if etype == QEvent.Type.TabletPress:
            self._dragging = True
            self._update_from_pos(event.position())
            event.accept()
            return
        if etype == QEvent.Type.TabletMove and self._dragging:
            self._update_from_pos(event.position())
            event.accept()
            return
        if etype == QEvent.Type.TabletRelease and self._dragging:
            self._dragging = False
            self._update_from_pos(event.position())
            self.interactionFinished.emit()
            event.accept()
            return
        super().tabletEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self._canvas_rect()
        radius = 8.0

        # Blit direto do QPixmap em cache (zero recálculo de gradiente ao arrastar S/V)
        painter.drawPixmap(0, 0, self._ensure_gradient_cache())

        # Cursor circular duplo recortado dentro do retângulo arredondado
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.save()
        painter.setClipPath(clip)

        cx = rect.left() + self._sat * rect.width()
        cy = rect.top() + (1.0 - self._val) * rect.height()
        selected = _hsv_to_qcolor(self._hue, self._sat, self._val)

        painter.setPen(QPen(QColor(0, 0, 0, 130), 2.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), 6.5, 6.5)

        painter.setPen(QPen(QColor(255, 255, 255), 2.0))
        painter.setBrush(selected)
        painter.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
        painter.restore()

        # Borda sutil sobreposta respeitando o tema
        painter.setPen(QPen(QColor(self._palette.border), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(-0.5, -0.5, 0.5, 0.5), radius, radius)


class HueSlider(QWidget):
    """Barra horizontal contínua de matiz (0° a 360°) com trilha em cache QPixmap e suporte a caneta."""

    hueChanged = Signal(float)
    interactionFinished = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ColorHueSlider")
        self.setFixedHeight(_HUE_HEIGHT)
        self.setMinimumWidth(180)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, False)

        self._hue: float = _DEFAULT_HUE
        self._dragging = False
        self._palette = get_palette(LIGHT)
        self._track_cache: QPixmap | None = None
        self._track_cache_key: tuple[int, int, float, str] | None = None

    def hue(self) -> float:
        return self._hue

    def set_hue(self, hue_deg: float) -> None:
        clamped = _clamp_hue(hue_deg)
        if abs(clamped - self._hue) > 1e-6:
            self._hue = clamped
            self.update()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self._track_cache = None
        self._track_cache_key = None
        self.update()

    def _track_rect(self) -> QRectF:
        pad = _HUE_HANDLE_RADIUS + 1.0
        cy = self.height() / 2.0
        return QRectF(pad, cy - _HUE_TRACK_HEIGHT / 2.0, max(1.0, self.width() - 2.0 * pad), _HUE_TRACK_HEIGHT)

    def _ensure_track_cache(self) -> QPixmap:
        w = max(1, self.width())
        h = max(1, self.height())
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (w, h, round(dpr, 2), self._palette.border)
        if self._track_cache is not None and self._track_cache_key == key:
            return self._track_cache

        pm = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        track = self._track_rect()
        radius = track.height() / 2.0

        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QLinearGradient(track.left(), track.top(), track.right(), track.top())
        for idx, hue_stop in enumerate((0.0, 60.0, 120.0, 180.0, 240.0, 300.0, 360.0)):
            grad.setColorAt(idx / 6.0, _hsv_to_qcolor(hue_stop, 1.0, 1.0))

        p.setPen(QPen(QColor(self._palette.border), 0.9))
        p.setBrush(grad)
        p.drawRoundedRect(track, radius, radius)
        p.end()

        self._track_cache = pm
        self._track_cache_key = key
        return pm

    def resizeEvent(self, event) -> None:
        self._track_cache = None
        self._track_cache_key = None
        super().resizeEvent(event)

    def _update_from_x(self, x: float) -> None:
        track = self._track_rect()
        ratio = _clamp01((x - track.left()) / max(1.0, track.width()))
        hue_deg = ratio * 360.0
        if abs(hue_deg - self._hue) > 1e-6:
            self._hue = hue_deg
            self.update()
            self.hueChanged.emit(self._hue)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_from_x(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging or (event.buttons() & Qt.MouseButton.LeftButton):
            self._update_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._update_from_x(event.position().x())
            self.interactionFinished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def tabletEvent(self, event: QTabletEvent) -> None:
        etype = event.type()
        if etype == QEvent.Type.TabletPress:
            self._dragging = True
            self._update_from_x(event.position().x())
            event.accept()
            return
        if etype == QEvent.Type.TabletMove and self._dragging:
            self._update_from_x(event.position().x())
            event.accept()
            return
        if etype == QEvent.Type.TabletRelease and self._dragging:
            self._dragging = False
            self._update_from_x(event.position().x())
            self.interactionFinished.emit()
            event.accept()
            return
        super().tabletEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        painter.drawPixmap(0, 0, self._ensure_track_cache())

        track = self._track_rect()
        hx = track.left() + (_clamp_hue(self._hue) / 360.0) * track.width()
        hy = track.center().y()
        pure = _hsv_to_qcolor(self._hue, 1.0, 1.0)

        painter.setPen(QPen(QColor(0, 0, 0, 95), 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(hx, hy), _HUE_HANDLE_RADIUS, _HUE_HANDLE_RADIUS)

        painter.setPen(QPen(QColor(255, 255, 255), 2.0))
        painter.setBrush(pure)
        painter.drawEllipse(QPointF(hx, hy), _HUE_HANDLE_RADIUS - 1.0, _HUE_HANDLE_RADIUS - 1.0)


class ColorPreviewSwatch(QWidget):
    """Amostra arredondada da cor atual ao lado do campo HEX."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ColorPreviewSwatch")
        self.setFixedSize(28, 28)
        self._color = QColor("#2a2925")
        self._palette = get_palette(LIGHT)

    def color(self) -> QColor:
        return QColor(self._color)

    def set_color(self, color: QColor | str) -> None:
        c = QColor(color)
        if c.isValid() and c != self._color:
            self._color = c
            self.update()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setPen(QPen(QColor(self._palette.border), 1.0))
        painter.setBrush(self._color)
        painter.drawRoundedRect(rect, 7.0, 7.0)


class PresetSwatchButton(QToolButton):
    """Bolinha de swatch rápido com anel de foco/seleção discreto."""

    def __init__(self, label: str, color_hex: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ColorPresetBtn")
        self.color_hex = normalize_hex_color(color_hex) or "#2a2925"
        self.setToolTip(f"{label} ({self.color_hex.upper()})")
        self.setFixedSize(24, 24)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._palette = get_palette(LIGHT)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0

        if self.isChecked():
            painter.setPen(QPen(QColor(self._palette.text_strong), 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 9.6, 9.6)
        elif self.underMouse():
            painter.setPen(QPen(QColor(self._palette.accent), 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 9.4, 9.4)

        painter.setPen(QPen(QColor(self._palette.border), 0.9))
        painter.setBrush(QColor(self.color_hex))
        painter.drawEllipse(QPointF(cx, cy), 7.2, 7.2)


class ColorPickerPopover(QFrame):
    """Painel overlay filho (sem Qt.Popup) com gradiente HSV em cache, matiz, HEX e presets sóbrios."""

    colorChanged = Signal(str)     # '#rrggbb' em tempo real (memória)
    colorCommitted = Signal(str)   # '#rrggbb' ao soltar mouse/caneta, finalizar HEX ou escolher preset
    resetRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ColorPopover")
        self.setFixedWidth(_POPOVER_WIDTH)

        self._palette = get_palette(LIGHT)
        self._hue: float = _DEFAULT_HUE
        self._sat: float = 0.60
        self._val: float = 0.62
        self._syncing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(9)

        # Cabeçalho compacto
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)

        self.title_label = QLabel(i18n.tr("color_popover.title"), self)
        self.title_label.setObjectName("ColorPopoverTitle")

        self.reset_btn = QToolButton(self)
        self.reset_btn.setObjectName("PenPopoverResetBtn")
        self.reset_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reset_btn.setIconSize(QSize(12, 12))
        self.reset_btn.setText(i18n.tr("color_popover.reset"))
        self.reset_btn.setToolTip(i18n.tr("color_popover.reset_slot_tooltip"))
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset_btn.clicked.connect(self.resetRequested.emit)

        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.reset_btn)
        layout.addLayout(header)

        # Área 2D Saturação x Valor
        self.sat_val_picker = SatValPicker(self)
        self.sat_val_picker.satValChanged.connect(self._on_sat_val_changed)
        self.sat_val_picker.interactionFinished.connect(self._on_interaction_finished)
        layout.addWidget(self.sat_val_picker)

        # Barra de matiz (0° a 360°)
        self.hue_slider = HueSlider(self)
        self.hue_slider.hueChanged.connect(self._on_hue_changed)
        self.hue_slider.interactionFinished.connect(self._on_interaction_finished)
        layout.addWidget(self.hue_slider)

        # Preview + Campo HEX monoespaçado
        hex_row = QHBoxLayout()
        hex_row.setContentsMargins(0, 0, 0, 0)
        hex_row.setSpacing(8)

        self.preview_swatch = ColorPreviewSwatch(self)
        hex_row.addWidget(self.preview_swatch)

        self.hex_input = QLineEdit(self)
        self.hex_input.setObjectName("ColorHexInput")
        self.hex_input.setPlaceholderText("#3F6F9F")
        self.hex_input.setMaxLength(10)
        self.hex_input.setToolTip(i18n.tr("color_popover.hex_tooltip"))
        self.hex_input.textEdited.connect(self._on_hex_edited)
        self.hex_input.editingFinished.connect(self._on_hex_finished)
        hex_row.addWidget(self.hex_input, 1)
        layout.addLayout(hex_row)

        # Divisor + fileira discreta de swatches rápidos
        divider = QFrame(self)
        divider.setObjectName("PenPopoverDivider")
        layout.addWidget(divider)

        presets_row = QHBoxLayout()
        presets_row.setContentsMargins(0, 1, 0, 0)
        presets_row.setSpacing(0)
        self.preset_buttons: list[PresetSwatchButton] = []
        for idx, (label, color_hex) in enumerate(PRESET_SWATCHES):
            if idx > 0:
                presets_row.addStretch(1)
            btn = PresetSwatchButton(label, color_hex, self)
            btn.clicked.connect(lambda _=False, hx=btn.color_hex: self._on_preset_clicked(hx))
            self.preset_buttons.append(btn)
            presets_row.addWidget(btn)
        layout.addLayout(presets_row)

        self.set_color("#3f6f9f", emit=False)
        self.apply_theme(self._palette)

    # ------------------------------------------------------------------ #
    # API de cor                                                         #
    # ------------------------------------------------------------------ #

    def current_color(self) -> str:
        """Retorna a cor atual em formato '#rrggbb' minúsculo."""
        return _hsv_to_qcolor(self._hue, self._sat, self._val).name().lower()

    def set_slot_title(self, title: str) -> None:
        self.title_label.setText(title)

    def set_color(self, color_hex: str, *, emit: bool = False, commit: bool = False) -> None:
        """Atualiza controles HSV, HEX, preview e seleção de presets para `color_hex`."""
        normalized = normalize_hex_color(color_hex, allow_short=True)
        if normalized is None:
            return
        qc = QColor(normalized)
        if not qc.isValid():
            return
        h_f, s_f, v_f, _ = qc.getHsvF()
        # Preserva o matiz atual quando a cor é acromática (cinza/preto/branco)
        if h_f >= 0.0:
            self._hue = h_f * 360.0
        self._sat = _clamp01(s_f)
        self._val = _clamp01(v_f)
        self._sync_controls(update_hex_input=True)
        if emit:
            cur = self.current_color()
            self.colorChanged.emit(cur)
            if commit:
                self.colorCommitted.emit(cur)

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self.reset_btn.setIcon(icons.icon("rotate_ccw", p.muted, size=12))
        self.sat_val_picker.apply_theme(p)
        self.hue_slider.apply_theme(p)
        self.preview_swatch.apply_theme(p)
        for btn in self.preset_buttons:
            btn.apply_theme(p)
        self.update()

    # ------------------------------------------------------------------ #
    # Sincronização interna                                              #
    # ------------------------------------------------------------------ #

    def _sync_controls(self, *, update_hex_input: bool) -> None:
        self._syncing = True
        try:
            self.sat_val_picker.set_hue(self._hue)
            self.sat_val_picker.set_sat_val(self._sat, self._val)
            self.hue_slider.set_hue(self._hue)
            hex_lower = self.current_color()
            self.preview_swatch.set_color(hex_lower)
            if update_hex_input:
                self.hex_input.setText(hex_lower.upper())
            for btn in self.preset_buttons:
                btn.setChecked(btn.color_hex == hex_lower)
        finally:
            self._syncing = False

    def _on_sat_val_changed(self, sat: float, val: float) -> None:
        if self._syncing:
            return
        self._sat = _clamp01(sat)
        self._val = _clamp01(val)
        self._sync_controls(update_hex_input=True)
        self.colorChanged.emit(self.current_color())

    def _on_hue_changed(self, hue_deg: float) -> None:
        if self._syncing:
            return
        self._hue = _clamp_hue(hue_deg)
        self._sync_controls(update_hex_input=True)
        self.colorChanged.emit(self.current_color())

    def _on_interaction_finished(self) -> None:
        if self._syncing:
            return
        self.colorCommitted.emit(self.current_color())

    def _on_hex_edited(self, text: str) -> None:
        if self._syncing:
            return
        parsed = normalize_hex_color(text, allow_short=False)
        if parsed is None:
            return
        qc = QColor(parsed)
        if not qc.isValid():
            return
        h_f, s_f, v_f, _ = qc.getHsvF()
        if h_f >= 0.0:
            self._hue = h_f * 360.0
        self._sat = _clamp01(s_f)
        self._val = _clamp01(v_f)
        # Não sobrescreve o texto enquanto o usuário ainda digita para preservar a posição do cursor
        self._sync_controls(update_hex_input=False)
        self.colorChanged.emit(self.current_color())

    def _on_hex_finished(self) -> None:
        if self._syncing:
            return
        parsed = normalize_hex_color(self.hex_input.text(), allow_short=True)
        if parsed is not None:
            self.set_color(parsed, emit=True, commit=True)
        else:
            self._sync_controls(update_hex_input=True)

    def _on_preset_clicked(self, color_hex: str) -> None:
        self.set_color(color_hex, emit=True, commit=True)

    def retranslate_ui(self) -> None:
        self.title_label.setText(i18n.tr("color_popover.title"))
        self.reset_btn.setText(i18n.tr("color_popover.reset"))
        self.reset_btn.setToolTip(i18n.tr("color_popover.reset_slot_tooltip"))
        self.hex_input.setToolTip(i18n.tr("color_popover.hex_tooltip"))
