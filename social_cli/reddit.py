"""Reddit lookups via public embed pages.

Reddit no longer serves its normal pages to logged-out clients, but the embed
pages it offers to third-party sites (``embed.reddit.com``) are still
server-rendered HTML. They cover single posts and a subreddit's default feed.
There is no embed for users, search, rules or comment threads.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any, Iterator
from urllib.parse import urlparse

from .http import FetchError, get

BASE_URL = "https://www.reddit.com"
EMBED_URL = "https://embed.reddit.com"

_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "source", "track", "wbr",
}
_BLOCK_TAGS = {
    "p", "div", "ul", "ol", "pre", "blockquote", "table", "tr",
    "h1", "h2", "h3", "h4", "h5", "h6",
}


class _Node:
    def __init__(self, tag: str, attrs: dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[_Node | str] = []

    def walk(self) -> Iterator[_Node]:
        yield self
        for child in self.children:
            if isinstance(child, _Node):
                yield from child.walk()

    def find(self, tag: str | None = None, **attrs: str) -> _Node | None:
        return next(self.find_all(tag, **attrs), None)

    def find_all(self, tag: str | None = None, **attrs: str) -> Iterator[_Node]:
        """Match by tag and attributes. ``data_testid`` means ``data-testid``."""
        for node in self.walk():
            if tag and node.tag != tag:
                continue
            if all(node.attrs.get(k.replace("_", "-")) == v for k, v in attrs.items()):
                yield node

    def text(self) -> str:
        parts = [c if isinstance(c, str) else c.text() for c in self.children]
        return " ".join("".join(parts).split())


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("", {})
        self._stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {k: v or "" for k, v in attrs})
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                del self._stack[i:]
                return

    def handle_data(self, data: str) -> None:
        self._stack[-1].children.append(data)


def _parse(html_text: str) -> _Node:
    builder = _TreeBuilder()
    builder.feed(html_text)
    builder.close()
    return builder.root


def _headers() -> dict[str, str]:
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }


def _fetch(path: str) -> _Node:
    try:
        resp = get(f"{EMBED_URL}{path}", headers=_headers())
    except FetchError as e:
        if e.status in {403, 429}:
            e.hint = "Reddit blocked or rate-limited this request. Wait a minute and try again."
        raise
    return _parse(resp.text)


def _parts(value: str) -> list[str]:
    value = value.strip()
    parsed = urlparse(value)
    path = parsed.path if parsed.netloc else value
    return [p for p in path.strip("/").split("/") if p]


def _subreddit_name(value: str) -> str:
    parts = _parts(value)
    lower = [p.lower() for p in parts]
    name = ""
    if "r" in lower and lower.index("r") + 1 < len(parts):
        name = parts[lower.index("r") + 1]
    elif len(parts) == 1:
        name = parts[0]
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"Could not parse subreddit from {value!r}.")
    return name


def _post_ref(value: str) -> tuple[str, str]:
    """Return ``(subreddit, post_id)``.

    The embed resolves a post by ID whatever subreddit is in the path, so a
    bare ID uses a placeholder.
    """
    parts = _parts(value)
    lower = [p.lower() for p in parts]
    subreddit, post_id = "reddit", ""
    if "comments" in lower and lower.index("comments") + 1 < len(parts):
        idx = lower.index("comments")
        post_id = parts[idx + 1]
        if idx >= 2 and lower[idx - 2] == "r":
            subreddit = parts[idx - 1]
    elif len(parts) == 1:
        post_id = parts[0]
    post_id = post_id.removeprefix("t3_")
    if not (post_id.isalnum() and _NAME_RE.fullmatch(subreddit)):
        raise ValueError("Post must be a Reddit post ID, t3_ fullname, or comments URL.")
    return subreddit, post_id


def _json_attr(node: _Node | None, name: str) -> dict[str, Any]:
    if node is None:
        return {}
    try:
        data = json.loads(node.attrs.get(name) or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _count(node: _Node | None) -> int | None:
    number = node.find("faceplate-number") if node else None
    value = number.attrs.get("number", "") if number else ""
    return int(value) if value.lstrip("-").isdigit() else None


def _body_text(node: _Node) -> str:
    def render(n: _Node, pre: bool) -> str:
        pre = pre or n.tag == "pre"
        out = []
        for child in n.children:
            if isinstance(child, str):
                out.append(child if pre else re.sub(r"\s+", " ", child))
            else:
                out.append(render(child, pre))
        text = "".join(out)
        if n.tag == "br":
            return "\n"
        if n.tag == "li":
            return f"\n- {text.strip()}"
        if n.tag in _BLOCK_TAGS:
            return f"\n\n{text if pre else text.strip()}\n\n"
        return text

    text = render(node, False)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", text)).strip()


def _largest_src(img: _Node) -> str:
    best_url, best_width = img.attrs.get("src", ""), 0
    for entry in img.attrs.get("srcset", "").split(","):
        url, _, width = entry.strip().partition(" ")
        if width.endswith("w") and width[:-1].isdigit() and int(width[:-1]) > best_width:
            best_url, best_width = url, int(width[:-1])
    return best_url


def _images(node: _Node) -> list[str]:
    images: dict[str, str] = {}  # keyed by path so size variants collapse
    for img in node.find_all("img"):
        url = _largest_src(img)
        parsed = urlparse(url)
        if parsed.netloc in {"preview.redd.it", "external-preview.redd.it", "i.redd.it"}:
            images.setdefault(parsed.path, url)
    return list(images.values())


def _video(node: _Node) -> dict[str, Any] | None:
    player = node.find("shreddit-player")
    if player is None:
        return None
    media = _json_attr(player, "packaged-media-json").get("playbackMp4s") or {}
    variants = []
    for item in media.get("permutations") or []:
        source = item.get("source") or {}
        if source.get("url"):
            dims = source.get("dimensions") or {}
            variants.append(
                {
                    "url": source["url"],
                    "width": dims.get("width"),
                    "height": dims.get("height"),
                    "bitrate_bps": source.get("bitrateBps"),
                }
            )
    best = max(variants, key=lambda v: v["bitrate_bps"] or 0, default=None)
    return {
        "mp4_url": best["url"] if best else player.attrs.get("preview") or None,
        "hls_url": player.attrs.get("src") or None,
        "poster": player.attrs.get("poster") or None,
        "captions_url": player.attrs.get("caption-url") or None,
        "duration": media.get("duration"),
        "variants": variants,
    }


def _post_from(node: _Node, meta: dict[str, Any]) -> dict[str, Any]:
    """Build a post from a feed entry or a single-post embed.

    ``meta`` is the post's own JSON attribute (id, url, type, nsfw).
    """
    title = node.find("a", data_testid="post-title") or node.find("a", id="embed-title")
    author = next(
        (a.text() for a in node.find_all("a") if "/user/" in a.attrs.get("href", "") and a.text()),
        None,
    )
    post_id = str(meta.get("id") or "").removeprefix("t3_")
    # The title always links to the comments page; meta["url"] is the outbound
    # link for link posts in the single-post embed.
    href = title.attrs.get("href", "") if title else ""
    permalink = href.split("?")[0] or meta.get("url")
    path = _parts(permalink or "")
    time = node.find("faceplate-timeago")
    body = node.find("div", id=f"t3_{post_id}-post-rtjson-content")
    links = (
        [a.attrs["href"] for a in body.find_all("a") if a.attrs.get("href")] if body else []
    )
    return {
        "id": post_id,
        "title": title.text() if title else None,
        "subreddit": path[1] if len(path) > 1 and path[0] == "r" else None,
        "author": author,
        "created_at": time.attrs.get("ts") if time else None,
        "permalink": permalink,
        "url": meta.get("url") or permalink,
        "type": meta.get("type"),
        "nsfw": meta.get("nsfw"),
        "score": _count(node.find("a", data_testid="upvote")),
        "body": _body_text(body) if body else None,
        "links": links,
        "images": _images(node),
        "video": _video(node),
    }


def _screenview(page: _Node) -> dict[str, Any]:
    return _json_attr(page.find("shreddit-screenview-data"), "data")


def _subreddit_page(name: str) -> tuple[str, _Node]:
    sr = _subreddit_name(name)
    page = _fetch(f"/r/{sr}/")
    if not _screenview(page).get("subreddit"):
        raise RuntimeError(f"r/{sr} was not found or cannot be embedded.")
    return sr, page


def subreddit(name: str) -> dict[str, Any]:
    """Fetch the metadata shown in a subreddit's embed header."""
    sr, page = _subreddit_page(name)
    data = _screenview(page)["subreddit"]
    header_name = page.find("a", data_testid="subreddit-name")
    icon = page.find("a", data_testid="subreddit-icon")
    icon_img = icon.find("img") if icon else None
    display = header_name.text() if header_name else sr
    return {
        "id": data.get("id"),
        "display_name": display,
        "display_name_prefixed": f"r/{display}",
        "url": f"{BASE_URL}/r/{display}/",
        "over_18": data.get("nsfw"),
        "icon_img": icon_img.attrs.get("src") if icon_img else None,
        "weekly_visitors": _count(page.find("a", data_testid="subscribers-count")),
        "weekly_contributions": _count(page.find("a", data_testid="active-count")),
    }


def posts(name: str, *, limit: int = 25) -> dict[str, Any]:
    """List the posts in a subreddit's embed feed.

    The embed offers one page in Reddit's default order: no sorting or paging.
    """
    sr, page = _subreddit_page(name)
    items = []
    for node in page.find_all("div"):
        if not node.attrs.get("id", "").startswith("embed-feed-post-"):
            continue
        meta = _json_attr(node, "data-postdata")
        if not meta.get("promoted"):
            items.append(_post_from(node, meta))
    items = items[: max(1, limit)]
    return {"subreddit": sr, "count": len(items), "posts": items}


def post(post_or_url: str) -> dict[str, Any]:
    """Fetch a single post from its embed. Comment threads are not included."""
    sr, post_id = _post_ref(post_or_url)
    page = _fetch(f"/r/{sr}/comments/{post_id}/")
    meta = _screenview(page).get("post") or {}
    container = page.find("div", id="embed-container")
    if container is None or not meta:
        raise RuntimeError(f"Post {post_id!r} was not found or cannot be embedded.")
    out = _post_from(container, meta)
    cta = container.find("a", data_testid="cta")
    match = re.search(r"View ([\d,]+) comment", cta.text()) if cta else None
    out["num_comments"] = int(match.group(1).replace(",", "")) if match else None
    return out
