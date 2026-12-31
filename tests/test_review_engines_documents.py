"""Regression tests: document extraction keeps every word, in reading order."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import DocumentExtractor
from app import chapters_from_blocks
from app import html_text_blocks


@pytest.fixture
def shuffled_epub(tmp_path):
    """A book whose files are stored 2, 1 but read 1, 2, with nested markup and a contents page."""
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier("review")
    book.set_title("Review")
    book.set_language("en")
    pages = {}
    for number in (2, 1):
        page = epub.EpubHtml(title=f"Entry {number}", file_name=f"c{number}.xhtml")
        page.content = (
            f"<html><head><title>File {number}</title></head><body><section><h1>Chapter {number}</h1>"
            f"<div><p>H<b>e</b>llo {number},<br/>second line.</p></div></section></body></html>"
        )
        book.add_item(page)
        pages[number] = page
    book.toc = [pages[1], pages[2]]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", pages[1], pages[2]]
    path = tmp_path / "book.epub"
    epub.write_epub(str(path), book)
    return path


def test_epub_text_follows_the_spine_without_navigation_or_split_words(shuffled_epub):
    assert DocumentExtractor.extract_text(shuffled_epub) == (
        "Chapter 1\n\nHello 1,\nsecond line.\n\nChapter 2\n\nHello 2,\nsecond line."
    )


def test_epub_chapters_are_found_inside_nested_markup(shuffled_epub):
    assert DocumentExtractor.extract_chapters(shuffled_epub) == [
        ("Chapter 1", "Hello 1,\nsecond line."),
        ("Chapter 2", "Hello 2,\nsecond line."),
    ]


def test_html_blocks_ignore_comments_and_scripts_and_keep_loose_text():
    markup = "<!DOCTYPE html>loose<!-- hidden --><script>x()</script><ul><li>one</li><li>two</li></ul><h2>Sub</h2>"
    assert html_text_blocks(markup) == [(None, "loose"), (None, "one"), (None, "two"), (2, "Sub")]


@pytest.fixture
def rich_odt(tmp_path):
    from odf.opendocument import OpenDocumentText
    from odf.text import H
    from odf.text import List
    from odf.text import ListItem
    from odf.text import P

    doc = OpenDocumentText()
    doc.text.addElement(P(text="Opening."))
    doc.text.addElement(H(outlinelevel=1, text="Heading One"))
    entry = ListItem()
    entry.addElement(P(text="List entry."))
    entries = List()
    entries.addElement(entry)
    doc.text.addElement(entries)
    doc.text.addElement(H(outlinelevel=2, text="Subheading"))
    doc.text.addElement(P(text="Closing."))
    path = tmp_path / "rich.odt"
    doc.save(str(path))
    return path


def test_odt_text_includes_headings_and_lists_in_order(rich_odt):
    assert DocumentExtractor.extract_text(rich_odt) == "\n\n".join(
        ["Opening.", "Heading One", "List entry.", "Subheading", "Closing."]
    )


def test_odt_chapters_keep_list_items_and_deeper_headings(rich_odt):
    assert DocumentExtractor.extract_chapters(rich_odt, "h1") == [
        ("", "Opening."),
        ("Heading One", "List entry.\n\nSubheading\n\nClosing."),
    ]


def test_docx_tables_are_read_in_place_and_merged_cells_once(tmp_path):
    import docx

    doc = docx.Document()
    doc.add_heading("Prices", 1)
    table = doc.add_table(2, 2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Fruit"
    table.cell(1, 0).text = "Apple"
    table.cell(1, 1).text = "One"
    doc.add_paragraph("After.")
    path = tmp_path / "table.docx"
    doc.save(str(path))

    assert DocumentExtractor.extract_text(path) == "Prices\n\nFruit\n\nApple\n\nOne\n\nAfter."
    assert DocumentExtractor.extract_chapters(path) == [("Prices", "Fruit\n\nApple\n\nOne\n\nAfter.")]


class _Reader:
    """The slice of pypdf.PdfReader that outline extraction uses."""

    def __init__(self, pages, outline):
        self.pages = [SimpleNamespace(extract_text=lambda text=text: text) for text in pages]
        self.outline = outline

    def get_destination_page_number(self, item):
        if item.page == "broken":
            raise ValueError("broken destination")
        return item.page


def _entry(title, page):
    return SimpleNamespace(title=title, page=page)


def test_pdf_outline_keeps_the_preface_and_both_titles_on_a_shared_page():
    reader = _Reader(
        ["Preface.", "Alpha and beta.", "Gamma."],
        [_entry("Alpha", 1), [_entry("Beta", 1)], _entry("", 0), _entry("Lost", None), _entry("Bad", "broken"),
         _entry("Gamma", 2)],
    )
    assert DocumentExtractor._extract_pdf_chapters_from_outline(reader) == [
        ("", "Preface."),
        ("Alpha / Beta", "Alpha and beta."),
        ("Gamma", "Gamma."),
    ]


def test_pdf_outline_page_range_stays_within_the_requested_pages():
    reader = _Reader(["One.", "Two.", "Three."], [_entry("First", 0), _entry("Third", 2)])
    assert DocumentExtractor._extract_pdf_chapters_from_outline(reader, from_page=2, to_page=2) == [("First", "Two.")]


def test_pdf_heading_patterns_keep_the_text_before_the_first_heading(monkeypatch, tmp_path):
    text = "A few opening words.\nChapter 1\nOne.\nChapter 2\nTwo."
    monkeypatch.setattr(DocumentExtractor, "_extract_pdf", staticmethod(lambda *args, **kwargs: text))
    assert DocumentExtractor._extract_pdf_chapters_by_pattern(tmp_path / "x.pdf") == [
        ("", "A few opening words."),
        ("Chapter 1", "Chapter 1\nOne."),
        ("Chapter 2", "Chapter 2\nTwo."),
    ]


def test_mobi_html_does_not_split_words(monkeypatch, tmp_path):
    import mobi

    page = tmp_path / "unpacked" / "book.html"
    page.parent.mkdir()
    page.write_text("<p>H<i>e</i>llo.</p><p>Again.</p>", encoding="utf-8")
    monkeypatch.setattr(mobi, "extract", lambda _path: (str(page.parent), str(page)))
    assert DocumentExtractor.extract_text(tmp_path / "book.mobi") == "Hello.\n\nAgain."
    assert not page.parent.exists()


def test_headings_in_a_row_and_at_the_end_are_kept():
    blocks = [(1, "Part One"), (2, "Chapter 1"), (None, "Text."), (1, "The End")]
    assert chapters_from_blocks(blocks, None) == [("Part One / Chapter 1", "Text.\n\nThe End")]
