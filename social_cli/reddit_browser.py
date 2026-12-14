"""Render Reddit pages using isolated headless WebKit or the current macOS Chrome session."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

# Pass arguments separately. Never interpolate a query or filename into a script.
_OPEN = """
on run argv
    set targetURL to item 1 of argv
    tell application "Google Chrome"
        if (count of windows) is 0 then make new window
        set t to make new tab at end of tabs of front window with properties {URL:targetURL}
        return (id of t) as text
    end tell
end run
"""

_TAB = """
on run argv
    set tabID to (item 1 of argv) as integer
    set targetURL to item 2 of argv
    if (count of argv) is 3 then set targetFile to POSIX file (item 3 of argv)
    tell application "Google Chrome"
        repeat with w in windows
            set matches to (tabs of w whose id is tabID)
            if (count of matches) > 0 then
                set t to item 1 of matches
                if (count of argv) is 3 then
                    repeat 40 times
                        if not (loading of t) then exit repeat
                        delay 0.5
                    end repeat
                end if
                if URL of t is not targetURL then error "Reddit tab navigated away."
                if (count of argv) is 2 then
                    close t
                else
                    save t in targetFile as "complete html"
                end if
                return
            end if
        end repeat
        error "Reddit tab was closed."
    end tell
end run
"""


def _chrome(script: str, *args: str) -> str:
    result = subprocess.run(
        ["osascript", "-", *args], input=script, text=True, capture_output=True, timeout=60,
    )
    if result.returncode:
        raise RuntimeError(f"Chrome could not read the page. Try --html. {result.stderr.strip()}")
    return result.stdout.strip()


def _snapshot(tab_id: str, url: str, path: Path) -> str:
    _chrome(_TAB, tab_id, url, str(path))
    for _ in range(120):
        if path.is_file():
            content = path.read_bytes()
            if content.rstrip().endswith(b"</html>"):
                return content.decode("utf-8")
        time.sleep(0.25)
    raise RuntimeError("Chrome did not finish saving the Reddit page. Try --html.")


def reddit_page(url: str, *, answer: bool = False) -> str:
    """Save a temporary rendered copy, including Chrome's serialized shadow DOM."""
    if sys.platform != "darwin" or not Path("/Applications/Google Chrome.app").exists():
        raise RuntimeError("--browser requires Google Chrome on macOS. Use --html with a saved page.")
    if not url.startswith("https://www.reddit.com/"):
        raise ValueError("Expected a Reddit URL.")
    tab_id = _chrome(_OPEN, url)
    try:
        # The Ask tab generates an answer after the initial page has loaded.
        time.sleep(12 if answer else 4)
        with TemporaryDirectory(prefix="social-reddit-") as directory:
            html = _snapshot(tab_id, url, Path(directory) / "page.html")
            if answer and 'data-testid="guides_reaction_panel_id"' not in html:
                # A slow response may still be streaming. Re-read the same tab once
                # without submitting another question or using more of the Ask quota.
                time.sleep(8)
                html = _snapshot(tab_id, url, Path(directory) / "answer.html")
            return html
    finally:
        try:
            _chrome(_TAB, tab_id, url)
        except (RuntimeError, subprocess.SubprocessError):
            pass  # The user may have closed or repurposed this tab.


def headless_page(url: str, *, answer: bool = False) -> str:
    """Load a public page in a disposable Playwright WebKit session."""
    from .browser import BrowserUnavailable, _require_playwright

    install = (
        "Reddit requires JavaScript. Install the browser extra and WebKit with "
        "pip install '.[browser]' and playwright install webkit, or use --browser or --html."
    )
    try:
        sync_playwright = _require_playwright()
    except BrowserUnavailable as exc:
        raise BrowserUnavailable(install) from exc
    from playwright.sync_api import Error, TimeoutError as PWTimeout

    with TemporaryDirectory(prefix="social-webkit-") as directory, sync_playwright() as pw:
        if not Path(pw.webkit.executable_path).exists():
            raise BrowserUnavailable(install)
        context = pw.webkit.launch_persistent_context(directory, headless=True)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(20000)
            # Establish a normal guest session before opening a search or discussion.
            home = page.goto("https://www.reddit.com/", wait_until="domcontentloaded")
            if home and home.status >= 400:
                raise RuntimeError(f"Reddit returned HTTP {home.status} in WebKit.")
            # Search can fail while the guest homepage is still initializing.
            page.wait_for_timeout(4500)
            response = page.goto(url, wait_until="domcontentloaded")
            if response and response.status >= 400:
                raise RuntimeError(f"Reddit returned HTTP {response.status} in WebKit.")
            ready = (
                '[data-testid="sdui-post-unit"], [data-testid="search-sdui-comment-unit"], '
                'shreddit-comment, shreddit-post[comment-count="0"], .search-answers-preview-text'
            )
            if answer:
                ready = '#response-block p'
            page.locator(ready).first.wait_for(state="attached")
            if answer or page.locator("search-answers-response-container-streaming").count():
                # Ask streams text before it attaches its sources and feedback controls.
                try:
                    page.locator('guides-response-container-reaction-panel, '
                                 '[data-testid="guides_reaction_panel_id"]').first.wait_for(
                        state="attached", timeout=20000 if answer else 4000,
                    )
                except PWTimeout:
                    if answer:
                        raise RuntimeError("Reddit Ask didn't finish generating an answer. Try --browser.")
                if answer and page.locator("guides-post-list").count():
                    try:
                        page.locator('guides-post-list a[href*="/comments/"]').first.wait_for(
                            state="attached", timeout=3500,
                        )
                    except PWTimeout:
                        pass  # The parser can also recover the ordered source IDs.
                # page.content() omits shadow DOM. Include only Reddit's answer components.
                return page.evaluate("""() => {
                    const roots = [];
                    const collect = node => {
                        for (const host of node.querySelectorAll(
                            'guides-response-container-streaming-ask-tab, ' +
                            'search-answers-response-container-streaming, ' +
                            'guides-post-list, guides-subreddit-card'
                        )) {
                            if (host.shadowRoot) {
                                roots.push(host.shadowRoot);
                                collect(host.shadowRoot);
                            }
                        }
                    };
                    collect(document);
                    return document.documentElement.getHTML({shadowRoots: roots});
                }""")
            return page.content()
        except PWTimeout as exc:
            raise RuntimeError(
                "Reddit didn't show results in WebKit. It may require verification. "
                "Try --browser or --html."
            ) from exc
        except Error as exc:
            raise RuntimeError(f"WebKit could not load Reddit. Try --browser or --html. {exc}") from exc
        finally:
            context.close()
