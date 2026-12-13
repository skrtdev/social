"""Tests for TikTok embed-page and oEmbed parsing."""

from __future__ import annotations

import json as jsonlib

import pytest

from social_cli import tiktok
from tests.conftest import FakeResponse


def _frontity_html(route: str, payload: dict) -> str:
    state = {"source": {"data": {route: payload}}}
    return (
        "<html><body>"
        f'<script id="__FRONTITY_CONNECT_STATE__" type="application/json">'
        f"{jsonlib.dumps(state)}"
        "</script></body></html>"
    )


def _profile_oembed() -> dict:
    return {
        "version": "1.0",
        "type": "rich",
        "title": "Scout's Creator Profile",
        "author_url": "https://www.tiktok.com/@scout2015",
        "author_name": "Scout",
        "provider_url": "https://www.tiktok.com",
        "provider_name": "TikTok",
        "html": (
            '<blockquote class="tiktok-embed" '
            'cite="https://www.tiktok.com/@scout2015" '
            'data-unique-id="scout2015"></blockquote>'
        ),
    }


def _video_oembed() -> dict:
    return {
        "version": "1.0",
        "type": "video",
        "title": "Video caption #tag",
        "author_url": "https://www.tiktok.com/@scout2015",
        "author_name": "Scout",
        "thumbnail_url": "https://img/thumb.jpg",
        "thumbnail_width": 720,
        "thumbnail_height": 1280,
        "provider_url": "https://www.tiktok.com",
        "provider_name": "TikTok",
        "html": (
            '<blockquote class="tiktok-embed" '
            'cite="https://www.tiktok.com/@scout2015/video/6718335390845095173" '
            'data-video-id="6718335390845095173"></blockquote>'
        ),
    }


def _profile_payload() -> dict:
    return {
        "isReady": True,
        "userInfo": {
            "id": "53279706535428096",
            "avatarThumbUrl": "https://img/avatar-100.jpg",
            "uniqueId": "scout2015",
            "verified": True,
            "followingCount": 1169,
            "followerCount": 9_000_000,
            "heartCount": 108_200_000,
            "signature": "bio text",
            "privateAccount": False,
            "nickname": "Scout",
        },
        "videoList": [
            {
                "id": "7648292741692083487",
                "desc": "new video",
                "height": 1280,
                "width": 720,
                "ratio": "720p",
                "coverUrl": "https://img/cover.jpg",
                "originCoverUrl": "https://img/origin.jpg",
                "dynamicCoverUrl": "https://img/dynamic.jpg",
                "playAddr": "https://v/video.mp4",
                "playCount": 1190,
                "privateItem": False,
                "authorUniqueId": "scout2015",
            }
        ],
    }


def _video_payload() -> dict:
    return {
        "isReady": True,
        "videoData": {
            "itemInfos": {
                "id": "6718335390845095173",
                "text": "Scramble up your name #pets",
                "createTime": "1564234358",
                "authorId": "53279706535428096",
                "musicId": "6689804660171082501",
                "covers": ["https://img/cover.jpg"],
                "coversOrigin": ["https://img/origin.jpg"],
                "coversDynamic": ["https://img/dynamic.jpg"],
                "video": {
                    "urls": ["https://v/play.mp4"],
                    "videoMeta": {"width": 576, "height": 1024, "ratio": 10, "duration": 10},
                },
                "diggCount": 35100,
                "shareCount": 1431,
                "playCount": 158200,
                "commentCount": 5659,
                "stitchEnabled": True,
                "shareEnabled": True,
                "locationCreated": "US",
                "viewerRegion": "IT",
            },
            "authorInfos": {
                "userId": "53279706535428096",
                "uniqueId": "scout2015",
                "nickName": "Scout",
                "signature": "bio text",
                "verified": True,
                "covers": ["https://img/avatar-100.jpg"],
            },
            "authorStats": {
                "followingCount": 1169,
                "followerCount": 9_000_000,
                "heartCount": "108200000",
                "videoCount": 3023,
                "diggCount": 120200,
            },
            "musicInfos": {
                "musicId": "6689804660171082501",
                "musicName": "original sound",
                "authorName": "tiff",
                "original": True,
                "playUrl": ["https://v/music.mp3"],
            },
            "challengeInfoList": [{"challengeName": "petsoftiktok"}],
            "textExtra": [{"hashtagName": "pets"}],
        },
    }


def test_profile_parses_creator_embed_and_oembed(patch_get):
    seen = []

    def factory(url, kwargs):
        seen.append((url, kwargs))
        if url == tiktok.OEMBED_URL:
            return FakeResponse(_json=_profile_oembed())
        return FakeResponse(text=_frontity_html("/embed/@scout2015", _profile_payload()))

    patch_get(tiktok, factory)
    out = tiktok.profile("@scout2015")
    assert out["source"] == "embed_page"
    assert out["username"] == "scout2015"
    assert out["name"] == "Scout"
    assert out["followers"] == 9_000_000
    assert out["likes"] == 108_200_000
    assert out["verified"] is True
    assert out["recent_videos"][0]["id"] == "7648292741692083487"
    assert out["recent_videos"][0]["play_url"] == "https://v/video.mp4"
    assert out["embed"]["unique_id"] == "scout2015"
    assert any(call[0] == tiktok.PROFILE_EMBED_URL.format(username="scout2015") for call in seen)
    assert any(call[0] == tiktok.OEMBED_URL for call in seen)


def test_profile_falls_back_to_oembed_when_embed_page_has_no_state(patch_get):
    def factory(url, kwargs):
        if url == tiktok.OEMBED_URL:
            return FakeResponse(_json=_profile_oembed())
        return FakeResponse(text="<html></html>")

    patch_get(tiktok, factory)
    out = tiktok.profile("scout2015")
    assert out["source"] == "oembed"
    assert out["username"] == "scout2015"
    assert out["name"] == "Scout"
    assert out["followers"] is None
    assert out["recent_videos"] == []


def test_videos_caps_recent_profile_videos(monkeypatch):
    monkeypatch.setattr(
        tiktok,
        "profile",
        lambda username: {
            "username": username,
            "url": f"https://www.tiktok.com/@{username}",
            "source": "embed_page",
            "recent_videos": [{"id": "1"}, {"id": "2"}, {"id": "3"}],
        },
    )
    out = tiktok.videos("scout2015", limit=2)
    assert out["count"] == 2
    assert [item["id"] for item in out["videos"]] == ["1", "2"]
    assert "up to 10" in out["note"]


def test_video_parses_bare_id_from_embed_page_and_oembed(patch_get):
    def factory(url, kwargs):
        if url == tiktok.OEMBED_URL:
            return FakeResponse(_json=_video_oembed())
        assert url == tiktok.VIDEO_EMBED_URL.format(video_id="6718335390845095173")
        return FakeResponse(text=_frontity_html("/embed/v2/6718335390845095173", _video_payload()))

    patch_get(tiktok, factory)
    out = tiktok.video("6718335390845095173")
    assert out["source"] == "embed_page"
    assert out["id"] == "6718335390845095173"
    assert out["url"] == "https://www.tiktok.com/@scout2015/video/6718335390845095173"
    assert out["description"] == "Scramble up your name #pets"
    assert out["stats"]["likes"] == 35100
    assert out["stats"]["plays"] == 158200
    assert out["video"]["play_urls"] == ["https://v/play.mp4"]
    assert out["video"]["duration"] == 10
    assert out["post_type"] == "video"
    assert out["images"] == []
    assert out["author"]["followers"] == 9_000_000
    assert out["author"]["likes"] == 108_200_000
    assert out["music"]["title"] == "original sound"
    assert out["music"]["play_urls"] == ["https://v/music.mp3"]
    assert out["hashtags"] == ["petsoftiktok", "pets"]
    assert out["embed"]["thumbnail_url"] == "https://img/thumb.jpg"


def test_video_parses_image_post_info(patch_get):
    payload = _video_payload()
    payload["videoData"]["imagePostInfo"] = {
        "title": "photo mode",
        "images": [
            {
                "imageURL": {"urlList": ["https://img/1.jpg", "https://img/1-alt.jpg"]},
                "thumbnail": {"urlList": ["https://img/1-thumb.jpg"]},
                "imageWidth": 1080,
                "imageHeight": 1920,
            }
        ],
    }

    def factory(url, kwargs):
        if url == tiktok.OEMBED_URL:
            return FakeResponse(_json=_video_oembed())
        return FakeResponse(text=_frontity_html("/embed/v2/6718335390845095173", payload))

    patch_get(tiktok, factory)
    out = tiktok.video("6718335390845095173")
    assert out["post_type"] == "image"
    assert out["image_post_title"] == "photo mode"
    assert out["images"][0] == {
        "urls": ["https://img/1.jpg", "https://img/1-alt.jpg"],
        "thumbnail_urls": ["https://img/1-thumb.jpg"],
        "width": 1080,
        "height": 1920,
    }


def test_video_falls_back_to_oembed_for_full_url(patch_get):
    def factory(url, kwargs):
        if url == tiktok.OEMBED_URL:
            assert kwargs["params"]["url"].endswith("/@scout2015/video/6718335390845095173")
            return FakeResponse(_json=_video_oembed())
        return FakeResponse(text="<html></html>")

    patch_get(tiktok, factory)
    out = tiktok.video("https://www.tiktok.com/@scout2015/video/6718335390845095173")
    assert out["source"] == "oembed"
    assert out["id"] == "6718335390845095173"
    assert out["author"]["username"] == "scout2015"
    assert out["video"]["covers"] == ["https://img/thumb.jpg"]


def test_video_requires_video_id():
    with pytest.raises(RuntimeError, match="full video URL"):
        tiktok.video("not-a-video")


def _current_video_oembed(video_id: str = "6718335390845095173") -> dict:
    """oEmbed shape TikTok serves today: no title/author, id in embed_product_id."""
    return {
        "version": "1.0",
        "type": "video",
        "width": "325",
        "height": "578",
        "html": f'<iframe src="https://www.tiktok.com/player/v1/{video_id}"></iframe>',
        "provider_url": "https://www.tiktok.com",
        "provider_name": "TikTok",
        "embed_product_id": video_id,
        "embed_type": "video",
    }


def test_video_bare_id_uses_authorless_oembed_url(patch_get):
    seen = []

    def factory(url, kwargs):
        if url == tiktok.OEMBED_URL:
            seen.append(kwargs["params"]["url"])
            return FakeResponse(_json=_current_video_oembed())
        # Client-rendered player shell: no parseable state.
        return FakeResponse(text="<html><script id='__MODERN_ROUTER_DATA__'>{}</script></html>")

    patch_get(tiktok, factory)
    out = tiktok.video("6718335390845095173")
    assert seen == ["https://www.tiktok.com/video/6718335390845095173"]
    assert out["source"] == "oembed"
    assert out["id"] == "6718335390845095173"
    assert out["embed"]["video_id"] == "6718335390845095173"
    assert out["embed"]["provider_name"] == "TikTok"
    assert "login-gates" in out["note"]


def test_video_full_url_enriches_from_creator_embed(patch_get):
    payload = _profile_payload()
    video_id = payload["videoList"][0]["id"]

    def factory(url, kwargs):
        if url == tiktok.OEMBED_URL:
            return FakeResponse(_json=_current_video_oembed(video_id))
        if url == tiktok.PROFILE_EMBED_URL.format(username="scout2015"):
            return FakeResponse(text=_frontity_html("/embed/@scout2015", payload))
        return FakeResponse(text="<html></html>")

    patch_get(tiktok, factory)
    out = tiktok.video(f"https://www.tiktok.com/@scout2015/video/{video_id}")
    assert out["source"] == "oembed+creator_embed"
    assert out["description"] == "new video"
    assert out["author"]["username"] == "scout2015"
    assert out["author"]["followers"] == 9_000_000
    assert out["stats"]["plays"] == 1190
    assert out["video"]["play_urls"] == ["https://v/video.mp4"]
    assert out["video"]["covers"][0] == "https://img/cover.jpg"
    assert "note" not in out
