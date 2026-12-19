"""Live news, deals and market headlines from public feeds, checked every hour.

Sources that allow automated reading: PokéBeach front-page news, ICv2, the TCGplayer
seller blog, and Google News searches (which pick up deal and restock posts from outlets
like Mashable, ComicBook and IGN). Headlines and links only; no article text is copied.

python -m radar.news            # update docs/data/news.json and ping new deals
python -m radar.news --dry-run  # print, send nothing, write nothing
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus

import requests
import yaml

from . import notify

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; pokemon-restock-radar/1.3; +https://sparan54-sketch.github.io/pokemon-restock-radar/)"
KEEP_DAYS = 5
MAX_ITEMS = 120

DEAL_RE = re.compile(
    r"restock|back in stock|in stock|price cut|price drop|under market|below market|all-time low|"
    r"\bdeal\b|\bdeals\b|\bsale\b|\bsave\b|\$\d|pre-?order|queue|drawing|lottery|sold out|drop(s|ped)? (at|on|today)|"
    r"now available|where to buy", re.I)
MARKET_RE = re.compile(r"price trends?|market|prices? (climb|drop|rise|fall|jump)|worth|value|sold for|sales|"
                       r"most expensive|investing|graded|psa|population", re.I)
POKEMON_RE = re.compile(r"pok[eé]mon|tcg pocket|pikachu|charizard|elite trainer box", re.I)


def google_news(query: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"


def _text(el, tag):
    found = el.find(tag)
    return html.unescape((found.text or "").strip()) if found is not None and found.text else ""


def parse_rss(xml_text: str) -> list[dict]:
    """Return [{title, link, published, category, source}] from an RSS feed."""
    root = ET.fromstring(xml_text)
    out = []
    for item in root.iter("item"):
        pub = _text(item, "pubDate")
        try:
            when = parsedate_to_datetime(pub).astimezone(timezone.utc) if pub else None
        except (TypeError, ValueError):
            when = None
        src_el = item.find("source")
        out.append({
            "title": _text(item, "title"),
            "link": _text(item, "link"),
            "published": when.isoformat(timespec="minutes") if when else "",
            "category": _text(item, "category"),
            "source": html.unescape(src_el.text.strip()) if src_el is not None and src_el.text else "",
        })
    return out


def classify(title: str, default: str) -> str:
    if DEAL_RE.search(title):
        return "deal"
    if MARKET_RE.search(title):
        return "market"
    return default


STORES = ["Pokémon Center", "Target", "Walmart", "Amazon", "Best Buy", "GameStop", "Costco", "Sam's Club",
          "Barnes & Noble", "TCGplayer", "eBay", "Dick's"]


def store_of(title: str) -> str:
    t = title.lower().replace("pokemon center", "pokémon center")
    for s in STORES:
        if s.lower() in t:
            return s
    return ""


def key_of(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())[:70]


def collect(cfg: dict, fetch=None) -> tuple[list[dict], list[str]]:
    """Fetch every configured feed. Returns (items, errors)."""
    ncfg = cfg.get("news", {})
    session = requests.Session()
    session.headers["User-Agent"] = UA

    def get(url):
        if fetch:
            return fetch(url)
        r = session.get(url, timeout=25)
        time.sleep(0.5)
        r.raise_for_status()
        return r.text

    items, errors = [], []
    for feed in ncfg.get("feeds", []):
        url = feed["url"] if "url" in feed else google_news(feed["google"])
        try:
            rows = parse_rss(get(url))
        except Exception as exc:  # noqa: BLE001 - one dead feed shouldn't stop the rest
            errors.append(f"{feed['name']}: {exc}")
            continue
        for r in rows:
            title, source = r["title"], r["source"] or feed["name"]
            if "google" in feed and " - " in title:  # Google News appends " - Outlet"
                title, _, tail = title.rpartition(" - ")
                source = r["source"] or tail
            if feed.get("category") and r["category"] != feed["category"]:
                continue
            if (feed.get("pokemon_only") or "google" in feed) and not POKEMON_RE.search(title):
                continue
            if not title or not r["link"]:
                continue
            items.append({"title": title, "link": r["link"], "source": source, "published": r["published"],
                          "kind": classify(title, feed.get("kind", "news")), "via": feed["name"],
                          "store": store_of(title),
                          "key": key_of(title)})
    return items, errors


def merge(previous: list[dict], fresh: list[dict], now: datetime) -> tuple[list[dict], list[dict]]:
    """Combine with what we had; return (all items to keep, items never seen before)."""
    seen = {p["key"]: p for p in previous}
    out, new = {}, []
    for it in fresh:
        k = it["key"]
        if k in out:
            continue
        old = seen.get(k)
        it["first_seen"] = old["first_seen"] if old else now.isoformat(timespec="minutes")
        if not old:
            new.append(it)
        out[k] = it
    for k, p in seen.items():  # keep recent items that dropped out of the feeds
        out.setdefault(k, p)
    cutoff = now - timedelta(days=KEEP_DAYS)

    def when(i):
        return datetime.fromisoformat(i.get("published") or i["first_seen"])

    kept = [i for i in out.values() if when(i) >= cutoff]
    kept.sort(key=when, reverse=True)
    return kept[:MAX_ITEMS], new


def alert_items(new: list[dict], now: datetime, first_run: bool) -> list[dict]:
    """Deals worth a phone ping: new to us and published in the last 6 hours."""
    if first_run:
        return []
    out = []
    for it in new:
        if it["kind"] != "deal":
            continue
        pub = datetime.fromisoformat(it["published"]) if it.get("published") else now
        if now - pub <= timedelta(hours=6):
            out.append(it)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    out_path = ROOT / "docs" / "data" / "news.json"
    previous = json.loads(out_path.read_text())["items"] if out_path.exists() else []
    now = datetime.now(timezone.utc)

    fresh, errors = collect(cfg)
    items, new = merge(previous, fresh, now)
    for e in errors:
        print(f"feed error: {e}", file=sys.stderr)
    print(f"{len(fresh)} headlines fetched, {len(new)} new, {len(items)} kept")

    pings = alert_items(new, now, first_run=not previous)
    if pings and cfg.get("news", {}).get("ping_deals", True):
        body = "\n\n".join(f"{p['title']} ({p['source']})\n{p['link']}" for p in pings[:6])
        title = "New Pokemon deal posted" if len(pings) == 1 else f"{len(pings)} new Pokemon deals posted"
        print(f"--- ALERT: {title}\n{body}")
        if not args.dry_run:
            notify.send(title, body, pings[0]["link"], os.environ.get("NTFY_TOPIC"),
                        os.environ.get("NTFY_SERVER") or "https://ntfy.sh",
                        os.environ.get("DISCORD_WEBHOOK_URL"), priority="default")

    if args.dry_run:
        for it in items[:25]:
            print(f"[{it['kind']}] {it['published'][:16]} {it['source']}: {it['title']}")
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"updated": now.isoformat(timespec="minutes"),
                                    "feeds_ok": len(cfg.get("news", {}).get("feeds", [])) - len(errors),
                                    "errors": errors, "items": items}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
