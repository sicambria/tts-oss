# IMPROVEMENT: whole-app review — trustworthy output, readable UI, honest coverage

**Type:** IMPROVEMENT
**Date:** 2026-12-31
**Branch:** `kaizen/full-review`
**Status:** Done

## Why

People trust this app with their documents, their voices, and hours of processing
time. A whole-app review (three independent code reviews plus rendered screenshots of
every window in every theme) found places where that trust is not yet earned:

- **Work can be lost.** Cancelling "Save Audio As…" still generates and replaces the
  previous file; documents with the same name overwrite one another; one unreadable
  document ends a whole batch; Ctrl+Q leaves without asking.
- **Parts of the UI cannot be read.** Field text is black on near-black in the dark
  theme, the high-contrast theme uses black on dark blue, sidebar dropdowns are cut to
  three letters, and the Stop button is clipped off the toolbar at 1280 px.
- **The numbers were kinder than the truth.** Coverage reported 88% while leaving out
  every window class; measured without exclusions it is 65%. No CI job ran the suite.

## Scope and definition of done

1. Every confirmed high or medium finding is fixed with a regression test, or listed in
   the decision record with the reason it is left for later.
2. Every theme meets WCAG AA for text (4.5:1), and 3:1 for icons and focus, checked by a test.
3. At 900×650 and 1280×800, no control in the main window is clipped, checked by a test.
4. Coverage has no class-level exclusions, and the 85% push gate holds on the honest figure.
5. CI runs lint, the full suite with the coverage gate, and renders every window.
6. README, AGENTS, KNOWN_ISSUES and ANTIPATTERNS describe the app as it now is.

Out of scope: replacing tkinter/ttk, splitting `app.py` into modules, new engines.
The reasons are in the decision record.

## Approach

- **Theme layer:** `apply_theme` becomes the one place that styles every ttk and classic
  widget, including menus, dropdown lists, scrollbars, and disabled and focus states.
- **Layout:** native menu bar (keyboard reachable), short toolbar, stacked labels in the
  options panel, a slim status bar with an optional log, practice controls only when useful.
- **Behaviour:** no silent overwrite, per-document failure isolation, safe exits, atomic
  voice downloads, settings that take effect when applied.
- **Tests:** a `real_app` fixture drives the real windows on a private virtual display.

## Test plan

- New real-window tests in `tests/`, plus the full suite in the project venv and in the
  light CI environment.
- Before/after screenshots of all windows, themes, and both sizes, reviewed by eye.
- `node .harness/scripts/verify.mjs`, `ruff check .`, `git diff --check` before merging.

## Risks and rollback

- Layout changes may surprise people who know the old toolbar. Shortcuts keep their
  meaning and every former menu item keeps a home. Rollback is reverting the merge commit.
- Settings files stay compatible: new keys have defaults and old keys are still read.

## Standards & Guardrails Evidence

- [x] Tests / shift-left: the real-window harness is at tests/conftest.py:1; the gates that enforce coverage are .githooks/pre-push:1 and .githooks/pre-commit:14.
- [x] Reused patterns / grounding: extends the existing THEMES registry at app.py:510 and `apply_theme` at app.py:633, and the geometry helper at app.py:375; no new UI toolkit.
- [x] Security / privacy: voice downloads are atomic and size-checked at app.py:2297; test and screenshot runs redirect settings so personal paths never reach the repository.

## Outcome

- Coverage without class-level exclusions rose from 65% to 95%.
- Every window was rendered and viewed in all three themes; contrast is checked by tests.
- `kaizen-gate` failed on every recorded GitHub run; its steps now pass on a fresh local clone.
- Real speech engines were exercised only for XTTS, and only for producing audio of the right
  length. Windows, macOS, and full dubbing runs with real models were not tried.
