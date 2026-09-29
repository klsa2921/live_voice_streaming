"""
OmniVoice TTS Handler

Talks to the OmniVoice model running as a SEPARATE container (see
../../ominivoice/server.py), rather than loading a model in-process like the
other TTS handlers. It POSTs text to the container's FastAPI service and streams
the returned WAV into the pipeline.

Endpoints (multipart/form-data, return raw audio/wav @ 24 kHz mono):
  - POST /synthesize : voice cloning  (text, ref_text, ref_audio file, speed)
  - POST /design     : voice design   (text, instruct, speed)

OmniVoice returns a full utterance per call (not a token stream), so this
handler coalesces any already-queued text chunks into a single request to cut
round-trips, then slices the returned audio into fixed-size 16 kHz int16 blocks.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
from threading import Event
from time import perf_counter
from typing import Any, Iterator, Optional

import httpx
import numpy as np
from rich.console import Console

from speech_to_speech.baseHandler import BaseHandler
from speech_to_speech.pipeline.cancel_scope import CancelScope
from speech_to_speech.pipeline.control import SESSION_END, is_control_message
from speech_to_speech.pipeline.handler_types import TTSIn, TTSOut
from speech_to_speech.pipeline.messages import AUDIO_RESPONSE_DONE, PIPELINE_END, EndOfResponse, TTSInput

logger = logging.getLogger(__name__)
console = Console()

PIPELINE_SR = 16000

# Sentence terminators across the scripts this pipeline sees: Latin, CJK, the
# Indic danda (Hindi/Telugu commonly just use "."), and the Arabic question mark.
_SENTENCE_END = tuple(".!?…।。！？؟")


def _ends_sentence(text: str) -> bool:
    """True if `text` looks like it ends a full sentence (ignoring trailing
    quotes/brackets), used to stop coalescing at a natural boundary."""
    return text.rstrip().rstrip("\"'”’)]}»").endswith(_SENTENCE_END)


class OmniVoiceTTSHandler(BaseHandler[TTSIn, TTSOut]):
    """Text-to-Speech via the remote OmniVoice HTTP service."""

    def setup(
        self,
        should_listen: Event,
        base_url: str = "http://omnivoice:8001",
        mode: str = "auto",
        ref_audio: Optional[str] = None,
        ref_text: Optional[str] = None,
        instruct: Optional[str] = "american accent",
        speed: float = 1.0,
        timeout: float = 60.0,
        blocksize: int = 512,
        sentence_by_sentence: bool = True,
        inter_sentence_silence_ms: int = 250,
        gen_kwargs: dict[str, Any] | None = None,
        cancel_scope: CancelScope | None = None,
    ) -> None:
        self.should_listen = should_listen
        self.base_url = base_url.rstrip("/")
        self.ref_audio = ref_audio
        self.ref_text = ref_text
        self.instruct = instruct
        self.speed = speed
        self.timeout = timeout
        self.blocksize = blocksize
        self.sentence_by_sentence = sentence_by_sentence
        self.inter_sentence_silence_samples = max(0, int(PIPELINE_SR * inter_sentence_silence_ms / 1000))
        self.cancel_scope = cancel_scope

        self.mode = self._resolve_mode(mode)
        self._initial_ref_audio = self.ref_audio
        self._initial_instruct = self.instruct

        # One reusable client (connection pooling) for the handler's lifetime.
        self.client = httpx.Client(timeout=timeout)

        logger.info(
            "OmniVoice TTS handler ready: url=%s mode=%s (ref_audio=%s, instruct=%r)",
            self.base_url,
            self.mode,
            self.ref_audio,
            self.instruct,
        )
        self.warmup()

    def _resolve_mode(self, mode: str) -> str:
        mode = (mode or "auto").strip().lower()
        if mode == "synthesize":
            if not self.ref_audio:
                raise ValueError(
                    "OmniVoice mode 'synthesize' requires omnivoice_ref_audio (a reference clip "
                    "path inside this container) and omnivoice_ref_text."
                )
            return "synthesize"
        if mode == "design":
            if not self.instruct:
                raise ValueError("OmniVoice mode 'design' requires omnivoice_instruct.")
            return "design"
        if mode == "auto":
            if self.ref_audio:
                return "synthesize"
            if self.instruct:
                return "design"
            raise ValueError(
                "OmniVoice 'auto' mode needs either omnivoice_ref_audio (voice cloning) or "
                "omnivoice_instruct (voice design) to be set."
            )
        raise ValueError(f"Unknown omnivoice_mode {mode!r}. Use 'synthesize', 'design', or 'auto'.")

    def warmup(self) -> None:
        """Probe /health so a misconfigured URL fails loudly at startup, not mid-call."""
        try:
            resp = self.client.get(f"{self.base_url}/health", timeout=10.0)
            resp.raise_for_status()
            logger.info("OmniVoice /health OK: %s", resp.json())
        except Exception as e:
            logger.warning(
                "OmniVoice /health probe failed for %s (%s). The container may still be loading; "
                "synthesis will be retried per request.",
                self.base_url,
                e,
            )

    # ── request building ──────────────────────────────────────────────
    def _synthesize(self, text: str) -> bytes:
        """POST one utterance to OmniVoice and return raw WAV bytes.

        An active voice profile uploaded at runtime (via /v1/tts_voice_profile)
        always wins: it forces voice-cloning with that clip regardless of the
        configured mode. Otherwise we fall back to the configured mode.
        """
        from speech_to_speech.TTS import voice_ref_store

        uploaded = voice_ref_store.get_ref()
        # Track the endpoint actually hit so the TTFA log isn't misleading (an active
        # profile forces /synthesize regardless of the configured mode).
        self._last_endpoint = "synthesize" if (uploaded or self.mode == "synthesize") else "design"
        if uploaded:
            url = f"{self.base_url}/synthesize"
            ref_text = uploaded.get("text") or ""
            ref_preview = (ref_text[:60] + "…") if len(ref_text) > 60 else ref_text
            logger.info(
                "OmniVoice -> POST %s [voice-clone, profile=%r, sample_file=%r, %d bytes ref, ref_text=%r, %d chars]",
                url, uploaded.get("name"), uploaded["filename"], len(uploaded["audio"]), ref_preview, len(text),
            )
            files = {"ref_audio": (uploaded["filename"], uploaded["audio"], "audio/wav")}
            data = {"text": text, "ref_text": uploaded["text"], "speed": str(self.speed)}
            resp = self.client.post(url, data=data, files=files)
            logger.info("OmniVoice <- %s %s (%d bytes)", url, resp.status_code, len(resp.content))
            if resp.status_code != 200:
                raise RuntimeError(f"OmniVoice /synthesize (profile) returned {resp.status_code}: {resp.text[:300]}")
            return resp.content

        if self.mode == "synthesize":
            ref_path = Path(self.ref_audio) if self.ref_audio else None
            if ref_path is None or not ref_path.exists():
                raise FileNotFoundError(
                    f"OmniVoice ref_audio not found inside this container: {self.ref_audio!r}. "
                    "Mount the clip and set omnivoice_ref_audio to its in-container path."
                )
            url = f"{self.base_url}/synthesize"
            logger.info("OmniVoice -> POST %s [voice-clone, ref_audio=%s, %d chars]", url, ref_path.name, len(text))
            with open(ref_path, "rb") as f:
                files = {"ref_audio": (ref_path.name, f.read(), "audio/wav")}
            data = {
                "text": text,
                "ref_text": self.ref_text or "",
                "speed": str(self.speed),
            }
            resp = self.client.post(url, data=data, files=files)
        else:  # design
            url = f"{self.base_url}/design"
            logger.info("OmniVoice -> POST %s [voice-design, instruct=%r, %d chars]", url, self.instruct, len(text))
            data = {
                "text": text,
                "instruct": self.instruct or "",
                "speed": str(self.speed),
            }
            resp = self.client.post(url, data=data)

        logger.info("OmniVoice <- %s %s (%d bytes)", url, resp.status_code, len(resp.content))
        if resp.status_code != 200:
            detail = resp.text[:400]
            if self.mode == "design" and "instruct" in detail.lower():
                raise RuntimeError(
                    "OmniVoice /design rejected the instruct "
                    f"{self.instruct!r}. Design mode only accepts OmniVoice's fixed attribute "
                    "vocabulary (e.g. 'american accent'), NOT free text. For a custom/Arabic "
                    "voice, save a voice profile in the UI (cloning) — that uses /synthesize and "
                    f"ignores instruct. Server said: {detail}"
                )
            raise RuntimeError(f"OmniVoice /{self.mode} returned {resp.status_code}: {detail}")
        return resp.content

    def _decode_wav(self, wav_bytes: bytes) -> tuple[np.ndarray, int]:
        """Decode WAV bytes to float32 mono in [-1, 1] and its sample rate.

        Prefers soundfile (handles any subtype) but falls back to the stdlib
        `wave` module, since soundfile is not a guaranteed dependency on Linux.
        OmniVoice returns 24 kHz mono PCM-16 WAV, which `wave` reads natively.
        """
        try:
            import soundfile as sf

            audio, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
            audio = np.asarray(audio, dtype=np.float32)
        except Exception:
            import wave

            with wave.open(io.BytesIO(wav_bytes), "rb") as w:
                n_channels = w.getnchannels()
                sampwidth = w.getsampwidth()
                sr = w.getframerate()
                frames = w.readframes(w.getnframes())
            if sampwidth != 2:
                raise RuntimeError(
                    f"OmniVoice returned {sampwidth * 8}-bit WAV; expected 16-bit PCM. "
                    "Install soundfile in this container to decode other formats."
                )
            audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            if n_channels > 1:
                audio = audio.reshape(-1, n_channels)

        if audio.ndim > 1:  # stereo -> mono
            audio = audio.mean(axis=1)
        return audio, int(sr)

    def _wav_to_pipeline_chunks(self, wav_bytes: bytes) -> Iterator[np.ndarray]:
        """Decode WAV bytes, resample to 16 kHz, yield int16 blocks of blocksize."""
        from scipy.signal import resample_poly

        audio, sr = self._decode_wav(wav_bytes)

        if sr != PIPELINE_SR:
            gcd = np.gcd(PIPELINE_SR, int(sr))
            audio = resample_poly(audio, up=PIPELINE_SR // gcd, down=int(sr) // gcd)

        audio_i16 = np.clip(audio * 32768.0, -32768, 32767).astype(np.int16)

        # Trailing silence so this utterance doesn't butt straight up against the
        # next sentence's audio (a clean gap instead of blurred word boundaries).
        if self.inter_sentence_silence_samples > 0:
            audio_i16 = np.concatenate(
                [audio_i16, np.zeros(self.inter_sentence_silence_samples, dtype=np.int16)]
            )

        gen = self.cancel_scope.generation if self.cancel_scope else None
        for i in range(0, len(audio_i16), self.blocksize):
            if gen is not None and self.cancel_scope is not None and self.cancel_scope.is_stale(gen):
                logger.info("OmniVoice TTS generation cancelled (interruption)")
                return
            chunk = audio_i16[i : i + self.blocksize]
            if len(chunk) < self.blocksize:
                chunk = np.pad(chunk, (0, self.blocksize - len(chunk)))
            yield chunk

    # ── coalescing (fewer HTTP round-trips) ───────────────────────────
    def _coalesce_pending_tts_input(self, current_input: TTSInput) -> tuple[str, Optional[str]]:
        """Drain contiguous queued TTSInput text into one string for a single request."""
        text = current_input.text
        language_code = current_input.language_code
        if not hasattr(self.queue_in, "mutex") or not hasattr(self.queue_in, "queue"):
            return text or "", language_code

        parts = [text.strip()] if text and text.strip() else []

        # Sentence-by-sentence: if we already hold a complete sentence, synthesize
        # it alone so audio starts sooner and each sentence gets its own utterance
        # (and its own trailing pause). Only keep merging while the fragment so far
        # doesn't yet end a sentence (e.g. the stream split mid-sentence).
        if self.sentence_by_sentence and parts and _ends_sentence(parts[-1]):
            return parts[0], language_code

        with self.queue_in.mutex:
            while self.queue_in.queue:
                nxt = self.queue_in.queue[0]
                if is_control_message(nxt, SESSION_END.kind):
                    break
                if isinstance(nxt, bytes) and nxt == PIPELINE_END:
                    break
                if isinstance(nxt, EndOfResponse):
                    break
                if not isinstance(nxt, TTSInput):
                    break
                if (
                    language_code is not None
                    and nxt.language_code is not None
                    and nxt.language_code != language_code
                ):
                    break
                self.queue_in.queue.popleft()
                if nxt.text.strip():
                    parts.append(nxt.text.strip())
                if language_code is None:
                    language_code = nxt.language_code
                if self.sentence_by_sentence and _ends_sentence(nxt.text):
                    break  # stop at the first complete sentence

        return " ".join(parts).strip(), language_code

    def process(self, tts_input: TTSIn) -> Iterator[TTSOut]:
        if isinstance(tts_input, EndOfResponse):
            yield AUDIO_RESPONSE_DONE
            return

        # NOTE: we deliberately do NOT map the realtime session's "voice" (e.g.
        # "Aiden", "am_adam") onto OmniVoice's instruct — those names mean nothing to
        # OmniVoice and would break /design. OmniVoice uses the active voice profile
        # (cloning) or the configured instruct only.
        # Capture the generation BEFORE the (slow) synthesis so that if the session
        # ends or a barge-in cancels during the HTTP call, we drop the finished
        # audio instead of playing a previous session's leftover into the new one.
        gen = self.cancel_scope.generation if self.cancel_scope else None

        text, _language_code = self._coalesce_pending_tts_input(tts_input)
        text = text or "Hello."

        console.print(f"[green]ASSISTANT: {text}")

        try:
            start = perf_counter()
            wav_bytes = self._synthesize(text)
            logger.info("OmniVoice /%s TTFA: %.2fs", getattr(self, "_last_endpoint", self.mode), perf_counter() - start)
            if gen is not None and self.cancel_scope is not None and self.cancel_scope.is_stale(gen):
                logger.info("OmniVoice: dropping stale utterance (session/response changed during synthesis)")
                return
            yield from self._wav_to_pipeline_chunks(wav_bytes)
        except Exception as e:
            logger.error("Error during OmniVoice generation: %s", e, exc_info=True)

    def on_session_end(self) -> None:
        self.ref_audio = self._initial_ref_audio
        self.instruct = self._initial_instruct
        logger.debug("OmniVoice TTS session state reset")

    def cleanup(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass
        logger.info("OmniVoice TTS handler cleaned up")
