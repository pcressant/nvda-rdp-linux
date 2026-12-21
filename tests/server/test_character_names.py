"""The spoken names of whitespace characters (server/character_names.py)."""

from __future__ import annotations

import pytest

from nvda_rdp_linux.server.character_names import whitespace_name


@pytest.mark.parametrize(
    ("character", "language", "expected"),
    [
        (" ", "fr_FR", "espace"),
        (" ", "fr-FR", "espace"),
        (" ", "fr", "espace"),
        (" ", "en_US", "space"),
        (" ", None, "space"),
        (" ", "", "space"),
        # Other languages fall back to English, as NVDA's symbol processing does.
        (" ", "de_DE", "space"),
        ("\t", "fr", "tab"),
        ("\n", "fr", "nouvelle ligne"),
        ("\r", "fr", "retour chariot"),
        ("\x0c", "fr", "saut de page"),
        ("\x0b", "fr", "tabulation verticale"),
        ("\xa0", "fr", "espace insécable"),
        ("\xa0", "en", "space"),
        # The English dictionary has no entry for the vertical tab, and NVDA's
        # own dictionaries do not fall back to French either.
        ("\x0b", "en", None),
        # Not whitespace, or not a single character: left to the synthesizer.
        (".", "fr", None),
        ("a", "fr", None),
        ("  ", "fr", None),
        ("", "fr", None),
    ],
)
def test_whitespace_name(character: str, language: str | None, expected: str | None) -> None:
    assert whitespace_name(character, language) == expected
