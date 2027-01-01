import math
import re
import struct
from typing import Any, Mapping, Optional

from gpustack.schemas.model_usage import USAGE_QUANTITY_MAX

# Audio endpoints (path after ``/v1/`` or ``/v1-openai/``).
AUDIO_SPEECH_ENDPOINTS = frozenset({"audio/speech"})


def _seconds_to_ms(value: Any) -> Optional[int]:
    """Convert a positive duration in seconds into bounded integer milliseconds."""
    if value is None or isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    if seconds >= USAGE_QUANTITY_MAX / 1000.0:
        return USAGE_QUANTITY_MAX
    try:
        ms = int(round(seconds * 1000))
    except (OverflowError, ValueError):
        return USAGE_QUANTITY_MAX
    return min(max(ms, 0), USAGE_QUANTITY_MAX)


def parse_audio_speech_characters(params: Optional[Mapping[str, Any]]) -> int:
    """Count Unicode characters in a ``/v1/audio/speech`` request ``input`` field."""
    if not params or not isinstance(params, Mapping):
        return 0
    text = params.get("input")
    if not isinstance(text, str) or not text:
        return 0
    return min(len(text), USAGE_QUANTITY_MAX)


def parse_audio_transcription_duration_ms(
    payload: Optional[Mapping[str, Any]],
) -> Optional[int]:
    """Extract transcribed audio duration in milliseconds from a JSON response.

    Supports OpenAI's newer ``usage.seconds`` field (``gpt-4o-transcribe``),
    Whisper's top-level ``duration`` field (``verbose_json``), and falls back
    to the maximum ``segments[].end`` timestamp when present. Returns ``None``
    when the response carries no parseable duration (unknown duration).
    """
    if not payload or not isinstance(payload, Mapping):
        return None

    usage = payload.get("usage")
    if isinstance(usage, Mapping):
        duration_ms = _seconds_to_ms(usage.get("seconds"))
        if duration_ms is not None and duration_ms > 0:
            return duration_ms

    duration_ms = _seconds_to_ms(payload.get("duration"))
    if duration_ms is not None and duration_ms > 0:
        return duration_ms

    segments = payload.get("segments")
    if isinstance(segments, list):
        max_end_ms = 0
        for segment in segments:
            if isinstance(segment, Mapping):
                end_ms = _seconds_to_ms(segment.get("end"))
                if end_ms is not None and end_ms > max_end_ms:
                    max_end_ms = end_ms
        if max_end_ms > 0:
            return max_end_ms

    return None


# SRT / WebVTT timestamp pattern: ``HH:MM:SS,mmm``, ``HH:MM:SS.mmm``, or ``MM:SS.mmm``.
_SUBTITLE_TIMESTAMP_RE = re.compile(r"(?:(\d{1,3}):)?(\d{2}):(\d{2})[.,](\d{3})")


def parse_audio_subtitle_duration_ms(text: Optional[str]) -> Optional[int]:
    """Approximate audio duration (ms) from the last timestamp in SRT/VTT text."""
    if not text or not isinstance(text, str):
        return None
    # Only scan the tail window so huge transcripts stay O(1) in CPU/memory.
    window = text[-16384:] if len(text) > 16384 else text
    max_ms = 0
    for match in _SUBTITLE_TIMESTAMP_RE.finditer(window):
        hours = int(match.group(1)) if match.group(1) else 0
        minutes = int(match.group(2))
        seconds = int(match.group(3))
        millis = int(match.group(4))
        total_ms = ((hours * 3600 + minutes * 60 + seconds) * 1000) + millis
        if total_ms > max_ms:
            max_ms = total_ms
    if max_ms <= 0:
        return None
    return min(max_ms, USAGE_QUANTITY_MAX)


def compute_audio_speech_usage(characters: Optional[int]) -> int:
    """Bound a TTS character count to the BIGINT storage range."""
    if characters is None or isinstance(characters, bool):
        return 0
    return min(max(int(characters), 0), USAGE_QUANTITY_MAX)


def compute_audio_transcription_usage(duration_ms: Optional[int]) -> Optional[int]:
    """Bound an STT audio duration (ms) to the BIGINT range, preserving ``None``."""
    if duration_ms is None or isinstance(duration_ms, bool):
        return None
    return min(max(int(duration_ms), 0), USAGE_QUANTITY_MAX)


def audio_ms_to_seconds(duration_ms: Optional[int]) -> float:
    """Convert stored millisecond audio duration to API-facing seconds."""
    if not duration_ms or duration_ms <= 0:
        return 0.0
    return round(duration_ms / 1000.0, 2)


def audio_ms_to_optional_seconds(duration_ms: Optional[int]) -> Optional[float]:
    """Convert nullable per-request millisecond audio duration to seconds or ``None``."""
    if duration_ms is None:
        return None
    if duration_ms <= 0:
        return 0.0
    return round(duration_ms / 1000.0, 2)


# --- WAV header correction -------------------------------------------------
#
# VoxBox 0.0.21 hard-codes a 22.05 kHz WAV header in its CosyVoice backend
# (``cosyvoice.py``), but CosyVoice2 synthesizes natively at 24 kHz. Until the
# upstream backend is fixed, the proxy rewrites the WAV header so the audio
# plays back at the correct rate instead of ~8.8% slow/low.


def _locate_wav_fmt_chunk(data: bytes) -> Optional[int]:
    """Return the byte offset of the ``fmt `` chunk payload, or ``None``.

    A RIFF/WAVE file is a sequence of chunks: a 4-byte id, a 4-byte
    little-endian size, then ``size`` bytes of payload (padded to an even
    length). The ``fmt `` chunk payload holds the sample-rate and byte-rate
    fields this helper corrects.
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        size = struct.unpack_from("<I", data, offset + 4)[0]
        if chunk_id == b"fmt ":
            return offset + 8
        offset += 8 + size + (size & 1)
    return None


def rewrite_wav_sample_rate(
    data: bytes,
    target_rate: int,
    *,
    expected_rate: Optional[int] = None,
) -> bytes:
    """Rewrite a PCM WAV header's sample rate (and derived byte rate).

    Corrects the VoxBox CosyVoice2 bug where the header claims
    ``expected_rate`` (22.05 kHz) although the samples are ``target_rate``
    (24 kHz). Only rewrites when the header currently carries ``expected_rate``,
    so already-correct or unrelated audio is left untouched. Returns ``data``
    unchanged when the payload is not a parseable PCM WAV or the sample rate
    does not match.
    """
    if expected_rate is None or not data:
        return data
    try:
        fmt_data = _locate_wav_fmt_chunk(data)
        if fmt_data is None or fmt_data + 16 > len(data):
            return data
        # fmt payload layout: audio_format(u16) channels(u16) sample_rate(u32)
        # byte_rate(u32) block_align(u16) bits_per_sample(u16)
        if struct.unpack_from("<H", data, fmt_data)[0] != 1:  # PCM only
            return data
        if struct.unpack_from("<I", data, fmt_data + 4)[0] != expected_rate:
            return data
        block_align = struct.unpack_from("<H", data, fmt_data + 12)[0]
        byte_rate = target_rate * block_align
        rewritten = bytearray(data)
        struct.pack_into("<I", rewritten, fmt_data + 4, target_rate)
        struct.pack_into("<I", rewritten, fmt_data + 8, byte_rate)
        return bytes(rewritten)
    except (struct.error, ValueError, OverflowError):
        return data
