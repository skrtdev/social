"""Real-network smoke tests against live X, Instagram, Threads, Facebook, LinkedIn, Reddit, and TikTok endpoints.

Opt-in only. Run with:

    pytest -m network -v

These endpoints rate-limit and reshape often; transient HTTP errors are treated
as `skip` rather than `fail` so a flaky run does not break the suite. Hard
parsing errors still fail — those mean our code is out of date.
"""

from __future__ import annotations

import pytest

from social_cli import facebook, instagram, linkedin, reddit, threads, tiktok, x
from social_cli.http import FetchError

pytestmark = pytest.mark.network


def _skip_on_transient(err: Exception) -> None:
    """Skip on rate-limiting / blocks; re-raise real bugs."""
    if isinstance(err, FetchError) and err.status in {401, 403, 404, 429, 500, 502, 503, 999}:
        pytest.skip(f"upstream returned {err.status}; transient")
    raise err


# ---------------------------------------------------------------- X / Twitter


def test_x_profile_live():
    try:
        data = x.profile("X")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["username"].lower() == "x"
    assert isinstance(data["followers"], int)
    assert data["followers"] > 1_000_000
    assert data["id"]
    assert isinstance(data["recent_tweets"], list)


def test_x_tweet_live():
    """Tweet ID 20 is Jack's first-ever tweet — about as stable as it gets."""
    try:
        data = x.tweet("20")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["id"] == "20"
    assert "just setting up my twttr" in (data["text"] or "").lower()
    assert data["author"]["screen_name"].lower() == "jack"


# ---------------------------------------------------------------- Instagram


@pytest.fixture(scope="module")
def ig_profile_data():
    try:
        return instagram.profile("instagram")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)


def test_instagram_profile_live(ig_profile_data):
    assert ig_profile_data["username"] == "instagram"
    assert isinstance(ig_profile_data["followers"], int)
    assert ig_profile_data["followers"] > 100_000_000
    assert isinstance(ig_profile_data["recent_posts"], list)
    if ig_profile_data.get("source") == "og":
        assert ig_profile_data["count_labels"]["followers"]
        assert ig_profile_data["recent_posts"] == []
        assert ig_profile_data["is_verified"] is None
        return
    assert ig_profile_data["is_verified"] is True
    assert ig_profile_data["recent_posts"], "expected at least one recent post"
    # New: every recent post should carry a display_url, and at least one
    # post in the feed has either a video_url or carousel children.
    first = ig_profile_data["recent_posts"][0]
    assert first["display_url"].startswith("http")
    assert isinstance(first.get("thumbnail_variants"), list)
    has_rich_media = any(
        p.get("video_url") or p.get("children") for p in ig_profile_data["recent_posts"]
    )
    assert has_rich_media, "expected at least one video or carousel in @instagram's feed"


def test_instagram_profile_url_live():
    try:
        data = instagram.profile("https://www.instagram.com/associazione.sud/")
    except FetchError as exc:
        _skip_on_transient(exc)
    assert data["username"] == "associazione.sud"
    assert data["recent_posts"], "expected the public profile to expose recent posts"
    for post in data["recent_posts"]:
        assert post["url"] == f"https://www.instagram.com/p/{post['shortcode']}/"
        assert post["display_url"].startswith("https://")


def test_instagram_post_live(ig_profile_data):
    """Use a fresh shortcode discovered from the profile, so it can't rot."""
    posts = ig_profile_data["recent_posts"]
    shortcode = next((p["shortcode"] for p in posts if p.get("shortcode")), None)
    if not shortcode:
        pytest.skip("no shortcode in the recent_posts payload")
    try:
        data = instagram.post(shortcode)
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["shortcode"] == shortcode
    # IG may serve the post under /p/, /reel/, or /tv/ depending on media type.
    assert shortcode in data["url"]
    # Either LD+JSON (richer, int counts) or OG fallback (string counts).
    assert data["source"] in {"ld+json", "og"}
    assert "likes" in data and "comments" in data


# ---------------------------------------------------------------- Threads


def test_threads_profile_live():
    try:
        data = threads.profile("threads")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["username"] == "threads"
    assert data["is_verified"] is True
    assert isinstance(data["followers"], int)
    assert data["followers"] > 100_000
    assert isinstance(data["recent_threads"], list)


def test_threads_post_live():
    try:
        data = threads.post("https://www.threads.com/@threads/post/DCkkKl_OGb1")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["code"] == "DCkkKl_OGb1"
    assert (data["author"] or {}).get("username") == "threads"
    assert "soup season" in (data["text"] or "").lower()
    assert "like_count" in data and "reply_count" in data


# ---------------------------------------------------------------- Facebook


def test_facebook_profile_live():
    try:
        data = facebook.profile("zuck")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["username"] == "zuck"
    assert "Zuckerberg" in (data["name"] or "")
    assert (data["image"] or "").startswith("http")
    # New: grouped images list contains at least one entry whose url matches.
    assert isinstance(data["images"], list)
    assert any(img.get("url") == data["image"] for img in data["images"])


def test_facebook_post_live():
    """Use Facebook's own page — its URL is stable and serves OG metadata."""
    try:
        data = facebook.post("https://www.facebook.com/facebook")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert (data["url"] or "").startswith("https://www.facebook.com/")
    # Either a title or a description should be present on a public page.
    assert data["title"] or data["description"]


def test_facebook_photos_live():
    """facebook is a small public Page with a populated /photos grid."""
    try:
        data = facebook.photos("facebook")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["count"] >= 3, "expected at least 3 photos in the grid"
    first = data["photos"][0]
    assert first["fbid"].isdigit()
    assert first["url"].startswith("https://scontent")
    assert first["permalink"] == f"https://www.facebook.com/photo/?fbid={first['fbid']}"


def test_facebook_videos_live():
    try:
        data = facebook.videos("facebook")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    # If the page has any videos at all, we should pull at least one MP4 URL.
    if data["count"] == 0:
        pytest.skip("page has no videos right now")
    assert data["playable_urls"][0].startswith("https://")
    assert ".mp4" in data["playable_urls"][0]


def test_facebook_posts_live():
    try:
        data = facebook.posts("facebook")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    # Logged-out main page is thin — we just verify the structure and note.
    assert "logged-out" in data["note"]
    assert isinstance(data["posts"], list)


# ---------------------------------------------------------------- LinkedIn


def test_linkedin_company_live():
    try:
        data = linkedin.company("linkedin")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["slug"] == "linkedin"
    assert data["name"] or data["description"]
    assert (data["url"] or "").startswith("https://www.linkedin.com/company/")


def test_linkedin_jobs_live():
    try:
        data = linkedin.jobs("software engineer", location="United States", limit=1)
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    if data["count"] == 0:
        pytest.skip("LinkedIn returned no logged-out guest job cards")
    first = data["jobs"][0]
    assert first["id"]
    assert first["url"].startswith("https://www.linkedin.com/jobs/view/")
    assert first["title"] or first["company"]


def test_linkedin_company_jobs_live():
    try:
        data = linkedin.company_jobs("linkedin", limit=1)
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    if data["count"] == 0:
        pytest.skip("LinkedIn returned no logged-out company job cards")
    first = data["jobs"][0]
    assert data["slug"] == "linkedin"
    assert first["id"]
    assert first["url"].startswith("https://www.linkedin.com/jobs/view/")
    assert first["company"] or first["title"]


# ---------------------------------------------------------------- Reddit


@pytest.fixture(scope="module")
def reddit_posts_data():
    try:
        return reddit.posts("python", limit=5)
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)


def test_reddit_subreddit_live():
    try:
        data = reddit.subreddit("python")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["display_name"].lower() == "python"
    assert data["weekly_visitors"] > 0


def test_reddit_posts_live(reddit_posts_data):
    assert reddit_posts_data["count"] > 0
    first = reddit_posts_data["posts"][0]
    assert first["id"]
    assert first["title"]
    assert first["author"]
    assert first["permalink"].startswith("https://www.reddit.com/r/")


def test_reddit_post_live():
    try:
        data = reddit.post("z1c9z")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["author"] == "PresidentObama"
    assert data["subreddit"] == "IAmA"
    assert data["score"] > 100_000
    assert data["num_comments"] > 10_000
    assert "Barack Obama" in data["body"]


# ---------------------------------------------------------------- TikTok


@pytest.fixture(scope="module")
def tiktok_profile_data():
    try:
        return tiktok.profile("scout2015")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)


def test_tiktok_profile_live(tiktok_profile_data):
    assert tiktok_profile_data["username"] == "scout2015"
    assert "Scout" in (tiktok_profile_data["name"] or "")
    assert isinstance(tiktok_profile_data["recent_videos"], list)
    assert tiktok_profile_data.get("embed", {}).get("provider_name") == "TikTok"
    if tiktok_profile_data["source"] == "embed_page":
        assert isinstance(tiktok_profile_data["followers"], int)
        assert tiktok_profile_data["followers"] > 1_000_000


def test_tiktok_videos_live(tiktok_profile_data):
    try:
        data = tiktok.videos("scout2015", limit=3)
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["username"] == "scout2015"
    assert data["count"] <= 3
    assert isinstance(data["videos"], list)
    if data["videos"]:
        first = data["videos"][0]
        assert first["id"].isdigit()
        assert first["url"].startswith("https://www.tiktok.com/@scout2015/video/")


def test_tiktok_video_live():
    # TikTok's video embed is client-rendered and the video page is login-gated,
    # so a bare id only yields oEmbed data.
    try:
        data = tiktok.video("6718335390845095173")
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["id"] == "6718335390845095173"
    assert data.get("embed", {}).get("provider_name") == "TikTok"


def test_tiktok_recent_video_enriched_live(tiktok_profile_data):
    recent = tiktok_profile_data["recent_videos"]
    if not recent:
        pytest.skip("creator embed returned no recent videos")
    try:
        data = tiktok.video(recent[0]["url"])
    except Exception as e:  # noqa: BLE001
        _skip_on_transient(e)
    assert data["id"] == recent[0]["id"]
    assert data["author"]["username"] == "scout2015"
    assert data["source"] in {"embed_page", "oembed+creator_embed"}
