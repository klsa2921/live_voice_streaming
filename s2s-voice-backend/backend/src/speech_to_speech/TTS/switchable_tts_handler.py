"""TTS handler that loads multiple engines and switches between them at runtime.

The active engine is chosen per utterance from `tts_selector`, which the
`/v1/tts_engine` route updates when the UI's engine dropdown changes. This gives
a live Kokoro <-> OmniVoice toggle without rebuilding the pipeline or restarting.

Kokoro runs in-process (small local model); OmniVoice is a remote HTTP service, so
loading it costs no VRAM. Both sub-handlers are real `BaseHandler` TTS handlers,
but we drive them inline by calling `.process()` directly (their own `run()` loop
is unused), so their yielded audio chunks flow straight to our queue_out.
"""

from __future__ import annotations

import logging
from queue import Queue
from threading import Event
from typing import Any, Iterator

from speech_to_speech.baseHandler import BaseHandler
from speech_to_speech.pipeline.handler_types import TTSIn, TTSOut
from speech_to_speech.TTS import tts_selector

logger = logging.getLogger(__name__)


class SwitchableTTSHandler(BaseHandler[TTSIn, TTSOut]):
    def setup(
        self,
        should_listen: Event,
        kokoro_kwargs: dict[str, Any] | None = None,
        omnivoice_kwargs: dict[str, Any] | None = None,
        default_engine: str = tts_selector.KOKORO,
    ) -> None:
        kokoro_kwargs = kokoro_kwargs or {}
        omnivoice_kwargs = omnivoice_kwargs or {}

        # Sub-handlers are driven via .process(); give them a throwaway output queue
        # and a private stop event so their background run() loop is never used. Their
        # queue_in, however, is pointed at OUR real input queue so coalescing handlers
        # (OmniVoice) can drain pending text chunks correctly.
        self._noqueue: Queue = Queue()
        self._noevent = Event()
        self._engines: dict[str, BaseHandler[TTSIn, TTSOut]] = {}

        from speech_to_speech.TTS.kokoro_handler import KokoroTTSHandler
        from speech_to_speech.TTS.omnivoice_handler import OmniVoiceTTSHandler

        logger.info("SwitchableTTS: loading kokoro (%s) ...", kokoro_kwargs.get("model_name") or "default")
        self._engines[tts_selector.KOKORO] = KokoroTTSHandler(
            self._noevent,
            queue_in=self.queue_in,
            queue_out=self._noqueue,
            setup_args=(should_listen,),
            setup_kwargs=kokoro_kwargs,
        )

        logger.info("SwitchableTTS: loading omnivoice (%s) ...", omnivoice_kwargs.get("base_url"))
        self._engines[tts_selector.OMNIVOICE] = OmniVoiceTTSHandler(
            self._noevent,
            queue_in=self.queue_in,
            queue_out=self._noqueue,
            setup_args=(should_listen,),
            setup_kwargs=omnivoice_kwargs,
        )

        tts_selector.set_switchable(True)
        tts_selector.set_engine(default_engine)
        self._last_logged: str | None = None
        logger.info("SwitchableTTS ready. engines=%s default=%s", list(self._engines), tts_selector.get_engine())

    def process(self, tts_input: TTSIn) -> Iterator[TTSOut]:
        name = tts_selector.get_engine()
        engine = self._engines.get(name)
        if engine is None:
            logger.warning("SwitchableTTS: engine %r not loaded; falling back to kokoro", name)
            name = tts_selector.KOKORO
            engine = self._engines[tts_selector.KOKORO]
        if name != self._last_logged:
            logger.info("SwitchableTTS dispatching to engine: %s (%s)", name, type(engine).__name__)
            self._last_logged = name
        yield from engine.process(tts_input)

    def on_session_end(self) -> None:
        for engine in self._engines.values():
            try:
                engine.on_session_end()
            except Exception as e:  # noqa: BLE001
                logger.debug("SwitchableTTS: on_session_end error on %s: %s", type(engine).__name__, e)

    def cleanup(self) -> None:
        for engine in self._engines.values():
            try:
                engine.cleanup()
            except Exception as e:  # noqa: BLE001
                logger.debug("SwitchableTTS: cleanup error on %s: %s", type(engine).__name__, e)
