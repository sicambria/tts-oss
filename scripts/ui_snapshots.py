#!/usr/bin/env python3
"""Render every window in every theme to PNG so UI changes can be reviewed by eye.

Runs the real Tk widgets (no synthesis, no network) on a virtual display:

    xvfb-run -a -s "-screen 0 1440x900x24" .venv/bin/python -m scripts.ui_snapshots OUT_DIR

Settings are redirected to a temporary file, so your own preferences stay untouched.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from tkinter import Tk

from PIL import ImageGrab

import app as app_module
from dubbing.ui_wizard import DubbingWizard

MENU_BAR_HEIGHT = 32
SAMPLE_TEXT = (
    "The lighthouse keeper opened the window and listened.\n\n"
    "Far below, the tide was turning. Őrült tűző nap, árvíztűrő tükörfúrógép — accents should render cleanly.\n"
)


def capture(widget, path: Path) -> None:
    for _ in range(5):
        widget.update_idletasks()
        widget.update()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    if isinstance(widget, Tk):
        y -= MENU_BAR_HEIGHT
    box = (x, y, x + widget.winfo_width(), widget.winfo_rooty() + widget.winfo_height())
    ImageGrab.grab(bbox=box, xdisplay=widget.winfo_screen()).save(path)
    print(path)


def snapshot_theme(theme: str, out: Path, size: str) -> None:
    settings = app_module.normalize_app_settings({"ui": {"theme": theme}})
    app_module.save_app_settings(settings)
    root = Tk()
    app = app_module.App(root)
    root.geometry(size + f"+0+{MENU_BAR_HEIGHT}")
    capture(root, out / f"{theme}-main-empty.png")
    app.text.insert("1.0", SAMPLE_TEXT)
    capture(root, out / f"{theme}-main-text.png")
    app._toggle_log()
    root.geometry(f"900x680+0+{MENU_BAR_HEIGHT}")
    capture(root, out / f"{theme}-main-small.png")
    app._toggle_log()
    windows = {
        "voices": app_module.PiperVoiceWizard,
        "documents": app_module.DocumentToAudioWizard,
        "learning": app_module.LanguageLearningWizard,
        "settings": app_module.SettingsDialog,
        "dubbing": DubbingWizard,
    }
    # The voice catalogue would otherwise be fetched from the network.
    app_module.PiperVoiceWizard.load_catalog = lambda self: None
    for name, factory in windows.items():
        dialog = factory(app)
        window = dialog.window
        if name == "voices":  # what someone sees offline: the voices they already have
            dialog._on_catalog_failed("no connection")
        window.lift()
        capture(window, out / f"{theme}-{name}.png")
        notebook = find_notebook(window)
        if notebook is not None:
            for index, tab in enumerate(notebook.tabs()[1:], start=1):
                notebook.select(tab)
                capture(window, out / f"{theme}-{name}-tab{index}.png")
        window.destroy()
    root.destroy()


def find_notebook(widget):
    if widget.winfo_class() == "TNotebook":
        return widget
    return next(filter(None, map(find_notebook, widget.winfo_children())), None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--themes", nargs="+", default=["light", "dark", "high_contrast"])
    parser.add_argument("--size", default="1280x800", help="main window size, WIDTHxHEIGHT")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        app_module.APP_SETTINGS_PATH = Path(tmp) / "settings.json"
        # A neutral folder keeps personal paths out of shared screenshots.
        app_module.DEFAULT_PATHS_SETTINGS["output_folder"] = "/home/you/Music"
        app_module.get_default_music_folder = lambda: Path("/home/you/Music")
        for theme in args.themes:
            snapshot_theme(theme, args.out, args.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
