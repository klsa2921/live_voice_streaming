from __future__ import annotations

import io
import logging
import wave
from typing import Any, Iterator, Optional

import httpx
import numpy as np
from rich.console import Console

from speech_to_speech.baseHandler import BaseHandler
from speech_to_speech.pipeline.handler_types import STTIn, STTOut
from speech_to_speech.pipeline.messages import Transcription

console = Console()

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000


def _to_wav_bytes(audio: np.ndarray) -> bytes:
    """Encode VAD float32 audio in [-1, 1] as a 16 kHz mono 16-bit WAV."""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class RemoteWhisperSTTHandler(BaseHandler[STTIn, STTOut]):
    """
    Handles Speech To Text by POSTing each utterance to a remote OpenAI-compatible
    Whisper service (/v1/audio/transcriptions). No model is loaded locally.
    """

    def setup(
        self,
        base_url: str = "http://whisper:8000/v1",
        model: str = "whisper-large-v3",
        language: Optional[str] = None,
        timeout: float = 30.0,
        api_key: Optional[str] = None,
        gen_kwargs: dict[str, Any] = {},
    ) -> None:
        self.url = base_url.rstrip("/") + "/audio/transcriptions"
        self.model = model
        self.language = language
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.Client(timeout=timeout, headers=headers)

        # Fail fast with a clear log line if the service is unreachable, but don't
        # abort startup: the service may come up after this container.
        try:
            health_url = base_url.rstrip("/").removesuffix("/v1") + "/health"
            r = self.client.get(health_url)
            logger.info(f"Remote Whisper {health_url} -> {r.status_code}: {r.text[:200]}")
        except httpx.HTTPError as e:
            logger.warning(f"Remote Whisper health check failed ({e}); will retry per request")
        logger.info(f"RemoteWhisperSTTHandler ready: url={self.url} model={self.model}")

    def process(self, vad_audio: STTIn) -> Iterator[STTOut]:
        logger.debug("infering remote whisper...")

        data = {"model": self.model, "response_format": "verbose_json"}
        # Auto-detect by default, like the local faster-whisper handler: the reply
        # language is a separate setting applied by the LLM handlers, not here.
        if self.language:
            data["language"] = self.language

        try:
            r = self.client.post(
                self.url,
                data=data,
                files={"file": ("audio.wav", _to_wav_bytes(vad_audio.audio), "audio/wav")},
            )
            r.raise_for_status()
            result = r.json()
        except (httpx.HTTPError, ValueError) as e:
            logger.error(f"Remote Whisper request failed: {e}")
            return

        pred_text = (result.get("text") or "").strip()
        logger.debug("finished remote whisper inference")
        if pred_text:
            detected = result.get("language")
            console.print(f"[yellow]USER: {pred_text}")
            console.print(f"[dim]Detected language: {detected}[/dim]")
            yield Transcription(text=pred_text, language_code=detected)
        else:
            logger.debug("no text detected. skipping...")

    def cleanup(self) -> None:
        print("Stopping RemoteWhisperSTTHandler")
        self.client.close()
