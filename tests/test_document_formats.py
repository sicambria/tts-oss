"""The formats added beyond DOCX, ODT, PDF, EPUB and MOBI, in the reader and in both windows."""
from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

import pytest

import app as app_module
from app import DocumentExtractor
from app import decode_text
from dubbing import proc

needs_libreoffice = pytest.mark.skipif(app_module.find_libreoffice() is None, reason="LibreOffice is not installed")


@pytest.fixture
def converter(monkeypatch):
    """Stand in for LibreOffice: ``converter.source`` is what it produces."""
    monkeypatch.setattr(app_module, "find_libreoffice", lambda: "soffice")

    class Converter:
        source: Path | None = None
        commands: list[list[str]] = []

        def run(self, cmd, timeout):
            self.commands = [*self.commands, cmd]
            if self.source is not None:
                target = cmd[cmd.index("--convert-to") + 1]
                out = Path(cmd[cmd.index("--outdir") + 1])
                shutil.copy(self.source, out / f"{Path(cmd[-1]).stem}.{target}")
            return subprocess.CompletedProcess(cmd, 0, "no filter found\n", "")

    fake = Converter()
    monkeypatch.setattr(app_module.proc, "run", fake.run)
    return fake


# --- reading -----------------------------------------------------------------


@pytest.mark.parametrize(("data", "expected"), [
    ("Tűz\r\nvíz".encode(), ("Tűz\nvíz", "utf-8")),
    ("Tűz".encode("utf-8-sig"), ("Tűz", "utf-8")),
    ("Tűz".encode("utf-16"), ("Tűz", "utf-16")),
    ("Café".encode("cp1252"), ("Café", "cp1252")),
    (b"\x81", ("\x81", "latin-1")),
])
def test_plain_text_is_decoded(data, expected):
    assert decode_text(data) == expected


@pytest.mark.parametrize("data", [b"PK\x03\x04\x00\x00", b"\xff\xfea"])
def test_files_that_are_not_text_are_refused(data):
    with pytest.raises(ValueError):
        decode_text(data)


def test_markdown_is_read_without_its_markup(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# One\n\nSome **bold** [link](https://example.org).\n\n## Two\n\n- item\n", encoding="utf-8")
    assert DocumentExtractor.extract_text(path) == "One\n\nSome bold link.\n\nTwo\n\nitem"
    assert DocumentExtractor.extract_chapters(path) == [("One", "Some bold link."), ("Two", "item")]
    assert DocumentExtractor.extract_chapters(path, "h1") == [("One", "Some bold link.\n\nTwo\n\nitem")]


@pytest.mark.parametrize("suffix", [".html", ".HTM"])
def test_html_uses_its_own_charset(tmp_path, suffix):
    path = tmp_path / f"page{suffix}"
    path.write_bytes('<meta charset="iso-8859-2"><script>no()</script><p>Tűz</p>'.encode("iso-8859-2"))
    assert DocumentExtractor.extract_text(path) == "Tűz"
    assert DocumentExtractor.extract_chapters(path) == [("", "Tűz")]


def test_text_files_split_at_chapter_lines(tmp_path):
    path = tmp_path / "book.txt"
    path.write_text("Opening.\n\nChapter 1\nFirst.\n\nChapter 2\nSecond.")
    assert [title for title, _text in DocumentExtractor.extract_chapters(path)] == ["", "Chapter 1", "Chapter 2"]


@pytest.mark.parametrize("name", ["old.doc", "old.rtf"])
def test_word_formats_keep_their_headings(tmp_path, converter, docx_chapters_path, name):
    path = tmp_path / name
    path.write_bytes(b"x")
    converter.source = docx_chapters_path
    assert DocumentExtractor.extract_chapters(path) == DocumentExtractor.extract_chapters(docx_chapters_path)
    assert DocumentExtractor.extract_text(path) == DocumentExtractor.extract_text(docx_chapters_path)
    assert all(any(arg.startswith("-env:UserInstallation=file:") for arg in cmd) for cmd in converter.commands)


@pytest.mark.parametrize("name", ["deck.pptx", "deck.ppt", "deck.odp"])
def test_slides_are_read_as_pages(tmp_path, converter, pdf_empty_path, monkeypatch, name):
    path = tmp_path / name
    path.write_bytes(b"x")
    converter.source = pdf_empty_path
    monkeypatch.setattr(DocumentExtractor, "_extract_pdf", staticmethod(lambda _p, a, b: f"slides {a}-{b}"))
    assert DocumentExtractor.extract_text(path) == "slides None-None"
    assert DocumentExtractor.extract_text(path, 2, 3) == "slides 2-3"


def test_azw3_is_read_like_mobi(tmp_path, monkeypatch):
    monkeypatch.setattr(DocumentExtractor, "_extract_mobi", staticmethod(lambda _path: "book"))
    assert DocumentExtractor.extract_text(tmp_path / "book.azw3") == "book"


def test_conversion_problems_are_explained(tmp_path, converter, monkeypatch):
    path = tmp_path / "old.doc"
    path.write_bytes(b"x")
    with pytest.raises(RuntimeError, match="LibreOffice could not convert old.doc. no filter found"):
        DocumentExtractor.extract_text(path)
    monkeypatch.setattr(app_module, "find_libreoffice", lambda: None)
    with pytest.raises(RuntimeError, match="DOC file needs LibreOffice"):
        DocumentExtractor.extract_text(path)
    monkeypatch.setattr(app_module.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="EPUB file needs Calibre"):
        DocumentExtractor.extract_text(tmp_path / "book.epub", 1, 2)


def test_random_bytes_are_not_passed_to_libreoffice(tmp_path, converter):
    path = tmp_path / "old.doc"
    path.write_bytes(b"\x07\x00\x93junk" * 50)
    with pytest.raises(RuntimeError, match="old.doc is damaged or is not a DOC document"):
        DocumentExtractor.extract_text(path)
    assert not converter.commands


def test_libreoffice_is_found_where_windows_installs_it(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module.shutil, "which", lambda _name: None)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    installed = tmp_path / "LibreOffice" / "program" / "soffice.exe"
    installed.parent.mkdir(parents=True)
    installed.touch()
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    if not Path("/Applications/LibreOffice.app").exists():
        assert app_module.find_libreoffice() == str(installed)


def test_file_dialog_offers_every_format():
    types = dict(DocumentExtractor.file_types())
    assert set(types["All supported documents"].split()) == {f"*{ext}" for ext in DocumentExtractor.SUPPORTED}
    assert types["HTML files"] == "*.html *.htm"


@needs_libreoffice
@pytest.mark.parametrize("suffix", ["doc", "rtf"])
def test_real_word_files_round_trip(tmp_path, suffix):
    import docx

    document = docx.Document()
    document.add_heading("Első fejezet", 1)
    document.add_paragraph("Tűz és víz.")
    document.add_heading("Második", 1)
    document.add_paragraph("Vége.")
    original = tmp_path / "őszi mese.docx"
    document.save(str(original))
    path = DocumentExtractor._convert(original, tmp_path, suffix)
    assert DocumentExtractor.extract_chapters(path) == [("Első fejezet", "Tűz és víz."), ("Második", "Vége.")]
    assert "Tűz és víz." in DocumentExtractor.extract_text(path, 1, 1)


# --- the two windows ---------------------------------------------------------


@pytest.fixture
def opening(real_app, tmp_path, monkeypatch):
    """Open a document whose reading waits for ``gate`` and then gives ``result``."""
    real_app.gate = threading.Event()
    real_app.result = "From the document."
    source = tmp_path / "book.docx"

    def extract(path):
        real_app.gate.wait(10)
        if isinstance(real_app.result, Exception):
            raise real_app.result
        return real_app.result

    monkeypatch.setattr(DocumentExtractor, "extract_text", staticmethod(extract))
    monkeypatch.setattr(app_module, "ask_open_file_top", lambda *_a, **_k: str(source))
    real_app.errors = []
    monkeypatch.setattr(app_module, "show_error", lambda _w, _title, message: real_app.errors.append(message))
    real_app.finish = lambda: (
        real_app.gate.set(), real_app.run_until(lambda: real_app.app.document_import_worker is None))
    yield real_app
    real_app.gate.set()


def test_opening_a_document_fills_the_editor(opening):
    ui = opening.app
    ui.load_text_file()
    assert str(ui.load_button.cget("state")) == "disabled"
    ui.load_text_file()  # a second one waits its turn
    opening.finish()
    opening.settle()
    assert ui.get_text_content() == "From the document."
    assert not ui._text_dirty and not opening.errors
    assert str(ui.load_button.cget("state")) == "normal"


@pytest.mark.parametrize("result", [RuntimeError("broken file"), "  \n"])
def test_a_document_that_cannot_be_read_keeps_the_text(opening, monkeypatch, result):
    ui = opening.app
    ui.text.insert("1.0", "Mine.")
    opening.settle()
    monkeypatch.setattr(app_module, "ask_yes_no", lambda *_a, **_k: True)
    opening.result = result
    ui.load_text_file()
    opening.finish()
    assert ui.get_text_content() == "Mine."
    assert ui._text_dirty, "the text is still unsaved"
    assert len(opening.errors) == 1


@pytest.mark.parametrize(("discard", "expected"), [(False, "Typed meanwhile."), (True, "From the document.")])
def test_typing_while_a_document_is_read_is_asked_about(opening, monkeypatch, discard, expected):
    ui = opening.app
    ui.load_text_file()
    ui.text.insert("1.0", "Typed meanwhile.")
    opening.settle()
    monkeypatch.setattr(app_module, "ask_yes_no", lambda *_a, **_k: discard)
    opening.finish()
    assert ui.get_text_content() == expected


def test_stop_ends_a_running_conversion_without_blaming_the_document(real_app, tmp_path, monkeypatch):
    path = tmp_path / "old.doc"
    path.write_bytes(b"x")
    real_app.app.open_document_wizard()
    wizard = real_app.app.doc_wizard
    wizard.documents.append(path)
    wizard._refresh_tree()
    wizard.output_folder.set(str(tmp_path / "out"))
    started = threading.Event()

    def slow(_path, **_kwargs):
        started.set()
        while True:
            proc.check_stop()

    monkeypatch.setattr(DocumentExtractor, "extract_text", staticmethod(slow))
    wizard._start_processing()
    real_app.run_until(started.is_set)
    wizard.stop_event.set()
    real_app.run_until(lambda: not wizard._processing)
    assert not wizard._failed_documents
    assert wizard.doc_status == {path: "Stopped"}
