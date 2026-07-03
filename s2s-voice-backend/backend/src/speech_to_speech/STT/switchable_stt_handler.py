"""STT handler that loads multiple engines and switches between them at runtime.

The active engine is chosen per utterance from `stt_selector`, which the realtime
session handler updates when the client changes `audio.input.transcription.model`.
This gives the UI a live Whisper <-> Parakeet toggle without rebuilding the
pipeline or restarting the backend.

Both sub-handlers are real `BaseHandler` STT handlers, but we drive them inline by
calling `.process()` directly (their own `run()` loop is unused), so their yielded
`Transcription` / `PartialTranscription` objects flow straight to our queue_out.
"""

from __future__ import annotations

import logging
from queue import Queue
from threading import Event
from typing import Any, Iterator

from speech_to_speech.baseHandler import BaseHandler
from speech_to_speech.pipeline.handler_types import STTIn, STTOut
from speech_to_speech.STT import stt_selector

logger = logging.getLogger(__name__)


class SwitchableSTTHandler(BaseHandler[STTIn, STTOut]):
    def setup(
        self,
        faster_whisper_kwargs: dict[str, Any] | None = None,
        parakeet_kwargs: dict[str, Any] | None = None,
        default_engine: str = stt_selector.FASTER_WHISPER,
    ) -> None:
        faster_whisper_kwargs = faster_whisper_kwargs or {}
        parakeet_kwargs = parakeet_kwargs or {}

        # Sub-handlers are driven via .process(); give them throwaway queues and a
        # private stop event so their background run() loop is never used.
        self._noqueue: Queue = Queue()
        self._noevent = Event()
        self._engines: dict[str, BaseHandler[STTIn, STTOut]] = {}

        from speech_to_speech.STT.faster_whisper_handler import FasterWhisperSTTHandler
        from speech_to_speech.STT.parakeet_tdt_handler import ParakeetTDTSTTHandler

        logger.info("SwitchableSTT: loading faster-whisper (%s) ...", faster_whisper_kwargs.get("model_name"))
        self._engines[stt_selector.FASTER_WHISPER] = FasterWhisperSTTHandler(
            self._noevent, self._noqueue, self._noqueue, setup_kwargs=faster_whisper_kwargs
        )

        logger.info("SwitchableSTT: loading parakeet-tdt (%s) ...", parakeet_kwargs.get("model_name") or "default 0.6b-v3")
        self._engines[stt_selector.PARAKEET] = ParakeetTDTSTTHandler(
            self._noevent, self._noqueue, self._noqueue, setup_kwargs=parakeet_kwargs
        )

        stt_selector.set_engine(default_engine)
        logger.info("SwitchableSTT ready. engines=%s default=%s", list(self._engines), stt_selector.get_engine())

    def process(self, vad_audio: STTIn) -> Iterator[STTOut]:
        name = stt_selector.get_engine()
        engine = self._engines.get(name) or self._engines[stt_selector.FASTER_WHISPER]
        yield from engine.process(vad_audio)

    def on_session_end(self) -> None:
        for engine in self._engines.values():
            try:
                engine.on_session_end()
            except Exception as e:  # noqa: BLE001
                logger.debug("SwitchableSTT: on_session_end error on %s: %s", type(engine).__name__, e)

    def cleanup(self) -> None:
        for engine in self._engines.values():
            try:
                engine.cleanup()
            except Exception as e:  # noqa: BLE001
                logger.debug("SwitchableSTT: cleanup error on %s: %s", type(engine).__name__, e)
