# social

A small Python CLI to fetch public profile, post, business, search, and job
info from **X / Twitter**, **Instagram**, **Threads**, **Facebook**,
**LinkedIn**, **Reddit**, and **TikTok**. Built with
[typer](https://typer.tiangolo.com/) and
[curl_cffi](https://github.com/yifeikong/curl_cffi) (impersonates a real Chrome
to slip past basic anti-bot filters).

No API keys required. By default the CLI reads public pages and embeds.
On macOS, Reddit search, answers, and comments can also use Chrome to render
pages that require JavaScript or browser verification.

## Install

```bash
git clone https://github.com/skrtdev/social.git
cd social
python3 -m venv .venv
.venv/bin/pip install -e .
```

Make `social` available system-wide:

```bash
.venv/bin/social install      # symlinks into ~/.local/bin
```

(Uses a plain `ln -s` — no pipx, no system Python pollution. `social uninstall`
removes it.)

**Optional: browser-backed pagination.** The default HTTP path returns the
first ~10 photos / videos a Page server-renders. To scroll for more, install
the `[browser]` extra and use `--all`:

```bash
.venv/bin/pip install -e '.[browser]'
.venv/bin/playwright install chromium      # ~100 MB one-time download
social facebook photos facebook --all --limit 200
```

This launches a headless Chromium, dismisses FB's login modal with ESC, and
scrolls until `--limit` items are collected (or the page runs out).

## Usage

```bash
# X / Twitter
social x profile jack
social x tweet 20

# Instagram
social instagram profile instagram
social instagram profile https://www.instagram.com/associazione.sud/ -j
social instagram post DYkrf_cS9-t        # bare shortcode
social instagram post https://www.instagram.com/p/DYkrf_cS9-t/

# Threads
social threads profile zuck
social threads post DCkkKl_OGb1
social threads post https://www.threads.com/@threads/post/DCkkKl_OGb1
social threads posts threads --limit 12
social threads replies zuck
social threads media instagram
social threads reposts threads
social threads search "meta ai" --limit 10

# Facebook
social facebook profile zuck
social facebook post https://www.facebook.com/zuck/posts/...
social facebook photos facebook             # ~10 most recent photos (HTTP)
social facebook photos facebook --all -n 200  # scroll for more (needs [browser])
social facebook videos facebook              # recent native MP4 URLs
social facebook videos facebook --all -n 100  # scroll for more
social facebook posts  facebook              # best-effort permalinks (limited)

# LinkedIn
social linkedin profile some-person
social linkedin company openai
social linkedin business openai              # alias for company
social linkedin company-jobs linkedin -n 25
social linkedin company-posts openai         # best-effort; often sign-in gated
social linkedin school stanford-university
social linkedin post urn:li:activity:123456789
social linkedin job 1234567890
social linkedin jobs "founding engineer" --location "San Francisco" -n 25
social linkedin search "openai" --type companies

# Reddit
social reddit subreddit python
social reddit posts python --limit 10
social reddit post z1c9z
social reddit post 1wvm5lh --comments -n 10 -j
social reddit post https://www.reddit.com/r/python/comments/...
social reddit search "studying in italy"
social reddit search "student housing" --type posts --expand -n 5
social reddit search "student housing" --type comments -n 5
social reddit answers "How do students find housing in Italy?" -j
social reddit comments 1wvm5lh -n 50 -j
social reddit comment 1wvm5lh pdczof2
social reddit comment https://www.reddit.com/r/StudyInItaly/comments/1wvm5lh/comment/pdczof2/

# TikTok
social tiktok profile scout2015
social tiktok videos scout2015 --limit 10
social tiktok video https://www.tiktok.com/@scout2015/video/6718335390845095173
social tiktok video 6718335390845095173       # bare video ID
```

Add `--json` / `-j` to any command for raw JSON instead of the rich table.

### Reddit search, answers and discussions

The CLI tries HTTP first. When Reddit needs JavaScript, search, answers,
and discussions automatically render in an isolated headless Playwright
WebKit session. Each command discards its temporary profile on exit.
Install WebKit once in the project's virtual environment.

```bash
.venv/bin/pip install -e '.[browser]'
.venv/bin/python -m playwright install webkit
```

Subreddit feeds, individual posts without replies, and single comments
use public embeds and don't need Playwright. Reddit may translate content
according to the browser locale or limit AI questions.

If Reddit asks for verification, `--browser` on macOS uses your current
Chrome session, including any signed-in Reddit account. The CLI opens a new
tab, reads a temporary complete webpage and removes the temporary files.
It closes the tab if it still points to the requested page. macOS may ask
for Automation permission. This mode works without Playwright.

You can also use Chrome's **Save Page As → Webpage, Complete** on any
platform after the results appear. Pass the HTML
file itself. The accompanying assets directory is optional.

```bash
social reddit search --html search.html -j
social reddit answers --html ask.html -j
social reddit search --type comments --html comment-search.html -j
social reddit comments --html discussion.html -n 100 -j
```

- `search` reads the All tab by default, including the AI preview when
  present. Use `--type posts` or `--type comments` for the corresponding tab.
  `--expand` fetches full posts and matched comments from public embeds, even
  with `--html`. Without expansion, importing HTML is offline.
- `answers` reads Reddit's own Ask response, linked quotes and source posts.
  A saved All page yields `mode: preview`. Search results are separate from
  citations and the preview may have no source links.
- `comments` lists the loaded thread in page order, including nested replies.
  Each entry has a bare ID, a prefixed parent ID (`t1_` comment or `t3_` post)
  and depth when available. Deleted entries can have a null body. `count`
  is the number returned and `num_comments` is the post's reported total.
  `comment` fetches one specific comment by URL or a pair of IDs without Chrome.
- `--limit` caps results already on the page. To include more, expand replies
  or scroll the results in Chrome before saving and using `--html`.

## What you get back

**X tweets** — full media: thumbnail, every `video_info.variants` rendition
(MP4 bitrates + HLS), best-MP4 convenience field, duration, aspect ratio,
alt text, entities (hashtags, mentions, expanded URLs).

**Instagram profiles** — profile URLs load the public page directly over HTTP.
The CLI reads the first grid in display order (typically 12 posts), including
pinned posts and collaborations. Handles first try the profile API, then the
public page if the API is unavailable. The profile embed can add engagement
counts, timestamps and carousel images to matching posts or supply a smaller
feed when the grid is absent. The `source` field identifies the data used
(e.g. `profile+embed`). Each post includes its own Instagram URL.

`posts` is the account's total. `recent_posts` contains only the public sample.
With metadata alone (`og`), this list is empty. `count_labels` preserves
displayed values such as `13K`, which can differ from the account data.

**Instagram posts** — LD+JSON path with images, videos, carousel walking;
falls back to OpenGraph metadata (which is what IG currently serves to
logged-out scrapers, as of the time of writing).

**Threads profiles and posts** — web-rendered Relay payloads with profile bio,
follower count, verification/private flags, profile images, recent threads,
replies/media/reposts tabs, post text, author, reply/repost/quote counts,
image/video/carousel media, link previews, and quoted/reposted post details
when rendered. Falls back to OpenGraph metadata if the richer payload is
missing.

**Facebook** — OpenGraph metadata on profile/post pages with grouped
`og:image` / `og:video` variants (each with its own `width` / `height` / `type`).
Plus scraped page feeds: `photos` returns recent photos with CDN URLs +
permalinks; `videos` returns native MP4 playable URLs. Post-feed text isn't
server-rendered to logged-out visitors, so `posts` is best-effort and thin.
Groups always require login — not supported.

**LinkedIn profiles** — public logged-out person metadata: name, headline,
description, image, current company, education, followers/connections text
when present, and canonical URL.

**LinkedIn businesses / companies / schools** — public page metadata: name,
description, logo/image, website, industry, company size, headquarters, type,
founded date, specialties, followers text, and jobs/posts URLs when LinkedIn
renders them.

**LinkedIn posts** — public feed update metadata by full URL, URN, or numeric
activity id: title/text, author, published/updated time, image, and video when
OpenGraph or JSON-LD exposes it.

**LinkedIn jobs and search** — `job` fetches a single posting by id or URL using
LinkedIn's guest job endpoint with JSON-LD and criteria parsing. `jobs` returns
public guest search cards with job id, title, company, location, listed date,
salary text, image, and URL. `search` best-effort parses logged-out public
search pages for people, companies/businesses, schools, posts, and jobs.
`company-jobs` lists job cards rendered directly on a company's public jobs
page, and `company-posts` extracts public company activity links when LinkedIn
does not redirect that page to sign-in.

**Reddit** — public embeds provide subreddit metadata, the default feed,
individual comments and posts with text, score, comment count, images and
video (MP4 / HLS). Rendered web pages provide search results, AI answers
and visible discussion threads.

**TikTok** — creator profiles through public embed pages: handle, nickname,
bio/signature, verification state, follower/following/like/video counts, avatar
URLs, and up to 10 recent embed-visible videos with covers, dimensions, play
counts, and signed MP4 URLs when exposed. `video` takes a full URL or bare
numeric ID. TikTok now client-renders video embeds and login-gates video pages,
so a bare ID returns only official oEmbed data (id + embed markup); a full
`@user/video/<id>` URL for a recent video is enriched from the creator embed
with description, author stats, play count, covers, and a signed MP4 URL.

## Caveats

The default HTTP paths are unauthenticated:

- **X** rate-limits the syndication endpoint aggressively per-IP.
- **Instagram** sometimes exposes only public page metadata. Requests that
  receive HTTP 403 or 429 stop immediately.
- **Threads** redirects legacy `threads.net` URLs to `threads.com` and exposes
  only the first logged-out server-rendered batch for profile tabs/search.
  Official Threads API access requires OAuth and is oriented around connected
  account data, not arbitrary public profiles.
- **Facebook** gates the post feed and most reactions behind login.
- **LinkedIn** gates most non-job data behind sign-in. Jobs are the richest
  logged-out surface; profiles, businesses, posts, and search return whatever
  public metadata LinkedIn renders.
- **Reddit** may require verification or limit AI questions. Search and
  comments cover the loaded page. Subreddit embeds cannot be sorted or paged.
- **TikTok** login-gates normal profile/video pages and client-renders video
  embeds; this CLI uses the public creator embed plus official oEmbed, so
  single-video data is thin and direct media URLs are signed and expire.

For real volume or richer fields (private accounts, full timelines, official
Threads account data, native MP4 URLs on FB videos,
non-expiring TikTok media URLs), use the official APIs with a token.

## Development

```bash
.venv/bin/pytest                 # unit tests, fully mocked (no network)
.venv/bin/pytest -m network      # live smoke tests against all platforms
```

Live tests gracefully `skip` on 429s / rate-limits so they don't false-fail.
