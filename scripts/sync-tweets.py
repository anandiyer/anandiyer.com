#!/usr/bin/env python3
"""
Pull @ai's new posts from the X API into data/twitter-archive.json, then
rebuild the /writing/twitter/ pages and the homepage rail.

    X_CONSUMER_KEY=… X_CONSUMER_SECRET=… X_ACCESS_TOKEN=… X_ACCESS_TOKEN_SECRET=… \
      python3 scripts/sync-tweets.py

Uses GET /2/users/:id/tweets with since_id = newest archived post, so each run
only fetches (and is only billed for) posts newer than what's stored. Reading
your own timeline with your own user token counts as an "owned read" on X's
pay-per-use plan. Retweets are excluded server-side.

Auth is OAuth 1.0a user context: the four values from the app's "Keys and
tokens" page in the X developer console, generated for the @ai account.
Stdlib only, so the GitHub Action needs no pip install.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import pathlib
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
STORE = ROOT / "data" / "twitter-archive.json"
USER_ID = "13949232"  # @ai, from account.js in the X data export
API = f"https://api.x.com/2/users/{USER_ID}/tweets"


def oauth1_header(method: str, url: str, params: dict) -> str:
    ck, cs = os.environ["X_CONSUMER_KEY"], os.environ["X_CONSUMER_SECRET"]
    tk, ts = os.environ["X_ACCESS_TOKEN"], os.environ["X_ACCESS_TOKEN_SECRET"]
    oauth = {
        "oauth_consumer_key": ck,
        "oauth_nonce": secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": tk,
        "oauth_version": "1.0",
    }
    q = lambda s: urllib.parse.quote(str(s), safe="~")
    pairs = sorted((q(k), q(v)) for k, v in {**params, **oauth}.items())
    base = "&".join([method, q(url), q("&".join(f"{k}={v}" for k, v in pairs))])
    key = f"{q(cs)}&{q(ts)}".encode()
    oauth["oauth_signature"] = base64.b64encode(
        hmac.new(key, base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{q(k)}="{q(v)}"' for k, v in sorted(oauth.items()))


def get(params: dict) -> dict:
    url = f"{API}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={
        "Authorization": oauth1_header("GET", API, params),
        "User-Agent": "anandiyer.com-archive-sync",
    })
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:500]
            if e.code == 429 and attempt < 2:
                reset = int(e.headers.get("x-rate-limit-reset", time.time() + 60))
                time.sleep(max(5, min(900, reset - time.time())))
                continue
            raise SystemExit(f"X API {e.code}: {body}")


def to_record(t: dict) -> dict:
    note = t.get("note_tweet") or {}
    text = html.unescape(note.get("text") or t["text"])  # v2 text is HTML-escaped
    ents = note.get("entities") or t.get("entities") or {}
    # Media links aren't in note entities; take them from the post's own.
    all_urls = list({u["url"]: u for u in (ents.get("urls") or []) + [
        u for u in (t.get("entities") or {}).get("urls", []) if u.get("media_key")]}.values())

    media = [u["url"] for u in all_urls if u.get("media_key")]
    kinds = {("video" if "/video/" in u.get("expanded_url", "") else "photo")
             for u in all_urls if u.get("media_key")}
    urls = {u["url"]: u.get("unwound_url") or u.get("expanded_url") or u["url"]
            for u in all_urls if not u.get("media_key")}

    reply_uid = t.get("in_reply_to_user_id")
    parent = next((r["id"] for r in t.get("referenced_tweets", [])
                   if r["type"] == "replied_to"), None)
    is_reply = bool(reply_uid) and reply_uid != USER_ID
    reply_to = None
    if is_reply:
        # v2 keeps the leading @handles in the text; the first is the parent's
        # author. Strip them, as the export builder does.
        mentions = sorted((t.get("entities") or {}).get("mentions", []),
                          key=lambda m: m["start"])
        reply_to = mentions[0]["username"] if mentions and mentions[0]["start"] == 0 else None
        while text.startswith("@"):
            head, _, rest = text.partition(" ")
            text = rest.lstrip()

    m = t.get("public_metrics") or {}
    created = t["created_at"].replace(".000Z", "+00:00").replace("Z", "+00:00")
    return {
        "id": t["id"],
        "created_at": created,
        "kind": "reply" if is_reply else "tweet",
        "reply_to": reply_to,
        "reply_to_id": parent if is_reply else None,
        "thread": bool(parent) and reply_uid == USER_ID,
        "text": text.strip(),
        "urls": urls,
        "media": media,
        "media_types": sorted(kinds),
        "likes": m.get("like_count", 0),
        "retweets": m.get("retweet_count", 0),
    }


def main() -> int:
    recs = json.loads(STORE.read_text())
    since = max(recs, key=lambda r: int(r["id"]))["id"]

    params = {
        "since_id": since,
        "max_results": "100",
        "exclude": "retweets",
        "tweet.fields": "created_at,entities,note_tweet,referenced_tweets,"
                        "in_reply_to_user_id,public_metrics",
    }
    new, token = [], None
    while True:
        p = dict(params, **({"pagination_token": token} if token else {}))
        page = get(p)
        new += page.get("data", [])
        token = page.get("meta", {}).get("next_token")
        if not token:
            break

    have = {r["id"] for r in recs}
    added = [to_record(t) for t in new if t["id"] not in have]
    print(f"fetched {len(new)} posts since {since}; {len(added)} new", file=sys.stderr)
    if not added:
        return 0

    recs = sorted(recs + added, key=lambda r: r["created_at"], reverse=True)
    STORE.write_text(json.dumps(recs, ensure_ascii=False, separators=(",", ":")) + "\n")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build-twitter-archive.py"),
                    "--from-json"], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
