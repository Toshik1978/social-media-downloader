from logging import Logger
from typing import Any

from media import ffmpeg
from media.media import Medias, SocialMedia, Video, is_http_url_on
from yt import ytdlp


class YouTube(SocialMedia):
    """YouTube is the class to manage YouTube medias."""

    __logger: Logger
    __limit: int

    def __init__(self, logger: Logger, limit: int):
        self.__logger = logger
        self.__limit = limit

    def is_valid_url(self, url: str) -> bool:
        """Check if URL points to valid social media data."""
        # YouTube Music links are handled by the YouTubeMusic adapter (audio only).
        return not is_http_url_on(url, "music.youtube.com") and is_http_url_on(url, "youtube.com", "youtu.be")

    def get_media(self, url: str) -> Medias:
        """Get all available medias."""

        with ytdlp.Session(self.__logger) as session:
            info = session.extract(url)
            # Most videos only come as separate video and audio streams, which take ffmpeg to join.
            video = self.__get_adaptive(session, info) if ffmpeg.available() else self.__get_progressive(session, info)
        if video is None:
            self.__logger.info(f"Didn't find an acceptable format: {url}")
            return Medias()
        return Medias(videos=[video], caption=info.get("title"))

    def __get_progressive(self, session: ytdlp.Session, info: dict[str, Any]) -> Video | None:
        # Single-file formats with both video and audio, best first.
        formats = by_height(
            f
            for f in ytdlp.formats(info)
            if ytdlp.is_direct(f) and f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none")
        )
        for fmt in formats:
            if ytdlp.size(fmt) < self.__limit:
                f = session.download_file(info, fmt)
                return Video(f, info.get("duration"), fmt.get("width"), fmt.get("height"))
        return None

    def __get_adaptive(self, session: ytdlp.Session, info: dict[str, Any]) -> Video | None:
        # H.264 only: not every Telegram client plays AV1 or VP9.
        videos = by_height(
            f
            for f in ytdlp.formats(info)
            if ytdlp.is_direct(f)
            and f.get("ext") == "mp4"
            and (f.get("vcodec") or "").startswith("avc1")
            and f.get("acodec") == "none"
        )
        audio = ytdlp.best_m4a_audio(ytdlp.formats(info))
        if not videos or audio is None:
            return None

        duration = info.get("duration")
        for fmt in videos:
            if ytdlp.size(fmt) + ytdlp.size(audio) < self.__limit:
                self.__logger.info(f"Joining {fmt.get('format_note')} video with {audio.get('abr')}k audio")
                video_path, audio_path = session.download(info, fmt), session.download(info, audio)
                return Video(ffmpeg.mux(video_path, audio_path), duration, fmt.get("width"), fmt.get("height"))

        # Nothing fits as is: re-encode, if the video is short enough to still look decent. The re-encode caps
        # at 720p, so start from the best format at or below that rather than download a bigger one.
        if not duration or ffmpeg.video_bitrate(duration, self.__limit) is None:
            return None
        fmt = next((f for f in videos if min(f.get("width") or 0, f.get("height") or 0) <= 720), videos[-1])
        self.__logger.info(f"Compressing {fmt.get('format_note')} video with {audio.get('abr')}k audio")
        video_path, audio_path = session.download(info, fmt), session.download(info, audio)
        f = ffmpeg.transcode([video_path, audio_path], duration, self.__limit)
        return Video(f, duration, fmt.get("width"), fmt.get("height")) if f is not None else None


def by_height(formats) -> list[dict[str, Any]]:
    """Video formats, highest resolution (then bitrate) first."""

    return sorted(formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
