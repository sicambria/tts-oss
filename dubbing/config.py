"""Dubbing job config + validation."""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from . import SUPPORTED_INPUT_EXTS

DEFAULT_DUBBING_SETTINGS: dict[str, object] = {
    "source_lang": "en",
    "target_lang": "hu",
    "engine": "Auto",
    "burn_in": True,
    "keep_bg_ratio": 0.5,
    "bg_gap_ratio": 1.0,
    "bg_duck": True,
    "separation_enabled": True,
    "whisper_model": "small",
    "audio_output_format": "mp3",
    "video_output_format": "mp4",
    "subtitle_track": "translated",
    "subtitle_font_size": 20,
    "subtitle_font_color": "&H00FFFFFF",
    "subtitle_outline": 2,
}

AUDIO_OUTPUT_FORMATS = ("mp3", "wav", "ogg")
VIDEO_OUTPUT_FORMATS = ("mp4", "mkv")

# Pocket TTS voices only exist for these languages; dubbing into anything
# else needs Piper or XTTS v2.
_POCKET_DUB_LANGUAGES = frozenset({"en", "fr", "de", "pt", "it", "es"})


@dataclass
class Segment:
    start: float
    end: float
    text: str = ""
    translated: str = ""
    overflow: bool = False

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class DubJob:
    input: Path
    source_lang: str = "en"
    target_lang: str = "hu"
    engine: str = "Auto"
    voice: str = ""
    ref_wav: str = ""
    segments: list[Segment] = field(default_factory=list)
    burn_in: bool = False
    keep_bg_ratio: float = 0.5  # music level UNDER speech
    bg_gap_ratio: float = 1.0  # music level in instrumental gaps (= original)
    bg_duck: bool = True  # adaptive: dip under lyrics, swell back in gaps
    output_dir: Path = field(default_factory=lambda: Path.cwd() / "output")
    audio_output_format: str = "mp3"
    video_output_format: str = "mp4"
    subtitle_track: str = "translated"  # burn-in track: translated (dub) or source (original)
    subtitle_font_size: int = 20  # libass force_style FontSize (12-32)
    subtitle_font_color: str = "&H00FFFFFF"  # libass ASS &HAABBGGRR
    subtitle_outline: int = 2  # libass Outline (0-4)
    allow_video: bool = True  # legacy setting, kept for stored configs; video input is always allowed
    separation_enabled: bool = False  # vocal/stem split (opt-in, CPU-heavy)
    whisper_model: str = "small"

    def validate(self) -> None:
        from . import SUPPORTED_AUDIO_EXTS
        from . import SUPPORTED_VIDEO_EXTS
        ext = self.input.suffix.lower()
        if ext not in SUPPORTED_INPUT_EXTS:
            raise ValueError(f"Unsupported input '{ext}'. Choose from: {sorted(SUPPORTED_INPUT_EXTS)}.")
        target = self.target_lang.strip().lower().split("_")[0].split("-")[0]
        if "pocket" in self.engine.lower() and target not in _POCKET_DUB_LANGUAGES:
            raise ValueError(
                f"Pocket TTS has no '{self.target_lang.strip()}' voice. Use Piper or XTTS v2."
            )
        if self.whisper_model not in {"tiny", "base", "small", "medium", "large-v3"}:
            raise ValueError(f"Unsupported whisper model '{self.whisper_model}'.")
        if self.subtitle_track not in {"translated", "source"}:
            raise ValueError(f"Unsupported subtitle track '{self.subtitle_track}'.")
        try:
            fsize = int(self.subtitle_font_size)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"subtitle_font_size must be an integer: {self.subtitle_font_size!r}") from exc
        if not 12 <= fsize <= 32:
            raise ValueError(f"subtitle_font_size must be within [12, 32]: {fsize}")
        import re as _re
        if not _re.fullmatch(r"&H[0-9A-Fa-f]{8}", str(self.subtitle_font_color).strip()):
            raise ValueError(f"subtitle_font_color must be ASS &HAABBGGRR: {self.subtitle_font_color!r}")
        try:
            outline = int(self.subtitle_outline)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"subtitle_outline must be an integer: {self.subtitle_outline!r}") from exc
        if not 0 <= outline <= 4:
            raise ValueError(f"subtitle_outline must be within [0, 4]: {outline}")
        try:
            ratio = float(self.keep_bg_ratio)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"keep_bg_ratio must be a number: {self.keep_bg_ratio!r}") from exc
        if not 0.0 <= ratio <= 1.0:
            raise ValueError(f"keep_bg_ratio must be within [0, 1]: {ratio}")
        try:
            gap = float(self.bg_gap_ratio)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"bg_gap_ratio must be a number: {self.bg_gap_ratio!r}") from exc
        if not 0.0 <= gap <= 1.0:
            raise ValueError(f"bg_gap_ratio must be within [0, 1]: {gap}")
        if self.burn_in and ext in SUPPORTED_AUDIO_EXTS:
            raise ValueError("Burn-in subtitles require a video input/output. Disable burn-in for audio-only.")
        if ext in SUPPORTED_VIDEO_EXTS:
            out_ext, allowed = self.video_output_format, VIDEO_OUTPUT_FORMATS
        else:
            out_ext, allowed = self.audio_output_format, AUDIO_OUTPUT_FORMATS
        if out_ext not in allowed:
            raise ValueError(f"Unsupported output format '{out_ext}'. Choose from: {', '.join(allowed)}.")
