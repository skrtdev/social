"""Tests for Reddit public JSON parsing."""

from __future__ import annotations

import pytest

from social_cli import reddit
from tests.conftest import FakeResponse


def _listing(children: list[dict], *, after: str | None = "t3_next") -> dict:
    return {
        "kind": "Listing",
        "data": {
            "after": after,
            "before": None,
            "dist": len(children),
            "children": children,
        },
    }


def _post(**overrides) -> dict:
    data = {
        "id": "abc123",
        "name": "t3_abc123",
        "title": "A useful Reddit post",
        "subreddit": "python",
        "subreddit_name_prefixed": "r/python",
        "author": "alice",
        "author_fullname": "t2_alice",
        "created_utc": 1_772_000_000.0,
        "permalink": "/r/python/comments/abc123/a_useful_reddit_post/",
        "url": "https://example.com/article",
        "domain": "example.com",
        "is_self": False,
        "score": 42,
        "ups": 45,
        "downs": 0,
        "upvote_ratio": 0.97,
        "num_comments": 7,
        "over_18": False,
        "spoiler": False,
        "locked": False,
        "stickied": False,
        "distinguished": None,
        "edited": False,
        "link_flair_text": "Discussion",
        "author_flair_text": "core dev",
        "is_original_content": False,
        "is_video": False,
    }
    data.update(overrides)
    return {"kind": "t3", "data": data}


def test_subreddit_normalizes_about_payload_and_headers(patch_get):
    seen = {}
    payload = {
        "kind": "t5",
        "data": {
            "display_name": "python",
            "display_name_prefixed": "r/python",
            "title": "Python",
            "url": "/r/python/",
            "public_description": "news about Python",
            "description": "long description",
            "subscribers": 1_500_000,
            "active_user_count": 1200,
            "created_utc": 1_200_000_000,
            "over18": False,
            "subreddit_type": "public",
            "submission_type": "any",
            "icon_img": "https://styles.redditmedia.com/icon.png?x=1&amp;y=2",
            "allow_images": True,
            "allow_videos": True,
            "wiki_enabled": True,
            "spoilers_enabled": True,
        },
    }

    def factory(url, kwargs):
        seen.update(url=url, params=kwargs.get("params"), headers=kwargs.get("headers"))
        return FakeResponse(_json=payload)

    patch_get(reddit, factory)
    out = reddit.subreddit("https://www.reddit.com/r/python/")
    assert seen["url"] == "https://www.reddit.com/r/python/about.json"
    assert seen["params"]["raw_json"] == 1
    assert "social-cli" in seen["headers"]["User-Agent"]
    assert out["display_name_prefixed"] == "r/python"
    assert out["url"] == "https://www.reddit.com/r/python/"
    assert out["subscribers"] == 1_500_000
    assert out["icon_img"] == "https://styles.redditmedia.com/icon.png?x=1&y=2"
    assert out["allow_images"] is True


def test_posts_extracts_rich_media_and_gallery(patch_get):
    seen = {}
    video_post = _post(
        preview={
            "images": [
                {
                    "id": "preview1",
                    "source": {
                        "url": "https://preview.redd.it/a.jpg?width=1080&amp;format=pjpg",
                        "width": 1080,
                        "height": 720,
                    },
                    "resolutions": [
                        {
                            "url": "https://preview.redd.it/a.jpg?width=320&amp;format=pjpg",
                            "width": 320,
                            "height": 213,
                        }
                    ],
                }
            ]
        },
        secure_media={
            "reddit_video": {
                "fallback_url": "https://v.redd.it/abc/DASH_720.mp4?source=fallback",
                "hls_url": "https://v.redd.it/abc/HLSPlaylist.m3u8",
                "duration": 12,
                "width": 1280,
                "height": 720,
                "is_gif": False,
                "has_audio": True,
            }
        },
        is_video=True,
    )
    gallery_post = _post(
        id="gallery1",
        name="t3_gallery1",
        title="Gallery",
        gallery_data={
            "items": [
                {"media_id": "img1", "caption": "one"},
                {"media_id": "img2", "outbound_url": "https://example.com"},
            ]
        },
        media_metadata={
            "img1": {
                "e": "Image",
                "status": "valid",
                "s": {"u": "https://i.redd.it/1.jpg?x=1&amp;y=2", "x": 640, "y": 480},
                "p": [{"u": "https://preview.redd.it/1.jpg?width=320", "x": 320, "y": 240}],
            },
            "img2": {
                "e": "Image",
                "status": "valid",
                "s": {"u": "https://i.redd.it/2.jpg", "x": 800, "y": 600},
            },
        },
    )

    def factory(url, kwargs):
        seen.update(url=url, params=kwargs.get("params"))
        return FakeResponse(_json=_listing([video_post, gallery_post]))

    patch_get(reddit, factory)
    out = reddit.posts("r/python", sort="top", time="month", limit=50)
    assert seen["url"] == "https://www.reddit.com/r/python/top.json"
    assert seen["params"]["t"] == "month"
    assert seen["params"]["limit"] == 50
    assert out["count"] == 2
    first = out["posts"][0]
    assert first["permalink"] == "https://www.reddit.com/r/python/comments/abc123/a_useful_reddit_post/"
    assert first["media"]["type"] == "reddit_video"
    assert first["media"]["video"]["fallback_url"].endswith("DASH_720.mp4?source=fallback")
    assert first["media"]["preview_images"][0]["source"]["url"].endswith("format=pjpg")
    second = out["posts"][1]
    assert second["media"]["type"] == "gallery"
    assert second["media"]["gallery"][0]["caption"] == "one"
    assert second["media"]["gallery"][0]["source"]["url"] == "https://i.redd.it/1.jpg?x=1&y=2"
    assert "https://i.redd.it/2.jpg" in second["media"]["images"]


def test_post_accepts_comments_url_and_parses_nested_comments(patch_get):
    seen = {}
    reply = {
        "kind": "t1",
        "data": {
            "id": "reply1",
            "name": "t1_reply1",
            "parent_id": "t1_comment1",
            "link_id": "t3_abc123",
            "author": "carol",
            "body": "nested reply",
            "body_html": "&lt;div class=\"md\"&gt;reply&lt;/div&gt;",
            "created_utc": 1_772_000_010.0,
            "score": 3,
            "depth": 1,
            "permalink": "/r/python/comments/abc123/post/comment1/reply1/",
            "is_submitter": False,
            "replies": "",
        },
    }
    comment = {
        "kind": "t1",
        "data": {
            "id": "comment1",
            "name": "t1_comment1",
            "parent_id": "t3_abc123",
            "link_id": "t3_abc123",
            "author": "bob",
            "body": "top comment",
            "created_utc": 1_772_000_005.0,
            "score": 10,
            "depth": 0,
            "permalink": "/r/python/comments/abc123/post/comment1/",
            "is_submitter": True,
            "replies": _listing([reply], after=None),
        },
    }
    more = {
        "kind": "more",
        "data": {
            "id": "more1",
            "name": "t1_more1",
            "parent_id": "t3_abc123",
            "count": 5,
            "children": ["missing1", "missing2"],
        },
    }

    def factory(url, kwargs):
        seen.update(url=url, params=kwargs.get("params"))
        return FakeResponse(_json=[_listing([_post()]), _listing([comment, more], after=None)])

    patch_get(reddit, factory)
    out = reddit.post(
        "https://www.reddit.com/r/python/comments/abc123/a_useful_reddit_post/",
        sort="top",
        limit=100,
        depth=3,
    )
    assert seen["url"] == "https://www.reddit.com/comments/abc123.json"
    assert seen["params"]["sort"] == "top"
    assert seen["params"]["depth"] == 3
    assert out["post"]["id"] == "abc123"
    assert out["comment_count"] == 2
    assert out["comments"][0]["body"] == "top comment"
    assert out["comments"][0]["is_submitter"] is True
    assert out["comments"][0]["reply_count"] == 1
    assert out["comments"][0]["replies"][0]["body_html"] == '<div class="md">reply</div>'
    assert out["comments"][1]["kind"] == "more"
    assert out["comments"][1]["children"] == ["missing1", "missing2"]


def test_user_profile_posts_and_comments(patch_get):
    responses = {
        "https://www.reddit.com/user/spez/about.json": {
            "kind": "t2",
            "data": {
                "name": "spez",
                "id": "1",
                "created_utc": 1_100_000_000,
                "link_karma": 100,
                "comment_karma": 200,
                "total_karma": 300,
                "is_employee": True,
                "is_mod": True,
                "verified": True,
                "icon_img": "https://styles.redditmedia.com/avatar.png?x=1&amp;y=2",
                "subreddit": {
                    "title": "spez profile",
                    "public_description": "profile text",
                    "display_name_prefixed": "u/spez",
                    "url": "/user/spez/",
                    "subscribers": 10,
                },
            },
        },
        "https://www.reddit.com/user/spez/submitted.json": _listing([_post(author="spez")]),
        "https://www.reddit.com/user/spez/comments.json": _listing(
            [
                {
                    "kind": "t1",
                    "data": {
                        "id": "c1",
                        "name": "t1_c1",
                        "parent_id": "t3_p1",
                        "link_id": "t3_p1",
                        "author": "spez",
                        "subreddit": "announcements",
                        "body": "comment body",
                        "score": 1,
                        "link_title": "Announcement",
                        "link_permalink": "/r/announcements/comments/p1/title/",
                        "replies": "",
                    },
                }
            ]
        ),
    }

    def factory(url, kwargs):
        return FakeResponse(_json=responses[url])

    patch_get(reddit, factory)
    profile = reddit.user("https://www.reddit.com/user/spez/")
    assert profile["username"] == "spez"
    assert profile["total_karma"] == 300
    assert profile["icon_img"] == "https://styles.redditmedia.com/avatar.png?x=1&y=2"
    assert profile["profile"]["url"] == "https://www.reddit.com/user/spez/"

    submitted = reddit.user_posts("u/spez", sort="new", limit=10)
    assert submitted["count"] == 1
    assert submitted["posts"][0]["author"] == "spez"

    comments = reddit.user_comments("spez", sort="top", time="year")
    assert comments["time"] == "year"
    assert comments["comments"][0]["link_title"] == "Announcement"
    assert (
        comments["comments"][0]["link_permalink"]
        == "https://www.reddit.com/r/announcements/comments/p1/title/"
    )


def test_rules_and_scoped_search(patch_get):
    seen = []

    def factory(url, kwargs):
        seen.append((url, kwargs.get("params")))
        if url.endswith("/about/rules.json"):
            return FakeResponse(
                _json={
                    "rules": [
                        {
                            "short_name": "Be civil",
                            "description": "No personal attacks.",
                            "kind": "all",
                            "violation_reason": "Incivility",
                            "created_utc": 1,
                            "priority": 0,
                        }
                    ],
                    "site_rules": ["Remember the human"],
                }
            )
        return FakeResponse(_json=_listing([_post(id="search1", name="t3_search1")]))

    patch_get(reddit, factory)
    rules = reddit.rules("python")
    assert rules["rules"][0]["short_name"] == "Be civil"
    assert rules["site_rules"] == ["Remember the human"]

    results = reddit.search(
        "type hints", subreddit="/r/python/", sort="new", time="year", limit=5
    )
    assert results["subreddit"] == "python"
    assert results["posts"][0]["id"] == "search1"
    assert seen[-1][0] == "https://www.reddit.com/r/python/search.json"
    assert seen[-1][1]["restrict_sr"] == 1
    assert seen[-1][1]["q"] == "type hints"
    assert seen[-1][1]["sort"] == "new"
    assert seen[-1][1]["t"] == "year"


def test_invalid_sort_raises_clear_error():
    with pytest.raises(ValueError, match="Unsupported subreddit sort"):
        reddit.posts("python", sort="best")


def test_reddit_403_carries_cli_hint(monkeypatch):
    from social_cli import main
    from social_cli.http import FetchError
    from typer.testing import CliRunner

    def blocked(url, **kw):
        raise FetchError(url, 403, "<html>blocked</html>")

    monkeypatch.setattr(reddit, "get", blocked)
    with pytest.raises(FetchError) as excinfo:
        reddit.subreddit("python")
    assert "OAuth" in excinfo.value.hint

    result = CliRunner().invoke(main.app, ["reddit", "subreddit", "python"])
    assert result.exit_code == 2
    assert "HTTP 403" in result.stderr
    assert "OAuth" in result.stderr
