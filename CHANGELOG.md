# Changelog

What changed in each release and why. Highlights are written by hand; the
commit lists under them are generated with [git-cliff](https://git-cliff.org)
via `TAG=vX.Y.Z task changelog`. Sections up to v2.3.2 were backfilled from
the GitHub release notes and have no commit lists.

Versions follow [semver](https://semver.org). Commits follow
[Conventional Commits](https://www.conventionalcommits.org).

---

## v2.3.5 — 2026-12-16

Media that Telegram can't fetch by itself now still arrives, and a source that is down says so.

### Fixed
- **Photos, gifs and videos Telegram rejects by URL are uploaded instead**: Telegram sometimes can't fetch a link that works fine elsewhere (`webpage_curl_failed`), which ended in a raw error for photos and gifs and a bare link for videos. The bot now downloads the file and uploads it, and sends a direct link only if that fails too.
- **Instagram share links** (`instagram.com/share/…`) are resolved to the post they point to first, since the API fails on most of them.
- **"Unavailable right now, try again later"** is now the answer for timeouts, connection errors and server errors from any source, instead of "No media found".

### Bug Fixes

- [b0eb490](https://github.com/Toshik1978/social-media-downloader/commit/b0eb490f9d1956ac566c2bf6a65f9baaf155b5ad) fix: upload media Telegram can't fetch and report unavailable sources

---

## v2.3.4 — 2026-12-09

A brief network drop no longer fails a download, and the logs no longer hold the bot token.

### Fixed
- **Sends that couldn't connect to Telegram are retried**: a request that fails to connect never reaches Telegram, so it is resent after 1 s, then 3 s, instead of answering with an error. Timeouts and other network errors still aren't retried, since Telegram may already have the message.
- **The bot token is no longer logged**: httpx logged every Telegram request URL, token included, at INFO; its logger is now at WARNING. If you ran an earlier version, consider revoking the token in BotFather.

### Bug Fixes

- [77d79a4](https://github.com/Toshik1978/social-media-downloader/commit/77d79a4c82e9fa000f07d687fc8cd780cdddea76) fix(bot): resend Telegram requests that couldn't connect and stop logging the bot token

---

## v2.3.3 — 2026-12-07

YouTube links that YouTube's latest player changes had broken download again.

### Fixed
- **YouTube downloads now use yt-dlp instead of pytubefix**: YouTube's new players break pytubefix (even its latest release), and some videos only offered streams that need an anti-bot token, so they got "No media found". yt-dlp solves the player challenges with Node.js and gets plain downloads. Format choice is unchanged: the best H.264 video and original-language M4A audio that fit, joined or re-encoded with ffmpeg. YouTube Music tracks now take their title and artists from the track metadata.
- **Playlist and channel links** fail fast with "No media found" instead of fetching every video in them.

### Changed
- Node.js now comes from the `nodejs-wheel-binaries` package (musl wheels included, so the Alpine image needs no new system package). The YouTube 403 retry with another client is gone, since yt-dlp retries by itself.

### Maintenance
- The Docker image and the dev environment run Python 3.15 (`requires-python` stays at 3.14+).
- Tag releases run the CI checks first and take their notes from this file.

### Bug Fixes

- [b37711a](https://github.com/Toshik1978/social-media-downloader/commit/b37711a10f2555db7e246012378e9f4ffcf2fa90) fix(yt): download YouTube videos and music with yt-dlp instead of pytubefix (#23)

### Others

- [e9fdb5c](https://github.com/Toshik1978/social-media-downloader/commit/e9fdb5cab681b0e1a1668726d91c8280b0dd3c87) ci(release): gate tag releases on checks and publish notes from CHANGELOG
- [0cbec2d](https://github.com/Toshik1978/social-media-downloader/commit/0cbec2ddf8141d6d381d5f60335f0fcad739cff4) build: bump Python to 3.15 (#22)

---

## v2.3.2 — 2026-11-28

Slow video sends no longer post error tracebacks to the chat.

### Fixed
- **Send timeouts**: when a video is sent by URL, Telegram answers only after fetching it (e.g. from Instagram's CDN), which often took longer than the 5 s the bot waited, so a `TimedOut` traceback landed in the chat even though the video usually arrived. The bot now waits up to 120 s. A send that still times out is logged instead, with no retry or fallback link, since Telegram may have delivered it.
- **Stricter URL matching**: adapters now match whole domain labels, so lookalike hosts such as `notyoutube.com` are no longer treated as supported links.

### Maintenance
- Docker image pins the Alpine base and ffmpeg.
- Pre-commit hooks and commit-message checks in CI; dependency updates.

---

## v2.3.1 — 2026-10-03

Instagram API outages no longer look like a missing post.

### Fixed
- **Instagram API retries**: the RapidAPI Instagram endpoint sometimes answers HTTP 500 with an empty body. Server errors and dropped connections are now retried twice (after 1 s, then 3 s). Client errors such as 429 (quota) are not retried.
- **Clearer reply when a service is down**: if the API keeps failing, the bot replies "Instagram is unavailable right now, try again later" instead of "No media found".

---

## v2.3.0 — 2026-10-03

Large videos now get through: the bot picks the best version that fits Telegram's limits and re-encodes with ffmpeg when none does. YouTube gets full-quality H.264 video joined with its audio track, and Twitter moves to fxtwitter.

### Added
- **ffmpeg re-encoding**: when no version of a video fits Telegram's 50 MB upload limit, the smallest one is re-encoded to H.264/AAC (at most 720p, 30 fps, never upscaled) if 50 MB still leaves at least 500 kbps for video (roughly 10 minutes). Longer videos get a direct link instead.
- **Video fallbacks**: Twitter videos carry every MP4 rendition, best first. The bot sends the first that fits (by URL up to 20 MB, uploaded up to 50 MB), skipping versions that error or report no size.
- **YouTube stream joining**: the best H.264 adaptive stream and the original-language M4A audio track that fit are joined with ffmpeg, so YouTube videos are no longer capped at progressive 360p/720p. If nothing fits, the best stream up to 720p is re-encoded. Without ffmpeg, the bot falls back to progressive streams.
- **YouTube 403 retry**: YouTube and YouTube Music downloads refused with HTTP 403 are retried once with the `MWEB` client.
- A "Downloading…" status message appears when a link takes more than 5 s, and is removed when the media arrives.

### Changed
- **Twitter/X now uses `api.fxtwitter.com`** instead of vxtwitter.
- **ffmpeg is now expected on `PATH`** (`ffmpeg` and `ffprobe`). The Docker image includes it. Without it the bot still runs, but it can't join YouTube streams or re-encode oversized videos.
- Updates are handled concurrently. Downloads, size probes and ffmpeg run in a dedicated 32-thread pool, so a long download no longer blocks other messages.

### Fixed
- Any `requests` error while probing or downloading a video (timeouts, dropped connections) falls back to the direct link instead of failing the message.
- Media is still delivered if a status message can't be deleted.

### Dependencies
- Refreshed transitive dependencies in `uv.lock` (certifi, idna, charset-normalizer, aiohttp, and others).

---

## v2.2.0 — 2026-10-02

New media sources and formats: YouTube Music tracks, Instagram photos and carousels, and post captions. Plus upload reliability fixes and dependency updates.

### Added
- **YouTube Music** (`music.youtube.com`): single tracks are sent as Telegram music tracks (M4A/AAC, highest bitrate) with title, performer and duration. The " - Topic" suffix of auto-generated artist channels is stripped. Playlists and albums are not supported.
- **Instagram photos and carousels**: `GraphImage` and `GraphSidecar` posts are handled alongside videos. Carousel items are sent in their original order as media groups of up to 10, mixing photos and videos.
- **Captions**: the tweet text (minus trailing `t.co` links), Instagram caption or YouTube title is attached to the first message sent for a link, truncated to Telegram's 1024-character limit.
- Videos and GIFs now pass duration, width and height to Telegram (from vxtwitter, YouTube and Instagram metadata), so they display with the correct aspect ratio.

### Changed
- **Captions are on by default.** Set `CAPTIONS=false` (or `0`/`no`/`off`) to keep the previous behavior.
- If Telegram rejects a media group containing videos (e.g. one over 20 MB), that batch is resent per kind: photos as a group, then videos via the size-aware path.
- Dependabot runs monthly with grouped minor/patch updates; GitHub Actions only get major-version PRs.

### Fixed
- Large audio and video uploads no longer fail with `TimedOut`: media uploads get a 300 s write timeout instead of the 20 s default.
- YouTube downloads are much faster: the bot no longer overrides pytubefix's HTTP range size (a 48 MB file took ~190 requests instead of ~6).
- Instagram API errors (reported as HTTP 200 with `"status": false`) are raised with the API's error message instead of failing on a `KeyError`.

### Dependencies
- pytubefix 10.10.1 → 11.2.0
- urllib3 2.7.0 → 2.8.0
- python-dotenv 1.2.2 → 1.2.4
- ruff 0.15 → 0.16.10 (dev)

---

## v2.1.2 — 2026-06-30

Maintenance release; no release notes were written.

---

## v2.1.1 — 2026-06-30

Maintenance release; no release notes were written.

---

## v2.1.0 — 2026-06-30

First release as a public, MIT-licensed project. This release contains correctness fixes, a relicense, a full tooling/CI overhaul, and a complete test suite (100% coverage), on top of dependency updates.

### Fixed
- Crash (`TypeError`) when a Twitter link had no parseable tweet ID, or a YouTube video had no stream under the size limit — `Medias` was built with a missing argument.
- Developer error reports were never delivered: a `str` was passed to `send_document`, which Telegram treats as a file id/path rather than file contents. The traceback is now sent as bytes.
- Adapter failures in the message handler were swallowed silently; they are now logged.
- Added explicit timeouts to all outbound HTTP requests so a stalled connection can no longer hang the bot.

### Changed
- **License: GPL-3.0 → MIT.**
- Migrated to an installable [uv](https://docs.astral.sh/uv/) / hatchling project with a console entry point — run with `uv run social-media-downloader`. Dependencies are declared once in `pyproject.toml` (no more duplicated PEP 723 script header).
- Adopted [ruff](https://docs.astral.sh/ruff/) for linting and formatting (line-length 120, rules E/F/I/UP/B).
- Docker image now starts via the console script.

### Added
- GitHub Actions CI: `ruff check`, `ruff format --check`, and `pytest --cov`, with Tests/Coverage badges published to a gist.
- Dependabot for uv and GitHub Actions dependencies.
- Full test suite with mocked network and async Telegram handlers — **100% coverage**.
- Rewritten README and a new CLAUDE.md.

### Dependencies
- python-telegram-bot 22.7 → 22.8
- pytubefix 10.3.8 → 10.10.1
- requests 2.33.1 → 2.34.2
- urllib3 2.6.3 → 2.7.0
- actions/checkout 6 → 7

---

## v2.0.1 — 2026-06-20

Migration to GitHub

---
