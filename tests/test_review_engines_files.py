"""Regression tests: exports, settings and downloads never lose or damage a file."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler
from http.server import HTTPServer
from pathlib import Path

import pytest
from pydub import AudioSegment
from pydub.exceptions import CouldntEncodeError
from pydub.generators import Sine

import app
from app import MP3_QUALITY_PRESETS
from app import OGG_QUALITY_PRESETS

TONE = Sine(440).to_audio_segment(300)


def _names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


@pytest.fixture
def broken_encoder(monkeypatch):
    def fail(self, target, **_kwargs):
        Path(target).write_bytes(b"half a file")
        raise CouldntEncodeError("encoder stopped")

    monkeypatch.setattr(AudioSegment, "export", fail)


# --- exports -----------------------------------------------------------------


def test_failed_encoding_keeps_the_existing_audio_and_an_unrelated_wav(tmp_path, broken_encoder):
    target = tmp_path / "speech.mp3"
    target.write_bytes(b"earlier audio")
    (tmp_path / "speech.wav").write_bytes(b"someone's recording")

    with pytest.raises(RuntimeError, match=r"saved as WAV instead: .*speech-2\.wav"):
        app.export_audio_with_fallback(TONE, target)

    assert target.read_bytes() == b"earlier audio"
    assert (tmp_path / "speech.wav").read_bytes() == b"someone's recording"
    assert len(AudioSegment.from_wav(str(tmp_path / "speech-2.wav"))) == len(TONE)
    assert _names(tmp_path) == ["speech-2.wav", "speech.mp3", "speech.wav"]


def test_failed_wav_export_is_reported_without_a_second_attempt(tmp_path, broken_encoder):
    with pytest.raises(CouldntEncodeError):
        app.export_audio_with_fallback(TONE, tmp_path / "speech.wav")
    assert _names(tmp_path) == []


@pytest.mark.parametrize(
    ("name", "options"),
    [("a.mp3", preset) for preset in MP3_QUALITY_PRESETS.values()]
    + [("a.ogg", preset) for preset in OGG_QUALITY_PRESETS.values()]
    + [("a.wav", {})],
)
def test_every_quality_preset_writes_complete_audio(tmp_path, monkeypatch, name, options):
    monkeypatch.setattr(AudioSegment, "converter", app.imageio_ffmpeg.get_ffmpeg_exe())
    app.export_audio_with_fallback(TONE, tmp_path / name, **options)
    assert _names(tmp_path) == [name]
    assert (tmp_path / name).stat().st_size > 200


def test_unusual_values_choose_safe_encoding_settings(tmp_path):
    assert app.mp3_sample_rate_for_bitrate("best") == 44100
    assert app.audio_export_options({"audio": {"ogg_quality": "gone"}}, Path("a.ogg")) == OGG_QUALITY_PRESETS["High (q5)"]
    assert app.audio_export_options({}, Path("a.wav")) == {}


# --- settings ----------------------------------------------------------------


@pytest.fixture
def settings_path(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(app, "APP_SETTINGS_PATH", path)
    monkeypatch.setattr(app, "SETTINGS_NOTICE", "")
    return path


@pytest.mark.parametrize("damage", [b'{"general": {', b"[1, 2]", b"\xff\xfe\x00"])
def test_damaged_settings_are_restored_from_the_last_good_backup(settings_path, damage):
    app.save_app_settings({"general": {"default_language": "fr"}})
    app.save_app_settings({"general": {"default_language": "de"}})
    settings_path.write_bytes(damage)

    assert app.load_app_settings()["general"]["default_language"] == "fr"
    assert "backup was restored" in app.SETTINGS_NOTICE
    assert "settings.json.corrupt" in app.SETTINGS_NOTICE
    assert settings_path.with_suffix(".json.corrupt").read_bytes() == damage
    assert json.loads(settings_path.with_suffix(".json.bak").read_text())["general"]["default_language"] == "fr"

    # The recovery lasts, and a healthy start has nothing to report.
    assert app.load_app_settings()["general"]["default_language"] == "fr"
    assert app.SETTINGS_NOTICE == ""


def test_damaged_settings_without_a_usable_backup_start_from_defaults(settings_path):
    settings_path.write_text("{")
    settings_path.with_suffix(".json.bak").write_text("also broken")
    assert app.load_app_settings()["ui"] == app.DEFAULT_UI_SETTINGS
    assert "default settings" in app.SETTINGS_NOTICE
    assert not settings_path.exists()


def test_settings_recovery_works_when_the_folder_cannot_be_written(settings_path, monkeypatch):
    settings_path.write_text("{")
    settings_path.with_suffix(".json.bak").write_text('{"general": {"default_language": "it"}}')

    def refuse(*_args, **_kwargs):
        raise PermissionError("read-only folder")

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(app.shutil, "copyfile", refuse)
    assert app.load_app_settings()["general"]["default_language"] == "it"
    assert f"still at {settings_path}" in app.SETTINGS_NOTICE


def test_saving_over_a_damaged_file_keeps_the_good_backup(settings_path):
    settings_path.with_suffix(".json.bak").write_text('{"kept": true}')
    settings_path.write_bytes(b"\xff broken")
    app.save_app_settings({"new": True})
    assert json.loads(settings_path.read_text()) == {"new": True}
    assert json.loads(settings_path.with_suffix(".json.bak").read_text()) == {"kept": True}


def test_unusable_theme_value_falls_back_to_light():
    assert app.normalize_app_settings({"ui": {"theme": ["dark"]}})["ui"]["theme"] == "light"


# --- downloads ---------------------------------------------------------------


@pytest.fixture
def serve():
    """Serve one body from this machine, promising ``promised`` bytes."""
    servers = []

    def start(body: bytes, promised: int) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(promised))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}/voice.onnx"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_dropped_download_is_an_error_and_leaves_nothing_behind(tmp_path, serve):
    with pytest.raises(OSError, match="ended early"):
        app.stream_download(serve(b"x" * 300, 1000), tmp_path / "voice.onnx", lambda *_: None)
    assert _names(tmp_path) == []


def test_download_appears_under_its_final_name_only_when_complete(tmp_path, serve):
    destination = tmp_path / "voice.onnx"
    seen = []
    app.stream_download(serve(b"x" * 300, 300), destination, lambda *_: seen.append(destination.exists()))
    assert seen and not any(seen)
    assert destination.read_bytes() == b"x" * 300


def test_incomplete_voice_from_an_earlier_version_is_downloaded_again(tmp_path):
    catalog = {"files": {"a/voice.onnx": {"size_bytes": 10}, "a/voice.onnx.json": {}}}
    (tmp_path / "voice.onnx").write_bytes(b"x" * 3)
    (tmp_path / "voice.onnx.json").write_bytes(b"{}")
    assert [item.rel_path for item in app.piper_download_files(catalog, tmp_path)] == ["a/voice.onnx"]
    (tmp_path / "voice.onnx").write_bytes(b"x" * 10)
    assert app.piper_download_files(catalog, tmp_path) == []
