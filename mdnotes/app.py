"""Ponto de entrada do aplicativo e instalador de atalho .desktop no Linux."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSettings, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import __app_name__, __version__

PACKAGE_DIR = Path(__file__).resolve().parent
ICON_PATH = PACKAGE_DIR / "assets" / "tae-notes.svg"
MAIN_SCRIPT = PACKAGE_DIR.parent / "main.py"
ORG_NAME = "TaeNotes"
APP_SETTINGS_NAME = "TaeNotes"
LEGACY_ORG_NAME = "Notas"
LEGACY_APP_NAME = "Notas"


def migrate_legacy_settings(
    target: QSettings | None = None,
    legacy: QSettings | None = None,
) -> bool:
    """Migra preferências salvas sob o identificador antigo ('Notas') para 'TaeNotes'."""
    dst = target if target is not None else QSettings(ORG_NAME, APP_SETTINGS_NAME)
    if dst.allKeys():
        return False
    src = legacy if legacy is not None else QSettings(LEGACY_ORG_NAME, LEGACY_APP_NAME)
    keys = src.allKeys()
    if not keys:
        return False
    for key in keys:
        dst.setValue(key, src.value(key))
    dst.sync()
    return True


def install_desktop_entry() -> int:
    """Instala o ícone e o atalho kuro-notes.desktop em ~/.local/share/."""
    apps_dir = Path.home() / ".local" / "share" / "applications"
    icons_dir = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    icon_dest = icons_dir / "kuro-notes.svg"
    shutil.copy2(ICON_PATH, icon_dest)

    exec_cmd = f'"{sys.executable}" "{MAIN_SCRIPT}" %f'
    if not MAIN_SCRIPT.exists():
        exec_cmd = f'"{sys.executable}" -m mdnotes.app %f'

    desktop_content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={__app_name__}\n"
        "GenericName=Editor Markdown\n"
        "Comment=Anotações minimalistas em Markdown (.md)\n"
        f"Exec={exec_cmd}\n"
        f"Icon={icon_dest}\n"
        "Terminal=false\n"
        "Categories=Utility;TextEditor;Office;\n"
        "MimeType=text/markdown;text/x-markdown;\n"
        "StartupWMClass=kuro-notes\n"
        "Keywords=markdown;notes;notas;editor;typora;notion;\n"
    )
    desktop_file = apps_dir / "kuro-notes.desktop"
    desktop_file.write_text(desktop_content, encoding="utf-8")
    desktop_file.chmod(0o755)
    print(f"Atalho instalado em: {desktop_file}")
    print(f"Ícone instalado em:  {icon_dest}")
    return 0


def uninstall_desktop_entry() -> int:
    """Remove o atalho kuro-notes.desktop e o ícone do usuário."""
    apps_dir = Path.home() / ".local" / "share" / "applications"
    icons_dir = (
        Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    )
    for target in (
        apps_dir / "kuro-notes.desktop",
        icons_dir / "kuro-notes.svg",
        apps_dir / "tae-notes.desktop",
        icons_dir / "tae-notes.svg",
    ):
        if target.exists():
            target.unlink()
            print(f"Removido: {target}")
    return 0


SUPPORTED_CLI_SUFFIXES: tuple[str, ...] = (".md", ".taedraw", ".pdf", ".epub", ".fb2", ".cbz")


def build_arg_parser() -> argparse.ArgumentParser:
    """Constrói o parser de argumentos de linha de comando do Kuro Notes."""
    parser = argparse.ArgumentParser(
        prog="kuro-notes",
        description=(
            "Kuro Notes — aplicativo minimalista para anotações em Markdown (.md), "
            "cadernos de desenho (.taedraw), PDFs (.pdf) e e-books (.epub, .fb2, .cbz)"
        ),
        add_help=True,
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="Pasta de notas ou arquivo .md, .taedraw, .pdf, .epub, .fb2 ou .cbz para abrir diretamente",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"{__app_name__} {__version__}",
        help="Exibe a versão instalada do Kuro Notes e encerra",
    )
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help="Instala o atalho .desktop e ícone no menu de aplicativos do Linux",
    )
    parser.add_argument(
        "--uninstall-desktop",
        action="store_true",
        help="Remove o atalho .desktop instalado no Linux",
    )
    return parser


def open_startup_target(window, raw_path: str | None) -> None:
    """Abre o alvo informado na CLI (.md, .taedraw, .pdf, .epub, .fb2, .cbz ou pasta) ou inicia normalmente."""
    if raw_path:
        target = Path(raw_path).expanduser().resolve()
        if target.is_file() and target.suffix.lower() in SUPPORTED_CLI_SUFFIXES:
            window.set_folder(target.parent)
            window.open_note(target, focus=True)
            return
        if target.is_dir():
            window.set_folder(target)
            return
    window.start()
    if hasattr(window, "maybe_show_onboarding"):
        window.maybe_show_onboarding(interactive=True)


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_arg_parser()
    parsed, qt_extra = parser.parse_known_args(args_list)

    if parsed.install_desktop:
        return install_desktop_entry()
    if parsed.uninstall_desktop:
        return uninstall_desktop_entry()

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressTabletEvents, False)
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressHighFrequencyEvents, False)
    QCoreApplication.setOrganizationName(ORG_NAME)
    QCoreApplication.setApplicationName(APP_SETTINGS_NAME)
    QCoreApplication.setApplicationVersion(__version__)
    migrate_legacy_settings()

    app = QApplication([sys.argv[0], *qt_extra])
    app.setApplicationDisplayName(__app_name__)
    app.setDesktopFileName("kuro-notes")
    app.setStyle("Fusion")
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    from .theme import create_ui_font, load_bundled_fonts
    from .window import MainWindow

    load_bundled_fonts()
    app.setFont(create_ui_font(10.0))

    window = MainWindow()
    window.show()

    QTimer.singleShot(0, lambda: open_startup_target(window, parsed.path))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
