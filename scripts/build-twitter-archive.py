#!/usr/bin/env python3
"""
Build the static tweet archive at /writing/twitter/ from an X data export.

    python3 scripts/build-twitter-archive.py ~/Dropbox/twitter-YYYY-MM-DD-<hash>

Reads data/tweets.js and data/note-tweet.js from the export, writes:
  data/twitter-archive.json          cleaned records (source of truth for rebuilds)
  writing/twitter/index.html         newest year
  writing/twitter/<YYYY>/index.html  every other year
and refreshes the twitter URLs in sitemap.xml.

Pass --from-json to rebuild the pages from data/twitter-archive.json alone.

Pages are plain static HTML (no JS needed to read them) so every tweet is
crawlable. Retweets are dropped (not Anand's words). Replies to other people are
in the HTML but hidden until the reader ticks "Show replies"; self-replies
(threads) count as originals. Media isn't re-hosted — tweets carry a link back
to X instead.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import html
import json
import pathlib
import re
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
HANDLE = "ai"
SITE = "https://anandiyer.com"
BASE = "/writing/twitter/"
TZ = ZoneInfo("America/Los_Angeles")
CSS_VER = "20261203a"
CUR = ' aria-current="page"'


# ── Load export ────────────────────────────────────────────────────────────

def load_js(path: pathlib.Path):
    raw = path.read_text(encoding="utf-8")
    return json.loads(raw[raw.index("["):])


def parse_ts(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y")


def from_export(export: pathlib.Path) -> list[dict]:
    data = export / "data"
    tweets = [x["tweet"] for x in load_js(data / "tweets.js")]
    notes = [x["noteTweet"] for x in load_js(data / "note-tweet.js")]

    # Long-form ("note") tweets are stored truncated in tweets.js; the full text
    # lives in note-tweet.js. The export doesn't link them, but they share the
    # creation second, so match on that (and on the text prefix when ambiguous).
    notes_by_ts = collections.defaultdict(list)
    for n in notes:
        ts = dt.datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00"))
        notes_by_ts[int(ts.timestamp())].append(n)

    own_ids = {t["id_str"] for t in tweets}
    out = []
    for t in tweets:
        text = t["full_text"]
        if text.startswith("RT @"):
            continue  # retweet

        created = parse_ts(t["created_at"])
        urls = {u["url"]: u.get("expanded_url") or u["url"]
                for u in t["entities"].get("urls", [])}
        media = (t.get("extended_entities") or t["entities"]).get("media", [])
        media_urls = {m["url"] for m in media}

        # Timestamps can differ by a second, and a reply's note text lacks the
        # leading @handles, so compare on a normalised prefix.
        sec = int(created.timestamp())
        cands = [n for d in (0, -1, 1, -2, 2) for n in notes_by_ts.get(sec + d, [])]
        head = re.sub(r"^(?:@\w+\s+)+", "", html.unescape(text))[:30]
        note = next((n for n in cands
                     if re.sub(r"^(?:@\w+\s+)+", "", n["core"]["text"])[:30] == head), None)
        if note:
            text = note["core"]["text"]
            for u in note["core"].get("urls", []):
                urls[u["shortUrl"]] = u.get("expandedUrl") or u["shortUrl"]
        else:
            text = html.unescape(text)

        reply_to = t.get("in_reply_to_screen_name")
        reply_id = t.get("in_reply_to_status_id_str")
        is_thread = bool(reply_id) and (reply_to or "").lower() == HANDLE
        kind = "reply" if reply_id and not is_thread else "tweet"

        if kind == "reply":
            # Drop the leading @handles X prepends to replies; they're shown as
            # "Replying to @x" instead.
            text = re.sub(r"^(?:@\w+\s+)+", "", text)

        out.append({
            "id": t["id_str"],
            "created_at": created.isoformat(),
            "kind": kind,
            "reply_to": reply_to if kind == "reply" else None,
            "reply_to_id": reply_id if kind == "reply" else None,
            "thread": is_thread and reply_id in own_ids,
            "text": text.strip(),
            "urls": {k: v for k, v in urls.items() if k not in media_urls},
            "media": [m["url"] for m in media],
            "media_types": sorted({m.get("type", "photo") for m in media}),
            "likes": int(t.get("favorite_count", 0)),
            "retweets": int(t.get("retweet_count", 0)),
        })

    out.sort(key=lambda r: r["created_at"], reverse=True)
    return out


# ── Render ─────────────────────────────────────────────────────────────────

T_CO = re.compile(r"https?://t\.co/\w+")
MENTION = re.compile(r"(?<![\w@])@(\w{1,15})")
HASHTAG = re.compile(r"(?<![\w#&])#(\w+)")


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def short(u: str) -> str:
    d = re.sub(r"^https?://(www\.)?", "", u)
    return d if len(d) <= 40 else d[:39] + "…"


def render_text(r: dict) -> str:
    text = r["text"]
    for m in r["media"]:
        text = text.replace(m, "")
    text = text.strip()

    # Tokenise on t.co links first so the mention/hashtag passes never touch
    # anything inside an <a>.
    parts, last = [], 0
    for m in T_CO.finditer(text):
        parts.append(("t", text[last:m.start()]))
        parts.append(("u", m.group(0)))
        last = m.end()
    parts.append(("t", text[last:]))

    out = []
    for kind, s in parts:
        if kind == "u":
            target = r["urls"].get(s)
            if not target:
                continue  # dangling media/quote link with no expansion
            out.append(f'<a href="{esc(target)}" rel="nofollow noopener">{esc(short(target))}</a>')
            continue
        s = esc(s)
        s = MENTION.sub(lambda m: f'<a href="https://x.com/{m.group(1)}" rel="nofollow noopener">@{m.group(1)}</a>', s)
        s = HASHTAG.sub(lambda m: f'<a href="https://x.com/hashtag/{m.group(1)}" rel="nofollow noopener">#{m.group(1)}</a>', s)
        out.append(s)
    return "".join(out).strip().replace("\n", "<br>")


def tweet_url(r: dict) -> str:
    return f"https://x.com/{HANDLE}/status/{r['id']}"


def render_tweet(r: dict) -> str:
    created = dt.datetime.fromisoformat(r["created_at"]).astimezone(TZ)
    date = created.strftime("%b %-d, %Y")
    url = tweet_url(r)
    cls = "tw tw--reply" if r["kind"] == "reply" else "tw"

    ctx = ""
    if r["kind"] == "reply" and r["reply_to"]:
        target = f"https://x.com/{r['reply_to']}/status/{r['reply_to_id']}"
        ctx = (f'<div class="tw-ctx">Replying to '
               f'<a href="{esc(target)}" rel="nofollow noopener">@{esc(r["reply_to"])}</a></div>')
    elif r.get("thread"):
        ctx = '<div class="tw-ctx">Thread</div>'

    media = ""
    if r["media"]:
        n = len(r["media"])
        label = ("video" if "video" in r["media_types"]
                 else "GIF" if "animated_gif" in r["media_types"]
                 else ("photo" if n == 1 else f"{n} photos"))
        media = f'<a class="tw-media" href="{url}" rel="noopener">View {label} on X ↗</a>'

    body = render_text(r)
    return (
        f'<article class="{cls}" id="t{r["id"]}">'
        f"{ctx}"
        f'<div class="tw-text">{body}</div>'
        f"{media}"
        f'<div class="tw-foot"><a href="{url}" rel="noopener">'
        f'<time datetime="{created.isoformat()}">{date}</time></a></div>'
        f"</article>"
    )


def page_path(year: int, newest: int) -> str:
    return BASE if year == newest else f"{BASE}{year}/"


def render_page(year: int, recs: list[dict], years: list[int], counts: dict) -> str:
    newest = years[0]
    path = page_path(year, newest)
    n_tw = sum(r["kind"] == "tweet" for r in recs)
    n_re = len(recs) - n_tw

    if year == newest:
        title = "Tweets by Anand Iyer (@ai)"
        h1 = "Tweets"
        desc = (f"Every tweet Anand Iyer (@ai) has posted on X, newest first, "
                f"from {years[-1]} to {newest}, archived on anandiyer.com with links to the originals.")
    else:
        title = f"Tweets by Anand Iyer (@ai) in {year}"
        h1 = f"Tweets from {year}"
        desc = (f"All {n_tw} tweets Anand Iyer (@ai) posted on X in {year}, "
                f"newest first, with links back to each original on x.com.")

    year_nav = " ".join(
        f'<a href="{page_path(y, newest)}"{CUR if y == year else ""}>{y}</a>'
        for y in years
    )

    by_month = collections.OrderedDict()
    for r in recs:
        m = dt.datetime.fromisoformat(r["created_at"]).astimezone(TZ).strftime("%B")
        by_month.setdefault(m, []).append(r)
    body = "\n".join(
        f'<section class="tw-month"><h2 class="label">{m} {year}</h2>\n'
        + "\n".join(render_tweet(r) for r in rs)
        + "</section>"
        for m, rs in by_month.items()
    )

    i = years.index(year)
    pager = []
    if i > 0:
        pager.append(f'<a href="{page_path(years[i-1], newest)}">← {years[i-1]}</a>')
    else:
        pager.append("<span></span>")
    if i < len(years) - 1:
        pager.append(f'<a href="{page_path(years[i+1], newest)}">{years[i+1]} →</a>')

    total = sum(c[0] for c in counts.values())
    ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": title,
        "url": SITE + path,
        "description": desc,
        "author": {"@id": f"{SITE}/#person"},
        "about": {"@id": f"{SITE}/#person"},
        "isPartOf": {"@type": "WebSite", "url": SITE + "/", "name": "Anand Iyer"},
    }

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <!-- Generated by scripts/build-twitter-archive.py — don't edit by hand. -->
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(desc)}" />
  <meta name="author" content="Anand Iyer" />
  <meta name="robots" content="index, follow, max-snippet:-1" />
  <link rel="canonical" href="{SITE}{path}" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="Anand Iyer" />
  <meta property="og:title" content="{esc(title)}" />
  <meta property="og:description" content="{esc(desc)}" />
  <meta property="og:url" content="{SITE}{path}" />
  <meta property="og:image" content="{SITE}/images/og.png" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:site" content="@ai" />
  <meta name="twitter:title" content="{esc(title)}" />
  <meta name="twitter:description" content="{esc(desc)}" />
  <meta name="twitter:image" content="{SITE}/images/og.png" />
  <meta name="theme-color" content="#1a1a1a" />
  <meta name="color-scheme" content="light" />
  <script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
  <link rel="icon" type="image/x-icon" href="/favicon.ico" />
  <link rel="icon" type="image/png" sizes="32x32" href="/images/favicon-32x32.png" />
  <link rel="apple-touch-icon" sizes="180x180" href="/images/apple-touch-icon.png" />
  <link rel="stylesheet" href="/css/style.css?v={CSS_VER}" />
</head>
<body>

<header class="site">
  <a class="name" href="/">Anand Iyer</a>
  <nav>
    <a href="/#writing">Writing</a>
    <a href="{BASE}">Tweets</a>
    <a href="https://anandiyer.substack.com" target="_blank" rel="noopener">Blog</a>
    <a href="/#contact">Contact</a>
  </nav>
</header>

<main class="wrap tw-page">
  <section class="tw-head">
    <h1>{h1}</h1>
    <p class="lede">
      {"Everything I've posted as" if year == newest else f"{n_tw:,} tweets posted as"}
      <a href="https://x.com/ai">@ai</a>{f" since {years[-1]} — {total:,} tweets in all" if year == newest else f" in {year}"}, newest first.
      Each one links back to the original on X.
    </p>
    <nav class="tw-years" aria-label="Years">{year_nav}</nav>
    {f'<label class="tw-toggle"><input type="checkbox" id="show-replies" /> Show {n_re:,} replies</label>' if n_re else ""}
  </section>

{body}

  <nav class="tw-pager">{"".join(pager)}</nav>
</main>

<footer class="site">
  <span>© Anand Iyer · San Francisco</span>
  <span>
    <a href="https://x.com/ai">X</a> ·
    <a href="https://anandiyer.substack.com">Substack</a> ·
    <a href="https://canonical.cc">Canonical</a> ·
    <a href="https://www.linkedin.com/in/anandiyer/">LinkedIn</a>
  </span>
</footer>

<script>
  // Replies are in the HTML for crawlers; hidden for readers until asked for.
  (function () {{
    var cb = document.getElementById("show-replies");
    if (!cb) return;
    var key = "tw-show-replies";
    var sync = function () {{ document.body.classList.toggle("show-replies", cb.checked); }};
    cb.checked = localStorage.getItem(key) === "1" || /^#t\\d+$/.test(location.hash) &&
      !!document.querySelector(location.hash + ".tw--reply");
    sync();
    cb.addEventListener("change", function () {{ localStorage.setItem(key, cb.checked ? "1" : "0"); sync(); }});
  }})();
</script>
</body>
</html>
"""


def write_rail(recs: list[dict], n: int = 12) -> None:
    """Homepage tweet rail (data/tweets.json, read by js/render.js): the
    newest standalone tweets — no replies, no thread continuations."""
    out = []
    for r in recs:
        if r["kind"] != "tweet" or r.get("thread"):
            continue
        text = r["text"]
        for m in r["media"]:
            text = text.replace(m, "")
        text = T_CO.sub(lambda m: r["urls"].get(m.group(0), ""), text).strip()
        if not text:
            continue
        created = dt.datetime.fromisoformat(r["created_at"]).astimezone(TZ)
        out.append({"text": text, "date": created.strftime("%b %-d, %Y"),
                    "handle": HANDLE, "url": tweet_url(r)})
        if len(out) == n:
            break
    (ROOT / "data" / "tweets.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n")


def write_sitemap(years: list[int]) -> None:
    sm = ROOT / "sitemap.xml"
    xml = sm.read_text()
    xml = re.sub(r"\s*<url>\s*<loc>https://anandiyer\.com/writing/twitter/.*?</url>", "", xml, flags=re.S)
    today = dt.date.today().isoformat()
    entries = "".join(
        f"\n  <url>\n    <loc>{SITE}{page_path(y, years[0])}</loc>\n    <lastmod>{today}</lastmod>\n"
        f"    <changefreq>{'weekly' if y == years[0] else 'yearly'}</changefreq>\n"
        f"    <priority>{'0.6' if y == years[0] else '0.3'}</priority>\n  </url>"
        for y in years
    )
    xml = xml.replace("\n</urlset>", entries + "\n</urlset>")
    sm.write_text(xml)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("export", nargs="?", help="path to the unzipped X data export")
    ap.add_argument("--from-json", action="store_true",
                    help="rebuild pages from data/twitter-archive.json")
    args = ap.parse_args()

    store = ROOT / "data" / "twitter-archive.json"
    if args.from_json:
        recs = json.loads(store.read_text())
    else:
        if not args.export:
            ap.error("give the export path, or --from-json")
        recs = from_export(pathlib.Path(args.export).expanduser())
        store.write_text(json.dumps(recs, ensure_ascii=False, separators=(",", ":")) + "\n")

    by_year = collections.defaultdict(list)
    for r in recs:
        by_year[dt.datetime.fromisoformat(r["created_at"]).astimezone(TZ).year].append(r)
    years = sorted(by_year, reverse=True)
    counts = {y: (sum(r["kind"] == "tweet" for r in rs), len(rs)) for y, rs in by_year.items()}

    out = ROOT / "writing" / "twitter"
    for y in years:
        d = out if y == years[0] else out / str(y)
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(render_page(y, by_year[y], years, counts))
    write_sitemap(years)
    write_rail(recs)

    n_tw = sum(c[0] for c in counts.values())
    print(f"{len(recs)} records ({n_tw} tweets, {len(recs) - n_tw} replies) "
          f"across {len(years)} year pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
