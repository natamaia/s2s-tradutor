#!/usr/bin/env python3
"""Benchmark rápido de latência em CPU para o pipeline ASR -> MT -> Normalizador -> TTS."""

from __future__ import annotations

import os
from pathlib import Path
import time

import numpy as np

from pronunciation import normalize_for_tts
from server import LocalTranslatorPipeline, SAMPLE_RATE_IN


def main() -> None:
    default_models = str(Path(__file__).resolve().parent.parent / "models")
    models_dir = Path(os.environ.get("S2S_MODELS_DIR", default_models))
    whisper_model = os.environ.get("S2S_WHISPER_MODEL", "base.en")
    threads = int(os.environ.get("S2S_CPU_THREADS", "8"))
    mt_backend = os.environ.get("S2S_MT_BACKEND", "auto")
    tts_speed = float(os.environ.get("S2S_TTS_SPEED", "1.15"))

    t_load = time.perf_counter()
    pipe = LocalTranslatorPipeline(
        models_dir,
        whisper_model,
        threads,
        mt_backend=mt_backend,
        tts_speed=tts_speed,
        logs_dir=None,
    )
    print(f"\nTempo de carga total: {(time.perf_counter() - t_load):.2f}s (backend MT: {pipe.mt_kind})")

    sample_en = "In this module, we will deploy LLMs and APIs on Vertex AI in GCP using Terraform."
    t1 = time.perf_counter()
    pt = pipe.translate_text(sample_en)
    mt_ms = (time.perf_counter() - t1) * 1000.0
    pt_spoken = normalize_for_tts(pt)

    t2 = time.perf_counter()
    pcm = b"".join(c.audio_int16_bytes for c in pipe.voice.synthesize(pt_spoken, syn_config=pipe.syn_config))
    tts_ms = (time.perf_counter() - t2) * 1000.0
    audio_dur_s = len(pcm) / (pipe.voice.config.sample_rate * 2)

    print(f"EN:        {sample_en}")
    print(f"PT:        {pt}")
    print(f"PT_SPOKEN: {pt_spoken}")
    print(f"MT ({pipe.mt_kind}): {mt_ms:.1f}ms | TTS ({tts_speed:.2f}x): {tts_ms:.1f}ms (áudio gerado: {audio_dur_s:.2f}s, RTF={((tts_ms/1000.0)/audio_dur_s):.3f})")

    dummy_pcm = (np.zeros(SAMPLE_RATE_IN * 3, dtype=np.int16)).tobytes()
    t3 = time.perf_counter()
    list(pipe.asr.transcribe(np.frombuffer(dummy_pcm, dtype=np.int16).astype(np.float32) / 32768.0, language="en", beam_size=1))
    asr_ms = (time.perf_counter() - t3) * 1000.0
    print(f"ASR (3s janela): {asr_ms:.1f}ms (RTF={(asr_ms/3000.0):.3f})")


if __name__ == "__main__":
    main()
