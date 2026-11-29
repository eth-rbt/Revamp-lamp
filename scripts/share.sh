#!/usr/bin/env bash
# Run the workshop server behind a public HTTPS link so phones can join.
# Anyone with the link can reach the server until you press Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")/.."
port="${PORT:-8000}"
log="$(mktemp)"
cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$port" >"$log" 2>&1 &
tunnel=$!
trap 'kill "$tunnel" 2>/dev/null; rm -f "$log"' EXIT
url=""
for _ in $(seq 60); do
  url="$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$log" | head -1 || true)"
  [ -n "$url" ] && break
  kill -0 "$tunnel" 2>/dev/null || break
  sleep .5
done
if [ -z "$url" ]; then
  cat "$log" >&2
  echo "The tunnel did not start." >&2
  exit 1
fi
printf '\n  Participants: %s\n  Host:         %s/host\n\n' "$url" "$url"
# A variable set here wins over the same name in .env.
REVAMP_ORIGIN="$url" .venv/bin/python -m uvicorn revamp.app:app --env-file .env \
  --host 127.0.0.1 --port "$port" --ws-max-size 4096
