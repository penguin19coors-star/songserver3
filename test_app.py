"""Offline tests: no YouTube, no real music server, no Twilio."""
import http.server
import json
import os
import subprocess
import tempfile
import threading
import time

import pytest

os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ.pop("MUSIC_SERVER_URL", None)

import app as server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

DEFAULT_URL = server.MUSIC_SERVER_URL
client = TestClient(server.app, base_url="https://songs.test")
BOT = "ERROR: [youtube] abc: Sign in to confirm you\u2019re not a bot."


def wav(seconds):
    return subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                           "-ac", "1", "-ar", "8000", "-f", "wav", "-"], check=True, capture_output=True).stdout


SONG = wav(200)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    server._music_asks.clear()
    server._music_rest[0] = 0.0
    monkeypatch.setattr(server, "MOCK", False)
    for p in server.FILES_DIR.glob("*"):
        p.unlink()
    tries = []

    class Blocked:
        def __init__(self, opts):
            tries.append(opts)
            raise RuntimeError(BOT)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Blocked)
    return tries


@pytest.fixture
def music(monkeypatch):
    state = {"asked": [], "file": SONG, "status": 200, "answer": None}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["asked"].append(self.path)
            if self.path.startswith("/files/"):
                body, code = state["file"], state.get("file_status", 200)
                if state.get("drip"):  # never stops for long, never gets done
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    try:
                        for n in range(100):
                            self.wfile.write(body[n * 100:n * 100 + 100])
                            time.sleep(0.1)
                    except OSError:
                        pass
                    return
                if state.get("cut"):  # announces everything, sends a tenth, hangs up
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body[:len(body) // 10])
                    return
            elif state.get("hang"):
                state["hang"].wait(20)
                return
            elif state["status"] in (301, 302):
                self.send_response(state["status"])
                self.send_header("Location", base + "/files/x.wav")
                self.end_headers()
                return
            else:
                answer = state["answer"]
                body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                code = state["status"]
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{httpd.server_port}"
    state["base"] = base
    state["answer"] = {"ok": True, "url": base + "/files/x.wav", "size_kb": 1}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(server, "MUSIC_SERVER_URL", base)
    yield state
    httpd.shutdown()


def prepare(q="Amazing Grace & more"):
    return client.get("/prepare", params={"q": q})


@pytest.mark.parametrize("mode", ["clip", "full"])
def test_song_from_the_music_server_is_a_sendable_mp3(music, clean, monkeypatch, mode, tmp_path):
    monkeypatch.setattr(server, "AUDIO_MODE", mode)
    monkeypatch.setattr(server, "CLIP_SECONDS", 90)
    data = prepare().json()["data"]
    assert data["url"].startswith("https://songs.test/files/") and data["url"].endswith(".mp3")
    assert music["asked"][0] == "/prepare?q=Amazing+Grace+%26+more&stream=1" and clean == []
    r = client.get(data["url"])
    assert r.headers["content-type"] == "audio/mpeg" and 0 < len(r.content) <= server.MAX_MEDIA_BYTES
    out = tmp_path / "a.mp3"
    out.write_bytes(r.content)
    want = 73 if mode == "clip" else 200  # 73 s is all that fits the size limit at 48 kbps
    assert abs(server._probe_duration(str(out)) - want) < 1


def test_a_repeat_is_not_asked_for_again(music):
    assert client.get("/healthz").json()["music_server"] is True
    prepare(), prepare()
    assert len([p for p in music["asked"] if p.startswith("/prepare")]) == 1


TROUBLE = {
    "refused": {"answer": {"ok": False, "error": "no_results"}},
    "long recording in parts": {"parts": 4},
    "long recording as a stream": {"answer": {"ok": True, "stream": "https://x.test/listen?v=a", "duration": 3000}},
    "file cut short": {"cut": True},
    "link to another host": {"answer": {"ok": True, "url": "https://elsewhere.test/files/x.wav"}},
    "link that only looks right": {"look": True},
    "not json": {"answer": b"<html>"},
    "json list": {"answer": b"[]"},
    "server error": {"status": 502},
    "redirect": {"status": 302},
    "empty file": {"file": b""},
    "not audio": {"file": b"<html>oops</html>" * 100},
}


@pytest.mark.parametrize("name", TROUBLE)
def test_trouble_falls_back_to_youtube_and_the_old_failure_answer(music, clean, name):
    t = dict(TROUBLE[name])
    if t.pop("look", None):
        t["answer"] = {"ok": True, "url": music["base"] + ".elsewhere.test/files/x.wav"}
    if "parts" in t:
        t["answer"] = dict(music["answer"], part=1, parts=t.pop("parts"))
    music.update(t)
    r = prepare()
    # What the text workflow relies on: 200 and an empty url = apology, no charge.
    assert r.status_code == 200 and r.json()["data"] == {"url": ""} and "bot_check" in r.json()["error"]
    assert len(clean) == 2


@pytest.mark.parametrize("trouble,asks", [
    ({"answer": {"ok": False, "error": "prepare_busy"}}, 1), ({"answer": {"ok": False, "error": "rate_limited"}}, 1),
    ({"answer": {"ok": False, "error": "prepare_timeout"}}, 1), ({"answer": b"<html>"}, 1), ({"status": 503}, 1),
    ({"status": 429}, 1), ({"file_status": 503}, 1), ({"cut": True}, 1), ({"file": b""}, 1),
    ({"answer": {"ok": False, "error": "no_results"}}, 2),
    ({"answer": {"ok": True, "stream": "https://x.test/listen?v=a"}}, 2)])
def test_a_server_in_trouble_is_left_alone_but_a_missing_song_is_not_trouble(music, clean, trouble, asks):
    music.update(trouble)
    prepare("song 1"), prepare("song 2")
    assert len([p for p in music["asked"] if p.startswith("/prepare")]) == asks and len(clean) == 4


@pytest.mark.parametrize("path", ["/files/x.wav", "/other/x.wav"])
def test_only_the_music_servers_own_files_are_fetched(music, clean, path):
    fetched = []

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            fetched.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(SONG)))
            self.end_headers()
            self.wfile.write(SONG)

        def log_message(self, *a):
            pass
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:  # a good song, but on another server, or not under /files/
        base = f"http://127.0.0.1:{httpd.server_port}" if path.startswith("/files/") else music["base"]
        music["answer"] = {"ok": True, "url": base + path}
        assert prepare().json()["data"]["url"] == ""
    finally:
        httpd.shutdown()
    assert fetched == [] and len(music["asked"]) == 1


def test_a_redirect_is_never_followed(music, clean):
    music["status"] = 302
    assert prepare().json()["data"]["url"] == ""
    assert not [p for p in music["asked"] if p.startswith("/files")]


def test_a_file_that_drips_in_stops_at_the_deadline(music, clean, monkeypatch):
    monkeypatch.setattr(server, "MUSIC_TIMEOUT_S", -9)  # deadline: 1 s from now
    real = server._http.open
    monkeypatch.setattr(server._http, "open", lambda url, timeout: real(url, timeout=5))
    music["drip"] = True
    began = time.monotonic()
    assert prepare().json()["data"]["url"] == "" and time.monotonic() - began < 3


def test_a_half_fetched_file_is_gone_before_youtube_is_tried(music, monkeypatch):
    left = []

    class Look:
        def __init__(self, opts):
            left.extend(os.listdir(opts["paths"]["home"]))
            raise RuntimeError(BOT)
    monkeypatch.setattr(server.yt_dlp, "YoutubeDL", Look)
    music["cut"] = True
    assert prepare().json()["data"]["url"] == "" and left == []


def test_the_waits_fit_in_the_whole_budget():
    assert server.MUSIC_TIMEOUT_S + 10 + 20 <= server.FETCH_TIMEOUT_S


def test_too_big_a_file_is_dropped(music, clean, monkeypatch):
    monkeypatch.setattr(server, "MAX_SOURCE_BYTES", 100_000)
    assert prepare().json()["data"]["url"] == "" and len(clean) == 2


def test_server_that_is_down_falls_back(clean, monkeypatch):
    monkeypatch.setattr(server, "MUSIC_SERVER_URL", "http://127.0.0.1:9")
    assert prepare().json()["data"]["url"] == "" and len(clean) == 2


def test_server_that_hangs_costs_one_customer_the_wait(music, clean, monkeypatch):
    monkeypatch.setattr(server, "MUSIC_TIMEOUT_S", 1)
    music["hang"] = threading.Event()
    began = time.monotonic()
    try:
        assert prepare("song 1").json()["data"]["url"] == "" and time.monotonic() - began < 5
        assert prepare("song 2").json()["data"]["url"] == ""
        assert len(music["asked"]) == 1 and len(clean) == 4  # the second went straight to YouTube
    finally:
        music["hang"].set()
    music["hang"] = None
    server._music_rest[0] -= server.MUSIC_REST_S  # later it is asked again
    assert prepare("song 3").json()["data"]["url"]


def test_hourly_limit_protects_the_phone_line(music, clean, monkeypatch):
    monkeypatch.setattr(server, "MUSIC_MAX_PER_HOUR", 3)
    got = [bool(prepare(f"song {n}").json()["data"]["url"]) for n in range(5)]
    assert got == [True, True, True, False, False]
    assert len([p for p in music["asked"] if p.startswith("/prepare")]) == 3
    for n in range(3):  # an hour later there is room again
        server._music_asks[n] -= 3601
    assert prepare("song 9").json()["data"]["url"]


def test_nothing_changes_until_the_variable_is_set(clean, monkeypatch):
    assert DEFAULT_URL == "" and server.MUSIC_SERVER_URL == ""
    monkeypatch.setattr(server, "_from_music_server", lambda *a: pytest.fail("asked"))
    assert prepare().json()["data"]["url"] == "" and len(clean) == 2
    assert client.get("/healthz").json()["music_server"] is False


@pytest.mark.parametrize("value,kept", [("https://music.test/", "https://music.test"), ("http://music.test", ""),
                                        ("https://Music.Test:443", "https://music.test"),
                                        ("https://music.test/path", ""), ("https://a@b.test", ""), ("junk", "")])
def test_only_a_plain_https_address_is_used(value, kept):
    out = subprocess.run(["python", "-c", "import app; print('URL=' + app.MUSIC_SERVER_URL)"],
                         env={**os.environ, "MUSIC_SERVER_URL": value}, capture_output=True, text=True)
    assert f"URL={kept}\n" in out.stdout
