#!/usr/bin/env bash
# Opens an https tunnel (ngrok) to this app's backend so TikTok can send the browser back after you log in.
# TikTok's web login only accepts https redirect addresses, and localhost is http.
#
# One time: sign up at ngrok.com, `ngrok config add-authtoken <your token>`, copy your free static domain from the ngrok dashboard (Domains),
# and set TIKTOK_REDIRECT_URI=https://<that domain>/tiktok/callback in backend/.env.
#
# Run this while you connect TikTok, and stop it (Ctrl-C) afterwards: while it runs, the internet can reach the backend's public routes.
set -euo pipefail
cd "$(dirname "$0")/.."
URI=$(grep -E '^TIKTOK_REDIRECT_URI=' backend/.env | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)
case "$URI" in
  https://*) ;;
  *) echo "Set TIKTOK_REDIRECT_URI=https://<your ngrok domain>/tiktok/callback in backend/.env first (it is '${URI:-empty}' now)." >&2; exit 1 ;;
esac
HOST=$(printf '%s' "$URI" | sed -E 's#https://([^/]+)/.*#\1#')
command -v ngrok >/dev/null || { echo "ngrok is not installed: https://ngrok.com/download" >&2; exit 1; }
echo "Tunnelling https://$HOST to http://localhost:8001 (the backend). Press Ctrl-C to stop."
exec ngrok http --url="https://$HOST" 8001
