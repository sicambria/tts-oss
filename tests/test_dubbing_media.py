"""The dubbed file itself: real ffmpeg on tiny generated clips, only speech models are replaced."""
from __future__ import annotations

import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

import dubbing
from dubbing import proc
from dubbing import stages
from dubbing.config import DubJob
from dubbing.config import Segment
from dubbing.pipeline import DubPipeline
from dubbing.video import mux_video


def ffmpeg(*args) -> str:
    result = subprocess.run([dubbing.ffmpeg_path(), "-hide_banner", "-y", *map(str, args)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-1000:]
    return result.stdout


def duration(media: Path) -> float:
    probe = subprocess.run([dubbing.ffmpeg_path(), "-i", str(media)], capture_output=True, text=True).stderr
    hours, minutes, seconds = probe.split("Duration: ")[1].split(",")[0].split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def soft_subtitles(media: Path) -> str:
    return ffmpeg("-i", media, "-map", "0:s:0", "-f", "srt", "-")


def samples(wav: Path) -> np.ndarray:
    with wave.open(str(wav), "rb") as wf:
        return np.frombuffer(wf.readframes(wf.getnframes()), "<i2").reshape(-1, wf.getnchannels()) / 32768


def tone(path: Path, seconds: float, rate: int = 22050, left: float = 0.5, right: float | None = None) -> Path:
    sine = np.sin(2 * np.pi * 300 * np.arange(round(seconds * rate)) / rate)
    channels = [left] if right is None else [left, right]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(len(channels))
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes((np.stack([sine * level for level in channels], axis=1) * 32767).astype("<i2").tobytes())
    return path


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> Path:
    """Six seconds of video whose speech ends long before the picture does."""
    path = tmp_path_factory.mktemp("clip") / "in.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x120:d=6:r=10", "-f", "lavfi", "-i", "sine=d=6",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", path)
    return path


def lines() -> list[Segment]:
    return [Segment(0.5, 2.0, "ORIGINAL ONE"), Segment(2.5, 4.0, "ORIGINAL TWO")]


def translate(segments, source, target):
    for number, segment in enumerate(segments, 1):
        segment.translated = f"DUB {number}"
    return segments


def dub(job: DubJob, work: Path, segments=None, speech: float = 1.0, stopper=None, progress=None):
    log: list[str] = []
    out = DubPipeline(job, log=log.append, stopper=stopper).run(
        work, transcribe=lambda wav: lines() if segments is None else segments, translate=translate,
        synthesize=lambda text, hint: tone(hint, speech), full=True, progress=progress)
    return out, log


@pytest.mark.parametrize("burn_in", [True, False])
@pytest.mark.parametrize("with_music", [True, False])
def test_dub_keeps_the_whole_video(clip, tmp_path, monkeypatch, burn_in, with_music):
    if with_music:
        monkeypatch.setattr(stages, "separate_background", lambda wav, tmp, enabled: (wav, wav))
    out, _ = dub(DubJob(input=clip, burn_in=burn_in, output_dir=tmp_path / "out"), tmp_path / "work")
    assert duration(out) == pytest.approx(6.0, abs=0.15)


def test_last_line_is_never_cut(tmp_path):
    source = tone(tmp_path / "talk.wav", 2.0)
    job = DubJob(input=source, audio_output_format="wav", output_dir=tmp_path / "out")
    # 3 s of speech for a 1 s slot: squeezed 1.5x it still needs 2 s from 1.0 on.
    out, log = dub(job, tmp_path / "work", [Segment(1.0, 2.0, "long line")], speech=3.0)
    assert duration(out) == pytest.approx(3.0, abs=0.1)
    assert np.abs(samples(out)[-4000:-1000]).max() > 0.3
    assert any("overflows" in line for line in log)


def test_translated_srt_is_saved_beside_the_dub(clip, tmp_path):
    out, log = dub(DubJob(input=clip, burn_in=True, output_dir=tmp_path / "out"), tmp_path / "work")
    sidecar = out.with_suffix(".srt")
    assert "DUB 1" in sidecar.read_text(encoding="utf-8")
    assert any(str(sidecar) in line for line in log)
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["in_dubbed_hu.mp4", "in_dubbed_hu.srt"]


def test_existing_srt_is_not_overwritten(tmp_path):
    source = tone(tmp_path / "talk.wav", 5.0)
    mine = tmp_path / "talk_dubbed_hu.srt"
    mine.write_text("my own notes", encoding="utf-8")
    dub(DubJob(input=source, output_dir=tmp_path), tmp_path / "work")
    assert mine.read_text(encoding="utf-8") == "my own notes"
    assert len(list(tmp_path.glob("talk_dubbed_hu_*.srt"))) == 1


def test_soft_subtitles_are_the_translation_even_for_source_track(clip, tmp_path):
    job = DubJob(input=clip, burn_in=False, subtitle_track="source", output_dir=tmp_path / "out")
    text = soft_subtitles(dub(job, tmp_path / "work")[0])
    assert "DUB 1" in text and "ORIGINAL" not in text


def test_missing_libass_falls_back_to_soft_subtitles(clip, tmp_path, monkeypatch):
    monkeypatch.setattr(dubbing, "_libass_cache", False)
    out, log = dub(DubJob(input=clip, burn_in=True, output_dir=tmp_path / "out"), tmp_path / "work")
    assert "DUB 2" in soft_subtitles(out)
    assert any("libass" in line and "switch on" in line for line in log)


def test_ogg_output_works(tmp_path):
    source = tone(tmp_path / "talk.wav", 5.0)
    out, _ = dub(DubJob(input=source, audio_output_format="ogg", output_dir=tmp_path / "out"), tmp_path / "work")
    assert out.suffix == ".ogg" and out.read_bytes().startswith(b"OggS")


def test_output_format_must_fit_the_input_kind():
    with pytest.raises(ValueError, match="mp3, wav, ogg"):
        DubJob(input=Path("a.mp3"), audio_output_format="mp4").validate()
    with pytest.raises(ValueError, match="mp4, mkv"):
        DubJob(input=Path("a.mp4"), video_output_format="ogg").validate()


def test_burn_in_handles_odd_video_size(tmp_path):
    odd = tmp_path / "odd.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=161x121:d=1:r=10", "-c:v", "libx264", "-pix_fmt", "yuv444p", odd)
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    out = mux_video(odd, tone(tmp_path / "a.wav", 1.0), srt, tmp_path / "out.mp4", True)
    assert duration(out) == pytest.approx(1.0, abs=0.15)


def test_failed_mux_leaves_nothing_behind(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Video mux failed"):
        mux_video(broken, tone(tmp_path / "a.wav", 1.0), srt, tmp_path / "out" / "o.mp4", False)
    assert list((tmp_path / "out").iterdir()) == []


def test_burn_in_from_a_folder_with_an_apostrophe(clip, tmp_path):
    folder = tmp_path / "O'Brien, a:b [x]"
    out, _ = dub(DubJob(input=clip, burn_in=True, output_dir=tmp_path / "out"), folder / "work")
    # The white caption brightens the bottom of the picture compared with the source.
    def bottom(media):
        raw = subprocess.run([dubbing.ffmpeg_path(), "-v", "error", "-ss", "1", "-i", str(media), "-frames:v", "1",
                              "-vf", "crop=iw:ih/3:0:2*ih/3", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                             capture_output=True).stdout
        return np.frombuffer(raw, np.uint8).astype(int)
    assert np.abs(bottom(out) - bottom(clip)).max() > 100


def test_static_mix_keeps_both_music_channels(tmp_path):
    music = tone(tmp_path / "bg.wav", 0.5, rate=44100, left=0.0, right=0.5)
    silence = tone(tmp_path / "dub.wav", 0.5, left=0.0)
    peaks = np.abs(samples(stages.mix_with_bg(silence, music, 1.0, tmp_path / "mix.wav"))).max(axis=0)
    assert peaks[0] < 0.01 and peaks[1] == pytest.approx(0.5, abs=0.02)


def test_ducked_mix_keeps_both_music_channels_at_other_sample_rates(tmp_path):
    music = tone(tmp_path / "bg.wav", 0.5, rate=48000, left=0.0, right=0.5)
    silence = tone(tmp_path / "dub.wav", 0.5, left=0.0)
    mixed = stages.mix_with_bg(silence, music, 0.2, tmp_path / "mix.wav", spans=[], gap_level=1.0)
    peaks = np.abs(samples(mixed)).max(axis=0)
    assert peaks[0] < 0.01 and peaks[1] == pytest.approx(0.5, abs=0.02)


def test_ducked_mix_is_seamless_across_blocks(tmp_path, monkeypatch):
    music = tone(tmp_path / "bg.wav", 3.0, rate=44100, left=0.5, right=0.5)
    voice = tone(tmp_path / "dub.wav", 2.0, rate=44100, left=0.2)
    options = {"spans": [(0.8, 1.4)], "gap_level": 1.0}
    whole = samples(stages.mix_with_bg(voice, music, 0.3, tmp_path / "whole.wav", **options))
    monkeypatch.setattr(stages, "_BLOCK_FRAMES", 10_007)
    blocks = samples(stages.mix_with_bg(voice, music, 0.3, tmp_path / "blocks.wav", **options))
    assert whole.shape == blocks.shape == (3 * 44100, 2)
    assert np.abs(whole - blocks).max() < 1e-3


def test_ducked_mix_memory_does_not_grow_with_length(tmp_path):
    import tracemalloc
    music = tone(tmp_path / "bg.wav", 20.0, rate=44100, left=0.1, right=0.1)
    voice = tone(tmp_path / "dub.wav", 20.0, rate=44100, left=0.1, right=0.1)
    tracemalloc.start()
    stages.mix_with_bg(voice, music, 0.3, tmp_path / "mix.wav", spans=[(1, 5)], gap_level=1.0)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 60e6  # Python floats needed about 15 MB per second of audio


def test_music_may_be_louder_under_speech_than_in_gaps():
    gain = stages.duck_envelope(4.0, 100, [(1.0, 2.0)], speech_level=0.8, gap_level=0.2)
    assert gain[150] == pytest.approx(0.8) and gain[-1] == pytest.approx(0.2)


def test_timeline_accepts_more_segments_than_open_files(tmp_path):
    resource = pytest.importorskip("resource")
    word = tone(tmp_path / "w.wav", 0.01)
    limits = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, limits[1]))
    try:
        out = stages.concat_timeline([(word, i * 0.02) for i in range(400)], 1.0, tmp_path / "t.wav")
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, limits)
    assert stages.wav_duration(out) == pytest.approx(7.99, abs=0.01)
    assert np.abs(samples(out)[-200:]).max() > 0.3


def test_timeline_adds_overlaps_and_converts_other_formats(tmp_path):
    first = tone(tmp_path / "a.wav", 1.0, rate=22050, left=0.3)
    second = tone(tmp_path / "b.wav", 1.0, rate=44100, left=0.3, right=0.3)
    out = stages.concat_timeline([(first, 0.0), (second, 0.5)], 0.1, tmp_path / "t.wav")
    level = np.abs(samples(out)[:, 0])
    assert level[2000:10000].max() == pytest.approx(0.3, abs=0.02)
    assert level[12000:21000].max() > 0.35
    assert stages.wav_duration(out) == pytest.approx(1.5, abs=0.01)


def test_file_without_speech_gets_a_clear_message(tmp_path):
    source = tone(tmp_path / "music.wav", 0.5)
    with pytest.raises(ValueError, match="No speech was found in music.wav"):
        dub(DubJob(input=source, output_dir=tmp_path / "out"), tmp_path / "work", segments=[])


# ---- Stop ----

@pytest.mark.parametrize("stop_at", ["built dub timeline", "mixed music bed", "muxing video"])
def test_stop_is_honoured_until_the_very_end(clip, tmp_path, stop_at):
    stop = threading.Event()

    def progress(percent, label):
        if label == stop_at:
            stop.set()

    with pytest.raises(InterruptedError):
        dub(DubJob(input=clip, burn_in=True, output_dir=tmp_path / "out"), tmp_path / "work",
            stopper=stop, progress=progress)
    assert list((tmp_path / "out").glob("*")) == []


def wait_gone(pid: int) -> bool:
    """True once a process has ended (a zombie waiting for init counts as ended)."""
    for _ in range(50):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads process state from /proc")
def test_stop_ends_a_silent_tool_and_its_children():
    stop = threading.Event()
    child: list[int] = []

    def on_line(line):
        child.append(int(line))
        stop.set()

    started = time.monotonic()
    with proc.stoppable(stop), pytest.raises(InterruptedError):
        proc.run(["sh", "-c", "sleep 30 & echo $!; wait"], timeout=60, on_line=on_line)
    assert time.monotonic() - started < 5
    assert wait_gone(child[0])


def test_tool_that_takes_too_long_is_ended():
    with pytest.raises(RuntimeError, match="took longer than"):
        proc.run(["sleep", "30"], timeout=0.2)


def test_running_tools_end_with_the_app():
    result: list = []
    worker = threading.Thread(target=lambda: result.append(proc.run(["sleep", "30"], timeout=60)))
    worker.start()
    while not proc._running:
        time.sleep(0.01)
    proc._kill_running()
    worker.join(5)
    assert result and result[0].returncode != 0
    proc._kill_running()  # nothing left: must stay quiet


def test_stop_ends_transcription_and_translation_between_segments(tmp_path, monkeypatch):
    import sys
    import types
    stop = threading.Event()
    heard: list[int] = []

    def transcribe(path, **options):
        def segments():
            for i in range(5):
                heard.append(i)
                yield types.SimpleNamespace(start=i, end=i + 1, text="hi")
                stop.set()
        return segments(), None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(
        WhisperModel=lambda *a, **k: types.SimpleNamespace(transcribe=transcribe)))
    with proc.stoppable(stop), pytest.raises(InterruptedError):
        stages.transcribe(tmp_path / "v.wav")
    assert heard == [0, 1]


# ---- separator environment ----

@pytest.fixture
def cache(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("DUB_SEPARATOR_PYTHON", raising=False)
    return tmp_path / "cache" / "tts-oss-sep" / ".venv"


def test_separator_install_creates_env_then_installs_pinned_package(cache, monkeypatch):
    import sys
    steps: list[list[str]] = []

    def run(cmd, timeout, on_line):
        steps.append(cmd)
        on_line("working")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(proc, "run", run)
    log: list[str] = []
    stages.install_separator(log.append)
    assert steps[0] == [sys.executable, "-m", "venv", str(cache)]
    assert steps[1][0] == str(cache / "bin" / "python") and steps[1][-1] == "audio-separator==0.48.0"
    assert log == ["working", "working"]
    # An environment left by an interrupted install is completed, not rebuilt.
    (cache / "bin").mkdir(parents=True)
    (cache / "bin" / "python").write_text("")
    steps.clear()
    stages.install_separator(log.append)
    assert len(steps) == 1 and "pip" in steps[0]


def test_separator_install_failure_explains(cache, monkeypatch):
    monkeypatch.setattr(proc, "run", lambda cmd, timeout, on_line: subprocess.CompletedProcess(cmd, 1, "no space", ""))
    with pytest.raises(RuntimeError, match="did not finish: no space"):
        stages.install_separator(print)


def test_separator_paths_on_windows(monkeypatch):
    venv = Path("venv")
    monkeypatch.setattr(stages.os, "name", "nt")
    script = stages._venv_script(venv, "audio-separator")
    monkeypatch.undo()
    assert script == Path("venv/Scripts/audio-separator.exe")


def fake_separator(path: Path) -> Path:
    """A stand-in for `audio-separator` that writes two labelled stems."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("""#!/bin/sh
echo "$@" > "$(dirname "$0")/args"
case "$1" in -c) shift 2;; esac
cp "$1" "$5/x_(Vocals)_Kim_Vocal_2.wav"
cp "$1" "$5/x_(Instrumental)_Kim_Vocal_2.wav"
""", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("name", ["audio-separator", "python3.11"])
def test_separator_override_accepts_script_or_interpreter(tmp_path, monkeypatch, name):
    tool = fake_separator(tmp_path / "env" / name)
    monkeypatch.setenv("DUB_SEPARATOR_PYTHON", str(tool))
    wav = tone(tmp_path / "in.wav", 0.2, left=0.4, right=0.4)
    vocal, music = stages.separate_background(wav, tmp_path / "work", True)
    assert "(Instrumental)" in music.name and samples(vocal).shape[1] == 1
    launched = (tool.parent / "args").read_text()
    assert launched.startswith("-c from audio_separator" if name.startswith("python") else str(wav))


def test_separator_failure_and_missing_override(tmp_path, monkeypatch):
    broken = tmp_path / "audio-separator"
    broken.write_text("#!/bin/sh\necho out of memory\nexit 3\n")
    broken.chmod(0o755)
    monkeypatch.setenv("DUB_SEPARATOR_PYTHON", str(broken))
    with pytest.raises(RuntimeError, match="out of memory"):
        stages.separate_background(tone(tmp_path / "in.wav", 0.1), tmp_path / "work", True)
    monkeypatch.setenv("DUB_SEPARATOR_PYTHON", str(tmp_path / "gone"))
    assert stages._separator_cli() is None
