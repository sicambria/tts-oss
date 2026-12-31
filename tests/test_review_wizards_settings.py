"""Settings dialog on real windows: validation, live hand-over, reset, keyboard."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import app as app_module
from app import SettingsDialog


@pytest.fixture
def dialog(real_app):
    real_app.dialog = SettingsDialog(real_app.app)
    real_app.settle()
    return real_app


def saved():
    return json.loads(app_module.APP_SETTINGS_PATH.read_text(encoding="utf-8"))


def press(live, widget, key):
    widget.focus_force()
    live.settle()
    widget.event_generate(key)
    live.settle()


def test_ok_keeps_the_chosen_pocket_voice(dialog):
    dialog.app.language_display.set("German")
    dialog.app.engine.set(app_module.ENGINE_POCKET)
    dialog.app.pocket_voice.set("marius")
    dialog.dialog._on_ok()
    assert dialog.app.pocket_voice.get() == "marius"


@pytest.mark.parametrize("size", ["abc", "", "8", "25", "11.5"])
def test_font_size_is_checked_with_a_visible_message(dialog, monkeypatch, size):
    messages = []
    monkeypatch.setattr(app_module.messagebox, "showerror", lambda title, text, **_k: messages.append(text))
    app_module.save_app_settings(dialog.app.settings)
    before = app_module.APP_SETTINGS_PATH.read_text(encoding="utf-8")
    dialog.dialog.appearance_font_var.set(size)
    dialog.dialog.appearance_theme_var.set("dark")
    dialog.dialog._on_ok()

    assert "from 9 to 24" in messages[0]
    assert dialog.dialog.window.winfo_exists()
    assert app_module.APP_SETTINGS_PATH.read_text(encoding="utf-8") == before
    assert dialog.dialog.notebook.tab("current", "text") == "Appearance"


@pytest.mark.parametrize("size", [9, 24])
def test_font_size_limits_are_accepted(dialog, size):
    dialog.dialog.appearance_font_var.set(str(size))
    dialog.dialog._on_ok()
    assert saved()["ui"]["font_size"] == size


def test_apply_merges_and_hands_over_the_previous_settings(dialog, monkeypatch):
    dialog.app.settings["audio"]["sample_rate"] = 22050
    dialog.app.settings["ui"]["theme"] = "light"
    seen = []
    monkeypatch.setattr(
        dialog.app, "on_settings_applied",
        lambda previous: seen.append((previous["ui"]["theme"], dialog.app.settings["ui"]["theme"])), raising=False,
    )
    dialog.dialog.appearance_theme_var.set("dark")
    assert dialog.dialog._on_apply() is True

    assert seen == [("light", "dark")]
    assert app_module.CURRENT_THEME == "dark"
    assert saved()["audio"]["sample_rate"] == 22050, "values the dialog does not show are preserved"
    assert dialog.dialog.window.winfo_exists()


def test_apply_restyles_open_wizards(dialog, monkeypatch):
    restyled = []
    dialog.app.open_document_wizard()
    monkeypatch.setattr(dialog.app.doc_wizard, "_rebuild_styles", lambda: restyled.append(True))
    dialog.dialog._on_apply()
    assert restyled == [True]


def test_cancel_changes_nothing(dialog):
    before = json.dumps(dialog.app.settings)
    dialog.dialog.appearance_theme_var.set("dark")
    dialog.dialog._on_cancel()
    assert json.dumps(dialog.app.settings) == before


def test_unwritable_settings_are_reported(dialog, monkeypatch):
    messages = []
    monkeypatch.setattr(app_module.messagebox, "showerror", lambda title, text, **_k: messages.append(text))

    def fail(_settings):
        raise OSError("read-only")

    monkeypatch.setattr(app_module, "save_app_settings", fail)
    dialog.dialog._on_ok()
    assert "read-only" in messages[0] and dialog.dialog.window.winfo_exists()
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    dialog.dialog._on_reset()
    assert len(messages) == 2 and dialog.dialog.window.winfo_exists()


def test_reset_reaches_the_running_app(dialog, monkeypatch):
    dialog.dialog.appearance_theme_var.set("dark")
    dialog.dialog._on_apply()
    dialog.app.settings["default_piper_voice_label"] = "something old"
    assert app_module.CURRENT_THEME == "dark"

    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: False)
    dialog.dialog._on_reset()
    assert app_module.CURRENT_THEME == "dark" and dialog.dialog.window.winfo_exists()

    handed_over = []
    monkeypatch.setattr(dialog.app, "on_settings_applied", handed_over.append, raising=False)
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    dialog.dialog._on_reset()
    assert app_module.CURRENT_THEME == "light"
    assert dialog.app.settings == app_module.normalize_app_settings({})
    assert handed_over[0]["ui"]["theme"] == "dark"
    assert not dialog.dialog.window.winfo_exists()


def test_enter_confirms_and_escape_cancels(dialog):
    dialog.dialog.appearance_font_var.set("13")
    press(dialog, dialog.dialog.window, "<Return>")
    assert not dialog.dialog.window.winfo_exists() and saved()["ui"]["font_size"] == 13

    second = SettingsDialog(dialog.app)
    second.appearance_font_var.set("20")
    press(dialog, second.window, "<Escape>")
    assert not second.window.winfo_exists() and saved()["ui"]["font_size"] == 13


def test_enter_on_a_focused_button_presses_that_button(dialog):
    body = dialog.dialog.notebook.master
    buttons = [child for frame in body.winfo_children() for child in frame.winfo_children()]
    cancel = next(b for b in buttons if b.winfo_class() == "TButton" and b.cget("text") == "Cancel")
    dialog.dialog.appearance_font_var.set("20")
    press(dialog, cancel, "<Return>")
    assert not dialog.dialog.window.winfo_exists()
    assert dialog.app.settings["ui"]["font_size"] == 11


def test_folder_pickers_fill_their_fields(dialog, monkeypatch):
    monkeypatch.setattr(app_module.filedialog, "askdirectory", lambda **_k: "/chosen")
    dialog.dialog._pick_output_folder()
    dialog.dialog._pick_dir(dialog.dialog.advanced_piper_dir_var)
    monkeypatch.setattr(app_module.filedialog, "askdirectory", lambda **_k: "")
    dialog.dialog._pick_output_folder()
    dialog.dialog._pick_dir(dialog.dialog.advanced_piper_dir_var)
    paths = dialog.dialog._collect_settings()["paths"]
    assert Path(paths["output_folder"]) == Path(paths["piper_voice_dir"]) == Path("/chosen")


def test_window_is_themed_and_never_smaller_than_its_contents(dialog):
    window = dialog.dialog.window
    (body,) = window.winfo_children()
    assert body.winfo_class() == "TFrame"
    assert (body.winfo_width(), body.winfo_height()) == (window.winfo_width(), window.winfo_height())
    width, height = window.minsize()
    assert width >= body.winfo_reqwidth() and height >= 400
