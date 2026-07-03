#!/usr/bin/env bash
# ============================================================================
#  Start the speech-to-speech realtime backend.
#  Run on the Linux GPU server (after setup.sh):   bash run.sh
#
#  Serves the WebSocket the frontend needs at:
#     ws://<this-server-ip>:${WS_PORT}/v1/realtime
# ============================================================================
set -euo pipefail
cd "$(dirname "$0")"

# ---- load config ----------------------------------------------------------
if [[ -f .env ]]; then
  set -a; . ./.env; set +a
else
  echo "!! No .env found. Copy .env.example to .env and edit it first."
  exit 1
fi

REPO_DIR="speech-to-speech"
[[ -d "$REPO_DIR" ]] || { echo "!! $REPO_DIR not found. Run: bash setup.sh"; exit 1; }

# defaults
WS_HOST="${WS_HOST:-0.0.0.0}"
WS_PORT="${WS_PORT:-8765}"
STT="${STT:-faster-whisper}"
TTS="${TTS:-kokoro}"
LLM_MODEL="${LLM_MODEL:-gpt-4o-mini}"
LLM_BASE_URL="${LLM_BASE_URL:-}"
LLM_API_KEY="${LLM_API_KEY:-not-needed}"

echo "==> Starting speech-to-speech (realtime mode)"
echo "    STT=$STT  TTS=$TTS"
echo "    LLM: model=$LLM_MODEL  base_url=${LLM_BASE_URL:-<OpenAI default>}"
echo "    Endpoint for the frontend:  ws://<server-ip>:${WS_PORT}/v1/realtime"
echo ""

cd "$REPO_DIR"

# Build the argument list. --mode realtime is the one that serves /v1/realtime.
ARGS=(
  --mode realtime
  --ws_host "$WS_HOST"
  --ws_port "$WS_PORT"
  --stt "$STT"
  --tts "$TTS"
  --llm_backend responses-api
  --model_name "$LLM_MODEL"
  --responses_api_api_key "$LLM_API_KEY"
)
# only pass base_url if set (empty -> falls back to OpenAI)
if [[ -n "$LLM_BASE_URL" ]]; then
  ARGS+=( --responses_api_base_url "$LLM_BASE_URL" )
fi

exec uv run speech-to-speech "${ARGS[@]}"
