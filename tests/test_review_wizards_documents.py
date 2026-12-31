"""Document converter on real windows: file names, batch handling, stopping, seeding, layout."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from pydub import AudioSegment

import app as app_module
from app import DocumentExtractor


class FakeEngine:
    """Speaks instantly; ``gate`` holds it before each chunk, ``fail_on`` breaks matching text."""

    def __init__(self):
        self.requests = []
        self.gate = threading.Event()
        self.gate.set()
        self.fail_on = {}

    def iter_segments(self, request, start_offset=0):
        for chunk in app_module.chunk_text_with_offsets(request.text, start_offset=start_offset):
            self.requests.append(request)
            self.gate.wait(10)
            for text, error in self.fail_on.items():
                if text in chunk.text:
                    raise error
            yield chunk, AudioSegment.silent(duration=20)


@pytest.fixture
def docs(real_app, tmp_path, monkeypatch):
    real_app.engine = FakeEngine()
    monkeypatch.setattr(real_app.app, "service", real_app.engine)
    texts = {}

    def extract(path, **_kwargs):
        if isinstance(texts[path], Exception):
            raise texts[path]
        return texts[path]

    monkeypatch.setattr(DocumentExtractor, "extract_text", staticmethod(extract))
    real_app.app.open_document_wizard()
    wizard = real_app.wizard = real_app.app.doc_wizard
    real_app.out = tmp_path / "out"

    def load(**documents):
        wizard._clear_all()
        for name, text in documents.items():
            add(name.replace("_", "."), text)

    def add(name, text):
        path = tmp_path / "in" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        texts[path] = text
        wizard.documents.append(path)
        wizard._refresh_tree()
        return path

    def convert():
        wizard._start_processing()
        real_app.run_until(lambda: not wizard._processing)

    def files():
        return sorted(path.name for path in real_app.out.iterdir())

    real_app.load, real_app.add, real_app.convert, real_app.files = load, add, convert, files
    wizard.output_folder.set(str(real_app.out))
    wizard.output_format.set("WAV")
    return real_app


def statuses(wizard):
    return {path.name: status for path, status in wizard.doc_status.items()}


def start_state(wizard):
    return str(wizard.start_button.cget("state"))


def test_same_named_documents_each_keep_their_audio(docs):
    docs.add("one/book.docx", "First.")
    docs.add("two/book.docx", "Second.")
    docs.add("book.pdf", "Third.")
    docs.convert()
    assert docs.files() == ["book-2.wav", "book-3.wav", "book.wav"]
    docs.convert()
    assert len(docs.files()) == 6, "an earlier run is never replaced"


def test_chapters_with_the_same_title_each_keep_their_audio(docs, monkeypatch):
    monkeypatch.setattr(
        DocumentExtractor, "extract_chapters",
        staticmethod(lambda *_a, **_k: [("Introduction", "one " * 40), ("", " "), ("Introduction", "two " * 40)]),
    )
    docs.load(a_docx="ignored")
    docs.wizard.split_chapters.set(True)
    docs.convert()
    assert docs.files() == ["a__01_Introduction.wav", "a__02_Introduction.wav"]
    assert statuses(docs.wizard) == {"a.docx": "Done"}


def test_stop_during_synthesis_allows_a_new_start(docs):
    docs.load(a_docx="Hello there. " * 100, b_docx="Never reached.")
    docs.engine.gate.clear()
    docs.wizard._start_processing()
    docs.run_until(lambda: docs.engine.requests)
    assert start_state(docs.wizard) == "disabled"
    assert str(docs.wizard.stop_button.cget("state")) == "normal"
    docs.wizard._stop_processing()
    docs.engine.gate.set()
    docs.run_until(lambda: not docs.wizard._processing)

    assert start_state(docs.wizard) == "normal"
    assert docs.wizard.phase_text.get() == "Stopped." and docs.wizard.overall_text.get() == "Stopped"
    assert statuses(docs.wizard)["a.docx"] == "Stopped"
    assert docs.files() == []


@pytest.mark.parametrize("merge", [False, True])
def test_stop_during_extraction_and_merge(docs, monkeypatch, merge):
    docs.load(a_docx="Hello there. " * 100)
    docs.wizard.merge_files.set(merge)
    docs.engine.gate.clear()
    docs.wizard._start_processing()
    docs.run_until(lambda: docs.engine.requests)
    docs.wizard._stop_processing()
    docs.engine.gate.set()
    docs.run_until(lambda: not docs.wizard._processing)
    assert docs.wizard.phase_text.get() == "Stopped."

    def stop_while_reading(_path, **_kwargs):
        docs.wizard.stop_event.set()
        return "text"

    monkeypatch.setattr(DocumentExtractor, "extract_text", staticmethod(stop_while_reading))
    docs.wizard._start_processing()
    docs.run_until(lambda: not docs.wizard._processing)
    assert docs.wizard.phase_text.get() == "Stopped." and start_state(docs.wizard) == "normal"


def test_start_is_available_even_if_the_worker_has_not_exited_yet(docs):
    docs.load(a_docx="Hello.")

    class LingeringWorker:
        @staticmethod
        def is_alive():
            return True

    docs.wizard.worker = LingeringWorker()
    docs.wizard._set_buttons_state(processing=True)
    docs.wizard._finish(None)
    docs.run_until(lambda: not docs.wizard._processing)
    assert start_state(docs.wizard) == "normal"


def test_chapter_choice_after_a_run_keeps_start_available(docs):
    docs.load(a_docx="Hello.")
    docs.convert()
    docs.wizard.split_chapters_check.invoke()
    assert start_state(docs.wizard) == "normal"
    assert statuses(docs.wizard) == {"a.docx": "Ready"}
    assert str(docs.wizard.chapter_level_box.cget("state")) == "readonly"


def test_chapter_choice_during_a_run_does_not_disturb_it(docs):
    docs.load(a_docx="Hello.", b_docx="World.")
    docs.engine.gate.clear()
    docs.wizard._start_processing()
    docs.run_until(lambda: docs.engine.requests)
    docs.wizard.split_chapters_check.invoke()
    docs.engine.gate.set()
    docs.run_until(lambda: not docs.wizard._processing)
    assert docs.files() == ["a.wav", "b.wav"]


def test_problem_documents_do_not_end_the_batch(docs):
    docs.engine.fail_on = {"broken": RuntimeError("engine hiccup")}
    docs.load(
        a_docx="Hello.", scan_pdf="  ", bad_pdf=ValueError("damaged file"), c_docx="broken", d_docx="World."
    )
    docs.convert()
    assert docs.files() == ["a.wav", "d.wav"]
    result = statuses(docs.wizard)
    assert result["a.docx"] == result["d.docx"] == "Done"
    assert "no readable text" in result["scan.pdf"]
    assert "damaged file" in result["bad.pdf"] and "engine hiccup" in result["c.docx"]
    assert docs.wizard.phase_text.get().startswith("2 converted, 3 could not be converted.")
    assert docs.wizard.overall_text.get() == "Finished with problems"


def test_nothing_converted_is_reported_as_a_failure(docs, monkeypatch):
    docs.load(scan_pdf="")
    docs.convert()
    assert "No readable text" in docs.wizard.phase_text.get()
    assert docs.wizard.overall_text.get() == "Failed"

    docs.engine.fail_on = {"broken": RuntimeError("engine hiccup")}
    docs.load(a_docx="broken")
    docs.convert()
    assert docs.wizard.phase_text.get() == "Error: engine hiccup"

    monkeypatch.setattr(DocumentExtractor, "extract_chapters", staticmethod(lambda *_a, **_k: []))
    docs.wizard.split_chapters.set(True)
    docs.convert()
    assert "no readable text" in statuses(docs.wizard)["a.docx"]


def test_missing_engine_ends_the_batch_at_once(docs):
    docs.engine.fail_on = {".": app_module.MissingPiperVoiceError("xx")}
    docs.load(a_docx="One.", b_docx="Two.")
    docs.convert()
    assert len(docs.engine.requests) == 1
    assert docs.wizard.phase_text.get().startswith("Error:") and start_state(docs.wizard) == "normal"


def test_merged_output_skips_unreadable_documents_and_says_so(docs):
    docs.load(a_docx="One.", scan_pdf="", b_docx="Two.")
    docs.wizard.merge_files.set(True)
    docs.convert()
    (name,) = docs.files()
    assert name.startswith("merged_")
    assert statuses(docs.wizard)["b.docx"] == "Done"
    assert docs.wizard.phase_text.get().startswith("2 converted, 1 could not")


def test_oversized_merge_falls_back_to_single_files(docs, monkeypatch):
    messages = []
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda title, text, **_k: messages.append(title))
    monkeypatch.setattr(app_module, "MAX_MERGE_CHUNKS", 1)
    docs.load(a_docx="One.", b_docx="Two.")
    docs.wizard.merge_files.set(True)
    docs.convert()
    assert docs.files() == ["a.wav", "b.wav"] and messages == ["Merge too large"]


@pytest.mark.parametrize("accepted", [False, True])
def test_xtts_licence_is_asked_before_converting(docs, monkeypatch, accepted):
    asked = []
    monkeypatch.setattr(docs.app, "ensure_xtts_license_acceptance", lambda: asked.append(True) or accepted)
    docs.load(a_docx="Hello.")
    docs.wizard.wizard_engine.set(app_module.ENGINE_XTTS)
    docs.convert()
    assert asked == [True]
    assert bool(docs.engine.requests) is accepted


def test_newly_chosen_folder_is_the_one_used(docs, monkeypatch, tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder")
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    monkeypatch.setattr(app_module.filedialog, "askdirectory", lambda **_k: str(docs.out))
    docs.load(a_docx="Hello.")
    docs.wizard.output_folder.set(str(blocked))
    docs.convert()
    assert docs.files() == ["a.wav"]


def test_unusable_folder_can_be_declined(docs, monkeypatch, tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder")
    docs.load(a_docx="Hello.")
    docs.wizard.output_folder.set(str(blocked))
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: False)
    docs.wizard._start_processing()
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    monkeypatch.setattr(app_module.filedialog, "askdirectory", lambda **_k: "")  # picker cancelled
    docs.wizard._start_processing()
    errors = []
    monkeypatch.setattr(app_module.messagebox, "showerror", lambda title, text, **_k: errors.append(title))
    docs.wizard.output_folder.set("  ")
    docs.wizard._start_processing()
    assert errors == ["Output folder needed"]
    assert docs.engine.requests == [] and not docs.wizard._processing


def test_start_explains_what_is_missing(docs, monkeypatch):
    shown = []
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda title, text, **_k: shown.append(title))
    monkeypatch.setattr(app_module.messagebox, "showerror", lambda title, text, **_k: shown.append(title))
    docs.wizard._start_processing()
    docs.load(a_docx="Hello.")
    docs.wizard.from_page.set("x")
    docs.wizard._start_processing()
    assert shown == ["No documents", "Invalid page range"]


def test_page_range_conversion_is_confirmed_and_remembered(docs, monkeypatch):
    questions = []
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda title, text, **_k: questions.append(title))
    docs.load(a_docx="Hello.")
    docs.wizard.from_page.set("2")
    docs.wizard._start_processing()
    assert questions == ["Page range conversion"] and not docs.wizard._processing
    docs.wizard.skip_page_range_conversion_warning.set(True)
    docs.convert()
    assert len(questions) == 1 and docs.files() == ["a.wav"]
    assert docs.app.settings["document_conversion"]["skip_page_range_conversion_warning"] is True


def test_closing_during_a_run_is_immediate_and_quiet(docs, monkeypatch):
    docs.load(a_docx="Hello there. " * 100)
    docs.engine.gate.clear()
    docs.wizard._start_processing()
    docs.run_until(lambda: docs.engine.requests)
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: False)
    docs.wizard._on_close()
    assert docs.wizard.window.winfo_exists()

    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    started = time.monotonic()
    docs.wizard._on_close()  # the engine is still blocked, so waiting for it would freeze the app
    assert time.monotonic() - started < 0.9
    assert docs.wizard.worker.is_alive() and not docs.wizard.window.winfo_exists()
    docs.engine.gate.set()
    docs.run_until(lambda: not docs.wizard.worker.is_alive())
    docs.settle()  # late updates must not raise; the fixture checks callback errors
    assert docs.files() == []


def test_escape_closes_an_idle_window(docs):
    docs.wizard.window.focus_force()
    docs.settle()
    docs.wizard.window.event_generate("<Escape>")
    docs.settle()
    assert not docs.wizard.window.winfo_exists()


def test_pause_and_resume(docs):
    docs.wizard._toggle_pause()
    assert not docs.wizard.pause_event.is_set() and docs.wizard.pause_button_text.get() == "Resume"
    docs.wizard._toggle_pause()
    assert docs.wizard.pause_event.is_set() and docs.wizard.pause_button_text.get() == "Pause"


def test_saved_audio_settings_and_speed_are_the_starting_point(docs, tmp_path):
    docs.app.settings["audio"].update(default_format="OGG", ogg_quality="Low (q1)", mp3_quality="320 kbps")
    docs.app.settings["paths"]["output_folder"] = str(tmp_path / "mine")
    docs.app.speed.set(1.6)
    wizard = app_module.DocumentToAudioWizard(docs.app)
    assert (wizard.output_format.get(), wizard.quality_preset.get()) == ("OGG", "Low (q1)")
    assert "Low (q1)" in wizard.quality_box.cget("values")
    assert Path(wizard.output_folder.get()) == (tmp_path / "mine").resolve()
    assert wizard.wizard_speed_label.cget("text") == "Speed: 1.6x"
    wizard.output_format.set("WAV")
    assert str(wizard.quality_box.cget("state")) == "disabled"
    wizard.output_format.set("MP3")
    assert wizard.quality_preset.get() == "320 kbps", "switching back must not drop to the lowest quality"


def test_unknown_saved_audio_settings_fall_back(docs):
    docs.app.settings["audio"].update(default_format="AIFF", mp3_quality="odd")
    wizard = app_module.DocumentToAudioWizard(docs.app)
    assert (wizard.output_format.get(), wizard.quality_preset.get()) == ("MP3", "64 kbps")


@pytest.mark.parametrize("output_format", ["MP3", "OGG"])
def test_quality_choice_reaches_the_export(docs, monkeypatch, output_format):
    exports = []
    monkeypatch.setattr(app_module, "export_audio_segment", lambda _audio, path, **kw: exports.append((path, kw)))
    docs.load(a_docx="One sentence. Another one.")
    docs.wizard.output_format.set(output_format)
    docs.wizard.repeat_sentences.set(True)
    docs.convert()
    ((path, options),) = exports
    assert path.suffix == f".{output_format.lower()}"
    assert (options["bitrate"] == "64k") if output_format == "MP3" else options["quality_params"]


def test_language_drives_engines_and_voice_control(docs):
    wizard = docs.wizard
    wizard.wizard_language_display.set("English")
    wizard.wizard_engine.set(app_module.ENGINE_POCKET)
    wizard.wizard_language_display.set("German")
    assert wizard.wizard_pocket_voice.get() == app_module.pocket_default_voice("de")
    assert wizard.wizard_pocket_voice_box.winfo_manager() and not wizard.wizard_piper_voice_box.winfo_manager()
    wizard.wizard_language_display.set("Hungarian")  # Pocket cannot speak it
    assert wizard.wizard_engine.get() == app_module.ENGINE_AUTO
    assert wizard.wizard_voice_label.get() == "Piper voice"
    wizard.wizard_language_display.set("English")
    assert app_module.piper_language_of_code(
        docs.app.piper_voice_options[wizard.wizard_piper_voice_label.get()]["code"]
    ) == "en"


@pytest.mark.parametrize("engine", [app_module.ENGINE_POCKET, app_module.ENGINE_XTTS])
def test_preview_uses_the_converter_choices(docs, monkeypatch, engine):
    previews = []
    monkeypatch.setattr(docs.app, "toggle_voice_preview", lambda request, _button: previews.append(request))
    docs.wizard.wizard_language_display.set("English")
    docs.wizard.wizard_engine.set(engine)
    docs.wizard.preview_selected_voice()
    expected = docs.wizard.wizard_pocket_voice if engine == app_module.ENGINE_POCKET else docs.wizard.wizard_speaker_name
    assert previews[0].engine == engine and previews[0].speaker_name == expected.get()


def test_adding_and_removing_documents(docs, monkeypatch, tmp_path):
    good, bad = tmp_path / "a.docx", tmp_path / "b.xyz"
    messages = []
    monkeypatch.setattr(app_module.filedialog, "askopenfilenames", lambda **_k: (str(good), str(bad)))
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda title, text, **_k: messages.append(text))
    docs.wizard._add_documents()
    assert docs.wizard.documents == [good] and "b.xyz" in messages[0]
    docs.wizard.tree.selection_set(str(good))
    docs.wizard._remove_selected()
    assert docs.wizard.documents == [] and start_state(docs.wizard) == "disabled"


def test_reference_recording_picker(docs, monkeypatch):
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **_k: "/voice.wav")
    docs.wizard._pick_wizard_reference_wav()
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **_k: "")
    docs.wizard._pick_wizard_reference_wav()
    assert docs.wizard.wizard_speaker_wav.get() == "/voice.wav"


@pytest.mark.parametrize("smallest", [False, True])
def test_everything_fits_and_the_list_takes_spare_height(docs, smallest):
    wizard = docs.wizard
    size = "{}x{}".format(*wizard.window.minsize()) if smallest else "1040x840"
    wizard._rebuild_styles()
    wizard.window.geometry(size)
    docs.settle()
    docs_frame = wizard.tree.master
    assert wizard.tree.winfo_y() + wizard.tree.winfo_height() <= docs_frame.winfo_height(), "list is cut off"
    assert wizard.tree.winfo_height() >= 60
    bottom = wizard.file_bar.winfo_rooty() + wizard.file_bar.winfo_height()
    assert bottom <= wizard.window.winfo_rooty() + wizard.window.winfo_height()
    header = wizard.start_button.master.master
    title = header.winfo_children()[0]
    assert title.winfo_width() >= title.winfo_reqwidth()
    before = wizard.tree.winfo_height()
    wizard.window.geometry(f"{size.split('x')[0]}x{int(size.split('x')[1]) + 50}")
    docs.settle()
    assert wizard.tree.winfo_height() == before + 50


def test_start_button_relies_on_text_alone(docs):
    assert not docs.wizard.start_button.cget("image")
