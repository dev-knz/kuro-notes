"""Comandos `QUndoCommand` para desfazer/refazer no canvas vetorial (`.taedraw`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtGui import QUndoCommand

from ..drawing_model import DrawingImage, DrawingPage, OcclusionTape, Stroke

if TYPE_CHECKING:
    from .canvas import DrawingCanvas


class _StrokeChangeCommand(QUndoCommand):
    """Comando de desfazer/refazer: adiciona e/ou remove traços preservando a página de origem."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        added: list[tuple[str, Stroke]],
        removed: list[tuple[str, Stroke]],
        text: str,
    ) -> None:
        super().__init__(text)
        self._canvas = canvas
        self._added = list(added)
        self._removed = list(removed)
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        for _pid, stroke in self._removed:
            self._canvas.remove_stroke(stroke.id)
        for pid, stroke in self._added:
            self._canvas.add_stroke(stroke, page_id=pid)

    def undo(self) -> None:
        for _pid, stroke in self._added:
            self._canvas.remove_stroke(stroke.id)
        for pid, stroke in self._removed:
            self._canvas.add_stroke(stroke, page_id=pid)


class _StrokeGeometryCommand(QUndoCommand):
    """Comando de desfazer/refazer para movimentação, escala ou deslocamento em lote de traços."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        changes: list[tuple[str, list[tuple[float, float, float]], list[tuple[float, float, float]]]],
        text: str,
    ) -> None:
        super().__init__(text)
        self._canvas = canvas
        self._old_points = {sid: list(old_pts) for sid, old_pts, _new_pts in changes}
        self._new_points = {sid: list(new_pts) for sid, _old_pts, new_pts in changes}
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self._canvas.set_strokes_points(self._new_points)

    def undo(self) -> None:
        self._canvas.set_strokes_points(self._old_points)


class _StrokeColorCommand(QUndoCommand):
    """Comando de desfazer/refazer para alteração em lote da cor de traços selecionados."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        old_colors: dict[str, str],
        new_color: str,
    ) -> None:
        super().__init__("Alterar cor da seleção")
        self._canvas = canvas
        self._old_colors = dict(old_colors)
        self._new_colors = {sid: new_color for sid in old_colors}
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self._canvas.set_strokes_color(self._new_colors)

    def undo(self) -> None:
        self._canvas.set_strokes_color(self._old_colors)


class _ImageChangeCommand(QUndoCommand):
    """Comando de desfazer/refazer para inserção ou remoção de uma imagem em uma página."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        image: DrawingImage,
        page_id: str,
        added: bool,
        text: str,
    ) -> None:
        super().__init__(text)
        self._canvas = canvas
        self._image = image
        self._page_id = page_id
        self._added = added
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        if self._added:
            self._canvas.add_image(self._image, page_id=self._page_id)
        else:
            self._canvas.remove_image(self._image.id)

    def undo(self) -> None:
        if self._added:
            self._canvas.remove_image(self._image.id)
        else:
            self._canvas.add_image(self._image, page_id=self._page_id)


class _ImageTransformCommand(QUndoCommand):
    """Comando de desfazer/refazer para mover ou redimensionar uma imagem."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        image_id: str,
        old_rect: tuple[float, float, float, float],
        new_rect: tuple[float, float, float, float],
    ) -> None:
        super().__init__("Ajustar imagem")
        self._canvas = canvas
        self._image_id = image_id
        self._old_rect = old_rect
        self._new_rect = new_rect
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self._canvas.set_image_geometry(self._image_id, self._new_rect)

    def undo(self) -> None:
        self._canvas.set_image_geometry(self._image_id, self._old_rect)


class _PageInsertCommand(QUndoCommand):
    """Comando de desfazer/refazer para inserção de uma nova página em branco/pautada."""

    def __init__(self, canvas: DrawingCanvas, index: int, page: DrawingPage) -> None:
        super().__init__("Inserir página")
        self._canvas = canvas
        self._index = index
        self._page = page
        self._first = True

    def redo(self) -> None:
        self._canvas.insert_page(self._index, self._page)
        if self._first:
            self._first = False
            self._canvas.scroll_to_page(self._index)

    def undo(self) -> None:
        removed = self._canvas.remove_page(self._page.page_id)
        if removed is not None:
            self._index, self._page = removed


class _PageRemoveCommand(QUndoCommand):
    """Comando de desfazer/refazer para remoção de uma página (preservando seus traços e imagens)."""

    def __init__(self, canvas: DrawingCanvas, page_id: str) -> None:
        super().__init__("Excluir página")
        self._canvas = canvas
        self._page_id = page_id
        self._index: int | None = None
        self._snapshot: DrawingPage | None = None

    def redo(self) -> None:
        removed = self._canvas.remove_page(self._page_id)
        if removed is not None:
            self._index, self._snapshot = removed
            target = min(self._index, max(0, self._canvas.page_count - 1))
            self._canvas.scroll_to_page(target)

    def undo(self) -> None:
        if self._snapshot is not None and self._index is not None:
            self._canvas.insert_page(self._index, self._snapshot)
            self._canvas.scroll_to_page(self._index)


class _TapeChangeCommand(QUndoCommand):
    """Comando atômico de desfazer/refazer para adicionar ou apagar fitas de oclusão."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        added: list[tuple[str, OcclusionTape]],
        removed: list[tuple[str, OcclusionTape]],
        text: str,
    ) -> None:
        super().__init__(text)
        self._canvas = canvas
        self._added = list(added)
        self._removed = list(removed)
        self._first = True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        for _pid, tape in self._removed:
            self._canvas.remove_tape(tape.id)
        for pid, tape in self._added:
            self._canvas.add_tape(tape, page_id=pid)

    def undo(self) -> None:
        for _pid, tape in self._added:
            self._canvas.remove_tape(tape.id)
        for pid, tape in self._removed:
            self._canvas.add_tape(tape, page_id=pid)


@dataclass(frozen=True)
class ClearAnnotationsResult:
    """Resumo quantitativo de uma operação de limpeza de anotações no documento inteiro."""

    pages_affected: int = 0
    strokes_removed: int = 0
    tapes_removed: int = 0
    images_removed: int = 0

    @property
    def total_removed(self) -> int:
        return self.strokes_removed + self.tapes_removed + self.images_removed

    @property
    def has_changes(self) -> bool:
        return self.total_removed > 0


class _ClearAllAnnotationsCommand(QUndoCommand):
    """Comando atômico de Undo/Redo que limpa todas as anotações de todas as páginas."""

    def __init__(
        self,
        canvas: DrawingCanvas,
        removed_strokes: list[tuple[str, Stroke]],
        removed_tapes: list[tuple[str, OcclusionTape]],
        removed_images: list[tuple[str, DrawingImage]],
        text: str = "Limpar todas as anotações",
    ) -> None:
        super().__init__(text)
        self._canvas = canvas
        self._removed_strokes = list(removed_strokes)
        self._removed_tapes = list(removed_tapes)
        self._removed_images = list(removed_images)

    def redo(self) -> None:
        self._canvas._clear_transient_overlays()
        for _pid, stroke in self._removed_strokes:
            self._canvas.remove_stroke(stroke.id)
        for _pid, tape in self._removed_tapes:
            self._canvas.remove_tape(tape.id)
        for _pid, image in self._removed_images:
            self._canvas.remove_image(image.id)
        self._canvas.resetCachedContent()
        vp = self._canvas.viewport()
        if vp is not None:
            vp.update()

    def undo(self) -> None:
        self._canvas._clear_transient_overlays()
        for pid, image in self._removed_images:
            self._canvas.add_image(image, page_id=pid)
        for pid, stroke in self._removed_strokes:
            self._canvas.add_stroke(stroke, page_id=pid)
        for pid, tape in self._removed_tapes:
            self._canvas.add_tape(tape, page_id=pid)
        self._canvas.resetCachedContent()
        vp = self._canvas.viewport()
        if vp is not None:
            vp.update()


