from logging import Logger
from urllib.parse import urlparse

from media.media import Audio, Medias, SocialMedia
from yt import ytdlp


class YouTubeMusic(SocialMedia):
    """YouTubeMusic is the class to manage YouTube Music medias (audio only)."""

    __logger: Logger
    __limit: int

    def __init__(self, logger: Logger, limit: int):
        self.__logger = logger
        self.__limit = limit

    def is_valid_url(self, url: str) -> bool:
        """Check if URL points to valid social media data."""
        parsed_url = urlparse(url)
        return parsed_url.scheme in ["http", "https"] and parsed_url.netloc == "music.youtube.com"

    def get_media(self, url: str) -> Medias:
        """Get all available medias."""

        with ytdlp.Session(self.__logger) as session:
            info = session.extract(url)
            # The highest bitrate M4A (AAC) audio, which Telegram plays as a music track.
            audio = ytdlp.best_m4a_audio(ytdlp.formats(info))
            if audio is None:
                self.__logger.info(f"Didn't find an audio format: {url}")
                return Medias()
            if ytdlp.size(audio) >= self.__limit:
                self.__logger.info(f"Audio is too large ({ytdlp.size(audio)}): {url}")
                return Medias()
            file = session.download_file(info, audio)

        title = info.get("track") or info.get("title")
        # Music tracks name their artists; otherwise the channel, where auto-generated artist channels are named
        # "<Artist> - Topic".
        performer = ", ".join(info.get("artists") or []) or (info.get("uploader") or "").removesuffix(" - Topic")
        return Medias(audios=[Audio(file, title, performer, info.get("duration"))])
