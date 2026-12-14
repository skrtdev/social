"""Reddit public embeds, search results, AI answers, and discussion pages."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

from curl_cffi.requests.exceptions import RequestException

from .http import FetchError, get
from .reddit_browser import headless_page, reddit_page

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
        if n.tag in {"script", "style", "template", "guides-source-pill"}:
            return ""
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


def post(
    post_or_url: str, *, include_comments: bool = False, limit: int = 25, browser: bool = False,
) -> dict[str, Any]:
    """Fetch a post from its embed and optionally load its visible discussion."""
    if browser and not include_comments:
        raise ValueError("Use --browser with --comments to render the discussion.")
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
    if include_comments:
        discussion = comments(out["permalink"] or post_id, limit=limit, browser=browser)
        out["comments"] = discussion["comments"]
        if discussion["num_comments"] is not None:
            out["num_comments"] = discussion["num_comments"]
    return out


def comment(post_or_url: str, comment_id: str | None = None) -> dict[str, Any]:
    """Fetch a single comment by permalink or post and comment IDs."""
    sr, post_id = _post_ref(post_or_url)
    if not comment_id:
        parts = _parts(post_or_url)
        if len(parts) >= 4 and parts[-4] == "comments":
            comment_id = parts[-1]
    cid = (comment_id or "").removeprefix("t1_")
    if not re.fullmatch("[a-zA-Z0-9]+", cid):
        raise ValueError("Provide a comment permalink or both POST_ID and COMMENT_ID.")
    page = _fetch(f"/r/{sr}/comments/{post_id}/_/{cid}/")
    meta = _screenview(page).get("comment") or {}
    container = page.find(id="embed-container")
    if not container or meta.get("id") != f"t1_{cid}" or meta.get("post_id") != f"t3_{post_id}":
        raise RuntimeError(f"Comment {cid!r} was not found on post {post_id!r}.")
    body = container.find(id=f"t1_{cid}-post-rtjson-content")
    if not body:
        raise RuntimeError(f"Comment {cid!r} has no visible body.")
    author = container.find("a", data_testid="user-name")
    link = container.find("a", data_testid="cta")
    ts = meta.get("created_timestamp")
    return {
        "id": cid, "post_id": post_id, "author": author.text() if author else None,
        "body": _body_text(body), "score": meta.get("score"),
        "created_at": datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat() if ts else None,
        "permalink": link.attrs.get("href", "").split("?")[0] if link else None,
        "links": [a.attrs["href"] for a in body.find_all("a") if a.attrs.get("href")],
    }


def _web_page(
    path: str, *, html: Path | None, browser: bool, answer: bool = False,
) -> _Node:
    if html is not None:
        if browser:
            raise ValueError("Choose either --html or --browser.")
        return _parse(html.read_text(encoding="utf-8"))
    url = BASE_URL + path
    try:
        if browser:
            page = _parse(reddit_page(url, answer=answer))
        else:
            page = _parse(get(url, headers=_headers()).text)
            title = page.find("title")
            shell = title and title.text().lower() == "reddit"
            pending_answer = (
                answer and page.find("guides-response-container-streaming-ask-tab")
                and not page.find(id="response-block")
            )
            if shell or pending_answer:
                page = _parse(headless_page(url, answer=answer))
    except FetchError as exc:
        if exc.status in {401, 403}:
            exc.hint = "Reddit requires access. Try --browser or --html with a saved page."
        elif exc.status == 429:
            exc.hint = "Reddit rate-limited this page. Try again later."
        raise
    title = page.find("title")
    if title and title.text().lower() in {"reddit", "reddit - prove your humanity"}:
        hint = "Save a verified page and use --html." if browser else "Try --browser or --html."
        raise RuntimeError(f"Reddit returned a verification page. {hint}")
    return page


def _answer_preview(page: _Node) -> dict[str, Any] | None:
    node = next((
        div for div in page.find_all("div")
        if "search-answers-preview-text" in div.attrs.get("class", "").split()
    ), None)
    if not node:
        stream = page.find("search-answers-response-container-streaming")
        node = stream.find(id="response-block") if stream else None
    if not node:
        return None
    header = page.find(data_testid="sources-header")
    text = _body_text(node)
    if not text:
        return None
    return {
        "text": text,
        "source_label": header.text() if header else None,
        "links_in_answer": [
            urljoin(BASE_URL, a.attrs["href"]) for a in node.find_all("a") if a.attrs.get("href")
        ],
    }


def _search_query(page: _Node) -> str | None:
    ask = page.find("guides-response-container-streaming-ask-tab")
    if ask and ask.attrs.get("question"):
        return ask.attrs["question"]
    for tracker in page.find_all("search-telemetry-tracker"):
        data = _json_attr(tracker, "data-faceplate-tracking-context")
        for key in ("search", "answers"):
            query = (data.get(key) or {}).get("query")
            if query:
                return query
    for link in page.find_all("a"):
        url = urlparse(link.attrs.get("href", ""))
        params = parse_qs(url.query)
        if url.path == "/search/" and params.get("type") == ["all"]:
            return params.get("q", [None])[0]
    return None


def _post_results(page: _Node) -> list[dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for tracker in page.find_all("search-telemetry-tracker"):
        data = _json_attr(tracker, "data-faceplate-tracking-context")
        if (data.get("action_info") or {}).get("type") != "post":
            continue
        post_id = (data.get("post") or {}).get("id", "").removeprefix("t3_")
        link = tracker.find("a", data_testid="post-title")
        if not link or not re.fullmatch(r"[a-z0-9]+", post_id):
            continue
        path = urlparse(link.attrs.get("href", "")).path
        match = re.fullmatch(r"/r/([A-Za-z0-9_]+)/comments/([a-z0-9]+)(?:/[^/]*)?/?", path)
        if not match or match[2] != post_id:
            continue
        search = data.get("search") or {}
        results[post_id] = {
            "id": post_id, "title": link.text(), "subreddit": match[1],
            "permalink": BASE_URL + path, "snippet": search.get("snippet"),
            "snippet_id": search.get("snippet_id"),
        }

    for unit in page.find_all(data_testid="sdui-post-unit"):
        title = unit.find("a", data_testid="post-title-text")
        if not title:
            continue
        item = results.get(title.attrs.get("id", "").removeprefix("search-post-title-t3_"))
        if not item:
            continue
        date = unit.find("faceplate-timeago")
        row = unit.find(data_testid="search-counter-row")
        counts = [n.attrs.get("number", "") for n in row.find_all("faceplate-number")] if row else []
        if len(counts) == 2 and all(re.fullmatch(r"-?\d+", n) for n in counts):
            item["score"], item["num_comments"] = map(int, counts)
        if date:
            item["created_at"] = date.attrs.get("ts")
    return list(results.values())


def _comment_results(page: _Node) -> list[dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for unit in page.find_all(data_testid="search-sdui-comment-unit"):
        content = unit.find(data_testid="search-comment-content")
        if not content:
            continue
        tracker = content.find("search-telemetry-tracker")
        data = _json_attr(tracker, "data-faceplate-tracking-context")
        meta = data.get("comment") or {}
        cid = meta.get("id", "").removeprefix("t1_")
        post_id = meta.get("post_id", "").removeprefix("t3_")
        if not re.fullmatch("[a-z0-9]+", cid) or not re.fullmatch("[a-z0-9]+", post_id):
            continue
        body = content.find(id=f"search-comment-t1_{cid}-post-rtjson-content")
        link = tracker.find("a") if tracker else None
        author = content.find("a")
        date = content.find("faceplate-timeago")
        results[cid] = {
            "id": cid, "post_id": post_id, "parent_id": meta.get("parent_id"),
            "title": (data.get("post") or {}).get("title"),
            "subreddit": (data.get("subreddit") or {}).get("name"),
            "author": author.text() if author else None,
            "created_at": date.attrs.get("ts") if date else None, "score": _count(content),
            "permalink": urljoin(BASE_URL, link.attrs["href"]) if link and link.attrs.get("href") else None,
            "body": _body_text(body) if body else None,
        }
    return list(results.values())


def _search_page(
    query: str | None, kind: str, html: Path | None, browser: bool,
) -> tuple[str | None, _Node]:
    query = (query or "").strip()
    if not query and html is None:
        raise ValueError("Provide a search query or --html with a saved page.")
    path = "/search/?" + urlencode({"q": query, "type": kind})
    page = _web_page(path, html=html, browser=browser, answer=kind == "ai_search")
    actual = _search_query(page)
    if query and actual and query.casefold() != actual.casefold():
        raise ValueError("The page's query does not match the requested search.")
    return actual or query or None, page


def _expand_results(data: dict[str, Any]) -> None:
    posts_by_id: dict[str, dict[str, Any]] = {}
    for item in data.get("posts", []) + data.get("comments", []):
        post_id = item.get("post_id", item["id"])
        snippet = item.get("snippet_id") or ""
        cid = item["id"] if "post_id" in item else None
        if isinstance(snippet, str) and re.fullmatch("t1_[a-z0-9]+", snippet):
            cid = snippet[3:]
        for key in ("post", "comment"):
            if key == "comment" and not cid:
                continue
            if key == "post" and post_id in posts_by_id:
                item[key] = posts_by_id[post_id]
                continue
            try:
                if key == "post":
                    item[key] = posts_by_id[post_id] = post(post_id)
                else:
                    item[key] = comment(post_id, cid)
            except (RuntimeError, ValueError, RequestException) as exc:
                item[key + "_error"] = str(exc)
                if getattr(exc, "status", None) in {403, 429}:
                    data["expansion_stopped"] = str(exc)
                    return
            time.sleep(0.5)


def search(
    query: str | None = None, *, kind: str = "all", limit: int = 25,
    expand: bool = False, html: Path | None = None, browser: bool = False,
) -> dict[str, Any]:
    """Read one rendered page. Keep search snippets separate from AI citations."""
    if kind not in {"all", "posts", "comments"}:
        raise ValueError("Search type must be all, posts, or comments.")
    query, page = _search_page(query, kind, html, browser)
    data: dict[str, Any] = {"query": query, "type": kind}
    if kind in {"all", "posts"}:
        data["posts"] = _post_results(page)[:limit]
    if kind in {"all", "comments"}:
        remaining = limit - len(data.get("posts", []))
        data["comments"] = _comment_results(page)[:remaining]
    if kind == "all":
        data["answer_preview"] = _answer_preview(page)
    data["count"] = len(data.get("posts", [])) + len(data.get("comments", []))
    if not data["count"] and not data.get("answer_preview"):
        raise RuntimeError("No matching search results found. Check the tab or try --browser or --html.")
    if expand:
        _expand_results(data)
    return data


def answers(
    query: str | None = None, *, html: Path | None = None, browser: bool = False,
) -> dict[str, Any]:
    """Extract native Reddit Ask responses or cached All-tab answer previews."""
    query, page = _search_page(query, "ai_search", html, browser)
    block = page.find(id="response-block")
    if not block or page.find("search-answers-response-container-streaming"):
        preview = _answer_preview(page)
        if preview:
            return {"query": query, "mode": "preview", **preview}
        raise RuntimeError("No Reddit AI answer found. Try --browser or save the loaded Ask tab with --html.")

    # The answer also contains a localized header and community recommendation cards.
    body = block.find("div", dir="auto") or block
    text_blocks = []
    for node in body.children:
        if not isinstance(node, _Node):
            continue
        if node.tag in _BLOCK_TAGS and node.tag != "div":
            text_blocks.append(_body_text(node))
        elif node.tag == "guides-post-collection":
            link = node.find("a")
            if link and "/comments/" in link.attrs.get("href", ""):
                text_blocks.append(urljoin(BASE_URL, link.attrs["href"]))
        elif node.tag == "div":
            # Use canonical community names instead of localized membership buttons.
            for card in node.find_all("guides-subreddit-card"):
                link = card.find("a")
                if link:
                    community = urlparse(link.attrs.get("href", "")).path.strip("/")
                    if community.startswith("r/"):
                        text_blocks.append(community)
    text = "\n\n".join(filter(None, text_blocks))
    if not text:
        raise RuntimeError("The AI answer hasn't loaded. Save the finished Ask page and use --html.")
    citations = [
        {"text": a.text(), "url": urljoin(BASE_URL, a.attrs["href"])}
        for a in body.find_all("a") if a.text() and "/comments/" in a.attrs.get("href", "")
    ]
    sources = page.find("guides-post-list")
    posts = [
        urljoin(BASE_URL, a.attrs["href"])
        for a in sources.find_all("a") if "/comments/" in a.attrs.get("href", "")
    ] if sources else []
    if sources and not posts:
        # Source links are populated asynchronously from this ordered list of IDs.
        try:
            ids = json.loads(sources.attrs.get("post-ids", "[]"))
        except json.JSONDecodeError:
            ids = []
        if isinstance(ids, list):
            posts = [f"{BASE_URL}/comments/{pid[3:]}/" for pid in ids
                     if isinstance(pid, str) and re.fullmatch("t3_[a-z0-9]+", pid)]
    return {"query": query, "mode": "ask", "text": text, "citations": citations, "source_posts": posts}


def comments(
    post_or_url: str | None = None, *, limit: int = 25,
    html: Path | None = None, browser: bool = False,
) -> dict[str, Any]:
    """Read visible thread comments in page order, preserving parent IDs and depths."""
    if not post_or_url and html is None:
        raise ValueError("Provide a post ID, URL, or --html with a saved discussion.")
    post_id = _post_ref(post_or_url)[1] if post_or_url else None
    path = f"/comments/{post_id}/"
    if browser and html is None:
        # Chrome redirects short links. Resolve bare IDs before opening the tab.
        path = urlparse(post_or_url).path
        if not re.fullmatch(r"/r/[A-Za-z0-9_]+/comments/[A-Za-z0-9]+/[^/]+/?", path):
            path = urlparse(post(post_id)["permalink"]).path
        path = path.rstrip("/") + "/"
    page = _web_page(path, html=html, browser=browser)
    thread = page.find("shreddit-post")
    actual = thread.attrs.get("id", "").removeprefix("t3_") if thread else ""
    if post_id and actual and post_id != actual:
        raise ValueError("The discussion page does not match the requested post.")
    post_id = post_id or actual
    items: dict[str, dict[str, Any]] = {}
    for node in page.find_all("shreddit-comment"):
        attrs = node.attrs
        current = attrs.get("postid", "").removeprefix("t3_")
        post_id = post_id or current
        if current and current != post_id:
            continue
        fullname = attrs.get("thingid", "")
        if not re.fullmatch("t1_[a-z0-9]+", fullname):
            continue
        body = node.find(id=f"{fullname}-post-rtjson-content") or node.find(
            id=f"{fullname}-comment-rtjson-content"
        )
        score = attrs.get("score", "")
        depth = attrs.get("depth", "")
        permalink = attrs.get("permalink", "")
        items[fullname] = {
            "id": fullname[3:], "post_id": post_id, "parent_id": attrs.get("parentid") or f"t3_{post_id}",
            "depth": int(depth) if depth.isdigit() else None,
            "author": attrs.get("author"), "created_at": attrs.get("created"),
            "score": int(score) if re.fullmatch(r"-?\d+", score) else None,
            "permalink": BASE_URL + permalink if permalink.startswith("/") else permalink or None,
            "body": _body_text(body) if body else None,
        }
        if len(items) >= limit:
            break
    total = thread.attrs.get("comment-count", "") if thread else ""
    if not items and total != "0":
        raise RuntimeError("No comments were loaded. Use --browser or --html with a saved discussion page.")
    return {
        "post_id": post_id, "count": len(items), "num_comments": int(total) if total.isdigit() else None,
        "comments": list(items.values()),
    }
