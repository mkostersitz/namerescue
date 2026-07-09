"""Local, code-generated audio fixtures for the audio extractor tests only.

Kept separate from ``tests/fixtures/make_fixtures.py`` (shared across work
packages, not touched here) per the WP-04 orchestration note. Every fixture
is built at runtime -- a hand-assembled minimal MPEG frame train for mp3, a
hand-assembled minimal ``fLaC`` STREAMINFO block for flac, a hand-assembled
minimal RIFF/WAVE for wav -- then tagged in place with ``mutagen`` where a
tagged fixture is needed. Nothing is committed as a binary blob, nothing
exceeds 50 KB, nothing is copyrighted media, and randomness (where used) is
seeded so fixtures are byte-for-byte reproducible across runs and machines.
"""

from __future__ import annotations

import random
import struct
from pathlib import Path

from mutagen.flac import FLAC
from mutagen.id3 import TALB, TIT2, TPE1, TRCK
from mutagen.mp3 import MP3

# --------------------------------------------------------------------------
# MP3
# --------------------------------------------------------------------------

_MP3_BITRATE_KBPS = 128
_MP3_SAMPLE_RATE = 44100


def _mpeg_frame() -> bytes:
    """One well-formed, silent MPEG-1 Layer III frame (sync + valid header)."""
    frame_size = (144 * _MP3_BITRATE_KBPS * 1000) // _MP3_SAMPLE_RATE
    # 0xFF 0xFB: sync + MPEG1 + Layer III + no CRC.
    # 0x90: bitrate index 9 (128 kbps @ MPEG1L3) + 44100 Hz + no padding.
    header = bytes([0xFF, 0xFB, 0x90, 0x00])
    payload = b"\x00" * (frame_size - len(header))
    return header + payload


def make_bare_mp3(path: str | Path, n_frames: int = 30) -> Path:
    """A syntactically valid MPEG frame train with no tags at all."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(_mpeg_frame() * n_frames)
    return p


def make_mp3_with_id3v2(
    path: str | Path,
    *,
    artist: str | None = None,
    album: str | None = None,
    title: str | None = None,
    track: str | None = None,
    n_frames: int = 30,
) -> Path:
    """A well-formed mp3 with real ID3v2.3 frames written via mutagen."""
    p = make_bare_mp3(path, n_frames=n_frames)
    audio = MP3(str(p))
    audio.add_tags()
    if title is not None:
        audio.tags.add(TIT2(encoding=3, text=title))
    if artist is not None:
        audio.tags.add(TPE1(encoding=3, text=artist))
    if album is not None:
        audio.tags.add(TALB(encoding=3, text=album))
    if track is not None:
        audio.tags.add(TRCK(encoding=3, text=track))
    audio.save(v2_version=3)
    return p


def make_mp3_id3v2_destroyed_v1_present(
    path: str | Path,
    *,
    artist: str,
    album: str,
    title: str,
    track: str,
    n_frames: int = 30,
) -> Path:
    """mp3 with valid ID3v2 *and* ID3v1, then the ID3v2 region zeroed out.

    Simulates a partially-overwritten recovered file: the v1 trailer (last
    128 bytes) survives untouched while the v2 head is destroyed.
    """
    p = make_bare_mp3(path, n_frames=n_frames)
    audio = MP3(str(p))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=title))
    audio.tags.add(TPE1(encoding=3, text=artist))
    audio.tags.add(TALB(encoding=3, text=album))
    audio.tags.add(TRCK(encoding=3, text=track))
    audio.save(v1=2, v2_version=3)  # v1=2 forces an ID3v1 tag to be written too

    data = bytearray(p.read_bytes())
    assert data[:3] == b"ID3"
    size_bytes = data[6:10]
    v2_len = (
        10
        + ((size_bytes[0] & 0x7F) << 21)
        + ((size_bytes[1] & 0x7F) << 14)
        + ((size_bytes[2] & 0x7F) << 7)
        + (size_bytes[3] & 0x7F)
    )
    for i in range(v2_len):
        data[i] = 0
    p.write_bytes(bytes(data))
    return p


def make_mp3_magic_plus_random(path: str | Path, n: int = 4096, seed: int = 4242) -> Path:
    """A correct MPEG frame-sync header followed by deterministic random bytes.

    No valid frame train past the first header: exercises the "mutagen
    can't sync, salvage finds nothing either" path without crashing.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    body = bytes([0xFF, 0xFB, 0x90, 0x00]) + rng.randbytes(n)
    p.write_bytes(body)
    return p


def make_truncated_mp3(path: str | Path, source: Path, keep_fraction: float = 0.6) -> Path:
    """Cut ``source`` off at ``keep_fraction`` of its length."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    cut = int(len(data) * keep_fraction)
    p.write_bytes(data[:cut])
    return p


def make_empty_mp3(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    return p


# --------------------------------------------------------------------------
# FLAC
# --------------------------------------------------------------------------


def _streaminfo_block(sample_rate: int = 44100, channels: int = 2, bits: int = 16) -> bytes:
    min_bs = max_bs = 4096
    min_fs = max_fs = 0
    total_samples = sample_rate * 5  # 5 s, purely nominal (no real audio data)
    packed = (
        ((sample_rate & 0xFFFFF) << 44)
        | (((channels - 1) & 0x7) << 41)
        | (((bits - 1) & 0x1F) << 36)
        | (total_samples & 0xFFFFFFFFF)
    ).to_bytes(8, "big")
    md5 = b"\x00" * 16
    body = (
        struct.pack(">HH", min_bs, max_bs)
        + min_fs.to_bytes(3, "big")
        + max_fs.to_bytes(3, "big")
        + packed
        + md5
    )
    assert len(body) == 34
    return body


def make_bare_flac(path: str | Path) -> Path:
    """A minimal but valid ``fLaC`` stream: magic + one STREAMINFO block."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    si = _streaminfo_block()
    header = bytes([0x80]) + len(si).to_bytes(3, "big")  # last-metadata-block, type 0
    p.write_bytes(b"fLaC" + header + si)
    return p


def make_flac_with_tags(
    path: str | Path,
    *,
    artist: str | None = None,
    album: str | None = None,
    title: str | None = None,
    track: str | None = None,
) -> Path:
    p = make_bare_flac(path)
    audio = FLAC(str(p))
    if title is not None:
        audio["title"] = title
    if artist is not None:
        audio["artist"] = artist
    if album is not None:
        audio["album"] = album
    if track is not None:
        audio["tracknumber"] = track
    audio.save()
    return p


def make_truncated_flac(path: str | Path, source: Path, keep_fraction: float = 0.6) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    cut = int(len(data) * keep_fraction)
    p.write_bytes(data[:cut])
    return p


# --------------------------------------------------------------------------
# WAV
# --------------------------------------------------------------------------


def make_wav(
    path: str | Path,
    *,
    sample_rate: int = 44100,
    channels: int = 2,
    bits: int = 16,
    n_samples: int = 200,
) -> Path:
    """A minimal valid RIFF/WAVE: ``fmt `` + ``data`` chunks, no tags."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = b"\x00\x00" * n_samples * channels
    fmt = struct.pack(
        "<HHIIHH",
        1,
        channels,
        sample_rate,
        sample_rate * channels * bits // 8,
        channels * bits // 8,
        bits,
    )
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    chunks += b"data" + struct.pack("<I", len(data)) + data
    riff = b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks
    p.write_bytes(riff)
    return p


def make_wav_magic_plus_random(path: str | Path, n: int = 4096, seed: int = 99) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    body = b"RIFF" + rng.randbytes(4) + b"WAVE" + rng.randbytes(n)
    p.write_bytes(body)
    return p
