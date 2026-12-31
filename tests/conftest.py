from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

# A commit from a linked worktree exports GIT_DIR to its hooks, and the hooks run this suite.
# Without this, a test's `git init` in a temporary folder would rewrite the real repository.
for _name in [name for name in os.environ if name.startswith("GIT_")]:
    del os.environ[_name]

_xvfb: subprocess.Popen | None = None


def pytest_configure(config) -> None:
    """Give real-window tests a private virtual display.

    On Linux the suite always prefers Xvfb, so windows never flash on (or steal
    focus from) the desktop of the person running the tests. Set
    TTS_TEST_REAL_DISPLAY=1 to watch the windows on the current display.
    """
    global _xvfb
    if not sys.platform.startswith("linux") or os.environ.get("TTS_TEST_REAL_DISPLAY"):
        return
    if shutil.which("Xvfb") is None:
        return
    read_fd, write_fd = os.pipe()
    _xvfb = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write_fd), "-screen", "0", "1440x900x24", "-nolisten", "tcp"],
        pass_fds=[write_fd],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(write_fd)
    with os.fdopen(read_fd) as reader:
        number = reader.readline().strip()
    if number:
        os.environ["DISPLAY"] = f":{number}"


def pytest_unconfigure(config) -> None:
    if _xvfb is not None:
        _xvfb.terminate()
        _xvfb.wait(timeout=10)


class RealApp:
    """A live main window plus helpers to drive it like a person would."""

    def __init__(self, root, app) -> None:
        self.root = root
        self.app = app

    def settle(self) -> None:
        for _ in range(3):
            self.root.update_idletasks()
            self.root.update()

    def run_until(self, condition, timeout: float = 10.0) -> None:
        """Run the real event loop, so worker threads may call ``root.after``."""
        deadline = time.monotonic() + timeout
        outcome: list[bool] = []

        def poll() -> None:
            try:
                met = condition()
            except Exception:
                self.root.quit()  # a broken condition should fail the test, not hang it
                raise
            if met:
                outcome.append(True)
                self.root.quit()
            elif time.monotonic() > deadline:
                self.root.quit()
            else:
                self.root.after(10, poll)

        self.root.after(0, poll)
        self.root.mainloop()
        assert outcome, "condition was not met before the timeout"


@pytest.fixture
def real_app(tmp_path, monkeypatch):
    """The real App on a real (virtual) display: no mocks, no network, no user files."""
    import tkinter

    import app as app_module

    def unexpected(name):
        def fail(*args, **kwargs):
            raise AssertionError(f"unexpected {name} dialog: {args} {kwargs}")

        return fail

    monkeypatch.setattr(app_module, "APP_SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(app_module, "get_default_music_folder", lambda: tmp_path / "music")
    for name in ("showinfo", "showerror", "askyesno"):
        monkeypatch.setattr(app_module.messagebox, name, unexpected(name))
    for name in ("askopenfilename", "askopenfilenames", "asksaveasfilename", "askdirectory"):
        monkeypatch.setattr(app_module.filedialog, name, unexpected(name))
    monkeypatch.setattr(app_module.PiperVoiceWizard, "refresh_catalog", lambda self: None)
    # App() and apply_theme() rebind module globals; monkeypatch restores them afterwards.
    for name in (
        "PIPER_VOICE_DIR", "POCKET_VOICE_DIR", "CURRENT_THEME", "SURFACE_BG", "CARD_BG", "ACCENT",
        "ACCENT_ACTIVE", "MUTED_TEXT", "TEXT_BG", "TEXT_BORDER", "READ_ALOUD_HIGHLIGHT",
    ):
        monkeypatch.setattr(app_module, name, getattr(app_module, name))
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        pytest.skip(f"no display available for real-window tests: {exc}")
    callback_errors: list[BaseException] = []
    root.report_callback_exception = lambda _type, value, _tb: callback_errors.append(value)
    live = RealApp(root, app_module.App(root))
    live.settle()
    yield live
    try:
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            # Not root.after_cancel(): that deletes the timer's command, and destroying
            # the window that owns it would then fail and leave this root behind.
            root.tk.call("after", "cancel", job)
        root.destroy()
    except tkinter.TclError:
        pass
    assert not callback_errors, f"Tk callbacks raised: {callback_errors!r}"


@pytest.fixture(scope="function")
def temp_dir():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


@pytest.fixture
def docx_path(temp_dir: Path) -> Path:
    import docx

    path = temp_dir / "test.docx"
    doc = docx.Document()
    doc.add_paragraph("Hello world.")
    doc.add_paragraph("Second paragraph with more content.")
    doc.save(str(path))
    return path


@pytest.fixture
def docx_empty_path(temp_dir: Path) -> Path:
    import docx

    path = temp_dir / "empty.docx"
    doc = docx.Document()
    doc.save(str(path))
    return path


@pytest.fixture
def docx_corrupt_path(temp_dir: Path) -> Path:
    path = temp_dir / "corrupt.docx"
    path.write_bytes(b"this is not a valid zip file")
    return path


@pytest.fixture
def odt_path(temp_dir: Path) -> Path:
    from odf.opendocument import OpenDocumentText
    from odf.text import P

    path = temp_dir / "test.odt"
    doc = OpenDocumentText()
    doc.text.addElement(P(text="ODT paragraph one."))
    doc.text.addElement(P(text="ODT paragraph two."))
    doc.save(str(path))
    return path


@pytest.fixture
def odt_empty_path(temp_dir: Path) -> Path:
    from odf.opendocument import OpenDocumentText

    path = temp_dir / "empty.odt"
    doc = OpenDocumentText()
    doc.save(str(path))
    return path


@pytest.fixture
def epub_path(temp_dir: Path) -> Path:
    from ebooklib import epub

    path = temp_dir / "test.epub"
    book = epub.EpubBook()
    book.set_title("Test Book")
    book.set_identifier("test123")
    book.set_language("en")

    chap1 = epub.EpubHtml(title="Chapter 1", file_name="chap1.xhtml", lang="en")
    chap1.content = "<h1>Chapter One</h1><p>This is chapter one content.</p>"
    book.add_item(chap1)

    chap2 = epub.EpubHtml(title="Chapter 2", file_name="chap2.xhtml", lang="en")
    chap2.content = "<h1>Chapter Two</h1><p>This is chapter two content.</p>"
    book.add_item(chap2)

    book.toc = (
        epub.Link("chap1.xhtml", "Chapter 1", "chap1"),
        epub.Link("chap2.xhtml", "Chapter 2", "chap2"),
    )
    book.spine = [chap1, chap2]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())

    epub.write_epub(str(path), book)
    return path


@pytest.fixture
def epub_empty_path(temp_dir: Path) -> Path:
    from ebooklib import epub

    path = temp_dir / "empty.epub"
    book = epub.EpubBook()
    book.set_title("Empty Book")
    book.set_identifier("empty123")
    book.set_language("en")
    book.spine = []
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(str(path), book)
    return path


@pytest.fixture
def pdf_empty_path(temp_dir: Path) -> Path:
    from pypdf import PdfWriter

    path = temp_dir / "empty.pdf"
    writer = PdfWriter()
    with open(str(path), "wb") as f:
        writer.write(f)
    return path


@pytest.fixture
def pdf_corrupt_path(temp_dir: Path) -> Path:
    path = temp_dir / "corrupt.pdf"
    path.write_bytes(b"this is not a valid pdf file")
    return path


@pytest.fixture
def docx_chapters_path(temp_dir: Path) -> Path:
    import docx

    path = temp_dir / "chapters.docx"
    doc = docx.Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph("This is the introduction text.")
    doc.add_paragraph("More intro content.")
    doc.add_heading("Methods", level=1)
    doc.add_paragraph("We used these methods.")
    doc.add_heading("A subsection", level=2)
    doc.add_paragraph("Some detail here.")
    doc.add_heading("Results", level=1)
    doc.add_paragraph("The results are in.")
    doc.save(str(path))
    return path


@pytest.fixture
def docx_nested_headings_path(temp_dir: Path) -> Path:
    import docx

    path = temp_dir / "nested.docx"
    doc = docx.Document()
    doc.add_heading("Part One", level=1)
    doc.add_paragraph("Part one content.")
    doc.add_heading("Section 1.1", level=2)
    doc.add_paragraph("Section 1.1 content.")
    doc.add_heading("Section 1.2", level=3)
    doc.add_paragraph("Section 1.2 content.")
    doc.add_heading("Part Two", level=1)
    doc.add_paragraph("Part two content.")
    doc.save(str(path))
    return path


@pytest.fixture
def docx_no_headings_path(temp_dir: Path) -> Path:
    import docx

    path = temp_dir / "no_headings.docx"
    doc = docx.Document()
    doc.add_paragraph("Just a paragraph.")
    doc.add_paragraph("Another paragraph.")
    doc.save(str(path))
    return path


@pytest.fixture
def odt_chapters_path(temp_dir: Path) -> Path:
    from odf.opendocument import OpenDocumentText
    from odf.text import H
    from odf.text import P

    path = temp_dir / "chapters.odt"
    doc = OpenDocumentText()
    doc.text.addElement(H(outlinelevel=1, text="Introduction"))
    doc.text.addElement(P(text="Introduction text goes here."))
    doc.text.addElement(P(text="More introduction."))
    doc.text.addElement(H(outlinelevel=1, text="Methods"))
    doc.text.addElement(P(text="Methods description."))
    doc.save(str(path))
    return path


@pytest.fixture
def epub_chapters_path(temp_dir: Path) -> Path:
    from ebooklib import epub

    path = temp_dir / "chapters.epub"
    book = epub.EpubBook()
    book.set_identifier("chapters123")
    book.set_language("en")

    chap1 = epub.EpubHtml(title="Chapter 1", file_name="chap1.xhtml", lang="en")
    chap1.content = "<h1>Introduction</h1><p>This is intro text.</p>"
    book.add_item(chap1)

    chap2 = epub.EpubHtml(title="Chapter 2", file_name="chap2.xhtml", lang="en")
    chap2.content = "<h2>Methods</h2><p>Methods text.</p><h3>Sub-method</h3><p>Sub-method text.</p>"
    book.add_item(chap2)

    book.toc = (epub.Link("chap1.xhtml", "Chapter 1", "chap1"),)
    book.spine = [chap1, chap2]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(str(path), book)
    return path
