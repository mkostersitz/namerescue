"""Sanitizer unit tests (SPEC 4.6, WP-00 acceptance #2)."""

from __future__ import annotations

import unicodedata

import pytest

from namerescue.core.sanitize import MAX_PATH, sanitize_stem

ILLEGAL_CHARS = '<>:"/\\|?*'
RESERVED_NAMES = ["CON", "PRN", "NUL", "COM1", "LPT1", "AUX"]


# --------------------------------------------------------------------------
# Illegal / control characters
# --------------------------------------------------------------------------


@pytest.mark.parametrize("ch", list(ILLEGAL_CHARS))
def test_illegal_char_removed_from_result(ch: str) -> None:
    result = sanitize_stem(f"a{ch}b")
    assert ch not in result


def test_all_illegal_chars_together() -> None:
    stem = "a<b>c:d\"e/f\\g|h?i*j"
    result = sanitize_stem(stem)
    for ch in ILLEGAL_CHARS:
        assert ch not in result
    # letters survive, separated by collapsed whitespace
    assert result == "a b c d e f g h i j"


def test_control_chars_stripped_without_leaving_gaps() -> None:
    stem = "a\x00\x01\x02b\x1fend\x7f"
    result = sanitize_stem(stem)
    assert result == "abend"
    for cp in range(0x00, 0x20):
        assert chr(cp) not in result
    assert "\x7f" not in result


def test_whitespace_collapsed() -> None:
    result = sanitize_stem("too     many    spaces")
    assert result == "too many spaces"


# --------------------------------------------------------------------------
# Reserved DOS device names
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", RESERVED_NAMES)
def test_reserved_name_bare_is_prefixed(name: str) -> None:
    result = sanitize_stem(name)
    assert result == f"_{name}"


@pytest.mark.parametrize("name", RESERVED_NAMES)
def test_reserved_name_lowercase_is_prefixed(name: str) -> None:
    result = sanitize_stem(name.lower())
    assert result == f"_{name.lower()}"


@pytest.mark.parametrize("name", RESERVED_NAMES)
def test_reserved_name_with_extension_is_prefixed(name: str) -> None:
    # Simulates a stem that still carries a dotted suffix (e.g. caller
    # passed a raw candidate containing a dot); only the leading token
    # before the first dot is checked against the reserved list.
    stem = f"{name}.report"
    result = sanitize_stem(stem)
    assert result == f"_{stem}"


def test_non_reserved_lookalike_is_untouched() -> None:
    # "console" is not "con": must not be prefixed.
    result = sanitize_stem("console")
    assert result == "console"
    result2 = sanitize_stem("nullable")
    assert result2 == "nullable"


# --------------------------------------------------------------------------
# 240-char path cap
# --------------------------------------------------------------------------


def test_default_stem_capped_at_120() -> None:
    long_stem = "x" * 300
    result = sanitize_stem(long_stem)
    assert len(result) <= 120
    assert result == "x" * 120


def test_path_budget_shrinks_stem_when_dir_is_long() -> None:
    long_stem = "abcdefghij" * 40  # 400 chars
    dir_len = 200
    ext_len = 4
    result = sanitize_stem(long_stem, dir_len=dir_len, ext_len=ext_len)
    budget = MAX_PATH - dir_len - ext_len
    assert len(result) <= budget
    assert dir_len + len(result) + ext_len <= MAX_PATH


def test_path_budget_floor_is_never_below_8() -> None:
    # dir_len + ext_len would force a negative/zero budget without the floor.
    result = sanitize_stem("abcdefghijklmnopqrstuvwxyz", dir_len=235, ext_len=5)
    assert result == "abcdefgh"
    assert len(result) == 8


def test_full_destination_path_under_cap_when_budget_not_floored() -> None:
    # For dir_len small enough that the 8-char minimum stem doesn't kick in,
    # the full destination path stays under MAX_PATH.
    for dir_len in (0, 50, 150, 200):
        result = sanitize_stem("y" * 500, dir_len=dir_len, ext_len=5)
        assert dir_len + len(result) + 5 <= MAX_PATH


def test_extreme_dir_len_floors_stem_at_8_even_over_cap() -> None:
    # NOTE: sanitize_stem's budget = max(8, MAX_PATH - dir_len - ext_len)
    # guarantees a stem of at least 8 chars even when dir_len is so large
    # that 8 chars pushes the *total* path over MAX_PATH (240). This is a
    # deliberate floor (never produce a near-empty/unusable stem) but it
    # means the "full path stays under 240" property is not absolute for
    # pathological dir_len values >= ~233. Documented here, not asserted
    # as a bug.
    result = sanitize_stem("y" * 500, dir_len=230, ext_len=5)
    assert result == "y" * 8


# --------------------------------------------------------------------------
# Unicode NFC normalization
# --------------------------------------------------------------------------


def test_unicode_nfd_input_normalized_to_nfc() -> None:
    nfd = unicodedata.normalize("NFD", "Café")  # decomposed: e + combining acute
    assert nfd != "Café"  # sanity: really is a different byte sequence
    result = sanitize_stem(nfd)
    assert result == unicodedata.normalize("NFC", "Café")
    assert result == "Café"
    assert len(result) == 4  # single composed codepoint for the é


# --------------------------------------------------------------------------
# Trailing / leading dots and spaces
# --------------------------------------------------------------------------


def test_leading_trailing_dots_and_spaces_trimmed() -> None:
    result = sanitize_stem("  ...My File...  ")
    assert result == "My File"


def test_single_trailing_dot() -> None:
    result = sanitize_stem("Report.")
    assert result == "Report"


def test_single_leading_space() -> None:
    result = sanitize_stem("   Report")
    assert result == "Report"


# --------------------------------------------------------------------------
# Empty -> fallback
# --------------------------------------------------------------------------


def test_empty_input_falls_back() -> None:
    assert sanitize_stem("") == "unnamed"


def test_whitespace_and_dots_only_falls_back() -> None:
    assert sanitize_stem("   ...   ") == "unnamed"


def test_all_illegal_chars_falls_back() -> None:
    assert sanitize_stem("***") == "unnamed"


def test_custom_fallback_used() -> None:
    assert sanitize_stem("", fallback="empty_name") == "empty_name"
    assert sanitize_stem("***", fallback="empty_name") == "empty_name"


def test_control_only_falls_back() -> None:
    assert sanitize_stem("\x00\x01\x02") == "unnamed"
