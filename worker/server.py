#!/usr/bin/env python3
"""Worker local de inferência em CPU (INT8 / ONNX):
Silero VAD -> faster-whisper -> CTranslate2 (OPUS-MT EN->PT-BR ou NLLB) -> Normalizador Fonético -> Piper TTS.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
from datetime import datetime
import json
import os
from pathlib import Path
import re
import signal
import struct
import sys
import time

import ctranslate2
from faster_whisper import WhisperModel
import numpy as np
from piper_tts import PiperVoice
from piper_tts.config import SynthesisConfig
import sentencepiece as spm
from transformers import AutoTokenizer

from pronunciation import clean_asr_english, clean_pt_translation, normalize_for_tts

FRAME_AUDIO_IN = 0x01
FRAME_SUBTITLE = 0x02
FRAME_AUDIO_OUT = 0x03
FRAME_FLUSH = 0x04
FRAME_TRANSCRIPT = 0x05
FRAME_SYNC_TIME = 0x06

SAMPLE_RATE_IN = 16000
BYTES_PER_SEC = SAMPLE_RATE_IN * 2
_REPEAT_CHAR_RE = re.compile(r"(.)\1{4,}|(-\w+){5,}")


def format_mmss(seconds: float) -> str:
    sec = max(0, int(seconds))
    mins, rem = divmod(sec, 60)
    return f"{mins:02d}:{rem:02d}"


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    try:
        header = await reader.readexactly(5)
    except asyncio.IncompleteReadError:
        return None
    ftype, length = struct.unpack(">BI", header)
    payload = await reader.readexactly(length) if length > 0 else b""
    return ftype, payload


def pack_frame(ftype: int, payload: bytes) -> bytes:
    return struct.pack(">BI", ftype, len(payload)) + payload


def extract_initial_prompt(transcript_text: str) -> str:
    """Extrai vocabulário técnico e siglas da transcrição original para guiar o Whisper."""
    if not transcript_text:
        return ""
    tokens = re.findall(r"\b[A-Za-z0-9][A-Za-z0-9_\-\./]{1,}\b", transcript_text)
    seen: list[str] = []
    seen_set: set[str] = set()
    for tok in tokens:
        if any(c.isupper() for c in tok) or len(tok) >= 7:
            key = tok.lower()
            if key not in seen_set:
                seen_set.add(key)
                seen.append(tok)
        if len(" ".join(seen)) >= 220:
            break
    if not seen:
        return transcript_text.strip()[:220]
    return "Glossary: " + ", ".join(seen)


class SessionLogger:
    """Registra transcrições e traduções com timestamps estilo Google Skills."""

    def __init__(self, logs_dir: Path) -> None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.jsonl_path = logs_dir / f"session-{stamp}.jsonl"
        self.txt_path = logs_dir / f"session-{stamp}.txt"
        self.skills_path = logs_dir / f"session-{stamp}.skills.txt"

    def append(self, meta: dict) -> None:
        line_json = json.dumps(meta, ensure_ascii=False)
        with self.jsonl_path.open("a", encoding="utf-8") as fj:
            fj.write(line_json + "\n")
        with self.txt_path.open("a", encoding="utf-8") as ft:
            ft.write(f"{meta['time']}\n[EN] {meta['en']}\n[PT] {meta['pt']}\n\n")
        with self.skills_path.open("a", encoding="utf-8") as fs:
            fs.write(f"{meta['time']}\n{meta['pt']}\n")


class LocalTranslatorPipeline:
    """Pipeline CPU-first para tradução simultânea Inglês -> Português BR."""

    def __init__(
        self,
        models_dir: Path,
        whisper_model: str,
        cpu_threads: int,
        mt_backend: str = "auto",
        tts_speed: float = 1.15,
        logs_dir: Path | None = None,
    ) -> None:
        whisper_local = models_dir / "whisper" / whisper_model
        whisper_src = str(whisper_local) if whisper_local.exists() else whisper_model

        print(f"Carregando Whisper ({whisper_src}) em CPU INT8 (threads={cpu_threads})...")
        self.asr = WhisperModel(
            whisper_src,
            device="cpu",
            compute_type="int8",
            cpu_threads=cpu_threads,
            num_workers=1,
        )

        opus_dir = models_dir / "opus-mt-en-pt-ct2-int8"
        nllb_dir = models_dir / "nllb-200-ct2-int8"
        tok_dir = models_dir / "nllb-tokenizer"

        if mt_backend == "opus" or (mt_backend == "auto" and opus_dir.exists()):
            if not opus_dir.exists():
                raise FileNotFoundError(f"OPUS-MT não encontrado em {opus_dir}. Rode 'make models'.")
            self.mt_kind = "opus"
            print(f"Carregando tradutor rápido OPUS-MT EN->PT-BR ({opus_dir})...")
            self.translator = ctranslate2.Translator(
                str(opus_dir),
                device="cpu",
                compute_type="int8",
                intra_threads=cpu_threads,
                inter_threads=1,
            )
            self.sp_src = spm.SentencePieceProcessor(str(opus_dir / "source.spm"))
            self.sp_tgt = spm.SentencePieceProcessor(str(opus_dir / "target.spm"))
            self.tokenizer = None
        else:
            if not nllb_dir.exists():
                raise FileNotFoundError(f"Modelo MT não encontrado em {opus_dir} nem em {nllb_dir}. Rode 'make models'.")
            self.mt_kind = "nllb"
            tok_src = str(tok_dir) if tok_dir.exists() else "facebook/nllb-200-distilled-600M"
            print(f"Carregando tradutor NLLB CTranslate2 ({nllb_dir})...")
            self.translator = ctranslate2.Translator(
                str(nllb_dir),
                device="cpu",
                compute_type="int8",
                intra_threads=cpu_threads,
                inter_threads=1,
            )
            self.tokenizer = AutoTokenizer.from_pretrained(tok_src, src_lang="eng_Latn")
            self.sp_src = None
            self.sp_tgt = None

        piper_onnx = models_dir / "piper" / "pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx"
        if not piper_onnx.exists():
            raise FileNotFoundError(f"Voz Piper não encontrada em {piper_onnx}. Rode 'make models'.")

        print(f"Carregando voz Piper PT-BR ({piper_onnx}, velocidade={tts_speed:.2f}x)...")
        self.voice = PiperVoice.load(str(piper_onnx))
        self.syn_config = SynthesisConfig(
            length_scale=max(0.55, min(1.5, 1.0 / max(0.5, tts_speed))),
            sentence_silence=0.04,
        )

        self.initial_prompt: str | None = None
        self.logger = SessionLogger(logs_dir) if logs_dir is not None else None
        print("Worker pronto para receber áudio.")

    def set_transcript(self, raw_payload: str) -> str:
        """Recebe texto bruto ou JSON da transcrição original para melhorar ASR e glossário."""
        text = raw_payload.strip()
        try:
            parsed = json.loads(raw_payload)
            if isinstance(parsed, dict):
                if isinstance(parsed.get("cues"), list) and parsed["cues"]:
                    text = " ".join(str(c.get("text", "")).strip() for c in parsed["cues"])
                elif parsed.get("text"):
                    text = str(parsed["text"])
        except json.JSONDecodeError:
            pass
        self.initial_prompt = extract_initial_prompt(text) or None
        print(f"Transcrição de contexto atualizada: {self.initial_prompt}")
        return self.initial_prompt or ""

    def translate_text(self, english_text: str) -> str:
        if self.mt_kind == "opus":
            assert self.sp_src is not None and self.sp_tgt is not None
            tokens = [">>pob<<", *self.sp_src.encode(english_text, out_type=str), "</s>"]
            results = self.translator.translate_batch(
                [tokens],
                beam_size=2,
                max_decoding_length=140,
            )
            return self.sp_tgt.decode(results[0].hypotheses[0]).strip()

        assert self.tokenizer is not None
        tokens = self.tokenizer.convert_ids_to_tokens(self.tokenizer.encode(english_text))
        results = self.translator.translate_batch(
            [tokens],
            target_prefix=[["por_Latn"]],
            beam_size=1,
            max_decoding_length=140,
        )
        out_tokens = results[0].hypotheses[0]
        if out_tokens and out_tokens[0] == "por_Latn":
            out_tokens = out_tokens[1:]
        return self.tokenizer.decode(
            self.tokenizer.convert_tokens_to_ids(out_tokens),
            skip_special_tokens=True,
        ).strip()

    def _build_prompt(self) -> str | None:
        return self.initial_prompt

    @staticmethod
    def _is_degenerate_asr(text: str) -> bool:
        if _REPEAT_CHAR_RE.search(text):
            return True
        words = [w.lower().strip(",.?!") for w in text.split() if w.strip(",.?!")]
        if len(words) >= 6:
            unique_ratio = len(set(words)) / len(words)
            if unique_ratio < 0.35:
                return True
        return False

    def process_utterance(self, pcm_bytes: bytes, time_sec: float = 0.0) -> tuple[dict, bytes] | None:
        audio_f32 = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if audio_f32.size < int(SAMPLE_RATE_IN * 0.35):
            return None

        t0 = time.perf_counter()
        segments, _ = self.asr.transcribe(
            audio_f32,
            language="en",
            beam_size=1,
            temperature=0.0,
            repetition_penalty=1.18,
            no_repeat_ngram_size=3,
            compression_ratio_threshold=1.8,
            log_prob_threshold=-0.85,
            no_speech_threshold=0.6,
            max_new_tokens=96,
            hallucination_silence_threshold=0.8,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 220, "speech_pad_ms": 120},
            initial_prompt=self._build_prompt(),
            condition_on_previous_text=False,
        )
        valid_texts = [
            seg.text.strip()
            for seg in segments
            if seg.text.strip() and getattr(seg, "no_speech_prob", 0.0) < 0.60
        ]
        en_raw = " ".join(valid_texts).strip()
        asr_ms = (time.perf_counter() - t0) * 1000.0
        if not en_raw or self._is_degenerate_asr(en_raw):
            return None

        en_text = clean_asr_english(en_raw)

        t1 = time.perf_counter()
        pt_text = clean_pt_translation(self.translate_text(en_text))
        mt_ms = (time.perf_counter() - t1) * 1000.0
        if not pt_text:
            return None

        pt_spoken = normalize_for_tts(pt_text)

        t2 = time.perf_counter()
        pcm_chunks = [
            chunk.audio_int16_bytes
            for chunk in self.voice.synthesize(pt_spoken, syn_config=self.syn_config)
        ]
        tts_ms = (time.perf_counter() - t2) * 1000.0

        meta = {
            "time": format_mmss(time_sec),
            "time_sec": round(max(0.0, time_sec), 2),
            "en": en_text,
            "pt": pt_text,
            "pt_spoken": pt_spoken,
            "asr_ms": round(asr_ms, 1),
            "mt_ms": round(mt_ms, 1),
            "tts_ms": round(tts_ms, 1),
        }
        if self.logger is not None:
            self.logger.append(meta)
        return meta, b"".join(pcm_chunks)


def split_at_lowest_energy(
    chunks: list[tuple[bytes, float, float]],
    lookback_chunks: int = 9,
) -> tuple[bytes, float, list[tuple[bytes, float, float]]]:
    """Divide no ponto de menor energia RMS na cauda para evitar cortar sílabas/palavras."""
    if len(chunks) <= 4:
        return b"".join(c for c, _, _ in chunks), chunks[0][2], []
    start_idx = max(4, len(chunks) - lookback_chunks)
    min_idx = min(range(start_idx, len(chunks)), key=lambda i: chunks[i][1])
    head = b"".join(c for c, _, _ in chunks[: min_idx + 1])
    tail = chunks[min_idx + 1 :]
    return head, chunks[0][2], tail


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    pipeline: LocalTranslatorPipeline,
) -> None:
    peer = writer.get_extra_info("peername")
    print(f"Cliente conectado: {peer}")

    queue: asyncio.Queue[tuple[bytes, float] | None] = asyncio.Queue(maxsize=16)
    loop = asyncio.get_running_loop()

    async def inference_consumer() -> None:
        while True:
            item = await queue.get()
            try:
                if item is None:
                    break
                chunk, start_sec = item
                result = await loop.run_in_executor(None, pipeline.process_utterance, chunk, start_sec)
                if result is None:
                    continue
                meta, audio_out = result
                writer.write(pack_frame(FRAME_SUBTITLE, json.dumps(meta, ensure_ascii=False).encode("utf-8")))
                if audio_out:
                    writer.write(pack_frame(FRAME_AUDIO_OUT, audio_out))
                await writer.drain()
            finally:
                queue.task_done()

    consumer_task = asyncio.create_task(inference_consumer())

    # Relógio do stream de áudio: inicia em 00:00 na primeira fala (ou ancora no currentTime do vídeo).
    total_audio_sec = 0.0
    speech_started = False
    video_paused = False
    video_anchor_video_sec: float | None = None
    video_anchor_stream_sec: float = 0.0

    def current_video_sec() -> float:
        if video_anchor_video_sec is not None:
            return max(0.0, video_anchor_video_sec + (total_audio_sec - video_anchor_stream_sec))
        return total_audio_sec

    def clear_pending() -> None:
        nonlocal active_chunks, speech_active, silence_ms
        active_chunks = []
        speech_active = False
        silence_ms = 0
        pre_roll.clear()
        while not queue.empty():
            try:
                item = queue.get_nowait()
                queue.task_done()
                if item is None:
                    break
            except asyncio.QueueEmpty:
                break

    pre_roll: deque[tuple[bytes, float, float]] = deque(maxlen=6)
    active_chunks: list[tuple[bytes, float, float]] = []
    speech_active = False
    silence_ms = 0
    min_chunks = 7
    max_chunks = 40
    pause_ms_trigger = 260
    rms_threshold = 0.009

    async def enqueue_utterance(force: bool = False) -> None:
        nonlocal active_chunks, speech_active, silence_ms
        if not active_chunks:
            return
        if len(active_chunks) < 4:
            if force:
                active_chunks.clear()
                speech_active = False
                silence_ms = 0
            return

        if not force and len(active_chunks) >= max_chunks:
            payload, start_sec, tail = split_at_lowest_energy(active_chunks)
            active_chunks = tail
            speech_active = bool(tail)
            silence_ms = 0
        else:
            payload = b"".join(c for c, _, _ in active_chunks)
            start_sec = active_chunks[0][2]
            active_chunks = []
            speech_active = False
            silence_ms = 0

        if queue.full():
            try:
                _ = queue.get_nowait()
                queue.task_done()
            except asyncio.QueueEmpty:
                pass
        await queue.put((payload, start_sec))

    try:
        while True:
            frame = await read_frame(reader)
            if frame is None:
                break
            ftype, payload = frame
            if ftype == FRAME_TRANSCRIPT and payload:
                pipeline.set_transcript(payload.decode("utf-8", errors="replace"))
                continue
            if ftype == FRAME_SYNC_TIME and payload:
                try:
                    sync_data = json.loads(payload.decode("utf-8"))
                    if "time" in sync_data:
                        video_anchor_video_sec = float(sync_data.get("time", 0.0))
                        video_anchor_stream_sec = total_audio_sec
                    if sync_data.get("clear"):
                        clear_pending()
                    if "paused" in sync_data:
                        paused_flag = bool(sync_data["paused"])
                        if paused_flag and not video_paused:
                            await enqueue_utterance(force=True)
                            pre_roll.clear()
                        video_paused = paused_flag
                except (ValueError, json.JSONDecodeError):
                    pass
                continue
            if ftype == FRAME_FLUSH:
                await enqueue_utterance(force=True)
                break
            if ftype != FRAME_AUDIO_IN or not payload:
                continue

            if video_paused:
                continue

            samples = np.frombuffer(payload, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
            chunk_sec = len(payload) / BYTES_PER_SEC
            chunk_ms = max(20, int(chunk_sec * 1000))

            if rms >= rms_threshold:
                speech_started = True

            if not speech_started and video_anchor_video_sec is None:
                chunk_start_sec = 0.0
            else:
                chunk_start_sec = current_video_sec()
                total_audio_sec += chunk_sec

            if rms >= rms_threshold:
                if not speech_active:
                    speech_active = True
                    active_chunks.extend(pre_roll)
                    pre_roll.clear()
                silence_ms = 0
                active_chunks.append((payload, rms, chunk_start_sec))
            elif speech_active:
                silence_ms += chunk_ms
                active_chunks.append((payload, rms, chunk_start_sec))
            else:
                pre_roll.append((payload, rms, chunk_start_sec))

            if speech_active and silence_ms >= pause_ms_trigger and len(active_chunks) >= min_chunks:
                await enqueue_utterance(force=True)
            elif len(active_chunks) >= max_chunks:
                await enqueue_utterance(force=False)
    finally:
        await queue.put(None)
        await consumer_task
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        print(f"Cliente desconectado: {peer}")


async def serve(host: str, port: int, pipeline: LocalTranslatorPipeline) -> None:
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _request_shutdown() -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_shutdown)
        except NotImplementedError:
            pass

    server = await asyncio.start_server(
        lambda r, w: handle_client(r, w, pipeline),
        host,
        port,
    )
    addrs = ", ".join(str(sock.getsockname()) for sock in server.sockets)
    print(f"Worker TCP escutando em {addrs} (Ctrl+C para encerrar)")
    async with server:
        await stop_event.wait()
    print("\nWorker encerrado com segurança.")


class _TeeStream:
    """Duplica stdout/stderr para um arquivo de debug com flush imediato."""

    def __init__(self, primary, log_file) -> None:
        self._primary = primary
        self._log_file = log_file

    def write(self, data: str) -> int:
        self._primary.write(data)
        self._primary.flush()
        self._log_file.write(data)
        self._log_file.flush()
        return len(data)

    def flush(self) -> None:
        self._primary.flush()
        self._log_file.flush()

    def isatty(self) -> bool:
        return self._primary.isatty()


def main() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    default_models = str(root_dir / "models")
    default_logs = str(root_dir / "logs")
    parser = argparse.ArgumentParser(description="Worker local S2S Tradutor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--models-dir", default=os.environ.get("S2S_MODELS_DIR", default_models))
    parser.add_argument("--whisper-model", default=os.environ.get("S2S_WHISPER_MODEL", "base.en"))
    parser.add_argument("--mt-backend", choices=("auto", "opus", "nllb"), default=os.environ.get("S2S_MT_BACKEND", "auto"))
    parser.add_argument("--tts-speed", type=float, default=float(os.environ.get("S2S_TTS_SPEED", "1.15")))
    parser.add_argument("--threads", type=int, default=int(os.environ.get("S2S_CPU_THREADS", "8")))
    parser.add_argument("--logs-dir", default=os.environ.get("S2S_LOGS_DIR", default_logs))
    parser.add_argument("--transcript-file", default="", help="Arquivo opcional com a transcrição original da aula")
    args = parser.parse_args()

    log_fh = None
    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    if args.logs_dir:
        logs_path = Path(args.logs_dir)
        logs_path.mkdir(parents=True, exist_ok=True)
        worker_log = logs_path / f"worker-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
        log_fh = worker_log.open("a", encoding="utf-8")
        sys.stdout = _TeeStream(orig_stdout, log_fh)
        sys.stderr = _TeeStream(orig_stderr, log_fh)
        print(f"Log de debug do worker gravado em: {worker_log}")

    try:
        pipeline = LocalTranslatorPipeline(
            models_dir=Path(args.models_dir),
            whisper_model=args.whisper_model,
            cpu_threads=args.threads,
            mt_backend=args.mt_backend,
            tts_speed=args.tts_speed,
            logs_dir=Path(args.logs_dir) if args.logs_dir else None,
        )
        if args.transcript_file:
            pipeline.set_transcript(Path(args.transcript_file).read_text(encoding="utf-8"))

        try:
            asyncio.run(serve(args.host, args.port, pipeline))
        except KeyboardInterrupt:
            print("\nWorker encerrado com segurança.")
    finally:
        sys.stdout = orig_stdout
        sys.stderr = orig_stderr
        if log_fh is not None:
            log_fh.close()
    sys.exit(0)


if __name__ == "__main__":
    main()
