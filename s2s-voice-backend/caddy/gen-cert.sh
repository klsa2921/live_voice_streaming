#!/usr/bin/env bash
# Generate the self-signed cert Caddy serves. Pass extra hostnames/IPs to cover
# (your LAN IP so the UI is reachable by IP). localhost + 127.0.0.1 always included.
#
#   ./gen-cert.sh 10.10.99.37            # LAN IP
#   ./gen-cert.sh 10.10.99.37 voxera.lan # + a hostname
#
# Then: docker compose -f ../docker-compose.web.yml up -d --force-recreate caddy
set -euo pipefail
cd "$(dirname "$0")"

SAN="DNS:localhost,DNS:voxera,IP:127.0.0.1"
for host in "$@"; do
  if [[ "$host" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    SAN="$SAN,IP:$host"
  else
    SAN="$SAN,DNS:$host"
  fi
done

mkdir -p certs
MSYS_NO_PATHCONV=1 openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
  -keyout certs/key.pem -out certs/cert.pem \
  -subj "/CN=voxera" \
  -addext "subjectAltName=$SAN"

echo "Wrote certs/cert.pem with SANs: $SAN"
