# Local TTS Audio Generator

Turn text, documents, and videos into speech on your own computer. Your words and
recordings stay with you: speech is generated locally, and the internet is used only to
download voices and models you ask for.

This is a native desktop window built with `tkinter`. There is no browser page, account,
or local web server.

![The main window: text on the left, voice options on the right](assets/images/Local-TTS-generator-screenshot.png)

## What you can do

- **Listen or save.** Read text aloud with the current line highlighted, or create an MP3, OGG, or WAV file.
- **Choose a language first.** The app then offers the engines and voices that can speak it.
- **Convert documents.** PDF, DOCX, DOC, ODT, RTF, TXT, Markdown, HTML, EPUB, MOBI, AZW3, PPTX, PPT, and ODP; one file each, merged, or split by chapter.
- **Dub audio and video.** Transcribe, translate, and re-voice while keeping the music.
- **Practise a language.** Generate Portuguese or Spanish sentences paired with English.

| Engine | Good for | Worth knowing |
|---|---|---|
| Piper | Fast, fully offline speech | One voice per language or accent; add more in the voice wizard |
| Pocket TTS | Light neural voices in 6 languages | Can clone a voice from a recording |
| XTTS v2 | Highest quality, voice cloning | Large download, slow without a GPU, and has its own licence |
| Auto | Not having to decide | Uses XTTS when you add a reference recording, otherwise Piper when a voice is installed |

Please clone only voices you have permission to use.

## Install

You need Python 3.11 with `tkinter`, a working audio output, and disk space for any
models you choose to download. A GPU helps XTTS but is not required.

**Linux and macOS**

```bash
./setup.sh          # CPU
./setup.sh cu121    # NVIDIA GPU, CUDA 12.1
```

**Windows**

```powershell
.\setup.ps1                        # CPU (or double-click install.bat)
.\setup.ps1 -TorchChannel cu121    # NVIDIA GPU, CUDA 12.1
```

Setup installs the Python packages and three Piper voices: `hu_HU-anna-medium`,
`en_US-lessac-medium`, and `en_GB-alan-medium`. To include the dubbing extras on
Linux or macOS, run `./setup.sh --with-dubbing`; on Windows, run `.\setup.ps1 -WithDubbing`.

**Linux notes.** Install `python3-tk` and your distribution's SDL audio libraries. If
icons or accented letters appear as boxes, your Python was built without Xft font
support; [KNOWN_ISSUES.md](KNOWN_ISSUES.md) explains the fix.

**Optional: LibreOffice and Calibre.** [LibreOffice](https://www.libreoffice.org) reads DOC,
RTF, PPTX, PPT, and ODP files, and lets you choose a page range in text documents. [Calibre](https://calibre-ebook.com)
does the same for page ranges in EPUB, MOBI, and AZW3 books. Every other format works without them.
Copy-protected (DRM) books cannot be read, and scanned pages need text recognition (OCR) first.

## Start

```bash
./run.sh        # Linux and macOS
```

```powershell
.\run.ps1       # Windows
```

## Everyday use

1. Type or paste text, or open a text file or document (the same formats as above).
2. Choose a language in the options panel. Engine and voice adapt to it.
3. Press the speaker button beside the voice to hear a sample.
4. Choose **Read aloud** to listen, or **Generate audio** to save a file.

Good to know:

- Reading starts at your selection, or from the beginning when nothing is selected.
  Click a word while listening to continue from there.
- Your finished files are safe. An existing file is replaced only when you pick that
  exact file in the save dialog; otherwise the new one gets a number, such as `speech-2.mp3`.
- **Show log** in the status bar reveals details that help when something goes wrong.
- Themes (light, dark, high contrast), text size, and audio quality are in **File > Settings**.

### Keyboard shortcuts

| Keys | Action |
|---|---|
| Ctrl+N, Ctrl+O, Ctrl+S | New text, open text or document, save audio as |
| F5 | Generate audio |
| F6, F7, Esc | Read aloud, pause or resume, stop |
| F9, Ctrl+L | Show or hide the options panel, the log |
| Ctrl+, | Settings |
| F1 | List all shortcuts |
| Ctrl+Q | Exit |

Menus open with Alt and the underlined letter.

### More voices

**Voice > Get more voices…** lists the official Piper catalogue. You can listen to
samples, download, set a default, and remove voices you no longer need. The three
bundled voices always stay. [Browse samples online](https://rhasspy.github.io/piper-samples/).

XTTS can also read Japanese once its optional text packages are installed:
`.venv/bin/pip install cutlet unidic-lite`. Japanese appears in the language list after a restart.

### Voice cloning

Add a reference recording in the options panel. A clean 6 to 15 second recording of one
person speaking, without music, works best. XTTS asks you to accept Coqui's licence
before its first download.

### Documents

**Tools > Convert documents to audio…** Each document is handled on its own, so one that
cannot be read does not stop the others, and the summary names any that need attention.
Scanned PDFs hold pictures rather than text and need OCR first.

### Dubbing

**Tools > Dub audio or video…** supports 17 languages and writes a translated `.srt`
next to the result. Subtitles can also be burned into the picture. The first dub
downloads several gigabytes of models. **Help > Dubbing guide…** walks through it.

### Language learning

**Tools > Language learning…** is an optional companion. The window explains how to set
it up when it is not installed. Pairs open in the main editor, where you can edit, hear,
and export them as text, Anki CSV, or JSON.

## If something goes wrong

- **The first XTTS run seems stuck.** It is downloading and loading a large model. The log shows progress.
- **Piper does not start.** Run setup again; it restores missing packages and voices.
- **No sound.** Check the system audio output, then the log for a `pygame` message.
- **Settings were reset.** A damaged `settings.json` is kept beside the app as `settings.json.corrupt`.

[KNOWN_ISSUES.md](KNOWN_ISSUES.md) has more detail.

## Contributing

Your help is welcome. Start with [AGENTS.md](AGENTS.md), the working agreement for people and
AI tools alike, and [ANTIPATTERNS.md](ANTIPATTERNS.md), the review checklist.

```bash
.venv/bin/python -m pytest                 # full suite, windows on a virtual display
.venv/bin/ruff check .                     # lint
xvfb-run -a -s "-screen 0 1440x900x24" .venv/bin/python -m scripts.ui_snapshots out/   # picture of every window
```

The window tests use `Xvfb` on Linux (`sudo apt install xvfb`), so nothing pops up on your
desktop. GitHub Actions runs the same checks on every push.

## Licence

See [LICENSE](LICENSE). Speech models carry their own terms, including Coqui's for XTTS v2.
