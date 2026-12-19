"""Live news, deals and market headlines from public feeds, checked every hour.

Sources that allow automated reading: PokéBeach front-page news, ICv2, the TCGplayer
seller blog, Google News searches, and r/PKMNTCGDeals via Google News RSS (direct
Reddit feeds are blocked). Headlines and links only; no article text is copied.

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
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus

import requests
import yaml

from . import calendar as calendar_mod
from . import notify
from .msrp import check_price

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; pokemon-restock-radar/1.3; +https://sparan54-sketch.github.io/pokemon-restock-radar/)"
KEEP_DAYS = 5
MAX_ITEMS = 180
RESERVE = {"deal": 50, "reddit": 25, "market": 20, "news": 40}

DEAL_RE = re.compile(
    r"restock|back in stock|in stock|price cut|price drop|under market|below market|all-time low|"
    r"\bdeal\b|\bdeals\b|\bsale\b|\bsave\b|\$\d|pre-?order|queue|drawing|lottery|sold out|"
    r"drop(s|ped)? (at|on|today)|now available|where to buy|\blive\b", re.I)
DROP_RE = re.compile(r"drawing|lotter(?:y|ies)|queue|\bdrop(s|ped)?\b|restock|in stock|\blive\b", re.I)
EVENT_RE = re.compile(r"drawing|lotter(?:y|ies)|queue", re.I)
PRICE_DROP_RE = re.compile(r"price drop|dropped to|drops to|has dropped|drop to|all-time low", re.I)


def is_drop_event(title: str) -> bool:
    t = title or ""
    if EVENT_RE.search(t):
        return True
    if PRICE_DROP_RE.search(t) or re.search(r"tcg live|tcg pocket", t, re.I):
        return False
    return bool(re.search(r"\bdrops?\b", t, re.I))
MARKET_RE = re.compile(r"price trends?|market|prices? (climb|drop|rise|fall|jump)|worth|value|sold for|sales|"
                       r"most expensive|investing|graded|psa|population", re.I)
POKEMON_RE = re.compile(r"pok[eé]mon|tcg pocket|pikachu|charizard|elite trainer box", re.I)
NOISE_RE = re.compile(
    r"\bauction\b|sold for|\bstolen\b|\bsteal\b|tcg pocket|coinbase|rip app|\bmillion\b|\bbillion\b|"
    r"\$\d+(?:\.\d+)?\s*[kmb]\b|onchain|digital pack", re.I)
SEALED_RE = re.compile(
    r"elite trainer|\betb\b|booster (box|bundle|pack|display)|collection|mini tin|\btin\b|blister|"
    r"battle deck|build & battle|upc\b|ultra[- ]premium|sealed|booster", re.I)
PRICE_RE = re.compile(r"\$\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")
STOP = {"the", "a", "an", "of", "for", "to", "at", "in", "on", "and", "or", "with", "from",
        "pokemon", "pokémon", "tcg", "is", "are", "this", "that"}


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


STORES = ["Pokémon Center", "Target", "Walmart", "Amazon", "Best Buy", "GameStop", "Costco", "Sam's Club",
          "Barnes & Noble", "TCGplayer", "eBay", "Dick's"]


def store_of(title: str) -> str:
    t = title.lower().replace("pokemon center", "pokémon center").replace("samsclub", "sam's club")
    t = t.replace("sams club", "sam's club")
    for s in STORES:
        if s.lower() in t:
            return s
    if "samsclub" in title.lower() or "sam's club" in title.lower():
        return "Sam's Club"
    return ""


def tokens(title: str) -> set[str]:
    t = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", t)
    return {w for w in words if w not in STOP and len(w) > 1}


def similar_title(a: str, b: str, threshold: float = 0.72) -> bool:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    union = len(ta | tb)
    jacc = inter / union if union else 0
    return jacc >= threshold or (inter >= 6 and jacc >= 0.58)


def key_of(title: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "", (title or "").lower())[:70]
    return key or "untitled"


def is_noise(title: str) -> bool:
    return bool(NOISE_RE.search(title or ""))


def has_retail_context(title: str) -> bool:
    return bool(store_of(title) or SEALED_RE.search(title or ""))


def classify(title: str, default: str, reddit: bool = False) -> str:
    if is_noise(title):
        if MARKET_RE.search(title):
            return "market"
        return "news" if default == "deal" else default
    if reddit and DROP_RE.search(title):
        return "deal"
    if DEAL_RE.search(title) and (has_retail_context(title) or reddit):
        return "deal"
    if MARKET_RE.search(title):
        return "market"
    return default if default != "deal" or has_retail_context(title) else "news"


def parse_price(title: str) -> float | None:
    if is_noise(title):
        return None
    text = title or ""
    found = []
    for m in PRICE_RE.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        after = text[m.end():m.end() + 8].lower()
        before = text[max(0, m.start() - 18):m.start()].lower()
        # "$10 off" / "save almost $15" are discounts, not the shelf price.
        if after.lstrip().startswith("off") or "save" in before or before.rstrip().endswith("over"):
            continue
        if 1 <= val <= 800:
            found.append(val)
    return found[-1] if found else None


def msrp_tag(title: str, price: float | None, cfg: dict) -> str:
    if price is None:
        return "unknown"
    pc = check_price(title, price, cfg)
    if not pc.product_type or pc.msrp is None:
        return "unknown"
    return "at_msrp" if pc.ok else "over_msrp"


def enrich_item(item: dict, cfg: dict) -> dict:
    title = item.get("title", "")
    price = parse_price(title)
    item["price"] = price
    item["msrp_tag"] = msrp_tag(title, price, cfg)
    item["drop"] = is_drop_event(title)
    item["key"] = item.get("key") or key_of(title)
    if not item.get("store"):
        item["store"] = store_of(title)
    return item


def is_alert_deal(item: dict) -> bool:
    title = item.get("title", "")
    if item.get("kind") != "deal" or is_noise(title):
        return False
    if item.get("via") == "Reddit" and DROP_RE.search(title):
        return True
    return has_retail_context(title)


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
        reddit = (feed.get("via") == "Reddit") or ("PKMNTCGDeals" in str(feed.get("google", "")))
        via = feed.get("via") or feed["name"]
        for r in rows:
            title, source = r["title"], r["source"] or feed["name"]
            if "google" in feed and " - " in title:  # Google News appends " - Outlet"
                title, _, tail = title.rpartition(" - ")
                source = r["source"] or tail
            if feed.get("category") and r["category"] != feed["category"]:
                continue
            needs_pokemon = (feed.get("pokemon_only") or "google" in feed) and not feed.get("assume_pokemon")
            if needs_pokemon and not POKEMON_RE.search(title):
                continue
            if not title or not r["link"]:
                continue
            item = {"title": title, "link": r["link"], "source": source, "published": r["published"],
                    "kind": classify(title, feed.get("kind", "news"), reddit=reddit), "via": via,
                    "store": store_of(title), "key": key_of(title)}
            items.append(enrich_item(item, cfg))
    return items, errors


def _when(i: dict) -> datetime:
    stamp = i.get("published") or i.get("first_seen")
    try:
        return datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _ensure_key(item: dict) -> dict:
    item["key"] = item.get("key") or key_of(item.get("title", ""))
    return item


def _is_dup(item: dict, kept: list[dict]) -> bool:
    for other in kept:
        if item.get("key") and item["key"] == other.get("key"):
            return True
        if similar_title(item.get("title", ""), other.get("title", "")):
            return True
    return False


def _cap(items: list[dict]) -> list[dict]:
    """Keep the newest items, but reserve slots so Reddit/deals aren't crowded out."""
    items = sorted(items, key=_when, reverse=True)
    picked, seen = [], set()

    def take(pred, n):
        for it in items:
            if len([p for p in picked if pred(p)]) >= n:
                break
            if it["key"] in seen or not pred(it):
                continue
            picked.append(it)
            seen.add(it["key"])

    take(lambda i: i.get("via") == "Reddit", RESERVE["reddit"])
    take(lambda i: i.get("kind") == "deal", RESERVE["deal"])
    take(lambda i: i.get("kind") == "market", RESERVE["market"])
    take(lambda i: i.get("kind") == "news", RESERVE["news"])
    for it in items:
        if len(picked) >= MAX_ITEMS:
            break
        if it["key"] not in seen:
            picked.append(it)
            seen.add(it["key"])
    picked.sort(key=_when, reverse=True)
    return picked[:MAX_ITEMS]


def merge(previous: list[dict], fresh: list[dict], now: datetime) -> tuple[list[dict], list[dict]]:
    """Combine with what we had; return (all items to keep, items never seen before)."""
    previous = [_ensure_key(dict(p)) for p in previous]
    seen_prev = {p["key"]: p for p in previous}
    kept: list[dict] = []
    new: list[dict] = []
    for it in fresh:
        it = _ensure_key(dict(it))
        if _is_dup(it, kept):
            continue
        old = seen_prev.get(it["key"])
        if not old:
            # Also treat a similar previous title as already seen.
            old = next((p for p in previous if similar_title(it["title"], p.get("title", ""))), None)
        it["first_seen"] = old["first_seen"] if old and old.get("first_seen") else now.isoformat(timespec="minutes")
        if not old:
            new.append(it)
        kept.append(it)
    for p in previous:
        if not _is_dup(p, kept):
            kept.append(p)
    cutoff = now - timedelta(days=KEEP_DAYS)
    kept = [i for i in kept if _when(i) >= cutoff]
    return _cap(kept), new


def alert_items(new: list[dict], now: datetime, first_run: bool) -> list[dict]:
    """Deals worth a phone ping: new to us and published in the last 6 hours."""
    if first_run:
        return []
    out = []
    for it in new:
        if not is_alert_deal(it):
            continue
        pub = datetime.fromisoformat(it["published"]) if it.get("published") else now
        if now - pub <= timedelta(hours=6):
            out.append(it)
    return out


def _write_calendar(cfg: dict, items: list[dict], now: datetime) -> None:
    path = ROOT / "docs" / "data" / "calendar.json"
    previous = {}
    if path.exists():
        try:
            previous = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            previous = {}
    data = calendar_mod.build(news_items=items, previous=previous, now=now)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False))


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
    items = [enrich_item(it, cfg) for it in items]
    for e in errors:
        print(f"feed error: {e}", file=sys.stderr)
    print(f"{len(fresh)} headlines fetched, {len(new)} new, {len(items)} kept")

    pings = alert_items(new, now, first_run=not previous)
    env = dict(os.environ)
    if pings and cfg.get("news", {}).get("ping_deals", True) and not notify.in_quiet_hours(cfg, env, now):
        grouped = notify.group_deal_stories(pings)
        body = "\n\n".join(f"{p['title']} ({p['source']})\n{p['link']}" for p in grouped[:6])
        title = "New Pokemon deal posted" if len(grouped) == 1 else f"{len(grouped)} new Pokemon deals posted"
        print(f"--- ALERT: {title}\n{body}")
        if not args.dry_run:
            click = grouped[0]["link"]
            notify.send(title, body, click, env.get("NTFY_TOPIC"),
                        env.get("NTFY_SERVER") or "https://ntfy.sh",
                        env.get("DISCORD_WEBHOOK_URL"), priority="default",
                        actions=[("view", "Open product", click)] if click else None)

    if args.dry_run:
        for it in items[:25]:
            print(f"[{it['kind']}] {it['published'][:16]} {it['source']}: {it['title']}")
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"updated": now.isoformat(timespec="minutes"),
                                    "feeds_ok": len(cfg.get("news", {}).get("feeds", [])) - len(errors),
                                    "errors": errors, "items": items}, indent=1, ensure_ascii=False))
    try:
        _write_calendar(cfg, items, now)
        print("Wrote docs/data/calendar.json")
    except Exception as exc:  # noqa: BLE001 - keep yesterday's calendar if sources fail
        print(f"calendar.json not updated: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
