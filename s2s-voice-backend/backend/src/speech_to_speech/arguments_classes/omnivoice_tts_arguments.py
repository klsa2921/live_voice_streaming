from dataclasses import dataclass, field
from typing import Optional


@dataclass
class OmniVoiceTTSHandlerArguments:
    """Arguments for the remote OmniVoice TTS microservice.

    OmniVoice runs as a SEPARATE container exposing a small FastAPI service
    (see ../ominivoice/server.py) with two synthesis endpoints:
      - POST /synthesize  (voice cloning: text + ref_text + ref_audio file)
      - POST /design      (voice design:  text + instruct)
    Both return a full 24 kHz mono WAV. This handler POSTs to one of them and
    streams the returned audio into the pipeline (resampled to 16 kHz).
    """

    omnivoice_base_url: str = field(
        default="http://omnivoice:8001",
        metadata={
            "help": "Base URL of the OmniVoice container's FastAPI service. On the shared docker "
            "network the default 'http://omnivoice:8001' resolves to the container. Default is "
            "'http://omnivoice:8001'."
        },
    )
    omnivoice_mode: str = field(
        default="auto",
        metadata={
            "help": "Which OmniVoice endpoint to use: 'synthesize' (voice cloning, needs "
            "omnivoice_ref_audio + omnivoice_ref_text), 'design' (voice design, needs "
            "omnivoice_instruct), or 'auto'. Auto picks 'synthesize' when a ref_audio is set, "
            "else 'design' when an instruct is set. Default is 'auto'."
        },
    )
    omnivoice_ref_audio: Optional[str] = field(
        default=None,
        metadata={
            "help": "Path (inside THIS backend container) to a short reference clip for voice "
            "cloning via /synthesize. Mount it into the container and point here. Default is None."
        },
    )
    omnivoice_ref_text: Optional[str] = field(
        default=None,
        metadata={
            "help": "Transcription of omnivoice_ref_audio. Required when using /synthesize voice "
            "cloning. Default is None."
        },
    )
    omnivoice_instruct: Optional[str] = field(
        default="american accent",
        metadata={
            "help": "Instruction for /design voice design. OmniVoice only accepts items from its "
            "fixed attribute vocabulary (e.g. 'american accent', 'australian'), comma-separated — "
            "NOT free-text descriptions. Only used when no voice profile / ref_audio is set; for a "
            "custom or Arabic voice, upload a voice profile (cloning) instead. Default 'american accent'."
        },
    )
    omnivoice_speed: float = field(
        default=1.0,
        metadata={"help": "Speech speed multiplier. > 1.0 faster, < 1.0 slower. Default is 1.0."},
    )
    omnivoice_timeout: float = field(
        default=60.0,
        metadata={"help": "HTTP timeout in seconds for a single OmniVoice synthesis request. Default is 60.0."},
    )
    omnivoice_blocksize: int = field(
        default=512,
        metadata={"help": "Audio chunk size in samples for streaming output. Default is 512."},
    )
    omnivoice_sentence_by_sentence: bool = field(
        default=True,
        metadata={
            "help": "Synthesize one sentence per request instead of coalescing all queued text into "
            "one call. Lets audio start after the first sentence (not after the whole reply) and "
            "gives each sentence its own synthesis so they don't run together. Default True. Pair "
            "with --stream_batch_sentences 1 so the LLM emits sentences as they complete."
        },
    )
    omnivoice_inter_sentence_silence_ms: int = field(
        default=250,
        metadata={
            "help": "Silence (ms) appended after each synthesized utterance so sentences get a clean "
            "gap and words don't blur together. Set to 0 to disable, or higher (e.g. 1000) for a "
            "longer pause. Default 250."
        },
    )
