# anandiyer.com

Personal site for Anand Iyer. Plain HTML + CSS + a tiny vanilla-JS island that
hydrates the four content rails from `/data/*.json`. No build step, no framework.

## Stack
- GitHub Pages (`master` branch, served from repo root)
- `CNAME` → `anandiyer.com`
- Aesthetic: Collison-style — serif (Charter), off-white background, single column

## Local preview
```sh
cd anand-site
python3 -m http.server 8080
# open http://localhost:8080
```
(Use a real server, not `file://`, so `fetch('/data/...')` works.)

## Editing content
All editable copy lives in two places:

| What           | Where                       | Refresh                          |
|----------------|------------------------------|----------------------------------|
| Bio / sections | `index.html` (prose inline)  | manual                           |
| Investments    | `data/investments.json`      | manual                           |
| Writing        | `data/writing.json`          | manual                           |
| Talks & press  | `data/talks.json`            | manual                           |
| Tweets         | `data/tweets.json` + `/writing/twitter/` | **auto, daily** (see below) |

### Tweet archive (`/writing/twitter/`)
Static, crawlable pages of every tweet: newest year at `/writing/twitter/`, older
years at `/writing/twitter/<YYYY>/`. Built from an X data export (Settings → Your
account → Download an archive):

```sh
python3 scripts/build-twitter-archive.py ~/Dropbox/twitter-YYYY-MM-DD-<hash>
```

This writes `data/twitter-archive.json`, the year pages, and the sitemap entries.
Retweets are dropped; replies to others are in the HTML but hidden behind a
"Show replies" toggle. `--from-json` rebuilds pages from the stored JSON alone.
The build also rewrites `data/tweets.json`, the homepage rail (newest 12 tweets).

**Daily sync.** `.github/workflows/sync-tweets.yml` runs `scripts/sync-tweets.py`
every day at 13:37 UTC (and on demand from the Actions tab). It asks the X API
for posts newer than the newest one in `data/twitter-archive.json`, merges them,
rebuilds, and commits only if something changed. Cost on X's pay-per-use plan is
the "owned read" rate per new post, so cents a month.

Setup, once: in the X developer console, create an app with Read permission,
add credits, and on "Keys and tokens" generate the API key/secret and the
access token/secret for @ai. Store them as repo secrets:

```sh
gh secret set X_CONSUMER_KEY
gh secret set X_CONSUMER_SECRET
gh secret set X_ACCESS_TOKEN
gh secret set X_ACCESS_TOKEN_SECRET
```

Until those exist the workflow logs a warning and does nothing. GitHub pauses
scheduled workflows after 60 days with no repo activity; the bot's own commits
count, but a long quiet stretch on X can trip it — re-enable from the Actions tab.
The old syndication scraper (`fetch-tweets.py`, hourly) is gone: X now answers
it with 429s and the rail had been frozen since Nov 2025.

## Deploy
Push to `master`. GitHub Pages auto-serves. Cache-bust CSS/JS via `?v=YYYYMMDDx` if needed.
