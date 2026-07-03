#!/usr/bin/env bash
# ============================================================================
#  One-time setup for the speech-to-speech backend.
#  Run on the Linux GPU server:   bash setup.sh
# ============================================================================
set -euo pipefail
cd "$(dirname "$0")"

# ---- load config ----------------------------------------------------------
if [[ -f .env ]]; then
  set -a; . ./.env; set +a
else
  echo "!! No .env found. Copy .env.example to .env and edit it first:"
  echo "     cp .env.example .env && nano .env"
  exit 1
fi

S2S_BRANCH="${S2S_BRANCH:-feat/webrtc-transport}"
S2S_EXTRAS="${S2S_EXTRAS:-faster-whisper,kokoro,websocket}"
REPO_DIR="speech-to-speech"

echo "==> Checking prerequisites"
command -v git >/dev/null || { echo "git is required"; exit 1; }

# ---- install uv (fast Python package manager) if missing ------------------
if ! command -v uv >/dev/null 2>&1; then
  echo "==> Installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

# ---- optional: report GPU ------------------------------------------------
if command -v nvidia-smi >/dev/null 2>&1; then
  echo "==> GPU detected:"
  nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true
else
  echo "!! WARNING: nvidia-smi not found. Realtime voice will be very slow on CPU."
fi

# ---- clone / update the backend repo -------------------------------------
if [[ -d "$REPO_DIR/.git" ]]; then
  echo "==> Updating existing clone ($REPO_DIR)"
  git -C "$REPO_DIR" fetch origin "$S2S_BRANCH"
  git -C "$REPO_DIR" checkout "$S2S_BRANCH"
  git -C "$REPO_DIR" pull --ff-only origin "$S2S_BRANCH"
else
  echo "==> Cloning huggingface/speech-to-speech ($S2S_BRANCH)"
  git clone -b "$S2S_BRANCH" https://github.com/huggingface/speech-to-speech.git "$REPO_DIR"
fi

# ---- install dependencies -------------------------------------------------
echo "==> Installing dependencies (this downloads a lot the first time)"
cd "$REPO_DIR"
uv sync
if [[ -n "$S2S_EXTRAS" ]]; then
  # turn "a,b,c" into: speech-to-speech[a,b,c]
  echo "==> Installing extras: $S2S_EXTRAS"
  uv pip install "speech-to-speech[${S2S_EXTRAS}]"
fi

echo ""
echo "==> Setup complete."
echo "    Next:  bash run.sh"
