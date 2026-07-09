"""Tests for the email extractor (namerescue.extractors.email_msg).

Fixtures are all code-generated and local to this file / _email_fixtures.py
(no repo blobs, deterministic, well under 50 KB) per the WP-07 orchestration
constraint: the shared tests/fixtures/make_fixtures.py is off-limits.
"""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_MEDIUM, Evidence
from namerescue.extractors.email_msg import EXTRACTOR

from ._email_fixtures import (
    build_msg_bytes,
    make_eml,
    make_eml_encoded_subject,
    make_eml_magic_plus_random,
    make_eml_no_date,
    make_eml_with_leading_garbage,
    make_msg,
    make_msg_magic_plus_random,
    truncate_pct,
)


def _write(tmp_path: Path, name: str, data: bytes) -> str:
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


# --------------------------------------------------------------------------
# Contract basics
# --------------------------------------------------------------------------


def test_declares_eml_and_msg_types() -> None:
    assert EXTRACTOR.types == {"eml", "msg"}


# --------------------------------------------------------------------------
# eml: well-formed, mandatory case (a)
# --------------------------------------------------------------------------


def test_eml_well_formed_full_headers_high_confidence(tmp_path: Path) -> None:
    data = make_eml(subject="Budget Review", from_="Jane Doe <jane@example.com>")
    path = _write(tmp_path, "a.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    assert ev.damaged is False
    assert ev.candidates, "expected at least one candidate"
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.confidence >= BAND_HIGH
    assert best.confidence == 0.92
    assert "Jane Doe" in best.name
    assert "Budget Review" in best.name
    assert ev.fields["subject"] == "Budget Review"
    assert ev.fields["date"]  # non-empty


def test_eml_rfc2047_encoded_subject_is_decoded(tmp_path: Path) -> None:
    data = make_eml_encoded_subject("Café Réunion budget")
    path = _write(tmp_path, "encoded.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.confidence >= BAND_HIGH
    # Encoded-word must be decoded back to plain unicode, not left as
    # "=?utf-8?..." raw ciphertext.
    assert "=?" not in best.name
    assert "Café Réunion budget" in ev.fields["subject"]


def test_eml_reply_chain_collapses_to_single_prefix(tmp_path: Path) -> None:
    data = make_eml(subject="Re: Re: RE: Budget")
    path = _write(tmp_path, "reply.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    assert ev.fields["subject"] == "Re Budget"
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert "Re Budget" in best.name
    assert "Re: Re:" not in best.name


def test_eml_forward_and_list_tag_chain_collapses(tmp_path: Path) -> None:
    data = make_eml(subject="[ANNOUNCE] Fwd: AW: Quarterly numbers")
    path = _write(tmp_path, "fwd.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    assert ev.fields["subject"] == "Re Quarterly numbers"


def test_eml_missing_date_still_emits_candidate(tmp_path: Path) -> None:
    data = make_eml_no_date()
    path = _write(tmp_path, "nodate.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    assert ev.candidates, "subject-based candidate must still be emitted"
    assert "date" not in ev.fields
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.confidence >= BAND_MEDIUM


def test_eml_subject_only_is_medium_band(tmp_path: Path) -> None:
    data = make_eml(subject="Standalone subject line", from_=None, date=None)
    path = _write(tmp_path, "subjonly.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    best = max(ev.candidates, key=lambda c: c.confidence)
    assert BAND_MEDIUM <= best.confidence < BAND_HIGH


# --------------------------------------------------------------------------
# eml: damaged / tolerant scrape, mandatory-adjacent acceptance case
# --------------------------------------------------------------------------


def test_eml_leading_garbage_falls_back_to_medium_scrape(tmp_path: Path) -> None:
    data = make_eml_with_leading_garbage(lead=10 * 1024)
    path = _write(tmp_path, "garbage.eml", data)

    ev = EXTRACTOR.extract(path, len(data))

    assert ev.damaged is True
    assert ev.candidates
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert BAND_MEDIUM <= best.confidence < BAND_HIGH
    assert best.source == "eml-scrape"
    assert "Budget Review" in ev.fields.get("subject", "")


# --------------------------------------------------------------------------
# eml: mandatory (b)/(c)/(d) - never raise
# --------------------------------------------------------------------------


def test_eml_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    full = make_eml(subject="Budget Review", body="A" * 2000)
    data = truncate_pct(full, 0.6)
    path = _write(tmp_path, "truncated.eml", data)

    ev = EXTRACTOR.extract(path, len(data))
    assert isinstance(ev, Evidence)


def test_eml_pseudo_magic_plus_random_no_crash(tmp_path: Path) -> None:
    data = make_eml_magic_plus_random()
    path = _write(tmp_path, "randomish.eml", data)

    ev = EXTRACTOR.extract(path, len(data))
    assert isinstance(ev, Evidence)


def test_eml_empty_file_no_crash(tmp_path: Path) -> None:
    path = _write(tmp_path, "empty.eml", b"")

    ev = EXTRACTOR.extract(path, 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


# --------------------------------------------------------------------------
# msg: well-formed, mandatory case (a)
# --------------------------------------------------------------------------


def test_msg_well_formed_subject_sender_submit_time_high(tmp_path: Path) -> None:
    path = tmp_path / "m.msg"
    path.write_bytes(build_msg_bytes(subject="Budget Review", sender_name="Jane Doe"))

    ev = EXTRACTOR.extract(str(path), path.stat().st_size)

    assert ev.damaged is False
    assert ev.candidates, "expected at least one candidate"
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.confidence >= BAND_HIGH
    assert best.source == "msg-properties"
    assert "Jane Doe" in best.name
    assert "Budget Review" in best.name
    assert ev.fields["date"]  # submit time round-tripped through FILETIME


def test_msg_helper_writes_default_fixture(tmp_path: Path) -> None:
    path = make_msg(tmp_path / "default.msg")
    ev = EXTRACTOR.extract(str(path), path.stat().st_size)
    assert ev.candidates
    assert max(c.confidence for c in ev.candidates) >= BAND_HIGH


# --------------------------------------------------------------------------
# msg: mandatory (b)/(c)/(d) - never raise
# --------------------------------------------------------------------------


def test_msg_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    full = build_msg_bytes()
    data = truncate_pct(full, 0.6)
    path = _write(tmp_path, "truncated.msg", data)

    ev = EXTRACTOR.extract(path, len(data))
    assert isinstance(ev, Evidence)


def test_msg_magic_plus_random_no_crash(tmp_path: Path) -> None:
    path = make_msg_magic_plus_random(tmp_path / "randomish.msg")

    ev = EXTRACTOR.extract(str(path), path.stat().st_size)
    assert isinstance(ev, Evidence)


def test_msg_empty_file_no_crash(tmp_path: Path) -> None:
    path = _write(tmp_path, "empty.msg", b"")

    ev = EXTRACTOR.extract(path, 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_msg_missing_file_no_crash(tmp_path: Path) -> None:
    missing = str(tmp_path / "does_not_exist.msg")
    ev = EXTRACTOR.extract(missing, 0)
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# msg: no usable properties at all -> low/no candidate, but still no crash
# --------------------------------------------------------------------------


def test_msg_no_properties_yields_no_candidates_but_no_crash(tmp_path: Path) -> None:
    data = build_msg_bytes(subject=None, sender_name=None, submit_time=None)
    path = _write(tmp_path, "blank.msg", data)

    ev = EXTRACTOR.extract(path, len(data))
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
