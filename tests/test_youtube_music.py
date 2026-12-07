import logging

from tests.yt_fakes import audio_format, info_dict, patch_ytdlp, playlist_dict, video_format
from yt.youtube_music import YouTubeMusic

logger = logging.getLogger("test")

URL = "https://music.youtube.com/watch?v=abc"


def music_info(formats: list[dict], **extra) -> dict:
    # What yt-dlp returns for a music.youtube.com track
    return info_dict(
        formats,
        **{"title": "Song (Official Video)", "track": "Song", "artists": ["Artist"], "uploader": "Artist", **extra},
    )


def test_downloads_audio_with_metadata(monkeypatch):
    formats = [audio_format("139", 50, abr=48.8), audio_format("140", 100), video_format("136", 720, 100)]
    fake = patch_ytdlp(monkeypatch, music_info(formats))
    media = YouTubeMusic(logger, limit=500).get_media(URL)

    assert fake.downloads == ["140"]
    audio = media.audios[0]
    assert (audio.file.read(), audio.title, audio.performer, audio.duration) == (b"<140>", "Song", "Artist", 215)
    assert media.videos == []
    # Title and performer are shown by the audio player, no caption needed
    assert media.caption is None


def test_joins_several_artists(monkeypatch):
    patch_ytdlp(monkeypatch, music_info([audio_format("140", 100)], artists=["Artist", "Guest"]))
    media = YouTubeMusic(logger, limit=500).get_media(URL)
    assert media.audios[0].performer == "Artist, Guest"


def test_without_track_metadata_falls_back_to_title_and_channel(monkeypatch):
    # e.g. a music.youtube.com link to a regular upload; auto-generated artist channels are named "<Artist> - Topic"
    info = info_dict([audio_format("140", 100)], title="Song", uploader="Artist - Topic")
    patch_ytdlp(monkeypatch, info)
    audio = YouTubeMusic(logger, limit=500).get_media(URL).audios[0]
    assert (audio.title, audio.performer) == ("Song", "Artist")


def test_keeps_regular_channel_name(monkeypatch):
    patch_ytdlp(monkeypatch, info_dict([audio_format("140", 100)], uploader="Some Channel"))
    assert YouTubeMusic(logger, limit=500).get_media(URL).audios[0].performer == "Some Channel"


def test_prefers_m4a_over_higher_bitrate_opus(monkeypatch):
    # Telegram plays AAC as a music track, not Opus in WebM
    formats = [audio_format("140", 100), audio_format("251", 100, abr=160.0, ext="webm")]
    fake = patch_ytdlp(monkeypatch, music_info(formats))
    YouTubeMusic(logger, limit=500).get_media(URL)
    assert fake.downloads == ["140"]


def test_no_m4a_audio_returns_empty(monkeypatch):
    fake = patch_ytdlp(monkeypatch, music_info([audio_format("251", 100, ext="webm"), video_format("136", 720, 100)]))
    assert YouTubeMusic(logger, limit=500).get_media(URL).audios == []
    assert fake.downloads == []


def test_audio_over_limit_returns_empty(monkeypatch):
    fake = patch_ytdlp(monkeypatch, music_info([audio_format("140", 500)]))
    assert YouTubeMusic(logger, limit=500).get_media(URL).audios == []
    assert fake.downloads == []


def test_playlist_link_returns_empty(monkeypatch):
    # Albums and playlists aren't supported
    fake = patch_ytdlp(monkeypatch, playlist_dict())
    assert YouTubeMusic(logger, limit=500).get_media("https://music.youtube.com/playlist?list=PL1").audios == []
    assert fake.downloads == []
