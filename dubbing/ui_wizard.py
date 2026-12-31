"""Dubbing Studio wizard (Tk Toplevel). Imported lazily from App."""
from __future__ import annotations

import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from tkinter import BooleanVar
from tkinter import DoubleVar
from tkinter import StringVar
from tkinter import TclError
from tkinter import Text
from tkinter import Toplevel
from tkinter import filedialog
from tkinter import ttk

from . import DUBBING_LANGUAGES
from . import SUPPORTED_AUDIO_EXTS
from . import SUPPORTED_INPUT_EXTS
from . import dub_language_code
from . import dub_language_label
from . import has_libass
from . import has_separator
from . import is_video_input
from . import missing_dependencies
from . import proc
from . import reset_libass_cache
from .config import DEFAULT_DUBBING_SETTINGS
from .config import DubJob
from .voices import piper_voice_for_language


def _pct(value: object, default: float = 50.0) -> float:
    """Settings ratio [0,1] -> Scale percent [0,100], clamped."""
    try:
        return max(0.0, min(100.0, float(value) * 100.0))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _choice(value: object, options: set[str] | frozenset[str] | list[str], default: str) -> str:
    """Stored value if valid, else the default (never trust raw JSON)."""
    s = str(value).strip() if value is not None else ""
    return s if s in options else default


def dub_defaults(stored: dict) -> dict:
    """Dubbing Studio settings with best defaults (pure: no Tk, testable).

    Fallbacks (used only when the user never chose): source English, target
    Hungarian, engine XTTS v2 (original voice cloned), music separation on
    (music kept), burn-in on, adaptive ducking 50/100, Whisper small, mp3/mp4
    outputs, translated subtitle track size 20 white outline 2. Explicit stored
    choices are always respected.
    """
    s = {str(k): v for k, v in dict(stored or {}).items()}
    d = DEFAULT_DUBBING_SETTINGS

    def _ratio(key: str) -> float:
        try:
            v = s.get(key, None)
            return float(v) if v is not None else float(d[key])
        except (TypeError, ValueError):
            return float(d[key])

    def _lang(key: str, fallback: str) -> str:
        code = str(s.get(key, d.get(key, fallback))).strip().lower()
        return code if code in DUBBING_LANGUAGES else str(fallback)

    def _int(key: str) -> int:
        try:
            v = s.get(key, None)
            return int(v) if v is not None else int(d[key])
        except (TypeError, ValueError):
            return int(d[key])

    return {
        "source_lang": _lang("source_lang", "en"),
        "target_lang": _lang("target_lang", "hu"),
        "engine": str(s.get("engine", "XTTS v2")),
        "separation_enabled": bool(s.get("separation_enabled", True)),
        "allow_video": True,
        "burn_in": bool(s.get("burn_in", True)),
        "keep_bg_ratio": _ratio("keep_bg_ratio"),
        "bg_gap_ratio": _ratio("bg_gap_ratio"),
        "bg_duck": bool(s.get("bg_duck", True)),
        "whisper_model": _choice(s.get("whisper_model", d["whisper_model"]),
                                 {"tiny", "base", "small", "medium", "large-v3"}, str(d["whisper_model"])),
        "audio_output_format": _choice(s.get("audio_output_format", d["audio_output_format"]),
                                       {"mp3", "wav", "ogg"}, str(d["audio_output_format"])),
        "video_output_format": _choice(s.get("video_output_format", d["video_output_format"]),
                                       {"mp4", "mkv"}, str(d["video_output_format"])),
        "subtitle_track": _choice(s.get("subtitle_track", d["subtitle_track"]),
                                  {"translated", "source"}, str(d["subtitle_track"])),
        "subtitle_font_size": _int("subtitle_font_size"),
        "subtitle_font_color": str(s.get("subtitle_font_color", d["subtitle_font_color"])),
        "subtitle_outline": _int("subtitle_outline"),
        "output_folder": str(s.get("output_folder") or ""),
    }


def open_path(path: str) -> None:
    """Open a file/folder in the OS file manager (cross-platform)."""
    import os as _os
    p = str(path)
    if sys.platform == "win32":
        _os.startfile(p)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def _file_dialog_top(window, func, **kwargs):
    """Run a filedialog as a child of the wizard, forced above all windows.

    Native file dialogs without ``parent`` (or with a buried parent) can open
    below the wizard where the user never sees them.
    """
    try:
        window.deiconify()
    except Exception:
        pass
    try:
        window.lift()
    except Exception:
        pass
    try:
        window.attributes("-topmost", True)
    except Exception:
        pass
    try:
        window.update_idletasks()
    except Exception:
        pass
    try:
        return func(parent=window, **kwargs)
    finally:
        try:
            window.attributes("-topmost", False)
        except Exception:
            pass
        try:
            window.lift()
        except Exception:
            pass


@dataclass(frozen=True)
class VoiceChoice:
    """Everything the worker needs from the main TTS panel, read on the UI thread."""

    engine_with_clone: str
    engine_without_clone: str
    piper_label: str
    piper_code: str
    pocket_voice: str
    speaker_name: str
    speed: float


class DubbingWizard:
    _job_active = False
    _install_active = False
    _poll_id: str | None = None

    def __init__(self, app) -> None:
        self.app = app
        self.window = Toplevel(app.root)
        self.window.transient(app.root)
        self.window.title("Dubbing Studio — audio/video to dubbed version")
        self.window.geometry("1020x820")

        s = dict(app.settings.get("dubbing", {})) if isinstance(getattr(app, "settings", {}), dict) else {}
        cfg = dub_defaults(s)
        self.source_lang = StringVar(self.window, value=dub_language_label(cfg["source_lang"]))
        self.target_lang = StringVar(self.window, value=dub_language_label(cfg["target_lang"]))
        self.engine = StringVar(self.window, value=cfg["engine"])
        self.input_path = StringVar(self.window, value="")
        self.burn_in = BooleanVar(self.window, value=cfg["burn_in"])
        self.burn_note = StringVar(self.window, value="")
        self.voice_note = StringVar(self.window, value="")
        self.separation = BooleanVar(self.window, value=cfg["separation_enabled"])
        self.bg_speech = DoubleVar(self.window, value=_pct(cfg["keep_bg_ratio"]))
        self.bg_gap = DoubleVar(self.window, value=_pct(cfg["bg_gap_ratio"]))
        self.bg_duck = BooleanVar(self.window, value=cfg["bg_duck"])
        self.whisper_model = StringVar(self.window, value=cfg["whisper_model"])
        self.audio_format = StringVar(self.window, value=cfg["audio_output_format"])
        self.video_format = StringVar(self.window, value=cfg["video_output_format"])
        self.subtitle_track = StringVar(self.window, value=cfg["subtitle_track"])
        self.subtitle_font_size = StringVar(self.window, value=str(cfg["subtitle_font_size"]))
        self.subtitle_font_color = StringVar(self.window, value=cfg["subtitle_font_color"])
        self.subtitle_outline = StringVar(self.window, value=str(cfg["subtitle_outline"]))
        self.stored_output_folder = str(cfg.get("output_folder") or "")
        self.input_path.trace_add("write", lambda *_a: self._refresh())
        self.extra_window: Toplevel | None = None
        self.status = StringVar(self.window, value="Idle — pick an audio/video file.")
        self.install_status = StringVar(self.window, value="")
        self.worker: threading.Thread | None = None
        self.installer: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.log_lines: list[str] = []
        self._log_queue: queue.Queue[str] = queue.Queue()
        self._progress_queue: queue.Queue[tuple] = queue.Queue()
        self._job_t0: float = 0.0
        self.last_output: str = ""
        self._deps_visible = True
        self._deps_user_shown = False
        self._build_ui()
        self._poll_log_queue()
        self.window.protocol("WM_DELETE_WINDOW", self._on_close)
        self._refresh_deps()

    # ----- logging (copy-pasteable) -----
    def _log(self, msg: str) -> None:
        """Safe from any thread: the UI loop picks lines up from the queue."""
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.log_lines.append(line)
        self._log_queue.put(line)

    def _post(self, callback) -> None:
        """Run ``callback`` on the UI thread; a no-op once the app has closed."""
        try:
            self.window.after(0, callback)
        except (RuntimeError, TclError):
            pass

    def _poll_log_queue(self) -> None:
        if not self.window.winfo_exists():
            return
        while not self._log_queue.empty():
            line = self._log_queue.get_nowait()
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
            self.status.set(line[-220:])
        while not self._progress_queue.empty():
            pct, label = self._progress_queue.get_nowait()
            self.progress["value"] = pct
            elapsed = time.time() - self._job_t0 if self._job_t0 else 0.0
            if pct > 0 and elapsed > 1.0:
                eta = elapsed / pct * (100 - pct)
                eta_txt = f"ETA {int(eta // 60)}:{int(eta % 60):02d}" if eta >= 1 else "almost done…"
            else:
                eta_txt = "working…"
            self.eta_label.config(text=f"{pct}% · {label} · {eta_txt}")
        self._poll_id = self.window.after(200, self._poll_log_queue)

    def _copy_all(self) -> None:
        text = "\n".join(self.log_lines) or self.status.get()
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.status.set(f"Copied {len(self.log_lines)} log lines to clipboard.")

    # ----- dependency panel + one-click pip install (no sudo) -----

    def _refresh_deps(self, reset_cache: bool = False) -> None:
        if reset_cache:
            reset_libass_cache()
        self.dep_tree.delete(*self.dep_tree.get_children())
        deps = missing_dependencies(bool(self.separation.get()), str(self.engine.get()))
        missing_pip = [d for d in deps if not d["ok"] and d["pip"] and not d["needs_sudo"]]
        for dep in deps:
            if dep["ok"]:
                state = "OK"
            elif dep["needs_sudo"]:
                state = "MISSING (sudo needed)"
            elif dep["pip"]:
                state = "MISSING (pip)"
            else:
                state = "MISSING (auto-installs)"
            self.dep_tree.insert("", "end", values=(dep["label"], state, dep["hint"]))
        can_install = bool(missing_pip) and not self._install_active
        self.install_btn.state(["!disabled" if can_install else "disabled"])
        if can_install:
            self.install_status.set(f"{len(missing_pip)} pip package(s) missing — one click installs, no sudo needed.")
        elif not missing_pip:
            sudo_missing = [d["label"] for d in deps if not d["ok"] and d["needs_sudo"]]
            auto_missing = [d["label"] for d in deps if not d["ok"] and not d["pip"] and not d["needs_sudo"]]
            if sudo_missing:
                self.install_status.set("Pip deps OK. System item(s) still missing (need sudo, see hint — copy the command).")
            elif auto_missing:
                self.install_status.set(f"Pip deps OK. {', '.join(auto_missing)} auto-install on dub start (logged).")
            else:
                self.install_status.set("All dependencies OK.")
        self._update_deps_visibility(deps)
        self._refresh()

    def _update_deps_visibility(self, deps: list[dict]) -> None:
        # Parts that set themselves up during the first dub need nothing from the person.
        all_ok = all(d["ok"] or not (d["pip"] or d["needs_sudo"]) for d in deps)
        if not all_ok:
            self._deps_user_shown = False
        self._set_deps_visible(not all_ok or self._deps_user_shown, show_toggle=all_ok)

    def _set_deps_visible(self, visible: bool, show_toggle: bool = True) -> None:
        self._deps_visible = visible
        if visible:
            self.dep_frame.pack(fill="x", pady=(0, 8), before=self.input_row)
        else:
            self.dep_frame.pack_forget()
        if show_toggle:
            self.dep_toggle_btn.configure(text="Hide setup" if visible else "Show setup")
            self.dep_toggle_btn.pack(side="right")
        else:
            self.dep_toggle_btn.pack_forget()

    def _toggle_deps(self) -> None:
        self._deps_user_shown = not self._deps_visible
        self._set_deps_visible(self._deps_user_shown)

    def _install_pip_deps(self) -> None:
        if self._install_active:
            return
        from . import pip_missing_specs
        specs = pip_missing_specs(bool(self.separation.get()), str(self.engine.get()))
        if not specs:
            self.install_status.set("Nothing pip-installable is missing.")
            return
        self._install_active = True
        self.install_btn.state(["disabled"])
        self.install_status.set(f"Installing: {' '.join(specs)} …")
        self.installer = threading.Thread(target=self._run_pip_install, args=(specs,), daemon=True)
        self.installer.start()

    def _run_pip_install(self, specs: list[str]) -> None:
        failed: list[str] = []
        try:
            for spec in specs:
                self._log(f"INSTALL: {sys.executable} -m pip install {spec}")
                try:
                    result = proc.run([sys.executable, "-m", "pip", "install", "--progress-bar", "off", "--no-input", spec],
                                      timeout=3600, on_line=lambda line: self._log("pip: " + line[-500:]))
                except (OSError, RuntimeError) as exc:
                    failed.append(spec)
                    self._log(f"ERROR installing {spec} (no sudo was used): {exc}. Copy this log for help.")
                    continue
                if result.returncode == 0:
                    self._log(f"OK: {spec} installed.")
                else:
                    failed.append(spec)
                    self._log(f"ERROR: pip exited with code {result.returncode} for {spec}; its messages are above.")
            if not failed:
                self._log("INSTALL OK — re-checking dependencies.")
            else:
                ok = [s for s in specs if s not in failed]
                self._log(f"Installed: {', '.join(ok) or 'none'}. Not installed: {', '.join(failed)}. "
                          "You can try again; copying this log helps when asking for support.")
        finally:
            self._post(self._on_install_done)

    def _on_install_done(self) -> None:
        self._install_active = False
        self._refresh_deps(reset_cache=True)
        self._update_title()

    def _build_ui(self) -> None:
        from app import add_context_menu
        from app import set_button_icon

        f = ttk.Frame(self.window, padding=16)
        f.pack(fill="both", expand=True)
        header = ttk.Frame(f)
        header.pack(fill="x")
        ttk.Label(header, text="Dubbing Studio", style="Title.TLabel").pack(side="left")
        self.dep_toggle_btn = ttk.Button(header, text="Show setup", command=self._toggle_deps)
        ttk.Label(f, text="Give a recording a voice in another language. The original is transcribed, translated "
                  "and spoken again, while its music is kept.", style="Hint.TLabel",
                  wraplength=880).pack(anchor="w", pady=(2, 12))

        dep_frame = ttk.LabelFrame(f, text="Setup", padding=10)
        dep_frame.pack(fill="x", pady=(0, 12))
        self.dep_frame = dep_frame
        self.dep_tree = ttk.Treeview(dep_frame, columns=("component", "status", "hint"),
                                     show="headings", height=5, selectmode="none")
        for column, title, width in (("component", "Component", 290), ("status", "Status", 170),
                                     ("hint", "How to set it up", 460)):
            self.dep_tree.heading(column, text=title, anchor="w")
            self.dep_tree.column(column, width=width)
        self.dep_tree.pack(fill="x")
        ttk.Label(dep_frame, textvariable=self.install_status, wraplength=880).pack(anchor="w", pady=(8, 0))
        dep_btns = ttk.Frame(dep_frame)
        dep_btns.pack(fill="x", pady=(8, 0))
        self.install_btn = ttk.Button(dep_btns, text="Install missing packages", command=self._install_pip_deps)
        self.install_btn.pack(side="left")
        ttk.Button(dep_btns, text="Check again",
                   command=lambda: self._refresh_deps(reset_cache=True)).pack(side="left", padx=8)

        # Bottom controls are packed first so a small window shortens the log, never the buttons.
        run_row = ttk.Frame(f)
        run_row.pack(side="bottom", fill="x", pady=(12, 0))
        self.full_btn = ttk.Button(run_row, text="Generate dubbed version", style="Accent.TButton",
                                   command=self._start)
        self.stop_btn = ttk.Button(run_row, text="Stop", command=self._on_stop)
        self.open_file_btn = ttk.Button(run_row, text="Open file", command=self._open_file)
        self.open_folder_btn = ttk.Button(run_row, text="Open folder", command=self._open_folder)
        self.close_btn = ttk.Button(run_row, text="Close", command=self._on_close)
        for button in (self.full_btn, self.stop_btn, self.open_file_btn, self.open_folder_btn):
            button.pack(side="left", padx=(0, 8))
        self.close_btn.pack(side="right")

        form = ttk.Frame(f)
        form.pack(fill="x")
        self.input_row = form
        form.columnconfigure(1, weight=1)

        def caption(row: int, text: str) -> None:
            ttk.Label(form, text=text).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=5)

        caption(0, "Audio or video file")
        input_entry = ttk.Entry(form, textvariable=self.input_path)
        input_entry.grid(row=0, column=1, sticky="ew", pady=4)
        self.browse_btn = ttk.Button(form, text="Browse…", command=self._browse)
        self.browse_btn.grid(row=0, column=2, padx=(8, 0))

        caption(1, "Languages")
        opts = ttk.Frame(form)
        opts.grid(row=1, column=1, columnspan=2, sticky="w", pady=4)
        lang_values = [dub_language_label(c) for c in DUBBING_LANGUAGES]
        self.source_combo = ttk.Combobox(opts, textvariable=self.source_lang, values=lang_values,
                                         width=18, state="readonly")
        self.source_combo.pack(side="left")
        ttk.Label(opts, text="to").pack(side="left", padx=8)
        self.target_combo = ttk.Combobox(opts, textvariable=self.target_lang, values=lang_values,
                                         width=18, state="readonly")
        self.target_combo.pack(side="left")
        ttk.Label(opts, text="Engine").pack(side="left", padx=(24, 8))
        ttk.Combobox(opts, textvariable=self.engine, values=["Auto", "XTTS v2", "Piper", "Pocket TTS"],
                     width=12, state="readonly").pack(side="left")
        self.engine.trace_add("write", lambda *_a: self._refresh_deps())
        self.target_lang.trace_add("write", lambda *_a: self._refresh())
        ttk.Label(form, textvariable=self.voice_note, style="Hint.TLabel", wraplength=760).grid(
            row=2, column=1, columnspan=2, sticky="w", pady=(0, 6))

        caption(3, "Music")
        music = ttk.Frame(form)
        music.grid(row=3, column=1, columnspan=2, sticky="w")
        ttk.Checkbutton(music, text="Keep the original music", variable=self.separation,
                        command=self._refresh_deps).pack(side="left")
        ttk.Checkbutton(music, text="Lower it while someone speaks", variable=self.bg_duck).pack(side="left", padx=16)
        levels = ttk.Frame(form)
        levels.grid(row=4, column=1, columnspan=2, sticky="w", pady=(2, 6))
        for text, variable in (("Volume under speech", self.bg_speech), ("Volume between lines", self.bg_gap)):
            ttk.Label(levels, text=text, style="Hint.TLabel").pack(side="left")
            ttk.Scale(levels, from_=0, to=100, variable=variable, orient="horizontal",
                      length=150).pack(side="left", padx=(8, 20))

        caption(5, "Subtitles")
        subs = ttk.Frame(form)
        subs.grid(row=5, column=1, columnspan=2, sticky="w")
        self.burn_btn = ttk.Checkbutton(subs, text="Burn into the picture", variable=self.burn_in)
        self.burn_btn.pack(side="left")
        ttk.Label(subs, textvariable=self.burn_note, style="Hint.TLabel", wraplength=560).pack(side="left", padx=12)

        caption(6, "Save to folder")
        default_out = (self.stored_output_folder or self.app.settings.get("paths", {}).get("output_folder")
                       or Path.cwd() / "output")
        self.output_folder = StringVar(self.window, value=str(default_out))
        output_entry = ttk.Entry(form, textvariable=self.output_folder)
        output_entry.grid(row=6, column=1, sticky="ew", pady=4)
        self.browse_out_btn = ttk.Button(form, text="Browse…", command=self._browse_out)
        self.browse_out_btn.grid(row=6, column=2, padx=(8, 0))
        self.extra_btn = ttk.Button(form, text="More options…", command=self._open_extra_options)
        self.extra_btn.grid(row=7, column=1, sticky="w", pady=(8, 0))

        prog_row = ttk.Frame(f)
        prog_row.pack(fill="x", pady=(14, 0))
        prog_row.columnconfigure(0, weight=1)
        # width=1 lets a long message be cut at the edge instead of widening the window.
        ttk.Label(prog_row, textvariable=self.status, width=1).grid(row=0, column=0, sticky="ew")
        self.eta_label = ttk.Label(prog_row, text="", style="Hint.TLabel")
        self.eta_label.grid(row=0, column=1, padx=(8, 0))
        self.progress = ttk.Progressbar(prog_row, orient="horizontal", mode="determinate", maximum=100)
        self.progress.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        log_head = ttk.Frame(f)
        log_head.pack(fill="x", pady=(12, 4))
        ttk.Label(log_head, text="Log").pack(side="left")
        ttk.Button(log_head, text="Copy log", padding=(8, 2), command=self._copy_all).pack(side="right")
        log_frame = ttk.Frame(f)
        log_frame.pack(fill="both", expand=True)
        self.log_text = Text(log_frame, height=4, width=1, wrap="word", state="disabled", padx=10, pady=8)
        sb = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        sb.pack(side="right", fill="y", padx=(4, 0))
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.configure(yscrollcommand=sb.set)

        for widget in (input_entry, output_entry, self.log_text):
            add_context_menu(widget)
        for button, kind in (
            (self.full_btn, "generate"), (self.stop_btn, "stop"), (self.browse_btn, "browse"),
            (self.browse_out_btn, "folder"), (self.open_folder_btn, "folder"), (self.open_file_btn, "resume"),
            (self.extra_btn, "options"),
        ):
            button.configure(compound="left", text=f" {button.cget('text')}")
            set_button_icon(button, kind, on_accent=button is self.full_btn)
        self.window.minsize(900, 680)
        self.window.bind("<Escape>", self._on_escape)
        self._update_run_buttons()

    def _on_escape(self, _event=None) -> str:
        """Escape closes the window; a running dub is never dropped by one keypress."""
        if not (self._job_active or self._install_active):
            self._on_close()
        return "break"

    def _refresh(self) -> None:
        """Enable/disable burn-in without destroying user intent.

        The checkbox is enabled only for video input with a working libass.
        With no input yet (or an unknown extension) the widget stays disabled
        but the saved ``burn_in`` choice is preserved; only a *known audio*
        input forces it off, since ``DubJob.validate`` rejects that combo.
        """
        raw = self.input_path.get().strip()
        audio = Path(raw).suffix.lower() in SUPPORTED_AUDIO_EXTS
        if not raw:
            note = "Pick a video file to enable burn-in (choice kept)."
        elif audio:
            note = "Burn-in needs a video input — audio-only dub."
            self.burn_in.set(False)
        elif not is_video_input(raw):
            note = "Burn-in needs a supported video file."
        elif not has_libass():
            note = ("This ffmpeg cannot burn in subtitles (libass is missing, see Dependencies). "
                    "They will be added as a track you can switch on in your player instead.")
        else:
            note = ""
        self.burn_btn.state(["disabled" if note else "!disabled"])
        self.burn_note.set(note)
        if self.app is not None:
            self.voice_note.set(self._voice_summary())

    def _voice_choice(self, engine: str, language: str) -> VoiceChoice:
        """Read the main TTS panel (UI thread only) and match it to the target language."""
        from app import DEFAULT_SPEAKER
        from app import ENGINE_PIPER
        from app import is_pocket_default_voice
        from app import pocket_default_voice
        from app import select_engine
        options = self.app.piper_voice_options
        with_clone = select_engine(engine, language, True, options)
        without_clone = select_engine(engine, language, False, options)
        label = code = ""
        if ENGINE_PIPER in (with_clone, without_clone):
            saved = self.app.settings.get("default_piper_voice_by_language", {}).get(language, "")
            label, code = piper_voice_for_language(options, language, (self.app.piper_voice_label.get(), saved))
        pocket = self.app.pocket_voice.get().strip()
        if is_pocket_default_voice(pocket):
            pocket = pocket_default_voice(language)
        return VoiceChoice(
            engine_with_clone=with_clone, engine_without_clone=without_clone,
            piper_label=label, piper_code=code, pocket_voice=pocket,
            speaker_name=self.app.speaker_name.get().strip() or DEFAULT_SPEAKER,
            speed=round(float(self.app.speed.get()), 1),
        )

    def _voice_summary(self) -> str:
        """Read-only note: which voice will speak, and how fast."""
        from app import ENGINE_PIPER
        from app import ENGINE_XTTS
        try:
            voice = self._voice_choice(self.engine.get(), dub_language_code(self.target_lang.get()))
        except ValueError as exc:
            return str(exc)
        engine = voice.engine_with_clone
        if engine == ENGINE_XTTS:
            desc = "clone of input (auto)"
        else:
            desc = voice.piper_label if engine == ENGINE_PIPER else voice.pocket_voice
        return (f"Voice: {engine} / {desc} · Speed {voice.speed}x — "
                "from the main TTS panel, matched to the target language.")

    def _browse(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_INPUT_EXTS))
        p = _file_dialog_top(self.window, filedialog.askopenfilename,
                             filetypes=[("Media", exts), ("All", "*.*")])
        if p:
            self.input_path.set(p)
            self._log(f"Input: {p}")
            self._refresh()

    def _browse_out(self) -> None:
        p = _file_dialog_top(self.window, filedialog.askdirectory)
        if p:
            self.output_folder.set(p)

    def _open_extra_options(self) -> None:
        """Advanced settings in a separate window (keeps the main UI lean)."""
        if self.extra_window is not None and self.extra_window.winfo_exists():
            self.extra_window.lift()
            return
        win = Toplevel(self.window)
        win.transient(self.window)
        win.title("Dubbing Studio — extra options")
        win.geometry("560x520")
        self.extra_window = win
        f = ttk.Frame(win, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Extra options", style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, text="Changes apply immediately; they are saved when the wizard closes.",
                  wraplength=500).pack(anchor="w", pady=(0, 8))

        def _row(label: str) -> ttk.Frame:
            ttk.Label(f, text=label).pack(anchor="w", pady=(6, 0))
            r = ttk.Frame(f)
            r.pack(fill="x")
            return r

        r = _row("Transcription model (Whisper, larger = slower + more accurate)")
        ttk.Combobox(r, textvariable=self.whisper_model,
                     values=["tiny", "base", "small", "medium", "large-v3"],
                     width=14, state="readonly").pack(side="left")
        r = _row("Audio output format (audio-only dubs)")
        ttk.Combobox(r, textvariable=self.audio_format, values=["mp3", "wav", "ogg"],
                     width=10, state="readonly").pack(side="left")
        r = _row("Video output format")
        ttk.Combobox(r, textvariable=self.video_format, values=["mp4", "mkv"],
                     width=10, state="readonly").pack(side="left")
        r = _row("Burned subtitle track (soft-sub mux always uses the translation + sidecar)")
        ttk.Combobox(r, textvariable=self.subtitle_track,
                     values=["translated", "source"],
                     width=14, state="readonly").pack(side="left")
        r = _row("Burned subtitle font size (12–32)")
        ttk.Entry(r, textvariable=self.subtitle_font_size, width=8).pack(side="left")
        r = _row("Burned subtitle color (ASS &HAABBGGRR, e.g. &H00FFFFFF white)")
        ttk.Entry(r, textvariable=self.subtitle_font_color, width=16).pack(side="left")
        r = _row("Burned subtitle outline (0–4)")
        ttk.Entry(r, textvariable=self.subtitle_outline, width=8).pack(side="left")
        from .stages import nllb_model_id
        ttk.Label(f, text=f"Translation model: {nllb_model_id()} (override with DUB_NLLB_MODEL)",
                  wraplength=500).pack(anchor="w", pady=(12, 0))
        ttk.Button(f, text="Close", command=win.destroy).pack(anchor="e", pady=(12, 0))

    def _start(self) -> None:
        if self._job_active:
            return
        source = self.input_path.get().strip()
        if not Path(source).is_file():
            self._log(f"This file could not be found: {source}" if source
                      else "Please choose an audio or video file first.")
            return
        try:
            out_dir = Path(self.output_folder.get()).expanduser()
            out_dir.mkdir(parents=True, exist_ok=True)
            job = DubJob(input=Path(source),
                         source_lang=dub_language_code(self.source_lang.get()),
                         target_lang=dub_language_code(self.target_lang.get()),
                         engine=self.engine.get(),
                         burn_in=self.burn_in.get(), output_dir=out_dir,
                         allow_video=True,
                         separation_enabled=bool(self.separation.get()),
                         whisper_model=self.whisper_model.get().strip(),
                         audio_output_format=self.audio_format.get().strip(),
                         video_output_format=self.video_format.get().strip(),
                         subtitle_track=self.subtitle_track.get().strip(),
                         subtitle_font_size=self.subtitle_font_size.get().strip(),
                         subtitle_font_color=self.subtitle_font_color.get().strip(),
                         subtitle_outline=self.subtitle_outline.get().strip(),
                         keep_bg_ratio=round(float(self.bg_speech.get()) / 100.0, 2),
                         bg_gap_ratio=round(float(self.bg_gap.get()) / 100.0, 2),
                         bg_duck=bool(self.bg_duck.get()))
            job.validate()
            voice = self._voice_choice(job.engine, job.target_lang)
        except (OSError, ValueError, TclError) as exc:
            self._log(f"ERROR: {exc}")
            return
        self.stop_event.clear()
        self._log("Working… (models are downloaded on first use)")
        self._job_t0 = time.time()
        self.progress["value"] = 0
        self.eta_label.config(text="0% · starting · …")
        # An explicit flag: a worker thread still counts as alive while its
        # last callback runs, so is_alive() would leave the buttons stuck.
        self._job_active = True
        self._update_run_buttons()
        self.worker = threading.Thread(target=self._run_job, args=(job, voice), daemon=True)
        self.worker.start()

    def _update_run_buttons(self) -> None:
        running = self._job_active
        for btn, enabled in ((self.full_btn, not running),
                             (self.stop_btn, running and not self.stop_event.is_set()),
                             (self.open_file_btn, not running and bool(self.last_output)),
                             (self.open_folder_btn, not running)):
            btn.state(["!disabled" if enabled else "disabled"])

    def _update_title(self) -> None:
        if self._job_active or self._install_active:
            self.window.title("Dubbing Studio — working… (close hides, job keeps running)")
        else:
            self.window.title("Dubbing Studio — audio/video to dubbed version")

    def _on_stop(self) -> None:
        self.stop_event.set()
        self._update_run_buttons()
        self._log("Stopping… a sentence being spoken or a model being loaded finishes first.")

    def _on_job_done(self) -> None:
        self._job_active = False
        self._update_run_buttons()
        self._update_title()

    def _app_synthesizer(self, job: DubJob, voice: VoiceChoice, ref_wav: str):
        """Build text->wav using the host app's TTS services.

        The clone reference is auto-derived from the INPUT (original voice),
        never the TTS panel's speaker wav — that panel default is what used
        to produce the "worse voice" dubs. Empty ref falls back to the
        engine's built-in voice.
        """
        from app import ENGINE_POCKET
        from app import SynthesisRequest
        engine = voice.engine_with_clone if ref_wav else voice.engine_without_clone

        def synth(text: str, out_hint: Path) -> Path:
            request = SynthesisRequest(
                text=text, language=job.target_lang, output_file=out_hint.with_name(f"tts_{out_hint.name}"),
                engine=engine, piper_voice_label=voice.piper_label, piper_voice_code=voice.piper_code,
                speaker_name=voice.pocket_voice if engine == ENGINE_POCKET else voice.speaker_name,
                speaker_wav=ref_wav, speed=voice.speed,
            )
            return Path(self.app.service.synthesize(request))

        return synth

    def _ensure_separator(self) -> bool:
        """Make sure vocal separation will work; auto-install the isolated
        env on first use (logged, no sudo). Returns True when usable."""
        if has_separator():
            return True
        from .stages import install_separator
        self._log("Music separation is not set up yet — installing it once (~1GB, no sudo)…")
        try:
            install_separator(lambda line: self._log("sep-install: " + line[-300:]))
        except InterruptedError:
            raise
        except (OSError, RuntimeError) as exc:
            self._log(f"ERROR: {exc}")
            self._log("You can try again, or untick \"Keep original music\" to dub without separation.")
            return False
        self._log("Music separation is ready.")
        return True

    def _clone_ref(self, work_dir: Path, job: DubJob) -> str:
        """Derive the XTTS clone reference from the INPUT (original voice):
        30 s of separated vocals, else the 21 s spoken intro. "" on failure
        (engine falls back to a built-in voice)."""
        from . import stages
        try:
            wav = stages.extract_audio(job.input, work_dir / "ref_extracted.wav")
            if job.separation_enabled:
                try:
                    vocal, _bg = stages.separate_background(wav, work_dir / "ref_sep", True)
                    ref = stages.clip_wav(vocal, 0.0, 30.0, work_dir / "ref_vocal_cut.wav")
                    self._log("Clone reference: separated vocals (original voice).")
                    return str(ref)
                except InterruptedError:
                    raise
                except (OSError, RuntimeError) as exc:
                    self._log(f"NOTE: vocal-stem reference failed ({exc}); using intro speech.")
            ref = stages.clip_wav(wav, 1.0, 21.0, work_dir / "ref_intro.wav")
            self._log("Clone reference: intro speech (original voice).")
            return str(ref)
        except InterruptedError:
            raise
        except (OSError, RuntimeError) as exc:
            self._log(f"NOTE: no clone reference ({exc}); using built-in voice.")
            return ""

    def _run_job(self, job: DubJob, voice: VoiceChoice) -> None:
        import tempfile

        from app import ENGINE_XTTS

        from .pipeline import DubPipeline
        try:
            with proc.stoppable(self.stop_event):
                if job.separation_enabled and not self._ensure_separator():
                    return
                with tempfile.TemporaryDirectory(prefix="dub-") as tmp:
                    tmp_path = Path(tmp)
                    ref_wav = self._clone_ref(tmp_path, job) if voice.engine_with_clone == ENGINE_XTTS else ""
                    synth = self._app_synthesizer(job, voice, ref_wav)
                    pipe = DubPipeline(job, log=self._log, stopper=self.stop_event)
                    out = pipe.run(tmp_path, synthesize=synth, full=True,
                                   progress=lambda pct, label: self._progress_queue.put((pct, label)))
            self._post(lambda: self._on_job_success(str(out)))
        except InterruptedError:
            self._log("Stopped. You can start again whenever you like.")
        except Exception as exc:  # any stage or engine can fail; the reason belongs in the user's log
            self._log(f"ERROR: {exc}")
        finally:
            self._post(self._on_job_done)

    def _on_job_success(self, path: str) -> None:
        self.last_output = path
        self._log(f"Done. Your dub is ready: {path}")

    def _open_file(self) -> None:
        if not self.last_output:
            self._log("Nothing to open yet — run a dub first.")
            return
        try:
            open_path(self.last_output)
        except OSError as exc:
            self._log(f"ERROR opening file: {exc}")

    def _open_folder(self) -> None:
        target = str(Path(self.last_output).parent) if self.last_output else str(self.output_folder.get())
        try:
            open_path(target)
        except OSError as exc:
            self._log(f"ERROR opening folder: {exc}")

    def _save_settings(self) -> None:
        from app import save_app_settings
        self.app.settings.setdefault("dubbing", {}).update({
            "source_lang": dub_language_code(self.source_lang.get()),
            "target_lang": dub_language_code(self.target_lang.get()),
            "engine": self.engine.get(),
            "separation_enabled": bool(self.separation.get()),
            "burn_in": bool(self.burn_in.get()),
            "keep_bg_ratio": round(float(self.bg_speech.get()) / 100.0, 2),
            "bg_gap_ratio": round(float(self.bg_gap.get()) / 100.0, 2),
            "bg_duck": bool(self.bg_duck.get()),
            "whisper_model": self.whisper_model.get().strip(),
            "audio_output_format": self.audio_format.get().strip(),
            "video_output_format": self.video_format.get().strip(),
            "subtitle_track": self.subtitle_track.get().strip(),
            "subtitle_font_size": self.subtitle_font_size.get().strip(),
            "subtitle_font_color": self.subtitle_font_color.get().strip(),
            "subtitle_outline": self.subtitle_outline.get().strip(),
            "output_folder": str(self.output_folder.get()),
        })
        try:
            save_app_settings(self.app.settings)
        except OSError as exc:
            self.app.enqueue_log(f"Dubbing Studio settings could not be saved: {exc}")

    def _on_close(self) -> None:
        self._save_settings()
        # A running job/install keeps going in the background: hide the window
        # instead of destroying it so reopening picks up live progress.
        if self._job_active or self._install_active:
            self._log("Window hidden — job keeps running in the background. Reopen Dubbing Studio to follow progress.")
            self._update_title()
            self.window.withdraw()
            return
        if self._poll_id is not None:
            self.window.after_cancel(self._poll_id)
        self.window.destroy()
        self.app.dub_wizard = None
