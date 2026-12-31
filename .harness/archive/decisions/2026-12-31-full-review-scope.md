# Whole-app review: scope and design choices

**Date:** 2026-12-31
**Context:** An open-ended request to review and improve UI, quality, UX, coverage, docs and guardrails, with choices left to best judgement.

## Options considered

- **New toolkit (Qt, CustomTkinter)** — larger visual ceiling, but a rewrite of about 4,000 lines of UI, a new heavy dependency, and a loss of the behaviour the suite already protects.
- **Split `app.py` into modules** — worthwhile, yet the tests patch `app.*` names throughout; mixing a move with behaviour fixes would make both hard to review.
- **Keep the coverage exclusions** — keeps a comfortable number and leaves the riskiest code unmeasured.

## Decision

1. Stay on ttk with the `clam` base and give it one complete theme layer.
2. Keep `app.py` in one file for this change.
3. Use a native menu bar. It is reachable by keyboard and frees the toolbar for the main task.
4. Keep the log hidden until asked for, and remember the choice. The status line always stays visible.
5. Remove class-level coverage exclusions and hold the 85% push gate on the honest figure.
6. Add a separate `tests.yml` workflow. The managed `kaizen-gate.yml` received setup steps later; see `2026-12-31-ci-gate-on-fresh-clones.md`.
7. Never replace an existing audio file unless the person chose that exact file in a save dialog. Automatic names get a numbered suffix instead of another question.
8. Run window tests on a private virtual display so they never interrupt someone's desktop.

9. Draw icons with Pillow at the screen's scale. It is a light dependency most installations already had, and it gives crisp, recolourable shapes.
10. Ask one question on exit that names everything at risk, instead of several dialogs in a row.
11. Offer one Reset button in Settings; the second one on the Advanced tab did the same thing.
12. Describe the learning options by what they do ("Pattern", "Part to swap") instead of internal names.

## Left for later

- `app.py` is still one large file. Splitting it is safest as a change of its own.
- `transformers` stays at 4.46.3 until Coqui TTS can be replaced (see the CI decision record).
- The suggested file name at startup is always `speech.mp3`; the save dialog follows the chosen format.
- Czech ordinals such as "2. den" are read as plain numbers.
- Closing the document converter lets the engine finish its current passage in the background.
- Not tried: the optional Japanese packages, `setup.ps1` and `install.bat`, macOS, and complete dubbing runs with real models.

## Rationale

The largest harm found was lost work and unreadable text. Both can be fixed inside the current structure, with tests that keep them fixed.

## Related

docs/plans/done/2026-12-31_IMPROVEMENT_full-review-ui-quality.md, pyproject.toml, .github/workflows/tests.yml
