"""Barra lateral: pasta atual, busca rápida com debounce, drag & drop, árvore de subpastas/notas, ordenação e ações."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QModelIndex, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDropEvent,
    QFont,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from . import i18n, icons, storage
from .theme import BLUE, DARK, Palette

PATH_ROLE = Qt.ItemDataRole.UserRole
IS_DIR_ROLE = Qt.ItemDataRole.UserRole + 1
ICON_NAME_ROLE = Qt.ItemDataRole.UserRole + 2
ROOT_FILES_START_ROLE = Qt.ItemDataRole.UserRole + 3
ACTIVE_FOLDER_ROLE = Qt.ItemDataRole.UserRole + 4
_ROOT_FILES_GAP_PX = 9


class _RenameDelegate(QStyledItemDelegate):
    """Edição inline do nome: em vez de alterar o modelo, emite um pedido."""

    def __init__(self, sidebar: "Sidebar") -> None:
        super().__init__(sidebar)
        self._sidebar = sidebar

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        base = super().sizeHint(option, index)
        if index.data(ROOT_FILES_START_ROLE):
            return QSize(base.width(), base.height() + _ROOT_FILES_GAP_PX)
        return base

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if index.data(ROOT_FILES_START_ROLE):
            opt.rect = opt.rect.adjusted(0, _ROOT_FILES_GAP_PX, 0, 0)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        # A pílula contínua já foi pintada em _NoteTreeWidget.drawRow();
        # remove os flags nativos para evitar um segundo fundo/contorno sobre a coluna do item.
        opt.backgroundBrush = QBrush(Qt.GlobalColor.transparent)
        opt.state &= ~(
            QStyle.StateFlag.State_Selected
            | QStyle.StateFlag.State_MouseOver
            | QStyle.StateFlag.State_HasFocus
        )
        if is_selected or is_hovered:
            palette = self._sidebar._palette
            if palette is not None:
                opt.palette.setColor(QPalette.ColorRole.Text, QColor(palette.text_strong))
            if not opt.icon.isNull():
                opt.icon = QIcon(opt.icon.pixmap(opt.decorationSize, QIcon.Mode.Selected))
        super().paint(painter, opt, index)

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        editor.setFrame(False)
        return editor

    def setEditorData(self, editor, index) -> None:
        raw_path = index.data(PATH_ROLE)
        if raw_path:
            path = Path(raw_path)
            editor.setText(path.name if path.is_dir() else path.stem)
        else:
            editor.setText(index.data(Qt.ItemDataRole.DisplayRole))
        editor.selectAll()

    def setModelData(self, editor, model, index) -> None:
        raw_path = index.data(PATH_ROLE)
        if not raw_path:
            return
        path = Path(raw_path)
        new_name = editor.text().strip()
        old_name = path.name if path.is_dir() else path.stem
        if new_name and new_name != old_name:
            self._sidebar._queue_rename(path, new_name)


class _NoteTreeWidget(QTreeWidget):
    """QTreeWidget com Drag & Drop seguro, pílula contínua de seleção/hover e guias contínuas."""

    def __init__(self, sidebar: "Sidebar") -> None:
        super().__init__(sidebar)
        self._sidebar = sidebar
        self._guide_color = QColor(28, 28, 26, 30)
        self._active_guide_color = QColor(28, 28, 26, 96)
        self._chevron_color = QColor("#8F8E8A")
        self._chevron_active_color = QColor("#1C1C1A")
        self._hover_bg = QColor("#ECEAE2")
        self._selected_bg = QColor("#E6E2D8")
        self._hovered_index: QModelIndex = QModelIndex()
        self.setMouseTracking(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)

    def set_theme_colors(
        self,
        guide_color: str | QColor,
        chevron_color: str | QColor,
        hover_bg: str | QColor | None = None,
        selected_bg: str | QColor | None = None,
        chevron_active_color: str | QColor | None = None,
        active_guide_color: str | QColor | None = None,
    ) -> None:
        self._guide_color = QColor(guide_color)
        if active_guide_color is not None:
            self._active_guide_color = QColor(active_guide_color)
        self._chevron_color = QColor(chevron_color)
        if hover_bg is not None:
            self._hover_bg = QColor(hover_bg)
        if selected_bg is not None:
            self._selected_bg = QColor(selected_bg)
        if chevron_active_color is not None:
            self._chevron_active_color = QColor(chevron_active_color)
        self.viewport().update()

    def _is_row_selected(self, index: QModelIndex) -> bool:
        sel = self.selectionModel()
        return bool(index.isValid() and sel is not None and sel.isSelected(index))

    def _is_row_hovered(self, index: QModelIndex) -> bool:
        return bool(index.isValid() and index == self._hovered_index)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        idx = self.indexAt(event.position().toPoint())
        if idx != self._hovered_index:
            self._hovered_index = idx
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hovered_index.isValid():
            self._hovered_index = QModelIndex()
            self.viewport().update()
        super().leaveEvent(event)

    def drawRow(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        is_root_start = bool(index.data(ROOT_FILES_START_ROLE))
        vw = self.viewport().width()
        top_offset = _ROOT_FILES_GAP_PX if is_root_start else 0

        if is_root_start and vw > 24:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setPen(QPen(self._guide_color, 1.0))
            sep_y = option.rect.top() + (_ROOT_FILES_GAP_PX // 2)
            painter.drawLine(10, sep_y, vw - 10, sep_y)
            painter.restore()

        is_selected = self._is_row_selected(index)
        is_hovered = self._is_row_hovered(index)
        if is_selected or is_hovered:
            pill_h = option.rect.height() - top_offset - 2
            if vw > 16 and pill_h > 2:
                pill_rect = QRectF(
                    7.0,
                    float(option.rect.top() + top_offset) + 1.0,
                    float(vw - 14),
                    float(pill_h),
                )
                path = QPainterPath()
                path.addRoundedRect(pill_rect, 6.0, 6.0)
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.fillPath(path, self._selected_bg if is_selected else self._hover_bg)
                painter.restore()
        super().drawRow(painter, option, index)

    def drawBranches(self, painter: QPainter, rect: QRect, index: QModelIndex) -> None:
        if not index.isValid() or rect.width() <= 0:
            return
        indent = max(1, self.indentation())
        is_highlighted = self._is_row_selected(index) or self._is_row_hovered(index)

        ancestors: list[QModelIndex] = []
        parent = index.parent()
        while parent.isValid():
            ancestors.append(parent)
            parent = parent.parent()
        ancestors.reverse()
        depth = len(ancestors)

        painter.save()
        # Linhas verticais contínuas (estilo VS Code), inclusive sobre pílula selecionada/hover;
        # o ramo da pasta pai que contém o documento ativo recebe contraste mais firme.
        if depth > 0:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for level, anc_idx in enumerate(ancestors):
                raw_anc = anc_idx.data(PATH_ROLE)
                is_active_branch = bool(
                    raw_anc and self._sidebar._is_direct_active_folder(Path(raw_anc))
                )
                guide_col = self._active_guide_color if is_active_branch else self._guide_color
                painter.setPen(QPen(guide_col, 1.0))
                gx = rect.left() + level * indent + indent // 2
                painter.drawLine(gx, rect.top(), gx, rect.bottom())

        # Chevron discreto (› recolhido / ⌄ expandido) para pastas
        is_dir = bool(index.data(IS_DIR_ROLE))
        has_children = self.model().hasChildren(index) if self.model() is not None else False
        if is_dir or has_children:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            is_active_dir = bool(index.data(ACTIVE_FOLDER_ROLE))
            chevron_color = (
                self._chevron_active_color
                if (is_highlighted or is_active_dir)
                else self._chevron_color
            )
            chevron_pen = QPen(
                chevron_color,
                1.35,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(chevron_pen)
            cx = rect.right() - indent / 2.0 + 0.5
            cy = rect.top() + rect.height() / 2.0
            if self.isExpanded(index):
                painter.drawLine(QPointF(cx - 3.2, cy - 1.4), QPointF(cx, cy + 1.8))
                painter.drawLine(QPointF(cx, cy + 1.8), QPointF(cx + 3.2, cy - 1.4))
            else:
                painter.drawLine(QPointF(cx - 1.4, cy - 3.2), QPointF(cx + 1.8, cy))
                painter.drawLine(QPointF(cx + 1.8, cy), QPointF(cx - 1.4, cy + 3.2))

        painter.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self.indexAt(pos).isValid():
                super().mousePressEvent(event)
                self.clearSelection()
                self.setCurrentIndex(QModelIndex())
                self.setCurrentItem(None)
                self._sidebar._update_item_actions()
                return
        super().mousePressEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        root_folder = self._sidebar._root_folder
        source_item = self.currentItem()
        if not root_folder or source_item is None:
            event.ignore()
            return

        raw_src = source_item.data(0, PATH_ROLE)
        if not raw_src:
            event.ignore()
            return
        source_path = Path(raw_src)

        pos = event.position().toPoint()
        target_item = self.itemAt(pos)
        if target_item is None:
            target_dir = root_folder
        else:
            target_path = Path(target_item.data(0, PATH_ROLE))
            target_is_dir = bool(target_item.data(0, IS_DIR_ROLE))
            indicator = self.dropIndicatorPosition()
            if target_is_dir and indicator == QAbstractItemView.DropIndicatorPosition.OnItem:
                target_dir = target_path
            else:
                target_dir = target_path.parent

        # Impede que o QTreeWidget altere os nós internos por conta própria;
        # a movimentação real ocorre via storage.move_item() e reconstrói a árvore.
        event.ignore()
        if source_path.parent != target_dir and source_path != target_dir:
            self._sidebar.moveRequested.emit(source_path, target_dir)


class Sidebar(QFrame):
    noteActivated = Signal(Path)
    openToSideRequested = Signal(Path)         # abre o arquivo no painel direito (Split View)
    newNoteRequested = Signal(Path)            # diretório onde criar a nota
    newDrawingRequested = Signal(Path)         # diretório onde criar o desenho (.taedraw)
    newInfiniteDrawingRequested = Signal(Path) # diretório onde criar um quadro infinito (.taedraw)
    newFolderRequested = Signal(Path)          # diretório onde criar a subpasta
    renameRequested = Signal(Path, str)
    renameFinished = Signal()
    deleteRequested = Signal(Path)
    moveRequested = Signal(Path, Path)    # (origem, pasta_destino)
    pinToggleRequested = Signal(Path)
    sortOrderChanged = Signal(str)        # "name" ou "recent"
    chooseFolderRequested = Signal()
    themeToggleRequested = Signal()
    settingsRequested = Signal()
    cleanAssetsRequested = Signal()
    exportPdfRequested = Signal()
    exportHtmlRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setMinimumWidth(244)
        self.setMaximumWidth(380)
        self._palette: Palette | None = None
        self._root_folder: Path | None = None
        self._sort_by: str = "name"
        self._pinned: set[Path] = set()
        self._expanded_dirs: set[Path] = set()
        self._pending_rename: tuple[Path, str] | None = None

        # Cabeçalho: wordmark kuro-notes + criar (+) + nova pasta + ordenar + trocar pasta
        self.folder_label = QLabel("kuro-notes")
        self.folder_label.setObjectName("FolderLabel")
        self.folder_label.setToolTip("kuro-notes")
        self.folder_label.setAccessibleName("kuro-notes")
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.folder_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.brand_label = self.folder_label

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(0, 0, 0, 0)
        brand_row.setSpacing(4)
        brand_row.addWidget(self.folder_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.new_menu = QMenu(self)
        self.new_menu.setObjectName("SidebarNewMenu")
        self.new_menu.setToolTipsVisible(True)

        self.new_note_action = self.new_menu.addAction(i18n.tr("sidebar.new_note"))
        self.new_note_action.setToolTip(i18n.tr("sidebar.new_note_tooltip"))
        self.new_note_action.triggered.connect(
            lambda: self.newNoteRequested.emit(self.target_directory())
        )

        self.new_drawing_action = self.new_menu.addAction(i18n.tr("sidebar.new_drawing"))
        self.new_drawing_action.setToolTip(i18n.tr("sidebar.new_drawing_tooltip"))
        self.new_drawing_action.triggered.connect(
            lambda: self.newDrawingRequested.emit(self.target_directory())
        )

        self.new_infinite_action = self.new_menu.addAction(i18n.tr("sidebar.new_infinite"))
        self.new_infinite_action.setToolTip(i18n.tr("sidebar.new_infinite_tooltip"))
        self.new_infinite_action.triggered.connect(
            lambda: self.newInfiniteDrawingRequested.emit(self.target_directory())
        )

        self.new_btn = QToolButton()
        self.new_btn.setObjectName("SidebarNewBtn")
        self.new_btn.setToolTip(i18n.tr("sidebar.new_tooltip"))
        self.new_btn.setFixedSize(26, 26)
        self.new_btn.setIconSize(QSize(15, 15))
        self.new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_btn.clicked.connect(self.open_new_menu)

        self.new_folder_btn = QToolButton()
        self.new_folder_btn.setObjectName("SidebarHeaderBtn")
        self.new_folder_btn.setToolTip(i18n.tr("sidebar.new_folder_root_tooltip"))
        self.new_folder_btn.setFixedSize(26, 26)
        self.new_folder_btn.setIconSize(QSize(15, 15))
        self.new_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_folder_btn.clicked.connect(
            lambda: self.newFolderRequested.emit(self.target_directory())
        )

        self.sort_btn = QToolButton()
        self.sort_btn.setObjectName("SidebarHeaderBtn")
        self.sort_btn.setFixedSize(26, 26)
        self.sort_btn.setIconSize(QSize(15, 15))
        self.sort_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sort_btn.clicked.connect(self._toggle_sort)

        self.folder_btn = QToolButton()
        self.folder_btn.setObjectName("SidebarHeaderBtn")
        self.folder_btn.setToolTip(i18n.tr("sidebar.open_folder_tooltip"))
        self.folder_btn.setFixedSize(26, 26)
        self.folder_btn.setIconSize(QSize(15, 15))
        self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_btn.clicked.connect(self.chooseFolderRequested)

        self.header_frame = QFrame(self)
        self.header_frame.setObjectName("SidebarHeader")
        self.header_frame.setFixedHeight(44)
        header = QHBoxLayout(self.header_frame)
        header.setContentsMargins(10, 0, 8, 0)
        header.setSpacing(2)
        header.addLayout(brand_row, 1)
        header.addSpacing(8)
        header.addWidget(self.new_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.new_folder_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.sort_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.folder_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Árvore de pastas e notas com Drag & Drop
        self.tree = _NoteTreeWidget(self)
        self.tree.setObjectName("NoteTree")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(1)
        self.tree.setIndentation(20)
        self.tree.setIconSize(QSize(15, 15))
        self.tree.setUniformRowHeights(False)
        self.tree.setAnimated(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemSelectionChanged.connect(self._update_item_actions)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.itemCollapsed.connect(self._on_item_collapsed)
        self.tree.installEventFilter(self)

        # Alias `.list` para compatibilidade
        self.list = self.tree

        self._delegate = _RenameDelegate(self)
        self.tree.setItemDelegate(self._delegate)
        self._delegate.closeEditor.connect(self._on_editor_closed)

        self.empty_label = QLabel(i18n.tr("sidebar.empty_search"))
        self.empty_label.setObjectName("EmptyListLabel")
        self.empty_label.hide()

        # Rodapé enxuto: apenas ícones flat de tema (lua/sol) e configurações
        self.theme_btn = QToolButton()
        self.theme_btn.setObjectName("SidebarFooterBtn")
        self.theme_btn.setToolTip(i18n.tr("sidebar.theme_toggle_tooltip"))
        self.theme_btn.setFixedSize(28, 28)
        self.theme_btn.setIconSize(QSize(15, 15))
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(self.themeToggleRequested)

        self.settings_btn = QToolButton()
        self.settings_btn.setObjectName("SidebarFooterBtn")
        self.settings_btn.setToolTip(i18n.tr("sidebar.settings_tooltip"))
        self.settings_btn.setFixedSize(28, 28)
        self.settings_btn.setIconSize(QSize(15, 15))
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.clicked.connect(self.settingsRequested)

        self.footer_frame = QFrame(self)
        self.footer_frame.setObjectName("SidebarFooter")
        footer = QHBoxLayout(self.footer_frame)
        footer.setContentsMargins(10, 8, 10, 8)
        footer.setSpacing(4)
        footer.addWidget(self.theme_btn)
        footer.addWidget(self.settings_btn)
        footer.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header_frame)
        layout.addSpacing(8)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.footer_frame)

        self._is_dark: bool = False
        self._current_note: Path | None = None
        self._last_tree_signature: tuple | None = None
        self.retranslate_ui()

    # ------------------------------------------------------------------ #
    # Estado                                                             #
    # ------------------------------------------------------------------ #

    def set_folder(self, folder: Path | None) -> None:
        self._root_folder = folder
        self._expanded_dirs.clear()
        self._last_tree_signature = None
        tip = f"kuro-notes — {folder}" if folder else "kuro-notes"
        self.folder_label.setToolTip(tip)
        self._update_new_folder_tooltip()

    def set_sort_order(self, sort_by: str) -> None:
        self._sort_by = "recent" if sort_by == "recent" else "name"
        self._update_sort_icon()

    def set_pinned(self, pinned: set[Path]) -> None:
        self._pinned = set(pinned)

    def _selected_item(self) -> QTreeWidgetItem | None:
        selected = self.tree.selectedItems()
        if not selected:
            return None
        cur = self.tree.currentItem()
        return cur if cur in selected else selected[0]

    def target_directory(self) -> Path:
        """Retorna a subpasta selecionada (ou pasta pai da nota selecionada)."""
        item = self._selected_item()
        if item is not None:
            path = Path(item.data(0, PATH_ROLE))
            is_dir = bool(item.data(0, IS_DIR_ROLE))
            return path if is_dir else path.parent
        return self._root_folder or Path.home()

    def set_notes(self, notes: list[Path], current: Path | None) -> None:
        """Reconstrói a árvore de diretórios e notas preservando seleção e expansão."""
        if self.tree.state() == QAbstractItemView.State.EditingState:
            return
        self._current_note = current
        self._rebuild_tree(preloaded_notes=notes)

    def _create_note_item(self, path: Path, is_pinned: bool, show_rel_folder: bool = False) -> QTreeWidgetItem:
        pin_icon = self._mono_tree_icon("pin")
        file_icon = self._file_icon(path)
        item = QTreeWidgetItem()
        label = path.stem
        try:
            rel = path.relative_to(self._root_folder) if self._root_folder else Path(path.name)
            rel_tip = rel.as_posix()
            if show_rel_folder and len(rel.parts) > 1:
                folder_prefix = " / ".join(rel.parts[:-1])
                label = f"{path.stem}  ({folder_prefix})"
        except ValueError:
            rel_tip = path.name
        item.setText(0, label)
        item.setIcon(0, pin_icon if is_pinned else file_icon)
        file_font = item.font(0)
        file_font.setWeight(QFont.Weight.Normal)
        item.setFont(0, file_font)
        item.setData(0, PATH_ROLE, str(path))
        item.setData(0, IS_DIR_ROLE, False)
        item.setToolTip(
            0, f"{i18n.tr('sidebar.pinned_prefix')} · {rel_tip}" if is_pinned else rel_tip
        )
        item.setFlags(
            item.flags()
            | Qt.ItemFlag.ItemIsEditable
            | Qt.ItemFlag.ItemIsDragEnabled
            | Qt.ItemFlag.ItemNeverHasChildren
        )
        return item

    def _scan_subfolders_map(self, root: Path) -> dict[Path, list[Path]]:
        """Escaneia a hierarquia de subpastas uma única vez por rebuild."""
        subdirs_by_dir: dict[Path, list[Path]] = {}
        stack = [root]
        while stack:
            current = stack.pop()
            subs = storage.list_subfolders(current)
            subdirs_by_dir[current] = subs
            stack.extend(reversed(subs))
        return subdirs_by_dir

    def _rebuild_tree(self, preloaded_notes: list[Path] | None = None) -> None:
        if not self._root_folder or not self._root_folder.is_dir():
            self._last_tree_signature = None
            self.tree.clear()
            self.empty_label.show()
            self._update_item_actions()
            return

        # 0. Lista completa de notas (reaproveitando o resultado já coletado quando disponível)
        if preloaded_notes is not None:
            all_notes = list(preloaded_notes)
        else:
            all_notes = storage.list_notes(
                self._root_folder,
                recursive=True,
                sort_by=self._sort_by,
                pinned=self._pinned,
            )

        subdirs_by_dir = self._scan_subfolders_map(self._root_folder)
        signature = (
            self._root_folder,
            self._sort_by,
            frozenset(self._pinned),
            tuple(all_notes),
            tuple((d, tuple(subs)) for d, subs in subdirs_by_dir.items()),
        )
        if signature == self._last_tree_signature:
            self.select(self._current_note)
            return
        self._last_tree_signature = signature

        notes_by_dir: dict[Path, list[Path]] = {}
        for path in all_notes:
            notes_by_dir.setdefault(path.parent, []).append(path)

        scroll = self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.clear()

        root_item = self.tree.invisibleRootItem()
        total_items = 0

        # 0. Notas fixadas (destaque global no topo da árvore, antes das subpastas)
        hoisted_pinned: set[Path] = set()
        for path in all_notes:
            if path not in self._pinned:
                continue
            hoisted_pinned.add(path)
            item = self._create_note_item(
                path,
                is_pinned=True,
                show_rel_folder=(path.parent != self._root_folder),
            )
            root_item.addChild(item)
            if self._current_note is not None and path == self._current_note:
                self.tree.setCurrentItem(item)
            total_items += 1

        # 1 & 2. Subpastas e demais notas (sem reescanear subpastas repetidamente)
        total_items += self._populate_dir(
            self._root_folder,
            root_item,
            None,
            force_expand=False,
            skip_notes=hoisted_pinned,
            notes_by_dir=notes_by_dir,
            subdirs_by_dir=subdirs_by_dir,
        )

        if self._current_note is None:
            self.tree.clearSelection()
            self.tree.setCurrentIndex(QModelIndex())
            self.tree.setCurrentItem(None)

        self.tree.blockSignals(False)
        self.tree.verticalScrollBar().setValue(scroll)
        self.empty_label.setText(i18n.tr("sidebar.empty_folder"))
        self.empty_label.setVisible(total_items == 0)
        self._update_item_actions()

    def _populate_dir(
        self,
        directory: Path,
        parent_item: QTreeWidgetItem,
        matching_notes: set[Path] | None,
        force_expand: bool,
        skip_notes: set[Path] | None = None,
        notes_by_dir: dict[Path, list[Path]] | None = None,
        subdirs_by_dir: dict[Path, list[Path]] | None = None,
    ) -> int:
        count = 0
        skipped = skip_notes or set()

        # 1. Subpastas
        subfolders = (
            subdirs_by_dir.get(directory, [])
            if subdirs_by_dir is not None
            else storage.list_subfolders(directory)
        )
        added_folders = 0
        for sub in subfolders:
            dir_item = QTreeWidgetItem()
            dir_item.setText(0, sub.name)
            dir_item.setData(0, PATH_ROLE, str(sub))
            dir_item.setData(0, IS_DIR_ROLE, True)
            dir_item.setToolTip(0, sub.relative_to(self._root_folder).as_posix())
            dir_item.setFlags(
                dir_item.flags()
                | Qt.ItemFlag.ItemIsEditable
                | Qt.ItemFlag.ItemIsDragEnabled
                | Qt.ItemFlag.ItemIsDropEnabled
            )

            sub_count = self._populate_dir(
                sub,
                dir_item,
                matching_notes,
                force_expand,
                skip_notes=skipped,
                notes_by_dir=notes_by_dir,
                subdirs_by_dir=subdirs_by_dir,
            )
            if matching_notes is not None and sub_count == 0:
                continue
            parent_item.addChild(dir_item)
            should_expand = (
                force_expand
                or sub in self._expanded_dirs
                or (
                    self._current_note is not None
                    and self._current_note not in skipped
                    and self._current_note.is_relative_to(sub)
                )
            )
            dir_item.setExpanded(should_expand)
            if should_expand:
                self._expanded_dirs.add(sub)
            self._sync_folder_item(dir_item)
            added_folders += 1
            count += 1 + sub_count

        # 2. Notas diretas desta pasta (exceto as já fixadas no topo)
        if notes_by_dir is not None:
            direct_notes = notes_by_dir.get(directory, [])
        else:
            direct_notes = storage.list_notes(
                directory,
                recursive=False,
                sort_by=self._sort_by,
                pinned=self._pinned,
            )
        mark_root_sep = (
            self._root_folder is not None
            and directory == self._root_folder
            and added_folders > 0
        )
        first_root_file_marked = False
        for path in direct_notes:
            if path in skipped:
                continue
            if matching_notes is not None and path not in matching_notes:
                continue
            is_pinned = path in self._pinned
            item = self._create_note_item(path, is_pinned=is_pinned)
            if mark_root_sep and not first_root_file_marked:
                item.setData(0, ROOT_FILES_START_ROLE, True)
                first_root_file_marked = True
            parent_item.addChild(item)
            if self._current_note is not None and path == self._current_note:
                self.tree.setCurrentItem(item)
            count += 1

        return count

    def select(self, path: Path | None) -> None:
        self._current_note = path
        self.tree.blockSignals(True)
        item = self._item_for(path) if path else None
        if item:
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                p_path = parent.data(0, PATH_ROLE)
                if p_path:
                    self._expanded_dirs.add(Path(p_path))
                parent = parent.parent()
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        else:
            self.tree.clearSelection()
            self.tree.setCurrentItem(None)
        self.tree.blockSignals(False)
        self._refresh_active_folder_styles(self.tree.invisibleRootItem())
        self.tree.viewport().update()
        self._update_item_actions()

    def start_rename(self, path: Path) -> None:
        item = self._item_for(path)
        if item:
            self.tree.scrollToItem(item)
            self.tree.setFocus()
            self.tree.editItem(item, 0)

    def is_renaming(self) -> bool:
        return self.tree.state() == QAbstractItemView.State.EditingState

    def open_new_menu(self) -> None:
        """Abre o menu dropdown de criação logo abaixo do botão '+ Novo ▾'."""
        pos = self.new_btn.mapToGlobal(QPoint(0, self.new_btn.height() + 4))
        self.new_menu.popup(pos)

    def _semantic_icon_colors(self) -> tuple[str, str, str]:
        """Retorna tom monocromático/neutro suave para os ícones de tipo da árvore."""
        neutral = self._palette.muted if self._palette else "#8f8e8a"
        return neutral, neutral, neutral

    def _mono_tree_icon(self, name: str) -> QIcon:
        """Ícone monocromático suave que ganha contraste sutil quando selecionado ou ativo."""
        normal_color = self._palette.muted if self._palette else "#8f8e8a"
        active_color = self._palette.text_strong if self._palette else "#1c1c1a"
        base = icons.icon(name, normal_color, size=15)
        active = icons.icon(name, active_color, size=15)
        result = QIcon()
        result.addPixmap(base.pixmap(QSize(15, 15)), QIcon.Mode.Normal, QIcon.State.Off)
        result.addPixmap(active.pixmap(QSize(15, 15)), QIcon.Mode.Selected, QIcon.State.Off)
        result.addPixmap(active.pixmap(QSize(15, 15)), QIcon.Mode.Active, QIcon.State.Off)
        return result

    def _file_icon(self, path: Path, *, is_infinite: bool | None = None):
        if storage.is_paged_document(path):
            name = "file_pdf" if storage.is_pdf(path) else "file_book"
            return self._mono_tree_icon(name)
        if is_infinite if is_infinite is not None else storage.is_infinite_drawing(path):
            return self._mono_tree_icon("infinity")
        if storage.is_drawing(path):
            return self._mono_tree_icon("pen")
        return self._mono_tree_icon("file")

    def retranslate_ui(self) -> None:
        self.new_btn.setToolTip(i18n.tr("sidebar.new_tooltip"))
        self.new_note_action.setText(i18n.tr("sidebar.new_note"))
        self.new_note_action.setToolTip(i18n.tr("sidebar.new_note_tooltip"))
        self.new_drawing_action.setText(i18n.tr("sidebar.new_drawing"))
        self.new_drawing_action.setToolTip(i18n.tr("sidebar.new_drawing_tooltip"))
        self.new_infinite_action.setText(i18n.tr("sidebar.new_infinite"))
        self.new_infinite_action.setToolTip(i18n.tr("sidebar.new_infinite_tooltip"))
        self.folder_btn.setToolTip(i18n.tr("sidebar.open_folder_tooltip"))
        self.theme_btn.setToolTip(i18n.tr("sidebar.theme_toggle_tooltip"))
        self.theme_btn.setText("")
        self.theme_btn.setAccessibleName(
            i18n.tr("sidebar.theme_light") if self._is_dark else i18n.tr("sidebar.theme_dark")
        )
        self.settings_btn.setToolTip(i18n.tr("sidebar.settings_tooltip"))
        self.settings_btn.setText("")
        self.settings_btn.setAccessibleName(i18n.tr("settings.title"))
        self.empty_label.setText(i18n.tr("sidebar.empty_folder"))
        self._update_sort_icon()
        self._update_new_folder_tooltip()

    def apply_theme(self, p: Palette, is_dark: bool) -> None:
        self._palette = p
        self._is_dark = bool(is_dark)
        header_icon_color = p.muted
        self.folder_btn.setIcon(icons.icon("folder", header_icon_color, size=15))
        self.new_btn.setIcon(icons.icon("plus", header_icon_color, size=15))
        self.new_note_action.setIcon(icons.icon("file", p.muted, size=15))
        self.new_drawing_action.setIcon(icons.icon("pen", p.muted, size=15))
        self.new_infinite_action.setIcon(icons.icon("infinity", p.muted, size=15))
        self.new_folder_btn.setIcon(icons.icon("folder_plus", header_icon_color, size=15))
        self.settings_btn.setIcon(icons.icon("settings", p.muted, size=15))
        self._update_sort_icon()
        if is_dark:
            self.theme_btn.setIcon(icons.icon("sun", p.muted, size=15))
            self.theme_btn.setAccessibleName(i18n.tr("sidebar.theme_light"))
        else:
            self.theme_btn.setIcon(icons.icon("moon", p.muted, size=15))
            self.theme_btn.setAccessibleName(i18n.tr("sidebar.theme_dark"))
        self.theme_btn.setText("")
        if p.name == DARK:
            guide_color = QColor(255, 255, 255, 26)
            active_guide_color = QColor(255, 255, 255, 92)
            selected_bg = "#2C313C"
        elif p.name == BLUE:
            guide_color = QColor(190, 216, 248, 34)
            active_guide_color = QColor(190, 216, 248, 118)
            selected_bg = p.selected
        else:
            guide_color = QColor(28, 28, 26, 30)
            active_guide_color = QColor(28, 28, 26, 96)
            selected_bg = "#E6E2D8"
        self.tree.set_theme_colors(
            guide_color,
            p.muted,
            hover_bg=p.hover,
            selected_bg=selected_bg,
            chevron_active_color=p.text_strong,
            active_guide_color=active_guide_color,
        )
        self._refresh_tree_icons(self.tree.invisibleRootItem())

    def refresh_item_icon(self, path: Path, *, is_infinite: bool | None = None) -> None:
        """Atualiza o ícone de um item específico na árvore (ex.: alternância Paginado <-> Infinito)."""
        item = self._item_for(path)
        if item is None or bool(item.data(0, IS_DIR_ROLE)):
            return
        if path in self._pinned:
            item.setIcon(0, self._mono_tree_icon("pin"))
            return
        item.setIcon(0, self._file_icon(path, is_infinite=is_infinite))

    # ------------------------------------------------------------------ #
    # Internos                                                           #
    # ------------------------------------------------------------------ #

    def _is_active_folder(self, folder_path: Path) -> bool:
        if self._current_note is None:
            return False
        cur = self._resolved_path(self._current_note)
        fld = self._resolved_path(folder_path)
        return cur != fld and cur.is_relative_to(fld)

    def _is_direct_active_folder(self, folder_path: Path) -> bool:
        if self._current_note is None:
            return False
        return self._resolved_path(self._current_note).parent == self._resolved_path(folder_path)

    def _sync_folder_item(self, item: QTreeWidgetItem) -> None:
        raw = item.data(0, PATH_ROLE)
        folder_path = Path(raw) if raw else None
        is_active = bool(folder_path is not None and self._is_active_folder(folder_path))
        icon_name = "folder_open" if item.isExpanded() else "folder"
        item.setData(0, ICON_NAME_ROLE, icon_name)
        item.setData(0, ACTIVE_FOLDER_ROLE, is_active)

        if is_active and self._palette is not None:
            item.setIcon(0, icons.icon(icon_name, self._palette.text_strong, size=15))
        else:
            item.setIcon(0, self._mono_tree_icon(icon_name))

        dir_font = item.font(0)
        dir_font.setWeight(QFont.Weight.DemiBold if is_active else QFont.Weight.Medium)
        item.setFont(0, dir_font)
        if self._palette is not None:
            item.setForeground(
                0,
                QColor(self._palette.text_strong if is_active else self._palette.text),
            )

    def _refresh_active_folder_styles(self, parent: QTreeWidgetItem) -> None:
        for i in range(parent.childCount()):
            child = parent.child(i)
            if bool(child.data(0, IS_DIR_ROLE)):
                self._sync_folder_item(child)
                self._refresh_active_folder_styles(child)

    def _update_sort_icon(self) -> None:
        color = self._palette.muted if self._palette else "#8f8e8a"
        if self._sort_by == "recent":
            self.sort_btn.setIcon(icons.icon("clock", color, size=15))
            self.sort_btn.setToolTip(i18n.tr("sidebar.sort_recent_tooltip"))
        else:
            self.sort_btn.setIcon(icons.icon("sort_az", color, size=15))
            self.sort_btn.setToolTip(i18n.tr("sidebar.sort_az_tooltip"))

    def _toggle_sort(self) -> None:
        self._sort_by = "recent" if self._sort_by == "name" else "name"
        self._update_sort_icon()
        self.sortOrderChanged.emit(self._sort_by)
        self._rebuild_tree()

    def _refresh_tree_icons(self, parent: QTreeWidgetItem) -> None:
        pin_icon = self._mono_tree_icon("pin")
        file_icon = self._mono_tree_icon("file")
        draw_icon = self._mono_tree_icon("pen")
        inf_icon = self._mono_tree_icon("infinity")
        pdf_icon = self._mono_tree_icon("file_pdf")
        book_icon = self._mono_tree_icon("file_book")
        for i in range(parent.childCount()):
            child = parent.child(i)
            path = Path(child.data(0, PATH_ROLE))
            is_dir = bool(child.data(0, IS_DIR_ROLE))
            if is_dir:
                self._sync_folder_item(child)
                self._refresh_tree_icons(child)
            else:
                if path in self._pinned:
                    child.setIcon(0, pin_icon)
                elif storage.is_paged_document(path):
                    child.setIcon(0, pdf_icon if storage.is_pdf(path) else book_icon)
                elif storage.is_infinite_drawing(path):
                    child.setIcon(0, inf_icon)
                elif storage.is_drawing(path):
                    child.setIcon(0, draw_icon)
                else:
                    child.setIcon(0, file_icon)

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        raw = item.data(0, PATH_ROLE)
        if raw:
            self._expanded_dirs.add(Path(raw))
        if bool(item.data(0, IS_DIR_ROLE)):
            self._sync_folder_item(item)

    def _on_item_collapsed(self, item: QTreeWidgetItem) -> None:
        raw = item.data(0, PATH_ROLE)
        if raw:
            self._expanded_dirs.discard(Path(raw))
        if bool(item.data(0, IS_DIR_ROLE)):
            self._sync_folder_item(item)

    def _update_new_folder_tooltip(self) -> None:
        target = self.target_directory()
        if self._root_folder is None or target == self._root_folder:
            self.new_folder_btn.setToolTip(i18n.tr("sidebar.new_folder_root_tooltip"))
        else:
            self.new_folder_btn.setToolTip(
                i18n.tr("sidebar.new_folder_in_tooltip", name=target.name)
            )

    def _update_item_actions(self) -> None:
        self._update_new_folder_tooltip()

    def _icon(self, name: str):
        color = self._palette.muted if self._palette else "#8f8e8a"
        return icons.icon(name, color)

    @staticmethod
    def _resolved_path(path: Path) -> Path:
        try:
            return path.resolve()
        except OSError:
            return path

    def _item_for(self, path: Path) -> QTreeWidgetItem | None:
        target = self._resolved_path(path)

        def walk(parent: QTreeWidgetItem) -> QTreeWidgetItem | None:
            for i in range(parent.childCount()):
                child = parent.child(i)
                raw = child.data(0, PATH_ROLE)
                if raw is not None:
                    child_path = Path(raw)
                    if child_path == path or self._resolved_path(child_path) == target:
                        return child
                found = walk(child)
                if found is not None:
                    return found
            return None

        return walk(self.tree.invisibleRootItem())

    def _first_note_item(self, parent: QTreeWidgetItem) -> QTreeWidgetItem | None:
        for i in range(parent.childCount()):
            child = parent.child(i)
            if not child.data(0, IS_DIR_ROLE):
                return child
            found = self._first_note_item(child)
            if found is not None:
                return found
        return None

    def _on_current_changed(self, current: QTreeWidgetItem | None, _prev) -> None:
        self._update_item_actions()
        if current is not None and not current.data(0, IS_DIR_ROLE):
            self.noteActivated.emit(Path(current.data(0, PATH_ROLE)))

    def _on_item_clicked(self, item: QTreeWidgetItem | None, _column: int) -> None:
        if item is not None and not item.data(0, IS_DIR_ROLE):
            self.noteActivated.emit(Path(item.data(0, PATH_ROLE)))

    def _queue_rename(self, path: Path, new_name: str) -> None:
        self._pending_rename = (path, new_name)

    def _on_editor_closed(self, *_args) -> None:
        pending, self._pending_rename = self._pending_rename, None

        def emit() -> None:
            if pending:
                self.renameRequested.emit(*pending)
            self.renameFinished.emit()

        QTimer.singleShot(0, emit)

    def _build_context_menu(self, pos) -> QMenu:
        item = self.tree.itemAt(pos)
        menu = QMenu(self)
        root_dir = self._root_folder or Path.home()

        if item is None:
            new_folder = menu.addAction(self._icon("folder_plus"), i18n.tr("sidebar.ctx.new_folder"))
            new_folder.triggered.connect(lambda: self.newFolderRequested.emit(root_dir))

            new_note = menu.addAction(self._icon("plus"), i18n.tr("sidebar.ctx.new_note"))
            new_note.triggered.connect(lambda: self.newNoteRequested.emit(root_dir))

            new_draw = menu.addAction(self._icon("pen"), i18n.tr("sidebar.ctx.new_drawing"))
            new_draw.triggered.connect(lambda: self.newDrawingRequested.emit(root_dir))

            new_inf = menu.addAction(self._icon("infinity"), i18n.tr("sidebar.ctx.new_infinite"))
            new_inf.triggered.connect(lambda: self.newInfiniteDrawingRequested.emit(root_dir))
        else:
            path = Path(item.data(0, PATH_ROLE))
            is_dir = bool(item.data(0, IS_DIR_ROLE))
            target_dir = path if is_dir else path.parent

            if not is_dir:
                open_side = menu.addAction(
                    self._icon("split_horizontal"), i18n.tr("sidebar.ctx.open_to_side")
                )
                open_side.triggered.connect(lambda: self.openToSideRequested.emit(path))

                is_pinned = path in self._pinned
                pin_label = (
                    i18n.tr("sidebar.ctx.unpin") if is_pinned else i18n.tr("sidebar.ctx.pin")
                )
                pin_act = menu.addAction(self._icon("pin"), pin_label)
                pin_act.triggered.connect(lambda: self.pinToggleRequested.emit(path))
                menu.addSeparator()

            rename = menu.addAction(self._icon("pencil"), i18n.tr("sidebar.ctx.rename"))
            rename.setShortcut("F2")
            rename.triggered.connect(lambda: self.start_rename(path))

            if self._root_folder and path.parent != self._root_folder:
                move_root = menu.addAction(
                    self._icon("folder"), i18n.tr("sidebar.ctx.move_to_root")
                )
                move_root.triggered.connect(
                    lambda: self.moveRequested.emit(path, self._root_folder)
                )

            delete = menu.addAction(self._icon("trash"), i18n.tr("sidebar.ctx.delete"))
            delete.setShortcut("Del")
            delete.triggered.connect(lambda: self.deleteRequested.emit(path))
            menu.addSeparator()

            new_note = menu.addAction(self._icon("plus"), i18n.tr("sidebar.ctx.new_note_here"))
            new_note.triggered.connect(lambda: self.newNoteRequested.emit(target_dir))

            new_draw = menu.addAction(self._icon("pen"), i18n.tr("sidebar.ctx.new_drawing_here"))
            new_draw.triggered.connect(lambda: self.newDrawingRequested.emit(target_dir))

            new_inf = menu.addAction(
                self._icon("infinity"), i18n.tr("sidebar.ctx.new_infinite_here")
            )
            new_inf.triggered.connect(lambda: self.newInfiniteDrawingRequested.emit(target_dir))

            new_sub = menu.addAction(
                self._icon("folder_plus"), i18n.tr("sidebar.ctx.new_subfolder")
            )
            new_sub.triggered.connect(lambda: self.newFolderRequested.emit(target_dir))

            new_root_folder = menu.addAction(
                self._icon("folder_plus"), i18n.tr("sidebar.ctx.new_root_folder")
            )
            new_root_folder.triggered.connect(lambda: self.newFolderRequested.emit(root_dir))

        if self._current_note is not None and not storage.is_drawing(self._current_note):
            menu.addSeparator()
            exp_pdf = menu.addAction(self._icon("download"), i18n.tr("sidebar.ctx.export_pdf"))
            exp_pdf.triggered.connect(self.exportPdfRequested)
            exp_html = menu.addAction(self._icon("code"), i18n.tr("sidebar.ctx.export_html"))
            exp_html.triggered.connect(self.exportHtmlRequested)

        if self._root_folder is not None:
            menu.addSeparator()
            clean_act = menu.addAction(
                self._icon("image_clean"),
                i18n.tr("sidebar.ctx.clean_assets"),
            )
            clean_act.triggered.connect(self.cleanAssetsRequested)

        return menu

    def _show_context_menu(self, pos) -> None:
        menu = self._build_context_menu(pos)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.tree and event.type() == QEvent.Type.KeyPress and not self.is_renaming():
            item = self.tree.currentItem()
            key = event.key()
            if item is not None and key == Qt.Key.Key_F2:
                self.start_rename(Path(item.data(0, PATH_ROLE)))
                return True
            if item is not None and key in (Qt.Key.Key_Delete,):
                self.deleteRequested.emit(Path(item.data(0, PATH_ROLE)))
                return True
        return super().eventFilter(obj, event)
