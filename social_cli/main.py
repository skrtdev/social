"""Typer CLI entry point.

Layout:
    social x profile @user
    social x tweet 1734567890123456789
    social instagram profile user
    social instagram post SHORTCODE
    social threads profile user
    social threads post SHORTCODE_OR_URL
    social facebook profile some.page
    social facebook post https://www.facebook.com/.../posts/...
    social linkedin profile some-person
    social linkedin business openai
    social reddit subreddit python
    social reddit post https://www.reddit.com/r/python/comments/...
    social tiktok profile @user
    social tiktok video https://www.tiktok.com/@user/video/123
"""

from __future__ import annotations

import json as jsonlib
import os
import sys
from pathlib import Path
from typing import Any, Callable

import typer
from rich.console import Console
from rich.table import Table

from . import facebook, instagram, linkedin, reddit, threads, tiktok, x
from .http import FetchError

DEFAULT_INSTALL_DIR = Path.home() / ".local" / "bin"

_ROOT_HELP = """\
Fetch public profile and post info from X, Instagram, Threads, Facebook,
LinkedIn, Reddit, and TikTok.

Uses each platform's public, unauthenticated endpoints (X syndication,
Instagram web_profile_info / OpenGraph, Threads web-rendered Relay /
OpenGraph, Facebook OpenGraph, LinkedIn logged-out pages / guest jobs, Reddit
.json, TikTok embeds / oEmbed). No API keys required — but data is limited to
what those surfaces expose, and the platforms rate-limit aggressively.

Examples:

  social x profile jack
  social x tweet 20
  social instagram profile instagram
  social instagram post DYkrf_cS9-t
  social threads profile zuck
  social threads post https://www.threads.com/@threads/post/DCkkKl_OGb1
  social threads posts threads --limit 12
  social threads replies zuck
  social threads search "meta ai" --limit 10
  social facebook profile zuck
  social facebook post https://www.facebook.com/zuck/posts/...
  social facebook photos facebook --all --limit 100   # needs \\[browser]
  social linkedin profile some-person
  social linkedin business openai
  social linkedin company-jobs linkedin --limit 25
  social linkedin jobs "founding engineer" --location "San Francisco"
  social linkedin search "openai" --type companies
  social reddit subreddit python
  social reddit posts python --sort top --time week --limit 25
  social reddit post https://www.reddit.com/r/python/comments/...
  social reddit search "python packaging" --subreddit python
  social tiktok profile tiktok
  social tiktok videos tiktok --limit 10
  social tiktok video https://www.tiktok.com/@scout2015/video/6718335390845095173

Global flags:
  -j / --json   Emit raw JSON instead of a rich table (works on any subcommand).

Listing commands:
  -n / --limit N  Cap the number of items returned (Threads tabs/search,
                  Facebook photos/videos, LinkedIn jobs/search, Reddit
                  listings/search, TikTok videos).
  -a / --all      Facebook photos/videos only: drive headless Chromium
                  (Playwright) to scroll for more than the server-rendered
                  first batch. Requires the optional \\[browser] extra:
                      pip install '.\\[browser]' && playwright install chromium

Setup:
  social install     Symlink the binary onto your PATH (default ~/.local/bin).
  social uninstall   Remove that symlink.
"""

_X_HELP = """\
X / Twitter lookups via the public syndication endpoints.

  profile  — bio, counts, profile/banner images, recent tweets with media
  tweet    — full tweet incl. video MP4 variants, entities, view count
"""

_IG_HELP = """\
Instagram lookups via web_profile_info and post LD+JSON/OpenGraph.

  profile  — bio, counts, recent posts with display_url + video_url +
             carousel children + thumbnail variants
  post     — single post by shortcode or URL (image, video, carousel)
"""

_THREADS_HELP = """\
Threads lookups via public web-rendered Relay payloads and OpenGraph fallback.

  profile  — bio, follower count, profile image, recent threads
  post     — single post by shortcode or URL, including media and counts
  posts    — profile thread tab
  replies  — profile replies tab
  media    — profile media tab
  reposts  — profile reposts tab
  search   — public post search results
"""

_FB_HELP = """\
Facebook lookups via OpenGraph metadata + page-feed scraping.

  profile  — name, description, image, og:image variants
  post     — title, description, og:image[*], og:video[*] variants
  photos   — recent photos from /photos (CDN URL + asset fbid + permalink)
  videos   — recent native MP4 URLs from /videos
  posts    — best-effort scrape of post permalinks (logged-out is thin)

`photos` and `videos` accept -n/--limit and -a/--all. Without --all they
return the ~10 items FB server-renders. With --all they drive a headless
Chromium (requires the optional \\[browser] extra) to scroll past the login
modal and collect older items up to --limit.

Note: Facebook Groups always require login and are not supported.
For richer page data, use the Graph API with a token.
"""

_LI_HELP = """\
LinkedIn lookups via public logged-out pages and guest jobs endpoints.

  profile   — public person profile metadata (name, headline, image, orgs)
  company   — public company/business page metadata
  business  — alias for company
  company-jobs   — jobs rendered on a public company jobs page
  company-posts  — best-effort public company activity/post links
  school    — public school page metadata
  post      — public feed update metadata by URL / URN / activity id
  job       — single job by numeric id or /jobs/view/... URL
  jobs      — guest job search cards with company, location, listed date
  search    — best-effort public search over people, companies, posts, jobs

LinkedIn exposes very little to logged-out visitors outside jobs, so profile,
company, school, post, and non-job search data is best-effort and may be
sign-in gated.
"""

_REDDIT_HELP = """\
Reddit lookups via public logged-out .json endpoints.

  subreddit      — subreddit metadata incl. counts, icons, posting settings
  rules          — subreddit rules and site rules
  posts          — subreddit listings: hot/new/top/rising/controversial
  user           — public user metadata + karma/profile fields
  user-posts     — a user's submitted posts
  user-comments  — a user's public comments
  post           — post metadata + nested comments
  search         — global or subreddit-scoped post search

No OAuth token is required. Private/quarantined/gated communities may return
less data or fail depending on Reddit's logged-out surface.
"""

_TT_HELP = """\
TikTok lookups via public creator/video embeds and oEmbed.

  profile  — creator stats, avatar, bio, and embed-visible recent videos
  videos   — the recent videos exposed by the creator profile embed
  video    — rich video/image-post details by URL or bare numeric video ID

TikTok often login-gates normal profile/video pages. These commands use the
public embed surfaces first and include official oEmbed markup when available.
"""

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help=_ROOT_HELP,
)
x_app = typer.Typer(no_args_is_help=True, help=_X_HELP)
ig_app = typer.Typer(no_args_is_help=True, help=_IG_HELP)
threads_app = typer.Typer(no_args_is_help=True, help=_THREADS_HELP)
fb_app = typer.Typer(no_args_is_help=True, help=_FB_HELP)
li_app = typer.Typer(no_args_is_help=True, help=_LI_HELP)
reddit_app = typer.Typer(no_args_is_help=True, help=_REDDIT_HELP)
tt_app = typer.Typer(no_args_is_help=True, help=_TT_HELP)
app.add_typer(x_app, name="x")
app.add_typer(ig_app, name="instagram")
app.add_typer(threads_app, name="threads")
app.add_typer(fb_app, name="facebook")
app.add_typer(li_app, name="linkedin")
app.add_typer(reddit_app, name="reddit")
app.add_typer(tt_app, name="tiktok")

console = Console()
err_console = Console(stderr=True)


def _render(data: dict[str, Any], as_json: bool, title: str) -> None:
    if as_json:
        typer.echo(jsonlib.dumps(data, indent=2, ensure_ascii=False, default=str))
        return
    table = Table(title=title, show_header=True, header_style="bold cyan")
    table.add_column("field", style="bold")
    table.add_column("value", overflow="fold")
    for key, value in data.items():
        if isinstance(value, (dict, list)):
            value = jsonlib.dumps(value, indent=2, ensure_ascii=False, default=str)
        table.add_row(str(key), "" if value is None else str(value))
    console.print(table)


def _run(fn: Callable[..., dict[str, Any]], *args: Any, json: bool, title: str) -> None:
    try:
        data = fn(*args)
    except FetchError as e:
        err_console.print(f"[red]HTTP {e.status} fetching {e.url}[/red]")
        if getattr(e, "hint", None):
            err_console.print(e.hint)
        raise typer.Exit(2)
    except Exception as e:  # noqa: BLE001
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)
    _render(data, json, title)


JsonOpt = typer.Option(False, "--json", "-j", help="Emit raw JSON instead of a table.")
AllOpt = typer.Option(
    False, "--all", "-a",
    help="Scroll a headless Chromium (Playwright) past the server-rendered "
         "first batch. Needs the \\[browser] extra. Adds ~25s of latency.",
)
RedditLimitOpt = typer.Option(25, "--limit", "-n", help="Max Reddit items to return (1-100).")
RedditSortOpt = typer.Option("hot", "--sort", "-s", help="Reddit listing sort.")
RedditTimeOpt = typer.Option("week", "--time", "-t", help="Reddit time filter.")
LimitOpt = typer.Option(24, "--limit", "-n", help="Max items to return.")


@x_app.command("profile")
def x_profile(
    username: str = typer.Argument(
        ...,
        help="X / Twitter handle, with or without leading '@' (e.g. 'jack' or '@jack').",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch an X / Twitter profile.

    Returns bio, follower/following/tweet counts, profile picture, banner image,
    and up to 10 recent tweets with their media (photos + video MP4 variants).
    Only public accounts are accessible — protected accounts return an error.

    Example:

      social x profile jack
      social x profile @elonmusk --json
    """
    _run(x.profile, username, json=json, title=f"X profile: @{username.lstrip('@')}")


@x_app.command("tweet")
def x_tweet(
    tweet_id: str = typer.Argument(
        ...,
        help="Numeric tweet ID (the digits at the end of the URL, NOT the full URL).",
        metavar="TWEET_ID",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a tweet by its numeric ID.

    Returns text, counts, author, media (with all video MP4 bitrate variants
    plus a 'best_mp4' convenience field), and entities (hashtags, mentions,
    expanded URLs).

    The tweet ID is the digits at the end of the URL — e.g. for
    https://x.com/jack/status/20 the ID is `20`.

    Example:

      social x tweet 20
      social x tweet 1734567890123456789 --json
    """
    _run(x.tweet, tweet_id, json=json, title=f"Tweet {tweet_id}")


@ig_app.command("profile")
def ig_profile(
    username: str = typer.Argument(
        ...,
        help="Instagram username, with or without leading '@' (e.g. 'instagram').",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch an Instagram profile.

    Returns bio, counts, profile pic, and ~12 recent posts. Each post
    includes display_url, thumbnail_src, video_url (when applicable), all
    thumbnail resolutions, carousel children, and accessibility caption.

    Example:

      social instagram profile instagram
      social instagram profile @natgeo --json
    """
    _run(instagram.profile, username, json=json, title=f"Instagram: @{username.lstrip('@')}")


@ig_app.command("post")
def ig_post(
    shortcode: str = typer.Argument(
        ...,
        help="Post shortcode (e.g. 'DYkrf_cS9-t') or full URL "
             "(https://www.instagram.com/p/DYkrf_cS9-t/).",
        metavar="SHORTCODE",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch an Instagram post by shortcode or URL.

    The shortcode is the path segment after /p/ in the URL. URLs are
    accepted and the shortcode is extracted automatically. Works for both
    photo posts and reels.

    When LD+JSON is available the result includes images, videos (with
    contentUrl + thumbnail + duration), and carousel detection. Otherwise
    falls back to OpenGraph metadata (which is what IG currently serves
    to logged-out scrapers).

    Example:

      social instagram post DYkrf_cS9-t
      social instagram post https://www.instagram.com/p/DYkrf_cS9-t/
    """
    _run(instagram.post, shortcode, json=json, title=f"Instagram post {shortcode}")


@threads_app.command("profile")
def threads_profile(
    username: str = typer.Argument(
        ...,
        help="Threads username, with or without leading '@' (e.g. 'zuck').",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a Threads profile.

    Returns profile bio, follower count, verification/private flags, profile
    image variants, bio links, profile tags, and the first server-rendered
    batch of recent threads with media, links, and engagement counts.

    Example:

      social threads profile zuck
      social threads profile @threads --json
    """
    _run(threads.profile, username, json=json, title=f"Threads: @{username.lstrip('@')}")


@threads_app.command("post")
def threads_post(
    value: str = typer.Argument(
        ...,
        help="Threads post URL or shortcode (e.g. 'DCkkKl_OGb1').",
        metavar="URL_OR_CODE",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a Threads post by URL or shortcode.

    Returns post text, author, engagement counts, image/video/carousel media,
    link previews, reply metadata, and one-level quoted/reposted post details
    when Threads renders them.

    URLs and bare codes are accepted:

      social threads post https://www.threads.com/@threads/post/DCkkKl_OGb1
      social threads post DCkkKl_OGb1
    """
    _run(threads.post, value, json=json, title="Threads post")


@threads_app.command("posts")
def threads_posts(
    username: str = typer.Argument(
        ...,
        help="Threads username, with or without leading '@'.",
        metavar="USERNAME",
    ),
    limit: int = LimitOpt,
    json: bool = JsonOpt,
) -> None:
    """List public profile threads from /@user.

    This uses the logged-out server-rendered first page. If Threads reports
    `page_info.has_next_page`, more data exists upstream but is not available
    through this unauthenticated HTTP path.
    """
    _run(
        lambda u: threads.posts(u, limit=limit),
        username,
        json=json,
        title=f"Threads posts: @{username.lstrip('@')}",
    )


@threads_app.command("replies")
def threads_replies(
    username: str = typer.Argument(
        ...,
        help="Threads username, with or without leading '@'.",
        metavar="USERNAME",
    ),
    limit: int = LimitOpt,
    json: bool = JsonOpt,
) -> None:
    """List public replies from /@user/replies."""
    _run(
        lambda u: threads.replies(u, limit=limit),
        username,
        json=json,
        title=f"Threads replies: @{username.lstrip('@')}",
    )


@threads_app.command("media")
def threads_media(
    username: str = typer.Argument(
        ...,
        help="Threads username, with or without leading '@'.",
        metavar="USERNAME",
    ),
    limit: int = LimitOpt,
    json: bool = JsonOpt,
) -> None:
    """List public media threads from /@user/media."""
    _run(
        lambda u: threads.media(u, limit=limit),
        username,
        json=json,
        title=f"Threads media: @{username.lstrip('@')}",
    )


@threads_app.command("reposts")
def threads_reposts(
    username: str = typer.Argument(
        ...,
        help="Threads username, with or without leading '@'.",
        metavar="USERNAME",
    ),
    limit: int = LimitOpt,
    json: bool = JsonOpt,
) -> None:
    """List public reposts from /@user/reposts."""
    _run(
        lambda u: threads.reposts(u, limit=limit),
        username,
        json=json,
        title=f"Threads reposts: @{username.lstrip('@')}",
    )


@threads_app.command("search")
def threads_search(
    query: str = typer.Argument(
        ...,
        help="Search query text.",
        metavar="QUERY",
    ),
    limit: int = LimitOpt,
    json: bool = JsonOpt,
) -> None:
    """Search public Threads posts.

    Results are the first server-rendered logged-out search batch, normalized
    into the same thread/post shape as profile tab results.
    """
    _run(
        lambda q: threads.search(q, limit=limit),
        query,
        json=json,
        title=f"Threads search: {query}",
    )


@fb_app.command("profile")
def fb_profile(
    username: str = typer.Argument(
        ...,
        help="Facebook page username or ID (e.g. 'zuck' or 'facebook').",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a Facebook profile or page (public OpenGraph metadata).

    Returns name, description, og:image (and all og:image variants with
    width/height), plus loose follower/likes counts grepped from the
    rendered HTML.

    Example:

      social facebook profile zuck
      social facebook profile facebook --json
    """
    _run(facebook.profile, username, json=json, title=f"Facebook: {username}")


@fb_app.command("post")
def fb_post(
    url: str = typer.Argument(
        ...,
        help="Full Facebook URL (https://www.facebook.com/...) OR a bare path "
             "like 'user/posts/123' / 'user/videos/456'.",
        metavar="URL_OR_PATH",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a Facebook post by URL (public OpenGraph metadata).

    Returns og:title, og:description, all og:image variants, and all
    og:video variants (with their type/width/height/secure_url).

    Both full URLs and bare paths are accepted:

      social facebook post https://www.facebook.com/zuck/posts/123
      social facebook post zuck/posts/123
    """
    _run(facebook.post, url, json=json, title="Facebook post")


@fb_app.command("photos")
def fb_photos(
    username: str = typer.Argument(
        ...,
        help="Facebook Page username/slug (e.g. 'facebook').",
        metavar="USERNAME",
    ),
    limit: int = typer.Option(24, "--limit", "-n", help="Max photos to return."),
    all_: bool = AllOpt,
    json: bool = JsonOpt,
) -> None:
    """List recent photos from a public Facebook Page.

    Each photo entry has:
      fbid       — the asset fbid (extracted from the CDN URL itself)
      asset_id   — internal asset id
      url        — direct CDN image URL
      permalink  — https://www.facebook.com/photo/?fbid=<fbid>

    Returned in document order (roughly newest-first). The response
    includes a `mode` field of "http" or "browser" so you can tell which
    path produced the data.

    Default (HTTP): one request → the ~10 photos FB server-renders.
    With --all: scrolls a headless Chromium until --limit is reached.
    Requires the \\[browser] extra (see `social --help`).

    Examples:

      social facebook photos facebook
      social facebook photos facebook --all --limit 100
      social facebook photos zuck -n 50 -a -j
    """
    _run(
        lambda u: facebook.photos(u, limit=limit, all=all_),
        username, json=json, title=f"Photos: {username}",
    )


@fb_app.command("videos")
def fb_videos(
    username: str = typer.Argument(
        ...,
        help="Facebook Page username/slug.",
        metavar="USERNAME",
    ),
    limit: int = typer.Option(24, "--limit", "-n", help="Max videos to return."),
    all_: bool = AllOpt,
    json: bool = JsonOpt,
) -> None:
    """List recent native MP4 video URLs from a public Facebook Page.

    Returns the actual playable MP4 URLs (the same ones the FB player
    streams). Titles / durations / dates are not reliably extractable
    from the obfuscated React payload — use the Graph API for those.

    Default (HTTP): one request → the ~10 videos FB server-renders.
    With --all: scrolls a headless Chromium until --limit is reached.
    Requires the \\[browser] extra.

    Examples:

      social facebook videos facebook
      social facebook videos facebook --all --limit 50
    """
    _run(
        lambda u: facebook.videos(u, limit=limit, all=all_),
        username, json=json, title=f"Videos: {username}",
    )


@fb_app.command("posts")
def fb_posts(
    username: str = typer.Argument(
        ...,
        help="Facebook Page username/slug.",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Best-effort: list post permalinks visible on a public Page.

    Facebook does not server-render the main post feed for logged-out
    visitors, so this usually returns very little (often just a pinned
    or cover post). The response includes an explicit `note` field
    flagging this.

    `--all` is NOT supported here: even with a real browser, FB does not
    expose the post feed to logged-out scrollers. For real post coverage
    you need either auth cookies or the Graph API with a token.

    Example:

      social facebook posts facebook
    """
    _run(facebook.posts, username, json=json, title=f"Posts: {username}")


@li_app.command("profile")
def li_profile(
    username: str = typer.Argument(
        ...,
        help="LinkedIn public profile slug or URL.",
        metavar="USERNAME_OR_URL",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a public LinkedIn person profile.

    Returns the public name, headline, description, image, current company,
    education, followers/connections text when present, and the canonical URL.

    Example:

      social linkedin profile some-person
      social linkedin profile https://www.linkedin.com/in/some-person/ --json
    """
    _run(linkedin.profile, username, json=json, title=f"LinkedIn profile: {username}")


@li_app.command("company")
def li_company(
    company_name: str = typer.Argument(
        ...,
        help="LinkedIn company slug or URL.",
        metavar="COMPANY_OR_URL",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a public LinkedIn company page.

    Returns business metadata such as description, industry, company size,
    headquarters, followers text, image/logo, and links to jobs/posts.

    Example:

      social linkedin company openai
      social linkedin company https://www.linkedin.com/company/openai/ --json
    """
    _run(linkedin.company, company_name, json=json, title=f"LinkedIn company: {company_name}")


@li_app.command("business")
def li_business(
    company_name: str = typer.Argument(
        ...,
        help="LinkedIn business/company slug or URL.",
        metavar="BUSINESS_OR_URL",
    ),
    json: bool = JsonOpt,
) -> None:
    """Alias for `social linkedin company`."""
    _run(linkedin.business, company_name, json=json, title=f"LinkedIn business: {company_name}")


@li_app.command("company-jobs")
def li_company_jobs(
    company_name: str = typer.Argument(
        ...,
        help="LinkedIn company slug or URL.",
        metavar="COMPANY_OR_URL",
    ),
    limit: int = typer.Option(25, "--limit", "-n", help="Max job cards to return."),
    json: bool = JsonOpt,
) -> None:
    """List jobs rendered on a public LinkedIn company jobs page.

    Example:

      social linkedin company-jobs linkedin
      social linkedin company-jobs https://www.linkedin.com/company/linkedin/ -n 50 --json
    """
    _run(
        lambda c: linkedin.company_jobs(c, limit=limit),
        company_name,
        json=json,
        title=f"LinkedIn company jobs: {company_name}",
    )


@li_app.command("company-posts")
def li_company_posts(
    company_name: str = typer.Argument(
        ...,
        help="LinkedIn company slug or URL.",
        metavar="COMPANY_OR_URL",
    ),
    limit: int = typer.Option(25, "--limit", "-n", help="Max post links to return."),
    json: bool = JsonOpt,
) -> None:
    """Best-effort public LinkedIn company activity/post links.

    LinkedIn commonly redirects company activity to sign-in for logged-out
    visitors, so this command returns whatever post links are public plus a
    note describing the limitation.
    """
    _run(
        lambda c: linkedin.company_posts(c, limit=limit),
        company_name,
        json=json,
        title=f"LinkedIn company posts: {company_name}",
    )


@li_app.command("school")
def li_school(
    school_name: str = typer.Argument(
        ...,
        help="LinkedIn school slug or URL.",
        metavar="SCHOOL_OR_URL",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a public LinkedIn school page."""
    _run(linkedin.school, school_name, json=json, title=f"LinkedIn school: {school_name}")


@li_app.command("post")
def li_post(
    url_or_urn: str = typer.Argument(
        ...,
        help="LinkedIn feed update URL, URN, or bare numeric activity id.",
        metavar="URL_OR_URN",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a public LinkedIn feed post/update."""
    _run(linkedin.post, url_or_urn, json=json, title="LinkedIn post")


@li_app.command("job")
def li_job(
    job_id_or_url: str = typer.Argument(
        ...,
        help="LinkedIn numeric job id or /jobs/view/... URL.",
        metavar="JOB_ID_OR_URL",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch one LinkedIn job posting."""
    _run(linkedin.job, job_id_or_url, json=json, title=f"LinkedIn job: {job_id_or_url}")


@li_app.command("jobs")
def li_jobs(
    keywords: str = typer.Argument(
        ...,
        help="Job search keywords.",
        metavar="KEYWORDS",
    ),
    location: str | None = typer.Option(None, "--location", "-l", help="Optional job search location."),
    limit: int = typer.Option(25, "--limit", "-n", help="Max job cards to return."),
    json: bool = JsonOpt,
) -> None:
    """Search LinkedIn public guest job cards."""
    _run(
        lambda q: linkedin.jobs(q, location=location, limit=limit),
        keywords,
        json=json,
        title=f"LinkedIn jobs: {keywords}",
    )


@li_app.command("search")
def li_search(
    query: str = typer.Argument(
        ...,
        help="Search query.",
        metavar="QUERY",
    ),
    kind: str = typer.Option(
        "all",
        "--type",
        "-t",
        help="Search type: all, people, companies, businesses, schools, posts, content, jobs.",
    ),
    location: str | None = typer.Option(None, "--location", "-l", help="Location for --type jobs."),
    limit: int = typer.Option(10, "--limit", "-n", help="Max results to return."),
    json: bool = JsonOpt,
) -> None:
    """Best-effort public LinkedIn search.

    Non-job search pages are often sign-in gated, so this command returns
    whatever public links LinkedIn renders for logged-out users. For jobs,
    it uses LinkedIn's guest job search endpoint.
    """
    _run(
        lambda q: linkedin.search(q, kind=kind, location=location, limit=limit),
        query,
        json=json,
        title=f"LinkedIn search: {query}",
    )


@reddit_app.command("subreddit")
def reddit_subreddit(
    name: str = typer.Argument(
        ...,
        help="Subreddit name, r/name path, or full Reddit URL.",
        metavar="SUBREDDIT",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch public subreddit metadata.

    Returns title, public description, subscriber / active-user counts, icons,
    banner images, content settings, flair/wiki settings, and visibility flags.

    Examples:

      social reddit subreddit python
      social reddit subreddit https://www.reddit.com/r/MachineLearning/ --json
    """
    _run(reddit.subreddit, name, json=json, title=f"Reddit subreddit: {name}")


@reddit_app.command("rules")
def reddit_rules(
    name: str = typer.Argument(
        ...,
        help="Subreddit name, r/name path, or full Reddit URL.",
        metavar="SUBREDDIT",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a subreddit's public rule list.

    Example:

      social reddit rules python
    """
    _run(reddit.rules, name, json=json, title=f"Reddit rules: {name}")


@reddit_app.command("posts")
def reddit_posts(
    name: str = typer.Argument(
        ...,
        help="Subreddit name, r/name path, or full Reddit URL.",
        metavar="SUBREDDIT",
    ),
    sort: str = RedditSortOpt,
    time_filter: str = RedditTimeOpt,
    limit: int = RedditLimitOpt,
    after: str | None = typer.Option(None, "--after", help="Reddit fullname cursor."),
    before: str | None = typer.Option(None, "--before", help="Reddit fullname cursor."),
    json: bool = JsonOpt,
) -> None:
    """List public posts from a subreddit.

    Sorts: hot, new, top, rising, controversial. The --time filter applies
    to top and controversial: hour, day, week, month, year, all.

    Examples:

      social reddit posts python
      social reddit posts python --sort top --time month --limit 50 --json
    """
    _run(
        lambda sr: reddit.posts(
            sr, sort=sort, time=time_filter, limit=limit, after=after, before=before
        ),
        name, json=json, title=f"Reddit posts: r/{name}",
    )


@reddit_app.command("user")
def reddit_user(
    username: str = typer.Argument(
        ...,
        help="Reddit username, u/name path, /user/name path, or full URL.",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch public Reddit user metadata.

    Returns karma totals, account flags, avatar, and the user's profile
    subreddit metadata when Reddit exposes it.

    Example:

      social reddit user spez
    """
    _run(reddit.user, username, json=json, title=f"Reddit user: u/{username}")


@reddit_app.command("user-posts")
def reddit_user_posts(
    username: str = typer.Argument(
        ...,
        help="Reddit username, u/name path, /user/name path, or full URL.",
        metavar="USERNAME",
    ),
    sort: str = typer.Option("new", "--sort", "-s", help="new, hot, top, controversial."),
    time_filter: str = typer.Option(
        "all", "--time", "-t", help="hour, day, week, month, year, all."
    ),
    limit: int = RedditLimitOpt,
    after: str | None = typer.Option(None, "--after", help="Reddit fullname cursor."),
    before: str | None = typer.Option(None, "--before", help="Reddit fullname cursor."),
    json: bool = JsonOpt,
) -> None:
    """List a user's submitted posts.

    Example:

      social reddit user-posts spez --limit 20
    """
    _run(
        lambda u: reddit.user_posts(
            u, sort=sort, time=time_filter, limit=limit, after=after, before=before
        ),
        username, json=json, title=f"Reddit user posts: u/{username}",
    )


@reddit_app.command("user-comments")
def reddit_user_comments(
    username: str = typer.Argument(
        ...,
        help="Reddit username, u/name path, /user/name path, or full URL.",
        metavar="USERNAME",
    ),
    sort: str = typer.Option("new", "--sort", "-s", help="new, hot, top, controversial."),
    time_filter: str = typer.Option(
        "all", "--time", "-t", help="hour, day, week, month, year, all."
    ),
    limit: int = RedditLimitOpt,
    after: str | None = typer.Option(None, "--after", help="Reddit fullname cursor."),
    before: str | None = typer.Option(None, "--before", help="Reddit fullname cursor."),
    json: bool = JsonOpt,
) -> None:
    """List a user's public comments.

    Example:

      social reddit user-comments spez --sort top --time year
    """
    _run(
        lambda u: reddit.user_comments(
            u, sort=sort, time=time_filter, limit=limit, after=after, before=before
        ),
        username, json=json, title=f"Reddit user comments: u/{username}",
    )


@reddit_app.command("post")
def reddit_post(
    post_or_url: str = typer.Argument(
        ...,
        help="Post ID, t3_ fullname, or full Reddit comments URL.",
        metavar="POST_OR_URL",
    ),
    sort: str = typer.Option(
        "confidence",
        "--sort", "-s",
        help="Comment sort: confidence, top, new, controversial, old, qa, live.",
    ),
    limit: int = typer.Option(100, "--limit", "-n", help="Max comments to request (1-100)."),
    depth: int | None = typer.Option(None, "--depth", help="Max nested comment depth."),
    json: bool = JsonOpt,
) -> None:
    """Fetch a Reddit post and nested comments.

    Returns normalized post metadata, rich media fields (preview images,
    Reddit video, gallery, embeds), and a nested comment tree including
    `more` placeholders when Reddit omits deeper branches.

    Examples:

      social reddit post 1abcde
      social reddit post https://www.reddit.com/r/python/comments/... --json
    """
    _run(
        lambda ref: reddit.post(ref, sort=sort, limit=limit, depth=depth),
        post_or_url, json=json, title="Reddit post",
    )


@reddit_app.command("search")
def reddit_search(
    query: str = typer.Argument(..., help="Search query.", metavar="QUERY"),
    subreddit: str | None = typer.Option(
        None, "--subreddit", "-r", help="Restrict search to this subreddit."
    ),
    sort: str = typer.Option(
        "relevance", "--sort", "-s", help="relevance, hot, top, new, comments."
    ),
    time_filter: str = typer.Option(
        "all", "--time", "-t", help="hour, day, week, month, year, all."
    ),
    limit: int = RedditLimitOpt,
    after: str | None = typer.Option(None, "--after", help="Reddit fullname cursor."),
    before: str | None = typer.Option(None, "--before", help="Reddit fullname cursor."),
    json: bool = JsonOpt,
) -> None:
    """Search Reddit globally or inside a subreddit.

    Examples:

      social reddit search "python packaging"
      social reddit search "release" --subreddit python --sort new --limit 10
    """
    _run(
        lambda q: reddit.search(
            q,
            subreddit=subreddit,
            sort=sort,
            time=time_filter,
            limit=limit,
            after=after,
            before=before,
        ),
        query, json=json, title=f"Reddit search: {query}",
    )


@tt_app.command("profile")
def tt_profile(
    username: str = typer.Argument(
        ...,
        help="TikTok handle, with or without leading '@' (e.g. 'tiktok' or '@scout2015').",
        metavar="USERNAME",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a TikTok creator profile.

    Returns profile identity, counts exposed by the public creator embed,
    avatar URLs, bio/signature, and the recent videos that TikTok includes
    in profile embeds. Private / underage accounts may only return oEmbed
    metadata, or may not be embeddable at all.

    Example:

      social tiktok profile tiktok
      social tiktok profile @scout2015 --json
    """
    _run(tiktok.profile, username, json=json, title=f"TikTok: @{username.lstrip('@')}")


@tt_app.command("videos")
def tt_videos(
    username: str = typer.Argument(
        ...,
        help="TikTok handle, with or without leading '@'.",
        metavar="USERNAME",
    ),
    limit: int = typer.Option(10, "--limit", "-n", help="Max videos to return."),
    json: bool = JsonOpt,
) -> None:
    """List recent videos exposed by a TikTok creator embed.

    TikTok's creator profile embed currently exposes a selection of up to
    ten recent videos. Each item includes the TikTok URL, description, cover
    URLs, dimensions, play count, and a direct signed MP4 URL when TikTok
    includes one in the embed payload.

    Example:

      social tiktok videos scout2015
      social tiktok videos scout2015 --limit 5 --json
    """
    _run(
        lambda u: tiktok.videos(u, limit=limit),
        username, json=json, title=f"TikTok videos: @{username.lstrip('@')}",
    )


@tt_app.command("video")
def tt_video(
    url_or_id: str = typer.Argument(
        ...,
        help="Full TikTok video URL, embed URL, or bare numeric video ID.",
        metavar="URL_OR_ID",
    ),
    json: bool = JsonOpt,
) -> None:
    """Fetch a TikTok video or image post by URL or numeric ID.

    TikTok now client-renders video embeds and login-gates video pages, so a
    bare ID returns official oEmbed data only. A full @user/video URL for one
    of the creator's ~10 most recent videos is enriched from the creator
    embed: description, author stats, play count, covers, signed MP4 URL.
    Older layouts with server-rendered video data are still parsed when
    TikTok serves them (music, hashtags, image-post carousels, durations).

    Examples:

      social tiktok video https://www.tiktok.com/@scout2015/video/6718335390845095173
      social tiktok video 6718335390845095173 --json
    """
    _run(tiktok.video, url_or_id, json=json, title=f"TikTok video: {url_or_id}")


def _entrypoint_path() -> Path:
    """Resolve the actual `social` script in the current venv."""
    # sys.argv[0] is the script being invoked; resolve through any existing symlink.
    candidate = Path(sys.argv[0]).resolve()
    if candidate.exists() and candidate.name in {"social", "social.exe"}:
        return candidate
    # Fallback: look next to the active python interpreter.
    sibling = Path(sys.executable).parent / "social"
    if sibling.exists():
        return sibling.resolve()
    raise FileNotFoundError("Could not locate the `social` entrypoint to symlink.")


@app.command("install")
def install_cmd(
    target: Path = typer.Option(
        DEFAULT_INSTALL_DIR,
        "--target", "-t",
        help="Directory to place the symlink in.",
    ),
    name: str = typer.Option("social", "--name", "-n", help="Symlink name."),
    force: bool = typer.Option(False, "--force", "-f", help="Replace an existing symlink."),
) -> None:
    """Symlink the `social` binary into a directory on your PATH.

    By default this links into `~/.local/bin` so the command works from any
    shell. The link points at the venv-bound entrypoint, so dependencies
    resolve correctly no matter where you invoke it from.

    Examples:

      social install                       # default ~/.local/bin
      social install -t /usr/local/bin     # custom target dir
      social install -n soc                # custom symlink name
      social install --force               # replace an existing link
    """
    try:
        source = _entrypoint_path()
    except FileNotFoundError as e:
        err_console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    target.mkdir(parents=True, exist_ok=True)
    link = target / name

    if link.is_symlink() or link.exists():
        existing = link.resolve() if link.is_symlink() else link
        if existing == source and not force:
            console.print(f"[green]Already installed:[/green] {link} -> {source}")
            return
        if not force:
            err_console.print(
                f"[red]{link} already exists[/red] (-> {existing}). Use --force to replace."
            )
            raise typer.Exit(1)
        link.unlink()

    link.symlink_to(source)
    console.print(f"[green]Linked[/green] {link} -> {source}")

    path_entries = os.environ.get("PATH", "").split(os.pathsep)
    if str(target) not in path_entries:
        console.print(
            f"[yellow]Note:[/yellow] {target} is not on $PATH. "
            f"Add it to your shell rc: [bold]export PATH=\"{target}:$PATH\"[/bold]"
        )


@app.command("uninstall")
def uninstall_cmd(
    target: Path = typer.Option(
        DEFAULT_INSTALL_DIR, "--target", "-t",
        help="Directory the symlink lives in.",
    ),
    name: str = typer.Option(
        "social", "--name", "-n", help="Symlink name to remove.",
    ),
) -> None:
    """Remove the symlink created by `social install`.

    Refuses to delete the target if it's a real file rather than a symlink,
    so you can't accidentally nuke an unrelated binary at that path.
    """
    link = target / name
    if not link.is_symlink():
        err_console.print(
            f"[red]{link} is not a symlink[/red] "
            f"({'missing' if not link.exists() else 'real file — refusing to delete'})."
        )
        raise typer.Exit(1)
    link.unlink()
    console.print(f"[green]Removed[/green] {link}")


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(app() or 0)
