"""Canvas vetorial de desenho à mão livre: QGraphicsView com suporte a mesa digitalizadora.

O canvas cuida apenas da entrada (caneta/mouse), renderização, pan/zoom e fundo. Desfazer/refazer,
barra de ferramentas e persistência ficam em `drawing.view.DrawingView`.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QPointingDevice,
    QSurfaceFormat,
    QTabletEvent,
    QTransform,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QMenu,
    QStyleOptionGraphicsItem,
)

from .. import i18n, storage
from ..drawing_model import (
    BACKGROUNDS,
    BRUSH_CHALK,
    BRUSH_PEN,
    DEFAULT_BACKGROUND,
    DEFAULT_BLANK_PAGE_HEIGHT,
    DEFAULT_BRUSH_STYLE,
    DEFAULT_COLOR,
    DEFAULT_GRID_SPACING,
    MODE_INFINITE,
    MODE_PAGED,
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    PAGE_WIDTH,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    Drawing,
    DrawingImage,
    DrawingPage,
    OneEuroStrokeFilter,
    PenSettings,
    Stroke,
    StrokeWidthModulator,
    adaptive_pattern_color,
    apply_pressure_curve,
    is_dark_color,
    new_stroke_id,
    normalize_background_color,
    normalize_brush_style,
    normalize_grid_spacing,
    resolve_color,
    resolve_portable_path,
)
from ..pdf_engine import PdfDocumentCache
from ..shape_recognition import RecognizedShape, is_scribble_erase, recognize_shape
from ..theme import BLUE, DARK, Palette
from .chalk_popover import default_chalk_settings
from .chalk_sound import ChalkSoundEngine
from .items import (
    MIN_IMAGE_SIZE,
    MIN_SELECTION_SIZE,
    SELECTION_BOX_PAD,
    CanvasImageItem,
    LaserDotItem,
    LaserSegmentItem,
    LassoPathItem,
    PageItem,
    SpaceGuideItem,
    StrokeItem,
    StrokeSelectionBoxItem,
    TapeItem,
    _laser_color_for,
)
from .shapes import (
    ALL_SHAPE_KINDS,
    SHAPE_AUTO,
    SHAPE_MIN_DRAG_PX,
    generate_shape_points,
)
from .tape import (
    DEFAULT_TAPE_COLOR,
    DEFAULT_TAPE_WIDTH,
    TAPE_MIN_DRAG_PX,
    OcclusionTape,
    lock_tape_endpoint,
    new_tape_id,
    normalize_tape_color,
    normalize_tape_width,
    tape_contains_point,
    tape_length,
)
from .tiles import (
    draw_pixel_aligned_grid,
    pattern_tile_pixmap,
)

TOOL_PEN = "pen"
TOOL_CHALK = "chalk"
TOOL_ERASER = "eraser"
TOOL_SHAPE = "shape"
TOOL_TAPE = "tape"
TOOL_SELECT = "select"
TOOL_HAND = "hand"
TOOL_LASSO = "lasso"
TOOL_INSERT_SPACE = "insert_space"
TOOL_LASER = "laser"

MIN_SCALE = 0.25
MAX_SCALE = 6.0
MIN_POINT_DISTANCE = 0.65        # em unidades de cena: descarta pontos redundantes (escalado no zoom)
ERASER_RADIUS_PX = 7.0           # raio padrão da borracha em pixels de tela
ERASER_SIZE_PRESETS: dict[str, float] = {
    "small": 4.5,
    "medium": ERASER_RADIUS_PX,
    "large": 13.0,
}
SCRIBBLE_ERASE_MARGIN_PX = 4.0   # margem justa da área de apagamento do rabisco
TABLET_MOUSE_GUARD_S = 0.15      # ignora mouse "fantasma" logo após eventos de caneta
DRAW_HOLD_DELAY_MS = 450         # tempo segurando parado para disparar Shape Snap
DRAW_HOLD_TOLERANCE_PX = 3.0     # limiar de tremor em pixels de tela durante a espera
SNAP_PULSE_DURATION_MS = 260     # duração do pulso visual sutil ao converter a forma
LASER_TICK_MS = 16               # ~60 FPS para animação e fade-out suave do laser
LASER_HOLD_MS = 900              # espera após soltar a caneta/mouse antes de iniciar o fade-out (estilo GoodNotes)
LASER_FADEOUT_DURATION_S = 0.25  # duração do fade-out rápido (~250 ms a 60 FPS) após a espera
LASER_DOT_FADE_DURATION_S = 0.25 # retrocompatibilidade: duração do fade-out do ponto principal
LASER_MIN_DIST_PX = 3.0          # distância mínima em pixels de tela entre segmentos do rastro
PAGE_GAP = 36.0                  # espaçamento vertical entre páginas consecutivas
SCENE_MARGIN_X = 200.0
SCENE_MARGIN_TOP = 24.0          # margem superior confortável acima da primeira página
DOCK_LEFT_PADDING_PX = 64.0      # padding horizontal esquerdo quando o PenPresetDock está expandido
SCENE_MIN_HEIGHT = 1800.0
SCENE_EXTRA_BELOW = 400.0
CANVAS_DESK_LIGHT = "#EAE6DE"    # pedra/bege suave ("mesa") no tema claro
CANVAS_DESK_DARK = "#13151A"     # ardósia profunda ("mesa") no tema escuro
CANVAS_DESK_BLUE = "#1C1F24"     # grafite escuro suave ("mesa") no tema azul-ardósia
FIT_WIDTH_WIDESCREEN_RATIO = 0.80  # ~80% da largura útil em telas widescreen
FIT_WIDTH_MAX_SCALE = 2.2          # teto confortável para telas 1440p/4K
WHEEL_ZOOM_STEP = 1.065            # passo suave (~6,5%) por notch padrão do scroll (120)
WHEEL_SCROLL_STEP_PX = 160.0       # deslocamento ágil (~160 px de viewport) por notch (120)
WHEEL_PIXEL_DELTA_SCALE = 1.0      # deslocamento 1:1 para touchpad / scroll contínuo

PEN_CURSOR_DOT = "dot"
PEN_CURSOR_CROSS = "cross"
PEN_CURSOR_RING = "ring"
PEN_CURSOR_STYLES = (PEN_CURSOR_DOT, PEN_CURSOR_CROSS, PEN_CURSOR_RING)
DEFAULT_PEN_CURSOR = PEN_CURSOR_CROSS
PEN_CURSOR_SETTINGS_KEY = "drawing/penCursor"
RING_CURSOR_MIN_PX = 12.0
RING_CURSOR_MAX_PX = 64.0
ERASER_DOT_COLOR = "#18181b"


def build_pen_cursor(
    style: str,
    diameter: float = 4.0,
    *,
    color: str | QColor | None = None,
    dpr: float | None = None,
) -> QCursor:
    """Constrói o QCursor para a caneta/borracha conforme o estilo escolhido."""
    if style == PEN_CURSOR_CROSS:
        return QCursor(Qt.CursorShape.CrossCursor)

    if style == PEN_CURSOR_DOT:
        if dpr is None:
            app = QGuiApplication.instance()
            ratio = max(2.0, float(app.devicePixelRatio()) if app is not None else 2.0)
        else:
            ratio = max(1.0, float(dpr))
        size = 13
        hot = size // 2
        center = QPointF(hot + 0.5, hot + 0.5)
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)

        pen_color = QColor(color) if color is not None else QColor(ERASER_DOT_COLOR)
        if not pen_color.isValid():
            pen_color = QColor(ERASER_DOT_COLOR)
        outline = (
            QColor(24, 24, 27, 220)
            if pen_color.lightnessF() > 0.65
            else QColor(255, 255, 255, 220)
        )

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Ponto sólido minúsculo (4 px de diâmetro, radius = 2.0) com borda de contraste automática
        painter.setBrush(QBrush(pen_color))
        painter.setPen(QPen(outline, 1.0))
        painter.drawEllipse(center, 2.0, 2.0)
        painter.end()
        return QCursor(pixmap, hot, hot)

    if style == PEN_CURSOR_RING:
        clamped = min(max(float(diameter), RING_CURSOR_MIN_PX), RING_CURSOR_MAX_PX)
        size = max(19, int(math.ceil(clamped)) + 6)
        if size % 2 == 0:
            size += 1
        hot = size // 2
        center = QPointF(hot + 0.5, hot + 0.5)
        radius = clamped / 2.0
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Anel fino vazado (1.2 px) com halo branco externo e contorno escuro interno para contraste em ambos os temas
        painter.setPen(QPen(QColor(255, 255, 255, 225), 1.2))
        painter.drawEllipse(center, radius + 0.9, radius + 0.9)
        painter.setPen(QPen(QColor(20, 20, 20, 230), 1.2))
        painter.drawEllipse(center, radius, radius)
        painter.end()
        return QCursor(pixmap, hot, hot)

    return QCursor(Qt.CursorShape.CrossCursor)


@dataclass
class CanvasSceneSnapshot:
    """Instantâneo hidratado da cena QGraphicsScene e viewport para troca instantânea de abas."""

    scene: QGraphicsScene
    pages: list[PageItem]
    pages_by_id: dict[str, PageItem]
    items: dict[str, StrokeItem]
    stroke_page: dict[str, str]
    page_strokes: dict[str, set[str]]
    image_items: dict[str, CanvasImageItem]
    image_page: dict[str, str]
    tape_items: dict[str, TapeItem]
    tape_page: dict[str, str]
    stroke_seq: int
    background: str
    background_color: str | None
    grid_spacing: int | None
    mode: str
    base_dir: Path | None
    content_bottom: float
    zoom_scale: float
    manual_zoom: bool
    h_scroll: int
    v_scroll: int
    center_scene: QPointF | None
    current_page_index: int


class DrawingCanvas(QGraphicsView):
    """Caderno vetorial multipágina (folhas em branco/pautadas + PDF), com caneta sensível à pressão, imagens, pan e zoom."""

    strokeAdded = Signal(object)                   # Stroke recém-desenhado
    strokeEnded = Signal()                         # emitido ao concluir/cancelar qualquer traço ativo
    strokesErased = Signal(object)                 # list[Stroke] apagados em um gesto de borracha
    strokesTransformed = Signal(object, str)       # (list[(id, old_pts, new_pts)], descrição)
    strokeSelectionChanged = Signal(bool)          # True quando há traços selecionados via laço
    strokeCopyRequested = Signal()                 # ação Copiar no menu de contexto do laço
    strokeDuplicateRequested = Signal()            # ação Duplicar no menu de contexto do laço
    strokeDeleteRequested = Signal()               # Delete/Backspace pressionado com traços selecionados
    imageAdded = Signal(object)                    # DrawingImage inserida/colada
    imageRemoved = Signal(object)                  # DrawingImage removida
    imageTransformed = Signal(str, object, object) # (id, old_rect, new_rect)
    imageFilesDropped = Signal(object, object)     # (list[Path], QPointF scene_pos)
    tapeAdded = Signal(object)                     # OcclusionTape recém-criada
    tapesErased = Signal(object)                   # list[OcclusionTape] apagadas pela borracha
    tapeRevealedChanged = Signal(str, bool)        # (tape_id, revealed) alterado em modo editável
    tapesRevealedBatchChanged = Signal(object)     # list[(tape_id, old_revealed, new_revealed)]
    zoomChanged = Signal(float)                    # fator de escala atual
    currentPageChanged = Signal(int, int)          # (página_atual_1based, total_de_páginas)
    interactionStarted = Signal()                  # emitido ao iniciar desenho/apagamento/pan no canvas
    shapeSnapped = Signal(str)                     # emitido ao converter traço em forma geométrica (Draw-and-Hold)
    createFlashcardRequested = Signal(str, int)    # (texto_selecionado, página_1based)
    createFlashcardImageRequested = Signal(object, int)  # (QImage_recorte_laço, página_1based_ou_0)

    def __init__(self, parent=None, use_opengl: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("DrawCanvas")
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.horizontalScrollBar().setSingleStep(int(WHEEL_SCROLL_STEP_PX))
        self.verticalScrollBar().setSingleStep(int(WHEEL_SCROLL_STEP_PX))
        self.setAcceptDrops(True)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self._manual_zoom = False
        self._left_dock_padding: float = 0.0
        self._batch_loading: bool = False

        self.uses_opengl = False
        if use_opengl:
            self._install_opengl_viewport()
        else:
            # Raster com repintura parcial e cache de fundo evita redesenhar a cena inteira a cada evento da caneta
            self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
            self.setCacheMode(QGraphicsView.CacheMode.CacheBackground)
        self._configure_tablet_viewport()

        # Ferramenta e estilo atuais
        self._tool = TOOL_PEN
        self._shape_kind: str = SHAPE_AUTO
        self._shape_preview: StrokeItem | None = None
        self._shape_page: PageItem | None = None
        self._shape_origin: QPointF | None = None
        self._shape_current: QPointF | None = None
        self._shape_lock_aspect: bool = False
        self._tape_width: float = DEFAULT_TAPE_WIDTH
        self._tape_color: str = DEFAULT_TAPE_COLOR
        self._tape_preview: TapeItem | None = None
        self._tape_page_drag: PageItem | None = None
        self._tape_origin: QPointF | None = None
        self._tape_current: QPointF | None = None
        self._tape_lock_axis: bool = False
        self._passive_tape_click_vp: QPointF | None = None
        self._passive_tape_click_id: str | None = None
        self._read_only: bool = False
        self._pen_cursor_style: str = DEFAULT_PEN_CURSOR
        self._cached_pen_cursor: tuple[str, int, str, QCursor] | None = None
        self._color = DEFAULT_COLOR
        self._pen_settings = PenSettings()
        self._chalk_settings = default_chalk_settings()
        self._width = self._pen_settings.espessura
        self._highlighter = False
        self._background = DEFAULT_BACKGROUND
        self._background_color: str | None = None
        self._grid_spacing: int = DEFAULT_GRID_SPACING
        self._mode: str = MODE_PAGED
        self._base_dir: Path | None = None
        self._invert_pdf_colors = False

        # Tema
        self._dark = False
        self._paper = "#ffffff"
        self._gutter = CANVAS_DESK_LIGHT
        self._grid = "#d6d5d0"
        self._accent = "#9aa7b4"
        self._input_bg = "#ffffff"
        self._muted = "#8f8e8a"

        # Conteúdo multipágina
        self._pdf_cache = PdfDocumentCache()
        self._pages: list[PageItem] = []
        self._pages_by_id: dict[str, PageItem] = {}
        self._items: dict[str, StrokeItem] = {}
        self._stroke_page: dict[str, str] = {}
        self._page_strokes: dict[str, set[str]] = {}
        self._stroke_seq = 0
        self._image_items: dict[str, CanvasImageItem] = {}
        self._image_page: dict[str, str] = {}
        self._tape_items: dict[str, TapeItem] = {}
        self._tape_page: dict[str, str] = {}
        self._last_erased_pages: dict[str, str] = {}
        self._last_erased_tape_pages: dict[str, str] = {}
        self._last_removed_image_page: str | None = None
        self._selected_image_id: str | None = None
        self._content_bottom = 0.0
        self._current_page_index = 0
        self._search_highlight_items: list[QGraphicsRectItem] = []
        self._search_matches: list = []
        self._search_active_index: int = -1
        self._pdf_sel_highlight_items: list[QGraphicsRectItem] = []
        self._pdf_sel_rubberband: QGraphicsRectItem | None = None
        self._pdf_sel_dragging = False
        self._pdf_sel_page: PageItem | None = None
        self._pdf_sel_start_local = QPointF()
        self._pdf_sel_text = ""
        self._pdf_sel_page_index: int | None = None
        self._pdf_sel_norm_rects: list[tuple[float, float, float, float]] = []
        self._shift_text_select = False

        # Estado de interação
        self.is_tablet_active = False
        self._tablet_pressure_started = False
        self._last_tablet_ts = 0.0
        self._mouse_drawing = False
        self._temp_eraser = False
        self._current: StrokeItem | None = None
        self._active_page: PageItem | None = None
        self._one_euro: OneEuroStrokeFilter | None = None
        self._width_modulator: StrokeWidthModulator | None = None
        self._raw_points: list[tuple[float, float, float]] = []
        self._stroke_started_ts = 0.0
        self._chalk_sound = ChalkSoundEngine(self)
        self._chalk_audio_last_pos: tuple[float, float] | None = None
        self._chalk_audio_last_ts: float | None = None
        self._chalk_audio_speed: float = 0.0
        self._erasing = False
        self._erased: list[Stroke] = []
        self._erased_pages_accum: dict[str, str] = {}
        self._erased_tapes: list[OcclusionTape] = []
        self._erased_tape_pages_accum: dict[str, str] = {}
        self._last_erase_pos: QPointF | None = None
        self._eraser_size_preset: str = "medium"
        self._eraser_radius_px: float = ERASER_RADIUS_PX
        self._eraser_highlighter_only: bool = False
        self._img_drag_mode: str | None = None
        self._img_drag_start_local = QPointF()
        self._img_drag_orig_rect: tuple[float, float, float, float] | None = None
        self._panning = False
        self._pan_last = QPointF()
        self._pan_by_middle = False
        self._pan_by_right = False
        self._right_press_pos = QPointF()
        self._right_pan_moved = False
        self._temp_pan = False
        self._space_down = False

        # Estado de Draw-and-Hold (Desenhar e Segurar)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(DRAW_HOLD_DELAY_MS)
        self._hold_timer.timeout.connect(self._on_hold_timeout)
        self._hold_anchor_vp: QPointF | None = None
        self._last_local_pos: QPointF | None = None
        self._snapped_shape: RecognizedShape | None = None
        self._snap_grab_pos: tuple[float, float] | None = None

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(25)
        self._pulse_timer.timeout.connect(self._tick_snap_pulse)
        self._pulse_item: StrokeItem | None = None
        self._pulse_started_ts = 0.0

        # Estado efêmero da Ponteira Laser (nunca entra em _items, undo ou .taedraw)
        self._laser_active = False
        self._laser_last_pos: QPointF | None = None
        self._laser_prev_mid: QPointF | None = None
        self._laser_dot: LaserDotItem | None = None
        self._laser_current: LaserSegmentItem | None = None
        self._laser_fade_start_ts: float | None = None
        self._laser_segments: list[LaserSegmentItem] = []
        self._laser_hold_timer = QTimer(self)
        self._laser_hold_timer.setSingleShot(True)
        self._laser_hold_timer.setInterval(LASER_HOLD_MS)
        self._laser_hold_timer.timeout.connect(self._start_laser_fadeout)
        self._laser_timer = QTimer(self)
        self._laser_timer.setInterval(LASER_TICK_MS)
        self._laser_timer.timeout.connect(self._tick_laser)

        # Estado da seleção livre por Laço (Lasso Select)
        self._lasso_path_item: LassoPathItem | None = None
        self._lasso_page: PageItem | None = None
        self._selected_stroke_ids: list[str] = []
        self._selection_page_id: str | None = None
        self._selection_box: StrokeSelectionBoxItem | None = None
        self._lasso_drag_mode: str | None = None
        self._lasso_drag_start_local = QPointF()
        self._lasso_drag_orig_box: QRectF | None = None
        self._lasso_drag_orig_points: dict[str, list[tuple[float, float, float]]] = {}
        self._lasso_drag_delta = QPointF()
        self._lasso_drag_scale: tuple[float, float, float] | None = None  # (ax, ay, s)

        # Estado da ferramenta Abrir / Fechar Espaço Vertical (Insert Space)
        self._space_guide: SpaceGuideItem | None = None
        self._space_page: PageItem | None = None
        self._space_start_y = 0.0
        self._space_delta_y = 0.0
        self._space_affected_ids: list[str] = []
        self._space_min_top = 0.0
        self._space_max_bottom = 0.0

        self.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        self._ensure_default_page()
        self._apply_cursor()

    # ------------------------------------------------------------------ #
    # Infra                                                              #
    # ------------------------------------------------------------------ #

    def _configure_tablet_viewport(self) -> None:
        """Habilita rastreamento de caneta e desativa compressão de eventos para captura real em alta frequência."""
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressTabletEvents, False)
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressHighFrequencyEvents, False)
        self.setAttribute(Qt.WidgetAttribute.WA_TabletTracking, True)
        vp = self.viewport()
        if vp is not None:
            vp.setAttribute(Qt.WidgetAttribute.WA_TabletTracking, True)
            if hasattr(Qt.WidgetAttribute, "WA_CompressTabletEvents"):
                vp.setAttribute(Qt.WidgetAttribute.WA_CompressTabletEvents, False)
            if hasattr(Qt.WidgetAttribute, "WA_NoX11EventCompression"):
                vp.setAttribute(Qt.WidgetAttribute.WA_NoX11EventCompression, True)

    def _install_opengl_viewport(self) -> None:
        try:
            from PySide6.QtOpenGLWidgets import QOpenGLWidget

            gl = QOpenGLWidget()
            fmt = QSurfaceFormat()
            fmt.setSamples(4)
            gl.setFormat(fmt)
            self.setViewport(gl)
            self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
            self.uses_opengl = True
            self._configure_tablet_viewport()
        except Exception as exc:  # noqa: BLE001 - OpenGL indisponível: mantém viewport raster
            print(f"[drawing] OpenGL indisponível, usando renderização raster: {exc}")

    @property
    def scale_factor(self) -> float:
        return self.transform().m11()

    def _to_scene(self, pos: QPointF) -> QPointF:
        inverted, ok = self.viewportTransform().inverted()
        return inverted.map(pos) if ok else pos

    @staticmethod
    def _clamp_to_page(p: QPointF, width: float = PAGE_WIDTH, height: float | None = None) -> QPointF:
        y = max(p.y(), 0.0)
        if height is not None:
            y = min(y, height)
        return QPointF(min(max(p.x(), 0.0), width), y)

    def content_bounding_rect(self) -> QRectF | None:
        """Retorna o retângulo delimitador em cena de todos os traços e imagens (ou None se vazio)."""
        bounds: QRectF | None = None
        for item in self._items.values():
            if not item.stroke.points:
                continue
            r = item.mapRectToScene(item.boundingRect())
            bounds = r if bounds is None else bounds.united(r)
        for img in self._image_items.values():
            r = img.mapRectToScene(img.rect())
            bounds = r if bounds is None else bounds.united(r)
        return bounds

    def visible_scene_rect(self) -> QRectF:
        """Retorna o retângulo atualmente visível no viewport em coordenadas de cena."""
        return self.mapToScene(self.viewport().rect()).boundingRect()

    def minimap_item_rects(self) -> list[QRectF]:
        """Retorna retângulos simplificados em cena dos traços e imagens para renderização do minimapa."""
        rects: list[QRectF] = []
        for item in self._items.values():
            if item.stroke.points:
                rects.append(item.mapRectToScene(item.boundingRect()))
        for img in self._image_items.values():
            rects.append(img.mapRectToScene(img.rect()))
        return rects

    def pan_to_scene_point(self, scene_pos: QPointF) -> None:
        """Move a câmera diretamente para `scene_pos` sem alterar o `sceneRect` (usado pelo minimapa)."""
        self.centerOn(scene_pos)

    def _update_scene_rect(self) -> None:
        if self.is_infinite:
            base = QRectF(-10000.0, -10000.0, 20000.0, 20000.0)
            bounds = self.content_bounding_rect()
            if bounds is not None and not bounds.isNull():
                padded = bounds.adjusted(-4000.0, -4000.0, 4000.0, 4000.0)
                rect = base.united(padded)
            else:
                rect = base
        else:
            max_w = max((pi.page.width for pi in self._pages), default=PAGE_WIDTH)
            height = max(SCENE_MIN_HEIGHT, self._content_bottom + SCENE_EXTRA_BELOW)
            left_margin = SCENE_MARGIN_X + self._left_dock_padding
            rect = QRectF(
                -left_margin,
                -SCENE_MARGIN_TOP,
                max_w + left_margin + SCENE_MARGIN_X,
                height + SCENE_MARGIN_TOP,
            )
        if rect != self._scene.sceneRect():
            self._scene.setSceneRect(rect)

    def _make_page_item(self, page: DrawingPage) -> PageItem:
        pi = PageItem(
            page=page,
            pdf_cache=self._pdf_cache,
            base_dir=self._base_dir,
            default_bg=self._background,
            dark=self._dark,
            paper=self._paper,
            grid=self._grid,
            muted=self._muted,
            invert_pdf=self._invert_pdf_colors,
            default_bg_color=self._background_color,
            default_grid_spacing=self._grid_spacing,
        )
        pi.set_infinite_mode(self.is_infinite)
        return pi

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_infinite(self) -> bool:
        return self._mode == MODE_INFINITE

    def _ensure_default_page(self) -> PageItem:
        if self._pages:
            return self._pages[0]
        page = DrawingPage(
            page_id="page-1",
            type=PAGE_TYPE_BLANK,
            width=PAGE_WIDTH,
            height=DEFAULT_BLANK_PAGE_HEIGHT,
        )
        return self._append_page_item(page)

    def _append_page_item(self, page: DrawingPage) -> PageItem:
        pi = self._make_page_item(page)
        self._scene.addItem(pi)
        self._pages.append(pi)
        self._pages_by_id[page.page_id] = pi
        self._page_strokes.setdefault(page.page_id, set())
        self._relayout_pages()
        return pi

    def _relayout_pages(self) -> None:
        y = 0.0
        for pi in self._pages:
            pi.setPos(0.0, y)
            y += pi.page.height + PAGE_GAP
        self._content_bottom = max(0.0, y - PAGE_GAP) if self._pages else 0.0
        self._update_scene_rect()
        if self._search_matches:
            self._rebuild_search_highlight_items()
        if self._pdf_sel_norm_rects:
            self._rebuild_pdf_sel_highlight_items()
        self._emit_current_page(force=True)

    def _page_item_for(self, page_id: str | None) -> PageItem:
        if page_id and page_id in self._pages_by_id:
            return self._pages_by_id[page_id]
        return self._ensure_default_page()

    def page_for_scene_pos(self, scene_pos: QPointF) -> PageItem:
        """Retorna o PageItem correspondente à coordenada Y de cena (ou o mais próximo em gaps)."""
        if not self._pages:
            return self._ensure_default_page()
        y = scene_pos.y()
        best = self._pages[0]
        best_dist = float("inf")
        for pi in self._pages:
            top = pi.pos().y()
            bottom = top + pi.page.height
            if top <= y <= bottom:
                return pi
            dist = (top - y) if y < top else (y - bottom)
            if dist < best_dist:
                best_dist = dist
                best = pi
        return best

    def _compute_current_page_index(self) -> int:
        if not self._pages:
            return 0
        vp = self.viewport()
        center_scene = self._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        pi = self.page_for_scene_pos(center_scene)
        try:
            return self._pages.index(pi)
        except ValueError:
            return 0

    def _emit_current_page(self, force: bool = False) -> None:
        total = max(1, len(self._pages))
        idx = min(max(0, self._compute_current_page_index()), total - 1)
        if force or idx != self._current_page_index:
            self._current_page_index = idx
            self._refresh_dot_cursor()
            self.currentPageChanged.emit(idx + 1, total)

    def _on_scroll_changed(self, _value: int = 0) -> None:
        self._emit_current_page(force=False)

    # ------------------------------------------------------------------ #
    # API pública: páginas, ferramentas, tema e conteúdo                 #
    # ------------------------------------------------------------------ #

    @property
    def page_count(self) -> int:
        return len(self._pages)

    @property
    def current_page_index(self) -> int:
        return min(max(0, self._compute_current_page_index()), max(0, len(self._pages) - 1))

    @property
    def has_pdf_pages(self) -> bool:
        return any(pi.is_pdf for pi in self._pages)

    @property
    def invert_pdf_colors(self) -> bool:
        return self._invert_pdf_colors

    def set_invert_pdf_colors(self, invert: bool) -> None:
        flag = bool(invert)
        if flag == self._invert_pdf_colors:
            return
        self._invert_pdf_colors = flag
        for pi in self._pages:
            pi.set_invert_pdf(flag)
        self._sync_stroke_surfaces()
        self._refresh_dot_cursor()
        self.viewport().update()

    def _sync_stroke_surfaces(self) -> None:
        for sid, item in self._items.items():
            pid = self._stroke_page.get(sid)
            pi = self._pages_by_id.get(pid) if pid else None
            surface_dark = pi.is_dark_surface() if pi is not None else self._dark
            item.set_dark(surface_dark)

    def insert_page(self, index: int, page: DrawingPage) -> PageItem:
        """Insere uma página na posição `index` (com seus traços/imagens locais) e realinha as demais."""
        idx = max(0, min(int(index), len(self._pages)))
        # Armazena uma cópia leve dos metadados da página no PageItem (filhos são a fonte da verdade)
        meta = DrawingPage(
            page_id=page.page_id,
            type=page.type,
            pdf_path=page.pdf_path,
            pdf_page_index=page.pdf_page_index,
            width=page.width,
            height=page.height,
            background=page.background,
            background_color=None if page.type == PAGE_TYPE_PDF else normalize_background_color(page.background_color),
            grid_spacing=(
                None
                if (page.type == PAGE_TYPE_PDF or page.grid_spacing is None)
                else normalize_grid_spacing(page.grid_spacing)
            ),
        )
        pi = self._make_page_item(meta)
        self._scene.addItem(pi)
        self._pages.insert(idx, pi)
        self._pages_by_id[meta.page_id] = pi
        self._page_strokes.setdefault(meta.page_id, set())
        for img in page.images:
            self.add_image(img, page_id=meta.page_id)
        for st in page.strokes:
            self.add_stroke(st, page_id=meta.page_id)
        for tp in page.tapes:
            self.add_tape(tp, page_id=meta.page_id)
        self._relayout_pages()
        return pi

    def remove_page(self, page_id: str) -> tuple[int, DrawingPage] | None:
        """Remove uma página (preservando ao menos 1 página no caderno) e retorna `(índice, snapshot)`."""
        if len(self._pages) <= 1:
            return None
        pi = self._pages_by_id.get(page_id)
        if pi is None:
            return None
        idx = self._pages.index(pi)
        snapshot = self._snapshot_page(pi)

        if self._lasso_page is pi:
            self._cancel_lasso_path()
        if self._space_page is pi:
            self._cancel_insert_space()
        if self._tape_page_drag is pi:
            self._cancel_tape_drag()
        if self._selection_page_id == page_id:
            self.clear_stroke_selection()
        if self._pdf_sel_page is pi or self._pdf_sel_page_index == idx:
            self.clear_pdf_text_selection()

        # Remove traços, imagens e fitas pertencentes à página dos dicionários
        for st in snapshot.strokes:
            item = self._items.pop(st.id, None)
            self._stroke_page.pop(st.id, None)
            if item is not None and self._pulse_item is item:
                self._stop_snap_pulse()
        self._page_strokes.pop(page_id, None)
        for img in snapshot.images:
            self._image_items.pop(img.id, None)
            self._image_page.pop(img.id, None)
            if self._selected_image_id == img.id:
                self._selected_image_id = None
        for tp in snapshot.tapes:
            self._tape_items.pop(tp.id, None)
            self._tape_page.pop(tp.id, None)

        self._pages.pop(idx)
        self._pages_by_id.pop(page_id, None)
        self._scene.removeItem(pi)
        self._relayout_pages()
        return idx, snapshot

    def scroll_to_page(self, index: int) -> None:
        if not self._pages:
            return
        idx = max(0, min(int(index), len(self._pages) - 1))
        pi = self._pages[idx]
        target_y = pi.pos().y() + min(pi.page.height / 2.0, self.viewport().height() / max(2.0 * self.scale_factor, 1e-6))
        self.centerOn(pi.page.width / 2.0, target_y)
        self._emit_current_page(force=True)

    @property
    def pdf_cache(self) -> PdfDocumentCache:
        return self._pdf_cache

    @property
    def base_dir(self) -> Path | None:
        return self._base_dir

    def page_nav_infos(self) -> list:
        """Retorna metadados leves das páginas para o painel de navegação (`pdf_nav.py`)."""
        from ..pdf_nav import PageNavInfo

        infos: list[PageNavInfo] = []
        for idx, pi in enumerate(self._pages):
            pid = pi.page_id
            has_annot = (
                bool(self._page_strokes.get(pid))
                or any(p == pid for p in self._image_page.values())
                or any(p == pid for p in self._tape_page.values())
            )
            bg = pi.page.background if pi.page.background is not None else self._background
            bg_col = pi.page.background_color if pi.page.background_color is not None else self._background_color
            infos.append(
                PageNavInfo(
                    index=idx,
                    page_id=pid,
                    is_pdf=pi.is_pdf,
                    pdf_path=pi.page.pdf_path,
                    pdf_page_index=pi.page.pdf_page_index,
                    width=pi.page.width,
                    height=pi.page.height,
                    background=bg,
                    background_color=None if pi.is_pdf else bg_col,
                    has_annotations=has_annot,
                )
            )
        return infos

    def _remove_search_highlight_items(self) -> None:
        for item in self._search_highlight_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._search_highlight_items.clear()

    def clear_search_highlights(self) -> None:
        self._search_matches = []
        self._search_active_index = -1
        self._remove_search_highlight_items()

    def _rebuild_search_highlight_items(self) -> None:
        self._remove_search_highlight_items()
        if not self._search_matches or not self._pages:
            return
        for idx, match in enumerate(self._search_matches):
            if not (0 <= match.page_index < len(self._pages)):
                continue
            pi = self._pages[match.page_index]
            nx0, ny0, nx1, ny1 = match.rect_norm
            x = pi.pos().x() + nx0 * pi.page.width
            y = pi.pos().y() + ny0 * pi.page.height
            w = max(2.0, (nx1 - nx0) * pi.page.width)
            h = max(2.0, (ny1 - ny0) * pi.page.height)
            rect_item = QGraphicsRectItem(QRectF(x - 2.0, y - 1.5, w + 4.0, h + 3.0))
            is_active = idx == self._search_active_index
            if is_active:
                rect_item.setBrush(QColor(255, 196, 0, 120))
                rect_item.setPen(QPen(QColor(214, 122, 0, 220), 1.8))
                rect_item.setZValue(901.0)
            else:
                rect_item.setBrush(QColor(255, 226, 74, 85))
                rect_item.setPen(QPen(Qt.PenStyle.NoPen))
                rect_item.setZValue(900.0)
            self._scene.addItem(rect_item)
            self._search_highlight_items.append(rect_item)

    def set_search_highlights(self, matches: list, active_index: int = -1) -> None:
        """Destaca ocorrências de busca no PDF diretamente sobre a cena."""
        self._search_matches = list(matches) if matches else []
        self._search_active_index = int(active_index)
        self._rebuild_search_highlight_items()

    def scroll_to_search_match(self, match) -> None:
        if not (0 <= match.page_index < len(self._pages)):
            return
        pi = self._pages[match.page_index]
        nx0, ny0, nx1, ny1 = match.rect_norm
        cx = pi.pos().x() + 0.5 * (nx0 + nx1) * pi.page.width
        cy = pi.pos().y() + 0.5 * (ny0 + ny1) * pi.page.height
        self.centerOn(cx, cy)
        self._emit_current_page(force=True)

    # ------------------------------------------------------------------ #
    # Seleção de texto em páginas PDF                                    #
    # ------------------------------------------------------------------ #

    def current_page_1based(self) -> int:
        return self.current_page_index + 1

    def selected_pdf_text(self) -> str:
        return self._pdf_sel_text

    def selected_pdf_page_1based(self) -> int | None:
        if not self._pdf_sel_text or self._pdf_sel_page_index is None:
            return None
        return self._pdf_sel_page_index + 1

    def _remove_pdf_sel_highlight_items(self) -> None:
        for item in self._pdf_sel_highlight_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._pdf_sel_highlight_items.clear()

    def _remove_pdf_sel_rubberband(self) -> None:
        if self._pdf_sel_rubberband is not None:
            if self._pdf_sel_rubberband.scene() is self._scene:
                self._scene.removeItem(self._pdf_sel_rubberband)
            self._pdf_sel_rubberband = None

    def clear_pdf_text_selection(self) -> None:
        self._pdf_sel_dragging = False
        self._pdf_sel_page = None
        self._pdf_sel_text = ""
        self._pdf_sel_page_index = None
        self._pdf_sel_norm_rects = []
        self._remove_pdf_sel_rubberband()
        self._remove_pdf_sel_highlight_items()

    def _rebuild_pdf_sel_highlight_items(self) -> None:
        self._remove_pdf_sel_highlight_items()
        if (
            self._pdf_sel_page_index is None
            or not self._pdf_sel_norm_rects
            or not (0 <= self._pdf_sel_page_index < len(self._pages))
        ):
            return
        pi = self._pages[self._pdf_sel_page_index]
        fill = QColor(self._accent)
        fill.setAlpha(95)
        for nx0, ny0, nx1, ny1 in self._pdf_sel_norm_rects:
            x = pi.pos().x() + nx0 * pi.page.width
            y = pi.pos().y() + ny0 * pi.page.height
            w = max(2.0, (nx1 - nx0) * pi.page.width)
            h = max(2.0, (ny1 - ny0) * pi.page.height)
            rect_item = QGraphicsRectItem(QRectF(x - 1.5, y - 1.0, w + 3.0, h + 2.0))
            rect_item.setBrush(fill)
            rect_item.setPen(QPen(Qt.PenStyle.NoPen))
            rect_item.setZValue(902.0)
            self._scene.addItem(rect_item)
            self._pdf_sel_highlight_items.append(rect_item)

    def select_pdf_text_in_rect(
        self,
        page_index: int,
        norm_rect: tuple[float, float, float, float],
    ) -> str:
        """Seleciona texto de uma página PDF contido em `norm_rect` (0..1) e destaca os trechos."""
        if not (0 <= page_index < len(self._pages)):
            self.clear_pdf_text_selection()
            return ""
        pi = self._pages[page_index]
        if not pi.is_pdf or not pi.page.pdf_path or pi.page.pdf_page_index is None:
            self.clear_pdf_text_selection()
            return ""
        resolved = resolve_portable_path(pi.page.pdf_path, base_dir=self._base_dir)
        if resolved is None or not resolved.is_file():
            self.clear_pdf_text_selection()
            return ""
        text, rects = self._pdf_cache.extract_text_in_rect(
            resolved,
            int(pi.page.pdf_page_index),
            norm_rect,
        )
        if not text:
            self._pdf_sel_text = ""
            self._pdf_sel_page_index = None
            self._pdf_sel_norm_rects = []
            self._remove_pdf_sel_highlight_items()
            return ""
        self._pdf_sel_text = text
        self._pdf_sel_page_index = int(page_index)
        self._pdf_sel_norm_rects = list(rects)
        self._rebuild_pdf_sel_highlight_items()
        return text

    def _begin_pdf_text_select(self, pi: PageItem, scene_pos: QPointF) -> None:
        self.clear_pdf_text_selection()
        local = self._clamp_to_page(pi.mapFromScene(scene_pos), pi.page.width, pi.page.height)
        self._pdf_sel_dragging = True
        self._pdf_sel_page = pi
        self._pdf_sel_start_local = QPointF(local)
        pen_color = QColor(self._accent)
        pen_color.setAlpha(210)
        fill_color = QColor(self._accent)
        fill_color.setAlpha(45)
        rb = QGraphicsRectItem(QRectF(pi.pos().x() + local.x(), pi.pos().y() + local.y(), 0.0, 0.0))
        pen = QPen(pen_color, 1.2, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        rb.setPen(pen)
        rb.setBrush(fill_color)
        rb.setZValue(903.0)
        self._scene.addItem(rb)
        self._pdf_sel_rubberband = rb

    def _extend_pdf_text_select(self, scene_pos: QPointF) -> None:
        pi = self._pdf_sel_page
        rb = self._pdf_sel_rubberband
        if not self._pdf_sel_dragging or pi is None or rb is None:
            return
        local = self._clamp_to_page(pi.mapFromScene(scene_pos), pi.page.width, pi.page.height)
        x0 = min(self._pdf_sel_start_local.x(), local.x())
        y0 = min(self._pdf_sel_start_local.y(), local.y())
        x1 = max(self._pdf_sel_start_local.x(), local.x())
        y1 = max(self._pdf_sel_start_local.y(), local.y())
        rb.setRect(QRectF(pi.pos().x() + x0, pi.pos().y() + y0, x1 - x0, y1 - y0))

    def _end_pdf_text_select(self) -> None:
        pi = self._pdf_sel_page
        rb = self._pdf_sel_rubberband
        self._pdf_sel_dragging = False
        self._pdf_sel_page = None
        if pi is None or rb is None:
            self._remove_pdf_sel_rubberband()
            return
        rect = rb.rect()
        self._remove_pdf_sel_rubberband()
        if rect.width() < 4.0 and rect.height() < 4.0:
            self.clear_pdf_text_selection()
            return
        try:
            page_index = self._pages.index(pi)
        except ValueError:
            self.clear_pdf_text_selection()
            return
        pw = max(pi.page.width, 1.0)
        ph = max(pi.page.height, 1.0)
        nx0 = (rect.left() - pi.pos().x()) / pw
        ny0 = (rect.top() - pi.pos().y()) / ph
        nx1 = (rect.right() - pi.pos().x()) / pw
        ny1 = (rect.bottom() - pi.pos().y()) / ph
        self.select_pdf_text_in_rect(page_index, (nx0, ny0, nx1, ny1))

    def copy_selected_pdf_text(self) -> bool:
        if not self._pdf_sel_text:
            return False
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(self._pdf_sel_text)
        return True

    def _build_pdf_selection_context_menu(self) -> QMenu | None:
        text = self._pdf_sel_text.strip()
        if not text:
            return None
        page_1based = self.selected_pdf_page_1based() or self.current_page_1based()
        menu = QMenu(self)
        act_card = menu.addAction(i18n.tr("draw.ctx.create_flashcard"))
        act_card.triggered.connect(
            lambda _=False, t=text, p=page_1based: self.createFlashcardRequested.emit(t, p)
        )
        act_copy = menu.addAction(i18n.tr("draw.ctx.copy_text"))
        act_copy.triggered.connect(self.copy_selected_pdf_text)
        menu.addSeparator()
        act_clear = menu.addAction(i18n.tr("draw.ctx.clear_selection"))
        act_clear.triggered.connect(self.clear_pdf_text_selection)
        return menu

    def _page_stroke_items(self, page_id: str) -> list[StrokeItem]:
        """Retorna os `StrokeItem` pertencentes à página em O(k), preservando a ordem de desenho."""
        sids = self._page_strokes.get(page_id)
        if not sids:
            return []
        items = [self._items[sid] for sid in sids if sid in self._items]
        items.sort(key=lambda it: it._order)
        return items

    def _snapshot_page(self, pi: PageItem) -> DrawingPage:
        pid = pi.page_id
        page_strokes = [item.stroke for item in self._page_stroke_items(pid)]
        page_images = [item.image for iid, item in self._image_items.items() if self._image_page.get(iid) == pid]
        page_tapes = [
            OcclusionTape(
                id=item.tape.id,
                p0=item.tape.p0,
                p1=item.tape.p1,
                width=item.tape.width,
                color=item.tape.color,
                revealed=item.tape.revealed,
                style=item.tape.style,
            )
            for tid, item in self._tape_items.items()
            if self._tape_page.get(tid) == pid
        ]
        return DrawingPage(
            page_id=pid,
            type=pi.page.type,
            pdf_path=pi.page.pdf_path,
            pdf_page_index=pi.page.pdf_page_index,
            width=pi.page.width,
            height=pi.page.height,
            background=pi.page.background,
            background_color=None if pi.is_pdf else pi.page.background_color,
            grid_spacing=None if pi.is_pdf else pi.page.grid_spacing,
            strokes=page_strokes,
            images=page_images,
            tapes=page_tapes,
        )

    def export_pages(self) -> list[DrawingPage]:
        """Retorna todas as páginas ordenadas com seus respectivos traços, imagens e fitas em coordenadas locais."""
        if not self._pages:
            self._ensure_default_page()
        return [self._snapshot_page(pi) for pi in self._pages]

    def export_pages_with_cached_dicts(self) -> list[tuple[DrawingPage, tuple[dict, ...]]]:
        """Retorna `(DrawingPage_meta, stroke_dicts)` usando o índice por página e o cache O(1) de cada `StrokeItem`."""
        if not self._pages:
            self._ensure_default_page()
        out: list[tuple[DrawingPage, tuple[dict, ...]]] = []
        for pi in self._pages:
            pid = pi.page_id
            stroke_dicts = tuple(item.serialized_dict() for item in self._page_stroke_items(pid))
            page_images = [
                DrawingImage(
                    id=item.image.id,
                    src=item.image.src,
                    x=item.image.x,
                    y=item.image.y,
                    width=item.image.width,
                    height=item.image.height,
                )
                for iid, item in self._image_items.items()
                if self._image_page.get(iid) == pid
            ]
            page_tapes = [
                OcclusionTape(
                    id=item.tape.id,
                    p0=item.tape.p0,
                    p1=item.tape.p1,
                    width=item.tape.width,
                    color=item.tape.color,
                    revealed=item.tape.revealed,
                    style=item.tape.style,
                )
                for tid, item in self._tape_items.items()
                if self._tape_page.get(tid) == pid
            ]
            meta = DrawingPage(
                page_id=pid,
                type=pi.page.type,
                pdf_path=pi.page.pdf_path,
                pdf_page_index=pi.page.pdf_page_index,
                width=pi.page.width,
                height=pi.page.height,
                background=pi.page.background,
                background_color=None if pi.is_pdf else pi.page.background_color,
                grid_spacing=None if pi.is_pdf else pi.page.grid_spacing,
                strokes=[],
                images=page_images,
                tapes=page_tapes,
            )
            out.append((meta, stroke_dicts))
        return out

    @property
    def has_active_stroke(self) -> bool:
        """Retorna True enquanto houver um traço ativo sendo desenhado na tela."""
        return self._current is not None

    def page_id_at(self, index: int) -> str:
        if not self._pages:
            self._ensure_default_page()
        idx = max(0, min(int(index), len(self._pages) - 1))
        return self._pages[idx].page_id

    def current_page_item(self) -> PageItem | None:
        if not self._pages:
            return None
        idx = self.current_page_index
        if 0 <= idx < len(self._pages):
            return self._pages[idx]
        return self._pages[0]

    def page_stroke_count(self, page_id: str) -> int:
        return len(self._page_strokes.get(page_id, ()))

    def page_image_count(self, page_id: str) -> int:
        return sum(1 for pid in self._image_page.values() if pid == page_id)

    def page_tape_count(self, page_id: str) -> int:
        return sum(1 for pid in self._tape_page.values() if pid == page_id)

    def collect_all_annotations(
        self,
        *,
        include_images: bool = False,
    ) -> tuple[
        list[tuple[str, Stroke]],
        list[tuple[str, OcclusionTape]],
        list[tuple[str, DrawingImage]],
        int,
    ]:
        """Coleta `(strokes, tapes, images, pages_affected)` de todas as páginas sem mutar o canvas."""
        strokes_out: list[tuple[str, Stroke]] = []
        tapes_out: list[tuple[str, OcclusionTape]] = []
        images_out: list[tuple[str, DrawingImage]] = []
        affected_pages: set[str] = set()
        fallback = self.page_id_at(0) if self._pages else "page-1"

        for pi in self._pages:
            pid = pi.page_id
            for st_item in self._page_stroke_items(pid):
                strokes_out.append((pid, st_item.stroke))
                affected_pages.add(pid)
        for tid, tp_item in self._tape_items.items():
            pid = self._tape_page.get(tid, fallback)
            tapes_out.append((pid, tp_item.tape))
            affected_pages.add(pid)
        if include_images:
            for iid, img_item in self._image_items.items():
                pid = self._image_page.get(iid, fallback)
                images_out.append((pid, img_item.image))
                affected_pages.add(pid)
        return (strokes_out, tapes_out, images_out, len(affected_pages))

    def set_page_size(self, page_id: str, width: float, height: float) -> bool:
        """Redimensiona uma página em branco (`blank`) e realinha o caderno."""
        pi = self._pages_by_id.get(page_id)
        if pi is None or pi.is_pdf:
            return False
        pi.set_size(width, height)
        self._relayout_pages()
        self.resetCachedContent()
        self.viewport().update()
        return True

    def stroke_page_id(self, stroke_id: str) -> str:
        return self._stroke_page.get(stroke_id) or self.page_id_at(0)

    def image_page_id(self, image_id: str) -> str:
        return self._image_page.get(image_id) or self.page_id_at(0)

    def tape_page_id(self, tape_id: str) -> str:
        return self._tape_page.get(tape_id) or self.page_id_at(0)

    @property
    def last_erased_pages(self) -> dict[str, str]:
        return dict(self._last_erased_pages)

    @property
    def last_erased_tape_pages(self) -> dict[str, str]:
        return dict(self._last_erased_tape_pages)

    @property
    def last_removed_image_page(self) -> str | None:
        return self._last_removed_image_page

    @property
    def read_only(self) -> bool:
        return self._read_only

    def set_read_only(self, read_only: bool) -> None:
        next_val = bool(read_only)
        if next_val == self._read_only:
            return
        self._read_only = next_val
        if next_val:
            if (
                self._current is not None
                or self._erasing
                or self._panning
                or self._img_drag_mode is not None
                or self._lasso_drag_mode is not None
            ):
                self._end_interaction()
            self._mouse_drawing = False
            if self._laser_active:
                self.end_laser()
            self._cancel_lasso_path()
            self.clear_stroke_selection()
            self._cancel_insert_space()
            self._cancel_tape_drag()
            self.select_image(None)
            self._tool = TOOL_HAND
            self._apply_cursor()

    @property
    def tool(self) -> str:
        return self._tool

    @property
    def shape_kind(self) -> str:
        return self._shape_kind

    @property
    def is_shape_preview_active(self) -> bool:
        return self._shape_preview is not None

    @property
    def tape_width(self) -> float:
        return self._tape_width

    def set_tape_width(self, width: float) -> None:
        self._tape_width = normalize_tape_width(width)

    @property
    def tape_color(self) -> str:
        return self._tape_color

    def set_tape_color(self, color: str) -> None:
        self._tape_color = normalize_tape_color(color)

    @property
    def is_tape_preview_active(self) -> bool:
        return self._tape_preview is not None

    @property
    def tape_count(self) -> int:
        return len(self._tape_items)

    def tapes(self) -> list[OcclusionTape]:
        return [item.tape for item in self._tape_items.values()]

    def set_shape_kind(self, kind: str) -> None:
        if kind not in ALL_SHAPE_KINDS:
            return
        if kind != self._shape_kind:
            self._cancel_shape_drag()
            self._shape_kind = kind
            if self._tool == TOOL_SHAPE:
                self._apply_cursor()

    def set_tool(self, tool: str) -> None:
        if self._read_only and tool != TOOL_HAND:
            return
        if tool in (
            TOOL_PEN,
            TOOL_CHALK,
            TOOL_ERASER,
            TOOL_SHAPE,
            TOOL_TAPE,
            TOOL_SELECT,
            TOOL_HAND,
            TOOL_LASSO,
            TOOL_INSERT_SPACE,
            TOOL_LASER,
        ):
            if tool != self._tool:
                if (
                    self._current is not None
                    or self._shape_preview is not None
                    or self._tape_preview is not None
                    or self._erasing
                    or self._panning
                    or self._img_drag_mode is not None
                    or self._lasso_drag_mode is not None
                ):
                    self._end_interaction()
                self._chalk_sound.mute_immediately()
                self._mouse_drawing = False
            if tool != TOOL_SHAPE:
                self._cancel_shape_drag()
            if tool != TOOL_TAPE:
                self._cancel_tape_drag()
            if tool != TOOL_LASER and self._laser_active:
                self.end_laser()
            if tool != TOOL_LASSO:
                self._cancel_lasso_path()
                self.clear_stroke_selection()
            if tool != TOOL_INSERT_SPACE:
                self._cancel_insert_space()
            self._tool = tool
            if tool == TOOL_CHALK:
                self._highlighter = False
                self._width = self._chalk_settings.espessura
                if self._chalk_sound.enabled:
                    self._chalk_sound.preload()
            elif tool == TOOL_SHAPE:
                self._highlighter = False
                self._width = self._pen_settings.espessura
            elif tool == TOOL_PEN and not self._highlighter:
                self._width = self._pen_settings.espessura
            if tool != TOOL_SELECT:
                self.select_image(None)
            self._apply_cursor()

    def set_base_dir(self, base_dir: Path | None) -> None:
        if base_dir != self._base_dir:
            self._base_dir = base_dir
            for pi in self._pages:
                pi.set_base_dir(base_dir)

    @property
    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        self._color = color
        self._refresh_dot_cursor()

    @property
    def pen_width(self) -> float:
        return self._width

    @property
    def is_highlighter(self) -> bool:
        return self._highlighter

    def set_pen(self, width: float, highlighter: bool) -> None:
        self._width = float(width)
        self._highlighter = bool(highlighter)
        if not self._highlighter:
            self._pen_settings = PenSettings(
                espessura=self._width,
                sensibilidade_pressao=self._pen_settings.sensibilidade_pressao,
                curva_gamma=self._pen_settings.curva_gamma,
                suavizacao=self._pen_settings.suavizacao,
                ajuste_formas=self._pen_settings.ajuste_formas,
                riscar_apagar=self._pen_settings.riscar_apagar,
                botao_borracha=self._pen_settings.botao_borracha,
            ).clamped()
        self._refresh_ring_cursor()

    @property
    def pen_settings(self) -> PenSettings:
        return self._pen_settings

    def set_pen_settings(self, settings: PenSettings) -> None:
        c = settings.clamped()
        self._pen_settings = PenSettings(
            espessura=c.espessura,
            sensibilidade_pressao=c.sensibilidade_pressao,
            curva_gamma=c.curva_gamma,
            suavizacao=c.suavizacao,
            ajuste_formas=c.ajuste_formas,
            riscar_apagar=c.riscar_apagar,
            botao_borracha=c.botao_borracha,
            brush=BRUSH_PEN,
        ).clamped()
        if self._tool == TOOL_PEN and not self._highlighter:
            self._width = self._pen_settings.espessura
        self._refresh_ring_cursor()

    @property
    def chalk_settings(self) -> PenSettings:
        return self._chalk_settings

    def set_chalk_settings(self, settings: PenSettings) -> None:
        c = settings.clamped()
        self._chalk_settings = PenSettings(
            espessura=c.espessura,
            sensibilidade_pressao=c.sensibilidade_pressao,
            curva_gamma=c.curva_gamma,
            suavizacao=c.suavizacao,
            ajuste_formas=c.ajuste_formas,
            riscar_apagar=c.riscar_apagar,
            botao_borracha=c.botao_borracha,
            brush=BRUSH_CHALK,
        ).clamped()
        if self._tool == TOOL_CHALK:
            self._width = self._chalk_settings.espessura
        self._refresh_ring_cursor()

    def _active_drawing_settings(self) -> PenSettings:
        if self._tool == TOOL_CHALK:
            return self._chalk_settings
        return self._pen_settings

    @property
    def brush_style(self) -> str:
        return BRUSH_CHALK if self._tool == TOOL_CHALK else BRUSH_PEN

    def set_brush_style(self, brush: str) -> None:
        norm = normalize_brush_style(brush)
        if norm == BRUSH_CHALK:
            self.set_tool(TOOL_CHALK)
        else:
            self.set_tool(TOOL_PEN)

    @property
    def chalk_sound_engine(self) -> ChalkSoundEngine:
        return self._chalk_sound

    @property
    def chalk_sound_enabled(self) -> bool:
        return self._chalk_sound.enabled

    def set_chalk_sound_enabled(self, enabled: bool) -> None:
        self._chalk_sound.set_enabled(enabled)

    @property
    def chalk_sound_volume(self) -> int:
        return self._chalk_sound.volume

    def set_chalk_sound_volume(self, volume: int) -> None:
        self._chalk_sound.set_volume(volume)

    @property
    def background(self) -> str:
        return self._background

    def set_background(self, background: str) -> None:
        if background in BACKGROUNDS and background != self._background:
            self._background = background
            for pi in self._pages:
                pi.set_default_background(background)
            self.resetCachedContent()
            self.viewport().update()

    @property
    def background_color(self) -> str | None:
        return self._background_color

    def set_background_color(self, bg_color: str | None) -> None:
        """Define a cor de fundo das páginas em branco/pautadas (None = seguir tema)."""
        norm = normalize_background_color(bg_color)
        self._background_color = norm
        for pi in self._pages:
            pi.set_default_background_color(norm)
        self._sync_stroke_surfaces()
        self._refresh_dot_cursor()
        self.resetCachedContent()
        self.viewport().update()

    @property
    def grid_spacing(self) -> int:
        return self._grid_spacing

    def set_grid_spacing(self, spacing: int) -> None:
        """Define o espaçamento (em px lógicos) das linhas/grade/pontilhado e repinta o canvas."""
        norm = normalize_grid_spacing(spacing)
        self._grid_spacing = norm
        for pi in self._pages:
            pi.set_default_grid_spacing(norm)
        self.resetCachedContent()
        self.viewport().update()

    def set_theme(self, p: Palette) -> None:
        dark = p.name == DARK
        blue = p.name == BLUE
        self._dark = dark
        self._paper = PAPER_DARK_DEFAULT if dark else PAPER_LIGHT_DEFAULT
        if dark:
            self._gutter = CANVAS_DESK_DARK
        elif blue:
            self._gutter = CANVAS_DESK_BLUE
        else:
            self._gutter = CANVAS_DESK_LIGHT
        self._grid = "#313744" if dark else "#d6d5d0"
        self._accent = p.accent
        self._input_bg = p.input_bg
        self._muted = p.muted
        for pi in self._pages:
            pi.set_theme_colors(dark, self._paper, self._grid, self._muted)
        self._sync_stroke_surfaces()
        for img_item in self._image_items.values():
            img_item.set_theme_colors(p.accent, self._grid, p.input_bg, p.muted)
        if self._lasso_path_item is not None:
            self._lasso_path_item.set_accent(p.accent)
        if self._selection_box is not None:
            self._selection_box.set_theme_colors(p.accent, p.input_bg)
        if self._space_guide is not None:
            self._space_guide.set_accent(p.accent)
        self._refresh_dot_cursor()
        self.resetCachedContent()
        self.viewport().update()

    def _maybe_grow_single_blank_page(self, pi: PageItem, local_bottom: float) -> None:
        """Em caderno de página única em branco, expande a altura suavemente ao escrever para baixo."""
        if self.is_infinite:
            self._update_scene_rect()
            return
        if len(self._pages) == 1 and not pi.is_pdf and local_bottom + 120.0 > pi.page.height:
            pi.set_height(max(pi.page.height + 600.0, local_bottom + 240.0))
            if not self._batch_loading:
                self._relayout_pages()

    def add_stroke(self, stroke: Stroke, page_id: str | None = None) -> StrokeItem:
        """Insere um traço já pronto na página especificada (carregamento, desfazer/refazer). Não emite sinais."""
        pi = self._page_item_for(page_id)
        prev_pid = self._stroke_page.get(stroke.id)
        if prev_pid is not None and prev_pid != pi.page_id:
            prev_set = self._page_strokes.get(prev_pid)
            if prev_set is not None:
                prev_set.discard(stroke.id)
        item = StrokeItem(stroke, pi.is_dark_surface(), parent=pi, page_id=pi.page_id)
        item.finalize()
        self._stroke_seq += 1
        item._order = self._stroke_seq
        self._items[stroke.id] = item
        self._stroke_page[stroke.id] = pi.page_id
        self._page_strokes.setdefault(pi.page_id, set()).add(stroke.id)
        if stroke.points:
            self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())
        return item

    def remove_stroke(self, stroke_id: str) -> Stroke | None:
        item = self._items.pop(stroke_id, None)
        pid = self._stroke_page.pop(stroke_id, None)
        if pid is not None:
            page_set = self._page_strokes.get(pid)
            if page_set is not None:
                page_set.discard(stroke_id)
        if item is None:
            return None
        if self._pulse_item is item:
            self._stop_snap_pulse()
        self._scene.removeItem(item)
        if stroke_id in self._selected_stroke_ids:
            self._selected_stroke_ids = [sid for sid in self._selected_stroke_ids if sid != stroke_id]
            self._refresh_selection_box()
        return item.stroke

    def strokes(self) -> list[Stroke]:
        return [item.stroke for item in self._items.values()]

    @property
    def stroke_count(self) -> int:
        return len(self._items)

    def _load_pixmap(self, src: str) -> QPixmap:
        candidate = resolve_portable_path(src, base_dir=self._base_dir)
        if candidate is not None and candidate.is_file():
            return QPixmap(str(candidate))
        return QPixmap()

    def add_image(
        self,
        image: DrawingImage,
        pixmap: QPixmap | None = None,
        select: bool = False,
        page_id: str | None = None,
    ) -> CanvasImageItem:
        """Insere uma imagem já pronta na página especificada (carregamento, desfazer/refazer). Não emite sinais."""
        pi = self._page_item_for(page_id)
        pm = pixmap if pixmap is not None else self._load_pixmap(image.src)
        item = CanvasImageItem(image, pm, parent=pi, page_id=pi.page_id)
        item.set_theme_colors(self._accent, self._grid, self._input_bg, self._muted)
        self._image_items[image.id] = item
        self._image_page[image.id] = pi.page_id
        self._maybe_grow_single_blank_page(pi, item.rect().bottom())
        if select:
            self.select_image(image.id)
        return item

    def insert_image(
        self,
        image: DrawingImage,
        pixmap: QPixmap | None = None,
        page_id: str | None = None,
    ) -> CanvasImageItem:
        """Insere e seleciona uma nova imagem no canvas, emitindo `imageAdded`."""
        item = self.add_image(image, pixmap=pixmap, select=True, page_id=page_id)
        self.imageAdded.emit(image)
        return item

    def remove_image(self, image_id: str) -> DrawingImage | None:
        item = self._image_items.pop(image_id, None)
        prev_page = self._image_page.pop(image_id, None)
        if item is None:
            return None
        self._last_removed_image_page = prev_page
        if self._selected_image_id == image_id:
            self._selected_image_id = None
        self._scene.removeItem(item)
        return item.image

    def set_image_geometry(self, image_id: str, rect: tuple[float, float, float, float]) -> None:
        item = self._image_items.get(image_id)
        if item is None:
            return
        x, y, w, h = rect
        item.set_rect(QRectF(x, y, w, h))
        pid = self._image_page.get(image_id)
        pi = self._pages_by_id.get(pid) if pid else None
        if pi is not None:
            self._maybe_grow_single_blank_page(pi, item.rect().bottom())

    def images(self) -> list[DrawingImage]:
        return [item.image for item in self._image_items.values()]

    @property
    def image_count(self) -> int:
        return len(self._image_items)

    @property
    def selected_image_id(self) -> str | None:
        return self._selected_image_id

    def select_image(self, image_id: str | None) -> None:
        if image_id == self._selected_image_id:
            return
        if self._selected_image_id is not None:
            prev = self._image_items.get(self._selected_image_id)
            if prev is not None:
                prev.set_selected(False)
        self._selected_image_id = image_id if (image_id in self._image_items) else None
        if self._selected_image_id is not None:
            self._image_items[self._selected_image_id].set_selected(True)

    def delete_selected_image(self) -> DrawingImage | None:
        if self._selected_image_id is None:
            return None
        removed = self.remove_image(self._selected_image_id)
        if removed is not None:
            self.imageRemoved.emit(removed)
        return removed

    def visible_center_scene(self) -> QPointF:
        vp = self.viewport()
        center = self._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        if self.is_infinite:
            return center
        return QPointF(min(max(center.x(), 0.0), PAGE_WIDTH), max(center.y(), 0.0))

    def scene_pos_to_page_local(self, scene_pos: QPointF) -> tuple[str, QPointF, float, float]:
        """Converte uma coordenada de cena para `(page_id, pos_local, page_w, page_h)`."""
        pi = self.page_for_scene_pos(scene_pos)
        local = pi.mapFromScene(scene_pos)
        if not self.is_infinite:
            local = self._clamp_to_page(local, pi.page.width, pi.page.height)
        return pi.page_id, local, pi.page.width, pi.page.height

    def clear_strokes(self, reset_pages: bool = True) -> None:
        had_selection = bool(self._selected_stroke_ids)
        self._hold_timer.stop()
        self._stop_snap_pulse()
        self.clear_laser()
        self._lasso_path_item = None
        self._lasso_page = None
        self._selected_stroke_ids = []
        self._selection_page_id = None
        self._selection_box = None
        self._lasso_drag_mode = None
        self._lasso_drag_orig_box = None
        self._lasso_drag_orig_points.clear()
        self._lasso_drag_delta = QPointF()
        self._lasso_drag_scale = None
        self._space_guide = None
        self._space_page = None
        self._space_start_y = 0.0
        self._space_delta_y = 0.0
        self._space_affected_ids = []
        self._space_min_top = 0.0
        self._space_max_bottom = 0.0
        self._current = None
        self._active_page = None
        self._one_euro = None
        self._width_modulator = None
        self._raw_points = []
        self._hold_anchor_vp = None
        self._last_local_pos = None
        self._snapped_shape = None
        self._snap_grab_pos = None
        self._selected_image_id = None
        self._img_drag_mode = None
        self._img_drag_orig_rect = None
        self._scene.clear()
        self._search_highlight_items.clear()
        self._pdf_sel_highlight_items.clear()
        self._pdf_sel_rubberband = None
        self._pdf_sel_dragging = False
        self._pdf_sel_page = None
        self._pdf_sel_text = ""
        self._pdf_sel_page_index = None
        self._pdf_sel_norm_rects = []
        self._pages.clear()
        self._pages_by_id.clear()
        self._items.clear()
        self._stroke_page.clear()
        self._page_strokes.clear()
        self._stroke_seq = 0
        self._image_items.clear()
        self._image_page.clear()
        self._tape_items.clear()
        self._tape_page.clear()
        self._tape_preview = None
        self._tape_page_drag = None
        self._tape_origin = None
        self._tape_current = None
        self._last_erased_pages.clear()
        self._last_erased_tape_pages.clear()
        self._last_removed_image_page = None
        self._content_bottom = 0.0
        self._pdf_cache.close_all()
        if reset_pages:
            self._mode = MODE_PAGED
            self._ensure_default_page()
        else:
            self._update_scene_rect()
        if had_selection:
            self.strokeSelectionChanged.emit(False)

    def cleanup(self) -> None:
        """Libera timers, overlays, itens da cena e cache de PDF de forma determinística."""
        self._hold_timer.stop()
        self._pulse_timer.stop()
        self._laser_hold_timer.stop()
        self._laser_timer.stop()
        self._chalk_sound.mute_immediately()
        self.clear_strokes(reset_pages=False)

    def closeEvent(self, event) -> None:
        self.cleanup()
        super().closeEvent(event)

    def load_document(self, doc: Drawing) -> None:
        """Carrega um caderno `Drawing` multipágina em lote, evitando repaints intermediários."""
        vp = self.viewport()
        self._batch_loading = True
        self.blockSignals(True)
        self._scene.blockSignals(True)
        self._scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setUpdatesEnabled(False)
        if vp is not None:
            vp.setUpdatesEnabled(False)
        try:
            self.clear_strokes(reset_pages=False)
            self._background = doc.background if doc.background in BACKGROUNDS else DEFAULT_BACKGROUND
            self._background_color = normalize_background_color(doc.background_color)
            self._grid_spacing = normalize_grid_spacing(doc.grid_spacing)
            pages = doc.pages if doc.pages else [
                DrawingPage(
                    page_id="page-1",
                    type=PAGE_TYPE_BLANK,
                    width=PAGE_WIDTH,
                    height=DEFAULT_BLANK_PAGE_HEIGHT,
                    background_color=self._background_color,
                    strokes=list(doc.strokes),
                    images=list(doc.images),
                    tapes=list(doc.tapes),
                )
            ]
            self._mode = (
                MODE_INFINITE
                if (doc.mode == MODE_INFINITE and len(pages) == 1 and pages[0].type != PAGE_TYPE_PDF)
                else MODE_PAGED
            )
            # Se o documento não tiver background_color no topo mas a 1ª página blank tiver, adota como padrão do caderno
            if self._background_color is None:
                for page in pages:
                    if page.type != PAGE_TYPE_PDF and page.background_color:
                        self._background_color = normalize_background_color(page.background_color)
                        break
            for page in pages:
                meta = DrawingPage(
                    page_id=page.page_id,
                    type=page.type,
                    pdf_path=page.pdf_path,
                    pdf_page_index=page.pdf_page_index,
                    width=page.width,
                    height=page.height,
                    background=page.background,
                    background_color=None if page.type == PAGE_TYPE_PDF else normalize_background_color(page.background_color),
                    grid_spacing=(
                        None
                        if (page.type == PAGE_TYPE_PDF or page.grid_spacing is None)
                        else normalize_grid_spacing(page.grid_spacing)
                    ),
                )
                pi = self._make_page_item(meta)
                self._scene.addItem(pi)
                self._pages.append(pi)
                self._pages_by_id[meta.page_id] = pi
                self._page_strokes.setdefault(meta.page_id, set())
                for img in page.images:
                    self.add_image(img, page_id=meta.page_id)
                for st in page.strokes:
                    self.add_stroke(st, page_id=meta.page_id)
                for tp in page.tapes:
                    self.add_tape(tp, page_id=meta.page_id)
            self._relayout_pages()
        finally:
            self._batch_loading = False
            self._scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.BspTreeIndex)
            self._scene.blockSignals(False)
            self.blockSignals(False)
            if not self.uses_opengl:
                self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
            if vp is not None:
                vp.setUpdatesEnabled(True)
            self.setUpdatesEnabled(True)
        self.resetCachedContent()
        if vp is not None:
            vp.update()

    def _clear_transient_overlays(self) -> None:
        """Limpa seleções, overlays e timers transitórios sem destruir os itens da cena."""
        self._hold_timer.stop()
        self._stop_snap_pulse()
        self.clear_laser()
        self.clear_search_highlights()
        self.clear_pdf_text_selection()
        self._cancel_shape_drag()
        self._cancel_tape_drag()
        if self._selected_stroke_ids or self._selection_box is not None or self._lasso_path_item is not None:
            self.clear_stroke_selection()
        if self._space_guide is not None:
            if self._space_guide.scene() is self._scene:
                self._scene.removeItem(self._space_guide)
            self._space_guide = None
        if self._current is not None and self._current.scene() is self._scene:
            self._scene.removeItem(self._current)
        self._current = None
        self._active_page = None
        self._one_euro = None
        self._width_modulator = None
        self._raw_points = []
        self._hold_anchor_vp = None
        self._last_local_pos = None
        self._snapped_shape = None
        self._snap_grab_pos = None
        self._selected_image_id = None
        self._img_drag_mode = None
        self._img_drag_orig_rect = None
        self._space_page = None
        self._space_affected_ids = []

    def detach_scene_snapshot(self) -> CanvasSceneSnapshot:
        """Destaca a cena atual já hidratada em O(1) para reuso no cache LRU de abas."""
        self._clear_transient_overlays()
        hbar = self.horizontalScrollBar()
        vbar = self.verticalScrollBar()
        snap = CanvasSceneSnapshot(
            scene=self._scene,
            pages=self._pages,
            pages_by_id=self._pages_by_id,
            items=self._items,
            stroke_page=self._stroke_page,
            page_strokes=self._page_strokes,
            image_items=self._image_items,
            image_page=self._image_page,
            tape_items=self._tape_items,
            tape_page=self._tape_page,
            stroke_seq=self._stroke_seq,
            background=self._background,
            background_color=self._background_color,
            grid_spacing=self._grid_spacing,
            mode=self._mode,
            base_dir=self._base_dir,
            content_bottom=self._content_bottom,
            zoom_scale=float(self.scale_factor),
            manual_zoom=bool(self._manual_zoom),
            h_scroll=int(hbar.value()) if hbar is not None else 0,
            v_scroll=int(vbar.value()) if vbar is not None else 0,
            center_scene=self.visible_center_scene() if self._mode == MODE_INFINITE else None,
            current_page_index=int(self.current_page_index) if self._pages else 0,
        )
        self._scene = QGraphicsScene(self)
        self._scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.BspTreeIndex)
        self.setScene(self._scene)
        self._pages = []
        self._pages_by_id = {}
        self._items = {}
        self._stroke_page = {}
        self._page_strokes = {}
        self._image_items = {}
        self._image_page = {}
        self._tape_items = {}
        self._tape_page = {}
        self._stroke_seq = 0
        self._last_erased_pages.clear()
        self._last_erased_tape_pages.clear()
        self._last_removed_image_page = None
        self._content_bottom = 0.0
        return snap

    def restore_scene_snapshot(self, snap: CanvasSceneSnapshot) -> None:
        """Restaura uma cena previamente hidratada em O(1), preservando zoom e scroll."""
        vp = self.viewport()
        self.blockSignals(True)
        self.setUpdatesEnabled(False)
        if vp is not None:
            vp.setUpdatesEnabled(False)
        try:
            self._clear_transient_overlays()
            old_scene = self._scene
            old_scene.clear()

            snap.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.BspTreeIndex)
            self._scene = snap.scene
            self.setScene(self._scene)
            old_scene.setParent(None)
            old_scene.deleteLater()

            self._pages = snap.pages
            self._pages_by_id = snap.pages_by_id
            self._items = snap.items
            self._stroke_page = snap.stroke_page
            self._page_strokes = snap.page_strokes
            self._image_items = snap.image_items
            self._image_page = snap.image_page
            self._tape_items = snap.tape_items
            self._tape_page = snap.tape_page
            self._stroke_seq = snap.stroke_seq
            self._background = snap.background
            self._background_color = snap.background_color
            self._grid_spacing = snap.grid_spacing
            self._mode = snap.mode
            self._base_dir = snap.base_dir
            self._content_bottom = snap.content_bottom
            self._manual_zoom = snap.manual_zoom
            self._last_erased_pages.clear()
            self._last_erased_tape_pages.clear()
            self._last_removed_image_page = None

            self.set_zoom_scale(snap.zoom_scale)
            if snap.mode == MODE_INFINITE and snap.center_scene is not None:
                self.centerOn(snap.center_scene)
            else:
                hbar = self.horizontalScrollBar()
                vbar = self.verticalScrollBar()
                if hbar is not None:
                    hbar.setValue(snap.h_scroll)
                if vbar is not None:
                    vbar.setValue(snap.v_scroll)
        finally:
            self._scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.BspTreeIndex)
            self._scene.blockSignals(False)
            self.blockSignals(False)
            if not self.uses_opengl:
                self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
            if vp is not None:
                vp.setUpdatesEnabled(True)
            self.setUpdatesEnabled(True)
        self.resetCachedContent()
        if vp is not None:
            vp.update()

    @staticmethod
    def dispose_scene_snapshot(snap: CanvasSceneSnapshot) -> None:
        """Libera explicitamente a cena de uma entrada removida do cache LRU."""
        try:
            snap.scene.clear()
            snap.scene.setParent(None)
            snap.scene.deleteLater()
        except RuntimeError:
            pass

    def load(
        self,
        strokes: list[Stroke],
        background: str,
        images: list[DrawingImage] | None = None,
    ) -> None:
        bg = background if background in BACKGROUNDS else DEFAULT_BACKGROUND
        doc = Drawing(
            strokes=list(strokes),
            background=bg,
            images=list(images or []),
            pages=[
                DrawingPage(
                    page_id="page-1",
                    type=PAGE_TYPE_BLANK,
                    width=PAGE_WIDTH,
                    height=DEFAULT_BLANK_PAGE_HEIGHT,
                    strokes=list(strokes),
                    images=list(images or []),
                )
            ],
        )
        self.load_document(doc)

    # ------------------------------------------------------------------ #
    # Desenho, Draw-and-Hold e borracha                                  #
    # ------------------------------------------------------------------ #

    def _effective_pressure(self, raw_pressure: float) -> float:
        if self._highlighter:
            return 1.0
        return apply_pressure_curve(
            raw_pressure,
            self._pen_settings.sensibilidade_pressao,
            self._pen_settings.curva_gamma,
        )

    def _start_snap_pulse(self, item: StrokeItem) -> None:
        self._stop_snap_pulse()
        self._pulse_item = item
        self._pulse_started_ts = time.monotonic()
        item.set_snap_pulse(1.0, self._accent)
        self._pulse_timer.start()

    def _stop_snap_pulse(self) -> None:
        self._pulse_timer.stop()
        if self._pulse_item is not None:
            item = self._pulse_item
            self._pulse_item = None
            try:
                item.set_snap_pulse(0.0)
                if item is not self._current and item.stroke.id in self._items:
                    item.finalize()
            except RuntimeError:
                pass

    def _tick_snap_pulse(self) -> None:
        item = self._pulse_item
        if item is None:
            self._pulse_timer.stop()
            return
        elapsed_ms = (time.monotonic() - self._pulse_started_ts) * 1000.0
        if elapsed_ms >= SNAP_PULSE_DURATION_MS:
            self._stop_snap_pulse()
            return
        alpha = max(0.0, 1.0 - elapsed_ms / SNAP_PULSE_DURATION_MS)
        item.set_snap_pulse(alpha, self._accent)

    def _on_hold_timeout(self) -> None:
        item = self._current
        allow_snap = self._active_drawing_settings().ajuste_formas or self._tool == TOOL_SHAPE
        if item is None or self._snapped_shape is not None or not allow_snap:
            return
        source_points = self._raw_points if len(self._raw_points) >= 2 else item.stroke.points
        shape = recognize_shape(source_points)
        if shape is None:
            return
        self._snapped_shape = shape
        if self._last_local_pos is not None:
            self._snap_grab_pos = (self._last_local_pos.x(), self._last_local_pos.y())
        else:
            last_pt = item.stroke.points[-1]
            self._snap_grab_pos = (last_pt[0], last_pt[1])
        item.rebuild_from_points(shape.to_points())
        if self._active_page is not None:
            self._maybe_grow_single_blank_page(self._active_page, item.boundingRect().bottom())
        self._start_snap_pulse(item)
        self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)
        self.shapeSnapped.emit(shape.kind)

    @property
    def is_shape_snapped(self) -> bool:
        return self._snapped_shape is not None

    def _scribble_hits(self, item: StrokeItem) -> list[StrokeItem]:
        """Retorna os traços existentes (caneta ou marca-texto) cuja geometria intersecta o rabisco."""
        margin = max(3.5, SCRIBBLE_ERASE_MARGIN_PX / max(self.scale_factor, 1e-6))
        stroker = QPainterPathStroker()
        stroker.setWidth(margin * 2.0)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        area = item.mapToScene(stroker.createStroke(item._poly))
        hits = self._scene.items(
            area, Qt.ItemSelectionMode.IntersectsItemShape, Qt.SortOrder.DescendingOrder, QTransform()
        )
        return [
            hit for hit in hits
            if isinstance(hit, StrokeItem) and hit is not item and hit.stroke.id in self._items
        ]

    def _try_scribble_erase(self, item: StrokeItem) -> bool:
        """Detecta Scribble-to-Erase ao soltar a caneta/giz, descarta o rabisco e apaga os traços intersectados."""
        active_settings = self._chalk_settings if item.stroke.is_chalk else self._pen_settings
        if (
            not active_settings.riscar_apagar
            or item.stroke.highlighter
            or self._snapped_shape is not None
            or not self._items
        ):
            return False
        duration = max(0.0, time.monotonic() - self._stroke_started_ts)
        if not is_scribble_erase(item.stroke.points, duration_s=duration):
            return False
        hits = self._scribble_hits(item)
        if not hits:
            return False

        self._hold_timer.stop()
        if self._pulse_item is item:
            self._stop_snap_pulse()
        self._scene.removeItem(item)
        self._current = None
        self._active_page = None
        self._one_euro = None
        self._width_modulator = None
        self._raw_points = []
        self._hold_anchor_vp = None

        removed: list[Stroke] = []
        erased_pages: dict[str, str] = {}
        for hit in hits:
            pid = self._stroke_page.get(hit.stroke.id) or hit.page_id or self.page_id_at(0)
            stroke = self.remove_stroke(hit.stroke.id)
            if stroke is not None:
                removed.append(stroke)
                erased_pages[stroke.id] = pid
        if not removed:
            return False

        self._last_erased_pages = erased_pages
        self.strokesErased.emit(removed)
        return True

    def _scene_to_active_local(self, scene_pos: QPointF, page_item: PageItem) -> QPointF:
        local = page_item.mapFromScene(scene_pos)
        if self.is_infinite:
            return local
        max_h = None if (len(self._pages) == 1 and not page_item.is_pdf) else page_item.page.height
        return self._clamp_to_page(local, page_item.page.width, max_h)

    def begin_stroke(
        self,
        scene_pos: QPointF,
        pressure: float,
        viewport_pos: QPointF | None = None,
        timestamp: float | None = None,
    ) -> None:
        if self._read_only:
            return
        self._hold_timer.stop()
        self._snapped_shape = None
        self._snap_grab_pos = None
        now = time.monotonic() if timestamp is None else float(timestamp)
        self._stroke_started_ts = now
        pi = self.page_for_scene_pos(scene_pos)
        self._active_page = pi
        local_pos = self._scene_to_active_local(scene_pos, pi)
        is_chalk = self._tool == TOOL_CHALK
        active_settings = self._active_drawing_settings()
        highlighter = False if is_chalk else self._highlighter
        stroke_width = self._chalk_settings.espessura if is_chalk else self._width
        brush = BRUSH_CHALK if is_chalk else DEFAULT_BRUSH_STYLE
        stroke = Stroke(new_stroke_id(), self._color, stroke_width, highlighter, [], brush=brush)
        item = StrokeItem(stroke, pi.is_dark_surface(), parent=pi, page_id=pi.page_id)
        raw_x, raw_y = local_pos.x(), local_pos.y()
        self._chalk_audio_last_pos = (raw_x, raw_y)
        self._chalk_audio_last_ts = now
        self._chalk_audio_speed = 0.0
        self._width_modulator = StrokeWidthModulator(
            sensitivity=active_settings.sensibilidade_pressao,
            curva_gamma=active_settings.curva_gamma,
            highlighter=highlighter,
        )
        eff_p = self._width_modulator.update(raw_x, raw_y, pressure, now)
        self._raw_points = [(raw_x, raw_y, eff_p)]
        self._one_euro = OneEuroStrokeFilter.from_smoothing(active_settings.suavizacao)
        fx, fy, fp = self._one_euro.filter(raw_x, raw_y, eff_p, now)
        self._last_local_pos = QPointF(raw_x, raw_y)
        self._hold_anchor_vp = QPointF(viewport_pos) if viewport_pos is not None else QPointF(raw_x, raw_y)
        item.add_point(fx, fy, fp)
        self._current = item
        if is_chalk:
            self._chalk_sound.start_stroke(eff_p)
        if active_settings.ajuste_formas or self._tool == TOOL_SHAPE:
            self._hold_timer.start()

    def _update_chalk_stroke_audio(self, raw_x: float, raw_y: float, pressure: float, now: float) -> None:
        if self._chalk_audio_last_pos is None or self._chalk_audio_last_ts is None:
            self._chalk_audio_last_pos = (raw_x, raw_y)
            self._chalk_audio_last_ts = now
            self._chalk_audio_speed = 0.0
            return
        dt = max(0.003, min(0.25, now - self._chalk_audio_last_ts))
        dist = math.hypot(raw_x - self._chalk_audio_last_pos[0], raw_y - self._chalk_audio_last_pos[1])
        inst_speed = dist / dt
        alpha = 1.0 - math.exp(-dt / 0.025)
        self._chalk_audio_speed = alpha * inst_speed + (1.0 - alpha) * self._chalk_audio_speed
        self._chalk_audio_last_pos = (raw_x, raw_y)
        self._chalk_audio_last_ts = now
        self._chalk_sound.update_motion(self._chalk_audio_speed, pressure)

    def extend_stroke(
        self,
        scene_pos: QPointF,
        pressure: float,
        viewport_pos: QPointF | None = None,
        timestamp: float | None = None,
    ) -> None:
        item = self._current
        pi = self._active_page
        if item is None or pi is None:
            return
        local_pos = self._scene_to_active_local(scene_pos, pi)

        # Modo Shape Snap ativo: arraste redimensiona/rotaciona ou move a extremidade da reta
        if self._snapped_shape is not None:
            self._chalk_sound.stop()
            updated = self._snapped_shape.with_drag((local_pos.x(), local_pos.y()), self._snap_grab_pos)
            item.rebuild_from_points(updated.to_points())
            self._last_local_pos = QPointF(local_pos)
            self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())
            return

        now = time.monotonic() if timestamp is None else float(timestamp)
        raw_x, raw_y = local_pos.x(), local_pos.y()
        if self._width_modulator is not None:
            eff_p = self._width_modulator.update(raw_x, raw_y, pressure, now)
        else:
            eff_p = self._effective_pressure(pressure)
        self._last_local_pos = QPointF(raw_x, raw_y)

        if item.stroke.is_chalk:
            self._update_chalk_stroke_audio(raw_x, raw_y, eff_p, now)

        # Guarda os pontos brutos (antes da suavização) para reconhecimento geométrico fiel
        if not self._raw_points or (raw_x - self._raw_points[-1][0]) ** 2 + (raw_y - self._raw_points[-1][1]) ** 2 >= 0.0625:
            self._raw_points.append((raw_x, raw_y, eff_p))

        # Reinicia o QTimer de 450ms se a ponta se mover além do limiar de tremor (~3px)
        if self._active_drawing_settings().ajuste_formas or self._tool == TOOL_SHAPE:
            ref_pos = viewport_pos if viewport_pos is not None else scene_pos
            if self._hold_anchor_vp is None or (
                math.hypot(ref_pos.x() - self._hold_anchor_vp.x(), ref_pos.y() - self._hold_anchor_vp.y())
                > DRAW_HOLD_TOLERANCE_PX
            ):
                self._hold_anchor_vp = QPointF(ref_pos)
                self._hold_timer.start()

        if self._one_euro is not None:
            x, y, fp = self._one_euro.filter(raw_x, raw_y, eff_p, now)
        else:
            x, y, fp = raw_x, raw_y, eff_p

        lx, ly, _ = item.stroke.points[-1]
        dx = x - lx
        dy = y - ly
        dist_sq = dx * dx + dy * dy
        if len(item.stroke.points) >= 3:
            min_dist = min(MIN_POINT_DISTANCE, MIN_POINT_DISTANCE / max(self.scale_factor, 1.0))
            if dist_sq < min_dist * min_dist:
                return
        elif dist_sq <= 1e-6:
            return
        item.add_point(x, y, fp)
        self._maybe_grow_single_blank_page(pi, y)

    def end_stroke(self) -> Stroke | None:
        self._hold_timer.stop()
        self._chalk_sound.stop()
        self._chalk_audio_last_pos = None
        self._chalk_audio_last_ts = None
        self._chalk_audio_speed = 0.0
        was_snapped = self._snapped_shape is not None
        self._snapped_shape = None
        self._snap_grab_pos = None
        self._hold_anchor_vp = None
        self._last_local_pos = None
        if was_snapped:
            self._apply_cursor()

        item, self._current = self._current, None
        pi, self._active_page = self._active_page, None
        self._one_euro = None
        self._width_modulator = None
        self._raw_points = []
        if item is None:
            return None
        if not was_snapped:
            item.commit_live_tail()
            if self._try_scribble_erase(item):
                self.strokeEnded.emit()
                return None
        if self._pulse_item is not item:
            item.finalize()
        else:
            item.freeze_for_snapshot()
        self._stroke_seq += 1
        item._order = self._stroke_seq
        self._items[item.stroke.id] = item
        pid = pi.page_id if pi is not None else (item.page_id or self.page_id_at(0))
        self._stroke_page[item.stroke.id] = pid
        self._page_strokes.setdefault(pid, set()).add(item.stroke.id)
        if pi is not None:
            self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())
        self.strokeAdded.emit(item.stroke)
        self.strokeEnded.emit()
        return item.stroke

    def _cancel_shape_drag(self) -> None:
        item, self._shape_preview = self._shape_preview, None
        self._shape_page = None
        self._shape_origin = None
        self._shape_current = None
        self._shape_lock_aspect = False
        if item is not None and item.scene() is not None:
            self._scene.removeItem(item)

    def begin_shape_drag(self, scene_pos: QPointF, *, lock_aspect: bool = False) -> None:
        """Inicia o preview ao vivo de uma forma paramétrica sem poluir undo nem marcar dirty."""
        if self._read_only:
            return
        self._cancel_shape_drag()
        pi = self.page_for_scene_pos(scene_pos)
        local_pos = self._scene_to_active_local(scene_pos, pi)
        stroke = Stroke(
            new_stroke_id(),
            self._color,
            self._width,
            False,
            [],
            brush=DEFAULT_BRUSH_STYLE,
        )
        item = StrokeItem(stroke, pi.is_dark_surface(), parent=pi, page_id=pi.page_id)
        self._shape_page = pi
        self._shape_origin = QPointF(local_pos)
        self._shape_current = QPointF(local_pos)
        self._shape_lock_aspect = bool(lock_aspect)
        self._shape_preview = item

    def extend_shape_drag(self, scene_pos: QPointF, *, lock_aspect: bool | None = None) -> None:
        """Atualiza o preview ao vivo da forma paramétrica durante o arraste."""
        item = self._shape_preview
        pi = self._shape_page
        origin = self._shape_origin
        if item is None or pi is None or origin is None:
            return
        local_pos = self._scene_to_active_local(scene_pos, pi)
        self._shape_current = QPointF(local_pos)
        if lock_aspect is not None:
            self._shape_lock_aspect = bool(lock_aspect)
        pts = generate_shape_points(
            self._shape_kind,
            (origin.x(), origin.y()),
            (local_pos.x(), local_pos.y()),
            stroke_width=self._width,
            lock_aspect=self._shape_lock_aspect,
        )
        item.rebuild_from_points(pts)
        self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())

    def end_shape_drag(self) -> Stroke | None:
        """Finaliza a forma paramétrica como um Stroke atômico (ou descarta micro-arrastos)."""
        item, self._shape_preview = self._shape_preview, None
        pi, self._shape_page = self._shape_page, None
        origin, self._shape_origin = self._shape_origin, None
        current, self._shape_current = self._shape_current, None
        self._shape_lock_aspect = False
        if item is None or origin is None or current is None:
            if item is not None and item.scene() is not None:
                self._scene.removeItem(item)
            return None

        drag_dist = math.hypot(current.x() - origin.x(), current.y() - origin.y())
        if drag_dist < SHAPE_MIN_DRAG_PX or len(item.stroke.points) < 2:
            if item.scene() is not None:
                self._scene.removeItem(item)
            return None

        item.finalize()
        self._stroke_seq += 1
        item._order = self._stroke_seq
        self._items[item.stroke.id] = item
        pid = pi.page_id if pi is not None else (item.page_id or self.page_id_at(0))
        self._stroke_page[item.stroke.id] = pid
        self._page_strokes.setdefault(pid, set()).add(item.stroke.id)
        if pi is not None:
            self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())
        self.strokeAdded.emit(item.stroke)
        self.strokeEnded.emit()
        return item.stroke

    # ------------------------------------------------------------------ #
    # Fita de Oclusão (Tape)                                             #
    # ------------------------------------------------------------------ #

    def add_tape(self, tape: OcclusionTape, page_id: str | None = None) -> TapeItem:
        """Adiciona uma `OcclusionTape` à página especificada (ou primeira página)."""
        if not self._pages:
            self._ensure_default_page()
        pi = self._pages_by_id.get(page_id) if page_id else self._pages[0]
        if pi is None:
            pi = self._pages[0]
        existing = self._tape_items.pop(tape.id, None)
        if existing is not None and existing.scene() is self._scene:
            self._scene.removeItem(existing)
        item = TapeItem(tape, page_id=pi.page_id, parent=pi)
        self._tape_items[tape.id] = item
        self._tape_page[tape.id] = pi.page_id
        if not self._batch_loading:
            self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())
        return item

    def remove_tape(self, tape_id: str) -> OcclusionTape | None:
        """Remove uma fita de oclusão pelo ID e retorna o objeto removido."""
        item = self._tape_items.pop(tape_id, None)
        self._tape_page.pop(tape_id, None)
        if item is None:
            return None
        if item.scene() is self._scene:
            self._scene.removeItem(item)
        return item.tape

    def tape_at(self, scene_pos: QPointF, *, tolerance: float = 4.0) -> OcclusionTape | None:
        """Retorna a fita no topo sob `scene_pos` (ordem inversa de criação), ou None."""
        if not self._tape_items or not self._pages:
            return None
        pi = self.page_for_scene_pos(scene_pos)
        local_pos = pi.mapFromScene(scene_pos)
        pt = (float(local_pos.x()), float(local_pos.y()))
        tol = float(tolerance) / max(self.scale_factor, 0.5)
        for item in reversed(list(self._tape_items.values())):
            if self._tape_page.get(item.tape.id) != pi.page_id:
                continue
            if tape_contains_point(item.tape, pt, tolerance=tol):
                return item.tape
        return None

    def set_tape_revealed(
        self,
        tape_id: str,
        revealed: bool,
        *,
        emit_signal: bool = True,
    ) -> bool:
        """Define o estado `revealed` de uma fita; respeita read-only (visual apenas)."""
        item = self._tape_items.get(tape_id)
        if item is None:
            return False
        flag = bool(revealed)
        if item.tape.revealed == flag:
            return False
        item.set_revealed(flag)
        if emit_signal and not self._read_only:
            self.tapeRevealedChanged.emit(tape_id, flag)
        return True

    def toggle_tape_revealed(
        self,
        tape_id: str,
        *,
        emit_signal: bool = True,
    ) -> bool | None:
        """Alterna `revealed` de uma fita e retorna o novo valor (ou None se inexistente)."""
        item = self._tape_items.get(tape_id)
        if item is None:
            return None
        new_val = not item.tape.revealed
        self.set_tape_revealed(tape_id, new_val, emit_signal=emit_signal)
        return new_val

    def set_page_tapes_revealed(
        self,
        page_index: int | None,
        revealed: bool,
        *,
        emit_signal: bool = True,
    ) -> list[tuple[str, bool, bool]]:
        """Mostra ou oculta todas as fitas da página indicada (ou página atual se None)."""
        if not self._pages:
            return []
        idx = self.current_page_index if page_index is None else int(page_index)
        idx = max(0, min(idx, len(self._pages) - 1))
        pid = self._pages[idx].page_id
        flag = bool(revealed)
        changes: list[tuple[str, bool, bool]] = []
        for tid, item in self._tape_items.items():
            if self._tape_page.get(tid) != pid:
                continue
            old_val = bool(item.tape.revealed)
            if old_val != flag:
                item.set_revealed(flag)
                changes.append((tid, old_val, flag))
        if changes and emit_signal and not self._read_only:
            self.tapesRevealedBatchChanged.emit(changes)
        return changes

    def _cancel_tape_drag(self) -> None:
        if self._tape_preview is not None:
            if self._tape_preview.scene() is not None:
                self._scene.removeItem(self._tape_preview)
            self._tape_preview = None
        self._tape_page_drag = None
        self._tape_origin = None
        self._tape_current = None
        self._tape_lock_axis = False

    def begin_tape_drag(self, scene_pos: QPointF, *, lock_axis: bool = False) -> None:
        """Inicia o preview ao vivo de uma fita de oclusão sem poluir Undo nem marcar dirty."""
        if self._read_only:
            return
        self._cancel_tape_drag()
        pi = self.page_for_scene_pos(scene_pos)
        local_pos = pi.mapFromScene(scene_pos)
        p0 = (round(local_pos.x(), 2), round(local_pos.y(), 2))
        tape = OcclusionTape(
            id=new_tape_id(),
            p0=p0,
            p1=p0,
            width=self._tape_width,
            color=self._tape_color,
            revealed=False,
        )
        preview = TapeItem(tape, page_id=pi.page_id, preview=True, parent=pi)
        self._tape_preview = preview
        self._tape_page_drag = pi
        self._tape_origin = QPointF(local_pos)
        self._tape_current = QPointF(local_pos)
        self._tape_lock_axis = bool(lock_axis)

    def extend_tape_drag(self, scene_pos: QPointF, *, lock_axis: bool | None = None) -> None:
        """Atualiza o preview ao vivo da fita durante o arraste."""
        item = self._tape_preview
        pi = self._tape_page_drag
        origin = self._tape_origin
        if item is None or pi is None or origin is None:
            return
        if lock_axis is not None:
            self._tape_lock_axis = bool(lock_axis)
        local_pos = pi.mapFromScene(scene_pos)
        self._tape_current = QPointF(local_pos)
        p0 = (origin.x(), origin.y())
        p1 = (local_pos.x(), local_pos.y())
        if self._tape_lock_axis:
            p1 = lock_tape_endpoint(p0, p1)
        item.set_geometry(p0, p1, width=self._tape_width)
        self._maybe_grow_single_blank_page(pi, item.boundingRect().bottom())

    def end_tape_drag(self) -> OcclusionTape | None:
        """Finaliza a fita ao soltar, ou alterna `revealed` se foi clique curto sobre fita existente."""
        item, self._tape_preview = self._tape_preview, None
        pi, self._tape_page_drag = self._tape_page_drag, None
        origin, self._tape_origin = self._tape_origin, None
        current, self._tape_current = self._tape_current, None
        lock_axis = self._tape_lock_axis
        self._tape_lock_axis = False
        if item is None or pi is None or origin is None or current is None:
            if item is not None and item.scene() is not None:
                self._scene.removeItem(item)
            return None

        if item.scene() is not None:
            self._scene.removeItem(item)

        p0 = (origin.x(), origin.y())
        p1 = (current.x(), current.y())
        if lock_axis:
            p1 = lock_tape_endpoint(p0, p1)

        if tape_length(p0, p1) < TAPE_MIN_DRAG_PX:
            # Clique curto sobre uma fita existente alterna `revealed`
            scene_click = pi.mapToScene(origin)
            hit = self.tape_at(scene_click)
            if hit is not None:
                self.toggle_tape_revealed(hit.id, emit_signal=not self._read_only)
            return None

        committed = OcclusionTape(
            id=item.tape.id,
            p0=(round(p0[0], 2), round(p0[1], 2)),
            p1=(round(p1[0], 2), round(p1[1], 2)),
            width=self._tape_width,
            color=self._tape_color,
            revealed=False,
        )
        self.add_tape(committed, page_id=pi.page_id)
        self.tapeAdded.emit(committed)
        return committed

    @property
    def eraser_size_preset(self) -> str:
        return self._eraser_size_preset

    @property
    def eraser_radius_px(self) -> float:
        return self._eraser_radius_px

    def set_eraser_size_preset(self, preset: str) -> None:
        key = preset if preset in ERASER_SIZE_PRESETS else "medium"
        self._eraser_size_preset = key
        self._eraser_radius_px = ERASER_SIZE_PRESETS[key]
        self._cached_pen_cursor = None
        if self._tool == TOOL_ERASER:
            self._apply_cursor()

    @property
    def eraser_highlighter_only(self) -> bool:
        return self._eraser_highlighter_only

    def set_eraser_highlighter_only(self, enabled: bool) -> None:
        self._eraser_highlighter_only = bool(enabled)

    def erase_at(self, scene_pos: QPointF) -> list[Stroke]:
        """Apaga por inteiro traços e fitas sob o ponto (e ao longo do segmento desde o último ponto)."""
        if self._read_only:
            return []
        radius = self._eraser_radius_px / max(self.scale_factor, 1e-6)
        start = self._last_erase_pos if self._last_erase_pos is not None else scene_pos
        line = QPainterPath(start)
        line.lineTo(scene_pos)
        stroker = QPainterPathStroker()
        stroker.setWidth(radius * 2.0)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        area = stroker.createStroke(line)
        area.addEllipse(scene_pos, radius, radius)
        self._last_erase_pos = scene_pos

        removed: list[Stroke] = []
        removed_tapes: list[OcclusionTape] = []
        hits = self._scene.items(
            area, Qt.ItemSelectionMode.IntersectsItemShape, Qt.SortOrder.DescendingOrder, QTransform()
        )
        for item in hits:
            if isinstance(item, StrokeItem) and item.stroke.id in self._items:
                if self._eraser_highlighter_only and not item.stroke.highlighter:
                    continue
                pid = self._stroke_page.get(item.stroke.id) or item.page_id or self.page_id_at(0)
                stroke = self.remove_stroke(item.stroke.id)
                if stroke is not None:
                    removed.append(stroke)
                    self._erased_pages_accum[stroke.id] = pid
            elif isinstance(item, TapeItem) and item.tape.id in self._tape_items:
                if self._eraser_highlighter_only:
                    continue
                pid = self._tape_page.get(item.tape.id) or item.page_id or self.page_id_at(0)
                tape = self.remove_tape(item.tape.id)
                if tape is not None:
                    removed_tapes.append(tape)
                    self._erased_tape_pages_accum[tape.id] = pid
        self._erased.extend(removed)
        self._erased_tapes.extend(removed_tapes)
        return removed

    # ------------------------------------------------------------------ #
    # Ponteira Laser (rastro luminoso efêmero, fora do histórico/disco)  #
    # ------------------------------------------------------------------ #

    @property
    def laser_segment_count(self) -> int:
        return len(self._laser_segments)

    @property
    def has_laser_dot(self) -> bool:
        return self._laser_dot is not None

    def _laser_color(self, scene_pos: QPointF | None = None) -> QColor:
        dark_surface = self._dark
        if scene_pos is not None and self._pages:
            pi = self.page_for_scene_pos(scene_pos)
            dark_surface = pi.is_dark_surface()
        return _laser_color_for(self._color, dark_surface)

    def clear_laser(self) -> None:
        """Remove imediatamente todos os itens efêmeros do laser e para os timers."""
        self._laser_hold_timer.stop()
        self._laser_timer.stop()
        self._laser_active = False
        self._laser_last_pos = None
        self._laser_prev_mid = None
        self._laser_current = None
        self._laser_fade_start_ts = None
        for seg in self._laser_segments:
            if seg.scene() is self._scene:
                self._scene.removeItem(seg)
        self._laser_segments.clear()
        if self._laser_dot is not None:
            if self._laser_dot.scene() is self._scene:
                self._scene.removeItem(self._laser_dot)
            self._laser_dot = None

    def begin_laser(self, scene_pos: QPointF) -> None:
        """Inicia ou continua o traço da ponteira laser, cancelando qualquer fade-out pendente."""
        # Pausa/cancela a contagem de desaparecimento e restaura opacidade total dos traços ativos
        self._laser_hold_timer.stop()
        self._laser_timer.stop()
        self._laser_fade_start_ts = None
        for seg in self._laser_segments:
            if seg.opacity() < 1.0:
                seg.setOpacity(1.0)

        self._laser_active = True
        self._laser_last_pos = QPointF(scene_pos)
        self._laser_prev_mid = QPointF(scene_pos)
        color = self._laser_color(scene_pos)
        base_width = 2.5 / max(self.scale_factor, 0.4)
        path = QPainterPath(scene_pos)
        seg = LaserSegmentItem(path, color, base_width, created_ts=time.monotonic())
        self._scene.addItem(seg)
        self._laser_segments.append(seg)
        self._laser_current = seg

    def extend_laser(self, scene_pos: QPointF) -> None:
        """Estende o traço contínuo do laser com suavização quadrática."""
        if (
            not self._laser_active
            or self._laser_last_pos is None
            or self._laser_prev_mid is None
            or self._laser_current is None
        ):
            return

        last = self._laser_last_pos
        min_dist = LASER_MIN_DIST_PX / max(self.scale_factor, 0.4)
        if math.hypot(scene_pos.x() - last.x(), scene_pos.y() - last.y()) < min_dist:
            return

        mid = QPointF(0.5 * (last.x() + scene_pos.x()), 0.5 * (last.y() + scene_pos.y()))
        if self._laser_prev_mid == last:
            self._laser_current.line_to(mid)
        else:
            self._laser_current.quad_to(last, mid)

        self._laser_prev_mid = mid
        self._laser_last_pos = QPointF(scene_pos)

    def end_laser(self) -> None:
        """Encerra o movimento do laser e inicia a espera de ~900 ms antes do fade-out."""
        if not self._laser_active:
            return
        if self._laser_current is not None and self._laser_prev_mid is not None and self._laser_last_pos is not None:
            prev_mid = self._laser_prev_mid
            last = self._laser_last_pos
            if math.hypot(last.x() - prev_mid.x(), last.y() - prev_mid.y()) > 0.25:
                self._laser_current.line_to(last)
            elif self._laser_current._path.elementCount() <= 1:
                self._laser_current.line_to(QPointF(last.x() + 0.01, last.y()))
        self._laser_active = False
        self._laser_last_pos = None
        self._laser_prev_mid = None
        self._laser_current = None
        self._laser_fade_start_ts = None
        self._laser_timer.stop()
        if self._laser_segments:
            self._laser_hold_timer.start(LASER_HOLD_MS)

    def _start_laser_fadeout(self) -> None:
        """Inicia o fade-out rápido (~250 ms a 60 FPS) após o período de espera sem interação."""
        if self._laser_active:
            return
        if not self._laser_segments and self._laser_dot is None:
            return
        self._laser_fade_start_ts = time.monotonic()
        if not self._laser_timer.isActive():
            self._laser_timer.start()

    def _tick_laser(self) -> None:
        """Anima a opacidade dos traços efêmeros (~60 FPS) até limpá-los completamente da cena."""
        if self._laser_active or self._laser_fade_start_ts is None:
            self._laser_timer.stop()
            return
        elapsed = time.monotonic() - self._laser_fade_start_ts
        remaining = 1.0 - elapsed / LASER_FADEOUT_DURATION_S
        if remaining <= 0.005:
            self.clear_laser()
            return
        opacity = remaining ** 1.25
        for seg in self._laser_segments:
            seg.setOpacity(opacity)
        if self._laser_dot is not None:
            self._laser_dot.setOpacity(opacity)

    # ------------------------------------------------------------------ #
    # Gestos (compartilhados entre caneta e mouse)                       #
    # ------------------------------------------------------------------ #

    def _begin_pan(self, pos: QPointF) -> None:
        self._panning = True
        self._pan_last = QPointF(pos)
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)

    def _do_pan(self, pos: QPointF) -> None:
        delta = pos - self._pan_last
        self._pan_last = QPointF(pos)
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        hbar.setValue(hbar.value() - round(delta.x()))
        vbar.setValue(vbar.value() - round(delta.y()))
        if self.is_infinite:
            vp = self.viewport()
            vis = self.mapToScene(vp.rect()).boundingRect()
            sr = self._scene.sceneRect()
            margin = 2000.0
            if (
                vis.left() < sr.left() + margin
                or vis.right() > sr.right() - margin
                or vis.top() < sr.top() + margin
                or vis.bottom() > sr.bottom() - margin
            ):
                expanded = sr.united(vis.adjusted(-6000.0, -6000.0, 6000.0, 6000.0))
                self._scene.setSceneRect(expanded)

    def _end_pan(self) -> None:
        self._panning = False
        self._pan_by_middle = False
        self._pan_by_right = False
        self._temp_pan = False
        self._apply_cursor()

    def _image_at(self, scene_pos: QPointF) -> CanvasImageItem | None:
        for item in reversed(list(self._image_items.values())):
            local_pos = item.mapFromScene(scene_pos)
            if item.rect().contains(local_pos):
                return item
        return None

    def _begin_image_drag(self, item: CanvasImageItem, mode: str, scene_pos: QPointF) -> None:
        self._img_drag_mode = mode
        parent = item.parentItem()
        self._img_drag_start_local = parent.mapFromScene(scene_pos) if parent is not None else QPointF(scene_pos)
        r = item.rect()
        self._img_drag_orig_rect = (r.x(), r.y(), r.width(), r.height())
        if mode == "move":
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif mode in ("tl", "br"):
            self.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.SizeBDiagCursor)

    def _do_image_drag(self, scene_pos: QPointF) -> None:
        if self._selected_image_id is None or self._img_drag_orig_rect is None or self._img_drag_mode is None:
            return
        item = self._image_items.get(self._selected_image_id)
        if item is None:
            return
        parent = item.parentItem()
        local_pos = parent.mapFromScene(scene_pos) if parent is not None else QPointF(scene_pos)
        pi = self._pages_by_id.get(item.page_id)
        page_w = pi.page.width if pi is not None else PAGE_WIDTH
        clamp_h = None if (pi is not None and len(self._pages) == 1 and not pi.is_pdf) else (pi.page.height if pi is not None else None)

        ox, oy, ow, oh = self._img_drag_orig_rect
        mode = self._img_drag_mode
        if mode == "move":
            dx = local_pos.x() - self._img_drag_start_local.x()
            dy = local_pos.y() - self._img_drag_start_local.y()
            if self.is_infinite:
                nx, ny = ox + dx, oy + dy
            else:
                nx = min(max(ox + dx, 0.0), max(0.0, page_w - ow))
                ny = max(0.0, oy + dy)
                if clamp_h is not None:
                    ny = min(ny, max(0.0, clamp_h - oh))
            item.set_rect(QRectF(nx, ny, ow, oh))
        else:
            anchors = {
                "br": (ox, oy, 1.0, 1.0),
                "bl": (ox + ow, oy, -1.0, 1.0),
                "tr": (ox, oy + oh, 1.0, -1.0),
                "tl": (ox + ow, oy + oh, -1.0, -1.0),
            }
            ax, ay, sx, sy = anchors[mode]
            raw_w = sx * (local_pos.x() - ax)
            raw_h = sy * (local_pos.y() - ay)
            min_scale = max(MIN_IMAGE_SIZE / max(ow, 1.0), MIN_IMAGE_SIZE / max(oh, 1.0))
            if self.is_infinite:
                scale = max(max(raw_w / max(ow, 1.0), raw_h / max(oh, 1.0)), min_scale)
            else:
                max_scale = page_w / max(ow, 1.0)
                if clamp_h is not None:
                    max_scale = min(max_scale, clamp_h / max(oh, 1.0))
                scale = min(max(max(raw_w / max(ow, 1.0), raw_h / max(oh, 1.0)), min_scale), max_scale)
            nw, nh = ow * scale, oh * scale
            nx = ax if sx > 0 else ax - nw
            ny = ay if sy > 0 else ay - nh
            if not self.is_infinite:
                nx = min(max(nx, 0.0), max(0.0, page_w - nw))
                ny = max(0.0, ny)
                if clamp_h is not None:
                    ny = min(ny, max(0.0, clamp_h - nh))
            item.set_rect(QRectF(nx, ny, nw, nh))

        if pi is not None:
            self._maybe_grow_single_blank_page(pi, item.rect().bottom())

    def _end_image_drag(self) -> None:
        mode = self._img_drag_mode
        orig = self._img_drag_orig_rect
        self._img_drag_mode = None
        self._img_drag_orig_rect = None
        self._apply_cursor()
        if mode is None or orig is None or self._selected_image_id is None:
            return
        item = self._image_items.get(self._selected_image_id)
        if item is None:
            return
        r = item.rect()
        new_rect = (r.x(), r.y(), r.width(), r.height())
        if any(abs(a - b) > 0.5 for a, b in zip(orig, new_rect)):
            self.imageTransformed.emit(item.image.id, orig, new_rect)

    # ------------------------------------------------------------------ #
    # Seleção livre por Laço (Lasso Select): seleção, mover, escalar     #
    # ------------------------------------------------------------------ #

    @property
    def selected_stroke_ids(self) -> list[str]:
        return list(self._selected_stroke_ids)

    def selected_strokes(self) -> list[Stroke]:
        return [self._items[sid].stroke for sid in self._selected_stroke_ids if sid in self._items]

    def page_dimensions(self, page_id: str | None) -> tuple[float, float, bool]:
        """Retorna `(largura, altura, pode_crescer_verticalmente)` da página."""
        pi = self._page_item_for(page_id)
        can_grow = len(self._pages) == 1 and not pi.is_pdf
        return pi.page.width, pi.page.height, can_grow

    @property
    def selection_page_id(self) -> str | None:
        return self._selection_page_id

    @property
    def has_stroke_selection(self) -> bool:
        return bool(self._selected_stroke_ids)

    @property
    def is_lasso_dragging(self) -> bool:
        return self._lasso_drag_mode is not None or self._lasso_path_item is not None

    def selection_viewport_rect(self) -> QRectF | None:
        """Retorna o retângulo da caixa de seleção atual em coordenadas da viewport."""
        if self._selection_box is None or not self._selected_stroke_ids:
            return None
        scene_rect = self._selection_box.mapRectToScene(self._selection_box.rect())
        top_left = self.viewportTransform().map(scene_rect.topLeft())
        bottom_right = self.viewportTransform().map(scene_rect.bottomRight())
        return QRectF(top_left, bottom_right).normalized()

    def cursor_scene_pos_if_hovered(self) -> QPointF | None:
        """Retorna a posição do cursor em cena quando o mouse está sobre a viewport do canvas."""
        vp = self.viewport()
        if vp is None or not (self.underMouse() or vp.underMouse()):
            return None
        vp_pos = vp.mapFromGlobal(QCursor.pos())
        if not vp.rect().contains(vp_pos):
            return None
        return self._to_scene(QPointF(vp_pos))

    def selection_page_1based(self) -> int | None:
        """Retorna a página (1-based) dos traços selecionados no modo paginado, ou None se infinito."""
        if self.is_infinite or not self._pages:
            return None
        pid = self._selection_page_id
        if pid:
            for idx, pi in enumerate(self._pages):
                if pi.page_id == pid:
                    return idx + 1
        return self.current_page_1based()

    def render_selected_strokes_image(
        self,
        *,
        padding: float = 14.0,
        scale: float = 2.0,
        transparent: bool = True,
        background_color: str | QColor | None = None,
    ) -> QImage:
        """Renderiza a caixa delimitadora dos traços selecionados em um `QImage` nítido."""
        if not self._selected_stroke_ids:
            return QImage()
        items = [
            self._items[sid]
            for sid in self._selected_stroke_ids
            if sid in self._items and self._items[sid].stroke.points
        ]
        if not items:
            return QImage()

        bounds = QRectF()
        for it in items:
            br = it.boundingRect()
            bounds = br if bounds.isNull() else bounds.united(br)
        if bounds.isNull():
            return QImage()

        pad = max(2.0, float(padding))
        src_rect = bounds.adjusted(-pad, -pad, pad, pad)
        sc = max(1.0, min(3.0, float(scale)))
        max_dim = 2048
        w = max(1, int(math.ceil(src_rect.width() * sc)))
        h = max(1, int(math.ceil(src_rect.height() * sc)))
        if max(w, h) > max_dim:
            factor = max_dim / float(max(w, h))
            sc *= factor
            w = max(1, int(math.ceil(src_rect.width() * sc)))
            h = max(1, int(math.ceil(src_rect.height() * sc)))

        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        if transparent and background_color is None:
            img.fill(Qt.GlobalColor.transparent)
        else:
            if background_color is not None:
                bg = QColor(background_color)
            else:
                pi = self._pages_by_id.get(self._selection_page_id or "")
                bg = QColor(pi.effective_paper_color() if pi is not None else self._paper)
            img.fill(bg)

        # Marca-textos abaixo da tinta normal, respeitando a ordem de desenho original
        items.sort(key=lambda it: (0 if it.stroke.highlighter else 1, it._order))

        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.scale(sc, sc)
        painter.translate(-src_rect.left(), -src_rect.top())
        option = QStyleOptionGraphicsItem()
        for it in items:
            it.paint(painter, option, None)
        painter.end()
        return img

    def _emit_lasso_flashcard_request(self) -> None:
        img = self.render_selected_strokes_image(transparent=False)
        if img.isNull():
            return
        page = self.selection_page_1based() or 0
        self.createFlashcardImageRequested.emit(img, page)

    def _build_lasso_selection_context_menu(self) -> QMenu | None:
        if not self._selected_stroke_ids:
            return None
        menu = QMenu(self)
        act_card = menu.addAction(i18n.tr("draw.ctx.create_flashcard"))
        act_card.triggered.connect(self._emit_lasso_flashcard_request)
        menu.addSeparator()
        act_copy = menu.addAction(i18n.tr("draw.ctx.copy"))
        act_copy.triggered.connect(self.strokeCopyRequested)
        act_dup = menu.addAction(i18n.tr("draw.ctx.duplicate"))
        act_dup.setEnabled(not self._read_only)
        act_dup.triggered.connect(self.strokeDuplicateRequested)
        menu.addSeparator()
        act_del = menu.addAction(i18n.tr("draw.ctx.delete"))
        act_del.setEnabled(not self._read_only)
        act_del.triggered.connect(self.strokeDeleteRequested)
        return menu

    def _cancel_lasso_path(self) -> None:
        if self._lasso_path_item is not None:
            if self._lasso_path_item.scene() is self._scene:
                self._scene.removeItem(self._lasso_path_item)
            self._lasso_path_item = None
        self._lasso_page = None

    def _compute_selection_rect(self, stroke_ids: list[str]) -> QRectF:
        rect = QRectF()
        for sid in stroke_ids:
            item = self._items.get(sid)
            if item is None or not item.stroke.points:
                continue
            br = item.boundingRect()
            rect = br if rect.isNull() else rect.united(br)
        if rect.isNull():
            return QRectF()
        rect = rect.adjusted(
            -SELECTION_BOX_PAD,
            -SELECTION_BOX_PAD,
            SELECTION_BOX_PAD,
            SELECTION_BOX_PAD,
        )
        if rect.width() < MIN_SELECTION_SIZE:
            cx = rect.center().x()
            rect.setLeft(cx - MIN_SELECTION_SIZE / 2.0)
            rect.setRight(cx + MIN_SELECTION_SIZE / 2.0)
        if rect.height() < MIN_SELECTION_SIZE:
            cy = rect.center().y()
            rect.setTop(cy - MIN_SELECTION_SIZE / 2.0)
            rect.setBottom(cy + MIN_SELECTION_SIZE / 2.0)
        return rect

    def _refresh_selection_box(self) -> None:
        valid_ids = [sid for sid in self._selected_stroke_ids if sid in self._items]
        self._selected_stroke_ids = valid_ids
        if not valid_ids:
            self.clear_stroke_selection()
            return
        pid = self._selection_page_id or self._stroke_page.get(valid_ids[0])
        pi = self._pages_by_id.get(pid) if pid else None
        if pi is None:
            self.clear_stroke_selection()
            return
        self._selection_page_id = pi.page_id
        rect = self._compute_selection_rect(valid_ids)
        if rect.isNull():
            self.clear_stroke_selection()
            return
        if self._selection_box is not None and self._selection_box.parentItem() is not pi:
            if self._selection_box.scene() is self._scene:
                self._scene.removeItem(self._selection_box)
            self._selection_box = None
        if self._selection_box is None:
            self._selection_box = StrokeSelectionBoxItem(rect, self._accent, self._input_bg, parent=pi)
        else:
            self._selection_box.set_rect(rect)
        self.strokeSelectionChanged.emit(True)

    def select_strokes(self, stroke_ids: list[str], page_id: str | None = None) -> None:
        """Seleciona explicitamente um conjunto de traços na página informada e exibe a caixa delimitadora."""
        valid = [sid for sid in stroke_ids if sid in self._items]
        if not valid:
            self.clear_stroke_selection()
            return
        self.select_image(None)
        pid = page_id or self._stroke_page.get(valid[0])
        if pid is None:
            self.clear_stroke_selection()
            return
        self._selected_stroke_ids = [sid for sid in valid if self._stroke_page.get(sid) == pid]
        self._selection_page_id = pid
        self._refresh_selection_box()

    def clear_stroke_selection(self) -> None:
        had = bool(self._selected_stroke_ids) or self._selection_box is not None
        self._selected_stroke_ids = []
        self._selection_page_id = None
        self._lasso_drag_mode = None
        self._lasso_drag_orig_box = None
        self._lasso_drag_orig_points.clear()
        self._lasso_drag_delta = QPointF()
        self._lasso_drag_scale = None
        if self._selection_box is not None:
            if self._selection_box.scene() is self._scene:
                self._scene.removeItem(self._selection_box)
            self._selection_box = None
        if had:
            self.strokeSelectionChanged.emit(False)

    def set_strokes_points(self, points_by_id: dict[str, list[tuple[float, float, float]]]) -> None:
        """Atualiza coordenadas de múltiplos traços de uma só vez (usado por Undo/Redo)."""
        touched_pages: set[str] = set()
        for sid, pts in points_by_id.items():
            item = self._items.get(sid)
            if item is None:
                continue
            item.setPos(0.0, 0.0)
            item.setTransform(QTransform())
            item.rebuild_from_points(pts)
            item.finalize()
            pid = self._stroke_page.get(sid)
            if pid:
                touched_pages.add(pid)
        for pid in touched_pages:
            pi = self._pages_by_id.get(pid)
            if pi is not None:
                bottom = max(
                    (
                        it.boundingRect().bottom()
                        for s_id in self._page_strokes.get(pid, ())
                        if (it := self._items.get(s_id)) is not None and it.stroke.points
                    ),
                    default=0.0,
                )
                self._maybe_grow_single_blank_page(pi, bottom)
        if self._selected_stroke_ids:
            self._refresh_selection_box()

    def set_strokes_color(self, colors_by_id: dict[str, str]) -> None:
        """Atualiza a cor de múltiplos traços de uma só vez (usado pela barra de seleção e Undo/Redo)."""
        for sid, color in colors_by_id.items():
            item = self._items.get(sid)
            if item is not None:
                item.set_color(color)

    def begin_lasso(self, scene_pos: QPointF) -> None:
        self._cancel_lasso_path()
        self.clear_stroke_selection()
        pi = self.page_for_scene_pos(scene_pos)
        self._lasso_page = pi
        local_pos = self._scene_to_active_local(scene_pos, pi)
        lasso = LassoPathItem(self._accent, parent=pi)
        lasso.add_point(local_pos)
        self._lasso_path_item = lasso

    def extend_lasso(self, scene_pos: QPointF) -> None:
        if self._lasso_path_item is None or self._lasso_page is None:
            return
        local_pos = self._scene_to_active_local(scene_pos, self._lasso_page)
        pts = self._lasso_path_item.points
        if pts:
            last = pts[-1]
            min_dist = 2.0 / max(self.scale_factor, 0.5)
            if math.hypot(local_pos.x() - last.x(), local_pos.y() - last.y()) < min_dist:
                return
        self._lasso_path_item.add_point(local_pos)

    def end_lasso(self) -> list[str]:
        lasso = self._lasso_path_item
        pi = self._lasso_page
        self._cancel_lasso_path()
        if lasso is None or pi is None or len(lasso.points) < 3:
            self.clear_stroke_selection()
            return []

        poly_path = lasso.closed_path()
        poly_bounds = poly_path.boundingRect()
        if poly_bounds.width() < 4.0 and poly_bounds.height() < 4.0:
            self.clear_stroke_selection()
            return []

        selected: list[str] = []
        pid = pi.page_id
        for sid in self._page_strokes.get(pid, ()):
            item = self._items.get(sid)
            if item is None:
                continue
            pts = item.stroke.points
            if not pts:
                continue
            if not item.boundingRect().intersects(poly_bounds):
                continue
            n = len(pts)
            cx = sum(p[0] for p in pts) / n
            cy = sum(p[1] for p in pts) / n
            if poly_path.contains(QPointF(cx, cy)):
                selected.append(sid)
                continue
            inside = sum(1 for x, y, _p in pts if poly_path.contains(QPointF(x, y)))
            if inside * 2 >= n:
                selected.append(sid)

        if selected:
            self.select_strokes(selected, page_id=pid)
        else:
            self.clear_stroke_selection()
        return list(self._selected_stroke_ids)

    def _begin_lasso_drag(self, mode: str, scene_pos: QPointF) -> None:
        if self._selection_box is None or self._selection_page_id is None:
            return
        pi = self._pages_by_id.get(self._selection_page_id)
        if pi is None:
            return
        self._lasso_drag_mode = mode
        self._lasso_drag_start_local = pi.mapFromScene(scene_pos)
        self._lasso_drag_orig_box = self._selection_box.rect()
        self._lasso_drag_orig_points = {
            sid: list(self._items[sid].stroke.points)
            for sid in self._selected_stroke_ids
            if sid in self._items
        }
        self._lasso_drag_delta = QPointF(0.0, 0.0)
        self._lasso_drag_scale = None
        if mode == "move":
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        else:
            for sid in self._selected_stroke_ids:
                it = self._items.get(sid)
                if it is not None:
                    it.setCacheMode(QGraphicsItem.CacheMode.NoCache)
            if mode in ("tl", "br"):
                self.viewport().setCursor(Qt.CursorShape.SizeFDiagCursor)
            else:
                self.viewport().setCursor(Qt.CursorShape.SizeBDiagCursor)
        self.strokeSelectionChanged.emit(True)

    def _do_lasso_drag(self, scene_pos: QPointF) -> None:
        if (
            self._lasso_drag_mode is None
            or self._lasso_drag_orig_box is None
            or self._selection_box is None
            or self._selection_page_id is None
        ):
            return
        pi = self._pages_by_id.get(self._selection_page_id)
        if pi is None:
            return
        local_pos = pi.mapFromScene(scene_pos)
        page_w = pi.page.width
        clamp_h = None if (len(self._pages) == 1 and not pi.is_pdf) else pi.page.height
        orig = self._lasso_drag_orig_box
        mode = self._lasso_drag_mode

        if mode == "move":
            dx = local_pos.x() - self._lasso_drag_start_local.x()
            dy = local_pos.y() - self._lasso_drag_start_local.y()
            if not self.is_infinite:
                if orig.width() <= page_w:
                    dx = min(max(dx, -orig.left()), page_w - orig.right())
                else:
                    dx = max(dx, -orig.left())
                dy = max(dy, -orig.top())
                if clamp_h is not None and orig.height() <= clamp_h:
                    dy = min(dy, clamp_h - orig.bottom())
            self._lasso_drag_delta = QPointF(dx, dy)
            for sid in self._selected_stroke_ids:
                it = self._items.get(sid)
                if it is not None:
                    it.setPos(dx, dy)
            new_box = orig.translated(dx, dy)
            self._selection_box.set_rect(new_box)
            self._maybe_grow_single_blank_page(pi, new_box.bottom())
        else:
            ox, oy, ow, oh = orig.x(), orig.y(), orig.width(), orig.height()
            anchors = {
                "br": (ox, oy, 1.0, 1.0),
                "bl": (ox + ow, oy, -1.0, 1.0),
                "tr": (ox, oy + oh, 1.0, -1.0),
                "tl": (ox + ow, oy + oh, -1.0, -1.0),
            }
            ax, ay, sx, sy = anchors[mode]
            raw_w = sx * (local_pos.x() - ax)
            raw_h = sy * (local_pos.y() - ay)
            min_scale = max(MIN_SELECTION_SIZE / max(ow, 1.0), MIN_SELECTION_SIZE / max(oh, 1.0), 0.15)
            if self.is_infinite:
                max_scale = max(min_scale, 8.0)
            else:
                max_w_avail = (page_w - ax) if sx > 0 else ax
                max_scale_x = (max_w_avail / max(ow, 1.0)) if max_w_avail > 1.0 else 1.0
                if clamp_h is not None:
                    max_h_avail = (clamp_h - ay) if sy > 0 else ay
                    max_scale_y = (max_h_avail / max(oh, 1.0)) if max_h_avail > 1.0 else 1.0
                elif sy < 0:
                    max_scale_y = (ay / max(oh, 1.0)) if ay > 1.0 else 1.0
                else:
                    max_scale_y = 8.0
                max_scale = max(min_scale, min(max_scale_x, max_scale_y, 8.0))
            scale = min(max(max(raw_w / max(ow, 1.0), raw_h / max(oh, 1.0)), min_scale), max_scale)
            self._lasso_drag_scale = (ax, ay, scale)

            t = QTransform()
            t.translate(ax, ay)
            t.scale(scale, scale)
            t.translate(-ax, -ay)
            for sid in self._selected_stroke_ids:
                it = self._items.get(sid)
                if it is not None:
                    it.setTransform(t)

            nw, nh = ow * scale, oh * scale
            nx = ax if sx > 0 else ax - nw
            ny = ay if sy > 0 else ay - nh
            new_box = QRectF(nx, ny, nw, nh)
            self._selection_box.set_rect(new_box)
            self._maybe_grow_single_blank_page(pi, new_box.bottom())

    def _end_lasso_drag(self) -> None:
        mode = self._lasso_drag_mode
        orig_points = dict(self._lasso_drag_orig_points)
        delta = QPointF(self._lasso_drag_delta)
        scale_info = self._lasso_drag_scale
        self._lasso_drag_mode = None
        self._lasso_drag_orig_box = None
        self._lasso_drag_orig_points.clear()
        self._lasso_drag_delta = QPointF()
        self._lasso_drag_scale = None
        self._apply_cursor()

        if mode is None or not orig_points:
            return

        changes: list[tuple[str, list[tuple[float, float, float]], list[tuple[float, float, float]]]] = []
        if mode == "move":
            dx, dy = delta.x(), delta.y()
            moved = abs(dx) > 0.25 or abs(dy) > 0.25
            for sid, old_pts in orig_points.items():
                it = self._items.get(sid)
                if it is None:
                    continue
                it.setPos(0.0, 0.0)
                if moved:
                    new_pts = [(x + dx, y + dy, p) for x, y, p in old_pts]
                    it.rebuild_from_points(new_pts)
                    it.finalize()
                    changes.append((sid, old_pts, new_pts))
            self._refresh_selection_box()
            if changes:
                self.strokesTransformed.emit(changes, "Mover seleção")
        else:
            scaled = scale_info is not None and abs(scale_info[2] - 1.0) > 1e-4
            ax, ay, s = scale_info if scale_info is not None else (0.0, 0.0, 1.0)
            for sid, old_pts in orig_points.items():
                it = self._items.get(sid)
                if it is None:
                    continue
                it.setTransform(QTransform())
                if scaled:
                    new_pts = [(ax + (x - ax) * s, ay + (y - ay) * s, p) for x, y, p in old_pts]
                    it.rebuild_from_points(new_pts)
                    it.finalize()
                    changes.append((sid, old_pts, new_pts))
                else:
                    it.finalize()
            self._refresh_selection_box()
            if changes:
                self.strokesTransformed.emit(changes, "Redimensionar seleção")

    # ------------------------------------------------------------------ #
    # Abrir / Fechar Espaço Vertical (Insert Space)                      #
    # ------------------------------------------------------------------ #

    def _cancel_insert_space(self) -> None:
        for sid in self._space_affected_ids:
            it = self._items.get(sid)
            if it is not None:
                it.setPos(0.0, 0.0)
        if self._space_guide is not None:
            if self._space_guide.scene() is self._scene:
                self._scene.removeItem(self._space_guide)
            self._space_guide = None
        self._space_page = None
        self._space_start_y = 0.0
        self._space_delta_y = 0.0
        self._space_affected_ids = []
        self._space_min_top = 0.0
        self._space_max_bottom = 0.0

    def begin_insert_space(self, scene_pos: QPointF) -> None:
        self._cancel_insert_space()
        pi = self.page_for_scene_pos(scene_pos)
        local_pos = self._scene_to_active_local(scene_pos, pi)
        cut_y = local_pos.y()
        pid = pi.page_id

        affected: list[str] = []
        min_top = float("inf")
        max_bottom = 0.0
        for sid in self._page_strokes.get(pid, ()):
            item = self._items.get(sid)
            if item is None:
                continue
            pts = item.stroke.points
            if not pts:
                continue
            cy = sum(p[1] for p in pts) / len(pts)
            if cy >= cut_y:
                affected.append(sid)
                ys = [p[1] for p in pts]
                min_top = min(min_top, min(ys))
                max_bottom = max(max_bottom, max(ys))

        self._space_page = pi
        self._space_start_y = cut_y
        self._space_delta_y = 0.0
        self._space_affected_ids = affected
        self._space_min_top = min_top if affected else cut_y
        self._space_max_bottom = max_bottom if affected else cut_y
        self._space_guide = SpaceGuideItem(pi.page.width, cut_y, self._accent, parent=pi)
        self.viewport().setCursor(Qt.CursorShape.SizeVerCursor)

    def extend_insert_space(self, scene_pos: QPointF) -> None:
        if self._space_guide is None or self._space_page is None:
            return
        pi = self._space_page
        local_pos = pi.mapFromScene(scene_pos)
        raw_dy = local_pos.y() - self._space_start_y
        can_grow = len(self._pages) == 1 and not pi.is_pdf

        if self.is_infinite:
            dy = raw_dy
        elif self._space_affected_ids:
            dy = max(raw_dy, -self._space_min_top)
            if not can_grow:
                max_down = max(0.0, pi.page.height - self._space_max_bottom)
                dy = min(dy, max_down)
        else:
            dy = max(raw_dy, -self._space_start_y)
            if not can_grow:
                dy = min(dy, pi.page.height - self._space_start_y)

        self._space_delta_y = dy
        self._space_guide.set_delta(dy)
        for sid in self._space_affected_ids:
            it = self._items.get(sid)
            if it is not None:
                it.setPos(0.0, dy)
        if can_grow and dy > 0.0 and self._space_affected_ids:
            self._maybe_grow_single_blank_page(pi, self._space_max_bottom + dy)

    def end_insert_space(self) -> int:
        if self._space_guide is None:
            return 0
        pi = self._space_page
        dy = self._space_delta_y
        affected = list(self._space_affected_ids)
        if self._space_guide.scene() is self._scene:
            self._scene.removeItem(self._space_guide)
        self._space_guide = None
        self._space_page = None
        self._space_start_y = 0.0
        self._space_delta_y = 0.0
        self._space_affected_ids = []
        self._space_min_top = 0.0
        self._space_max_bottom = 0.0
        self._apply_cursor()

        moved = abs(dy) > 0.5
        changes: list[tuple[str, list[tuple[float, float, float]], list[tuple[float, float, float]]]] = []
        for sid in affected:
            it = self._items.get(sid)
            if it is None:
                continue
            it.setPos(0.0, 0.0)
            if moved:
                old_pts = list(it.stroke.points)
                new_pts = [(x, y + dy, p) for x, y, p in old_pts]
                it.rebuild_from_points(new_pts)
                it.finalize()
                changes.append((sid, old_pts, new_pts))

        if changes:
            if pi is not None:
                bottom = max(
                    (it.boundingRect().bottom() for sid in affected if (it := self._items.get(sid)) is not None),
                    default=0.0,
                )
                self._maybe_grow_single_blank_page(pi, bottom)
            label = "Abrir espaço vertical" if dy > 0 else "Fechar espaço vertical"
            self.strokesTransformed.emit(changes, label)
        return len(changes)

    def _begin_interaction(self, pos: QPointF, pressure: float) -> None:
        self.interactionStarted.emit()
        scene_pos = self._to_scene(pos)
        self._passive_tape_click_vp = None
        self._passive_tape_click_id = None
        if self._shift_text_select and not self._temp_eraser and self.has_pdf_pages:
            pi = self.page_for_scene_pos(scene_pos)
            if pi.is_pdf and pi.contains(pi.mapFromScene(scene_pos)):
                self._begin_pdf_text_select(pi, scene_pos)
                return
        if (
            self._read_only
            or self._space_down
            or self._temp_pan
            or (self._tool == TOOL_HAND and not self._temp_eraser)
        ):
            if not self._space_down and not self._temp_pan:
                hit_tape = self.tape_at(scene_pos)
                if hit_tape is not None:
                    self._passive_tape_click_vp = QPointF(pos)
                    self._passive_tape_click_id = hit_tape.id
            self._begin_pan(pos)
            return

        # Interação com imagem selecionada (ex.: logo após Ctrl+V) ou ferramenta Selecionar
        if not self._temp_eraser and self._selected_image_id is not None:
            sel = self._image_items.get(self._selected_image_id)
            if sel is not None:
                sel_local = sel.mapFromScene(scene_pos)
                handle = sel.hit_handle(sel_local, self.scale_factor)
                if handle is not None:
                    self._begin_image_drag(sel, handle, scene_pos)
                    return
                if sel.rect().contains(sel_local):
                    self._begin_image_drag(sel, "move", scene_pos)
                    return
            self.select_image(None)

        # Interação com seleção ativa por laço (mover ou redimensionar pelas alças)
        if not self._temp_eraser and self._selection_box is not None and self._selected_stroke_ids:
            box_local = self._selection_box.mapFromScene(scene_pos)
            handle = self._selection_box.hit_handle(box_local, self.scale_factor)
            if handle is not None:
                self._begin_lasso_drag(handle, scene_pos)
                return
            if self._selection_box.rect().contains(box_local):
                self._begin_lasso_drag("move", scene_pos)
                return
            self.clear_stroke_selection()

        if self._tool == TOOL_LASSO and not self._temp_eraser:
            self.clear_pdf_text_selection()
            self.begin_lasso(scene_pos)
            return

        if self._tool == TOOL_INSERT_SPACE and not self._temp_eraser:
            self.clear_pdf_text_selection()
            self.begin_insert_space(scene_pos)
            return

        if self._tool == TOOL_SELECT and not self._temp_eraser:
            hit_tape = self.tape_at(scene_pos)
            if hit_tape is not None:
                self._passive_tape_click_vp = QPointF(pos)
                self._passive_tape_click_id = hit_tape.id
            hit = self._image_at(scene_pos)
            if hit is not None:
                self._passive_tape_click_vp = None
                self._passive_tape_click_id = None
                self.clear_pdf_text_selection()
                self.select_image(hit.image.id)
                self._begin_image_drag(hit, "move", scene_pos)
            else:
                self.select_image(None)
                pi = self.page_for_scene_pos(scene_pos)
                if pi.is_pdf and pi.contains(pi.mapFromScene(scene_pos)):
                    self._begin_pdf_text_select(pi, scene_pos)
                else:
                    self.clear_pdf_text_selection()
            return

        self.clear_pdf_text_selection()
        if self._tool == TOOL_ERASER or self._temp_eraser:
            self._erasing = True
            self._erased = []
            self._erased_pages_accum = {}
            self._erased_tapes = []
            self._erased_tape_pages_accum = {}
            self._last_erase_pos = None
            self.erase_at(scene_pos)
        elif self._tool == TOOL_LASER:
            self.begin_laser(scene_pos)
        elif self._tool == TOOL_TAPE:
            shift_down = bool(
                QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            self.begin_tape_drag(scene_pos, lock_axis=shift_down)
        elif self._tool == TOOL_SHAPE and self._shape_kind != SHAPE_AUTO:
            shift_down = bool(
                QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            self.begin_shape_drag(scene_pos, lock_aspect=shift_down)
        else:
            self.begin_stroke(scene_pos, pressure, viewport_pos=pos)

    def _continue_interaction(self, pos: QPointF, pressure: float) -> None:
        if self._passive_tape_click_vp is not None:
            d = pos - self._passive_tape_click_vp
            if math.hypot(d.x(), d.y()) >= 6.0:
                self._passive_tape_click_vp = None
                self._passive_tape_click_id = None
        if self._pdf_sel_dragging:
            self._extend_pdf_text_select(self._to_scene(pos))
        elif self._panning:
            self._do_pan(pos)
        elif self._img_drag_mode is not None:
            self._do_image_drag(self._to_scene(pos))
        elif self._lasso_drag_mode is not None:
            self._do_lasso_drag(self._to_scene(pos))
        elif self._lasso_path_item is not None:
            self.extend_lasso(self._to_scene(pos))
        elif self._space_guide is not None:
            self.extend_insert_space(self._to_scene(pos))
        elif self._erasing:
            self.erase_at(self._to_scene(pos))
        elif self._laser_active:
            self.extend_laser(self._to_scene(pos))
        elif self._tape_preview is not None:
            shift_down = bool(
                QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            self.extend_tape_drag(self._to_scene(pos), lock_axis=shift_down)
        elif self._shape_preview is not None:
            shift_down = bool(
                QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            self.extend_shape_drag(self._to_scene(pos), lock_aspect=shift_down)
        elif self._current is not None:
            self.extend_stroke(self._to_scene(pos), pressure, viewport_pos=pos)

    def _end_interaction(self) -> None:
        passive_tid = self._passive_tape_click_id
        self._passive_tape_click_vp = None
        self._passive_tape_click_id = None
        if self._pdf_sel_dragging:
            self._end_pdf_text_select()
            if passive_tid is not None and not self._pdf_sel_text:
                self.toggle_tape_revealed(passive_tid, emit_signal=not self._read_only)
        elif self._panning:
            self._end_pan()
            if passive_tid is not None:
                self.toggle_tape_revealed(passive_tid, emit_signal=not self._read_only)
        elif self._img_drag_mode is not None:
            self._end_image_drag()
        elif self._lasso_drag_mode is not None:
            self._end_lasso_drag()
        elif self._lasso_path_item is not None:
            self.end_lasso()
        elif self._space_guide is not None:
            self.end_insert_space()
        elif self._erasing:
            self._erasing = False
            self._last_erase_pos = None
            erased, self._erased = self._erased, []
            erased_pages, self._erased_pages_accum = self._erased_pages_accum, {}
            erased_tapes, self._erased_tapes = self._erased_tapes, []
            erased_tape_pages, self._erased_tape_pages_accum = self._erased_tape_pages_accum, {}
            if erased:
                self._last_erased_pages = erased_pages
                self.strokesErased.emit(erased)
            if erased_tapes:
                self._last_erased_tape_pages = erased_tape_pages
                self.tapesErased.emit(erased_tapes)
        elif self._laser_active:
            self.end_laser()
        elif self._tape_preview is not None:
            self.end_tape_drag()
        elif self._shape_preview is not None:
            self.end_shape_drag()
        elif self._current is not None:
            self.end_stroke()
        elif passive_tid is not None:
            self.toggle_tape_revealed(passive_tid, emit_signal=not self._read_only)
        self._temp_eraser = False
        self._temp_pan = False
        self._shift_text_select = False

    # ------------------------------------------------------------------ #
    # Eventos: caneta (prioridade), mouse (fallback) e drag-and-drop     #
    # ------------------------------------------------------------------ #

    def _is_tablet_eraser(self, event: QTabletEvent) -> bool:
        """Retorna True para ponta borracha física ou botão lateral (quando habilitado nas preferências)."""
        if event.pointerType() == QPointingDevice.PointerType.Eraser:
            return True
        if not self._pen_settings.botao_borracha:
            return False
        side_buttons = Qt.MouseButton.RightButton | Qt.MouseButton.MiddleButton
        return bool(event.buttons() & side_buttons) or event.button() in (
            Qt.MouseButton.RightButton,
            Qt.MouseButton.MiddleButton,
        )

    def _is_tablet_side_pan(self, event: QTabletEvent) -> bool:
        """Retorna True para arraste de tela com botão lateral (direito/meio) da caneta."""
        if self._is_tablet_eraser(event):
            return False
        side_buttons = Qt.MouseButton.RightButton | Qt.MouseButton.MiddleButton
        return bool(event.buttons() & side_buttons) or event.button() in (
            Qt.MouseButton.RightButton,
            Qt.MouseButton.MiddleButton,
        )

    def tabletEvent(self, event: QTabletEvent) -> None:
        # Aceitar impede que o Qt sintetize eventos de mouse (duplicação em Wayland/Linux).
        event.accept()
        etype = event.type()
        pos = event.position()
        pressure = float(event.pressure())
        if etype == QTabletEvent.Type.TabletMove and not self.is_tablet_active and not (pressure > 0.0):
            # Garantia explícita contra hover no ar: pressure == 0.0 nunca inicia traço nem bloqueia o mouse.
            return
        self._last_tablet_ts = time.monotonic()
        if etype == QTabletEvent.Type.TabletPress:
            self.setFocus()
            if self.is_tablet_active and self._tablet_pressure_started:
                # Traço já iniciado no primeiro contato (TabletMove com pressure > 0):
                # promove para estado pressionado sem reiniciar nem perder os primeiros milímetros.
                self._tablet_pressure_started = False
                self._continue_interaction(pos, pressure)
                return
            self.is_tablet_active = True
            self._tablet_pressure_started = False
            self._temp_eraser = self._is_tablet_eraser(event)
            self._temp_pan = self._is_tablet_side_pan(event)
            self._begin_interaction(pos, pressure)
        elif etype == QTabletEvent.Type.TabletMove:
            if not self.is_tablet_active:
                # Qualquer contato físico real (pressure > 0.0, ex.: 0.005) inicia o traço imediatamente.
                self.is_tablet_active = True
                self._tablet_pressure_started = True
                self.setFocus()
                self._temp_eraser = self._is_tablet_eraser(event)
                self._temp_pan = self._is_tablet_side_pan(event)
                self._begin_interaction(pos, pressure)
                return
            if (
                self._tablet_pressure_started
                and not (pressure > 0.0)
                and event.buttons() == Qt.MouseButton.NoButton
            ):
                # Contato leve encerrado sem ter disparado TabletPress/TabletRelease: finaliza o traço.
                self._end_interaction()
                self.is_tablet_active = False
                self._tablet_pressure_started = False
                return
            if not self._temp_pan:
                want_eraser = self._is_tablet_eraser(event)
                if want_eraser and not self._temp_eraser and self._tool != TOOL_ERASER:
                    if self._laser_active:
                        self.end_laser()
                    elif self._current is not None:
                        if len(self._current.stroke.points) <= 2:
                            self._hold_timer.stop()
                            self._chalk_sound.stop()
                            self._scene.removeItem(self._current)
                            self._current = None
                            self._active_page = None
                            self._one_euro = None
                            self._width_modulator = None
                            self._raw_points = []
                            self.strokeEnded.emit()
                        else:
                            self.end_stroke()
                    self._temp_eraser = True
                    self._erasing = True
                    self._erased = []
                    self._erased_pages_accum = {}
                    self._last_erase_pos = None
                elif not want_eraser and self._temp_eraser and self._tool != TOOL_ERASER:
                    self._temp_eraser = False
                    if self._erasing:
                        self._erasing = False
                        self._last_erase_pos = None
                        erased, self._erased = self._erased, []
                        erased_pages, self._erased_pages_accum = self._erased_pages_accum, {}
                        if erased:
                            self._last_erased_pages = erased_pages
                            self.strokesErased.emit(erased)
            self._continue_interaction(pos, pressure)
        elif etype == QTabletEvent.Type.TabletRelease:
            if self.is_tablet_active:
                self._end_interaction()
            self.is_tablet_active = False
            self._tablet_pressure_started = False

    def _mouse_blocked(self) -> bool:
        return self.is_tablet_active or (time.monotonic() - self._last_tablet_ts) < TABLET_MOUSE_GUARD_S

    def _show_image_context_menu(self, item: CanvasImageItem, global_pos) -> None:
        menu = QMenu(self)
        act_select = menu.addAction(i18n.tr("draw.ctx.move_resize"))
        act_remove = menu.addAction(i18n.tr("draw.ctx.remove_image"))
        chosen = menu.exec(global_pos)
        if chosen is act_select:
            self.select_image(item.image.id)
        elif chosen is act_remove:
            self.select_image(item.image.id)
            self.delete_selected_image()

    def mousePressEvent(self, event) -> None:
        event.accept()
        if self._mouse_blocked():
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_by_middle = True
            self._begin_pan(event.position())
        elif event.button() == Qt.MouseButton.RightButton:
            self._pan_by_right = True
            self._right_press_pos = QPointF(event.position())
            self._right_pan_moved = False
            self._begin_pan(event.position())
        elif event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            self._shift_text_select = (
                self._tool not in (TOOL_SHAPE, TOOL_TAPE)
                and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            )
            self._mouse_drawing = True
            self._begin_interaction(event.position(), 1.0)

    def mouseMoveEvent(self, event) -> None:
        event.accept()
        if self._mouse_blocked():
            return
        if self._pan_by_right and not self._right_pan_moved:
            d = event.position() - self._right_press_pos
            if math.hypot(d.x(), d.y()) >= 4.0:
                self._right_pan_moved = True
        if self._panning or self._mouse_drawing:
            self._continue_interaction(event.position(), 1.0)

    def mouseReleaseEvent(self, event) -> None:
        event.accept()
        if event.button() == Qt.MouseButton.MiddleButton and self._pan_by_middle:
            self._end_pan()
        elif event.button() == Qt.MouseButton.RightButton and self._pan_by_right:
            moved = self._right_pan_moved
            self._end_pan()
            if not moved:
                scene_pos = self._to_scene(event.position())
                lasso_menu = self._build_lasso_selection_context_menu()
                if lasso_menu is not None:
                    lasso_menu.exec(event.globalPosition().toPoint())
                else:
                    hit = self._image_at(scene_pos)
                    if hit is not None:
                        self._show_image_context_menu(hit, event.globalPosition().toPoint())
                    else:
                        menu = self._build_pdf_selection_context_menu()
                        if menu is not None:
                            menu.exec(event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.LeftButton and self._mouse_drawing:
            self._mouse_drawing = False
            self._end_interaction()

    def contextMenuEvent(self, event) -> None:
        lasso_menu = self._build_lasso_selection_context_menu()
        if lasso_menu is not None:
            lasso_menu.exec(event.globalPos())
            event.accept()
            return
        menu = self._build_pdf_selection_context_menu()
        if menu is not None:
            menu.exec(event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)

    @staticmethod
    def _dropped_image_paths(mime) -> list[Path]:
        if mime is None or not mime.hasUrls():
            return []
        paths: list[Path] = []
        for url in mime.urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.is_file() and p.suffix.lower() in storage.IMAGE_SUFFIXES:
                    paths.append(p)
        return paths

    def dragEnterEvent(self, event) -> None:
        if not self._read_only and self._dropped_image_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if not self._read_only and self._dropped_image_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if self._read_only:
            event.ignore()
            return
        paths = self._dropped_image_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            raw_pos = self._to_scene(event.position())
            scene_pos = raw_pos if self.is_infinite else self._clamp_to_page(raw_pos)
            self.imageFilesDropped.emit(paths, scene_pos)
            return
        super().dropEvent(event)

    def wheelEvent(self, event) -> None:
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            dy = event.angleDelta().y()
            if dy:
                clamped_dy = max(-240, min(240, dy))
                self.zoom_by(WHEEL_ZOOM_STEP ** (clamped_dy / 120.0), anchor_pos=event.position())
            event.accept()
            return

        pixel = event.pixelDelta()
        angle = event.angleDelta()
        use_pixel_delta = not pixel.isNull() and (
            event.phase() != Qt.ScrollPhase.NoScrollPhase or angle.isNull()
        )
        if use_pixel_delta:
            dx = float(pixel.x()) * WHEEL_PIXEL_DELTA_SCALE
            dy = float(pixel.y()) * WHEEL_PIXEL_DELTA_SCALE
        else:
            dx = (float(angle.x()) / 120.0) * WHEEL_SCROLL_STEP_PX
            dy = (float(angle.y()) / 120.0) * WHEEL_SCROLL_STEP_PX

        if (mods & Qt.KeyboardModifier.ShiftModifier) and dx == 0.0 and dy != 0.0:
            dx, dy = dy, 0.0

        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        if dx != 0.0 and hbar is not None:
            step_x = round(dx)
            if step_x == 0:
                step_x = 1 if dx > 0 else -1
            hbar.setValue(hbar.value() - step_x)
        if dy != 0.0 and vbar is not None:
            step_y = round(dy)
            if step_y == 0:
                step_y = 1 if dy > 0 else -1
            vbar.setValue(vbar.value() - step_y)

        if self.is_infinite and (dx != 0.0 or dy != 0.0):
            vp = self.viewport()
            vis = self.mapToScene(vp.rect()).boundingRect()
            sr = self._scene.sceneRect()
            margin = 2000.0
            if (
                vis.left() < sr.left() + margin
                or vis.right() > sr.right() - margin
                or vis.top() < sr.top() + margin
                or vis.bottom() > sr.bottom() - margin
            ):
                self._scene.setSceneRect(sr.united(vis.adjusted(-6000.0, -6000.0, 6000.0, 6000.0)))
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat() and not self._space_down:
                self._space_down = True
                if not self._panning:
                    self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self._selected_stroke_ids:
                self.strokeDeleteRequested.emit()
                event.accept()
                return
            if self._selected_image_id is not None:
                self.delete_selected_image()
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape:
            if self._space_guide is not None:
                self._cancel_insert_space()
                self._apply_cursor()
                event.accept()
                return
            if self._selected_stroke_ids or self._lasso_path_item is not None:
                self._cancel_lasso_path()
                self.clear_stroke_selection()
                event.accept()
                return
            if self._selected_image_id is not None:
                self.select_image(None)
                event.accept()
                return
            if self._pdf_sel_text or self._pdf_sel_dragging:
                self.clear_pdf_text_selection()
                event.accept()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space_down = False
                if not self._panning:
                    self._apply_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        self._space_down = False
        if self._laser_active:
            self._mouse_drawing = False
            self.end_laser()
        if not self._panning:
            self._apply_cursor()
        super().focusOutEvent(event)

    @property
    def pen_cursor_style(self) -> str:
        return self._pen_cursor_style

    def set_pen_cursor_style(self, style: str) -> None:
        normalized = style if style in PEN_CURSOR_STYLES else DEFAULT_PEN_CURSOR
        if normalized != self._pen_cursor_style:
            self._pen_cursor_style = normalized
            self._cached_pen_cursor = None
        self._apply_cursor()

    def _ring_cursor_diameter(self) -> float:
        if self._tool == TOOL_ERASER:
            raw = self._eraser_radius_px * 2.0
        else:
            raw = self._width * max(self.scale_factor, 0.1)
        return min(max(raw, RING_CURSOR_MIN_PX), RING_CURSOR_MAX_PX)

    def is_current_surface_dark(self) -> bool:
        """Retorna True se o fundo da página/papel ativo for escuro."""
        pi = self.current_page_item()
        if pi is not None:
            return pi.is_dark_surface()
        if self._background_color is not None:
            return is_dark_color(self._background_color)
        return self._dark

    def resolve_active_color(self, color: str | None = None) -> str:
        """Resolve uma cor (ou a cor atual da caneta) conforme o fundo da página/papel ativo."""
        token = self._color if color is None else color
        return resolve_color(token, self.is_current_surface_dark())

    def _dot_cursor_color(self) -> str:
        if self._tool == TOOL_ERASER:
            return ERASER_DOT_COLOR
        return self.resolve_active_color()

    def _build_pen_cursor(self) -> QCursor:
        style = self._pen_cursor_style
        if style == PEN_CURSOR_CROSS:
            return QCursor(Qt.CursorShape.CrossCursor)
        key_diameter = round(self._ring_cursor_diameter()) if style == PEN_CURSOR_RING else 0
        key_color = self._dot_cursor_color() if style == PEN_CURSOR_DOT else ""
        if self._cached_pen_cursor is not None:
            cached_style, cached_d, cached_color, cached_cursor = self._cached_pen_cursor
            if cached_style == style and cached_d == key_diameter and cached_color == key_color:
                return cached_cursor
        cursor = build_pen_cursor(
            style,
            float(key_diameter),
            color=key_color or None,
        )
        self._cached_pen_cursor = (style, key_diameter, key_color, cursor)
        return cursor

    def _refresh_dot_cursor(self) -> None:
        if self._pen_cursor_style == PEN_CURSOR_DOT and self._tool in (TOOL_PEN, TOOL_CHALK, TOOL_ERASER):
            self._apply_cursor()

    def _refresh_ring_cursor(self) -> None:
        if self._pen_cursor_style == PEN_CURSOR_RING and self._tool in (TOOL_PEN, TOOL_CHALK, TOOL_ERASER):
            self._apply_cursor()

    def _apply_cursor(self) -> None:
        if self._tool == TOOL_SELECT:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        elif self._tool == TOOL_HAND:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._tool == TOOL_INSERT_SPACE:
            self.viewport().setCursor(Qt.CursorShape.SizeVerCursor)
        elif self._tool in (TOOL_PEN, TOOL_CHALK, TOOL_ERASER):
            self.viewport().setCursor(self._build_pen_cursor())
        else:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    # ------------------------------------------------------------------ #
    # Zoom / navegação                                                   #
    # ------------------------------------------------------------------ #

    @property
    def left_dock_padding(self) -> float:
        return self._left_dock_padding

    def set_left_dock_padding(self, padding_px: float) -> None:
        """Define o padding horizontal esquerdo (em px de tela) reservado ao dock lateral sem deslocar o scroll."""
        val = max(0.0, float(padding_px))
        if abs(val - self._left_dock_padding) < 0.5:
            return
        vbar = self.verticalScrollBar()
        prev_v = vbar.value() if vbar is not None else None
        self._left_dock_padding = val
        self._update_scene_rect()
        if vbar is not None and prev_v is not None:
            vbar.setValue(prev_v)

    def fit_scale(self) -> float:
        if self.is_infinite:
            return 1.0
        usable_w = max(200.0, float(self.viewport().width()) - self._left_dock_padding)
        if usable_w > 760.0:
            target_w = min(usable_w - 48.0, usable_w * FIT_WIDTH_WIDESCREEN_RATIO)
        else:
            target_w = max(200.0, usable_w - 40.0)
        cur = self.current_page_item()
        page_w = cur.page.width if cur is not None else PAGE_WIDTH
        return min(max(target_w / max(page_w, 1.0), MIN_SCALE), FIT_WIDTH_MAX_SCALE)

    def zoom_percent(self) -> int:
        base = self.fit_scale()
        return max(1, round((self.scale_factor / max(base, 1e-6)) * 100))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._manual_zoom and self._pages and not self.is_infinite:
            self.reset_view(scroll_to_top=False)

    def zoom_by(self, factor: float, anchor_pos: QPointF | None = None) -> None:
        current = self.scale_factor
        target = min(max(current * factor, MIN_SCALE), MAX_SCALE)
        if abs(target - current) < 1e-9:
            return
        self._manual_zoom = True
        if anchor_pos is None:
            anchor = QPointF(self.viewport().width() / 2.0, self.viewport().height() / 2.0)
        else:
            anchor = QPointF(anchor_pos)
        before_scene = self._to_scene(anchor)

        ratio = target / current
        self.scale(ratio, ratio)

        after_vp = self.viewportTransform().map(before_scene)
        delta = after_vp - anchor
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        hbar.setValue(hbar.value() + round(delta.x()))
        vbar.setValue(vbar.value() + round(delta.y()))
        self._refresh_ring_cursor()
        self.zoomChanged.emit(self.scale_factor)
        self._emit_current_page(force=False)

    def set_zoom_scale(self, scale: float) -> None:
        """Define o fator de zoom absoluto (usado ao restaurar a posição de leitura salva)."""
        target = min(max(float(scale), MIN_SCALE), MAX_SCALE)
        if abs(target - self.scale_factor) >= 1e-9:
            self._manual_zoom = True
            self.resetTransform()
            self.scale(target, target)
        self._refresh_ring_cursor()
        self.zoomChanged.emit(self.scale_factor)

    def reset_view(self, scroll_to_top: bool = True) -> None:
        """Ajusta a visualização: no modo paginado ajusta à largura; no infinito centraliza conteúdo ou (0, 0)."""
        self._manual_zoom = False
        if self.is_infinite:
            self._update_scene_rect()
            self.resetTransform()
            self.scale(1.0, 1.0)
            bounds = self.content_bounding_rect()
            center = bounds.center() if (bounds is not None and not bounds.isNull()) else QPointF(0.0, 0.0)
            self.centerOn(center)
            self._refresh_ring_cursor()
            self.zoomChanged.emit(self.scale_factor)
            self._emit_current_page(force=True)
            return

        cur = self.current_page_item()
        page_w = cur.page.width if cur is not None else PAGE_WIDTH
        scale = self.fit_scale()
        center_x = page_w / 2.0 - (self._left_dock_padding / (2.0 * max(scale, 1e-6)))
        if scroll_to_top:
            self.resetTransform()
            self.scale(scale, scale)
            self.centerOn(center_x, 0.0)
            self.verticalScrollBar().setValue(self.verticalScrollBar().minimum())
        else:
            vp = self.viewport()
            cur_y = self._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0)).y()
            half_view_h = vp.height() / (2.0 * max(scale, 1e-6))
            max_y = max(self._content_bottom, 0.0) + half_view_h
            target_y = max(0.0, min(cur_y, max_y))
            self.resetTransform()
            self.scale(scale, scale)
            self.centerOn(center_x, target_y)
            if target_y <= half_view_h:
                self.verticalScrollBar().setValue(self.verticalScrollBar().minimum())
        self._refresh_ring_cursor()
        self.zoomChanged.emit(self.scale_factor)
        self._emit_current_page(force=True)

    # ------------------------------------------------------------------ #
    # Fundo (área externa ou papel infinito com pauta dinâmica)          #
    # ------------------------------------------------------------------ #

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        if not self.is_infinite:
            painter.fillRect(rect, QColor(self._gutter))
            return

        pi = self._pages[0] if self._pages else None
        if pi is not None:
            paper_hex = pi.effective_paper_color()
            grid_hex = pi.effective_grid_color()
            bg = pi.effective_background()
            spacing = pi.effective_grid_spacing()
        else:
            paper_hex = self._background_color if self._background_color is not None else self._paper
            grid_hex = adaptive_pattern_color(self._background_color) if self._background_color is not None else self._grid
            bg = self._background
            spacing = self._grid_spacing

        if bg == "grid":
            draw_pixel_aligned_grid(painter, rect, paper_hex, grid_hex, spacing)
        elif bg in ("dots", "lines"):
            tile = pattern_tile_pixmap(bg, paper_hex, grid_hex, spacing)
            painter.fillRect(rect, QBrush(tile))
        else:
            painter.fillRect(rect, QColor(paper_hex))
