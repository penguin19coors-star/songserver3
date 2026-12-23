# Project map: song files for text messages (`songserver3`)

Checked December 23, 2026. If something here no longer matches the code, say so and don't rely on it.

**Goes live by itself: no.** Before this becomes yes, the owner must see that this project has tests that run on GitHub, Render waits for them before deploying, and an agent has been seen reading this service's Render logs to do the watch below. Changing this line or the limits at the bottom needs its own pull request that changes nothing else, and the owner's yes to exactly that.

## What it is

A customer asks for a song by text. This service takes the search words, finds the song on YouTube, makes a small MP3 that fits in a picture-and-sound text message, and hands back a link to it. All the live code is one file, `app.py`. Every commit on main goes live on Render by itself, with nothing checked first.

| Part | Files | Tests | Who else uses it |
| --- | --- | --- | --- |
| Find, download and shrink the song (`GET /prepare`) | `app.py` | **None** | Another service of ours calls it. YouTube, through the `yt-dlp` package |
| Serve the MP3 (`GET /files/<name>.mp3`) | `app.py` | **None** | Twilio fetches the file to deliver the text |
| Health answer (`GET /healthz`) | `app.py` | **None** | Render |
| Start-up: upgrade `yt-dlp`, read the optional YouTube cookies, start the server | `entrypoint.sh`, `app.py` (top) | **None** | Render |
| Build and settings | `Dockerfile`, `requirements.txt`, `render.yaml` | **None** | Render |

Three things to know before any change:

- A failed song still answers HTTP 200, with an empty `url` and an `error` text. The caller depends on that shape. Counting 5xx answers will not show failed songs.
- Prepared songs are kept in `/tmp/songs` inside the running service. Every deploy or restart deletes them all. `render.yaml` sets up no disk.
- `entrypoint.sh` upgrades `yt-dlp` to the newest version on every start, and `requirements.txt` pins no versions. So a restart can change behaviour with no change to the code, and an undo does not bring back an older `yt-dlp`.

## Tests

There are none: no test files and no GitHub workflows. Nothing runs before a commit goes live. The only trial is by hand, from `README.md`: `pip install -r requirements.txt`, then `SONGSERVER_MOCK=1 uvicorn app:app --port 8000` and `curl 'http://localhost:8000/prepare?q=test+song'`. It needs `ffmpeg` and makes a test tone instead of using YouTube. Not checked: we did not run it, because it needs packages installed.

## Going live

A merge or push to main starts a Render Docker build and deploy at once (Auto-Deploy on every commit, branch `main`, 1 instance). Nothing else in this repository goes live any other way.

- **Merges that change no live code** (documents, these rules) can still restart the service. Put `[skip render]` in the pull request title and the merge message of those, never on a change to live code, and never on an undo. Afterwards check that Render lists no new deploy.
- **Quiet moment:** a deploy cuts any song being prepared (up to 85 seconds each, one at a time) and deletes every prepared file, so a link already handed out but not yet fetched stops working. No endpoint shows work in progress. The only sign is the Render log: wait until there has been no `prepared ...`, `attempt ... failed` or `prepare failed at ...` line for 5 minutes. Not checked: how long after `prepared` the file is fetched, and whether Render keeps the old version answering while the new one starts.
- **Is it live:** Render shows the newest deploy as `live` with your commit. The log shows `[entrypoint] yt-dlp <version>` and then `songserver3 up.` `GET /healthz` answers `"ok": true` with `"ffmpeg": true` and `"deno": true`. `/healthz` does not show the commit, and it says ok even when YouTube downloads are failing.
- **Normal level:** for the hour before, from the Render log: count `prepared ...` lines (songs that worked, with seconds taken) against `prepare failed at ...` lines, by the word after "at" and the kind (`bot_check`, `forbidden_403`, `timeout` and so on). Note the `yt-dlp` version from `/healthz`, and whether `"cookies"` is true. No way to measure yet without reading Render logs.
- **Watch:** 30 minutes after `songserver3 up.` At least 3 new songs must show a `prepared ...` line (a repeat of a recent song is answered from the kept file and writes no line), and one must have used the changed part. Check that `/healthz` shows the same `"cookies"` value as before. If fewer than 3 songs came within 2 hours, write `Watch: finished, not proven` and tell the owner.
- **Undo if:** the deploy fails or `/healthz` isn't ok, any 5xx appears, a new kind of `prepare failed at` line appears, or failures or the seconds a song takes are more than double the hour before.
- **How to undo:** revert the commit on main. Render builds and deploys it by itself. Not checked: how long the build takes. If customers are being hurt, ask the owner at once to press Rollback in Render on the previous deploy. A Rollback turns automatic deploys off: once the revert is on main, ask the owner to turn Auto-Deploy back on, and check that the revert is live. If failures began with a new `yt-dlp` version and not with your change, an undo will not help. Tell the owner.

## Limits for the fast path

`check.py` reads this block. Only the exact files in `fast_files` can take the fast path. The list is empty because no file here has a test, and `app.py` is the core of every request. Every change gets the review and the owner's yes.

```json
{
  "max_lines": 50,
  "max_files": 2,
  "tests": [],
  "fast_files": {}
}
```
