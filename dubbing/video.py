"""Video-only helpers. Imported lazily for video inputs so audio-only dubs stay lightweight."""
from __future__ import annotations

from pathlib import Path

from . import ffmpeg_path
from . import has_libass
from . import proc
from .subtitles import build_burn_filter
from .subtitles import soft_sub_mux_args

# yuv420p needs even sides; screen recordings often have odd ones.
EVEN_SIZE = "scale=trunc(iw/2)*2:trunc(ih/2)*2"


def mux_video(video: Path, audio_wav: Path, srt: Path, out: Path, burn_in: bool,
              style: str | None = None) -> Path:
    if out.exists():
        raise RuntimeError(f"Refusing to overwrite existing output: {out}")
    # Explicit maps are load-bearing: without "-map 1:a", ffmpeg's automatic
    # stream selection keeps the ORIGINAL audio (input 0) and silently drops
    # the dub (input 1) — shipped once as "dub still English".
    # Never add "-shortest": it ends the video at the last subtitle.
    cmd = [ffmpeg_path(), "-hide_banner", "-y", "-i", str(video), "-i", str(audio_wav)]
    if burn_in:
        if not has_libass():
            raise RuntimeError("Burning in subtitles needs an ffmpeg with the libass filter.")
        option, burn = build_burn_filter(srt, style)
        cmd += [option, f"{EVEN_SIZE},{burn}", "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    else:
        cmd += ["-i", str(srt), "-map", "0:v:0", "-map", "1:a:0", "-map", "2:0",
                "-c:v", "copy", "-c:a", "aac", *soft_sub_mux_args(srt, out.suffix)]
    with proc.finished_file(out) as partial:
        # Generous: a long film re-encoded on a slow CPU takes hours, and Stop always works.
        result = proc.run([*cmd, str(partial)], timeout=24 * 3600)
        if result.returncode != 0:
            raise RuntimeError(f"Video mux failed: {result.stdout[-2000:]}")
    return out
