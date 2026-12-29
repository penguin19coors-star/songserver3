# songserver3

Replacement for the dead `songserver2-production.up.railway.app`. Runs on Render.
Given a YouTube search query, it finds the song, downloads the audio with yt-dlp,
and serves an MP3 sized to fit a Twilio toll-free MMS. The n8n **Song Prepare**
node calls it and drops the returned URL straight into Twilio's `MediaUrl`.

## Contract (same as songserver2)

```
GET /prepare?q=Ring%20of%20Fire%20Johnny%20Cash%20official%20audio
-> {"data": {"url": "https://<host>/files/ab12cd34ef56ab78.mp3",
             "title": "...", "duration": 172.4, "clipped": true,
             "clip_seconds": 115, "bytes": 462000, "cached": false}}
failure -> {"data": {"url": ""}, "error": "bot_check: ..."}   (still HTTP 200)
```

An empty `url` makes the patched n8n `Reply: Song` node send the free
YouTube-link fallback instead of charging — the service failing is never
customer-silent.

## Audio sizing

Twilio caps non-image MMS media at **500 KB** (API level) and US toll-free
carriers cap it at **0.6 MB** (AT&T / T-Mobile / Verizon — error 11751 beyond).
Default `AUDIO_MODE=full` sends the **whole song** at the bitrate that fits:
a 4-min song lands at 8 kbps mono (muffled but complete), a 3-min at 16 kbps,
short songs get up to 48 kbps; only songs longer than ~7 min are truncated
(even 8 kbps can't fit more under the cap). Prefer a shorter, better-sounding
excerpt? Set `AUDIO_MODE=clip` (first `CLIP_SECONDS` at `AUDIO_KBPS`).

## Deploy on Render

1. Push this folder to a Git repo (public repo needs no account linking on Render).
2. Render dashboard -> **New + -> Web Service** -> *Public Git Repository* ->
   paste the repo URL. Render auto-detects the Dockerfile.
3. Name `songserver3`, region **Ohio**, instance **Starter** (always-on; Free
   sleeps after 15 min idle and cold-starts ~1 min, which can push the first
   song past the proxy timeout).
4. Health check path: `/healthz`. Create the service.
5. When live, test:
   `https://<service>.onrender.com/prepare?q=Ring+of+Fire+Johnny+Cash+official+audio`
6. Point the n8n `Song Prepare` node URL at
   `https://<service>.onrender.com/prepare?q={{ ... }}` (query part unchanged).

## If YouTube bot-checks the Render IP ("Sign in to confirm you're not a bot")

Render egress IPs are shared datacenter IPs; YouTube may challenge them.
The service already retries with the PO-token-free client chain
(`android_vr,tv,web_embedded`). If errors persist:

1. Make a **throwaway** Google account (never your real one — ban risk).
2. In a private/incognito window: log in, open `youtube.com/robots.txt`,
   export cookies with a "cookies.txt" extension, close the window.
3. `base64 -w0 cookies.txt` and paste the result into the Render env var
   `YTDLP_COOKIES_B64`, then redeploy. Rotate when it stops working.
4. Still blocked? Set `YTDLP_EXTRACTOR_ARGS` to try specific clients, or route
   through a residential proxy (last resort).

`YTDLP_UPDATE_ON_START=1` (default) refreshes yt-dlp on every boot — YouTube
breaks stale versions fast, so redeploy/restart is also the first fix to try.
Set `YTDLP_PRE=--pre` to ride the nightly channel if stable lags a breakage.

## Songs from the phone line's server

Set `MUSIC_SERVER_URL` (https address, no path) to ask the phone line's song
server first, so its YouTube cookies are the only ones to look after. If it has
no song, this server tries YouTube itself as before.

- Its files are filtered for phone calls (8 kHz), so songs sound duller.
- It shares its YouTube access and download places with phone callers, so it is
  asked at most `MUSIC_MAX_PER_HOUR` times an hour, for one song at a time. When
  it is down, busy, slow or blocked, it is left alone for 2 minutes.
- Recordings over 15 minutes are not taken from it. Asking for one still makes
  it warm up a stream for up to 45 seconds.
- Songs fetched for texts stay in its library, also after an undo here.
- **Undo:** remove the variable and redeploy. No code change is needed.

## Env knobs

| var | default | meaning |
|---|---|---|
| `MAX_MEDIA_BYTES` | 470000 | hard cap on served MP3 (Twilio accepted-media = 500 KB) |
| `AUDIO_MODE` | full | `full` = whole song at fitting bitrate; `clip` = excerpt |
| `CLIP_SECONDS` | 80 | clip length in clip mode |
| `AUDIO_KBPS` | 48 | MP3 CBR bitrate ceiling, mono |
| `MAX_DURATION_S` | 1200 | reject search results longer than this |
| `FETCH_TIMEOUT_S` | 85 | per-request budget (proxy kills ~100 s) |
| `FILE_TTL_S` | 21600 | served files deleted after 6 h (re-request re-creates) |
| `MUSIC_SERVER_URL` | — | song server asked first, see above; empty = own yt-dlp only |
| `MUSIC_TIMEOUT_S` | 50 | how long to wait for its answer |
| `MUSIC_MAX_PER_HOUR` | 20 | most asks to it in any hour |
| `YTDLP_COOKIES_B64` | — | base64 cookies.txt (throwaway account) |
| `YTDLP_EXTRACTOR_ARGS` | — | e.g. `youtube:player_client=android_vr,tv` |
| `SONGSERVER_MOCK` | — | `1` = synthesize a tone (testing without YouTube) |

## Local test

```
pip install -r requirements.txt
SONGSERVER_MOCK=1 uvicorn app:app --port 8000
curl 'http://localhost:8000/prepare?q=test+song'
pip install pytest httpx && python -m pytest test_app.py   # needs ffmpeg
```
