"""The quality list the app shows for a video."""
from app.api.routes.media import _streams


def _media(url, height, origin=False):
    return {"media_name": f"{height}p", "link": {"url": url}, "video": {"height": height}, "is_origin": origin}


def test_original_is_listed_once():
    details = {"medias": [_media("https://a/o", 1080, origin=True), _media("https://a/720", 720)], "web_content_link": "https://a/file"}
    streams = _streams(details)
    assert [s["is_origin"] for s in streams] == [False, True]


def test_original_is_added_when_pikpak_lists_none():
    streams = _streams({"medias": [_media("https://a/720", 720)], "web_content_link": "https://a/file"})
    assert [(s["url"], s["is_origin"]) for s in streams] == [("https://a/720", False), ("https://a/file", True)]
