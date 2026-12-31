"""Probes, spellcheck and voices: what Dubbing Studio finds on this machine."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

import dubbing
from dubbing import spellcheck
from dubbing import stages
from dubbing.config import DubJob
from dubbing.config import Segment
from dubbing.quality import _wav_peak
from dubbing.subtitles import parse_srt
from dubbing.voices import piper_voice_for_language


def test_requirements_file_is_readable_by_pip():
    from packaging.requirements import Requirement
    lines = (Path(__file__).parents[1] / "requirements-dubbing.txt").read_text(encoding="utf-8").splitlines()
    names = [Requirement(line).name for line in lines if line.strip() and not line.startswith("#")]
    assert "faster-whisper" in names and "audio-separator" not in names


def test_ffmpeg_falls_back_to_the_system_one(monkeypatch):
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    assert dubbing.ffmpeg_path() == "/usr/bin/ffmpeg"


@pytest.mark.parametrize("folder", ["plain", "O'Brien"])
def test_libass_probe_works_in_any_temp_folder(tmp_path, monkeypatch, folder):
    import tempfile
    (tmp_path / folder).mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / folder))
    monkeypatch.setattr(dubbing, "_libass_cache", None)
    assert dubbing.has_libass() is True


def test_libass_probe_that_cannot_run_counts_as_missing(monkeypatch):
    monkeypatch.setattr(dubbing, "_libass_cache", None)
    monkeypatch.setattr(dubbing, "_run", lambda *a: (0, "uses libass"))
    monkeypatch.setattr(dubbing, "ffmpeg_path", lambda: "/nowhere/ffmpeg")
    assert dubbing.has_libass() is False


def test_dependency_list_names_a_missing_spellchecker_and_dictionary(monkeypatch):
    monkeypatch.setattr(spellcheck, "backend", lambda: None)
    items = {item["key"]: item["ok"] for item in dubbing.missing_dependencies()}
    assert items["spellcheck"] is False and items["hu_dict"] is False
    assert dubbing.has_cyhunspell() in (True, False)


def test_cyhunspell_probe_accepts_either_module_name(monkeypatch):
    monkeypatch.setitem(sys.modules, "hunspell", None)
    monkeypatch.setitem(sys.modules, "cyhunspell", types.SimpleNamespace())
    assert dubbing.has_cyhunspell() and spellcheck._cyhunspell_available()
    monkeypatch.setitem(sys.modules, "cyhunspell", None)
    assert not dubbing.has_cyhunspell() and not spellcheck._cyhunspell_available()


def test_spylls_dictionary_is_found_and_used(tmp_path, monkeypatch):
    pytest.importorskip("spylls")
    (tmp_path / "hu_HU.aff").write_text("SET UTF-8\n", encoding="utf-8")
    (tmp_path / "hu_HU.dic").write_text("2\nalma\nkörte\n", encoding="utf-8")
    monkeypatch.setattr(spellcheck, "DICT_SEARCH_DIRS", (tmp_path / "none", tmp_path))
    monkeypatch.setattr(spellcheck, "_BACKEND", "spylls")
    spellcheck._spylls_dictionary.cache_clear()
    try:
        assert spellcheck.available("hu_HU")
        assert [word for word, _ in spellcheck.check("hu_HU", "alma körte almq")] == ["almq"]
        spellcheck._spylls_dictionary.cache_clear()
        monkeypatch.setattr(spellcheck, "DICT_SEARCH_DIRS", ())
        assert spellcheck.check("hu_HU", "almq") == []
        with pytest.raises(RuntimeError, match="hunspell-hu"):
            spellcheck._spylls_dictionary("hu_HU")
    finally:
        spellcheck._spylls_dictionary.cache_clear()


def test_piper_voice_selection():
    options = {"A": {"code": "es_ES-a-low"}, "B": {"code": "es_AR-b-low"}, "C": {"code": "hu_HU-c-low"}}
    assert piper_voice_for_language(options, "es") == ("A", "es_ES-a-low")
    assert piper_voice_for_language(options, "es", ("C", "B")) == ("B", "es_AR-b-low")
    with pytest.raises(ValueError, match="No Piper voice for German"):
        piper_voice_for_language(options, "de")


def test_language_codes():
    assert stages.nllb_code("pt-BR") == "por_Latn" and stages.nllb_code("swe_Latn") == "swe_Latn"
    assert stages.whisper_lang(" ") is None
    with pytest.raises(ValueError):
        stages.nllb_code(" ")


def test_stems_without_parenthesised_labels_are_recognised(tmp_path):
    names = ["song_vocals_kim_vocal_2.wav", "song_instrumental_kim_vocal_2.wav"]
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    vocal, music = stages._pick_vocal_bg(tmp_path, names[::-1], tmp_path / "mix.wav")
    assert (vocal.name, music.name) == tuple(names)
    assert stages._pick_vocal_bg(tmp_path, [], tmp_path / "mix.wav") == (tmp_path / "mix.wav", None)


def test_in_process_separator(tmp_path, monkeypatch):
    class Separator:
        def __init__(self, output_dir, output_format):
            self.folder = Path(output_dir)

        def load_model(self, model_filename):
            if model_filename != stages.SEPARATOR_MODEL:
                raise AssertionError(model_filename)

        def separate(self, wav):
            for label in ("Vocals", "Instrumental"):
                (self.folder / f"x_({label}).wav").write_bytes(b"x")
            return ["x_(Vocals).wav", "x_(Instrumental).wav"]

    module = types.SimpleNamespace(Separator=Separator)
    monkeypatch.setitem(sys.modules, "audio_separator", types.SimpleNamespace(separator=module))
    monkeypatch.setitem(sys.modules, "audio_separator.separator", module)
    assert dubbing.has_separator()
    vocal, music = stages.separate_background(tmp_path / "in.wav", tmp_path / "work", True)
    assert (vocal.name, music.name) == ("x_(Vocals).wav", "x_(Instrumental).wav")
    module.Separator = lambda **k: 1 / 0
    with pytest.raises(RuntimeError, match="Vocal separation failed"):
        stages.separate_background(tmp_path / "in.wav", tmp_path / "work", True)


def test_translation_problems_are_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "transformers", None)
    with pytest.raises(RuntimeError, match="transformers"):
        stages.translate_segments([Segment(0, 1, "hi")])


@pytest.mark.parametrize("field, value, message", [
    ("subtitle_font_size", "big", "font_size must be an integer"),
    ("subtitle_outline", "thick", "outline must be an integer"),
    ("keep_bg_ratio", "loud", "keep_bg_ratio must be a number"),
    ("bg_gap_ratio", "loud", "bg_gap_ratio must be a number"),
])
def test_job_names_the_setting_to_correct(field, value, message):
    with pytest.raises(ValueError, match=message):
        DubJob(input=Path("a.mp4"), **{field: value}).validate()


def test_srt_reader_skips_incomplete_blocks(tmp_path):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n\n2\nno time here\ntext\n\n00:00:01.500 --> 00:00:02,000\nno number\n", encoding="utf-8")
    assert [(s.start, s.end, s.translated) for s in parse_srt(srt)] == [(1.5, 2.0, "no number")]


def test_peak_of_a_quiet_file(tmp_path):
    import wave
    with wave.open(str(tmp_path / "q.wav"), "wb") as wf:
        wf.setparams((1, 2, 8000, 0, "NONE", ""))
        wf.writeframes((3277).to_bytes(2, "little") * 100)
    assert _wav_peak(tmp_path / "q.wav") == pytest.approx(0.1, abs=0.001)
