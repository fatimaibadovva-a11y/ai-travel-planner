"""Text normalisation shared by every layer that matches user-typed names."""

import unicodedata

_COMBINING_DOT_ABOVE = "\u0307"


def normalize_name(value: str) -> str:
    """Normalise a name for matching: Unicode NFC, case-folded, single spaces.

    ``str.lower()`` turns the Azerbaijani/Turkish capital ``İ`` into ``i`` + a combining
    dot (U+0307), which would never match a lowercase ``i``. The combining dot is removed,
    so ``"İsmayıllı"`` becomes ``"ismayıllı"``.
    """
    folded = unicodedata.normalize("NFC", value).casefold().replace(_COMBINING_DOT_ABOVE, "")
    return " ".join(folded.split())
