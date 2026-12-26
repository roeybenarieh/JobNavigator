"""Comeet single postings. The posting's text comes from the Careers API for that position. When the API does
not return the position, the Comeet answer is final: the page behind the link is a shell, not the posting,
so it is never read as the description."""
from unittest.mock import AsyncMock, MagicMock

import pytest

POSTING = "https://www.comeet.com/jobs/vastdata/43.001/senior-infrastructure-developer/58.D1A"
BOARD_PAGE = '<script>var board = {"company_uid": "43.001", "token": "TOKEN123"};</script>'
POSITION = {
    "uid": "58.D1A",
    "name": "Senior Infrastructure Developer",
    "details": [
        {"name": "Description", "value": "<p>Build the storage control plane.</p>"},
        {"name": "Requirements", "value": "<ul><li>Python</li><li>Rust</li></ul>"},
    ],
}


def _resp(status, text="", body=None):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text
    resp.json = MagicMock(return_value=body)
    return resp


def _client(monkeypatch, responses):
    client = MagicMock()
    client.get = AsyncMock(side_effect=responses)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("httpx.AsyncClient", lambda **kw: client)
    return client


@pytest.mark.asyncio
async def test_the_text_comes_from_the_careers_api_for_that_position(monkeypatch):
    from backend.scraper.ats.comeet import fetch_position_html
    client = _client(monkeypatch, [_resp(200, BOARD_PAGE), _resp(200, body=POSITION)])
    doc = await fetch_position_html(POSTING)
    assert "Build the storage control plane." in doc
    assert "Python" in doc
    assert "Senior Infrastructure Developer" not in doc, "the title is not the posting's body"
    position_call = client.get.await_args_list[1]
    assert position_call.args[0] == "https://www.comeet.co/careers-api/2.0/company/43.001/positions/58.D1A"
    assert position_call.kwargs["params"] == {"token": "TOKEN123", "details": "true"}


@pytest.mark.asyncio
async def test_a_position_the_api_refuses_is_a_comeet_error(monkeypatch):
    from backend.scraper.ats.comeet import ComeetPositionError, fetch_position_html
    _client(monkeypatch, [_resp(200, BOARD_PAGE), _resp(404)])
    with pytest.raises(ComeetPositionError, match="404"):
        await fetch_position_html(POSTING)


@pytest.mark.asyncio
async def test_a_board_page_without_a_token_is_a_comeet_error(monkeypatch):
    from backend.scraper.ats.comeet import ComeetPositionError, fetch_position_html
    _client(monkeypatch, [_resp(200, "<html>shell</html>")])
    with pytest.raises(ComeetPositionError, match="token"):
        await fetch_position_html(POSTING)


@pytest.mark.asyncio
async def test_a_position_without_a_description_is_a_comeet_error(monkeypatch):
    from backend.scraper.ats.comeet import ComeetPositionError, fetch_position_html
    _client(monkeypatch, [_resp(200, BOARD_PAGE), _resp(200, body={"name": "x", "details": []})])
    with pytest.raises(ComeetPositionError, match="description"):
        await fetch_position_html(POSTING)


@pytest.mark.asyncio
async def test_a_board_link_names_no_position_so_nothing_is_fetched(monkeypatch):
    from backend.scraper.ats.comeet import ComeetPositionError, fetch_position_html
    client = _client(monkeypatch, [])
    with pytest.raises(ComeetPositionError):
        await fetch_position_html("https://www.comeet.com/jobs/vastdata/43.001")
    client.get.assert_not_called()


@pytest.mark.asyncio
async def test_a_comeet_refusal_is_final_and_the_shell_is_never_read(monkeypatch):
    import backend.scraper._shared.url_safety as safety
    from backend.scraper.ats import _descriptions
    from backend.scraper.ats.comeet import ComeetPositionError

    async def refused(url):
        raise ComeetPositionError("position HTTP 404")

    async def public(url):
        return None

    shell_read = AsyncMock(side_effect=AssertionError("the Comeet shell must not be read as the posting"))
    monkeypatch.setattr("backend.scraper.ats.comeet.fetch_position_html", refused)
    monkeypatch.setattr(safety, "assert_public_http_url_async", public)
    monkeypatch.setattr(safety, "safe_get", shell_read)
    assert await _descriptions._fetch_job_description(POSTING) is None
    shell_read.assert_not_called()


@pytest.mark.asyncio
async def test_a_comeet_posting_is_read_from_the_api_as_plain_text(monkeypatch):
    import backend.scraper._shared.url_safety as safety
    from backend.scraper.ats import _descriptions

    async def position(url):
        return "<html><body><h1>Senior</h1><p>Build the storage control plane.</p></body></html>"

    async def public(url):
        return None

    monkeypatch.setattr("backend.scraper.ats.comeet.fetch_position_html", position)
    monkeypatch.setattr(safety, "assert_public_http_url_async", public)
    text = await _descriptions._fetch_job_description(POSTING)
    assert "Build the storage control plane." in text
    assert "<p>" not in text
