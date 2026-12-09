import httpx
import pytest
import telegram.error
from telegram.request import HTTPXRequest

import bot.telegram_bot as telegram_bot
from bot.telegram_bot import CONNECT_RETRY_DELAYS, ConnectRetryRequest, command_description


def test_command_description_sets_attribute():
    @command_description("Do the thing")
    def handler():
        return "ok"

    assert handler.description == "Do the thing"
    assert handler() == "ok"


def _network_error(cause: Exception) -> telegram.error.NetworkError:
    """Raise like PTB's HTTPXRequest does: the httpx error is the cause."""
    error = telegram.error.TimedOut() if isinstance(cause, httpx.TimeoutException) else telegram.error.NetworkError("x")
    error.__cause__ = cause
    return error


@pytest.fixture
def attempts(monkeypatch):
    """Make HTTPXRequest.do_request fail with the queued errors, then succeed; record the sleeps."""
    state = {"errors": [], "calls": 0, "sleeps": []}

    async def do_request(self, *args, **kwargs):
        state["calls"] += 1
        if state["errors"]:
            raise state["errors"].pop(0)
        return 200, b"ok"

    async def sleep(delay):
        state["sleeps"].append(delay)

    monkeypatch.setattr(HTTPXRequest, "do_request", do_request)
    monkeypatch.setattr(telegram_bot.asyncio, "sleep", sleep)
    return state


async def test_request_that_could_not_connect_is_resent(attempts):
    attempts["errors"] = [_network_error(httpx.ConnectError("refused"))]

    assert await ConnectRetryRequest().do_request("https://t", "POST") == (200, b"ok")
    assert attempts["calls"] == 2
    assert attempts["sleeps"] == [CONNECT_RETRY_DELAYS[0]]


async def test_request_whose_connect_timed_out_is_resent(attempts):
    attempts["errors"] = [_network_error(httpx.ConnectTimeout("slow"))]

    assert await ConnectRetryRequest().do_request("https://t", "POST") == (200, b"ok")
    assert attempts["calls"] == 2


async def test_request_gives_up_after_the_retries(attempts):
    attempts["errors"] = [_network_error(httpx.ConnectError("refused")) for _ in range(len(CONNECT_RETRY_DELAYS) + 1)]

    with pytest.raises(telegram.error.NetworkError):
        await ConnectRetryRequest().do_request("https://t", "POST")
    assert attempts["calls"] == len(CONNECT_RETRY_DELAYS) + 1
    assert attempts["sleeps"] == list(CONNECT_RETRY_DELAYS)


@pytest.mark.parametrize("cause", [httpx.ReadError("reset"), httpx.ReadTimeout("slow"), httpx.PoolTimeout("busy")])
async def test_request_that_may_have_reached_telegram_is_not_resent(attempts, cause):
    attempts["errors"] = [_network_error(cause)]

    with pytest.raises(telegram.error.NetworkError):
        await ConnectRetryRequest().do_request("https://t", "POST")
    assert attempts["calls"] == 1


def test_bot_sends_through_the_retrying_request(bot):
    assert isinstance(bot.application.bot.request, ConnectRetryRequest)
