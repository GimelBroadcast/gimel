# -*- coding: utf-8 -*-
"""
Language of the interfaces.

The program is written in English and its texts are also the key of the translation:
everything the user reads goes through tr() and, if the chosen language has it in its
table (gimel/locales/<code>.py), it comes out translated; if not, it comes out as it is.
Adding a language means adding its table and its line in LANGUAGES;
tools/check_locales.py tells which texts are missing.

    tr("Save changes")       the text, in the current language
    N_("On air")             the text as it is: it is only marked to be translated
                             later, with tr(), where it is drawn

N_() is for module constants (page names, audio kinds): they stay in English and are
translated when drawn, so changing the language needs no restart. The form schema works
the same way.

There is one language for the whole program (kept in the configuration): the window, the
web panel and the broadcast notices all follow it.
"""

from .locales import es

LANGUAGES = (("es", "Español"), ("en", "English"))      # (code, its own name for itself)

_TABLES = {"en": {}, "es": es.TEXTS}
_current = "en"
_table = _TABLES["en"]


def set(code: str) -> str:
    """Change the language. An unknown code leaves English. Returns the one in use."""
    global _current, _table
    _current = code if code in _TABLES else "en"
    _table = _TABLES[_current]
    return _current


def current() -> str:
    return _current


def table(code: str = "") -> dict:
    """The texts of a language (the current one if not given), for the web panel."""
    return _TABLES.get(code or _current, {})


def tr(text: str) -> str:
    return _table.get(text, text)


def N_(text: str) -> str:
    return text


def short_days() -> tuple:
    """The initials of the days, Monday to Sunday."""
    return tuple(tr("M T W T F S S").split())
