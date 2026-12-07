import io
import logging

import pytest
from yt_dlp.utils import DownloadError

from tests.yt_fakes import (
    audio_format,
    content,
    info_dict,
    patch_ytdlp,
    playlist_dict,
    progressive_format,
    video_format,
)
from yt.youtube import YouTube

logger = logging.getLogger("test")

URL = "https://youtu.be/abc"


def patch_ffmpeg(monkeypatch, *, available=True) -> list[tuple]:
    """Stub media.ffmpeg; mux/transcode record the contents of the files they get."""
    calls = []
    monkeypatch.setattr("media.ffmpeg.available", lambda: available)

    def read(path):
        with open(path, "rb") as f:
            return f.read()

    def fake_mux(video_path, audio_path):
        calls.append(("mux", read(video_path), read(audio_path)))
        return io.BytesIO(b"muxed")

    def fake_transcode(inputs, duration, limit):
        calls.append(("transcode", *[read(path) for path in inputs], duration, limit))
        return io.BytesIO(b"transcoded")

    monkeypatch.setattr("media.ffmpeg.mux", fake_mux)
    monkeypatch.setattr("media.ffmpeg.transcode", fake_transcode)
    return calls


# --- without ffmpeg: single-file (progressive) formats ---------------------------


def test_without_ffmpeg_downloads_best_progressive_format_under_limit(monkeypatch):
    patch_ffmpeg(monkeypatch, available=False)
    formats = [
        progressive_format("18", 360, 400),
        progressive_format("22", 720, 1000),  # too big
        video_format("136", 720, 100),  # video only
        audio_format("140", 100),
    ]
    fake = patch_ytdlp(monkeypatch, info_dict(formats))
    media = YouTube(logger, limit=500).get_media(URL)

    assert fake.downloads == ["18"]
    video = media.videos[0]
    assert (video.source.read(), video.duration, video.width, video.height) == (b"<18>", 215, 640, 360)
    assert media.caption == "Video title"


def test_without_ffmpeg_no_progressive_format_under_limit_returns_empty(monkeypatch):
    patch_ffmpeg(monkeypatch, available=False)
    fake = patch_ytdlp(monkeypatch, info_dict([progressive_format("18", 360, 1000), video_format("160", 144, 10)]))
    assert YouTube(logger, limit=500).get_media(URL).videos == []
    assert fake.downloads == []


# --- with ffmpeg: adaptive H.264 + audio ---------------------------------------


def test_joins_best_h264_video_and_audio_that_fit(monkeypatch):
    calls = patch_ffmpeg(monkeypatch)
    formats = [
        audio_format("140", 100),
        video_format("135", 480, 100),
        video_format("136", 720, 350),
        video_format("137", 1080, 450),  # too big together with the audio
        video_format("399", 1080, 300, codec="av01.0.08M.08"),  # fits, but AV1
        video_format("232", 720, 300, protocol="m3u8_native"),  # HLS
        progressive_format("37", 1080, 50),  # has audio already: not the video half of a pair
    ]
    fake = patch_ytdlp(monkeypatch, info_dict(formats, duration=262))
    media = YouTube(logger, limit=500).get_media(URL)

    assert fake.downloads == ["136", "140"]
    assert calls == [("mux", content("136"), content("140"))]
    video = media.videos[0]
    assert (video.source.read(), video.duration, video.width, video.height) == (b"muxed", 262, 1280, 720)
    assert media.caption == "Video title"


def test_picks_original_audio_track(monkeypatch):
    # A dubbed video: the translations rank below the original (language_preference 10), whatever their bitrate
    calls = patch_ffmpeg(monkeypatch)
    formats = [
        video_format("136", 720, 100),
        audio_format("140-0", 100, abr=129.5, language="en", language_preference=10),
        audio_format("140-1", 100, abr=130.1, language="de", language_preference=-1),
        audio_format("251-0", 100, abr=160.0, ext="webm", language="en", language_preference=10),  # Opus
    ]
    patch_ytdlp(monkeypatch, info_dict(formats))
    YouTube(logger, limit=500).get_media(URL)
    assert calls == [("mux", content("136"), content("140-0"))]


def test_uses_approximate_size_and_skips_unknown_size(monkeypatch):
    calls = patch_ffmpeg(monkeypatch)
    formats = [
        video_format("137", 1080, None),  # size unknown: might not fit
        video_format("136", 720, None, filesize_approx=300),
        video_format("135", 480, 100),
        audio_format("140", 100),
    ]
    patch_ytdlp(monkeypatch, info_dict(formats))
    YouTube(logger, limit=500).get_media(URL)
    assert calls == [("mux", content("136"), content("140"))]


@pytest.mark.parametrize(
    "heights, chosen",
    [
        ([1080, 720, 480], "720"),  # the re-encode caps at 720p: no need to download 1080p
        ([2160, 1080], "1080"),  # nothing at or below 720p: the lowest one
    ],
)
def test_compresses_when_no_pair_fits(monkeypatch, heights, chosen):
    calls = patch_ffmpeg(monkeypatch)
    formats = [video_format(str(h), h, 60_000_000) for h in heights] + [audio_format("140", 4_000_000)]
    patch_ytdlp(monkeypatch, info_dict(formats, duration=262))
    media = YouTube(logger, limit=50_000_000).get_media(URL)

    assert calls == [("transcode", content(chosen), content("140"), 262, 50_000_000)]
    video = media.videos[0]
    assert (video.source.read(), video.duration) == (b"transcoded", 262)


def test_too_long_to_compress_returns_empty(monkeypatch):
    calls = patch_ffmpeg(monkeypatch)
    formats = [video_format("137", 1080, 600_000_000), audio_format("140", 50_000_000)]
    fake = patch_ytdlp(monkeypatch, info_dict(formats, duration=3600))
    assert YouTube(logger, limit=50_000_000).get_media(URL).videos == []
    assert (calls, fake.downloads) == ([], [])


def test_unknown_duration_is_not_compressed(monkeypatch):
    calls = patch_ffmpeg(monkeypatch)
    formats = [video_format("137", 1080, 60_000_000), audio_format("140", 4_000_000)]
    patch_ytdlp(monkeypatch, info_dict(formats, duration=None))
    assert YouTube(logger, limit=50_000_000).get_media(URL).videos == []
    assert calls == []


def test_compression_failure_returns_empty(monkeypatch):
    patch_ffmpeg(monkeypatch)
    monkeypatch.setattr("media.ffmpeg.transcode", lambda inputs, duration, limit: None)
    formats = [video_format("137", 1080, 60_000_000), audio_format("140", 4_000_000)]
    patch_ytdlp(monkeypatch, info_dict(formats, duration=262))
    assert YouTube(logger, limit=50_000_000).get_media(URL).videos == []


def test_download_error_propagates(monkeypatch):
    # The bot logs the adapter error and replies "No media found"
    calls = patch_ffmpeg(monkeypatch)
    patch_ytdlp(monkeypatch, info_dict([video_format("136", 720, 100), audio_format("140", 100)]), failing={"140"})
    with pytest.raises(DownloadError):
        YouTube(logger, limit=500).get_media(URL)
    assert calls == []


@pytest.mark.parametrize(
    "formats",
    [
        [audio_format("140", 1)],  # no video formats
        [video_format("248", 1080, 1, codec="vp9"), audio_format("140", 1)],  # no H.264
        [video_format("136", 720, 1), audio_format("251", 1, ext="webm")],  # no M4A audio
    ],
)
def test_no_usable_formats_returns_empty(monkeypatch, formats):
    calls = patch_ffmpeg(monkeypatch)
    fake = patch_ytdlp(monkeypatch, info_dict(formats))
    assert YouTube(logger, limit=500).get_media(URL).videos == []
    assert (calls, fake.downloads) == ([], [])


@pytest.mark.parametrize("available", [True, False])
def test_playlist_link_returns_empty(monkeypatch, available):
    calls = patch_ffmpeg(monkeypatch, available=available)
    fake = patch_ytdlp(monkeypatch, playlist_dict())
    assert YouTube(logger, limit=500).get_media("https://www.youtube.com/playlist?list=PL1").videos == []
    assert (calls, fake.downloads) == ([], [])
