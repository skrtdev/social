"""Tests for Instagram profile + post parsing."""

from __future__ import annotations

import json as jsonlib

import pytest

from social_cli import instagram
from social_cli.http import FetchError
from tests.conftest import FakeResponse


def _profile_payload() -> dict:
    return {
        "data": {
            "user": {
                "username": "instagram",
                "full_name": "Instagram",
                "id": "25025320",
                "is_private": False,
                "is_verified": True,
                "biography": "bio",
                "external_url": "https://help.instagram.com/",
                "edge_followed_by": {"count": 685_000_000},
                "edge_follow": {"count": 198},
                "edge_owner_to_timeline_media": {
                    "count": 8000,
                    "edges": [
                        {
                            "node": {
                                "__typename": "GraphImage",
                                "shortcode": "ABC123",
                                "taken_at_timestamp": 1779307307,
                                "edge_liked_by": {"count": 50000},
                                "edge_media_to_comment": {"count": 900},
                                "edge_media_to_caption": {
                                    "edges": [{"node": {"text": "hello!"}}]
                                },
                                "is_video": False,
                                "display_url": "https://img/ABC.jpg",
                                "thumbnail_src": "https://img/ABC_thumb.jpg",
                                "dimensions": {"width": 1080, "height": 1080},
                                "accessibility_caption": "a photo of a cat",
                                "thumbnail_resources": [
                                    {"src": "https://img/ABC_150.jpg", "config_width": 150},
                                    {"src": "https://img/ABC_240.jpg", "config_width": 240},
                                ],
                            }
                        },
                        {
                            "node": {
                                "__typename": "GraphVideo",
                                "shortcode": "DEF456",
                                "taken_at_timestamp": 1779217102,
                                "edge_liked_by": {"count": 100},
                                "edge_media_to_comment": {"count": 5},
                                "edge_media_to_caption": {"edges": []},
                                "is_video": True,
                                "display_url": "https://img/DEF.jpg",
                                "video_url": "https://v/DEF.mp4",
                                "video_view_count": 7777,
                                "dimensions": {"width": 1080, "height": 1920},
                                "product_type": "clips",
                            }
                        },
                        {
                            "node": {
                                "__typename": "GraphSidecar",
                                "shortcode": "GHI789",
                                "taken_at_timestamp": 1779100000,
                                "edge_liked_by": {"count": 10},
                                "edge_media_to_comment": {"count": 1},
                                "edge_media_to_caption": {
                                    "edges": [{"node": {"text": "carousel"}}]
                                },
                                "is_video": False,
                                "display_url": "https://img/GHI_cover.jpg",
                                "edge_sidecar_to_children": {
                                    "edges": [
                                        {
                                            "node": {
                                                "id": "1",
                                                "is_video": False,
                                                "display_url": "https://img/GHI_1.jpg",
                                                "dimensions": {"width": 1, "height": 1},
                                            }
                                        },
                                        {
                                            "node": {
                                                "id": "2",
                                                "is_video": True,
                                                "display_url": "https://img/GHI_2.jpg",
                                                "video_url": "https://v/GHI_2.mp4",
                                                "dimensions": {"width": 1, "height": 1},
                                            }
                                        },
                                    ]
                                },
                            }
                        },
                    ],
                },
                "profile_pic_url_hd": "https://img/hd.jpg",
                "profile_pic_url": "https://img/sd.jpg",
                "category_name": None,
            }
        }
    }


def test_profile_parses_counts_and_recent_posts(patch_get):
    patch_get(instagram, lambda url, kwargs: FakeResponse(_json=_profile_payload()))
    out = instagram.profile("@instagram")
    assert out["username"] == "instagram"
    assert out["followers"] == 685_000_000
    assert out["following"] == 198
    assert out["is_verified"] is True
    assert out["profile_pic"] == "https://img/hd.jpg"
    assert len(out["recent_posts"]) == 3
    p0, p1, p2 = out["recent_posts"]
    # Photo post
    assert p0["shortcode"] == "ABC123"
    assert p0["caption"] == "hello!"
    assert p0["display_url"] == "https://img/ABC.jpg"
    assert p0["accessibility_caption"] == "a photo of a cat"
    assert len(p0["thumbnail_variants"]) == 2
    assert p0["dimensions"] == {"width": 1080, "height": 1080}
    assert p0["children"] == []
    # Video / reel
    assert p1["caption"] is None
    assert p1["video_url"] == "https://v/DEF.mp4"
    assert p1["video_view_count"] == 7777
    assert p1["product_type"] == "clips"
    # Carousel
    assert p2["type"] == "GraphSidecar"
    assert len(p2["children"]) == 2
    assert p2["children"][0]["display_url"] == "https://img/GHI_1.jpg"
    assert p2["children"][1]["video_url"] == "https://v/GHI_2.mp4"


def test_profile_sends_app_id_header(patch_get):
    seen = {}

    def factory(url, kwargs):
        seen["headers"] = kwargs.get("headers") or {}
        seen["params"] = kwargs.get("params") or {}
        return FakeResponse(_json=_profile_payload())

    patch_get(instagram, factory)
    instagram.profile("instagram")
    assert seen["headers"].get("X-IG-App-ID") == "936619743392459"
    assert seen["params"].get("username") == "instagram"


def test_profile_raises_on_missing_user(patch_get):
    patch_get(instagram, lambda url, kwargs: FakeResponse(_json={"data": {}}))
    with pytest.raises(RuntimeError, match="No profile data"):
        instagram.profile("ghost")


def test_profile_uses_public_page_on_api_404(patch_get):
    def factory(url, kwargs):
        if url == instagram.WEB_PROFILE:
            raise FetchError(url, 404)
        if url == "https://www.instagram.com/student.club/embed/":
            raise FetchError(url, 404)
        assert url == "https://www.instagram.com/student.club/"
        return FakeResponse(text=(
            '<head><meta property="og:type" content="profile">'
            '<meta property="og:title" content="Student &amp; Club (&#064;student.club) • Instagram">'
            '<meta property="og:image" content="https://img/club.jpg">'
            '<meta property="og:description" content="13K Followers, 1,482 Following, 1 Post - See Instagram photos">'
            '<meta content="13K Followers, 1,482 Following, 1 Post - Student &amp; Club '
            '(@student.club) on Instagram: &quot;One &amp; two\n100 followers!&quot;" name="description">'
            '</head><script>{"page_id":"profilePage_123"}</script>'
        ))

    patch_get(instagram, factory)
    out = instagram.profile("@student.club")
    assert out["username"] == "student.club"
    assert out["full_name"] == "Student & Club"
    assert out["id"] == "123"
    assert out["biography"] == "One & two\n100 followers!"
    assert out["followers"] == 13_000
    assert out["following"] == 1_482
    assert out["posts"] == 1
    assert out["count_labels"]["followers"] == "13K"
    assert out["profile_pic"] == "https://img/club.jpg"
    assert out["recent_posts"] == []
    assert out["is_private"] is None
    assert out["is_verified"] is None
    assert out["source"] == "og"


@pytest.mark.parametrize("api_body", ['{"data":null}', "<html></html>"])
def test_profile_metadata_only_does_not_invent_bio_or_counts(patch_get, api_body):
    def factory(url, kwargs):
        if url == instagram.WEB_PROFILE:
            return FakeResponse(text=api_body)
        return FakeResponse(text=(
            '<meta property="og:title" content="Club (@club) • Instagram">'
            '<meta property="og:description" content="1.2M Followers, 0 Posts - See Instagram photos">'
        ))

    patch_get(instagram, factory)
    out = instagram.profile("club")
    assert out["biography"] is None
    assert out["followers"] == 1_200_000
    assert out["following"] is None
    assert out["posts"] == 0


@pytest.mark.parametrize("title", ["Log in • Instagram", "Different (@other) • Instagram"])
def test_profile_rejects_unrelated_page(patch_get, title):
    patch_get(instagram, lambda url, kwargs: FakeResponse(
        text=f'<meta property="og:title" content="{title}">'
    ))
    with pytest.raises(RuntimeError, match="No profile data"):
        instagram.profile("club")


@pytest.mark.parametrize("status", [403, 429])
def test_profile_respects_http_access_errors(patch_get, status):
    def factory(url, kwargs):
        assert url == instagram.WEB_PROFILE
        raise FetchError(url, status)

    patch_get(instagram, factory)
    with pytest.raises(FetchError):
        instagram.profile("club")


def _post_html(ld_obj) -> str:
    return (
        "<html><body>"
        f'<script type="application/ld+json" data-sjs>{jsonlib.dumps(ld_obj)}</script>'
        "</body></html>"
    )


def test_post_parses_ld_json(patch_get):
    ld = {
        "url": "https://www.instagram.com/p/ABC123/",
        "articleBody": "caption text",
        "uploadDate": "2026-03-01T12:00:00+00:00",
        "interactionStatistic": [
            {"interactionType": "https://schema.org/LikeAction", "userInteractionCount": 1234},
            {"interactionType": "https://schema.org/CommentAction", "userInteractionCount": 56},
        ],
        "author": {
            "alternateName": "@alice",
            "name": "Alice",
            "url": "https://www.instagram.com/alice/",
        },
        "image": [{"url": "https://img/1.jpg"}, {"url": "https://img/2.jpg"}],
    }
    patch_get(instagram, lambda url, kwargs: FakeResponse(text=_post_html(ld)))
    out = instagram.post("https://www.instagram.com/p/ABC123/")
    assert out["source"] == "ld+json"
    assert out["shortcode"] == "ABC123"
    assert out["caption"] == "caption text"
    assert out["likes"] == 1234
    assert out["comments"] == 56
    assert out["author"]["username"] == "alice"
    assert out["images"] == ["https://img/1.jpg", "https://img/2.jpg"]
    assert out["videos"] == []
    assert out["is_carousel"] is True
    assert out["media"] == ["https://img/1.jpg", "https://img/2.jpg"]


def test_post_ld_json_with_video_and_carousel(patch_get):
    ld = {
        "url": "https://www.instagram.com/p/XYZ/",
        "articleBody": "mixed media post",
        "interactionStatistic": [],
        "author": {"alternateName": "@u", "name": "U"},
        "image": [{"url": "https://img/cover.jpg"}],
        "video": [
            {
                "contentUrl": "https://v/clip.mp4",
                "thumbnailUrl": "https://img/clip_thumb.jpg",
                "duration": "PT0M30S",
                "width": 1280,
                "height": 720,
            }
        ],
    }
    patch_get(instagram, lambda url, kwargs: FakeResponse(text=_post_html(ld)))
    out = instagram.post("XYZ")
    assert out["is_carousel"] is True
    assert out["images"] == ["https://img/cover.jpg"]
    assert out["videos"][0]["url"] == "https://v/clip.mp4"
    assert out["videos"][0]["thumbnail"] == "https://img/clip_thumb.jpg"
    assert out["videos"][0]["duration"] == "PT0M30S"
    assert "https://v/clip.mp4" in out["media"]


def test_post_ld_json_single_video_object(patch_get):
    """video can be a single dict instead of a list."""
    ld = {
        "url": "https://www.instagram.com/p/V/",
        "articleBody": "",
        "interactionStatistic": [],
        "author": {},
        "image": [],
        "video": {"contentUrl": "https://v/solo.mp4"},
    }
    patch_get(instagram, lambda url, kwargs: FakeResponse(text=_post_html(ld)))
    out = instagram.post("V")
    assert out["videos"][0]["url"] == "https://v/solo.mp4"
    assert out["is_carousel"] is False


def test_post_accepts_bare_shortcode(patch_get):
    seen = {}

    def factory(url, kwargs):
        seen["url"] = url
        return FakeResponse(text=_post_html({"url": "x", "image": []}))

    patch_get(instagram, factory)
    instagram.post("ABC123")
    assert "/p/ABC123/" in seen["url"]


def test_post_handles_list_ld_json(patch_get):
    ld_list = [{"url": "https://www.instagram.com/p/X/", "articleBody": "from list"}]
    patch_get(instagram, lambda url, kwargs: FakeResponse(text=_post_html(ld_list)))
    out = instagram.post("X")
    assert out["caption"] == "from list"


def test_post_raises_when_no_structured_data(patch_get):
    patch_get(instagram, lambda url, kwargs: FakeResponse(text="<html></html>"))
    with pytest.raises(RuntimeError, match="post data"):
        instagram.post("ABC123")


def test_post_falls_back_to_og_metadata(patch_get):
    """When LD+JSON is absent (current IG behavior), parse OG meta tags."""
    html = (
        "<html><head>"
        '<meta property="og:url" content="https://www.instagram.com/p/ZZZ/">'
        '<meta property="og:title" content="Alice on Instagram: hello world">'
        '<meta property="og:description" content="123 likes, 4 comments - alice on March 1, 2026">'
        '<meta property="og:image" content="https://img/zzz.jpg">'
        "</head></html>"
    )
    patch_get(instagram, lambda url, kwargs: FakeResponse(text=html))
    out = instagram.post("ZZZ")
    assert out["source"] == "og"
    assert out["shortcode"] == "ZZZ"
    assert out["likes"] == "123"
    assert out["comments"] == "4"
    assert "hello world" in (out["caption"] or "")
    assert out["author"]["username"] == "Alice"
    assert out["media"] == ["https://img/zzz.jpg"]


def _embed_page(username, owner_id=123):
    caption = 'Ciao "SUD" 🎓\nNext line'
    media = {
        "__typename": "GraphImage", "shortcode": "AbC_123",
        "edge_media_to_caption": {"edges": [{"node": {"text": caption}}]},
        "edge_liked_by": {"count": 54}, "display_url": "https://img/cover.jpg",
        "display_resources": [{"src": "https://img/small.jpg", "config_width": 150}],
    }
    context = {
        "type": "Profile", "username": username, "owner_id": owner_id, "is_verified": False,
        "graphql_media": [{"shortcode_media": media}, None, {"shortcode_media": None}],
    }
    data = {"isProfileEmbed": True, "contextJSON": jsonlib.dumps({"context": context})}
    return f"<script>handle({jsonlib.dumps(data)});</script>"


def test_profile_link_uses_public_embed_when_grid_missing(patch_get):
    from typer.testing import CliRunner
    from social_cli import main

    url = "https://www.instagram.com/associazione.sud/"
    calls = []

    def factory(endpoint, kwargs):
        calls.append(endpoint)
        if endpoint == url:
            assert "X-IG-App-ID" not in kwargs["headers"]
            return FakeResponse(text=(
                '<meta property="og:title" content="SUD (@associazione.sud) • Instagram">'
                '<meta property="og:description" content="5,261 Followers, 1,497 Following, 569 Posts">'
                '<script>{"page_id":"profilePage_123"}</script>'
            ))
        assert endpoint == url + "embed/"
        return FakeResponse(text=_embed_page("associazione.sud"))

    patch_get(instagram, factory)
    result = CliRunner().invoke(main.app, ["instagram", "profile", url + "?igsh=abc#top", "-j"])
    assert result.exit_code == 0, result.output
    assert calls == [url, url + "embed/"]
    data = jsonlib.loads(result.stdout)
    assert data["username"] == "associazione.sud"
    assert data["posts"] == 569
    assert data["source"] == "og+embed"
    assert data["is_verified"] is False
    post, = data["recent_posts"]
    assert post["url"] == "https://www.instagram.com/p/AbC_123/"
    assert post["caption"] == 'Ciao "SUD" 🎓\nNext line'
    assert post["likes"] == 54
    assert post["thumbnail_variants"][0]["config_width"] == 150


@pytest.mark.parametrize("value", [
    "https://www.instagram.com/p/ABC/", "https://www.instagram.com/reel/XYZ/",
    "https://example.com/club/", "", "..",
])
def test_bad_profile_links_rejected_before_fetch(value, patch_get):
    patch_get(instagram, lambda *args: pytest.fail("unexpected request"))
    with pytest.raises(ValueError):
        instagram.profile(value)


@pytest.mark.parametrize("embed, expected", [
    (_embed_page("instagram", 25025320), 1),
    (_embed_page("wrong", 25025320), 0),
    (_embed_page("instagram", 42), 0),
    ('<script>{"contextJSON":"oops"}</script>', 0),
])
def test_api_empty_feed_only_accepts_matching_embed(patch_get, embed, expected):
    payload = _profile_payload()
    payload["data"]["user"]["edge_owner_to_timeline_media"]["edges"] = []

    def factory(url, kwargs):
        if url == instagram.WEB_PROFILE:
            return FakeResponse(_json=payload)
        assert url == "https://www.instagram.com/instagram/embed/"
        return FakeResponse(text=embed)

    patch_get(instagram, factory)
    data = instagram.profile("@instagram")
    assert data["biography"] == "bio" and data["is_verified"] is True
    assert len(data["recent_posts"]) == expected


@pytest.mark.parametrize("private,total", [(True, 10), (False, 0)])
def test_private_and_empty_feeds_skip_embed(patch_get, private, total):
    payload = _profile_payload()
    user = payload["data"]["user"]
    user.update(is_private=private, edge_owner_to_timeline_media={"edges": [], "count": total})

    def factory(url, kwargs):
        assert url == instagram.WEB_PROFILE
        return FakeResponse(_json=payload)

    patch_get(instagram, factory)
    assert instagram.profile("@instagram")["recent_posts"] == []


def _grid_page(private=False):
    account = {
        "pk": "123", "username": "club", "is_private": private,
        "follower_count": 13456, "bio_links": [{"url": "https://example.com/club"}],
    }
    pinned = {"media_type": 2, "code": "pin", "display_uri": "https://img/pin.jpg"}
    joint = {
        "media_type": 1, "code": "AbC_123", "user": {"username": "collaborator"},
        "display_uri": "https://img/joint.jpg", "caption": {"text": "In the grid"},
    }
    grid = {
        "pk": "123",
        "polaris_ordered_timeline_connection": {
            "edges": [{"node": n} for n in (pinned, joint, pinned)]
        },
    }
    other = {
        "pk": "456", "polaris_ordered_timeline_connection": {"edges": [{"node": {"code": "wrong"}}]},
    }
    return (
        '<meta property="og:title" content="Club (@club) • Instagram">'
        '<meta property="og:description" content="13K Followers, 17 Posts">'
        + "".join(
            '<script type="application/json" data-sjs>'
            + jsonlib.dumps({"data": {"xig_user_by_username": user}})
            + "</script>" for user in [other, grid, account]
        )
    )


def test_raw_grid_matches_account_preserves_order_and_enriches_by_code(patch_get):
    def factory(url, kwargs):
        if url == "https://www.instagram.com/club/":
            assert kwargs["headers"]["Accept"] == "text/html"
            assert "X-IG-App-ID" not in kwargs["headers"]
            return FakeResponse(text=_grid_page())
        assert url == "https://www.instagram.com/club/embed/"
        return FakeResponse(text=_embed_page("club"))

    patch_get(instagram, factory)
    data = instagram.profile("instagram.com/club/")
    assert data["id"] == "123" and data["source"] == "profile+embed"
    assert data["followers"] == 13456 and data["count_labels"]["followers"] == "13K"
    assert data["external_url"] == "https://example.com/club"
    assert [p["shortcode"] for p in data["recent_posts"]] == ["pin", "AbC_123"]
    pinned, joint = data["recent_posts"]
    assert pinned["is_video"] and pinned["likes"] is None
    assert joint["caption"] == "In the grid" and joint["author"] == "collaborator"
    assert joint["likes"] == 54 and joint["display_url"] == "https://img/joint.jpg"


def test_public_grid_still_works_without_embed(patch_get):
    def factory(url, kwargs):
        if url.endswith("/embed/"):
            raise FetchError(url, 404)
        return FakeResponse(text=_grid_page())

    patch_get(instagram, factory)
    data = instagram.profile("https://www.instagram.com/club/")
    assert data["source"] == "profile" and len(data["recent_posts"]) == 2


def test_private_profile_does_not_expose_grid(patch_get):
    def factory(url, kwargs):
        assert url == "https://www.instagram.com/club/"
        return FakeResponse(text=_grid_page(private=True))

    patch_get(instagram, factory)
    assert instagram.profile("https://www.instagram.com/club/")["recent_posts"] == []
