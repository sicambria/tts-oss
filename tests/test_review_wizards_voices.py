"""Voice wizard behaviour on real windows: offline list, downloads, deletion, samples, layout."""

from __future__ import annotations

import io
import json
import threading

import pytest

import app as app_module
from app import PiperVoiceWizard

CODE = "xx_XX-demo-low"


def catalog_entry(code=CODE, onnx=8, config=2, quality="low"):
    return {
        "name": "demo",
        "quality": quality,
        "language": {"name_english": "Demo", "country_english": "Land"},
        "files": {
            f"p/{code}.onnx": {"size_bytes": onnx},
            f"p/{code}.onnx.json": {"size_bytes": config},
            "p/MODEL_CARD": {"size_bytes": 1},
        },
    }


def install(folder, code=CODE, onnx=b"12345678", config=b"{}"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{code}.onnx").write_bytes(onnx)
    (folder / f"{code}.onnx.json").write_bytes(config)


@pytest.fixture
def voices(real_app, tmp_path, monkeypatch):
    folder = tmp_path / "piper"
    folder.mkdir()
    monkeypatch.setattr(app_module, "PIPER_VOICE_DIR", folder)
    real_app.folder = folder

    def open_wizard(catalog=None):
        real_app.app.voice_wizard = None
        real_app.app.open_voice_wizard()
        wizard = real_app.app.voice_wizard
        if catalog is not None:
            wizard._on_catalog_loaded(catalog)
        real_app.settle()
        return wizard

    real_app.open_wizard = open_wizard
    return real_app


@pytest.fixture
def online(monkeypatch):
    """Let the wizard fetch its catalog again, from whatever ``urlopen`` a test provides."""

    def use(urlopen):
        def refresh(self):
            threading.Thread(target=self.load_catalog, daemon=True).start()

        monkeypatch.setattr(PiperVoiceWizard, "refresh_catalog", refresh)
        monkeypatch.setattr(app_module, "urlopen", urlopen)

    return use


def test_offline_catalog_still_lists_installed_voices(voices, online):
    install(voices.folder)

    def offline(*_args, **_kwargs):
        raise OSError("no network")

    online(offline)
    wizard = voices.open_wizard()
    voices.run_until(lambda: wizard.catalog_error)

    assert wizard.tree.get_children() == (CODE,)
    assert "could not be reached" in wizard.status.get()
    wizard.search.set("demo")
    assert "could not be reached" in wizard.status.get(), "typing must not hide why the list is short"
    wizard.search.set("nothing like this")
    assert wizard.tree.get_children() == ()


def test_loaded_catalog_is_merged_filtered_and_labelled(voices, online):
    install(voices.folder)
    catalog = {"yy_YY-other-high": catalog_entry("yy_YY-other-high", quality="high")}
    online(lambda *_a, **_k: io.BytesIO(json.dumps(catalog).encode()))
    wizard = voices.open_wizard()
    voices.run_until(lambda: wizard.catalog)

    assert set(wizard.tree.get_children()) == {CODE, "yy_YY-other-high"}
    assert wizard.tree.item("yy_YY-other-high", "values")[2:] == ("high", "No")
    wizard.quality.set("low")
    assert wizard.tree.get_children() == (CODE,)
    wizard.quality.set("all")
    wizard.installed_only.set(True)
    assert wizard.tree.get_children() == (CODE,)


def test_refresh_reports_that_it_is_working(voices, monkeypatch):
    wizard = voices.open_wizard()
    monkeypatch.undo()
    started = []
    monkeypatch.setattr(PiperVoiceWizard, "load_catalog", lambda self: started.append(True))
    wizard.refresh_catalog()
    voices.run_until(lambda: started)
    assert "Refreshing" in wizard.status.get()


def test_download_installs_the_voice_and_selects_it(voices, monkeypatch):
    def download(_url, dest, progress):
        payload = b"{}" if dest.suffix == ".json" else b"12345678"
        dest.write_bytes(payload)
        progress(len(payload), len(payload))

    monkeypatch.setattr(app_module, "stream_download", download)
    monkeypatch.setattr(app_module, "PROGRESS_UPDATE_INTERVAL", 0)
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.download_selected()
    assert str(wizard.download_button.cget("state")) == "disabled"
    voices.run_until(lambda: not wizard.downloading)

    assert wizard.status.get() == f"Downloaded {CODE}."
    assert wizard.tree.item(CODE, "values")[3] == "Yes"
    assert str(wizard.download_button.cget("state")) == "normal"
    assert voices.app.find_piper_label_by_code(CODE)


def test_truncated_voice_is_downloaded_again(voices, monkeypatch):
    install(voices.folder, onnx=b"123")
    fetched = []

    def download(_url, dest, _progress):
        fetched.append(dest.name)
        dest.write_bytes(b"12345678")

    monkeypatch.setattr(app_module, "stream_download", download)
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.download_selected()
    voices.run_until(lambda: not wizard.downloading)

    assert fetched == [f"{CODE}.onnx"], "only the incomplete file needs fetching"
    wizard.tree.selection_set(CODE)
    wizard.download_selected()
    voices.run_until(lambda: not wizard.downloading)
    assert fetched == [f"{CODE}.onnx"]
    assert "already installed" in wizard.status.get()


def test_failed_download_explains_and_allows_retry(voices, monkeypatch):
    def download(*_args):
        raise OSError("connection lost")

    monkeypatch.setattr(app_module, "stream_download", download)
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.download_selected()
    voices.run_until(lambda: not wizard.downloading)
    assert "connection lost" in wizard.status.get()
    assert "try again" in wizard.status.get()
    assert str(wizard.download_button.cget("state")) == "normal"


def test_download_flag_survives_closing_and_reopening(voices, monkeypatch):
    release = threading.Event()
    started = []

    def download(_url, dest, _progress):
        started.append(dest.name)
        release.wait(10)
        dest.write_bytes(b"12345678")

    monkeypatch.setattr(app_module, "stream_download", download)
    language = voices.app.language_display.get()
    first = voices.open_wizard({CODE: catalog_entry()})
    first.tree.selection_set(CODE)
    first.download_selected()
    voices.run_until(lambda: started)
    first._on_close()

    second = voices.open_wizard({CODE: catalog_entry()})
    assert second.downloading
    assert str(second.download_button.cget("state")) == "disabled"
    second.tree.selection_set(CODE)
    second.download_selected()
    assert started == [f"{CODE}.onnx"], "a second writer to the same file must not start"

    release.set()
    voices.run_until(lambda: str(second.download_button.cget("state")) == "normal")
    assert second.tree.item(CODE, "values")[3] == "Yes"
    assert voices.app.language_display.get() == language, "closing the wizard keeps the main selection"


def test_progress_bar_shows_percentage_and_unknown_totals(voices):
    wizard = voices.open_wizard()
    wizard._show_download_progress()
    wizard._apply_download_progress(1, 4)
    assert wizard.progress_text.get() == "25%"
    wizard._apply_download_progress(1, 0)
    assert wizard.progress_text.get() == "…"
    wizard._hide_download_progress()
    assert not wizard.progress_row.winfo_ismapped()


def test_progress_updates_are_throttled(voices):
    wizard = voices.open_wizard()
    wizard._schedule_progress_update(1, 10)
    wizard._schedule_progress_update(9, 10)  # dropped: one is already queued
    voices.run_until(lambda: wizard.progress_text.get())
    assert wizard.progress_text.get() == "10%"
    wizard._schedule_progress_update(9, 10)  # dropped: too soon after the last one
    voices.settle()
    assert wizard.progress_text.get() == "10%"


def test_delete_asks_first_and_replaces_the_default(voices, monkeypatch):
    voices.app.language_display.set("Hungarian")  # the fallback voice follows the chosen language
    install(voices.folder)
    voices.app.reload_piper_voices()
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.set_selected_default()
    assert voices.app.settings["default_piper_voice_label"] == voices.app.find_piper_label_by_code(CODE)

    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: False)
    wizard.delete_selected()
    assert (voices.folder / f"{CODE}.onnx").exists()

    monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
    wizard.delete_selected()
    assert not (voices.folder / f"{CODE}.onnx").exists()
    assert voices.app.settings["default_piper_voice_label"] == app_module.DEFAULT_PIPER_VOICE_LABEL


@pytest.mark.parametrize("action", ["download_selected", "delete_selected", "play_sample", "open_sample_page",
                                    "set_selected_default"])
def test_actions_without_a_selection_explain_what_to_do(voices, monkeypatch, action):
    messages = []
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda title, text, **_k: messages.append(text))
    getattr(voices.open_wizard(), action)()
    assert messages == ["Select a Piper voice first."]


def test_unavailable_voice_cannot_become_default(voices, monkeypatch):
    messages = []
    monkeypatch.setattr(app_module.messagebox, "showinfo", lambda title, text, **_k: messages.append(text))
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.set_selected_default()
    assert "Download the voice first" in messages[0]


def test_sample_plays_and_cleans_up_after_itself(voices, monkeypatch, tmp_path):
    install(voices.folder)
    monkeypatch.setattr(app_module, "PREVIEW_OUTPUT_PATH", tmp_path / "out" / "preview.mp3")
    played = []
    monkeypatch.setattr(voices.app.service, "synthesize", lambda request: request.output_file.write_bytes(b"wav"))
    monkeypatch.setattr(voices.app.player, "play_blocking", lambda path, _stop: played.append(path.read_bytes()))
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.play_sample()
    assert wizard.play_sample_button.cget("text") == "Stop sample"
    voices.run_until(lambda: not wizard.previewing)
    assert played == [b"wav"]
    assert list((tmp_path / "out").iterdir()) == []
    assert wizard.play_sample_button.cget("text") == "Play sample"


def test_sample_failure_is_shown(voices, monkeypatch, tmp_path):
    install(voices.folder)
    monkeypatch.setattr(app_module, "PREVIEW_OUTPUT_PATH", tmp_path / "out" / "preview.mp3")

    def fail(_request):
        raise RuntimeError("model is damaged")

    monkeypatch.setattr(voices.app.service, "synthesize", fail)
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.play_sample()
    voices.run_until(lambda: not wizard.previewing)
    assert "model is damaged" in wizard.status.get()


def test_closing_stops_a_playing_sample(voices, monkeypatch):
    stopped = []
    monkeypatch.setattr(voices.app.player, "stop", lambda quiet=False: stopped.append(quiet))
    wizard = voices.open_wizard()
    wizard.previewing = True
    wizard._on_close()
    assert wizard.preview_stop_event.is_set() and stopped == [True]


def test_sample_page_opens_in_browser(voices, monkeypatch):
    opened = []
    monkeypatch.setattr(app_module.webbrowser, "open_new_tab", opened.append)
    wizard = voices.open_wizard({CODE: catalog_entry()})
    wizard.tree.selection_set(CODE)
    wizard.open_sample_page()
    assert opened[0].startswith("https://") and "Opened sample page" in wizard.status.get()


def test_escape_closes_without_stopping_read_aloud(voices, monkeypatch):
    stops = []
    monkeypatch.setattr(voices.app, "stop_playback", lambda: stops.append(True))
    wizard = voices.open_wizard()
    wizard.window.focus_force()
    voices.settle()
    wizard.window.event_generate("<Escape>")
    voices.settle()
    assert not wizard.window.winfo_exists() and stops == []


def test_no_action_button_is_clipped_at_the_minimum_size(voices):
    wizard = voices.open_wizard()
    wizard.window.geometry("900x560")
    voices.settle()
    wizard._rebuild_styles()
    for button in wizard.download_button.master.winfo_children():
        assert button.winfo_width() >= button.winfo_reqwidth(), button.cget("text")
