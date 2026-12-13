"""Threads lookups via public web-rendered data.

Threads does not provide an unauthenticated public REST API for arbitrary
profiles. The web app does, however, server-render public profile, tab, search,
and post data into Relay prefetch JSON for logged-out visitors. This module
parses that data and falls back to OpenGraph metadata when the richer payload is
not present.
"""

from __future__ import annotations

import html as html_mod
import json
import re
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from .http import get

BASE_URL = "https://www.threads.com"
PROFILE_URL = BASE_URL + "/@{username}"
POST_BY_CODE_URL = BASE_URL + "/t/{code}"
SEARCH_URL = BASE_URL + "/search"

_META_RE = re.compile(
    r'<meta\s+(?:property|name)="([^"]+)"\s+content="([^"]*)"', re.IGNORECASE
)
_JSON_SCRIPT_RE = re.compile(
    r"<script\b(?=[^>]*type=[\"']application/json[\"'])(?=[^>]*data-sjs)[^>]*>"
    r"(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
_TITLE_USER_RE = re.compile(r"^(?P<name>.*?)\s+\(@(?P<username>[^)]+)\)")
_PROFILE_COUNT_RE = re.compile(r"(?P<count>[\d,.]+[KMB]?)\s+(?P<label>Followers|Threads)", re.I)


def _headers() -> dict[str, str]:
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": BASE_URL + "/",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Upgrade-Insecure-Requests": "1",
    }


def _parse_meta(text: str) -> dict[str, str]:
    return {
        key.lower(): html_mod.unescape(value)
        for key, value in _META_RE.findall(text)
    }


def _json_scripts(text: str) -> list[Any]:
    out: list[Any] = []
    for raw in _JSON_SCRIPT_RE.findall(text):
        try:
            out.append(json.loads(html_mod.unescape(raw)))
        except json.JSONDecodeError:
            continue
    return out


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _clean_username(value: str) -> str:
    value = value.strip()
    if value.startswith(("http://", "https://")) or value.startswith(("threads.com/", "www.threads.com/")):
        url = value if value.startswith(("http://", "https://")) else "https://" + value
        parts = [unquote(p) for p in urlparse(url).path.split("/") if p]
        for part in parts:
            if part.startswith("@"):
                return part[1:]
    return value.lstrip("@").strip("/")


def _profile_page_url(username: str, tab: str | None = None) -> str:
    username = quote(_clean_username(username))
    url = PROFILE_URL.format(username=username)
    return f"{url}/{tab}" if tab else url


def _post_code(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise ValueError("Post code or URL is required.")
    if raw.startswith(("http://", "https://")) or raw.startswith(("threads.com/", "www.threads.com/")):
        url = raw if raw.startswith(("http://", "https://")) else "https://" + raw
        parts = [unquote(p) for p in urlparse(url).path.split("/") if p]
    else:
        parts = [unquote(p) for p in raw.strip("/").split("/") if p]

    for marker in ("post", "t"):
        if marker in parts:
            idx = parts.index(marker)
            if idx + 1 < len(parts):
                return parts[idx + 1]
    if len(parts) == 1 and not parts[0].startswith("@"):
        return parts[0]
    raise ValueError(
        "Could not extract a Threads post code. Use a full URL or the code after /post/."
    )


def _post_page_url(value: str) -> str:
    if value.strip().startswith(("http://", "https://")):
        return value.strip()
    return POST_BY_CODE_URL.format(code=quote(_post_code(value)))


def _compact_count(value: str | None) -> int | None:
    if not value:
        return None
    cleaned = value.strip().replace(",", "")
    multiplier = 1
    if cleaned[-1:].upper() == "K":
        multiplier = 1_000
        cleaned = cleaned[:-1]
    elif cleaned[-1:].upper() == "M":
        multiplier = 1_000_000
        cleaned = cleaned[:-1]
    elif cleaned[-1:].upper() == "B":
        multiplier = 1_000_000_000
        cleaned = cleaned[:-1]
    try:
        return int(float(cleaned) * multiplier)
    except ValueError:
        return None


def _text_from_fragments(container: dict[str, Any] | None) -> str | None:
    fragments = ((container or {}).get("text_fragments") or {}).get("fragments") or []
    pieces = [f.get("plaintext") for f in fragments if isinstance(f, dict) and f.get("plaintext")]
    return "".join(pieces) if pieces else None


def _entities_from_fragments(container: dict[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    fragments = ((container or {}).get("text_fragments") or {}).get("fragments") or []
    links: list[dict[str, Any]] = []
    mentions: list[dict[str, Any]] = []
    for fragment in fragments:
        if not isinstance(fragment, dict):
            continue
        link = fragment.get("link_fragment")
        if isinstance(link, dict):
            links.append(
                {
                    "text": link.get("display_text") or fragment.get("plaintext"),
                    "url": link.get("uri"),
                }
            )
        mention = fragment.get("mention_fragment")
        if isinstance(mention, dict):
            mentions.append(
                {
                    "username": mention.get("username"),
                    "id": mention.get("user_id") or mention.get("id"),
                    "text": fragment.get("plaintext"),
                }
            )
    return {"links": links, "mentions": mentions}


def _best_profile_pic(user: dict[str, Any]) -> str | None:
    versions = user.get("hd_profile_pic_versions") or []
    if versions:
        best = max(
            (v for v in versions if isinstance(v, dict) and v.get("url")),
            key=lambda v: (v.get("width") or 0) * (v.get("height") or 0),
            default=None,
        )
        if best:
            return best.get("url")
    return user.get("profile_pic_url")


def _normalize_user(user: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(user, dict):
        return None
    return {
        "id": user.get("id") or user.get("pk"),
        "pk": user.get("pk"),
        "username": user.get("username"),
        "full_name": user.get("full_name"),
        "is_verified": user.get("is_verified"),
        "is_private": user.get("text_post_app_is_private"),
        "profile_pic": user.get("profile_pic_url"),
    }


def _profile_tags(user: dict[str, Any]) -> list[dict[str, Any]]:
    edges = ((user.get("profile_tags") or {}).get("edges") or [])
    tags = []
    for edge in edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if isinstance(node, dict):
            tags.append(
                {
                    "id": node.get("id"),
                    "name": node.get("name"),
                    "display_name": node.get("display_name"),
                    "is_community": node.get("is_community"),
                }
            )
    return tags


def _normalize_profile_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "username": user.get("username"),
        "full_name": user.get("full_name"),
        "id": user.get("id") or user.get("pk"),
        "pk": user.get("pk"),
        "is_private": user.get("text_post_app_is_private"),
        "is_verified": user.get("is_verified"),
        "biography": user.get("biography") or _text_from_fragments(user.get("text_app_biography")),
        "followers": user.get("follower_count"),
        "profile_pic": _best_profile_pic(user),
        "profile_pic_versions": user.get("hd_profile_pic_versions") or [],
        "bio_links": user.get("bio_links") or [],
        "profile_tags": _profile_tags(user),
    }


def _looks_like_profile_user(value: dict[str, Any]) -> bool:
    return (
        bool(value.get("username"))
        and "follower_count" in value
        and ("profile_pic_url" in value or "hd_profile_pic_versions" in value)
    )


def _find_profile_user(objects: list[Any]) -> dict[str, Any] | None:
    for obj in objects:
        for item in _walk(obj):
            user = item.get("user")
            if isinstance(user, dict) and _looks_like_profile_user(user):
                return user
    for obj in objects:
        for item in _walk(obj):
            if _looks_like_profile_user(item):
                return item
    return None


def _media_data_has_threads(media_data: dict[str, Any]) -> bool:
    for edge in media_data.get("edges") or []:
        node = edge.get("node") if isinstance(edge, dict) else None
        if isinstance(node, dict) and isinstance(node.get("thread_items"), list):
            return True
    return False


def _find_media_data(objects: list[Any]) -> dict[str, Any] | None:
    for obj in objects:
        for item in _walk(obj):
            media_data = item.get("mediaData")
            if isinstance(media_data, dict) and _media_data_has_threads(media_data):
                return media_data
    return None


def _find_search_results(objects: list[Any]) -> dict[str, Any] | None:
    for obj in objects:
        for item in _walk(obj):
            results = item.get("searchResults")
            if isinstance(results, dict) and isinstance(results.get("edges"), list):
                return results
    return None


def _find_post(objects: list[Any], code: str) -> dict[str, Any] | None:
    for obj in objects:
        for item in _walk(obj):
            if item.get("code") == code and item.get("pk") and item.get("user"):
                return item
    return None


def _first_url(items: list[dict[str, Any]]) -> str | None:
    for item in items:
        if item.get("url"):
            return item["url"]
    return None


def _image_candidates(value: dict[str, Any] | None) -> list[dict[str, Any]]:
    candidates = ((value or {}).get("candidates") or [])
    out = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not candidate.get("url"):
            continue
        out.append(
            {
                "url": candidate.get("url"),
                "width": candidate.get("width"),
                "height": candidate.get("height"),
            }
        )
    return out


def _video_versions(value: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out = []
    for version in value or []:
        if not isinstance(version, dict) or not version.get("url"):
            continue
        out.append(
            {
                "url": version.get("url"),
                "type": version.get("type"),
                "width": version.get("width"),
                "height": version.get("height"),
            }
        )
    return out


def _normalize_media_piece(post: dict[str, Any]) -> dict[str, Any]:
    images = _image_candidates(post.get("image_versions2"))
    videos = _video_versions(post.get("video_versions"))
    media_type = "video" if videos else "image" if images else "text"
    return {
        "id": post.get("id"),
        "pk": post.get("pk"),
        "code": post.get("code"),
        "type": media_type,
        "media_type": post.get("media_type"),
        "image": _first_url(images),
        "images": images,
        "video": _first_url(videos),
        "videos": videos,
        "width": post.get("original_width"),
        "height": post.get("original_height"),
        "accessibility_caption": post.get("accessibility_caption"),
    }


def _normalize_link_preview(preview: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(preview, dict):
        return None
    url = preview.get("url")
    original_url = url
    if url:
        parsed = urlparse(url)
        if parsed.netloc.endswith("threads.com") and parsed.path == "/":
            original_url = (parse_qs(parsed.query).get("u") or [url])[0]
    return {
        "url": url,
        "original_url": original_url,
        "display_url": preview.get("display_url"),
        "title": preview.get("title"),
        "description": preview.get("description"),
        "image": preview.get("image_url"),
        "favicon": preview.get("favicon_url"),
    }


def _post_permalink(post: dict[str, Any], author: dict[str, Any] | None) -> str | None:
    if post.get("canonical_url"):
        return post["canonical_url"]
    code = post.get("code")
    username = (author or {}).get("username")
    if code and username:
        return f"{BASE_URL}/@{username}/post/{code}"
    if code:
        return POST_BY_CODE_URL.format(code=quote(code))
    return None


def _normalize_post(post: dict[str, Any], *, include_related: bool = True) -> dict[str, Any]:
    info = post.get("text_post_app_info") or {}
    author = _normalize_user(post.get("user"))
    text = (
        ((post.get("caption") or {}).get("text"))
        or _text_from_fragments(info)
        or ""
    )
    images = _image_candidates(post.get("image_versions2"))
    videos = _video_versions(post.get("video_versions"))
    carousel = [
        _normalize_media_piece(item)
        for item in (post.get("carousel_media") or [])
        if isinstance(item, dict)
    ]
    media: list[dict[str, Any]] = []
    if carousel:
        media.append({"type": "carousel", "children": carousel})
    elif videos:
        media.append(
            {
                "type": "video",
                "url": _first_url(videos),
                "thumbnail": _first_url(images),
                "variants": videos,
            }
        )
    elif images:
        media.append({"type": "image", "url": _first_url(images), "variants": images})

    share_info = info.get("share_info") or {}
    link_preview = _normalize_link_preview(
        info.get("link_preview_attachment") or info.get("link_preview_response")
    )
    normalized = {
        "id": post.get("id"),
        "pk": post.get("pk"),
        "code": post.get("code"),
        "url": _post_permalink(post, author),
        "created_at": post.get("taken_at"),
        "text": text,
        "author": author,
        "is_paid_partnership": post.get("is_paid_partnership"),
        "is_reply": info.get("is_reply"),
        "reply_to_author": _normalize_user(info.get("reply_to_author")),
        "reply_control": info.get("reply_control"),
        "like_count": post.get("like_count"),
        "reply_count": info.get("direct_reply_count") or post.get("reply_count"),
        "repost_count": info.get("repost_count"),
        "reshare_count": info.get("reshare_count"),
        "quote_count": info.get("quote_count"),
        "view_count": (
            info.get("public_view_count_card_attachment_info") or {}
        ).get("view_count"),
        "media_type": post.get("media_type"),
        "width": post.get("original_width"),
        "height": post.get("original_height"),
        "accessibility_caption": post.get("accessibility_caption"),
        "image": _first_url(images),
        "images": images,
        "video": _first_url(videos),
        "videos": videos,
        "carousel": carousel,
        "media": media,
        "link_preview": link_preview,
        "entities": _entities_from_fragments(info),
        "pinned": info.get("pinned_post_info"),
        "unavailable_reason": info.get("post_unavailable_reason"),
    }
    if include_related:
        quoted = share_info.get("quoted_post") or share_info.get("quoted_attachment_post")
        reposted = share_info.get("reposted_post")
        normalized["quoted_post"] = (
            _normalize_post(quoted, include_related=False) if isinstance(quoted, dict) else None
        )
        normalized["reposted_post"] = (
            _normalize_post(reposted, include_related=False) if isinstance(reposted, dict) else None
        )
    return normalized


def _normalize_thread_node(node: dict[str, Any]) -> dict[str, Any]:
    posts = []
    for item in node.get("thread_items") or []:
        if not isinstance(item, dict):
            continue
        post = item.get("post")
        if isinstance(post, dict):
            posts.append(_normalize_post(post))
    return {
        "id": node.get("id"),
        "type": node.get("__typename") or node.get("thread_type"),
        "posts": posts,
        "root": posts[0] if posts else None,
    }


def _threads_from_media_data(media_data: dict[str, Any] | None, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    if not media_data:
        return [], None
    threads = []
    for edge in media_data.get("edges") or []:
        node = edge.get("node") if isinstance(edge, dict) else None
        if isinstance(node, dict):
            threads.append(_normalize_thread_node(node))
            if len(threads) >= limit:
                break
    return threads, media_data.get("page_info")


def _threads_from_search_results(results: dict[str, Any] | None, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    if not results:
        return [], None
    threads = []
    for edge in results.get("edges") or []:
        node = edge.get("node") if isinstance(edge, dict) else None
        thread = node.get("thread") if isinstance(node, dict) else None
        if isinstance(thread, dict):
            threads.append(_normalize_thread_node(thread))
            if len(threads) >= limit:
                break
    return threads, results.get("page_info")


def _og_profile(username: str, html: str) -> dict[str, Any]:
    metas = _parse_meta(html)
    title = metas.get("og:title") or metas.get("twitter:title") or ""
    desc = metas.get("og:description") or metas.get("description") or ""
    match = _TITLE_USER_RE.search(title)
    counts: dict[str, int | None] = {}
    for count_match in _PROFILE_COUNT_RE.finditer(desc):
        label = count_match.group("label").lower()
        counts[label] = _compact_count(count_match.group("count"))
    return {
        "username": (match.group("username") if match else _clean_username(username)),
        "full_name": match.group("name") if match else None,
        "id": None,
        "pk": None,
        "is_private": None,
        "is_verified": None,
        "biography": desc,
        "followers": counts.get("followers"),
        "posts": counts.get("threads"),
        "profile_pic": metas.get("og:image") or metas.get("twitter:image"),
        "profile_pic_versions": [],
        "bio_links": [],
        "profile_tags": [],
        "source": "og",
    }


def _og_post(code: str, html: str) -> dict[str, Any]:
    metas = _parse_meta(html)
    title = metas.get("og:title") or metas.get("twitter:title") or ""
    author = None
    match = _TITLE_USER_RE.search(title)
    if match:
        author = {
            "id": None,
            "pk": None,
            "username": match.group("username"),
            "full_name": match.group("name"),
            "is_verified": None,
            "is_private": None,
            "profile_pic": metas.get("og:image") or metas.get("twitter:image"),
        }
    image = metas.get("og:image") or metas.get("twitter:image")
    return {
        "id": None,
        "pk": None,
        "code": code,
        "url": metas.get("og:url") or POST_BY_CODE_URL.format(code=quote(code)),
        "created_at": None,
        "text": metas.get("og:description") or metas.get("description"),
        "author": author,
        "like_count": None,
        "reply_count": None,
        "repost_count": None,
        "reshare_count": None,
        "quote_count": None,
        "media_type": None,
        "image": image,
        "images": [{"url": image, "width": None, "height": None}] if image else [],
        "video": None,
        "videos": [],
        "carousel": [],
        "media": [{"type": "image", "url": image, "variants": []}] if image else [],
        "link_preview": None,
        "entities": {"links": [], "mentions": []},
        "source": "og",
    }


def profile(username: str) -> dict[str, Any]:
    """Fetch a Threads profile with the first server-rendered thread batch."""
    username = _clean_username(username)
    url = _profile_page_url(username)
    resp = get(url, headers=_headers())
    objects = _json_scripts(resp.text)
    user = _find_profile_user(objects)
    if not user:
        out = _og_profile(username, resp.text)
        out.update({"url": url, "recent_threads": [], "page_info": None})
        return out

    media_data = _find_media_data(objects)
    recent_threads, page_info = _threads_from_media_data(media_data, limit=4)
    out = _normalize_profile_user(user)
    out.update(
        {
            "url": _profile_page_url(out["username"] or username),
            "source": "relay",
            "recent_threads": recent_threads,
            "page_info": page_info,
        }
    )
    return out


def _tab(username: str, tab: str, limit: int) -> dict[str, Any]:
    username = _clean_username(username)
    url = _profile_page_url(username, None if tab == "posts" else tab)
    resp = get(url, headers=_headers())
    media_data = _find_media_data(_json_scripts(resp.text))
    threads, page_info = _threads_from_media_data(media_data, limit=limit)
    return {
        "username": username,
        "tab": tab,
        "source": url,
        "mode": "http",
        "count": len(threads),
        "page_info": page_info,
        "threads": threads,
    }


def posts(username: str, limit: int = 24) -> dict[str, Any]:
    """List public profile threads from the logged-out first page."""
    return _tab(username, "posts", limit)


def replies(username: str, limit: int = 24) -> dict[str, Any]:
    """List public replies from /@user/replies."""
    return _tab(username, "replies", limit)


def media(username: str, limit: int = 24) -> dict[str, Any]:
    """List public media threads from /@user/media."""
    return _tab(username, "media", limit)


def reposts(username: str, limit: int = 24) -> dict[str, Any]:
    """List public reposts from /@user/reposts."""
    return _tab(username, "reposts", limit)


def post(value: str) -> dict[str, Any]:
    """Fetch a Threads post by URL or shortcode."""
    code = _post_code(value)
    resp = get(_post_page_url(value), headers=_headers())
    objects = _json_scripts(resp.text)
    found = _find_post(objects, code)
    if not found:
        return _og_post(code, resp.text)
    out = _normalize_post(found)
    out["source"] = "relay"
    return out


def search(query: str, limit: int = 24) -> dict[str, Any]:
    """Search public Threads posts from the logged-out search page."""
    resp = get(SEARCH_URL, params={"q": query}, headers=_headers())
    results = _find_search_results(_json_scripts(resp.text))
    threads, page_info = _threads_from_search_results(results, limit=limit)
    return {
        "query": query,
        "source": SEARCH_URL,
        "mode": "http",
        "count": len(threads),
        "page_info": page_info,
        "threads": threads,
    }
