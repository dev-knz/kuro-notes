"""Ícones vetoriais minimalistas (traço fino, estilo Lucide), coloridos em tempo de execução."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_PATHS: dict[str, str] = {
    "sidebar": '<rect x="3" y="3" width="18" height="18" rx="2.5"/><path d="M9 3v18"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "folder": (
        '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2'
        'A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>'
    ),
    "folder_open": (
        '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6'
        'a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9'
        'l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>'
    ),
    "folder_plus": (
        '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2'
        'A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>'
        '<path d="M12 10v6M9 13h6"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41'
        'M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'
    ),
    "moon": '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    "file": (
        '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M16 13H8M16 17H8M10 9H8"/>'
    ),
    "pin": (
        '<path d="M12 17v5"/>'
        '<path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12'
        'a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1'
        ' 1 1 0 0 0 1-1V4a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v1a1 1 0 0 0 1 1 1 1 0 0 1 1 1z"/>'
    ),
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "sort_az": '<path d="m3 16 4 4 4-4"/><path d="M7 20V4"/><path d="M15 4h5l-5 6h5"/><path d="M15 20v-3.5a2.5 2.5 0 0 1 5 0V20"/><path d="M15 18h5"/>',
    "pencil": '<path d="M17 3a2.85 2.85 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
    "trash": (
        '<path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6'
        'M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>'
    ),
    "chevron_up": '<path d="m18 15-6-6-6 6"/>',
    "chevron_down": '<path d="m6 9 6 6 6-6"/>',
    "close": '<path d="M18 6 6 18M6 6l12 12"/>',
    "code": '<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>',
    "toc": (
        '<line x1="8" y1="6" x2="21" y2="6"/>'
        '<line x1="8" y1="12" x2="21" y2="12"/>'
        '<line x1="8" y1="18" x2="21" y2="18"/>'
        '<line x1="3" y1="6" x2="3.01" y2="6"/>'
        '<line x1="3" y1="12" x2="3.01" y2="12"/>'
        '<line x1="3" y1="18" x2="3.01" y2="18"/>'
    ),
    "download": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="7 10 12 15 17 10"/>'
        '<line x1="12" y1="15" x2="12" y2="3"/>'
    ),
    "upload": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="17 8 12 3 7 8"/>'
        '<line x1="12" y1="3" x2="12" y2="15"/>'
    ),
    "image_clean": (
        '<rect width="18" height="18" x="3" y="3" rx="2" ry="2"/>'
        '<circle cx="9" cy="9" r="2"/>'
        '<path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>'
    ),
    "sidebar_right": '<rect x="3" y="3" width="18" height="18" rx="2.5"/><path d="M15 3v18"/>',
    "split_horizontal": '<rect x="3" y="3" width="18" height="18" rx="2.5"/><path d="M12 3v18"/>',
    "timer": (
        '<line x1="10" x2="14" y1="2" y2="2"/>'
        '<line x1="12" x2="15" y1="14" y2="11"/>'
        '<circle cx="12" cy="14" r="8"/>'
    ),
    "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
    "play_filled": '<polygon points="7 5 19 12 7 19 7 5" fill="currentColor" stroke="none"/>',
    "pause": (
        '<rect x="6" y="4" width="4" height="16" rx="1"/>'
        '<rect x="14" y="4" width="4" height="16" rx="1"/>'
    ),
    "rotate_ccw": (
        '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>'
        '<path d="M3 3v5h5"/>'
    ),
    "skip_forward": (
        '<polygon points="5 4 15 12 5 20 5 4"/>'
        '<line x1="19" x2="19" y1="5" y2="19"/>'
    ),
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "check_square": (
        '<path d="m9 11 3 3L22 4"/>'
        '<path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>'
    ),
    "square": '<rect width="18" height="18" x="3" y="3" rx="3"/>',
    "minus": '<path d="M5 12h14"/>',
    "calendar": (
        '<rect width="18" height="18" x="3" y="4" rx="2" ry="2"/>'
        '<line x1="16" x2="16" y1="2" y2="6"/>'
        '<line x1="8" x2="8" y1="2" y2="6"/>'
        '<line x1="3" x2="21" y1="10" y2="10"/>'
    ),
    "calendar_plus": (
        '<path d="M8 2v4M16 2v4"/>'
        '<path d="M21 13V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h8"/>'
        '<path d="M3 10h18M16 19h6M19 16v6"/>'
    ),
    "chevron_left": '<path d="m15 18-6-6 6-6"/>',
    "chevron_right": '<path d="m9 18 6-6-6-6"/>',
    "pen": (
        '<path d="M12.5 21h9.3"/>'
        '<path d="M16.8 2.6a2.35 2.35 0 0 1 3.32 3.32L7.2 18.85 2.4 20.4l1.55-4.8Z"/>'
        '<path d="m14.2 5.2 3.3 3.3"/>'
    ),
    "highlighter": (
        '<path d="M8.6 9.8 15.6 2.8a2.2 2.2 0 0 1 3.1 0l2.5 2.5a2.2 2.2 0 0 1 0 3.1l-7 7Z"/>'
        '<path d="M9.2 10.6 2.4 17.4V21h4.2l6.2-6.2"/>'
        '<path d="M12 21h9.8"/>'
    ),
    "chalk": (
        '<ellipse cx="17.4" cy="6.4" rx="3.9" ry="2.2" transform="rotate(45 17.4 6.4)"/>'
        '<path d="M14.6 3.6 4.2 14a3.2 3.2 0 0 0 0 4.5 3.2 3.2 0 0 0 4.5 0L19.1 8.1"/>'
        '<path d="M2.4 21.2h3.4M8.8 21.2h2.8M14.6 21.2h1.8"/>'
        '<circle cx="19.2" cy="21.2" r="1.05" fill="currentColor" stroke="none"/>'
        '<circle cx="13.8" cy="17.4" r="0.95" fill="currentColor" stroke="none"/>'
        '<circle cx="17.4" cy="15.2" r="0.85" fill="currentColor" stroke="none"/>'
    ),
    "eraser": (
        '<path d="m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21"/>'
        '<path d="M22 21H7"/><path d="m5 11 9 9"/>'
    ),
    "shapes": (
        '<circle cx="9.2" cy="9.2" r="6.2"/>'
        '<rect x="10.2" y="10.2" width="11.2" height="11.2" rx="1.6"/>'
    ),
    "shape_arrow_ortho": (
        '<circle cx="4.6" cy="5.8" r="2.1"/>'
        '<path d="M6.7 5.8h5.3v12.4h7.4"/>'
        '<path d="m16.4 15.2 3.2 3-3.2 3"/>'
    ),
    "shape_arrow_curve": (
        '<circle cx="4.6" cy="18.2" r="2.1"/>'
        '<path d="M6.7 18.2c5.5 0 4.5-12.4 12.7-12.4"/>'
        '<path d="m16.4 2.8 3.2 3-3.2 3"/>'
    ),
    "shape_rect": '<rect x="3" y="4.5" width="18" height="15" rx="0.8"/>',
    "shape_ellipse": '<circle cx="12" cy="12" r="8.8"/>',
    "shape_triangle": '<path d="M12 3.4 21 19.8H3Z"/>',
    "shape_diamond": '<path d="M12 2.8 21.2 12 12 21.2 2.8 12Z"/>',
    "shape_rounded_rect": '<rect x="3" y="4.5" width="18" height="15" rx="4.5"/>',
    "tape": (
        '<path d="M3.2 13.8 13.8 3.2l2.1 2.1-1.3 1.3 2.8 0.6-0.7 2.2 2.4 0.5 1.7 1.7'
        'L10.2 20.8l-2.1-2.1 1.3-1.3-2.8-0.6 0.7-2.2-2.4-0.5Z"/>'
        '<path d="M9.6 14.4 14.4 9.6"/>'
    ),
    "eye": (
        '<path d="M2.4 12s3.4-6.4 9.6-6.4S21.6 12 21.6 12s-3.4 6.4-9.6 6.4S2.4 12 2.4 12Z"/>'
        '<circle cx="12" cy="12" r="2.8"/>'
    ),
    "eye_off": (
        '<path d="M10.4 5.8A10.4 10.4 0 0 1 12 5.6c6.2 0 9.6 6.4 9.6 6.4a16.8 16.8 0 0 1-3.1 4"/>'
        '<path d="M6.4 6.8A16.4 16.4 0 0 0 2.4 12s3.4 6.4 9.6 6.4c1.5 0 2.9-.3 4.1-.8"/>'
        '<path d="M3 3 21 21"/>'
    ),
    "undo": '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
    "redo": '<path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6 2.3l3 2.7"/>',
    "grid": '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18M3 15h18M9 3v18M15 3v18"/>',
    "thumbnails": (
        '<rect x="3" y="3" width="7.5" height="7.5" rx="1.6"/>'
        '<rect x="13.5" y="3" width="7.5" height="7.5" rx="1.6"/>'
        '<rect x="3" y="13.5" width="7.5" height="7.5" rx="1.6"/>'
        '<rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.6"/>'
    ),
    "pointer": '<path d="m4 4 7.07 17 2.51-7.39L21 11.07z"/>',
    "lasso": (
        '<path d="M7 22a5 5 0 0 1-2-4"/>'
        '<path d="M3.3 14A6.8 6.8 0 0 1 2 10c0-4.4 4.5-8 10-8s10 3.6 10 8-4.5 8-10 8a12 12 0 0 1-5-1"/>'
        '<path d="M5 18a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z"/>'
    ),
    "vertical_space": (
        '<path d="M3 12h18"/>'
        '<path d="m8 6 4-4 4 4M12 2v7"/>'
        '<path d="m8 18 4 4 4-4M12 15v7"/>'
    ),
    "laser": (
        '<path d="M4 20 13.8 10.2"/>'
        '<circle cx="16.5" cy="7.5" r="2"/>'
        '<path d="M16.5 2v1.6M22 7.5h-1.6M12.6 3.6l1.1 1.1M20.4 3.6l-1.1 1.1M20.4 11.4l-1.1-1.1"/>'
    ),
    "image_plus": (
        '<path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7"/>'
        '<line x1="16" x2="22" y1="5" y2="5"/><line x1="19" x2="19" y1="2" y2="8"/>'
        '<circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>'
    ),
    "file_pdf": (
        '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
        '<rect x="7.5" y="12.5" width="9" height="5" rx="1"/>'
    ),
    "file_book": (
        '<path d="M12 7v14"/>'
        '<path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z"/>'
    ),
    "file_plus": (
        '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
        '<path d="M9 15h6M12 12v6"/>'
    ),
    "contrast": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M12 3v18"/>'
        '<path d="M12 7.5 16.5 12M12 12.5 16 16.5"/>'
    ),
    "copy": (
        '<rect width="13" height="13" x="9" y="9" rx="2" ry="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "copy_plus": (
        '<rect width="13" height="13" x="9" y="9" rx="2" ry="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
        '<line x1="15.5" x2="15.5" y1="12.5" y2="18.5"/>'
        '<line x1="12.5" x2="18.5" y1="15.5" y2="15.5"/>'
    ),
    "backspace": (
        '<path d="M21 4H8l-7 8 7 8h13a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2Z"/>'
        '<line x1="18" x2="12" y1="9" y2="15"/>'
        '<line x1="12" x2="18" y1="9" y2="15"/>'
    ),
    "infinity": (
        '<path d="M12 12c-2-2.67-4-4-6-4a4 4 0 1 0 0 8c2 0 4-1.33 6-4Z"/>'
        '<path d="M12 12c2 2.67 4 4 6 4a4 4 0 0 0 0-8c-2 0-4 1.33-6 4Z"/>'
    ),
    "hand": (
        '<path d="M18 11V6a2 2 0 0 0-2-2 2 2 0 0 0-2 2"/>'
        '<path d="M14 10V4a2 2 0 0 0-2-2 2 2 0 0 0-2 2v2"/>'
        '<path d="M10 10.5V6a2 2 0 0 0-2-2 2 2 0 0 0-2 2v8"/>'
        '<path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>'
    ),
    "map": (
        '<polygon points="3 6 9 3 15 6 21 3 21 18 15 21 9 18 3 21"/>'
        '<line x1="9" x2="9" y1="3" y2="18"/>'
        '<line x1="15" x2="15" y1="6" y2="21"/>'
    ),
    "flashcards": (
        '<rect x="3" y="7" width="14" height="12" rx="2"/>'
        '<path d="M7 7V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-2"/>'
    ),
    "bar_chart": (
        '<line x1="18" x2="18" y1="20" y2="10"/>'
        '<line x1="12" x2="12" y1="20" y2="4"/>'
        '<line x1="6" x2="6" y1="20" y2="14"/>'
    ),
    "terminal": (
        '<polyline points="4 17 10 11 4 5"/>'
        '<line x1="12" x2="20" y1="19" y2="19"/>'
    ),
    "settings": (
        '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>'
        '<circle cx="12" cy="12" r="3"/>'
    ),
    "volume_on": (
        '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>'
        '<path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>'
        '<path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>'
    ),
    "volume_off": (
        '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>'
        '<line x1="22" x2="16" y1="9" y2="15"/>'
        '<line x1="16" x2="22" y1="9" y2="15"/>'
    ),
    "maximize": (
        '<path d="M8 3H5a2 2 0 0 0-2 2v3"/>'
        '<path d="M21 8V5a2 2 0 0 0-2-2h-3"/>'
        '<path d="M3 16v3a2 2 0 0 0 2 2h3"/>'
        '<path d="M16 21h3a2 2 0 0 0 2-2v-3"/>'
    ),
    "minimize": (
        '<path d="M8 3v3a2 2 0 0 1-2 2H3"/>'
        '<path d="M21 8h-3a2 2 0 0 1-2-2V3"/>'
        '<path d="M3 16h3a2 2 0 0 1 2 2v3"/>'
        '<path d="M16 21v-3a2 2 0 0 1 2-2h3"/>'
    ),
    "format_bold": (
        '<path d="M6 12h9a4 4 0 0 1 0 8H7a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h7a4 4 0 0 1 0 8"/>'
    ),
    "format_italic": (
        '<line x1="19" x2="10" y1="4" y2="4"/>'
        '<line x1="14" x2="5" y1="20" y2="20"/>'
        '<line x1="15" x2="9" y1="4" y2="20"/>'
    ),
    "format_underline": (
        '<path d="M6 4v6a6 6 0 0 0 12 0V4"/>'
        '<line x1="4" x2="20" y1="20" y2="20"/>'
    ),
    "format_strike": (
        '<path d="M16 4H9a3 3 0 0 0-2.83 4"/>'
        '<path d="M14 12a4 4 0 0 1 0 8H6"/>'
        '<line x1="4" x2="20" y1="12" y2="12"/>'
    ),
    "list_bullet": (
        '<line x1="8" x2="21" y1="6" y2="6"/>'
        '<line x1="8" x2="21" y1="12" y2="12"/>'
        '<line x1="8" x2="21" y1="18" y2="18"/>'
        '<line x1="3" x2="3.01" y1="6" y2="6"/>'
        '<line x1="3" x2="3.01" y1="12" y2="12"/>'
        '<line x1="3" x2="3.01" y1="18" y2="18"/>'
    ),
    "list_ordered": (
        '<line x1="10" x2="21" y1="6" y2="6"/>'
        '<line x1="10" x2="21" y1="12" y2="12"/>'
        '<line x1="10" x2="21" y1="18" y2="18"/>'
        '<path d="M4 6h1v4"/>'
        '<path d="M4 10h2"/>'
        '<path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>'
    ),
    "list_check": (
        '<rect x="3" y="5" width="6" height="6" rx="1"/>'
        '<path d="m3 17 2 2 4-4"/>'
        '<path d="M13 6h8"/>'
        '<path d="M13 12h8"/>'
        '<path d="M13 18h8"/>'
    ),
    "align_left": (
        '<line x1="21" x2="3" y1="6" y2="6"/>'
        '<line x1="15" x2="3" y1="12" y2="12"/>'
        '<line x1="17" x2="3" y1="18" y2="18"/>'
    ),
    "align_center": (
        '<line x1="21" x2="3" y1="6" y2="6"/>'
        '<line x1="17" x2="7" y1="12" y2="12"/>'
        '<line x1="19" x2="5" y1="18" y2="18"/>'
    ),
    "align_right": (
        '<line x1="21" x2="3" y1="6" y2="6"/>'
        '<line x1="21" x2="9" y1="12" y2="12"/>'
        '<line x1="21" x2="7" y1="18" y2="18"/>'
    ),
    "align_justify": (
        '<line x1="3" x2="21" y1="6" y2="6"/>'
        '<line x1="3" x2="21" y1="12" y2="12"/>'
        '<line x1="3" x2="21" y1="18" y2="18"/>'
    ),
    "graph": (
        '<circle cx="18" cy="5" r="2.5"/>'
        '<circle cx="6" cy="12" r="2.5"/>'
        '<circle cx="18" cy="19" r="2.5"/>'
        '<line x1="8.2" y1="10.8" x2="15.8" y2="6.2"/>'
        '<line x1="8.2" y1="13.2" x2="15.8" y2="17.8"/>'
    ),
    "link": (
        '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
        '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'
    ),
    "sliders": (
        '<line x1="21" x2="14" y1="4" y2="4"/>'
        '<line x1="10" x2="3" y1="4" y2="4"/>'
        '<line x1="21" x2="12" y1="12" y2="12"/>'
        '<line x1="8" x2="3" y1="12" y2="12"/>'
        '<line x1="21" x2="16" y1="20" y2="20"/>'
        '<line x1="12" x2="3" y1="20" y2="20"/>'
        '<line x1="14" x2="14" y1="2" y2="6"/>'
        '<line x1="8" x2="8" y1="10" y2="14"/>'
        '<line x1="16" x2="16" y1="18" y2="22"/>'
    ),
    "crosshair": (
        '<circle cx="12" cy="12" r="7"/>'
        '<line x1="12" x2="12" y1="2" y2="5"/>'
        '<line x1="12" x2="12" y1="19" y2="22"/>'
        '<line x1="2" x2="5" y1="12" y2="12"/>'
        '<line x1="19" x2="22" y1="12" y2="12"/>'
    ),
}

_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">'
    "{body}</svg>"
)


@lru_cache(maxsize=256)
def icon(name: str, color: str, size: int = 16, stroke: float = 1.75) -> QIcon:
    hex_color = QColor(color).name()
    body = _PATHS[name].replace("currentColor", hex_color)
    svg = _TEMPLATE.format(color=hex_color, width=stroke, body=body)
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    app = QGuiApplication.instance()
    ratio = max(2.0, app.devicePixelRatio() if app else 1.0)
    pixmap = QPixmap(QSize(round(size * ratio), round(size * ratio)))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, pixmap.width(), pixmap.height()))
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return QIcon(pixmap)
