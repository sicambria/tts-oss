"""Regression tests: generating, reading aloud and playback in the real main window."""

from __future__ import annotations

import os
import sys
import threading
import time
import types
from pathlib import Path

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

import app as app_module
from app import AudioPlayer
from app import MissingDependencyError
from app import MissingPiperVoiceError
from app import chunk_text_with_offsets

TONE = Sine(440).to_audio_segment(60)


class FakeMixer:
    """Just enough of pygame's mixer: each file "plays" until its time is up."""

    def __init__(self, seconds=0.06):
        self.seconds = seconds
        self.started = []
        self.stops = 0
        self.held = False
        self._ends = 0.0
        self.music = self
        self._ready = False

    def get_init(self):
        return self._ready

    def init(self):
        self._ready = True

    def load(self, path):
        assert Path(path).is_file()
        if AudioSegment.from_wav(path).duration_seconds == 0:
            raise ValueError("Bad WAV file (no DATA chunk)")
        self._loaded = Path(path).name

    def play(self):
        self.started.append(self._loaded)
        self.held = False
        self._ends = time.monotonic() + self.seconds

    def pause(self):
        self.held = True

    def unpause(self):
        self.held = False
        self._ends = time.monotonic() + self.seconds

    def stop(self):
        self.stops += 1
        self._ends = 0.0

    def get_busy(self):
        return not self.held and time.monotonic() < self._ends


@pytest.fixture
def mixer(monkeypatch):
    fake = FakeMixer()
    monkeypatch.setitem(sys.modules, "pygame", types.SimpleNamespace(mixer=fake))
    return fake


class FakeService:
    """Speaks a short tone for each chunk; ``gate`` holds synthesis back when cleared."""

    def __init__(self):
        self.requests = []
        self.engine = app_module.ENGINE_PIPER
        self.error = None
        self.before_chunk = lambda _index: None
        self.gate = threading.Event()
        self.gate.set()

    def resolve_engine(self, _request):
        return self.engine

    def iter_segments(self, request, start_offset=0):
        self.requests.append((request, start_offset))
        if self.error:
            raise self.error
        for index, chunk in enumerate(chunk_text_with_offsets(request.text, 20, start_offset)):
            assert self.gate.wait(10)
            self.before_chunk(index)
            silent = not any(character.isalnum() for character in chunk.text)
            yield chunk, AudioSegment.silent(duration=0) if silent else TONE


@pytest.fixture
def window(real_app, mixer, monkeypatch, tmp_path):
    """The real window with a stand-in speech engine, and every dialog recorded."""
    live, app = real_app, real_app.app
    monkeypatch.setattr(app_module, "PREVIEW_OUTPUT_PATH", tmp_path / "preview" / "read-aloud-preview.mp3")
    monkeypatch.setattr(app_module, "chunk_text_with_offsets", lambda text, *a, **k: chunk_text_with_offsets(text, 20))
    # Real chunking stays in charge of the service; only the size is small, to keep tests quick.
    live.service = app.service = FakeService()
    live.dialogs = []
    live.answer = True
    monkeypatch.setattr(app_module, "show_info", lambda _p, title, message: live.dialogs.append((title, message)))
    monkeypatch.setattr(app_module, "show_error", lambda _p, title, message: live.dialogs.append((title, message)))

    def ask(_parent, title, message):
        live.dialogs.append((title, message))
        return live.answer

    monkeypatch.setattr(app_module, "ask_yes_no", ask)
    live.output = tmp_path / "out" / "speech.wav"
    app.output_file.set(str(live.output))
    app.engine.set(app_module.ENGINE_PIPER)

    def write(text):
        app._hide_text_placeholder()
        app.text.delete("1.0", "end")
        app.text.insert("1.0", text)
        app.last_selection_start_offset = None
        live.settle()

    live.write = write
    write("First sentence. Second sentence. Third sentence.")
    yield live
    live.service.gate.set()
    app.preview_stop_event.set()
    app.generation_cancel_event.set()
    for worker in (app.worker, app.preview_worker):
        if worker is not None:
            live.run_until(lambda worker=worker: not worker.is_alive())


def _finish(live):
    live.run_until(lambda: not live.app.worker.is_alive())
    live.settle()


def _finish_reading(live):
    live.run_until(lambda: not live.app.preview_worker.is_alive())
    live.settle()


def _log(live):
    live.app.flush_logs()
    return live.app.log.get("1.0", "end")


def _state(button):
    return str(button["state"])


# --- choosing where to save --------------------------------------------------


def _choose(monkeypatch, path):
    monkeypatch.setattr(app_module, "ask_save_file_top", lambda *_a, **_k: str(path) if path else "")


def test_choosing_an_output_file_does_not_mark_the_text_as_saved(window, monkeypatch, tmp_path):
    source = tmp_path / "other.txt"
    source.write_text("Another text.")
    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: str(source))
    _choose(monkeypatch, tmp_path / "chosen.wav")

    assert window.app.pick_output_file() is True
    window.answer = False
    window.app.load_text_file()

    assert [title for title, _message in window.dialogs] == ["Unsaved changes"]
    assert window.app.get_text_content().startswith("First sentence.")


def test_cancelling_save_as_does_nothing(window, monkeypatch):
    before = window.app.output_file.get()
    _choose(monkeypatch, None)
    window.app.save_audio_as()
    assert window.app.worker is None
    assert window.app.output_file.get() == before


def test_save_as_keeps_the_text_unsaved_and_creates_the_chosen_file(window, monkeypatch, tmp_path):
    _choose(monkeypatch, tmp_path / "chosen.wav")
    window.app.save_audio_as()
    _finish(window)
    assert (tmp_path / "chosen.wav").is_file()
    assert window.app._text_dirty


@pytest.mark.parametrize("remember", [True, False])
def test_output_folder_is_remembered_when_the_setting_asks_for_it(window, monkeypatch, tmp_path, remember):
    window.app.settings["general"]["auto_save_output_folder"] = remember
    before = window.app.settings["paths"]["output_folder"]
    _choose(monkeypatch, tmp_path / "albums" / "a.ogg")
    window.app.pick_output_file()
    saved = app_module.load_app_settings()["paths"]["output_folder"]
    assert (saved == str(tmp_path / "albums")) is remember
    assert (window.app.settings["paths"]["output_folder"] == before) is not remember


def test_output_folder_that_cannot_be_remembered_is_not_fatal(window, monkeypatch, tmp_path):
    def refuse(_settings):
        raise PermissionError("read-only")

    monkeypatch.setattr(app_module, "save_app_settings", refuse)
    _choose(monkeypatch, tmp_path / "albums" / "a.ogg")
    assert window.app.pick_output_file() is True
    assert "could not be remembered" in _log(window)


def test_reference_clip_is_filled_in_only_when_chosen(window, monkeypatch):
    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: "/clips/me.wav")
    window.app.pick_reference_wav()
    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: "")
    window.app.pick_reference_wav()
    assert window.app.speaker_wav.get() == "/clips/me.wav"


# --- generating --------------------------------------------------------------


def test_generation_never_replaces_audio_that_was_not_chosen(window):
    window.output.parent.mkdir()
    window.output.write_bytes(b"finished earlier")
    window.app.start_generation()
    _finish(window)

    created = window.output.with_name("speech-2.wav")
    assert window.output.read_bytes() == b"finished earlier"
    assert len(AudioSegment.from_wav(str(created))) == 3 * len(TONE) + 2 * app_module.PAUSE_MS
    assert window.app.generation_status.get() == f"Audio created: {created}"
    assert "speech.wav already exists and stays as it is" in _log(window)


def test_a_file_chosen_in_the_dialog_may_be_replaced_once(window, monkeypatch):
    window.output.parent.mkdir()
    window.output.write_bytes(b"old")
    _choose(monkeypatch, window.output)
    window.app.save_audio_as()
    _finish(window)
    replaced = window.output.read_bytes()
    assert replaced.startswith(b"RIFF")

    window.app.start_generation()
    _finish(window)
    assert window.output.read_bytes() == replaced
    assert window.output.with_name("speech-2.wav").is_file()


def test_permission_to_replace_does_not_carry_over_to_another_name(window, monkeypatch, tmp_path):
    _choose(monkeypatch, tmp_path / "agreed.wav")
    window.app.pick_output_file()
    window.output.parent.mkdir()
    window.output.write_bytes(b"old")
    window.app.output_file.set(str(window.output))
    window.app.start_generation()
    _finish(window)
    assert window.output.read_bytes() == b"old"


def test_generation_window_shows_progress_and_opens_the_result(window, monkeypatch):
    app, opened = window.app, []
    monkeypatch.setattr(app, "open_path_in_system", opened.append)
    window.service.gate.clear()
    app.start_generation()
    window.settle()
    assert _state(app.generation_open_file_button) == "disabled"
    app.start_generation()
    assert window.dialogs[-1][0] == "Busy"
    app.start_read_aloud()
    assert window.dialogs[-1][0] == "Busy"

    window.service.gate.set()
    _finish(window)
    assert app.generation_progress["value"] == 100
    app.generation_open_file_button.invoke()
    app.generation_open_folder_button.invoke()
    assert opened == [window.output, window.output.parent]
    app.close_generation_modal()
    assert app.generation_modal is None
    app.update_generation_progress(1, 2, "late message")
    app.finish_generation_modal(window.output)
    assert app.generation_status.get() == f"Audio created: {window.output}"


def test_cancelling_between_chunks_leaves_no_file(window):
    app = window.app
    app.cancel_generation()  # nothing is running: harmless
    window.service.gate.clear()
    app.start_generation()
    app.cancel_generation()
    assert "Cancelling" in app.generation_status.get()
    window.service.gate.set()
    _finish(window)
    assert "cancelled" in app.generation_status.get()
    assert not window.output.exists()
    app.open_generated_file()  # no result: does nothing


def test_cancelling_after_the_last_chunk_leaves_no_file(window):
    window.service.before_chunk = lambda index: index == 2 and window.app.generation_cancel_event.set()
    window.app.start_generation()
    _finish(window)
    assert "cancelled" in window.app.generation_status.get()
    assert not window.output.exists()


@pytest.mark.parametrize("practice", [False, True])
def test_cancelling_while_the_file_is_saved_reports_the_finished_file(window, monkeypatch, practice):
    if practice:
        window.app.activate_language_practice([("Olá", "Hello")], "pt", 0, speak=False)
    export = app_module.export_audio_with_fallback

    def export_then_cancel(*args, **kwargs):
        export(*args, **kwargs)
        window.app.generation_cancel_event.set()

    monkeypatch.setattr(app_module, "export_audio_with_fallback", export_then_cancel)
    window.app.start_generation()
    _finish(window)
    assert window.output.is_file()
    assert window.app.generation_status.get() == f"Audio created: {window.output}"


@pytest.mark.parametrize("practice", [False, True])
@pytest.mark.parametrize(
    ("error", "dialog"),
    [
        (RuntimeError("engine stopped"), None),
        (MissingDependencyError("piper-tts", "pip install piper-tts"), "Missing Dependency"),
        (MissingPiperVoiceError("xx_XX-voice"), "Missing Piper Voice"),
    ],
)
def test_generation_problems_are_shown_and_leave_no_file(window, error, dialog, practice):
    if practice:
        window.app.activate_language_practice([("Olá", "Hello")], "pt", 0, speak=False)
    window.service.error = error
    window.app.start_generation()
    _finish(window)
    assert window.app.generation_status.get() == f"Generation failed: {error}"
    assert not window.output.exists()
    titles = [w.title() for w in window.root.winfo_children() if w.winfo_class() == "Toplevel"]
    assert dialog is None or dialog in titles


@pytest.mark.parametrize("text", ["", "  \n"])
def test_empty_text_is_explained(window, text):
    window.write(text)
    window.app.start_generation()
    window.app.start_read_aloud()
    assert [title for title, _m in window.dialogs] == ["Missing text", "Missing text"]


def test_unusable_output_and_reference_are_explained(window):
    app = window.app
    app.output_file.set("")
    app.start_generation()
    app.output_file.set("speech.flac")
    app.start_generation()
    app.output_file.set(str(window.output))
    app.speaker_wav.set("/nowhere/me.wav")
    app.start_generation()
    assert [title for title, _m in window.dialogs] == ["Missing output", "Invalid output format", "Missing file"]
    assert app.worker is None


def test_pocket_requests_use_the_pocket_voice(window):
    window.app.language.set("en")
    window.app.engine.set(app_module.ENGINE_POCKET)
    window.app.pocket_voice.set("vera")
    assert window.app.collect_request().speaker_name == "vera"


# --- XTTS license ------------------------------------------------------------


def test_declining_the_xtts_license_starts_nothing(window, monkeypatch):
    monkeypatch.delenv("COQUI_TOS_AGREED", raising=False)
    window.service.engine = app_module.ENGINE_XTTS
    window.answer = False
    window.app.start_generation()
    window.app.start_read_aloud()
    window.app.activate_language_practice([("Olá", "Hello")], "pt", 0, speak=False)
    window.app.start_generation()
    window.app.start_read_aloud()
    assert [title for title, _m in window.dialogs] == ["XTTS License Confirmation"] * 4
    assert window.app.worker is None and window.app.preview_worker is None


def test_accepting_the_xtts_license_is_remembered(window, monkeypatch):
    monkeypatch.setenv("COQUI_TOS_AGREED", "")  # restored afterwards
    assert window.app.ensure_xtts_license_acceptance()
    assert app_module.load_app_settings()["general"]["xtts_license_accepted"] is True
    assert os.environ["COQUI_TOS_AGREED"] == "1"
    assert window.app.ensure_xtts_license_acceptance()
    window.app.settings["general"]["xtts_license_accepted"] = False
    assert window.app.ensure_xtts_license_acceptance()
    assert len(window.dialogs) == 1


# --- reading aloud -----------------------------------------------------------


def test_reading_starts_at_a_selection_from_the_very_first_character(window):
    window.app.text.tag_add("sel", "1.0", "end-1c")
    window.app.update_selection_cache()
    window.app.start_read_aloud()
    _finish_reading(window)
    assert window.service.requests[0][1] == 0


def test_reading_starts_at_the_selected_word_after_emoji(window, mixer):
    window.write("😀" * 20 + " Hello\nStart here please, then go on")
    window.app.text.tag_add("sel", "2.0", "2.5")
    window.app.update_selection_cache()
    window.app.text.tag_remove("sel", "1.0", "end")  # the remembered selection is enough
    window.app.start_read_aloud()
    _finish_reading(window)
    offset = window.service.requests[0][1]
    assert window.app.get_text_content()[offset:].startswith("Start here")
    window.app.update_selection_cache()
    assert window.app.last_selection_start_offset is None


def test_reading_plays_every_chunk_and_tidies_up(window, mixer, tmp_path):
    window.app.start_read_aloud()
    assert _state(window.app.stop_playback_button) == "normal"
    _finish_reading(window)
    assert len(mixer.started) == 3
    assert not window.app.player.is_active()
    for button in ("pause_playback_button", "resume_playback_button", "stop_playback_button"):
        assert _state(getattr(window.app, button)) == "disabled"
    assert not window.app.text.tag_ranges(app_module.READ_ALOUD_LINE_TAG)
    window.run_until(lambda: not list((tmp_path / "preview").glob("*.wav")))


def test_pausing_while_the_next_chunk_is_prepared_holds_until_resumed(window, mixer):
    app = window.app
    app.start_read_aloud()
    window.run_until(lambda: len(mixer.started) == 1)
    window.service.gate.clear()
    window.run_until(lambda: not app.player._active)

    app.toggle_playback_pause()
    assert _state(app.resume_playback_button) == "normal"
    played = len(mixer.started)
    window.service.gate.set()
    waited = time.monotonic() + 0.4
    window.run_until(lambda: time.monotonic() > waited)
    assert len(mixer.started) == played
    assert app.playback_toggle_label.get() == "Resume"
    assert _state(app.pause_playback_button) == "disabled"

    app.toggle_playback_pause()
    _finish_reading(window)
    assert len(mixer.started) == 3


def test_a_paused_reading_ends_when_a_voice_preview_takes_over(window, mixer):
    app = window.app
    app.start_read_aloud()
    window.run_until(lambda: len(mixer.started) == 1)
    window.service.gate.clear()
    window.run_until(lambda: not app.player._active)
    app.pause_playback()
    played = len(mixer.started)
    app.player.stop(quiet=True)  # what the voice previews call before they play
    window.service.gate.set()
    _finish_reading(window)
    assert len(mixer.started) == played


def test_text_without_words_is_skipped_and_reading_continues(window, mixer):
    window.write("... ... ... ... ... ... Then some words.")
    window.app.start_read_aloud()
    _finish_reading(window)
    assert mixer.started and window.dialogs == []

    mixer.started.clear()
    window.write("... ...")
    window.app.start_read_aloud()
    _finish_reading(window)
    assert mixer.started == [] and window.dialogs == []
    assert "nothing to read aloud" in _log(window)


@pytest.mark.parametrize("practice", [False, True])
def test_stopping_ends_the_reading(window, mixer, practice):
    if practice:
        window.app.activate_language_practice([("Olá", "Hello")] * 3, "pt", 2000, speak=False)
    mixer.seconds = 30
    window.app.start_read_aloud()
    window.run_until(lambda: mixer.started)
    window.app.stop_playback()
    assert _state(window.app.stop_playback_button) == "disabled"
    _finish_reading(window)
    assert len(mixer.started) == 1


def test_clicking_a_word_while_reading_jumps_there(window, mixer):
    app = window.app
    app.on_text_click(types.SimpleNamespace(x=2, y=2))  # not reading: only moves the cursor
    assert app.preview_worker is None

    mixer.seconds = 30
    app.start_read_aloud()
    window.run_until(lambda: mixer.started)
    first = app.preview_worker
    app.last_selection_start_offset = None
    app.update_selection_cache()  # ignored while reading
    x, y, _width, height = app.text.bbox("1.20")
    app.on_text_click(types.SimpleNamespace(x=x + 1, y=y + height // 2))
    window.run_until(lambda: len(mixer.started) == 2)
    assert app.preview_worker is not first
    assert app.get_text_content()[window.service.requests[-1][1]:].startswith("Second")
    window.run_until(lambda: not first.is_alive())
    assert app.player.is_active()  # the finished first job left the new one alone

    window.write("")
    app.on_text_click(types.SimpleNamespace(x=2, y=2))  # nothing to jump to
    app.stop_playback()


@pytest.mark.parametrize("practice", [False, True])
@pytest.mark.parametrize(
    ("error", "dialog"),
    [
        (RuntimeError("engine stopped"), None),
        (MissingDependencyError("pygame", "pip install pygame"), "Missing Dependency"),
        (MissingPiperVoiceError("xx_XX-voice"), "Missing Piper Voice"),
    ],
)
def test_reading_problems_are_shown_and_release_the_controls(window, error, dialog, practice):
    if practice:
        window.app.activate_language_practice([("Olá", "Hello")], "pt", 0, speak=False)
    window.service.error = error
    window.app.start_read_aloud()
    _finish_reading(window)
    titles = [w.title() for w in window.root.winfo_children() if w.winfo_class() == "Toplevel"]
    if dialog:
        assert dialog in titles
    else:
        assert window.dialogs == [("Read aloud failed", "engine stopped")]
    assert not window.app.player.is_active()


def test_locked_preview_files_are_tried_again(window, monkeypatch, tmp_path):
    preview = tmp_path / "read-aloud-preview-1.wav"
    preview.write_bytes(b"x")
    unlink, attempts = Path.unlink, []

    def locked_once(self, missing_ok=False):
        attempts.append(self)
        if len(attempts) == 1:
            raise PermissionError("in use")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked_once)
    window.app.cleanup_preview_files([preview])
    assert preview.exists()
    window.run_until(lambda: not preview.exists())


# --- bilingual practice ------------------------------------------------------


def test_practice_reads_both_languages_in_order(window, mixer):
    window.app.activate_language_practice(
        [("Olá", "Hello"), ("Adeus", "Bye")], "pt", 50, repeat_target_sentence=True, speak=True
    )
    window.run_until(lambda: window.app.preview_worker is not None)
    _finish_reading(window)
    spoken = [(request.language, request.text) for request, _start in window.service.requests]
    assert spoken == [("pt", "Olá"), ("pt", "Olá"), ("en", "Hello"), ("pt", "Adeus"), ("pt", "Adeus"), ("en", "Bye")]
    assert len(mixer.started) == 6


def test_practice_starts_at_the_selected_line_and_can_skip_translations(window):
    app = window.app
    app.activate_language_practice([("Olá", "Hello"), ("Adeus", "Bye")], "pt", 50, speak=False)
    app.read_translations.set(False)
    app.text.tag_add("sel", "4.0", "4.3")
    app.start_read_aloud()
    _finish_reading(window)
    assert [request.text for request, _start in window.service.requests] == ["Adeus"]


def test_practice_export_joins_every_line_with_its_pauses(window):
    window.app.activate_language_practice(
        [("Uma frase bem comprida para dividir", "Hello"), ("Adeus", "Bye")], "pt", 500, speak=False
    )
    window.app.start_generation()
    _finish(window)
    parts = len(chunk_text_with_offsets("Uma frase bem comprida para dividir", 20))
    assert parts > 1
    # Between the parts of line one, after line one, after its pair, and after "Adeus".
    pauses = (parts - 1) * app_module.PAUSE_MS + app_module.PAUSE_MS + 500 + app_module.PAUSE_MS
    expected = (parts + 3) * len(TONE) + pauses
    assert len(AudioSegment.from_wav(str(window.output))) == pytest.approx(expected, abs=5)


@pytest.mark.parametrize("cancel_at", [0, 1])
def test_practice_export_can_be_cancelled(window, cancel_at):
    lines = [("Olá", "Hello")] if cancel_at == 0 else [("Olá", "")]
    window.app.activate_language_practice(lines, "pt", 0, speak=False)
    if cancel_at == 0:
        window.service.before_chunk = lambda _index: window.app.generation_cancel_event.set()
    else:
        request_audio = window.service.iter_segments

        def cancel_after_last(request, start_offset=0):
            yield from request_audio(request, start_offset)
            window.app.generation_cancel_event.set()

        window.service.iter_segments = cancel_after_last
    window.app.start_generation()
    _finish(window)
    assert not window.output.exists()
    assert "cancelled" in window.app.generation_status.get()


def test_practice_without_lines_to_speak_is_explained(window, monkeypatch):
    window.app.activate_language_practice([("Olá", "Hello")], "pt", 0, speak=False)
    monkeypatch.setattr(window.app, "practice_speech_items", lambda *_args: [])
    window.app.start_generation()
    window.app.start_read_aloud()
    assert [title for title, _m in window.dialogs] == ["No speech content"] * 2


def test_practice_falls_back_to_a_voice_that_speaks_english(window):
    app = window.app
    app.piper_voice_options = {"Portuguese": {"code": "pt_PT-voice-medium"}}
    app.activate_language_practice([("Olá", "Hello")], "pt", 0, speak=False)
    app.engine.set(app_module.ENGINE_PIPER)
    base = app.collect_request()
    portuguese, english = [request for _item, request in app.practice_requests(base)]
    assert (portuguese.engine, english.engine) == (app_module.ENGINE_PIPER, app_module.ENGINE_AUTO)
    assert "available English voice" in _log(window)

    app.engine.set(app_module.ENGINE_POCKET)
    _portuguese, english = [request for _item, request in app.practice_requests(app.collect_request())]
    assert english.speaker_name == app_module.pocket_default_voice("en")


# --- text files, windows and links -------------------------------------------


def test_loading_text_understands_older_encodings_and_explains_failures(window, monkeypatch, tmp_path):
    older = tmp_path / "older.txt"
    older.write_bytes("Café".encode("cp1252"))
    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: str(older))
    window.app.load_text_file()
    assert window.app.get_text_content() == "Café"
    assert "CP1252" in _log(window)

    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: str(tmp_path / "gone.txt"))
    window.app.load_text_file()
    assert window.dialogs[-1][0] == "File not opened"
    assert window.app.get_text_content() == "Café"

    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: "")
    window.app.load_text_file()
    assert window.app.get_text_content() == "Café"


@pytest.mark.parametrize(("platform", "opener"), [("darwin", "open"), ("linux", "xdg-open")])
def test_results_open_in_the_system_viewer(window, monkeypatch, platform, opener):
    commands = []
    monkeypatch.setattr(app_module.sys, "platform", platform)
    monkeypatch.setattr(app_module.subprocess, "Popen", commands.append)
    window.app.open_path_in_system(Path("/music/a.mp3"))
    assert commands == [[opener, "/music/a.mp3"]]


def test_results_open_on_windows(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app_module.sys, "platform", "win32")
    monkeypatch.setattr(app_module.os, "startfile", opened.append, raising=False)
    window.app.open_path_in_system(Path("a.mp3"))
    assert opened == ["a.mp3"]


@pytest.mark.parametrize(
    ("opener", "attribute"),
    [("open_voice_wizard", "voice_wizard"), ("open_document_wizard", "doc_wizard"),
     ("open_language_learning", "lang_learning_wizard"), ("open_dubbing_wizard", "dub_wizard")],
)
def test_each_wizard_opens_once_and_reopens_after_closing(window, monkeypatch, opener, attribute):
    import tkinter

    import dubbing.ui_wizard

    class Wizard:
        def __init__(self, app):
            self.window = tkinter.Toplevel(app.root)
            self.source_lang = self.target_lang = tkinter.StringVar(app.root, "English")

    for module, name in ((app_module, "PiperVoiceWizard"), (app_module, "DocumentToAudioWizard"),
                         (app_module, "LanguageLearningWizard"), (dubbing.ui_wizard, "DubbingWizard")):
        monkeypatch.setattr(module, name, Wizard)
    getattr(window.app, opener)()
    first = getattr(window.app, attribute)
    getattr(window.app, opener)()
    assert getattr(window.app, attribute) is first
    first.window.destroy()
    getattr(window.app, opener)()
    assert getattr(window.app, attribute) is not first


def test_missing_dubbing_module_is_explained(window, monkeypatch):
    monkeypatch.setitem(sys.modules, "dubbing.ui_wizard", None)
    window.app.open_dubbing_wizard()
    assert window.dialogs[-1][0] == "Dubbing Studio unavailable"
    window.app.show_dubbing_guide()
    assert window.dialogs[-1][0] == "Dubbing Guide"


def test_ctrl_a_selects_all_text(window):
    text = window.app.text
    text.mark_set("insert", "1.5")
    text.focus_force()
    window.settle()
    text.event_generate("<Control-a>")
    window.settle()
    assert text.get("sel.first", "sel.last").startswith(window.app.get_text_content())


def test_playback_buttons_report_problems_in_the_log(window, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("no sound device")

    for name in ("pause", "resume", "stop"):
        monkeypatch.setattr(window.app.player, name, fail)
    window.app.pause_playback()
    window.app.resume_playback()
    window.app.stop_playback()
    assert _log(window).count("no sound device") == 3


# --- the player on its own ---------------------------------------------------


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.wav"
    TONE.export(path, format="wav").close()
    return path


def test_a_file_that_cannot_be_played_leaves_the_player_idle(mixer, tmp_path):
    empty = tmp_path / "empty.wav"
    AudioSegment.silent(duration=0).export(empty, format="wav").close()
    player = AudioPlayer(lambda _message: None)
    with pytest.raises(ValueError):
        player.play_blocking(empty, threading.Event())
    assert not player.is_active()


def test_a_stopped_job_never_touches_the_playback_that_replaced_it(mixer, clip):
    mixer.seconds = 5
    player = AudioPlayer(lambda _message: None)
    old_stop, new_stop = threading.Event(), threading.Event()
    old = threading.Thread(target=player.play_blocking, args=(clip, old_stop))
    old.start()
    deadline = time.monotonic() + 5
    while not mixer.started and time.monotonic() < deadline:
        time.sleep(0.005)
    with player._lock:  # the new job starts before the old one notices it was stopped
        old_stop.set()
        player.begin_session(new_stop)
        player.play(clip)
    old.join(timeout=5)
    player.end_session(old_stop)
    assert mixer.stops == 0 and mixer.get_busy()
    assert player.is_active()
    player.play_blocking(clip, old_stop)  # a late start of the old job is ignored too
    assert len(mixer.started) == 2


def test_stop_reports_only_when_something_was_playing(mixer, clip):
    messages = []
    player = AudioPlayer(messages.append)
    player.stop()
    assert messages == []
    reading = threading.Event()
    player.begin_session(reading)
    player.pause()
    player.resume()
    player.play(clip)
    player.pause()
    assert player.is_paused() and mixer.held
    player.resume()
    assert not mixer.held
    player.stop()
    assert messages[-1] == "Playback stopped."
    assert reading.is_set()
    assert not player.is_active() and not player.is_paused()
