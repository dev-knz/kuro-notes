"""Integração PyMuPDF: renderização lazy de alta nitidez com cache LRU e exportação de PDF anotado."""

from __future__ import annotations

import os
import tempfile
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage, QPixmap

from .drawing_model import (
    DEFAULT_BACKGROUND,
    DEFAULT_BLANK_PAGE_HEIGHT,
    DEFAULT_GRID_SPACING,
    HIGHLIGHTER_ALPHA,
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    PAGE_WIDTH,
    DrawingPage,
    is_dark_color,
    new_page_id,
    normalize_grid_spacing,
    normalize_portable_path,
    resolve_color,
    resolve_portable_path,
    segment_width_for_pressure,
)

try:
    import pymupdf as fitz  # PyMuPDF >= 1.24 (sem FutureWarning)
except ImportError:  # pragma: no cover - fallback para instalações antigas
    try:
        import fitz  # type: ignore[no-redef]
    except ImportError:
        fitz = None  # type: ignore[assignment]

PDF_RENDER_SCALE = 2.0        # fitz.Matrix(2.0, 2.0) -> alta nitidez (~144–200 DPI)
PDF_PIXMAP_CACHE_MAX = 24     # máx. páginas rasterizadas simultâneas em RAM (LRU)
PDF_A4_WIDTH_PT = 595.28      # largura padrão A4 em pontos PDF (72 pt/in)
EXPORT_PATTERN_SPACING = float(DEFAULT_GRID_SPACING)


class PdfEngineError(Exception):
    """Erro amigável ao ler, renderizar ou exportar PDFs."""


def _require_fitz():
    if fitz is None:
        raise PdfEngineError(
            "PyMuPDF não está instalado. Instale o pacote `pymupdf` para abrir e exportar PDFs."
        )
    return fitz


def resolve_pdf_path(raw_path: str | None, base_dir: Path | None = None) -> Path | None:
    """Resolve `pdf_path` (POSIX `/`, Windows `\\` ou misto; relativo ao `.taedraw` ou absoluto)."""
    return resolve_portable_path(raw_path, base_dir=base_dir)


def _hex_to_rgb_unit(hex_color: str) -> tuple[float, float, float]:
    c = QColor(hex_color)
    return (c.redF(), c.greenF(), c.blueF())


PDF_THUMBNAIL_CACHE_MAX = 64  # máx. miniaturas em RAM (LRU)


class PdfDocumentCache:
    """Mantém documentos PyMuPDF abertos e cache LRU de QPixmaps por página para rolagem fluida."""

    def __init__(self, max_pixmaps: int = PDF_PIXMAP_CACHE_MAX) -> None:
        self._max_pixmaps = max(4, int(max_pixmaps))
        self._max_thumbnails = PDF_THUMBNAIL_CACHE_MAX
        self._docs: dict[Path, object] = {}
        self._pixmaps: OrderedDict[tuple[Path, int, float, bool], QPixmap] = OrderedDict()
        self._thumbnails: OrderedDict[tuple[Path, int, int, bool], QPixmap] = OrderedDict()

    def _open_doc(self, pdf_path: Path):
        mod = _require_fitz()
        key = pdf_path.resolve()
        doc = self._docs.get(key)
        if doc is not None:
            return doc
        if not key.is_file():
            return None
        try:
            doc = mod.open(str(key))
        except Exception:  # noqa: BLE001 - arquivo corrompido ou inacessível
            return None
        self._docs[key] = doc
        return doc

    def page_count(self, pdf_path: Path) -> int:
        doc = self._open_doc(pdf_path)
        return len(doc) if doc is not None else 0

    def get_toc(self, pdf_path: Path) -> list[tuple[int, str, int]]:
        """Retorna o sumário embutido do PDF como lista de `(level, title, page_index_0based)`."""
        doc = self._open_doc(pdf_path)
        if doc is None:
            return []
        total = len(doc)
        if total <= 0:
            return []
        try:
            raw_toc = doc.get_toc(simple=True)
        except Exception:  # noqa: BLE001
            return []
        entries: list[tuple[int, str, int]] = []
        for item in raw_toc:
            if not isinstance(item, (list, tuple)) or len(item) < 3:
                continue
            level = max(1, int(item[0]))
            title = str(item[1] or "").strip()
            page_1based = int(item[2])
            if not title or page_1based < 1:
                continue
            page_idx = min(total - 1, page_1based - 1)
            entries.append((level, title, page_idx))
        return entries

    def search_page(
        self,
        pdf_path: Path,
        page_index: int,
        query: str,
    ) -> list[tuple[float, float, float, float]]:
        """Busca texto em uma página do PDF e retorna retângulos normalizados `(nx0, ny0, nx1, ny1)`."""
        needle = (query or "").strip()
        if not needle or page_index < 0:
            return []
        doc = self._open_doc(pdf_path)
        if doc is None or page_index >= len(doc):
            return []
        try:
            page = doc.load_page(page_index)
            prect = page.rect
            pw = max(float(prect.width), 1.0)
            ph = max(float(prect.height), 1.0)
            rects = page.search_for(needle)
        except Exception:  # noqa: BLE001
            return []
        normalized: list[tuple[float, float, float, float]] = []
        for r in rects:
            nx0 = max(0.0, min(1.0, float(r.x0) / pw))
            ny0 = max(0.0, min(1.0, float(r.y0) / ph))
            nx1 = max(0.0, min(1.0, float(r.x1) / pw))
            ny1 = max(0.0, min(1.0, float(r.y1) / ph))
            if nx1 > nx0 and ny1 > ny0:
                normalized.append((nx0, ny0, nx1, ny1))
        return normalized

    def extract_page_text(self, pdf_path: Path, page_index: int) -> str:
        """Extrai o texto simples da página `page_index` (0-based) do PDF."""
        if page_index < 0:
            return ""
        doc = self._open_doc(pdf_path)
        if doc is None or page_index >= len(doc):
            return ""
        try:
            return str(doc.load_page(page_index).get_text("text") or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    def extract_text_in_rect(
        self,
        pdf_path: Path,
        page_index: int,
        norm_rect: tuple[float, float, float, float],
    ) -> tuple[str, list[tuple[float, float, float, float]]]:
        """Extrai o texto e caixas normalizadas das palavras que intersectam `norm_rect`."""
        if page_index < 0:
            return "", []
        rx0, ry0, rx1, ry1 = norm_rect
        x0, x1 = min(rx0, rx1), max(rx0, rx1)
        y0, y1 = min(ry0, ry1), max(ry0, ry1)
        x0, y0 = max(0.0, min(1.0, float(x0))), max(0.0, min(1.0, float(y0)))
        x1, y1 = max(0.0, min(1.0, float(x1))), max(0.0, min(1.0, float(y1)))
        if x1 <= x0 or y1 <= y0:
            return "", []

        doc = self._open_doc(pdf_path)
        if doc is None or page_index >= len(doc):
            return "", []
        try:
            page = doc.load_page(page_index)
            prect = page.rect
            pw = max(float(prect.width), 1.0)
            ph = max(float(prect.height), 1.0)
            words = page.get_text("words") or []
        except Exception:  # noqa: BLE001
            return "", []

        px0, py0, px1, py1 = x0 * pw, y0 * ph, x1 * pw, y1 * ph
        selected_words: list[tuple[int, int, int, float, float, float, float, str]] = []
        for entry in words:
            if len(entry) < 8:
                continue
            wx0, wy0, wx1, wy1, token, block_no, line_no, word_no = entry[:8]
            if wx1 < px0 or wx0 > px1 or wy1 < py0 or wy0 > py1:
                continue
            text_token = str(token or "").strip()
            if not text_token:
                continue
            selected_words.append(
                (int(block_no), int(line_no), int(word_no), float(wx0), float(wy0), float(wx1), float(wy1), text_token)
            )

        if not selected_words:
            return "", []

        selected_words.sort(key=lambda item: (item[0], item[1], item[2]))

        lines: list[list[str]] = []
        line_rects: list[tuple[float, float, float, float]] = []
        current_key: tuple[int, int] | None = None
        cur_tokens: list[str] = []
        cur_box: list[float] | None = None

        for block_no, line_no, _word_no, wx0, wy0, wx1, wy1, tok in selected_words:
            key = (block_no, line_no)
            if current_key != key:
                if cur_tokens and cur_box is not None:
                    lines.append(cur_tokens)
                    line_rects.append(
                        (
                            max(0.0, min(1.0, cur_box[0] / pw)),
                            max(0.0, min(1.0, cur_box[1] / ph)),
                            max(0.0, min(1.0, cur_box[2] / pw)),
                            max(0.0, min(1.0, cur_box[3] / ph)),
                        )
                    )
                current_key = key
                cur_tokens = [tok]
                cur_box = [wx0, wy0, wx1, wy1]
            else:
                cur_tokens.append(tok)
                assert cur_box is not None
                cur_box[0] = min(cur_box[0], wx0)
                cur_box[1] = min(cur_box[1], wy0)
                cur_box[2] = max(cur_box[2], wx1)
                cur_box[3] = max(cur_box[3], wy1)

        if cur_tokens and cur_box is not None:
            lines.append(cur_tokens)
            line_rects.append(
                (
                    max(0.0, min(1.0, cur_box[0] / pw)),
                    max(0.0, min(1.0, cur_box[1] / ph)),
                    max(0.0, min(1.0, cur_box[2] / pw)),
                    max(0.0, min(1.0, cur_box[3] / ph)),
                )
            )

        joined = "\n".join(" ".join(tokens) for tokens in lines).strip()
        return joined, line_rects

    def render_thumbnail(
        self,
        pdf_path: Path,
        page_index: int,
        *,
        target_width: int = 124,
        invert_colors: bool = False,
    ) -> QPixmap:
        """Renderiza uma miniatura leve sob demanda com cache LRU separado."""
        if page_index < 0:
            return QPixmap()
        resolved = pdf_path.resolve()
        tw = max(48, min(240, int(target_width)))
        cache_key = (resolved, int(page_index), tw, bool(invert_colors))
        cached = self._thumbnails.get(cache_key)
        if cached is not None:
            self._thumbnails.move_to_end(cache_key)
            return cached

        doc = self._open_doc(resolved)
        if doc is None or page_index >= len(doc):
            return QPixmap()

        mod = _require_fitz()
        try:
            page = doc.load_page(page_index)
            pw = max(float(page.rect.width), 1.0)
            scale = max(0.15, min(0.75, float(tw) / pw))
            pix = page.get_pixmap(matrix=mod.Matrix(scale, scale), alpha=False)
            qimg = QImage(
                pix.samples,
                pix.width,
                pix.height,
                pix.stride,
                QImage.Format.Format_RGB888,
            ).copy()
            if invert_colors:
                qimg.invertPixels(QImage.InvertMode.InvertRgb)
            pm = QPixmap.fromImage(qimg)
        except Exception:  # noqa: BLE001
            return QPixmap()

        self._thumbnails[cache_key] = pm
        self._thumbnails.move_to_end(cache_key)
        while len(self._thumbnails) > self._max_thumbnails:
            self._thumbnails.popitem(last=False)
        return pm

    def render_page(
        self,
        pdf_path: Path,
        page_index: int,
        scale: float = PDF_RENDER_SCALE,
        invert_colors: bool = False,
    ) -> QPixmap:
        """Renderiza uma página de PDF sob demanda com alta nitidez e cache LRU."""
        if page_index < 0:
            return QPixmap()
        resolved = pdf_path.resolve()
        qscale = round(max(0.5, min(4.0, float(scale))), 2)
        cache_key = (resolved, int(page_index), qscale, bool(invert_colors))
        cached = self._pixmaps.get(cache_key)
        if cached is not None:
            self._pixmaps.move_to_end(cache_key)
            return cached

        doc = self._open_doc(resolved)
        if doc is None or page_index >= len(doc):
            return QPixmap()

        mod = _require_fitz()
        try:
            page = doc.load_page(page_index)
            mat = mod.Matrix(qscale, qscale)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            # Copia o buffer imediatamente para o QImage ser dono dos bytes após `pix` sair de escopo
            qimg = QImage(
                pix.samples,
                pix.width,
                pix.height,
                pix.stride,
                QImage.Format.Format_RGB888,
            ).copy()
            if invert_colors:
                qimg.invertPixels(QImage.InvertMode.InvertRgb)
            pm = QPixmap.fromImage(qimg)
        except Exception:  # noqa: BLE001
            return QPixmap()

        self._pixmaps[cache_key] = pm
        self._pixmaps.move_to_end(cache_key)
        while len(self._pixmaps) > self._max_pixmaps:
            self._pixmaps.popitem(last=False)
        return pm

    def clear_pixmaps(self) -> None:
        self._pixmaps.clear()
        self._thumbnails.clear()

    def close_all(self) -> None:
        self._pixmaps.clear()
        self._thumbnails.clear()
        for doc in self._docs.values():
            try:
                doc.close()
            except Exception:  # noqa: BLE001
                pass
        self._docs.clear()


def create_pdf_notebook_pages(pdf_path: Path, base_dir: Path | None = None) -> list[DrawingPage]:
    """Cria a lista ordenada de `DrawingPage` correspondente a todas as páginas de `pdf_path`."""
    mod = _require_fitz()
    resolved = pdf_path.resolve()
    if not resolved.is_file():
        raise PdfEngineError(f"Arquivo PDF não encontrado: {pdf_path}")

    stored_path = normalize_portable_path(resolved, base_dir=base_dir)

    try:
        doc = mod.open(str(resolved))
    except Exception as exc:  # noqa: BLE001
        raise PdfEngineError(f"Não foi possível abrir o PDF: {exc}") from exc

    pages: list[DrawingPage] = []
    try:
        for idx in range(len(doc)):
            rect = doc.load_page(idx).rect
            pw = max(float(rect.width), 1.0)
            ph = max(float(rect.height), 1.0)
            height = round(PAGE_WIDTH * (ph / pw), 2)
            pages.append(
                DrawingPage(
                    page_id=new_page_id(),
                    type=PAGE_TYPE_PDF,
                    pdf_path=stored_path,
                    pdf_page_index=idx,
                    width=PAGE_WIDTH,
                    height=height,
                )
            )
    finally:
        doc.close()

    if not pages:
        pages.append(
            DrawingPage(
                page_id=new_page_id(),
                type=PAGE_TYPE_BLANK,
                width=PAGE_WIDTH,
                height=DEFAULT_BLANK_PAGE_HEIGHT,
            )
        )
    return pages


def _draw_blank_pattern_pdf(
    pdf_page,
    page: DrawingPage,
    bg: str,
    sx: float,
    sy: float,
    default_grid_spacing: int = DEFAULT_GRID_SPACING,
) -> None:
    """Desenha cor do papel, pauta, grade quadriculada ou pontilhado sutil em páginas em branco do PDF."""
    from .drawing_model import adaptive_pattern_color

    pw = float(pdf_page.rect.width)
    ph = float(pdf_page.rect.height)
    paper_hex = page.background_color
    if paper_hex:
        bg_shape = pdf_page.new_shape()
        bg_shape.draw_rect(pdf_page.rect)
        bg_rgb = _hex_to_rgb_unit(paper_hex)
        bg_shape.finish(color=bg_rgb, fill=bg_rgb, width=0.0)
        bg_shape.commit()

    if bg not in ("lines", "dots", "grid"):
        return
    grid_hex = adaptive_pattern_color(paper_hex) if paper_hex else "#d6d5d0"
    grid_rgb = _hex_to_rgb_unit(grid_hex)
    spacing = float(
        normalize_grid_spacing(page.grid_spacing)
        if page.grid_spacing is not None
        else normalize_grid_spacing(default_grid_spacing)
    )
    step_x = spacing * sx
    step_y = spacing * sy
    shape = pdf_page.new_shape()
    if bg == "lines":
        y = step_y
        while y < ph - 2.0:
            shape.draw_line((0.0, y), (pw, y))
            y += step_y
        shape.finish(color=grid_rgb, width=0.45, closePath=False)
    elif bg == "grid":
        y = step_y
        while y < ph - 2.0:
            shape.draw_line((0.0, y), (pw, y))
            y += step_y
        x = step_x
        while x < pw - 2.0:
            shape.draw_line((x, 0.0), (x, ph))
            x += step_x
        shape.finish(color=grid_rgb, width=0.45, closePath=False)
    else:
        y = step_y
        while y < ph - 2.0:
            x = step_x
            while x < pw - 2.0:
                shape.draw_circle((x, y), 0.75)
                x += step_x
            y += step_y
        shape.finish(color=grid_rgb, fill=grid_rgb, width=0.0)
    shape.commit()


def _draw_strokes_on_pdf_page(pdf_page, page: DrawingPage, sx: float, sy: float) -> None:
    """Renderiza os traços vetoriais da página (marca-texto atrás, caneta na frente) no PDF."""
    scale_w = 0.5 * (sx + sy)
    highlighters = [s for s in page.strokes if s.highlighter and s.points]
    pens = [s for s in page.strokes if not s.highlighter and s.points]

    for stroke in highlighters:
        rgb = _hex_to_rgb_unit(resolve_color(stroke.color, dark=False))
        pts = [(x * sx, y * sy) for x, y, _p in stroke.points]
        w = max(0.5, stroke.width * scale_w)
        shape = pdf_page.new_shape()
        if len(pts) == 1:
            shape.draw_circle(pts[0], w / 2.0)
            shape.finish(color=rgb, fill=rgb, fill_opacity=HIGHLIGHTER_ALPHA, stroke_opacity=0.0)
        else:
            shape.draw_polyline(pts)
            shape.finish(
                color=rgb,
                width=w,
                lineCap=0,
                lineJoin=1,
                stroke_opacity=HIGHLIGHTER_ALPHA,
                closePath=False,
            )
        shape.commit()

    dark_paper = bool(page.background_color and is_dark_color(page.background_color))
    for stroke in pens:
        if stroke.is_chalk:
            from .drawing.chalk import render_chalk_stroke_image

            mod = _require_fitz()
            chalk_hex = resolve_color(stroke.color, dark=dark_paper)
            rendered = render_chalk_stroke_image(stroke, chalk_hex, scale=max(2.0, 3.0 * scale_w))
            if rendered is not None:
                bounds, qimg = rendered
                ba = QByteArray()
                buf = QBuffer(ba)
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                ok = qimg.save(buf, "PNG")
                buf.close()
                if ok and ba.size() > 0:
                    rect = mod.Rect(
                        bounds.left() * sx,
                        bounds.top() * sy,
                        bounds.right() * sx,
                        bounds.bottom() * sy,
                    )
                    pdf_page.insert_image(rect, stream=bytes(ba))
                    continue

        rgb = _hex_to_rgb_unit(resolve_color(stroke.color, dark=False))
        pts = stroke.points
        if len(pts) == 1:
            x, y, p = pts[0]
            r = max(0.3, segment_width_for_pressure(stroke.width, p, False) * scale_w / 2.0)
            shape = pdf_page.new_shape()
            shape.draw_circle((x * sx, y * sy), r)
            shape.finish(color=rgb, fill=rgb, width=0.0)
            shape.commit()
            continue

        # Agrupa segmentos consecutivos de largura semelhante para manter o PDF leve e vetorial
        shape = pdf_page.new_shape()
        run_pts: list[tuple[float, float]] = [(pts[0][0] * sx, pts[0][1] * sy)]
        run_w: float | None = None
        for (x0, y0, p0), (x1, y1, p1) in zip(pts, pts[1:]):
            seg_w = round(max(0.25, segment_width_for_pressure(stroke.width, 0.5 * (p0 + p1), False) * scale_w), 2)
            p1_pt = (x1 * sx, y1 * sy)
            if run_w is None:
                run_w = seg_w
                run_pts.append(p1_pt)
            elif abs(seg_w - run_w) <= 0.12:
                run_pts.append(p1_pt)
            else:
                shape.draw_polyline(run_pts)
                shape.finish(color=rgb, width=run_w, lineCap=1, lineJoin=1, closePath=False)
                run_pts = [(x0 * sx, y0 * sy), p1_pt]
                run_w = seg_w
        if run_w is not None and len(run_pts) >= 2:
            shape.draw_polyline(run_pts)
            shape.finish(color=rgb, width=run_w, lineCap=1, lineJoin=1, closePath=False)
        shape.commit()


def _draw_tapes_on_pdf_page(pdf_page, page: DrawingPage, sx: float, sy: float) -> None:
    """Desenha fitas de oclusão ocultas (`revealed=False`) de forma opaca acima da tinta no PDF."""
    from .drawing.tape import tape_serrated_polygon

    for tape in page.tapes:
        if tape.revealed:
            continue
        poly = tape_serrated_polygon(tape.p0, tape.p1, tape.width)
        if len(poly) < 3:
            continue
        scaled = [(x * sx, y * sy) for x, y in poly]
        rgb = _hex_to_rgb_unit(tape.color)
        border_rgb = tuple(max(0.0, c * 0.82) for c in rgb)
        shape = pdf_page.new_shape()
        shape.draw_polyline(scaled)
        shape.finish(
            color=border_rgb,
            fill=rgb,
            width=0.6,
            closePath=True,
            fill_opacity=1.0,
            stroke_opacity=0.92,
        )
        shape.commit()


def export_annotated_pdf(
    pages: list[DrawingPage],
    out_path: Path,
    base_dir: Path | None = None,
    default_background: str = DEFAULT_BACKGROUND,
    default_grid_spacing: int = DEFAULT_GRID_SPACING,
) -> Path:
    """Exporta um caderno multipágina (PDF base + páginas em branco + imagens + traços) para um novo PDF."""
    mod = _require_fitz()
    if not pages:
        raise PdfEngineError("O caderno não possui páginas para exportar.")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    out_doc = mod.open()
    opened_sources: dict[Path, object] = {}
    try:
        for page in pages:
            pdf_page = None
            if page.type == PAGE_TYPE_PDF and page.pdf_path and page.pdf_page_index is not None:
                src_path = resolve_pdf_path(page.pdf_path, base_dir)
                if src_path is not None and src_path.is_file():
                    resolved_src = src_path.resolve()
                    src_doc = opened_sources.get(resolved_src)
                    if src_doc is None:
                        src_doc = mod.open(str(resolved_src))
                        if not getattr(src_doc, "is_pdf", True):
                            # EPUB/FB2/CBZ: `insert_pdf` exige fonte PDF; converte mantendo a paginação
                            converted = mod.open("pdf", src_doc.convert_to_pdf())
                            src_doc.close()
                            src_doc = converted
                        opened_sources[resolved_src] = src_doc
                    if 0 <= page.pdf_page_index < len(src_doc):
                        out_doc.insert_pdf(
                            src_doc,
                            from_page=page.pdf_page_index,
                            to_page=page.pdf_page_index,
                        )
                        pdf_page = out_doc[-1]

            if pdf_page is None:
                ratio = max(page.height, 1.0) / max(page.width, 1.0)
                pdf_page = out_doc.new_page(width=PDF_A4_WIDTH_PT, height=PDF_A4_WIDTH_PT * ratio)
                sx = float(pdf_page.rect.width) / max(page.width, 1.0)
                sy = float(pdf_page.rect.height) / max(page.height, 1.0)
                page_bg = page.background if page.background is not None else default_background
                _draw_blank_pattern_pdf(
                    pdf_page,
                    page,
                    page_bg,
                    sx,
                    sy,
                    default_grid_spacing=default_grid_spacing,
                )
            else:
                sx = float(pdf_page.rect.width) / max(page.width, 1.0)
                sy = float(pdf_page.rect.height) / max(page.height, 1.0)

            # Imagens coladas ficam abaixo dos traços (mesma ordenação do canvas)
            for img in page.images:
                img_path = resolve_portable_path(img.src, base_dir=base_dir)
                if img_path is not None and img_path.is_file():
                    rect = mod.Rect(
                        img.x * sx,
                        img.y * sy,
                        (img.x + img.width) * sx,
                        (img.y + img.height) * sy,
                    )
                    try:
                        pdf_page.insert_image(rect, filename=str(img_path))
                    except Exception:  # noqa: BLE001 - ignora imagem corrompida individual
                        pass

            if page.strokes:
                _draw_strokes_on_pdf_page(pdf_page, page, sx, sy)
            if page.tapes:
                _draw_tapes_on_pdf_page(pdf_page, page, sx, sy)

        # Gravação atômica via arquivo temporário na mesma pasta
        fd, tmp_name = tempfile.mkstemp(prefix=".", suffix=".pdf.tmp", dir=out_path.parent)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            out_doc.save(str(tmp_path), deflate=True, garbage=3)
            os.replace(tmp_path, out_path)
        except BaseException:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    finally:
        out_doc.close()
        for src_doc in opened_sources.values():
            try:
                src_doc.close()
            except Exception:  # noqa: BLE001
                pass

    return out_path
