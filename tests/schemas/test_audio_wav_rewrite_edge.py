"""TO independent acceptance cases for the CosyVoice2 WAV header fix (DO-924).

Complements tests/schemas/test_audio.py (the implementation PR's own cases)
with edge coverage the rewrite must survive, designed independently of the
implementation: multi-channel/bit-depth byte-rate recompute, foreign chunks
ahead of ``fmt `` (including odd sizes with padding), legal PCM with an
18-byte ``fmt `` chunk, non-WAVE RIFF variants, and malformed chunk walks.
Stdlib-only; the function under test is pure.
"""

import struct

from gpustack.schemas.audio import _locate_wav_fmt_chunk, rewrite_wav_sample_rate


def _pcm_wav(sample_rate: int, payload: bytes = b"\x01\x02\x03\x04", ch=1, bits=16):
    block_align = ch * bits // 8
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(payload),
        b"WAVE",
        b"fmt ",
        16,
        1,
        ch,
        sample_rate,
        sample_rate * block_align,
        block_align,
        bits,
        b"data",
        len(payload),
    )
    return header + payload


def _rate_of(data: bytes) -> int:
    return struct.unpack_from("<I", data, 24)[0]


def _byte_rate_of(data: bytes) -> int:
    return struct.unpack_from("<I", data, 28)[0]


def test_rewrite_updates_header_and_byte_rate_keeps_payload():
    wav = _pcm_wav(22050)
    out = rewrite_wav_sample_rate(wav, 24000, expected_rate=22050)
    assert _rate_of(out) == 24000
    assert _byte_rate_of(out) == 48000
    assert out[44:] == wav[44:]


def test_rewrite_is_idempotent_for_already_correct_header():
    wav = _pcm_wav(24000)
    assert rewrite_wav_sample_rate(wav, 24000, expected_rate=22050) == wav


def test_rewrite_skips_unrelated_sample_rates():
    wav = _pcm_wav(44100)
    assert rewrite_wav_sample_rate(wav, 24000, expected_rate=22050) == wav


def test_rewrite_recomputes_byte_rate_for_stereo_24bit():
    wav = _pcm_wav(22050, ch=2, bits=24)  # block_align = 6
    out = rewrite_wav_sample_rate(wav, 24000, expected_rate=22050)
    assert _rate_of(out) == 24000
    assert _byte_rate_of(out) == 24000 * 6


def test_rewrite_skips_non_pcm_wav():
    wav = bytearray(_pcm_wav(22050))
    struct.pack_into("<H", wav, 20, 3)  # IEEE float
    assert rewrite_wav_sample_rate(bytes(wav), 24000, expected_rate=22050) == bytes(wav)


def test_rewrite_finds_fmt_after_odd_sized_foreign_chunk():
    junk = b"JUNK" + struct.pack("<I", 3) + b"abc\x00"  # odd size + pad byte
    body = junk + _pcm_wav(22050)[12:]
    wav = b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body
    out = rewrite_wav_sample_rate(wav, 24000, expected_rate=22050)
    fmt = _locate_wav_fmt_chunk(out)
    assert fmt is not None
    assert struct.unpack_from("<I", out, fmt + 4)[0] == 24000
    assert struct.unpack_from("<I", out, fmt + 8)[0] == 48000


def test_rewrite_handles_18_byte_fmt_chunk_pcm():
    fmt = struct.pack("<HHIIHHH", 1, 1, 22050, 44100, 2, 16, 0)  # with cbSize
    wav = (
        b"RIFF"
        + struct.pack("<I", 4 + 8 + len(fmt) + 12)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<I", 4)
        + b"\x01" * 4
    )
    out = rewrite_wav_sample_rate(wav, 24000, expected_rate=22050)
    fmt_at = _locate_wav_fmt_chunk(out)
    assert fmt_at is not None
    assert struct.unpack_from("<I", out, fmt_at + 4)[0] == 24000


def test_rewrite_finds_fmt_after_list_chunk():
    lst = b"LIST" + struct.pack("<I", 4) + b"abcd"
    body = lst + _pcm_wav(22050)[12:]
    wav = b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body
    out = rewrite_wav_sample_rate(wav, 24000, expected_rate=22050)
    fmt = _locate_wav_fmt_chunk(out)
    assert fmt is not None
    assert struct.unpack_from("<I", out, fmt + 4)[0] == 24000


def test_rewrite_survives_malformed_chunk_size_walk():
    bad = (
        b"RIFF"
        + struct.pack("<I", 100)
        + b"WAVE"
        + b"JUNK"
        + struct.pack("<I", 0xFFFFFFF0)
        + b"x"
    )
    assert rewrite_wav_sample_rate(bad, 24000, expected_rate=22050) == bad


def test_rewrite_ignores_non_wave_riff():
    rifx = b"RIFX" + _pcm_wav(22050)[4:]
    assert rewrite_wav_sample_rate(rifx, 24000, expected_rate=22050) == rifx


def test_rewrite_ignores_truncated_wav():
    truncated = _pcm_wav(22050)[:30]
    assert rewrite_wav_sample_rate(truncated, 24000, expected_rate=22050) == truncated


def test_rewrite_ignores_empty_non_wav_and_unspecified_expected_rate():
    assert rewrite_wav_sample_rate(b"", 24000, expected_rate=22050) == b""
    assert rewrite_wav_sample_rate(b"nope", 24000, expected_rate=22050) == b"nope"
    wav = _pcm_wav(22050)
    assert rewrite_wav_sample_rate(wav, 24000, expected_rate=None) == wav
