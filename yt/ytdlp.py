"""yt-dlp helpers shared by the YouTube adapters: extract a video's formats, then download the ones picked."""

import copy
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from logging import Logger
from tempfile import TemporaryDirectory, TemporaryFile
from types import TracebackType
from typing import IO, Any

from nodejs_wheel import executable
from yt_dlp import YoutubeDL
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import DownloadError

from media.media import ServiceUnavailable

NODE = os.path.join(executable.ROOT_DIR, *(["node.exe"] if os.name == "nt" else ["bin", "node"]))
"""The Node.js that comes with the `nodejs-wheel-binaries` package: yt-dlp runs YouTube's player code in it to solve
the challenges that guard the stream URLs (without it most formats are missing)."""

SOCKET_TIMEOUT = 30
"""Seconds yt-dlp waits on a stalled connection."""


@contextmanager
def _network_errors() -> Iterator[None]:
    """Raise ServiceUnavailable when yt-dlp gave up on a network or server error; its other errors are kept."""

    try:
        yield
    except DownloadError as e:
        cause = e.exc_info[1] if e.exc_info else None
        if isinstance(cause, TransportError) or (isinstance(cause, HTTPError) and cause.status >= 500):
            raise ServiceUnavailable(str(e)) from e
        raise


class Session:
    """One yt-dlp session for one link: extract the formats, then download the ones picked.

    Downloads must come from the session that extracted the info: YouTube binds the stream URLs to its cookies and
    answers another one with HTTP 403. Downloaded files live in a temp dir removed when the session closes.
    """

    __logger: Logger
    __tmp: TemporaryDirectory[str]
    __ydl: YoutubeDL
    __wanted: str | None
    """The format id to download next; None while extracting."""

    def __init__(self, logger: Logger):
        self.__logger = logger
        self.__tmp = TemporaryDirectory()
        self.__wanted = None
        self.__ydl = YoutubeDL(
            {
                "logger": logger,
                "quiet": True,
                "noprogress": True,
                "noplaylist": True,
                # A playlist or channel link would otherwise extract every video in it (minutes, many requests),
                # only for the adapters to find no formats.
                "extract_flat": "in_playlist",
                # Only YouTube's own extractors: the generic one fetches any page.
                "allowed_extractors": [r"youtube(:.+)?"],
                "socket_timeout": SOCKET_TIMEOUT,
                "js_runtimes": {"node": {"path": NODE}},
                # The adapters pick the format themselves (yt-dlp asks this function), and join and re-encode with
                # media.ffmpeg: don't let yt-dlp run ffmpeg on its own.
                "format": self.__select,
                "fixup": "never",
                "outtmpl": os.path.join(self.__tmp.name, "%(format_id)s.%(ext)s"),
            }
        )

    def __enter__(self) -> Session:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        try:
            self.__ydl.close()
        finally:
            self.__tmp.cleanup()

    def __select(self, ctx: dict[str, Any]) -> Iterator[dict[str, Any]]:
        formats = ctx["formats"]
        if self.__wanted is None:
            # Extracting only: yt-dlp still selects, and fails on nothing. Any format will do, none is downloaded.
            yield from formats[-1:]
        else:
            yield from (f for f in formats if f["format_id"] == self.__wanted)

    def extract(self, url: str) -> dict[str, Any]:
        """Get the video's metadata and its `formats`, without downloading anything."""

        with _network_errors():
            return self.__ydl.extract_info(url, download=False)

    def download(self, info: dict[str, Any], fmt: dict[str, Any]) -> str:
        """Download one format of `info` (from `extract`); returns the file path, valid until the session closes."""

        self.__logger.info(f"Downloading format {fmt['format_id']} ({fmt.get('format_note')})")
        self.__wanted = fmt["format_id"]
        try:
            # yt-dlp records the download in the info it gets; keep the caller's for the next one.
            with _network_errors():
                result = self.__ydl.process_ie_result(copy.deepcopy(info), download=True)
        finally:
            self.__wanted = None
        return result["requested_downloads"][0]["filepath"]

    def download_file(self, info: dict[str, Any], fmt: dict[str, Any]) -> IO[bytes]:
        """Download one format of `info` to an anonymous temp file (rewound) that outlives the session."""

        path = self.download(info, fmt)
        f = TemporaryFile()
        with open(path, "rb") as downloaded:
            shutil.copyfileobj(downloaded, f)
        os.remove(path)
        f.seek(0)
        return f


def formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    """The formats of an extracted video; none for a playlist or channel."""

    return info.get("formats") or []


def size(fmt: dict[str, Any]) -> int | None:
    """The format's file size in bytes, exact or estimated; None if YouTube doesn't say."""

    return fmt.get("filesize") or fmt.get("filesize_approx")


def is_direct(fmt: dict[str, Any]) -> bool:
    """A format downloaded as one HTTP file of known size (not HLS/DASH fragments)."""

    return fmt.get("protocol") in ("https", "http") and size(fmt) is not None


def best_m4a_audio(formats: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The original-language AAC audio with the highest bitrate.

    On a dubbed video the translations are separate tracks; yt-dlp ranks the original one highest by
    `language_preference`.
    """

    audios = [f for f in formats if is_direct(f) and f.get("vcodec") == "none" and f.get("ext") == "m4a"]
    return max(audios, key=lambda f: (f.get("language_preference") or 0, f.get("abr") or 0), default=None)
