"""Tests for Threads Relay payload and OpenGraph parsing."""

from __future__ import annotations

import json as jsonlib

import pytest

from social_cli import threads
from tests.conftest import FakeResponse


def _sjs(payload: dict) -> str:
    return (
        "<html><head></head><body>"
        f'<script type="application/json" data-sjs>{jsonlib.dumps(payload)}</script>'
        "</body></html>"
    )


def _user(username: str = "alice") -> dict:
    return {
        "profile_pic_url": "https://img/profile-150.jpg",
        "hd_profile_pic_versions": [
            {"url": "https://img/profile-320.jpg", "width": 320, "height": 320},
            {"url": "https://img/profile-640.jpg", "width": 640, "height": 640},
        ],
        "pk": "111",
        "id": "111",
        "username": username,
        "full_name": "Alice Example",
        "text_post_app_is_private": False,
        "is_verified": True,
        "biography": "bio text",
        "follower_count": 12345,
        "bio_links": [{"url": "https://example.com"}],
        "profile_tags": {
            "edges": [
                {
                    "node": {
                        "id": "tag1",
                        "name": "ai",
                        "display_name": "AI",
                        "is_community": False,
                    }
                }
            ]
        },
    }


def _post(
    code: str = "ABC123",
    *,
    username: str = "alice",
    text: str = "hello threads",
    image: bool = True,
    video: bool = False,
    carousel: bool = False,
    link: bool = False,
) -> dict:
    info = {
        "direct_reply_count": 7,
        "is_reply": False,
        "reply_control": "everyone",
        "repost_count": 3,
        "reshare_count": 2,
        "quote_count": 1,
        "text_fragments": {
            "fragments": [
                {"fragment_type": "plaintext", "plaintext": "hello "},
                {
                    "fragment_type": "link",
                    "plaintext": "https://example.com",
                    "link_fragment": {
                        "display_text": "example.com",
                        "uri": "https://example.com",
                    },
                },
            ]
        },
        "share_info": {
            "quoted_post": None,
            "quoted_attachment_post": None,
            "reposted_post": None,
        },
        "pinned_post_info": {"is_pinned_to_profile": False},
    }
    if link:
        info["link_preview_attachment"] = {
            "url": "https://l.threads.com/?u=https%3A%2F%2Fexample.com%2Fstory",
            "display_url": "example.com",
            "title": "A story",
            "description": "desc",
            "image_url": "https://img/link.jpg",
            "favicon_url": "https://img/favicon.ico",
        }
    post = {
        "id": f"pk_{username}",
        "pk": "999",
        "code": code,
        "user": {
            "pk": "111",
            "id": "111",
            "username": username,
            "full_name": "Alice Example",
            "is_verified": True,
            "text_post_app_is_private": False,
            "profile_pic_url": "https://img/profile.jpg",
        },
        "text_post_app_info": info,
        "caption": {"text": text, "pk": "caption1"},
        "caption_is_edited": False,
        "is_paid_partnership": False,
        "carousel_media": None,
        "image_versions2": {"candidates": []},
        "video_versions": None,
        "original_height": 1080,
        "original_width": 1080,
        "accessibility_caption": "alt text",
        "media_type": 19,
        "like_count": 42,
        "taken_at": 1780000000,
        "canonical_url": None,
    }
    if image:
        post["media_type"] = 1
        post["image_versions2"] = {
            "candidates": [
                {"url": "https://img/post-640.jpg", "width": 640, "height": 640},
                {"url": "https://img/post-320.jpg", "width": 320, "height": 320},
            ]
        }
    if video:
        post["media_type"] = 2
        post["video_versions"] = [
            {"url": "https://video/post.mp4", "type": 101, "width": 720, "height": 1280}
        ]
    if carousel:
        post["carousel_media"] = [
            {
                "id": "child1",
                "pk": "child1",
                "media_type": 1,
                "image_versions2": {
                    "candidates": [
                        {"url": "https://img/child.jpg", "width": 100, "height": 100}
                    ]
                },
                "video_versions": None,
                "original_width": 100,
                "original_height": 100,
            }
        ]
    return post


def _media_data() -> dict:
    return {
        "edges": [
            {
                "cursor": "",
                "node": {
                    "id": "thread1",
                    "__typename": "XDTThread",
                    "thread_items": [{"post": _post(link=True)}],
                },
            },
            {
                "cursor": "",
                "node": {
                    "id": "thread2",
                    "__typename": "XDTThread",
                    "thread_items": [{"post": _post("DEF456", text="second", carousel=True)}],
                },
            },
        ],
        "page_info": {"has_next_page": True, "end_cursor": "CUR"},
    }


def _relay_payload() -> dict:
    return {"require": [{"__bbox": {"result": {"data": {"user": _user(), "mediaData": _media_data()}}}}]}


def test_profile_parses_user_and_recent_threads(patch_get):
    seen = {}

    def factory(url, kwargs):
        seen["url"] = url
        return FakeResponse(text=_sjs(_relay_payload()))

    patch_get(threads, factory)
    out = threads.profile("@alice")
    assert seen["url"] == "https://www.threads.com/@alice"
    assert out["source"] == "relay"
    assert out["username"] == "alice"
    assert out["followers"] == 12345
    assert out["profile_pic"] == "https://img/profile-640.jpg"
    assert out["profile_tags"][0]["name"] == "ai"
    assert len(out["recent_threads"]) == 2
    root = out["recent_threads"][0]["root"]
    assert root["code"] == "ABC123"
    assert root["url"] == "https://www.threads.com/@alice/post/ABC123"
    assert root["reply_count"] == 7
    assert root["image"] == "https://img/post-640.jpg"
    assert root["link_preview"]["original_url"] == "https://example.com/story"
    assert root["entities"]["links"][0]["url"] == "https://example.com"
    assert out["page_info"]["has_next_page"] is True


def test_tab_commands_use_expected_paths_and_limit(patch_get):
    seen = []

    def factory(url, kwargs):
        seen.append(url)
        return FakeResponse(text=_sjs({"data": {"mediaData": _media_data()}}))

    patch_get(threads, factory)
    assert threads.posts("https://www.threads.com/@alice/", limit=1)["count"] == 1
    assert threads.replies("@alice", limit=5)["count"] == 2
    assert threads.media("@alice", limit=5)["tab"] == "media"
    assert threads.reposts("@alice", limit=5)["tab"] == "reposts"
    assert seen == [
        "https://www.threads.com/@alice",
        "https://www.threads.com/@alice/replies",
        "https://www.threads.com/@alice/media",
        "https://www.threads.com/@alice/reposts",
    ]


def test_post_accepts_bare_code_and_normalizes_video_and_carousel(patch_get):
    seen = {}
    post = _post("VID123", video=True, carousel=True)
    payload = {"data": {"post": post}}

    def factory(url, kwargs):
        seen["url"] = url
        return FakeResponse(text=_sjs(payload))

    patch_get(threads, factory)
    out = threads.post("VID123")
    assert seen["url"] == "https://www.threads.com/t/VID123"
    assert out["source"] == "relay"
    assert out["code"] == "VID123"
    assert out["video"] == "https://video/post.mp4"
    assert out["carousel"][0]["image"] == "https://img/child.jpg"
    assert out["media"][0]["type"] == "carousel"


def test_post_accepts_full_url(patch_get):
    seen = {}

    def factory(url, kwargs):
        seen["url"] = url
        return FakeResponse(text=_sjs({"data": {"post": _post("XYZ")}}))

    patch_get(threads, factory)
    out = threads.post("https://www.threads.com/@alice/post/XYZ?x=1")
    assert seen["url"] == "https://www.threads.com/@alice/post/XYZ?x=1"
    assert out["code"] == "XYZ"


def test_search_parses_thread_results(patch_get):
    captured = {}
    payload = {
        "data": {
            "searchResults": {
                "edges": [
                    {
                        "node": {
                            "__typename": "XDTSearchThread",
                            "thread": _media_data()["edges"][0]["node"],
                        }
                    }
                ],
                "page_info": {"has_next_page": False},
            }
        }
    }

    def factory(url, kwargs):
        captured["url"] = url
        captured["params"] = kwargs.get("params")
        return FakeResponse(text=_sjs(payload))

    patch_get(threads, factory)
    out = threads.search("meta ai", limit=10)
    assert captured["url"] == "https://www.threads.com/search"
    assert captured["params"] == {"q": "meta ai"}
    assert out["count"] == 1
    assert out["threads"][0]["root"]["code"] == "ABC123"


def test_profile_falls_back_to_og_metadata(patch_get):
    html = (
        "<html><head>"
        '<meta property="og:title" content="Mark Example (@mark) &#x2022; Threads">'
        '<meta property="og:description" content="5.5M Followers &#x2022; 146 Threads &#x2022; hello">'
        '<meta property="og:image" content="https://img/profile.jpg">'
        "</head></html>"
    )
    patch_get(threads, lambda url, kwargs: FakeResponse(text=html))
    out = threads.profile("mark")
    assert out["source"] == "og"
    assert out["username"] == "mark"
    assert out["full_name"] == "Mark Example"
    assert out["followers"] == 5_500_000
    assert out["posts"] == 146
    assert out["recent_threads"] == []


def test_post_falls_back_to_og_metadata(patch_get):
    html = (
        "<html><head>"
        '<meta property="og:title" content="Alice Example (@alice) on Threads">'
        '<meta property="og:description" content="post body">'
        '<meta property="og:url" content="https://www.threads.com/@alice/post/ABC123">'
        '<meta property="og:image" content="https://img/post.jpg">'
        "</head></html>"
    )
    patch_get(threads, lambda url, kwargs: FakeResponse(text=html))
    out = threads.post("ABC123")
    assert out["source"] == "og"
    assert out["text"] == "post body"
    assert out["author"]["username"] == "alice"
    assert out["image"] == "https://img/post.jpg"


def test_post_rejects_unparseable_input():
    with pytest.raises(ValueError, match="extract"):
        threads.post("@alice/posts")
