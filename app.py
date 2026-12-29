"""
songserver3 — Search G song-fetch service (replaces songserver2).

Contract (unchanged from songserver2 so the n8n "Song Prepare" node works as-is):

    GET /prepare?q=<youtube search query>
      -> 200 {"data": {"url": "https://<host>/files/<key>.mp3", ...meta}}   on success
      -> 200 {"data": {"url": ""}, "error": "<stage>: <detail>"}           on any failure
         (empty url makes the n8n Reply: Song node fall back to the free
          YouTube-link reply instead of charging for a broken MMS)

    GET /files/<key>.mp3   — the audio Twilio fetches (audio/mpeg, <= MAX_MEDIA_BYTES)
    GET /healthz           — health/keep-warm endpoint

Audio sizing:
    Twilio caps non-image MMS media at 500 KB (API) and US toll-free carriers
    cap it at 0.6 MB (AT&T/T-Mobile/Verizon; error 11751 beyond that).
    AUDIO_MODE=full (default): the WHOLE song, bitrate computed to fit the cap
    (a 4-minute song lands ~16 kbps mono — muffled but complete; short songs
    get up to AUDIO_KBPS). Songs longer than ~7 min still get truncated — even
    8 kbps can't fit more under the cap.
    AUDIO_MODE=clip: first CLIP_SECONDS at AUDIO_KBPS instead (better sound,
    partial song).

Env knobs (all optional):
    MAX_MEDIA_BYTES=470000   hard output cap (Twilio accepted-media limit is 500 KB)
    AUDIO_MODE=full          'full' = whole song at fitting bitrate; 'clip' = excerpt
    CLIP_SECONDS=80          clip length in clip mode
    AUDIO_KBPS=48            mp3 CBR bitrate ceiling (mono)
    SAMPLE_RATE=             output sample rate ('' = auto per bitrate)
    MAX_DURATION_S=1200      skip absurd results (10-hour loops etc.)
    FETCH_TIMEOUT_S=85       total budget per /prepare (Render/Cloudflare kills ~100s)
    FILE_TTL_S=21600         delete served files after 6h
    MAX_CONCURRENT=1         yt-dlp+ffmpeg jobs in parallel
    MUSIC_SERVER_URL=        https address of the phone line's song server. Set: a song is
                             asked for there first, and this server's own yt-dlp is only
                             the second try. Empty (default): own yt-dlp only.
                             Its files are made for phone calls (8 kHz), so they sound duller
    MUSIC_TIMEOUT_S=50       how long to wait for its answer. It usually takes 10-25s, but
                             may search and then download for up to 37.5s each. The rest of
                             FETCH_TIMEOUT_S is what this server's own try has left
    MUSIC_MAX_PER_HOUR=20    asks at most this often, to leave phone callers the
                             YouTube access and download places they share with it
    PUBLIC_BASE_URL=         override link host (default: derived from request)
    COOKIES_FILE=            netscape cookies.txt (entrypoint sets it from YTDLP_COOKIES_B64)
    YTDLP_EXTRACTOR_ARGS=    e.g. "youtube:player_client=android_vr,tv" (debug override)
    SONGSERVER_MOCK=         "1" = synthesize a test tone instead of hitting YouTube
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path

import yt_dlp
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

log = logging.getLogger("songserver3")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

# ---------------------------------------------------------------- config
def _int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default

FILES_DIR = Path(os.environ.get("FILES_DIR", "/tmp/songs"))
MAX_MEDIA_BYTES = _int("MAX_MEDIA_BYTES", 470_000)
AUDIO_MODE = os.environ.get("AUDIO_MODE", "full").strip().lower()
CLIP_SECONDS = _int("CLIP_SECONDS", 80)
AUDIO_KBPS = _int("AUDIO_KBPS", 48)
SAMPLE_RATE = os.environ.get("SAMPLE_RATE", "")
MAX_DURATION_S = _int("MAX_DURATION_S", 1200)
FETCH_TIMEOUT_S = _int("FETCH_TIMEOUT_S", 85)
FILE_TTL_S = _int("FILE_TTL_S", 6 * 3600)
MAX_CONCURRENT = _int("MAX_CONCURRENT", 1)
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
MUSIC_SERVER_URL = os.environ.get("MUSIC_SERVER_URL", "").strip().lower().rstrip("/").removesuffix(":443")
if MUSIC_SERVER_URL and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?", MUSIC_SERVER_URL):
    log.error("MUSIC_SERVER_URL ignored (must be https://host)")
    MUSIC_SERVER_URL = ""
MUSIC_TIMEOUT_S = _int("MUSIC_TIMEOUT_S", 50)
MUSIC_MAX_PER_HOUR = _int("MUSIC_MAX_PER_HOUR", 20)
MUSIC_REST_S = 120  # leave it alone this long after it was down, slow, busy or blocked
MAX_SOURCE_BYTES = 60_000_000
COOKIES_FILE = os.environ.get("COOKIES_FILE", "")
EXTRACTOR_ARGS_RAW = os.environ.get("YTDLP_EXTRACTOR_ARGS", "")
MOCK = os.environ.get("SONGSERVER_MOCK", "") == "1"

FILES_DIR.mkdir(parents=True, exist_ok=True)

# Cookies: prefer an explicit COOKIES_FILE; otherwise decode YTDLP_COOKIES_B64
# here in Python (more tolerant of whitespace/newlines than the shell entrypoint,
# and self-heals if the env var was pasted with wrapping). Diagnostics captured
# for /healthz — never the cookie values, only lengths and outcomes.
_COOKIE_DIAG = {"present": False, "len": 0, "written_bytes": 0,
                "source": None, "error": None}
if not COOKIES_FILE:
    # YTDLP_COOKIES_B64 may hold EITHER base64 OR the raw Netscape cookies.txt
    # (users paste whichever). Try both; pick whichever yields a real cookie jar
    # (tab-delimited rows mentioning youtube). Robust to paste wrapping/format.
    _val = os.environ.get("YTDLP_COOKIES_B64", "")
    _COOKIE_DIAG["present"] = bool(_val)
    _COOKIE_DIAG["len"] = len(_val)
    if _val:
        _cands = [("raw", _val.encode("utf-8", "replace"))]
        try:
            import base64 as _b64mod
            _clean = "".join(_val.split())  # drop whitespace/newlines
            _cands.append(("base64", _b64mod.b64decode(_clean + "=" * (-len(_clean) % 4))))
        except Exception as _e:  # noqa: BLE001
            _COOKIE_DIAG["error"] = f"b64_decode: {type(_e).__name__}"
        _chosen = None
        for _name, _data in _cands:
            if _data and b"\t" in _data and b"youtube" in _data.lower():
                _chosen = (_name, _data)
                break
        if _chosen:
            Path("/tmp/cookies.txt").write_bytes(_chosen[1])
            COOKIES_FILE = "/tmp/cookies.txt"
            _COOKIE_DIAG.update(written_bytes=len(_chosen[1]), source=_chosen[0], error=None)
        else:
            _COOKIE_DIAG["error"] = ("no youtube cookie jar found; if you pasted raw "
                                     "cookies the tabs may have been lost — paste the "
                                     "base64 file contents instead")
elif Path(COOKIES_FILE).exists():
    _COOKIE_DIAG["source"] = "cookies_file_env"

app = FastAPI(title="songserver3")
_sem = asyncio.Semaphore(MAX_CONCURRENT)
_inflight: dict[str, asyncio.Future] = {}

BOT_CHECK_MARKERS = (
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "sign in to confirm",
    "login_required",
)
RETRY_CLIENT_CHAIN = "android_vr,tv,web_embedded"  # PO-token-free per yt-dlp wiki


# ---------------------------------------------------------------- helpers
def _parse_extractor_args(raw: str) -> dict:
    """'youtube:player_client=a,b;other=x' -> {'youtube': {'player_client': ['a','b'], ...}}"""
    out: dict = {}
    if not raw:
        return out
    for chunk in raw.split(" "):
        if ":" not in chunk:
            continue
        ie, args = chunk.split(":", 1)
        d = out.setdefault(ie, {})
        for pair in args.split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                d[k.strip()] = [s.strip() for s in v.split(",") if s.strip()]
    return out


def _ydl_opts(tmpdir: str, player_client: str | None = None) -> dict:
    ea = _parse_extractor_args(EXTRACTOR_ARGS_RAW)
    if player_client and "youtube" not in ea:
        ea["youtube"] = {"player_client": player_client.split(",")}
    opts = {
        "noplaylist": True,
        "format": "ba[filesize<30M]/ba[filesize_approx<30M]/ba/b",
        "match_filter": yt_dlp.utils.match_filter_func(
            f"duration<{MAX_DURATION_S} & !is_live"
        ),
        "max_filesize": MAX_SOURCE_BYTES,
        "paths": {"home": tmpdir},
        "outtmpl": {"default": "%(id)s.%(ext)s"},
        "retries": 4,
        "extractor_retries": 2,
        "fragment_retries": 4,
        "socket_timeout": 15,
        "sleep_interval_requests": 0.75,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
    }
    if ea:
        opts["extractor_args"] = ea
    if COOKIES_FILE and Path(COOKIES_FILE).exists():
        opts["cookiefile"] = COOKIES_FILE
    return opts


def _classify_error(msg: str) -> str:
    m = msg.lower()
    if any(s in m for s in BOT_CHECK_MARKERS):
        return "bot_check"
    if "403" in m:
        return "forbidden_403"
    if "requested format is not available" in m:
        return "no_format"
    if "try again later" in m:
        return "rate_limited"
    if "unavailable" in m:
        return "unavailable"
    if "timed out" in m or "timeout" in m:
        return "timeout"
    return "download_error"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


class _NoSongThere(Exception):
    """The music server works but has no song for this request."""


_http = urllib.request.build_opener(_NoRedirect)
_http.addheaders = [("User-Agent", "songserver3")]
_music_asks: deque[float] = deque()  # when the music server was asked, last hour
_music_lock = threading.Lock()
_music_rest = [0.0]  # don't ask before this moment (time.monotonic)


def _music_allowed() -> bool:
    now = time.monotonic()
    with _music_lock:
        if now < _music_rest[0]:
            return False
        while _music_asks and now - _music_asks[0] >= 3600:
            _music_asks.popleft()
        if len(_music_asks) >= MUSIC_MAX_PER_HOUR:
            return False
        _music_asks.append(now)
        return True


def _from_music_server(query: str, tmpdir: str) -> dict:
    """The song from the phone line's song server.

    Raises _NoSongThere when it has none; anything else raised means trouble there.
    """
    if not _music_allowed():
        raise _NoSongThere("not asked: hourly limit, or it had trouble just now")
    deadline = time.monotonic() + MUSIC_TIMEOUT_S + 10
    # stream=1 as the phone line asks: for a recording over 15 minutes it then names a
    # stream and warms it up for at most 45 s (never on its last free place), instead of
    # downloading the first half hour for nobody.
    ask = f"{MUSIC_SERVER_URL}/prepare?{urllib.parse.urlencode({'q': query, 'stream': '1'})}"
    with _http.open(ask, timeout=MUSIC_TIMEOUT_S) as resp:
        body = json.loads(resp.read(65536))
    if isinstance(body, dict) and body.get("error") == "no_results":
        raise _NoSongThere("answered no_results")
    if not isinstance(body, dict) or body.get("ok") is not True:  # busy, too slow, or YouTube refuses it
        raise RuntimeError(f"answered {str(body.get('error') if isinstance(body, dict) else 'nonsense')[:40]}")
    if body.get("stream") or body.get("parts"):
        raise _NoSongThere("a long recording, not one whole song")
    url = str(body.get("url") or "")
    if not url.startswith(f"{MUSIC_SERVER_URL}/files/"):
        raise RuntimeError("link to another place")
    dst, size = Path(tmpdir) / "music-server-audio", 0
    with _http.open(url, timeout=10) as resp, dst.open("wb") as out:
        while chunk := resp.read1(65536):  # read1: returns what has come, so the deadline holds
            size += len(chunk)
            if size > MAX_SOURCE_BYTES or time.monotonic() > deadline:
                raise RuntimeError("file too large or too slow")
            out.write(chunk)
        if resp.length:  # http.client ends a cut connection without an error
            raise RuntimeError("file cut short")
    if _probe_duration(str(dst)) <= 0:
        raise RuntimeError("file is not audio")
    log.info("got the song from the music server (%s bytes)", size)
    return {"id": "", "title": query, "duration": None, "filepath": str(dst)}


def _search_and_download(query: str, tmpdir: str) -> dict:
    """Blocking: search YouTube, download best audio. Returns info of the entry."""
    if MOCK:  # sandbox/local testing without YouTube access
        src = Path(tmpdir) / "mock0000000.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
             "sine=frequency=440:duration=200", str(src)],
            check=True, timeout=60,
        )
        return {"id": "mock0000000", "title": f"MOCK {query}", "duration": 200,
                "filepath": str(src)}

    if MUSIC_SERVER_URL:
        try:
            return _from_music_server(query, tmpdir)
        except Exception as exc:  # noqa: BLE001
            if not isinstance(exc, _NoSongThere):
                _music_rest[0] = time.monotonic() + MUSIC_REST_S  # the next customers skip it
            log.warning("no song from the music server, trying YouTube here: %s", str(exc)[:180])
            (Path(tmpdir) / "music-server-audio").unlink(missing_ok=True)

    last_err = None
    for attempt, client in enumerate((None, RETRY_CLIENT_CHAIN)):
        try:
            with yt_dlp.YoutubeDL(_ydl_opts(tmpdir, client)) as ydl:
                info = ydl.extract_info(f"ytsearch1:{query}", download=True)
            entries = info.get("entries") or []
            if not entries or entries[0] is None:
                raise RuntimeError("no search results")
            e = entries[0]
            fp = None
            rd = e.get("requested_downloads") or []
            if rd:
                fp = rd[0].get("filepath")
            if not fp:  # fall back to newest file in tmpdir
                cand = sorted(Path(tmpdir).glob("*"), key=lambda p: p.stat().st_mtime)
                fp = str(cand[-1]) if cand else None
            if not fp or not Path(fp).exists():
                raise RuntimeError("download produced no file")
            return {"id": e.get("id", ""), "title": e.get("title", ""),
                    "duration": e.get("duration"), "filepath": fp}
        except Exception as exc:  # noqa: BLE001
            kind = _classify_error(str(exc))
            last_err = f"{kind}: {str(exc)[:180]}"
            log.warning("attempt %s (client=%s) failed: %s", attempt + 1, client or "default", last_err)
            if kind not in ("bot_check", "forbidden_403", "no_format"):
                break  # retrying other clients won't help
    raise RuntimeError(last_err or "unknown download error")


def _probe_duration(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", path],
        capture_output=True, text=True, timeout=30,
    )
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:  # noqa: BLE001
        return 0.0


def _encode_mp3(src: str, dst: Path, duration: float) -> dict:
    """Transcode to mono MP3 that fits MAX_MEDIA_BYTES.

    full mode: whole song, bitrate = what the cap allows (floor 8 kbps, ceiling
    AUDIO_KBPS). Only songs too long for even 8 kbps get truncated.
    clip mode: first CLIP_SECONDS at AUDIO_KBPS.
    """
    budget_bits = MAX_MEDIA_BYTES * 0.94 * 8
    VALID = [64, 56, 48, 40, 32, 24, 16, 8]  # LAME rounds to this ladder; snap DOWN

    def snap(k: int) -> int:
        return next((v for v in VALID if k >= v), 8)

    if AUDIO_MODE == "clip":
        k0 = snap(AUDIO_KBPS)
    else:  # full (default): bitrate that fits the whole song, capped at AUDIO_KBPS
        raw = int(budget_bits / (max(duration, 1.0) * 1000)) if duration else AUDIO_KBPS
        k0 = snap(min(AUDIO_KBPS, raw))
    ladder = [k0]
    if k0 in VALID and VALID.index(k0) + 1 < len(VALID):
        ladder.append(VALID[VALID.index(k0) + 1])
    if ladder[-1] != 8:
        ladder.append(8)

    for attempt_kbps in ladder:
        # ALWAYS bound the encode length so a wrong probed duration can't
        # produce an oversized file. secs == fit-limit at this bitrate.
        secs = int(budget_bits / (attempt_kbps * 1000))
        if AUDIO_MODE == "clip":
            secs = min(secs, CLIP_SECONDS)
        ar = SAMPLE_RATE or ("44100" if attempt_kbps >= 32 else
                             "22050" if attempt_kbps >= 16 else "16000")
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", src, "-t", str(secs),
               "-vn", "-ac", "1", "-codec:a", "libmp3lame",
               "-b:a", f"{attempt_kbps}k", "-ar", ar,
               "-id3v2_version", "3", str(dst)]
        subprocess.run(cmd, check=True, timeout=120)
        size = dst.stat().st_size
        if size <= MAX_MEDIA_BYTES:
            truncated = bool(duration and duration > secs + 0.5)
            return {"bytes": size, "clipped": truncated,
                    "clip_seconds": secs if truncated else None,
                    "kbps": attempt_kbps, "mode": AUDIO_MODE}
        log.warning("encode too big (%s bytes) at %sk, retrying lower", size, attempt_kbps)
    raise RuntimeError(f"encoded file still over {MAX_MEDIA_BYTES} bytes")


def _prepare_blocking(query: str, key: str) -> dict:
    t0 = time.time()
    final = FILES_DIR / f"{key}.mp3"
    meta_path = FILES_DIR / f"{key}.json"
    with tempfile.TemporaryDirectory(prefix="dl-") as tmpdir:
        info = _search_and_download(query, tmpdir)
        duration = info.get("duration") or _probe_duration(info["filepath"])
        if duration and duration > MAX_DURATION_S:
            raise RuntimeError(f"result too long ({int(duration)}s)")
        enc = _encode_mp3(info["filepath"], final, float(duration or 0))
    meta = {
        "title": info.get("title", ""), "video_id": info.get("id", ""),
        "duration": duration, **enc, "query": query,
        "created": int(time.time()), "took_s": round(time.time() - t0, 1),
    }
    meta_path.write_text(json.dumps(meta))
    log.info("prepared %s -> %s (%s bytes, clipped=%s, %.1fs)",
             query[:60], final.name, enc["bytes"], enc["clipped"], time.time() - t0)
    return meta


# ---------------------------------------------------------------- routes
def _base_url(request: Request) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    proto = request.headers.get("x-forwarded-proto", "https")
    return f"{proto}://{host}"


def _ok(request: Request, key: str, meta: dict) -> JSONResponse:
    return JSONResponse({"data": {
        "url": f"{_base_url(request)}/files/{key}.mp3",
        "title": meta.get("title", ""), "video_id": meta.get("video_id", ""),
        "duration": meta.get("duration"), "clipped": meta.get("clipped"),
        "clip_seconds": meta.get("clip_seconds"), "bytes": meta.get("bytes"),
        "cached": meta.get("cached", False),
    }})


def _fail(stage: str, detail: str) -> JSONResponse:
    log.error("prepare failed at %s: %s", stage, detail)
    return JSONResponse({"data": {"url": ""}, "error": f"{stage}: {detail[:300]}"})


@app.get("/prepare")
async def prepare(request: Request, q: str = ""):
    query = re.sub(r"\s+", " ", (q or "")).strip()
    if not query:
        return _fail("input", "missing q parameter")
    if len(query) > 200:
        query = query[:200]
    key = hashlib.sha1(query.lower().encode()).hexdigest()[:16]

    final = FILES_DIR / f"{key}.mp3"
    meta_path = FILES_DIR / f"{key}.json"
    if final.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text())
            meta["cached"] = True
            final.touch()  # keep hot files alive past TTL
            return _ok(request, key, meta)
        except Exception:  # noqa: BLE001
            pass

    if key in _inflight:  # same song requested twice concurrently
        try:
            meta = await asyncio.wait_for(asyncio.shield(_inflight[key]), FETCH_TIMEOUT_S)
            return _ok(request, key, meta)
        except Exception as exc:  # noqa: BLE001
            return _fail("inflight", str(exc))

    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _inflight[key] = fut
    try:
        async with _sem:
            meta = await asyncio.wait_for(
                asyncio.to_thread(_prepare_blocking, query, key), FETCH_TIMEOUT_S
            )
        fut.set_result(meta)
        return _ok(request, key, meta)
    except asyncio.TimeoutError:
        fut.set_exception(RuntimeError("timeout"))
        return _fail("timeout", f"exceeded {FETCH_TIMEOUT_S}s budget")
    except Exception as exc:  # noqa: BLE001
        fut.set_exception(exc)
        return _fail("prepare", str(exc))
    finally:
        _inflight.pop(key, None)


@app.get("/files/{name}")
async def files(name: str):
    if not re.fullmatch(r"[0-9a-f]{16}\.mp3", name):
        return JSONResponse({"error": "not found"}, status_code=404)
    path = FILES_DIR / name
    if not path.exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path, media_type="audio/mpeg", filename=name,
                        content_disposition_type="inline")


@app.get("/healthz")
async def healthz():
    return {"ok": True, "yt_dlp": yt_dlp.version.__version__,
            "ffmpeg": shutil.which("ffmpeg") is not None,
            "deno": shutil.which("deno") is not None,
            "cookies": bool(COOKIES_FILE and Path(COOKIES_FILE).exists()),
            "cookie_diag": _COOKIE_DIAG,
            "audio_mode": AUDIO_MODE, "music_server": bool(MUSIC_SERVER_URL),
            "files": len(list(FILES_DIR.glob("*.mp3"))), "mock": MOCK}


@app.get("/")
async def root():
    return {"service": "songserver3", "usage": "/prepare?q=<song search query>"}


# ---------------------------------------------------------------- cleanup
async def _cleanup_loop():
    while True:
        try:
            cutoff = time.time() - FILE_TTL_S
            for p in FILES_DIR.glob("*"):
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("cleanup: %s", exc)
        await asyncio.sleep(1800)


@app.on_event("startup")
async def _startup():
    asyncio.get_running_loop().create_task(_cleanup_loop())
    log.info("songserver3 up. files=%s max=%sB mode=%s clip=%ss kbps<=%s mock=%s",
             FILES_DIR, MAX_MEDIA_BYTES, AUDIO_MODE, CLIP_SECONDS, AUDIO_KBPS, MOCK)
