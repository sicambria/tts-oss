from __future__ import annotations

import importlib.util
import json
import locale
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import warnings
import webbrowser
from collections.abc import Collection
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import replace
from enum import Enum
from pathlib import Path
from typing import Callable
from urllib.parse import quote
from urllib.request import urlopen

import imageio_ffmpeg
import numpy as np

os.environ.setdefault("FFMPEG_BINARY", imageio_ffmpeg.get_ffmpeg_exe())
warnings.filterwarnings(
    "ignore",
    message="Couldn't find ffmpeg or avconv - defaulting to ffmpeg, but may not work",
    category=RuntimeWarning,
)
from tkinter import END
from tkinter import BooleanVar
from tkinter import DoubleVar
from tkinter import Menu
from tkinter import PhotoImage
from tkinter import StringVar
from tkinter import TclError
from tkinter import Text
from tkinter import Tk
from tkinter import Toplevel
from tkinter import filedialog
from tkinter import messagebox
from tkinter import ttk

from pydub import AudioSegment
from pydub.exceptions import CouldntEncodeError

from dubbing import proc
from ui_icons import icon_png

MODEL_NAME = "tts_models/multilingual/multi-dataset/xtts_v2"
DEFAULT_SPEAKER = "Ana Florence"
REPOSITORY_URL = "https://github.com/sicambria/tts-oss"
ENGINE_AUTO = "Auto"
ENGINE_PIPER = "Piper"
ENGINE_XTTS = "XTTS v2"
ENGINE_POCKET = "Pocket TTS"
POCKET_DEFAULT_VOICE = "alba"
POCKET_VOICE_DIR = Path.cwd() / "voices" / "pocket"
LANGUAGE_PRACTICE_MODULE_DIR = Path(__file__).resolve().parent / "modules" / "language-practice"
# XTTS v2 built-in speakers. These are the exact keys of the speakers_xtts.pth file
# that ships with the model; any other spelling is unknown to it.
XTTS_BUILTIN_SPEAKERS = [
    "Ana Florence",
    "Aaron Dreschner",
    "Abrahan Mack",
    "Adde Michal",
    "Alexandra Hisakawa",
    "Alison Dietlinde",
    "Alma María",
    "Andrew Chipper",
    "Annmarie Nele",
    "Asya Anara",
    "Badr Odhiambo",
    "Baldur Sanjin",
    "Barbora MacLean",
    "Brenda Stern",
    "Camilla Holmström",
    "Chandra MacFarland",
    "Claribel Dervla",
    "Craig Gutsy",
    "Daisy Studious",
    "Damien Black",
    "Damjan Chapman",
    "Dionisio Schuyler",
    "Eugenio Mataracı",
    "Ferran Simen",
    "Filip Traverse",
    "Gilberto Mathias",
    "Gitta Nikolina",
    "Gracie Wise",
    "Henriette Usha",
    "Ige Behringer",
    "Ilkin Urbano",
    "Kazuhiko Atallah",
    "Kumar Dahl",
    "Lidiya Szekeres",
    "Lilya Stainthorpe",
    "Ludvig Milivoj",
    "Luis Moray",
    "Maja Ruoho",
    "Marcos Rudaski",
    "Narelle Moon",
    "Nova Hogarth",
    "Rosemary Okafor",
    "Royston Min",
    "Sofia Hellen",
    "Suad Qasim",
    "Szofi Granger",
    "Tammie Ema",
    "Tammy Grit",
    "Tanja Adelina",
    "Torcull Diarmuid",
    "Uta Obando",
    "Viktor Eka",
    "Viktor Menelaos",
    "Vjollca Johnnie",
    "Wulf Carlevaro",
    "Xavier Hayasaka",
    "Zacharie Aimilios",
    "Zofija Kendrick",
]
POCKET_LANG_MAP: dict[str, str] = {
    "en": "english",
    "fr": "french",
    "de": "german",
    "pt": "portuguese",
    "it": "italian",
    "es": "spanish",
}
# --- Language / engine capability registry ---
# Human-readable names, ordered as we want them to appear in the Language menu.
# Covers every language any engine speaks (XTTS is the widest — see below).
LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "hu": "Hungarian",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "es": "Spanish",
    "pl": "Polish",
    "tr": "Turkish",
    "ru": "Russian",
    "nl": "Dutch",
    "cs": "Czech",
    "ar": "Arabic",
    "zh-cn": "Chinese",
    "ko": "Korean",
    "ja": "Japanese",
    "hi": "Hindi",
}

# Languages each neural engine can speak. Piper is intentionally absent here:
# its language coverage is derived at runtime from the installed voice models
# (see piper_languages()), because the user can download more via the wizard.
# XTTS_LANGUAGES is transcribed from the Coqui XTTS v2 model config
# (TTS.tts.configs.xtts_config.XttsConfig.languages) — the full 17-language set.
XTTS_LANGUAGES: list[str] = [
    "en", "es", "fr", "de", "it", "pt", "pl", "tr", "ru",
    "nl", "cs", "ar", "zh-cn", "hu", "ko", "ja", "hi",
]
POCKET_LANGUAGES: list[str] = list(POCKET_LANG_MAP.keys())

# Pocket TTS ships these named voices (kyutai-labs/pocket-tts). Hardcoded so the
# UI can offer a dropdown without triggering the heavy pocket_tts import.
POCKET_PREDEFINED_VOICES: list[str] = [
    "alba", "anna", "vera", "eve", "mary", "jane",
    "fantine", "cosette", "eponine", "azelma",
    "jean", "marius", "javert", "charles", "paul", "george", "michael",
    "bill_boerst", "peter_yearsley", "stuart_bell", "caro_davy",
    "giovanni", "lola", "juergen", "rafael", "estelle",
]
POCKET_DEFAULT_VOICE_FOR_LANG: dict[str, str] = {
    "en": "alba",
    "fr": "estelle",
    "de": "juergen",
    "pt": "rafael",
    "it": "giovanni",
    "es": "lola",
}

# One-line "what can this engine do" text, surfaced under the selectors so the
# user can make an informed choice rather than guessing.
ENGINE_SUMMARIES: dict[str, str] = {
    ENGINE_AUTO: (
        "Picks an engine for you: a reference recording is cloned with XTTS, "
        "otherwise your local Piper voice speaks."
    ),
    ENGINE_PIPER: (
        "Fast and fully offline. Speaks every language you have a voice for; "
        "add more with the + button. No voice cloning."
    ),
    ENGINE_XTTS: (
        f"Highest quality, up to {len(XTTS_LANGUAGES)} languages. Pick a built-in speaker, or clone a "
        "voice from a recording. Large download, slower on CPU."
    ),
    ENGINE_POCKET: (
        f"Lightweight neural voices for {len(POCKET_LANGUAGES)} languages. Pick a built-in "
        "voice, or clone one from a recording."
    ),
}

# Rough CPU-only performance reference (benchmarked in scripts/benchmark_tts.py
# on a ~500-word page, desktop CPU, no GPU). Rounded to order of magnitude on
# purpose — these are guide figures, not guarantees; GPU numbers differ a lot.
ENGINE_PERF_REFERENCE: dict[str, str] = {
    ENGINE_PIPER: (
        "Piper — fastest by far.\n"
        "• ≈30× realtime (a ~3 min page in seconds)\n"
        "• uses several CPU cores at once\n"
        "• ≈0.5 GB RAM · loads in ~1 s"
    ),
    ENGINE_XTTS: (
        "XTTS v2 — slowest on CPU.\n"
        "• ≈3× slower than realtime (a ~3 min page takes ~10 min)\n"
        "• mostly one CPU core\n"
        "• ≈15 GB RAM · loads in ~20 s"
    ),
    ENGINE_POCKET: (
        "Pocket TTS — the middle ground.\n"
        "• ≈3× realtime (a ~3 min page in ~1 min)\n"
        "• mostly one CPU core\n"
        "• ≈1 GB RAM · loads in ~3 s"
    ),
}
PIPER_VOICE_DIR = Path.cwd() / "voices" / "piper"
APP_SETTINGS_PATH = Path.cwd() / "settings.json"
PIPER_VOICES_JSON_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json?download=true"
PIPER_VOICE_OPTIONS = {
    "Hungarian | Anna | medium": {
        "code": "hu_HU-anna-medium",
        "xtts_language": "hu",
    },
    "English US | Lessac | medium": {
        "code": "en_US-lessac-medium",
        "xtts_language": "en",
    },
    "English GB | Alan | medium": {
        "code": "en_GB-alan-medium",
        "xtts_language": "en",
    },
}
DEFAULT_PIPER_VOICE_LABEL = "Hungarian | Anna | medium"
PREVIEW_OUTPUT_PATH = Path.cwd() / "output" / "read-aloud-preview.mp3"
PAUSE_MS = 300
MAX_CHARS_PER_CHUNK = 280
READ_ALOUD_LINE_TAG = "read_aloud_line"
SUPPORTED_OUTPUT_FORMATS = {
    ".mp3": "MP3",
    ".ogg": "OGG",
    ".wav": "WAV",
}
MP3_QUALITY_PRESETS = {
    "8 kbps (smallest)": {"bitrate": "8k"},
    "16 kbps": {"bitrate": "16k"},
    "24 kbps": {"bitrate": "24k"},
    "32 kbps": {"bitrate": "32k"},
    "48 kbps": {"bitrate": "48k"},
    "64 kbps": {"bitrate": "64k"},
    "128 kbps": {"bitrate": "128k"},
    "192 kbps (recommended)": {"bitrate": "192k"},
    "256 kbps": {"bitrate": "256k"},
    "320 kbps": {"bitrate": "320k"},
}
OGG_QUALITY_PRESETS = {
    "Low (q1)": {"quality_params": ["-q:a", "1"]},
    "Medium (q3)": {"quality_params": ["-q:a", "3"]},
    "High (q5)": {"quality_params": ["-q:a", "5"]},
    "Very High (q8)": {"quality_params": ["-q:a", "8"]},
    "Maximum (q10)": {"quality_params": ["-q:a", "10"]},
}
MAX_MERGE_CHUNKS = 500
PREVIEW_FILE_GLOB = "read-aloud-preview-*.wav"
MIN_CHAPTER_WORDS = 30

CEFR_PRESETS: dict[str, dict[str, object]] = {
    "A1": {"level": 0, "count": 10, "max_length": 60, "plural_chance": 0.0},
    "A2": {"level": 1, "count": 15, "max_length": 80, "plural_chance": 0.3},
    "B1": {"level": 2, "count": 20, "max_length": 100, "plural_chance": 0.4},
    "B2": {"level": 3, "count": 25, "max_length": 120, "plural_chance": 0.5},
}

DEFAULT_LANG_LEARNING_SETTINGS: dict[str, object] = {
    "preset": "A2",
    "language": "pt",
    "level": 1,
    "count": 15,
    "max_length": 80,
    "plural_chance": 0.3,
    "seed": None,
    "top_n": None,
    "base_word": None,
    "base_word_count": 10,
    "base_template": None,
    "vary_role": None,
    "vary_words": None,
    "pair_pause_ms": 2000,
    "repeat_target_sentence": False,
}

HEADING_PATTERNS: list[tuple[str, int]] = [
    (r'(?m)^\s*(?:Chapter|CHAPTER)\s+(\d+|[IVXLCDM]+)\b', 1),
    (r'(?m)^\s*(\d+)\.\s+(?:[A-Z][\w\s]{3,})$', 1),
    (r'(?m)^\s*(?:Part|PART)\s+(\d+|[IVXLCDM]+)\b', 1),
    (r'(?m)^\s*(?:Section|SECTION)\s+(\d+)\b', 2),
    (r'(?m)^\s*[IVXLCDM]+\.\s', 1),
]
FONT_BODY = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
FONT_MONO = "Consolas" if sys.platform == "win32" else "Liberation Mono"


def make_playback_icon(master, kind: str, color: str | None = None) -> PhotoImage:
    """Draw a small control icon without relying on platform font glyphs."""
    # Tk reports pixels per point; 96 dpi is 4/3. Grow icons with the text on dense displays.
    scale = max(1.0, float(master.tk.call("tk", "scaling")) * 72 / 96)
    return PhotoImage(master=master, data=icon_png(kind, color or ACCENT, round(16 * scale)))


def set_button_icon(button, kind: str, *, on_accent: bool = False) -> None:
    """Give a button a themed icon with a clear disabled look; retheme_widgets() keeps it current."""
    colors = THEMES[CURRENT_THEME]
    normal = make_playback_icon(button, kind, colors["on_accent"] if on_accent else colors["accent"])
    disabled = make_playback_icon(button, kind, colors["disabled_fg"])
    button._themed_icon = (kind, on_accent)
    button._themed_icon_images = (normal, disabled)  # ttk keeps no reference of its own
    button.configure(image=(normal, "disabled", disabled))


def icon_button(master, kind: str, **options) -> ttk.Button:
    """A button with a themed icon beside its text; accent buttons get the on-accent colour."""
    button = ttk.Button(master, compound="left", **options)
    set_button_icon(button, kind, on_accent=options.get("style") == "Accent.TButton")
    return button


def space_form_labels(form) -> None:
    """Keep a clear gap between each label in a grid form and the field after it."""
    for child in form.winfo_children():
        if child.winfo_class() == "TLabel" and child.winfo_manager() == "grid":
            child.grid_configure(padx=(0, 12))


def add_tooltip(widget, text: str) -> None:
    """Describe a control on hover and on keyboard focus."""
    popup: Toplevel | None = None

    def show(_event=None) -> None:
        nonlocal popup
        if popup is not None:
            return
        popup = Toplevel(widget)
        popup.wm_overrideredirect(True)
        popup.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 4}")
        ttk.Label(popup, text=text, padding=(8, 4), style="Tooltip.TLabel").pack()

    def hide(_event=None) -> None:
        nonlocal popup
        if popup is not None:
            popup.destroy()
            popup = None

    for event in ("<Enter>", "<FocusIn>"):
        widget.bind(event, show, add="+")
    for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Destroy>"):
        widget.bind(event, hide, add="+")


def set_initial_window_geometry(
    window: Tk | Toplevel,
    *,
    width_fraction: float,
    height_fraction: float,
    min_width: int,
    min_height: int,
) -> None:
    """Size a window generously while keeping it within the current display."""
    screen_width = window.winfo_screenwidth()
    screen_height = window.winfo_screenheight()
    max_width = max(1, screen_width - 32)
    max_height = max(1, screen_height - 64)
    width = min(max_width, max(min_width, round(screen_width * width_fraction)))
    height = min(max_height, max(min_height, round(screen_height * height_fraction)))
    x = max(0, (screen_width - width) // 2)
    y = max(0, (screen_height - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")
    window.minsize(min(min_width, width), min(min_height, height))


def _prepare_message_parent(parent: Tk | Toplevel) -> Tk | Toplevel:
    """Make a message box's owner visible and temporarily frontmost."""
    parent.deiconify()
    parent.lift()
    parent.attributes("-topmost", True)
    parent.update_idletasks()
    return parent


def show_info(parent: Tk | Toplevel, title: str, message: str) -> str:
    owner = _prepare_message_parent(parent)
    try:
        return messagebox.showinfo(title, message, parent=owner)
    finally:
        owner.attributes("-topmost", False)


def show_error(parent: Tk | Toplevel, title: str, message: str) -> str:
    owner = _prepare_message_parent(parent)
    try:
        return messagebox.showerror(title, message, parent=owner)
    finally:
        owner.attributes("-topmost", False)


def ask_yes_no(parent: Tk | Toplevel, title: str, message: str) -> bool:
    owner = _prepare_message_parent(parent)
    try:
        return bool(messagebox.askyesno(title, message, parent=owner))
    finally:
        owner.attributes("-topmost", False)


def _prepare_file_parent(parent: Tk | Toplevel) -> Tk | Toplevel:
    """Make a file dialog's owner visible and temporarily frontmost.

    Native file dialogs open as children of ``parent`` — without this they can
    land below another Toplevel (e.g. a wizard) where the user never sees them.
    Mirrors :func:`_prepare_message_parent`.
    """
    try:
        parent.deiconify()
    except TclError:
        pass
    try:
        parent.lift()
    except TclError:
        pass
    try:
        parent.attributes("-topmost", True)
    except TclError:
        pass
    try:
        parent.update_idletasks()
    except TclError:
        pass
    return parent


def _restore_file_parent(parent: Tk | Toplevel) -> None:
    try:
        parent.attributes("-topmost", False)
    except TclError:
        pass
    try:
        parent.lift()
    except TclError:
        pass


def ask_open_file_top(parent: Tk | Toplevel, **kwargs) -> str:
    """askopenfilename that always opens above every app window."""
    owner = _prepare_file_parent(parent)
    try:
        return filedialog.askopenfilename(parent=owner, **kwargs)
    finally:
        _restore_file_parent(owner)


def ask_open_files_top(parent: Tk | Toplevel, **kwargs) -> tuple[str, ...]:
    """askopenfilenames that always opens above every app window."""
    owner = _prepare_file_parent(parent)
    try:
        return filedialog.askopenfilenames(parent=owner, **kwargs)
    finally:
        _restore_file_parent(owner)


def ask_save_file_top(parent: Tk | Toplevel, **kwargs) -> str:
    """asksaveasfilename that always opens above every app window."""
    owner = _prepare_file_parent(parent)
    try:
        return filedialog.asksaveasfilename(parent=owner, **kwargs)
    finally:
        _restore_file_parent(owner)


def ask_directory_top(parent: Tk | Toplevel, **kwargs) -> str:
    """askdirectory that always opens above every app window."""
    owner = _prepare_file_parent(parent)
    try:
        return filedialog.askdirectory(parent=owner, **kwargs)
    finally:
        _restore_file_parent(owner)


def sanitize_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', '_', name).strip().rstrip('.')


TEXT_PLACEHOLDER = "Type or paste text here, then choose Generate audio or Read aloud."

# Every pair that carries text meets WCAG AA (4.5:1); icons, field borders and focus
# rings meet 3:1. tests/test_theme.py checks this for each theme.
THEMES: dict[str, dict[str, str]] = {
    "light": {
        "surface_bg": "#f5f7fb",
        "card_bg": "#ffffff",
        "accent": "#2563eb",
        "accent_active": "#1d4ed8",
        "accent_fill": "#2563eb",
        "on_accent": "#ffffff",
        "muted_text": "#52607a",
        "disabled_fg": "#6b7588",
        "text_bg": "#ffffff",
        "text_border": "#d7deea",
        "groove": "#d7deea",
        "field_border": "#7b859a",
        "select_bg": "#c7dbff",
        "log_bg": "#eef2ff",
        "log_fg": "#172554",
        "read_aloud_highlight": "#ffe58a",
        "header_fg": "#101828",
        "label_fg": "#0f172a",
        "button_bg": "#ffffff",
        "button_fg": "#0f172a",
        "button_active_bg": "#e6ecfb",
        "error_fg": "#b91c1c",
        "error_bg": "#fff1f2",
        "notebook_tab_bg": "#e9edf6",
        "notebook_tab_fg": "#0f172a",
        "notebook_tab_selected_bg": "#ffffff",
        "notebook_tab_selected_fg": "#1d4ed8",
    },
    "dark": {
        "surface_bg": "#181a20",
        "card_bg": "#22252d",
        "accent": "#6ea8fe",
        "accent_active": "#1d4ed8",
        "accent_fill": "#2563eb",
        "on_accent": "#ffffff",
        "muted_text": "#a3abb9",
        "disabled_fg": "#8b93a3",
        "text_bg": "#1d2027",
        "text_border": "#363b47",
        "groove": "#363b47",
        "field_border": "#7a8394",
        "select_bg": "#2f4f86",
        "log_bg": "#121419",
        "log_fg": "#dfe3ea",
        "read_aloud_highlight": "#5a4300",
        "header_fg": "#f3f5f9",
        "label_fg": "#e6e8ee",
        "button_bg": "#2a2e38",
        "button_fg": "#e6e8ee",
        "button_active_bg": "#373d4a",
        "error_fg": "#fca5a5",
        "error_bg": "#46191d",
        "notebook_tab_bg": "#22252d",
        "notebook_tab_fg": "#e6e8ee",
        "notebook_tab_selected_bg": "#181a20",
        "notebook_tab_selected_fg": "#8dbbff",
    },
    "high_contrast": {
        "surface_bg": "#ffffff",
        "card_bg": "#ffffff",
        "accent": "#0037a6",
        "accent_active": "#001f61",
        "accent_fill": "#0037a6",
        "on_accent": "#ffffff",
        "muted_text": "#1f2937",
        "disabled_fg": "#4b5563",
        "text_bg": "#ffffff",
        "text_border": "#111827",
        "groove": "#c9ced6",
        "field_border": "#000000",
        "select_bg": "#ffe600",
        "log_bg": "#ffffff",
        "log_fg": "#000000",
        "read_aloud_highlight": "#fff176",
        "header_fg": "#000000",
        "label_fg": "#000000",
        "button_bg": "#ffffff",
        "button_fg": "#000000",
        "button_active_bg": "#dbeafe",
        "error_fg": "#9b0000",
        "error_bg": "#ffffff",
        "notebook_tab_bg": "#ffffff",
        "notebook_tab_fg": "#000000",
        "notebook_tab_selected_bg": "#0037a6",
        "notebook_tab_selected_fg": "#ffffff",
    },
}

CURRENT_THEME = "light"
SURFACE_BG = THEMES["light"]["surface_bg"]
CARD_BG = THEMES["light"]["card_bg"]
ACCENT = THEMES["light"]["accent"]
ACCENT_ACTIVE = THEMES["light"]["accent_active"]
MUTED_TEXT = THEMES["light"]["muted_text"]
TEXT_BG = THEMES["light"]["text_bg"]
TEXT_BORDER = THEMES["light"]["text_border"]
READ_ALOUD_HIGHLIGHT = THEMES["light"]["read_aloud_highlight"]


def resolve_theme(theme_name: str) -> str:
    if theme_name != "system":
        return theme_name
    try:
        if sys.platform == "win32":
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            winreg.CloseKey(key)
            return "light" if value == 1 else "dark"
        elif sys.platform == "darwin":
            result = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True)
            return "dark" if "Dark" in result.stdout else "light"
        else:
            gtk_theme = os.environ.get("GTK_THEME", "").lower()
            if "dark" in gtk_theme:
                return "dark"
            return "light"
    except Exception:
        return "light"


def apply_theme(theme_key: str, root: Tk | None = None) -> None:
    global SURFACE_BG, CARD_BG, ACCENT, ACCENT_ACTIVE, MUTED_TEXT, TEXT_BG, TEXT_BORDER, READ_ALOUD_HIGHLIGHT
    global CURRENT_THEME
    colors = THEMES[theme_key]
    SURFACE_BG = colors["surface_bg"]
    CARD_BG = colors["card_bg"]
    ACCENT = colors["accent"]
    ACCENT_ACTIVE = colors["accent_active"]
    MUTED_TEXT = colors["muted_text"]
    TEXT_BG = colors["text_bg"]
    TEXT_BORDER = colors["text_border"]
    READ_ALOUD_HIGHLIGHT = colors["read_aloud_highlight"]
    CURRENT_THEME = theme_key

    style = ttk.Style(root)
    if root is not None:
        _install_themed_elements(style, theme_key, root)
    _configure_ttk_styles(style, colors)
    if root is not None:
        _set_classic_widget_defaults(root, colors)
        root.configure(bg=SURFACE_BG)
        retheme_widgets(root)
        root.update_idletasks()


def _install_themed_elements(style: ttk.Style, theme_key: str, root: Tk) -> None:
    """Replace the bevelled checkbox, dropdown arrow, slider and scrollbar parts."""
    colors = THEMES[theme_key]
    check, arrow, knob = (f"{theme_key}.{part}" for part in ("Check.indicator", "Combobox.downarrow", "Scale.slider"))
    if check not in style.element_names():
        size = make_playback_icon(root, "check_off").width()
        images = {
            "off": make_playback_icon(root, "check_off", colors["field_border"]),
            "off_disabled": make_playback_icon(root, "check_off", colors["disabled_fg"]),
            "on": PhotoImage(master=root, data=icon_png("check_on", colors["accent_fill"], size, colors["on_accent"])),
            "on_disabled": PhotoImage(
                master=root, data=icon_png("check_on", colors["disabled_fg"], size, colors["surface_bg"])
            ),
            "arrow": make_playback_icon(root, "chevron_down", colors["label_fg"]),
            "arrow_disabled": make_playback_icon(root, "chevron_down", colors["disabled_fg"]),
            "knob": make_playback_icon(root, "knob", colors["accent"]),
            "knob_disabled": make_playback_icon(root, "knob", colors["disabled_fg"]),
        }
        # Tk images vanish when Python forgets them, so they live as long as the window.
        root.__dict__.setdefault("_theme_images", {})[theme_key] = images
        style.element_create(
            check, "image", images["off"],
            ("disabled", "selected", images["on_disabled"]),
            ("disabled", images["off_disabled"]),
            ("selected", images["on"]),
            width=size + 6, sticky="w",
        )
        style.element_create(
            arrow, "image", images["arrow"], ("disabled", images["arrow_disabled"]), width=size, sticky=""
        )
        style.element_create(knob, "image", images["knob"], ("disabled", images["knob_disabled"]), sticky="")
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        (check, {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [("Checkbutton.label", {"sticky": "nswe"})]}),
    ]})])
    # clam's own Combobox.field leaves the right edge open for its arrow button.
    style.layout("TCombobox", [("Entry.field", {"sticky": "nswe", "children": [
        ("Combobox.padding", {"expand": "1", "sticky": "nswe", "children": [
            (arrow, {"side": "right", "sticky": ""}),
            ("Combobox.textarea", {"sticky": "nswe"}),
        ]}),
    ]})])
    style.layout("Horizontal.TScale", [("Horizontal.Scale.trough", {"sticky": "we", "children": [
        (knob, {"side": "left", "sticky": ""}),
    ]})])
    for orient, sticky in (("Vertical", "ns"), ("Horizontal", "we")):
        style.layout(f"{orient}.TScrollbar", [(f"{orient}.Scrollbar.trough", {"sticky": sticky, "children": [
            (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
        ]})])


def _configure_ttk_styles(style: ttk.Style, colors: dict[str, str]) -> None:
    surface, label, border = colors["surface_bg"], colors["label_fg"], colors["field_border"]
    accent, disabled = colors["accent"], colors["disabled_fg"]
    # Flat look: clam draws its bevel from lightcolor/darkcolor.
    style.configure(
        ".", background=surface, foreground=label, font=(FONT_BODY, 10), bordercolor=colors["text_border"],
        lightcolor=surface, darkcolor=surface, troughcolor=colors["text_border"], focuscolor=accent,
        selectbackground=colors["select_bg"], selectforeground=label, insertcolor=accent,
    )
    style.map(".", foreground=[("disabled", disabled)])

    for name in ("TFrame", "Toolbar.TFrame", "Sidebar.TFrame", "TLabel", "TCheckbutton"):
        style.configure(name, background=surface)
    style.configure("Header.TLabel", foreground=colors["header_fg"], font=(FONT_BODY, 14, "bold"))
    style.configure("Title.TLabel", foreground=colors["header_fg"], font=(FONT_BODY, 14, "bold"))
    style.configure("Field.TLabel", foreground=colors["muted_text"], font=(FONT_BODY, 9))
    style.configure("Hint.TLabel", foreground=colors["muted_text"], font=(FONT_BODY, 9))
    style.configure("Placeholder.TLabel", background=colors["text_bg"], foreground=colors["muted_text"])
    style.configure("ValidationError.TLabel", foreground=colors["error_fg"], font=(FONT_BODY, 9))
    style.configure(
        "Tooltip.TLabel", background=colors["label_fg"], foreground=colors["surface_bg"], font=(FONT_BODY, 9)
    )
    style.configure("TLabelframe", background=surface, bordercolor=colors["text_border"], relief="solid")
    style.configure("TLabelframe.Label", background=surface, foreground=label, font=(FONT_BODY, 10, "bold"))
    style.configure("TSeparator", background=colors["text_border"])
    style.map("TCheckbutton", background=[("active", surface)])

    button = colors["button_bg"]
    style.configure(
        "TButton", padding=(12, 6), background=button, foreground=colors["button_fg"], bordercolor=border,
        lightcolor=button, darkcolor=button, anchor="center", width=-8,
    )
    hover = [("disabled", surface), ("pressed", colors["text_border"]), ("active", colors["button_active_bg"])]
    ring = [("focus", accent)]
    style.map(
        "TButton",
        background=hover,
        lightcolor=ring + hover,
        darkcolor=ring + hover,
        bordercolor=[("disabled", colors["text_border"]), ("focus", accent)],
        foreground=[("disabled", disabled)],
    )
    style.configure("Icon.TButton", padding=(7, 6), width=0)
    fill, fill_active, on_accent = colors["accent_fill"], colors["accent_active"], colors["on_accent"]
    style.configure(
        "Accent.TButton", background=fill, foreground=on_accent, bordercolor=fill, lightcolor=fill, darkcolor=fill,
        font=(FONT_BODY, 10, "bold"),
    )
    accent_hover = [("disabled", surface), ("active", fill_active)]
    style.map(
        "Accent.TButton",
        background=accent_hover,
        # The focus ring sits inside the filled button, so it uses the text colour.
        lightcolor=[("focus", on_accent)] + accent_hover,
        darkcolor=[("focus", on_accent)] + accent_hover,
        bordercolor=[("disabled", colors["text_border"]), ("active", fill_active)],
        foreground=[("disabled", disabled)],
    )

    field = colors["card_bg"]
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(
            name, fieldbackground=field, foreground=label, bordercolor=border, lightcolor=field, darkcolor=field,
            insertcolor=accent, padding=6,
        )
        style.map(
            name,
            fieldbackground=[("disabled", surface), ("readonly", field)],
            foreground=[("disabled", disabled)],
            bordercolor=[("disabled", colors["text_border"]), ("focus", accent)],
            lightcolor=[("focus", accent), ("disabled", surface)],
            darkcolor=[("focus", accent), ("disabled", surface)],
        )
    # A readonly dropdown would otherwise look like selected text after each choice.
    style.map(
        "TCombobox",
        selectbackground=[("readonly", field)],
        selectforeground=[("disabled", disabled), ("readonly", label)],
    )
    style.configure("Invalid.TEntry", fieldbackground=colors["error_bg"], bordercolor=colors["error_fg"])
    style.map("Invalid.TEntry", bordercolor=[("focus", colors["error_fg"])], lightcolor=[("focus", colors["error_fg"])])

    style.configure(
        "Treeview", background=field, fieldbackground=field, foreground=label, bordercolor=colors["text_border"],
        lightcolor=field, darkcolor=field, rowheight=28,
    )
    style.map(
        "Treeview", background=[("selected", fill)], foreground=[("disabled", disabled), ("selected", on_accent)]
    )
    style.configure(
        "Treeview.Heading", background=surface, foreground=colors["muted_text"], relief="flat", padding=(8, 6),
        font=(FONT_BODY, 9, "bold"), lightcolor=surface, darkcolor=surface, bordercolor=colors["text_border"],
    )
    style.map("Treeview.Heading", background=[("active", colors["button_active_bg"])])

    style.configure("TNotebook", background=surface, bordercolor=colors["text_border"], tabmargins=(0, 0, 0, 0))
    tab, tab_selected = colors["notebook_tab_bg"], colors["notebook_tab_selected_bg"]
    style.configure(
        "TNotebook.Tab", background=tab, foreground=colors["notebook_tab_fg"], padding=(14, 8),
        bordercolor=colors["text_border"], lightcolor=tab, darkcolor=tab,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", tab_selected)],
        lightcolor=[("selected", tab_selected)],
        foreground=[("selected", colors["notebook_tab_selected_fg"])],
        expand=[("selected", (0, 0, 0, 0))],
        padding=[("selected", (14, 8))],
    )

    style.configure(
        "TProgressbar", background=colors["accent"], troughcolor=colors["groove"], thickness=8,
        bordercolor=colors["text_border"], lightcolor=colors["accent"], darkcolor=colors["accent"],
    )
    style.configure("TScale", background=surface, troughcolor=colors["groove"], bordercolor=surface)
    for orient in ("Vertical", "Horizontal"):
        style.configure(
            f"{orient}.TScrollbar", background=border, troughcolor=surface, bordercolor=surface, lightcolor=border,
            darkcolor=border, gripcount=0, width=10, arrowsize=10,
        )
        style.map(
            f"{orient}.TScrollbar",
            background=[("disabled", surface), ("active", accent)],
            lightcolor=[("disabled", surface), ("active", accent)],
            darkcolor=[("disabled", surface), ("active", accent)],
        )


def _menu_options(colors: dict[str, str]) -> dict[str, object]:
    return {
        "background": colors["card_bg"], "foreground": colors["label_fg"],
        "activebackground": colors["accent_fill"], "activeforeground": colors["on_accent"],
        "disabledforeground": colors["disabled_fg"], "selectcolor": colors["accent"],
        "relief": "flat", "borderwidth": 1, "activeborderwidth": 0,
    }


def _text_options(colors: dict[str, str]) -> dict[str, object]:
    return {
        "background": colors["text_bg"], "foreground": colors["label_fg"], "insertbackground": colors["accent"],
        "selectbackground": colors["select_bg"], "selectforeground": colors["label_fg"],
        "highlightbackground": colors["field_border"], "highlightcolor": colors["accent"],
        "highlightthickness": 1, "relief": "flat", "borderwidth": 0,
    }


def _listbox_options(colors: dict[str, str]) -> dict[str, object]:
    return {
        "background": colors["card_bg"], "foreground": colors["label_fg"],
        "selectbackground": colors["accent_fill"], "selectforeground": colors["on_accent"],
    }


def _set_classic_widget_defaults(root: Tk, colors: dict[str, str]) -> None:
    """Theme non-ttk widgets created later: windows, menus, text boxes, dropdown lists."""
    root.option_add("*Toplevel.background", colors["surface_bg"])
    for pattern, options in (
        ("*Menu", _menu_options(colors)),
        ("*Text", _text_options(colors)),
        ("*TCombobox*Listbox", _listbox_options(colors)),
    ):
        names = {
            "activebackground": "activeBackground", "activeforeground": "activeForeground",
            "disabledforeground": "disabledForeground", "selectcolor": "selectColor", "borderwidth": "borderWidth",
            "activeborderwidth": "activeBorderWidth", "insertbackground": "insertBackground",
            "selectbackground": "selectBackground", "selectforeground": "selectForeground",
            "highlightbackground": "highlightBackground", "highlightcolor": "highlightColor",
            "highlightthickness": "highlightThickness",
        }
        for name, value in options.items():
            root.option_add(f"{pattern}.{names.get(name, name)}", value)


def retheme_widgets(widget) -> None:
    """Recolour existing non-ttk widgets and themed icons below ``widget`` after a theme change."""
    colors = THEMES[CURRENT_THEME]
    for child in widget.winfo_children():
        kind = child.winfo_class()
        if kind == "Toplevel":
            child.configure(background=colors["surface_bg"])
        elif kind == "Menu":
            child.configure(**_menu_options(colors))
        elif kind == "Text":
            child.configure(**_text_options(colors))
        elif kind == "TCombobox":
            popdown = child.tk.call("ttk::combobox::PopdownWindow", child)
            for name, value in _listbox_options(colors).items():
                child.tk.call(f"{popdown}.f.l", "configure", f"-{name}", value)
        if hasattr(child, "_themed_icon"):
            icon, on_accent = child._themed_icon
            set_button_icon(child, icon, on_accent=on_accent)
        retheme_widgets(child)


def sentence_split(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;:])\s+|\n{2,}", text.strip(), flags=re.MULTILINE)
    return [part.strip() for part in parts if part.strip()]


def split_long_piece(piece: str, max_chars: int) -> list[str]:
    if len(piece) <= max_chars:
        return [piece]

    chunks: list[str] = []
    clauses = re.split(r"(?<=[,])\s+|(?<=\))\s+", piece)
    current = ""
    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        candidate = f"{current} {clause}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = clause
        elif len(clause) > max_chars:
            words = clause.split()
            word_chunk = ""
            for word in words:
                word_candidate = f"{word_chunk} {word}".strip()
                if word_chunk and len(word_candidate) > max_chars:
                    chunks.append(word_chunk)
                    word_chunk = word
                else:
                    word_chunk = word_candidate
            if word_chunk:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(word_chunk)
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def chunk_text(text: str, max_chars: int = MAX_CHARS_PER_CHUNK) -> list[str]:
    sentences = sentence_split(text)
    if not sentences:
        return []

    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        for piece in split_long_piece(sentence, max_chars):
            candidate = f"{current} {piece}".strip()
            if current and len(candidate) > max_chars:
                chunks.append(current)
                current = piece
            else:
                current = candidate
    if current:
        chunks.append(current)
    return chunks


def sentence_synthesis_units(text: str, max_chars: int = MAX_CHARS_PER_CHUNK) -> list[str]:
    """Return sentence-sized synthesis units without merging neighboring sentences."""
    units: list[str] = []
    for sentence in sentence_split(text):
        units.extend(split_long_piece(sentence, max_chars))
    return units


@dataclass
class TextChunk:
    text: str
    start: int
    end: int


_ABBREVIATIONS = frozenset({"mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.", "etc.", "e.g.", "i.e."})
_CLOSING_QUOTES_OR_BRACKETS = "\"'”’)]}"


# Sentence and clause endings of scripts that are written without spaces.
_DENSE_SENTENCE_ENDS = "。！？｡"
_DENSE_CLAUSE_ENDS = "，、；："
_DENSE_SCRIPT = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _chunk_tokens(text: str, max_chars: int, start: int = 0) -> list[re.Match[str]]:
    """Words of ``text``, dividing Chinese and Japanese runs longer than ``max_chars``.

    Those scripts put no spaces between sentences, so a whole page can be one
    "word". Such runs break after a sentence, else a clause, else at the limit.
    """
    room = max(1, max_chars - 4)
    closing = re.escape(_CLOSING_QUOTES_OR_BRACKETS + "」』）")
    piece = re.compile(
        rf"[^{_DENSE_SENTENCE_ENDS}]{{1,{room}}}[{_DENSE_SENTENCE_ENDS}][{closing}]{{0,3}}"
        rf"|.{{1,{room}}}[{_DENSE_CLAUSE_ENDS}]"
        rf"|.{{1,{max_chars}}}"
    )
    tokens: list[re.Match[str]] = []
    for word in re.compile(r"\S+").finditer(text, start):
        if word.end() - word.start() <= max_chars or not _DENSE_SCRIPT.search(word.group()):
            tokens.append(word)
        else:
            tokens.extend(piece.finditer(text, word.start(), word.end()))
    return tokens


def find_word_start_offset(text: str, offset: int) -> int | None:
    clamped = max(0, min(offset, len(text)))
    for match in re.finditer(r"\S+", text):
        if match.start() <= clamped < match.end():
            # Without spaces there is no word start to go back to, so begin right here.
            return clamped if _DENSE_SCRIPT.search(match.group()) else match.start()
        if match.start() > clamped:
            return match.start()
    return None


def _ends_at_terminal_boundary(text: str, match: re.Match[str]) -> bool:
    if match.group().rstrip(_CLOSING_QUOTES_OR_BRACKETS + "」』）").endswith(tuple(_DENSE_SENTENCE_ENDS)):
        return True
    if match.end() < len(text) and not text[match.end()].isspace():
        return False

    token = match.group().rstrip(_CLOSING_QUOTES_OR_BRACKETS)
    if not token or token[-1] not in ".!?;:":
        return False
    if token[-1] != ".":
        return True

    lowered = token.lower()
    return lowered not in _ABBREVIATIONS and re.fullmatch(r"(?:[A-Za-z]\.){2,}", token) is None


def _ends_at_paragraph_boundary(text: str, match: re.Match[str]) -> bool:
    return re.match(r"[ \t]*\n[ \t]*\n", text[match.end() :]) is not None


def _ends_at_clause_boundary(text: str, match: re.Match[str]) -> bool:
    if match.end() < len(text) and not text[match.end()].isspace():
        return False
    return match.group().rstrip("\"'”’]}").endswith((",", ")"))


def _preferred_chunk_end(
    text: str,
    matches: list[re.Match[str]],
    start_index: int,
    fitting_end_index: int,
) -> int:
    for index in range(fitting_end_index, start_index - 1, -1):
        match = matches[index]
        if _ends_at_terminal_boundary(text, match) or _ends_at_paragraph_boundary(text, match):
            return index
    for index in range(fitting_end_index, start_index - 1, -1):
        if _ends_at_clause_boundary(text, matches[index]):
            return index
    return fitting_end_index


def chunk_text_with_offsets(
    text: str,
    max_chars: int = MAX_CHARS_PER_CHUNK,
    start_offset: int = 0,
) -> list[TextChunk]:
    effective_start = find_word_start_offset(text, start_offset)
    if effective_start is None:
        return []
    matches = _chunk_tokens(text, max_chars, effective_start)

    chunks: list[TextChunk] = []
    chunk_start_index = 0
    while chunk_start_index < len(matches):
        chunk_start = matches[chunk_start_index].start()
        fitting_end_index = chunk_start_index - 1

        for index in range(chunk_start_index, len(matches)):
            candidate = text[chunk_start : matches[index].end()].strip()
            if candidate and len(candidate) > max_chars:
                break
            fitting_end_index = index
        else:
            fitting_end_index = len(matches) - 1

        if fitting_end_index < chunk_start_index:
            chunk_end_index = chunk_start_index
        elif fitting_end_index == len(matches) - 1:
            chunk_end_index = fitting_end_index
        else:
            chunk_end_index = _preferred_chunk_end(text, matches, chunk_start_index, fitting_end_index)

        chunk_end = matches[chunk_end_index].end()
        chunk_text_value = text[chunk_start:chunk_end].strip()
        if chunk_text_value:
            chunks.append(TextChunk(text=chunk_text_value, start=chunk_start, end=chunk_end))
        chunk_start_index = chunk_end_index + 1
    return chunks


def describe_text_length(words: int, speed: float) -> str:
    """Word count and a rough listening time at about 150 spoken words a minute."""
    if words == 0:
        return ""
    minutes = words / (150 * max(speed, 0.1))
    length = "under a minute" if minutes < 1 else f"about {round(minutes)} min"
    return f"{words:,} word{'' if words == 1 else 's'} · {length} of audio"


def unique_output_path(path: Path, taken: Collection[Path] = ()) -> Path:
    """Return ``path``, or a numbered sibling when it exists on disk or in ``taken``.

    Automatic names go through here so finished audio is never silently replaced.
    """
    candidate = path
    number = 2
    while candidate in taken or candidate.exists():
        candidate = path.with_name(f"{path.stem}-{number}{path.suffix}")
        number += 1
    return candidate


def output_format_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_OUTPUT_FORMATS:
        allowed = ", ".join(SUPPORTED_OUTPUT_FORMATS)
        raise ValueError(f"Unsupported output format '{suffix or '(none)'}'. Choose one of: {allowed}.")
    return suffix[1:]


@contextmanager
def replacing_file(target: Path):
    """Yield a temporary sibling that becomes ``target`` only when the block succeeds.

    An interrupted or failed write therefore never damages a file already there.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".tts-{uuid.uuid4().hex}.part")
    try:
        yield partial
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def export_audio_segment(
    audio: AudioSegment,
    output_file: Path,
    bitrate: str | None = None,
    quality_params: list[str] | None = None,
) -> None:
    output_format = output_format_for_path(output_file)
    export_kwargs: dict[str, object] = {"format": output_format}

    # Common sample rates that don't need resampling
    common_rates = {8000, 16000, 22050, 24000, 44100, 48000}

    if quality_params is not None:
        export_kwargs["parameters"] = ["-ar", "44100"] + quality_params
    elif bitrate is not None:
        export_kwargs["bitrate"] = bitrate
        export_kwargs["parameters"] = ["-ar", str(mp3_sample_rate_for_bitrate(bitrate))]
    elif output_format in {"mp3", "ogg"}:
        export_kwargs["bitrate"] = "64k" if output_format == "mp3" else "192k"
        export_kwargs["parameters"] = ["-ar", "44100"]
    else:
        # WAV: use native sample rate if common, else 44100
        native_rate = audio.frame_rate
        target_rate = native_rate if native_rate in common_rates else 44100
        export_kwargs["parameters"] = ["-ar", str(target_rate)]

    with replacing_file(output_file) as partial:
        # pydub hands back the open file; close it so Windows allows the rename.
        audio.export(partial, **export_kwargs).close()


def export_wav_fallback(audio: AudioSegment, output_file: Path) -> None:
    """Write WAV using pure Python wave module as a fallback when ffmpeg is unavailable."""
    import wave

    with replacing_file(output_file) as partial:
        with wave.open(str(partial), "wb") as wf:
            wf.setnchannels(audio.channels)
            wf.setsampwidth(audio.sample_width)
            wf.setframerate(audio.frame_rate)
            wf.writeframes(audio.raw_data)


def export_audio_with_fallback(
    audio: AudioSegment,
    output_file: Path,
    bitrate: str | None = None,
    quality_params: list[str] | None = None,
) -> None:
    """Export audio with automatic WAV fallback if ffmpeg fails for MP3/OGG."""
    output_format = output_format_for_path(output_file)
    try:
        export_audio_segment(audio, output_file, bitrate, quality_params)
    except (CouldntEncodeError, OSError) as exc:
        if output_format not in {"mp3", "ogg"}:
            raise
        wav_path = unique_output_path(output_file.with_suffix(".wav"))
        export_wav_fallback(audio, wav_path)
        raise RuntimeError(
            f"The {output_format.upper()} file could not be created, so your audio was saved "
            f"as WAV instead: {wav_path}. (Details: {exc})"
        ) from exc


def mp3_sample_rate_for_bitrate(bitrate: str) -> int:
    """Use a supported low sample rate so low MP3 presets encode faithfully."""
    try:
        kbps = int(bitrate.removesuffix("k"))
    except ValueError:
        return 44100
    if kbps <= 8:
        return 8000
    if kbps <= 24:
        return 12000
    if kbps <= 32:
        return 16000
    return 44100


def audio_export_options(settings: dict, output_file: Path) -> dict[str, list[str] | str]:
    """Return the saved quality preset appropriate for an output file."""
    audio_settings = settings.get("audio", {}) if isinstance(settings, dict) else {}
    if output_file.suffix.lower() == ".mp3":
        label = audio_settings.get("mp3_quality", DEFAULT_AUDIO_SETTINGS["mp3_quality"])
        preset = MP3_QUALITY_PRESETS.get(str(label), MP3_QUALITY_PRESETS["64 kbps"])
        return {"bitrate": preset["bitrate"]}
    if output_file.suffix.lower() == ".ogg":
        label = audio_settings.get("ogg_quality", DEFAULT_AUDIO_SETTINGS["ogg_quality"])
        preset = OGG_QUALITY_PRESETS.get(str(label), OGG_QUALITY_PRESETS["High (q5)"])
        return {"quality_params": preset["quality_params"]}
    return {}


_HTML_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_HTML_BLOCKS = frozenset({
    "address", "article", "aside", "blockquote", "body", "caption", "dd", "details", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "header", "hr", "html", "li", "main", "nav",
    "ol", "p", "pre", "section", "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
})
_HTML_IGNORED = frozenset({"head", "script", "style", "template", "title"})
_HTML_LINE_BREAK = "\u2028"


def html_text_blocks(markup: bytes | str) -> list[tuple[int | None, str]]:
    """Return ``(heading level or None, text)`` for each block of an HTML page.

    Only block elements separate text, so inline markup such as ``H<b>e</b>llo``
    never breaks a word apart.
    """
    from bs4 import BeautifulSoup
    from bs4 import NavigableString
    from bs4 import Tag

    blocks: list[tuple[int | None, str]] = []
    pending: list[str] = []

    def flush(level: int | None = None) -> None:
        lines = (" ".join(line.split()) for line in "".join(pending).split(_HTML_LINE_BREAK))
        text = "\n".join(line for line in lines if line)
        pending.clear()
        if text:
            blocks.append((level, text))

    def walk(node: Tag, level: int | None) -> None:
        for child in node.children:
            if isinstance(child, Tag):
                if child.name in _HTML_IGNORED:
                    continue
                if child.name == "br":
                    pending.append(_HTML_LINE_BREAK)
                elif child.name in _HTML_HEADINGS or child.name in _HTML_BLOCKS:
                    flush(level)
                    child_level = _HTML_HEADINGS.get(child.name, level)
                    walk(child, child_level)
                    flush(child_level)
                else:
                    walk(child, level)
            elif type(child) is NavigableString:  # comments and doctypes are subclasses
                # split() below also splits on U+2028, so drop any that is in the source.
                pending.append(str(child).replace(_HTML_LINE_BREAK, " "))

    walk(BeautifulSoup(markup, "html.parser"), None)
    flush()
    return blocks


def chapters_from_blocks(
    blocks: list[tuple[int | None, str]], max_level: int | None
) -> list[tuple[str, str]]:
    """Group ordered text blocks into chapters, starting one at each heading up to ``max_level``."""
    chapters: list[tuple[str, str]] = []
    title = ""
    content: list[str] = []
    for level, text in blocks:
        if level is not None and (max_level is None or level <= max_level):
            heading = " ".join(text.split())
            if content:
                chapters.append((title, "\n\n".join(content)))
                title, content = heading, []
            else:  # headings in a row, such as "Part One" then "Chapter 1", belong together
                title = f"{title} / {heading}" if title else heading
        else:
            content.append(text)
    if content:
        chapters.append((title, "\n\n".join(content)))
    elif title and chapters:  # a closing heading with nothing after it, such as "The End"
        last_title, last_content = chapters[-1]
        chapters[-1] = (last_title, f"{last_content}\n\n{title}")
    return chapters


def decode_text(data: bytes) -> tuple[str, str]:
    """Return ``(text, encoding)`` for a plain text file, or raise ``ValueError`` if it is not text."""
    encodings = ("utf-8-sig", "cp1252", "latin-1")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    elif b"\0" in data:
        raise ValueError("This file does not contain plain text.")
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text.replace("\r\n", "\n").replace("\r", "\n"), encoding.removesuffix("-sig")
    raise ValueError("The text encoding of this file could not be recognised.")


def find_libreoffice() -> str | None:
    """LibreOffice's command, also where its Windows and macOS installers put it (not on PATH)."""
    found = shutil.which("libreoffice") or shutil.which("soffice")
    if found:
        return found
    candidates = [Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")]
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / "LibreOffice" / "program" / "soffice.exe")
    return next((str(path) for path in candidates if path.is_file()), None)


class DocumentExtractor:
    SUPPORTED = {
        ".pdf": "PDF",
        ".docx": "DOCX",
        ".doc": "DOC",
        ".odt": "ODT",
        ".rtf": "RTF",
        ".txt": "TXT",
        ".md": "Markdown",
        ".html": "HTML",
        ".htm": "HTML",
        ".epub": "EPUB",
        ".mobi": "MOBI",
        ".azw3": "AZW3",
        ".pptx": "PPTX",
        ".ppt": "PPT",
        ".odp": "ODP",
    }
    KINDLE = frozenset({".mobi", ".azw3"})
    SLIDES = frozenset({".pptx", ".ppt", ".odp"})  # read as PDF, one page per slide
    VIA_DOCX = frozenset({".doc", ".rtf"})
    VIA_HTML = frozenset({".html", ".htm", ".md"})

    @staticmethod
    def file_types() -> list[tuple[str, str]]:
        """File dialog filters: every format together, then each one."""
        patterns: dict[str, list[str]] = {}
        for ext, name in DocumentExtractor.SUPPORTED.items():
            patterns.setdefault(name, []).append(f"*{ext}")
        every = " ".join(f"*{ext}" for ext in DocumentExtractor.SUPPORTED)
        return [
            ("All supported documents", every),
            *((f"{name} files", " ".join(globs)) for name, globs in patterns.items()),
            ("All files", "*.*"),
        ]

    @staticmethod
    def _convert(filepath: Path, output_dir: Path, target: str) -> Path:
        """Convert a document to ``target`` ("pdf" or "docx") with LibreOffice or Calibre."""
        kind = filepath.suffix.lstrip(".").upper()
        expected = output_dir / f"{filepath.stem}.{target}"
        if filepath.suffix.lower() in DocumentExtractor.KINDLE | {".epub"}:
            tool, executable = "Calibre", shutil.which("ebook-convert")
            arguments = [str(filepath), str(expected)]
        else:
            tool, executable = "LibreOffice", find_libreoffice()
            with filepath.open("rb") as file:
                start = file.read(4096)
            # LibreOffice opens any bytes as text. Office files are OLE or ZIP; the rest have no NULs.
            if b"\0" in start and not start.startswith((b"\xd0\xcf\x11\xe0", b"PK\x03\x04", b"\xff\xfe", b"\xfe\xff")):
                raise RuntimeError(f"{filepath.name} is damaged or is not a {kind} document.")
            # Its own profile: with the user's, an open LibreOffice window would take over the job.
            arguments = [
                f"-env:UserInstallation={(output_dir / 'profile').as_uri()}",
                "--headless", "--convert-to", target, "--outdir", str(output_dir), str(filepath),
            ]
        if executable is None:
            raise RuntimeError(f"Reading this {kind} file needs {tool}, which was not found. Please install it and try again.")
        result = proc.run([executable, *arguments], timeout=180)
        if result.returncode != 0 or not expected.is_file():
            detail = result.stdout.strip()
            raise RuntimeError(f"{tool} could not convert {filepath.name}.{f' {detail}' if detail else ''}")
        return expected

    @staticmethod
    def _extract_rendered_pdf(filepath: Path, from_page: int | None, to_page: int | None, chapters: bool, min_level: str = "all"):
        with tempfile.TemporaryDirectory(prefix="tts-oss-pages-") as temp_dir:
            pdf_path = DocumentExtractor._convert(filepath.resolve(), Path(temp_dir), "pdf")
            if chapters:
                return DocumentExtractor._extract_pdf_chapters(pdf_path, min_level, from_page, to_page)
            return DocumentExtractor._extract_pdf(pdf_path, from_page, to_page)

    @staticmethod
    def _pdf_page_slice(
        total_pages: int, from_page: int | None, to_page: int | None
    ) -> tuple[int, int]:
        """Return a zero-based, end-exclusive PDF page slice after validating user input."""
        if from_page is not None and from_page < 1:
            raise ValueError("From page must be at least 1.")
        if to_page is not None and to_page < 1:
            raise ValueError("To page must be at least 1.")
        if from_page is not None and to_page is not None and from_page > to_page:
            raise ValueError("From page must not exceed To page.")
        if total_pages == 0:
            if from_page is not None or to_page is not None:
                raise ValueError("The PDF has no pages to select.")
            return 0, 0

        start_page = from_page or 1
        if start_page > total_pages:
            raise ValueError(f"From page {start_page} is beyond the {total_pages}-page PDF.")

        end_page = min(to_page, total_pages) if to_page is not None else total_pages
        return start_page - 1, end_page

    @staticmethod
    def extract_text(filepath: Path, from_page: int | None = None, to_page: int | None = None) -> str:
        suffix = filepath.suffix.lower()
        if suffix not in DocumentExtractor.SUPPORTED:
            raise ValueError(f"Unsupported document format: {suffix}")
        has_range = from_page is not None or to_page is not None
        if suffix in DocumentExtractor.SLIDES or (has_range and suffix != ".pdf"):
            return DocumentExtractor._extract_rendered_pdf(filepath, from_page, to_page, chapters=False)
        if suffix == ".docx":
            return DocumentExtractor._extract_docx(filepath)
        if suffix == ".odt":
            return DocumentExtractor._extract_odt(filepath)
        if suffix == ".pdf":
            return DocumentExtractor._extract_pdf(filepath, from_page=from_page, to_page=to_page)
        if suffix == ".epub":
            return DocumentExtractor._extract_epub(filepath)
        if suffix in DocumentExtractor.KINDLE:
            return DocumentExtractor._extract_mobi(filepath)
        if suffix == ".txt":
            return decode_text(filepath.read_bytes())[0]
        return "\n\n".join(text for _level, text in DocumentExtractor._converted_blocks(filepath))

    @staticmethod
    def _converted_blocks(filepath: Path) -> list[tuple[int | None, str]]:
        """Text blocks of the formats that are read as HTML or through a temporary DOCX."""
        suffix = filepath.suffix.lower()
        if suffix in DocumentExtractor.VIA_DOCX:
            import docx

            with tempfile.TemporaryDirectory(prefix="tts-oss-docx-") as temp_dir:
                converted = DocumentExtractor._convert(filepath.resolve(), Path(temp_dir), "docx")
                return DocumentExtractor._docx_blocks(docx.Document(str(converted)))
        if suffix == ".md":
            try:
                import markdown
            except ImportError:
                raise RuntimeError("markdown not installed. Run: pip install markdown")
            return html_text_blocks(markdown.markdown(decode_text(filepath.read_bytes())[0], extensions=["extra"]))
        return html_text_blocks(filepath.read_bytes())  # bytes, so the page's own charset is used

    @staticmethod
    def _extract_docx(filepath: Path) -> str:
        try:
            import docx
        except ImportError:
            raise RuntimeError("python-docx not installed. Run: pip install python-docx")
        blocks = DocumentExtractor._docx_blocks(docx.Document(str(filepath)))
        return "\n\n".join(text for _level, text in blocks)

    @staticmethod
    def _docx_blocks(container) -> list[tuple[int | None, str]]:
        """Paragraphs and table cells of a DOCX document (or cell), in reading order."""
        from docx.table import Table

        blocks: list[tuple[int | None, str]] = []
        for item in container.iter_inner_content():
            if isinstance(item, Table):
                seen = set()
                for row in item.rows:
                    for cell in row.cells:
                        if cell._tc not in seen:  # merged cells are reported once per column
                            seen.add(cell._tc)
                            blocks.extend(DocumentExtractor._docx_blocks(cell))
            else:
                text = item.text.strip()
                if text:
                    style_name = item.style.name if item.style else ""
                    blocks.append((DocumentExtractor._heading_level_from_style(style_name), text))
        return blocks

    @staticmethod
    def _extract_odt(filepath: Path) -> str:
        return "\n\n".join(text for _level, text in DocumentExtractor._odt_blocks(filepath))

    @staticmethod
    def _odt_blocks(filepath: Path) -> list[tuple[int | None, str]]:
        """Headings and paragraphs of an ODT file in reading order, including lists and tables."""
        try:
            from odf import teletype
            from odf.opendocument import load
        except ImportError:
            raise RuntimeError("odfpy not installed. Run: pip install odfpy")
        blocks: list[tuple[int | None, str]] = []

        def walk(node) -> None:
            for child in node.childNodes:
                tag = getattr(child, "tagName", "")
                if tag in ("text:h", "text:p"):
                    text = teletype.extractText(child).strip()
                    if text:
                        level = int(child.getAttribute("outlinelevel") or "1") if tag == "text:h" else None
                        blocks.append((level, text))
                elif tag != "text:tracked-changes":  # holds text the author deleted
                    walk(child)

        walk(load(str(filepath)).text)
        return blocks

    @staticmethod
    def _extract_pdf(filepath: Path, from_page: int | None = None, to_page: int | None = None) -> str:
        try:
            from pypdf import PdfReader
        except ImportError:
            raise RuntimeError("pypdf not installed. Run: pip install pypdf")
        reader = PdfReader(str(filepath))
        total_pages = len(reader.pages)
        start, end = DocumentExtractor._pdf_page_slice(total_pages, from_page, to_page)
        pages = []
        for page in reader.pages[start:end]:
            text = page.extract_text()
            if text:
                text = re.sub(r"\n{3,}", "\n\n", text)
                text = re.sub(r" {2,}", " ", text)
                pages.append(text.strip())
        return "\n\n".join(pages)

    @staticmethod
    def _extract_epub(filepath: Path) -> str:
        return "\n\n".join(text for _level, text in DocumentExtractor._epub_blocks(filepath))

    @staticmethod
    def _epub_blocks(filepath: Path) -> list[tuple[int | None, str]]:
        """Text blocks of an EPUB in the book's own reading order (its spine)."""
        try:
            import bs4  # noqa: F401 - checked here so the message names both packages
            import ebooklib
            from ebooklib import epub
        except ImportError:
            raise RuntimeError("ebooklib and/or beautifulsoup4 not installed. Run: pip install ebooklib beautifulsoup4")
        book = epub.read_epub(str(filepath))
        idrefs = [entry[0] if isinstance(entry, tuple) else entry for entry in book.spine]
        in_order = [book.get_item_with_id(idref) for idref in idrefs]
        pages = [item for item in in_order if item is not None and item.get_type() == ebooklib.ITEM_DOCUMENT]
        if not pages:
            pages = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))
        blocks: list[tuple[int | None, str]] = []
        for item in pages:
            if not isinstance(item, epub.EpubNav):
                blocks.extend(html_text_blocks(item.get_content()))
        return blocks

    @staticmethod
    def _extract_mobi(filepath: Path) -> str:
        try:
            from mobi import extract
        except ImportError:
            raise RuntimeError("mobi not installed. Run: pip install mobi")
        import shutil as _shutil_mod

        temp_dir = None
        try:
            temp_dir, extracted_path = extract(str(filepath))
            temp_dir = Path(temp_dir)
            extracted = Path(extracted_path)

            if extracted.suffix.lower() == ".epub":
                text = DocumentExtractor._extract_epub(extracted)
            elif extracted.suffix.lower() == ".html":
                try:
                    blocks = html_text_blocks(extracted.read_text(encoding="utf-8", errors="replace"))
                except ImportError:
                    raise RuntimeError(
                        "beautifulsoup4 not installed for MOBI HTML extraction. "
                        "Run: pip install beautifulsoup4"
                    )
                text = "\n\n".join(block for _level, block in blocks)
            else:
                text = extracted.read_text(encoding="utf-8", errors="replace")

            if not text.strip():
                raise RuntimeError("No text extracted from MOBI file.")
            return text
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"MOBI extraction failed: {exc}") from exc
        finally:
            if temp_dir is not None:
                _shutil_mod.rmtree(str(temp_dir), ignore_errors=True)

    @staticmethod
    def extract_chapters(
        filepath: Path,
        min_level: str = "all",
        from_page: int | None = None,
        to_page: int | None = None,
    ) -> list[tuple[str, str]]:
        suffix = filepath.suffix.lower()
        has_range = from_page is not None or to_page is not None
        if suffix in DocumentExtractor.SLIDES or (has_range and suffix != ".pdf"):
            return DocumentExtractor._extract_rendered_pdf(filepath, from_page, to_page, chapters=True, min_level=min_level)
        if suffix == ".docx":
            return DocumentExtractor._extract_docx_chapters(filepath, min_level)
        if suffix == ".odt":
            return DocumentExtractor._extract_odt_chapters(filepath, min_level)
        if suffix == ".pdf":
            return DocumentExtractor._extract_pdf_chapters(filepath, min_level, from_page=from_page, to_page=to_page)
        if suffix == ".epub":
            return DocumentExtractor._extract_epub_chapters(filepath, min_level)
        if suffix in DocumentExtractor.KINDLE:
            return DocumentExtractor._extract_mobi_chapters(filepath, min_level)
        if suffix in DocumentExtractor.VIA_DOCX | DocumentExtractor.VIA_HTML:
            blocks = DocumentExtractor._converted_blocks(filepath)
            chapters = chapters_from_blocks(blocks, DocumentExtractor._heading_level_for_setting(min_level))
            return chapters or [("", "\n\n".join(text for _level, text in blocks))]
        if suffix == ".txt":
            return DocumentExtractor._chapters_by_pattern(DocumentExtractor.extract_text(filepath))
        return [(("", DocumentExtractor.extract_text(filepath, from_page=from_page, to_page=to_page)))]

    @staticmethod
    def _heading_level_for_setting(min_level: str) -> int | None:
        if min_level == "h1":
            return 1
        if min_level == "h1-h2":
            return 2
        if min_level == "h1-h3":
            return 3
        return None

    @staticmethod
    def _heading_level_from_style(style_name: str) -> int | None:
        if not style_name:
            return None
        match = re.match(r'[Hh]eading\s*(\d+)', style_name)
        if match:
            return int(match.group(1))
        return None

    @staticmethod
    def _extract_docx_chapters(filepath: Path, min_level: str = "all") -> list[tuple[str, str]]:
        try:
            import docx
        except ImportError:
            raise RuntimeError("python-docx not installed. Run: pip install python-docx")
        blocks = DocumentExtractor._docx_blocks(docx.Document(str(filepath)))
        max_level = DocumentExtractor._heading_level_for_setting(min_level)
        chapters = chapters_from_blocks(blocks, max_level)
        return chapters or [("", "\n\n".join(text for _level, text in blocks))]

    @staticmethod
    def _extract_odt_chapters(filepath: Path, min_level: str = "all") -> list[tuple[str, str]]:
        blocks = DocumentExtractor._odt_blocks(filepath)
        max_level = DocumentExtractor._heading_level_for_setting(min_level)
        chapters = chapters_from_blocks(blocks, max_level)
        return chapters or [("", "\n\n".join(text for _level, text in blocks))]

    @staticmethod
    def _extract_pdf_chapters(
        filepath: Path,
        min_level: str = "all",
        from_page: int | None = None,
        to_page: int | None = None,
    ) -> list[tuple[str, str]]:
        try:
            from pypdf import PdfReader
        except ImportError:
            raise RuntimeError("pypdf not installed. Run: pip install pypdf")
        reader = PdfReader(str(filepath))

        if reader.outline:
            chapters = DocumentExtractor._extract_pdf_chapters_from_outline(
                reader, from_page=from_page, to_page=to_page
            )
            if sum(1 for title, _content in chapters if title) >= 2:
                return chapters

        return DocumentExtractor._extract_pdf_chapters_by_pattern(filepath, from_page=from_page, to_page=to_page)

    @staticmethod
    def _extract_pdf_chapters_from_outline(
        reader,
        from_page: int | None = None,
        to_page: int | None = None,
    ) -> list[tuple[str, str]]:
        total_pages = len(reader.pages)
        user_start, user_end = DocumentExtractor._pdf_page_slice(total_pages, from_page, to_page)

        pages_text: dict[int, str] = {}
        for page_num in range(user_start, user_end):
            page = reader.pages[page_num]
            text = page.extract_text()
            if text:
                text = re.sub(r"\n{3,}", "\n\n", text)
                text = re.sub(r" {2,}", " ", text)
                pages_text[page_num] = text.strip()

        outline_items: list[tuple[str, int]] = []

        def walk_outline(items, depth=0):
            for item in items:
                if isinstance(item, list):
                    walk_outline(item, depth + 1)
                else:
                    title = getattr(item, "title", "")
                    if not title:
                        continue
                    title = title.strip()
                    try:
                        page_num = reader.get_destination_page_number(item)
                    except Exception:
                        continue
                    if page_num is not None and page_num >= 0:
                        outline_items.append((title, page_num))

        walk_outline(reader.outline)

        if not outline_items:
            return []

        # Pages cannot be split between entries, so entries that start on the same
        # page become one chapter carrying both titles.
        titles_by_page: dict[int, list[str]] = {}
        for title, page_num in outline_items:
            titles_by_page.setdefault(page_num, []).append(title)
        starts = sorted(titles_by_page)

        sections = [("", user_start, starts[0])]  # text before the first entry, such as a preface
        for start_page, end_page in zip(starts, [*starts[1:], total_pages]):
            sections.append((" / ".join(titles_by_page[start_page]), start_page, end_page))

        chapters: list[tuple[str, str]] = []
        for title, start_page, end_page in sections:
            content = "\n\n".join(
                pages_text[page_num] for page_num in range(start_page, end_page) if page_num in pages_text
            ).strip()
            if content:
                chapters.append((title, content))

        return chapters

    @staticmethod
    def _extract_pdf_chapters_by_pattern(
        filepath: Path,
        from_page: int | None = None,
        to_page: int | None = None,
    ) -> list[tuple[str, str]]:
        return DocumentExtractor._chapters_by_pattern(
            DocumentExtractor._extract_pdf(filepath, from_page=from_page, to_page=to_page)
        )

    @staticmethod
    def _chapters_by_pattern(full_text: str) -> list[tuple[str, str]]:
        """Split text that has no marked headings at lines such as "Chapter 1"."""
        if not full_text.strip():
            return [("", "")]

        split_points: list[tuple[int, str]] = []
        for pattern, _level in HEADING_PATTERNS:
            for match in re.finditer(pattern, full_text):
                pos = match.start()
                if all(abs(pos - existing) > 5 for existing, _ in split_points):
                    split_points.append((pos, match.group().strip()))
            if split_points:
                break

        if not split_points:
            return [("", full_text)]

        split_points.sort(key=lambda x: x[0])

        chapters: list[tuple[str, str]] = []
        opening = full_text[:split_points[0][0]].strip()
        if opening:
            chapters.append(("", opening))
        for i, (pos, title) in enumerate(split_points):
            end = split_points[i + 1][0] if i + 1 < len(split_points) else len(full_text)
            content = full_text[pos:end].strip()
            if content:
                chapters.append((title, content))

        return chapters

    @staticmethod
    def _extract_epub_chapters(filepath: Path, min_level: str = "all") -> list[tuple[str, str]]:
        blocks = DocumentExtractor._epub_blocks(filepath)
        max_level = DocumentExtractor._heading_level_for_setting(min_level)
        chapters = chapters_from_blocks(blocks, max_level)
        return chapters or [("", "\n\n".join(text for _level, text in blocks))]

    @staticmethod
    def _extract_mobi_chapters(filepath: Path, min_level: str = "all") -> list[tuple[str, str]]:
        try:
            from mobi import extract
        except ImportError:
            raise RuntimeError("mobi not installed. Run: pip install mobi")
        import shutil as _shutil_mod

        temp_dir = None
        try:
            temp_dir, extracted_path = extract(str(filepath))
            temp_dir = Path(temp_dir)
            extracted = Path(extracted_path)

            if extracted.suffix.lower() == ".epub":
                result = DocumentExtractor._extract_epub_chapters(extracted, min_level)
            else:
                result = [("", DocumentExtractor._extract_mobi(filepath))]

            return result
        except Exception as exc:
            raise RuntimeError(f"MOBI extraction failed: {exc}") from exc
        finally:
            if temp_dir is not None:
                _shutil_mod.rmtree(str(temp_dir), ignore_errors=True)


@dataclass
class SynthesisRequest:
    text: str
    language: str
    output_file: Path
    engine: str
    piper_voice_label: str
    piper_voice_code: str
    speaker_name: str
    speaker_wav: str
    speed: float = 1.0


class MissingDependencyError(RuntimeError):
    """Raised when a required Python package is not installed."""
    def __init__(self, package: str, install_cmd: str, extra: str = ""):
        self.package = package
        self.install_cmd = install_cmd
        self.extra = extra
        super().__init__(f"Missing dependency: {package}. Install with: {install_cmd}")


class MissingPiperVoiceError(RuntimeError):
    """Raised when a Piper voice model is not installed."""
    def __init__(self, voice_code: str):
        self.voice_code = voice_code
        super().__init__(f"Missing Piper voice: {voice_code}")


class SessionState(str, Enum):
    IDLE = "idle"
    GENERATING = "generating"
    SYNTHESIZING = "synthesizing"
    PLAYING = "playing"
    PAUSED = "paused"
    STOPPING = "stopping"
    FAILED = "failed"


@dataclass(frozen=True)
class LanguageLearningAvailability:
    available: bool
    message: str
    wordlist_dir: Path | None = None


@dataclass(frozen=True)
class LanguageSessionConfig:
    language: str
    engine: str
    speed: float
    pair_pause_ms: int
    show_translations: bool
    repeat_target_sentence: bool = False


@dataclass(frozen=True)
class LanguagePracticeSession:
    """Metadata that makes alternating main-editor lines bilingual practice."""

    target_language: str
    pair_pause_ms: int
    repeat_target_sentence: bool = False


@dataclass(frozen=True)
class SpeechItem:
    """One language-aware editor range to synthesize."""

    text: str
    language: str
    start: int
    pause_after_ms: int = PAUSE_MS


def language_practice_pairs(text: str) -> list[tuple[str, str]]:
    """Parse editable target/English blocks from the main editor."""
    pairs: list[tuple[str, str]] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if lines:
            pairs.append((lines[0], lines[1] if len(lines) > 1 else ""))
    return pairs


def language_practice_module_exists() -> bool:
    """Return whether the optional language-practice module is checked out."""
    return LANGUAGE_PRACTICE_MODULE_DIR.is_dir()


def language_learning_availability() -> LanguageLearningAvailability:
    """Validate the optional companion before a wizard tries to use it."""
    try:
        import importlib

        package = importlib.import_module("language_practice")
        importlib.import_module("language_practice.languages.pt")
        importlib.import_module("language_practice.languages.es")
    except Exception:
        return LanguageLearningAvailability(
            False,
            "Language Learning needs the optional language-practice companion. "
            "Install it with: pip install -e ../language-practice",
        )

    candidates: list[Path] = []
    configured = os.environ.get("LANGUAGE_PRACTICE_DATA_DIR")
    if configured:
        candidates.append(Path(configured))
    package_file = getattr(package, "__file__", None)
    if package_file:
        # Editable installs keep `src/language_practice`; its project root owns data/.
        candidates.append(Path(package_file).resolve().parents[2] / "data")
    candidates.append(Path.cwd().parent / "language-practice" / "data")

    for data_dir in candidates:
        if (data_dir / "pt" / "wordlist.md").is_file() and (data_dir / "es" / "wordlist.md").is_file():
            return LanguageLearningAvailability(True, "Language Learning is ready.", data_dir)
    return LanguageLearningAvailability(
        False,
        "The language-practice companion is installed but its PT/ES wordlists "
        "were not found. Set LANGUAGE_PRACTICE_DATA_DIR or use an editable install.",
    )


@dataclass(frozen=True)
class ChapterEntry:
    source_path: Path
    index: int
    title: str
    content: str
    word_count: int


@dataclass(frozen=True)
class DocumentConversionRun:
    documents: tuple[Path, ...]
    output_folder: Path
    from_page: int | None
    to_page: int | None
    merge_files: bool
    split_chapters: bool
    chapter_level: str
    output_format: str
    quality_preset: str
    piper_voice_label: str
    language: str
    engine: str
    speaker_name: str
    pocket_voice: str
    speaker_wav: str
    speed: float
    repeat_sentences: bool = False


def get_piper_voice_metadata(label: str) -> dict[str, str]:
    metadata = PIPER_VOICE_OPTIONS.get(label)
    if metadata is None:
        return PIPER_VOICE_OPTIONS[DEFAULT_PIPER_VOICE_LABEL]
    return metadata


def label_for_piper_voice(voice_code: str, voice_info: dict | None = None) -> str:
    if voice_info is not None:
        language = voice_info.get("language", {})
        language_name = language.get("name_english", voice_code.split("-")[0])
        country_name = language.get("country_english", "")
        region = f" {country_name}" if country_name else ""
        voice_name = str(voice_info.get("name", "")).replace("_", " ").title()
        quality = voice_info.get("quality", "")
        return f"{language_name}{region} | {voice_name} | {quality}"

    parts = voice_code.split("-")
    lang_code = parts[0]
    name = parts[1] if len(parts) > 1 else "voice"
    quality = parts[2] if len(parts) > 2 else "unknown"
    language_map = {
        "hu_HU": "Hungarian",
        "en_US": "English United States",
        "en_GB": "English Great Britain",
    }
    language_name = language_map.get(lang_code, lang_code)
    return f"{language_name} | {name.replace('_', ' ').title()} | {quality}"


DEFAULT_UI_SETTINGS: dict[str, object] = {
    "theme": "light",
    "sidebar_collapsed": False,
    "toolbar_compact": False,
    "log_visible": False,
    "font_size": 11,
}

DEFAULT_AUDIO_SETTINGS: dict[str, object] = {
    "default_format": "MP3",
    "mp3_quality": "64 kbps",
    "ogg_quality": "High (q5)",
    "sample_rate": 44100,
}

DEFAULT_GENERAL_SETTINGS: dict[str, object] = {
    "default_engine": ENGINE_AUTO,
    "default_language": "hu",
    "auto_save_output_folder": True,
    "confirm_on_exit": True,
    "xtts_license_accepted": False,
}
DEFAULT_PIPER_VOICE_BY_LANGUAGE: dict[str, str] = {}

def get_default_music_folder() -> Path:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        csidl = 13  # CSIDL_MYMUSIC
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
            return Path(buf.value)
        return Path.home() / "Music"

    if sys.platform == "darwin":
        return Path.home() / "Music"

    user_dirs = Path.home() / ".config" / "user-dirs.dirs"
    if user_dirs.exists():
        for line in user_dirs.read_text().splitlines():
            if line.startswith("XDG_MUSIC_DIR="):
                dir_path = line.split("=", 1)[1].strip('"').strip("'")
                dir_path = dir_path.replace("$HOME", str(Path.home()))
                resolved = Path(dir_path).expanduser()
                if resolved.exists():
                    return resolved
    return Path.home() / "Music"


DEFAULT_PATHS_SETTINGS: dict[str, object] = {
    "piper_voice_dir": "voices/piper",
    "pocket_voice_dir": "voices/pocket",
    "output_folder": str(get_default_music_folder()),
}
DEFAULT_DOCUMENT_CONVERSION_SETTINGS: dict[str, object] = {
    "skip_page_range_conversion_warning": False,
}
# Canonical dubbing defaults live in dubbing/config.py (single source of truth);
# imported here so settings normalization and tests keep working.
from dubbing.config import DEFAULT_DUBBING_SETTINGS  # noqa: E402

# What load_app_settings() had to do about an unreadable file; empty when all is well.
SETTINGS_NOTICE: str = ""


def _read_settings_file(path: Path) -> dict:
    """Parse a settings file; raises OSError or ValueError when it cannot be used."""
    settings = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError("the file does not contain a settings object")
    return settings


def load_app_settings() -> dict:
    """Read the saved settings, recovering from the last good backup if they are damaged."""
    global SETTINGS_NOTICE
    SETTINGS_NOTICE = ""
    if not APP_SETTINGS_PATH.exists():
        return _default_settings_dict()
    try:
        return normalize_app_settings(_read_settings_file(APP_SETTINGS_PATH))
    except (OSError, ValueError) as exc:  # ValueError covers bad JSON and bad encoding
        reason = exc

    backup_path = APP_SETTINGS_PATH.with_suffix(".json.bak")
    corrupt_path = APP_SETTINGS_PATH.with_suffix(".json.corrupt")
    try:
        APP_SETTINGS_PATH.replace(corrupt_path)
        kept = f"The unreadable file is kept as {corrupt_path.name}."
    except OSError:
        kept = f"The unreadable file is still at {APP_SETTINGS_PATH}."
    try:
        settings = normalize_app_settings(_read_settings_file(backup_path))
        outcome = "so your last saved backup was restored. Your most recent changes may need to be set again."
    except (OSError, ValueError):
        settings = _default_settings_dict()
        outcome = "and no usable backup was found, so the app started with its default settings."
    else:
        try:
            shutil.copyfile(backup_path, APP_SETTINGS_PATH)
        except OSError as exc:
            logging.warning("Could not write the restored settings: %s", exc)
    SETTINGS_NOTICE = f"Your settings file could not be read, {outcome} {kept}"
    logging.warning("%s (%s)", SETTINGS_NOTICE, reason)
    return settings


def _default_settings_dict() -> dict:
    """Return settings dict with all default sections populated."""
    general = DEFAULT_GENERAL_SETTINGS.copy()
    general["default_language"] = system_language_code()
    return {
        "language_learning": DEFAULT_LANG_LEARNING_SETTINGS.copy(),
        "ui": DEFAULT_UI_SETTINGS.copy(),
        "audio": DEFAULT_AUDIO_SETTINGS.copy(),
        "general": general,
        "paths": DEFAULT_PATHS_SETTINGS.copy(),
        "document_conversion": DEFAULT_DOCUMENT_CONVERSION_SETTINGS.copy(),
        "default_piper_voice_by_language": DEFAULT_PIPER_VOICE_BY_LANGUAGE.copy(),
        "dubbing": DEFAULT_DUBBING_SETTINGS.copy(),
    }


def normalize_learning_language(value: object) -> str:
    """Return a supported ISO language code for Language Learning settings."""
    if not isinstance(value, str):
        return "pt"
    normalized = language_code_from_display(value.strip())
    return normalized if normalized in {"pt", "es"} else "pt"


def normalize_general_language(value: object) -> str:
    """Return a supported language code for the main generator settings."""
    if not isinstance(value, str):
        return system_language_code()
    normalized = language_code_from_display(value.strip())
    return normalized if normalized in LANGUAGE_NAMES else "en"


def system_language_code(locale_name: str | None = None) -> str:
    """Resolve the system locale to a supported app language, or English."""
    if locale_name is None:
        try:
            locale_name = locale.getlocale()[0]
        except (ValueError, TypeError):
            locale_name = None
    if not locale_name:
        return "en"
    normalized = locale_name.replace("_", "-").strip().lower()
    if normalized in LANGUAGE_NAMES:
        return normalized
    base = normalized.split("-", 1)[0]
    if base == "zh":
        return "zh-cn"
    return base if base in LANGUAGE_NAMES else "en"


def normalize_piper_voice_defaults(value: object) -> dict[str, str]:
    """Normalize language-code to Piper-label preferences from settings JSON."""
    if not isinstance(value, dict):
        return {}
    result: dict[str, str] = {}
    for raw_language, raw_label in value.items():
        language = str(raw_language).strip().lower().replace("_", "-")
        label = raw_label.strip() if isinstance(raw_label, str) else ""
        if re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)*", language) and label:
            result[language] = label
    return result


def default_piper_voice_for_language(
    settings: dict,
    language: str,
    voice_options: dict[str, dict[str, str]],
) -> str | None:
    """Return the saved Piper voice for a language, then a compatible fallback."""
    labels = piper_voices_for_language(voice_options, language)
    saved = normalize_piper_voice_defaults(
        settings.get("default_piper_voice_by_language", {})
    ).get(language)
    if saved in labels:
        return saved
    legacy = settings.get("default_piper_voice_label")
    if isinstance(legacy, str) and legacy in labels:
        return legacy
    return labels[0] if labels else None


def normalize_app_settings(raw_settings: object) -> dict:
    """Merge untrusted persisted JSON with defaults and migrate old values."""
    raw = raw_settings if isinstance(raw_settings, dict) else {}
    settings = dict(raw)
    sections = {
        "language_learning": DEFAULT_LANG_LEARNING_SETTINGS,
        "ui": DEFAULT_UI_SETTINGS,
        "audio": DEFAULT_AUDIO_SETTINGS,
        "general": DEFAULT_GENERAL_SETTINGS,
        "paths": DEFAULT_PATHS_SETTINGS,
        "document_conversion": DEFAULT_DOCUMENT_CONVERSION_SETTINGS,
        "dubbing": DEFAULT_DUBBING_SETTINGS,
    }
    for name, defaults in sections.items():
        current = raw.get(name)
        section = dict(current) if isinstance(current, dict) else {}
        settings[name] = {**defaults, **section}

    # `system` was the old default and can open a dark window on first launch.
    # Preserve deliberate light/dark/high-contrast choices, but make legacy
    # system settings deterministic and light.
    theme = settings["ui"].get("theme")
    settings["ui"]["theme"] = theme if isinstance(theme, str) and theme in THEMES else "light"
    settings["language_learning"]["language"] = normalize_learning_language(
        settings["language_learning"].get("language")
    )
    general_raw = raw.get("general")
    saved_language = (
        general_raw.get("default_language")
        if isinstance(general_raw, dict) and "default_language" in general_raw
        else None
    )
    settings["general"]["default_language"] = normalize_general_language(saved_language)
    settings["default_piper_voice_by_language"] = normalize_piper_voice_defaults(
        raw.get("default_piper_voice_by_language")
    )
    return settings


def save_app_settings(settings: dict) -> None:
    """Persist settings atomically while retaining the previous valid file."""
    if APP_SETTINGS_PATH.exists():
        try:
            _read_settings_file(APP_SETTINGS_PATH)  # never let damage replace the good backup
            shutil.copyfile(APP_SETTINGS_PATH, APP_SETTINGS_PATH.with_suffix(".json.bak"))
        except (OSError, ValueError) as exc:
            logging.warning("The previous settings were not backed up: %s", exc)
    temp_path = APP_SETTINGS_PATH.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    temp_path.replace(APP_SETTINGS_PATH)


def add_context_menu(widget) -> None:
    """Attach right-click context menu with Cut/Copy/Paste/Select All to a Text/Entry widget."""
    menu = Menu(widget, tearoff=0)
    menu.add_command(label="Cut", command=lambda: widget.event_generate("<<Cut>>"))
    menu.add_command(label="Copy", command=lambda: widget.event_generate("<<Copy>>"))
    menu.add_command(label="Paste", command=lambda: widget.event_generate("<<Paste>>"))
    menu.add_separator()
    menu.add_command(label="Select All", command=lambda: widget.event_generate("<<SelectAll>>"))

    def show_menu(event):
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    widget.bind("<Button-3>", show_menu)

    def select_all(_event):
        widget.event_generate("<<SelectAll>>")
        return "break"  # otherwise Tk's own Ctrl+A moves the cursor and clears the selection

    widget.bind("<Control-a>", select_all)


def make_validated_entry(parent, textvariable, validator="int", width=8, **kwargs):
    """Create an Entry with input validation for int/float."""
    if validator == "int":
        vcmd = (parent.register(lambda s: s == "" or s.lstrip("-").isdigit()), "%P")
    elif validator == "float":
        vcmd = (parent.register(lambda s: s == "" or (s.replace(".", "", 1).lstrip("-").isdigit() and s.count(".") <= 1)), "%P")
    else:
        vcmd = None
    entry = ttk.Entry(parent, textvariable=textvariable, width=width, validate="key", validatecommand=vcmd, **kwargs)
    add_context_menu(entry)
    return entry


def discover_local_piper_voices() -> dict[str, dict[str, str]]:
    options = dict(PIPER_VOICE_OPTIONS)
    if not PIPER_VOICE_DIR.exists():
        return options

    for model_path in sorted(PIPER_VOICE_DIR.glob("*.onnx")):
        config_path = model_path.with_suffix(".onnx.json")
        if not config_path.exists():
            continue

        voice_code = model_path.stem
        if any(metadata["code"] == voice_code for metadata in options.values()):
            continue
        label = label_for_piper_voice(voice_code)
        language_prefix = voice_code.split("-")[0]
        xtts_language = "hu" if language_prefix == "hu_HU" else "en"
        options.setdefault(
            label,
            {
                "code": voice_code,
                "xtts_language": xtts_language,
            },
        )

    return dict(sorted(options.items()))


@dataclass(frozen=True)
class PiperDownloadFile:
    rel_path: str
    local_path: Path
    size_bytes: int


PIPER_SAMPLE_URL_PREFIX = "https://rhasspy.github.io/piper-samples/samples"
PIPER_DOWNLOAD_CHUNK_SIZE = 131072
PROGRESS_UPDATE_INTERVAL = 0.25

PIPER_PREVIEW_TEXTS: dict[str, str] = {
    "en": "The quick brown fox jumps over the lazy dog. Piper speaks clearly and quickly.",
    "hu": "A gyors barna róka átugrik a lusta kutyán. A Piper hangja tiszta és gyors.",
    "pt": "A rápida raposa marrom salta sobre o cão preguiçoso. Piper fala de forma clara e rápida.",
    "de": "Der schnelle braune Fuchs springt über den faulen Hund. Piper spricht klar und schnell.",
    "es": "El rápido zorro marrón salta sobre el perro perezoso. Piper habla de forma clara y rápida.",
    "fr": "Le rapide renard brun saute par-dessus le chien paresseux. Piper parle clairement et rapidement.",
    "it": "Ciao, questo è un breve esempio vocale. Parlo in modo chiaro e tranquillo.",
    "pl": "Cześć, to krótka próbka głosu. Mówię wyraźnie i spokojnie.",
    "tr": "Merhaba, bu kısa bir ses örneği. Açık ve sakin konuşuyorum.",
    "ru": "Здравствуйте, это короткий пример голоса. Я говорю ясно и спокойно.",
    "nl": "Hallo, dit is een kort stemvoorbeeld. Ik spreek rustig en duidelijk.",
    "cs": "Dobrý den, toto je krátká ukázka hlasu. Mluvím klidně a zřetelně.",
    "ar": "مرحباً، هذه عينة صوتية قصيرة. أتحدث بوضوح وهدوء.",
    "zh-cn": "你好，这是一段简短的语音示例。我会清晰平静地说话。",
    "ko": "안녕하세요. 짧은 음성 샘플입니다. 또렷하고 차분하게 말합니다.",
    "ja": "こんにちは。これは短い音声サンプルです。はっきりと落ち着いて話します。",
    "hi": "नमस्ते, यह आवाज़ का एक छोटा नमूना है। मैं स्पष्ट और शांत स्वर में बोलता हूँ।",
}


def piper_download_files(voice_info: dict, voice_dir: Path) -> list[PiperDownloadFile]:
    """Resolve the .onnx/.onnx.json catalog files that are missing or incomplete on disk."""
    result: list[PiperDownloadFile] = []
    for rel_path in voice_info.get("files", {}):
        if not rel_path.endswith((".onnx", ".onnx.json")):
            continue
        local_path = voice_dir / Path(rel_path).name
        entry = voice_info["files"][rel_path]
        size = int(entry.get("size_bytes", 0)) if isinstance(entry, dict) else 0
        if local_path.exists():
            local_size = local_path.stat().st_size
            if local_size == size or (local_size > 0 and size <= 0):
                continue
        result.append(PiperDownloadFile(rel_path, local_path, size))
    return result


def piper_download_url(rel_path: str) -> str:
    return f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{quote(rel_path)}?download=true"


def stream_download(
    url: str,
    dest: Path,
    on_progress: Callable[[int, int], None],
    chunk_size: int = PIPER_DOWNLOAD_CHUNK_SIZE,
) -> None:
    """Stream `url` to `dest`, calling ``on_progress(done_bytes, total_bytes)`` per chunk.

    A ``total_bytes`` of 0 signals that the total length is unknown. ``dest`` appears
    only once the download is complete; a dropped connection raises ``OSError`` and
    leaves nothing behind, so a retry starts fresh.
    """
    with replacing_file(dest) as partial, urlopen(url, timeout=60) as response:
        total_bytes = 0
        length_header = response.headers.get("Content-Length")
        if length_header:
            try:
                total_bytes = int(length_header)
            except ValueError:
                total_bytes = 0
        done_bytes = 0
        with open(partial, "wb") as out_file:
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                out_file.write(chunk)
                done_bytes += len(chunk)
                on_progress(done_bytes, total_bytes)
        if total_bytes and done_bytes != total_bytes:
            raise OSError(
                f"the connection ended early ({done_bytes} of {total_bytes} bytes arrived). "
                "Please check your connection and try again"
            )


def piper_voice_files(voice_code: str, voice_dir: Path) -> list[Path]:
    """The .onnx/.onnx.json files that currently exist for a Piper voice code."""
    paths = [
        voice_dir / f"{voice_code}.onnx",
        voice_dir / f"{voice_code}.onnx.json",
    ]
    return [path for path in paths if path.is_file()]


def is_bundled_piper_voice(voice_code: str) -> bool:
    """True when the voice ships with the app rather than being wizard-downloaded."""
    return any(metadata["code"] == voice_code for metadata in PIPER_VOICE_OPTIONS.values())


def delete_piper_voice(voice_code: str, voice_dir: Path) -> list[Path]:
    """Remove the installed files of a Piper voice; returns the removed paths."""
    removed: list[Path] = []
    for path in piper_voice_files(voice_code, voice_dir):
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(path)
    return removed


def piper_sample_url(voice_code: str, voice_info: dict | None = None) -> str:
    """Official piper-samples sample page URL for a voice.

    Prefers catalog metadata (language code, name, quality); falls back to
    splitting the voice code on '-'.
    """
    if voice_info:
        language = voice_info.get("language", {}) or {}
        lang = language.get("code") or voice_code.split("-", 1)[0]
        parts = voice_code.split("-")
        fallback_name = parts[1] if len(parts) > 1 else "voice"
        fallback_quality = parts[2] if len(parts) > 2 else "medium"
        name = str(voice_info.get("name", "")).strip() or fallback_name
        quality = str(voice_info.get("quality", "")).strip() or fallback_quality
    else:
        parts = voice_code.split("-")
        lang = parts[0]
        name = parts[1] if len(parts) > 1 else "voice"
        quality = parts[2] if len(parts) > 2 else "medium"
    family = lang.split("_", 1)[0]
    segments = [family, lang, name, quality, "speaker_0.mp3"]
    return f"{PIPER_SAMPLE_URL_PREFIX}/{'/'.join(quote(segment) for segment in segments)}"


def piper_preview_text(language: str) -> str:
    """A short demo sentence for a Piper preview, falling back to English."""
    return PIPER_PREVIEW_TEXTS.get(language, PIPER_PREVIEW_TEXTS["en"])


def piper_model_path(voice_code: str) -> Path:
    return PIPER_VOICE_DIR / f"{voice_code}.onnx"


def piper_language_of_code(voice_code: str) -> str:
    """Extract the app language ('hu', 'en', 'zh-cn'...) from a Piper voice code.

    Piper codes look like 'hu_HU-anna-medium' or 'fr_FR-siwis-low'; the language
    is the segment before the first underscore. Languages the app lists with their
    region (Chinese is 'zh-cn') keep it.
    """
    prefix = voice_code.split("-", 1)[0]
    regional = prefix.replace("_", "-").lower()
    if regional in LANGUAGE_NAMES:
        return regional
    return prefix.split("_", 1)[0].lower()


def piper_languages(options: dict[str, dict[str, str]]) -> set[str]:
    """Languages actually available in Piper, derived from installed voices."""
    return {piper_language_of_code(meta["code"]) for meta in options.values()}


def piper_voices_for_language(
    options: dict[str, dict[str, str]], language: str
) -> list[str]:
    """Piper voice labels whose voice speaks the given language."""
    return [
        label
        for label, meta in options.items()
        if piper_language_of_code(meta["code"]) == language
    ]


def xtts_languages() -> list[str]:
    """XTTS languages this installation can speak.

    Japanese needs the optional ``cutlet`` package, so it is offered only with it.
    """
    return [
        code for code in XTTS_LANGUAGES if code != "ja" or importlib.util.find_spec("cutlet") is not None
    ]


def engines_supporting_language(
    language: str, piper_options: dict[str, dict[str, str]]
) -> list[str]:
    """Concrete engines that can speak `language`, in preference order."""
    engines: list[str] = []
    if language in piper_languages(piper_options):
        engines.append(ENGINE_PIPER)
    if language in xtts_languages():
        engines.append(ENGINE_XTTS)
    if language in POCKET_LANGUAGES:
        engines.append(ENGINE_POCKET)
    return engines


def available_languages(piper_options: dict[str, dict[str, str]]) -> list[str]:
    """Union of every language any engine can speak, in display order."""
    langs = set(xtts_languages()) | set(POCKET_LANGUAGES) | piper_languages(piper_options)
    ordered = [code for code in LANGUAGE_NAMES if code in langs]
    ordered += sorted(code for code in langs if code not in LANGUAGE_NAMES)
    return ordered


def language_display_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code.upper())


def language_code_from_display(display: str) -> str:
    for code, name in LANGUAGE_NAMES.items():
        if name == display:
            return code
    return display.lower()


def pocket_default_voice(language: str) -> str:
    return POCKET_DEFAULT_VOICE_FOR_LANG.get(language, POCKET_DEFAULT_VOICE)


def is_pocket_default_voice(name: str) -> bool:
    """True when `name` is one of the per-language defaults (i.e. not a voice the
    user deliberately picked), so it is safe to swap when the language changes."""
    return not name or name in set(POCKET_DEFAULT_VOICE_FOR_LANG.values()) | {POCKET_DEFAULT_VOICE}


def select_engine(
    engine: str,
    language: str,
    has_reference_wav: bool,
    piper_options: dict[str, dict[str, str]],
) -> str:
    """Resolve the effective engine, honouring an explicit choice or resolving
    ``Auto`` to an engine that can actually speak ``language``.

    Auto prefers XTTS when a reference clip is supplied (for cloning), then
    Piper, then any remaining engine that supports the language. This prevents
    Auto from silently routing to an engine with no voice for the language.
    """
    if engine and engine != ENGINE_AUTO:
        return engine
    supported = engines_supporting_language(language, piper_options)
    if has_reference_wav and ENGINE_XTTS in supported:
        return ENGINE_XTTS
    if ENGINE_PIPER in supported:
        return ENGINE_PIPER
    if supported:
        return supported[0]
    return ENGINE_XTTS if has_reference_wav else ENGINE_PIPER


_CZECH_DATE = re.compile(r"\b\d{1,2}\.\d{1,2}\.(?:\d{2,4})?")
_CZECH_PRICE = re.compile(r"([$€£])\s?(\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?)")
_CZECH_NUMBER = re.compile(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)(?:,\d+)?|\d+(?:[.,]\d+)?")
_CZECH_CURRENCIES = {"$": " dolarů", "€": " eur", "£": " liber"}


def expand_czech_numbers(text: str) -> str:
    """Write numbers out as Czech words; the XTTS tokenizer cannot read Czech digits."""
    if not re.search(r"\d", text):
        return text
    try:
        from num2words import CONVERTER_CLASSES
        from num2words import num2words
    except ImportError as exc:
        raise RuntimeError(
            "XTTS v2 needs the num2words package to read numbers in Czech. Please write the "
            "numbers as words, choose a Piper voice, or install it with: pip install num2words"
        ) from exc
    code = "cs" if "cs" in CONVERTER_CLASSES else "cz"  # renamed between num2words releases

    def spoken(match: re.Match[str]) -> str:
        number = re.sub(r"\s", "", match.group()).replace(",", ".")
        if len(number) > 15 or re.match(r"0\d", number):  # serial numbers: one digit at a time
            return " ".join(num2words(int(digit), lang=code) for digit in number if digit.isdigit())
        return num2words(float(number) if "." in number else int(number), lang=code)

    text = _CZECH_DATE.sub(lambda match: match.group().replace(".", ". ").strip(), text)
    text = _CZECH_PRICE.sub(r"\2\1", text)
    text = _CZECH_NUMBER.sub(spoken, text)
    for symbol, word in _CZECH_CURRENCIES.items():
        text = text.replace(symbol, word)
    return text


def change_tempo(segment: AudioSegment, speed: float) -> AudioSegment:
    """Speak ``segment`` faster or slower without changing its pitch (ffmpeg ``atempo``)."""
    if speed == 1.0 or not segment.raw_data:
        return segment
    pcm = ["-f", f"s{segment.sample_width * 8}le", "-ar", str(segment.frame_rate), "-ac", str(segment.channels)]
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", *pcm, "-i", "pipe:0",
        "-filter:a", f"atempo={speed}", *pcm, "pipe:1",
    ]
    result = subprocess.run(command, input=segment.raw_data, capture_output=True, check=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(
            f"The speech speed could not be changed to {speed:g}x. Please try again at 1.0x. (Details: {detail})"
        )
    return AudioSegment(
        data=result.stdout,
        sample_width=segment.sample_width,
        frame_rate=segment.frame_rate,
        channels=segment.channels,
    )


# XTTS accepts about 400 tokens at a time; a dense script reaches that well before
# MAX_CHARS_PER_CHUNK, so its chunks are spoken in smaller parts.
XTTS_PART_CHARS = {"zh-cn": 80, "ja": 70}


class XTTSService:
    def __init__(self, log: Callable[[str], None]) -> None:
        self._log = log
        # Read aloud and file generation can overlap; the model serves one at a time.
        self._lock = threading.RLock()
        self._tts = None
        self._sample_rate = 24000

    def ensure_loaded(self) -> None:
        with self._lock:
            if self._tts is None:
                self._load()

    def _load(self) -> None:
        self._log("Loading XTTS v2 model. First load can take a while.")
        try:
            import torch
            from TTS.api import TTS
        except Exception as exc:  # pragma: no cover - import path varies by machine
            raise MissingDependencyError(
                "TTS",
                "pip install TTS",
                " Coqui TTS is required for XTTS v2.",
            ) from exc

        self._patch_torch_load(torch)
        device = "cuda" if torch.cuda.is_available() else "cpu"
        self._log(f"Using device: {device}")
        self._tts = TTS(MODEL_NAME).to(device)
        sample_rate = getattr(self._tts.synthesizer, "output_sample_rate", None)
        if isinstance(sample_rate, int):
            self._sample_rate = sample_rate
        self._log("Model is ready.")

    @staticmethod
    def _patch_torch_load(torch_module) -> None:
        current = torch_module.load
        if getattr(current, "_coqui_xtts_patched", False):
            return

        def patched_load(*args, **kwargs):
            kwargs.setdefault("weights_only", False)
            return current(*args, **kwargs)

        patched_load._coqui_xtts_patched = True
        torch_module.load = patched_load

    def _check_request(self, request: SynthesisRequest) -> None:
        if request.language in XTTS_LANGUAGES and request.language not in xtts_languages():
            raise RuntimeError(
                "XTTS v2 needs an extra package to read Japanese. You can install it with: "
                "pip install cutlet unidic-lite — then restart the app."
            )
        speakers = getattr(self._tts, "speakers", None)
        speaker = request.speaker_name or DEFAULT_SPEAKER
        if not request.speaker_wav and isinstance(speakers, list) and speaker not in speakers:
            raise RuntimeError(
                f"XTTS v2 has no built-in speaker called '{speaker}'. Please choose a name from the "
                f"speaker list, such as {DEFAULT_SPEAKER}, or pick a reference clip to clone a voice."
            )

    def _speak(self, text: str, request: SynthesisRequest) -> np.ndarray:
        """Synthesize one piece of text; the caller holds the lock."""
        if request.speed == 1.0:
            voice = (
                {"speaker_wav": request.speaker_wav}
                if request.speaker_wav
                else {"speaker": request.speaker_name or DEFAULT_SPEAKER}
            )
            wav = self._tts.tts(text=text, language=request.language, split_sentences=True, **voice)
        else:
            # TTS.api accepts `speed` but never passes it on; the synthesizer does.
            wav = self._tts.synthesizer.tts(
                text=text,
                speaker_name=None if request.speaker_wav else request.speaker_name or DEFAULT_SPEAKER,
                language_name=request.language,
                speaker_wav=request.speaker_wav or None,
                split_sentences=True,
                speed=request.speed,
            )
        return np.asarray(wav, dtype=np.float32)

    def iter_segments(self, request: SynthesisRequest, start_offset: int = 0):
        chunks = chunk_text_with_offsets(request.text, start_offset=start_offset)
        if not chunks:
            raise ValueError("Text is empty after cleanup.")
        with self._lock:
            self.ensure_loaded()
            self._check_request(request)
        AudioSegment.converter = imageio_ffmpeg.get_ffmpeg_exe()

        self._log(f"Prepared {len(chunks)} chunk(s) for synthesis.")
        if request.speaker_wav:
            self._log("Voice source: reference WAV")
        else:
            self._log(f"Voice source: built-in speaker '{request.speaker_name or DEFAULT_SPEAKER}'")

        part_chars = XTTS_PART_CHARS.get(request.language, MAX_CHARS_PER_CHUNK)
        for index, chunk in enumerate(chunks, start=1):
            self._log(f"Synthesizing chunk {index}/{len(chunks)}")
            text = expand_czech_numbers(chunk.text) if request.language == "cs" else chunk.text
            with self._lock:
                array = np.concatenate(
                    [self._speak(part.text, request) for part in chunk_text_with_offsets(text, part_chars)]
                )
            pcm = np.int16(np.clip(array, -1.0, 1.0) * 32767).tobytes()
            segment = AudioSegment(
                data=pcm,
                sample_width=2,
                frame_rate=self._sample_rate,
                channels=1,
            )
            yield chunk, segment

    def synthesize(self, request: SynthesisRequest) -> Path:
        chunks = list(self.iter_segments(request))
        combined = AudioSegment.silent(duration=0)
        for index, (_chunk, segment) in enumerate(chunks, start=1):
            combined += segment
            if index < len(chunks):
                combined += AudioSegment.silent(duration=PAUSE_MS)

        self._log(f"Exporting audio to {request.output_file}")
        export_audio_segment(combined, request.output_file)
        self._log("Finished.")
        return request.output_file


class PiperService:
    def __init__(self, log: Callable[[str], None]) -> None:
        self._log = log
        self._voices: dict[str, object] = {}
        self._lock = threading.RLock()

    def ensure_loaded(self, voice_code: str):
        with self._lock:
            return self._load(voice_code)

    def _load(self, voice_code: str):
        voice = self._voices.get(voice_code)
        if voice is not None:
            return voice

        model_path = piper_model_path(voice_code)
        if not model_path.exists():
            raise MissingPiperVoiceError(voice_code)

        self._log(f"Loading Piper voice '{voice_code}'.")
        try:
            from piper.voice import PiperVoice
        except Exception as exc:
            raise MissingDependencyError(
                "piper-tts",
                "pip install piper-tts",
                " Piper is required for Piper TTS.",
            ) from exc

        voice = PiperVoice.load(model_path, download_dir=PIPER_VOICE_DIR)
        self._voices[voice_code] = voice
        self._log("Piper voice is ready.")
        return voice

    def iter_segments(self, request: SynthesisRequest, start_offset: int = 0):
        voice_code = request.piper_voice_code
        chunks = chunk_text_with_offsets(request.text, start_offset=start_offset)
        if not chunks:
            raise ValueError("Text is empty after cleanup.")
        voice = self.ensure_loaded(voice_code)
        AudioSegment.converter = imageio_ffmpeg.get_ffmpeg_exe()

        self._log(f"Prepared {len(chunks)} chunk(s) for synthesis.")
        self._log(f"Voice source: Piper '{voice_code}'")

        for index, chunk in enumerate(chunks, start=1):
            self._log(f"Synthesizing chunk {index}/{len(chunks)}")
            segment = AudioSegment.silent(duration=0)
            from piper.config import SynthesisConfig

            syn_config = None
            if request.speed != 1.0:
                syn_config = SynthesisConfig(length_scale=1.0 / request.speed)
            with self._lock:
                audio_chunks = list(voice.synthesize(chunk.text, syn_config=syn_config))
            for audio_chunk in audio_chunks:
                segment += AudioSegment(
                    data=audio_chunk.audio_int16_bytes,
                    sample_width=audio_chunk.sample_width,
                    frame_rate=audio_chunk.sample_rate,
                    channels=audio_chunk.sample_channels,
                )
            yield chunk, segment

    def synthesize(self, request: SynthesisRequest) -> Path:
        chunks = list(self.iter_segments(request))
        combined = AudioSegment.silent(duration=0)
        for index, (_chunk, segment) in enumerate(chunks, start=1):
            combined += segment
            if index < len(chunks):
                combined += AudioSegment.silent(duration=PAUSE_MS)

        self._log(f"Exporting audio to {request.output_file}")
        export_audio_segment(combined, request.output_file)
        self._log("Finished.")
        return request.output_file


class PocketTTSService:
    def __init__(self, log: Callable[[str], None]) -> None:
        self._log = log
        self._model = None
        self._loaded_language = None
        self._voice_states: dict = {}
        self._sample_rate = 24000
        # One model holds one language, so a second job may only switch it between chunks.
        self._lock = threading.RLock()

    def _resolve_language(self, lang_code: str) -> str:
        resolved = POCKET_LANG_MAP.get(lang_code)
        if resolved is None:
            self._log(
                f"Pocket TTS does not support '{lang_code}'; falling back to English. "
                "For this language, use Piper or XTTS instead."
            )
            return "english"
        return resolved

    @staticmethod
    def _looks_like_reference(voice_source: str) -> bool:
        """True when the source is a file to clone from or a remote URL, rather
        than a built-in voice name."""
        if Path(voice_source).is_file():
            return True
        lowered = voice_source.lower()
        return lowered.startswith(("http://", "https://", "hf://"))

    def _validate_voice_source(self, voice_source: str) -> None:
        if self._looks_like_reference(voice_source):
            return
        if voice_source not in POCKET_PREDEFINED_VOICES:
            preview = ", ".join(POCKET_PREDEFINED_VOICES[:6])
            raise RuntimeError(
                f"'{voice_source}' is not a built-in Pocket TTS voice. "
                f"Choose a built-in voice (e.g. {preview}) or pick a reference "
                "audio file to clone a voice from."
            )

    @staticmethod
    def _voice_cache_path(voice_source: str) -> Path | None:
        source_path = Path(voice_source)
        if source_path.is_file():
            return None
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", voice_source)
        return POCKET_VOICE_DIR / f"{safe}.safetensors"

    def ensure_loaded(self, lang_code: str = "en") -> None:
        with self._lock:
            self._load(self._resolve_language(lang_code))

    def _load(self, lang: str) -> None:
        if self._model is not None and self._loaded_language == lang:
            return
        if self._model is not None:
            self._log(
                f"Language changed ({self._loaded_language} → {lang}), reloading model..."
            )
            self._voice_states.clear()
        self._log(f"Loading Pocket TTS model (language: {lang})...")
        try:
            from pocket_tts import TTSModel
        except Exception as exc:
            raise MissingDependencyError(
                "pocket-tts",
                "pip install pocket-tts",
                " Pocket TTS is required for Pocket TTS engine.",
            ) from exc
        try:
            self._model = TTSModel.load_model(language=lang)
        except Exception as exc:
            raise RuntimeError(
                f"Could not load the Pocket TTS model for {lang}. The model is "
                "downloaded on first use, so check your internet connection and "
                f"try again. (Details: {exc})"
            ) from exc
        self._sample_rate = self._model.sample_rate
        self._loaded_language = lang
        self._log("Pocket TTS model is ready.")

    def _get_voice_state(self, voice_source: str) -> dict:
        if voice_source in self._voice_states:
            return self._voice_states[voice_source]
        self._validate_voice_source(voice_source)
        cache_path = self._voice_cache_path(voice_source)
        voice_arg = str(cache_path) if cache_path is not None and cache_path.exists() else voice_source
        self._log(f"Loading voice from: {voice_arg}")
        try:
            state = self._model.get_state_for_audio_prompt(voice_arg)
        except Exception as exc:
            raise RuntimeError(
                f"Could not load the Pocket TTS voice '{voice_source}'. "
                "Built-in voice names must match exactly; reference clips must be "
                f"a readable audio file. (Details: {exc})"
            ) from exc
        if cache_path is not None and not cache_path.exists():
            POCKET_VOICE_DIR.mkdir(parents=True, exist_ok=True)
            try:
                from pocket_tts import export_model_state
                export_model_state(state, cache_path)
            except Exception as exc:
                self._log(f"Could not cache voice '{voice_source}' for reuse: {exc}")
        self._voice_states[voice_source] = state
        return state

    def iter_segments(self, request: SynthesisRequest, start_offset: int = 0):
        chunks = chunk_text_with_offsets(request.text, start_offset=start_offset)
        if not chunks:
            raise ValueError("Text is empty after cleanup.")
        AudioSegment.converter = imageio_ffmpeg.get_ffmpeg_exe()
        if request.speaker_wav:
            voice_source = request.speaker_wav
        else:
            voice_source = request.speaker_name or POCKET_DEFAULT_VOICE
        with self._lock:
            self.ensure_loaded(request.language)
            language = self._loaded_language
            voice_state = self._get_voice_state(voice_source)
        self._log(f"Prepared {len(chunks)} chunk(s) for synthesis.")
        for index, chunk in enumerate(chunks, start=1):
            self._log(f"Synthesizing chunk {index}/{len(chunks)}")
            with self._lock:
                if self._loaded_language != language:  # another job switched the model
                    self._load(language)
                    voice_state = self._get_voice_state(voice_source)
                audio_tensor = self._model.generate_audio(
                    voice_state, chunk.text, copy_state=True
                )
                sample_rate = self._sample_rate
            array = audio_tensor.cpu().numpy()
            pcm = np.int16(np.clip(array, -1.0, 1.0) * 32767).tobytes()
            segment = AudioSegment(
                data=pcm,
                sample_width=2,
                frame_rate=sample_rate,
                channels=1,
            )
            yield chunk, change_tempo(segment, request.speed)

    def synthesize(self, request: SynthesisRequest) -> Path:
        chunks = list(self.iter_segments(request))
        combined = AudioSegment.silent(duration=0)
        for index, (_chunk, segment) in enumerate(chunks, start=1):
            combined += segment
            if index < len(chunks):
                combined += AudioSegment.silent(duration=PAUSE_MS)
        self._log(f"Exporting audio to {request.output_file}")
        export_audio_segment(combined, request.output_file)
        self._log("Finished.")
        return request.output_file


class SynthesisCoordinator:
    def __init__(self, log: Callable[[str], None]) -> None:
        self._xtts = XTTSService(log)
        self._piper = PiperService(log)
        self._pocket = PocketTTSService(log)

    @staticmethod
    def resolve_engine(request: SynthesisRequest) -> str:
        return select_engine(
            request.engine,
            request.language,
            bool(request.speaker_wav),
            discover_local_piper_voices(),
        )

    def synthesize(self, request: SynthesisRequest) -> Path:
        resolved_engine = self.resolve_engine(request)
        if resolved_engine == ENGINE_PIPER:
            return self._piper.synthesize(request)
        if resolved_engine == ENGINE_POCKET:
            return self._pocket.synthesize(request)
        return self._xtts.synthesize(request)

    def iter_segments(self, request: SynthesisRequest, start_offset: int = 0):
        resolved_engine = self.resolve_engine(request)
        if resolved_engine == ENGINE_PIPER:
            yield from self._piper.iter_segments(request, start_offset=start_offset)
            return
        if resolved_engine == ENGINE_POCKET:
            yield from self._pocket.iter_segments(request, start_offset=start_offset)
            return
        yield from self._xtts.iter_segments(request, start_offset=start_offset)


class AudioPlayer:
    """Plays audio files, one at a time.

    A read-aloud *session* spans many short files, including the quiet moments
    while the next one is prepared, so pausing holds until the person resumes.
    """

    def __init__(self, log: Callable[[str], None]) -> None:
        self._log = log
        self._ready = False
        self._paused = False
        self._active = False
        self._session: threading.Event | None = None
        self._playback = 0
        self._lock = threading.RLock()

    def begin_session(self, session: threading.Event) -> None:
        """Start a reading; ``session`` is the event that tells its worker to stop."""
        with self._lock:
            self._session = session
            self._paused = False

    def end_session(self, session: threading.Event) -> None:
        """End ``session`` unless a newer one has already taken over."""
        with self._lock:
            if self._session is session:
                self._session = None
                self._paused = False

    def ensure_ready(self) -> None:
        if self._ready:
            return
        try:
            import pygame
        except Exception as exc:
            raise MissingDependencyError(
                "pygame",
                "pip install pygame",
                " pygame is required for audio playback.",
            ) from exc

        if not pygame.mixer.get_init():
            pygame.mixer.init()
        self._ready = True

    def play(self, path: Path) -> None:
        with self._lock:
            self._paused = False
            self._start(path)

    def _start(self, path: Path) -> int:
        """Begin playing ``path``; returns a number identifying this playback."""
        self.ensure_ready()
        import pygame

        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        self._active = True
        self._playback += 1
        self._log(f"Playing audio: {path.name}")
        return self._playback

    def play_blocking(self, path: Path, stop_event: threading.Event) -> None:
        self.ensure_ready()
        import pygame

        while True:
            with self._lock:
                if stop_event.is_set():
                    return
                if not self._paused:
                    playback = self._start(path)
                    break
            time.sleep(0.05)
        try:
            while True:
                with self._lock:
                    if self._playback != playback:  # something newer is playing; leave it alone
                        return
                    if stop_event.is_set():
                        pygame.mixer.music.stop()
                        return
                    if not self._paused and not pygame.mixer.music.get_busy():
                        return
                time.sleep(0.05)
        finally:
            with self._lock:
                if self._playback == playback:
                    self._active = False
                    if self._session is None:
                        self._paused = False

    def pause(self) -> None:
        with self._lock:
            if not self.is_active():
                return
            if self._active:
                import pygame

                pygame.mixer.music.pause()
            self._paused = True
        self._log("Playback paused.")

    def resume(self) -> None:
        with self._lock:
            if not self.is_active():
                return
            if self._active:
                import pygame

                pygame.mixer.music.unpause()
            self._paused = False
        self._log("Playback resumed.")

    def stop(self, quiet: bool = False) -> None:
        with self._lock:
            was_active = self.is_active()
            if self._ready:
                import pygame

                pygame.mixer.music.stop()
            if self._session is not None:
                self._session.set()  # whoever stops playback also ends the reading behind it
            self._session = None
            self._paused = False
            self._active = False
        if was_active and not quiet:
            self._log("Playback stopped.")

    def is_active(self) -> bool:
        """True while a file plays or a read-aloud session is under way."""
        return self._active or self._session is not None

    def is_paused(self) -> bool:
        return self._paused


def _call_in_window(window, callback: Callable[[], None]) -> None:
    """Run ``callback`` on the UI thread, unless ``window`` has been closed by then."""

    def run_if_open() -> None:
        if window.winfo_exists():
            callback()

    window.after(0, run_if_open)


def _bind_escape(window, close: Callable[[], None]) -> None:
    """Let Escape close ``window`` without also reaching the app-wide shortcuts."""

    def on_escape(_event=None) -> str:
        close()
        return "break"

    window.bind("<Escape>", on_escape)


class PiperVoiceWizard:
    def __init__(self, app: "App") -> None:
        self.app = app
        self.window = Toplevel(app.root)
        self.window.transient(app.root)
        self.window.title("Piper Voice Wizard")
        self.window.geometry("980x620")
        self.window.minsize(900, 560)

        self.search = StringVar()
        self.quality = StringVar(value="all")
        self.installed_only = BooleanVar(value=False)
        self.status = StringVar(value="Loading Piper voice catalog...")

        self.catalog: dict[str, dict] = {}
        self.catalog_error = ""
        self.filtered_codes: list[str] = []
        self.previewing = False
        self.preview_stop_event = threading.Event()
        self.progress_text = StringVar(value="")
        self._progress_update_queued = False
        self._last_progress_update = 0.0

        self._build_ui()
        self.search.trace_add("write", self.apply_filters)
        self.quality.trace_add("write", self.apply_filters)
        self.installed_only.trace_add("write", self.apply_filters)
        self.window.protocol("WM_DELETE_WINDOW", self._on_close)
        _bind_escape(self.window, self._on_close)
        self.refresh_catalog()
        if self.downloading:
            self._follow_running_download()

    @property
    def downloading(self) -> bool:
        """Whether a voice download is running; kept on the app so it outlives this window."""
        return getattr(self.app, "voice_download_active", False)

    @downloading.setter
    def downloading(self, active: bool) -> None:
        self.app.voice_download_active = active

    def _on_close(self) -> None:
        if self.previewing:
            self._stop_preview()
        self.window.destroy()

    def _follow_running_download(self) -> None:
        """Reflect a download that was started before this window was reopened."""
        self.download_button.configure(state="disabled")
        self.status.set("A voice is still downloading. You can start another one when it is done.")

        def check() -> None:
            if not self.window.winfo_exists():
                return
            if self.downloading:
                self.window.after(300, check)
                return
            self.download_button.configure(state="normal")
            self.apply_filters()

        self.window.after(300, check)

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.window, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        controls = ttk.Frame(frame)
        controls.grid(row=0, column=0, sticky="ew")
        controls.columnconfigure(1, weight=1)

        ttk.Label(controls, text="Search").grid(row=0, column=0, sticky="w")
        ttk.Entry(controls, textvariable=self.search).grid(row=0, column=1, sticky="ew", padx=(8, 12))
        ttk.Label(controls, text="Quality").grid(row=0, column=2, sticky="w")
        ttk.Combobox(
            controls,
            textvariable=self.quality,
            values=["all", "x_low", "low", "medium", "high"],
            state="readonly",
            width=10,
        ).grid(row=0, column=3, sticky="w", padx=(8, 12))
        ttk.Checkbutton(controls, text="Installed only", variable=self.installed_only).grid(row=0, column=4, sticky="w")

        columns = ("label", "code", "quality", "installed")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=18)
        self.tree.heading("label", text="Voice", anchor="w")
        self.tree.heading("code", text="Code", anchor="w")
        self.tree.heading("quality", text="Quality")
        self.tree.heading("installed", text="Installed")
        self.tree.column("label", width=360)
        self.tree.column("code", width=220)
        self.tree.column("quality", width=90, anchor="center")
        self.tree.column("installed", width=90, anchor="center")
        self.tree.grid(row=1, column=0, sticky="nsew", pady=(12, 0))

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns", pady=(12, 0))
        self.tree.configure(yscrollcommand=scrollbar.set)

        actions = ttk.Frame(frame)
        actions.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ttk.Button(actions, text="Refresh", command=self.refresh_catalog).pack(side="left")
        self.delete_button = ttk.Button(actions, text="Delete", command=self.delete_selected)
        self.delete_button.pack(side="left", padx=(8, 0))
        self.play_sample_button = ttk.Button(actions, text="Play sample", command=self.play_sample)
        self.play_sample_button.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Open sample page", command=self.open_sample_page).pack(side="left", padx=(8, 0))
        self.download_button = ttk.Button(actions, text="Download", style="Accent.TButton", command=self.download_selected)
        self.download_button.pack(side="right")
        ttk.Button(actions, text="Set as default", command=self.set_selected_default).pack(side="right", padx=(0, 8))

        ttk.Label(frame, textvariable=self.status).grid(row=3, column=0, sticky="w", pady=(10, 0))

        self.progress_row = ttk.Frame(frame)
        self.progress_row.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        self.progress_row.columnconfigure(0, weight=1)
        self.download_progress = ttk.Progressbar(self.progress_row, orient="horizontal", mode="determinate", maximum=100)
        self.download_progress.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ttk.Label(self.progress_row, textvariable=self.progress_text, width=6).grid(row=0, column=1, sticky="e")
        self.progress_row.grid_remove()

    def refresh_catalog(self) -> None:
        self.status.set("Refreshing Piper voice catalog...")
        threading.Thread(target=self.load_catalog, daemon=True).start()

    def load_catalog(self) -> None:
        from http.client import HTTPException

        try:
            with urlopen(PIPER_VOICES_JSON_URL, timeout=15) as response:
                catalog = json.load(response)
        except (OSError, ValueError, HTTPException) as exc:
            _call_in_window(self.window, lambda error=str(exc): self._on_catalog_failed(error))
            return
        _call_in_window(self.window, lambda: self._on_catalog_loaded(catalog))

    def _on_catalog_loaded(self, catalog: dict[str, dict]) -> None:
        self.catalog = catalog
        self.catalog_error = ""
        self.apply_filters()

    def _on_catalog_failed(self, error: str) -> None:
        self.app.enqueue_log(f"Could not load the Piper voice catalog: {error}")
        self.catalog_error = (
            "The online catalog could not be reached. Voices you already have are still listed; "
            "choose Refresh to try again."
        )
        self.apply_filters()

    def installed_codes(self) -> set[str]:
        return {
            model_path.stem
            for model_path in PIPER_VOICE_DIR.glob("*.onnx")
            if model_path.with_suffix(".onnx.json").exists()
        } if PIPER_VOICE_DIR.exists() else set()

    def apply_filters(self, *_args) -> None:
        installed_codes = self.installed_codes()
        search_text = self.search.get().strip().lower()
        quality = self.quality.get().strip()

        for item in self.tree.get_children():
            self.tree.delete(item)

        self.filtered_codes = []
        # Installed voices are always listed, so they can be managed offline too.
        for voice_code in sorted(installed_codes.union(self.catalog)):
            info = self.catalog.get(voice_code)
            label = label_for_piper_voice(voice_code, info)
            voice_quality = info.get("quality", "") if info is not None else voice_code.rsplit("-", 1)[-1]
            haystack = f"{label} {voice_code}".lower()
            is_installed = voice_code in installed_codes

            if search_text and search_text not in haystack:
                continue
            if quality != "all" and voice_quality != quality:
                continue
            if self.installed_only.get() and not is_installed:
                continue

            self.filtered_codes.append(voice_code)
            self.tree.insert(
                "",
                "end",
                iid=voice_code,
                values=(label, voice_code, voice_quality, "Yes" if is_installed else "No"),
            )

        shown = f"{len(self.filtered_codes)} voice(s) shown."
        self.status.set(f"{shown} {self.catalog_error}".strip())

    def selected_voice_code(self) -> str | None:
        selection = self.tree.selection()
        if not selection:
            show_info(self.window, "No selection", "Select a Piper voice first.")
            return None
        return selection[0]

    def download_selected(self) -> None:
        voice_code = self.selected_voice_code()
        if not voice_code or self.downloading:
            return

        self.downloading = True
        self.download_button.configure(state="disabled")
        self.status.set(f"Downloading {voice_code}...")
        threading.Thread(target=self._download_voice_worker, args=(voice_code,), daemon=True).start()

    def _voice_ready(self, voice_code: str, message: str) -> None:
        if self.window.winfo_exists():
            self.app.reload_piper_voices(preferred_code=voice_code)
            self.apply_filters()
            self.status.set(message)
        else:
            # The window was closed meanwhile: offer the voice, but leave the
            # language and voice chosen in the main window alone.
            self.app.reload_piper_voices()

    def _download_voice_worker(self, voice_code: str) -> None:
        from http.client import HTTPException

        try:
            PIPER_VOICE_DIR.mkdir(parents=True, exist_ok=True)
            info = self.catalog.get(voice_code, {})
            files = piper_download_files(info, PIPER_VOICE_DIR)

            if not files:
                self.window.after(0, lambda: self._voice_ready(voice_code, f"{voice_code} is already installed."))
                return

            total_bytes = sum(file.size_bytes for file in files)
            completed_bytes = 0
            _call_in_window(self.window, self._show_download_progress)

            def on_progress(done: int, _total: int) -> None:
                self._schedule_progress_update(completed_bytes + done, total_bytes)

            for index, file in enumerate(files, start=1):
                self._schedule_download_status(
                    f"Downloading {voice_code} — {file.local_path.name} ({index}/{len(files)})"
                )
                stream_download(piper_download_url(file.rel_path), file.local_path, on_progress)
                completed_bytes += file.size_bytes
            _call_in_window(self.window, lambda: self._apply_download_progress(total_bytes, total_bytes))
        except (OSError, ValueError, RuntimeError, HTTPException) as exc:
            error_message = f"{voice_code} could not be downloaded: {exc}. Choose Download to try again."
            self.app.enqueue_log(error_message)
            _call_in_window(self.window, lambda: self.status.set(error_message))
        else:
            self.window.after(0, lambda: self._voice_ready(voice_code, f"Downloaded {voice_code}."))
        finally:
            self.window.after(0, self._on_download_finished)

    def _on_download_finished(self) -> None:
        self.downloading = False
        if self.window.winfo_exists():
            self.download_button.configure(state="normal")
            self._hide_download_progress()

    def _schedule_download_status(self, message: str) -> None:
        _call_in_window(self.window, lambda: self.status.set(message))

    def _show_download_progress(self) -> None:
        self.download_progress["value"] = 0
        self.progress_text.set("0%")
        self.progress_row.grid()

    def _hide_download_progress(self) -> None:
        self.progress_row.grid_remove()
        self.progress_text.set("")
        self.download_progress["value"] = 0

    def _schedule_progress_update(self, done: int, total: int) -> None:
        if self._progress_update_queued:
            return
        now = time.monotonic()
        if now - self._last_progress_update < PROGRESS_UPDATE_INTERVAL:
            return
        self._progress_update_queued = True
        self._last_progress_update = now
        _call_in_window(self.window, lambda: self._apply_download_progress(done, total))

    def _apply_download_progress(self, done: int, total: int) -> None:
        self._progress_update_queued = False
        if total <= 0:
            self.progress_text.set("…")
            return
        percent = min(100.0, done * 100.0 / total)
        self.download_progress["value"] = percent
        self.progress_text.set(f"{percent:.0f}%")

    def delete_selected(self) -> None:
        if self.downloading:
            show_info(self.window, "Busy", "Wait for the current download to finish first.")
            return
        voice_code = self.selected_voice_code()
        if not voice_code:
            return
        if not piper_voice_files(voice_code, PIPER_VOICE_DIR):
            show_info(self.window, "Not installed", f"'{voice_code}' is not installed, so there is nothing to delete.")
            return
        if is_bundled_piper_voice(voice_code):
            show_info(
                self.window,
                "Bundled voice",
                f"'{voice_code}' ships with the app and is restored by the setup script, "
                "so it cannot be deleted here.",
            )
            return
        removed = piper_voice_files(voice_code, PIPER_VOICE_DIR)
        names = ", ".join(path.name for path in removed)
        confirmed = ask_yes_no(
            self.window,
            "Delete voice",
            f"Delete installed voice '{voice_code}'?\n\nFiles:\n{names}\n\n"
            "You can re-download it from this wizard at any time.",
        )
        if not confirmed:
            return
        delete_piper_voice(voice_code, PIPER_VOICE_DIR)
        label = self.app.find_piper_label_by_code(voice_code)
        if label is not None and getattr(self.app, "settings", {}).get("default_piper_voice_label") == label:
            self.app.set_default_piper_voice(DEFAULT_PIPER_VOICE_LABEL)
        self.app.reload_piper_voices()
        self.apply_filters()
        self.status.set(f"Deleted {voice_code}.")

    def play_sample(self) -> None:
        if self.previewing:
            self._stop_preview()
            return
        voice_code = self.selected_voice_code()
        if not voice_code or self.downloading:
            return
        if not piper_voice_files(voice_code, PIPER_VOICE_DIR):
            show_info(
                self.window,
                "Voice not installed",
                f"'{voice_code}' is not installed yet. Download it first, or use "
                "'Open Sample Page' to hear the official sample in your browser.",
            )
            return
        self.previewing = True
        self.preview_stop_event = threading.Event()
        self.play_sample_button.configure(text="Stop sample")
        self.status.set(f"Preparing sample for {voice_code}...")
        threading.Thread(
            target=self._preview_worker,
            args=(voice_code, self.preview_stop_event),
            daemon=True,
        ).start()

    def _stop_preview(self) -> None:
        self.preview_stop_event.set()
        self.app.player.stop(quiet=True)

    def _preview_worker(self, voice_code: str, stop_event: threading.Event) -> None:
        preview_path: Path | None = None
        try:
            language = piper_language_of_code(voice_code)
            preview_dir = PREVIEW_OUTPUT_PATH.resolve().parent
            preview_dir.mkdir(parents=True, exist_ok=True)
            preview_path = preview_dir / f"voice-preview-{voice_code}-{time.time_ns()}.wav"
            request = SynthesisRequest(
                text=piper_preview_text(language),
                language=language,
                output_file=preview_path,
                engine=ENGINE_PIPER,
                piper_voice_label="",
                piper_voice_code=voice_code,
                speaker_name="",
                speaker_wav="",
            )
            self.app.service.synthesize(request)
            self._schedule_download_status(f"Playing sample for {voice_code}.")
            self.app.player.play_blocking(preview_path, stop_event)
        except Exception as exc:
            error_message = str(exc)
            _call_in_window(self.window, lambda: self.status.set(f"The sample could not be played: {error_message}"))
        finally:
            if preview_path is not None:
                try:
                    preview_path.unlink(missing_ok=True)
                except OSError:
                    pass
            _call_in_window(self.window, self._preview_finished)

    def _preview_finished(self) -> None:
        self.previewing = False
        self.play_sample_button.configure(text="Play sample")

    def open_sample_page(self) -> None:
        voice_code = self.selected_voice_code()
        if not voice_code:
            return
        info = self.catalog.get(voice_code, {})
        try:
            webbrowser.open_new_tab(piper_sample_url(voice_code, info))
        except Exception as exc:
            show_error(self.window, "Unable to Open Sample", str(exc))
        else:
            self.status.set(f"Opened sample page for {voice_code}.")

    def set_selected_default(self) -> None:
        voice_code = self.selected_voice_code()
        if not voice_code:
            return

        label = self.app.find_piper_label_by_code(voice_code)
        if label is None:
            show_info(self.window, "Voice not available", "Download the voice first, then set it as default.")
            return

        self.app.set_default_piper_voice(label)
        self.status.set(f"Default Piper voice set to {voice_code}.")

    def _rebuild_styles(self) -> None:
        """Refresh wizard styles after theme change."""
        self.tree.configure(style="Treeview")
        self.window.update_idletasks()


class DocumentToAudioWizard:
    MP3_PRESETS = MP3_QUALITY_PRESETS
    OGG_PRESETS = OGG_QUALITY_PRESETS
    MAX_MERGE_CHUNKS = MAX_MERGE_CHUNKS
    STOPPED_MESSAGE = "Stopped."
    NO_TEXT_MESSAGE = "no readable text found (scanned pages need text recognition first)"

    def __init__(self, app: "App") -> None:
        self.app = app
        self.window = Toplevel(app.root)
        self.window.transient(app.root)
        self.window.title("Document to Audio Converter")
        self.window.geometry("1040x840")

        self.documents: list[Path] = []
        self.doc_status: dict[Path, str] = {}
        self.extracted_texts: dict[ChapterEntry, str] = {}
        self.chunk_counts: dict[ChapterEntry, int] = {}
        self._chapter_entries: dict[Path, list[ChapterEntry]] = {}
        self._total_chunks: int = 0

        self.worker: threading.Thread | None = None
        self._processing = False
        self._failed_documents: dict[Path, str] = {}
        self.pause_event = threading.Event()
        self.pause_event.set()
        self.stop_event = threading.Event()

        settings = getattr(app, "settings", {})
        saved_format = str(settings.get("audio", {}).get("default_format", "MP3"))
        self.output_format = StringVar(
            value=saved_format if saved_format in SUPPORTED_OUTPUT_FORMATS.values() else "MP3"
        )
        self.quality_preset = StringVar(value=self._saved_quality(self.output_format.get()))
        self.merge_files = BooleanVar(value=False)
        saved_folder = str(settings.get("paths", {}).get("output_folder") or get_default_music_folder())
        self.output_folder = StringVar(value=str(Path(saved_folder).expanduser().resolve()))
        self.split_chapters = BooleanVar(value=False)
        self.repeat_sentences = BooleanVar(value=False)
        self.chapter_level = StringVar(value="all")

        self.wizard_speed = DoubleVar(value=self.app.speed.get())

        self.from_page = StringVar(value="")
        self.to_page = StringVar(value="")
        self.page_range_error = StringVar(value="")
        document_settings = settings.get("document_conversion", {})
        self.skip_page_range_conversion_warning = BooleanVar(
            value=bool(document_settings.get("skip_page_range_conversion_warning", False))
        )

        initial_lang = app.language.get().strip() or "hu"
        self.wizard_language = StringVar(value=initial_lang)
        self.wizard_language_display = StringVar(value=language_display_name(initial_lang))
        self.wizard_engine = StringVar(value=app.engine.get())
        self.wizard_piper_voice_label = StringVar(value=app.piper_voice_label.get())
        self.wizard_speaker_name = StringVar(value=app.speaker_name.get())
        self.wizard_pocket_voice = StringVar(value=pocket_default_voice(initial_lang))
        self.wizard_speaker_wav = StringVar(value=app.speaker_wav.get())
        self.wizard_voice_label = StringVar(value="Voice")
        self._syncing_wizard = False

        self.phase_text = StringVar(value="")
        self.overall_text = StringVar(value="Idle")
        self.file_text = StringVar(value="")
        self.pause_button_text = StringVar(value="Pause")

        self._build_ui()
        self._on_split_chapters_toggled()
        self._on_format_changed()
        self._on_wizard_speed_changed()
        self.output_format.trace_add("write", self._on_format_changed)
        self.from_page.trace_add("write", self._on_page_range_changed)
        self.to_page.trace_add("write", self._on_page_range_changed)
        self.wizard_language_display.trace_add("write", self._on_wizard_language_changed)
        self.wizard_engine.trace_add("write", self._on_wizard_engine_changed)
        self.wizard_speaker_wav.trace_add("write", self._on_wizard_engine_changed)
        self._on_wizard_engine_changed()
        self._set_buttons_state(processing=False)
        self._on_page_range_changed()
        self.window.protocol("WM_DELETE_WINDOW", self._on_close)
        _bind_escape(self.window, self._on_close)

    def _saved_quality(self, output_format: str) -> str:
        """The quality chosen in Settings for this format, or its default."""
        audio = getattr(self.app, "settings", {}).get("audio", {})
        if output_format == "WAV":
            return "Lossless (no quality setting)"
        key, presets = ("ogg_quality", self.OGG_PRESETS) if output_format == "OGG" else ("mp3_quality", self.MP3_PRESETS)
        saved = str(audio.get(key, ""))
        return saved if saved in presets else str(DEFAULT_AUDIO_SETTINGS[key])

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.window, padding=12)
        frame.pack(fill="both", expand=True)

        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 8))
        header.columnconfigure(0, weight=1)

        ttk.Label(header, text="Documents to audio", style="Header.TLabel").grid(
            row=0, column=0, sticky="w"
        )

        header_actions = ttk.Frame(header)
        header_actions.grid(row=0, column=1, sticky="e")
        self.start_button = ttk.Button(
            header_actions, text="Start", style="Accent.TButton", command=self._start_processing
        )
        self.start_button.pack(side="left")
        self.pause_button = icon_button(
            header_actions, "pause", textvariable=self.pause_button_text, command=self._toggle_pause
        )
        self.pause_button.pack(side="left", padx=(8, 0))
        self.stop_button = icon_button(
            header_actions, "stop", text="Stop", command=self._stop_processing
        )
        self.stop_button.pack(side="left", padx=(8, 0))
        icon_button(header_actions, "close", text="Close", command=self._on_close).pack(
            side="left", padx=(8, 0)
        )

        # Reserve the bottom of the window for settings + progress FIRST, so the
        # progress bars are always on screen when the window opens. The document
        # list then expands into whatever space is left above them.
        bottom = ttk.Frame(frame)
        bottom.pack(side="bottom", fill="x")

        docs_frame = ttk.LabelFrame(frame, text="Documents", padding=10)
        docs_frame.pack(fill="both", expand=True)
        docs_frame.columnconfigure(0, weight=1)
        docs_frame.rowconfigure(1, weight=1)

        doc_actions = ttk.Frame(docs_frame)
        doc_actions.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        icon_button(doc_actions, "add", text="Add documents", command=self._add_documents).pack(side="left")
        icon_button(doc_actions, "remove", text="Remove selected", command=self._remove_selected).pack(side="left", padx=(8, 0))
        icon_button(doc_actions, "clear", text="Clear all", command=self._clear_all).pack(side="right")

        columns = ("filename", "format", "size", "status")
        self.tree = ttk.Treeview(docs_frame, columns=columns, show="headings", height=3)
        self.tree.heading("filename", text="Filename", anchor="w")
        self.tree.heading("format", text="Format")
        self.tree.heading("size", text="Size")
        self.tree.heading("status", text="Status", anchor="w")
        self.tree.column("filename", width=360)
        self.tree.column("format", width=70, anchor="center")
        self.tree.column("size", width=80, anchor="center")
        self.tree.column("status", width=280)
        self.tree.grid(row=1, column=0, sticky="nsew")

        scrollbar = ttk.Scrollbar(docs_frame, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)

        settings_frame = ttk.LabelFrame(bottom, text="Output settings", padding=10)
        settings_frame.pack(fill="x", pady=(8, 0))
        settings_frame.columnconfigure(1, weight=1)
        settings_frame.columnconfigure(3, weight=1)
        settings_frame.columnconfigure(5, weight=1)

        # Language first, then engine — same model as the main window.
        ttk.Label(settings_frame, text="Language").grid(row=0, column=0, sticky="w", pady=4)
        self.wizard_language_box = ttk.Combobox(
            settings_frame,
            textvariable=self.wizard_language_display,
            values=[language_display_name(c) for c in available_languages(self.app.piper_voice_options)],
            state="readonly",
            width=14,
        )
        self.wizard_language_box.grid(row=0, column=1, sticky="w", pady=4, padx=(0, 18))

        ttk.Label(settings_frame, text="Engine").grid(row=0, column=2, sticky="w", pady=4)
        self.wizard_engine_box = ttk.Combobox(
            settings_frame,
            textvariable=self.wizard_engine,
            values=[ENGINE_AUTO, ENGINE_PIPER, ENGINE_XTTS, ENGINE_POCKET],
            state="readonly",
            width=14,
        )
        self.wizard_engine_box.grid(row=0, column=3, sticky="w", pady=4, padx=(0, 18))

        ttk.Label(settings_frame, text="Format").grid(row=0, column=4, sticky="w", pady=4)
        self.format_box = ttk.Combobox(
            settings_frame,
            textvariable=self.output_format,
            values=list(SUPPORTED_OUTPUT_FORMATS.values()),
            state="readonly",
            width=10,
        )
        self.format_box.grid(row=0, column=5, sticky="w", pady=4)

        # Adaptive voice control: Piper voice list, Pocket voice list, or XTTS
        # speaker name — whichever the resolved engine uses.
        ttk.Label(settings_frame, textvariable=self.wizard_voice_label).grid(
            row=1, column=0, sticky="w", pady=4
        )
        wizard_voice_area = ttk.Frame(settings_frame)
        wizard_voice_area.grid(row=1, column=1, columnspan=3, sticky="ew", pady=4)
        wizard_voice_area.columnconfigure(0, weight=1)
        self.wizard_piper_voice_box = ttk.Combobox(
            wizard_voice_area,
            textvariable=self.wizard_piper_voice_label,
            values=list(self.app.piper_voice_options.keys()),
            state="readonly",
        )
        self.wizard_pocket_voice_box = ttk.Combobox(
            wizard_voice_area,
            textvariable=self.wizard_pocket_voice,
            values=POCKET_PREDEFINED_VOICES,
            state="readonly",
        )
        self.wizard_speaker_name_entry = ttk.Entry(
            wizard_voice_area, textvariable=self.wizard_speaker_name
        )
        for widget in (
            self.wizard_piper_voice_box,
            self.wizard_pocket_voice_box,
            self.wizard_speaker_name_entry,
        ):
            widget.grid(row=0, column=0, sticky="ew")
            widget.grid_remove()
        self.wizard_voice_preview_button = icon_button(
            wizard_voice_area, "preview",
            width=3,
            padding=(2, 2),
            command=self.preview_selected_voice,
        )
        self.wizard_voice_preview_button.grid(row=0, column=1, padx=(4, 12))
        self.app.voice_preview_buttons.append(self.wizard_voice_preview_button)
        add_tooltip(self.wizard_voice_preview_button, "Preview selected voice; click again to stop")

        ttk.Label(settings_frame, text="Quality").grid(row=1, column=4, sticky="w", pady=4)
        self.quality_box = ttk.Combobox(
            settings_frame,
            textvariable=self.quality_preset,
            values=list(self.MP3_PRESETS.keys()),
            state="readonly",
            width=22,
        )
        self.quality_box.grid(row=1, column=5, sticky="w", pady=4)

        ttk.Label(settings_frame, text="Reference WAV").grid(row=2, column=0, sticky="w", pady=4)
        self.wizard_speaker_wav_entry = ttk.Entry(
            settings_frame, textvariable=self.wizard_speaker_wav
        )
        self.wizard_speaker_wav_entry.grid(row=2, column=1, columnspan=4, sticky="ew", pady=4)
        self.wizard_speaker_wav_button = icon_button(
            settings_frame, "browse", text="Browse", command=self._pick_wizard_reference_wav
        )
        self.wizard_speaker_wav_button.grid(row=2, column=5, sticky="w", pady=4, padx=(8, 0))

        self.wizard_speed_label = ttk.Label(settings_frame, text="Speed: 1.0x")
        self.wizard_speed_label.grid(row=3, column=0, sticky="w", pady=4)
        self.wizard_speed_slider = ttk.Scale(
            settings_frame,
            from_=0.5,
            to=2.0,
            variable=self.wizard_speed,
            orient="horizontal",
            command=self._on_wizard_speed_changed,
        )
        self.wizard_speed_slider.grid(row=3, column=1, columnspan=5, sticky="ew", pady=4)

        # One shared row for the reading options leaves the height to the document list.
        split_row = ttk.Frame(settings_frame)
        split_row.grid(row=4, column=0, columnspan=6, sticky="ew", pady=4)
        ttk.Checkbutton(
            split_row,
            text="Merge all documents into one audio file",
            variable=self.merge_files,
        ).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(
            split_row,
            text="Repeat each sentence",
            variable=self.repeat_sentences,
        ).pack(side="left", padx=(0, 16))
        self.split_chapters_check = ttk.Checkbutton(
            split_row,
            text="Split by chapter (experimental)",
            variable=self.split_chapters,
            command=self._on_split_chapters_toggled,
        )
        self.split_chapters_check.pack(side="left")
        ttk.Label(split_row, text="Level:").pack(side="left", padx=(12, 4))
        self.chapter_level_box = ttk.Combobox(
            split_row,
            textvariable=self.chapter_level,
            values=["all", "h1", "h1-h2", "h1-h3"],
            state="readonly",
            width=8,
        )
        self.chapter_level_box.pack(side="left")

        ttk.Label(settings_frame, text="Output folder").grid(row=5, column=0, sticky="w", pady=4)
        ttk.Entry(settings_frame, textvariable=self.output_folder).grid(
            row=5, column=1, columnspan=4, sticky="ew", pady=4
        )
        icon_button(settings_frame, "folder", text="Browse", command=self._pick_output_folder).grid(
            row=5, column=5, sticky="w", pady=4, padx=(8, 0)
        )

        ttk.Label(settings_frame, text="Pages (all formats)").grid(row=6, column=0, sticky="w", pady=4)
        page_row = ttk.Frame(settings_frame)
        page_row.grid(row=6, column=1, columnspan=5, sticky="w", pady=4)
        ttk.Label(page_row, text="From:").pack(side="left")
        self.from_page_entry = ttk.Entry(page_row, textvariable=self.from_page, width=6)
        self.from_page_entry.pack(side="left", padx=(4, 12))
        ttk.Label(page_row, text="To:").pack(side="left")
        self.to_page_entry = ttk.Entry(page_row, textvariable=self.to_page, width=6)
        self.to_page_entry.pack(side="left", padx=(4, 0))
        ttk.Label(page_row, textvariable=self.page_range_error, style="ValidationError.TLabel").pack(
            side="left", padx=(12, 0)
        )
        ttk.Checkbutton(
            page_row, text="Skip warnings", variable=self.skip_page_range_conversion_warning
        ).pack(side="left", padx=(12, 0))

        progress_frame = ttk.LabelFrame(bottom, text="Progress", padding=10)
        progress_frame.pack(fill="x", pady=(8, 0))
        progress_frame.columnconfigure(0, weight=1)

        ttk.Label(progress_frame, textvariable=self.phase_text, style="Hint.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )

        ttk.Label(progress_frame, text="Overall:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(progress_frame, textvariable=self.overall_text, style="Hint.TLabel").grid(
            row=1, column=1, sticky="e", pady=(6, 0)
        )
        self.overall_bar = ttk.Progressbar(progress_frame, orient="horizontal", mode="determinate", maximum=100)
        self.overall_bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(2, 6))

        ttk.Label(progress_frame, text="File:").grid(row=3, column=0, sticky="w")
        ttk.Label(progress_frame, textvariable=self.file_text, style="Hint.TLabel").grid(
            row=3, column=1, sticky="e"
        )
        self.file_bar = ttk.Progressbar(progress_frame, orient="horizontal", mode="determinate", maximum=100)
        self.file_bar.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(2, 0))

        # Ask the layout itself how much room it needs, so larger fonts still fit.
        self.window.update_idletasks()
        self.window.minsize(
            min(max(940, frame.winfo_reqwidth()), self.window.winfo_screenwidth()),
            min(frame.winfo_reqheight(), self.window.winfo_screenheight() - 60),
        )
        space_form_labels(settings_frame)

    def _on_wizard_speed_changed(self, *args) -> None:
        if not hasattr(self, "wizard_speed_label"):
            return
        speed_val = round(self.wizard_speed.get(), 1)
        self.wizard_speed_label.configure(text=f"Speed: {speed_val:.1f}x")

    def _page_field_errors(self) -> dict[str, str]:
        from_str = self.from_page.get().strip()
        to_str = self.to_page.get().strip()
        errors: dict[str, str] = {}

        values: dict[str, int] = {}
        for field, raw_value, label in (
            ("from", from_str, "From page"),
            ("to", to_str, "To page"),
        ):
            if not raw_value:
                continue
            if not raw_value.isdecimal():
                errors[field] = f"{label} must be a whole number."
                continue
            value = int(raw_value)
            if value < 1:
                errors[field] = f"{label} must be at least 1."
                continue
            values[field] = value

        if "from" in values and "to" in values and values["from"] > values["to"]:
            message = "From page must not exceed To page."
            errors.setdefault("from", message)
            errors.setdefault("to", message)

        return errors

    def _page_range_error_message(self) -> str:
        messages = list(dict.fromkeys(self._page_field_errors().values()))
        return " ".join(messages)

    def _on_page_range_changed(self, *_args) -> None:
        field_errors = self._page_field_errors()
        self.page_range_error.set(" ".join(dict.fromkeys(field_errors.values())))

        for field, entry_name in (("from", "from_page_entry"), ("to", "to_page_entry")):
            entry = getattr(self, entry_name, None)
            if entry is not None:
                entry.configure(style="Invalid.TEntry" if field in field_errors else "TEntry")

        self._update_start_button_state()

    def _update_start_button_state(self) -> None:
        start_button = getattr(self, "start_button", None)
        if start_button is None:
            return
        can_start = bool(self.documents) and not self._page_field_errors() and not self._processing
        start_button.configure(state="normal" if can_start else "disabled")

    def _parse_page_range(self) -> tuple[int | None, int | None]:
        error = self._page_range_error_message()
        if error:
            raise ValueError(error)

        from_str = self.from_page.get().strip()
        to_str = self.to_page.get().strip()
        from_page = int(from_str) if from_str else None
        to_page = int(to_str) if to_str else None
        return from_page, to_page

    def _resolved_wizard_engine(self) -> str:
        return select_engine(
            self.wizard_engine.get(),
            self.wizard_language.get(),
            bool(self.wizard_speaker_wav.get().strip()),
            self.app.piper_voice_options,
        )

    def _on_wizard_language_changed(self, *_args) -> None:
        self.wizard_language.set(
            language_code_from_display(self.wizard_language_display.get())
        )
        self._on_wizard_engine_changed()

    def _on_wizard_engine_changed(self, *_args) -> None:
        if getattr(self, "_syncing_wizard", False):
            return
        self._syncing_wizard = True
        try:
            self._sync_wizard_voice_settings()
        finally:
            self._syncing_wizard = False

    def _sync_wizard_voice_settings(self) -> None:
        language = self.wizard_language.get()

        supported = engines_supporting_language(language, self.app.piper_voice_options)
        engine_values = [ENGINE_AUTO] + supported
        if hasattr(self, "wizard_engine_box"):
            self.wizard_engine_box.configure(values=engine_values)
        if self.wizard_engine.get() not in engine_values:
            self.app.enqueue_log(
                f"{self.wizard_engine.get()} can't speak {language_display_name(language)} "
                "— switched to Auto."
            )
            self.wizard_engine.set(ENGINE_AUTO)

        resolved = self._resolved_wizard_engine()

        if resolved == ENGINE_PIPER and hasattr(self, "wizard_piper_voice_box"):
            labels = piper_voices_for_language(self.app.piper_voice_options, language) or list(
                self.app.piper_voice_options.keys()
            )
            self.wizard_piper_voice_box.configure(values=labels)
            if self.wizard_piper_voice_label.get() not in labels and labels:
                preferred_label = default_piper_voice_for_language(
                    self.app.settings, language, self.app.piper_voice_options
                )
                self.wizard_piper_voice_label.set(preferred_label or labels[0])

        if resolved == ENGINE_POCKET and is_pocket_default_voice(self.wizard_pocket_voice.get().strip()):
            self.wizard_pocket_voice.set(pocket_default_voice(language))

        self._show_wizard_voice_widget(resolved)

        clone_applicable = self.wizard_engine.get() == ENGINE_AUTO or resolved in (ENGINE_XTTS, ENGINE_POCKET)
        clone_state = "normal" if clone_applicable else "disabled"
        if hasattr(self, "wizard_speaker_wav_entry"):
            self.wizard_speaker_wav_entry.configure(state=clone_state)
            self.wizard_speaker_wav_button.configure(state=clone_state)

    def preview_selected_voice(self) -> None:
        language = self.wizard_language.get().strip() or "en"
        engine = self.wizard_engine.get().strip() or ENGINE_AUTO
        speaker_wav = self.wizard_speaker_wav.get().strip()
        resolved = select_engine(
            engine, language, bool(speaker_wav), self.app.piper_voice_options
        )
        label = self.wizard_piper_voice_label.get().strip() or DEFAULT_PIPER_VOICE_LABEL
        metadata = self.app.piper_voice_options.get(label, get_piper_voice_metadata(label))
        if resolved == ENGINE_POCKET:
            speaker_name = self.wizard_pocket_voice.get().strip() or pocket_default_voice(language)
        else:
            speaker_name = self.wizard_speaker_name.get().strip() or DEFAULT_SPEAKER
        request = SynthesisRequest(
            text=piper_preview_text(language),
            language=language,
            output_file=PREVIEW_OUTPUT_PATH,
            engine=engine,
            piper_voice_label=label,
            piper_voice_code=metadata["code"],
            speaker_name=speaker_name,
            speaker_wav=speaker_wav,
            speed=round(self.wizard_speed.get(), 1),
        )
        self.app.toggle_voice_preview(request, self.wizard_voice_preview_button)

    def _show_wizard_voice_widget(self, resolved: str) -> None:
        specs = {
            ENGINE_PIPER: (getattr(self, "wizard_piper_voice_box", None), "Piper voice", "readonly"),
            ENGINE_POCKET: (getattr(self, "wizard_pocket_voice_box", None), "Pocket voice", "readonly"),
            ENGINE_XTTS: (getattr(self, "wizard_speaker_name_entry", None), "Built-in speaker", "normal"),
        }
        active = specs.get(resolved, specs[ENGINE_PIPER])
        if hasattr(self, "wizard_voice_label"):
            self.wizard_voice_label.set(active[1])
        for engine_key, (widget, _label, active_state) in specs.items():
            if widget is None:
                continue
            if engine_key == resolved:
                widget.configure(state=active_state)
                widget.grid()
            else:
                widget.configure(state="disabled")
                widget.grid_remove()

    def _on_format_changed(self, *_args) -> None:
        if not hasattr(self, "quality_box"):
            return
        fmt = self.output_format.get()
        if fmt == "WAV":
            presets = [self._saved_quality(fmt)]
        else:
            presets = list(self.OGG_PRESETS if fmt == "OGG" else self.MP3_PRESETS)
        if self.quality_preset.get() not in presets:
            self.quality_preset.set(self._saved_quality(fmt))
        self.quality_box.configure(values=presets, state="disabled" if fmt == "WAV" else "readonly")

    def _on_split_chapters_toggled(self) -> None:
        enabled = self.split_chapters.get()
        if hasattr(self, "chapter_level_box"):
            self.chapter_level_box.configure(state="readonly" if enabled else "disabled")
        # A running job works from its own snapshot; the new choice applies to the next one.
        if self._processing or not self.extracted_texts:
            return
        for doc_path in self.documents:
            self._update_doc_status(doc_path, "Ready")
        self._reset_results()

    def _reset_results(self) -> None:
        self.extracted_texts.clear()
        self.chunk_counts.clear()
        self._chapter_entries.clear()
        self._failed_documents.clear()
        self._total_chunks = 0

    def _add_documents(self) -> None:
        paths = ask_open_files_top(
            self.window, title="Select documents", filetypes=DocumentExtractor.file_types()
        )
        rejected: list[str] = []
        for path_str in paths:
            path = Path(path_str)
            if path.suffix.lower() not in DocumentExtractor.SUPPORTED:
                rejected.append(path.name)
                continue
            if path not in self.documents:
                self.documents.append(path)
                self.doc_status[path] = "Ready"
        if rejected:
            show_info(
                self.window,
                "Unsupported format skipped",
                f"Skipped (unsupported format): {', '.join(rejected)}.\nSupported: {', '.join(DocumentExtractor.SUPPORTED)}",
            )
        self._refresh_tree()

    def _remove_selected(self) -> None:
        selection = self.tree.selection()
        for iid in selection:
            path = Path(iid)
            if path in self.documents:
                self.documents.remove(path)
                self.doc_status.pop(path, None)
        self._refresh_tree()

    def _clear_all(self) -> None:
        self.documents.clear()
        self.doc_status.clear()
        self._refresh_tree()

    def _pick_output_folder(self) -> None:
        folder = ask_directory_top(
            self.window,
            title="Choose output folder",
            initialdir=self.output_folder.get(),
        )
        if folder:
            self.output_folder.set(folder)

    def _prepare_output_folder(self) -> Path | None:
        """Create the chosen output folder, offering another choice if it cannot be used."""
        while True:
            raw_folder = self.output_folder.get().strip()
            if not raw_folder:
                show_error(self.window, "Output folder needed", "Please choose a folder for the finished audio.")
                return None
            folder = Path(raw_folder).expanduser()
            try:
                folder.mkdir(parents=True, exist_ok=True)
                usable = os.access(folder, os.W_OK)
            except OSError:
                usable = False
            if usable:
                return folder
            if not ask_yes_no(
                self.window,
                "Output folder not writable",
                f"Audio cannot be saved in '{folder}'. Would you like to choose a different folder?",
            ):
                return None
            self._pick_output_folder()
            if self.output_folder.get().strip() == raw_folder:
                return None

    def _pick_wizard_reference_wav(self) -> None:
        path = ask_open_file_top(
            self.window,
            title="Choose reference voice WAV",
            filetypes=[("Audio files", "*.wav *.mp3 *.m4a *.flac"), ("All files", "*.*")],
        )
        if path:
            self.wizard_speaker_wav.set(path)

    def _refresh_tree(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for path in self.documents:
            size_kb = path.stat().st_size / 1024 if path.exists() else 0
            self.tree.insert(
                "",
                "end",
                iid=str(path),
                values=(
                    path.name,
                    DocumentExtractor.SUPPORTED.get(path.suffix.lower(), "Unknown"),
                    f"{size_kb:.0f} KB" if size_kb < 1024 else f"{size_kb / 1024:.1f} MB",
                    self.doc_status.get(path, "Ready"),
                ),
            )
        self._update_start_button_state()

    def _set_buttons_state(self, processing: bool) -> None:
        self._processing = processing
        self._update_start_button_state()
        for name in ("pause_button", "stop_button"):
            button = getattr(self, name, None)
            if button is not None:
                button.configure(state="normal" if processing else "disabled")
        self.pause_button_text.set("Pause")

    def _start_processing(self) -> None:
        if self._processing:
            return
        if not self.documents:
            show_info(self.window, "No documents", "Add at least one document first.")
            return
        page_range_error = self._page_range_error_message()
        if page_range_error:
            self._on_page_range_changed()
            show_error(self.window, "Invalid page range", page_range_error)
            return

        output_folder = self._prepare_output_folder()
        if output_folder is None:
            return
        from_page, to_page = self._parse_page_range()
        run = DocumentConversionRun(
            documents=tuple(self.documents), output_folder=output_folder, from_page=from_page, to_page=to_page,
            merge_files=self.merge_files.get(), split_chapters=self.split_chapters.get(), chapter_level=self.chapter_level.get(),
            output_format=self.output_format.get(), quality_preset=self.quality_preset.get(),
            piper_voice_label=self.wizard_piper_voice_label.get(), language=self.wizard_language.get(),
            engine=self.wizard_engine.get(), speaker_name=self.wizard_speaker_name.get(),
            pocket_voice=self.wizard_pocket_voice.get(), speaker_wav=self.wizard_speaker_wav.get(), speed=round(self.wizard_speed.get(), 1),
            repeat_sentences=self.repeat_sentences.get(),
        )
        non_pdf_documents = [path.name for path in run.documents if path.suffix.lower() != ".pdf"]
        if (run.from_page is not None or run.to_page is not None) and non_pdf_documents and not self.skip_page_range_conversion_warning.get():
            names = "\n".join(non_pdf_documents)
            if not ask_yes_no(
                self.window,
                "Page range conversion",
                f"These files will be rendered to temporary PDFs so the selected pages can be used:\n{names}\n\nContinue?",
            ):
                return
        if hasattr(self.app, "settings"):
            self.app.settings.setdefault("document_conversion", {})[
                "skip_page_range_conversion_warning"
            ] = self.skip_page_range_conversion_warning.get()
            save_app_settings(self.app.settings)
        resolved_engine = select_engine(
            run.engine, run.language, bool(run.speaker_wav.strip()), self.app.piper_voice_options
        )
        if resolved_engine == ENGINE_XTTS and not self.app.ensure_xtts_license_acceptance():
            return

        self.doc_status = {p: "Queued" for p in self.documents}
        self._reset_results()
        self._refresh_tree()

        self._set_buttons_state(processing=True)
        self.stop_event.clear()
        self.pause_event.set()

        self.worker = threading.Thread(target=self._run_processing, args=(run,), daemon=True)
        self.worker.start()

    def _run_processing(self, run: DocumentConversionRun) -> None:
        try:
            with proc.stoppable(self.stop_event):
                self._do_extraction(run)
            if not self.stop_event.is_set():
                self._do_preparation(run)
            if self.stop_event.is_set():
                finished = False
            elif run.merge_files:
                finished = self._do_synthesis_merged(run)
            else:
                finished = self._do_synthesis_per_file(run)
        except Exception as exc:  # engines and parsers raise their own types; report, never hang
            self.app.enqueue_log(f"Document wizard error: {exc}")
            self._finish(f"Error: {exc}")
            return
        if not finished:
            self._finish(self.STOPPED_MESSAGE)

    def _record_failure(self, doc_path: Path, reason: str) -> None:
        self._failed_documents.setdefault(doc_path, reason)
        self.app.enqueue_log(f"{doc_path.name} could not be converted: {reason}")
        _call_in_window(self.window, lambda: self._update_doc_status(doc_path, f"Failed: {reason}"))

    def _do_extraction(self, run: DocumentConversionRun | None = None) -> None:
        if run is None:
            from_page, to_page = self._parse_page_range()
            run = DocumentConversionRun(tuple(self.documents), Path(self.output_folder.get()), from_page, to_page, self.merge_files.get(), self.split_chapters.get(), self.chapter_level.get(), self.output_format.get(), self.quality_preset.get(), self.wizard_piper_voice_label.get(), self.wizard_language.get(), self.wizard_engine.get(), self.wizard_speaker_name.get(), self.wizard_pocket_voice.get(), self.wizard_speaker_wav.get(), round(self.wizard_speed.get(), 1), self.repeat_sentences.get())
        docs = list(run.documents)
        total = len(docs)
        from_page, to_page = run.from_page, run.to_page
        for i, doc_path in enumerate(docs):
            if self.stop_event.is_set():
                return
            _call_in_window(self.window, lambda p=doc_path, s="Extracting...": self._update_doc_status(p, s))
            _call_in_window(
                self.window,
                lambda cur=i + 1, tot=total: self.phase_text.set(
                    f"Extracting text ({cur}/{tot})..."
                ),
            )
            _call_in_window(
                self.window,
                lambda cur=i + 1, tot=total: self._set_overall(
                    round(cur / tot * 100) if tot > 0 else 0,
                    f"Extracting ({cur}/{tot})",
                ),
            )
            try:
                if run.split_chapters:
                    raw_chapters = DocumentExtractor.extract_chapters(
                        doc_path, run.chapter_level,
                        from_page=from_page, to_page=to_page,
                    )
                    entries = []
                    for idx, (title, content) in enumerate(raw_chapters):
                        stripped = content.strip()
                        if not stripped:
                            continue
                        entry = ChapterEntry(
                            source_path=doc_path,
                            index=idx,
                            title=title,
                            content=stripped,
                            word_count=len(stripped.split()),
                        )
                        entries.append(entry)

                    entries = self._merge_short_chapters(entries)
                    for entry in entries:
                        self.extracted_texts[entry] = entry.content
                    self._chapter_entries[doc_path] = entries

                    if not entries:
                        self._record_failure(doc_path, self.NO_TEXT_MESSAGE)
                        continue
                    titles = [e.title[:40] if e.title else f"Ch{e.index + 1}" for e in entries]
                    status = f"{len(entries)} chapters: {', '.join(titles)}"
                    _call_in_window(
                        self.window,
                        lambda p=doc_path, s=status: self._update_doc_status(p, s),
                    )
                else:
                    text = DocumentExtractor.extract_text(doc_path, from_page=from_page, to_page=to_page)
                    if not text.strip():
                        self._record_failure(doc_path, self.NO_TEXT_MESSAGE)
                        continue
                    entry = ChapterEntry(
                        source_path=doc_path,
                        index=0,
                        title="",
                        content=text,
                        word_count=len(text.split()),
                    )
                    self.extracted_texts[entry] = text
                    self._chapter_entries[doc_path] = [entry]
                    word_count = len(text.split())
                    _call_in_window(
                        self.window,
                        lambda p=doc_path, wc=word_count: self._update_doc_status(
                            p, f"Extracted ({wc:,} words)"
                        ),
                    )
            except InterruptedError:  # Stop was pressed while a converter was running
                _call_in_window(self.window, lambda p=doc_path: self._update_doc_status(p, "Stopped"))
                return
            except Exception as exc:  # one unreadable document must not end the batch
                self._record_failure(doc_path, str(exc))

    def _do_preparation(self, run: DocumentConversionRun | None = None) -> None:
        entries = list(self.extracted_texts.keys())
        if not entries:
            raise RuntimeError("No readable text was found in these documents.")

        _call_in_window(self.window, lambda: self.phase_text.set("Preparing text chunks..."))
        _call_in_window(self.window, lambda: self._set_overall(0, "Preparing..."))

        self.chunk_counts: dict[ChapterEntry, int] = {}
        total_chunks = 0
        repeat_sentences = run.repeat_sentences if run is not None else self.repeat_sentences.get()
        for i, entry in enumerate(entries):
            if self.stop_event.is_set():
                return
            text = self.extracted_texts[entry]
            count = (
                len(sentence_synthesis_units(text))
                if repeat_sentences
                else len(chunk_text_with_offsets(text, MAX_CHARS_PER_CHUNK))
            )
            self.chunk_counts[entry] = max(count, 1)
            total_chunks += self.chunk_counts[entry]
            _call_in_window(
                self.window,
                lambda cur=i + 1, tot=len(entries): self._set_overall(
                    round(cur / tot * 10),
                    f"Preparing ({cur}/{tot})",
                ),
            )

        self._total_chunks = max(total_chunks, 1)

    def _build_request(self, text: str, output_path: Path, run: DocumentConversionRun | None = None) -> SynthesisRequest:
        if run is None:
            piper_label = self.wizard_piper_voice_label.get().strip() or DEFAULT_PIPER_VOICE_LABEL
            language, engine, speaker_wav = self.wizard_language.get().strip() or "hu", self.wizard_engine.get().strip() or ENGINE_AUTO, self.wizard_speaker_wav.get().strip()
            speaker_name = self.wizard_pocket_voice.get().strip() if self._resolved_wizard_engine() == ENGINE_POCKET else self.wizard_speaker_name.get().strip()
            speed = round(self.wizard_speed.get(), 1)
        else:
            piper_label, language, engine, speaker_wav, speed = run.piper_voice_label.strip() or DEFAULT_PIPER_VOICE_LABEL, run.language.strip() or "hu", run.engine.strip() or ENGINE_AUTO, run.speaker_wav.strip(), run.speed
            speaker_name = run.pocket_voice.strip() if select_engine(engine, language, bool(speaker_wav), self.app.piper_voice_options) == ENGINE_POCKET else run.speaker_name.strip()
        voice_metadata = self.app.piper_voice_options.get(
            piper_label, get_piper_voice_metadata(piper_label)
        )
        speaker_name = speaker_name or (pocket_default_voice(language) if select_engine(engine, language, bool(speaker_wav), self.app.piper_voice_options) == ENGINE_POCKET else DEFAULT_SPEAKER)
        return SynthesisRequest(
            text=text,
            language=language,
            output_file=output_path,
            engine=engine,
            piper_voice_label=piper_label,
            piper_voice_code=voice_metadata["code"],
            speaker_name=speaker_name,
            speaker_wav=speaker_wav,
            speed=speed,
        )

    def _do_synthesis_per_file(self, run: DocumentConversionRun | Path) -> bool:
        """Convert every document; returns False when the job was stopped early."""
        entries = list(self.extracted_texts.keys())
        if not entries:
            raise RuntimeError("No documents with valid extracted text.")

        total_entries = len(entries)
        cumul_chunks = 0
        legacy_output_folder = run if isinstance(run, Path) else None
        suffix = f".{(self.output_format.get() if legacy_output_folder else run.output_format).lower()}"
        split_active = self.split_chapters.get() if legacy_output_folder else run.split_chapters
        seen_docs: set[Path] = set()
        written: set[Path] = set()

        for i, entry in enumerate(entries):
            if self.stop_event.is_set():
                return False

            source_path = entry.source_path
            if split_active and source_path not in seen_docs:
                seen_docs.add(source_path)
                _call_in_window(
                    self.window,
                    lambda p=source_path: self._update_doc_status(p, "Synthesizing..."),
                )

            if split_active:
                chapter_label = f"ch {entry.index + 1}/{len(self._chapter_entries.get(source_path, [entry]))}"
                _call_in_window(
                    self.window,
                    lambda cur=i + 1, tot=total_entries, lbl=chapter_label: self.phase_text.set(
                        f"Synthesizing {lbl} ({cur}/{tot})..."
                    ),
                )
            else:
                _call_in_window(
                    self.window,
                    lambda cur=i + 1, tot=total_entries: self.phase_text.set(
                        f"Synthesizing document {cur}/{tot}..."
                    ),
                )

            output_path = unique_output_path(
                self._chapter_output_path(entry, legacy_output_folder or run.output_folder, suffix, split_active),
                written,
            )
            written.add(output_path)

            text = self.extracted_texts[entry]
            expected = self.chunk_counts.get(entry, 1)
            try:
                self._synthesize_text(
                    text,
                    output_path,
                    expected_chunks=expected,
                    doc_index=i,
                    total_docs=total_entries,
                    cumul_chunks_start=cumul_chunks,
                    run=None if legacy_output_folder else run,
                )
            except (MissingDependencyError, MissingPiperVoiceError):
                raise  # would fail the same way for every document
            except Exception as exc:  # keep going: the other documents may be fine
                self._record_failure(source_path, str(exc))
            cumul_chunks += expected

            if self.stop_event.is_set():
                _call_in_window(self.window, lambda p=source_path: self._update_doc_status(p, "Stopped"))
                return False

            last_in_doc = i + 1 == total_entries or entries[i + 1].source_path != source_path
            if last_in_doc and source_path not in self._failed_documents:
                _call_in_window(self.window, lambda p=source_path: self._update_doc_status(p, "Done"))

        self._finish_batch({entry.source_path for entry in entries})
        return True

    def _finish_batch(self, attempted: set[Path]) -> None:
        """Report honestly how many documents became audio."""
        failed = len(self._failed_documents)
        converted = len(attempted - set(self._failed_documents))
        if not failed:
            self._finish(None)
        elif converted:
            self._finish(
                None,
                summary=f"{converted} converted, {failed} could not be converted. "
                "The Status column explains why; the finished audio is saved.",
            )
        else:
            reason = next(iter(self._failed_documents.values()))
            self._finish(f"Error: {reason}")

    def _do_synthesis_merged(self, run: DocumentConversionRun | Path) -> bool:
        entries = list(self.extracted_texts.keys())
        if not entries:
            raise RuntimeError("No documents with valid extracted text.")

        parts: list[str] = []
        for entry in entries:
            if entry.title:
                parts.append(entry.title)
                parts.append(entry.content)
            else:
                parts.append(entry.content)

        merged_text = "\n\n".join(parts)
        total_expected = sum(self.chunk_counts.get(e, 1) for e in entries)

        if total_expected > MAX_MERGE_CHUNKS:
            self.app.enqueue_log(f"Merge exceeds {MAX_MERGE_CHUNKS} chunks ({total_expected}). Falling back to per-file output.")
            _call_in_window(self.window, lambda: show_info(self.window, "Merge too large", f"Merge exceeds {MAX_MERGE_CHUNKS} chunks ({total_expected}). Falling back to per-file output."))
            return self._do_synthesis_per_file(run)

        timestamp = time.strftime("%Y%m%d_%H%M%S")
        legacy_output_folder = run if isinstance(run, Path) else None
        suffix = f".{(self.output_format.get() if legacy_output_folder else run.output_format).lower()}"
        output_path = unique_output_path(
            (legacy_output_folder or run.output_folder) / f"merged_{timestamp}{suffix}"
        )

        _call_in_window(self.window, lambda: self.phase_text.set("Synthesizing merged output..."))

        self._synthesize_text(
            merged_text,
            output_path,
            expected_chunks=total_expected,
            doc_index=0,
            total_docs=1,
            cumul_chunks_start=0,
            run=None if legacy_output_folder else run,
        )

        if self.stop_event.is_set():
            return False
        merged_documents = {entry.source_path for entry in entries}
        for doc_path in merged_documents:
            _call_in_window(self.window, lambda p=doc_path: self._update_doc_status(p, "Done"))
        self._finish_batch(merged_documents)
        return True

    def _chapter_output_path(
        self,
        entry: ChapterEntry,
        output_folder: Path,
        suffix: str,
        split_active: bool,
    ) -> Path:
        if split_active and entry.title:
            safe_title = sanitize_filename(entry.title)[:50]
            return output_folder / f"{entry.source_path.stem}__{entry.index + 1:02d}_{safe_title}{suffix}"
        if split_active:
            return output_folder / f"{entry.source_path.stem}_ch{entry.index + 1:02d}{suffix}"
        return output_folder / f"{entry.source_path.stem}{suffix}"

    @staticmethod
    def _merge_short_chapters(
        entries: list[ChapterEntry],
        min_words: int = MIN_CHAPTER_WORDS,
    ) -> list[ChapterEntry]:
        if not entries:
            return entries

        merged: list[ChapterEntry] = []
        i = 0
        while i < len(entries):
            current = entries[i]
            if current.word_count >= min_words or len(merged) == 0:
                merged.append(current)
                i += 1
                continue

            prev = merged[-1]
            combined_title = f"{prev.title}; {current.title}" if current.title else prev.title
            combined_content = f"{prev.content}\n\n{current.content}"
            merged[-1] = ChapterEntry(
                source_path=prev.source_path,
                index=prev.index,
                title=combined_title,
                content=combined_content,
                word_count=prev.word_count + current.word_count,
            )
            i += 1

        if merged:
            for idx, entry in enumerate(merged):
                merged[idx] = ChapterEntry(
                    source_path=entry.source_path,
                    index=idx,
                    title=entry.title,
                    content=entry.content,
                    word_count=entry.word_count,
                )

        return merged

    def _synthesize_text(
        self,
        text: str,
        output_path: Path,
        expected_chunks: int,
        doc_index: int,
        total_docs: int,
        cumul_chunks_start: int,
        run: DocumentConversionRun | None = None,
    ) -> None:
        repeat_sentences = bool(run and run.repeat_sentences)
        units = sentence_synthesis_units(text) if repeat_sentences else [text]
        combined = AudioSegment.silent(duration=0)
        chunk_count = 0

        for unit in units:
            request = self._build_request(unit, output_path, run)
            for _chunk, segment in self.app.service.iter_segments(request):
                if self.stop_event.is_set():
                    return
                self.pause_event.wait()

                combined += segment
                if repeat_sentences:
                    combined += AudioSegment.silent(duration=PAUSE_MS)
                    combined += segment
                chunk_count += 1
                if chunk_count < expected_chunks:
                    combined += AudioSegment.silent(duration=PAUSE_MS)

                current = cumul_chunks_start + chunk_count
                total = max(self._total_chunks, 1)
                overall_pct = round(current / total * 100)
                file_pct = (
                    round(chunk_count / expected_chunks * 100)
                    if expected_chunks > 0
                    else 0
                )
                _call_in_window(
                    self.window,
                    lambda ov=overall_pct, msg=f"{current}/{total} chunks": self._set_overall(ov, msg),
                )
                _call_in_window(
                    self.window,
                    lambda fp=file_pct, msg=f"Chunk {chunk_count}/{expected_chunks}": self._set_file(fp, msg),
                )
                _call_in_window(
                    self.window,
                    lambda cur=doc_index + 1, tot=total_docs: self.phase_text.set(
                        f"Synthesizing document {cur}/{tot}..."
                    ),
                )

        if self.stop_event.is_set():
            return

        quality = run.quality_preset if run else self.quality_preset.get()
        preset: dict = {}
        output_format = run.output_format if run else self.output_format.get()
        if output_format == "OGG":
            preset = self.OGG_PRESETS.get(quality, {})
        elif output_format == "MP3":
            preset = self.MP3_PRESETS.get(quality, {})

        _call_in_window(self.window, lambda: self.phase_text.set("Exporting audio file..."))
        export_audio_segment(
            combined,
            output_path,
            bitrate=preset.get("bitrate"),
            quality_params=preset.get("quality_params"),
        )
        self.app.enqueue_log(f"Exported: {output_path}")

    def _toggle_pause(self) -> None:
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_button_text.set("Resume")
        else:
            self.pause_event.set()
            self.pause_button_text.set("Pause")

    def _stop_processing(self) -> None:
        self.stop_event.set()
        self.pause_event.set()
        self.pause_button_text.set("Pause")

    def _on_close(self) -> None:
        if self._processing:
            if not ask_yes_no(
                self.window,
                "Processing in progress",
                "A conversion job is running. Stop it and close?",
            ):
                return
            # The worker notices after its current chunk; its later updates are
            # skipped once the window is gone, so there is no need to wait here.
            self._stop_processing()
        self.window.destroy()

    def _update_doc_status(self, doc_path: Path, status: str) -> None:
        self.doc_status[doc_path] = status
        iid = str(doc_path)
        if self.tree.exists(iid):
            values = list(self.tree.item(iid, "values"))
            if len(values) >= 4:
                values[3] = status
                self.tree.item(iid, values=values)

    def _set_overall(self, value: int, text: str) -> None:
        self.overall_bar["value"] = value
        self.overall_text.set(text)

    def _set_file(self, value: int, text: str) -> None:
        self.file_bar["value"] = value
        self.file_text.set(text)

    def _finish(self, error: str | None, *, summary: str | None = None) -> None:
        def apply() -> None:
            self._set_buttons_state(processing=False)
            if error:
                self.phase_text.set(error)
                self.overall_text.set("Stopped" if error == self.STOPPED_MESSAGE else "Failed")
            else:
                self.phase_text.set(summary or "Conversion complete.")
                self.overall_bar["value"] = 100
                self.overall_text.set("Finished with problems" if summary else "Done")
                self.file_bar["value"] = 100
                self.file_text.set("")
                self.app.enqueue_log(summary or "Document conversion complete.")
        _call_in_window(self.window, apply)

    def _rebuild_styles(self) -> None:
        """Refresh wizard styles after theme change."""
        self.tree.configure(style="Treeview")
        self.overall_bar.configure(style="TProgressbar")
        self.file_bar.configure(style="TProgressbar")
        self.window.update_idletasks()


class LanguageLearningWizard:
    """Wizard for generating and practicing language learning sentence pairs."""

    def __init__(self, app: "App") -> None:
        self.app = app
        self.window = Toplevel(app.root)
        self.window.transient(app.root)
        self.window.title("Language Learning Practice")
        set_initial_window_geometry(
            self.window,
            width_fraction=0.72,
            height_fraction=0.70,
            min_width=960,
            min_height=620,
        )

        # Load only normalized, canonical language settings.
        self.settings = normalize_app_settings(app.settings)["language_learning"]
        self.availability = language_learning_availability()

        # State variables
        self.preset_var = StringVar(value=self.settings.get("preset", "A2"))
        self.lang_var = StringVar(value=language_display_name(normalize_learning_language(self.settings.get("language"))))
        # Editable numbers are plain text while typing and checked in _collect_settings.
        self.level_var = StringVar(value=str(self.settings.get("level", 1)))
        self.count_var = StringVar(value=str(self.settings.get("count", 15)))
        self.max_length_var = StringVar(value=str(self.settings.get("max_length", 80)))
        self.plural_percent_var = StringVar(value=self._percent_text(self.settings.get("plural_chance", 0.3)))
        self.seed_var = StringVar(value=str(self.settings.get("seed") or ""))
        self.top_n_var = StringVar(value=str(self.settings.get("top_n") or ""))
        self.base_word_var = StringVar(value=self.settings.get("base_word") or "")
        self.base_word_count_var = StringVar(value=str(self.settings.get("base_word_count", 10)))
        self.base_template_var = StringVar(value=self.settings.get("base_template") or "")
        self.vary_role_var = StringVar(value=self.settings.get("vary_role") or "")
        self.vary_words_var = StringVar(value=self.settings.get("vary_words") or "")

        # Practice pacing remains specific to generated pairs. Voice settings
        # live in the main window so there is one source of truth.
        self.pair_pause_var = StringVar(value=str(self.settings.get("pair_pause_ms", 2000)))
        self.repeat_target_sentence_var = BooleanVar(
            value=self.settings.get("repeat_target_sentence", False)
        )

        # Worker thread
        self.worker: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.session_state = SessionState.IDLE
        self._job_id = 0
        self._applying_preset = False

        self._build_ui()
        self.window.protocol("WM_DELETE_WINDOW", self._on_close)
        _bind_escape(self.window, self._on_close)
        if not self.availability.available:
            return
        self._validate_language()
        # Saved values win over the preset they started from.
        self._on_preset_value_edited()

        # Traces
        self.preset_var.trace_add("write", self._on_preset_changed)
        self.lang_var.trace_add("write", self._on_language_changed)
        for var in (self.level_var, self.count_var, self.max_length_var, self.plural_percent_var):
            var.trace_add("write", self._on_preset_value_edited)

    @staticmethod
    def _percent_text(chance: object) -> str:
        """Show a stored 0-1 chance as a whole percentage."""
        try:
            return str(round(min(1.0, max(0.0, float(chance))) * 100))
        except (TypeError, ValueError):
            return "30"

    def _check_language_practice_available(self) -> None:
        """Compatibility wrapper for callers that used the old eager check."""
        self.availability = language_learning_availability()

    def _build_unavailable_ui(self) -> None:
        main = ttk.Frame(self.window, padding=28)
        main.pack(fill="both", expand=True)
        ttk.Label(main, text="Language Learning is not ready", style="Header.TLabel").pack(anchor="w")
        ttk.Label(
            main,
            text=self.availability.message,
            style="Hint.TLabel",
            wraplength=720,
            justify="left",
        ).pack(anchor="w", pady=(12, 20))
        actions = ttk.Frame(main)
        actions.pack(anchor="w")
        ttk.Button(actions, text="Retry", style="Accent.TButton", command=self._retry_availability).pack(side="left")
        ttk.Button(actions, text="Close", command=self._on_close).pack(side="left", padx=(8, 0))

    def _retry_availability(self) -> None:
        self.availability = language_learning_availability()
        if self.availability.available:
            self.window.destroy()
            self.app.lang_learning_wizard = LanguageLearningWizard(self.app)
            return
        for child in self.window.winfo_children():
            child.destroy()
        self._build_unavailable_ui()

    def _build_ui(self) -> None:
        if not self.availability.available:
            self._build_unavailable_ui()
            return
        main = ttk.Frame(self.window, padding=12)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)

        # Header with preset and language
        header = ttk.Frame(main)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(4, weight=1)

        ttk.Label(header, text="Preset").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.preset_box = ttk.Combobox(
            header,
            textvariable=self.preset_var,
            values=["A1", "A2", "B1", "B2", "Custom"],
            state="readonly",
            width=8,
        )
        self.preset_box.grid(row=0, column=1, sticky="w", padx=(0, 18))

        ttk.Label(header, text="Language").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.lang_box = ttk.Combobox(
            header,
            textvariable=self.lang_var,
            values=["Portuguese", "Spanish"],
            state="readonly",
            width=12,
        )
        self.lang_box.grid(row=0, column=3, sticky="w", padx=(0, 18))

        ttk.Button(header, text="Save as defaults", command=self._save_preset).grid(row=0, column=5, sticky="e")

        # Keep the primary actions visible even when the generator settings
        # need more vertical space.
        actions = ttk.Frame(main)
        actions.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self.generate_button = ttk.Button(actions, text="Generate", style="Accent.TButton", command=self._generate)
        self.generate_button.pack(side="left")
        self.speak_button = ttk.Button(actions, text="Speak", command=self._speak)
        self.speak_button.pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Close", command=self._on_close).pack(side="right")

        # Settings panels
        settings_panels = ttk.Frame(main)
        settings_panels.grid(row=2, column=0, sticky="ew", pady=(0, 12))

        settings_panels.columnconfigure((0, 1), weight=1, uniform="panels")
        sentences = ttk.LabelFrame(settings_panels, text="Sentences", padding=10)
        sentences.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        focus = ttk.LabelFrame(settings_panels, text="Focus (optional)", padding=10)
        focus.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        def add_field(form, label: str, field) -> None:
            row = form.grid_size()[1]
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=4)
            field.grid(row=row, column=1, sticky="w", pady=4)

        def add_note(form, text: str) -> None:
            ttk.Label(form, text=text, style="Hint.TLabel", wraplength=420, justify="left").grid(
                row=form.grid_size()[1], column=0, columnspan=2, sticky="w", pady=(4, 6)
            )

        def number_field(form, variable, width: int = 8):
            return make_validated_entry(form, variable, validator="int", width=width)

        self.level_box = ttk.Combobox(sentences, textvariable=self.level_var, values=[0, 1, 2, 3], state="readonly", width=5)
        add_field(sentences, "Level", self.level_box)
        add_field(sentences, "Number of sentences", number_field(sentences, self.count_var))
        add_field(sentences, "Max words", number_field(sentences, self.max_length_var))
        add_field(sentences, "Plural sentences (%)", number_field(sentences, self.plural_percent_var))
        add_field(sentences, "Most common words only", number_field(sentences, self.top_n_var, 12))
        add_field(sentences, "Seed", number_field(sentences, self.seed_var, 12))
        add_note(sentences, "The last two are optional. The same seed gives the same sentences again.")

        add_note(focus, "Practise one word in many sentences:")
        add_field(focus, "Base word", make_validated_entry(focus, self.base_word_var, width=18))
        add_field(focus, "At least this many", number_field(focus, self.base_word_count_var))
        add_note(focus, "Or keep one sentence pattern and swap a part of it:")
        self.template_box = ttk.Combobox(
            focus, textvariable=self.base_template_var, values=self._get_template_ids(), state="readonly", width=8
        )
        add_field(focus, "Pattern", self.template_box)
        self.vary_role_box = ttk.Combobox(
            focus, textvariable=self.vary_role_var, values=self._get_vary_roles(), state="readonly", width=10
        )
        add_field(focus, "Part to swap", self.vary_role_box)
        add_field(focus, "Words (comma-separated)", make_validated_entry(focus, self.vary_words_var, width=24))
        space_form_labels(sentences)
        space_form_labels(focus)

        practice_frame = ttk.LabelFrame(main, text="Practice", padding=10)
        practice_frame.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(practice_frame, text="Pause between pairs (ms)").pack(side="left")
        make_validated_entry(practice_frame, self.pair_pause_var, validator="int", width=8).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(
            practice_frame,
            text="Repeat target sentence before English translation",
            variable=self.repeat_target_sentence_var,
        ).pack(side="left", padx=(20, 0))
        ttk.Label(
            practice_frame,
            text="Voice, speed, and English playback are controlled in the main window.",
            style="Hint.TLabel",
        ).pack(side="bottom", anchor="w", pady=(8, 0), before=practice_frame.winfo_children()[0])

        # Status bar
        self.status_var = StringVar(value="Ready")
        ttk.Label(main, textvariable=self.status_var, style="Hint.TLabel").grid(row=4, column=0, sticky="w", pady=(8, 0))

    def _get_template_ids(self) -> list[str]:
        if not self.availability.available:
            return []
        import importlib

        lang_code = normalize_learning_language(self.lang_var.get())
        lang_module = importlib.import_module(f"language_practice.languages.{lang_code}")
        return [t.id for t in lang_module.TEMPLATES]

    def _get_vary_roles(self) -> list[str]:
        return ["N_SUBJ", "N_OBJ", "N_PLACE", "N_SUBJ2", "V_intr", "V_trans", "V_loc", "V_intr2", "PRON_SUBJ", "ADV", "ADJ"]

    def _validate_language(self) -> bool:
        requested = self.lang_var.get()
        language = normalize_learning_language(requested)
        normalized_display = language_display_name(language)
        if requested != normalized_display:
            self.lang_var.set(normalized_display)
            self.status_var.set(
                f"{requested or 'Saved language'} is not supported here; switched to Portuguese."
            )
        return language in {"pt", "es"}

    def _on_preset_changed(self, *_args) -> None:
        if self.preset_var.get() != "Custom":
            self._apply_preset()

    def _preset_values(self, preset: str) -> list[tuple[StringVar, str]]:
        """Each control a preset fills in, with the text it should show."""
        p = CEFR_PRESETS[preset]
        return [
            (self.level_var, str(p["level"])),
            (self.count_var, str(p["count"])),
            (self.max_length_var, str(p["max_length"])),
            (self.plural_percent_var, self._percent_text(p["plural_chance"])),
        ]

    def _apply_preset(self) -> None:
        preset = self.preset_var.get()
        if preset in CEFR_PRESETS:
            self._applying_preset = True
            try:
                for var, text in self._preset_values(preset):
                    var.set(text)
            finally:
                self._applying_preset = False
            self.settings.update(CEFR_PRESETS[preset])

    def _on_preset_value_edited(self, *_args) -> None:
        """Switch to Custom once the values no longer match the named preset."""
        preset = self.preset_var.get()
        if self._applying_preset or preset not in CEFR_PRESETS:
            return
        if any(var.get().strip() != text for var, text in self._preset_values(preset)):
            self.preset_var.set("Custom")

    def _on_language_changed(self, *_args) -> None:
        self._validate_language()
        # Update template IDs for new language
        self.template_box.configure(values=self._get_template_ids())
        if self.base_template_var.get() not in self._get_template_ids():
            self.base_template_var.set("")

    def _save_preset(self) -> None:
        """Save the current values as the defaults for next time."""
        try:
            self.settings = self._collect_settings()
        except ValueError as exc:
            show_error(self.window, "Please check the settings", str(exc))
            return
        self.app.settings["language_learning"] = self.settings
        save_app_settings(self.app.settings)
        self.status_var.set("Saved. These settings will be here next time.")
        self.window.after(2000, lambda: self.status_var.set("Ready"))

    @staticmethod
    def _whole_number(var, label: str, minimum: int, maximum: int | None = None) -> int:
        """Read a number field, explaining in plain words what is expected."""
        limits = f"{minimum} or more" if maximum is None else f"from {minimum} to {maximum}"
        try:
            value = int(str(var.get()).strip())
        except ValueError:
            value = None
        if value is None or value < minimum or (maximum is not None and value > maximum):
            raise ValueError(f"\u201c{label}\u201d needs a whole number, {limits}.")
        return value

    def _collect_settings(self) -> dict:
        """The current values, or a ValueError with a message meant for the user."""
        seed_text = self.seed_var.get().strip()
        try:
            seed = int(seed_text) if seed_text else None
        except ValueError:
            raise ValueError("\u201cSeed\u201d needs a whole number, or can be left empty.") from None
        return {
            "preset": self.preset_var.get(),
            "language": normalize_learning_language(self.lang_var.get()),
            "level": self._whole_number(self.level_var, "Level", 0, 3),
            "count": self._whole_number(self.count_var, "Number of sentences", 1),
            "max_length": self._whole_number(self.max_length_var, "Max words", 1),
            "plural_chance": self._whole_number(self.plural_percent_var, "Plural sentences (%)", 0, 100) / 100,
            "seed": seed,
            "top_n": self._whole_number(self.top_n_var, "Most common words only", 1) if self.top_n_var.get().strip() else None,
            "base_word": self.base_word_var.get().strip() or None,
            "base_word_count": self._whole_number(self.base_word_count_var, "At least this many", 1),
            "base_template": self.base_template_var.get().strip() or None,
            "vary_role": self.vary_role_var.get().strip() or None,
            "vary_words": self.vary_words_var.get().strip() or None,
            "pair_pause_ms": self._whole_number(self.pair_pause_var, "Pause between pairs (ms)", 0),
            "repeat_target_sentence": self.repeat_target_sentence_var.get(),
        }

    def _generate(self) -> None:
        self._start_handoff(speak=False)

    def _speak(self) -> None:
        self._start_handoff(speak=True)

    def _start_handoff(self, speak: bool) -> None:
        """Generate a fresh batch, then continue in the main window."""
        if self.worker and self.worker.is_alive():
            return
        if not self.availability.available or not self._validate_language():
            return
        try:
            options = self._generation_options()
        except ValueError as exc:
            show_error(self.window, "Please check the settings", str(exc))
            return
        self.stop_event.clear()
        self._job_id += 1
        job_id = self._job_id
        self._set_session_state(SessionState.GENERATING)

        def worker() -> None:
            try:
                pairs = self._generate_pairs(options)
            except Exception as exc:  # the companion library raises its own types; always report back
                if not self.stop_event.is_set():
                    _call_in_window(self.window, lambda e=exc: self._on_generate_error(e))
                return
            if not self.stop_event.is_set():
                _call_in_window(self.window, lambda: self._handoff_pairs(pairs, job_id, speak))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def _generation_options(self) -> dict[str, object]:
        options = self._collect_settings()
        for name in ("base_word", "base_template", "vary_role", "vary_words"):
            options[name] = options[name] or ""
        return options

    def _generate_pairs(self, options: dict[str, object]) -> list[tuple[str, str]]:
        """Call language-practice library to generate sentence pairs."""
        try:
            import importlib

            generator_cls = importlib.import_module("language_practice.generator").Generator
            lang_code = str(options["language"])
            lang_module = importlib.import_module(f"language_practice.languages.{lang_code}")
        except ImportError as exc:
            raise RuntimeError(
                "language-practice package not found. "
                "Install it with: pip install -e ../language-practice"
            ) from exc

        if self.availability.wordlist_dir is None:
            raise RuntimeError("Language-practice wordlists are unavailable. Select Retry after fixing the companion setup.")
        wordlist_path = self.availability.wordlist_dir / lang_code / "wordlist.md"
        raw_words = lang_module.parse_wordlist(wordlist_path)
        words = lang_module.enrich_words(raw_words)
        en_dict = lang_module.build_en_dict(words)

        # Create generator
        gen = generator_cls(
            words,
            level=int(options["level"]),
            max_length=int(options["max_length"]),
            plural_chance=float(options["plural_chance"]),
            seed=options["seed"],
            top_n=options["top_n"],
            lang=lang_module,
        )

        sentences: list = []

        if options["base_word"]:
            # Base word drill
            base_word = str(options["base_word"]).lower()
            # Normalize for comparison (strip accents, lower)
            import unicodedata
            def normalize(s: str) -> str:
                return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")
            base_word_norm = normalize(base_word)
            base_word_obj = next((w for w in words if normalize(getattr(w, "pt", getattr(w, "es", ""))) == base_word_norm), None)
            if not base_word_obj:
                raise ValueError(f"Base word '{base_word}' not found in vocabulary")
            sentences = gen.generate_with_base_word(int(options["base_word_count"]), base_word_obj, seed=options["seed"])
        elif options["base_template"]:
            # Batch mode
            tpl = next((t for t in lang_module.TEMPLATES if t.id == options["base_template"]), None)
            if not tpl:
                raise ValueError(f"Template '{options['base_template']}' not found")
            vary_words = [w.strip() for w in str(options["vary_words"]).split(",")] if options["vary_words"] else None
            sentences = gen.generate_batch(
                int(options["count"]), tpl, str(options["vary_role"]), vary_words, seed=options["seed"]
            )
        else:
            # Normal generation
            sentences = list(gen.generate(int(options["count"])))

        # Format as pairs
        pairs = []
        for s in sentences:
            target = " ".join(s.words)
            translation = lang_module.translate(s.words, en_dict)
            pairs.append((target, translation))

        return pairs

    def _handoff_pairs(self, pairs: list[tuple[str, str]], job_id: int | None, speak: bool) -> None:
        if job_id is not None and job_id != self._job_id:
            return
        if not pairs:
            self._set_session_state(
                SessionState.IDLE, "No sentences matched these settings. A higher word limit or level may help."
            )
            return
        try:
            settings = self._collect_settings()
        except ValueError as exc:  # a field was edited while the sentences were being made
            self._set_session_state(SessionState.IDLE, "Ready")
            show_error(self.window, "Please check the settings", str(exc))
            return
        if self.app.get_text_content().strip() and not self.app._check_dirty_and_confirm():
            self._set_session_state(
                SessionState.IDLE, "Your text was kept. Generate again whenever you are ready to replace it."
            )
            return
        self.app.activate_language_practice(
            pairs,
            settings["language"],
            settings["pair_pause_ms"],
            repeat_target_sentence=self.repeat_target_sentence_var.get(),
            speak=speak,
        )
        self.app.settings["language_learning"] = settings
        save_app_settings(self.app.settings)
        self.window.destroy()

    def _on_generate_error(self, exc: Exception) -> None:
        self._set_session_state(SessionState.FAILED, "Generation failed")
        show_error(self.window, "Generation Error", str(exc))

    def _set_session_state(self, state: SessionState, message: str | None = None) -> None:
        self.session_state = state
        if message:
            self.status_var.set(message)
        active = state == SessionState.GENERATING
        self.generate_button.configure(state="disabled" if active else "normal")
        self.speak_button.configure(state="disabled" if active else "normal")

    def _on_close(self) -> None:
        self.stop_event.set()
        if self.availability.available:
            try:
                self.app.settings["language_learning"] = self._collect_settings()
            except ValueError:
                # An unfinished number must never trap someone in the window;
                # the previously saved settings simply stay as they were.
                self.app.enqueue_log("Language Learning closed; an incomplete number was not saved.")
            else:
                save_app_settings(self.app.settings)
        self.window.destroy()

    def _rebuild_styles(self) -> None:
        """Refresh wizard styles after theme change."""
        self.window.update_idletasks()


class SettingsDialog:
    FONT_SIZE_MIN = 9
    FONT_SIZE_MAX = 24

    def __init__(self, app: "App") -> None:
        self.app = app
        self.window = Toplevel(app.root)
        self.window.title("Settings")
        self.window.geometry("680x540")
        self.window.minsize(600, 460)
        self.window.transient(app.root)
        self.window.grab_set()

        self.settings = app.settings.copy()

        # A ttk frame fills the window so the theme's background shows everywhere.
        body = ttk.Frame(self.window, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        # Notebook with tabs
        self.notebook = ttk.Notebook(body)
        self.notebook.grid(row=0, column=0, sticky="nsew", pady=(0, 12))

        self._build_general_tab()
        self._build_audio_tab()
        self._build_appearance_tab()
        self._build_advanced_tab()
        for tab in self.notebook.winfo_children():
            space_form_labels(tab)

        # Button bar
        btn_frame = ttk.Frame(body)
        btn_frame.grid(row=1, column=0, sticky="ew")
        ttk.Button(btn_frame, text="OK", style="Accent.TButton", command=self._on_ok).pack(side="right")
        ttk.Button(btn_frame, text="Cancel", command=self._on_cancel).pack(side="right", padx=(0, 8))
        ttk.Button(btn_frame, text="Apply", command=self._on_apply).pack(side="right", padx=(0, 8))
        ttk.Button(btn_frame, text="Reset to defaults", command=self._on_reset).pack(side="left")

        _bind_escape(self.window, self._on_cancel)
        self.window.bind("<Return>", self._on_enter)
        self.window.bind("<KP_Enter>", self._on_enter)
        self.window.focus_set()

    def _on_enter(self, event) -> str:
        """Enter confirms, but on a focused button it presses that button."""
        if event.widget.winfo_class() == "TButton":
            event.widget.invoke()
        else:
            self._on_ok()
        return "break"

    def _build_general_tab(self) -> None:
        frame = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(frame, text="General")
        frame.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(frame, text="Default engine").grid(row=row, column=0, sticky="w", pady=6)
        self.general_engine_var = StringVar(value=self.settings.get("general", {}).get("default_engine", ENGINE_AUTO))
        ttk.Combobox(frame, textvariable=self.general_engine_var, values=[ENGINE_AUTO, ENGINE_PIPER, ENGINE_XTTS, ENGINE_POCKET], state="readonly", width=20).grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        ttk.Label(frame, text="Default language").grid(row=row, column=0, sticky="w", pady=6)
        default_language = normalize_general_language(
            self.settings.get("general", {}).get("default_language")
        )
        self.general_lang_var = StringVar(value=language_display_name(default_language))
        ttk.Combobox(frame, textvariable=self.general_lang_var, values=[language_display_name(c) for c in available_languages(self.app.piper_voice_options)], state="readonly", width=20).grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        ttk.Label(frame, text="Default output folder").grid(row=row, column=0, sticky="w", pady=6)
        self.general_output_var = StringVar(value=self.settings.get("paths", {}).get("output_folder", str(get_default_music_folder())))
        out_frame = ttk.Frame(frame)
        out_frame.grid(row=row, column=1, sticky="ew", pady=6)
        out_frame.columnconfigure(0, weight=1)
        ttk.Entry(out_frame, textvariable=self.general_output_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(out_frame, text="Browse…", command=self._pick_output_folder).grid(row=0, column=1, padx=(6, 0))

        row += 1
        self.general_autosave_var = BooleanVar(value=self.settings.get("general", {}).get("auto_save_output_folder", True))
        ttk.Checkbutton(frame, text="Remember the last output folder", variable=self.general_autosave_var).grid(row=row, column=0, columnspan=2, sticky="w", pady=6)

        row += 1
        self.general_confirm_exit_var = BooleanVar(value=self.settings.get("general", {}).get("confirm_on_exit", True))
        ttk.Checkbutton(frame, text="Confirm on exit", variable=self.general_confirm_exit_var).grid(row=row, column=0, columnspan=2, sticky="w", pady=6)

    def _pick_output_folder(self) -> None:
        folder = ask_directory_top(self.window, title="Choose Default Output Folder", initialdir=self.general_output_var.get())
        if folder:
            self.general_output_var.set(folder)

    def _build_audio_tab(self) -> None:
        frame = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(frame, text="Audio")
        frame.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(frame, text="Default output format").grid(row=row, column=0, sticky="w", pady=6)
        self.audio_format_var = StringVar(value=self.settings.get("audio", {}).get("default_format", "MP3"))
        ttk.Combobox(frame, textvariable=self.audio_format_var, values=list(SUPPORTED_OUTPUT_FORMATS.values()), state="readonly", width=20).grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        ttk.Label(frame, text="MP3 quality").grid(row=row, column=0, sticky="w", pady=6)
        self.audio_mp3_var = StringVar(value=self.settings.get("audio", {}).get("mp3_quality", "64 kbps"))
        ttk.Combobox(frame, textvariable=self.audio_mp3_var, values=list(MP3_QUALITY_PRESETS.keys()), state="readonly", width=30).grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        ttk.Label(frame, text="OGG quality").grid(row=row, column=0, sticky="w", pady=6)
        self.audio_ogg_var = StringVar(value=self.settings.get("audio", {}).get("ogg_quality", "High (q5)"))
        ttk.Combobox(frame, textvariable=self.audio_ogg_var, values=list(OGG_QUALITY_PRESETS.keys()), state="readonly", width=30).grid(row=row, column=1, sticky="w", pady=6)

    def _build_appearance_tab(self) -> None:
        frame = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(frame, text="Appearance")
        frame.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(frame, text="Theme").grid(row=row, column=0, sticky="w", pady=6)
        self.appearance_theme_var = StringVar(value=self.settings.get("ui", {}).get("theme", "light"))
        ttk.Combobox(frame, textvariable=self.appearance_theme_var, values=["light", "dark", "high_contrast"], state="readonly", width=20).grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        ttk.Label(frame, text="Font size").grid(row=row, column=0, sticky="w", pady=6)
        self.appearance_font_var = StringVar(value=str(self.settings.get("ui", {}).get("font_size", 11)))
        self.appearance_font_box = ttk.Spinbox(
            frame, from_=self.FONT_SIZE_MIN, to=self.FONT_SIZE_MAX, textvariable=self.appearance_font_var, width=8
        )
        self.appearance_font_box.grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        self.appearance_compact_var = BooleanVar(value=self.settings.get("ui", {}).get("toolbar_compact", False))
        ttk.Checkbutton(frame, text="Compact toolbar (icons only)", variable=self.appearance_compact_var).grid(row=row, column=0, columnspan=2, sticky="w", pady=6)

        row += 1
        self.appearance_sidebar_var = BooleanVar(value=self.settings.get("ui", {}).get("sidebar_collapsed", False))
        ttk.Checkbutton(frame, text="Sidebar collapsed by default", variable=self.appearance_sidebar_var).grid(row=row, column=0, columnspan=2, sticky="w", pady=6)

    def _build_advanced_tab(self) -> None:
        frame = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(frame, text="Advanced")
        frame.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(frame, text="XTTS license").grid(row=row, column=0, sticky="w", pady=6)
        self.advanced_xtts_var = BooleanVar(value=self.settings.get("general", {}).get("xtts_license_accepted", False))
        ttk.Checkbutton(frame, text="I accept the Coqui CPML license for XTTS v2", variable=self.advanced_xtts_var).grid(row=row, column=1, sticky="w", pady=6)

        row += 1
        ttk.Label(frame, text="Piper voice folder").grid(row=row, column=0, sticky="w", pady=6)
        self.advanced_piper_dir_var = StringVar(value=self.settings.get("paths", {}).get("piper_voice_dir", "voices/piper"))
        dir_frame = ttk.Frame(frame)
        dir_frame.grid(row=row, column=1, sticky="ew", pady=6)
        dir_frame.columnconfigure(0, weight=1)
        ttk.Entry(dir_frame, textvariable=self.advanced_piper_dir_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(dir_frame, text="Browse…", command=lambda: self._pick_dir(self.advanced_piper_dir_var)).grid(row=0, column=1, padx=(6, 0))

        row += 1
        ttk.Label(frame, text="Pocket voice folder").grid(row=row, column=0, sticky="w", pady=6)
        self.advanced_pocket_dir_var = StringVar(value=self.settings.get("paths", {}).get("pocket_voice_dir", "voices/pocket"))
        dir_frame2 = ttk.Frame(frame)
        dir_frame2.grid(row=row, column=1, sticky="ew", pady=6)
        dir_frame2.columnconfigure(0, weight=1)
        ttk.Entry(dir_frame2, textvariable=self.advanced_pocket_dir_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(dir_frame2, text="Browse…", command=lambda: self._pick_dir(self.advanced_pocket_dir_var)).grid(row=0, column=1, padx=(6, 0))


    def _pick_dir(self, var: StringVar) -> None:
        folder = ask_directory_top(self.window, title="Choose Directory", initialdir=var.get())
        if folder:
            var.set(folder)

    def _font_size(self) -> int:
        try:
            size = int(str(self.appearance_font_var.get()).strip())
        except ValueError:
            size = 0
        if not self.FONT_SIZE_MIN <= size <= self.FONT_SIZE_MAX:
            raise ValueError(
                f"Font size needs a whole number from {self.FONT_SIZE_MIN} to {self.FONT_SIZE_MAX}. "
                "Your other changes are still here, ready to save."
            )
        return size

    def _collect_settings(self) -> dict:
        """The chosen values, or a ValueError with a message meant for the user."""
        return {
            "general": {
                "default_engine": self.general_engine_var.get(),
                "default_language": language_code_from_display(self.general_lang_var.get()),
                "auto_save_output_folder": self.general_autosave_var.get(),
                "confirm_on_exit": self.general_confirm_exit_var.get(),
                "xtts_license_accepted": self.advanced_xtts_var.get(),
            },
            "audio": {
                "default_format": self.audio_format_var.get(),
                "mp3_quality": self.audio_mp3_var.get(),
                "ogg_quality": self.audio_ogg_var.get(),
            },
            "ui": {
                "theme": self.appearance_theme_var.get(),
                "font_size": self._font_size(),
                "toolbar_compact": self.appearance_compact_var.get(),
                "sidebar_collapsed": self.appearance_sidebar_var.get(),
            },
            "paths": {
                "piper_voice_dir": self.advanced_piper_dir_var.get(),
                "pocket_voice_dir": self.advanced_pocket_dir_var.get(),
                "output_folder": self.general_output_var.get(),
            },
        }

    def _apply_settings(self, settings: dict, *, replace: bool = False) -> None:
        """Save ``settings`` and hand them to the running app.

        Sections are merged, so keys this dialog does not show are preserved.
        With ``replace`` everything else goes back to its default as well.
        """
        previous = json.loads(json.dumps(self.app.settings))
        if replace:
            self.app.settings.clear()
        for section, values in settings.items():
            current = self.app.settings.get(section)
            if isinstance(values, dict) and isinstance(current, dict):
                current.update(values)
            else:
                self.app.settings[section] = values
        save_app_settings(self.app.settings)
        apply_theme(resolve_theme(settings.get("ui", {}).get("theme", "light")), self.app.root)
        self.app._rebuild_styles()
        for wizard_attr in ("voice_wizard", "doc_wizard", "lang_learning_wizard"):
            wizard = getattr(self.app, wizard_attr, None)
            if wizard and wizard.window.winfo_exists():
                wizard._rebuild_styles()
        # Fonts, folders and toolbar belong to the main window, which applies them itself.
        if hasattr(self.app, "on_settings_applied"):
            self.app.on_settings_applied(previous)

    def _on_ok(self) -> None:
        if self._on_apply():
            self.window.destroy()

    def _on_cancel(self) -> None:
        self.window.destroy()

    def _on_apply(self) -> bool:
        """Save the choices; returns False (keeping the dialog open) if one needs attention."""
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            show_error(self.window, "Please check the font size", str(exc))
            self.notebook.select(self.appearance_font_box.master)
            self.appearance_font_box.focus_set()
            return False
        return self._save_and_apply(settings)

    def _save_and_apply(self, settings: dict, *, replace: bool = False) -> bool:
        try:
            self._apply_settings(settings, replace=replace)
        except OSError as exc:
            show_error(
                self.window, "Settings could not be saved",
                f"{exc}\n\nPlease check that the app folder is writable, then try again.",
            )
            return False
        return True

    def _on_reset(self) -> None:
        if ask_yes_no(self.window, "Reset Settings", "Reset all settings to defaults? This cannot be undone."):
            if not self._save_and_apply(normalize_app_settings({}), replace=True):
                return
            # Reopen with defaults
            self.window.destroy()
            self.app.settings_dialog = SettingsDialog(self.app)


class App:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title("Local TTS Audio Generator")
        set_initial_window_geometry(
            self.root,
            width_fraction=0.96,
            height_fraction=0.95,
            min_width=900,
            min_height=680,
        )

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.service = SynthesisCoordinator(self.enqueue_log)
        self.worker: threading.Thread | None = None
        self.preview_worker: threading.Thread | None = None
        self.document_import_worker: threading.Thread | None = None
        self.preview_stop_event = threading.Event()
        self.preview_job_id = 0
        self.practice_session: LanguagePracticeSession | None = None
        self.last_selection_start_offset: int | None = None
        self.player = AudioPlayer(self.enqueue_log)
        self.settings = load_app_settings()
        # Apply voice directory settings to module-level constants
        global PIPER_VOICE_DIR, POCKET_VOICE_DIR
        PIPER_VOICE_DIR = Path(self.settings.get("paths", {}).get("piper_voice_dir", "voices/piper"))
        POCKET_VOICE_DIR = Path(self.settings.get("paths", {}).get("pocket_voice_dir", "voices/pocket"))
        self.voice_wizard: PiperVoiceWizard | None = None
        self.doc_wizard: DocumentToAudioWizard | None = None
        self.dub_wizard = None
        self.lang_learning_wizard: LanguageLearningWizard | None = None
        self.piper_voice_options = discover_local_piper_voices()

        initial_language = self.settings.get("general", {}).get("default_language", "en")
        if initial_language not in available_languages(self.piper_voice_options):
            initial_language = "en"
        self.language = StringVar(value=initial_language)
        self.language_display = StringVar(value=language_display_name(initial_language))
        initial_engine = self.settings.get("general", {}).get("default_engine", ENGINE_AUTO)
        self.engine = StringVar(value=initial_engine if initial_engine in ENGINE_SUMMARIES else ENGINE_AUTO)
        self._syncing_voice_settings = False
        initial_piper_voice = default_piper_voice_for_language(
            self.settings, initial_language, self.piper_voice_options
        ) or self.settings.get("default_piper_voice_label", DEFAULT_PIPER_VOICE_LABEL)
        if initial_piper_voice not in self.piper_voice_options:
            initial_piper_voice = DEFAULT_PIPER_VOICE_LABEL
        self.piper_voice_label = StringVar(value=initial_piper_voice)
        self.speaker_name = StringVar(value=DEFAULT_SPEAKER)
        self.pocket_voice = StringVar(value=pocket_default_voice("hu"))
        self.speaker_wav = StringVar()
        self.output_file = StringVar(value=str(self._default_output_path()))
        self.status = StringVar(value="Ready")
        self.playback_toggle_label = StringVar(value="Pause")
        self.read_translations = BooleanVar(value=True)
        self.speed = DoubleVar(value=1.0)
        self.generation_modal: Toplevel | None = None
        self.generation_progress = None
        self.generation_status = StringVar(value="")
        self.generation_result_path: Path | None = None
        self.generation_cancel_event = threading.Event()
        self.voice_preview_worker: threading.Thread | None = None
        self.voice_preview_stop_event = threading.Event()
        self.voice_preview_buttons: list[ttk.Button] = []
        self.generation_close_button = None
        self.generation_open_file_button = None
        self.generation_open_folder_button = None
        self._text_dirty = False

        # Sidebar state
        self.sidebar_collapsed = BooleanVar(value=self.settings.get("ui", {}).get("sidebar_collapsed", False))
        self.log_visible = BooleanVar(value=bool(self.settings.get("ui", {}).get("log_visible", False)))
        self.text_stats = StringVar(value="")
        self.settings_dialog: SettingsDialog | None = None

        # Apply theme from settings
        theme_name = self.settings.get("ui", {}).get("theme", "light")
        ttk.Style(self.root).theme_use("clam")
        apply_theme(resolve_theme(theme_name), self.root)

        self._build_ui()
        self.language_display.trace_add("write", self._on_language_display_changed)
        self.engine.trace_add("write", self.on_voice_settings_changed)
        self.piper_voice_label.trace_add("write", self._on_piper_voice_label_changed)
        self.speaker_wav.trace_add("write", self.on_voice_settings_changed)
        self.on_voice_settings_changed()
        self._bind_shortcuts()
        self.root.protocol("WM_DELETE_WINDOW", self._confirm_exit)
        self.root.after(150, self.flush_logs)
        self.root.after_idle(self._show_settings_notice)

    def _show_settings_notice(self) -> None:
        if SETTINGS_NOTICE:
            show_info(self.root, "Your settings", SETTINGS_NOTICE)

    def _on_language_display_changed(self, *_args) -> None:
        self.language.set(language_code_from_display(self.language_display.get()))
        self.on_voice_settings_changed()
        self._rebuild_engine_submenu()

    def _on_piper_voice_label_changed(self, *_args) -> None:
        if not getattr(self, "_syncing_voice_settings", False):
            self._remember_piper_voice_for_language(
                self.language.get(), self.piper_voice_label.get()
            )
        self.on_voice_settings_changed()

    def _remember_piper_voice_for_language(self, language: str, label: str) -> None:
        metadata = self.piper_voice_options.get(label)
        if metadata is None or piper_language_of_code(metadata["code"]) != language:
            return
        preferences = normalize_piper_voice_defaults(
            self.settings.get("default_piper_voice_by_language", {})
        )
        changed = preferences.get(language) != label
        preferences[language] = label
        self.settings["default_piper_voice_by_language"] = preferences
        if self.settings.get("default_piper_voice_label") != label:
            self.settings["default_piper_voice_label"] = label
            changed = True
        if changed:
            save_app_settings(self.settings)

    def _rebuild_engine_submenu(self) -> None:
        """Rebuild the Engine submenu to show only engines supporting the current language."""
        if not hasattr(self, "engine_submenu"):
            return
        self.engine_submenu.delete(0, "end")
        lang = self.language.get()
        supported = engines_supporting_language(lang, self.piper_voice_options)
        for eng in [ENGINE_AUTO] + supported:
            self.engine_submenu.add_radiobutton(label=eng, variable=self.engine, value=eng, command=self.on_voice_settings_changed)
        # If current engine not supported, it will be corrected by on_voice_settings_changed

    def _show_missing_dependency(self, package: str, install_cmd: str, extra: str = "") -> None:
        """Show a dialog for a missing dependency with action buttons."""
        message = f"Required package '{package}' is not installed.{extra}"
        dialog = Toplevel(self.root)
        dialog.transient(self.root)
        dialog.title("Missing Dependency")
        dialog.resizable(False, False)
        dialog.grab_set()

        main = ttk.Frame(dialog, padding=16)
        main.pack(fill="both", expand=True)

        ttk.Label(main, text=message, wraplength=400, justify="left").pack(anchor="w", pady=(0, 8))
        ttk.Label(main, text="Install with:", style="Hint.TLabel").pack(anchor="w")
        cmd_var = StringVar(value=install_cmd)
        cmd_entry = ttk.Entry(main, textvariable=cmd_var, width=50, state="readonly")
        cmd_entry.pack(fill="x", pady=(4, 12))

        btns = ttk.Frame(main)
        btns.pack(fill="x")
        ttk.Button(btns, text="Copy Command", command=lambda: self._copy_to_clipboard(install_cmd)).pack(side="left")
        ttk.Button(btns, text="Open README", command=lambda: webbrowser.open_new_tab(REPOSITORY_URL)).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="Retry", style="Accent.TButton", command=lambda: (dialog.destroy(), self._retry_after_missing_dep(package))).pack(side="right")
        ttk.Button(btns, text="Dismiss", command=dialog.destroy).pack(side="right", padx=(0, 8))

    def _copy_to_clipboard(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.enqueue_log("Install command copied to clipboard.")

    def _retry_after_missing_dep(self, package: str) -> None:
        """Try the generation again; a package installed meanwhile is picked up on import."""
        importlib.invalidate_caches()
        self.enqueue_log(f"Trying again with {package}…")
        self.start_generation()

    def _show_missing_piper_voice(self, voice_code: str) -> None:
        """Show dialog for missing Piper voice with 'Open Voice Wizard' button."""
        dialog = Toplevel(self.root)
        dialog.transient(self.root)
        dialog.title("Missing Piper Voice")
        dialog.resizable(False, False)
        dialog.grab_set()

        main = ttk.Frame(dialog, padding=16)
        main.pack(fill="both", expand=True)

        ttk.Label(main, text=f"Piper voice '{voice_code}' is not installed.", wraplength=400).pack(anchor="w", pady=(0, 8))
        ttk.Label(main, text="You can download it from the Voice Wizard.", style="Hint.TLabel").pack(anchor="w", pady=(0, 12))

        btns = ttk.Frame(main)
        btns.pack(fill="x")
        ttk.Button(btns, text="Open Voice Wizard", style="Accent.TButton", command=lambda: (dialog.destroy(), self.open_voice_wizard())).pack(side="right")
        ttk.Button(btns, text="Dismiss", command=dialog.destroy).pack(side="right", padx=(0, 8))

    def _rebuild_styles(self) -> None:
        """Refresh what a ttk style cannot recolour: text tags and the log colours."""
        if hasattr(self, "text"):
            self.text.tag_configure(READ_ALOUD_LINE_TAG, background=READ_ALOUD_HIGHLIGHT)
        if hasattr(self, "log"):
            colors = THEMES[CURRENT_THEME]
            self.log.configure(bg=colors["log_bg"], fg=colors["log_fg"], highlightbackground=TEXT_BORDER)
        self.root.update_idletasks()

    def _shortcut_actions(self) -> list[tuple[str, str, str, Callable[[], None]]]:
        """(event, shown keys, description, action) — one list for bindings, menus and help."""
        return [
            ("<Control-n>", "Ctrl+N", "New text", self.new_document),
            ("<Control-o>", "Ctrl+O", "Open text or document", self.load_text_file),
            ("<Control-s>", "Ctrl+S", "Save audio as", self.save_audio_as),
            ("<Control-comma>", "Ctrl+,", "Settings", self.open_settings),
            ("<Control-l>", "Ctrl+L", "Show or hide the log", self._toggle_log),
            ("<Control-q>", "Ctrl+Q", "Exit", self._confirm_exit),
            ("<F1>", "F1", "Keyboard shortcuts", self.show_shortcuts),
            ("<F5>", "F5", "Generate audio", self.start_generation),
            ("<F6>", "F6", "Read aloud from the cursor or selection", self.start_read_aloud),
            ("<F7>", "F7", "Pause or resume reading", self.toggle_playback_pause),
            ("<F9>", "F9", "Show or hide the options panel", self._toggle_sidebar),
            ("<Escape>", "Esc", "Stop reading", self.stop_playback),
        ]

    def _bind_shortcuts(self) -> None:
        """Bind shortcuts to the main window only, so dialogs keep their own keys."""
        for event, _keys, _description, action in self._shortcut_actions():
            def run(_event, action=action) -> str:
                action()
                return "break"

            self.root.bind(event, run)
            # The editor's class bindings run before the window's: Ctrl+O would first
            # insert a line. Binding on the editor itself, with "break", prevents that.
            self.text.bind(event, run)

    def _accelerator(self, description: str) -> str:
        return next(keys for _event, keys, text, _action in self._shortcut_actions() if text == description)

    def show_shortcuts(self) -> None:
        lines = "\n".join(f"{keys}\t{text}" for _event, keys, text, _action in self._shortcut_actions())
        show_info(self.root, "Keyboard shortcuts", lines)

    def _build_ui(self) -> None:
        self._build_menu_bar()
        main = ttk.Frame(self.root)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        self.toolbar = self._build_toolbar(main)
        self.toolbar.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Separator(main, orient="horizontal").grid(row=1, column=0, columnspan=2, sticky="ew")

        self.text_area_frame = ttk.Frame(main)
        self.text_area_frame.grid(row=2, column=0, sticky="nsew")
        self.text_area_frame.columnconfigure(0, weight=1)
        self.text_area_frame.rowconfigure(0, weight=1)
        self.sidebar_frame = ttk.Frame(main, style="Sidebar.TFrame")
        # The panel also spans the log's row, so opening the log never hides options.
        self.sidebar_frame.grid(row=2, column=1, rowspan=2, sticky="ns")

        # The editor comes first so Tab moves from text to options.
        self._build_text_area()
        self._build_sidebar()
        self._build_status_bar(main)
        if self.sidebar_collapsed.get():
            self.sidebar_frame.grid_remove()
        self._rebuild_styles()

    def _build_menu_bar(self) -> None:
        """Native menus: reachable with Alt, and out of the way of the main actions."""
        bar = Menu(self.root, tearoff=0)

        file_menu = Menu(bar, tearoff=0)
        file_menu.add_command(label="New", accelerator=self._accelerator("New text"), command=self.new_document)
        file_menu.add_command(
            label="Open text…", accelerator=self._accelerator("Open text or document"), command=self.load_text_file
        )
        file_menu.add_command(
            label="Save audio as…", accelerator=self._accelerator("Save audio as"), command=self.save_audio_as
        )
        file_menu.add_separator()
        file_menu.add_command(label="Settings…", accelerator=self._accelerator("Settings"), command=self.open_settings)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", accelerator=self._accelerator("Exit"), command=self._confirm_exit)

        edit_menu = Menu(bar, tearoff=0)
        for label, keys, event in (
            ("Undo", "Ctrl+Z", "<<Undo>>"),
            ("Redo", "Ctrl+Shift+Z", "<<Redo>>"),
            (None, None, None),
            ("Cut", "Ctrl+X", "<<Cut>>"),
            ("Copy", "Ctrl+C", "<<Copy>>"),
            ("Paste", "Ctrl+V", "<<Paste>>"),
            ("Select all", "Ctrl+A", "<<SelectAll>>"),
        ):
            if label is None:
                edit_menu.add_separator()
            else:
                edit_menu.add_command(
                    label=label, accelerator=keys, command=lambda event=event: self.text.event_generate(event)
                )

        view_menu = Menu(bar, tearoff=0)
        self.options_shown = BooleanVar(value=not self.sidebar_collapsed.get())
        view_menu.add_checkbutton(
            label="Options panel", variable=self.options_shown, command=self._toggle_sidebar,
            accelerator=self._accelerator("Show or hide the options panel"),
        )
        view_menu.add_checkbutton(
            label="Log", variable=self.log_visible, command=self._apply_log_visibility,
            accelerator=self._accelerator("Show or hide the log"),
        )
        view_menu.add_separator()
        view_menu.add_command(label="Export log…", command=self.export_log)
        view_menu.add_command(label="Clear log", command=self._clear_log)

        self.voice_menu = Menu(bar, tearoff=0)
        self.engine_submenu = Menu(self.voice_menu, tearoff=0)
        self._rebuild_engine_submenu()
        self.voice_menu.add_cascade(label="Engine", menu=self.engine_submenu)
        self.voice_menu.add_command(label="Get more voices…", command=self.open_voice_wizard)

        tools_menu = Menu(bar, tearoff=0)
        tools_menu.add_command(label="Convert documents to audio…", command=self.open_document_wizard)
        tools_menu.add_command(label="Dub audio or video…", command=self.open_dubbing_wizard)
        tools_menu.add_separator()
        # Always listed: the window explains how to set the feature up when it is missing.
        tools_menu.add_command(label="Language learning…", command=self.open_language_learning)
        tools_menu.add_command(label="Export language pairs…", command=self.export_language_pairs)

        help_menu = Menu(bar, tearoff=0)
        help_menu.add_command(
            label="Keyboard shortcuts…", accelerator=self._accelerator("Keyboard shortcuts"),
            command=self.show_shortcuts,
        )
        help_menu.add_command(label="Compare engines…", command=self.show_engine_performance_reference)
        help_menu.add_command(label="Dubbing guide…", command=self.show_dubbing_guide)
        help_menu.add_separator()
        help_menu.add_command(label="Project on GitHub", command=self.open_repository)
        help_menu.add_command(label="About…", command=self.show_about)

        for label, menu in (
            ("File", file_menu), ("Edit", edit_menu), ("View", view_menu), ("Voice", self.voice_menu),
            ("Tools", tools_menu), ("Help", help_menu),
        ):
            # "Voice" takes Alt+O because "View" already uses Alt+V.
            bar.add_cascade(label=label, menu=menu, underline=1 if label == "Voice" else 0)
        self.root.configure(menu=bar)

    def _build_toolbar(self, parent) -> ttk.Frame:
        toolbar = ttk.Frame(parent, style="Toolbar.TFrame", padding=(12, 8))
        self.generate_button = ttk.Button(toolbar, style="Accent.TButton", command=self._generate_or_cancel)
        self.read_button = ttk.Button(toolbar, command=self.start_read_aloud)
        self.load_button = ttk.Button(toolbar, command=self.load_text_file)
        # Tooltips repeat the label for the compact, icon-only toolbar and add the shortcut.
        for button, tip in (
            (self.generate_button, "Create an audio file (F5)"),
            (self.read_button, "Read the text aloud from the cursor (F6)"),
            (self.load_button, "Open a text file or document (Ctrl+O)"),
        ):
            button.pack(side="left", padx=(0, 8))
            add_tooltip(button, tip)

        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=(4, 12), pady=2)
        self.pause_playback_button = ttk.Button(toolbar, command=self.pause_playback)
        self.resume_playback_button = ttk.Button(toolbar, command=self.resume_playback)
        self.stop_playback_button = ttk.Button(toolbar, command=self.stop_playback)
        for button, icon, tip in (
            (self.pause_playback_button, "pause", "Pause reading (F7)"),
            (self.resume_playback_button, "resume", "Resume reading (F7)"),
            (self.stop_playback_button, "stop", "Stop reading (Esc)"),
        ):
            button.configure(style="Icon.TButton", state="disabled")
            set_button_icon(button, icon)
            button.pack(side="left", padx=(0, 4))
            add_tooltip(button, tip)

        self.sidebar_toggle_btn = ttk.Button(toolbar, style="Icon.TButton", command=self._toggle_sidebar)
        set_button_icon(self.sidebar_toggle_btn, "options")
        self.sidebar_toggle_btn.pack(side="right")
        add_tooltip(self.sidebar_toggle_btn, "Show or hide the options panel (F9)")
        self._apply_toolbar_density()
        return toolbar

    def _apply_toolbar_density(self) -> None:
        """Show icons with labels, or only icons when the compact toolbar is chosen."""
        self._set_generation_active(bool(self.worker and self.worker.is_alive()))
        for button, icon, text in (
            (self.read_button, "read", "Read aloud"),
            (self.load_button, "load", "Open text"),
        ):
            self._label_toolbar_button(button, icon, text)

    def _label_toolbar_button(self, button, icon: str, text: str, *, on_accent: bool = False) -> None:
        compact = bool(self.settings.get("ui", {}).get("toolbar_compact", False))
        button.configure(text="" if compact else f" {text}", compound="left", width=0)
        set_button_icon(button, icon, on_accent=on_accent)

    def _build_status_bar(self, parent) -> None:
        ttk.Separator(parent, orient="horizontal").grid(row=4, column=0, columnspan=2, sticky="ew")
        bar = ttk.Frame(parent, padding=(12, 4))
        bar.grid(row=5, column=0, columnspan=2, sticky="ew")
        bar.columnconfigure(0, weight=1)
        # width=1 lets a long message be cut at the edge instead of widening the window.
        self.status_label = ttk.Label(bar, textvariable=self.status, width=1)
        self.status_label.grid(row=0, column=0, sticky="ew")
        ttk.Label(bar, textvariable=self.text_stats, style="Hint.TLabel").grid(row=0, column=1, padx=12)
        self.log_toggle_button = ttk.Button(bar, command=self._toggle_log, padding=(8, 2))
        self.log_toggle_button.grid(row=0, column=2)

        self.log_panel = ttk.Frame(parent, padding=(12, 0, 12, 12))
        self.log_panel.grid(row=3, column=0, sticky="ew")
        self.log_panel.columnconfigure(0, weight=1)
        self.log = Text(self.log_panel, height=8, wrap="word", font=(FONT_MONO, 10), padx=10, pady=8)
        self.log.grid(row=0, column=0, sticky="ew")
        self.log.configure(state="disabled")
        add_context_menu(self.log)
        scroll = ttk.Scrollbar(self.log_panel, orient="vertical", command=self.log.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)
        actions = ttk.Frame(self.log_panel)
        actions.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(actions, text="Export log…", command=self.export_log).pack(side="left")
        ttk.Button(actions, text="Clear", command=self._clear_log).pack(side="left", padx=(8, 0))
        self._show_log_panel()

    def _toggle_log(self) -> None:
        self.log_visible.set(not self.log_visible.get())
        self._apply_log_visibility()

    def _show_log_panel(self) -> None:
        visible = self.log_visible.get()
        self.log_toggle_button.configure(text="Hide log" if visible else "Show log")
        if visible:
            self.log_panel.grid()
            self.log.see("end")
        else:
            self.log_panel.grid_remove()

    def _apply_log_visibility(self) -> None:
        self._show_log_panel()
        self.settings.setdefault("ui", {})["log_visible"] = self.log_visible.get()
        save_app_settings(self.settings)

    def _build_sidebar(self) -> None:
        """Build the options panel: a short label above each full-width control."""
        panel = ttk.Frame(self.sidebar_frame, style="Sidebar.TFrame", padding=(4, 12, 16, 12))
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1, minsize=330)
        row = 0

        def field(label) -> ttk.Frame:
            """Add a caption and return a frame for the control and its small buttons."""
            nonlocal row
            source = {"textvariable": label} if isinstance(label, StringVar) else {"text": label}
            ttk.Label(panel, style="Field.TLabel", **source).grid(row=row, column=0, sticky="w")
            holder = ttk.Frame(panel, style="Sidebar.TFrame")
            holder.grid(row=row + 1, column=0, sticky="ew", pady=(2, 10))
            holder.columnconfigure(0, weight=1)
            row += 2
            return holder

        def small_button(holder, column: int, icon: str, tip: str, command) -> ttk.Button:
            button = ttk.Button(holder, style="Icon.TButton", command=command)
            set_button_icon(button, icon)
            button.grid(row=0, column=column, padx=(6, 0))
            add_tooltip(button, tip)
            return button

        self.lang_box = ttk.Combobox(
            field("Language"),
            textvariable=self.language_display,
            values=[language_display_name(c) for c in available_languages(self.piper_voice_options)],
            state="readonly",
            width=1,
        )
        self.lang_box.grid(row=0, column=0, sticky="ew")

        engine_area = field("Engine")
        self.engine_box = ttk.Combobox(
            engine_area,
            textvariable=self.engine,
            values=[ENGINE_AUTO, ENGINE_PIPER, ENGINE_XTTS, ENGINE_POCKET],
            state="readonly",
            width=1,
        )
        self.engine_box.grid(row=0, column=0, sticky="ew")
        self.engine_help_button = ttk.Button(
            engine_area, text="?", style="Icon.TButton", width=2, command=self.show_engine_performance_reference
        )
        self.engine_help_button.grid(row=0, column=1, padx=(6, 0))
        add_tooltip(self.engine_help_button, "Compare engine speed and memory use")
        self.engine_hint = StringVar(value="")
        ttk.Label(engine_area, textvariable=self.engine_hint, style="Hint.TLabel", wraplength=330).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )

        # One voice control per engine; _show_voice_widget() reveals the one in use.
        self.voice_label_var = StringVar(value="Voice")
        voice_area = field(self.voice_label_var)
        self.piper_voice_box = ttk.Combobox(
            voice_area, textvariable=self.piper_voice_label, values=list(self.piper_voice_options), state="readonly",
            width=1,
        )
        self.pocket_voice_box = ttk.Combobox(
            voice_area, textvariable=self.pocket_voice, values=POCKET_PREDEFINED_VOICES, state="readonly", width=1
        )
        self.speaker_name_entry = ttk.Combobox(
            voice_area, textvariable=self.speaker_name, values=XTTS_BUILTIN_SPEAKERS, state="normal", width=1
        )
        for widget in (self.piper_voice_box, self.pocket_voice_box, self.speaker_name_entry):
            widget.grid(row=0, column=0, sticky="ew")
            widget.grid_remove()
        add_context_menu(self.speaker_name_entry)
        self.voice_preview_button = small_button(
            voice_area, 1, "preview", "Hear this voice; press again to stop", lambda: self.preview_selected_voice()
        )
        self.voice_preview_buttons.append(self.voice_preview_button)
        small_button(voice_area, 2, "add", "Get more voices", self.open_voice_wizard)

        reference_area = field("Reference recording (optional, to clone a voice)")
        self.speaker_wav_entry = ttk.Entry(reference_area, textvariable=self.speaker_wav, width=1)
        self.speaker_wav_entry.grid(row=0, column=0, sticky="ew")
        add_context_menu(self.speaker_wav_entry)
        self.speaker_wav_button = small_button(
            reference_area, 1, "browse", "Choose a WAV recording", self.pick_reference_wav
        )

        self.speed_label = ttk.Label(panel, text="Speed: 1.0x", style="Field.TLabel")
        self.speed_label.grid(row=row, column=0, sticky="w")
        self.speed_slider = ttk.Scale(
            panel, from_=0.5, to=2.0, variable=self.speed, orient="horizontal", command=self._on_speed_changed
        )
        self.speed_slider.grid(row=row + 1, column=0, sticky="ew", pady=(4, 12))
        row += 2

        output_area = field("Save audio to")
        self.output_file_entry = ttk.Entry(output_area, textvariable=self.output_file, width=1)
        self.output_file_entry.grid(row=0, column=0, sticky="ew")
        # A path is most useful from its end: the file name.
        self.output_file.trace_add("write", lambda *_: self.root.after_idle(self.output_file_entry.xview_moveto, 1))
        self.root.after_idle(self.output_file_entry.xview_moveto, 1)
        add_context_menu(self.output_file_entry)
        small_button(output_area, 1, "browse", "Choose where to save", self.pick_output_file)

        # Shown only while a language-practice batch is loaded.
        self.practice_panel = ttk.Frame(panel, style="Sidebar.TFrame")
        self.practice_panel.grid(row=row, column=0, sticky="ew")
        self.read_translations_check = ttk.Checkbutton(
            self.practice_panel, text="Read English translations", variable=self.read_translations
        )
        self.read_translations_check.pack(anchor="w")
        self.export_pairs_button = ttk.Button(
            self.practice_panel, text="Export language pairs…", command=self.export_language_pairs
        )
        self.export_pairs_button.pack(anchor="w", pady=(6, 0))
        self.practice_panel.grid_remove()

    def _build_text_area(self) -> None:
        """Build the main text editing area."""
        self.textbox = ttk.Frame(self.text_area_frame)
        self.textbox.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        self.textbox.columnconfigure(0, weight=1)
        self.textbox.rowconfigure(0, weight=1)

        self.text = Text(
            self.textbox,
            wrap="word",
            width=1,
            height=1,
            font=(FONT_BODY, self._editor_font_size()),
            padx=16,
            pady=14,
            spacing2=3,
            spacing3=4,
            undo=True,
            exportselection=False,
        )
        self.text.grid(row=0, column=0, sticky="nsew")
        add_context_menu(self.text)
        text_scroll = ttk.Scrollbar(self.textbox, orient="vertical", command=self.text.yview)
        text_scroll.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self.text.configure(yscrollcommand=text_scroll.set)
        self.text.bind("<ButtonRelease-1>", self.on_text_click)
        self.text.bind("<ButtonRelease-1>", self.update_selection_cache, add="+")
        self.text.bind("<KeyRelease>", self.update_selection_cache, add="+")
        self.text.bind("<<Modified>>", self._on_text_change, add="+")
        # The hint is a label over the editor, never editor content: it cannot be
        # read aloud, undone into the text, or mistaken for unsaved work.
        self.placeholder = ttk.Label(self.text, text=TEXT_PLACEHOLDER, style="Placeholder.TLabel", cursor="xterm")
        self.placeholder.bind("<Button-1>", lambda _event: self.text.focus_set())
        self._refresh_text_state()

    def _editor_font_size(self) -> int:
        size = self.settings.get("ui", {}).get("font_size", 11)
        return max(9, min(24, size)) if isinstance(size, int) else 11

    def _refresh_text_state(self) -> None:
        """Update the empty-editor hint and the word count."""
        words = len(self.text.get("1.0", "end-1c").split())
        if words or self.text.get("1.0", "end-1c"):
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=0, y=0)  # inside the editor's own padding
        self.text_stats.set(describe_text_length(words, self.speed.get()))

    def _on_text_change(self, _event=None) -> None:
        if self.text.edit_modified():
            self._text_dirty = True
            self.text.edit_modified(False)
            self._refresh_text_state()

    def _check_dirty_and_confirm(self) -> bool:
        if not self._text_dirty:
            return True
        if not ask_yes_no(self.root, "Unsaved changes", "Discard unsaved text?"):
            return False
        self._text_dirty = False
        return True

    def _mark_text_clean(self) -> None:
        # <<Modified>> arrives later; clearing the widget's own flag stops it from
        # marking freshly loaded text as unsaved.
        self.text.edit_modified(False)
        self._text_dirty = False
        self._refresh_text_state()

    def _toggle_sidebar(self) -> None:
        if self.sidebar_collapsed.get():
            self._expand_sidebar()
        else:
            self._collapse_sidebar()

    def _collapse_sidebar(self) -> None:
        self.sidebar_frame.grid_remove()
        self.sidebar_collapsed.set(True)
        self.options_shown.set(False)
        self.settings.setdefault("ui", {})["sidebar_collapsed"] = True
        save_app_settings(self.settings)

    def _expand_sidebar(self) -> None:
        self.sidebar_frame.grid()
        self.sidebar_collapsed.set(False)
        self.options_shown.set(True)
        self.settings.setdefault("ui", {})["sidebar_collapsed"] = False
        save_app_settings(self.settings)

    def _running_workers(self) -> dict[str, threading.Thread]:
        """Background work that leaving the app would interrupt, by what to call it."""
        candidates = {
            "Audio generation": self.worker,
            "Document conversion": getattr(self.doc_wizard, "worker", None),
            "Dubbing": getattr(self.dub_wizard, "worker", None),
        }
        return {name: worker for name, worker in candidates.items() if worker is not None and worker.is_alive()}

    def _confirm_exit(self) -> None:
        """Leave the app, asking once and naming anything that would be lost."""
        losses = [f"{name} is still running." for name in self._running_workers()]
        if getattr(self, "voice_download_active", False):
            losses.append("A voice is still downloading.")
        if self._text_dirty and self.get_text_content().strip():
            losses.append("Your text has changes that are not saved in a file.")
        if losses:
            question = "\n".join(losses) + "\n\nStop and exit anyway?"
        elif self.settings.get("general", {}).get("confirm_on_exit", True):
            question = "Ready to leave?"
        else:
            question = ""
        if question and not ask_yes_no(self.root, "Exit", question):
            return
        self.generation_cancel_event.set()
        for wizard in (self.doc_wizard, self.dub_wizard):
            if wizard is not None:
                wizard.stop_event.set()
        self.stop_playback()
        self._quit_when_idle(time.monotonic() + 5)

    def _quit_when_idle(self, deadline: float) -> None:
        """Give workers a moment to stop cleanly, without freezing the window."""
        if self._running_workers() and time.monotonic() < deadline:
            self.root.after(100, self._quit_when_idle, deadline)
            return
        self.root.quit()

    def new_document(self) -> None:
        """Clear the text area for a new document."""
        if not self._check_dirty_and_confirm():
            return
        self.text.delete("1.0", "end")
        self.clear_language_practice()
        self.last_selection_start_offset = None
        self.clear_read_aloud_highlight()
        self._mark_text_clean()
        self.enqueue_log("New document created.")

    def activate_language_practice(
        self,
        pairs: list[tuple[str, str]],
        target_language: str,
        pair_pause_ms: int,
        *,
        repeat_target_sentence: bool = False,
        speak: bool,
    ) -> None:
        """Move generated PT/ES pairs into the editable main speech workflow."""
        if not pairs:
            return
        language = normalize_learning_language(target_language)
        lines: list[str] = []
        for target, translation in pairs:
            lines.extend((target.strip(), translation.strip(), ""))
        self.text.delete("1.0", END)
        self.text.insert("1.0", "\n".join(lines).rstrip())
        self.practice_session = LanguagePracticeSession(
            language,
            max(0, pair_pause_ms),
            repeat_target_sentence,
        )
        self.read_translations.set(True)
        self.language_display.set(language_display_name(language))
        self.practice_panel.grid()
        self.last_selection_start_offset = None
        self.clear_read_aloud_highlight()
        self.root.lift()
        self.root.focus_force()
        self.enqueue_log(
            f"Loaded {len(pairs)} {language_display_name(language)} / English practice pairs into the main editor."
        )
        if speak:
            self.root.after(0, self.start_read_aloud)

    def clear_language_practice(self) -> None:
        self.practice_session = None
        if hasattr(self, "read_translations"):
            self.read_translations.set(True)
        if hasattr(self, "practice_panel"):
            self.practice_panel.grid_remove()

    def current_language_pairs(self) -> list[tuple[str, str]]:
        if getattr(self, "practice_session", None) is None:
            return []
        return language_practice_pairs(self.get_text_content())

    def export_language_pairs(self) -> None:
        pairs = self.current_language_pairs()
        if not pairs:
            show_info(self.root, "No language pairs", "Generate a language-learning batch first.")
            return
        format_var = StringVar(value="Text")
        dialog = Toplevel(self.root)
        dialog.transient(self.root)
        dialog.title("Export Language Pairs")
        dialog.resizable(False, False)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Export format").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=format_var,
            values=["Text", "Anki CSV", "JSON"],
            state="readonly",
            width=18,
        ).pack(anchor="w", pady=(6, 12))
        ttk.Button(
            frame,
            text="Export",
            command=lambda: self._save_language_pairs(format_var.get(), dialog),
        ).pack(side="right")
        ttk.Button(frame, text="Cancel", command=dialog.destroy).pack(side="right", padx=(0, 8))

    def _save_language_pairs(self, fmt: str, dialog: Toplevel | None = None) -> None:
        pairs = self.current_language_pairs()
        extension = ".txt" if fmt == "Text" else ".csv" if fmt == "Anki CSV" else ".json"
        path = ask_save_file_top(
            self.root,
            title="Save language pairs",
            defaultextension=extension,
            filetypes=[("All files", "*.*")],
        )
        if not path:
            return
        try:
            if fmt == "Text":
                content = "\n\n".join(f"{target}\n{translation}".rstrip() for target, translation in pairs)
                Path(path).write_text(content, encoding="utf-8")
            elif fmt == "Anki CSV":
                import csv

                with Path(path).open("w", encoding="utf-8", newline="") as output:
                    writer = csv.writer(output)
                    writer.writerow(["Front", "Back", "Tags"])
                    writer.writerows((target, translation, "language-learning") for target, translation in pairs)
            else:
                data = [{"front": target, "back": translation, "tags": ["language-learning"]} for target, translation in pairs]
                Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            show_error(self.root, "Export Error", str(exc))
            return
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()
        self.enqueue_log(f"Exported {len(pairs)} language pairs to {Path(path).name}")

    def save_audio_as(self) -> None:
        """Pick output file and generate audio."""
        if self.pick_output_file():
            self.start_generation()

    def export_log(self) -> None:
        """Export the status log to a file."""
        path = ask_save_file_top(
            self.root,
            title="Export Log",
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            log_content = self.log.get("1.0", "end-1c")
            Path(path).write_text(log_content, encoding="utf-8")
            self.enqueue_log(f"Log exported to {path}")
        except Exception as exc:
            show_error(self.root, "Export Failed", str(exc))

    def _clear_log(self) -> None:
        """Clear the log panel."""
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def open_settings(self) -> None:
        """Open the settings dialog, or bring the open one forward."""
        if self.settings_dialog is not None and self.settings_dialog.window.winfo_exists():
            self.settings_dialog.window.lift()
            return
        self.settings_dialog = SettingsDialog(self)

    def on_settings_applied(self, previous: dict) -> None:
        """Make saved settings take effect in the running app."""
        global PIPER_VOICE_DIR, POCKET_VOICE_DIR

        def changed(section: str, key: str) -> bool:
            return self.settings.get(section, {}).get(key) != previous.get(section, {}).get(key)

        paths = self.settings.get("paths", {})
        if changed("paths", "piper_voice_dir") or changed("paths", "pocket_voice_dir"):
            PIPER_VOICE_DIR = Path(paths.get("piper_voice_dir", "voices/piper"))
            POCKET_VOICE_DIR = Path(paths.get("pocket_voice_dir", "voices/pocket"))
            self.reload_piper_voices()
        if changed("paths", "output_folder") or changed("audio", "default_format"):
            self.output_file.set(str(self._default_output_path()))
        self.text.configure(font=(FONT_BODY, self._editor_font_size()))
        self._apply_toolbar_density()

    def _default_output_path(self) -> Path:
        folder = self.settings.get("paths", {}).get("output_folder") or str(get_default_music_folder())
        suffix = str(self.settings.get("audio", {}).get("default_format", "MP3")).lower()
        return (Path(folder) / f"speech.{suffix}").resolve()

    def show_about(self) -> None:
        """Show the about dialog."""
        show_info(
            self.root,
            "About Local TTS Audio Generator",
            "Local TTS Audio Generator\n\n"
            "A desktop text-to-speech application supporting:\n"
            "• Piper TTS (fast, offline)\n"
            "• XTTS v2 (high quality, voice cloning)\n"
            "• Pocket TTS (lightweight neural voices)\n\n"
            "Built with Python, tkinter, and Coqui TTS.\n\n"
            f"GitHub: {REPOSITORY_URL}",
        )

    def open_repository(self) -> None:
        """Open the project's GitHub repository in the default browser."""
        try:
            webbrowser.open_new_tab(REPOSITORY_URL)
        except Exception as exc:
            show_error(self.root, "Unable to Open GitHub", str(exc))

    def show_engine_performance_reference(self) -> None:
        """Show rough CPU-only speed/memory figures per engine."""
        body = "\n\n".join(
            f"{label}\n{ENGINE_PERF_REFERENCE[engine]}"
            for engine, label in (
                (ENGINE_PIPER, "Piper"),
                (ENGINE_POCKET, "Pocket TTS"),
                (ENGINE_XTTS, "XTTS v2"),
            )
        )
        body += (
            "\n\nRough reference only — measured on a CPU-only desktop for a "
            "~3 min page. Your results vary; on a GPU XTTS and Pocket are far faster."
        )
        show_info(self.root, "Engine Speed Reference", body)

    def resolved_engine(self) -> str:
        return select_engine(
            self.engine.get(),
            self.language.get(),
            bool(self.speaker_wav.get().strip()),
            self.piper_voice_options,
        )

    def reload_piper_voices(self, preferred_code: str | None = None) -> None:
        self.piper_voice_options = discover_local_piper_voices()
        labels = list(self.piper_voice_options.keys())
        self.piper_voice_box.configure(values=labels)
        if hasattr(self, "lang_box"):
            self.lang_box.configure(
                values=[language_display_name(c) for c in available_languages(self.piper_voice_options)]
            )

        preferred_label = self.piper_voice_label.get()
        if preferred_code is not None:
            preferred_label = self.find_piper_label_by_code(preferred_code) or preferred_label
        if preferred_label not in self.piper_voice_options:
            preferred_label = DEFAULT_PIPER_VOICE_LABEL
        # A freshly downloaded voice may be in a new language — follow it so the
        # language-first UI stays coherent.
        if (
            preferred_code is not None
            and preferred_label in self.piper_voice_options
            and hasattr(self, "language_display")
        ):
            code = self.piper_voice_options[preferred_label]["code"]
            self.language_display.set(language_display_name(piper_language_of_code(code)))
        self.piper_voice_label.set(preferred_label)

    def find_piper_label_by_code(self, voice_code: str) -> str | None:
        for label, metadata in self.piper_voice_options.items():
            if metadata["code"] == voice_code:
                return label
        return None

    def set_default_piper_voice(self, label: str) -> None:
        metadata = self.piper_voice_options.get(label)
        if metadata is None:
            return
        language = piper_language_of_code(metadata["code"])
        preferences = normalize_piper_voice_defaults(
            self.settings.get("default_piper_voice_by_language", {})
        )
        preferences[language] = label
        self.settings["default_piper_voice_by_language"] = preferences
        self.settings["default_piper_voice_label"] = label
        save_app_settings(self.settings)
        if self.language.get() == language:
            self._syncing_voice_settings = True
            try:
                self.piper_voice_label.set(label)
            finally:
                self._syncing_voice_settings = False

    def on_voice_settings_changed(self, *_args) -> None:
        if getattr(self, "_syncing_voice_settings", False):
            return
        self._syncing_voice_settings = True
        try:
            self._sync_voice_settings()
        finally:
            self._syncing_voice_settings = False

    def _sync_voice_settings(self) -> None:
        language = self.language.get()

        # 1. Offer only engines that can actually speak the chosen language.
        supported = engines_supporting_language(language, self.piper_voice_options)
        engine_values = [ENGINE_AUTO] + supported
        if hasattr(self, "engine_box"):
            self.engine_box.configure(values=engine_values)
        if self.engine.get() not in engine_values:
            self.enqueue_log(
                f"{self.engine.get()} can't speak {language_display_name(language)} "
                "— switched to Auto."
            )
            self.engine.set(ENGINE_AUTO)

        resolved = self.resolved_engine()

        # 2. Piper voice list is scoped to the language; keep a valid selection.
        if resolved == ENGINE_PIPER:
            labels = piper_voices_for_language(self.piper_voice_options, language) or list(
                self.piper_voice_options.keys()
            )
            self.piper_voice_box.configure(values=labels)
            preferred_label = default_piper_voice_for_language(
                self.settings, language, self.piper_voice_options
            )
            if preferred_label in labels and self.piper_voice_label.get() != preferred_label:
                self.piper_voice_label.set(preferred_label)
            elif self.piper_voice_label.get() not in labels and labels:
                self.piper_voice_label.set(labels[0])

        # 3. Point Pocket at the language's default voice, unless the user has
        #    deliberately chosen a non-default one.
        if resolved == ENGINE_POCKET and is_pocket_default_voice(self.pocket_voice.get().strip()):
            self.pocket_voice.set(pocket_default_voice(language))

        # 4. Reveal the one voice control the engine uses; relabel and toggle it.
        self._show_voice_widget(resolved)

        # 5. A reference clip clones a voice (XTTS/Pocket). Keep it enabled in
        #    Auto too, since dropping in a clip is how Auto switches to XTTS.
        clone_applicable = self.engine.get() == ENGINE_AUTO or resolved in (ENGINE_XTTS, ENGINE_POCKET)
        clone_state = "normal" if clone_applicable else "disabled"
        self.speaker_wav_entry.configure(state=clone_state)
        self.speaker_wav_button.configure(state=clone_state)

        # 6. Tell the user what the resolved engine can do.
        summary = ENGINE_SUMMARIES.get(resolved, "")
        if self.engine.get() == ENGINE_AUTO and resolved in ENGINE_SUMMARIES:
            summary = f"Using {resolved}. {summary}"
        self.engine_hint.set(summary)

    def preview_selected_voice(self) -> None:
        language = self.language.get().strip() or "en"
        engine = self.engine.get().strip() or ENGINE_AUTO
        speaker_wav = self.speaker_wav.get().strip()
        label = self.piper_voice_label.get().strip() or DEFAULT_PIPER_VOICE_LABEL
        metadata = self.piper_voice_options.get(label, get_piper_voice_metadata(label))
        resolved = select_engine(engine, language, bool(speaker_wav), self.piper_voice_options)
        speaker_name = (
            self.pocket_voice.get().strip() or pocket_default_voice(language)
            if resolved == ENGINE_POCKET
            else self.speaker_name.get().strip() or DEFAULT_SPEAKER
        )
        request = SynthesisRequest(
            text=piper_preview_text(language),
            language=language,
            output_file=PREVIEW_OUTPUT_PATH,
            engine=engine,
            piper_voice_label=label,
            piper_voice_code=metadata["code"],
            speaker_name=speaker_name,
            speaker_wav=speaker_wav,
            speed=round(self.speed.get(), 1),
        )
        self.toggle_voice_preview(request, self.voice_preview_button)

    def toggle_voice_preview(self, request: SynthesisRequest, button: ttk.Button) -> None:
        worker = getattr(self, "voice_preview_worker", None)
        if worker is not None and worker.is_alive():
            self.voice_preview_stop_event.set()
            self.player.stop(quiet=True)
            self.enqueue_log("Stopping voice preview...")
            return
        if self.service.resolve_engine(request) == ENGINE_XTTS and not self.ensure_xtts_license_acceptance():
            return
        self.voice_preview_stop_event = threading.Event()
        self.voice_preview_buttons = [
            candidate for candidate in getattr(self, "voice_preview_buttons", [])
            if candidate.winfo_exists()
        ]
        if button not in self.voice_preview_buttons:
            self.voice_preview_buttons.append(button)
        for candidate in self.voice_preview_buttons:
            set_button_icon(candidate, "stop")
        stop_event = self.voice_preview_stop_event
        self.voice_preview_worker = threading.Thread(
            target=self._run_voice_preview,
            args=(request, stop_event),
            daemon=True,
        )
        self.voice_preview_worker.start()

    def _run_voice_preview(self, request: SynthesisRequest, stop_event: threading.Event) -> None:
        preview_path: Path | None = None
        try:
            preview_dir = PREVIEW_OUTPUT_PATH.resolve().parent
            preview_dir.mkdir(parents=True, exist_ok=True)
            preview_path = preview_dir / f"voice-preview-{time.time_ns()}.wav"
            segments = []
            for _chunk, segment in self.service.iter_segments(request):
                if stop_event.is_set():
                    return
                segments.append(segment)
            if not segments or stop_event.is_set():
                return
            combined = AudioSegment.silent(duration=0)
            for index, segment in enumerate(segments):
                combined += segment
                if index < len(segments) - 1:
                    combined += AudioSegment.silent(duration=PAUSE_MS)
            export_audio_segment(combined, preview_path)
            if not stop_event.is_set():
                self.player.play_blocking(preview_path, stop_event)
        except MissingDependencyError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_dependency(e.package, e.install_cmd, e.extra))
        except MissingPiperVoiceError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_piper_voice(e.voice_code))
        except Exception as exc:
            self.enqueue_log(f"Voice preview failed: {exc}")
            self.root.after(0, lambda message=str(exc): show_error(self.root, "Voice preview failed", message))
        finally:
            if preview_path is not None:
                try:
                    preview_path.unlink(missing_ok=True)
                except OSError:
                    pass
            self.root.after(0, self._finish_voice_preview)

    def _finish_voice_preview(self) -> None:
        for button in getattr(self, "voice_preview_buttons", []):
            if button.winfo_exists():
                set_button_icon(button, "preview")

    def _generate_or_cancel(self) -> None:
        if self.worker and self.worker.is_alive():
            self.cancel_generation()
            return
        self.start_generation()

    def _set_generation_active(self, active: bool) -> None:
        if not hasattr(self, "generate_button"):
            return
        self._label_toolbar_button(
            self.generate_button,
            "stop" if active else "generate",
            "Stop generation" if active else "Generate audio",
            on_accent=True,
        )

    def cancel_generation(self) -> None:
        if self.worker is None or not self.worker.is_alive():
            return
        self.generation_cancel_event.set()
        self.generation_status.set("Cancelling after the current synthesis chunk...")
        if getattr(self, "generation_cancel_button", None) is not None:
            self.generation_cancel_button.configure(state="disabled", text="Cancelling…")

    def _show_voice_widget(self, resolved: str) -> None:
        # (widget, label, active-state) per engine. The active control is shown
        # and enabled; the others are hidden and disabled.
        specs = {
            ENGINE_PIPER: (getattr(self, "piper_voice_box", None), "Piper voice", "readonly"),
            ENGINE_POCKET: (getattr(self, "pocket_voice_box", None), "Pocket voice", "readonly"),
            ENGINE_XTTS: (getattr(self, "speaker_name_entry", None), "Built-in speaker", "normal"),
        }
        active = specs.get(resolved, specs[ENGINE_PIPER])
        if hasattr(self, "voice_label_var"):
            self.voice_label_var.set(active[1])
        for engine_key, (widget, _label, active_state) in specs.items():
            if widget is None:
                continue
            if engine_key == resolved:
                widget.configure(state=active_state)
                widget.grid()
            else:
                widget.configure(state="disabled")
                widget.grid_remove()

    def _on_speed_changed(self, *args) -> None:
        speed_val = round(self.speed.get(), 1)
        self.speed_label.configure(text=f"Speed: {speed_val:.1f}x")

    def enqueue_log(self, message: str) -> None:
        self.log_queue.put(message)

    def flush_logs(self) -> None:
        while not self.log_queue.empty():
            line = self.log_queue.get_nowait()
            self.status.set(line)
            self.log.configure(state="normal")
            self.log.insert(END, f"{line}\n")
            self.log.see(END)
            self.log.configure(state="disabled")
        self.root.after(150, self.flush_logs)

    def pick_reference_wav(self) -> None:
        path = ask_open_file_top(
            self.root,
            title="Choose reference voice WAV",
            filetypes=[("Audio files", "*.wav *.mp3 *.m4a *.flac"), ("All files", "*.*")],
        )
        if path:
            self.speaker_wav.set(path)

    # The exact path the person agreed to in the save dialog, good for one run.
    _replaceable_output: Path | None = None

    def pick_output_file(self) -> bool:
        """Ask where to save the audio; returns False when the dialog is cancelled."""
        # Use saved default format to determine initial extension
        default_format = self.settings.get("audio", {}).get("default_format", "MP3")
        ext_map = {"MP3": ".mp3", "OGG": ".ogg", "WAV": ".wav"}
        defaultext = ext_map.get(default_format, ".mp3")
        initial_file = f"speech{defaultext}"

        # Separate filters per format so selected filter determines extension
        path = ask_save_file_top(
            self.root,
            title="Save output audio",
            defaultextension=defaultext,
            filetypes=[
                ("MP3 files", "*.mp3"),
                ("OGG files", "*.ogg"),
                ("WAV files", "*.wav"),
                ("Audio files", "*.mp3 *.ogg *.wav"),
            ],
            initialfile=initial_file,
        )
        if not path:
            return False
        self.output_file.set(path)
        self._replaceable_output = Path(path)
        self._remember_output_folder(Path(path).parent)
        return True

    def _remember_output_folder(self, folder: Path) -> None:
        if not self.settings.get("general", {}).get("auto_save_output_folder", True):
            return
        paths = self.settings.setdefault("paths", {})
        if paths.get("output_folder") == str(folder):
            return
        paths["output_folder"] = str(folder)
        try:
            save_app_settings(self.settings)
        except OSError as exc:
            self.enqueue_log(f"The output folder could not be remembered for next time: {exc}")

    def _claim_output_path(self, requested: Path) -> Path:
        """Replace a file only if it was just chosen in the save dialog; otherwise pick a free name."""
        replaceable, self._replaceable_output = self._replaceable_output, None
        if requested == replaceable:
            return requested
        output = unique_output_path(requested)
        if output != requested:
            self.enqueue_log(
                f"{requested.name} already exists and stays as it is. This audio will be saved as {output.name}."
            )
        return output

    def open_voice_wizard(self) -> None:
        if self.voice_wizard is not None and self.voice_wizard.window.winfo_exists():
            self.voice_wizard.window.lift()
            self.voice_wizard.window.focus_force()
            return
        self.voice_wizard = PiperVoiceWizard(self)

    def open_document_wizard(self) -> None:
        if self.doc_wizard is not None and self.doc_wizard.window.winfo_exists():
            self.doc_wizard.window.lift()
            self.doc_wizard.window.focus_force()
            return
        self.doc_wizard = DocumentToAudioWizard(self)

    def open_dubbing_wizard(self) -> None:
        if self.dub_wizard is not None:
            try:
                if self.dub_wizard.window.winfo_exists():
                    self.dub_wizard.window.deiconify()
                    self.dub_wizard.window.lift()
                    self.dub_wizard.window.focus_force()
                    return
            except TclError:
                self.dub_wizard = None  # the earlier window is gone; open a new one
        try:
            from dubbing.ui_wizard import DubbingWizard
        except Exception as exc:
            show_error(
                self.root, "Dubbing Studio unavailable",
                f"Could not load the Dubbing Studio module: {exc}\n\n"
                "For full dubbing install: ./setup.sh --with-dubbing (Windows: .\\setup.ps1 -WithDubbing)",
            )
            return
        from dubbing import dub_language_code

        self.dub_wizard = DubbingWizard(self)
        self.settings.setdefault("dubbing", {}).update({
            "source_lang": dub_language_code(self.dub_wizard.source_lang.get()),
            "target_lang": dub_language_code(self.dub_wizard.target_lang.get()),
        })

    def show_dubbing_guide(self) -> None:
        show_info(
            self.root, "Dubbing Guide",
            "Dubbing Studio — dub local audio or video into another language.\n\n"
            "How it works: pick a media file, the original language, the target "
            "language, and a TTS engine, then start dubbing. The app transcribes "
            "the original (faster-whisper), translates the transcript "
            "(NLLB-200-1.3B, ~2.5GB download on first use), then re-voices each "
            "segment with the engine you chose and mixes it over the original "
            "music. You always get a translated .srt subtitle file next to the output.\n\n"
            "Video: MP4/MKV output with soft subtitles; burned-in subtitles need "
            "an ffmpeg with libass (the bundled ffmpeg includes it). Timing is "
            "preserved per segment — overlong lines are gently squeezed, never cut.\n\n"
            "Voices: XTTS v2 clones the original voice from the input; Piper uses "
            "an installed voice for the target language; Pocket TTS only covers "
            "English, French, German, Portuguese, Italian, and Spanish. "
            "Full deps: pip install -r requirements-dubbing.txt or ./setup.sh --with-dubbing\n(Windows: .\\setup.ps1 -WithDubbing).\n"
            "Model caches: ~/.cache/huggingface, ~/.cache/audio-separator.",
        )

    def open_language_learning(self) -> None:
        if self.lang_learning_wizard is not None and self.lang_learning_wizard.window.winfo_exists():
            self.lang_learning_wizard.window.lift()
            return
        self.lang_learning_wizard = LanguageLearningWizard(self)

    def open_path_in_system(self, path: Path) -> None:
        if sys.platform.startswith("win"):
            os.startfile(str(path))
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            return
        subprocess.Popen(["xdg-open", str(path)])

    def show_generation_modal(self, output_path: Path) -> None:
        if self.generation_modal is not None and self.generation_modal.winfo_exists():
            self.generation_modal.destroy()

        self.generation_result_path = output_path
        self.generation_modal = Toplevel(self.root)
        self.generation_modal.title("Generating Audio")
        self.generation_modal.transient(self.root)
        self.generation_modal.geometry("520x220")
        self.generation_modal.resizable(False, False)
        self.generation_modal.grab_set()
        self.generation_modal.protocol("WM_DELETE_WINDOW", lambda: None)

        frame = ttk.Frame(self.generation_modal, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Creating audio file", style="Header.TLabel").pack(anchor="w")
        # Show output path with format/quality info
        ext = output_path.suffix.lower()
        fmt = ext[1:].upper() if ext else "MP3"
        quality = ""
        if fmt in {"MP3", "OGG"}:
            quality_key = self.settings.get("audio", {}).get(f"{fmt.lower()}_quality", "")
            if quality_key:
                quality = f" ({quality_key}, {fmt})"
            else:
                quality = f" ({fmt})"
        else:
            quality = " (Lossless, WAV)"
        ttk.Label(
            frame,
            text=f"Output: {output_path}{quality}",
            style="Hint.TLabel",
            wraplength=480,
        ).pack(anchor="w", pady=(6, 10))

        self.generation_status.set("Preparing synthesis...")
        ttk.Label(frame, textvariable=self.generation_status).pack(anchor="w")

        self.generation_progress = ttk.Progressbar(frame, orient="horizontal", mode="determinate", maximum=100)
        self.generation_progress.pack(fill="x", pady=(10, 12))
        self.generation_progress["value"] = 0

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", side="bottom", pady=(8, 0))
        self.generation_close_button = ttk.Button(buttons, text="Close", command=self.close_generation_modal, state="disabled")
        self.generation_close_button.pack(side="right")
        self.generation_cancel_button = ttk.Button(
            buttons,
            text="Cancel",
            command=self.cancel_generation,
        )
        self.generation_cancel_button.pack(side="right", padx=(0, 8))
        self.generation_open_folder_button = ttk.Button(
            buttons,
            text="Open Folder",
            command=self.open_generated_folder,
            state="disabled",
        )
        self.generation_open_folder_button.pack(side="right", padx=(0, 8))
        self.generation_open_file_button = ttk.Button(
            buttons,
            text="Open File",
            command=self.open_generated_file,
            state="disabled",
        )
        self.generation_open_file_button.pack(side="right", padx=(0, 8))

        self.generation_modal.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - self.generation_modal.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - self.generation_modal.winfo_height()) // 2)
        self.generation_modal.geometry(f"+{x}+{y}")

    def close_generation_modal(self) -> None:
        if self.generation_modal is not None and self.generation_modal.winfo_exists():
            self.generation_modal.grab_release()
            self.generation_modal.destroy()
        self.generation_modal = None

    def update_generation_progress(self, current: int, total: int, message: str) -> None:
        if self.generation_modal is None or not self.generation_modal.winfo_exists() or self.generation_progress is None:
            return

        progress = 10 if total <= 0 else min(95, max(10, round((current / total) * 90)))
        self.generation_progress["value"] = progress
        self.generation_status.set(message)

    def finish_generation_modal(
        self, result: Path | None, error: str | None = None, *, cancelled: bool = False
    ) -> None:
        self._set_generation_active(False)
        if self.generation_modal is None or not self.generation_modal.winfo_exists() or self.generation_progress is None:
            return
        if hasattr(self, "generation_cancel_button"):
            self.generation_cancel_button.configure(state="disabled")

        if cancelled:
            self.generation_progress["value"] = 0
            self.generation_status.set("Generation cancelled. No audio file was exported.")
            self.generation_result_path = None
            self.generation_modal.protocol("WM_DELETE_WINDOW", self.close_generation_modal)
            self.generation_close_button.configure(state="normal")
            self.generation_open_file_button.configure(state="disabled")
            self.generation_open_folder_button.configure(state="disabled")
        elif error is None and result is not None:
            self.generation_progress["value"] = 100
            self.generation_status.set(f"Audio created: {result}")
            self.generation_result_path = result
            self.generation_modal.protocol("WM_DELETE_WINDOW", self.close_generation_modal)
            self.generation_close_button.configure(state="normal")
            self.generation_open_file_button.configure(state="normal")
            self.generation_open_folder_button.configure(state="normal")
        else:
            self.generation_progress["value"] = 0
            self.generation_status.set(f"Generation failed: {error}")
            self.generation_result_path = None
            self.generation_modal.protocol("WM_DELETE_WINDOW", self.close_generation_modal)
            self.generation_close_button.configure(state="normal")
            self.generation_open_file_button.configure(state="disabled")
            self.generation_open_folder_button.configure(state="disabled")

    def open_generated_file(self) -> None:
        if self.generation_result_path is None:
            return
        self.open_path_in_system(self.generation_result_path)

    def open_generated_folder(self) -> None:
        target = self.generation_result_path.parent if self.generation_result_path is not None else Path.cwd()
        self.open_path_in_system(target)

    def load_text_file(self) -> None:
        if getattr(self, "document_import_worker", None) is not None:
            self.enqueue_log("A document is still being read. You can open another one when it is done.")
            return
        was_dirty = self._text_dirty
        if not self._check_dirty_and_confirm():
            return
        self._text_dirty = was_dirty  # still unsaved until a file really replaces it
        path = ask_open_file_top(
            self.root,
            title="Open text or document",
            filetypes=DocumentExtractor.file_types(),
        )
        if not path:
            return
        source = Path(path)
        suffix = source.suffix.lower()
        if suffix in DocumentExtractor.SUPPORTED and suffix not in {".txt", ".md"}:
            self._import_document(source)
            return
        try:
            content, encoding = decode_text(source.read_bytes())
        except (OSError, ValueError) as exc:
            show_error(self.root, "File not opened", f"This file could not be read: {exc}")
            return
        note = "" if encoding == "utf-8" else f" (decoded as {encoding.upper()})"
        self._show_loaded_text(content, f"{source}{note}")

    def _show_loaded_text(self, content: str, source: str) -> None:
        self.text.delete("1.0", END)
        self.text.insert("1.0", content)
        self.clear_language_practice()
        self.last_selection_start_offset = None
        self.clear_read_aloud_highlight()
        self._mark_text_clean()
        if content:
            self.enqueue_log(f"Loaded text from {source}")

    def _import_document(self, source: Path) -> None:
        """Read a document in the background; the current text stays until that succeeds."""
        self.load_button.configure(state="disabled")
        self.enqueue_log(f"Reading {source.name}…")
        text_before = self.get_text_content()

        def finish(content: str, error: str) -> None:
            self.document_import_worker = None
            self.load_button.configure(state="normal")
            if error:
                self.enqueue_log(f"{source.name} was not opened.")
                show_error(self.root, "File not opened", f"{source.name} could not be read: {error}")
            elif self.get_text_content() != text_before and not self._check_dirty_and_confirm():
                self.enqueue_log(f"{source.name} was not opened; your text was kept.")
            else:
                self._show_loaded_text(content, str(source))

        def work() -> None:
            content = error = ""
            try:
                content = DocumentExtractor.extract_text(source).strip()
                if not content:
                    error = "No readable text was found. Scanned pages need text recognition (OCR) first."
            except Exception as exc:  # parsers raise their own types; report, never hang
                error = str(exc) or type(exc).__name__
            self.root.after(0, lambda: finish(content, error))

        self.document_import_worker = threading.Thread(target=work, daemon=True)
        self.document_import_worker.start()

    def collect_request(self, require_output: bool = True) -> SynthesisRequest | None:
        text = self.get_text_content()
        if not text.strip():
            show_error(self.root, "Missing text", "Paste or load some text first.")
            return None

        output = self.output_file.get().strip()
        if require_output:
            if not output:
                show_error(self.root, "Missing output", "Choose an output audio file.")
                return None
            try:
                output_format_for_path(Path(output))
            except ValueError as exc:
                show_error(self.root, "Invalid output format", str(exc))
                return None

        speaker_wav = self.speaker_wav.get().strip()
        if speaker_wav and not Path(speaker_wav).exists():
            show_error(self.root, "Missing file", "The selected reference voice file does not exist.")
            return None

        # Pocket draws its built-in voice from its own dropdown; XTTS uses the
        # speaker-name entry. Feed whichever fits the resolved engine.
        if self.resolved_engine() == ENGINE_POCKET:
            speaker_name = getattr(self, "pocket_voice", self.speaker_name).get().strip() or pocket_default_voice(
                self.language.get()
            )
        else:
            speaker_name = self.speaker_name.get().strip() or DEFAULT_SPEAKER

        return SynthesisRequest(
            text=text,
            language=self.language.get().strip() or "hu",
            output_file=Path(output or PREVIEW_OUTPUT_PATH),
            engine=self.engine.get().strip() or ENGINE_AUTO,
            piper_voice_label=self.piper_voice_label.get().strip() or DEFAULT_PIPER_VOICE_LABEL,
            piper_voice_code=(self.piper_voice_options.get(
                self.piper_voice_label.get().strip() or DEFAULT_PIPER_VOICE_LABEL,
                get_piper_voice_metadata(DEFAULT_PIPER_VOICE_LABEL),
            )["code"]),
            speaker_name=speaker_name,
            speaker_wav=speaker_wav,
            speed=round(self.speed.get(), 1),
        )

    def request_for_language(
        self,
        base_request: SynthesisRequest,
        text: str,
        language: str,
    ) -> tuple[SynthesisRequest, bool]:
        """Reuse main settings for another language without reusing a wrong voice."""
        language = language_code_from_display(language)
        requested_engine = base_request.engine
        supported = engines_supporting_language(language, self.piper_voice_options)
        fallback = requested_engine != ENGINE_AUTO and requested_engine not in supported
        engine = ENGINE_AUTO if fallback else requested_engine
        labels = piper_voices_for_language(self.piper_voice_options, language)
        piper_label = base_request.piper_voice_label if base_request.piper_voice_label in labels else (labels[0] if labels else DEFAULT_PIPER_VOICE_LABEL)
        piper_code = self.piper_voice_options.get(piper_label, get_piper_voice_metadata(DEFAULT_PIPER_VOICE_LABEL))["code"]
        resolved = select_engine(engine, language, bool(base_request.speaker_wav), self.piper_voice_options)
        speaker_name = base_request.speaker_name
        if resolved == ENGINE_POCKET and language != base_request.language:
            speaker_name = pocket_default_voice(language)
        return (
            replace(
                base_request,
                text=text,
                language=language,
                engine=engine,
                piper_voice_label=piper_label,
                piper_voice_code=piper_code,
                speaker_name=speaker_name,
            ),
            fallback,
        )

    def practice_speech_items(self, base_request: SynthesisRequest, start_offset: int = 0) -> list[SpeechItem]:
        """Turn editable target/English blocks into requests made at playback time."""
        session = getattr(self, "practice_session", None)
        if session is None:
            return [SpeechItem(base_request.text, base_request.language, start_offset, 0)]

        text = self.get_text_content()
        include_english = self.read_translations.get()
        items: list[SpeechItem] = []
        def starts_at_or_after_selected_line(line_start: int, line_text: str) -> bool:
            return line_start >= start_offset or line_start + len(line_text) > start_offset

        for block in re.finditer(r"(?ms)\S.*?(?=\n\s*\n|\Z)", text):
            lines = list(re.finditer(r"(?m)^.*\S.*$", block.group()))
            if not lines:
                continue
            target_match = re.search(r"\S.*", lines[0].group())
            if target_match is None:
                continue
            target = target_match.group().strip()
            target_start = block.start() + lines[0].start() + target_match.start()
            pair_items: list[SpeechItem] = []
            if starts_at_or_after_selected_line(target_start, target):
                pair_items.append(SpeechItem(target, session.target_language, target_start))
                if session.repeat_target_sentence:
                    pair_items.append(SpeechItem(target, session.target_language, target_start))
            if include_english and len(lines) > 1:
                translation_match = re.search(r"\S.*", lines[1].group())
                if translation_match is None:
                    continue
                translation = translation_match.group().strip()
                translation_start = block.start() + lines[1].start() + translation_match.start()
                if starts_at_or_after_selected_line(translation_start, translation):
                    pair_items.append(SpeechItem(translation, "en", translation_start))

            for index, item in enumerate(pair_items):
                pause = PAUSE_MS if index < len(pair_items) - 1 else session.pair_pause_ms
                items.append(replace(item, pause_after_ms=pause))

        if not items:
            return []
        return [
            replace(item, pause_after_ms=0) if index == len(items) - 1 else item
            for index, item in enumerate(items)
        ]

    def practice_requests(
        self,
        base_request: SynthesisRequest,
        start_offset: int = 0,
    ) -> list[tuple[SpeechItem, SynthesisRequest]]:
        requests: list[tuple[SpeechItem, SynthesisRequest]] = []
        used_fallback = False
        for item in self.practice_speech_items(base_request, start_offset):
            request, fallback = self.request_for_language(base_request, item.text, item.language)
            requests.append((item, request))
            used_fallback = used_fallback or fallback
        if used_fallback:
            self.enqueue_log("Using an available English voice because the selected target-language engine cannot speak English.")
        return requests

    def start_generation(self) -> None:
        if self.worker and self.worker.is_alive():
            show_info(self.root, "Busy", "Generation is already running.")
            return

        request = self.collect_request(require_output=True)
        if request is None:
            return

        if getattr(self, "practice_session", None) is not None:
            requests = self.practice_requests(request)
            if not requests:
                show_info(self.root, "No speech content", "The language-learning pairs are empty.")
                return
            if any(self.service.resolve_engine(item_request) == ENGINE_XTTS for _item, item_request in requests):
                if not self.ensure_xtts_license_acceptance():
                    return
            request = replace(request, output_file=self._claim_output_path(request.output_file))
            self.enqueue_log("Starting bilingual synthesis job.")
            self.generation_cancel_event = threading.Event()
            self.show_generation_modal(request.output_file)
            self._set_generation_active(True)
            self.worker = threading.Thread(
                target=self.run_practice_generation,
                args=(requests, request.output_file),
                daemon=True,
            )
            self.worker.start()
            return

        if self.service.resolve_engine(request) == ENGINE_XTTS and not self.ensure_xtts_license_acceptance():
            return

        request = replace(request, output_file=self._claim_output_path(request.output_file))
        self.enqueue_log("Starting synthesis job.")
        self.generation_cancel_event = threading.Event()
        self.show_generation_modal(request.output_file)
        self._set_generation_active(True)
        self.worker = threading.Thread(target=self.run_generation, args=(request,), daemon=True)
        self.worker.start()

    def start_read_aloud(self) -> None:
        self.start_read_aloud_from(None, reason="button")

    def start_read_aloud_from(self, start_offset: int | None, reason: str = "button") -> None:
        if self.worker and self.worker.is_alive():
            show_info(self.root, "Busy", "Audio generation is already running.")
            return

        request = self.collect_request(require_output=False)
        if request is None:
            return

        resolved_start_offset = start_offset
        if resolved_start_offset is None:
            resolved_start_offset = self.get_read_aloud_start_offset()
        if resolved_start_offset is None:
            show_info(self.root, "No speech content", "Enter some text first.")
            return

        if getattr(self, "practice_session", None) is not None:
            requests = self.practice_requests(request, resolved_start_offset)
            if not requests:
                show_info(self.root, "No speech content", "There are no practice lines after this position.")
                return
            if any(self.service.resolve_engine(item_request) == ENGINE_XTTS for _item, item_request in requests):
                if not self.ensure_xtts_license_acceptance():
                    return
            self.preview_job_id += 1
            self.preview_stop_event.set()
            self.player.stop(quiet=True)
            self.cleanup_preview_files()
            self.preview_stop_event = threading.Event()
            self.player.begin_session(self.preview_stop_event)
            job_id = self.preview_job_id
            self.enqueue_log("Preparing bilingual read-aloud preview.")
            self.preview_worker = threading.Thread(
                target=self.run_practice_read_aloud,
                args=(requests, job_id, self.preview_stop_event),
                daemon=True,
            )
            self.preview_worker.start()
            self.update_playback_toggle_label()
            return

        if self.service.resolve_engine(request) == ENGINE_XTTS and not self.ensure_xtts_license_acceptance():
            return

        self.preview_job_id += 1
        self.preview_stop_event.set()
        self.player.stop(quiet=True)
        self.cleanup_preview_files()
        self.preview_stop_event = threading.Event()
        self.player.begin_session(self.preview_stop_event)
        job_id = self.preview_job_id
        if reason == "click_jump":
            self.enqueue_log("Jumping read aloud to clicked word.")
        elif self.text.tag_ranges("sel") or self.last_selection_start_offset is not None:
            self.enqueue_log("Preparing read aloud preview from selection.")
        else:
            self.enqueue_log("Preparing read aloud preview from the beginning.")
        self.preview_worker = threading.Thread(
            target=self.run_read_aloud,
            args=(request, resolved_start_offset, job_id, self.preview_stop_event),
            daemon=True,
        )
        self.preview_worker.start()
        self.update_playback_toggle_label()

    def _play_preview(
        self,
        segment: AudioSegment,
        preview_path: Path,
        preview_paths: list[Path],
        stop_event: threading.Event,
    ) -> None:
        if segment.duration_seconds == 0:
            return  # text such as "..." has nothing to say
        preview_paths.append(preview_path)
        export_audio_segment(segment, preview_path)
        self.root.after(0, self.update_playback_toggle_label)
        self.player.play_blocking(preview_path, stop_event)

    def run_read_aloud(
        self,
        request: SynthesisRequest,
        start_offset: int,
        job_id: int,
        stop_event: threading.Event,
    ) -> None:
        preview_paths: list[Path] = []
        try:
            preview_dir = PREVIEW_OUTPUT_PATH.resolve().parent
            for index, (chunk, segment) in enumerate(self.service.iter_segments(request, start_offset=start_offset), start=1):
                if stop_event.is_set() or job_id != self.preview_job_id:
                    break

                self.root.after(0, lambda offset=chunk.start: self.highlight_read_aloud_line(offset))
                preview_path = preview_dir / f"read-aloud-preview-{job_id}-{index}.wav"
                self._play_preview(segment, preview_path, preview_paths, stop_event)
            if not preview_paths and not stop_event.is_set():
                self.enqueue_log("There was nothing to read aloud here. Words or numbers can be spoken.")
        except MissingDependencyError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_dependency(e.package, e.install_cmd, e.extra))
        except MissingPiperVoiceError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_piper_voice(e.voice_code))
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")
            error_message = str(exc)
            self.root.after(0, lambda message=error_message: show_error(self.root, "Read aloud failed", message))
        finally:
            self.player.end_session(stop_event)
            if preview_paths:
                self.root.after(750, lambda paths=tuple(preview_paths): self.cleanup_preview_files(paths))
            if job_id == self.preview_job_id:
                self.root.after(0, self.clear_read_aloud_highlight)
            self.root.after(0, self.update_playback_toggle_label)

    def run_practice_read_aloud(
        self,
        requests: list[tuple[SpeechItem, SynthesisRequest]],
        job_id: int,
        stop_event: threading.Event,
    ) -> None:
        preview_paths: list[Path] = []
        try:
            preview_dir = PREVIEW_OUTPUT_PATH.resolve().parent
            preview_index = 0
            for item, request in requests:
                if stop_event.is_set() or job_id != self.preview_job_id:
                    break
                self.root.after(0, lambda offset=item.start: self.highlight_read_aloud_line(offset))
                for _chunk, segment in self.service.iter_segments(request):
                    if stop_event.is_set() or job_id != self.preview_job_id:
                        break
                    preview_index += 1
                    preview_path = preview_dir / f"read-aloud-preview-{job_id}-{preview_index}.wav"
                    self._play_preview(segment, preview_path, preview_paths, stop_event)
                if stop_event.is_set() or job_id != self.preview_job_id:
                    break
                if item.pause_after_ms:
                    deadline = time.monotonic() + item.pause_after_ms / 1000
                    while time.monotonic() < deadline and not stop_event.is_set():
                        time.sleep(min(0.05, deadline - time.monotonic()))
        except MissingDependencyError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_dependency(e.package, e.install_cmd, e.extra))
        except MissingPiperVoiceError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_piper_voice(e.voice_code))
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda message=str(exc): show_error(self.root, "Read aloud failed", message))
        finally:
            self.player.end_session(stop_event)
            if preview_paths:
                self.root.after(750, lambda paths=tuple(preview_paths): self.cleanup_preview_files(paths))
            if job_id == self.preview_job_id:
                self.root.after(0, self.clear_read_aloud_highlight)
            self.root.after(0, self.update_playback_toggle_label)

    def pause_playback(self) -> None:
        try:
            self.player.pause()
            self.update_playback_toggle_label()
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")

    def resume_playback(self) -> None:
        try:
            self.player.resume()
            self.update_playback_toggle_label()
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")

    def stop_playback(self) -> None:
        try:
            self.preview_stop_event.set()
            self.player.stop()
            self.clear_read_aloud_highlight()
            self.set_playback_controls_active(False)
            self.update_playback_toggle_label()
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")

    def toggle_playback_pause(self) -> None:
        if self.player.is_paused():
            self.resume_playback()
            return
        self.pause_playback()

    def update_playback_toggle_label(self) -> None:
        if self.player.is_paused():
            self.playback_toggle_label.set("Resume")
        else:
            self.playback_toggle_label.set("Pause")
        if not hasattr(self, "pause_playback_button"):
            return
        active = bool(self.player.is_active())
        paused = bool(self.player.is_paused())
        self.pause_playback_button.configure(state="normal" if active and not paused else "disabled")
        self.resume_playback_button.configure(state="normal" if active and paused else "disabled")
        self.stop_playback_button.configure(state="normal" if active else "disabled")

    def set_playback_controls_active(self, active: bool) -> None:
        if not hasattr(self, "pause_playback_button"):
            return
        self.pause_playback_button.configure(state="normal" if active else "disabled")
        self.resume_playback_button.configure(state="disabled")
        self.stop_playback_button.configure(state="normal" if active else "disabled")

    def get_text_content(self) -> str:
        return self.text.get("1.0", "end-1c")

    def text_index_to_offset(self, index: str) -> int:
        # Text.count() returns None for an empty range and counts an emoji as two.
        return len(self.text.get("1.0", index))

    def offset_to_text_index(self, offset: int) -> str:
        return f"1.0 + {offset} chars"

    def get_read_aloud_start_offset(self, widget_index: str | None = None) -> int | None:
        content = self.get_text_content()
        if not content.strip():
            return None

        if widget_index is None:
            if self.text.tag_ranges("sel"):
                index = self.text.index("sel.first")
            elif self.last_selection_start_offset is not None:
                return find_word_start_offset(content, self.last_selection_start_offset)
            else:
                return find_word_start_offset(content, 0)
        else:
            index = widget_index
        offset = self.text_index_to_offset(index)
        return find_word_start_offset(content, offset)

    def update_selection_cache(self, _event=None) -> None:
        if self.preview_worker and self.preview_worker.is_alive():
            return
        if self.text.tag_ranges("sel"):
            self.last_selection_start_offset = self.text_index_to_offset("sel.first")
        else:
            self.last_selection_start_offset = None

    def cleanup_preview_files(self, paths: tuple[Path, ...] | list[Path] | None = None, retries: int = 5) -> None:
        candidates = list(paths) if paths is not None else list(PREVIEW_OUTPUT_PATH.resolve().parent.glob(PREVIEW_FILE_GLOB))
        if not candidates:
            return

        locked: list[Path] = []
        for path in candidates:
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                locked.append(path)

        if locked and retries > 0:
            self.root.after(400, lambda pending=tuple(locked), remaining=retries - 1: self.cleanup_preview_files(pending, remaining))

    def clear_read_aloud_highlight(self) -> None:
        self.text.tag_remove(READ_ALOUD_LINE_TAG, "1.0", END)

    def highlight_read_aloud_line(self, offset: int) -> None:
        target_index = self.offset_to_text_index(offset)
        line_start = self.text.index(f"{target_index} linestart")
        line_end = self.text.index(f"{target_index} lineend +1c")
        self.clear_read_aloud_highlight()
        self.text.tag_add(READ_ALOUD_LINE_TAG, line_start, line_end)
        self.text.mark_set("insert", target_index)
        self.text.see(target_index)

    def on_text_click(self, event) -> None:
        index = self.text.index(f"@{event.x},{event.y}")
        start_offset = self.get_read_aloud_start_offset(index)
        if start_offset is None:
            return

        if self.preview_worker and self.preview_worker.is_alive():
            self.highlight_read_aloud_line(start_offset)
            self.root.after(0, lambda offset=start_offset: self.start_read_aloud_from(offset, reason="click_jump"))

    def ensure_xtts_license_acceptance(self) -> bool:
        # Check setting first (persisted across sessions)
        if self.settings.get("general", {}).get("xtts_license_accepted"):
            os.environ["COQUI_TOS_AGREED"] = "1"
            return True
        if os.environ.get("COQUI_TOS_AGREED") == "1":
            return True

        accepted = ask_yes_no(
            self.root,
            "XTTS License Confirmation",
            (
                "XTTS v2 requires you to confirm Coqui's license terms on first download.\n\n"
                "Select Yes only if either:\n"
                "- you purchased a commercial license from Coqui, or\n"
                "- you agree to the non-commercial CPML terms at https://coqui.ai/cpml\n\n"
                "Continue?"
            ),
        )
        if accepted:
            os.environ["COQUI_TOS_AGREED"] = "1"
            self.settings.setdefault("general", {})["xtts_license_accepted"] = True
            save_app_settings(self.settings)
            return True
        self.enqueue_log("XTTS license confirmation was declined.")
        return False

    def run_generation(self, request: SynthesisRequest) -> None:
        try:
            chunks = chunk_text_with_offsets(request.text)
            total_chunks = len(chunks)
            if total_chunks == 0:
                raise ValueError("Text is empty after cleanup.")

            combined = AudioSegment.silent(duration=0)
            for index, (_chunk, segment) in enumerate(self.service.iter_segments(request), start=1):
                if self.generation_cancel_event.is_set():
                    self.root.after(0, lambda: self.finish_generation_modal(None, cancelled=True))
                    return
                combined += segment
                if index < total_chunks:
                    combined += AudioSegment.silent(duration=PAUSE_MS)
                self.root.after(
                    0,
                    lambda current=index, total=total_chunks: self.update_generation_progress(
                        current,
                        total,
                        f"Synthesizing chunk {current}/{total}...",
                    ),
                )

            if self.generation_cancel_event.is_set():
                self.root.after(0, lambda: self.finish_generation_modal(None, cancelled=True))
                return
            self.root.after(0, lambda: self.generation_status.set("Saving audio file..."))
            self.enqueue_log(f"Exporting audio to {request.output_file}")
            export_audio_with_fallback(
                combined,
                request.output_file,
                **audio_export_options(self.settings, request.output_file),
            )
            self.enqueue_log("Finished.")
            result = request.output_file
        except MissingDependencyError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_dependency(e.package, e.install_cmd, e.extra))
            self.root.after(0, lambda message=str(exc): self.finish_generation_modal(None, error=message))
            return
        except MissingPiperVoiceError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_piper_voice(e.voice_code))
            self.root.after(0, lambda message=str(exc): self.finish_generation_modal(None, error=message))
            return
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")
            error_message = str(exc)
            self.root.after(0, lambda message=error_message: self.finish_generation_modal(None, error=message))
            return

        # A cancel that arrives while saving comes too late: the file is complete, so say so.
        self.enqueue_log(f"Saved audio: {result}")
        self.root.after(0, lambda path=result: self.finish_generation_modal(path))

    def run_practice_generation(
        self,
        requests: list[tuple[SpeechItem, SynthesisRequest]],
        output_file: Path,
    ) -> None:
        """Export the same per-language sequence used by bilingual read aloud."""
        try:
            combined = AudioSegment.silent(duration=0)
            total = len(requests)
            for index, (item, request) in enumerate(requests, start=1):
                chunk_count = 0
                for _chunk, segment in self.service.iter_segments(request):
                    if self.generation_cancel_event.is_set():
                        self.root.after(0, lambda: self.finish_generation_modal(None, cancelled=True))
                        return
                    combined += segment
                    chunk_count += 1
                    if chunk_count < max(1, len(chunk_text_with_offsets(request.text))):
                        combined += AudioSegment.silent(duration=PAUSE_MS)
                if item.pause_after_ms:
                    combined += AudioSegment.silent(duration=item.pause_after_ms)
                self.root.after(
                    0,
                    lambda current=index, count=total, language=item.language: self.update_generation_progress(
                        current,
                        count,
                        f"Synthesizing {language_display_name(language)} line {current}/{count}...",
                    ),
                )
            if self.generation_cancel_event.is_set():
                self.root.after(0, lambda: self.finish_generation_modal(None, cancelled=True))
                return
            self.root.after(0, lambda: self.generation_status.set("Saving audio file..."))
            export_audio_with_fallback(
                combined,
                output_file,
                **audio_export_options(self.settings, output_file),
            )
        except MissingDependencyError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_dependency(e.package, e.install_cmd, e.extra))
            self.root.after(0, lambda message=str(exc): self.finish_generation_modal(None, error=message))
            return
        except MissingPiperVoiceError as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda e=exc: self._show_missing_piper_voice(e.voice_code))
            self.root.after(0, lambda message=str(exc): self.finish_generation_modal(None, error=message))
            return
        except Exception as exc:
            self.enqueue_log(f"Error: {exc}")
            self.root.after(0, lambda message=str(exc): self.finish_generation_modal(None, error=message))
            return
        # A cancel that arrives while saving comes too late: the file is complete, so say so.
        self.enqueue_log(f"Saved audio: {output_file}")
        self.root.after(0, lambda: self.finish_generation_modal(output_file))


def main() -> None:
    root = Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":  # pragma: no cover
    main()
