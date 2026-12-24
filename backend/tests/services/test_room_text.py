"""Text cleaning for names and titles (spec section 7, `clean_label`)."""
from __future__ import annotations

import pytest

from app.services.room_text import (
    NAME_FALLBACK, NAME_MAX, TITLE_FALLBACK, TITLE_MAX, clean_label, clean_name, clean_title,
)

# The payload list the spec names (10.3). Markup is not rewritten (clients render it
# as text); what must go is everything that changes how text is drawn or hides it.
PAYLOADS = [
    "<img src=x onerror=alert(1)>",
    "<script>alert(1)</script>",
    "javascript:alert(1)",
    "\"'><svg onload=1>",
    "evil\u202eexe.txt",
    "zero\u200b\u200c\u200d\u2060width",
    "A" * 10_000,
    "family \U0001F468\u200d\U0001F469\u200d\U0001F467",
    "null\x00byte",
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_payloads_come_out_clean_and_bounded(payload):
    for fn, limit in ((clean_name, NAME_MAX), (clean_title, TITLE_MAX)):
        out = fn(payload)
        assert len(out) <= limit
        for ch in out:
            assert ch not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
            assert ch not in "\u200b\u200c\u200d\u2060\x00"
            assert ord(ch) >= 32


def test_bidi_zero_width_and_controls_are_removed():
    assert clean_label("a\u202eb\u2066c\u2069d", 64, "x") == "abcd"
    assert clean_label("a\u200bb\u200cc\u200dd\u2060e", 64, "x") == "abcde"
    assert clean_label("a\x00b\x07c\nd\re\tf", 64, "x") == "abcdef"


def test_whitespace_runs_collapse_and_edges_trim():
    assert clean_label("  Jon    Fourneau  ", 64, "x") == "Jon Fourneau"


def test_cut_is_by_code_point_not_byte():
    s = "\U0001F600" * 100
    out = clean_label(s, 64, "x")
    assert out == "\U0001F600" * 64
    assert len(clean_title("t" * 400)) == TITLE_MAX


def test_nfc_normalisation():
    assert clean_label("e\u0301", 64, "x") == "\u00e9"


@pytest.mark.parametrize("empty", ["", "   ", "\u200b\u202e", "\x00\x01", None, 5])
def test_empty_after_cleaning_gets_the_fallback(empty):
    assert clean_name(empty) == NAME_FALLBACK == "Someone"
    assert clean_title(empty) == TITLE_FALLBACK == "Untitled"


def test_markup_is_kept_as_text_not_executed():
    # The cleaner is the second layer; it must not pretend to sanitise HTML.
    assert clean_name("<b>Bob</b>") == "<b>Bob</b>"
