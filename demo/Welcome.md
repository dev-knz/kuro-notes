# Welcome to Kuro Notes

This is the demo notebook for **Kuro Notes v1.0.0** — a minimalist, ==100% offline== desktop app for Markdown notes, freehand vector notebooks, PDF annotation, and spaced-repetition flashcards (SM-2).

> Tip: you can open this folder at any time by running `python main.py demo`.

---

## Formatting and Editor Features

- **Bold** (`Ctrl+B`), *Italic* (`Ctrl+I`), ~~Strikethrough~~, and `inline code` (`Ctrl+E`).
- ==Highlight== with `==text==`, the `Ctrl+Shift+H` shortcut, or the button on the floating selection toolbar.
- Type `/` at the start of a line to open the **Slash Menu** (headings, lists, tasks, tables, code blocks, and dividers).
- Switch between the visual editor and raw Markdown with `Ctrl+/` — ==the approximate cursor and scroll position is preserved==.

### Sample Task List

- [x] Open the `demo/` folder in Kuro Notes
- [x] Explore the `==highlight==` in Light and Dark mode (`Ctrl+Shift+L`)
- [ ] Open the [Sketch](Sketch.taedraw) vector notebook in the sidebar
- [ ] Try the **Flashcards** tab (`Ctrl+3`) and the **Calendar** (`Ctrl+2`)

### Code Block with Syntax Highlighting

```python
def study_with_focus(topic: str, minutes: int = 25) -> str:
    """Example of a code block with local syntax highlighting."""
    return f"Pomodoro started on {topic} for {minutes} min!"

print(study_with_focus("Algorithms"))
```

---

## Main Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Switch between **Notes**, **Calendar**, and **Flashcards** |
| `Ctrl+N` / `Ctrl+Shift+D` | New Markdown note (`.md`) / New drawing notebook (`.taedraw`) |
| `Ctrl+Shift+H` | Apply or remove ==highlight== (`==text==`) |
| `Ctrl+/` | Toggle between visual WYSIWYG editor and source mode |
| `Ctrl+P` / `Ctrl+F` | Search notes in the folder / Search text in the note or PDF |
| `Ctrl+Shift+O` | Open the heading Outline |
| `Ctrl+Shift+E` | Export the annotated note or notebook to PDF |
| `Ctrl+Shift+L` | Toggle between Light and Dark theme |
| `Ctrl+Shift+\` | Show or hide the right sidebar (Pomodoro, Tasks, and Calculator) |
