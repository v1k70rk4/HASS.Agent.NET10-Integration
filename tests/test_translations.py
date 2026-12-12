"""Guard the translations against placeholder drift.

HA validates the placeholders of a localized string against the English source at
startup. A mismatch does not crash the integration, but it logs

    Validation of translation placeholders for localized (zh-Hans) string ... failed

on every boot and leaves the user with a broken message inside the repair dialog,
which is exactly where they are told how to migrate.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

TRANSLATIONS = Path(__file__).parents[1] / "custom_components" / "hass_agent" / "translations"
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _flatten(node, prefix=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _flatten(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(node, str):
        yield prefix, node


def _load(language):
    return dict(_flatten(json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))))


@pytest.mark.parametrize("language", sorted(p.stem for p in TRANSLATIONS.glob("*.json") if p.stem != "en"))
def test_placeholders_match_english(language: str) -> None:
    """Every translated string must use the same placeholders as the English one."""
    english = _load("en")
    translated = _load(language)

    mismatches = []
    for key, source in english.items():
        if key not in translated:
            continue
        expected = set(PLACEHOLDER.findall(source))
        actual = set(PLACEHOLDER.findall(translated[key]))
        if expected != actual:
            mismatches.append(f"{key}: expected {sorted(expected)}, got {sorted(actual)}")

    assert not mismatches, f"{language}.json placeholder mismatch:\n" + "\n".join(mismatches)