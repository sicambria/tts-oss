"""Drive the real main window: layout, keyboard, unsaved work, and settings taking effect."""

from __future__ import annotations

import threading

import pytest

import app as app_module


def _widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from _widgets(child)


def _press(live, widget, event):
    live.root.deiconify()
    widget.focus_force()
    live.settle()
    widget.event_generate(event)
    live.settle()


def _answer(monkeypatch, value):
    asked: list[str] = []

    def ask(_title, message, **_kwargs):
        asked.append(message)
        return value

    monkeypatch.setattr(app_module.messagebox, "askyesno", ask)
    return asked


# --- layout ---------------------------------------------------------------


@pytest.mark.parametrize("size", ["900x680", "1280x800"])
@pytest.mark.parametrize("log_visible", [False, True])
@pytest.mark.parametrize("practice", [False, True])
@pytest.mark.parametrize("engine", ["Auto", "XTTS v2", "Pocket TTS"])
def test_no_control_is_clipped(real_app, size, log_visible, practice, engine):
    ui = real_app.app
    ui.language_display.set("German")
    ui.engine.set(engine)
    if practice:
        ui.practice_panel.grid()
    if log_visible:
        ui._toggle_log()
    real_app.root.geometry(size)
    real_app.settle()
    assert real_app.root.winfo_width() == int(size.split("x")[0])

    clipped = []
    interactive = {"TButton", "TCombobox", "TEntry", "TScale", "TCheckbutton", "Text"}
    for widget in _widgets(real_app.root):
        if widget.winfo_class() not in interactive or not widget.winfo_ismapped():
            continue
        parent = widget
        x = y = 0
        while parent is not real_app.root:
            x, y = x + parent.winfo_x(), y + parent.winfo_y()
            parent = parent.master
            inside = x >= 0 and y >= 0 and x + widget.winfo_width() <= parent.winfo_width() and (
                y + widget.winfo_height() <= parent.winfo_height()
            )
            if not inside:
                clipped.append((str(widget), str(parent)))
        if widget.winfo_class() == "TButton" and widget.winfo_width() < widget.winfo_reqwidth():
            clipped.append((str(widget), "narrower than its label"))
    assert not clipped


def test_dropdowns_show_a_whole_voice_name(real_app):
    ui = real_app.app
    font = app_module.ttk.Style(real_app.root).lookup("TCombobox", "font")
    from tkinter.font import Font

    needed = Font(root=real_app.root, font=font).measure("Hungarian | Anna | medium")
    ui.piper_voice_box.grid()
    real_app.settle()
    assert ui.piper_voice_box.winfo_width() - 40 >= needed


def test_practice_controls_appear_only_with_a_practice_batch(real_app):
    ui = real_app.app
    assert not ui.practice_panel.winfo_ismapped()
    ui.activate_language_practice([("Olá", "Hello")], "pt", 500, speak=False)
    real_app.settle()
    assert ui.practice_panel.winfo_ismapped()
    ui.clear_language_practice()
    real_app.settle()
    assert not ui.practice_panel.winfo_ismapped()


def test_every_menu_is_reachable_with_alt(real_app):
    bar = real_app.root.nametowidget(real_app.root.cget("menu"))
    letters = [bar.entrycget(i, "label")[int(bar.entrycget(i, "underline"))] for i in range(bar.index("end") + 1)]
    assert len(letters) == 6 and len({letter.lower() for letter in letters}) == 6


def test_log_choice_is_remembered(real_app):
    ui = real_app.app
    assert not ui.log_panel.winfo_ismapped()
    ui.log_toggle_button.invoke()
    real_app.settle()
    assert ui.log_panel.winfo_ismapped()
    assert app_module.load_app_settings()["ui"]["log_visible"] is True


def test_options_panel_and_menu_tick_stay_in_step(real_app):
    ui = real_app.app
    ui._toggle_sidebar()
    real_app.settle()
    assert not ui.sidebar_frame.winfo_ismapped() and not ui.options_shown.get()
    ui._toggle_sidebar()
    real_app.settle()
    assert ui.sidebar_frame.winfo_ismapped() and ui.options_shown.get()


# --- editor hint and unsaved text -------------------------------------------


def test_the_hint_is_never_part_of_the_text(real_app):
    ui = real_app.app
    assert ui.placeholder.winfo_ismapped()
    assert ui.get_text_content() == ""
    ui.text.insert("1.0", "Hello")
    real_app.settle()
    assert not ui.placeholder.winfo_ismapped()
    ui.text.edit_undo()
    real_app.settle()
    assert ui.get_text_content() == "" and ui.placeholder.winfo_ismapped()


def test_an_empty_new_window_has_nothing_to_discard(real_app):
    # The strict dialog guard in the fixture fails this test if a question appears.
    real_app.app.new_document()
    real_app.settle()
    real_app.app.new_document()


def test_loaded_text_counts_as_saved_until_edited(real_app, tmp_path, monkeypatch):
    ui = real_app.app
    source = tmp_path / "story.txt"
    source.write_text("Once upon a time.", encoding="utf-8")
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **_: str(source))
    ui.load_text_file()
    real_app.settle()
    assert not ui._text_dirty
    ui.text.insert("end", " The end.")
    real_app.settle()
    assert ui._text_dirty
    asked = _answer(monkeypatch, False)
    ui.new_document()
    assert asked and ui.get_text_content() == "Once upon a time. The end."


def test_word_count_describes_the_text(real_app):
    ui = real_app.app
    ui.text.insert("1.0", "word " * 450)
    real_app.settle()
    assert ui.text_stats.get() == "450 words · about 3 min of audio"
    assert app_module.describe_text_length(1, 1.0) == "1 word · under a minute of audio"


# --- keyboard ---------------------------------------------------------------


def test_ctrl_o_in_the_editor_opens_a_file_without_touching_the_text(real_app, monkeypatch):
    ui = real_app.app
    ui.text.insert("1.0", "Keep me")
    ui._mark_text_clean()
    opened = []
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **_: opened.append(1) or "")
    _press(real_app, ui.text, "<Control-o>")
    assert opened and ui.get_text_content() == "Keep me"


def test_typing_a_space_in_a_field_never_pauses_reading(real_app, monkeypatch):
    ui = real_app.app
    toggled = []
    monkeypatch.setattr(ui, "toggle_playback_pause", lambda: toggled.append(1))
    _press(real_app, ui.output_file_entry, "<space>")
    assert not toggled


def test_keys_pressed_in_a_dialog_do_not_reach_the_main_window(real_app, monkeypatch):
    stopped = []
    monkeypatch.setattr(real_app.app.player, "stop", lambda *a, **k: stopped.append(1))
    window = app_module.Toplevel(real_app.root)
    entry = app_module.ttk.Entry(window)
    entry.pack()
    _press(real_app, entry, "<Escape>")
    assert not stopped


def test_f1_lists_every_shortcut(real_app, monkeypatch):
    shown = []
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda _title, message, **_: shown.append(message))
    _press(real_app, real_app.app.text, "<F1>")
    assert len(shown) == 1
    assert len(shown[0].splitlines()) == len(real_app.app._shortcut_actions())


# --- leaving ----------------------------------------------------------------


@pytest.fixture
def quits(real_app, monkeypatch):
    calls = []
    monkeypatch.setattr(real_app.root, "quit", lambda: calls.append(1))
    return calls


def test_ctrl_q_asks_before_losing_text(real_app, monkeypatch, quits):
    ui = real_app.app
    ui.text.insert("1.0", "A whole afternoon of writing")
    real_app.settle()
    asked = _answer(monkeypatch, False)
    _press(real_app, ui.text, "<Control-q>")
    assert not quits
    assert "not saved" in asked[0]
    _answer(monkeypatch, True)
    ui._confirm_exit()
    assert quits


def test_the_window_close_button_uses_the_same_question(real_app, monkeypatch, quits):
    asked = _answer(monkeypatch, False)
    real_app.root.tk.call(*real_app.root.tk.splitlist(real_app.root.protocol("WM_DELETE_WINDOW")))
    assert asked == ["Ready to leave?"] and not quits


def test_exit_waits_for_running_work_and_names_it(real_app, monkeypatch, quits):
    ui = real_app.app
    release = threading.Event()
    ui.worker = threading.Thread(target=release.wait, daemon=True)
    ui.worker.start()
    asked = _answer(monkeypatch, True)
    ui._confirm_exit()
    assert "Audio generation is still running." in asked[0]
    assert ui.generation_cancel_event.is_set() and not quits
    release.set()
    ui.worker.join(5)
    ui._quit_when_idle(0)
    assert quits


def test_exit_does_not_ask_when_the_person_turned_that_off(real_app, quits):
    real_app.app.settings["general"]["confirm_on_exit"] = False
    real_app.app._confirm_exit()
    assert quits


# --- settings ---------------------------------------------------------------


def test_applied_settings_take_effect_without_a_restart(real_app, tmp_path):
    import copy
    from tkinter.font import Font

    ui = real_app.app
    before = copy.deepcopy(ui.settings)
    ui.settings["ui"].update(font_size=18, toolbar_compact=True)
    ui.settings["paths"].update(output_folder=str(tmp_path / "audio"), piper_voice_dir=str(tmp_path / "voices"))
    ui.settings["audio"]["default_format"] = "OGG"
    ui.on_settings_applied(before)
    real_app.settle()
    assert Font(root=real_app.root, font=ui.text.cget("font")).actual("size") == 18
    assert ui.generate_button.cget("text") == ""
    assert ui.output_file.get() == str((tmp_path / "audio" / "speech.ogg").resolve())
    assert app_module.PIPER_VOICE_DIR == tmp_path / "voices"


def test_applying_unrelated_settings_keeps_a_chosen_output_file(real_app, tmp_path):
    ui = real_app.app
    ui.output_file.set(str(tmp_path / "mine.mp3"))
    ui.on_settings_applied(ui.settings)
    assert ui.output_file.get() == str(tmp_path / "mine.mp3")


def test_settings_open_once(real_app):
    ui = real_app.app
    ui.open_settings()
    first = ui.settings_dialog
    ui.open_settings()
    assert ui.settings_dialog is first
    first.window.destroy()
    ui.open_settings()
    assert ui.settings_dialog is not first


def test_generate_button_says_what_it_will_do(real_app):
    ui = real_app.app
    ui._set_generation_active(True)
    assert ui.generate_button.cget("text").strip() == "Stop generation"
    ui._set_generation_active(False)
    assert ui.generate_button.cget("text").strip() == "Generate audio"


def test_retry_after_installing_a_package_starts_generation_again(real_app, monkeypatch):
    started = []
    monkeypatch.setattr(real_app.app, "start_generation", lambda: started.append(1))
    real_app.app._retry_after_missing_dep("TTS")
    assert started


def test_a_repaired_settings_file_is_mentioned_at_start(real_app, monkeypatch):
    shown = []
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda _title, message, **_: shown.append(message))
    app_module.APP_SETTINGS_PATH.write_text("{broken", encoding="utf-8")
    real_app.app.settings = app_module.load_app_settings()
    real_app.app._show_settings_notice()
    assert len(shown) == 1 and "could not be read" in shown[0]
    app_module.load_app_settings()
    real_app.app._show_settings_notice()
    assert len(shown) == 1


def test_leaving_during_a_voice_download_says_so(real_app, monkeypatch):
    asked = []
    monkeypatch.setattr(app_module, "ask_yes_no", lambda _parent, _title, question: bool(asked.append(question)))
    real_app.app.voice_download_active = True
    real_app.app._confirm_exit()
    assert "A voice is still downloading." in asked[0]
    assert real_app.root.winfo_exists()


def test_reset_keeps_a_single_settings_window(real_app, monkeypatch):
    monkeypatch.setattr(app_module, "ask_yes_no", lambda *_args: True)
    real_app.app.open_settings()
    real_app.app.settings_dialog._on_reset()
    reopened = real_app.app.settings_dialog
    assert reopened.window.winfo_exists()
    real_app.app.open_settings()
    assert real_app.app.settings_dialog is reopened


def _cut_off(window):
    cut = []
    for widget in _widgets(window):
        kind = widget.winfo_class()
        if kind not in {"TLabel", "TButton", "TCheckbutton", "TCombobox"} or not widget.winfo_viewable():
            continue
        if (
            widget.winfo_width() < widget.winfo_reqwidth()
            or widget.winfo_height() < widget.winfo_reqheight()
            or widget.winfo_rootx() + widget.winfo_width() > window.winfo_rootx() + window.winfo_width()
            or widget.winfo_rooty() + widget.winfo_height() > window.winfo_rooty() + window.winfo_height()
        ):
            cut.append((kind, "" if kind == "TCombobox" else str(widget.cget("text"))))
    return cut


@pytest.mark.parametrize(
    "name", ["PiperVoiceWizard", "DocumentToAudioWizard", "LanguageLearningWizard", "SettingsDialog", "DubbingWizard"]
)
def test_nothing_is_cut_off_in_a_window_at_its_minimum_size(real_app, monkeypatch, name):
    from dubbing.ui_wizard import DubbingWizard

    monkeypatch.setattr(app_module.PiperVoiceWizard, "load_catalog", lambda _self: None)
    factory = DubbingWizard if name == "DubbingWizard" else getattr(app_module, name)
    dialog = factory(real_app.app)
    dialog.window.geometry("{}x{}".format(*dialog.window.minsize()))
    for tab in dialog.notebook.tabs() if name == "SettingsDialog" else [None]:
        if tab is not None:
            dialog.notebook.select(tab)
        real_app.settle()
        assert not _cut_off(dialog.window), tab
