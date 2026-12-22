# Kuro Notes

**English** · [Português](README.pt-BR.md)

A minimalist, 100% offline desktop app built with **Python + PySide6**, focused on **Markdown notes (`.md`)**, integrated with **freehand drawing notebooks and PDF annotation (`.taedraw`)**, **spaced-repetition flashcards (Anki-style)**, a **calendar with tasks**, a **Pomodoro timer**, and a **calculator**.

---
## Key Features

### 1. Markdown Notes (`.md`) — `Ctrl+1`
- **Local WYSIWYG / live-preview Markdown editor (`QWebEngineView` + Milkdown)**:
  - Bundled locally in `mdnotes/web/editor.js` (100% offline, no CDN at runtime).
  - Instant formatting as you type: `# Title`, `## Subtitle`, `- ` lists, `- [ ] ` task lists, `**bold**`, `*italic*`, `==highlight==`, `` `code` ``, ```` ``` ```` blocks, `>` quotes, and GFM tables.
- **Raw Markdown source mode (`Ctrl+/`)**:
  - Instantly switch between the visual WYSIWYG editor and raw Markdown editing, with automatic sync and approximate cursor and scroll position preserved.
- **Notion-style `/` (slash) menu**:
  - Type `/` at the start of a line to open a floating menu with real-time filtering (`Heading 1/2/3`, `Bulleted list`, `Numbered list`, `Task list`, `Quote`, `Code block`, `Table`, `Divider`).
- **Floating toolbar on text selection (bubble tooltip)**:
  - Apply **Bold** (`Ctrl+B`), *Italic* (`Ctrl+I`), ~~Strikethrough~~, **`==highlight==`** (`Ctrl+Shift+H`, with a dedicated palette in both Light and Dark themes), `Inline code` (`Ctrl+E`), or insert/edit/remove **Links** (`Ctrl+K`).
- **Internal links between notes (`.md`)**:
  - Local links to other notes (e.g. `[Ideas](ideas.md)` or `[Project](subfolder/project.md)`) open directly in **Kuro Notes** with `Ctrl+Click` (and offer to create the note if it doesn't exist yet).
- **Interactive syntax highlighting and GFM tables**:
  - Syntax highlighting (`highlight.js`) with a language selector and a **Copy** button on every code block, plus a floating bar to add/remove rows and columns and set alignment in tables.
- **Local images (`Ctrl+V` / drag & drop)**:
  - Paste screenshots or drag images into the editor: they are saved automatically to `assets/` with a portable relative path, plus a utility to **clean up orphaned images**.
- **Outline (`Ctrl+Shift+O`) and export (`Ctrl+Shift+E`)**:
  - Navigate `H1`–`H6` sections, track word count and reading time, and export any note to **PDF** or **HTML**.

### 2. Freehand Drawing Notebooks and PDF Annotation (`.taedraw`) — `Ctrl+Shift+D`
- **Vector canvas with graphics tablet support (`QGraphicsView` + `QOpenGLWidget`)**:
  - Pen pressure capture (`QTabletEvent`) with mouse fallback, paginated mode (A4/PDF), and **infinite canvas** mode with a minimap.
- **E-book support**: besides `.pdf`, the sidebar and CLI open `.epub`, `.fb2`, and `.cbz` (via PyMuPDF), with the same strokes, highlighters, thumbnails, table of contents, search, and page jump, saved in a linked hidden `.taedraw`.
- **Advanced navigation for PDFs and long notebooks**:
  - Collapsible side panel with **Thumbnails** (lazy rendering with a visual indicator on annotated pages) and the PDF's embedded **Table of Contents (TOC)**.
  - **Direct page jump** (`Ctrl+G` or click `Page X of Y`, plus the `‹` / `›` buttons).
  - **Fast PDF text search** (`Ctrl+F`) with on-page highlights, a `current/total` counter, and `Enter` / `Shift+Enter` navigation.
- **Temporary laser pointer (`K`)**:
  - GoodNotes-style temporary glowing trail (great for presentations and studying) that is retained on release, pauses on another press, and fades out smoothly at 60 fps without cluttering the notebook.
- **Minimalist floating toolbar with quick shortcuts**:
  - Pen (`P` or `B`), Stroke eraser (`E`), Lasso (`L`), Laser pointer (`K`), Hand (`H` or hold `Space`), Select image (`V`), Open/close space (`I`), and 6 customizable color slots (`1`–`6`), plus annotated PDF export.

### 3. Spaced-Repetition Flashcards (SM-2) — `Ctrl+3`
- **Decks organized per workspace** (local SQLite persistence in `.tae-notes/`):
  - Create, rename, review, reset progress, or delete decks and cards, with a built-in card browser/search and arrow-key navigation (`↑`/`↓`).
- **Rich formatting, Cloze, and Preview (`Ctrl+P`)**:
  - Supports `**bold**`, `*italic*`, `` `code` ``, `==highlight==`, and **Cloze** deletions (`{{c1::term}}`) on the front and back.
  - **Edit | Preview (`Ctrl+P`)** toggle in the create/edit dialog to see exactly how the card will look before saving.
- **Optional image support (`Ctrl+V` or file)**:
  - Paste screenshots straight from the clipboard or attach `.png`/`.jpg`/`.webp` images on the front and/or back (stored in `.tae-notes/media/` with a SHA-256 hash and portable relative paths).
- **Smooth keyboard-driven review**:
  - Reveal the answer with `Space` and rate difficulty (`1` Again · `2` Hard · `3` Good · `4` Easy) with automatic SM-2 scheduling.

### 4. Calendar, Tasks, Pomodoro, and Calculator
- **Calendar tab (`Ctrl+2` / `Ctrl+Shift+C`)**:
  - View the month, jump back to **Today**, and click any day to schedule, complete, edit inline, or reschedule tasks — all synced in real time with the sidebar.
- **Right sidebar (`Ctrl+Shift+\` or `Ctrl+Alt+B`)**:
  - **Pomodoro timer**: Focus (25 min), Short break (5 min), and Long break (15 min) modes, quick duration adjustment, progress, and a cycle counter.
  - **Task list (`Ctrl+Shift+T`)**: quick creation, inline editing (`F2`/double-click), reordering, and clearing completed tasks.
  - **Built-in calculator**: Standard, Scientific, and Programmer (HEX/DEC/OCT/BIN) modes.

### 5. Organization, Auto-save, and Themes
- **Directory tree with drag & drop**, **A–Z / Recent** sorting, pin-to-top, and instant search by name and content (`Ctrl+P`).
- **Atomic auto-save + external change monitoring** (compatible with `git` and Syncthing).
- **Light and Dark themes** (`Ctrl+Shift+L`) applied consistently across all tabs and dialogs.

---

## Installation and Usage

### 1. Clone the repository and enter the folder

```bash
git clone https://github.com/dev-knz/kuro-notes.git
cd kuro-notes
```

### 2. Install the dependencies

**Option A — Arch Linux (system packages):**

```bash
sudo pacman -S pyside6 qt6-webengine python-pymupdf
```

**Option B — Any Linux distribution or Windows (via `venv` + `pip`, Python 3.10+):**

```bash
python -m venv .venv
source .venv/bin/activate   # On Windows (PowerShell): .venv\Scripts\Activate.ps1
pip install -e .
```

### 3. Run the app

From inside the `kuro-notes` folder:

```bash
python main.py
```

You can also open the **demo notebook included in `demo/`** (`Welcome.md` and `Sketch.taedraw`) or any specific folder/note:

```bash
python main.py demo
python main.py ~/Notes
python main.py ~/Notes/ideas.md
```

### Install in the Linux application menu (`.desktop`)

Still inside the `kuro-notes` folder:

```bash
python main.py --install-desktop
```

To remove the system shortcut:

```bash
python main.py --uninstall-desktop
```

### Run the Automated Tests

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

---

## Keyboard Shortcuts

### Editor and General Navigation

| Shortcut | Action |
| --- | --- |
| `/` (in the editor) | Open the Slash menu of blocks and commands |
| `Ctrl+N` | New note (in the current folder or selected subfolder) |
| `Ctrl+Shift+D` | New freehand drawing notebook (`.taedraw`) |
| `Ctrl+Shift+N` | New subfolder |
| `Ctrl+P` | Search notes by title or content |
| `Ctrl+F` | Search text within the open note or the canvas PDF |
| `Ctrl+Shift+O` | Open the note's heading outline |
| `Ctrl+/` | Toggle between WYSIWYG editor and raw Markdown mode |
| `Ctrl+Shift+E` | Export the current note or notebook as PDF |
| `Ctrl+B` / `Ctrl+I` / `Ctrl+E` | Bold / Italic / Inline code |
| `Ctrl+Shift+H` | Apply or remove highlight (`==text==`) |
| `Ctrl+K` | Insert or edit a link on the selected text |
| `Ctrl+O` | Choose the notes root folder |
| `Ctrl+S` | Force an immediate save |
| `F2` / Double-click | Rename the selected note, drawing, subfolder, or task |
| `Delete` | Delete the selected note, drawing, subfolder, or task |
| `Ctrl+\` | Toggle side-by-side Split View (open / close right pane) |
| `Ctrl+Shift+B` | Show / hide the left sidebar |
| `Ctrl+Shift+\` or `Ctrl+Alt+B` | Show / hide the right sidebar (Pomodoro, Tasks, and Calculator) |
| `Ctrl+Shift+T` | Focus the new-task field in the right sidebar |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Switch between the **Notes**, **Calendar**, and **Flashcards** tabs |
| `Ctrl+Shift+C` | Switch between the **Notes** and **Calendar** tabs |
| `Ctrl+Shift+L` | Toggle between Light and Dark theme |
| `Ctrl++` / `Ctrl+-` / `Ctrl+0` | Adjust editor or canvas zoom |
| `Ctrl+Click` on a link | Open an internal note (`.md`) or an external link in the browser |

### Drawing Canvas and PDFs (`.taedraw`)

> Single-key shortcuts work automatically on the canvas and are ignored while a text field (such as `Ctrl+G` or `Ctrl+F`) has focus.

| Shortcut | Action |
| --- | --- |
| `P` or `B` | Select the **Pen** tool |
| `E` | Select the **Stroke eraser** tool |
| `L` | Select the **Lasso** tool (select, move, and edit strokes) |
| `K` | Select the **Laser pointer** (temporary glowing trail) |
| `H` | Select the **Hand** tool (drag the canvas) |
| `V` | Select the **Select / move images** tool |
| `I` | Select the **Open / close vertical space** tool |
| `1` – `6` | Quickly switch between the palette's **6 color slots** |
| `Space + Drag` / `Middle button` | Temporarily pan the canvas |
| `Ctrl + Scroll` / `Ctrl+0` | Smooth zoom / reset page view |
| `Ctrl+G` | Jump directly to a specific page |
| `Ctrl+F` | Search text in the open PDF (with highlights and `Enter` / `Shift+Enter` navigation) |
| `Ctrl+Z` / `Ctrl+Y` (`Ctrl+Shift+Z`) | Undo / redo canvas actions |
| `Ctrl+C` / `Ctrl+D` / `Ctrl+V` | Copy / duplicate selection or paste an image from the clipboard |
| `Delete` / `Esc` | Delete the current selection / cancel the selection or active tool |

### Flashcards (`Ctrl+3`)

| Shortcut | Action |
| --- | --- |
| `Space` | Show the answer during review |
| `1` / `2` / `3` / `4` | Rate the card (**Again** / **Hard** / **Good** / **Easy**) |
| `Ctrl+P` (in the card dialog) | Toggle between **Edit** and **Preview** |
| `Ctrl+V` (in the card dialog) | Paste a clipboard image into the Front or Back |
| `Ctrl+Enter` / `Esc` | Save the card / close the dialog |
