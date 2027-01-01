"""The proxy corrects the VoxBox CosyVoice2 WAV header on the way out.

VoxBox 0.0.21 hard-codes a 22.05 kHz WAV header while CosyVoice2 synthesizes
at 24 kHz, so the audio plays ~8.8% slow/low. The server-side OpenAI proxy
rewrites the header only for CosyVoice2 ``audio/speech`` responses, leaving
every other model and endpoint untouched.
"""

import struct
from types import SimpleNamespace

from gpustack.routes.openai import _is_cosyvoice2_model, _worker_response


def _pcm_wav(sample_rate: int, payload: bytes = b"\x01\x02\x03\x04") -> bytes:
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(payload),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        len(payload),
    )
    return header + payload


def _wav_sample_rate(data: bytes) -> int:
    return struct.unpack_from("<I", data, 24)[0]


def _fake_result(body: bytes) -> tuple:
    return (SimpleNamespace(status=200, headers={"content-type": "audio/wav"}), body)


def test_is_cosyvoice2_model_detection():
    assert _is_cosyvoice2_model(SimpleNamespace(name="CosyVoice2-0.5B"))
    assert _is_cosyvoice2_model(
        SimpleNamespace(
            name="my-tts",
            model_scope_model_id="gpustack/CosyVoice2-0.5B",
            huggingface_repo_id=None,
        )
    )
    assert not _is_cosyvoice2_model(SimpleNamespace(name="CosyVoice-300M-SFT"))
    assert not _is_cosyvoice2_model(
        SimpleNamespace(name="whisper", model_scope_model_id="gpustack/faster-whisper")
    )
    assert not _is_cosyvoice2_model(None)


def test_worker_response_rewrites_cosyvoice2_wav():
    body = _pcm_wav(22050)
    model = SimpleNamespace(
        name="CosyVoice2-0.5B",
        model_scope_model_id="gpustack/CosyVoice2-0.5B",
        huggingface_repo_id=None,
    )
    response = _worker_response(
        _fake_result(body), model=model, endpoint="audio/speech"
    )
    assert _wav_sample_rate(response.body) == 24000


def test_worker_response_leaves_other_models_untouched():
    body = _pcm_wav(22050)
    model = SimpleNamespace(name="CosyVoice-300M-SFT")
    response = _worker_response(
        _fake_result(body), model=model, endpoint="audio/speech"
    )
    assert response.body == body


def test_worker_response_leaves_other_endpoints_untouched():
    body = _pcm_wav(22050)
    model = SimpleNamespace(name="CosyVoice2-0.5B")
    response = _worker_response(
        _fake_result(body), model=model, endpoint="chat/completions"
    )
    assert response.body == body
