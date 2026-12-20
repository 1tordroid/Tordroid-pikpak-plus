"""Site addresses that follow real moves, and nothing else."""
import httpx
import pytest

from app.services import torrent_sites as ts


@pytest.mark.parametrize("old, new, expected", [
    ("https://bitsearch.to", "https://bitsearch.eu/search?q=x", "https://bitsearch.eu"),
    ("https://www.limetorrents.lol", "https://www.limetorrents.fun/", "https://www.limetorrents.fun"),
    ("https://glodls.to", "http://click-v4.explmclk.com/click?i=1", None),  # ad network
    ("https://1337x.to", "https://1337x-proxy.com/", None),  # look-alike name
    ("https://1337x.to", "http://1337x.st/", None),  # not secure
    ("https://1337x.to", "https://1337x.to/home", None),  # not a move
    ("https://1337x.to", "https://user@1337x.st/", None),
    ("https://1337x.to", "https://1337x.st:8443/", None),
    ("https://nyaa.si", "https://10.0.0.1/", None),
])
def test_same_site(old, new, expected):
    assert ts.same_site(old, new) == expected


@pytest.fixture
def web(monkeypatch):
    """Answers for every host; the names in `gone` do not resolve."""
    state = {"moves": {}, "gone": set()}

    def answer(request):
        target = state["moves"].get(request.url.host)
        return httpx.Response(301, headers={"location": target}) if target else httpx.Response(403)

    real = httpx.Client
    monkeypatch.setattr(ts.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(ts, "public_host", lambda h: None if h in state["gone"] else True)
    return state


def _base(cache, name):
    return next(s for s in ts.current(cache)["sites"] if s["name"] == name)


def test_move_is_followed_after_two_checks(web, memory_cache):
    web["moves"]["1337x.to"] = "https://1337x.st/"
    assert ts.check_all(memory_cache) == []
    assert _base(memory_cache, "1337x")["base"] == "https://1337x.to"
    assert ts.check_all(memory_cache) == ["1337x"]
    assert _base(memory_cache, "1337x")["base"] == "https://1337x.st"
    assert ts.check_all(memory_cache) == []
    assert _base(memory_cache, "1337x")["base"] == "https://1337x.st"


def test_bad_redirect_changes_nothing(web, memory_cache):
    web["moves"]["1337x.to"] = "https://ads.example/"
    for _ in range(3):
        assert ts.check_all(memory_cache) == []
    assert _base(memory_cache, "1337x") == {"name": "1337x", "base": "https://1337x.to", "enabled": True}


def test_dead_name_is_hidden_and_comes_back(web, memory_cache):
    web["gone"].add("nyaa.si")
    for _ in range(ts.DEAD_AFTER - 1):
        ts.check_all(memory_cache)
    assert _base(memory_cache, "Nyaa")["enabled"] is True
    ts.check_all(memory_cache)
    assert _base(memory_cache, "Nyaa")["enabled"] is False
    web["gone"].clear()
    ts.check_all(memory_cache)
    assert _base(memory_cache, "Nyaa")["enabled"] is True


def test_route(test_client, auth_headers):
    assert test_client.get("/sites").status_code == 401
    body = test_client.get("/sites", headers=auth_headers).get_json()
    assert len(body["sites"]) == len(ts.SITES) and body["extra"] == []
