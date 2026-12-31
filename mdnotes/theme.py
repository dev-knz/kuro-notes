"""Paletas e folha de estilo (QSS) dos temas claro e escuro."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

LIGHT = "light"
DARK = "dark"
BLUE = "blue"
DARK_THEMES: tuple[str, ...] = (DARK, BLUE)

# Tokens editoriais para o papel natural e linhas hairline do Calendário
CALENDAR_PAPER_BG = "#FBF9F4"
CALENDAR_OUT_OF_MONTH_BG = "#F6F3EC"
CALENDAR_HAIRLINE = "#EDE8DF"


@dataclass(frozen=True)
class Palette:
    name: str
    sidebar_bg: str
    editor_bg: str      # igual ao --bg do editor.css
    text: str
    text_strong: str
    muted: str
    hover: str
    selected: str
    border: str
    input_bg: str
    accent: str         # discreto: usado só em foco/seleção de texto
    danger: str


def is_dark_theme(name_or_palette: str | Palette | None) -> bool:
    """Retorna True para temas de superfície escura (`dark` e `blue`)."""
    if name_or_palette is None:
        return False
    key = name_or_palette.name if isinstance(name_or_palette, Palette) else str(name_or_palette)
    return key in DARK_THEMES


PALETTES: dict[str, Palette] = {
    LIGHT: Palette(
        name=LIGHT,
        sidebar_bg="#F0EEE8",
        editor_bg="#f7f6f2",
        text="#26282E",
        text_strong="#181A1F",
        muted="#686762",
        hover="#E6E3DA",
        selected="#DDD9CE",
        border="#DCD9D0",
        input_bg="#ffffff",
        accent="#2B5B84",
        danger="#B85A3A",
    ),
    DARK: Palette(
        name=DARK,
        sidebar_bg="#181a1f",
        editor_bg="#1e2128",
        text="#e6e9ef",
        text_strong="#f4f6fa",
        muted="#9aa3b2",
        hover="#2c313c",
        selected="#343b49",
        border="#2e3340",
        input_bg="#262a33",
        accent="#6c7e96",
        danger="#e07a6a",
    ),
    BLUE: Palette(
        name=BLUE,
        sidebar_bg="#2B466C",
        editor_bg="#1E304A",
        text="#EAF1FA",
        text_strong="#F7FAFF",
        muted="#A3B9D6",
        hover="#385A8A",
        selected="#3E5F8F",
        border="#3E5F8F",
        input_bg="#243B5C",
        accent="#74B0EA",
        danger="#E07A6A",
    ),
}

UI_FONT_FAMILIES: tuple[str, ...] = ("Inter", "Noto Sans", "Segoe UI", "sans-serif")
MONO_FONT_FAMILIES: tuple[str, ...] = (
    "JetBrains Mono",
    "Consolas",
    "Fira Code",
    "Cascadia Mono",
    "DejaVu Sans Mono",
    "monospace",
)

UI_FONT = '"Inter", "Noto Sans", "Segoe UI", system-ui, sans-serif'
SERIF_FONT = (
    '"Instrument Serif", "Playfair Display", "Cormorant Garamond", "Newsreader", '
    '"Lora", "EB Garamond", "Georgia", "Liberation Serif", "Noto Serif", "DejaVu Serif", serif'
)
MONO_FONT = '"JetBrains Mono", "Consolas", "Fira Code", "Cascadia Mono", "DejaVu Sans Mono", monospace'


def create_ui_font(point_size: float = 10.0) -> QFont:
    """Cria a fonte padrão da interface com pilha explícita e antialiasing nítido."""
    font = QFont()
    font.setFamilies(list(UI_FONT_FAMILIES))
    font.setPointSizeF(point_size)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def create_mono_font(
    point_size: float | None = None,
    *,
    pixel_size: int | None = None,
    weight: QFont.Weight | None = None,
) -> QFont:
    """Cria fonte monoespaçada nítida com dígitos tabulares (`tnum`) para cronômetros e badges."""
    font = QFont()
    font.setFamilies(list(MONO_FONT_FAMILIES))
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setFixedPitch(True)
    if hasattr(font, "setFeature") and hasattr(QFont, "Tag"):
        font.setFeature(QFont.Tag("tnum"), 1)
    if pixel_size is not None:
        font.setPixelSize(pixel_size)
    elif point_size is not None:
        font.setPointSizeF(point_size)
    if weight is not None:
        font.setWeight(weight)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _register_ttf_directory(directory: Path) -> list[str]:
    if not directory.is_dir():
        return []
    loaded: list[str] = []
    seen: set[str] = set()
    for ttf_path in sorted(directory.glob("*.ttf")):
        if not ttf_path.is_file():
            continue
        try:
            font_id = QFontDatabase.addApplicationFont(str(ttf_path))
        except Exception:  # noqa: BLE001 - fallback silencioso se fonte estiver corrompida/ilegível
            continue
        if font_id < 0:
            continue
        for family in QFontDatabase.applicationFontFamilies(font_id):
            if family not in seen:
                seen.add(family)
                loaded.append(family)
    return loaded


def load_bundled_fonts(fonts_dir: Path | None = None) -> list[str]:
    """Registra fontes `.ttf` embutidas em `mdnotes/assets/fonts/` no QFontDatabase.

    Retorna a lista de famílias carregadas; faz fallback silencioso se o diretório
    ou algum arquivo `.ttf` estiver ausente.
    """
    if fonts_dir is not None:
        return _register_ttf_directory(Path(fonts_dir))

    try:
        fonts_resource = resources.files("mdnotes").joinpath("assets", "fonts")
        with resources.as_file(fonts_resource) as resolved_dir:
            loaded = _register_ttf_directory(Path(resolved_dir))
            if loaded:
                return loaded
    except Exception:  # noqa: BLE001 - fallback para caminho relativo ao pacote
        pass

    fallback_dir = Path(__file__).resolve().parent / "assets" / "fonts"
    return _register_ttf_directory(fallback_dir)


def palette(name: str) -> Palette:
    return PALETTES.get(name, PALETTES[LIGHT])


def qpalette(p: Palette) -> QPalette:
    """QPalette coerente para diálogos e widgets nativos."""
    qp = QPalette()
    c = QColor
    qp.setColor(QPalette.ColorRole.Window, c(p.sidebar_bg))
    qp.setColor(QPalette.ColorRole.WindowText, c(p.text))
    qp.setColor(QPalette.ColorRole.Base, c(p.input_bg))
    qp.setColor(QPalette.ColorRole.AlternateBase, c(p.hover))
    qp.setColor(QPalette.ColorRole.Text, c(p.text))
    qp.setColor(QPalette.ColorRole.Button, c(p.sidebar_bg))
    qp.setColor(QPalette.ColorRole.ButtonText, c(p.text))
    qp.setColor(QPalette.ColorRole.Highlight, c(p.selected))
    qp.setColor(QPalette.ColorRole.HighlightedText, c(p.text_strong))
    qp.setColor(QPalette.ColorRole.ToolTipBase, c(p.input_bg))
    qp.setColor(QPalette.ColorRole.ToolTipText, c(p.text))
    qp.setColor(QPalette.ColorRole.PlaceholderText, c(p.muted))
    qp.setColor(QPalette.ColorRole.Link, c(p.text))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        qp.setColor(QPalette.ColorGroup.Disabled, role, c(p.muted))
    return qp


def stylesheet(p: Palette) -> str:
    is_dark = is_dark_theme(p)
    is_blue = p.name == BLUE
    settings_bg = "#222630" if is_dark else "#F8F6F1"
    settings_border = "#2E3340" if is_dark else "#DCD9D0"
    settings_divider = "#2C313E" if is_dark else "#E6E3DB"
    settings_seg_bg = "#191C24" if is_dark else "#ECEAE2"
    settings_seg_active = "#2B303D" if is_dark else "#FFFFFF"
    calc_eq_bg = "#4C84BE" if is_blue else ("#4A6484" if is_dark else "#2B5B84")
    calc_eq_hover = "#5A93CE" if is_blue else ("#587599" if is_dark else "#234B6D")
    calc_eq_fg = "#FFFFFF"
    settings_card_bg = "#272C37" if is_dark else "#FFFFFF"
    settings_card_hover = "#2D3340" if is_dark else "#F3F1EB"
    settings_accent = "#7B98BA" if is_dark else "#2B5B84"
    accent_tint = "rgba(123, 152, 186, 0.16)" if is_dark else "rgba(43, 91, 132, 0.11)"
    accent_tint_border = "rgba(123, 152, 186, 0.34)" if is_dark else "rgba(43, 91, 132, 0.28)"
    settings_modal_bg = "#1F3452" if is_blue else ("#20242D" if is_dark else "#FBF9F4")
    settings_rail_bg = "#1A2C46" if is_blue else ("#1B1E26" if is_dark else "#F4F1EA")
    settings_rail_active = (
        "rgba(190, 216, 248, 0.14)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else "#EAE5DC")
    )
    settings_rail_hover = (
        "rgba(190, 216, 248, 0.08)"
        if is_blue
        else ("rgba(255, 255, 255, 0.045)" if is_dark else "rgba(28, 28, 26, 0.045)")
    )
    settings_modal_border = (
        "rgba(190, 216, 248, 0.18)"
        if is_blue
        else ("rgba(255, 255, 255, 0.09)" if is_dark else "#DFDAD0")
    )
    settings_modal_divider = (
        "rgba(190, 216, 248, 0.14)"
        if is_blue
        else ("rgba(255, 255, 255, 0.07)" if is_dark else "#E9E4DA")
    )
    settings_modal_seg_bg = (
        "rgba(190, 216, 248, 0.10)"
        if is_blue
        else ("rgba(255, 255, 255, 0.06)" if is_dark else "#F0EDE6")
    )
    settings_modal_seg_active = "#2B466C" if is_blue else ("#2B303D" if is_dark else "#FFFFFF")
    settings_seg_active_border = (
        "rgba(190, 216, 248, 0.22)"
        if is_blue
        else ("rgba(255, 255, 255, 0.10)" if is_dark else "#E2DDD3")
    )
    settings_modal_card_bg = "#243B5C" if is_blue else ("#262A34" if is_dark else "#FFFFFF")
    settings_modal_card_hover = "#2A4468" if is_blue else ("#2C313D" if is_dark else "#F7F5F0")
    settings_card_hover_border = (
        "rgba(190, 216, 248, 0.30)"
        if is_blue
        else ("rgba(255, 255, 255, 0.18)" if is_dark else "#C9C3B8")
    )
    settings_modal_accent = "#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#4B637A")
    settings_kbd_bg = (
        "rgba(190, 216, 248, 0.12)"
        if is_blue
        else ("rgba(255, 255, 255, 0.07)" if is_dark else "#F2EFE9")
    )
    settings_kbd_border = (
        "rgba(190, 216, 248, 0.22)"
        if is_blue
        else ("rgba(255, 255, 255, 0.13)" if is_dark else "#DDD8CE")
    )
    settings_kbd_fg = "#EAF1FA" if is_blue else ("#E6E9EF" if is_dark else "#3E3C37")
    chrome_bg = "#2B466C" if is_blue else ("#1D2027" if is_dark else "#F4F3EE")
    chrome_divider = (
        "#3E5F8F"
        if is_blue
        else ("rgba(255, 255, 255, 0.06)" if is_dark else "rgba(24, 26, 31, 0.07)")
    )
    topbar_vdiv = (
        "#3E5F8F"
        if is_blue
        else ("rgba(255, 255, 255, 0.12)" if is_dark else "rgba(24, 26, 31, 0.12)")
    )
    tab_hover_bg = (
        "rgba(255, 255, 255, 0.08)"
        if is_blue
        else ("rgba(255, 255, 255, 0.05)" if is_dark else "rgba(24, 26, 31, 0.045)")
    )
    tab_active_bg = "#385A8A" if is_blue else ("#282C36" if is_dark else "#FFFFFF")
    tab_active_border = (
        "rgba(180, 212, 250, 0.22)"
        if is_blue
        else ("rgba(255, 255, 255, 0.09)" if is_dark else "rgba(24, 26, 31, 0.10)")
    )
    tab_inactive_split_bg = (
        "rgba(255, 255, 255, 0.05)"
        if is_blue
        else ("rgba(255, 255, 255, 0.04)" if is_dark else "rgba(255, 255, 255, 0.55)")
    )
    sidebar_divider = (
        "rgba(255, 255, 255, 0.08)"
        if is_blue
        else ("rgba(255, 255, 255, 0.06)" if is_dark else "rgba(28, 28, 26, 0.07)")
    )
    scratch_btn_hover = (
        "rgba(180, 212, 250, 0.12)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else "rgba(24, 26, 31, 0.06)")
    )
    scratch_btn_checked = (
        "rgba(180, 212, 250, 0.22)"
        if is_blue
        else ("rgba(255, 255, 255, 0.14)" if is_dark else "rgba(24, 26, 31, 0.10)")
    )
    scratch_minimap_bg = (
        "rgba(43, 70, 108, 0.94)"
        if is_blue
        else ("rgba(34, 38, 48, 0.94)" if is_dark else "rgba(250, 249, 245, 0.95)")
    )
    cal_bg = p.editor_bg if is_dark else CALENDAR_PAPER_BG
    cal_hairline = (
        "rgba(190, 216, 248, 0.14)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else CALENDAR_HAIRLINE)
    )
    cal_text = p.text_strong if is_dark else "#222222"
    cal_muted = p.muted if is_dark else "#7C7872"
    cal_muted_soft = p.muted if is_dark else "#8B8782"
    cal_accent = "#7DB8F2" if is_blue else ("#7FA5CC" if is_dark else "#263E56")
    cal_hover_soft = (
        "rgba(190, 216, 248, 0.10)"
        if is_blue
        else ("rgba(255, 255, 255, 0.06)" if is_dark else "rgba(38, 62, 86, 0.05)")
    )
    cal_pressed_soft = (
        "rgba(190, 216, 248, 0.16)"
        if is_blue
        else ("rgba(255, 255, 255, 0.10)" if is_dark else "rgba(38, 62, 86, 0.09)")
    )
    cal_review_bg = "#89BBE8" if is_blue else ("#8BAFD1" if is_dark else "#556F8A")
    cal_review_hover = "#9CC9F0" if is_blue else ("#9DBEDC" if is_dark else "#263E56")
    cal_review_fg = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
    fc_paper_bg = "#1F3452" if is_blue else ("#20242D" if is_dark else "#FCFBF8")
    fc_paper_border = (
        "rgba(190, 216, 248, 0.16)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else "rgba(28, 28, 26, 0.10)")
    )
    fc_hairline = (
        "rgba(190, 216, 248, 0.14)"
        if is_blue
        else ("rgba(255, 255, 255, 0.07)" if is_dark else "rgba(28, 28, 26, 0.08)")
    )
    fc_primary_bg = "#89BBE8" if is_blue else ("#7FA5CC" if is_dark else "#2C3E52")
    fc_primary_hover = "#9CC9F0" if is_blue else ("#93B6DA" if is_dark else "#395069")
    fc_primary_fg = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
    fc_focus_ring = (
        "rgba(137, 187, 232, 0.42)"
        if is_blue
        else ("rgba(127, 165, 204, 0.38)" if is_dark else "rgba(44, 62, 82, 0.28)")
    )
    fc_chip_bg = (
        "rgba(137, 187, 232, 0.14)"
        if is_blue
        else ("rgba(127, 165, 204, 0.14)" if is_dark else "#E8EEF3")
    )
    fc_chip_hover = (
        "rgba(137, 187, 232, 0.22)"
        if is_blue
        else ("rgba(127, 165, 204, 0.22)" if is_dark else "#DCE5ED")
    )
    fc_chip_fg = "#B8D8F8" if is_blue else ("#B4CCE4" if is_dark else "#3B5268")
    fc_keycap_bg = (
        "rgba(15, 29, 48, 0.16)"
        if is_blue
        else ("rgba(17, 21, 28, 0.16)" if is_dark else "rgba(255, 255, 255, 0.15)")
    )
    fc_keycap_fg = (
        "rgba(15, 29, 48, 0.85)"
        if is_blue
        else ("rgba(17, 21, 28, 0.85)" if is_dark else "rgba(255, 255, 255, 0.86)")
    )
    fc_toggle_bg = (
        "rgba(190, 216, 248, 0.10)"
        if is_blue
        else ("rgba(255, 255, 255, 0.06)" if is_dark else "#F1EFEA")
    )
    today_paper_bg = "#1F3452" if is_blue else ("#1E2128" if is_dark else "#FCFBF8")
    today_card_bg = "#243B5C" if is_blue else ("#242933" if is_dark else "#F6F2EA")
    today_card_border = (
        "rgba(190, 216, 248, 0.16)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else "rgba(28, 28, 26, 0.09)")
    )
    today_hairline = (
        "rgba(190, 216, 248, 0.14)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else "rgba(28, 28, 26, 0.09)")
    )
    today_primary_bg = "#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#364B63")
    today_primary_hover = "#94C6F5" if is_blue else ("#8FAAC9" if is_dark else "#2B3E53")
    today_primary_fg = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
    today_badge_bg = (
        "rgba(15, 29, 48, 0.16)"
        if is_blue
        else ("rgba(17, 21, 28, 0.18)" if is_dark else "rgba(255, 255, 255, 0.16)")
    )
    today_badge_fg = (
        "rgba(15, 29, 48, 0.90)"
        if is_blue
        else ("rgba(17, 21, 28, 0.90)" if is_dark else "rgba(255, 255, 255, 0.92)")
    )
    today_ghost_bg = (
        "rgba(190, 216, 248, 0.06)"
        if is_blue
        else ("rgba(255, 255, 255, 0.04)" if is_dark else "rgba(255, 255, 255, 0.55)")
    )
    today_ghost_hover = (
        "rgba(190, 216, 248, 0.12)"
        if is_blue
        else ("rgba(255, 255, 255, 0.08)" if is_dark else "#EFECE4")
    )
    today_focus_border = "#7DB8F2" if is_blue else ("#7B98BA" if is_dark else "#4B637A")
    today_link_fg = "#8CC2F5" if is_blue else ("#8BAAC9" if is_dark else "#4B637A")
    today_input_bg = "#1A2C46" if is_blue else ("#1A1E26" if is_dark else "#FFFFFF")
    return f"""
* {{
    font-family: {UI_FONT};
    outline: 0;
}}

QMainWindow, QWidget#Central {{
    background: {p.editor_bg};
}}

/* ---------- Barra lateral ---------- */
QFrame#Sidebar {{
    background: {p.sidebar_bg};
    border: none;
    border-right: 1px solid {sidebar_divider};
}}
QFrame#SidebarHeader {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {chrome_divider};
}}
QLabel#FolderLabel {{
    color: {p.text_strong};
    background: transparent;
    border: none;
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    font-size: 13.5px;
    font-weight: 500;
    letter-spacing: 0.4px;
    padding: 0 6px 0 0;
}}
QLabel#SectionLabel {{
    color: {p.muted};
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.3px;
    padding: 0 16px;
}}
QLabel#EmptyListLabel {{
    color: {p.muted};
    font-size: 11.5px;
    padding: 6px 16px;
}}
QLabel#ShortcutBadge {{
    color: {p.muted};
    background: {'#232731' if is_dark else '#E5E2D9'};
    border: none;
    border-radius: 3px;
    padding: 1px 6px;
    font-family: {MONO_FONT};
    font-size: 11px;
    font-weight: 500;
}}

QToolButton, QPushButton#SidebarAction {{
    background: transparent;
    color: {p.text};
    border: none;
    border-radius: 5px;
    font-size: 12.5px;
}}
QToolButton {{
    padding: 4px;
}}
QPushButton#SidebarAction {{
    text-align: left;
    padding: 5px 8px;
    color: {p.muted};
}}
QToolButton:hover, QPushButton#SidebarAction:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton:pressed, QPushButton#SidebarAction:pressed {{
    background: {p.selected};
}}
QToolButton#SidebarNewBtn,
QToolButton#SidebarHeaderBtn,
QToolButton#SidebarFooterBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 6px;
    padding: 0px;
}}
QToolButton#SidebarNewBtn:hover,
QToolButton#SidebarHeaderBtn:hover,
QToolButton#SidebarFooterBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton#SidebarNewBtn:pressed,
QToolButton#SidebarHeaderBtn:pressed,
QToolButton#SidebarFooterBtn:pressed {{
    background: {p.selected};
}}
QMenu#SidebarNewMenu {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {'#3A4152' if is_dark else '#DCD9D0'};
    border-radius: 8px;
    padding: 5px;
}}
QMenu#SidebarNewMenu::item {{
    padding: 6px 18px 6px 10px;
    border-radius: 5px;
    font-size: 12.5px;
}}
QMenu#SidebarNewMenu::item:selected {{
    background: {p.hover};
    color: {p.text_strong};
}}

/* ---------- Busca na barra lateral ---------- */
QLineEdit#SidebarSearch {{
    background: {p.hover};
    color: {p.text_strong};
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 12px;
    selection-background-color: {p.selected};
    selection-color: {p.text_strong};
}}
QLineEdit#SidebarSearch:focus {{
    background: {p.input_bg};
    border: 1px solid {p.border};
}}

/* ---------- Lista / Árvore de notas ---------- */
QListWidget#NoteList {{
    background: transparent;
    border: none;
    color: {p.text};
    font-size: 12.5px;
    padding: 2px 0;
}}
QListWidget#NoteList::item {{
    padding: 5px 8px;
    margin: 1px 6px;
    border-radius: 5px;
    border: none;
}}
QListWidget#NoteList::item:hover {{
    background: {p.hover};
}}
QListWidget#NoteList::item:selected {{
    background: {'#2C313C' if is_dark else '#E6E2D8'};
    color: {p.text_strong};
    font-weight: 600;
}}
QFrame#SidebarFooter {{
    background: transparent;
    border: none;
    border-top: 1px solid {'rgba(190, 216, 248, 0.12)' if is_blue else ('rgba(255, 255, 255, 0.07)' if is_dark else 'rgba(28, 28, 26, 0.08)')};
}}
QTreeWidget#NoteTree {{
    background: transparent;
    border: none;
    color: {p.text};
    font-size: 12.5px;
    padding: 6px 0 4px 0;
    show-decoration-selected: 0;
}}
QTreeWidget#NoteTree::item {{
    padding: 5px 10px 5px 4px;
    margin: 0px;
    border: none;
    border-radius: 0px;
    background: transparent;
}}
QTreeWidget#NoteTree::item:hover {{
    background: transparent;
    border: none;
}}
QTreeWidget#NoteTree::item:selected,
QTreeWidget#NoteTree::item:selected:active,
QTreeWidget#NoteTree::item:selected:!active {{
    background: transparent;
    border: none;
    color: {p.text_strong};
}}
QTreeWidget#NoteTree::branch,
QTreeWidget#NoteTree::branch:hover,
QTreeWidget#NoteTree::branch:selected,
QTreeWidget#NoteTree::branch:selected:active,
QTreeWidget#NoteTree::branch:selected:!active {{
    background: transparent;
    border: none;
    margin: 0px;
}}
QListWidget#NoteList QLineEdit, QTreeWidget#NoteTree QLineEdit {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.accent};
    border-radius: 3px;
    padding: 1px 4px;
    selection-background-color: {p.selected};
    selection-color: {p.text_strong};
}}

/* ---------- Barra superior do editor e busca local (Ctrl+F) ---------- */
QFrame#TopBar {{
    background: {chrome_bg};
    border: none;
    border-bottom: 1px solid {chrome_divider};
}}
QLabel#TitleLabel {{
    color: {p.muted};
    font-size: 13px;
}}
QFrame#StatusDot {{
    border: none;
    border-radius: 3px;
    background: {'#78A88C' if is_blue else ('#6D9C7E' if is_dark else '#7BA38A')};
}}
QFrame#StatusDot[state="saving"] {{
    background: {'#D19D5C' if is_dark else '#C28258'};
}}
QFrame#StatusDot[state="readonly"] {{
    background: {p.muted};
}}
QLabel#StatsLabel {{
    color: {p.muted};
    font-size: 11.5px;
    padding: 0 2px;
}}
QToolButton:checked {{
    background: {p.selected};
    color: {p.text_strong};
}}
QFrame#FindBar {{
    background: {p.sidebar_bg};
    border: 1px solid {p.border};
    border-radius: 4px;
}}
QLineEdit#FindInput {{
    background: transparent;
    color: {p.text_strong};
    border: none;
    padding: 3px 6px;
    font-size: 12.5px;
}}
QFrame#ViewTabBar {{
    background: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
}}
QPushButton#ViewTabBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 2px 1px 0px 1px;
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    font-size: 12.5px;
    font-weight: 400;
    letter-spacing: 0.2px;
}}
QPushButton#ViewTabBtn:hover {{
    color: {p.text_strong};
    background: transparent;
}}
QPushButton#ViewTabBtn:checked {{
    background: transparent;
    color: {p.text_strong};
    border: none;
    border-bottom: 2px solid {p.text_strong};
    font-weight: 500;
}}
QFrame#TopCommandBar {{
    background: {'rgba(12, 22, 38, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.025)' if is_dark else 'rgba(28, 28, 26, 0.024)')};
    border: 1px solid {'rgba(190, 216, 248, 0.14)' if is_blue else ('rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(28, 28, 26, 0.09)')};
    border-radius: 6px;
}}
QFrame#TopCommandBar:hover {{
    background: {'rgba(12, 22, 38, 0.34)' if is_blue else ('rgba(255, 255, 255, 0.045)' if is_dark else 'rgba(28, 28, 26, 0.045)')};
    border-color: {'rgba(190, 216, 248, 0.24)' if is_blue else ('rgba(255, 255, 255, 0.16)' if is_dark else 'rgba(28, 28, 26, 0.15)')};
}}
QPushButton#CommandBarMainBtn {{
    background: transparent;
    color: {p.text_strong};
    border: none;
    border-radius: 5px;
    padding: 0px;
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    font-size: 12.5px;
    font-weight: 400;
    text-align: left;
}}
QPushButton#CommandBarMainBtn[placeholder="true"] {{
    color: {p.muted};
    font-weight: 400;
}}
QLabel#CommandBarPathLabel {{
    background: transparent;
    color: {p.text_strong};
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    font-size: 12.5px;
    font-weight: 400;
}}
QLabel#CommandBarSearchIcon {{
    background: transparent;
}}
QLabel#CommandBarHintLabel {{
    background: transparent;
    color: {'rgba(190, 216, 248, 0.42)' if is_blue else ('rgba(255, 255, 255, 0.30)' if is_dark else 'rgba(28, 28, 26, 0.34)')};
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    font-size: 10.5px;
    font-weight: 400;
    padding: 0 3px;
}}
QToolButton#CommandBarMenuBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 0;
}}
QToolButton#CommandBarMenuBtn:hover {{
    background: {'rgba(255, 255, 255, 0.09)' if (is_dark or is_blue) else 'rgba(28, 28, 26, 0.06)'};
}}
QToolButton#CommandBarMenuBtn:pressed {{
    background: {'rgba(255, 255, 255, 0.14)' if (is_dark or is_blue) else 'rgba(28, 28, 26, 0.10)'};
}}
QPushButton#DocsMenuItemBtn {{
    background: transparent;
    color: {p.text};
    border: none;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 12.5px;
    text-align: left;
}}
QPushButton#DocsMenuItemBtn[activeDoc="true"] {{
    color: {p.text_strong};
    font-weight: 600;
}}
QPushButton#DocsMenuItemBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton#DocsMenuCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 0;
}}
QToolButton#DocsMenuCloseBtn:hover {{
    background: {p.hover};
}}
QDialog#QuickSwitcherDialog {{
    background: transparent;
    border: none;
}}
QFrame#QuickSwitcherCard {{
    background: {'#223755' if is_blue else ('#20242D' if is_dark else '#FAF9F6')};
    border: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
    border-radius: 12px;
}}
QLineEdit#QuickSwitcherInput {{
    background: transparent;
    color: {p.text_strong};
    border: none;
    outline: none;
    padding: 4px 0px;
    font-size: 13.5px;
}}
QLineEdit#QuickSwitcherInput:focus {{
    background: transparent;
    border: none;
    outline: none;
}}
QFrame#QuickSwitcherDivider {{
    background: {'rgba(190, 216, 248, 0.14)' if is_blue else ('rgba(255, 255, 255, 0.07)' if is_dark else 'rgba(28, 28, 26, 0.07)')};
    border: none;
}}
QListWidget#QuickSwitcherList {{
    background: transparent;
    border: none;
    color: {p.text};
    font-size: 12.5px;
    outline: none;
    padding-right: 4px;
}}
QListWidget#QuickSwitcherList::item {{
    padding: 7px 10px;
    border-radius: 7px;
    margin: 1px 2px;
}}
QListWidget#QuickSwitcherList::item:selected, QListWidget#QuickSwitcherList::item:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QLabel#QuickSwitcherFooterHint {{
    background: transparent;
    color: {'rgba(190, 216, 248, 0.50)' if is_blue else ('rgba(255, 255, 255, 0.36)' if is_dark else 'rgba(28, 28, 26, 0.42)')};
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    font-size: 11px;
    padding: 5px 14px 6px 14px;
}}
QListWidget#QuickSwitcherList QScrollBar:vertical {{
    background: transparent;
    width: 4px;
    margin: 4px 2px 4px 0px;
    border: none;
}}
QListWidget#QuickSwitcherList QScrollBar::handle:vertical {{
    background: {'rgba(190, 216, 248, 0.24)' if is_blue else ('rgba(255, 255, 255, 0.16)' if is_dark else 'rgba(28, 28, 26, 0.18)')};
    border-radius: 2px;
    min-height: 24px;
}}
QListWidget#QuickSwitcherList QScrollBar::add-line:vertical,
QListWidget#QuickSwitcherList QScrollBar::sub-line:vertical,
QListWidget#QuickSwitcherList QScrollBar::add-page:vertical,
QListWidget#QuickSwitcherList QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
    border: none;
}}

/* ---------- Divisor ---------- */
QSplitter::handle {{
    background: transparent;
}}
QSplitter#RightSidebarSplitter::handle:vertical {{
    background: transparent;
    border-top: 1px solid {p.border};
    height: 5px;
}}
QSplitter#RightSidebarSplitter::handle:vertical:hover {{
    background: {p.hover};
    border-top: 1px solid {p.accent};
}}
QSplitter#WorkspaceSplitter::handle:horizontal {{
    background: {p.border};
    width: 1px;
}}
QSplitter#WorkspaceSplitter::handle:horizontal:hover {{
    background: {p.accent};
}}

/* ---------- Painéis da tela dividida (Split View) ---------- */
QFrame#DocumentPane {{
    background: {p.editor_bg};
    border: none;
}}
QFrame#DocumentPane[splitOpen="true"][active="true"] {{
    border-top: 2px solid {p.accent};
}}
QFrame#DocumentPane[splitOpen="true"][active="false"] {{
    border-top: 2px solid transparent;
}}
QFrame#TopBarDivider {{
    background: {topbar_vdiv};
    border: none;
    margin: 0px 6px;
}}
QWidget#InlineTabHost {{
    background: transparent;
    border: none;
}}
QFrame#PaneHeader {{
    background: {chrome_bg};
    border: none;
    border-bottom: 1px solid {chrome_divider};
}}
QWidget#DocumentTabBar, QScrollArea#DocumentTabScroll, QWidget#DocumentTabContainer {{
    background: transparent;
    border: none;
}}
QFrame#DocumentTab {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    margin: 3px 0px;
}}
QWidget#DocumentTabBar[inline="true"] QFrame#DocumentTab {{
    border: 1px solid transparent;
    border-radius: 6px;
    margin: 3px 0px;
}}
QFrame#DocumentTab[hovered="true"][active="false"] {{
    background: {tab_hover_bg};
}}
QFrame#DocumentTab[active="true"] {{
    background: {tab_active_bg};
    border: 1px solid {tab_active_border};
    border-radius: 6px;
}}
QWidget#DocumentTabBar[inline="true"] QFrame#DocumentTab[active="true"] {{
    background: {tab_active_bg};
    border: 1px solid {tab_active_border};
    border-radius: 6px;
}}
QFrame#DocumentPane[splitOpen="true"][active="false"] QFrame#DocumentTab[active="true"] {{
    background: {tab_inactive_split_bg};
    border: 1px solid transparent;
}}
QLabel#DocumentTabIcon {{
    background: transparent;
}}
QLabel#DocumentTabTitle {{
    color: {p.muted};
    font-size: 12px;
    font-weight: 500;
    background: transparent;
}}
QFrame#DocumentTab[hovered="true"][active="false"] QLabel#DocumentTabTitle {{
    color: {p.text};
}}
QFrame#DocumentTab[active="true"] QLabel#DocumentTabTitle {{
    color: {p.text_strong};
    font-weight: 600;
}}
QFrame#DocumentTabDirtyDot {{
    background: {p.accent};
    border: none;
    border-radius: 3px;
}}
QLabel#DocumentTabReadOnlyBadge {{
    color: {p.muted};
    background: {p.hover};
    border: 1px solid {p.border};
    border-radius: 4px;
    padding: 0px 5px;
    font-size: 10px;
    font-weight: 500;
}}
QToolButton#DocumentTabCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 2px;
}}
QToolButton#DocumentTabCloseBtn:hover {{
    background: {p.hover};
}}
QToolButton#DocumentTabCloseBtn:pressed {{
    background: {p.selected};
}}
QLabel#PaneTitle {{
    color: {p.muted};
    font-size: 12px;
    font-weight: 500;
}}
QFrame#DocumentPane[active="true"] QLabel#PaneTitle {{
    color: {p.text_strong};
    font-weight: 600;
}}
QLabel#PaneStats {{
    color: {p.muted};
    font-size: 11px;
    padding: 0 4px;
}}
QLabel#PaneReadOnlyBadge {{
    color: {p.muted};
    background: {p.hover};
    border: 1px solid {p.border};
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 500;
}}
QToolButton#PaneCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 3px;
}}
QToolButton#PaneCloseBtn:hover {{
    background: {p.hover};
}}
QToolButton#PaneCreateCardBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 11px;
    font-weight: 500;
}}
QToolButton#PaneCreateCardBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
    border-color: {p.border};
}}
QToolButton#PaneCreateCardBtn:pressed {{
    background: {p.selected};
}}
QToolButton#TopBarIconBtn,
QToolButton#CreateCardTopBtn,
QToolButton#SplitViewBtn,
QToolButton#RightSidebarToggleBtn {{
    background: transparent;
    color: {p.text};
    border: none;
    border-radius: 6px;
    padding: 0;
}}
QToolButton#TopBarIconBtn:hover,
QToolButton#CreateCardTopBtn:hover,
QToolButton#SplitViewBtn:hover,
QToolButton#RightSidebarToggleBtn:hover {{
    background: {'rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(0, 0, 0, 0.06)'};
    color: {p.text_strong};
}}
QToolButton#TopBarIconBtn:checked,
QToolButton#TopBarIconBtn:pressed,
QToolButton#CreateCardTopBtn:pressed,
QToolButton#SplitViewBtn:checked,
QToolButton#SplitViewBtn:pressed,
QToolButton#RightSidebarToggleBtn:pressed {{
    background: {'rgba(255, 255, 255, 0.14)' if is_dark else 'rgba(0, 0, 0, 0.10)'};
    color: {p.text_strong};
}}
QToolButton#PaneCloseBtn:pressed {{
    background: {p.selected};
}}

/* ---------- Barra de formatação minimalista do editor Markdown ---------- */
QFrame#EditorFormatBar {{
    background: {p.editor_bg};
    border: none;
    border-bottom: 1px solid {'rgba(180, 212, 250, 0.14)' if is_blue else ('rgba(255, 255, 255, 0.07)' if is_dark else 'rgba(0, 0, 0, 0.07)')};
}}
QToolButton#FormatBarBtn {{
    background: transparent;
    color: {p.text};
    border: none;
    border-radius: 6px;
    padding: 0;
}}
QToolButton#FormatBarBtn:hover {{
    background: {'rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(0, 0, 0, 0.06)'};
}}
QToolButton#FormatBarBtn:checked, QToolButton#FormatBarBtn:pressed {{
    background: {'rgba(255, 255, 255, 0.15)' if is_dark else 'rgba(0, 0, 0, 0.10)'};
    color: {p.text_strong};
}}
QToolButton#FormatBarDropdown {{
    background: transparent;
    color: {p.text};
    border: none;
    border-radius: 6px;
    padding: 0 8px;
    font-size: 12px;
    font-weight: 500;
}}
QToolButton#FormatBarDropdown::menu-indicator {{
    image: none;
    width: 0px;
}}
QToolButton#FormatBarDropdown:hover {{
    background: {'rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(0, 0, 0, 0.06)'};
    color: {p.text_strong};
}}
QToolButton#FormatBarDropdown:pressed {{
    background: {'rgba(255, 255, 255, 0.15)' if is_dark else 'rgba(0, 0, 0, 0.10)'};
    color: {p.text_strong};
}}

/* ---------- Barra lateral direita (Timer, Tarefas e Calculadora) ---------- */
QFrame#RightSidebar {{
    background: {p.sidebar_bg};
    border: none;
    border-left: 1px solid {p.border};
}}
QFrame#RightToolTabBar {{
    background: {p.hover};
    border: none;
    border-radius: 7px;
}}
QPushButton#RightToolTabBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 2px 4px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#RightToolTabBtn:hover {{
    color: {p.text_strong};
}}
QPushButton#RightToolTabBtn:checked {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
    font-weight: 600;
}}
QFrame#PomodoroMiniBar {{
    background: {p.input_bg};
    border: none;
    border-bottom: 1px solid {p.border};
}}
QLabel#PomodoroMiniMode {{
    color: {p.muted};
    font-size: 11px;
    font-weight: 500;
    background: transparent;
}}
QLabel#PomodoroMiniTime {{
    color: {p.text_strong};
    font-family: {MONO_FONT};
    font-size: 12px;
    font-weight: 600;
    background: transparent;
}}
QToolButton#PomodoroMiniBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 11px;
    padding: 2px;
}}
QToolButton#PomodoroMiniBtn:hover {{
    background: {p.hover};
}}
QLabel#PanelTitle {{
    color: {p.text_strong};
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.2px;
    padding: 0 2px;
}}
QLabel#PanelBadge {{
    color: {p.muted};
    font-family: {MONO_FONT};
    font-size: 11px;
    font-weight: 500;
    padding: 2px 6px;
    background: {p.hover};
    border-radius: 9px;
}}
QToolButton#PomodoroCollapseBtn {{
    padding: 2px;
}}
QFrame#SidebarDivider {{
    background: {p.border};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QFrame#PomodoroCard {{
    background: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QFrame#PomodoroModeBar {{
    background: {p.hover};
    border: none;
    border-radius: 7px;
}}
QPushButton#PomodoroModeBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 4px 6px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#PomodoroModeBtn:hover {{
    color: {p.text};
}}
QPushButton#PomodoroModeBtn:checked {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
    font-weight: 600;
}}
QLabel#PomodoroTime {{
    color: {p.text_strong};
    font-family: {MONO_FONT};
    font-size: 24px;
    font-weight: 700;
    letter-spacing: 0.4px;
    background: transparent;
}}
QLabel#PomodoroStatus {{
    color: {p.muted};
    font-size: 11.5px;
    font-weight: 500;
    background: transparent;
}}
QToolButton#PomodoroAdjustBtn {{
    background: {p.sidebar_bg};
    border: 1px solid {p.border};
    border-radius: 13px;
    padding: 4px;
}}
QToolButton#PomodoroAdjustBtn:hover {{
    background: {p.hover};
    border-color: {p.accent};
}}
QToolButton#PomodoroAdjustBtn:pressed {{
    background: {p.selected};
}}
QToolButton#PomodoroIconBtn {{
    background: {p.sidebar_bg};
    border: 1px solid {p.border};
    border-radius: 15px;
    padding: 5px;
}}
QToolButton#PomodoroIconBtn:hover {{
    background: {p.hover};
    border-color: {p.accent};
}}
QToolButton#PomodoroIconBtn:pressed {{
    background: {p.selected};
}}
QProgressBar#PomodoroProgress {{
    background: {p.hover};
    border: none;
    border-radius: 2px;
    min-height: 4px;
    max-height: 4px;
}}
QProgressBar#PomodoroProgress::chunk {{
    background: {p.accent};
    border-radius: 2px;
}}
QPushButton#PomodoroPrimaryBtn {{
    background: {p.selected};
    color: {p.text_strong};
    border: 1px solid {p.border};
    border-radius: 15px;
    padding: 6px 16px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#PomodoroPrimaryBtn:hover {{
    background: {p.hover};
    border-color: {p.accent};
}}
QPushButton#PomodoroPrimaryBtn:pressed {{
    background: {p.selected};
}}
QLineEdit#TaskInput {{
    background: {p.hover};
    color: {p.text_strong};
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 5px 8px;
    font-size: 12.5px;
    selection-background-color: {p.selected};
    selection-color: {p.text_strong};
}}
QLineEdit#TaskInput:focus {{
    background: {p.input_bg};
    border: 1px solid {p.border};
}}
QListWidget#TaskList {{
    background: transparent;
    border: none;
    color: {p.text};
    font-size: 13px;
    padding: 2px 0;
}}
QListWidget#TaskList::item {{
    padding: 1px 2px;
    margin: 1px 8px;
    border-radius: 5px;
    border: none;
}}
QListWidget#TaskList::item:hover {{
    background: {p.hover};
}}
QListWidget#TaskList::item:selected {{
    background: {p.selected};
    color: {p.text_strong};
}}
QLabel#TaskItemLabel {{
    color: {p.text};
    font-size: 13px;
    background: transparent;
}}
QLabel#TaskItemLabelDone {{
    color: {p.muted};
    font-size: 13px;
    text-decoration: line-through;
    background: transparent;
}}
QLineEdit#TaskInlineEdit {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.accent};
    border-radius: 4px;
    padding: 1px 4px;
    font-size: 13px;
    selection-background-color: {p.selected};
    selection-color: {p.text_strong};
}}
QLabel#TaskDateBadge {{
    color: {p.muted};
    background: {p.hover};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 500;
}}

/* ---------- Mini Calculadora de Estudos (barra direita) ---------- */
QFrame#CalcCard {{
    background: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 12px;
}}
QPushButton#CalcModeToggle {{
    background: {p.hover};
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 1px 7px;
    font-family: {MONO_FONT};
    font-size: 10px;
    font-weight: 600;
}}
QPushButton#CalcModeToggle:hover {{
    color: {p.text_strong};
    border-color: {p.border};
}}
QPushButton#CalcModeToggle:checked {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.accent};
}}
QScrollArea#CalcHistoryScroll, QWidget#CalcHistoryContent {{
    background: transparent;
    border: none;
}}
QPushButton#CalcHistoryItem {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 4px;
    padding: 1px 4px;
    font-family: {MONO_FONT};
    font-size: 10.5px;
    text-align: right;
}}
QPushButton#CalcHistoryItem:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QPushButton#CalcHistoryItem:pressed {{
    background: {p.selected};
}}
QLineEdit#CalcDisplay {{
    background: {p.sidebar_bg};
    color: {p.text_strong};
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 10px;
    font-family: {MONO_FONT};
    font-size: 22px;
    font-weight: 600;
    selection-background-color: {p.selected};
    selection-color: {p.text_strong};
}}
QLineEdit#CalcDisplay:focus {{
    background: {p.input_bg};
    border: 1px solid {p.border};
}}
QToolButton#CalcBackspaceBtn {{
    background: {p.sidebar_bg};
    border: none;
    border-radius: 8px;
    padding: 4px;
}}
QToolButton#CalcBackspaceBtn:hover {{
    background: {p.hover};
}}
QToolButton#CalcBackspaceBtn:pressed {{
    background: {p.selected};
}}
QLabel#CalcErrorLabel {{
    color: {p.muted};
    font-size: 10.5px;
    font-style: italic;
    background: transparent;
    padding: 0 2px;
}}
QPushButton#CalcBaseBtn {{
    background: {p.sidebar_bg};
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 1px 6px;
    font-family: {MONO_FONT};
    font-size: 10px;
    font-weight: 500;
    text-align: left;
}}
QPushButton#CalcBaseBtn[calcBasePx="9"] {{
    font-size: 9px;
}}
QPushButton#CalcBaseBtn[calcBasePx="8"] {{
    font-size: 8px;
}}
QPushButton#CalcBaseBtn[calcBasePx="7"] {{
    font-size: 7px;
}}
QPushButton#CalcBaseBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QPushButton#CalcBaseBtn:pressed {{
    background: {p.selected};
}}
QPushButton#CalcBitBtn, QPushButton#CalcSciBtn {{
    background: {p.hover};
    color: {p.muted};
    border: none;
    border-radius: 6px;
    padding: 2px 2px;
    font-family: {MONO_FONT};
    font-size: 10.5px;
    font-weight: 600;
}}
QPushButton#CalcBitBtn:hover, QPushButton#CalcSciBtn:hover {{
    background: {p.selected};
    color: {p.text_strong};
}}
QPushButton#CalcBitBtn:pressed, QPushButton#CalcSciBtn:pressed {{
    background: {p.selected};
}}
QPushButton#CalcAngleBtn {{
    background: {p.sidebar_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 2px 2px;
    font-family: {MONO_FONT};
    font-size: 9.5px;
    font-weight: 700;
}}
QPushButton#CalcAngleBtn:hover {{
    background: {p.hover};
}}
QPushButton#CalcAngleBtn:pressed {{
    background: {p.selected};
}}
QPushButton#CalcDigitBtn {{
    background: {p.sidebar_bg};
    color: {p.text_strong};
    border: none;
    border-radius: 7px;
    padding: 2px 0;
    font-size: 14px;
    font-weight: 500;
}}
QPushButton#CalcDigitBtn:hover {{
    background: {p.hover};
}}
QPushButton#CalcDigitBtn:pressed {{
    background: {p.selected};
}}
QPushButton#CalcOpBtn {{
    background: {p.hover};
    color: {p.text_strong};
    border: none;
    border-radius: 7px;
    padding: 2px 0;
    font-size: 14px;
    font-weight: 600;
}}
QPushButton#CalcOpBtn:hover {{
    background: {p.selected};
}}
QPushButton#CalcOpBtn:pressed {{
    background: {p.selected};
}}
QPushButton#CalcEqualsBtn {{
    background: {calc_eq_bg};
    color: {calc_eq_fg};
    border: none;
    border-radius: 7px;
    padding: 2px 0;
    font-size: 15px;
    font-weight: 700;
}}
QPushButton#CalcEqualsBtn:hover {{
    background: {calc_eq_hover};
}}
QPushButton#CalcEqualsBtn:pressed {{
    background: {calc_eq_bg};
}}

/* ---------- Aba de Calendário (Editorial Minimalista) ---------- */
QWidget#CalendarView, QWidget#CalendarMainPane {{
    background: {cal_bg};
}}
QSplitter#CalendarSplitter::handle {{
    background: transparent;
}}
QLabel#CalendarMonthTitle {{
    font-family: {SERIF_FONT};
    color: {cal_text};
    font-size: 34px;
    font-weight: 400;
    letter-spacing: -0.45px;
    background: transparent;
}}
QLabel#CalendarMonthSubtitle {{
    color: {cal_muted};
    font-size: 11.5px;
    font-weight: 400;
    letter-spacing: 0.25px;
    background: transparent;
}}
QPushButton#CalendarNavBtn {{
    background: transparent;
    color: {cal_text};
    border: none;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12.5px;
    font-weight: 400;
}}
QPushButton#CalendarNavBtn:hover {{
    background: {cal_hover_soft};
    color: {cal_accent};
}}
QPushButton#CalendarNavBtn:pressed {{
    background: {cal_pressed_soft};
}}
QToolButton#CalendarIconBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 4px;
}}
QToolButton#CalendarIconBtn:hover {{
    background: {cal_hover_soft};
}}
QToolButton#CalendarIconBtn:pressed {{
    background: {cal_pressed_soft};
}}
QFrame#CalendarGridCard {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QFrame#CalendarWeekdayBar {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {cal_hairline};
    border-radius: 0px;
}}
QLabel#CalendarWeekday {{
    color: {cal_muted_soft};
    font-size: 11px;
    font-weight: 400;
    letter-spacing: 0.5px;
    background: transparent;
}}
QFrame#CalendarDayPanel {{
    background: {cal_bg};
    border: none;
    border-left: 1px solid {cal_hairline};
    border-radius: 0px;
}}
QLabel#CalendarDayTitle {{
    font-family: {SERIF_FONT};
    color: {cal_text};
    font-size: 19px;
    font-weight: 400;
    background: transparent;
}}
QLabel#CalendarDaySubtitle {{
    color: {cal_muted};
    font-size: 11.5px;
    font-weight: 400;
    background: transparent;
}}
QPushButton#CalendarOpenNoteBtn {{
    background: transparent;
    color: {cal_text};
    border: none;
    border-radius: 5px;
    padding: 4px 6px 4px 0px;
    text-align: left;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#CalendarOpenNoteBtn:hover {{
    color: {cal_accent};
    background: {cal_hover_soft};
}}
QPushButton#CalendarOpenNoteBtn:pressed {{
    background: {cal_pressed_soft};
}}
QFrame#CalendarTaskInputRow {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {cal_hairline};
}}
QLineEdit#CalendarTaskInput {{
    background: transparent;
    color: {cal_text};
    border: none;
    padding: 6px 2px 6px 0px;
    font-size: 12px;
}}
QToolButton#CalendarTaskAddBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 3px;
}}
QToolButton#CalendarTaskAddBtn:hover {{
    background: {cal_hover_soft};
}}
QLabel#CalendarEmptyDay {{
    color: {cal_muted_soft};
    font-size: 11.5px;
    font-style: italic;
    padding: 6px 0px 4px 0px;
    background: transparent;
}}
QFrame#CalendarHairline {{
    background: {cal_hairline};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QFrame#CalendarReviewsSection {{
    background: transparent;
    border: none;
}}
QLabel#CalendarReviewsTitle {{
    color: {cal_muted_soft};
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.9px;
    background: transparent;
}}
QLabel#CalendarReviewsCount {{
    color: {cal_muted_soft};
    font-size: 10.5px;
    font-weight: 500;
    background: transparent;
}}
QLabel#CalendarReviewsEmpty {{
    color: {cal_muted_soft};
    font-size: 11.5px;
    font-style: italic;
    padding: 4px 0px;
    background: transparent;
}}
QListWidget#CalendarReviewsList {{
    background: transparent;
    border: none;
    outline: none;
}}
QListWidget#CalendarReviewsList::item {{
    background: transparent;
    border-radius: 0px;
    padding: 0px;
}}
QListWidget#CalendarReviewsList::item:hover {{
    background: transparent;
}}
QLabel#CalendarReviewDeckLabel {{
    color: {cal_text};
    font-size: 12.5px;
    font-weight: 600;
    background: transparent;
}}
QLabel#CalendarReviewDeckSub {{
    color: {cal_muted};
    font-size: 11px;
    font-weight: 400;
    background: transparent;
}}
QPushButton#CalendarReviewBtn {{
    background: {cal_review_bg};
    color: {cal_review_fg};
    border: none;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#CalendarReviewBtn:hover {{
    background: {cal_review_hover};
    color: {cal_review_fg};
}}
QPushButton#CalendarReviewBtn:pressed {{
    background: {cal_accent};
}}
QFrame#CalendarSummaryBar {{
    background: transparent;
    border: none;
    border-top: 1px solid {cal_hairline};
    border-radius: 0px;
}}
QLabel#CalendarSummaryMetric {{
    color: {cal_muted_soft};
    font-size: 10.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#CalendarSummaryMeta {{
    color: {cal_muted_soft};
    font-size: 10.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#CalendarSummaryTargets {{
    color: {cal_muted_soft};
    font-size: 10.5px;
    background: transparent;
}}
QLabel#CalendarLegendText {{
    color: {cal_muted_soft};
    font-size: 10.5px;
    font-weight: 400;
    background: transparent;
}}

/* ---------- Aba de Flashcards (SM-2) ---------- */
QWidget#FlashcardsView, QWidget#FlashcardsDecksPage, QWidget#FlashcardsStudyPage, QWidget#FlashcardsDecksContainer {{
    background: {p.editor_bg};
}}
QLabel#FlashcardsTitle {{
    color: {p.text_strong};
    font-size: 19px;
    font-weight: 700;
    letter-spacing: -0.2px;
    background: transparent;
}}
QLabel#FlashcardsEditorialTitle {{
    font-family: {SERIF_FONT};
    color: {p.text_strong};
    font-size: 34px;
    font-weight: 400;
    letter-spacing: -0.45px;
    background: transparent;
}}
QLabel#FlashcardsSubtitle {{
    color: {p.muted};
    font-size: 12px;
    font-weight: 400;
    background: transparent;
}}
QLabel#FlashcardsEditorialFooter {{
    color: {cal_muted_soft};
    font-size: 11px;
    font-weight: 400;
    background: transparent;
}}
QPushButton#FlashcardsPrimaryBtn {{
    background-color: {'#365785' if is_blue else fc_primary_bg};
    color: {'#F7FAFF' if is_blue else fc_primary_fg};
    border: 1px solid {'#527BB3' if is_blue else fc_primary_bg};
    border-radius: 7px;
    padding: 5px 14px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#FlashcardsPrimaryBtn:hover {{
    background-color: {'#41679B' if is_blue else fc_primary_hover};
    border-color: {'#6B97D1' if is_blue else fc_primary_hover};
}}
QPushButton#FlashcardsPrimaryBtn:disabled {{
    background-color: {'#213552' if is_blue else ('#262a33' if is_dark else '#eae8e1')};
    color: {'#738EAE' if is_blue else ('#9aa3b2' if is_dark else '#6e6d69')};
    border-color: {'#314D74' if is_blue else ('#2e3340' if is_dark else '#d9d6cc')};
}}
QPushButton#FlashcardsPrimaryPillBtn {{
    background-color: {fc_primary_bg};
    color: {fc_primary_fg};
    border: none;
    border-radius: 20px;
    padding: 0px 22px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#FlashcardsPrimaryPillBtn:hover {{
    background-color: {fc_primary_hover};
    color: {fc_primary_fg};
}}
QPushButton#FlashcardsPrimaryPillBtn:disabled {{
    background-color: {'#213552' if is_blue else ('#262a33' if is_dark else '#eae8e1')};
    color: {p.muted};
}}
QPushButton#FlashcardsModalSaveBtn {{
    background-color: {fc_primary_bg};
    color: {fc_primary_fg};
    border: none;
    border-radius: 18px;
    padding: 0px 22px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#FlashcardsModalSaveBtn:hover {{
    background-color: {fc_primary_hover};
    color: {fc_primary_fg};
}}
QPushButton#FlashcardsModalSaveBtn:disabled {{
    background-color: {'#213552' if is_blue else ('#262a33' if is_dark else '#eae8e1')};
    color: {p.muted};
}}
QLabel#FlashcardsPillText {{
    color: {fc_primary_fg};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QLabel#FlashcardsKeycap {{
    background: {fc_keycap_bg};
    color: {fc_keycap_fg};
    border: none;
    border-radius: 4px;
    padding: 2px 7px;
    font-family: {UI_FONT};
    font-size: 11px;
    font-weight: 500;
}}
QPushButton#FlashcardsStudyBackBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 6px;
    padding: 4px 8px 4px 2px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#FlashcardsStudyBackBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QLabel#FlashcardsStudyDeckTitle {{
    font-family: {SERIF_FONT};
    color: {p.text_strong};
    font-size: 24px;
    font-weight: 400;
    letter-spacing: -0.3px;
    background: transparent;
}}
QLabel#FlashcardsStudyRemaining {{
    color: {p.muted};
    font-size: 12px;
    font-weight: 500;
    background: transparent;
}}
QToolButton#FlashcardsStudyMoreBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 6px;
    font-size: 15px;
    font-weight: 600;
    padding: 0px;
}}
QToolButton#FlashcardsStudyMoreBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QToolButton#FlashcardsStudyMoreBtn::menu-indicator {{
    image: none;
    width: 0px;
}}
QPushButton#FlashcardsCardGhostBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 6px;
    padding: 0px 8px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#FlashcardsCardGhostBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QPushButton#FlashcardsSecondaryBtn {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 5px 12px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton#FlashcardsSecondaryBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
    border-color: {p.accent};
}}
QPushButton#FlashcardsHeaderSecondaryBtn {{
    background: transparent;
    color: {p.text};
    border: 1px solid {'rgba(190, 216, 248, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.13)' if is_dark else 'rgba(28, 28, 26, 0.14)')};
    border-radius: 8px;
    padding: 0px 12px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#FlashcardsHeaderSecondaryBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
    border-color: {'rgba(190, 216, 248, 0.36)' if is_blue else ('rgba(255, 255, 255, 0.24)' if is_dark else 'rgba(28, 28, 26, 0.26)')};
}}
QPushButton#FlashcardsHeaderSecondaryBtn:disabled {{
    color: {p.muted};
    border-color: {cal_hairline};
}}
QToolButton#FlashcardsMoreBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid {'rgba(190, 216, 248, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.13)' if is_dark else 'rgba(28, 28, 26, 0.14)')};
    border-radius: 8px;
    font-size: 14px;
    font-weight: 600;
    padding: 0px;
}}
QToolButton#FlashcardsMoreBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
    border-color: {'rgba(190, 216, 248, 0.36)' if is_blue else ('rgba(255, 255, 255, 0.24)' if is_dark else 'rgba(28, 28, 26, 0.26)')};
}}
QToolButton#FlashcardsMoreBtn::menu-indicator,
QToolButton#FlashcardsRowMoreBtn::menu-indicator {{
    image: none;
    width: 0px;
}}
QToolButton#FlashcardsRowMoreBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 6px;
    font-size: 14px;
    font-weight: 600;
    padding: 0px;
}}
QToolButton#FlashcardsRowMoreBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QMenu#FlashcardsOverflowMenu {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {'rgba(190, 216, 248, 0.24)' if is_blue else ('rgba(255, 255, 255, 0.14)' if is_dark else 'rgba(28, 28, 26, 0.14)')};
    border-radius: 8px;
    padding: 4px;
}}
QMenu#FlashcardsOverflowMenu::item {{
    padding: 6px 24px 6px 10px;
    border-radius: 5px;
    font-size: 12.5px;
}}
QMenu#FlashcardsOverflowMenu::item:selected {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QMenu#FlashcardsOverflowMenu::item:disabled {{
    color: {p.muted};
}}
QMenu#FlashcardsOverflowMenu::separator {{
    height: 1px;
    background: {cal_hairline};
    margin: 4px 8px;
}}
QPushButton#FlashcardsStudyDueBtn {{
    background-color: {cal_review_bg};
    color: {cal_review_fg};
    border: none;
    border-radius: 16px;
    padding: 0px 15px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#FlashcardsStudyDueBtn:hover {{
    background-color: {'#9CC9F0' if is_blue else ('#9DBEDC' if is_dark else '#455D76')};
    color: {cal_review_fg};
}}
QPushButton#FlashcardsStudyDueBtn:disabled {{
    background-color: {'rgba(190, 216, 248, 0.12)' if is_blue else ('rgba(255, 255, 255, 0.08)' if is_dark else 'rgba(28, 28, 26, 0.07)')};
    color: {p.muted};
    border: none;
}}
QFrame#FlashcardsDeckCard {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QTableWidget#FlashcardsDeckTable {{
    background: transparent;
    color: {p.text};
    border: none;
    border-radius: 0px;
    outline: none;
    gridline-color: transparent;
    font-size: 13px;
    selection-background-color: {'rgba(116, 176, 234, 0.12)' if is_blue else ('rgba(255, 255, 255, 0.05)' if is_dark else 'rgba(38, 62, 86, 0.05)')};
    selection-color: {p.text_strong};
}}
QTableWidget#FlashcardsDeckTable::item {{
    padding: 6px 8px;
    border: none;
    border-radius: 0px;
}}
QHeaderView::section {{
    background: {p.sidebar_bg};
    color: {p.muted};
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 7px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}
QTableWidget#FlashcardsDeckTable QHeaderView {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QTableWidget#FlashcardsDeckTable QHeaderView::section {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-bottom: 1px solid {cal_hairline};
    border-radius: 0px;
    padding: 6px 0px;
    font-size: 11px;
    font-weight: 500;
}}
QFrame#FlashcardsStudyCard {{
    background: {fc_paper_bg};
    border: 1px solid {fc_paper_border};
    border-radius: 15px;
}}
QScrollArea#FlashcardsCardScroll, QScrollArea#FlashcardsBackScroll, QWidget#FlashcardsBackSection, QWidget#FlashcardsCardInner, QWidget#FlashcardsActionsCell {{
    background: transparent;
    border: none;
}}
QFrame#FlashcardsScratchpadBox, QFrame#FlashcardsScratchBar {{
    background: transparent;
    border: none;
}}
QFrame#FlashcardsScratchDivider {{
    background: {fc_hairline};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QFrame#FlashcardsModalHairline {{
    background: {fc_hairline};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QFrame#FlashcardsSplitDivider {{
    background: {fc_hairline};
    border: none;
    min-width: 1px;
    max-width: 1px;
}}
QPushButton#FlashcardsScratchToggleBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 0 9px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#FlashcardsScratchToggleBtn:hover {{
    background: {scratch_btn_hover};
    color: {p.text_strong};
}}
QPushButton#FlashcardsScratchToggleBtn:checked {{
    background: {fc_toggle_bg};
    color: {p.text_strong};
    border: 1px solid {fc_hairline};
    font-weight: 500;
}}
QToolButton#FlashcardsScratchBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 3px;
}}
QToolButton#FlashcardsScratchBtn:hover {{
    background: {scratch_btn_hover};
    color: {p.text_strong};
}}
QToolButton#FlashcardsScratchBtn:checked {{
    background: {scratch_btn_checked};
    color: {p.text_strong};
}}
QToolButton#FlashcardsScratchBtn:disabled {{
    background: transparent;
    color: {p.border};
}}
QPushButton#FlashcardsScratchZoomBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 0 5px;
    min-width: 38px;
    font-family: {MONO_FONT};
    font-size: 11px;
    font-weight: 500;
}}
QPushButton#FlashcardsScratchZoomBtn:hover {{
    background: {scratch_btn_hover};
    color: {p.text_strong};
}}
QPushButton#FlashcardsScratchZoomBtn:pressed {{
    background: {scratch_btn_checked};
    color: {p.text_strong};
}}
QFrame#FlashcardsScratchMinimap {{
    background: {scratch_minimap_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QToolButton#FlashcardsScratchMinimapToggle {{
    background: {scratch_minimap_bg};
    color: {p.muted};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 3px;
}}
QToolButton#FlashcardsScratchMinimapToggle:hover {{
    background: {scratch_btn_hover};
    color: {p.text_strong};
}}
QToolButton#FlashcardsScratchMinimapToggle:checked {{
    background: {scratch_btn_checked};
    color: {p.text_strong};
    border: 1px solid {p.border};
}}
QToolButton#FlashcardsScratchMinimapZoomBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 1px;
}}
QToolButton#FlashcardsScratchMinimapZoomBtn:hover {{
    background: {scratch_btn_hover};
    color: {p.text_strong};
}}
QLabel#FlashcardsCardFaceLabel {{
    color: {cal_muted_soft};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.9px;
    background: transparent;
}}
QLabel#FlashcardsCardPrompt {{
    font-family: {SERIF_FONT};
    color: {p.text_strong};
    font-size: 22px;
    font-weight: 400;
    background: transparent;
}}
QLabel#FlashcardsCardAnswer {{
    color: {p.text};
    font-size: 15px;
    background: transparent;
}}
QLabel#FlashcardsTagBadge {{
    color: {p.muted};
    background: {p.hover};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 2px 8px;
    font-family: {MONO_FONT};
    font-size: 11px;
}}
QLabel#FlashcardsDeckBadge {{
    color: {fc_chip_fg};
    background: {fc_chip_bg};
    border: none;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 500;
}}
QLabel#FlashcardsCramBadge {{
    color: {'#E0B96A' if is_blue else ('#D4B06A' if is_dark else '#856838')};
    background: {'rgba(224, 185, 106, 0.14)' if is_blue else ('rgba(212, 176, 106, 0.14)' if is_dark else '#F2EAD9')};
    border: 1px solid {'rgba(224, 185, 106, 0.28)' if is_blue else ('rgba(212, 176, 106, 0.26)' if is_dark else '#E6D9BE')};
    border-radius: 11px;
    padding: 3px 11px;
    font-size: 11.5px;
    font-weight: 500;
}}
QLabel#FlashcardsCountNew {{
    color: {'#7CC2FA' if is_blue else ('#60a5fa' if is_dark else '#1d4ed8')};
    font-family: {MONO_FONT};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QLabel#FlashcardsCountLearn {{
    color: {'#E0B96A' if is_blue else ('#fbbf24' if is_dark else '#b45309')};
    font-family: {MONO_FONT};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QLabel#FlashcardsCountReview {{
    color: {'#76C7A3' if is_blue else ('#4ade80' if is_dark else '#15803d')};
    font-family: {MONO_FONT};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QPushButton#FlashcardsRateAgain,
QPushButton#FlashcardsRateHard,
QPushButton#FlashcardsRateGood,
QPushButton#FlashcardsRateEasy {{
    background: {fc_paper_bg};
    color: {p.text_strong};
    border: 1px solid {fc_paper_border};
    border-radius: 10px;
    padding: 7px 16px;
    font-size: 12.5px;
    font-weight: 500;
    min-width: 108px;
}}
QPushButton#FlashcardsRateAgain:hover {{
    background: {'rgba(224, 138, 123, 0.14)' if is_blue else ('rgba(216, 122, 108, 0.14)' if is_dark else '#FAF1EF')};
    border-color: {'#E08A7B' if is_blue else ('#D87A6C' if is_dark else '#C97B6E')};
    color: {'#F0A89B' if is_blue else ('#E69688' if is_dark else '#9E463A')};
}}
QPushButton#FlashcardsRateHard:hover {{
    background: {'rgba(224, 185, 106, 0.14)' if is_blue else ('rgba(212, 176, 106, 0.14)' if is_dark else '#F9F3E7')};
    border-color: {'#E0B96A' if is_blue else ('#D4B06A' if is_dark else '#C9A463')};
    color: {'#ECD08E' if is_blue else ('#E3C382' if is_dark else '#8A6528')};
}}
QPushButton#FlashcardsRateGood:hover {{
    background: {'rgba(118, 199, 163, 0.14)' if is_blue else ('rgba(110, 172, 146, 0.14)' if is_dark else '#EFF6F2')};
    border-color: {'#76C7A3' if is_blue else ('#6EAC92' if is_dark else '#6B9C86')};
    color: {'#94D8B9' if is_blue else ('#8AC3AA' if is_dark else '#346952')};
}}
QPushButton#FlashcardsRateEasy:hover {{
    background: {'rgba(137, 187, 232, 0.14)' if is_blue else ('rgba(127, 165, 204, 0.14)' if is_dark else '#EEF3F8')};
    border-color: {'#89BBE8' if is_blue else ('#7FA5CC' if is_dark else '#6D8AA6')};
    color: {'#A8D4FA' if is_blue else ('#9BBCE0' if is_dark else '#2C4B68')};
}}
QPlainTextEdit#FlashcardsEditorField {{
    background: {fc_paper_bg};
    color: {p.text_strong};
    border: 1px solid {fc_paper_border};
    border-radius: 7px;
    padding: 6px 8px;
    font-size: 13px;
}}
QPlainTextEdit#FlashcardsEditorField:focus {{
    border-color: {fc_focus_ring};
}}
QPlainTextEdit#FlashcardsOpenFrontEdit {{
    background: {fc_paper_bg};
    color: {p.text_strong};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 6px 12px 4px;
    font-family: {SERIF_FONT};
    font-size: 18px;
    font-weight: 400;
}}
QPlainTextEdit#FlashcardsOpenFrontEdit:focus {{
    background: {fc_paper_bg};
    border: 1px solid {'rgba(137, 187, 232, 0.24)' if is_blue else ('rgba(127, 165, 204, 0.22)' if is_dark else 'rgba(44, 62, 82, 0.16)')};
}}
QPlainTextEdit#FlashcardsOpenBackEdit {{
    background: {fc_paper_bg};
    color: {p.text};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 6px 16px 4px;
    font-family: {UI_FONT};
    font-size: 14.5px;
    font-weight: 400;
}}
QPlainTextEdit#FlashcardsOpenBackEdit:focus {{
    background: {fc_paper_bg};
    border: 1px solid {'rgba(137, 187, 232, 0.24)' if is_blue else ('rgba(127, 165, 204, 0.22)' if is_dark else 'rgba(44, 62, 82, 0.16)')};
}}
QComboBox#FlashcardsDeckChipCombo {{
    background: {fc_chip_bg};
    color: {fc_chip_fg};
    border: 1px solid transparent;
    border-radius: 13px;
    padding: 2px 6px 2px 12px;
    font-size: 12px;
    font-weight: 500;
    min-height: 22px;
}}
QComboBox#FlashcardsDeckChipCombo:hover {{
    background: {fc_chip_hover};
    color: {p.text_strong};
}}
QComboBox#FlashcardsDeckChipCombo:focus {{
    border: 1px solid {fc_focus_ring};
}}
QComboBox#FlashcardsDeckChipCombo::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 22px;
    border: none;
    background: transparent;
}}
QComboBox#FlashcardsDeckChipCombo::down-arrow {{
    image: none;
    width: 0px;
    height: 0px;
}}
QComboBox#FlashcardsDeckChipCombo QAbstractItemView {{
    background: {fc_paper_bg};
    color: {p.text};
    border: 1px solid {fc_paper_border};
    border-radius: 8px;
    selection-background-color: {cal_hover_soft};
    selection-color: {p.text_strong};
    padding: 4px;
    outline: none;
}}
QLineEdit#FlashcardsTagsInlineEdit {{
    background: transparent;
    color: {p.text};
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 2px 6px;
    font-size: 12.5px;
}}
QLineEdit#FlashcardsTagsInlineEdit:focus {{
    background: transparent;
    border: 1px solid {fc_focus_ring};
}}
QLabel#FlashcardsTagsInlineLabel {{
    color: {p.muted};
    font-size: 12.5px;
    font-weight: 500;
    background: transparent;
}}
QPushButton#FlashcardsGhostCancelBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton#FlashcardsGhostCancelBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QTableWidget QPushButton#FlashcardsStudyRowBtn {{
    background-color: {cal_review_bg};
    color: {cal_review_fg};
    border: none;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11.5px;
    font-weight: 600;
}}
QTableWidget QPushButton#FlashcardsStudyRowBtn:hover {{
    background-color: {'#9CC9F0' if is_blue else ('#9DBEDC' if is_dark else '#455D76')};
    color: {cal_review_fg};
}}
QTableWidget QPushButton#FlashcardsStudyRowBtn[due="false"] {{
    background-color: transparent;
    color: {p.muted};
    border: 1px solid {'rgba(190, 216, 248, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.14)' if is_dark else 'rgba(28, 28, 26, 0.15)')};
    border-radius: 13px;
    padding: 0px 11px;
    font-weight: 500;
}}
QTableWidget QPushButton#FlashcardsStudyRowBtn[due="false"]:hover {{
    background-color: {cal_hover_soft};
    color: {p.text_strong};
    border-color: {'rgba(190, 216, 248, 0.36)' if is_blue else ('rgba(255, 255, 255, 0.24)' if is_dark else 'rgba(28, 28, 26, 0.26)')};
}}
QTableWidget QPushButton#FlashcardsStudyRowBtn:disabled {{
    background-color: transparent;
    color: {p.muted};
    border: 1px solid {cal_hairline};
}}
QFrame#FlashcardsModalPanel {{
    background: {fc_paper_bg};
    border: 1px solid {fc_paper_border};
    border-radius: 14px;
}}
QFrame#FlashcardsImportPreviewBox {{
    background: {'#1D314D' if is_blue else (p.sidebar_bg if is_dark else p.sidebar_bg)};
    border: 1px solid {p.border};
    border-radius: 7px;
}}
QLabel#FlashcardsImportPreviewRow {{
    color: {p.text};
    font-family: {MONO_FONT};
    font-size: 11.5px;
    background: transparent;
}}
QLabel#FlashcardsModalTitle {{
    color: {p.text_strong};
    font-size: 15px;
    font-weight: 600;
    background: transparent;
}}
QLabel#FlashcardsModalEditorialTitle {{
    font-family: {SERIF_FONT};
    color: {p.text_strong};
    font-size: 24px;
    font-weight: 400;
    letter-spacing: -0.3px;
    background: transparent;
}}
QLabel#FlashcardsModalError {{
    color: {p.danger};
    font-size: 11.5px;
    font-weight: 500;
    background: transparent;
}}
QPushButton#FlashcardsSwapBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 2px 10px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#FlashcardsSwapBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
    border-color: {p.accent};
}}
QToolButton#FlashcardsSplitSwapBtn {{
    background: {fc_paper_bg};
    color: {p.muted};
    border: 1px solid {fc_hairline};
    border-radius: 12px;
    font-size: 12px;
    font-weight: 500;
    padding: 0px;
}}
QToolButton#FlashcardsSplitSwapBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
    border-color: {fc_focus_ring};
}}
QToolButton#FlashcardsQuickDeckBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid {fc_hairline};
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 11.5px;
    font-weight: 500;
}}
QToolButton#FlashcardsQuickDeckBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
    border-color: {fc_focus_ring};
}}
QCheckBox#FlashcardsSourceCheck {{
    color: {p.muted};
    font-size: 12px;
    spacing: 6px;
    background: transparent;
}}
QCheckBox#FlashcardsSourceCheck:hover {{
    color: {p.text_strong};
}}
QPushButton#FlashcardsSourceLinkBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11.5px;
    font-weight: 500;
    text-align: left;
}}
QPushButton#FlashcardsSourceLinkBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
    border-color: {p.border};
}}
QPushButton#FlashcardsDangerBtn {{
    background-color: {'#3B2938' if is_blue else ('#2f2423' if is_dark else '#fbf3f1')};
    color: {'#F0A89B' if is_blue else ('#e08b7e' if is_dark else '#9c4a3e')};
    border: 1px solid {'#5C3B4B' if is_blue else ('#4a3532' if is_dark else '#e2c8c3')};
    border-radius: 7px;
    padding: 5px 14px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#FlashcardsDangerBtn:hover {{
    background-color: {'#4A3346' if is_blue else ('#3d2b29' if is_dark else '#f4e3df')};
    color: {'#F7C2B8' if is_blue else ('#efb0a6' if is_dark else '#84372c')};
    border-color: {'#754A5F' if is_blue else ('#6b4742' if is_dark else '#cfa7a0')};
}}
QPushButton#FlashcardsDangerBtn:pressed {{
    background-color: {'#563C52' if is_blue else ('#4a3330' if is_dark else '#ecd4ce')};
    border-color: {'#895770' if is_blue else ('#7d524c' if is_dark else '#be8c84')};
}}
QPushButton#FlashcardsImageBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 2px 6px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#FlashcardsImageBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QToolButton#FlashcardsFormatBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 2px 5px;
    font-family: {MONO_FONT};
    font-size: 11.5px;
    font-weight: 500;
}}
QToolButton#FlashcardsFormatBtn:hover {{
    background: {cal_hover_soft};
    color: {p.text_strong};
}}
QToolButton#FlashcardsFormatBtn:pressed {{
    background: {p.selected};
}}
QFrame#FlashcardsModeToggle {{
    background: {fc_toggle_bg};
    border: none;
    border-radius: 13px;
}}
QPushButton#FlashcardsModeToggleBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 10px;
    padding: 4px 14px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#FlashcardsModeToggleBtn:hover {{
    color: {p.text_strong};
}}
QPushButton#FlashcardsModeToggleBtn:checked {{
    background: {fc_paper_bg};
    color: {p.text_strong};
    border: 1px solid {fc_hairline};
    font-weight: 600;
}}
QFrame#FlashcardsImagePreviewBar {{
    background: {fc_toggle_bg};
    border: 1px solid {fc_hairline};
    border-radius: 7px;
}}
QLabel#FlashcardsImageThumb {{
    background: {fc_paper_bg};
    border: 1px solid {fc_hairline};
    border-radius: 5px;
    padding: 2px;
}}
QLabel#FlashcardsStudyImage {{
    background: {p.sidebar_bg};
    border: 1px solid {p.border};
    border-radius: 8px;
    padding: 6px;
    color: {p.muted};
    font-size: 12px;
}}
QFrame#FlashcardsToast {{
    background: {'#262a33' if is_dark else '#1f2328'};
    border: 1px solid {'#2e3340' if is_dark else '#32383f'};
    border-radius: 9px;
}}
QLabel#FlashcardsToastLabel {{
    color: {'#e6e9ef' if is_dark else '#f7f6f2'};
    font-size: 12.5px;
    font-weight: 500;
    background: transparent;
}}
QFrame#FlashcardsStatsCard {{
    background: {p.sidebar_bg};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QLabel#FlashcardsStatsSectionTitle {{
    color: {p.text_strong};
    font-family: {UI_FONT};
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}}
QLabel#FlashcardsStatsBadge {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 3px 10px;
    font-family: {UI_FONT};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#FlashcardsStatsLegend {{
    color: {p.text};
    font-family: {UI_FONT};
    font-size: 13.5px;
    background: transparent;
}}
QLabel#FlashcardsStatsEmpty {{
    color: {p.muted};
    font-family: {UI_FONT};
    font-size: 13px;
    padding: 10px 6px;
    background: transparent;
}}
QTableWidget#FlashcardsStatsTable {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 8px;
    gridline-color: {p.border};
    font-family: {UI_FONT};
    font-size: 13.5px;
    selection-background-color: {p.hover};
    selection-color: {p.text_strong};
}}
QTableWidget#FlashcardsStatsTable::item {{
    padding: 8px 10px;
    border-bottom: 1px solid {p.border};
}}
QTableWidget#FlashcardsStatsTable QHeaderView::section {{
    background: {p.sidebar_bg};
    color: {p.muted};
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 8px 10px;
    font-family: {UI_FONT};
    font-size: 12px;
    font-weight: 600;
}}

/* ---------- Caderno de desenho (.taedraw) ---------- */
QWidget#DrawingView {{
    background: {p.editor_bg};
}}
QGraphicsView#DrawCanvas {{
    border: none;
    background: {'#1C1F24' if is_blue else ('#13151A' if is_dark else '#EAE6DE')};
}}
QFrame#DrawToolbar {{
    background: {chrome_bg};
    border: none;
    border-radius: 0px;
}}
QFrame#DrawToolbarDivider {{
    background: {chrome_divider};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QFrame#SelectionActionBar {{
    background: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 13px;
}}
QFrame#DrawToolbarGroup {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QFrame#DrawToolbarSep {{
    background: {p.border if is_blue else ('#2E3340' if is_dark else '#E2DFD7')};
    border: none;
}}
QFrame#PenPresetDock {{
    background: {'#1E222B' if is_dark else '#FAF9F6'};
    border: 1px solid {'#2E3340' if is_dark else '#DCD9D0'};
    border-radius: 22px;
}}
QFrame#PenPresetDock[collapsed="true"] {{
    background: {'#262A33' if is_dark else '#FAF9F6'};
    border: 1px solid {'#2E3340' if is_dark else '#DCD9D0'};
    border-left: none;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: 10px;
    border-bottom-right-radius: 10px;
}}
QFrame#DrawingContextDock, QFrame#ContextDockPopover {{
    background: {'#223755' if is_blue else ('#20242D' if is_dark else '#FAF9F6')};
    border: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
    border-radius: 14px;
}}
QFrame#ContextDockPopover {{
    border-radius: 11px;
}}
QWidget#ContextDockModeBody {{
    background: transparent;
}}
QFrame#ContextDockDivider {{
    background: {'rgba(190, 216, 248, 0.16)' if is_blue else ('rgba(255, 255, 255, 0.09)' if is_dark else 'rgba(28, 28, 26, 0.09)')};
    border: none;
}}
QToolButton#ContextDockBtn, QToolButton#ContextDockEraserSizeBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 0px;
}}
QToolButton#ContextDockBtn:hover, QToolButton#ContextDockEraserSizeBtn:hover {{
    background: {p.hover};
}}
QToolButton#ContextDockBtn:checked {{
    background: {'#385A8A' if is_blue else ('#2C313C' if is_dark else '#FFFFFF')};
    border: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.10)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
}}
QToolButton#ContextDockColorBtn {{
    background: transparent;
    border: 1.5px solid transparent;
    border-radius: 14px;
    padding: 0px;
}}
QToolButton#ContextDockColorBtn:hover {{
    background: {p.hover};
}}
QToolButton#ContextDockColorBtn:checked {{
    border: 1.5px solid {p.text_strong};
}}
QPushButton#ContextDockPopoverBtn {{
    background: transparent;
    color: {p.text};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 500;
    text-align: left;
}}
QPushButton#ContextDockPopoverBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QPushButton#ContextDockPopoverBtn:checked {{
    background: {'#385A8A' if is_blue else ('#2C313C' if is_dark else '#FFFFFF')};
    border: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.10)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
    color: {p.text_strong};
    font-weight: 600;
}}
QLabel#ContextDockOptionLabel {{
    background: transparent;
    color: {p.text};
    font-size: 12px;
}}
QToolButton#PenPresetSlotBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 2px 5px 2px 1px;
}}
QToolButton#PenPresetSlotBtn:hover {{
    background: {'rgba(255, 255, 255, 0.08)' if is_dark else '#EAE7DF'};
    padding: 2px 3px 2px 3px;
}}
QToolButton#PenPresetSlotBtn:checked {{
    background: {'rgba(255, 255, 255, 0.14)' if is_dark else accent_tint};
    border: 1px solid {'rgba(255, 255, 255, 0.24)' if is_dark else accent_tint_border};
    padding: 2px 1px 2px 5px;
}}
QToolButton#PenPresetCollapseBtn {{
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 0px;
}}
QToolButton#PenPresetCollapseBtn:hover {{
    background: {'rgba(255, 255, 255, 0.10)' if is_dark else '#EAE7DF'};
}}
QToolButton#DrawColorSwatchBtn {{
    background: transparent;
    border: 1.5px solid transparent;
    border-radius: 12px;
    padding: 2px;
}}
QToolButton#DrawColorSwatchBtn:hover {{
    background: {p.hover};
}}
QToolButton#DrawColorSwatchBtn:checked {{
    background: {chrome_bg};
    border: 1.5px solid {p.text_strong};
    padding: 2px;
}}
QToolButton#DrawSizeBtn {{
    background: transparent;
    border: 1.5px solid transparent;
    border-radius: 13px;
    padding: 1px;
}}
QToolButton#DrawSizeBtn:hover {{
    background: {p.hover};
}}
QToolButton#DrawSizeBtn:checked {{
    background: {'#385A8A' if is_blue else ('#2C313C' if is_dark else '#FFFFFF')};
    border: 1px solid {'rgba(190, 216, 248, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.14)' if is_dark else 'rgba(28, 28, 26, 0.14)')};
}}
QToolButton#DrawToolBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 4px;
}}
QToolButton#DrawToolBtn:hover {{
    background: {p.hover};
}}
QToolButton#DrawToolBtn:checked {{
    background: {'#385A8A' if is_blue else ('#2C313C' if is_dark else '#FFFFFF')};
    border: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.10)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
}}
QToolButton#DrawToolBtn:disabled {{
    background: transparent;
}}
QToolButton#DrawZoomBtn {{
    background: transparent;
    color: {p.text};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 4px 8px;
    font-size: 11.5px;
    font-weight: 600;
}}
QToolButton#DrawZoomBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton#DrawZoomBtn:pressed {{
    background: {p.selected};
}}
QToolButton#DrawPageNavBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0px;
}}
QToolButton#DrawPageNavBtn:hover {{
    background: {p.hover};
}}
QToolButton#DrawPageNavBtn:pressed {{
    background: {p.selected};
}}
QToolButton#DrawPageNavBtn:disabled {{
    background: transparent;
    border-color: transparent;
}}
QLabel#DrawPageLabel, QToolButton#DrawPageLabel {{
    color: {p.text};
    font-size: 11.5px;
    font-weight: 500;
    padding: 2px 4px;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
}}
QToolButton#DrawPageLabel:hover {{
    background: {p.hover};
    color: {p.text_strong};
    border-color: {p.border};
}}
QLineEdit#DrawPageJumpInput {{
    background: {p.sidebar_bg};
    color: {p.text_strong};
    border: 1px solid {p.accent};
    border-radius: 5px;
    padding: 1px 4px;
    font-family: {MONO_FONT};
    font-size: 11px;
    font-weight: 600;
}}
QFrame#PdfNavDrawer {{
    background: {p.sidebar_bg};
    border-right: 1px solid {p.border};
}}
QPushButton#PdfNavTabBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 6px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#PdfNavTabBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QPushButton#PdfNavTabBtn:checked {{
    background: {p.input_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
}}
QListWidget#PdfThumbsList, QListWidget#PdfTocList {{
    background: transparent;
    border: none;
    outline: none;
    color: {p.text};
    font-size: 11.5px;
}}
QListWidget#PdfThumbsList::item {{
    padding: 4px;
    border-radius: 7px;
    color: {p.muted};
}}
QListWidget#PdfThumbsList::item:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QListWidget#PdfThumbsList::item:selected {{
    background: {p.selected};
    color: {p.text_strong};
}}
QListWidget#PdfTocList::item {{
    padding: 5px 6px;
    border-radius: 6px;
    color: {p.text};
}}
QListWidget#PdfTocList::item:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QListWidget#PdfTocList::item:selected {{
    background: {p.selected};
    color: {p.text_strong};
}}
QFrame#PdfSearchBar {{
    background: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 9px;
}}
QLineEdit#PdfSearchInput {{
    background: {p.sidebar_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 3px 7px;
    font-size: 12px;
}}
QLineEdit#PdfSearchInput:focus {{
    background: {p.input_bg};
    border-color: {p.accent};
}}
QLabel#PdfSearchCount {{
    color: {p.muted};
    font-family: {MONO_FONT};
    font-size: 11px;
    background: transparent;
}}
QToolButton#PdfSearchNavBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 2px;
}}
QToolButton#PdfSearchNavBtn:hover {{
    background: {p.hover};
}}
QToolButton#PdfSearchNavBtn:pressed {{
    background: {p.selected};
}}
QToolButton#MinimapToggleBtn {{
    background: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 8px;
    padding: 4px;
}}
QToolButton#MinimapToggleBtn:hover {{
    background: {p.hover};
}}
QToolButton#MinimapToggleBtn:checked {{
    background: {p.selected};
    border: 1px solid {p.border};
}}
QToolButton#MinimapZoomBtn {{
    background: {p.input_bg};
    color: {p.muted};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 0px;
    font-size: 11px;
    font-weight: 700;
}}
QToolButton#MinimapZoomBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton#MinimapZoomBtn:pressed {{
    background: {p.selected};
}}
QToolButton#MinimapZoomBtn:disabled {{
    color: {p.border};
}}
QFrame#PenPopover, QFrame#ColorPopover {{
    background: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 12px;
}}
QFrame#PagePopover {{
    background: {settings_bg};
    border: 1px solid {settings_border};
    border-radius: 12px;
}}
QLabel#PenPopoverTitle, QLabel#ColorPopoverTitle {{
    color: {p.text_strong};
    font-size: 12.5px;
    font-weight: 600;
    background: transparent;
}}
QLabel#PagePopoverTitle {{
    color: {p.text_strong};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QFrame#PagePopoverDivider {{
    background: {settings_divider};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QLabel#PagePopoverSection {{
    color: {p.text};
    font-size: 11.5px;
    font-weight: 600;
    background: transparent;
}}
QLabel#PagePopoverMonoValue {{
    color: {p.muted};
    font-family: {MONO_FONT};
    font-size: 11px;
    font-weight: 500;
    background: transparent;
}}
QToolButton#PagePatternCard {{
    background: {settings_card_bg};
    color: {p.muted};
    border: 1px solid {settings_border};
    border-radius: 8px;
    padding: 6px 4px 5px 4px;
    font-size: 11px;
    font-weight: 500;
}}
QToolButton#PagePatternCard:hover {{
    background: {settings_card_hover};
    color: {p.text_strong};
    border-color: {p.muted};
}}
QToolButton#PagePatternCard:checked {{
    background: {'#26303E' if is_dark else '#EFF4F9'};
    color: {p.text_strong};
    border: 1.5px solid {settings_accent};
    font-weight: 600;
}}
QFrame#PageSegmentBar {{
    background: {settings_seg_bg};
    border: 1px solid {settings_border};
    border-radius: 8px;
}}
QPushButton#PageSegmentBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 6px;
    min-width: 0px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#PageSegmentBtn:hover {{
    color: {p.text};
}}
QPushButton#PageSegmentBtn:checked {{
    background: {settings_seg_active};
    border: 1px solid {settings_border};
    color: {p.text_strong};
    font-weight: 600;
}}
QToolButton#PageSwatchBtn {{
    background: transparent;
    border: none;
    border-radius: 15px;
    padding: 0px;
}}
QToolButton#PageSwatchBtn:hover {{
    background: {settings_seg_bg};
}}
QLineEdit#ColorHexInput {{
    background: {p.sidebar_bg};
    color: {p.text_strong};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 4px 8px;
    font-family: {MONO_FONT};
    font-size: 12.5px;
    font-weight: 600;
    letter-spacing: 0.4px;
    selection-background-color: {p.selected};
    selection-color: {p.text_strong};
}}
QLineEdit#ColorHexInput:focus {{
    background: {p.input_bg};
    border: 1px solid {p.accent};
}}
QLabel#PenPopoverLabel {{
    color: {p.text};
    font-size: 12px;
    font-weight: 500;
    background: transparent;
}}
QLabel#PenPopoverValue {{
    color: {p.muted};
    font-size: 11.5px;
    font-weight: 600;
    background: transparent;
}}
QLabel#PenPopoverHint {{
    color: {p.muted};
    font-size: 10px;
    background: transparent;
}}
QFrame#PenPopoverDivider {{
    background: {p.border};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
QToolButton#PenPopoverResetBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 500;
}}
QToolButton#PenPopoverResetBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton#PenPopoverResetBtn:pressed {{
    background: {p.selected};
}}
QToolButton#PenPresetBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 10.5px;
    font-weight: 500;
}}
QToolButton#PenPresetBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QToolButton#PenPresetBtn:checked {{
    background: {p.selected};
    color: {p.text_strong};
    border: 1px solid {p.accent};
    font-weight: 600;
}}
QSlider#PenSlider {{
    min-height: 20px;
    background: transparent;
}}
QSlider#PenSlider::groove:horizontal {{
    background: {p.hover};
    height: 4px;
    border-radius: 2px;
}}
QSlider#PenSlider::sub-page:horizontal {{
    background: {p.accent};
    height: 4px;
    border-radius: 2px;
}}
QSlider#PenSlider::add-page:horizontal {{
    background: {p.hover};
    height: 4px;
    border-radius: 2px;
}}
QSlider#PenSlider::handle:horizontal {{
    background: {p.input_bg};
    border: 2px solid {p.text_strong};
    width: 12px;
    height: 12px;
    margin: -6px 0;
    border-radius: 8px;
}}
QSlider#PenSlider::handle:horizontal:hover {{
    background: {p.selected};
    border-color: {p.text_strong};
}}
QSlider#PenSlider::handle:horizontal:pressed {{
    background: {p.text_strong};
    border-color: {p.text_strong};
}}

/* ---------- Barras de rolagem finas ---------- */
QAbstractScrollArea::corner {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 5px;
    margin: 2px 1px 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {'rgba(190, 216, 248, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.16)' if is_dark else 'rgba(28, 28, 26, 0.16)')};
    border-radius: 2px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {'rgba(190, 216, 248, 0.42)' if is_blue else ('rgba(255, 255, 255, 0.32)' if is_dark else 'rgba(28, 28, 26, 0.34)')};
}}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{
    background: none;
    height: 0;
    width: 0;
}}
QScrollBar:horizontal {{
    height: 0;
    background: transparent;
}}
QGraphicsView#DrawCanvas QScrollBar:horizontal {{
    background: transparent;
    height: 5px;
    margin: 0 2px 1px 2px;
}}
QGraphicsView#DrawCanvas QScrollBar::handle:horizontal {{
    background: {'rgba(190, 216, 248, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.16)' if is_dark else 'rgba(28, 28, 26, 0.16)')};
    border-radius: 2px;
    min-width: 28px;
}}
QGraphicsView#DrawCanvas QScrollBar::handle:horizontal:hover {{
    background: {'rgba(190, 216, 248, 0.42)' if is_blue else ('rgba(255, 255, 255, 0.32)' if is_dark else 'rgba(28, 28, 26, 0.34)')};
}}

/* ---------- Menus, diálogos, dicas ---------- */
QMenu {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{
    padding: 5px 22px 5px 10px;
    border-radius: 4px;
    font-size: 13px;
}}
QMenu::item:selected {{
    background: {p.hover};
    color: {p.text_strong};
}}
QMenu::item:disabled {{
    color: {p.muted};
}}
QMenu::icon {{
    padding-left: 8px;
}}
QMenu::separator {{
    height: 1px;
    background: {p.border};
    margin: 4px 6px;
}}
QToolTip {{
    background: {'#243B5C' if is_blue else ('#2B303B' if is_dark else '#22252B')};
    color: {'#EFF5FC' if is_blue else ('#ECEFF4' if is_dark else '#F4F5F7')};
    border: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.10)' if is_dark else 'rgba(255, 255, 255, 0.08)')};
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11.5px;
    font-weight: 400;
}}
QMessageBox, QInputDialog, QDialog {{
    background: {p.sidebar_bg};
}}
QMessageBox QLabel, QDialog QLabel {{
    color: {p.text};
    font-size: 13px;
}}
QDialog QPushButton, QMessageBox QPushButton {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 5px 14px;
    min-width: 64px;
    font-size: 13px;
}}
QDialog QPushButton:hover, QMessageBox QPushButton:hover {{
    background: {p.hover};
}}
QDialog QPushButton:default, QMessageBox QPushButton:default {{
    border-color: {p.accent};
}}
QDialog QLineEdit, QDialog QDateEdit {{
    background: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 5px 7px;
}}
QDialog QDateEdit::drop-down {{
    border: none;
    width: 20px;
}}
QFrame#SettingsCard {{
    background: {settings_modal_bg};
    border: 1px solid {settings_modal_border};
    border-radius: 16px;
}}
QFrame#SettingsRail {{
    background: {settings_rail_bg};
    border: none;
    border-top-left-radius: 15px;
    border-bottom-left-radius: 15px;
}}
QFrame#SettingsVerticalDivider {{
    background: {settings_modal_divider};
    border: none;
}}
QFrame#SettingsDivider,
QFrame#SettingsSectionDivider {{
    background: {settings_modal_divider};
    border: none;
}}
QLabel#SettingsModalTitle {{
    font-family: {SERIF_FONT};
    color: {p.text_strong};
    font-size: 24px;
    font-weight: 400;
    background: transparent;
}}
QLabel#SettingsModalSubtitle {{
    color: {p.muted};
    font-size: 12px;
    background: transparent;
}}
QToolButton#SettingsCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 14px;
    padding: 4px;
}}
QToolButton#SettingsCloseBtn:hover {{
    background: {settings_rail_hover};
}}
QPushButton#SettingsNavBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 13px;
    font-weight: 500;
    text-align: left;
    min-width: 0px;
}}
QPushButton#SettingsNavBtn:hover {{
    background: {settings_rail_hover};
    color: {p.text};
}}
QPushButton#SettingsNavBtn:checked {{
    background: {settings_rail_active};
    color: {p.text_strong};
    font-weight: 600;
}}
QScrollArea#SettingsContentScroll,
QWidget#SettingsContentContainer {{
    background: transparent;
    border: none;
}}
QScrollArea#SettingsContentScroll QScrollBar:vertical,
QScrollArea#SettingsShortcutsScroll QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}
QScrollArea#SettingsContentScroll QScrollBar::handle:vertical,
QScrollArea#SettingsShortcutsScroll QScrollBar::handle:vertical {{
    background: {settings_modal_border};
    border-radius: 3px;
    min-height: 24px;
}}
QScrollArea#SettingsContentScroll QScrollBar::add-line:vertical,
QScrollArea#SettingsContentScroll QScrollBar::sub-line:vertical,
QScrollArea#SettingsContentScroll QScrollBar::add-page:vertical,
QScrollArea#SettingsContentScroll QScrollBar::sub-page:vertical,
QScrollArea#SettingsShortcutsScroll QScrollBar::add-line:vertical,
QScrollArea#SettingsShortcutsScroll QScrollBar::sub-line:vertical,
QScrollArea#SettingsShortcutsScroll QScrollBar::add-page:vertical,
QScrollArea#SettingsShortcutsScroll QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}
QLabel#SettingsSectionLabel,
QLabel#SettingsShortcutGroupLabel {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.7px;
    background: transparent;
}}
QLabel#SettingsRowTitle {{
    color: {p.text_strong};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QLabel#SettingsHintLabel {{
    color: {p.muted};
    font-size: 11.5px;
    background: transparent;
}}
QPushButton#SettingsThemeCard {{
    background: {settings_modal_card_bg};
    border: 1px solid {settings_modal_border};
    border-radius: 12px;
    padding: 0px;
    min-width: 0px;
}}
QPushButton#SettingsThemeCard:hover {{
    background: {settings_modal_card_hover};
    border: 1px solid {settings_card_hover_border};
}}
QPushButton#SettingsThemeCard:checked,
QPushButton#SettingsThemeCard:checked:hover {{
    background: {settings_modal_card_bg};
    border: 1.5px solid {settings_modal_accent};
}}
QLabel#SettingsThemeCardTitle {{
    color: {p.text_strong};
    font-size: 12.5px;
    font-weight: 500;
    background: transparent;
}}
QLabel#SettingsThemeCheckBadge {{
    background: {settings_modal_accent};
    border-radius: 8px;
}}
QFrame#SettingsSegmentBar {{
    background: {settings_modal_seg_bg};
    border: 1px solid {settings_modal_divider};
    border-radius: 9px;
}}
QPushButton#SettingsSegmentBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 13px;
    font-size: 12px;
    font-weight: 500;
    min-width: 0px;
}}
QPushButton#SettingsSegmentBtn:hover {{
    color: {p.text};
}}
QPushButton#SettingsSegmentBtn:checked {{
    background: {settings_modal_seg_active};
    border: 1px solid {settings_seg_active_border};
    color: {p.text_strong};
    font-weight: 600;
}}
QFrame#SettingsCursorPreview {{
    background: transparent;
    border: 1px solid {settings_modal_divider};
    border-radius: 10px;
}}
QCheckBox#SettingsToggleCheck {{
    spacing: 0px;
    background: transparent;
}}
QCheckBox#SettingsToggleCheck::indicator {{
    width: 34px;
    height: 19px;
    border-radius: 9px;
    background: {settings_modal_seg_bg};
    border: 1px solid {settings_modal_border};
}}
QCheckBox#SettingsToggleCheck::indicator:checked {{
    background: {settings_modal_accent};
    border-color: {settings_modal_accent};
}}
QPushButton#SettingsInlineBtn {{
    background: transparent;
    color: {p.text};
    border: 1px solid {settings_modal_border};
    border-radius: 7px;
    padding: 4px 12px;
    font-size: 11.5px;
    font-weight: 500;
    min-width: 0px;
}}
QPushButton#SettingsInlineBtn:hover {{
    background: {settings_rail_hover};
    border-color: {settings_card_hover_border};
    color: {p.text_strong};
}}
QToolButton#RightSidebarToggleBtn[pomodoroAlert="true"] {{
    background: {'rgba(224, 122, 106, 0.22)' if is_dark else 'rgba(196, 85, 68, 0.14)'};
    border: 1px solid {'#e07a6a' if is_dark else '#c45544'};
    border-radius: 6px;
}}
QScrollArea#SettingsShortcutsScroll,
QWidget#SettingsShortcutsContainer {{
    background: transparent;
    border: none;
}}
QFrame#SettingsShortcutRow {{
    background: transparent;
    border: none;
}}
QLabel#SettingsShortcutDesc {{
    color: {p.text};
    font-size: 12.5px;
    background: transparent;
}}
QLabel#ShortcutKbd {{
    background: {settings_kbd_bg};
    color: {settings_kbd_fg};
    border: 1px solid {settings_kbd_border};
    border-radius: 5px;
    padding: 2px 7px;
    font-family: {UI_FONT};
    font-size: 11px;
    font-weight: 500;
}}
QPushButton#SettingsOptionBtn {{
    background: {p.sidebar_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 8px 14px;
    min-width: 0px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton#SettingsOptionBtn:hover {{
    background: {p.hover};
}}
QPushButton#SettingsOptionBtn:checked {{
    background: {p.selected};
    border-color: {p.accent};
    color: {p.text_strong};
    font-weight: 600;
}}
QWidget#GraphView,
QWidget#GraphViewPreview {{
    background: {p.editor_bg};
}}
QGraphicsView#GraphCanvas {{
    background: {p.editor_bg};
    border: none;
}}
QFrame#GraphControlBar {{
    background: transparent;
    border-bottom: 1px solid {p.border};
}}
QFrame#GraphFilterPopover {{
    background: {'#243B5C' if is_blue else ('#20242D' if is_dark else '#FAF9F5')};
    border: 1px solid {p.border};
    border-radius: 8px;
}}
QFrame#GraphPreviewHeader {{
    background: {'#243B5C' if is_blue else ('#1A1D24' if is_dark else '#F2F0EA')};
    border-top: 1px solid {p.border};
    border-bottom: 1px solid {p.border};
}}
QLabel#GraphPreviewTitle,
QLabel#GraphBarLabel {{
    color: {p.muted};
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}}
QLabel#GraphEmptyLabel {{
    color: {p.muted};
    font-size: 12px;
    background: transparent;
}}
QLabel#GraphIsolatedHint {{
    color: {'rgba(196, 214, 236, 0.58)' if is_blue else ('rgba(170, 179, 194, 0.52)' if is_dark else 'rgba(90, 92, 96, 0.58)')};
    font-size: 11.5px;
    background: transparent;
}}
QPushButton#GraphModeTab {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 5px 4px 4px 4px;
    min-width: 0px;
    font-size: 12px;
    font-weight: 500;
    outline: none;
}}
QPushButton#GraphModeTab:hover {{
    color: {p.text_strong};
}}
QPushButton#GraphModeTab:checked {{
    color: {p.text_strong};
    font-weight: 600;
    border-bottom: 2px solid {p.accent};
}}
QPushButton#GraphDepthBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 2px 4px;
    min-width: 0px;
    font-size: 11px;
    font-weight: 500;
    outline: none;
}}
QPushButton#GraphDepthBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QPushButton#GraphDepthBtn:checked {{
    background: {'rgba(116, 176, 234, 0.24)' if is_blue else ('rgba(123, 152, 186, 0.22)' if is_dark else 'rgba(43, 91, 132, 0.13)')};
    color: {p.text_strong};
    font-weight: 600;
}}
QPushButton#GraphPopoverToggle {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 5px;
    padding: 4px 8px;
    min-width: 128px;
    text-align: left;
    font-size: 11.5px;
    font-weight: 500;
    outline: none;
}}
QPushButton#GraphPopoverToggle:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QPushButton#GraphPopoverToggle:checked {{
    background: {'rgba(116, 176, 234, 0.22)' if is_blue else ('rgba(123, 152, 186, 0.20)' if is_dark else 'rgba(43, 91, 132, 0.12)')};
    color: {p.text_strong};
    font-weight: 600;
}}
QLineEdit#GraphFilterInput {{
    background: transparent;
    color: {p.text};
    border: none;
    border-bottom: 1px solid {p.border};
    border-radius: 0px;
    padding: 3px 4px;
    font-size: 11.5px;
}}
QLineEdit#GraphFilterInput:focus {{
    border-bottom: 1px solid {p.accent};
}}
QToolButton#GraphGhostIconBtn,
QToolButton#GraphIconBtn {{
    background: transparent;
    border: none;
    border-radius: 5px;
    padding: 2px;
    outline: none;
}}
QToolButton#GraphGhostIconBtn:hover,
QToolButton#GraphIconBtn:hover {{
    background: {p.hover};
}}
QWidget#BacklinksPanel,
QScrollArea#BacklinksScroll,
QWidget#BacklinksBody {{
    background: transparent;
    border: none;
}}
QSplitter#BacklinksSplitter::handle {{
    background: {p.border};
    height: 1px;
}}
QLabel#ConnectionsSectionHeader {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.5px;
    text-transform: uppercase;
    background: transparent;
    padding-left: 2px;
}}
QLabel#ConnectionsEmptyLabel {{
    color: {p.muted};
    font-size: 11.5px;
    font-style: italic;
    background: transparent;
    padding: 1px 2px;
}}
QFrame#ConnectionsStatRow {{
    background: transparent;
    border: none;
    border-radius: 5px;
}}
QLabel#ConnectionsStatLabel {{
    color: {p.muted};
    font-size: 12px;
    background: transparent;
}}
QLabel#ConnectionsStatValue {{
    color: {p.text_strong};
    font-size: 12px;
    font-weight: 600;
    font-family: "Iosevka Nerd Font", "Iosevka", "JetBrains Mono", monospace;
    background: transparent;
}}
QFrame#ConnectionsItemCard {{
    background: transparent;
    border: none;
    border-radius: 6px;
}}
QFrame#ConnectionsItemCard:hover {{
    background: {'rgba(255, 255, 255, 0.08)' if is_blue else ('rgba(255, 255, 255, 0.055)' if is_dark else 'rgba(24, 26, 31, 0.055)')};
}}
QPushButton#ConnectionsLinkBtn {{
    background: transparent;
    color: {p.text};
    border: none;
    padding: 2px 0px;
    min-width: 0px;
    text-align: left;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#ConnectionsLinkBtn:hover {{
    color: {p.text_strong};
}}
QPushButton#ConnectionsLinkBtn[unresolved="true"] {{
    color: {p.muted};
    font-style: italic;
}}
QLabel#ConnectionsSnippetLabel {{
    color: {p.muted};
    font-size: 11px;
    background: transparent;
}}
QLabel#ConnectionsUnresolvedBadge {{
    color: {p.muted};
    background: {'rgba(255, 255, 255, 0.06)' if is_blue else ('rgba(255, 255, 255, 0.05)' if is_dark else 'rgba(24, 26, 31, 0.045)')};
    border: 1px solid {p.border};
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 10px;
}}
QPushButton#ConnectionsTagPill {{
    background: {'#243B5C' if is_blue else ('#242934' if is_dark else '#ECEAE2')};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 999px;
    padding: 2px 8px;
    min-width: 0px;
    font-size: 11px;
}}
QPushButton#ConnectionsTagPill:hover {{
    border-color: {p.accent};
    color: {p.text_strong};
}}
QToolButton#ConnectionsSideBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 1px;
}}
QToolButton#ConnectionsSideBtn:hover {{
    background: {p.hover};
    border-color: {p.border};
}}
QPushButton#BacklinksCountBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 4px;
    padding: 1px 6px;
    min-width: 0px;
    font-size: 11px;
}}
QPushButton#BacklinksCountBtn:hover {{
    background: {p.hover};
    color: {p.text_strong};
}}
QFrame#CalendarModeBar {{
    background: transparent;
    border-bottom: 1px solid {cal_hairline};
}}
QPushButton#CalendarModeBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 4px 2px 6px 2px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#CalendarModeBtn:hover {{
    color: {p.text};
}}
QPushButton#CalendarModeBtn:checked {{
    color: {p.text_strong};
    font-weight: 600;
    border-bottom: 2px solid {'#7DB8F2' if is_blue else ('#8DA8C7' if is_dark else p.accent)};
}}
QWidget#StudyStatsPanel,
QScrollArea#StudyStatsScroll,
QWidget#StudyStatsContent {{
    background: transparent;
    border: none;
}}
QLabel#StudyStatsPageTitle {{
    font-family: {SERIF_FONT};
    color: {p.text_strong};
    font-size: 28px;
    font-weight: 400;
    background: transparent;
}}
QFrame#StudyStatsSegmentGroup {{
    background: {'rgba(190, 216, 248, 0.10)' if is_blue else ('rgba(255, 255, 255, 0.06)' if is_dark else 'rgba(44, 62, 82, 0.06)')};
    border: none;
    border-radius: 9px;
}}
QPushButton#StudyStatsSegmentBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 7px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#StudyStatsSegmentBtn:hover {{
    color: {p.text};
}}
QPushButton#StudyStatsSegmentBtn:checked {{
    background: {'rgba(125, 184, 242, 0.22)' if is_blue else ('rgba(255, 255, 255, 0.12)' if is_dark else '#FFFFFF')};
    color: {p.text_strong};
    font-weight: 600;
}}
QPushButton#StudyStatsFlatBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-bottom: 1.5px solid transparent;
    border-radius: 0px;
    padding: 2px 4px 3px 4px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#StudyStatsFlatBtn:hover {{
    color: {p.text};
}}
QPushButton#StudyStatsFlatBtn:checked {{
    color: {p.text_strong};
    font-weight: 600;
    border-bottom: 1.5px solid {'#7DB8F2' if is_blue else ('#8DA8C7' if is_dark else p.accent)};
}}
QPushButton#StudyStatsPillBtn {{
    background: transparent;
    color: {p.muted};
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 500;
}}
QPushButton#StudyStatsPillBtn:hover {{
    color: {p.text};
}}
QPushButton#StudyStatsPillBtn:checked {{
    background: {'rgba(125, 184, 242, 0.16)' if is_blue else ('rgba(141, 168, 199, 0.16)' if is_dark else 'rgba(43, 91, 132, 0.10)')};
    color: {p.text_strong};
    border: 1px solid {'rgba(125, 184, 242, 0.28)' if is_blue else ('rgba(141, 168, 199, 0.24)' if is_dark else 'rgba(43, 91, 132, 0.22)')};
    font-weight: 600;
}}
QLabel#StudyStatsKicker,
QLabel#StudyStatsSectionTitle {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.9px;
    background: transparent;
}}
QLabel#StudyStatsLegendText {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#StudyStatsHeroSub {{
    color: {p.muted};
    font-size: 12.5px;
    background: transparent;
}}
QPushButton#StudyStatsCtaBtn {{
    background-color: {'#89BBE8' if is_blue else ('#8BAFD1' if is_dark else '#2B5B84')};
    color: {'#0F1D30' if is_blue else ('#11151C' if is_dark else '#FFFFFF')};
    border: 1px solid transparent;
    border-radius: 18px;
    min-height: 34px;
    max-height: 34px;
    padding: 0px 20px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#StudyStatsCtaBtn:hover {{
    background-color: {'#9CC9F0' if is_blue else ('#9DBEDC' if is_dark else '#234C6F')};
}}
QPushButton#StudyStatsCtaBtn:disabled {{
    background-color: transparent;
    color: {'#A6C4E6' if is_blue else ('#9CA6B5' if is_dark else '#585A56')};
    border: 1px solid {'rgba(190, 216, 248, 0.28)' if is_blue else ('rgba(255, 255, 255, 0.16)' if is_dark else 'rgba(28, 28, 26, 0.18)')};
    font-weight: 500;
}}
QLabel#StudyStatsPaceLabel {{
    color: {p.muted};
    font-size: 11.5px;
    background: transparent;
}}
QFrame#StudyStatsKpiRow {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.11)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
}}
QLabel#StudyStatsKpiLabel {{
    color: {p.text};
    font-size: 12.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#StudyStatsKpiValue {{
    color: {p.text_strong};
    font-size: 17px;
    font-weight: 400;
    background: transparent;
}}
QLabel#StudyStatsKpiSub {{
    color: {p.muted};
    font-size: 11px;
    background: transparent;
}}
QLabel#StudyStatsForecastSummary {{
    color: {p.text};
    font-size: 13.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#StudyStatsDueBadge {{
    color: {p.muted};
    font-size: 11.5px;
    font-weight: 500;
    background: transparent;
}}
QLabel#StudyStatsHint {{
    color: {p.muted};
    font-size: 11px;
    font-style: italic;
    background: transparent;
}}
QFrame#StudyStatsDivider {{
    background: {'rgba(190, 216, 248, 0.18)' if is_blue else ('rgba(255, 255, 255, 0.11)' if is_dark else 'rgba(28, 28, 26, 0.10)')};
    border: none;
    max-height: 1px;
}}

/* ---------- Tela editorial Today ---------- */
QWidget#TodayView,
QScrollArea#TodayScroll,
QWidget#TodayScrollViewport,
QWidget#TodayCanvas {{
    background: {today_paper_bg};
    border: none;
}}
QScrollArea#TodayScroll QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 4px 2px;
}}
QScrollArea#TodayScroll QScrollBar::handle:vertical {{
    background: {today_hairline};
    border-radius: 3px;
    min-height: 28px;
}}
QScrollArea#TodayScroll QScrollBar::add-line:vertical,
QScrollArea#TodayScroll QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QLabel#TodayEyebrow {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.9px;
    background: transparent;
}}
QLabel#TodayGreeting {{
    font-family: {SERIF_FONT};
    font-size: 34px;
    font-weight: 400;
    font-style: normal;
    color: {p.text_strong};
    background: transparent;
}}
QLabel#TodaySubtitle {{
    color: {p.muted};
    font-size: 13.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#TodaySectionLabel {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.85px;
    background: transparent;
}}
QFrame#TodayStudyCard,
QFrame#TodayScratchpadCard {{
    background: {today_card_bg};
    border: 1px solid {today_card_border};
    border-radius: 10px;
}}
QFrame#TodayScratchpadCard[focused="true"] {{
    border: 1px solid {today_focus_border};
}}
QFrame#TodayVerticalDivider {{
    background: {today_hairline};
    border: none;
    max-width: 1px;
    min-width: 1px;
}}
QFrame#TodayFooterDivider {{
    background: {today_hairline};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QLabel#TodayDeckTitle {{
    font-family: {SERIF_FONT};
    font-size: 22px;
    font-weight: 400;
    font-style: normal;
    color: {p.text_strong};
    background: transparent;
}}
QLabel#TodayMilestoneTitle,
QLabel#TodayPomodoroTitle {{
    font-family: {SERIF_FONT};
    font-size: 20px;
    font-weight: 400;
    font-style: normal;
    color: {p.text_strong};
    background: transparent;
}}
QLabel#TodayMetaText {{
    color: {p.text};
    font-size: 13px;
    background: transparent;
}}
QLabel#TodayMutedText {{
    color: {p.muted};
    font-size: 12px;
    background: transparent;
}}
QPushButton#TodayReviewBtn {{
    background: {today_primary_bg};
    color: {today_primary_fg};
    border: none;
    border-radius: 18px;
    padding: 0px 14px 0px 16px;
    min-height: 36px;
    max-height: 36px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#TodayReviewBtn:hover {{
    background: {today_primary_hover};
}}
QLabel#TodayReviewBtnText {{
    color: {today_primary_fg};
    font-size: 13px;
    font-weight: 500;
    background: transparent;
}}
QLabel#TodayReviewBadge {{
    background: {today_badge_bg};
    color: {today_badge_fg};
    border: none;
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 500;
}}
QPushButton#TodayGhostBtn {{
    background: {today_ghost_bg};
    color: {p.text};
    border: 1px solid {today_card_border};
    border-radius: 15px;
    padding: 5px 14px;
    min-height: 30px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#TodayGhostBtn:hover {{
    background: {today_ghost_hover};
    color: {p.text_strong};
    border-color: {today_focus_border};
}}
QToolButton#TodayIconBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px;
}}
QToolButton#TodayIconBtn:hover {{
    background: {p.hover};
}}
QPushButton#TodayLinkBtn {{
    background: transparent;
    color: {today_link_fg};
    border: none;
    padding: 2px 0px;
    font-size: 12.5px;
    font-weight: 500;
    text-align: left;
}}
QPushButton#TodayLinkBtn:hover {{
    text-decoration: underline;
}}
QCheckBox#TodayTaskCheck {{
    color: {p.text_strong};
    font-size: 13px;
    spacing: 10px;
    background: transparent;
    padding: 3px 0px;
}}
QCheckBox#TodayTaskCheck[done="true"] {{
    color: {p.muted};
    text-decoration: line-through;
}}
QCheckBox#TodayTaskCheck::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 3px;
    border: 1px solid {today_card_border};
    background: {today_paper_bg};
}}
QCheckBox#TodayTaskCheck::indicator:hover {{
    border-color: {today_focus_border};
}}
QCheckBox#TodayTaskCheck::indicator:checked {{
    background: {today_primary_bg};
    border-color: {today_primary_bg};
}}
QPlainTextEdit#TodayScratchpadEdit {{
    background: transparent;
    color: {p.text};
    border: none;
    padding: 0px;
    font-size: 12.5px;
    selection-background-color: {today_primary_bg};
    selection-color: {today_primary_fg};
}}
QLabel#TodayFooterLeft,
QLabel#TodayFooterRight {{
    color: {p.muted};
    font-size: 11.5px;
    background: transparent;
}}

/* ---------- Settings: Profile & Goals inputs ---------- */
QLineEdit#SettingsLineEdit,
QSpinBox#SettingsSpinBox,
QDateEdit#SettingsDateEdit {{
    background: {today_input_bg};
    color: {p.text_strong};
    border: 1px solid {today_card_border};
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 12.5px;
    min-height: 20px;
}}
QLineEdit#SettingsLineEdit:focus,
QSpinBox#SettingsSpinBox:focus,
QDateEdit#SettingsDateEdit:focus {{
    border: 1px solid {today_focus_border};
}}
QDateEdit#SettingsDateEdit:disabled {{
    color: {p.muted};
    background: transparent;
}}

/* ---------- Overlay editorial de Onboarding ---------- */
QFrame#OnboardingCard {{
    background: {settings_modal_bg};
    border: 1px solid {today_card_border};
    border-radius: 12px;
}}
QLabel#OnboardingEyebrow {{
    color: {p.muted};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.9px;
    background: transparent;
}}
QLabel#OnboardingTitle {{
    font-family: {SERIF_FONT};
    font-size: 26px;
    font-weight: 400;
    font-style: normal;
    color: {p.text_strong};
    background: transparent;
}}
QLabel#OnboardingSubtitle {{
    color: {p.muted};
    font-size: 12.5px;
    background: transparent;
}}
QLabel#OnboardingFieldLabel {{
    color: {p.text_strong};
    font-size: 12px;
    font-weight: 500;
    background: transparent;
}}
QLineEdit#OnboardingInput,
QSpinBox#OnboardingSpinBox,
QDateEdit#OnboardingDateEdit {{
    background: {today_input_bg};
    color: {p.text_strong};
    border: 1px solid {today_card_border};
    border-radius: 7px;
    padding: 6px 10px;
    font-size: 13px;
    min-height: 22px;
}}
QLineEdit#OnboardingInput:focus,
QSpinBox#OnboardingSpinBox:focus,
QDateEdit#OnboardingDateEdit:focus {{
    border: 1px solid {today_focus_border};
}}
QDateEdit#OnboardingDateEdit:disabled {{
    color: {p.muted};
    background: transparent;
}}
QPushButton#OnboardingSkipBtn {{
    background: transparent;
    color: {p.muted};
    border: none;
    border-radius: 14px;
    padding: 6px 12px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton#OnboardingSkipBtn:hover {{
    color: {p.text_strong};
    background: {p.hover};
}}
QPushButton#OnboardingPrimaryBtn {{
    background: {today_primary_bg};
    color: {today_primary_fg};
    border: none;
    border-radius: 16px;
    padding: 7px 18px;
    min-height: 32px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton#OnboardingPrimaryBtn:hover {{
    background: {today_primary_hover};
}}
QStatusBar {{
    background: {p.editor_bg};
    color: {p.danger};
    font-size: 12px;
}}
"""
