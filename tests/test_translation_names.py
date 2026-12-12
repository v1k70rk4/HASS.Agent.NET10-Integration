"""Product and brand names stay as they are in every translation.

Home Assistant does not translate names: since 2026.12 its own interface says
"Marketplace" in every language. A text here that translates the name sends the
user to a page that is called something else on their screen.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components" / "hass_agent" / "translations"
)

# Names that a translation keeps letter for letter wherever the English text has them.
# "Home Assistant" is not in the list: a text can write it without the space (as the
# Chinese one does), which is a matter of spelling and not a translated name.
NAMES = ("Marketplace", "HACS", "HASS.Agent")

LANGUAGES = sorted(
    path.stem for path in TRANSLATIONS.glob("*.json") if path.stem != "en"
)


def _texts(node, prefix=""):
    """Yield every text of a translation file with its dotted key."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _texts(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(node, str):
        yield prefix, node


def _load(language: str) -> dict[str, str]:
    """Return the texts of one language by their dotted key."""
    content = (TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8")
    return dict(_texts(json.loads(content)))


def test_there_are_translations_to_check() -> None:
    """The check below would pass on an empty list, so the list is checked first."""
    assert {"hu", "zh-Hans"} <= set(LANGUAGES)


@pytest.mark.parametrize("language", LANGUAGES)
def test_names_are_not_translated(language: str) -> None:
    """A name in the English text is in the translated text too, unchanged."""
    english = _load("en")
    translated = _load(language)

    missing = [
        f"{key}: {name}"
        for key, text in english.items()
        if key in translated
        for name in NAMES
        if name in text and name not in translated[key]
    ]

    assert missing == []
