"""CLI: dub a media file (song-aware: no slow-downs, spill-over, merge micros).

Example (music video, cloned voice, burned subs):
  .venv/bin/python scripts/dub_video.py "~/Video.mp4" --target hu --engine XTTS \\
      --separation --speaker-auto --burn-in --out output/

Needs: faster-whisper + NLLB cached; --separation needs the isolated env
from scripts/setup_separator_env.sh; --engine XTTS needs Coqui TTS installed.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _progress(pct: int, label: str) -> None:
    print(f"[{pct:3d}%] {label}", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dub audio/video locally (song-aware).")
    ap.add_argument("input", help="audio/video file")
    ap.add_argument("--target", default="hu")
    ap.add_argument("--source-lang", default="en")
    ap.add_argument("--engine", default="XTTS", choices=["Piper", "XTTS"])
    ap.add_argument("--whisper-model", default="small")
    ap.add_argument("--separation", action="store_true",
                    help="split vocals/music (isolated env); keeps music, STT on clean vocals")
    ap.add_argument("--keep-bg", type=float, default=0.5,
                    help="music level UNDER speech (0-1)")
    ap.add_argument("--bg-gap", type=float, default=1.0,
                    help="music level in instrumental gaps (0-1, 1=original)")
    ap.add_argument("--duck", dest="duck", action="store_true", default=True,
                    help="adaptive ducking: dip under voice, swell in gaps")
    ap.add_argument("--no-duck", dest="duck", action="store_false",
                    help="static bed at --keep-bg everywhere (legacy)")
    ap.add_argument("--speaker-wav", default="",
                    help="XTTS reference voice; with --speaker-auto derive from the input")
    ap.add_argument("--speaker-auto", action="store_true",
                    help="derive XTTS reference from separated vocals (or intro speech)")
    ap.add_argument("--burn-in", dest="burn_in", action="store_true", default=True)
    ap.add_argument("--no-burn-in", dest="burn_in", action="store_false")
    ap.add_argument("--out", default="output")
    args = ap.parse_args(argv)

    from dubbing import is_video_input
    from dubbing.config import DubJob
    from dubbing.pipeline import DubPipeline
    from dubbing.voices import piper_voice_for_language

    source = Path(args.input).expanduser()
    burn_in = bool(args.burn_in) and is_video_input(str(source))
    job = DubJob(input=source, source_lang=args.source_lang,
                 target_lang=args.target, engine=args.engine,
                 burn_in=burn_in, output_dir=Path(args.out),
                 allow_video=True, separation_enabled=args.separation,
                 whisper_model=args.whisper_model, keep_bg_ratio=args.keep_bg,
                 bg_gap_ratio=args.bg_gap, bg_duck=args.duck)
    job.validate()

    from app import SynthesisRequest

    if args.engine == "XTTS":
        from app import XTTSService
        xtts = XTTSService(print)
        ref = args.speaker_wav.strip()
        auto_ref: Path | None = None

        def synth(text: str, hint: Path) -> Path:
            out = hint.parent / f"{hint.stem}_tts.wav"
            req = SynthesisRequest(text=text, language=args.target, output_file=out,
                                   engine="XTTS v2", piper_voice_label="",
                                   piper_voice_code="", speaker_name="Ana Florence",
                                   speaker_wav=ref, speed=1.0)
            return Path(xtts.synthesize(req))
    else:
        from app import PiperService
        from app import discover_local_piper_voices
        piper = PiperService(print)
        try:
            label, voice = piper_voice_for_language(discover_local_piper_voices(), args.target)
        except ValueError as exc:
            ap.error(str(exc))

        def synth(text: str, hint: Path) -> Path:  # type: ignore[misc]
            out = hint.parent / f"{hint.stem}_tts.wav"
            req = SynthesisRequest(text=text, language=args.target, output_file=out,
                                   engine="Piper", piper_voice_label=label,
                                   piper_voice_code=voice, speaker_name="",
                                   speaker_wav="", speed=1.0)
            return Path(piper.synthesize(req))

    with tempfile.TemporaryDirectory(prefix="dub-") as tmp:
        work = Path(tmp)
        if args.engine == "XTTS" and args.speaker_auto and not ref:
            # Derive the clone reference: prefer separated vocals (clean),
            # else the spoken intro of the mix (music underneath, worse).
            from dubbing import stages
            wav = stages.extract_audio(job.input, work / "ref_extracted.wav")
            if args.separation:
                try:
                    vocal, _ = stages.separate_background(wav, work / "ref_sep", True)
                    auto_ref = work / "ref_vocal_cut.wav"
                    stages.clip_wav(vocal, 0.0, 30.0, auto_ref)
                    ref = str(auto_ref)
                except Exception as exc:
                    print(f"NOTE: vocal-stem reference failed ({exc}); using intro speech.")
            if not ref:
                auto_ref = work / "ref_intro.wav"
                stages.clip_wav(wav, 1.0, 21.0, auto_ref)
                ref = str(auto_ref)
            print(f"Clone reference: {ref}")
        pipe = DubPipeline(job, log=print)
        out = pipe.run(work, synthesize=synth, full=True, progress=_progress)
        import shutil
        import time
        keep = Path(args.out) / f"dub_work_{int(time.time())}"
        keep.mkdir(parents=True, exist_ok=True)
        for name in ("dub.srt", "dub_transcript.json",
                     "dub_timeline.wav", "dub_mixed.wav", "extracted.wav"):
            src = work / name
            if src.is_file():
                try:
                    shutil.copy(src, keep / name)
                except Exception:
                    pass
    print(f"DONE: {out}")
    print(f"WORK: {keep}")
    # Deliverable audit: prove the OUTPUT file carries the dub, not the
    # original audio (the burn-in path once shipped English audio while all
    # work-dir gates were green). Fail loudly, never silently.
    try:
        from dubbing.quality import mux_audit
        mixed = keep / "dub_mixed.wav"
        audit = mux_audit(out, mixed) if mixed.is_file() else {"ok": False, "reason": "no dub_mixed.wav"}
        print(f"MUX_AUDIT: {audit}")
        if not audit.get("ok"):
            print("MUX_AUDIT FAILED: output audio is not the dub. Do not ship this file.")
            return 1
    except Exception as exc:
        print(f"MUX_AUDIT ERROR: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
