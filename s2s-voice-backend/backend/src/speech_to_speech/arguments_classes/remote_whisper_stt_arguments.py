from dataclasses import dataclass, field
from typing import Optional


@dataclass
class RemoteWhisperSTTHandlerArguments:
    """Arguments for a remote OpenAI-compatible Whisper transcription service.

    The service exposes POST /v1/audio/transcriptions (multipart: file + model)
    and returns JSON with "text" (and "language" for verbose_json). This handler
    encodes each VAD utterance as a 16 kHz mono WAV and POSTs it there, so no STT
    model runs in this container (useful on a machine without a GPU).
    """

    remote_whisper_base_url: str = field(
        default="http://whisper:8000/v1",
        metadata={
            "help": "Base URL of the OpenAI-compatible Whisper service, including /v1. "
            "Default is 'http://whisper:8000/v1'."
        },
    )
    remote_whisper_model: str = field(
        default="whisper-large-v3",
        metadata={"help": "Model id sent in the transcription request. Default is 'whisper-large-v3'."},
    )
    remote_whisper_language: Optional[str] = field(
        default=None,
        metadata={
            "help": "Force a transcription language (e.g. 'en'). Default None = let the service auto-detect, "
            "matching the local faster-whisper behaviour."
        },
    )
    remote_whisper_timeout: float = field(
        default=30.0,
        metadata={"help": "HTTP timeout in seconds for a single transcription request. Default is 30.0."},
    )
    remote_whisper_api_key: Optional[str] = field(
        default=None,
        metadata={"help": "Optional bearer token for the service. Default None (no auth header)."},
    )
