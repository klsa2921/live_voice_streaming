# speech-to-speech backend — deploy kit

This folder sets up the **backend AI server** for the `hf-realtime-voice` /
`live_voice_streaming` frontend. Copy this whole folder to your **Linux GPU
server** and run two scripts.

The backend is [`huggingface/speech-to-speech`](https://github.com/huggingface/speech-to-speech)
(branch `feat/webrtc-transport`). It runs the full voice pipeline —
**VAD → speech-to-text → your LLM → text-to-speech** — and exposes an
OpenAI-Realtime-compatible WebSocket at **`/v1/realtime`**, which is exactly
what the frontend connects to.

```
 [ Your browser ]                [ Windows: frontend ]         [ Linux GPU server: THIS ]
  mic + speakers  ── HTTP ──►  hf-realtime-voice UI  ── WS ──►  speech-to-speech
                               (uvicorn :7860)                  (realtime :8765 /v1/realtime)
                                                                        │
                                                                        ▼
                                                          your existing local LLM (OpenAI-compatible)
```

---

## What you need on the GPU server
- Linux with an **NVIDIA GPU** + drivers (`nvidia-smi` should work). CPU-only
  will be far too slow for realtime.
- `git` and `curl` (the setup script installs `uv`, the Python manager, itself).
- Network access from the frontend machine to this server's port `8765`.
- Your **LLM already running** somewhere reachable, exposing an
  **OpenAI-compatible** API (Ollama, vLLM, LM Studio, llama.cpp server, …).

## Two ways to run
- **Docker (recommended for your setup)** → see **[DOCKER.md](DOCKER.md)**. Supports
  pulling the base image and/or the prebuilt app image from your **Harbor** registry.
- **Bare-metal scripts** → the `setup.sh` / `run.sh` steps below.

## Steps (on the GPU server)

```bash
# 1. copy this folder over, then:
cd s2s-voice-backend

# 2. create your config and edit it (LLM url/model are the important bits)
cp .env.example .env
nano .env

# 3. one-time install (clones the repo, installs deps + models' code)
bash setup.sh

# 4. run it
bash run.sh
```

On success it serves: **`ws://<this-server-ip>:8765/v1/realtime`**

> Line-endings note: if you edited these scripts on Windows and bash complains
> about `\r`, run: `sed -i 's/\r$//' *.sh .env`

---

## Configuring it to use YOUR local LLM

All done in `.env`:

```ini
LLM_BASE_URL=http://<llm-host>:<port>/v1     # must be reachable from the GPU server
LLM_MODEL=<your model name/tag>
LLM_API_KEY=not-needed                       # or your real key for hosted APIs
```

Key rule about `LLM_BASE_URL`:
- LLM on the **same** GPU server → `http://localhost:11434/v1` (Ollama example).
- LLM on a **different** machine (e.g. your laptop) → use that machine's LAN IP,
  **not** `localhost`, e.g. `http://192.168.1.50:11434/v1`, and open its firewall.

Common examples:
| Your LLM server | LLM_BASE_URL | LLM_MODEL example |
|---|---|---|
| Ollama | `http://<host>:11434/v1` | `qwen2.5:7b-instruct` |
| vLLM | `http://<host>:8000/v1` | the served model id |
| LM Studio | `http://<host>:1234/v1` | model name shown in LM Studio |

Under the hood `run.sh` passes these as the backend's flags:
`--llm_backend responses-api --model_name … --responses_api_base_url … --responses_api_api_key …`

---

## Then point the frontend at it

On your Windows machine, run the frontend:
```powershell
git clone https://huggingface.co/spaces/smolagents/hf-realtime-voice
cd hf-realtime-voice
pip install -r requirements.txt
uvicorn server:app --reload --port 7860
```
Open <http://localhost:7860>, open **Settings**, and set the **direct s2s server
URL** to:
```
ws://<gpu-server-ip>:8765/v1/realtime
```
Allow microphone access (works because the page is on `localhost`).

> The frontend does **not** need `LOAD_BALANCER_URL` for this direct setup — the
> in-app Settings URL is enough.

---

## Choosing engines (optional)
In `.env`:
- `STT=faster-whisper` (reliable on CUDA) or `parakeet-tdt` (NVIDIA, higher quality, heavier install).
- `TTS=kokoro` (reliable cross-platform) or `qwen3` (default, higher quality).
- `S2S_EXTRAS` controls which engine packages get installed — keep it in sync
  with the STT/TTS you pick.

## Troubleshooting
- **Frontend connects but no audio / immediate close** → check the `run.sh`
  console; usually the LLM base URL isn't reachable from the GPU server. Test
  with `curl $LLM_BASE_URL/models` from the server.
- **Verify exact flags for your checkout** → `cd speech-to-speech && uv run speech-to-speech --help`.
- **Confirm the port/route it actually printed** at startup and use that in the
  frontend Settings.
