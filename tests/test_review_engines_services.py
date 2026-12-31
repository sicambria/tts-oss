"""Regression tests: every engine speaks what the UI offers, at the chosen speed, one job at a time."""

from __future__ import annotations

import sys
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest
from pydub import AudioSegment
from pydub.generators import Sine

import app
from app import SynthesisRequest
from app import chunk_text_with_offsets

XTTS_FILES = Path.home() / ".local/share/tts/tts_models--multilingual--multi-dataset--xtts_v2"


def _request(text="Hello there.", **changes):
    values = {
        "text": text, "language": "en", "output_file": Path("unused.wav"), "engine": app.ENGINE_AUTO,
        "piper_voice_label": "", "piper_voice_code": "en_US-lessac-medium", "speaker_name": "", "speaker_wav": "",
    }
    values.update(changes)
    return SynthesisRequest(**values)


def _quiet(_message):
    pass


def _run_together(*jobs):
    """Run jobs at the same time and re-raise the first failure."""
    errors = []

    def guarded(job):
        try:
            job()
        except Exception as exc:  # re-raised below, in the test's own thread
            errors.append(exc)

    threads = [threading.Thread(target=guarded, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    if errors:
        raise errors[0]


# --- XTTS --------------------------------------------------------------------


class _FakeXTTS:
    """Mirrors the Coqui API surface used by the app, including its strict speaker names."""

    speakers = list(app.XTTS_BUILTIN_SPEAKERS)

    def __init__(self):
        self.calls = []
        self.busy = False
        self.overlapped = False
        self.synthesizer = types.SimpleNamespace(output_sample_rate=24000, tts=self._synthesizer_tts)

    def _record(self, call):
        self.overlapped = self.overlapped or self.busy
        self.busy = True
        time.sleep(0.01)
        self.busy = False
        self.calls.append(call)
        return [0.5] * 240

    def tts(self, **call):
        return self._record(call)

    def _synthesizer_tts(self, **call):
        return self._record(call)


@pytest.fixture
def xtts():
    service = app.XTTSService(_quiet)
    service._tts = _FakeXTTS()
    return service


def test_every_listed_xtts_speaker_exists_in_the_model():
    assert app.XTTS_BUILTIN_SPEAKERS[0] == app.DEFAULT_SPEAKER
    assert len(set(app.XTTS_BUILTIN_SPEAKERS)) == 58
    assert {"Andrew Chipper", "Daisy Studious", "Camilla Holmström"} <= set(app.XTTS_BUILTIN_SPEAKERS)
    speakers_file = XTTS_FILES / "speakers_xtts.pth"
    if speakers_file.is_file():  # compare with the real model where it is installed
        torch = pytest.importorskip("torch")
        assert set(app.XTTS_BUILTIN_SPEAKERS) == set(torch.load(speakers_file, weights_only=False))


def test_unknown_xtts_speaker_is_explained(xtts):
    with pytest.raises(RuntimeError, match="no built-in speaker called 'Andrew'.*Ana Florence"):
        list(xtts.iter_segments(_request(speaker_name="Andrew")))
    assert xtts._tts.calls == []


def test_xtts_speed_reaches_the_synthesizer_for_speakers_and_clones(xtts):
    list(xtts.iter_segments(_request(speed=1.5)))
    list(xtts.iter_segments(_request(speed=0.8, speaker_wav="me.wav")))
    list(xtts.iter_segments(_request(speaker_wav="me.wav")))
    built_in, clone, normal = xtts._tts.calls
    assert (built_in["speed"], built_in["speaker_name"], built_in["speaker_wav"]) == (1.5, "Ana Florence", None)
    assert (clone["speed"], clone["speaker_name"], clone["speaker_wav"]) == (0.8, None, "me.wav")
    assert "speed" not in normal and "speaker" not in normal and normal["speaker_wav"] == "me.wav"


def test_xtts_model_is_loaded_once_when_two_jobs_start_together(monkeypatch):
    torch = pytest.importorskip("torch")
    loads = []

    class SlowTTS(_FakeXTTS):
        def __init__(self, _name):
            super().__init__()
            loads.append(self)
            time.sleep(0.1)

        def to(self, _device):
            return self

    monkeypatch.setattr(torch, "load", torch.load)  # the service patches it; restore afterwards
    monkeypatch.setitem(sys.modules, "TTS.api", types.SimpleNamespace(TTS=SlowTTS))
    service = app.XTTSService(_quiet)
    text = "One sentence. " * 60
    _run_together(*(lambda: list(service.iter_segments(_request(text))) for _ in range(2)))
    assert len(loads) == 1
    assert not loads[0].overlapped
    assert service._sample_rate == 24000


def test_empty_text_never_loads_a_model(monkeypatch):
    def must_not_load(*_args):
        raise AssertionError("model loaded for empty text")

    for service in (app.XTTSService(_quiet), app.PiperService(_quiet), app.PocketTTSService(_quiet)):
        monkeypatch.setattr(service, "ensure_loaded", must_not_load)
        with pytest.raises(ValueError, match="empty"):
            list(service.iter_segments(_request("  \n ")))


def test_japanese_is_offered_only_when_it_can_be_read(monkeypatch, xtts):
    real_find_spec = app.importlib.util.find_spec
    found = {"cutlet": None}
    monkeypatch.setattr(app.importlib.util, "find_spec", lambda name, *a: found.get(name, real_find_spec("json")))
    assert "ja" not in app.available_languages({})
    assert app.engines_supporting_language("ja", {}) == []
    with pytest.raises(RuntimeError, match="pip install cutlet"):
        list(xtts.iter_segments(_request("こんにちは。", language="ja")))

    found["cutlet"] = object()
    assert "ja" in app.available_languages({})
    assert app.engines_supporting_language("ja", {}) == [app.ENGINE_XTTS]
    assert list(xtts.iter_segments(_request("こんにちは。", language="ja")))


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("Bez čísel.", "Bez čísel."),
        ("12 dom", "dvanáct dom"),
        ("v roce 1999.", "v roce tisíc devětset devadesát devět."),
        ("3,5 kg", "tři celá pět kg"),
        ("1 000 lidí", "tisíc lidí"),
        ("12.5.2024", "dvanáct. pět. dva tisíce dvacet čtyři"),
        ("$5", "pět dolarů"),
        ("007", "nula nula sedm"),
        ("1" * 30, " ".join(["jedna"] * 30)),
    ],
)
def test_czech_numbers_are_written_out(written, spoken):
    pytest.importorskip("num2words")
    assert app.expand_czech_numbers(written) == spoken


def test_xtts_receives_czech_numbers_as_words(xtts):
    pytest.importorskip("num2words")
    list(xtts.iter_segments(_request("Mám 2 psy.", language="cs")))
    assert xtts._tts.calls[0]["text"] == "Mám dva psy."


def test_czech_numbers_without_num2words_are_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "num2words", None)
    assert app.expand_czech_numbers("Dobrý den") == "Dobrý den"
    with pytest.raises(RuntimeError, match="pip install num2words"):
        app.expand_czech_numbers("12 dom")


# --- text without spaces -----------------------------------------------------


def test_chinese_text_is_divided_at_sentences_and_keeps_every_character():
    sentence = "今天天气很好，我们一起去公园散步。"
    text = sentence * 60
    chunks = chunk_text_with_offsets(text)
    assert "".join(chunk.text for chunk in chunks) == text
    assert all(len(chunk.text) <= app.MAX_CHARS_PER_CHUNK and chunk.text.endswith("。") for chunk in chunks)
    assert all(text[chunk.start:chunk.end] == chunk.text for chunk in chunks)


def test_reading_chinese_can_start_in_the_middle_of_a_line():
    text = "今天天气很好。我们去公园散步。"
    start = text.index("我们")
    assert app.find_word_start_offset(text, start) == start
    [chunk] = chunk_text_with_offsets(text, start_offset=start)
    assert (chunk.text, chunk.start) == ("我们去公园散步。", start)


def test_long_chinese_sentence_breaks_at_clauses_then_at_the_limit():
    clauses = "我们一起去公园散步，" * 20
    assert all(part.text.endswith("，") for part in chunk_text_with_offsets(clauses, 80))
    unbroken = "山" * 200
    assert [len(part.text) for part in chunk_text_with_offsets(unbroken, 80)] == [80, 80, 40]


def test_xtts_speaks_chinese_in_parts_the_model_can_hold(xtts):
    text = "我们一起去公园散步，" * 25
    segments = list(xtts.iter_segments(_request(text, language="zh-cn")))
    parts = [call["text"] for call in xtts._tts.calls]
    assert len(segments) == 1
    assert "".join(parts) == text and max(map(len, parts)) <= 80
    assert segments[0][1].frame_count() == 240 * len(parts)


def test_piper_chinese_voices_belong_to_chinese():
    options = {"Chinese": {"code": "zh_CN-huayan-medium"}, "Brazil": {"code": "pt_BR-cadu-medium"}}
    assert app.piper_languages(options) == {"zh-cn", "pt"}
    assert app.piper_voices_for_language(options, "zh-cn") == ["Chinese"]
    assert "zh" not in app.available_languages(options)


# --- Piper and Pocket --------------------------------------------------------


def test_piper_loads_a_voice_once_when_two_jobs_start_together(monkeypatch, tmp_path):
    loads = []

    class SlowVoice:
        @staticmethod
        def load(*_args, **_kwargs):
            loads.append(1)
            time.sleep(0.1)
            return object()

    monkeypatch.setitem(sys.modules, "piper.voice", types.SimpleNamespace(PiperVoice=SlowVoice))
    monkeypatch.setattr(app, "PIPER_VOICE_DIR", tmp_path)
    (tmp_path / "v.onnx").write_bytes(b"model")
    service = app.PiperService(_quiet)
    _run_together(*(lambda: service.ensure_loaded("v") for _ in range(2)))
    assert loads == [1]


class _Tensor:
    def __init__(self, samples):
        self._samples = np.full(samples, 0.25, dtype=np.float32)

    def cpu(self):
        return self

    def numpy(self):
        return self._samples


@pytest.fixture
def pocket(monkeypatch, tmp_path):
    """Pocket TTS with a stand-in model that refuses a voice prepared for another language."""

    class Model:
        sample_rate = 24000

        def __init__(self, language):
            self.language = language

        @classmethod
        def load_model(cls, language):
            time.sleep(0.01)
            return cls(language)

        def get_state_for_audio_prompt(self, _source):
            return self.language

        def generate_audio(self, state, _text, copy_state):
            assert copy_state
            time.sleep(0.005)
            assert state == self.language, "voice state belongs to another language"
            return _Tensor(24000)

    monkeypatch.setitem(
        sys.modules, "pocket_tts", types.SimpleNamespace(TTSModel=Model, export_model_state=lambda *_: None)
    )
    monkeypatch.setattr(app, "POCKET_VOICE_DIR", tmp_path)
    return app.PocketTTSService(_quiet)


def test_two_pocket_jobs_in_different_languages_do_not_disturb_each_other(pocket):
    text = "One sentence here. " * 60
    counts = {}

    def job(language, voice):
        counts[language] = len(list(pocket.iter_segments(_request(text, language=language, speaker_name=voice))))

    _run_together(lambda: job("en", "alba"), lambda: job("fr", "estelle"))
    assert counts["en"] == counts["fr"] > 1


@pytest.mark.parametrize(("speed", "expected_ms"), [(1.0, 1000), (2.0, 500), (0.5, 2000)])
def test_pocket_speed_changes_the_duration(pocket, speed, expected_ms):
    [(_chunk, segment)] = pocket.iter_segments(_request(speed=speed))
    assert len(segment) == pytest.approx(expected_ms, abs=60)


def test_tempo_change_keeps_the_pitch():
    tone = Sine(440).to_audio_segment(2000).set_frame_rate(24000)
    faster = app.change_tempo(tone, 1.5)
    samples = np.array(faster.get_array_of_samples(), dtype=float)
    peak = np.argmax(np.abs(np.fft.rfft(samples))) * faster.frame_rate / len(samples)
    assert peak == pytest.approx(440, abs=5)


def test_tempo_change_failure_is_explained_and_silence_is_left_alone():
    with pytest.raises(RuntimeError, match="try again at 1.0x"):
        app.change_tempo(Sine(440).to_audio_segment(100), -1)
    empty = AudioSegment.silent(duration=0)
    assert app.change_tempo(empty, 2.0) is empty
