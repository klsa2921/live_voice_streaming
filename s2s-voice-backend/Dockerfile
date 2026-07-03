# ============================================================================
#  speech-to-speech realtime backend — self-contained image.
#  Copies the local ./backend source at build time and installs deps + chosen
#  STT/TTS extras. Base image already has CUDA + cuDNN + PyTorch.
# ============================================================================
# BASE_IMAGE is overridable so you can pull it from your own Harbor registry,
# e.g. --build-arg BASE_IMAGE=harbor.mycorp.com/library/pytorch:2.4.0-cuda12.1-cudnn9-devel
ARG BASE_IMAGE=pytorch/pytorch:2.4.0-cuda12.1-cudnn9-devel
FROM ${BASE_IMAGE}

# extras = pip optional-dependencies that pull in the STT/TTS engines
ARG S2S_EXTRAS=faster-whisper,kokoro,websocket

# The backend needs Python 3.11+ (uses typing.Self). The 2.1.2 base ships
# Python 3.10, so we let uv manage a standalone 3.11 for the app's venv.
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/root/.cache/huggingface \
    UV_PYTHON=3.11

# git for any VCS-sourced pip deps, ffmpeg + libsndfile for audio, build-essential +
# python headers because the -runtime base has no compiler (some wheels build from
# source), espeak-ng for Kokoro TTS phonemization.
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ffmpeg libsndfile1 build-essential python3-dev espeak-ng \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

# fetch a standalone CPython 3.11 that uv will use for the venv (base is 3.10)
RUN uv python install 3.11

WORKDIR /usr/src/app

# Pin the project to 3.11 (uv reads .python-version), then build the venv on it.
RUN echo "3.11" > .python-version
RUN uv venv --python 3.11 .venv

# Install deps first so this slow layer is cached until pyproject.toml changes,
# not on every source edit. Mirrors backend/Dockerfile's own caching approach.
COPY backend/pyproject.toml ./
RUN uv sync --no-dev --python 3.11 --no-install-project

# Copy the local backend source and install the project itself + chosen extras.
COPY backend/ ./
RUN uv sync --no-dev --python 3.11
RUN uv pip install --python 3.11 ".[${S2S_EXTRAS}]"

# Parakeet TDT engine (NeMo-free) for the "switchable" STT: nano-parakeet runs
# nvidia/parakeet-tdt-0.6b-v3 on CUDA; lingua does its language detection.
# Installed BEFORE the torch reinstall below so the cu121 torch stays authoritative.
RUN uv pip install --python 3.11 nano-parakeet lingua-language-detector

# The host GPU driver here supports CUDA up to 12.4. The default PyPI torch is
# built for a NEWER CUDA, so it can't init the GPU (torch falls back to CPU) and
# faster-whisper's libcublas.so.12 "cannot be loaded". Reinstall torch/torchaudio
# built for CUDA 12.1 so the bundled CUDA libs match this driver.
# --reinstall is REQUIRED: same version number (e.g. 2.5.1) with a different CUDA
# build tag (+cu126 vs +cu121) is otherwise treated as "already satisfied" and skipped.
RUN uv pip install --python 3.11 --reinstall \
        --index-url https://download.pytorch.org/whl/cu121 \
        torch torchaudio

# Hard-fail the build if the venv somehow isn't 3.11 (so we never ship a 3.10 image).
RUN .venv/bin/python -V && .venv/bin/python -c "import sys; assert sys.version_info[:2]==(3,11), sys.version"

# faster-whisper (CTranslate2) loads libcublas.so.12 / libcudnn at runtime.
# Those ship with torch inside the venv but aren't on the default library path,
# so point LD_LIBRARY_PATH at them (fixes "Library libcublas.so.12 is not found").
ENV LD_LIBRARY_PATH=/usr/src/app/.venv/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/src/app/.venv/lib/python3.11/site-packages/nvidia/cudnn/lib:${LD_LIBRARY_PATH}

EXPOSE 8765

# The actual run command (mode/flags/LLM) is supplied by docker-compose.
