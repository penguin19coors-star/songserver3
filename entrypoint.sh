#!/bin/sh
# songserver3 entrypoint — refresh yt-dlp, materialize cookies, start server.
set -e

# 1. Keep yt-dlp current (YouTube breaks stale versions fast).
#    YTDLP_UPDATE_ON_START=0 to skip; YTDLP_PRE=--pre to ride the nightly channel.
if [ "${YTDLP_UPDATE_ON_START:-1}" = "1" ]; then
  echo "[entrypoint] updating yt-dlp..."
  pip install -q -U ${YTDLP_PRE:-} "yt-dlp[default]" || echo "[entrypoint] update failed, using baked-in version"
fi
python -c "import yt_dlp; print('[entrypoint] yt-dlp', yt_dlp.version.__version__)"

# 2. Cookies (optional): base64 of a Netscape cookies.txt from a THROWAWAY Google
#    account. Set YTDLP_COOKIES_B64 in Render env vars if YouTube bot-checks the IP.
if [ -n "${YTDLP_COOKIES_B64:-}" ]; then
  echo "${YTDLP_COOKIES_B64}" | base64 -d > /tmp/cookies.txt 2>/dev/null \
    && export COOKIES_FILE=/tmp/cookies.txt \
    && echo "[entrypoint] cookies materialized" \
    || echo "[entrypoint] WARNING: YTDLP_COOKIES_B64 did not decode"
fi

# 3. Serve. Render injects PORT (default 10000); bind 0.0.0.0 so Render detects it.
exec uvicorn app:app --host 0.0.0.0 --port "${PORT:-10000}" \
  --proxy-headers --forwarded-allow-ips "*"
