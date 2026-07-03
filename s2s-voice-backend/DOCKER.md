# Running the stack in Docker

Files: [Dockerfile](Dockerfile), [ui/Dockerfile](ui/Dockerfile), [docker-compose.yml](docker-compose.yml), [.env.example](.env.example)

All images come from **public registries** (Docker Hub / GHCR) — no private registry needed.

## Prerequisites on the server
- Docker + Docker Compose v2
- **NVIDIA Container Toolkit** (so the s2s container can use the GPU).
  Quick test: `docker run --rm --gpus all pytorch/pytorch:2.1.2-cuda12.1-cudnn8-runtime nvidia-smi`

## What images are involved
Three pulled + one built:

1. **Base image** — `pytorch/pytorch:2.1.2-cuda12.1-cudnn8-runtime` (Docker Hub, CUDA + PyTorch).
2. **LiteLLM bridge** — `ghcr.io/berriai/litellm:main-stable` (plain image, **no database**).
3. **UI base** — `python:3.11-slim` (Docker Hub), used by `ui/Dockerfile`.
4. **App image (`s2s`)** — built locally from the [Dockerfile] on top of the base.

## Services
| Service | Container | Port | Role |
|---|---|---|---|
| `litellm` | s2s-litellm | 4000 | Responses-API bridge → your llama.cpp Gemma |
| `s2s` | s2s-realtime | 8765 | voice pipeline (VAD/STT/TTS) |
| `ui` | s2s-ui | **3035** | web frontend |

## Why the LiteLLM bridge?
Your Gemma runs on **llama.cpp**, which serves `/v1/chat/completions`. The voice
backend calls the OpenAI **Responses API** (`/v1/responses`). LiteLLM translates:

```
 s2s  --responses--►  litellm:4000  --chat/completions--►  llama-gemma:8080
```

`litellm` and `s2s` join the external network (`LLM_NETWORK`, default
`docker_jupyter_app-network`) so they can reach `llama-gemma` by name. Edit
`litellm/config.yaml` if you rename the container or alias.

## Build + run
```bash
cp .env.example .env      # review LLM_MODEL, LLM_NETWORK, ports
docker compose build      # builds s2s + ui; pulls base/litellm/python images
docker compose up -d
docker compose logs -f
```

> The build needs internet (git clone + pip). First run downloads the STT/TTS
> model weights into `./cache/huggingface` (a mounted volume), so later starts
> are fast.

## Endpoints
- Voice WebSocket (for the UI's direct s2s URL): `ws://<server-ip>:8765/v1/realtime`
- Web UI: `http://<server-ip>:3035`

## Test the LLM chain
```bash
# llama.cpp is up (chat completions):
curl -s http://<gemma-host>:8090/v1/models
# the bridge exposes the Responses API (no auth on the plain image):
curl -s http://localhost:4000/v1/responses \
  -H "content-type: application/json" \
  -d '{"model":"gemma4","input":"say hi"}'
```
A reply from the second call means the backend will work.

## Handy commands
```bash
docker compose ps                        # status
docker compose logs -f s2s               # follow one service
docker compose down                      # stop
docker compose up -d --force-recreate    # restart after .env change
docker compose build --no-cache s2s      # clean rebuild of the app image
```
