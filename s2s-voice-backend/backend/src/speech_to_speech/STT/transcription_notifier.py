from __future__ import annotations

import logging
from queue import Queue
from threading import Event
from typing import Iterator, Union

from openai.types.realtime.realtime_response_create_params import RealtimeResponseCreateParams

from speech_to_speech.api.openai_realtime.runtime_config import RuntimeConfig
from speech_to_speech.baseHandler import BaseHandler
from speech_to_speech.LLM.chat import make_user_message
from speech_to_speech.pipeline.events import PartialTranscriptionEvent, TranscriptionCompletedEvent
from speech_to_speech.pipeline.handler_types import LLMIn, STTOut
from speech_to_speech.pipeline.messages import GenerateResponseRequest, PartialTranscription, Transcription
from speech_to_speech.pipeline.queue_types import TextEventItem
from speech_to_speech.wake_word import WakeConfig, apply_wake_gate

logger = logging.getLogger(__name__)


class TranscriptionNotifier(BaseHandler[STTOut, Union[STTOut, LLMIn]]):
    """Sits between STT and LLM.

    For **realtime mode** (no ``runtime_config``): emits transcription events
    on ``text_output_queue`` for protocol translation but yields nothing -- the
    ``RealtimeService`` builds ``GenerateResponseRequest`` directly.

    For **legacy mode** (``runtime_config`` provided): appends the user
    message to ``runtime_config.chat`` and yields a
    ``GenerateResponseRequest`` so the LLM handler receives a uniform input
    type regardless of pipeline mode.
    """

    def setup(
        self,
        text_output_queue: Queue[TextEventItem] | None = None,
        runtime_config: RuntimeConfig | None = None,
        should_listen: Event | None = None,
        wake_config: WakeConfig | None = None,
    ) -> None:
        self.text_output_queue = text_output_queue
        self.runtime_config = runtime_config
        self.should_listen = should_listen
        self.wake_config = wake_config or WakeConfig()
        # Handler-local gate state (this handler is per-pipeline, not per-connection,
        # in the non-realtime modes it serves). Idle at start when gating is on.
        self.awake = not self.wake_config.require_wake_word

    def on_session_end(self) -> None:
        # A new session re-arms the wake gate to its initial state.
        self.awake = not self.wake_config.require_wake_word

    def process(self, transcription: STTOut) -> Iterator[Union[STTOut, LLMIn]]:
        if isinstance(transcription, PartialTranscription):
            if self.text_output_queue and transcription.text:
                self.text_output_queue.put(PartialTranscriptionEvent(delta=str(transcription.text)))
                logger.debug("Partial transcription: %s", str(transcription.text)[:80])
            return

        if isinstance(transcription, Transcription):
            text = transcription.text
            language_code = transcription.language_code
        else:
            text = transcription
            language_code = None

        transcript = str(text)
        # Always close the client-visible transcription item. Empty final STT
        # results should not trigger the LLM, but clients may already have
        # received partial deltas and still need a completed event.
        if self.text_output_queue is not None:
            self.text_output_queue.put(TranscriptionCompletedEvent(transcript=transcript, language_code=language_code))

        if not transcript:
            logger.debug("Transcription completed with empty transcript")
            if self.should_listen is not None:
                self.should_listen.set()
                logger.debug("Empty transcription completed; listening re-enabled")
            return

        if language_code:
            logger.info("Transcription completed (language=%s): %s", language_code, transcript)
        else:
            logger.info("Transcription completed: %s", transcript)

        # Wake-word gate (parity with the realtime path). Suppress the LLM turn
        # while idle / on a sleep phrase; re-arm listening so the next phrase is
        # still heard (no response will run to re-arm should_listen).
        if self.wake_config.require_wake_word:
            gate = apply_wake_gate(transcript, self.awake, self.wake_config)
            self.awake = gate.awake
            if gate.transition == "woke":
                logger.info("Wake word detected — assistant is now listening.")
            elif gate.transition == "slept":
                logger.info("Sleep word detected — assistant is now idle.")
            if gate.forward_text is None:
                if (
                    gate.transition == "woke"
                    and self.wake_config.greeting_enabled
                    and self.runtime_config is not None
                ):
                    # Bare wake with no request: greet out loud instead of silence.
                    # Anchor on the wake utterance and steer with a per-turn greeting
                    # instruction (persona/reply-language preserved).
                    self.runtime_config.chat.add_item(make_user_message(transcript))
                    if self.should_listen is not None:
                        self.should_listen.set()
                    base_instructions = (self.runtime_config.session.instructions or "").strip()
                    greeting_instructions = f"{base_instructions}\n\n{self.wake_config.greeting_prompt}".strip()
                    yield GenerateResponseRequest(
                        runtime_config=self.runtime_config,
                        language_code=language_code,
                        response=RealtimeResponseCreateParams(instructions=greeting_instructions),
                    )
                    return
                if self.should_listen is not None:
                    self.should_listen.set()
                return
            transcript = gate.forward_text

        if self.runtime_config is not None:
            self.runtime_config.chat.add_item(make_user_message(transcript))
            yield GenerateResponseRequest(
                runtime_config=self.runtime_config,
                language_code=language_code,
            )
