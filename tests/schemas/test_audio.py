import math
import struct

from gpustack.schemas.audio import (
    audio_ms_to_optional_seconds,
    audio_ms_to_seconds,
    compute_audio_speech_usage,
    compute_audio_transcription_usage,
    parse_audio_speech_characters,
    parse_audio_subtitle_duration_ms,
    parse_audio_transcription_duration_ms,
    rewrite_wav_sample_rate,
)
from gpustack.schemas.model_usage import USAGE_QUANTITY_MAX


def test_parse_audio_speech_characters_unicode_and_edge_cases():
    assert parse_audio_speech_characters({"input": "Hello 世界!"}) == 9
    assert parse_audio_speech_characters({"input": ""}) == 0
    assert parse_audio_speech_characters({"input": 12345}) == 0
    assert parse_audio_speech_characters({}) == 0
    assert parse_audio_speech_characters(None) == 0


def test_parse_audio_transcription_duration_ms_precedence():
    # OpenAI gpt-4o-transcribe usage.seconds takes precedence over top-level duration.
    assert (
        parse_audio_transcription_duration_ms(
            {"usage": {"type": "duration", "seconds": 12.345}, "duration": 9.0}
        )
        == 12345
    )
    # Whisper verbose_json top-level duration.
    assert parse_audio_transcription_duration_ms({"duration": 42.5}) == 42500
    assert parse_audio_transcription_duration_ms({"duration": "3.25"}) == 3250
    # Fallback to max segments[].end when top-level duration is absent.
    assert (
        parse_audio_transcription_duration_ms(
            {"segments": [{"start": 0.0, "end": 1.2}, {"start": 1.2, "end": 5.75}]}
        )
        == 5750
    )


def test_parse_audio_transcription_duration_ms_conservative_fallback():
    assert parse_audio_transcription_duration_ms({"text": "hello"}) is None
    assert parse_audio_transcription_duration_ms({"duration": 0}) is None
    assert parse_audio_transcription_duration_ms({"duration": -4.5}) is None
    assert parse_audio_transcription_duration_ms({"duration": True}) is None
    assert parse_audio_transcription_duration_ms({"duration": math.nan}) is None
    assert parse_audio_transcription_duration_ms({"duration": math.inf}) is None
    assert parse_audio_transcription_duration_ms(None) is None
    assert (
        parse_audio_transcription_duration_ms({"duration": 1e306}) == USAGE_QUANTITY_MAX
    )
    # 400-digit integer overflows float() and must degrade cleanly to unknown (None).
    assert parse_audio_transcription_duration_ms({"duration": 10**400}) is None


def test_parse_audio_subtitle_duration_ms_srt_and_vtt():
    srt = "1\n00:00:01,000 --> 00:00:04,500\nHello\n\n2\n00:01:02,250 --> 00:01:05,750\nWorld\n"
    assert parse_audio_subtitle_duration_ms(srt) == 65750
    vtt = "WEBVTT\n\n00:00.500 --> 00:12.345\nShort clip\n"
    assert parse_audio_subtitle_duration_ms(vtt) == 12345
    assert parse_audio_subtitle_duration_ms("Plain text without timestamps") is None


def test_compute_and_convert_audio_units():
    assert compute_audio_speech_usage(120) == 120
    assert compute_audio_speech_usage(-5) == 0
    assert compute_audio_speech_usage(True) == 0
    assert compute_audio_speech_usage(USAGE_QUANTITY_MAX + 10) == USAGE_QUANTITY_MAX

    assert compute_audio_transcription_usage(4500) == 4500
    assert compute_audio_transcription_usage(-1) == 0
    assert compute_audio_transcription_usage(None) is None

    assert audio_ms_to_seconds(0) == 0.0
    assert audio_ms_to_seconds(-100) == 0.0
    assert audio_ms_to_seconds(12345) == 12.35
    assert audio_ms_to_optional_seconds(None) is None
    assert audio_ms_to_optional_seconds(12345) == 12.35


def _pcm_wav(sample_rate: int, payload: bytes = b"\x01\x02\x03\x04") -> bytes:
    """Build a minimal mono 16-bit PCM WAV with the given sample rate."""
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(payload),
        b"WAVE",
        b"fmt ",
        16,  # fmt chunk size
        1,  # audio_format = PCM
        1,  # mono
        sample_rate,
        sample_rate * 2,  # byte_rate = sample_rate * block_align(2)
        2,  # block_align
        16,  # bits_per_sample
        b"data",
        len(payload),
    )
    return header + payload


def _wav_sample_rate(data: bytes) -> int:
    return struct.unpack_from("<I", data, 24)[0]


def _wav_byte_rate(data: bytes) -> int:
    return struct.unpack_from("<I", data, 28)[0]


def test_rewrite_wav_sample_rate_corrects_cosyvoice2_header():
    wav = _pcm_wav(22050)
    out = rewrite_wav_sample_rate(wav, 24000, expected_rate=22050)
    assert _wav_sample_rate(out) == 24000
    assert _wav_byte_rate(out) == 48000
    # Only the header is rewritten; the PCM payload stays byte-for-byte intact.
    assert out[44:] == wav[44:]


def test_rewrite_wav_sample_rate_skips_when_rate_does_not_match():
    wav = _pcm_wav(22050)
    # Different expected rate -> untouched.
    assert rewrite_wav_sample_rate(wav, 24000, expected_rate=44100) == wav
    # Already-correct 24 kHz header -> untouched (post-upstream-fix idempotence).
    wav24 = _pcm_wav(24000)
    assert rewrite_wav_sample_rate(wav24, 24000, expected_rate=22050) == wav24


def test_rewrite_wav_sample_rate_ignores_non_wav_and_truncated():
    assert (
        rewrite_wav_sample_rate(b"not a wav", 24000, expected_rate=22050)
        == b"not a wav"
    )
    assert rewrite_wav_sample_rate(b"", 24000, expected_rate=22050) == b""
    assert rewrite_wav_sample_rate(
        _pcm_wav(22050), 24000, expected_rate=None
    ) == _pcm_wav(22050)
    truncated = _pcm_wav(22050)[:30]
    assert rewrite_wav_sample_rate(truncated, 24000, expected_rate=22050) == truncated


def test_rewrite_wav_sample_rate_ignores_non_pcm_wav():
    wav = bytearray(_pcm_wav(22050))
    # Mark audio_format as IEEE float (3) instead of PCM (1).
    struct.pack_into("<H", wav, 20, 3)
    assert rewrite_wav_sample_rate(bytes(wav), 24000, expected_rate=22050) == bytes(wav)
