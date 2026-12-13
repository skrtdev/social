# social

A small Python CLI to fetch public profile, post, business, search, and job
info from **X / Twitter**, **Instagram**, **Threads**, **Facebook**,
**LinkedIn**, **Reddit**, and **TikTok**. Built with
[typer](https://typer.tiangolo.com/) and
[curl_cffi](https://github.com/yifeikong/curl_cffi) (impersonates a real Chrome
to slip past basic anti-bot filters).

No API keys required — everything goes through the platforms' public
embed / OpenGraph / `.json` surfaces. That means the data is shallower than
what the official Graph / X / Reddit APIs return, but you can run it with zero
setup.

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
social reddit rules python
social reddit posts python --sort top --time week --limit 25
social reddit user spez
social reddit user-posts spez --limit 20
social reddit user-comments spez --sort top --time year
social reddit post https://www.reddit.com/r/python/comments/...
social reddit search "python packaging" --subreddit python --sort new

# TikTok
social tiktok profile scout2015
social tiktok videos scout2015 --limit 10
social tiktok video https://www.tiktok.com/@scout2015/video/6718335390845095173
social tiktok video 6718335390845095173       # bare video ID
```

Add `--json` / `-j` to any command for raw JSON instead of the rich table.

## What you get back

**X tweets** — full media: thumbnail, every `video_info.variants` rendition
(MP4 bitrates + HLS), best-MP4 convenience field, duration, aspect ratio,
alt text, entities (hashtags, mentions, expanded URLs).

**Instagram profiles** — bio, counts, and the ~12 most recent posts with
`display_url`, `video_url`, every `thumbnail_resources` resolution, carousel
children (each with their own media URLs), `product_type` (so you can tell
reels apart from feed posts), accessibility captions.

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

**Reddit** — public `.json` endpoints for subreddit metadata, rules, subreddit
listings, user profiles, user submissions/comments, post detail pages with
nested comments, and global or subreddit-scoped search. Posts include rich media
normalization for preview images, galleries, Reddit-hosted video, embeds,
crossposts, flair, score/comment counts, and safety flags.

**TikTok** — creator profiles through public embed pages: handle, nickname,
bio/signature, verification state, follower/following/like/video counts, avatar
URLs, and up to 10 recent embed-visible videos with covers, dimensions, play
counts, and signed MP4 URLs when exposed. `video` takes a full URL or bare
numeric ID. TikTok now client-renders video embeds and login-gates video pages,
so a bare ID returns only official oEmbed data (id + embed markup); a full
`@user/video/<id>` URL for a recent video is enriched from the creator embed
with description, author stats, play count, covers, and a signed MP4 URL.

## Caveats

These are all unauthenticated, public-only paths:

- **X** rate-limits the syndication endpoint aggressively per-IP.
- **Instagram** sometimes serves `_a=1` JSON, sometimes only OpenGraph; both
  paths are supported.
- **Threads** redirects legacy `threads.net` URLs to `threads.com` and exposes
  only the first logged-out server-rendered batch for profile tabs/search.
  Official Threads API access requires OAuth and is oriented around connected
  account data, not arbitrary public profiles.
- **Facebook** gates the post feed and most reactions behind login.
- **LinkedIn** gates most non-job data behind sign-in. Jobs are the richest
  logged-out surface; profiles, businesses, posts, and search return whatever
  public metadata LinkedIn renders.
- **Reddit** serves public logged-out `.json`, but refuses it (HTTP 403) from
  some networks/IPs and under volume; private, quarantined, or gated
  communities can also fail or return thinner payloads.
- **TikTok** login-gates normal profile/video pages and client-renders video
  embeds; this CLI uses the public creator embed plus official oEmbed, so
  single-video data is thin and direct media URLs are signed and expire.

For real volume or richer fields (private accounts, full timelines, official
Threads account data, native MP4 URLs on FB videos, authenticated Reddit
actions, non-expiring TikTok media URLs), use the official APIs with a token.

## Development

```bash
.venv/bin/pytest                 # unit tests, fully mocked (no network)
.venv/bin/pytest -m network      # live smoke tests against all platforms
```

Live tests gracefully `skip` on 429s / rate-limits so they don't false-fail.
