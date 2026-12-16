import logging
import os
import subprocess
from unittest.mock import MagicMock

import pytest
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import DownloadError

from media.media import ServiceUnavailable
from tests.yt_fakes import audio_format, info_dict, patch_ytdlp
from yt import ytdlp

logger = logging.getLogger("test")

URL = "https://youtu.be/abc"


def test_runs_youtube_challenges_with_the_bundled_node(monkeypatch):
    # Without a JS runtime yt-dlp can't solve YouTube's player challenges and most formats are missing
    fake = patch_ytdlp(monkeypatch, info_dict([audio_format("140", 100)]))
    with ytdlp.Session(logger) as session:
        session.extract(URL)

    node = fake.params[0]["js_runtimes"]["node"]["path"]
    version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30, check=True).stdout
    assert version.startswith("v")


def test_options(monkeypatch):
    fake = patch_ytdlp(monkeypatch, info_dict([audio_format("140", 100)]))
    with ytdlp.Session(logger) as session:
        session.extract(URL)
    params = fake.params[0]
    # A watch link inside a playlist (&list=...) is the one video, not the whole playlist
    assert params["noplaylist"] is True
    # A playlist or channel link lists its videos without extracting every one of them (minutes, many requests)
    assert params["extract_flat"] == "in_playlist"
    assert params["socket_timeout"] > 0
    assert params["logger"] is logger


def test_downloads_formats_in_the_extracting_session(monkeypatch):
    # YouTube answers 403 to a download from another session than the one that got the stream URLs
    info = info_dict([audio_format("139", 50), audio_format("140", 100), audio_format("141", 200)])
    fake = patch_ytdlp(monkeypatch, info)
    with ytdlp.Session(logger) as session:
        extracted = session.extract(URL)
        first = session.download(extracted, extracted["formats"][1])
        second = session.download(extracted, extracted["formats"][0])
        with open(first, "rb") as f1, open(second, "rb") as f2:
            assert (f1.read(), f2.read()) == (b"<140>", b"<139>")
        # The extracted info is left as it was, for the next download
        assert extracted == info

    assert fake.downloads == ["140", "139"]
    assert (len(fake.params), fake.closed) == (1, 1)
    # The files live as long as the session
    assert not os.path.exists(first)


def test_only_youtube_extractors_are_used():
    # yt-dlp's generic extractor would fetch any page; links reach yt-dlp only from YouTube hosts. A rejected URL
    # fails before any request is made.
    with ytdlp.Session(logger) as session, pytest.raises(DownloadError, match="No suitable extractor"):
        session.extract("https://example.com/video.mp4")


def test_failed_download_file_leaves_no_temp_file(monkeypatch):
    patch_ytdlp(monkeypatch, info_dict([audio_format("140", 100)]), failing={"140"})
    opened = []
    monkeypatch.setattr("yt.ytdlp.TemporaryFile", lambda: opened.append(1))
    with ytdlp.Session(logger) as session, pytest.raises(DownloadError):
        info = session.extract(URL)
        session.download_file(info, info["formats"][0])
    assert opened == []


def test_download_file_survives_the_session(monkeypatch):
    patch_ytdlp(monkeypatch, info_dict([audio_format("140", 100)]))
    with ytdlp.Session(logger) as session:
        info = session.extract(URL)
        f = session.download_file(info, info["formats"][0])
    assert f.read() == b"<140>"


def _network_error(status: int | None) -> Exception:
    if status is None:
        return TransportError("timed out")
    return HTTPError(MagicMock(status=status, reason="Error"))


@pytest.mark.parametrize("method", ["extract", "download"])
@pytest.mark.parametrize(("status", "unavailable"), [(None, True), (503, True), (403, False)])
def test_network_errors_raise_service_unavailable(monkeypatch, method, status, unavailable):
    cause = _network_error(status)
    ydl = MagicMock()
    error = DownloadError("ERROR: failed", (type(cause), cause, None))
    ydl.extract_info.side_effect = ydl.process_ie_result.side_effect = error
    monkeypatch.setattr("yt.ytdlp.YoutubeDL", lambda params: ydl)
    with ytdlp.Session(logger) as session, pytest.raises(Exception) as raised:
        if method == "extract":
            session.extract(URL)
        else:
            session.download({}, {"format_id": "18"})
    assert raised.type is (ServiceUnavailable if unavailable else DownloadError)


def test_other_ytdlp_errors_are_kept(monkeypatch):
    ydl = MagicMock()
    ydl.extract_info.side_effect = DownloadError("ERROR: Private video")
    monkeypatch.setattr("yt.ytdlp.YoutubeDL", lambda params: ydl)
    with ytdlp.Session(logger) as session, pytest.raises(DownloadError):
        session.extract(URL)
