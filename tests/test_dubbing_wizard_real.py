"""Dubbing Studio driven through its real window; only speech models and installs are replaced."""
from __future__ import annotations

import json
import subprocess
import threading
import time
import wave
from pathlib import Path
from tkinter import StringVar
from tkinter import ttk

import pytest

import app as app_module
import dubbing
from dubbing import proc
from dubbing import stages
from dubbing import ui_wizard
from dubbing.config import Segment

VOICES = {
    "Hungarian | Anna": {"code": "hu_HU-anna-medium"},
    "Spanish | Dave": {"code": "es_ES-davefx-medium"},
    "Spanish | Daniela": {"code": "es_AR-daniela-high"},
}
READY = [{"key": "k", "label": "Whisper", "ok": True, "pip": "", "needs_sudo": False, "hint": ""}]


def dependency(label, ok=False, pip="", needs_sudo=False):
    return {"key": label, "label": label, "ok": ok, "pip": pip, "needs_sudo": needs_sudo, "hint": "how to"}


@pytest.fixture
def studio(real_app, tmp_path, monkeypatch):
    """An open Dubbing Studio with Piper selected, music separation off and nothing left to install."""
    monkeypatch.setattr(ui_wizard, "missing_dependencies", lambda *a: READY)
    real_app.app.piper_voice_options = VOICES
    real_app.app.piper_voice_label.set("Hungarian | Anna")
    real_app.app.settings["dubbing"].update(
        {"engine": "Piper", "separation_enabled": False, "output_folder": str(tmp_path / "out")})
    real_app.app.open_dubbing_wizard()
    wizard = real_app.app.dub_wizard
    real_app.settle()
    yield wizard
    wizard.stop_event.set()
    if wizard.worker is not None:
        wizard.worker.join(10)


@pytest.fixture
def speech(tmp_path) -> Path:
    path = tmp_path / "talk.wav"
    write_wav(path, 2.0)
    return path


def write_wav(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"\x00\x10" * int(22050 * seconds))


@pytest.fixture
def engines(real_app, monkeypatch) -> list:
    """Replace the speech models; returns the synthesis requests the job makes."""
    requests: list = []

    def synthesize(request):
        requests.append(request)
        write_wav(request.output_file, 0.5)
        return request.output_file

    def translate(segments, source, target):
        for segment in segments:
            segment.translated = f"{segment.text} in {target}"
        return segments

    monkeypatch.setattr(real_app.app.service, "synthesize", synthesize)
    monkeypatch.setattr(stages, "transcribe", lambda wav: [Segment(0.0, 1.5, "hello")])
    monkeypatch.setattr(stages, "translate_segments", translate)
    return requests


def enabled(button) -> bool:
    return button.instate(["!disabled"])


def log_of(wizard) -> str:
    return "\n".join(wizard.log_lines)


def finish(real_app, wizard) -> None:
    real_app.run_until(lambda: not wizard._job_active and wizard._log_queue.empty(), timeout=30)


# ---- running a job ----

def test_generate_produces_a_dub_and_offers_to_open_it(real_app, studio, speech, engines, monkeypatch, tmp_path):
    opened: list[str] = []
    monkeypatch.setattr(ui_wizard, "open_path", opened.append)
    assert not enabled(studio.open_file_btn)
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    finish(real_app, studio)
    out = tmp_path / "out" / "talk_dubbed_hu.mp3"
    assert out.is_file() and "hello in hu" in out.with_suffix(".srt").read_text(encoding="utf-8")
    assert studio.last_output == str(out) and str(out) in studio.log_text.get("1.0", "end")
    assert studio.progress["value"] == 100 and "100%" in studio.eta_label.cget("text")
    studio.open_file_btn.invoke()
    studio.open_folder_btn.invoke()
    assert opened == [str(out), str(out.parent)]


def test_buttons_follow_the_job_every_time(real_app, studio, speech, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(stages, "extract_audio", lambda *a, **k: release.wait(10) and None)
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    assert enabled(studio.stop_btn) and not enabled(studio.full_btn) and not enabled(studio.open_folder_btn)
    first = studio.worker
    studio._start()  # e.g. a second click that was already queued
    assert studio.worker is first
    release.set()
    finish(real_app, studio)
    for _ in range(40):  # used to leave Generate disabled in about one of fifteen quick jobs
        studio.full_btn.invoke()
        finish(real_app, studio)
        assert enabled(studio.full_btn) and not enabled(studio.stop_btn)


def test_stop_button_ends_a_running_tool(real_app, studio, speech, engines, monkeypatch, tmp_path):
    monkeypatch.setattr(stages, "extract_audio",
                        lambda src, dst, channels=1: proc.run(["sleep", "30"], timeout=60))
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    real_app.run_until(lambda: bool(proc._running))
    started = time.monotonic()
    studio.stop_btn.invoke()
    assert not enabled(studio.stop_btn)
    finish(real_app, studio)
    assert time.monotonic() - started < 5
    assert "Stopped. You can start again" in log_of(studio)
    assert list((tmp_path / "out").iterdir()) == [] and enabled(studio.full_btn)


def test_engine_failure_is_shown_and_job_can_be_repeated(real_app, studio, speech, engines, monkeypatch):
    def fail(request):
        raise RuntimeError("voice model is damaged")

    monkeypatch.setattr(real_app.app.service, "synthesize", fail)
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    finish(real_app, studio)
    assert "ERROR: voice model is damaged" in log_of(studio)
    assert enabled(studio.full_btn) and studio.last_output == ""


@pytest.mark.parametrize("path, message", [
    ("", "Please choose an audio or video file first."),
    ("/nowhere/film.mp4", "This file could not be found: /nowhere/film.mp4"),
])
def test_generate_without_a_usable_file_explains(studio, path, message):
    studio.input_path.set(path)
    studio.full_btn.invoke()
    assert message in log_of(studio) and studio.worker is None


def test_invalid_subtitle_size_explains_before_any_work(studio, speech):
    studio.input_path.set(str(speech))
    studio.subtitle_font_size.set("huge")
    studio.full_btn.invoke()
    assert "subtitle_font_size" in log_of(studio) and studio.worker is None and enabled(studio.full_btn)


# ---- voice ----

def test_piper_voice_matches_the_target_language(real_app, studio, speech, engines):
    studio.target_lang.set("Spanish (es)")
    assert "Spanish | Dave" in studio.voice_note.get()
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    finish(real_app, studio)
    assert [r.piper_voice_code for r in engines] == ["es_ES-davefx-medium"]


def test_piper_voice_preferences_win_when_they_fit(real_app, studio, monkeypatch):
    real_app.app.settings["default_piper_voice_by_language"] = {"es": "Spanish | Daniela"}
    assert studio._voice_choice("Piper", "es").piper_code == "es_AR-daniela-high"
    monkeypatch.setattr(real_app.app, "piper_voice_label", StringVar(real_app.root, value="Spanish | Dave"))
    assert studio._voice_choice("Piper", "es").piper_code == "es_ES-davefx-medium"


def test_language_without_a_piper_voice_is_explained_before_the_job(studio, speech):
    studio.target_lang.set("German (de)")
    assert "No Piper voice for German" in studio.voice_note.get()
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    assert "Get more voices" in log_of(studio) and studio.worker is None


def test_pocket_uses_a_voice_of_the_target_language(real_app, studio, speech, engines):
    studio.engine.set("Pocket TTS")
    studio.target_lang.set("French (fr)")
    expected = app_module.pocket_default_voice("fr")
    assert expected in studio.voice_note.get()
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    finish(real_app, studio)
    assert [(r.engine, r.speaker_name) for r in engines] == [("Pocket TTS", expected)]


def test_panel_changes_do_not_reach_a_running_dub(real_app, studio, speech, engines, monkeypatch):
    started, go_on = threading.Event(), threading.Event()
    extract = stages.extract_audio

    def slow_extract(*args, **kwargs):
        started.set()
        go_on.wait(10)
        return extract(*args, **kwargs)

    monkeypatch.setattr(stages, "extract_audio", slow_extract)
    studio.engine.set("XTTS v2")
    assert "clone of input" in studio.voice_note.get()
    real_app.app.speed.set(1.2)
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    real_app.run_until(started.is_set)
    real_app.app.speed.set(0.5)
    real_app.app.speaker_name.set("Someone Else")
    go_on.set()
    finish(real_app, studio)
    assert [(r.speed, r.speaker_name) for r in engines] == [(1.2, app_module.DEFAULT_SPEAKER)]


# ---- clone reference and separation ----

def test_xtts_clones_the_separated_voice(real_app, studio, speech, engines, monkeypatch):
    monkeypatch.setattr(ui_wizard, "has_separator", lambda: True)
    monkeypatch.setattr(stages, "separate_background", lambda wav, tmp, enabled: (wav, wav))
    studio.engine.set("XTTS v2")
    studio.separation.set(True)
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    finish(real_app, studio)
    assert Path(engines[0].speaker_wav).name == "ref_vocal_cut.wav"
    assert "separated vocals" in log_of(studio) and studio.last_output


def test_clone_reference_falls_back_step_by_step(studio, speech, tmp_path, monkeypatch):
    from dubbing.config import DubJob

    def fail(*args, **kwargs):
        raise RuntimeError("no memory")

    monkeypatch.setattr(stages, "separate_background", fail)
    job = DubJob(input=speech, separation_enabled=True)
    assert Path(studio._clone_ref(tmp_path, job)).name == "ref_intro.wav"
    assert "vocal-stem reference failed (no memory)" in log_of(studio)
    monkeypatch.setattr(stages, "extract_audio", fail)
    assert studio._clone_ref(tmp_path, job) == ""
    assert "using built-in voice" in log_of(studio)


def test_stop_while_separating_for_the_clone_reference(studio, speech, tmp_path, monkeypatch):
    from dubbing.config import DubJob

    def stopped(*args, **kwargs):
        raise InterruptedError("Stopped")

    monkeypatch.setattr(stages, "separate_background", stopped)
    with pytest.raises(InterruptedError):
        studio._clone_ref(tmp_path, DubJob(input=speech, separation_enabled=True))


def test_separation_is_installed_once_and_failure_offers_a_way_on(studio, monkeypatch):
    monkeypatch.setattr(ui_wizard, "has_separator", lambda: False)
    monkeypatch.setattr(stages, "install_separator", lambda log: log("downloading"))
    assert studio._ensure_separator() is True
    assert "sep-install: downloading" in log_of(studio)

    def fail(log):
        raise RuntimeError("disk is full")

    monkeypatch.setattr(stages, "install_separator", fail)
    assert studio._ensure_separator() is False
    assert "disk is full" in log_of(studio) and "Keep original music" in log_of(studio)


@pytest.mark.parametrize("interrupted", [True, False])
def test_job_ends_calmly_when_separation_setup_does_not_finish(
        real_app, studio, speech, engines, monkeypatch, interrupted):
    def install(log):
        raise InterruptedError("Stopped") if interrupted else RuntimeError("offline")

    monkeypatch.setattr(ui_wizard, "has_separator", lambda: False)
    monkeypatch.setattr(stages, "install_separator", install)
    studio.separation.set(True)
    studio.input_path.set(str(speech))
    studio.full_btn.invoke()
    finish(real_app, studio)
    assert ("Stopped." in log_of(studio)) is interrupted
    assert engines == [] and enabled(studio.full_btn)


# ---- burn-in ----

def test_video_without_libass_still_offers_a_dub(studio, tmp_path, monkeypatch):
    monkeypatch.setattr(dubbing, "_libass_cache", False)
    studio.burn_in.set(True)
    studio.input_path.set(str(tmp_path / "film.mp4"))
    assert not enabled(studio.burn_btn) and "switch on in your player" in studio.burn_note.get()
    monkeypatch.setattr(dubbing, "_libass_cache", True)
    studio._refresh()
    assert enabled(studio.burn_btn) and studio.burn_note.get() == ""
    studio.input_path.set("notes.txt")
    assert not enabled(studio.burn_btn) and "supported video" in studio.burn_note.get()
    assert studio.burn_in.get() is True


# ---- dependencies ----

def test_dependency_panel_shows_what_is_missing(studio, monkeypatch):
    deps = [dependency("Whisper", pip="faster-whisper==1.2.1"), dependency("Dictionary", needs_sudo=True),
            dependency("Separation"), dependency("Burn-in", ok=True)]
    monkeypatch.setattr(ui_wizard, "missing_dependencies", lambda *a: deps)
    studio._refresh_deps(reset_cache=True)
    states = [studio.dep_tree.item(row)["values"][1] for row in studio.dep_tree.get_children()]
    assert states == ["MISSING (pip)", "MISSING (sudo needed)", "MISSING (auto-installs)", "OK"]
    assert enabled(studio.install_btn) and "1 pip package(s) missing" in studio.install_status.get()
    assert studio.dep_frame.winfo_manager() == "pack" and studio.dep_toggle_btn.winfo_manager() == ""
    deps.pop(0)
    studio._refresh_deps()
    assert not enabled(studio.install_btn) and "need sudo" in studio.install_status.get()
    deps.pop(0)
    studio._refresh_deps()
    assert "Separation auto-install" in studio.install_status.get()


def test_dependency_panel_is_out_of_the_way_when_all_is_ready(real_app, studio):
    assert studio.dep_frame.winfo_manager() == ""
    studio.dep_toggle_btn.invoke()
    real_app.settle()
    assert studio.dep_toggle_btn.cget("text") == "Hide setup"
    assert studio.dep_frame.winfo_y() < studio.input_row.winfo_y()  # back in its place, not at the bottom
    studio.dep_toggle_btn.invoke()
    assert studio.dep_frame.winfo_manager() == "" and studio.dep_toggle_btn.cget("text") == "Show setup"


def test_one_click_install_reports_each_package(real_app, studio, monkeypatch):
    monkeypatch.setattr(dubbing, "pip_missing_specs", lambda *a: ["good==1", "bad==1", "gone==1"])
    commands: list[list[str]] = []

    def run(cmd, timeout, on_line):
        commands.append(cmd)
        on_line(f"Collecting {cmd[-1]}")
        if cmd[-1] == "gone==1":
            raise RuntimeError("pip took too long")
        return subprocess.CompletedProcess(cmd, int(cmd[-1] == "bad==1"), "", "")

    monkeypatch.setattr(proc, "run", run)
    studio._install_pip_deps()
    assert not enabled(studio.install_btn)
    studio._install_pip_deps()  # already running: must not start twice
    real_app.run_until(lambda: not studio._install_active)
    text = log_of(studio)
    assert [cmd[-1] for cmd in commands] == ["good==1", "bad==1", "gone==1"]
    assert "pip: Collecting good==1" in text and "Installed: good==1. Not installed: bad==1, gone==1" in text


def test_install_with_nothing_to_do_and_full_success(real_app, studio, monkeypatch):
    monkeypatch.setattr(dubbing, "pip_missing_specs", lambda *a: [])
    studio._install_pip_deps()
    assert studio.installer is None and "Nothing" in studio.install_status.get()
    monkeypatch.setattr(dubbing, "pip_missing_specs", lambda *a: ["good==1"])
    monkeypatch.setattr(proc, "run", lambda cmd, timeout, on_line: subprocess.CompletedProcess(cmd, 0, "", ""))
    studio._install_pip_deps()
    real_app.run_until(lambda: not studio._install_active)
    assert "INSTALL OK" in log_of(studio)


# ---- window ----

def test_browse_fills_the_fields(studio, speech, tmp_path, monkeypatch):
    monkeypatch.setattr(ui_wizard.filedialog, "askopenfilename", lambda **k: str(speech))
    monkeypatch.setattr(ui_wizard.filedialog, "askdirectory", lambda **k: str(tmp_path))
    studio.browse_btn.invoke()
    studio.browse_out_btn.invoke()
    assert studio.input_path.get() == str(speech) and studio.output_folder.get() == str(tmp_path)
    monkeypatch.setattr(ui_wizard.filedialog, "askopenfilename", lambda **k: "")
    studio.browse_btn.invoke()  # cancelled: keeps the choice
    assert studio.input_path.get() == str(speech)


def test_opening_problems_are_logged(studio, monkeypatch):
    def fail(path):
        raise OSError("no file manager")

    monkeypatch.setattr(ui_wizard, "open_path", fail)
    studio._open_file()
    assert "run a dub first" in log_of(studio)
    studio.last_output = "/x/y.mp3"
    studio._open_file()
    studio._open_folder()
    assert log_of(studio).count("no file manager") == 2


def test_copy_all_messages(studio):
    studio._log("first line")
    studio._copy_all()
    assert "first line" in studio.window.clipboard_get()


def test_remaining_time_is_estimated(real_app, studio):
    studio._job_t0 = time.time() - 100
    studio._progress_queue.put((50, "voicing"))
    real_app.run_until(studio._progress_queue.empty)
    assert "ETA 1:" in studio.eta_label.cget("text")


def test_extra_options_window_opens_once_and_feeds_the_job(real_app, studio):
    studio.extra_btn.invoke()
    first = studio.extra_window
    studio.extra_btn.invoke()
    assert studio.extra_window is first
    frame = first.winfo_children()[0]
    boxes = [w for row in frame.winfo_children() for w in row.winfo_children() if isinstance(w, ttk.Combobox)]
    audio = next(box for box in boxes if "ogg" in box.cget("values"))
    audio.set("ogg")
    assert studio.audio_format.get() == "ogg"
    next(w for w in frame.winfo_children() if isinstance(w, ttk.Button)).invoke()
    assert not first.winfo_exists()


def test_closing_saves_choices_and_reopening_restores_them(real_app, studio, tmp_path):
    studio.target_lang.set("Spanish (es)")
    studio.audio_format.set("wav")
    studio.bg_speech.set(30)
    studio.close_btn.invoke()
    assert not studio.window.winfo_exists() and real_app.app.dub_wizard is None
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["dubbing"]
    assert (saved["target_lang"], saved["audio_output_format"], saved["keep_bg_ratio"]) == ("es", "wav", 0.3)
    real_app.app.open_dubbing_wizard()
    again = real_app.app.dub_wizard
    assert again.target_lang.get() == "Spanish (es)" and again.audio_format.get() == "wav"
    again._on_close()


def test_settings_that_cannot_be_saved_do_not_block_closing(real_app, studio, monkeypatch):
    messages: list[str] = []

    def fail(settings):
        raise OSError("read-only disk")

    monkeypatch.setattr(app_module, "save_app_settings", fail)
    monkeypatch.setattr(real_app.app, "enqueue_log", messages.append)
    studio.close_btn.invoke()
    assert not studio.window.winfo_exists() and "read-only disk" in messages[0]


def test_closing_during_a_job_hides_the_window_and_keeps_choices(
        real_app, studio, speech, engines, monkeypatch, tmp_path):
    release = threading.Event()
    transcribe = stages.transcribe
    monkeypatch.setattr(stages, "transcribe", lambda wav: release.wait(10) and transcribe(wav))
    studio.input_path.set(str(speech))
    studio.bg_gap.set(70)
    studio.full_btn.invoke()
    studio.close_btn.invoke()
    assert studio.window.state() == "withdrawn" and "working" in studio.window.title()
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["dubbing"]["bg_gap_ratio"] == 0.7
    real_app.app.open_dubbing_wizard()
    assert real_app.app.dub_wizard is studio and studio.window.state() == "normal"
    release.set()
    finish(real_app, studio)
    assert studio.last_output and "working" not in studio.window.title()


def test_window_closed_by_the_app_stops_refreshing_quietly(real_app, studio):
    studio.window.destroy()
    studio._poll_log_queue()  # the pending refresh of a closed window
    studio._post(lambda: None)
    real_app.settle()


def test_setup_panel_stays_hidden_when_nothing_needs_the_person(studio):
    ready = {"label": "Transcription", "ok": True, "pip": "faster-whisper", "needs_sudo": False}
    automatic = {"label": "Music separation", "ok": False, "pip": "", "needs_sudo": False}
    missing = {"label": "Translation", "ok": False, "pip": "transformers", "needs_sudo": False}
    studio._deps_user_shown = False
    studio._update_deps_visibility([ready, automatic])
    assert studio.dep_frame.winfo_manager() == ""
    studio._update_deps_visibility([ready, missing])
    assert studio.dep_frame.winfo_manager() == "pack"


def test_escape_closes_an_idle_window_but_never_a_running_dub(studio, real_app):
    studio._job_active = True
    studio._on_escape()
    assert studio.window.state() != "withdrawn" and studio.window.winfo_exists()
    studio._job_active = False
    studio._on_escape()
    real_app.settle()
    assert not studio.window.winfo_exists()


@pytest.mark.parametrize("setup_visible", [False, True])
def test_buttons_stay_visible_in_the_smallest_window(studio, real_app, setup_visible):
    studio._set_deps_visible(setup_visible)
    studio.window.geometry("900x680")
    real_app.settle()
    bottom = studio.window.winfo_rooty() + studio.window.winfo_height()
    for button in (studio.full_btn, studio.stop_btn, studio.close_btn, studio.browse_out_btn):
        assert button.winfo_ismapped()
        assert button.winfo_rooty() + button.winfo_height() <= bottom
