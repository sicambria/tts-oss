# FEATURE: More document formats in the converter and in Open text

## Goal
People can bring the documents they already have, without converting them first.
Both the document converter and the main window's Open command read the same formats:
PDF, DOCX, DOC, ODT, RTF, TXT, Markdown, HTML, EPUB, MOBI, AZW3, PPTX, PPT, and ODP.

## Approach
- `DocumentExtractor.SUPPORTED` stays the single list; dialogs and dispatch derive from it.
- DOC and RTF become a temporary DOCX through LibreOffice, so headings still split chapters.
- PPTX, PPT, and ODP become a temporary PDF through LibreOffice; each slide is a page.
- HTML and Markdown go through `html_text_blocks`; TXT uses one shared decoder.
- LibreOffice runs through `dubbing/proc.py` with its own profile, so Stop works and an open
  LibreOffice window does not interfere. A missing LibreOffice gives a clear message.
- Open text loads plain text at once, unchanged. Other documents load on a worker; current text
  is replaced only on success, and edits made meanwhile are asked about first.

## Out of scope
Spreadsheets (rarely meaningful aloud), OCR of scanned pages, FB2, and DRM-protected books.

## Standards & Guardrails Evidence
- [x] Tests / shift-left: extractor tests extend tests/test_document_extractor.py:297 and window tests extend tests/test_real_ui.py:143.
- [x] Reused patterns / grounding: HTML blocks app.py:1252, chapter grouping app.py:1295, process runner dubbing/proc.py:54, UI-thread delivery app.py:3092.
- [x] Security / privacy: documents stay local; converter arguments are a list without a shell, with a timeout, dubbing/proc.py:54. The Markdown floor is 3.8.1, the first version without GHSA-5wmx-573v-2qwq.
