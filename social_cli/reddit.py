"""Reddit lookups via public JSON endpoints.

Reddit exposes most logged-out surfaces as ``.json`` documents. These are not
the official OAuth API and can still rate-limit, but they are reliable enough
for public subreddit, user, listing, search, and comment lookups without an
API key.
"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import quote, urlparse

from .http import FetchError, get

BASE_URL = "https://www.reddit.com"

SUBREDDIT_SORTS = {"hot", "new", "top", "rising", "controversial"}
USER_SORTS = {"new", "hot", "top", "controversial"}
COMMENT_SORTS = {"confidence", "top", "new", "controversial", "old", "qa", "live"}
SEARCH_SORTS = {"relevance", "hot", "top", "new", "comments"}
TIME_FILTERS = {"hour", "day", "week", "month", "year", "all"}

_POST_ID_RE = re.compile(r"^[A-Za-z0-9]+$")


def _reddit_headers() -> dict[str, str]:
    return {
        "Accept": "application/json,text/javascript,*/*;q=0.1",
        "Accept-Language": "en-US,en;q=0.9",
        "User-Agent": "social-cli/0.1 (public reddit json fetcher)",
    }


def _json_get(path: str, params: dict[str, Any] | None = None) -> Any:
    url = path if path.startswith("http") else f"{BASE_URL}{path}"
    merged_params = {"raw_json": 1}
    if params:
        merged_params.update({k: v for k, v in params.items() if v is not None})
    try:
        resp = get(url, params=merged_params, headers=_reddit_headers())
    except FetchError as e:
        if e.status in {403, 429}:
            e.hint = (
                "Reddit refuses some logged-out .json traffic depending on network/IP "
                "and request volume. Try again later or from another network, or use "
                "Reddit's official OAuth API for reliable access."
            )
        raise
    data = resp.json()
    if isinstance(data, dict) and data.get("error"):
        message = data.get("message") or data.get("reason") or "Reddit returned an error"
        raise RuntimeError(f"Reddit error {data.get('error')}: {message}")
    return data


def _parts(value: str) -> list[str]:
    value = value.strip()
    parsed = urlparse(value)
    path = parsed.path if parsed.netloc else value
    return [p for p in path.strip("/").split("/") if p]


def _subreddit_name(value: str) -> str:
    parts = _parts(value)
    lower = [p.lower() for p in parts]
    if "r" in lower:
        idx = lower.index("r")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    if len(parts) == 1:
        value = parts[0]
    else:
        value = value.strip().strip("/")
    value = value.removeprefix("r/").removeprefix("/r/")
    if not value or "/" in value:
        raise ValueError(f"Could not parse subreddit from {value!r}.")
    return value


def _username(value: str) -> str:
    parts = _parts(value)
    lower = [p.lower() for p in parts]
    for marker in ("user", "u"):
        if marker in lower:
            idx = lower.index(marker)
            if idx + 1 < len(parts):
                return parts[idx + 1]
    if len(parts) == 1:
        value = parts[0]
    else:
        value = value.strip().strip("/")
    value = value.removeprefix("u/").removeprefix("/u/")
    value = value.removeprefix("user/").removeprefix("/user/")
    if not value or "/" in value:
        raise ValueError(f"Could not parse Reddit username from {value!r}.")
    return value.lstrip("@")


def _post_id(value: str) -> str:
    parts = _parts(value)
    lower = [p.lower() for p in parts]
    if "comments" in lower:
        idx = lower.index("comments")
        if idx + 1 < len(parts):
            return parts[idx + 1].removeprefix("t3_")
    if len(parts) == 1:
        candidate = parts[0]
    else:
        candidate = value.strip().strip("/")
    candidate = candidate.removeprefix("t3_")
    if not _POST_ID_RE.fullmatch(candidate):
        raise ValueError(
            "Post must be a Reddit post ID, t3_ fullname, or comments URL."
        )
    return candidate


def _clean_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    value = html.unescape(value)
    if value.startswith("//"):
        return f"https:{value}"
    if value.startswith("/"):
        return f"{BASE_URL}{value}"
    return value


def _image_variant(node: dict[str, Any] | None) -> dict[str, Any] | None:
    if not node:
        return None
    url = _clean_url(node.get("url") or node.get("u"))
    if not url:
        return None
    return {
        "url": url,
        "width": node.get("width") or node.get("x"),
        "height": node.get("height") or node.get("y"),
    }


def _preview_images(data: dict[str, Any]) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    for image in ((data.get("preview") or {}).get("images") or []):
        source = _image_variant(image.get("source"))
        if not source:
            continue
        images.append(
            {
                "id": image.get("id"),
                "source": source,
                "resolutions": [
                    v for v in (_image_variant(r) for r in image.get("resolutions") or []) if v
                ],
                "variants": {
                    k: {
                        "source": _image_variant((variant or {}).get("source")),
                        "resolutions": [
                            v
                            for v in (
                                _image_variant(r)
                                for r in ((variant or {}).get("resolutions") or [])
                            )
                            if v
                        ],
                    }
                    for k, variant in (image.get("variants") or {}).items()
                },
            }
        )
    return images


def _gallery_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    gallery = data.get("gallery_data") or {}
    metadata = data.get("media_metadata") or {}
    out: list[dict[str, Any]] = []
    for item in gallery.get("items") or []:
        media_id = item.get("media_id")
        meta = metadata.get(media_id) or {}
        source = _image_variant(meta.get("s"))
        out.append(
            {
                "id": media_id,
                "caption": item.get("caption"),
                "outbound_url": item.get("outbound_url"),
                "type": meta.get("e"),
                "status": meta.get("status"),
                "source": source,
                "resolutions": [
                    v for v in (_image_variant(r) for r in meta.get("p") or []) if v
                ],
            }
        )
    return out


def _reddit_video(data: dict[str, Any]) -> dict[str, Any] | None:
    for container in (
        data.get("secure_media") or {},
        data.get("media") or {},
        data.get("preview") or {},
    ):
        video = container.get("reddit_video") or container.get("reddit_video_preview")
        if video:
            return {
                "fallback_url": _clean_url(video.get("fallback_url")),
                "hls_url": _clean_url(video.get("hls_url")),
                "dash_url": _clean_url(video.get("dash_url")),
                "scrubber_media_url": _clean_url(video.get("scrubber_media_url")),
                "duration": video.get("duration"),
                "width": video.get("width"),
                "height": video.get("height"),
                "bitrate_kbps": video.get("bitrate_kbps"),
                "is_gif": video.get("is_gif"),
                "has_audio": video.get("has_audio"),
                "transcoding_status": video.get("transcoding_status"),
            }
    return None


def _oembed(data: dict[str, Any]) -> dict[str, Any] | None:
    raw = ((data.get("secure_media") or {}).get("oembed")) or (
        (data.get("media") or {}).get("oembed")
    )
    if not raw:
        return None
    return {
        "provider_name": raw.get("provider_name"),
        "provider_url": raw.get("provider_url"),
        "title": raw.get("title"),
        "author_name": raw.get("author_name"),
        "author_url": raw.get("author_url"),
        "html": raw.get("html"),
        "thumbnail_url": _clean_url(raw.get("thumbnail_url")),
        "thumbnail_width": raw.get("thumbnail_width"),
        "thumbnail_height": raw.get("thumbnail_height"),
        "width": raw.get("width"),
        "height": raw.get("height"),
    }


def _media(data: dict[str, Any]) -> dict[str, Any]:
    preview_images = _preview_images(data)
    gallery = _gallery_items(data)
    video = _reddit_video(data)
    oembed = _oembed(data)
    image_urls = [
        img["source"]["url"] for img in preview_images if (img.get("source") or {}).get("url")
    ]
    image_urls.extend(
        item["source"]["url"] for item in gallery if (item.get("source") or {}).get("url")
    )

    if gallery:
        media_type = "gallery"
    elif video:
        media_type = "reddit_video"
    elif preview_images:
        media_type = "image"
    elif oembed:
        media_type = "embed"
    elif data.get("is_self"):
        media_type = "self"
    else:
        media_type = "link"

    return {
        "type": media_type,
        "post_hint": data.get("post_hint"),
        "thumbnail": _clean_url(data.get("thumbnail")) or data.get("thumbnail"),
        "url": _clean_url(data.get("url_overridden_by_dest") or data.get("url")),
        "images": image_urls,
        "preview_images": preview_images,
        "video": video,
        "gallery": gallery,
        "oembed": oembed,
    }


def _normalize_post(data: dict[str, Any]) -> dict[str, Any]:
    crossposts = [
        {
            "id": p.get("id"),
            "title": p.get("title"),
            "subreddit": p.get("subreddit"),
            "author": p.get("author"),
            "permalink": _clean_url(p.get("permalink")),
            "url": _clean_url(p.get("url")),
        }
        for p in data.get("crosspost_parent_list") or []
    ]
    edited = data.get("edited")
    return {
        "id": data.get("id"),
        "fullname": data.get("name"),
        "title": data.get("title"),
        "subreddit": data.get("subreddit"),
        "subreddit_prefixed": data.get("subreddit_name_prefixed"),
        "author": data.get("author"),
        "author_fullname": data.get("author_fullname"),
        "created_utc": data.get("created_utc"),
        "permalink": _clean_url(data.get("permalink")),
        "url": _clean_url(data.get("url")),
        "domain": data.get("domain"),
        "is_self": data.get("is_self"),
        "selftext": data.get("selftext"),
        "selftext_html": html.unescape(data.get("selftext_html") or "")
        if data.get("selftext_html")
        else None,
        "score": data.get("score"),
        "ups": data.get("ups"),
        "downs": data.get("downs"),
        "upvote_ratio": data.get("upvote_ratio"),
        "num_comments": data.get("num_comments"),
        "over_18": data.get("over_18"),
        "spoiler": data.get("spoiler"),
        "locked": data.get("locked"),
        "stickied": data.get("stickied"),
        "distinguished": data.get("distinguished"),
        "edited": edited if edited is not False else None,
        "link_flair_text": data.get("link_flair_text"),
        "author_flair_text": data.get("author_flair_text"),
        "is_original_content": data.get("is_original_content"),
        "is_video": data.get("is_video"),
        "media": _media(data),
        "crossposts": crossposts,
    }


def _listing_data(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("kind") != "Listing":
        raise RuntimeError("Expected a Reddit Listing payload.")
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        raise RuntimeError("Expected Reddit Listing data.")
    return data


def _normalize_post_listing(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    data = _listing_data(payload)
    posts = [
        _normalize_post(child.get("data") or {})
        for child in data.get("children") or []
        if child.get("kind") == "t3"
    ]
    return posts, {
        "after": data.get("after"),
        "before": data.get("before"),
        "dist": data.get("dist"),
    }


def _normalize_comment(child: dict[str, Any]) -> dict[str, Any]:
    kind = child.get("kind")
    data = child.get("data") or {}
    if kind == "more":
        return {
            "kind": "more",
            "id": data.get("id"),
            "name": data.get("name"),
            "parent_id": data.get("parent_id"),
            "count": data.get("count"),
            "children": data.get("children") or [],
        }

    replies_raw = data.get("replies")
    replies: list[dict[str, Any]] = []
    if isinstance(replies_raw, dict):
        replies = _normalize_comment_listing(replies_raw)

    edited = data.get("edited")
    return {
        "kind": "comment",
        "id": data.get("id"),
        "fullname": data.get("name"),
        "parent_id": data.get("parent_id"),
        "link_id": data.get("link_id"),
        "author": data.get("author"),
        "author_fullname": data.get("author_fullname"),
        "subreddit": data.get("subreddit"),
        "body": data.get("body"),
        "body_html": html.unescape(data.get("body_html") or "")
        if data.get("body_html")
        else None,
        "created_utc": data.get("created_utc"),
        "score": data.get("score"),
        "ups": data.get("ups"),
        "controversiality": data.get("controversiality"),
        "depth": data.get("depth"),
        "permalink": _clean_url(data.get("permalink")),
        "distinguished": data.get("distinguished"),
        "stickied": data.get("stickied"),
        "edited": edited if edited is not False else None,
        "is_submitter": data.get("is_submitter"),
        "link_title": data.get("link_title"),
        "link_permalink": _clean_url(data.get("link_permalink")),
        "replies": replies,
        "reply_count": len(replies),
    }


def _normalize_comment_listing(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = _listing_data(payload)
    return [_normalize_comment(child) for child in data.get("children") or []]


def _limit(value: int) -> int:
    return max(1, min(int(value), 100))


def _ensure_choice(value: str, choices: set[str], label: str) -> str:
    normalized = value.lower()
    if normalized not in choices:
        joined = ", ".join(sorted(choices))
        raise ValueError(f"Unsupported {label} {value!r}. Expected one of: {joined}.")
    return normalized


def subreddit(name: str) -> dict[str, Any]:
    """Fetch public metadata for a subreddit."""
    sr = _subreddit_name(name)
    payload = _json_get(f"/r/{quote(sr)}/about.json")
    data = payload.get("data") or {}
    if not data:
        raise RuntimeError(f"No subreddit data returned for {sr!r}.")
    return {
        "display_name": data.get("display_name"),
        "display_name_prefixed": data.get("display_name_prefixed"),
        "title": data.get("title"),
        "url": _clean_url(data.get("url")),
        "public_description": data.get("public_description"),
        "description": data.get("description"),
        "subscribers": data.get("subscribers"),
        "active_user_count": data.get("active_user_count") or data.get("accounts_active"),
        "created_utc": data.get("created_utc"),
        "over_18": data.get("over18"),
        "quarantine": data.get("quarantine"),
        "subreddit_type": data.get("subreddit_type"),
        "submission_type": data.get("submission_type"),
        "lang": data.get("lang"),
        "icon_img": _clean_url(data.get("icon_img")),
        "community_icon": _clean_url(data.get("community_icon")),
        "banner_img": _clean_url(data.get("banner_img")),
        "banner_background_image": _clean_url(data.get("banner_background_image")),
        "header_img": _clean_url(data.get("header_img")),
        "key_color": data.get("key_color"),
        "allow_images": data.get("allow_images"),
        "allow_videos": data.get("allow_videos"),
        "allow_videogifs": data.get("allow_videogifs"),
        "wiki_enabled": data.get("wiki_enabled"),
        "spoilers_enabled": data.get("spoilers_enabled"),
        "original_content_tag_enabled": data.get("original_content_tag_enabled"),
        "link_flair_enabled": data.get("link_flair_enabled"),
    }


def rules(name: str) -> dict[str, Any]:
    """Fetch a subreddit's public rule list."""
    sr = _subreddit_name(name)
    payload = _json_get(f"/r/{quote(sr)}/about/rules.json")
    return {
        "subreddit": sr,
        "rules": [
            {
                "short_name": r.get("short_name"),
                "description": r.get("description"),
                "kind": r.get("kind"),
                "violation_reason": r.get("violation_reason"),
                "created_utc": r.get("created_utc"),
                "priority": r.get("priority"),
            }
            for r in payload.get("rules") or []
        ],
        "site_rules": payload.get("site_rules") or [],
    }


def posts(
    name: str,
    *,
    sort: str = "hot",
    time: str = "week",
    limit: int = 25,
    after: str | None = None,
    before: str | None = None,
) -> dict[str, Any]:
    """List public posts from a subreddit."""
    sr = _subreddit_name(name)
    sort = _ensure_choice(sort, SUBREDDIT_SORTS, "subreddit sort")
    time = _ensure_choice(time, TIME_FILTERS, "time filter")
    params = {
        "limit": _limit(limit),
        "after": after,
        "before": before,
        "t": time if sort in {"top", "controversial"} else None,
    }
    payload = _json_get(f"/r/{quote(sr)}/{sort}.json", params=params)
    items, page = _normalize_post_listing(payload)
    return {
        "subreddit": sr,
        "sort": sort,
        "time": time if sort in {"top", "controversial"} else None,
        "limit": _limit(limit),
        "count": len(items),
        **page,
        "posts": items,
    }


def user(username: str) -> dict[str, Any]:
    """Fetch public Reddit user metadata."""
    uname = _username(username)
    payload = _json_get(f"/user/{quote(uname)}/about.json")
    data = payload.get("data") or {}
    if not data:
        raise RuntimeError(f"No user data returned for {uname!r}.")
    profile_sr = data.get("subreddit") or {}
    return {
        "username": data.get("name") or uname,
        "id": data.get("id"),
        "fullname": f"t2_{data.get('id')}" if data.get("id") else None,
        "created_utc": data.get("created_utc"),
        "link_karma": data.get("link_karma"),
        "comment_karma": data.get("comment_karma"),
        "total_karma": data.get("total_karma"),
        "awardee_karma": data.get("awardee_karma"),
        "awarder_karma": data.get("awarder_karma"),
        "is_employee": data.get("is_employee"),
        "is_mod": data.get("is_mod"),
        "is_gold": data.get("is_gold"),
        "verified": data.get("verified"),
        "icon_img": _clean_url(data.get("icon_img") or profile_sr.get("icon_img")),
        "profile": {
            "title": profile_sr.get("title"),
            "public_description": profile_sr.get("public_description"),
            "display_name_prefixed": profile_sr.get("display_name_prefixed"),
            "url": _clean_url(profile_sr.get("url")),
            "subscribers": profile_sr.get("subscribers"),
            "over_18": profile_sr.get("over_18"),
        },
    }


def user_posts(
    username: str,
    *,
    sort: str = "new",
    time: str = "all",
    limit: int = 25,
    after: str | None = None,
    before: str | None = None,
) -> dict[str, Any]:
    """List a user's submitted posts."""
    uname = _username(username)
    sort = _ensure_choice(sort, USER_SORTS, "user sort")
    time = _ensure_choice(time, TIME_FILTERS, "time filter")
    payload = _json_get(
        f"/user/{quote(uname)}/submitted.json",
        params={
            "sort": sort,
            "t": time if sort in {"top", "controversial"} else None,
            "limit": _limit(limit),
            "after": after,
            "before": before,
        },
    )
    items, page = _normalize_post_listing(payload)
    return {
        "username": uname,
        "sort": sort,
        "time": time if sort in {"top", "controversial"} else None,
        "limit": _limit(limit),
        "count": len(items),
        **page,
        "posts": items,
    }


def user_comments(
    username: str,
    *,
    sort: str = "new",
    time: str = "all",
    limit: int = 25,
    after: str | None = None,
    before: str | None = None,
) -> dict[str, Any]:
    """List a user's public comments."""
    uname = _username(username)
    sort = _ensure_choice(sort, USER_SORTS, "user sort")
    time = _ensure_choice(time, TIME_FILTERS, "time filter")
    payload = _json_get(
        f"/user/{quote(uname)}/comments.json",
        params={
            "sort": sort,
            "t": time if sort in {"top", "controversial"} else None,
            "limit": _limit(limit),
            "after": after,
            "before": before,
        },
    )
    comments = _normalize_comment_listing(payload)
    page = _listing_data(payload)
    return {
        "username": uname,
        "sort": sort,
        "time": time if sort in {"top", "controversial"} else None,
        "limit": _limit(limit),
        "count": len(comments),
        "after": page.get("after"),
        "before": page.get("before"),
        "dist": page.get("dist"),
        "comments": comments,
    }


def post(
    post_or_url: str,
    *,
    sort: str = "confidence",
    limit: int = 100,
    depth: int | None = None,
) -> dict[str, Any]:
    """Fetch a Reddit post and its nested public comment tree."""
    pid = _post_id(post_or_url)
    sort = _ensure_choice(sort, COMMENT_SORTS, "comment sort")
    payload = _json_get(
        f"/comments/{quote(pid)}.json",
        params={"sort": sort, "limit": _limit(limit), "depth": depth},
    )
    if not isinstance(payload, list) or not payload:
        raise RuntimeError(f"No post data returned for {pid!r}.")
    posts_payload = payload[0]
    comments_payload = payload[1] if len(payload) > 1 else {"kind": "Listing", "data": {}}
    posts_list, _page = _normalize_post_listing(posts_payload)
    if not posts_list:
        raise RuntimeError(f"No post data returned for {pid!r}.")
    comments = _normalize_comment_listing(comments_payload)
    return {
        "id": pid,
        "sort": sort,
        "limit": _limit(limit),
        "depth": depth,
        "post": posts_list[0],
        "comment_count": len(comments),
        "comments": comments,
    }


def search(
    query: str,
    *,
    subreddit: str | None = None,
    sort: str = "relevance",
    time: str = "all",
    limit: int = 25,
    after: str | None = None,
    before: str | None = None,
) -> dict[str, Any]:
    """Search Reddit globally or inside a subreddit."""
    if not query.strip():
        raise ValueError("Search query cannot be empty.")
    sort = _ensure_choice(sort, SEARCH_SORTS, "search sort")
    time = _ensure_choice(time, TIME_FILTERS, "time filter")
    sr = _subreddit_name(subreddit) if subreddit else None
    path = f"/r/{quote(sr)}/search.json" if sr else "/search.json"
    payload = _json_get(
        path,
        params={
            "q": query,
            "restrict_sr": 1 if sr else 0,
            "sort": sort,
            "t": time,
            "limit": _limit(limit),
            "after": after,
            "before": before,
        },
    )
    items, page = _normalize_post_listing(payload)
    return {
        "query": query,
        "subreddit": sr,
        "sort": sort,
        "time": time,
        "limit": _limit(limit),
        "count": len(items),
        **page,
        "posts": items,
    }
