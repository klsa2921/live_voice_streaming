import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from queue import Empty, Queue
from threading import Event as ThreadingEvent
from typing import Any, Callable, Optional, TypeVar

import numpy as np
from fastapi import FastAPI, File, Form, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from openai.types.realtime import (
    ConversationItemCreateEvent,
    InputAudioBufferAppendEvent,
    InputAudioBufferCommitEvent,
    ResponseCancelEvent,
    ResponseCreateEvent,
    SessionUpdateEvent,
)

from speech_to_speech.api.openai_realtime.service import RealtimeService, ServerEvent
from speech_to_speech.pipeline.cancel_scope import CancelScope
from speech_to_speech.pipeline.control import SESSION_END, PipelineControlMessage, is_control_message
from speech_to_speech.pipeline.events import (
    AssistantTextEvent,
    PipelineEvent,
    SpeechStartedEvent,
    SpeechStoppedEvent,
    TokenUsageEvent,
)
from speech_to_speech.pipeline.messages import AUDIO_RESPONSE_DONE, PIPELINE_END
from speech_to_speech.pipeline.queue_types import AudioInItem, AudioOutItem, TextEventItem

logger = logging.getLogger(__name__)
MAX_AUDIO_BATCH_BYTES = 6400
# If should_listen stays cleared this long with nothing playing and no active
# response, the send-loop watchdog force-recovers it (self-heals a barge-in lock-out).
SHOULD_LISTEN_TIMEOUT_S = 15.0
QItem = TypeVar("QItem")


async def _send_event(ws: WebSocket, event: ServerEvent) -> None:
    try:
        await ws.send_json(event.model_dump())
    except Exception as e:
        logger.error(f"Failed to send event to client: {e}")


async def _send_events(ws: WebSocket, events: list[ServerEvent]) -> None:
    for event in events:
        await _send_event(ws, event)


def _keep_audio_sentinel(item: Any) -> bool:
    return isinstance(item, bytes) and item == AUDIO_RESPONSE_DONE


def _keep_user_text_event(item: Any) -> bool:
    return isinstance(item, (SpeechStoppedEvent, TokenUsageEvent))


def _keep_pipeline_control(item: Any) -> bool:
    """Preserve lifecycle sentinels when draining internal queues; drop data."""
    return isinstance(item, PipelineControlMessage) or (isinstance(item, bytes) and item == PIPELINE_END)


def create_app(
    service: RealtimeService,
    input_queue: Queue[AudioInItem],
    output_queue: Queue[AudioOutItem],
    text_output_queue: Queue[TextEventItem],
    should_listen: ThreadingEvent,
    response_playing: ThreadingEvent | None,
    cancel_scope: CancelScope | None,
    stop_event: ThreadingEvent,
    internal_queues: list[Queue[Any]] | None = None,
) -> FastAPI:
    # Intermediate pipeline queues (LLM -> LM processor -> TTS) that must be
    # drained on a session boundary so a previous session's leftover text/audio
    # isn't synthesized into the next one. output_queue/text_output_queue are the
    # edge queues, already handled below; these are the ones between them.
    internal_queues = internal_queues or []

    def _flush_queue(q: Queue[QItem], *, preserve: Callable[[QItem], bool] | None = None) -> None:
        """Drain a queue, optionally preserving items matching *preserve*.

        Preserved items are re-inserted at the **front** of the queue
        (atomically under the queue's mutex) so they are processed before
        anything a pipeline thread may have enqueued during the drain.
        """
        preserved: list[QItem] = []
        while True:
            try:
                item = q.get_nowait()
                if preserve and preserve(item):
                    preserved.append(item)
            except Empty:
                break
        if preserved:
            with q.mutex:
                for item in reversed(preserved):
                    q.queue.appendleft(item)
                q.not_empty.notify(len(preserved))

    def _flush_internal_queues() -> None:
        """Drop leftover LLM->TTS work (queued sentences of a cancelled or previous
        response) so it isn't synthesized after a cancel / barge-in / session
        boundary. Lifecycle sentinels (SESSION_END, PIPELINE_END) are preserved."""
        for q in internal_queues:
            _flush_queue(q, preserve=_keep_pipeline_control)

    def clean_session(preserve: Callable[[Any], bool] | None = None) -> None:
        # Invalidate in-flight LLM/TTS work (cooperative cancel via is_stale), then
        # flush queues. reset() clears discarding only; generation stays bumped.
        # Blocking HTTP reads are not interrupted here; see ResponsesApiModelHandler.process.
        if cancel_scope:
            cancel_scope.cancel()
        # Drain the intermediate LLM->TTS queues FIRST (dropping any leftover
        # sentences of the previous response), then the edge audio/text queues, so
        # nothing already queued gets synthesized after the boundary.
        _flush_internal_queues()
        _flush_queue(output_queue, preserve=preserve)
        _flush_queue(text_output_queue, preserve=preserve)
        if response_playing:
            response_playing.clear()
        if cancel_scope:
            cancel_scope.reset()
        should_listen.set()

    def _to_audio_bytes(chunk: AudioOutItem) -> bytes:
        if isinstance(chunk, PipelineControlMessage):
            raise TypeError(f"unexpected control message on audio output queue: {chunk!r}")
        if isinstance(chunk, np.ndarray) or hasattr(chunk, "tobytes"):
            return chunk.tobytes()
        return chunk

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.websockets = {}
        app.state.webrtc_sessions: dict[str, Any] = {}
        app.state.active_session: Optional[str] = None  # type: ignore[misc]
        app.state.send_task = asyncio.create_task(_send_loop())
        yield
        app.state.send_task.cancel()
        try:
            await app.state.send_task
        except asyncio.CancelledError:
            pass
        for ws in list(app.state.websockets.values()):
            try:
                await ws.close()
            except Exception:
                pass
        for session in list(app.state.webrtc_sessions.values()):
            try:
                await session.close()
            except Exception:
                pass

    app = FastAPI(lifespan=lifespan)

    # The web UI is served from a different origin than this backend, so the browser
    # needs CORS headers to READ responses (e.g. the voice-profile list). Allow all
    # origins — this is a self-hosted tool with no cookie auth, so the exposure is the
    # same as the WebSocket already being reachable.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.websocket("/v1/realtime")
    async def realtime_endpoint(ws: WebSocket) -> None:
        await ws.accept()

        if app.state.websockets or app.state.webrtc_sessions:
            logger.warning("Rejected connection: a session is already active")
            await _send_event(
                ws,
                service.make_error(
                    "Only one concurrent session is supported. Disconnect the existing client first.",
                    _type="session_limit_reached",
                ),
            )
            await ws.close(code=1008, reason="Only one concurrent session is supported")
            return

        session_id = service.register()
        app.state.websockets[session_id] = ws
        app.state.active_session = session_id
        logger.info(f"Client connected (session {session_id})")

        # Defensive: drain edge queues and reset events so stale data from a
        # previous session that survived SESSION_END propagation doesn't leak.
        clean_session()

        try:
            await _send_event(ws, service.build_session_created(session_id))
            # Tell the UI the initial wake state so it can render "sleeping" (say
            # "Hey Voxera") vs "listening" from the moment it connects.
            await _send_event(ws, service.build_wake_state(session_id, "init"))

            while not stop_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.receive_json(), timeout=0.1)
                except asyncio.TimeoutError:
                    continue

                event = service.parse_client_event(raw)
                if event is None:
                    await _send_event(
                        ws,
                        service.make_error(f"Unknown or invalid event: {raw.get('type')}", "unknown_or_invalid_event"),
                    )
                    continue

                if isinstance(event, InputAudioBufferAppendEvent):
                    chunks = service.handle_audio_append(session_id, event)
                    rt_cfg = service._state(session_id).runtime_config
                    for chunk in chunks:
                        input_queue.put((chunk, rt_cfg))

                elif isinstance(event, InputAudioBufferCommitEvent):
                    err = service.handle_audio_commit(session_id)
                    if err:
                        await _send_event(ws, err)

                elif isinstance(event, SessionUpdateEvent):
                    err = service.handle_session_update(session_id, event)
                    if err:
                        await _send_event(ws, err)

                elif isinstance(event, ConversationItemCreateEvent):
                    events = service.handle_conversation_item_create(session_id, event)
                    if events:
                        await _send_events(ws, events)

                elif isinstance(event, ResponseCreateEvent):
                    result = service.handle_response_create(session_id, event)
                    if result:
                        if result.type != "error" and cancel_scope:
                            cancel_scope.new_response()
                        await _send_event(ws, result)

                elif isinstance(event, ResponseCancelEvent):
                    was_active = service._state(session_id).in_response
                    if was_active and cancel_scope:
                        cancel_scope.cancel()
                    _flush_internal_queues()
                    _flush_queue(output_queue, preserve=_keep_audio_sentinel)
                    _flush_queue(text_output_queue, preserve=_keep_user_text_event)
                    events = service.handle_response_cancel(session_id)
                    if events:
                        await _send_events(ws, events)
                    if response_playing:
                        response_playing.clear()

        except WebSocketDisconnect:
            logger.info(f"Client {session_id} disconnected")
        except Exception as e:
            logger.error(f"Client {session_id} error: {type(e).__name__}: {e}", exc_info=True)
        finally:
            clean_session()
            service.unregister(session_id)
            if not service._conns:
                input_queue.put(SESSION_END)
                logger.info("Last client disconnected, sent SESSION_END")
            app.state.websockets.pop(session_id, None)
            app.state.active_session = None
            logger.info(f"Client {session_id} removed")

    @app.get("/v1/usage")
    async def usage_endpoint() -> dict[str, Any]:
        return service.get_usage()

    @app.get("/v1/stt_engine")
    async def stt_engine_endpoint(name: str | None = None) -> dict[str, Any]:
        """Live-switch the STT engine (only effective with --stt switchable).
        The UI hits this fire-and-forget when its engine dropdown changes."""
        from speech_to_speech.STT import stt_selector

        if name:
            stt_selector.set_engine(name)
        return {"engine": stt_selector.get_engine()}

    @app.get("/v1/tts_engine")
    async def tts_engine_endpoint(name: str | None = None) -> dict[str, Any]:
        """Live-switch the TTS engine (only effective with --tts switchable).
        The UI hits this fire-and-forget when its TTS engine dropdown changes."""
        from speech_to_speech.TTS import tts_selector

        logger.info("/v1/tts_engine requested name=%r (switchable=%s)", name, tts_selector.is_switchable())
        if name:
            tts_selector.set_engine(name)
        return {"engine": tts_selector.get_engine(), "switchable": tts_selector.is_switchable()}

    @app.post("/v1/tts_voice_profile")
    async def tts_voice_profile_save(
        name: str = Form(...),
        ref_audio: UploadFile = File(...),
        ref_text: str = Form(""),
    ) -> dict[str, Any]:
        """Create/replace a named OmniVoice voice profile (name + clip + transcript)
        and make it active. Takes effect on the next reply when --tts is omnivoice
        or switchable."""
        from speech_to_speech.TTS import voice_ref_store

        data = await ref_audio.read()
        logger.info(
            "/v1/tts_voice_profile received: name=%r file=%r (%d bytes), ref_text=%r",
            name, ref_audio.filename, len(data), (ref_text or "")[:60],
        )
        return voice_ref_store.save_profile(name, data, ref_audio.filename or "ref.wav", ref_text)

    @app.post("/v1/tts_voice_profile/import")
    async def tts_voice_profile_import(
        file: UploadFile = File(...),
        name: str = Form(""),
    ) -> Any:
        """Create/replace an OmniVoice voice profile from a Voicebox export zip
        (manifest.json + samples.json + samples/*.wav) and make it active. The
        profile name comes from the manifest unless `name` overrides it."""
        from speech_to_speech.TTS import voice_ref_store

        data = await file.read()
        logger.info("/v1/tts_voice_profile/import received: file=%r (%d bytes), name=%r", file.filename, len(data), name)
        try:
            return voice_ref_store.import_voicebox_zip(data, name)
        except ValueError as e:
            logger.warning("Voice profile import rejected: %s", e)
            return JSONResponse(status_code=400, content={"error": str(e)})

    @app.post("/v1/tts_voice_profile/select")
    async def tts_voice_profile_select(name: str = Form("")) -> dict[str, Any]:
        """Activate a saved profile by name (empty name clears the active profile)."""
        from speech_to_speech.TTS import voice_ref_store

        return voice_ref_store.set_active(name)

    @app.post("/v1/tts_voice_profile/delete")
    async def tts_voice_profile_delete(name: str = Form(...)) -> dict[str, Any]:
        from speech_to_speech.TTS import voice_ref_store

        return voice_ref_store.delete_profile(name)

    @app.get("/v1/tts_voice_profiles")
    async def tts_voice_profiles_list() -> dict[str, Any]:
        from speech_to_speech.TTS import voice_ref_store

        return voice_ref_store.status()

    @app.get("/v1/stt_language")
    async def stt_language_endpoint(name: str | None = None) -> dict[str, Any]:
        """Live-switch the transcription language. The UI hits this fire-and-forget
        when its language dropdown changes. 'auto' means per-utterance detection."""
        from speech_to_speech.STT import language_selector

        if name:
            language_selector.set_language(name)
        return {"language": language_selector.get_language()}

    async def _send_loop() -> None:
        """Poll pipeline output queues and send to each connected client."""
        pending_output_item = None
        last_listen_ok = time.monotonic()
        while not stop_event.is_set():
            try:
                # Watchdog: recover a stuck 'should_listen'. It is legitimately clear
                # only briefly (end-of-speech -> STT/LLM -> playback). If it stays clear
                # with nothing playing and no active response, a barge-in/cancel left the
                # pipeline locked out — force it back so the user isn't stuck muted.
                now = time.monotonic()
                if should_listen.is_set():
                    last_listen_ok = now
                else:
                    playing = response_playing.is_set() if response_playing else False
                    in_resp = (
                        service._state(app.state.active_session).in_response
                        if app.state.active_session
                        else False
                    )
                    if not playing and not in_resp and (now - last_listen_ok) > SHOULD_LISTEN_TIMEOUT_S:
                        logger.warning(
                            "Watchdog: should_listen stuck clear for %.1fs — recovering listening",
                            now - last_listen_ok,
                        )
                        should_listen.set()
                        if cancel_scope:
                            cancel_scope.response_done()
                        last_listen_ok = now

                # Process text events first (speech_started cancels active response)
                if text_output_queue:
                    try:
                        text_msg = text_output_queue.get_nowait()
                        is_speech_start = isinstance(text_msg, SpeechStartedEvent)

                        was_in_response = False
                        if is_speech_start and app.state.active_session:
                            was_in_response = service._state(app.state.active_session).in_response

                        if cancel_scope and cancel_scope.discarding and isinstance(text_msg, AssistantTextEvent):
                            pass
                        else:
                            for cid in service.connection_ids:
                                if not isinstance(text_msg, PipelineEvent):
                                    continue
                                events = service.dispatch_pipeline_event(cid, text_msg)
                                if not events:
                                    continue
                                ws = app.state.websockets.get(cid)
                                if ws:
                                    await _send_events(ws, events)
                                rtc = app.state.webrtc_sessions.get(cid)
                                if rtc:
                                    await rtc.send_events(events)

                        if is_speech_start and was_in_response:
                            active_cfg = (
                                service._state(app.state.active_session).runtime_config
                                if app.state.active_session
                                else None
                            )
                            if active_cfg is None or active_cfg.interrupt_response_enabled:
                                try:
                                    if cancel_scope:
                                        cancel_scope.cancel()
                                    # Drop leftover queued sentences too, or the TTS
                                    # keeps synthesizing the old response after barge-in.
                                    _flush_internal_queues()
                                    _flush_queue(output_queue, preserve=_keep_audio_sentinel)
                                    _flush_queue(text_output_queue, preserve=_keep_user_text_event)
                                    if response_playing and response_playing.is_set():
                                        response_playing.clear()
                                    logger.info("Speech during response: cancelled, queues flushed")
                                except Exception as e:
                                    # Never leave the pipeline half-cancelled: keep listening
                                    # so the user isn't muted, and clear the discard guard.
                                    logger.error("Barge-in cancel failed, restoring safe state: %s", e)
                                    should_listen.set()
                                    if cancel_scope:
                                        cancel_scope.response_done()
                            else:
                                logger.info("Speech during response: interrupt_response disabled, ignoring")
                    except Empty:
                        pass

                # In WebRTC mode PipelineAudioTrack.recv() owns output_queue exclusively.
                if not app.state.webrtc_sessions:
                    try:
                        if pending_output_item is not None:
                            audio_chunk = pending_output_item
                            pending_output_item = None
                        else:
                            audio_chunk = output_queue.get_nowait()

                        if isinstance(audio_chunk, bytes) and audio_chunk == PIPELINE_END:
                            for cid in service.connection_ids:
                                ws = app.state.websockets.get(cid)
                                if ws:
                                    await _send_events(ws, service.finish_audio_response(cid))
                            break

                        if isinstance(audio_chunk, bytes) and audio_chunk == AUDIO_RESPONSE_DONE:
                            for cid in service.connection_ids:
                                ws = app.state.websockets.get(cid)
                                if ws:
                                    await _send_events(ws, service.finish_audio_response(cid))
                            if response_playing:
                                response_playing.clear()
                            if cancel_scope:
                                cancel_scope.response_done()
                            should_listen.set()
                            logger.info("Response complete, listening re-enabled")
                            continue

                        if is_control_message(audio_chunk):
                            continue

                        if cancel_scope and cancel_scope.discarding:
                            continue

                        audio_chunk = _to_audio_bytes(audio_chunk)

                        audio_batch = bytearray(audio_chunk)
                        while len(audio_batch) < MAX_AUDIO_BATCH_BYTES:
                            try:
                                next_chunk = output_queue.get_nowait()
                            except Empty:
                                break

                            if (
                                isinstance(next_chunk, bytes) and next_chunk in {PIPELINE_END, AUDIO_RESPONSE_DONE}
                            ) or is_control_message(next_chunk, SESSION_END.kind):
                                pending_output_item = next_chunk
                                break

                            next_audio = _to_audio_bytes(next_chunk)
                            if len(audio_batch) + len(next_audio) > MAX_AUDIO_BATCH_BYTES:
                                pending_output_item = next_chunk
                                break
                            audio_batch.extend(next_audio)

                        if response_playing and not response_playing.is_set():
                            response_playing.set()
                            should_listen.set()

                        for cid in service.connection_ids:
                            ws = app.state.websockets.get(cid)
                            if ws:
                                await _send_events(ws, service.encode_audio_chunk(cid, bytes(audio_batch)))
                    except Empty:
                        pass

                await asyncio.sleep(0.01)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Send loop error: {e}")

    @app.post("/v1/realtime")
    async def webrtc_offer(request: Request) -> Response:
        """
        WebRTC SDP handshake endpoint (OpenAI Realtime WebRTC protocol).

        Client POSTs an SDP offer with Content-Type: application/sdp and receives
        an SDP answer. Audio flows over WebRTC media tracks; events flow over the
        'oai-events' data channel using the same JSON protocol as WebSocket mode.
        """
        if app.state.websockets or app.state.webrtc_sessions:
            return Response(
                content="Only one concurrent session is supported. Disconnect the existing client first.",
                status_code=503,
                media_type="text/plain",
            )

        try:
            from aiortc import RTCPeerConnection, RTCSessionDescription

            from speech_to_speech.api.openai_realtime.webrtc_session import WebRTCSession
        except ImportError:
            return Response(
                content="WebRTC support requires the 'webrtc' extra: pip install 'speech-to-speech[webrtc]'",
                status_code=501,
                media_type="text/plain",
            )

        if "application/sdp" not in request.headers.get("content-type", ""):
            return Response(content="Content-Type must be application/sdp", status_code=415, media_type="text/plain")

        offer_sdp = (await request.body()).decode("utf-8")
        session_id = service.register()
        app.state.active_session = session_id

        pc = RTCPeerConnection()

        def _on_closed(sid: str) -> None:
            clean_session()
            service.unregister(sid)
            app.state.webrtc_sessions.pop(sid, None)
            if not service._conns:
                input_queue.put(SESSION_END)
                logger.info("[WebRTC] Last client disconnected, sent SESSION_END")
            app.state.active_session = None
            logger.info("[WebRTC] Session %s removed", sid)

        def _on_cancel_response() -> None:
            if cancel_scope:
                cancel_scope.cancel()
            _flush_internal_queues()
            _flush_queue(output_queue, preserve=_keep_audio_sentinel)
            _flush_queue(text_output_queue, preserve=_keep_user_text_event)
            if response_playing:
                response_playing.clear()

        session = WebRTCSession(
            session_id=session_id,
            pc=pc,
            service=service,
            input_queue=input_queue,
            output_queue=output_queue,
            on_closed=_on_closed,
            on_cancel_response=_on_cancel_response,
            cancel_scope=cancel_scope,
            response_playing=response_playing,
            should_listen=should_listen,
        )
        session.setup_handlers()
        session.add_outbound_track()

        await pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type="offer"))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)

        # Wait for ICE gathering — aiortc gathers host candidates synchronously,
        # but may still be in "gathering" state briefly.
        if pc.iceGatheringState != "complete":
            done = asyncio.Event()

            @pc.on("icegatheringstatechange")
            def _on_ice_change() -> None:
                if pc.iceGatheringState == "complete":
                    done.set()

            try:
                await asyncio.wait_for(done.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                logger.warning("[WebRTC] ICE gathering timed out, returning partial SDP (session %s)", session_id)

        clean_session()
        app.state.webrtc_sessions[session_id] = session
        logger.info("[WebRTC] SDP answer returned (session %s)", session_id)

        return Response(content=pc.localDescription.sdp, status_code=201, media_type="application/sdp")

    return app
