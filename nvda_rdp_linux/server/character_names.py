# SPDX-License-Identifier: GPL-2.0-or-later

"""The spoken names of whitespace characters, for the speech module.

A synthesizer names punctuation in character mode but leaves whitespace
silent: measured on espeak-ng (French voice, ``say-as interpret-as="characters"``,
the SSML NVDA's espeak driver emits for ``CharacterModeCommand``,
source/synthDrivers/espeak.py:198-199), space, tab, newline and the Unicode
spaces are all silent there, and the no-break space is named in English.

NVDA's own speech framework names characters before the synthesizer, through
its symbol dictionaries (source/locale/*/symbols.dic), but RDAccess speaks
sequences at the synthesizer level (remoteSpeechHandler.py:93) and bypasses
that step.  The module therefore sends the name as text for the whitespace
that character mode cannot name.

The table mirrors the "Whitespace" entries of NVDA's symbol dictionaries,
French and English; any other language falls back to English, as NVDA's
symbol processing does (source/characterProcessing.py:737-739).
"""

from __future__ import annotations

from ..common.language import primary_language

# The "Whitespace" entries of source/locale/fr/symbols.dic and
# source/locale/en/symbols.dic (NVDA), by primary language.
WHITESPACE_NAMES: dict[str, dict[str, str]] = {
    "fr": {
        "\0": "nul",
        "\t": "tab",
        "\n": "nouvelle ligne",
        "\x0b": "tabulation verticale",
        "\x0c": "saut de page",
        "\r": "retour chariot",
        " ": "espace",
        "\xa0": "espace insécable",
    },
    "en": {
        "\0": "blank",
        "\t": "tab",
        "\n": "line feed",
        "\x0c": "page break",
        "\r": "carriage return",
        " ": "space",
        "\xa0": "space",
    },
}


def whitespace_name(character: str, language: str | None) -> str | None:
    """The spoken name of a single whitespace character, else None.

    ``language`` accepts NVDA's (``fr_FR``) and Speech Dispatcher's (``fr-FR``)
    forms.  A language without a table, or a character without an entry in
    it, falls back to English.
    """
    if len(character) != 1:
        return None
    tables = (WHITESPACE_NAMES.get(primary_language(language)), WHITESPACE_NAMES["en"])
    for table in tables:
        if table is not None and character in table:
            return table[character]
    return None
