from dataclasses import dataclass, field
from typing import Literal, Optional

from speech_to_speech.wake_word import DEFAULT_GREETING_PROMPT


@dataclass
class ModuleArguments:
    device: Optional[str] = field(
        default=None,
        metadata={"help": "If specified, overrides the device for all handlers."},
    )
    mode: Optional[Literal["local", "socket", "websocket", "realtime"]] = field(
        default="realtime",
        metadata={
            "help": "The mode to run the pipeline in. Either 'local', 'socket', 'websocket', or 'realtime'. Default is 'realtime'."
        },
    )
    local_mac_optimal_settings: bool = field(
        default=False,
        metadata={
            "help": "If specified, sets the optimal settings for Mac OS. Sets Parakeet TDT for STT, MLX LM for language model, and Qwen3-TTS for TTS, with MPS device and local mode."
        },
    )
    stt: Optional[
        Literal[
            "whisper",
            "whisper-mlx",
            "mlx-audio-whisper",
            "faster-whisper",
            "parakeet-tdt",
            "switchable",
            "paraformer",
            "remote-whisper",
        ]
    ] = field(
        default="parakeet-tdt",
        metadata={
            "help": "The STT to use. Either 'whisper', 'whisper-mlx', 'mlx-audio-whisper', 'faster-whisper', 'parakeet-tdt', 'switchable' (loads both, live UI toggle), 'paraformer', or 'remote-whisper' (remote OpenAI-compatible transcription service). Default is 'parakeet-tdt'."
        },
    )
    llm_backend: Optional[Literal["transformers", "mlx-lm", "responses-api"]] = field(
        default="responses-api",
        metadata={
            "help": "The LLM backend to use. Either 'transformers', 'mlx-lm', or 'responses-api'. Default is 'responses-api'."
        },
    )
    tts: Optional[
        Literal["melo", "chatTTS", "facebookMMS", "pocket", "kokoro", "qwen3", "omnivoice", "switchable"]
    ] = field(
        default="qwen3",
        metadata={
            "help": "The TTS to use. Either 'chatTTS', 'facebookMMS', 'pocket', 'kokoro', 'qwen3', "
            "'omnivoice' (remote OmniVoice HTTP service), or 'switchable' (loads both kokoro + "
            "omnivoice and lets the UI toggle live). Default is 'qwen3'."
        },
    )
    log_level: str = field(
        default="info",
        metadata={"help": "Provide logging level. Example --log_level debug, default=info."},
    )
    enable_live_transcription: bool = field(
        default=True,
        metadata={
            "help": "Enable live transcription display while user is speaking (works with parakeet-tdt). Default is true."
        },
    )
    live_transcription_update_interval: float = field(
        default=0.25,
        metadata={"help": "Update interval for live transcription in seconds (default: 0.25s = 250ms)"},
    )
    live_transcription_min_silence_ms: int = field(
        default=500,
        metadata={
            "help": "Minimum silence duration (ms) before ending speech when live transcription is enabled (default: 500ms)"
        },
    )
    require_wake_word: bool = field(
        default=False,
        metadata={
            "help": "Gate replies behind a wake word: the assistant stays idle until it hears a wake phrase and goes idle again on a sleep phrase. Default false (answers every utterance)."
        },
    )
    wake_phrases: str = field(
        default="hey voxera,hello voxera,hi voxera",
        metadata={"help": "Comma-separated phrases that start responding (matched case/punctuation-insensitively)."},
    )
    sleep_phrases: str = field(
        default="stop voxera,goodbye voxera,bye voxera",
        metadata={"help": "Comma-separated phrases that stop responding and return the assistant to idle."},
    )
    wake_greeting: bool = field(
        default=True,
        metadata={
            "help": "When wake gating is on, speak a short greeting (e.g. 'Hi, how can I help?') when the "
            "user says only a wake phrase. False keeps the old silent-listen behaviour. Default true."
        },
    )
    wake_greeting_prompt: str = field(
        default=DEFAULT_GREETING_PROMPT,
        metadata={
            "help": "Instruction that steers the on-wake greeting the model generates. Reply language is "
            "handled automatically by the reply-language selector."
        },
    )
