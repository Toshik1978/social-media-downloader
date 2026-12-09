import logging
import os

from dotenv import load_dotenv
from telegram import constants

from bot.social_media_bot import SocialMediaBot
from instagram.instagram import Instagram
from twitter.twitter import Twitter
from yt.youtube import YouTube
from yt.youtube_music import YouTubeMusic


def configure_logging() -> None:
    logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
    # httpx logs every request URL at INFO, and Telegram's carry the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> None:
    """Console-script entry point."""

    load_dotenv()
    configure_logging()
    logger = logging.getLogger(__name__)
    # Create all clients
    sm = [
        Twitter(logger),
        Instagram(logger, os.getenv("RAPID_API_KEY") or ""),
        YouTube(logger, constants.FileSizeLimit.FILESIZE_UPLOAD),
        YouTubeMusic(logger, constants.FileSizeLimit.FILESIZE_UPLOAD),
    ]
    # Create a bot and run it
    user_ids = list(map(int, (os.getenv("USER_ID") or "").split(",")))
    captions = (os.getenv("CAPTIONS") or "true").strip().lower() not in ["0", "false", "no", "off"]
    bot = SocialMediaBot(logger, sm, os.getenv("BOT_TOKEN") or "", user_ids, captions)
    bot.run_polling()


if __name__ == "__main__":
    main()
