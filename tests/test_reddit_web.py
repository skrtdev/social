"""Small synthetic Reddit pages mirroring the All, Ask, Comments and post layouts."""

import json
from html import escape

import pytest
from typer.testing import CliRunner

from social_cli import main, reddit, reddit_browser
from social_cli.http import FetchError
from tests.conftest import FakeResponse


def _tracker(data, inner):
    context = escape(json.dumps(data), quote=True)
    return (
        f'<search-telemetry-tracker data-faceplate-tracking-context="{context}">'
        f"{inner}</search-telemetry-tracker>"
    )


def _result(pid="abc", snippet="t1_xyz"):
    data = {
        "action_info": {"type": "post"}, "post": {"id": "t3_" + pid},
        "search": {"query": "learning", "snippet": "Some text", "snippet_id": snippet},
    }
    return _tracker(data, f'<a data-testid="post-title" href="/r/Learn/comments/{pid}/title/">Hi</a>') + (
        f'<div data-testid="sdui-post-unit"><a data-testid="post-title-text" id="search-post-title-t3_{pid}">Hi</a>'
        '<faceplate-timeago ts="2026-03-04"></faceplate-timeago><div data-testid="search-counter-row">'
        '<faceplate-number number="15"></faceplate-number><faceplate-number number="2"></faceplate-number>'
        '</div></div>'
    )


PREVIEW = (
    '<div data-testid="sources-header">Fonti: r/Learn</div>'
    '<div class="other search-answers-preview-text line-clamp-8">'
    '<p>A &amp; B</p><h3>Tips</h3><ul><li><p>Read</p></li></ul></div>'
)
ASK = (
    '<guides-response-container-streaming-ask-tab question="learning">'
    '<template shadowrootmode="open"><div id="response-block"><div dir="auto">'
    '<div>Sources</div><p>Try <a href="https://www.reddit.com/r/Learn/comments/abc/title/">this</a>'
    '<guides-source-pill>r/Learn</guides-source-pill></p>'
    '<div>Join now</div></div></div><guides-post-list>'
    '<a href="https://www.reddit.com/r/Learn/comments/abc/title/"></a></guides-post-list>'
    '</template></guides-response-container-streaming-ask-tab>'
)
THREAD = (
    '<shreddit-post id="t3_abc" comment-count="10"></shreddit-post>'
    '<shreddit-comment thingid="t1_xyz" depth="0" postid="t3_abc" author="Ada" score="-1" '
    'permalink="/r/Learn/comments/abc/comment/xyz/">'
    '<div id="t1_xyz-post-rtjson-content"><p>Parent</p></div>'
    '<shreddit-comment thingid="t1_def" depth="1" postid="t3_abc" parentid="t1_xyz">'
    '<div id="t1_def-post-rtjson-content">Reply</div></shreddit-comment></shreddit-comment>'
    '<shreddit-comment thingid="t1_ghi" depth="0" postid="t3_abc"></shreddit-comment>'
    '<shreddit-comment thingid="t1_jkl" postid="t3_other"></shreddit-comment>'
)


def test_cli_saved_preview(tmp_path, monkeypatch):
    page = tmp_path / "saved page.html"
    page.write_text(_result() + _result() + _result("other") + PREVIEW)
    monkeypatch.setattr(reddit, "get", lambda *a, **kw: pytest.fail("unexpected network request"))
    for cmd in ["search", "answers"]:
        result = CliRunner().invoke(main.app, ["reddit", cmd, "--html", str(page), "-j"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["query"] == "learning"
        if cmd == "search":
            assert data["count"] == 2
            assert data["posts"][0]["score"] == 15
            assert data["posts"][0]["num_comments"] == 2
            assert data["posts"][0]["snippet_id"] == "t1_xyz"
            assert data["answer_preview"]["source_label"] == "Fonti: r/Learn"
        else:
            assert data["mode"] == "preview"
            assert data["text"] == "A & B\n\nTips\n\n- Read"


def test_ask_with_citations(monkeypatch):
    def browser(url, answer):
        assert url.endswith("/search/?q=learning&type=ai_search") and answer
        return ASK

    monkeypatch.setattr(reddit, "reddit_page", browser)
    data = reddit.answers("learning", browser=True)
    assert data["mode"] == "ask"
    assert data["text"] == "Try this"
    assert data["citations"] == [{"text": "this", "url": data["source_posts"][0]}]


def test_search_comment_tab(patch_get):
    tracker = _tracker(
        {"comment": {"id": "t1_xyz", "post_id": "t3_abc", "parent_id": "t1_def"},
         "post": {"title": "Hi"}, "subreddit": {"name": "Learn"}},
        '<a href="/r/Learn/comments/abc/title/xyz/"></a>'
        '<div id="search-comment-t1_xyz-post-rtjson-content"><p>Visible reply</p></div>',
    )
    unit = (
        '<div data-testid="search-sdui-comment-unit"><div data-testid="search-comment-content">'
        f'<a>Ada</a>{tracker}<faceplate-number number="7"></faceplate-number></div></div>'
    )

    def get(url, kwargs):
        assert url.endswith("/search/?q=a+%26+b&type=comments")
        return FakeResponse(text=unit + unit)

    patch_get(reddit, get)
    result = reddit.search("a & b", kind="comments")
    assert result["count"] == 1
    item = result["comments"][0]
    assert (item["id"], item["post_id"], item["parent_id"]) == ("xyz", "abc", "t1_def")
    assert (item["author"], item["body"], item["score"]) == ("Ada", "Visible reply", 7)


def test_search_expansion_limits_and_rate_limit(monkeypatch, patch_get):
    patch_get(reddit, lambda *args: FakeResponse(text=_result() + _result("other")))
    monkeypatch.setattr(reddit, "post", lambda pid: {"id": pid})
    monkeypatch.setattr(reddit.time, "sleep", lambda _: None)

    def limited(pid, cid):
        assert (pid, cid) == ("abc", "xyz")
        raise FetchError("embed", 429)

    monkeypatch.setattr(reddit, "comment", limited)
    data = reddit.search("learning", limit=1, expand=True)
    assert data["count"] == 1
    assert data["posts"][0]["post"]["id"] == "abc"
    assert "429" in data["expansion_stopped"]


def test_comment_embed_checks_ids(patch_get):
    meta = escape(json.dumps({"comment": {"id": "t1_xyz", "post_id": "t3_abc", "score": 5}}))
    page = (
        f'<shreddit-screenview-data data="{meta}"></shreddit-screenview-data>'
        '<div id="embed-container"><a data-testid="user-name">Ada</a>'
        '<div id="t1_xyz-post-rtjson-content"><p>Hello</p></div></div>'
    )
    patch_get(reddit, lambda *args: FakeResponse(text=page))
    item = reddit.comment("https://www.reddit.com/r/Learn/comments/abc/comment/xyz/?foo=1")
    assert item["body"] == "Hello" and item["author"] == "Ada" and item["score"] == 5
    with pytest.raises(RuntimeError, match="not found"):
        reddit.comment("t3_other", "t1_xyz")
    with pytest.raises(ValueError):
        reddit.comment("abc", "../xyz")


def test_thread_replies_and_deleted_comments(tmp_path):
    html = tmp_path / "thread.html"
    html.write_text(THREAD)
    data = reddit.comments(html=html)
    assert (data["post_id"], data["num_comments"], data["count"]) == ("abc", 10, 3)
    parent, reply, deleted = data["comments"]
    assert parent["body"] == "Parent" and parent["score"] == -1
    assert reply["parent_id"] == "t1_xyz" and reply["depth"] == 1
    assert deleted["body"] is None
    assert reddit.comments("abc", html=html, limit=1)["count"] == 1
    with pytest.raises(ValueError, match="does not match"):
        reddit.comments("wrong", html=html)


def test_no_results_and_challenge(patch_get):
    patch_get(reddit, lambda *args: FakeResponse(text="<title>Reddit - Prove your humanity</title>"))
    with pytest.raises(RuntimeError, match="verification"):
        reddit.search("hello")
    with pytest.raises(ValueError, match="query"):
        reddit.answers()
    with pytest.raises(ValueError, match="type"):
        reddit.search("hello", kind="other")
    patch_get(reddit, lambda *args: FakeResponse(text=_result()))
    with pytest.raises(RuntimeError, match="No Reddit AI"):
        reddit.answers("learning")
    with pytest.raises(RuntimeError, match="No comments"):
        reddit.comments("abc")


def test_browser_snapshot_retries_same_tab_and_cleans_up(monkeypatch, tmp_path):
    url = "https://www.reddit.com/search/?q=learning&type=ai_search"
    calls = []

    def chrome(script, *args):
        calls.append(args)
        if script == reddit_browser._OPEN:
            return "123"
        assert args[:2] == ("123", url)
        if len(args) == 3:
            path = reddit_browser.Path(args[2])
            body = "loading" if path.name == "page.html" else ASK
            path.write_text("<html>" + body + "</html>")

    monkeypatch.setattr(reddit_browser.sys, "platform", "darwin")
    monkeypatch.setattr(reddit_browser.Path, "exists", lambda p: True)
    monkeypatch.setattr(reddit_browser, "_chrome", chrome)
    monkeypatch.setattr(reddit_browser.time, "sleep", lambda _: None)
    assert ASK in reddit_browser.reddit_page(url, answer=True)
    assert len(calls) == 4 and calls[-1] == ("123", url)
    assert not reddit_browser.Path(calls[1][2]).is_file()


def test_browser_rejects_non_reddit_url(monkeypatch):
    monkeypatch.setattr(reddit_browser.sys, "platform", "darwin")
    monkeypatch.setattr(reddit_browser.Path, "exists", lambda p: True)
    with pytest.raises(ValueError):
        reddit_browser.reddit_page("https://www.reddit.com.invalid/search/")


def test_cli_thread_and_conflicting_sources(tmp_path):
    path = tmp_path / "post.html"
    path.write_text(THREAD)
    args = ["reddit", "comments", "abc", "--html", str(path), "-j", "-n", "2"]
    result = CliRunner().invoke(main.app, args)
    assert result.exit_code == 0
    assert json.loads(result.stdout)["count"] == 2
    result = CliRunner().invoke(main.app, args + ["--browser"])
    assert result.exit_code != 0 and "Choose either" in result.stderr


def test_post_with_replies_uses_one_embed_and_one_browser_tab(patch_get, monkeypatch):
    meta = escape(json.dumps({"post": {"id": "t3_abc", "type": "text"}}))
    url = "https://www.reddit.com/r/Learn/comments/abc/title/"
    page = (
        f'<shreddit-screenview-data data="{meta}"></shreddit-screenview-data>'
        f'<div id="embed-container"><a id="embed-title" href="{url}">Hi</a></div>'
    )
    requests = []
    patch_get(reddit, lambda u, kw: requests.append(u) or FakeResponse(text=page))
    monkeypatch.setattr(reddit, "reddit_page", lambda u, **kw: requests.append(u) or THREAD)
    result = CliRunner().invoke(
        main.app, ["reddit", "post", "abc", "--comments", "--browser", "-n", "1", "-j"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["title"] == "Hi" and data["num_comments"] == 10
    assert len(data["comments"]) == 1 and data["comments"][0]["body"] == "Parent"
    assert requests == ["https://embed.reddit.com/r/reddit/comments/abc/", url]


@pytest.mark.parametrize(
    ("command", "html", "field", "expected"),
    [
        (["search", "learning"], _result(), "count", 1),
        (["answers", "learning"], ASK, "mode", "ask"),
        (["comments", "abc"], THREAD, "count", 3),
    ],
)
def test_automatic_webkit_fallback(command, html, field, expected, patch_get, monkeypatch):
    calls = []
    patch_get(reddit, lambda *args: FakeResponse(text="<title>Reddit</title>"))
    monkeypatch.setattr(reddit, "reddit_page", lambda *a, **kw: pytest.fail("unexpected Chrome tab"))

    def render(url, answer):
        calls.append((url, answer))
        return html

    monkeypatch.setattr(reddit, "headless_page", render)
    result = CliRunner().invoke(main.app, ["reddit", *command, "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)[field] == expected
    assert len(calls) == 1 and calls[0][1] == (command[0] == "answers")


def test_no_webkit_for_rendered_http_or_rate_limits(patch_get, monkeypatch):
    monkeypatch.setattr(reddit, "headless_page", lambda *a, **kw: pytest.fail("unexpected WebKit launch"))
    patch_get(reddit, lambda *args: FakeResponse(text=_result()))
    assert reddit.search("learning")["count"] == 1

    def limited(url, **kwargs):
        raise FetchError(url, 429)

    monkeypatch.setattr(reddit, "get", limited)
    with pytest.raises(FetchError):
        reddit.search("learning")


def test_ask_source_ids_before_links_load(patch_get):
    page = ASK.replace("<guides-post-list>", '<guides-post-list post-ids=\'["t3_abc", "bad"]\'>')
    page = page.replace('<a href="https://www.reddit.com/r/Learn/comments/abc/title/"></a>', "")
    patch_get(reddit, lambda *args: FakeResponse(text=page))
    assert reddit.answers("learning")["source_posts"] == ["https://www.reddit.com/comments/abc/"]


def test_relative_links_and_streaming_preview(tmp_path):
    html = tmp_path / "answer.html"
    html.write_text(ASK.replace("https://www.reddit.com", ""))
    data = reddit.answers(html=html)
    assert data["source_posts"] == ["https://www.reddit.com/r/Learn/comments/abc/title/"]
    assert data["citations"][0]["url"] == data["source_posts"][0]
    html.write_text(
        '<search-answers-response-container-streaming><div id="response-block">'
        '<p>Finding housing</p></div></search-answers-response-container-streaming>'
    )
    assert reddit.search(html=html)["answer_preview"]["text"] == "Finding housing"
    assert reddit.answers(html=html)["mode"] == "preview"
