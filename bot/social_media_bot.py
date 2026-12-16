import asyncio
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from logging import Logger
from tempfile import TemporaryFile
from typing import IO

import requests
import telegram.error
from telegram import InputMediaPhoto, InputMediaVideo, Message, Update, constants
from telegram.ext import CallbackContext

from bot.telegram_bot import TelegramBot, command_description
from media import ffmpeg
from media.media import Audio, Gif, Medias, Photo, ServiceUnavailable, SocialMedia, Video

DOWNLOAD_CHUNK_SIZE = 256 * 1024
"""Read buffer for streaming a video to a temp file: big enough to keep per-chunk overhead low, small
enough to keep memory flat."""

BLOCKING_WORKERS = 32
"""Threads for adapters, downloads and ffmpeg. Fixed rather than CPU-based like asyncio's default pool: most of them
just wait, on the network or for their turn to re-encode."""

SLOW_DOWNLOAD_NOTICE = 5
"""Seconds an adapter may take before the user is told the download is still running."""

_blocking_pool = ThreadPoolExecutor(max_workers=BLOCKING_WORKERS, thread_name_prefix="media")


async def _run_blocking[T](fn: Callable[..., T], *args) -> T:
    """Run blocking work (network, disk, ffmpeg) off the event loop."""

    return await asyncio.get_running_loop().run_in_executor(_blocking_pool, fn, *args)


def _is_unavailable(e: Exception) -> bool:
    """Whether an adapter failed because its service is down or unreachable, so trying again later may work."""

    if isinstance(e, requests.HTTPError):
        return e.response is not None and e.response.status_code >= 500
    return isinstance(e, ServiceUnavailable | requests.ConnectionError | requests.Timeout)


def _open_video(url: str) -> tuple[requests.Response, int]:
    """Start streaming a video (or gif) and read its size."""

    request = requests.get(url, stream=True, timeout=30)
    try:
        request.raise_for_status()
        return request, int(request.headers["Content-Length"])
    except BaseException:
        request.close()
        raise


def _save_video(request: requests.Response, f: IO[bytes]) -> None:
    for chunk in request.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
        f.write(chunk)


def _download_photos(urls: list[str]) -> dict[str, bytes]:
    """Download photos to upload them in one media group; ValueError if they exceed Telegram's limits."""

    files = {}
    for url in urls:
        content = bytearray()
        with requests.get(url, stream=True, timeout=30) as request:
            request.raise_for_status()
            for chunk in request.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                content += chunk
                if len(content) > constants.FileSizeLimit.PHOTOSIZE_UPLOAD:
                    raise ValueError(f"Photo is too large to upload: {url}")
        files[url] = bytes(content)
        if sum(map(len, files.values())) > constants.FileSizeLimit.FILESIZE_UPLOAD:
            raise ValueError("Photos are too large to upload together")
    return files


class SocialMediaBot(TelegramBot):
    """Bot logic."""

    __sm: list[SocialMedia]
    __captions: bool

    def __init__(self, logger: Logger, sm: list[SocialMedia], token: str, user_ids: list[int], captions: bool = True):
        super().__init__(logger, token, user_ids)
        self.__sm = sm
        self.__captions = captions

    @command_description("Start the bot")
    async def start_command_handler(self, update: Update, context: CallbackContext) -> None:
        """Send a message when the command /start is issued."""

        self._log(update, "info", f"Received /start command from userId {update.effective_user.id}")
        user = update.effective_user
        await update.effective_message.reply_markdown_v2(
            rf"Hi {user.mention_markdown_v2()}\!"
            + "\nSend the link here and I will download media in the best available quality for you"
        )

    @command_description("Help message")
    async def help_command_handler(self, update: Update, context: CallbackContext) -> None:
        """Send a message when the command /help is issued."""

        self._log(update, "info", f"Received /help command from userId {update.effective_user.id}")
        await update.effective_message.reply_text(
            "Send the link here and I will download media in the best available quality for you"
        )

    @command_description("Get bot statistics")
    async def stats_command_handler(self, update: Update, context: CallbackContext) -> None:
        """Send stats when the command /stats is issued."""

        self.__initialize_stats(update, context)
        stats = context.bot_data["stats"][update.effective_user.id]
        self._log(update, "info", f"Sent stats: {stats}")
        await update.effective_message.reply_markdown_v2(
            f"*Bot stats:*\nMessages handled: *{stats.get('messages_handled')}*"
            f"\nMedia downloaded: *{stats.get('media_downloaded')}*"
        )

    def __initialize_stats(self, update: Update, context: CallbackContext) -> None:
        if "stats" not in context.bot_data:
            context.bot_data["stats"] = {}
        if update.effective_user.id not in context.bot_data["stats"]:
            context.bot_data["stats"][update.effective_user.id] = {"messages_handled": 0, "media_downloaded": 0}
            self._log(update, "info", f"Initialized stats: {update.effective_user.id}")

    @command_description("Reset bot statistics")
    async def resetstats_command_handler(self, update: Update, context: CallbackContext) -> None:
        """Reset stats when the command /resetstats is issued."""

        self.__initialize_stats(update, context)
        context.bot_data["stats"][update.effective_user.id] = {"messages_handled": 0, "media_downloaded": 0}
        self._log(update, "info", "Bot stats have been reset")
        await update.effective_message.reply_text("Bot stats have been reset")

    async def download_message_handler(self, update: Update, context: CallbackContext) -> None:
        """Handle the user message. Reply with found supported media."""

        self._log(update, "info", "Received message: " + update.effective_message.text.replace("\n", ""))
        self.__initialize_stats(update, context)
        context.bot_data["stats"][update.effective_user.id]["messages_handled"] += 1

        url = update.effective_message.text
        # Find the relevant social media adapter
        is_found = False
        unavailable = []
        for social in self.__sm:
            if social.is_valid_url(url):
                try:
                    media = await self.__get_media(update, social, url)
                except Exception as e:
                    self._log(
                        update,
                        "warning",
                        f"{social.__class__.__name__} failed to get media: {e.__class__.__qualname__}: {e}",
                    )
                    if _is_unavailable(e):
                        unavailable.append(social.__class__.__name__)
                    continue

                try:
                    if await self.__reply_media(update, context, media):
                        is_found = True
                except telegram.error.TimedOut as e:
                    # Telegram may still deliver the message, so neither retry nor send a fallback (it'd duplicate);
                    # the rest of this link's media is skipped.
                    self._log(
                        update,
                        "warning",
                        f"{social.__class__.__name__} media send timed out: {e.__class__.__qualname__}: {e}",
                    )
                    is_found = True

        if not is_found and unavailable:
            await update.effective_message.reply_text(
                f"{', '.join(unavailable)} is unavailable right now, try again later", do_quote=True
            )
        elif not is_found:
            await update.effective_message.reply_text("No media found", do_quote=True)

    async def __reply_media(self, update: Update, context: CallbackContext, media: Medias) -> bool:
        """Send an adapter's media; return whether there was any."""

        # The caption describes the whole post, so only the first sent message carries it.
        caption = self.__get_caption(media)
        if len(media.album) > 0:
            await self._reply_album(update, context, media.album, caption)
            caption = None
        if len(media.gifs) > 0:
            await self._reply_gifs(update, context, media.gifs, caption)
            caption = None
        if len(media.videos) > 0:
            await self._reply_videos(update, context, media.videos, caption)
            caption = None
        if len(media.audios) > 0:
            await self._reply_audios(update, context, media.audios, caption)
        return bool(media.album or media.gifs or media.videos or media.audios)

    async def __get_media(self, update: Update, social: SocialMedia, url: str) -> Medias:
        """Run the adapter off the event loop; tell the user when it takes a while (YouTube downloads, re-encodes)."""

        task = asyncio.ensure_future(_run_blocking(social.get_media, url))
        done, _ = await asyncio.wait({task}, timeout=SLOW_DOWNLOAD_NOTICE)
        if done:
            return task.result()

        message = await update.effective_message.reply_text("Downloading, this might take a while…", do_quote=True)
        try:
            return await task
        finally:
            await self.__delete_notice(update, message)

    def __get_caption(self, media: Medias) -> str | None:
        if not self.__captions or not media.caption or not (caption := media.caption.strip()):
            return None

        # Telegram counts the caption length in UTF-16 code units.
        limit = constants.MessageLimit.CAPTION_LENGTH
        if len(caption.encode("utf-16-le")) // 2 <= limit:
            return caption
        truncated, length = [], 0
        for char in caption:
            length += len(char.encode("utf-16-le")) // 2
            if length > limit - 1:
                break
            truncated.append(char)
        return "".join(truncated).rstrip() + "…"

    async def _reply_album(
        self, update: Update, context: CallbackContext, album: list[Photo | Video], caption: str | None = None
    ) -> None:
        # Telegram limits a media group to 10 items.
        for batch in batched(album, constants.MediaGroupLimit.MAX_MEDIA_LENGTH, strict=False):
            videos = [item for item in batch if isinstance(item, Video)]
            photos = [item for item in batch if isinstance(item, Photo)]
            if not videos:
                await self.__reply_photos(update, context, photos, caption)
                caption = None
                continue

            try:
                await self.__reply_media_group(update, context, batch, caption)
            except telegram.error.BadRequest as e:
                # Most likely a video Telegram can't fetch by URL (over 20 MB). Send the batch per media kind,
                # so videos go through the size-aware path; this loses the order within the batch.
                self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
                self._log(update, "info", "Media group was rejected, sending photos and videos separately")
                if photos:
                    await self.__reply_photos(update, context, photos, caption)
                    caption = None
                await self._reply_videos(update, context, videos, caption)
            caption = None

    async def __reply_photos(
        self, update: Update, context: CallbackContext, photos: list[Photo], caption: str | None
    ) -> None:
        """Send photos by URL; if Telegram rejects that, upload them; if that fails too, send direct links."""

        try:
            await self.__reply_media_group(update, context, photos, caption)
            return
        except telegram.error.BadRequest as e:
            # Telegram sometimes can't fetch a URL that works from here ("webpage_curl_failed").
            self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
            self._log(update, "info", "Photos were rejected, using upload method")

        try:
            files = await _run_blocking(_download_photos, [photo.url for photo in photos])
            await self.__reply_media_group(update, context, photos, caption, files)
        except (requests.RequestException, ValueError, telegram.error.BadRequest) as e:
            self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
            self._log(update, "info", "Error occurred when trying to send photos, sending direct links")
            for photo in photos:
                await update.effective_message.reply_text(
                    f"Error occurred when trying to send photo. Direct link:\n{photo.url}", do_quote=True
                )

    async def __reply_media_group(
        self,
        update: Update,
        context: CallbackContext,
        items: Sequence[Photo | Video],
        caption: str | None,
        files: dict[str, bytes] | None = None,
    ) -> None:
        # Photos are sent by URL unless `files` has their content.
        # A caption on the first item is shown as the caption of the whole group.
        group = []
        for i, item in enumerate(items):
            item_caption = None if i else caption
            if isinstance(item, Photo):
                group.append(
                    InputMediaPhoto(
                        media=(files or {}).get(item.url, item.url), caption=item_caption, filename="photo.jpg"
                    )
                )
            else:
                group.append(
                    InputMediaVideo(
                        media=item.source,
                        duration=item.duration,
                        width=item.width,
                        height=item.height,
                        caption=item_caption,
                        supports_streaming=True,
                    )
                )
        await update.effective_message.reply_media_group(group, do_quote=True)

        self._log(update, "info", f"Sent media group (len {len(group)})")
        context.bot_data["stats"][update.effective_user.id]["media_downloaded"] += len(group)

    async def _reply_gifs(
        self, update: Update, context: CallbackContext, gifs: list[Gif], caption: str | None = None
    ) -> None:
        for gif in gifs:
            if await self.__reply_gif(update, gif, caption):
                context.bot_data["stats"][update.effective_user.id]["media_downloaded"] += 1
            caption = None

    async def __reply_gif(self, update: Update, gif: Gif, caption: str | None) -> bool:
        """Send a gif by URL, else upload it. False if neither worked and a direct link was sent instead."""

        options = {
            "duration": gif.duration,
            "width": gif.width,
            "height": gif.height,
            "caption": caption,
            "do_quote": True,
        }
        try:
            await update.effective_message.reply_animation(animation=gif.url, **options)
            self._log(update, "info", "Sent gif")
            return True
        except telegram.error.BadRequest as e:
            self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
            self._log(update, "info", "Gif was rejected, using upload method")

        try:
            request, size = await _run_blocking(_open_video, gif.url)
            with request, TemporaryFile() as tf:
                if size > constants.FileSizeLimit.FILESIZE_UPLOAD:
                    raise ValueError(f"Gif is too large to upload ({size})")
                await _run_blocking(_save_video, request, tf)
                tf.seek(0)
                await update.effective_message.reply_animation(animation=tf, filename="animation.mp4", **options)
            self._log(update, "info", "Sent gif (upload)")
            return True
        except (requests.RequestException, KeyError, ValueError, telegram.error.BadRequest) as e:
            self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
            self._log(update, "info", "Error occurred when trying to send gif, sending direct link")
            await update.effective_message.reply_text(
                f"Error occurred when trying to send gif. Direct link:\n{gif.url}", do_quote=True
            )
            return False

    async def _reply_videos(
        self, update: Update, context: CallbackContext, videos: list[Video], caption: str | None = None
    ) -> None:
        for video in videos:
            if isinstance(video.source, str):
                await self.__reply_video_url(update, video, caption)
            else:
                await self.__reply_video_file(update, video, video.source, caption)
            caption = None

            context.bot_data["stats"][update.effective_user.id]["media_downloaded"] += 1

    async def __reply_video_url(self, update: Update, video: Video, caption: str | None) -> None:
        # Send the best version that fits; when none does, try re-encoding the smallest one that responded.
        too_large = None
        try:
            for url in [video.source, *video.fallbacks]:
                try:
                    request, video_size = await _run_blocking(_open_video, url)
                except (requests.RequestException, KeyError, ValueError) as e:
                    self._log(update, "info", f"Skipping video version ({e.__class__.__qualname__}: {e}): {url}")
                    continue

                if video_size <= constants.FileSizeLimit.FILESIZE_DOWNLOAD:
                    request.close()
                    # Try sending by url
                    try:
                        await update.effective_message.reply_video(
                            video=url,
                            duration=video.duration,
                            width=video.width,
                            height=video.height,
                            caption=caption,
                            do_quote=True,
                        )
                        self._log(update, "info", "Sent video (download)")
                        return
                    except telegram.error.BadRequest as e:
                        # Telegram sometimes can't fetch a URL that works from here ("webpage_curl_failed").
                        self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
                        self._log(update, "info", "Video was rejected, using upload method")
                    request, video_size = await _run_blocking(_open_video, url)
                    await self.__upload_video(
                        update, video, request, video_size, caption, "Telegram couldn't fetch the video"
                    )
                    return

                if video_size <= constants.FileSizeLimit.FILESIZE_UPLOAD:
                    self._log(
                        update,
                        "info",
                        f"Video size ({video_size}) is bigger than MAX_FILESIZE_UPLOAD, using upload method",
                    )
                    await self.__upload_video(
                        update, video, request, video_size, caption, "Video is too large for direct download"
                    )
                    return

                self._log(update, "info", f"Video size ({video_size}) is bigger than FILESIZE_UPLOAD: {url}")
                request.close()
                too_large = url

            if too_large is None:
                self._log(update, "info", "No video version could be fetched, sending direct link")
                await self.__reply_video_error_link(update, video)
            elif not await self.__reply_video_transcoded(update, video, too_large, caption):
                self._log(update, "info", "Video is too large, sending direct link")
                await update.effective_message.reply_text(
                    f"Video is too large for Telegram upload. Direct video link:\n{video.source}", do_quote=True
                )
        except (requests.RequestException, KeyError, ValueError, telegram.error.BadRequest) as e:
            self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
            self._log(update, "info", "Error occurred when trying to send video, sending direct link")
            await self.__reply_video_error_link(update, video)

    async def __upload_video(
        self, update: Update, video: Video, request: requests.Response, size: int, caption: str | None, reason: str
    ) -> None:
        """Download the opened video and upload it, telling the user the reason meanwhile."""

        with request:
            message = await update.effective_message.reply_text(
                f"{reason}\nUsing upload method (this might take a bit longer)", do_quote=True
            )
            try:
                with TemporaryFile() as tf:
                    self._log(update, "info", f"Downloading video (Content-length: {size})")
                    await _run_blocking(_save_video, request, tf)
                    self._log(update, "info", "Video downloaded, uploading to Telegram")
                    tf.seek(0)
                    await update.effective_message.reply_video(
                        video=tf,
                        duration=video.duration,
                        width=video.width,
                        height=video.height,
                        caption=caption,
                        do_quote=True,
                        supports_streaming=True,
                    )
                    self._log(update, "info", "Sent video (upload)")
            finally:
                await self.__delete_notice(update, message)

    async def __reply_video_error_link(self, update: Update, video: Video) -> None:
        await update.effective_message.reply_text(
            f"Error occurred when trying to send video. Direct link:\n{video.source}", do_quote=True
        )

    async def __reply_video_transcoded(self, update: Update, video: Video, url: str, caption: str | None) -> bool:
        """Re-encode the video to fit the upload limit and send it. False if that isn't possible."""

        limit = constants.FileSizeLimit.FILESIZE_UPLOAD
        if not ffmpeg.available():
            self._log(update, "info", "ffmpeg is not installed, can't compress the video")
            return False
        duration = video.duration or await _run_blocking(ffmpeg.duration, url)
        if not duration or ffmpeg.video_bitrate(duration, limit) is None:
            self._log(update, "info", f"Video is too long to compress (duration: {duration})")
            return False

        self._log(update, "info", f"Compressing video ({duration} s): {url}")
        message = await update.effective_message.reply_text(
            "Video is too large, compressing it (this might take a while)", do_quote=True
        )
        try:
            f = await _run_blocking(ffmpeg.transcode, [url], duration, limit)
            if f is None:
                self._log(update, "info", "Video compression failed")
                return False
            with f:
                # Re-encoding keeps the aspect ratio, which is what Telegram uses width/height for.
                await update.effective_message.reply_video(
                    video=f,
                    duration=duration,
                    width=video.width,
                    height=video.height,
                    caption=caption,
                    do_quote=True,
                    supports_streaming=True,
                )
            self._log(update, "info", "Sent video (compressed)")
            return True
        finally:
            await self.__delete_notice(update, message)

    async def __delete_notice(self, update: Update, message: Message) -> None:
        # A status message that can't be deleted mustn't discard the media it was announcing.
        try:
            await message.delete()
        except telegram.error.TelegramError as e:
            self._log(update, "warning", f"Couldn't delete status message: {e.__class__.__qualname__}: {e}")

    async def __reply_video_file(self, update: Update, video: Video, f: IO[bytes], caption: str | None) -> None:
        try:
            message = await update.effective_message.reply_text(
                "Video is too large for direct download\nUsing upload method (this might take a bit longer)",
                do_quote=True,
            )

            await update.effective_message.reply_video(
                video=f,
                duration=video.duration,
                width=video.width,
                height=video.height,
                caption=caption,
                do_quote=True,
                supports_streaming=True,
            )
            f.close()
            self._log(update, "info", "Sent video (upload)")
            await message.delete()
        except (requests.HTTPError, KeyError, telegram.error.BadRequest, requests.exceptions.ConnectionError) as e:
            self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
            self._log(update, "info", "Error occurred when trying to send video, sending direct link")
            await update.effective_message.reply_text(
                f"Error occurred when trying to send video. Direct link:\n{update.effective_message.text}",
                do_quote=True,
            )

    async def _reply_audios(
        self, update: Update, context: CallbackContext, audios: list[Audio], caption: str | None = None
    ) -> None:
        for audio in audios:
            try:
                await update.effective_message.reply_audio(
                    audio=audio.file,
                    title=audio.title,
                    performer=audio.performer,
                    duration=audio.duration,
                    filename=f"{audio.performer} - {audio.title}.m4a".replace("/", "_"),
                    caption=caption,
                    do_quote=True,
                )
                self._log(update, "info", "Sent audio (upload)")
            except telegram.error.BadRequest as e:
                self._log(update, "info", f"{e.__class__.__qualname__}: {e}")
                self._log(update, "info", "Error occurred when trying to send audio, sending direct link")
                await update.effective_message.reply_text(
                    f"Error occurred when trying to send audio. Direct link:\n{update.effective_message.text}",
                    do_quote=True,
                )
            finally:
                audio.file.close()
            caption = None

            context.bot_data["stats"][update.effective_user.id]["media_downloaded"] += 1
