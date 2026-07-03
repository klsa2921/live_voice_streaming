# ============================================================================
#  Voxera frontend UI. Serves plain HTTP on 7860 — TLS is terminated by the
#  Caddy reverse proxy in front (see ../caddy/Caddyfile), which fronts both the
#  UI and the backend on one HTTPS origin. Builds from the LOCAL ./app copy.
# ============================================================================
# Base is overridable so it can be pulled from a reachable registry (e.g. Harbor)
# when Docker Hub is blocked:
#   --build-arg UI_BASE_IMAGE=harbor.int.taqniat.ae/library/python:3.11-slim
ARG UI_BASE_IMAGE=python:3.11-slim
FROM ${UI_BASE_IMAGE}

WORKDIR /app

# the rebranded frontend source
COPY app/ /app/

RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 7860

# Plain HTTP; Caddy adds TLS in front. (Do NOT add uvicorn --ssl-* here — double
# TLS would break the proxy hop.)
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "7860"]
