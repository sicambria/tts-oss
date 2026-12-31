# Local TTS MP3 GUI

Small cross-platform desktop app for generating MP3, OGG, or WAV files from text using local Piper and XTTS voices across many languages.

This is a local desktop GUI built with `tkinter`. It does not expose a browser UI or `localhost` web server.

![App screenshot](assets/images/Local-TTS-generator-screenshot.png)

## What it does

- Uses Piper for fast Hungarian output with `hu_HU-anna-medium`
- Uses Piper for U.S. English with `en_US-lessac-medium`
- Uses Piper for British English with `en_GB-alan-medium`
- Uses `tts_models/multilingual/multi-dataset/xtts_v2` for XTTS
- Supports `hu` and `en`
- Accepts long text and splits it into smaller chunks before synthesis
- Exports a single MP3, OGG, or WAV file
- Lets you use either:
  - a built-in XTTS speaker name such as `Ana Florence`
  - a reference voice file for cloning

## Requirements

- Python 3.11
- Enough disk space for the XTTS model download
- CPU works, but GPU is much faster if you have a compatible PyTorch install
- `tkinter` support in your Python install
- A working local audio output device for `pygame` playback

Platform notes:

- Windows: use `install.bat` for one-step setup, or `setup.ps1` and `run.ps1` directly
- Linux or macOS: use `setup.sh` and `run.sh`
- Linux may require system packages such as `python3-tk` and audio libraries supported by SDL
- Linux GUI rendering needs a Python 3.11 whose Tk is built with Xft. uv's standalone interpreter is **not** suitable — its bundled Tk has no Xft, so icons and accented characters render as empty boxes. `setup.sh` auto-prefers a pyenv/system Python 3.11 (install one with `pyenv install 3.11` after `apt install tk-dev`, or point at one with `TTS_PYTHON=/path/to/python3.11`). See [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

Coqui TTS currently documents Python `>=3.9, <3.12` for installation:

- GitHub README: https://github.com/coqui-ai/TTS
- XTTS docs: https://docs.coqui.ai/en/latest/models/xtts.html

## Setup

CPU setup on Windows:

```bat
install.bat
```

or:

```powershell
.\setup.ps1
```

CPU setup on Linux or macOS:

```bash
./setup.sh
```

This installs Python dependencies and downloads the Piper voice files for:

- `hu_HU-anna-medium`
- `en_US-lessac-medium`
- `en_GB-alan-medium`

All Piper voice files are stored in `voices/piper`.

CUDA 12.1 setup on Windows:

```powershell
.\setup.ps1 -TorchChannel cu121
```

CUDA 12.1 setup on Linux or macOS:

```bash
./setup.sh cu121
```

## Run

Windows:

```powershell
.\run.ps1
```

Linux or macOS:

```bash
./run.sh
```

This opens a native desktop window on the same machine.

The **Help** menu includes an About dialog and a link to the project's
[GitHub repository](https://github.com/sicambria/tts-oss).

## Usage notes

- `Engine = Auto` prefers Piper for normal local synthesis and switches to XTTS if you provide a `Reference WAV`.
- The `Piper voice` dropdown lets you choose between Hungarian, U.S. English, and British English Piper voices.
- `Read Aloud` starts from the selected text if there is a selection; otherwise it starts from the beginning.
- The current read-aloud line is highlighted in the editor while playback advances.
- Clicking a word during read aloud restarts playback from that word to the end.
- Dedicated icon buttons in the main toolbar pause, resume, and stop the current read-aloud preview.
- Language Learning supports Portuguese and Spanish. `Generate` closes the learner and
  copies editable target/English pairs into the main editor with the target language selected.
  `Speak` performs the same handoff and immediately starts playback.
- Language-learning pairs read the target-language sentence once by default, then read its English voice translation.
  Check `Repeat target sentence before English translation` in the learning window to hear the target twice.
  Uncheck `Read English translations` in the main options to practice only the target lines.
  If the selected target setup cannot speak English, the app selects an available English voice
  and reports the fallback in Status.
- Export current language-learning pairs from the main window as Text, Anki CSV, or JSON.
- The `Document to Audio Converter` reads each extracted sentence once by default.
  Check `Repeat each sentence` in its Output Settings to include a second reading of every sentence.
- Language Learning is an optional companion feature. If it is unavailable, the
  app stays open and shows setup instructions instead of closing. For an editable
  companion checkout, install it with `pip install -e ../language-practice`.
- `Voice Wizard` loads the official Piper voice catalog, lets you download additional voice models, and can set a default Piper voice for the app.
- `Dubbing Studio` (`File > Dub Audio/Video…`, `Tools > Dubbing Studio…`) dubs audio/video into any of 17 languages: faster-whisper transcription, NLLB-200-1.3B translation, existing TTS voices for re-voicing, music kept underneath, SRT sidecar plus optional burned-in subtitles for video (track/size/color/outline configurable). Whisper model, output formats, and subtitle styling live under `Extra options…`; all settings persist. Extras: `./setup.sh --with-dubbing`. See `Help > Dubbing Guide…`.
  - Downloads show a live progress bar; completed voices can be deleted from the wizard (the three bundled voices are kept).
  - `Play Sample` synthesizes a short preview with an installed voice; `Open Sample Page` opens the official sample in your browser for any catalog voice.
- `XTTS v2` is the option that supports built-in speaker selection and reference voice cloning.
- XTTS v2 can also read Japanese once you add its optional text packages: `pip install cutlet unidic-lite`. Japanese appears in the language list after a restart.
- Leave `Reference WAV` empty to use the built-in speaker name.
- If you provide a reference voice file, the app uses that instead of the built-in speaker.
- The first synthesis run is slow because XTTS downloads and loads the model.
- The first XTTS download requires license confirmation for Coqui's CPML or a commercial license.
- Long text is chunked conservatively to reduce failures on very large inputs.
- MP3 and OGG exports are written at `192k`. WAV export is uncompressed.

## Troubleshooting

- If you are looking for a web address, there is none. The GUI is a desktop window, not a browser app.
- If Python 3.11 is not available on your `PATH`, setup will fail until you install it or expose it through your shell.
- If fast local output is the goal, prefer `Engine = Auto` or `Engine = Piper`.
- If Piper fails to start, rerun the setup script for your platform to ensure `piper-tts` and the files under `voices/piper` are present.
- If playback controls do nothing, check that local audio output is available and that `pygame` installed successfully during setup.
- The first successful synthesis can take a long time because XTTS downloads model files and initializes the runtime.
- The first XTTS download requires license confirmation. The app prompts for this when synthesis starts.
- Repo-wide text search should exclude `.venv`, `output`, and `__pycache__`. A repo-level `.rgignore` file is included for that purpose.

## Development Notes

- Known issues and operational learnings are tracked in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
- Repo-specific guidance for future AI or automation work is tracked in [AI_DEVELOPMENT_NOTES.md](AI_DEVELOPMENT_NOTES.md).

## Recommended voice workflow

- For the best local speed/quality balance in Hungarian, use Piper with `hu_HU-anna-medium`.
- For U.S. English Piper output, use `en_US-lessac-medium`.
- For British English Piper output, use `en_GB-alan-medium`.
- For English and Hungarian with one consistent voice, use a clean 6-15 second reference sample.
- Use mono or regular speech audio without background music.
- Keep the same reference file for both languages if you want one cloned voice across both.

## Voice Sources

- Piper voice catalog and samples: https://rhasspy.github.io/piper-samples/
- In the `Voice Wizard`, `Open Sample Page` jumps straight to the official sample for the selected voice, and `Play Sample` plays a short synthesized preview if the voice is installed.
- The integrated Piper voices are `hu_HU-anna-medium`, `en_US-lessac-medium`, and `en_GB-alan-medium`.
