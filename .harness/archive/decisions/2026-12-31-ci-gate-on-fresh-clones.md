# Make the harness gate workflow runnable on a fresh clone

**Date:** 2026-12-31
**Context:** Every recorded `kaizen-gate` run on GitHub failed at its first step. The doctor expects `core.hooksPath`, which is local git configuration that a clone never carries. The last step also needs the project's `.venv`, which a clone does not have either. The gates in between never ran.

## Decision

1. Prepare both in `.github/workflows/kaizen-gate.yml` before the doctor runs. This only adds steps; no gate was removed or loosened. It replaces the earlier choice to leave that managed file unchanged, so a future `kaizen init` may ask to reconcile it.
2. Raise `pypdf` to 7.2 or newer and `pytest` to 9.0.3 or newer. The weekly dependency scan listed known problems in the older versions, and people open documents from many sources with this app.
3. State the Python range as 3.10 to 3.11. Pocket TTS already required 3.10, so a 3.9 setup could not finish.
4. Leave `osv-scan` failing for `transformers` 4.46.3. Coqui TTS 0.22.0 is only known to work with that version. Hiding the finding would make the scan look better than the situation is.

## Follow-up

Moving to the maintained Coqui fork (`coqui-tts`) could allow a newer `transformers`. It needs a real listening test in every XTTS language, so it deserves its own change.

## Related

.github/workflows/kaizen-gate.yml, .github/workflows/osv-scan.yml, requirements.txt, setup.sh, setup.ps1
