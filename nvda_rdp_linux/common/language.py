"""Languages: the user's locale and the forms NVDA and Speech Dispatcher use.

NVDA writes languages ``fr_FR``, Speech Dispatcher ``fr-FR``.

RDAccess reports the language of the client's local synthesizer
(``synth.language``); the remote NVDA uses it for automatic language
switching, symbol processing and character descriptions.  Speech
Dispatcher's own default language is not a reliable equivalent: screen
readers such as Orca set their voice per connection, and the global default
often stays ``en-US``.  The user's locale is used instead, on both sides,
following the POSIX precedence for messages: ``LC_ALL``, then
``LC_MESSAGES``, then ``LANG``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

DEFAULT_LANGUAGE = "en"
_LOCALE_VARIABLES = ("LC_ALL", "LC_MESSAGES", "LANG")


def locale_to_language(value: str) -> str | None:
    """Turn ``fr_FR.UTF-8@euro`` into NVDA's ``fr_FR``; None for C/POSIX."""
    language = value.split(".", 1)[0].split("@", 1)[0]
    if language in ("", "C", "POSIX"):
        return None
    return language


def system_language(environ: Mapping[str, str] = os.environ) -> str:
    """The language of the user's locale, as NVDA writes it."""
    for variable in _LOCALE_VARIABLES:
        value = environ.get(variable)
        if value:
            return locale_to_language(value) or DEFAULT_LANGUAGE
    return DEFAULT_LANGUAGE


def primary_language(language: str | None) -> str:
    """``fr`` for ``fr_FR``, ``fr-FR`` or ``FR``; empty without a language."""
    return (language or "").replace("_", "-").split("-")[0].lower()


def nvda_language(language: str | None) -> str | None:
    """NVDA's ``fr_FR`` for Speech Dispatcher's ``fr-FR``; None without a language."""
    if not language or language == "NULL":
        return None
    parts = language.replace("_", "-").split("-")
    if len(parts) > 1:
        return f"{parts[0].lower()}_{parts[1].upper()}"
    return parts[0].lower()


def speechd_language(language: str | None) -> str:
    """Speech Dispatcher's ``fr-FR`` for NVDA's ``fr_FR``; the locale's
    primary language without one."""
    if not language:
        return primary_language(system_language())
    return language.replace("_", "-")
