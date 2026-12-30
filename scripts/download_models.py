#!/usr/bin/env python3
"""Baixa os modelos locais quantizados (CPU INT8 / ONNX) para ./models."""

from __future__ import annotations

import os
from pathlib import Path

from faster_whisper.utils import download_model as download_whisper_model
from huggingface_hub import hf_hub_download, snapshot_download
from transformers import AutoTokenizer


def main() -> None:
    default_models = str(Path(__file__).resolve().parent.parent / "models")
    models_dir = Path(os.environ.get("S2S_MODELS_DIR", default_models)).resolve()
    models_dir.mkdir(parents=True, exist_ok=True)

    whisper_name = os.environ.get("S2S_WHISPER_MODEL", "base.en")
    whisper_dir = models_dir / "whisper" / whisper_name
    print(f"[1/4] Verificando/baixando faster-whisper ({whisper_name}) em {whisper_dir}...")
    download_whisper_model(whisper_name, output_dir=str(whisper_dir))

    opus_repo = os.environ.get("S2S_OPUS_REPO", "gabrielsmash/opus-mt-tc-big-en-pt-ct2-int8")
    opus_dir = models_dir / "opus-mt-en-pt-ct2-int8"
    print(f"[2/4] Baixando tradutor rápido EN->PT-BR ({opus_repo}) em {opus_dir}...")
    snapshot_download(repo_id=opus_repo, local_dir=str(opus_dir))

    if os.environ.get("S2S_DOWNLOAD_NLLB", "0") == "1":
        mt_repo = os.environ.get("S2S_MT_REPO", "mijuanlo/nllb-200-distilled-600M-ct2-int8")
        mt_dir = models_dir / "nllb-200-ct2-int8"
        print(f"[3/4] Baixando NLLB-200 ({mt_repo}) em {mt_dir}...")
        snapshot_download(repo_id=mt_repo, local_dir=str(mt_dir))
        tok_dir = models_dir / "nllb-tokenizer"
        tok = AutoTokenizer.from_pretrained("facebook/nllb-200-distilled-600M")
        tok.save_pretrained(str(tok_dir))
    else:
        print("[3/4] Pulando NLLB-200 opcional (OPUS-MT EN->PT-BR já é ~4x mais rápido; use S2S_DOWNLOAD_NLLB=1 se quiser baixar).")

    piper_dir = models_dir / "piper"
    piper_dir.mkdir(parents=True, exist_ok=True)
    print(f"[4/4] Verificando/baixando voz Piper PT-BR (pt_BR-faber-medium) em {piper_dir}...")
    for ext in (".onnx", ".onnx.json"):
        hf_hub_download(
            repo_id="rhasspy/piper-voices",
            filename=f"pt/pt_BR/faber/medium/pt_BR-faber-medium{ext}",
            local_dir=str(piper_dir),
        )

    print("\nModelos prontos!")


if __name__ == "__main__":
    main()
