import logging

import main
from main import configure_logging


def test_request_urls_are_not_logged(monkeypatch):
    # httpx logs every request URL at INFO, and Telegram's carry the bot token.
    monkeypatch.setattr(logging.getLogger("httpx"), "level", logging.NOTSET)

    configure_logging()

    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx").isEnabledFor(logging.WARNING)


def test_main_builds_the_bot_from_the_environment(monkeypatch):
    built = {}

    class FakeBot:
        def __init__(self, logger, sm, token, user_ids, captions):
            built.update(sm=[s.__class__.__name__ for s in sm], token=token, user_ids=user_ids, captions=captions)

        def run_polling(self):
            built["polling"] = True

    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main, "SocialMediaBot", FakeBot)
    monkeypatch.setenv("BOT_TOKEN", "123:abc")
    monkeypatch.setenv("USER_ID", "1,2")
    monkeypatch.setenv("CAPTIONS", "off")

    main.main()

    assert built == {
        "sm": ["Twitter", "Instagram", "YouTube", "YouTubeMusic"],
        "token": "123:abc",
        "user_ids": [1, 2],
        "captions": False,
        "polling": True,
    }
