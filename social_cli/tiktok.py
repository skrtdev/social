"""TikTok lookups via public embed pages and oEmbed.

TikTok's normal profile and video pages are often login-gated, but its public
embed surfaces still expose useful unauthenticated metadata. Creator embeds
(`/embed/@user`) provide profile stats and a short recent-video list; video
embeds (`/embed/v2/<id>`) provide rich video, author, music, and count data.
The official `/oembed` endpoint is used as a stable fallback and to include
the embeddable markup TikTok documents for third-party sites.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from .http import FetchError, get

BASE_URL = "https://www.tiktok.com"
OEMBED_URL = f"{BASE_URL}/oembed"
PROFILE_URL = f"{BASE_URL}/@{{username}}"
PROFILE_EMBED_URL = f"{BASE_URL}/embed/@{{username}}"
VIDEO_EMBED_URL = f"{BASE_URL}/embed/v2/{{video_id}}"

_SCRIPT_RE_TEMPLATE = (
    r'<script[^>]*id=["\']{script_id}["\'][^>]*>(.*?)</script>'
)
_VIDEO_ID_RE = re.compile(r"/video/(\d{8,})")
_EMBED_VIDEO_ID_RE = re.compile(r"/embed/(?:v2/)?(\d{8,})")
_UNIQUE_ID_RE = re.compile(r'data-unique-id=["\']([^"\']+)["\']')
_OEMBED_VIDEO_ID_RE = re.compile(r'data-video-id=["\']([^"\']+)["\']')


def _tt_headers() -> dict[str, str]:
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": f"{BASE_URL}/",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Upgrade-Insecure-Requests": "1",
    }


def _first(values: list[Any] | tuple[Any, ...] | None) -> Any:
    if not values:
        return None
    return values[0]


def _as_list(values: Any) -> list[Any]:
    if values is None:
        return []
    if isinstance(values, (list, tuple)):
        return list(values)
    return [values]


def _dedupe(values: Any) -> list[Any]:
    out: list[Any] = []
    seen: set[Any] = set()
    for value in _as_list(values):
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def _maybe_int(value: Any) -> Any:
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return value


def _script_json(text: str, script_id: str) -> dict[str, Any]:
    pattern = _SCRIPT_RE_TEMPLATE.format(script_id=re.escape(script_id))
    m = re.search(pattern, text, re.DOTALL)
    if not m:
        return {}
    return json.loads(html.unescape(m.group(1)))


def _extract_frontity_state(text: str) -> dict[str, Any]:
    return _script_json(text, "__FRONTITY_CONNECT_STATE__")


def _extract_sigi_state(text: str) -> dict[str, Any]:
    return _script_json(text, "SIGI_STATE")


def _extract_universal_state(text: str) -> dict[str, Any]:
    return _script_json(text, "__UNIVERSAL_DATA_FOR_REHYDRATION__")


def _frontity_route_data(state: dict[str, Any]) -> dict[str, Any]:
    source = state.get("source") or {}
    data = source.get("data") or {}
    for value in data.values():
        if isinstance(value, dict) and (
            value.get("userInfo") or value.get("videoList") or value.get("videoData")
        ):
            return value
    return {}


def _default_scope(state: dict[str, Any]) -> dict[str, Any]:
    scope = state.get("__DEFAULT_SCOPE__")
    return scope if isinstance(scope, dict) else {}


def _normalize_username(username_or_url: str) -> str:
    raw = username_or_url.strip()
    if raw.startswith("http"):
        parsed = urlparse(raw)
        for part in parsed.path.split("/"):
            if part.startswith("@") and len(part) > 1:
                return part[1:]
    return raw.lstrip("@").strip("/")


def _video_id_from(value: str) -> str | None:
    raw = value.strip()
    if raw.isdigit():
        return raw
    parsed = urlparse(raw)
    path = parsed.path if parsed.scheme else raw
    for regex in (_VIDEO_ID_RE, _EMBED_VIDEO_ID_RE):
        m = regex.search(path)
        if m:
            return m.group(1)
    qs = parse_qs(parsed.query)
    for key in ("item_id", "itemId", "video_id", "videoId"):
        candidate = _first(qs.get(key))
        if candidate and str(candidate).isdigit():
            return str(candidate)
    return None


def _canonical_video_url(video_id: str, author_unique_id: str | None = None) -> str:
    if author_unique_id:
        return f"{BASE_URL}/@{author_unique_id}/video/{video_id}"
    return VIDEO_EMBED_URL.format(video_id=video_id)


def _oembed_video_url(video_id: str, author_unique_id: str | None = None) -> str:
    # oEmbed rejects /embed/v2/<id> URLs but accepts /video/<id> without an author.
    if author_unique_id:
        return f"{BASE_URL}/@{author_unique_id}/video/{video_id}"
    return f"{BASE_URL}/video/{video_id}"


def _author_from_url(value: str) -> str | None:
    if not value.startswith("http"):
        return None
    for part in urlparse(value).path.split("/"):
        if part.startswith("@") and len(part) > 1:
            return part[1:]
    return None


def _oembed(url: str) -> dict[str, Any]:
    resp = get(
        OEMBED_URL,
        params={"url": url},
        headers={
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": f"{BASE_URL}/",
        },
    )
    return resp.json()


def _safe_oembed(url: str) -> dict[str, Any]:
    try:
        return _oembed(url)
    except Exception:  # noqa: BLE001 - oEmbed is enrichment unless it is the only source.
        return {}


def _oembed_summary(data: dict[str, Any]) -> dict[str, Any]:
    if not data:
        return {}
    html_blob = data.get("html") or ""
    unique_match = _UNIQUE_ID_RE.search(html_blob)
    video_match = _OEMBED_VIDEO_ID_RE.search(html_blob)
    return {
        "version": data.get("version"),
        "type": data.get("type"),
        "title": data.get("title"),
        "author_name": data.get("author_name"),
        "author_url": data.get("author_url"),
        "provider_name": data.get("provider_name"),
        "provider_url": data.get("provider_url"),
        "thumbnail_url": data.get("thumbnail_url"),
        "thumbnail_width": data.get("thumbnail_width"),
        "thumbnail_height": data.get("thumbnail_height"),
        "width": data.get("width"),
        "height": data.get("height"),
        "unique_id": unique_match.group(1) if unique_match else None,
        "video_id": (
            str(data["embed_product_id"])
            if data.get("embed_product_id") and data.get("embed_type") == "video"
            else video_match.group(1) if video_match else None
        ),
        "html": html_blob,
    }


def _normalize_user(user: dict[str, Any], stats: dict[str, Any] | None = None) -> dict[str, Any]:
    stats = stats or {}
    avatars = _dedupe(
        [
            user.get("avatarThumbUrl"),
            user.get("avatarThumb"),
            user.get("avatarMedium"),
            user.get("avatarLarger"),
            *_dedupe(user.get("covers")),
            *_dedupe(user.get("coversMedium")),
            *_dedupe(user.get("coversLarger")),
        ]
    )
    username = user.get("uniqueId") or user.get("unique_id") or user.get("username")
    return {
        "username": username,
        "name": user.get("nickname") or user.get("nickName") or user.get("displayName"),
        "id": user.get("id") or user.get("userId"),
        "sec_uid": user.get("secUid") or user.get("sec_uid"),
        "verified": user.get("verified"),
        "signature": user.get("signature") or user.get("bio"),
        "is_private": user.get("privateAccount") if "privateAccount" in user else user.get("secret"),
        "followers": _maybe_int(stats.get("followerCount", user.get("followerCount"))),
        "following": _maybe_int(stats.get("followingCount", user.get("followingCount"))),
        "likes": _maybe_int(stats.get("heartCount", user.get("heartCount"))),
        "videos": _maybe_int(stats.get("videoCount", user.get("videoCount"))),
        "digg_count": _maybe_int(stats.get("diggCount", user.get("diggCount"))),
        "avatar": _first(avatars),
        "avatars": avatars,
        "url": f"{BASE_URL}/@{username}" if username else None,
    }


def _normalize_video_list_item(item: dict[str, Any], username: str | None = None) -> dict[str, Any]:
    video_id = item.get("id")
    author = item.get("authorUniqueId") or username
    return {
        "id": video_id,
        "url": _canonical_video_url(str(video_id), author) if video_id else None,
        "description": item.get("desc") or item.get("text"),
        "play_count": _maybe_int(item.get("playCount")),
        "is_private": item.get("privateItem"),
        "author": author,
        "cover": item.get("coverUrl") or item.get("cover"),
        "origin_cover": item.get("originCoverUrl") or item.get("originCover"),
        "dynamic_cover": item.get("dynamicCoverUrl") or item.get("dynamicCover"),
        "play_url": item.get("playAddr"),
        "width": item.get("width"),
        "height": item.get("height"),
        "ratio": item.get("ratio"),
    }


def _normalize_music(music: dict[str, Any]) -> dict[str, Any]:
    if not music:
        return {}
    return {
        "id": music.get("musicId") or music.get("id"),
        "title": music.get("musicName") or music.get("title"),
        "author": music.get("authorName") or music.get("author"),
        "original": music.get("original"),
        "duration": music.get("duration"),
        "play_urls": _dedupe(music.get("playUrl")),
        "covers": _dedupe(
            [
                *_dedupe(music.get("covers")),
                *_dedupe(music.get("coversMedium")),
                *_dedupe(music.get("coversLarger")),
                music.get("coverThumb"),
                music.get("coverMedium"),
                music.get("coverLarge"),
            ]
        ),
    }


def _hashtags_from(text_extra: list[dict[str, Any]] | None) -> list[str]:
    tags = []
    for item in text_extra or []:
        tag = item.get("hashtagName") or item.get("hashtag_name")
        if tag:
            tags.append(tag)
    return _dedupe(tags)


def _image_url_list(value: Any) -> list[str]:
    if isinstance(value, dict):
        return _dedupe(
            value.get("urlList")
            or value.get("urls")
            or value.get("url_list")
            or [value.get("url"), value.get("uri")]
        )
    return _dedupe(value)


def _normalize_image_post(image_post: dict[str, Any] | None) -> dict[str, Any]:
    if not image_post:
        return {"title": None, "images": []}
    images = []
    for image_item in image_post.get("images") or image_post.get("imageList") or []:
        if not isinstance(image_item, dict):
            continue
        image_url = (
            image_item.get("imageURL")
            or image_item.get("imageUrl")
            or image_item.get("displayImage")
            or image_item.get("originImage")
        )
        thumbnail = image_item.get("thumbnail") or image_item.get("thumb")
        images.append(
            {
                "urls": _image_url_list(image_url),
                "thumbnail_urls": _image_url_list(thumbnail),
                "width": image_item.get("imageWidth") or image_item.get("width"),
                "height": image_item.get("imageHeight") or image_item.get("height"),
            }
        )
    return {
        "title": image_post.get("title"),
        "images": images,
    }


def _normalize_embed_video_data(video_data: dict[str, Any]) -> dict[str, Any]:
    item = video_data.get("itemInfos") or {}
    author = video_data.get("authorInfos") or {}
    stats = video_data.get("authorStats") or {}
    music = video_data.get("musicInfos") or {}
    video = item.get("video") or {}
    meta = video.get("videoMeta") or {}
    image_post = _normalize_image_post(video_data.get("imagePostInfo"))
    video_id = item.get("id")
    author_unique_id = author.get("uniqueId")
    challenges = [
        c.get("challengeName") or c.get("title")
        for c in (video_data.get("challengeInfoList") or [])
        if isinstance(c, dict)
    ]
    return {
        "id": video_id,
        "url": _canonical_video_url(str(video_id), author_unique_id) if video_id else None,
        "description": item.get("text"),
        "created_at": item.get("createTime"),
        "author": _normalize_user(author, stats),
        "music": _normalize_music(music),
        "stats": {
            "likes": _maybe_int(item.get("diggCount")),
            "comments": _maybe_int(item.get("commentCount")),
            "shares": _maybe_int(item.get("shareCount")),
            "plays": _maybe_int(item.get("playCount")),
        },
        "video": {
            "play_urls": _dedupe(video.get("urls")),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "ratio": meta.get("ratio"),
            "duration": meta.get("duration"),
            "covers": _dedupe(item.get("covers")),
            "origin_covers": _dedupe(item.get("coversOrigin")),
            "dynamic_covers": _dedupe(item.get("coversDynamic")),
            "share_covers": _dedupe(item.get("shareCover")),
        },
        "post_type": "image" if image_post["images"] else "video",
        "images": image_post["images"],
        "image_post_title": image_post["title"],
        "hashtags": _dedupe([*challenges, *_hashtags_from(video_data.get("textExtra"))]),
        "location_created": item.get("locationCreated"),
        "viewer_region": item.get("viewerRegion"),
        "stitch_enabled": item.get("stitchEnabled"),
        "share_enabled": item.get("shareEnabled"),
        "is_ad": item.get("isAd"),
        "is_original": item.get("isOriginal"),
        "secret": item.get("secret"),
        "for_friends": item.get("forFriend"),
        "source": "embed_page",
    }


def _normalize_web_item(item: dict[str, Any]) -> dict[str, Any]:
    author = item.get("author") or {}
    stats = item.get("stats") or {}
    music = item.get("music") or {}
    video = item.get("video") or {}
    image_post = _normalize_image_post(item.get("imagePost") or item.get("imagePostInfo"))
    video_id = item.get("id")
    author_unique_id = author.get("uniqueId")
    return {
        "id": video_id,
        "url": _canonical_video_url(str(video_id), author_unique_id) if video_id else None,
        "description": item.get("desc"),
        "created_at": item.get("createTime"),
        "author": _normalize_user(author),
        "music": _normalize_music(music),
        "stats": {
            "likes": _maybe_int(stats.get("diggCount")),
            "comments": _maybe_int(stats.get("commentCount")),
            "shares": _maybe_int(stats.get("shareCount")),
            "plays": _maybe_int(stats.get("playCount")),
            "collects": _maybe_int(stats.get("collectCount")),
        },
        "video": {
            "play_urls": _dedupe([video.get("playAddr"), video.get("downloadAddr")]),
            "width": video.get("width"),
            "height": video.get("height"),
            "ratio": video.get("ratio"),
            "duration": video.get("duration"),
            "covers": _dedupe([video.get("cover")]),
            "origin_covers": _dedupe([video.get("originCover")]),
            "dynamic_covers": _dedupe([video.get("dynamicCover")]),
            "format": video.get("format"),
            "bitrate_info": video.get("bitrateInfo") or [],
        },
        "post_type": "image" if image_post["images"] else "video",
        "images": image_post["images"],
        "image_post_title": image_post["title"],
        "hashtags": _dedupe(
            [
                *(c.get("title") for c in (item.get("challenges") or []) if isinstance(c, dict)),
                *_hashtags_from(item.get("textExtra")),
            ]
        ),
        "location_created": item.get("locationCreated"),
        "is_ad": item.get("isAd"),
        "secret": item.get("secret"),
        "for_friends": item.get("forFriend"),
        "source": "web_state",
    }


def _profile_from_frontity(text: str, username: str) -> dict[str, Any]:
    route = _frontity_route_data(_extract_frontity_state(text))
    user_info = route.get("userInfo") or {}
    if not user_info:
        return {}
    user = _normalize_user(user_info)
    recent = [
        _normalize_video_list_item(item, user.get("username") or username)
        for item in (route.get("videoList") or [])
        if isinstance(item, dict)
    ]
    user["recent_videos"] = recent
    user["source"] = "embed_page"
    return user


def _profile_from_sigi(text: str, username: str) -> dict[str, Any]:
    state = _extract_sigi_state(text)
    users = ((state.get("UserModule") or {}).get("users") or {})
    stats_by_user = ((state.get("UserModule") or {}).get("stats") or {})
    user = users.get(username) or next(iter(users.values()), {})
    if not user:
        return {}
    stats = stats_by_user.get(user.get("uniqueId") or username) or {}
    out = _normalize_user(user, stats)
    items = state.get("ItemModule") or {}
    out["recent_videos"] = [
        _normalize_web_item(item) for item in items.values() if isinstance(item, dict)
    ]
    out["source"] = "web_state"
    return out


def _profile_from_universal(text: str, username: str) -> dict[str, Any]:
    scope = _default_scope(_extract_universal_state(text))
    detail = scope.get("webapp.user-detail") or {}
    user_info = detail.get("userInfo") or {}
    user = user_info.get("user") or {}
    stats = user_info.get("stats") or {}
    if not user:
        return {}
    out = _normalize_user(user, stats)
    post_data = scope.get("webapp.user-post") or {}
    out["recent_videos"] = [
        _normalize_web_item(item)
        for item in (post_data.get("itemList") or [])
        if isinstance(item, dict)
    ]
    out["source"] = "web_state"
    return out


def _profile_from_oembed(username: str, embed: dict[str, Any]) -> dict[str, Any]:
    summary = _oembed_summary(embed)
    if not summary:
        return {}
    return {
        "username": summary.get("unique_id") or username,
        "name": summary.get("author_name"),
        "id": None,
        "sec_uid": None,
        "verified": None,
        "signature": None,
        "is_private": None,
        "followers": None,
        "following": None,
        "likes": None,
        "videos": None,
        "digg_count": None,
        "avatar": None,
        "avatars": [],
        "url": summary.get("author_url") or PROFILE_URL.format(username=username),
        "recent_videos": [],
        "source": "oembed",
    }


def _video_from_frontity(text: str) -> dict[str, Any]:
    route = _frontity_route_data(_extract_frontity_state(text))
    video_data = route.get("videoData") or {}
    return _normalize_embed_video_data(video_data) if video_data else {}


def _video_from_sigi(text: str, video_id: str) -> dict[str, Any]:
    state = _extract_sigi_state(text)
    item = (state.get("ItemModule") or {}).get(video_id)
    return _normalize_web_item(item) if item else {}


def _video_from_universal(text: str) -> dict[str, Any]:
    scope = _default_scope(_extract_universal_state(text))
    detail = scope.get("webapp.video-detail") or {}
    item = ((detail.get("itemInfo") or {}).get("itemStruct") or {})
    return _normalize_web_item(item) if item else {}


def _video_from_oembed(
    url_or_id: str, embed: dict[str, Any], author_unique_id: str | None = None
) -> dict[str, Any]:
    summary = _oembed_summary(embed)
    if not summary:
        return {}
    video_id = summary.get("video_id") or _video_id_from(url_or_id)
    author_url = summary.get("author_url")
    if author_url:
        author_unique_id = _normalize_username(author_url)
    if author_unique_id and not author_url:
        author_url = f"{BASE_URL}/@{author_unique_id}"
    return {
        "id": video_id,
        "url": _canonical_video_url(str(video_id), author_unique_id) if video_id else url_or_id,
        "description": summary.get("title"),
        "created_at": None,
        "author": {
            "username": author_unique_id,
            "name": summary.get("author_name"),
            "url": author_url,
        },
        "music": {},
        "stats": {
            "likes": None,
            "comments": None,
            "shares": None,
            "plays": None,
        },
        "video": {
            "play_urls": [],
            "width": None,
            "height": None,
            "ratio": None,
            "duration": None,
            "covers": _dedupe([summary.get("thumbnail_url")]),
            "origin_covers": [],
            "dynamic_covers": [],
            "share_covers": [],
        },
        "post_type": "unknown",
        "images": [],
        "image_post_title": None,
        "hashtags": [],
        "source": "oembed",
    }


def _enrich_from_profile_embed(data: dict[str, Any], video_id: str, username: str) -> dict[str, Any]:
    """Fill oEmbed-only results from the creator embed when it lists this video.

    TikTok's video embed page is now client-rendered and its normal video page
    is login-gated, but the creator embed still lists ~10 recent videos with
    descriptions, covers, play counts, and signed MP4 URLs.
    """
    try:
        resp = get(PROFILE_EMBED_URL.format(username=quote(username)), headers=_tt_headers())
        profile_data = _profile_from_frontity(resp.text, username)
    except Exception:  # noqa: BLE001 - enrichment only.
        return data
    match = next(
        (v for v in profile_data.get("recent_videos") or [] if str(v.get("id")) == video_id),
        None,
    )
    if not match:
        return data
    author = {k: v for k, v in profile_data.items() if k not in {"recent_videos", "source"}}
    video = data.setdefault("video", {})
    data.update(
        {
            "description": match.get("description") or data.get("description"),
            "author": author,
            "url": match.get("url") or data.get("url"),
            "post_type": "video",
            "source": "oembed+creator_embed",
        }
    )
    data.setdefault("stats", {})["plays"] = match.get("play_count")
    video["play_urls"] = _dedupe([match.get("play_url")])
    video["covers"] = _dedupe([match.get("cover"), *(video.get("covers") or [])])
    video["origin_covers"] = _dedupe([match.get("origin_cover")])
    video["dynamic_covers"] = _dedupe([match.get("dynamic_cover")])
    video["width"] = match.get("width")
    video["height"] = match.get("height")
    video["ratio"] = match.get("ratio")
    return data


def _with_embed(data: dict[str, Any], embed: dict[str, Any]) -> dict[str, Any]:
    summary = _oembed_summary(embed)
    if summary:
        data["embed"] = summary
    return data


def oembed(url: str) -> dict[str, Any]:
    """Fetch TikTok's official oEmbed payload for a profile or video URL."""
    return _oembed_summary(_oembed(url))


def profile(username: str) -> dict[str, Any]:
    """Fetch a TikTok creator profile and recent embed-visible videos."""
    username = _normalize_username(username)
    url = PROFILE_URL.format(username=quote(username))
    embed_url = PROFILE_EMBED_URL.format(username=quote(username))

    page_error: Exception | None = None
    page_data: dict[str, Any] = {}
    try:
        resp = get(embed_url, headers=_tt_headers())
        text = resp.text
        page_data = (
            _profile_from_frontity(text, username)
            or _profile_from_universal(text, username)
            or _profile_from_sigi(text, username)
        )
    except Exception as e:  # noqa: BLE001 - fall back to official oEmbed.
        page_error = e

    embed = _safe_oembed(url)
    if page_data:
        return _with_embed(page_data, embed)
    if embed:
        return _with_embed(_profile_from_oembed(username, embed), embed)
    if isinstance(page_error, FetchError):
        raise page_error
    if page_error:
        raise RuntimeError(f"Could not parse TikTok profile data for {username!r}: {page_error}")
    raise RuntimeError(f"Could not find TikTok profile data for {username!r}.")


def videos(username: str, limit: int = 10) -> dict[str, Any]:
    """List the recent videos exposed by TikTok's creator embed."""
    username = _normalize_username(username)
    data = profile(username)
    items = (data.get("recent_videos") or [])[:limit]
    return {
        "username": data.get("username") or username,
        "url": data.get("url") or PROFILE_URL.format(username=username),
        "source": data.get("source"),
        "count": len(items),
        "limit": limit,
        "note": "TikTok creator embeds expose up to 10 recent videos.",
        "videos": items,
    }


def video(url_or_id: str) -> dict[str, Any]:
    """Fetch a TikTok video by full URL, embed URL, or bare numeric video ID."""
    raw = url_or_id.strip()
    video_id = _video_id_from(raw)
    if not video_id and raw.startswith("http"):
        try:
            resolved = get(raw, headers=_tt_headers(), allow_redirects=True).url
            decoded_redirect = _first(parse_qs(urlparse(resolved).query).get("redirect_url"))
            video_id = _video_id_from(unquote(decoded_redirect or resolved))
            raw = unquote(decoded_redirect or resolved)
        except Exception:
            video_id = None
    if not video_id:
        raise RuntimeError(
            "TikTok video lookup needs a full video URL, an embed URL, or a bare numeric video ID."
        )

    embed_page = VIDEO_EMBED_URL.format(video_id=video_id)
    page_error: Exception | None = None
    page_data: dict[str, Any] = {}
    try:
        resp = get(embed_page, headers=_tt_headers())
        text = resp.text
        page_data = (
            _video_from_frontity(text)
            or _video_from_universal(text)
            or _video_from_sigi(text, video_id)
        )
    except Exception as e:  # noqa: BLE001 - oEmbed may still cover full URLs.
        page_error = e

    author_username = (page_data.get("author") or {}).get("username") or _author_from_url(raw)
    canonical_url = raw if raw.startswith("http") and "/video/" in raw else None
    canonical_url = canonical_url or _canonical_video_url(video_id, author_username)
    embed = _safe_oembed(_oembed_video_url(video_id, author_username))

    if page_data:
        if not page_data.get("url"):
            page_data["url"] = canonical_url
        return _with_embed(page_data, embed)
    if embed:
        data = _video_from_oembed(canonical_url, embed, author_username)
        author_username = (data.get("author") or {}).get("username")
        if author_username:
            data = _enrich_from_profile_embed(data, video_id, author_username)
        if data.get("source") == "oembed":
            data["note"] = (
                "TikTok now client-renders video embeds and login-gates video pages; "
                "only oEmbed data is available. Pass a full @user/video URL to enrich "
                "from the creator's recent-video embed when the video is recent."
            )
        return _with_embed(data, embed)
    if isinstance(page_error, FetchError):
        raise page_error
    if page_error:
        raise RuntimeError(f"Could not parse TikTok video data for {video_id!r}: {page_error}")
    raise RuntimeError(f"Could not find TikTok video data for {video_id!r}.")
