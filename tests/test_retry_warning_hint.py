# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""The one-line retry warning: guidance must not be truncated away.

A provider may append a diagnosis after the vendor error dump (the
model-not-found hint). The warning used to slice the raw text from the front,
so the dump ate the whole budget and the spinner showed no guidance at all.
"""

from yaha.core.agent import _shorten_failure_hint


def test_prefers_the_hint_line_over_the_vendor_dump():
    dump = "Error calling bytedance: Error code: 404 - a very long vendor dump " * 6
    text = dump + "\nhint: model 'x' is not valid; ids this key can see: y"

    shown = _shorten_failure_hint(text)

    assert shown.startswith("hint:")
    assert "ids this key can see" in shown
    assert len(shown) <= 200


def test_short_text_is_returned_unchanged():
    text = "Error calling bytedance: upstream 500"
    assert _shorten_failure_hint(text) == text


def test_long_text_without_hint_is_truncated_to_the_limit():
    shown = _shorten_failure_hint("x" * 500, limit=40)

    assert len(shown) <= 40
    assert shown.endswith("...")


def test_empty_hint_has_a_readable_fallback():
    assert _shorten_failure_hint("") == "API call failed"
    assert _shorten_failure_hint(None) == "API call failed"
