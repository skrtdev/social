"""Instagram lookups via web_profile_info and public profile and post pages.

These endpoints are unofficial and may rate-limit aggressively. For private
accounts or richer post data, real credentials are required.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urlparse

from curl_cffi.requests.exceptions import RequestException

from .http import FetchError, get

WEB_PROFILE = "https://i.instagram.com/api/v1/users/web_profile_info/"
PROFILE_PAGE = "https://www.instagram.com/{username}/"
POST_PAGE = "https://www.instagram.com/p/{shortcode}/"

_IG_APP_ID = "936619743392459"  # public web app id used by instagram.com itself

_SHARED_DATA_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL
)
_PROFILE_COUNTS_RE = re.compile(
    r"([0-9][0-9,]*(?:\.\d+)?[KMB]?)\s+(Followers?|Following|Posts?)\b", re.I
)
_IG_LIKES_RE = re.compile(r'([\d,.]+)\s*likes?', re.IGNORECASE)
_IG_COMMENTS_RE = re.compile(r'([\d,.]+)\s*comments?', re.IGNORECASE)


def _caption_text(node: dict[str, Any]) -> str | None:
    edges = (node.get("edge_media_to_caption") or {}).get("edges") or []
    if not edges:
        return None
    return (edges[0].get("node") or {}).get("text")


def _summarize_feed_node(n: dict[str, Any]) -> dict[str, Any]:
    """Flatten one timeline node into something users actually want."""
    is_carousel = n.get("__typename") == "GraphSidecar" or "edge_sidecar_to_children" in n
    children: list[dict[str, Any]] = []
    if is_carousel:
        for c in (n.get("edge_sidecar_to_children") or {}).get("edges", []) or []:
            cn = c.get("node") or {}
            children.append(
                {
                    "id": cn.get("id"),
                    "is_video": cn.get("is_video"),
                    "display_url": cn.get("display_url"),
                    "video_url": cn.get("video_url"),
                    "dimensions": cn.get("dimensions"),
                    "accessibility_caption": cn.get("accessibility_caption"),
                }
            )
    return {
        "shortcode": n.get("shortcode"),
        "url": POST_PAGE.format(shortcode=n["shortcode"]) if n.get("shortcode") else None,
        "taken_at": n.get("taken_at_timestamp"),
        "likes": (n.get("edge_liked_by") or {}).get("count"),
        "comments": (n.get("edge_media_to_comment") or {}).get("count"),
        "caption": _caption_text(n),
        "is_video": n.get("is_video"),
        "type": n.get("__typename"),
        "product_type": n.get("product_type"),
        "display_url": n.get("display_url"),
        "thumbnail_src": n.get("thumbnail_src"),
        "video_url": n.get("video_url"),
        "video_view_count": n.get("video_view_count"),
        "dimensions": n.get("dimensions"),
        "accessibility_caption": n.get("accessibility_caption"),
        "thumbnail_variants": n.get("thumbnail_resources") or n.get("display_resources") or [],
        "children": children,
    }


def _ig_headers() -> dict[str, str]:
    return {
        "X-IG-App-ID": _IG_APP_ID,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.instagram.com/",
        "Sec-Fetch-Site": "same-site",
    }


def _profile_username(value: str) -> str:
    value = value.strip()
    if re.match(r"^(?:(?:www|m)\.)?instagram\.com/", value, re.I):
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.netloc or parsed.scheme:
        if parsed.scheme not in {"https", "http"} or parsed.hostname not in {
            "www.instagram.com", "instagram.com", "m.instagram.com",
        }:
            raise ValueError("Expected an Instagram profile URL.")
        value = parsed.path.strip("/")
    username = value.removeprefix("@")
    if not re.fullmatch(r"[a-zA-Z0-9._]{1,30}", username) or username in {".", ".."}:
        raise ValueError("Provide an Instagram handle or profile URL.")
    return username


def _embed_context(text: str, username: str) -> dict[str, Any]:
    # The embed stores a JSON string inside a JavaScript object. Decode both
    # layers without evaluating the script or splitting on quotes in captions.
    decoder = json.JSONDecoder()
    for match in re.finditer(r'"contextJSON"\s*:\s*', text):
        try:
            raw, _ = decoder.raw_decode(text, match.end())
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            continue
        ctx = payload.get("context") if isinstance(payload, dict) else None
        if (
            isinstance(ctx, dict)
            and ctx.get("type") == "Profile"
            and str(ctx.get("username") or "").lower() == username.lower()
        ):
            return ctx
    return {}


def profile(username: str) -> dict[str, Any]:
    is_link = "/" in username
    username = _profile_username(username)
    result = _public_profile(username) if is_link else _profile_data(username)
    if result["is_private"] or result["posts"] == 0:
        return result
    if result["recent_posts"] and result.get("source") != "profile":
        return result

    # Preserve the grid order (including pinned and collaborative posts).
    # The smaller embed often adds dates, engagement and carousel children.
    try:
        page = get(PROFILE_PAGE.format(username=username) + "embed/", headers=_ig_headers())
    except (FetchError, RequestException):
        return result  # Preserve the metadata if embedding is unavailable.
    ctx = _embed_context(page.text, username)
    if result["id"] and ctx.get("owner_id") and str(ctx["owner_id"]) != str(result["id"]):
        return result
    embedded = {}
    for item in ctx.get("graphql_media") or []:
        node = item.get("shortcode_media") if isinstance(item, dict) else None
        if isinstance(node, dict) and node.get("shortcode"):
            embedded[node["shortcode"]] = _summarize_feed_node(node)
    if embedded:
        if result["recent_posts"]:
            for post in result["recent_posts"]:
                for key, value in embedded.get(post["shortcode"], {}).items():
                    if post.get(key) is None or post.get(key) == []:
                        post[key] = value
        else:
            result["recent_posts"] = list(embedded.values())
        result["source"] = result.get("source", "api") + "+embed"
        if result.get("is_verified") is None:
            result["is_verified"] = ctx.get("is_verified")
        if not result.get("id") and ctx.get("owner_id"):
            result["id"] = str(ctx["owner_id"])
    return result


def _profile_data(username: str) -> dict[str, Any]:
    try:
        resp = get(WEB_PROFILE, params={"username": username}, headers=_ig_headers())
        payload = resp.json()
    except FetchError as exc:
        # A missing API endpoint doesn't imply a missing account.
        if exc.status != 404:
            raise
        return _public_profile(username)
    except ValueError:  # HTML instead of JSON
        return _public_profile(username)
    result = payload.get("data") if isinstance(payload, dict) else None
    data = result.get("user") if isinstance(result, dict) else None
    if not isinstance(data, dict) or not data:
        return _public_profile(username)
    edges = (data.get("edge_owner_to_timeline_media") or {}).get("edges") or []
    recent_posts = [
        _summarize_feed_node(e["node"]) for e in edges if (e.get("node") or {}).get("shortcode")
    ]
    return {
        "username": data.get("username"),
        "full_name": data.get("full_name"),
        "id": data.get("id"),
        "is_private": data.get("is_private"),
        "is_verified": data.get("is_verified"),
        "biography": data.get("biography"),
        "external_url": data.get("external_url"),
        "followers": (data.get("edge_followed_by") or {}).get("count"),
        "following": (data.get("edge_follow") or {}).get("count"),
        "posts": (data.get("edge_owner_to_timeline_media") or {}).get("count"),
        "profile_pic": data.get("profile_pic_url_hd") or data.get("profile_pic_url"),
        "category": data.get("category_name"),
        "recent_posts": recent_posts,
    }


class _MetaParser(HTMLParser):
    """Instagram puts content before name for the description containing the bio."""

    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            fields = dict(attrs)
            key = fields.get("property") or fields.get("name")
            content = fields.get("content")
            if key and content:
                self.meta.setdefault(key.lower(), content)


def _parse_meta(text: str) -> dict[str, str]:
    parser = _MetaParser()
    parser.feed(text.partition("</head>")[0])
    return parser.meta


def _count(label: str | None) -> int | None:
    if not label:
        return None
    scale = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}
    value = label.upper().replace(",", "")
    return int(Decimal(value.rstrip("KMB")) * scale.get(value[-1], 1))


def _profile_grid(text: str, result: dict[str, Any]) -> None:
    """Join the separately prefetched account and grid records by Instagram PK."""
    decoder = json.JSONDecoder()
    users = []
    for match in re.finditer(r'"xig_user_by_username"\s*:\s*', text):
        try:
            user, _ = decoder.raw_decode(text, match.end())
        except json.JSONDecodeError:
            continue
        if not isinstance(user, dict) or not user.get("pk"):
            continue
        if user.get("username") and user["username"].lower() != result["username"].lower():
            continue
        users.append(user)
        if user.get("username") and not result["id"]:
            result["id"] = str(user["pk"])

    grid = {}
    for user in users:
        if str(user["pk"]) != result["id"]:
            continue
        for key, field in (
            ("is_private", "is_private"), ("is_verified", "is_verified"),
            ("follower_count", "followers"), ("following_count", "following"),
            ("all_media_count", "posts"), ("biography", "biography"),
        ):
            if user.get(key) is not None:
                result[field] = user[key]
        links = user.get("bio_links") or []
        if links:
            result["external_url"] = links[0].get("url")
        timeline = user.get("polaris_ordered_timeline_connection") or {}
        for edge in timeline.get("edges") or []:
            node = edge.get("node") or {}
            code = node.get("code")
            if not code or code in grid:
                continue
            kind = node.get("media_type")
            post = _summarize_feed_node({
                "__typename": {1: "GraphImage", 2: "GraphVideo", 8: "GraphSidecar"}.get(kind),
                "shortcode": code,
                "is_video": kind == 2,
                "display_url": node.get("display_uri"),
                "accessibility_caption": node.get("accessibility_caption"),
                "product_type": node.get("product_type"),
            })
            post["caption"] = (node.get("caption") or {}).get("text")
            post["author"] = (node.get("user") or {}).get("username")
            post["carousel_media_count"] = node.get("carousel_media_count")
            grid[code] = post
    if grid and not result["is_private"]:
        result["recent_posts"] = list(grid.values())
        result["source"] = "profile"


def _public_profile(username: str) -> dict[str, Any]:
    url = PROFILE_PAGE.format(username=quote(username, safe=""))
    # API headers on the HTML document can suppress the prefetched grid.
    text = get(url, headers={"Accept": "text/html", "Accept-Language": "en-US,en;q=0.9"}).text
    meta = _parse_meta(text)
    title = meta.get("og:title", "")
    handle = re.search(r"\(@([\w.]+)\)", title)
    if not handle or handle[1].lower() != username.lower():
        raise RuntimeError(f"No profile data returned for {username!r}.")

    description = meta.get("description") or meta.get("og:description", "")
    bio = re.search(r'\) on Instagram:\s*"(.*)"\s*$', description, re.S)
    counts = {}
    for line in (meta.get("og:description", ""), description):
        for label, field in _PROFILE_COUNTS_RE.findall(line.partition(" - ")[0]):
            key = field.lower()
            if key in ("follower", "post"):
                key += "s"
            counts.setdefault(key, label)
    profile_id = re.search(r'"page_id":"profilePage_(\d+)"', text)
    result = {
        "username": handle[1],
        "full_name": title[:handle.start()].strip() or None,
        "id": profile_id[1] if profile_id else None,
        "is_private": None,
        "is_verified": None,
        "biography": bio[1] if bio else None,
        "external_url": None,
        "followers": _count(counts.get("followers")),
        "following": _count(counts.get("following")),
        "posts": _count(counts.get("posts")),
        "count_labels": counts,
        "profile_pic": meta.get("og:image"),
        "category": None,
        "recent_posts": [],
        "source": "og",
    }
    _profile_grid(text, result)
    return result


def post(shortcode: str) -> dict[str, Any]:
    """Fetch a post by its shortcode (the bit after /p/ in the URL).

    Tries LD+JSON first (richer fields); falls back to OpenGraph meta tags,
    which is what Instagram currently serves to logged-out scrapers.
    """
    shortcode = shortcode.strip("/").split("/")[-1]
    url = POST_PAGE.format(shortcode=shortcode)
    resp = get(url, headers=_ig_headers())
    text = resp.text

    m = _SHARED_DATA_RE.search(text)
    if m:
        ld = json.loads(m.group(1))
        if isinstance(ld, list):
            ld = ld[0]
        author = ld.get("author") or {}
        interaction = {
            i.get("interactionType", "").rsplit("/", 1)[-1]: i.get("userInteractionCount")
            for i in (ld.get("interactionStatistic") or [])
        }
        images = [
            (img.get("url") if isinstance(img, dict) else img)
            for img in (ld.get("image") or [])
        ]
        # `video` may be a single VideoObject or a list of them.
        raw_videos = ld.get("video") or []
        if isinstance(raw_videos, dict):
            raw_videos = [raw_videos]
        videos = [
            {
                "url": v.get("contentUrl"),
                "thumbnail": v.get("thumbnailUrl"),
                "duration": v.get("duration"),
                "width": v.get("width"),
                "height": v.get("height"),
            }
            for v in raw_videos
            if isinstance(v, dict)
        ]
        return {
            "shortcode": shortcode,
            "url": ld.get("url") or url,
            "caption": ld.get("articleBody") or ld.get("caption"),
            "uploaded": ld.get("uploadDate") or ld.get("datePublished"),
            "likes": interaction.get("LikeAction"),
            "comments": interaction.get("CommentAction"),
            "author": {
                "username": author.get("alternateName", "").lstrip("@") or author.get("name"),
                "name": author.get("name"),
                "url": author.get("url"),
            },
            "images": images,
            "videos": videos,
            "media": images + [v["url"] for v in videos if v["url"]],
            "is_carousel": len(images) + len(videos) > 1,
            "source": "ld+json",
        }

    metas = _parse_meta(text)
    if not metas.get("og:title") and not metas.get("og:description"):
        raise RuntimeError(
            "Could not find post data; the post may be private, removed, or login-walled."
        )
    desc = metas.get("og:description") or ""
    likes_m = _IG_LIKES_RE.search(desc)
    comments_m = _IG_COMMENTS_RE.search(desc)
    # og:title is shaped like 'Instagram on Instagram: "caption..."'
    title = metas.get("og:title") or ""
    caption = None
    if ":" in title:
        caption = title.split(":", 1)[1].strip().strip('"')
    return {
        "shortcode": shortcode,
        "url": metas.get("og:url") or url,
        "caption": caption or desc,
        "uploaded": metas.get("og:updated_time") or metas.get("article:published_time"),
        "likes": likes_m.group(1) if likes_m else None,
        "comments": comments_m.group(1) if comments_m else None,
        "author": {
            "username": (title.split(" on ", 1)[0] or "").strip() or None,
            "name": None,
            "url": None,
        },
        "media": [metas["og:image"]] if metas.get("og:image") else [],
        "source": "og",
    }
