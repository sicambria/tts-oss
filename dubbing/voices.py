"""Pick a voice that speaks the target language."""
from __future__ import annotations

from . import DUBBING_LANGUAGE_NAMES


def piper_voice_for_language(options: dict[str, dict[str, str]], language: str,
                             preferred: tuple[str, ...] = ()) -> tuple[str, str]:
    """Return (label, code) of an installed Piper voice for ``language``.

    ``preferred`` labels win when they speak the language, in the given order.
    """
    from app import piper_voices_for_language
    labels = piper_voices_for_language(options, language)
    if not labels:
        name = DUBBING_LANGUAGE_NAMES.get(language, language)
        raise ValueError(f"No Piper voice for {name} is installed yet. You can add one under "
                         "Voice > Get more voices…, or choose XTTS v2 as the engine.")
    label = next((choice for choice in preferred if choice in labels), labels[0])
    return label, options[label]["code"]
