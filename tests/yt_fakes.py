"""A fake yt-dlp `YoutubeDL` and format dicts shaped like the ones it returns for YouTube."""

import copy
import os

from yt_dlp.utils import DownloadError, ExtractorError


def video_format(format_id: str, height: int, size: int | None, *, codec: str = "avc1.64001F", **extra) -> dict:
    """A video-only DASH format; `size` is the exact file size (None: unknown)."""
    return {
        "format_id": format_id,
        "ext": "mp4",
        "protocol": "https",
        "vcodec": codec,
        "acodec": "none",
        "width": height * 16 // 9,
        "height": height,
        "fps": 30,
        "tbr": height * 1.0,
        "abr": 0,
        "filesize": size,
        "filesize_approx": size,
        "language": None,
        "language_preference": -1,
        "format_note": f"{height}p",
        "has_drm": False,
        **extra,
    }


def audio_format(format_id: str, size: int | None, *, abr: float = 129.5, ext: str = "m4a", **extra) -> dict:
    """An audio-only DASH format; `language_preference` 10 marks the original track of a dubbed video."""
    return {
        "format_id": format_id,
        "ext": ext,
        "protocol": "https",
        "vcodec": "none",
        "acodec": "mp4a.40.2" if ext == "m4a" else "opus",
        "width": None,
        "height": None,
        "fps": None,
        "tbr": abr,
        "abr": abr,
        "filesize": size,
        "filesize_approx": size,
        "language": None,
        "language_preference": -1,
        "format_note": "medium",
        "has_drm": False,
        **extra,
    }


def progressive_format(format_id: str, height: int, size: int) -> dict:
    """A single-file format with both video and audio (YouTube's itag 18)."""
    return video_format(format_id, height, size, codec="avc1.42001E", acodec="mp4a.40.2", abr=None)


def content(format_id: str) -> bytes:
    """What the fake writes for a downloaded format."""
    return f"<{format_id}>".encode()


class FakeYoutubeDL:
    """Stands in for `yt_dlp.YoutubeDL`: serves `info` and "downloads" a format by writing `content(format_id)`.

    Like YouTube, it only serves a download from the YoutubeDL that extracted the info: the stream URLs are bound
    to that session's cookies, and another instance gets HTTP 403.
    """

    def __init__(self, info: dict, failing: set[str] = frozenset()):
        self.info = info
        self.failing = failing
        self.params: list[dict] = []
        """The params of every YoutubeDL made."""
        self.downloads: list[str] = []
        """Format ids downloaded, in order."""
        self.closed = 0
        """YoutubeDLs closed."""

    def __call__(self, params: dict) -> _Instance:
        self.params.append(params)
        return FakeYoutubeDL._Instance(self, params)

    class _Instance:
        def __init__(self, fake: FakeYoutubeDL, params: dict):
            self.fake, self.params = fake, params
            self.extracted = False

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()
            return False

        def close(self):
            self.fake.closed += 1

        def __select(self, formats: list[dict]) -> list[dict]:
            # yt-dlp runs the format selector even without downloading, and fails if it picks nothing
            selected = list(self.params["format"]({"formats": formats, "has_merged_format": False}))
            if not selected:
                raise ExtractorError("Requested format is not available", expected=True)
            return selected

        def extract_info(self, url: str, download: bool = True) -> dict:
            assert download is False, "extraction must not download"
            info = copy.deepcopy(self.fake.info)
            if "formats" in info:  # a playlist (flat, as asked with extract_flat) has entries instead
                self.__select(info["formats"])
            self.extracted = True
            return info

        def process_ie_result(self, info: dict, download: bool = True) -> dict:
            assert download is True
            if not self.extracted:
                raise DownloadError("ERROR: unable to download video data: HTTP Error 403: Forbidden")
            downloads = []
            for fmt in self.__select(info["formats"]):
                if fmt["format_id"] in self.fake.failing:
                    raise DownloadError("ERROR: unable to download video data: HTTP Error 403: Forbidden")
                path = self.params["outtmpl"].replace("%(format_id)s", fmt["format_id"]).replace("%(ext)s", fmt["ext"])
                with open(path, "wb") as f:
                    f.write(content(fmt["format_id"]))
                self.fake.downloads.append(fmt["format_id"])
                downloads.append({**fmt, "filepath": os.path.abspath(path)})
            # Like the real one, it records the download in the info it gets
            info.update(requested_downloads=downloads)
            return info


def info_dict(formats: list[dict], **extra) -> dict:
    return {"id": "abc", "title": "Video title", "duration": 215, "uploader": "Channel", "formats": formats, **extra}


def playlist_dict() -> dict:
    """What yt-dlp returns for a playlist or channel link with `extract_flat="in_playlist"`."""
    entry = {"_type": "url", "ie_key": "Youtube", "id": "abc", "url": "https://www.youtube.com/watch?v=abc"}
    return {"_type": "playlist", "id": "PL1", "title": "Playlist", "entries": [entry]}


def patch_ytdlp(monkeypatch, info: dict, failing: set[str] = frozenset()) -> FakeYoutubeDL:
    fake = FakeYoutubeDL(info, failing)
    monkeypatch.setattr("yt.ytdlp.YoutubeDL", fake)
    return fake
