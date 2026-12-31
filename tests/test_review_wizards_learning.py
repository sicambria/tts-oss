"""Language Learning wizard on real windows, with a small stand-in for the companion library."""

from __future__ import annotations

import sys
import threading
import time
from types import ModuleType
from types import SimpleNamespace

import pytest

import app as app_module
from app import LanguageLearningAvailability
from app import LanguageLearningWizard


@pytest.fixture
def learning(real_app, tmp_path, monkeypatch):
    calls = []
    result = [SimpleNamespace(words=["Olá", "mundo"])]
    gate = threading.Event()
    gate.set()

    class Generator:
        def __init__(self, _words, **options):
            calls.append(options)

        def generate(self, count):
            calls[-1]["count"] = count
            gate.wait(10)
            if isinstance(result[0], Exception):
                raise result[0]
            return result if result[0] else []

        def generate_batch(self, count, template, role, words, seed):
            calls[-1].update(count=count, template=template.id, role=role, words=words)
            return result

    generator = ModuleType("language_practice.generator")
    generator.Generator = Generator
    monkeypatch.setitem(sys.modules, "language_practice", ModuleType("language_practice"))
    monkeypatch.setitem(sys.modules, "language_practice.generator", generator)
    for code, templates in {"pt": ["T1", "T2"], "es": ["T2"]}.items():
        module = ModuleType(f"language_practice.languages.{code}")
        module.TEMPLATES = [SimpleNamespace(id=name) for name in templates]
        module.parse_wordlist = lambda _path: []
        module.enrich_words = lambda words: words
        module.build_en_dict = lambda _words: {}
        module.translate = lambda _words, _dictionary: "Hello world"
        monkeypatch.setitem(sys.modules, module.__name__, module)
    ready = LanguageLearningAvailability(True, "Ready", tmp_path)
    monkeypatch.setattr(app_module, "language_learning_availability", lambda: ready)

    def open_wizard():
        real_app.app.lang_learning_wizard = None
        real_app.app.open_language_learning()
        real_app.settle()
        return real_app.app.lang_learning_wizard

    real_app.open_wizard, real_app.calls, real_app.result, real_app.gate = open_wizard, calls, result, gate
    return real_app


def errors(monkeypatch):
    shown = []
    monkeypatch.setattr(app_module.messagebox, "showerror", lambda title, text, **_k: shown.append(text))
    return shown


def write(live, text):
    live.app.text.focus_force()  # clears the hint, as clicking into the editor does
    live.settle()
    live.app.text.delete("1.0", "end")
    live.app.text.insert("1.0", text)
    live.settle()


def test_saved_values_return_and_are_shown_as_custom(learning):
    wizard = learning.open_wizard()
    assert wizard.preset_var.get() == "A2"
    wizard.count_var.set("40")
    assert wizard.preset_var.get() == "Custom"
    wizard._save_preset()
    wizard._on_close()
    again = learning.open_wizard()
    assert (again.count_var.get(), again.preset_var.get()) == ("40", "Custom")


def test_values_edited_under_a_named_preset_are_not_overwritten(learning):
    learning.app.settings["language_learning"].update(preset="A2", count=50)
    wizard = learning.open_wizard()
    assert (wizard.count_var.get(), wizard.preset_var.get()) == ("50", "Custom")


def test_choosing_a_preset_fills_every_value(learning):
    wizard = learning.open_wizard()
    wizard.preset_var.set("B2")
    assert wizard.preset_var.get() == "B2"
    assert [v.get() for v in (wizard.level_var, wizard.count_var, wizard.max_length_var, wizard.plural_percent_var)] == [
        "3", "25", "120", "50",
    ]


def test_unfinished_number_never_traps_someone_in_the_window(learning):
    wizard = learning.open_wizard()
    wizard.count_var.set("")
    wizard._on_close()
    assert not wizard.window.winfo_exists()
    assert learning.app.settings["language_learning"]["count"] == 15


@pytest.mark.parametrize(
    ("field", "value", "label"),
    [("count_var", "", "Count"), ("count_var", "0", "Count"), ("seed_var", "-", "Seed"), ("top_n_var", "-3", "Top N"),
     ("plural_percent_var", "101", "Plural"), ("pair_pause_var", "-1", "Pause"), ("max_length_var", "", "Max words")],
)
def test_number_problems_are_explained_by_name(learning, monkeypatch, field, value, label):
    shown = errors(monkeypatch)
    wizard = learning.open_wizard()
    getattr(wizard, field).set(value)
    wizard._generate()
    wizard._save_preset()
    assert len(shown) == 2 and all(label in text for text in shown)
    assert wizard.worker is None


def test_percentage_is_converted_for_the_generator(learning):
    wizard = learning.open_wizard()
    wizard.plural_percent_var.set("30")
    wizard._generate()
    learning.run_until(lambda: not wizard.window.winfo_exists())
    assert learning.calls[0]["plural_chance"] == pytest.approx(0.3)
    assert learning.app.settings["language_learning"]["plural_chance"] == pytest.approx(0.3)


@pytest.mark.parametrize(("stored", "shown"), [(30.0, "100"), (-1, "0"), ("junk", "30"), (None, "30")])
def test_stored_chances_outside_the_scale_are_shown_sensibly(stored, shown):
    assert LanguageLearningWizard._percent_text(stored) == shown


def test_generating_asks_before_replacing_unsaved_text(learning, monkeypatch):
    questions = []
    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda title, text, **_k: questions.append(title))
    write(learning, "MY LONG ESSAY")
    wizard = learning.open_wizard()
    wizard._generate()
    learning.run_until(lambda: questions)
    learning.settle()
    assert learning.app.get_text_content() == "MY LONG ESSAY"
    assert wizard.window.winfo_exists() and "kept" in wizard.status_var.get()
    assert str(wizard.generate_button.cget("state")) == "normal"

    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    wizard._generate()
    learning.run_until(lambda: not wizard.window.winfo_exists())
    assert learning.app.get_text_content() == "Olá mundo\nHello world"


def test_speak_starts_reading_after_the_handover(learning, monkeypatch):
    spoken = []
    monkeypatch.setattr(learning.app, "start_read_aloud", lambda: spoken.append(True))
    wizard = learning.open_wizard()
    wizard._speak()
    wizard._speak()  # a second press while busy is ignored
    learning.run_until(lambda: spoken)
    assert len(learning.calls) == 1


def test_no_matching_sentences_keeps_the_window_open(learning):
    learning.result[:] = [None]
    wizard = learning.open_wizard()
    wizard._generate()
    learning.run_until(lambda: "No sentences" in wizard.status_var.get())
    assert wizard.window.winfo_exists() and str(wizard.generate_button.cget("state")) == "normal"


def test_generation_failure_is_shown(learning, monkeypatch):
    shown = errors(monkeypatch)
    learning.result[:] = [KeyError("word")]
    wizard = learning.open_wizard()
    wizard._generate()
    learning.run_until(lambda: shown)
    assert "word" in shown[0] and str(wizard.generate_button.cget("state")) == "normal"


def test_field_edited_while_generating_is_reported(learning, monkeypatch):
    shown = errors(monkeypatch)
    learning.gate.clear()
    wizard = learning.open_wizard()
    wizard._generate()
    learning.run_until(lambda: learning.calls)
    wizard.pair_pause_var.set("")
    learning.gate.set()
    learning.run_until(lambda: shown)
    assert "Pause" in shown[0] and wizard.window.winfo_exists()


def test_closing_while_generating_does_not_wait_or_touch_the_editor(learning):
    learning.gate.clear()
    wizard = learning.open_wizard()
    wizard._generate()
    learning.run_until(lambda: learning.calls)
    started = time.monotonic()
    wizard._on_close()
    assert time.monotonic() - started < 0.9
    assert wizard.worker.is_alive() and not wizard.window.winfo_exists()
    learning.gate.set()
    learning.run_until(lambda: not wizard.worker.is_alive())
    learning.settle()
    assert learning.app.get_text_content() == ""


def test_batch_mode_passes_template_role_and_words(learning):
    wizard = learning.open_wizard()
    wizard.base_template_var.set("T1")
    wizard.vary_role_var.set("ADJ")
    wizard.vary_words_var.set("a, b")
    wizard._generate()
    learning.run_until(lambda: not wizard.window.winfo_exists())
    assert learning.calls[0]["template"] == "T1" and learning.calls[0]["words"] == ["a", "b"]


def test_language_change_updates_templates(learning):
    wizard = learning.open_wizard()
    wizard.base_template_var.set("T1")
    wizard.lang_var.set("Spanish")
    assert wizard.base_template_var.get() == "" and wizard.template_box.cget("values") == ("T2",)


def test_missing_parts_are_explained(learning, monkeypatch, tmp_path):
    shown = errors(monkeypatch)
    wizard = learning.open_wizard()
    wizard.availability = LanguageLearningAvailability(True, "Ready", None)
    wizard._generate()
    learning.run_until(lambda: shown)
    monkeypatch.setitem(sys.modules, "language_practice.generator", None)
    wizard._generate()
    learning.run_until(lambda: len(shown) == 2)
    assert "wordlists are unavailable" in shown[0] and "package not found" in shown[1]


def test_unavailable_companion_can_be_retried(learning, monkeypatch):
    ready = app_module.language_learning_availability()
    missing = LanguageLearningAvailability(False, "Please install it")
    monkeypatch.setattr(app_module, "language_learning_availability", lambda: missing)
    wizard = learning.open_wizard()
    wizard._start_handoff(speak=False)
    assert wizard._get_template_ids() == [] and wizard.worker is None
    wizard._retry_availability()
    assert wizard.window.winfo_exists()
    wizard._check_language_practice_available()
    monkeypatch.setattr(app_module, "language_learning_availability", lambda: ready)
    wizard._retry_availability()
    assert not wizard.window.winfo_exists()
    assert learning.app.lang_learning_wizard.generate_button.winfo_exists()


@pytest.mark.parametrize("available", [True, False])
def test_escape_closes(learning, monkeypatch, available):
    if not available:
        monkeypatch.setattr(
            app_module, "language_learning_availability", lambda: LanguageLearningAvailability(False, "Missing")
        )
    wizard = learning.open_wizard()
    wizard._rebuild_styles()
    wizard.window.focus_force()
    learning.settle()
    wizard.window.event_generate("<Escape>")
    learning.settle()
    assert not wizard.window.winfo_exists()


def test_language_label_sits_next_to_its_choice(learning):
    wizard = learning.open_wizard()
    label = next(w for w in wizard.lang_box.master.winfo_children()
                 if w.winfo_class() == "TLabel" and w.cget("text") == "Language")
    assert wizard.lang_box.winfo_x() - (label.winfo_x() + label.winfo_width()) <= 12
