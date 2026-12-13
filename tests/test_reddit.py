"""Tests for Reddit embed-page parsing."""

from __future__ import annotations

import json as jsonlib
from html import escape

import pytest

from social_cli import reddit
from social_cli.http import FetchError
from tests.conftest import FakeResponse

PERMALINK = "https://www.reddit.com/r/Python/comments/abc123/a_title/"


def _attr(data: dict) -> str:
    return escape(jsonlib.dumps(data), quote=True)


def _score(n: int) -> str:
    return f'<a data-testid="upvote"><faceplate-number number="{n}"></faceplate-number></a>'


def _header(author: str = "alice") -> str:
    return (
        f'<a href="https://www.reddit.com/user/{author}/?utm=1"><img src="x"></a>'
        f'<a href="https://www.reddit.com/user/{author}/?utm=1">{author}</a>'
        '<faceplate-timeago ts="2026-12-13T10:00:00+0000"></faceplate-timeago>'
    )


def _feed_entry(post_id: str, body: str = "", **meta) -> str:
    link = PERMALINK.replace("abc123", post_id)
    data = {"id": f"t3_{post_id}", "url": link, "type": "text", "nsfw": False, **meta}
    return (
        f'<div id="embed-feed-post-t3_{post_id}" data-postdata="{_attr(data)}">{_header()}'
        f'<a data-testid="post-title" href="{link}?utm=1"> Title {post_id} </a>'
        f"{body}{_score(23)}</div>"
    )


def _page(body: str, screenview: dict) -> str:
    return (
        f'<html><body><shreddit-screenview-data data="{_attr(screenview)}">'
        f"</shreddit-screenview-data>{body}</body></html>"
    )


def _feed_page(*entries: str) -> str:
    header = (
        '<a data-testid="subreddit-icon"><img src="https://styles.redditmedia.com/i.png"></a>'
        '<a data-testid="subreddit-name"> Python </a>'
        '<a data-testid="subscribers-count"><faceplate-number number="84676"></faceplate-number></a>'
        '<a data-testid="active-count"><faceplate-number number="682"></faceplate-number></a>'
    )
    screenview = {"subreddit": {"id": "t5_2qh0y", "name": "python", "nsfw": False}}
    return _page(header + "".join(entries), screenview)


def _single_page(media: str = "", *, url: str = PERMALINK, kind: str = "text") -> str:
    body = (
        f'<div id="embed-container">{_header()}'
        f'<a id="embed-title" href="{PERMALINK}?utm=1"><h1>A title</h1></a>'
        f"{media}{_score(216186)}"
        '<a data-testid="cta"><span>View 22,712 comments</span></a></div>'
    )
    return _page(body, {"post": {"id": "t3_abc123", "url": url, "type": kind, "nsfw": False}})


def _serve(patch_get, page: str) -> list[str]:
    seen: list[str] = []

    def factory(url, kwargs):
        seen.append(url)
        return FakeResponse(text=page)

    patch_get(reddit, factory)
    return seen


def test_subreddit_reads_embed_header(patch_get):
    seen = _serve(patch_get, _feed_page())
    out = reddit.subreddit("https://www.reddit.com/r/python/")
    assert seen == ["https://embed.reddit.com/r/python/"]
    assert out["display_name_prefixed"] == "r/Python"
    assert out["weekly_visitors"] == 84676
    assert out["weekly_contributions"] == 682
    assert out["icon_img"] == "https://styles.redditmedia.com/i.png"


def test_posts_parses_feed_skips_ads_and_applies_limit(patch_get):
    body = (
        '<div id="t3_a1-post-rtjson-content"><p>\n First\n line </p>'
        '<ul><li><p><a href="https://example.com">link</a></p></li></ul></div>'
    )
    page = _feed_page(
        _feed_entry("a1", body),
        _feed_entry("ad", promoted=True),
        _feed_entry("a2"),
        _feed_entry("a3"),
    )
    _serve(patch_get, page)
    out = reddit.posts("python", limit=2)
    assert [p["id"] for p in out["posts"]] == ["a1", "a2"]
    first = out["posts"][0]
    assert first["title"] == "Title a1"
    assert first["author"] == "alice"
    assert first["score"] == 23
    assert first["subreddit"] == "Python"
    assert first["body"] == "First line\n\n- link"
    assert first["links"] == ["https://example.com"]


def test_post_bare_id_and_link_post(patch_get):
    seen = _serve(patch_get, _single_page(url="https://example.com/news", kind="link"))
    out = reddit.post("t3_abc123")
    assert seen == ["https://embed.reddit.com/r/reddit/comments/abc123/"]
    assert out["title"] == "A title"
    assert out["permalink"] == PERMALINK
    assert out["url"] == "https://example.com/news"
    assert out["subreddit"] == "Python"
    assert out["score"] == 216186
    assert out["num_comments"] == 22712


def test_post_url_images_collapse_to_largest(patch_get):
    media = (
        '<img src="https://preview.redd.it/a.jpg?width=640" srcset="'
        'https://preview.redd.it/a.jpg?width=640 640w, https://preview.redd.it/a.jpg?width=1080 1080w">'
        '<img src="https://preview.redd.it/a.jpg?width=320">'
        '<img src="https://styles.redditmedia.com/avatar.png">'
    )
    seen = _serve(patch_get, _single_page(media))
    out = reddit.post(PERMALINK)
    assert seen == ["https://embed.reddit.com/r/Python/comments/abc123/"]
    assert out["images"] == ["https://preview.redd.it/a.jpg?width=1080"]


def test_post_video_picks_highest_bitrate(patch_get):
    packaged = {
        "playbackMp4s": {
            "duration": 82,
            "permutations": [
                {"source": {"url": "https://v/low.mp4", "bitrateBps": 1}},
                {"source": {"url": "https://v/high.mp4", "bitrateBps": 9}},
            ],
        }
    }
    media = (
        f'<shreddit-player src="https://v/hls.m3u8" poster="https://v/p.jpg" '
        f'packaged-media-json="{_attr(packaged)}"></shreddit-player>'
    )
    _serve(patch_get, _single_page(media))
    video = reddit.post("abc123")["video"]
    assert video["mp4_url"] == "https://v/high.mp4"
    assert video["hls_url"] == "https://v/hls.m3u8"
    assert video["duration"] == 82
    assert len(video["variants"]) == 2


@pytest.mark.parametrize(
    "call", [lambda: reddit.subreddit("nope"), lambda: reddit.post("nope")]
)
def test_unsupported_page_raises(patch_get, call):
    _serve(patch_get, "<html><body>Not supported community</body></html>")
    with pytest.raises(RuntimeError, match="not found or cannot be embedded"):
        call()


@pytest.mark.parametrize("bad", ["", "a/b", "r/../x", "py?x=1"])
def test_invalid_subreddit_is_rejected(bad):
    with pytest.raises(ValueError):
        reddit.subreddit(bad)


def test_rate_limit_carries_cli_hint(monkeypatch):
    from typer.testing import CliRunner

    from social_cli import main

    def limited(url, **kw):
        raise FetchError(url, 429, "")

    monkeypatch.setattr(reddit, "get", limited)
    result = CliRunner().invoke(main.app, ["reddit", "subreddit", "python"])
    assert result.exit_code == 2
    assert "HTTP 429" in result.stderr
    assert "rate-limited" in result.stderr
