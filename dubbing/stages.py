"""Concrete stage functions — real ffmpeg calls, optional ML behind explicit errors."""
from __future__ import annotations

import os
import sys
import wave
from pathlib import Path
from typing import Callable

from . import ffmpeg_path
from . import proc
from .config import Segment

ATEMPO_MIN, ATEMPO_MAX = 0.5, 2.0
OVERFLOW_RATIO = 2.5
FIT_MAX_SQUEEZE = 1.5  # never speed speech more than 1.5x; spill over instead
SEPARATOR_MODEL = "Kim_Vocal_2.onnx"
SEPARATOR_VENV_DIR = "tts-oss-sep"  # under the platform cache dir (~/.cache/...)
SEPARATOR_PACKAGE = "audio-separator==0.48.0"

NLLB_MODEL_ENV = "DUB_NLLB_MODEL"
NLLB_DEFAULT_MODEL = "facebook/nllb-200-1.3B"

# Short-code <-> NLLB FLORES-200 code map for the pairs this app dubs.
_NLLB_BY_SHORT = {
    "en": "eng_Latn",
    "hu": "hun_Latn",
    "fr": "fra_Latn",
    "de": "deu_Latn",
    "es": "spa_Latn",
    "it": "ita_Latn",
    "pt": "por_Latn",
    "pl": "pol_Latn",
    "nl": "nld_Latn",
    "cs": "ces_Latn",
    "tr": "tur_Latn",
    "ru": "rus_Cyrl",
    "ar": "arb_Arab",
    "zh": "zho_Hans",
    "ko": "kor_Hang",
    "ja": "jpn_Jpan",
    "hi": "hin_Deva",
}
_WHISPER_BY_NLLB = {v: k for k, v in _NLLB_BY_SHORT.items()}


def nllb_code(lang: str) -> str:
    """Map 'en'/'hu' or already-mapped 'eng_Latn' to an NLLB code."""
    lang = (lang or "").strip()
    if not lang:
        raise ValueError("empty language code")
    if lang in _NLLB_BY_SHORT.values():
        return lang
    short = lang.split("_")[0].split("-")[0].lower()
    if short in _NLLB_BY_SHORT:
        return _NLLB_BY_SHORT[short]
    # Unknown: assume it is already a FLORES code and let the tokenizer reject it.
    return lang


def whisper_lang(lang: str | None) -> str | None:
    """Map 'eng_Latn'/'en' to Whisper ISO 'en'; None stays None (auto-detect)."""
    if lang is None:
        return None
    lang = lang.strip()
    if not lang:
        return None
    if lang in _WHISPER_BY_NLLB:
        return _WHISPER_BY_NLLB[lang]
    return lang.split("_")[0].split("-")[0].lower() or None


def nllb_model_id() -> str:
    return os.environ.get(NLLB_MODEL_ENV, NLLB_DEFAULT_MODEL)


def _ffmpeg(*args: str, timeout: int = 3600) -> None:
    result = proc.run([ffmpeg_path(), "-hide_banner", *args], timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stdout[-2000:]}")


def wav_duration(wav: Path) -> float:
    with wave.open(str(wav), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 44100)


def clip_wav(src: Path, start: float, length: float, out: Path) -> Path:
    """Cut [start, start+length) from audio into out. Shared by CLI + wizard
    (XTTS clone-reference extraction)."""
    _ffmpeg("-y", "-i", str(src), "-ss", f"{start:.1f}", "-t", f"{length:.1f}", str(out))
    return out


def extract_audio(src: Path, tmp: Path, sr: int = 44100, channels: int = 1) -> Path:
    tmp.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg("-y", "-i", str(src), "-vn", "-ar", str(sr), "-ac", str(channels), str(tmp))
    return tmp


def ensure_mono(wav: Path, tmp_dir: Path) -> Path:
    """Downmix to mono (Whisper input). No-op when already mono."""
    try:
        with wave.open(str(wav), "rb") as wf:
            if wf.getnchannels() == 1:
                return wav
    except (wave.Error, EOFError):  # e.g. a float wav: Whisper and XTTS read it as it is
        return wav
    out = tmp_dir / f"{wav.stem}_mono.wav"
    _ffmpeg("-y", "-i", str(wav), "-ac", "1", str(out))
    return out


def _separator_venv() -> Path:
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / SEPARATOR_VENV_DIR / ".venv"


def _venv_script(venv: Path, name: str) -> Path:
    return venv / "Scripts" / f"{name}.exe" if os.name == "nt" else venv / "bin" / name


def _separator_cli() -> Path | None:
    """Isolated audio-separator (numpy>=2 lives outside the repo venv).

    Set DUB_SEPARATOR_PYTHON to use another environment: either its Python
    interpreter or its audio-separator script.
    """
    override = os.environ.get("DUB_SEPARATOR_PYTHON", "").strip()
    cli = Path(override) if override else _venv_script(_separator_venv(), "audio-separator")
    return cli if cli.is_file() else None


def install_separator(log: Callable[[str], None]) -> None:
    """Build the isolated separator environment (~1GB, no sudo, no shell needed)."""
    venv = _separator_venv()
    python = _venv_script(venv, "python")
    steps = [[str(python), "-m", "pip", "install", "--no-input", "--progress-bar", "off", SEPARATOR_PACKAGE]]
    if not python.is_file():
        steps.insert(0, [sys.executable, "-m", "venv", str(venv)])
    for step in steps:
        result = proc.run(step, timeout=3600, on_line=log)
        if result.returncode != 0:
            raise RuntimeError(f"Setting up music separation did not finish: {result.stdout[-1000:].strip()}")


def separate_background(wav: Path, tmp_dir: Path, enabled: bool) -> tuple[Path, Path | None]:
    """Split vocals (for STT) from accompaniment (for low-volume bg mix).

    Returns (vocal_wav, bg_wav|None). Disabled -> identity. Enabled tries the
    in-process ``audio_separator`` first (works in numpy>=2 environments),
    then the isolated ``tts-oss-sep`` venv console script (the repo venv is
    pinned to numpy 1.26 for Piper/gruut, which audio-separator 0.48 rejects).
    Build it once with ``scripts/setup_separator_env.sh``.
    """
    if not enabled:
        return wav, None
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        from audio_separator.separator import Separator
    except Exception as inproc_exc:
        cli = _separator_cli()
        if cli is None:
            raise RuntimeError(
                "Missing dependency: audio-separator (no in-process import and no isolated env). "
                "Run scripts/setup_separator_env.sh once (~1GB, numpy>=2 isolated from the repo venv)."
            ) from inproc_exc
        return _separate_via_cli(cli, wav, tmp_dir)
    try:
        sep = Separator(output_dir=str(tmp_dir), output_format="wav")
        sep.load_model(model_filename=SEPARATOR_MODEL)
        out_names = sep.separate(str(wav))
    except Exception as exc:
        raise RuntimeError(f"Vocal separation failed (model {SEPARATOR_MODEL} ~300MB): {exc}") from exc
    vocal, bg = _pick_vocal_bg(tmp_dir, out_names, wav)
    return ensure_mono(vocal, tmp_dir), bg


def _separate_via_cli(cli: Path, wav: Path, tmp_dir: Path) -> tuple[Path, Path | None]:
    """Run the isolated audio-separator CLI (first use downloads the model)."""
    before = {p.name for p in tmp_dir.glob("*.wav")}
    launcher = [str(cli)]
    if cli.name.lower().startswith("python"):
        launcher += ["-c", "from audio_separator.utils.cli import main; main()"]
    result = proc.run([*launcher, str(wav), "--model_filename", SEPARATOR_MODEL,
                       "--output_dir", str(tmp_dir), "--output_format", "wav"], timeout=6 * 3600)
    if result.returncode != 0:
        raise RuntimeError(f"Separator subprocess failed: {result.stdout[-2000:]}")
    after = sorted(p.name for p in tmp_dir.glob("*.wav") if p.name not in before)
    vocal, bg = _pick_vocal_bg(tmp_dir, after, wav)
    return ensure_mono(vocal, tmp_dir), bg


def _pick_vocal_bg(tmp_dir: Path, out_names: list[str], fallback: Path) -> tuple[Path, Path | None]:
    """Map separator outputs to (vocals, accompaniment) by filename stem.

    audio-separator labels stems ``name_(Vocals)_Model.wav`` — match the
    parenthesized label, NOT a bare "vocal" substring (the model filename
    itself, e.g. Kim_Vocal_2, contains "vocal" and matches every stem).
    """
    import re as _re
    vocals: Path | None = None
    instrumental: Path | None = None
    unlabeled: list[Path] = []
    for name in out_names or []:
        p = Path(name)
        if not p.is_absolute():
            p = tmp_dir / p
        stem = p.stem.lower()
        label = _re.search(r"\((vocals?|instrumental|karaoke|accompaniment)\)", stem)
        if label:
            kind = label.group(1)
            if kind.startswith("vocal") and vocals is None:
                vocals = p
            elif instrumental is None:
                instrumental = p
        else:
            unlabeled.append(p)
    if vocals is None:
        # No parenthesized labels: bare-substring fallback on the basename
        # only (never the model suffix).
        for p in unlabeled:
            base = _re.sub(r"_kim_vocal_2$", "", p.stem.lower())
            if "vocal" in base and vocals is None:
                vocals = p
            elif "instrument" in base and instrumental is None:
                instrumental = p
    if vocals is None or not vocals.is_file():
        return fallback, None
    return vocals, (instrumental if instrumental is not None and instrumental.is_file() else None)


def defuse_repetition(text: str, thresh: int = 6, keep: int = 2) -> str:
    """Collapse pathological decoder loops ("ma'am x30" -> "ma'am, ma'am").

    Greedy decoding (temperature=0) occasionally sticks on one word for a whole
    segment. Legitimate refrains repeat a word far fewer than `thresh` times
    in a row, so only true loops are cut. Case/punctuation-insensitive.
    """
    words = text.split()
    out: list[str] = []
    run_key: str | None = None
    run_len = 0
    for w in words:
        key = w.strip(".,!?;:\"'()[]").lower()
        if key and key == run_key:
            run_len += 1
            if run_len <= keep:
                out.append(w)
        else:
            run_key = key or None
            run_len = 1
            out.append(w)
    return " ".join(out)


def transcribe(vocal: Path, model_size: str = "small", language: str | None = None,
               vad_filter: bool = False) -> list[Segment]:
    """Transcribe vocals. `language` accepts 'en' or 'eng_Latn' (mapped to Whisper ISO).

    Deterministic greedy decoding (temperature=0.0) with OPEN confidence
    floors (log_prob -2.0, no_speech 1.0): fallback temperatures made runs
    nondeterministic (49/51/52 segs across runs) and strict floors dropped
    quiet tail verses; open floors recover them (proven: 180-238 s clip went
    from 7 to 12 segs, gaps stayed clean). Decoder loops are cut by
    defuse_repetition; instrumental-gap drift is curbed with
    condition_on_previous_text=False + hallucination_silence_threshold.
    The pipeline transcribes the MIX (complete, artifact-free gaps); the
    vocal STEM feeds only the bg mix and the clone reference. VAD stays
    available via parameter for spoken-only content.
    """
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        raise RuntimeError("Missing dependency: faster-whisper. Install with: pip install -r requirements-dubbing.txt") from exc
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    whisper_language = whisper_lang(language) if language else None
    kwargs: dict = dict(word_timestamps=True, vad_filter=vad_filter,
                        condition_on_previous_text=False,
                        hallucination_silence_threshold=2.0,
                        temperature=0.0,
                        log_prob_threshold=-2.0, no_speech_threshold=1.0)
    if whisper_language:
        kwargs["language"] = whisper_language
    if vad_filter:
        kwargs["vad_parameters"] = dict(min_silence_duration_ms=500)
    try:
        segments, _ = model.transcribe(str(vocal), **kwargs)
    except TypeError:
        # Older faster-whisper without vad_filter/silence/temperature kwargs.
        fallback = dict(word_timestamps=True)
        if whisper_language:
            fallback["language"] = whisper_language
        segments, _ = model.transcribe(str(vocal), **fallback)
    cleaned: list[Segment] = []
    for s in segments:  # lazy: each step transcribes the next stretch of audio
        proc.check_stop()
        text = defuse_repetition((s.text or "").strip())
        if text:
            cleaned.append(Segment(start=float(s.start), end=float(s.end), text=text))
    return cleaned


def translate_segments(segs: list[Segment], src: str = "eng_Latn", tgt: str = "hun_Latn") -> list[Segment]:
    """Translate segment texts. Accepts short ('en'/'hu') or NLLB ('eng_Latn') codes."""
    try:
        import transformers
    except Exception as exc:
        raise RuntimeError("Missing dependency: transformers. Install with: pip install -r requirements-dubbing.txt") from exc
    src_code, tgt_code = nllb_code(src), nllb_code(tgt)
    model_id = nllb_model_id()
    try:
        tok = transformers.AutoTokenizer.from_pretrained(model_id)
        model = transformers.AutoModelForSeq2SeqLM.from_pretrained(model_id)
    except Exception as exc:
        raise RuntimeError(f"Could not load {model_id} (needs ~2.5GB download + license confirm): {exc}") from exc
    try:
        tok.src_lang = src_code
    except Exception:
        pass
    try:
        bos_id = tok.convert_tokens_to_ids(tgt_code)
    except Exception as exc:
        raise RuntimeError(f"Unknown NLLB target language '{tgt}': {exc}") from exc
    out = []
    for seg in segs:
        proc.check_stop()
        text = (seg.text or "").strip()
        if not text:
            seg.translated = ""
            out.append(seg)
            continue
        sp_len = len(tok(text).input_ids)
        inputs = tok(text, return_tensors="pt", truncation=True, max_length=512)
        gen = model.generate(**inputs, forced_bos_token_id=bos_id,
                             max_new_tokens=max(32, min(256, int(2.0 * sp_len))),
                             no_repeat_ngram_size=3, repetition_penalty=1.2)
        seg.translated = tok.batch_decode(gen, skip_special_tokens=True)[0].strip()
        out.append(seg)
    return out


def atempo_chain(ratio: float) -> list[float]:
    """Split ratio into ffmpeg atempo filters each in [0.5, 2.0]."""
    if ratio <= 0:
        raise ValueError("ratio must be > 0")
    chain: list[float] = []
    r = ratio
    while r > ATEMPO_MAX:
        chain.append(ATEMPO_MAX)
        r /= ATEMPO_MAX
    while r < ATEMPO_MIN:
        chain.append(ATEMPO_MIN)
        r /= ATEMPO_MIN
    chain.append(r)
    return chain


def merge_short_segments(segs: list[Segment], max_gap: float = 1.0,
                         min_dur: float = 1.5, max_span: float = 12.0) -> list[Segment]:
    """Merge sung micro-segments into singable phrases.

    Whisper slices songs into sub-second fragments (e.g. a 0.46 s "Mondd,
    mikor.") that no TTS can fit without chipmunk squeezing. A short slot
    absorbs following neighbours across < max_gap gaps until it reaches a
    singable length; long slots are left alone (capping merged spans at
    max_span so verses never fuse into 45 s mega-phrases). Merged phrases
    also translate better (full clause context). Timings stay exact (start
    of first, end of last), so sync is preserved.
    """
    if len(segs) < 2:
        return list(segs)
    merged = list(segs)
    while True:
        out = [merged[0]]
        changed = False
        for seg in merged[1:]:
            prev = out[-1]
            gap = seg.start - prev.end
            span = seg.end - prev.start
            if (gap < max_gap and prev.duration < min_dur * 2
                    and (prev.duration < min_dur or seg.duration < min_dur)
                    and span <= max_span):
                prev.end = max(prev.end, seg.end)
                prev.text = f"{prev.text} {seg.text}".strip()
                if seg.translated:
                    prev.translated = f"{prev.translated} {seg.translated}".strip()
                prev.overflow = prev.overflow or seg.overflow
                changed = True
            else:
                out.append(seg)
        merged = out
        if not changed:
            return merged


def fit_to_slot(dub_wav: Path, slot_dur: float, work_dir: Path | None = None) -> tuple[Path, bool]:
    """Place dub_wav into its time slot. Returns (path, overflow).

    Song-aware: a spoken HU translation is almost always SHORTER than its
    melodic slot, so the dub plays at natural speed from the slot start
    (onset = sync) with trailing silence — never slowed down. Only overlong
    dubs are touched: mild squeeze up to FIT_MAX_SQUEEZE to fit, beyond that
    the squeeze is capped and the tail spills past the slot (no cut, no
    chipmunk). overflow flags r > OVERFLOW_RATIO for the quality report.
    """
    dur = wav_duration(dub_wav)
    if slot_dur <= 0:
        return dub_wav, True
    r = dur / slot_dur
    if r <= 1.0:
        return dub_wav, False
    overflow = r > OVERFLOW_RATIO
    squeeze = min(r, FIT_MAX_SQUEEZE)
    chain = atempo_chain(squeeze)
    filt = ",".join(f"atempo={c:.6g}" for c in chain)
    out = (work_dir or dub_wav.parent) / f"{dub_wav.stem}_fit.wav"
    _ffmpeg("-y", "-i", str(dub_wav), "-filter:a", filt, str(out))
    return out, overflow


DUCK_ATTACK_S = 0.25  # music fades down just before each lyric
DUCK_RELEASE_S = 0.9  # ... and swells back after
MIX_RATE = 44100
_BLOCK_FRAMES = 10 * MIX_RATE  # audio is mixed in blocks, so memory stays flat for long films
# Mono goes to both sides and stereo keeps its sides, both at unity gain
# (bare `-ac 2`/aformat lowers mono by 3dB). `pan` ignores absent channels.
_STEREO = "pan=stereo|c0=FL+FC|c1=FR+FC"


def duck_envelope(total_dur: float, rate: int, spans: list[tuple[float, float]],
                  speech_level: float, gap_level: float,
                  attack: float = DUCK_ATTACK_S,
                  release: float = DUCK_RELEASE_S, first_frame: int = 0):
    """Music gain per sample: gap_level everywhere, cosine ramps to speech_level
    around each lyric span. Overlapping spans merge. Returns a numpy array for
    ``total_dur`` seconds starting at ``first_frame``."""
    import numpy as np
    n = max(1, int(total_dur * rate))
    ducked = np.zeros(n)  # 0 = gap, 1 = under speech
    for start, end in spans:
        ramp = [int(max(0.0, start - attack) * rate), int(start * rate), int(end * rate), int((end + release) * rate)]
        a, b = max(0, ramp[0] - first_frame), min(n, ramp[3] - first_frame)
        if a < b:
            np.maximum(ducked[a:b], np.interp(np.arange(a, b) + first_frame, ramp, [0, 1, 1, 0]), out=ducked[a:b])
    return gap_level + (speech_level - gap_level) * (0.5 - 0.5 * np.cos(np.pi * ducked))


def _as_pcm16(wav: Path, tmp_dir: Path, rate: int, channels: int) -> Path:
    """Return ``wav``, converted by ffmpeg only when its format differs."""
    try:
        with wave.open(str(wav), "rb") as wf:
            if (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (rate, channels, 2):
                return wav
    except wave.Error:  # e.g. a float wav: ffmpeg can read it
        pass
    out = tmp_dir / f"{wav.stem}_{rate}_{channels}.wav"
    layout = ["-filter:a", _STEREO] if channels == 2 else ["-ac", "1"]
    _ffmpeg("-y", "-i", str(wav), *layout, "-ar", str(rate), "-c:a", "pcm_s16le", str(out))
    return out


def mix_with_bg(dub: Path, bg: Path | None, keep_bg_ratio: float, out: Path,
                spans: list[tuple[float, float]] | None = None,
                gap_level: float | None = None) -> Path:
    """Mix dub timeline over the bg stem.

    Adaptive (ducking) when spans AND gap_level are given: the bed plays at
    gap_level in instrumental gaps and moves to keep_bg_ratio under lyrics
    (sample-exact cosine envelope). Otherwise a static mix at keep_bg_ratio.
    keep_bg_ratio is the under-speech level either way.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    if bg is None:
        _ffmpeg("-y", "-i", str(dub), "-c:a", "pcm_s16le", str(out))
        return out
    if spans is not None and gap_level is not None:
        return _mix_ducked(dub, bg, spans, keep_bg_ratio, gap_level, out)
    bg_vol = max(0.0, min(1.0, keep_bg_ratio))
    _ffmpeg("-y", "-i", str(dub), "-i", str(bg),
            "-filter_complex",
            f"[0:a]aresample={MIX_RATE},{_STEREO}[du];"
            f"[1:a]volume={bg_vol},aresample={MIX_RATE},{_STEREO}[bg];"
            "[du][bg]amix=inputs=2:duration=longest:normalize=0",
            "-c:a", "pcm_s16le", str(out))
    return out


def _mix_ducked(dub: Path, bg: Path, spans: list[tuple[float, float]],
                speech_level: float, gap_level: float, out: Path) -> Path:
    import numpy as np
    speech = max(0.0, min(1.0, speech_level))
    gap = max(0.0, min(1.0, gap_level))

    def block(wf: wave.Wave_read):
        samples = np.frombuffer(wf.readframes(_BLOCK_FRAMES), dtype="<i2").reshape(-1, 2)
        return np.pad(samples.astype(np.float32), ((0, _BLOCK_FRAMES - len(samples)), (0, 0)))

    with wave.open(str(_as_pcm16(dub, out.parent, MIX_RATE, 2)), "rb") as voice, \
            wave.open(str(_as_pcm16(bg, out.parent, MIX_RATE, 2)), "rb") as music, \
            wave.open(str(out), "wb") as mixed:
        mixed.setnchannels(2)
        mixed.setsampwidth(2)
        mixed.setframerate(MIX_RATE)
        total = max(voice.getnframes(), music.getnframes())
        for first in range(0, total, _BLOCK_FRAMES):
            proc.check_stop()
            gain = duck_envelope(_BLOCK_FRAMES / MIX_RATE, MIX_RATE, spans, speech, gap, first_frame=first)
            samples = block(voice) + block(music) * gain[:, None]
            mixed.writeframes(np.clip(samples[:total - first], -32768, 32767).astype("<i2").tobytes())
    return out


def concat_timeline(placed: list[tuple[Path, float]], total_dur: float, out: Path) -> Path:
    """Place per-segment wavs at their start offsets in one mono timeline wav.

    The timeline lasts at least ``total_dur`` and grows when speech runs
    longer, so the last line is never cut. Segments are added one at a time to
    a file-backed buffer: any number of them fits in memory and in the
    operating system's open-file limit.
    """
    import numpy as np
    out.parent.mkdir(parents=True, exist_ok=True)
    if not placed:
        raise ValueError("No segments to mix.")
    with wave.open(str(placed[0][0]), "rb") as wf:
        rate = wf.getframerate()
    clips = [(_as_pcm16(wav, out.parent, rate, 1), max(0, round(start * rate))) for wav, start in placed]
    total = max(round(total_dur * rate), *(first + round(wav_duration(wav) * rate) for wav, first in clips))
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        for first in range(0, total, _BLOCK_FRAMES):
            wf.writeframes(bytes(2 * min(_BLOCK_FRAMES, total - first)))
    if not total:
        return out
    timeline = np.memmap(out, dtype="<i2", mode="r+", offset=44, shape=(total,))  # 44 = PCM wav header
    for wav, first in clips:
        proc.check_stop()
        with wave.open(str(wav), "rb") as wf:
            clip = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2")
        window = timeline[first:first + len(clip)]
        window[:] = np.clip(window.astype(np.int32) + clip, -32768, 32767)
    timeline.flush()
    return out


def export_audio(wav: Path, out: Path, bitrate: str = "192k") -> Path:
    """Export timeline wav to mp3/wav/ogg."""
    codecs = {".wav": ["-c:a", "pcm_s16le"],
              ".mp3": ["-c:a", "libmp3lame", "-b:a", bitrate],
              ".ogg": ["-c:a", "libvorbis", "-q:a", "5"]}
    codec = codecs.get(out.suffix.lower())
    if codec is None:
        raise ValueError(f"Unsupported audio output '{out.suffix}'.")
    with proc.finished_file(out) as partial:
        _ffmpeg("-y", "-i", str(wav), *codec, str(partial))
    return out
