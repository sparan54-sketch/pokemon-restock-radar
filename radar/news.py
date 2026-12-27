"""Live news, deals and market intel from public feeds, checked every hour.

Sources that allow automated reading: PokéBeach front-page news, ICv2, the TCGplayer
seller blog, Google News searches, PokéGuardian, Serebii, YouTube channel feeds, X
restock accounts via Google News, and r/PKMNTCGDeals plus r/PokeInvesting via Google
News RSS (direct Reddit feeds are blocked). Each item stores a short plain-text
summary so the GitHub Pages app can show the takeaway without sending people away.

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
KEEP_DAYS = 30
SEREBII_KEEP_DAYS = 60
MAX_ITEMS = 180
SUMMARY_LEN = 420
RESERVE = {"deal": 50, "reddit": 25, "pokeinvesting": 12, "x": 35, "youtube": 12, "serebii": 6,
           "pokeguardian": 10, "pokebeach": 8, "market": 20, "news": 40}
GOOGLE_PAUSE = 1.5
X_HANDLES = (
    "PokemonRestocks", "PokemonTCGIntel", "PokemonRestockr", "switchstock",
    "PokemonDealsX", "PokemonFindr", "PokeGuardian",
)
X_HANDLE_RE = re.compile(r"(?:x|twitter)\.com/(" + "|".join(X_HANDLES) + r")\b|@(" + "|".join(X_HANDLES) + r")\b", re.I)
ATOM_NS = {
    "a": "http://www.w3.org/2005/Atom",
    "media": "http://search.yahoo.com/mrss/",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}
CONTENT_ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"
MEDIA_THUMB = "{http://search.yahoo.com/mrss/}thumbnail"
MEDIA_CONTENT = "{http://search.yahoo.com/mrss/}content"
IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.I)
OG_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']'
    r'|<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    re.I)
IMAGE_URL_RE = re.compile(r"\.(?:jpg|jpeg|png|webp|gif)(?:\?|$)", re.I)
SEREBII_TCG_RE = re.compile(r"pok[eé]mon tcg|trading card game|\btrading card\b", re.I)
YT_ID_RE = re.compile(r"(?:v=|/embed/|/vi/|youtu\.be/)([\w-]{11})")
PG_DATE_RE = re.compile(
    r"(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{4})",
    re.I)
MONTH_NUM = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
SEREBII_BOILER_RE = re.compile(
    r"This update will be amended throughout the day.*?send them in\.?",
    re.I | re.S)
VIDEO_BOILER_RE = re.compile(
    r"(?:join us on discord\s*[-:]?\s*\S+|subscribe to our shorts channel!?|"
    r"check out buyee[^.!\n]*[.!]?|https?://\S+)",
    re.I,
)

DEAL_RE = re.compile(
    r"restock|back in stock|in stock|price cut|price drop|under market|below market|under msrp|below msrp|all-time low|"
    r"\bdeal\b|\bdeals\b|\bsale\b|\bsave\b|\$\d|\d+\s*dollars?|pre-?order|queue|drawing|lottery|sold out|"
    r"drop(s|ped)? (at|on|today)|now available|where to buy|\blive\b", re.I)
DROP_RE = re.compile(r"drawing|lotter(?:y|ies)|queue|\bdrop(s|ped)?\b|restock|in stock|\blive\b", re.I)
EVENT_RE = re.compile(r"drawing|lotter(?:y|ies)|queue", re.I)
PRICE_DROP_RE = re.compile(r"price drop|dropped to|drops to|has dropped|drop to|all-time low", re.I)
RETAIL_LIVE_RE = re.compile(
    r"(?:costco|walmart|target|sam'?s club|samsclub|best buy|pok[eé]mon center).{0,48}\blive\b|"
    r"\blive\b.{0,48}(?:costco|walmart|target|sam'?s club|samsclub|best buy|pok[eé]mon center)",
    re.I)
GUIDE_RE = re.compile(r"\bguide\b|where to visit|travel guide", re.I)
INVEST_KEEP_RE = re.compile(
    r"price|worth|value|market|spike|hold|sealed|stash|graded|psa|cgc|bgs|\bpop\b|"
    r"msrp|print|allocat|invest|etb|booster|\btin\b|slab|under market|below msrp",
    re.I)
INVEST_DROP_RE = re.compile(
    r"mail day|what did you pick|addicted|localized rip|best card i got|"
    r"callouts|in over my head|biggest buy|this or that",
    re.I)


def is_drop_event(title: str) -> bool:
    t = title or ""
    if is_noise(t):
        return False
    if EVENT_RE.search(t):
        return True
    if PRICE_DROP_RE.search(t) or re.search(r"tcg live|tcg pocket", t, re.I):
        return False
    if RETAIL_LIVE_RE.search(t):
        return True
    # Bare "drop" is too loose for calendar events ("face drop", holiday posts).
    if re.search(r"\bdrops?\b", t, re.I) and (
            store_of(t) or SEALED_RE.search(t) or re.search(r"pok[eé]mon center|preorder", t, re.I)):
        return True
    return False
MARKET_RE = re.compile(r"price trends?|market|prices? (climb|drop|rise|fall|jump)|worth|value|sold for|sales|"
                       r"most expensive|investing|graded|psa|population", re.I)
POKEMON_RE = re.compile(r"pok[eé]mon|pikachu|charizard|elite trainer box", re.I)
NOISE_RE = re.compile(
    r"\bauction\b|sold for|\bstolen\b|\bsteal(?:ing)?\b|\btheft\b|\bheist\b|tcg pocket|coinbase|"
    r"rip app|\bmillion\b|\bbillion\b|\$\d+(?:\.\d+)?\s*[kmb]\b|onchain|digital pack", re.I)
SEALED_RE = re.compile(
    r"elite trainer|\betb\b|booster (box|bundle|pack|display)|collection|mini tin|\btin\b|blister|"
    r"battle deck|build & battle|upc\b|ultra[- ]premium|sealed|booster", re.I)
PRICE_RE = re.compile(r"\$\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")
WORD_PRICE_RE = re.compile(
    r"\b(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?)\s*(?:us\s*)?dollars?\b", re.I)
STOP = {"the", "a", "an", "of", "for", "to", "at", "in", "on", "and", "or", "with", "from",
        "pokemon", "pokémon", "tcg", "is", "are", "this", "that"}


def google_news(query: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"


def _text(el, tag):
    found = el.find(tag)
    return html.unescape((found.text or "").strip()) if found is not None and found.text else ""


def plain_text(raw: str) -> str:
    """Strip tags and collapse whitespace so feed HTML becomes readable copy."""
    text = html.unescape(raw or "")
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"Click to expand\.\.\.\s*Read more\.?", " ", text, flags=re.I)
    text = re.sub(r"(?:^|\s)#[\w]+", " ", text)
    return " ".join(text.split())


def clip_summary(text: str, limit: int = SUMMARY_LEN) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: max(limit - 1, 1)].rsplit(" ", 1)[0].rstrip(" ,;:")
    return (cut or text[:limit]).rstrip() + "…"


def useful_summary(raw: str, title: str = "") -> str:
    """Keep a snippet only when it adds more than the headline itself."""
    text = clip_summary(plain_text(raw))
    if not text:
        return ""
    compact_text = re.sub(r"[^a-z0-9]+", "", text.lower())
    compact_title = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    if compact_title and compact_text == compact_title:
        return ""
    if compact_title and compact_text.startswith(compact_title) and len(compact_text) <= len(compact_title) + 18:
        return ""
    return text


def clean_video_summary(text: str) -> str:
    """Drop Discord, sponsor, and bare-link boilerplate from video descriptions."""
    return " ".join(VIDEO_BOILER_RE.sub(" ", text or "").split())


URL_RE = re.compile(r"https?://\S+|t\.co/\S+", re.I)


def strip_urls(text: str) -> str:
    cleaned = URL_RE.sub(" ", text or "")
    cleaned = re.sub(r"\bhttps?:?\.?", " ", cleaned, flags=re.I)
    return " ".join(cleaned.split())


THIN_TAKEAWAYS = {
    "deal", "news", "market", "price cut", "under market price",
    "sealed and market discussion", "collector-reported deal",
    "pokémon tcg news", "pokemon tcg news", "pokémon tcg update",
    "news takeaway", "deal details from the headline",
}


BOILERPLATE_RE = re.compile(
    r"indien je speciale wensen|opmerkingen-veld|cookie|subscribe to our|sign in to",
    re.I,
)


def readable_takeaway(text: str, title: str = "") -> bool:
    """True when a snippet is a real takeaway, not a label or a repeated headline."""
    value = " ".join((text or "").split())
    if len(value) < 24:
        return False
    if value.lower() in THIN_TAKEAWAYS:
        return False
    if BOILERPLATE_RE.search(value):
        return False
    compact_text = re.sub(r"[^a-z0-9]+", "", value.lower())
    compact_title = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    if compact_title and compact_text == compact_title:
        return False
    # Chip lists like "Amazon · $40.00 · deal" are facts, not a takeaway sentence.
    if re.match(r"^(Amazon|Walmart|Target|Best Buy|GameStop|Costco|Pokémon Center|Sam's Club)\s+·", value):
        return False
    return True


def _title_facts(item: dict) -> list[str]:
    title = item.get("title") or ""
    bits = []
    store = item.get("store") or store_of(title)
    if store:
        bits.append(str(store))
    price = item.get("price")
    if price in (None, "") and not re.search(r"\bsave\b|\boff\b", title, re.I):
        hit = PRICE_RE.search(title)
        price = hit.group(1).replace(",", "") if hit else None
    if price not in (None, ""):
        try:
            bits.append(f"${float(price):.2f}")
        except (TypeError, ValueError):
            pass
    if re.search(r"under market|below market|closer to market", title, re.I):
        bits.append("under or closer to market price")
    elif re.search(r"price cut|price drop|cuts? .+ price", title, re.I):
        bits.append("price cut")
    if re.search(r"back in stock|in stock|restock", title, re.I):
        bits.append("back in stock")
    if item.get("drop"):
        bits.append("drop or drawing")
    tag = item.get("msrp_tag")
    if tag == "at_msrp":
        bits.append("at or under the store ceiling")
    elif tag == "over_msrp":
        bits.append("above the store ceiling")
    if item.get("via") == "YouTube":
        bits.append("market video you can play on this page")
    if item.get("source") == "r/PKMNTCGDeals":
        bits.append("collector-reported deal")
    if item.get("source") == "r/PokeInvesting":
        bits.append("sealed and market discussion")
    return list(dict.fromkeys(bits))


def compose_takeaway(item: dict) -> str:
    """Turn a headline into a readable in-app sentence with the facts we have."""
    title = strip_urls(item.get("title") or "").rstrip(".")
    title = re.sub(r"^best pok[eé]mon tcg deals?:\s*", "", title, flags=re.I).strip() or title
    facts = _title_facts(item)
    kind = item.get("kind") or "news"
    source = (item.get("source") or "").strip()
    if kind == "deal":
        lead = f"Deal: {title}"
    elif kind == "market":
        lead = f"Market note: {title}"
    elif item.get("via") == "YouTube":
        lead = f"Market video: {title}"
    else:
        lead = f"News: {title}"
    if source and source.lower() not in lead.lower():
        lead = f"{lead} ({source})"
    if facts:
        return clip_summary(f"{lead}. {'; '.join(facts)}.")
    return clip_summary(f"{lead}.")


def takeaway(item: dict) -> str:
    """Readable in-app summary so a card never depends on a Source click."""
    title = item.get("title") or ""
    raw = strip_urls(item.get("summary") or "")
    if item.get("via") == "YouTube":
        raw = clean_video_summary(raw)
    summary = useful_summary(raw, title)
    if readable_takeaway(summary, title):
        return summary
    return compose_takeaway(item)


def youtube_id(link: str = "", explicit: str = "") -> str:
    if explicit and re.fullmatch(r"[\w-]{11}", explicit):
        return explicit
    hit = YT_ID_RE.search(link or "")
    return hit.group(1) if hit else ""


def youtube_thumb(video_id: str, explicit: str = "") -> str:
    if explicit:
        return explicit
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg" if video_id else ""


def summary_from_html(html_text: str, title: str = "") -> str:
    """Pull the first readable paragraphs from an article page."""
    paras = []
    for block in re.findall(r"<p[^>]*>(.*?)</p>", html_text or "", re.I | re.S):
        text = plain_text(block)
        if len(text) < 40:
            continue
        if re.search(r"cookie|subscribe|sign in|javascript|privacy policy", text, re.I):
            continue
        paras.append(text)
        if sum(len(p) for p in paras) >= SUMMARY_LEN:
            break
    blob = " ".join(paras) if paras else plain_text(html_text)
    return useful_summary(blob, title) or clip_summary(blob)


def _rss_body(item) -> str:
    encoded = item.find(CONTENT_ENCODED)
    if encoded is not None and (encoded.text or "").strip():
        return encoded.text
    return _text(item, "description")


def _looks_like_image(url: str, mime: str = "") -> bool:
    if not url or url.startswith("data:"):
        return False
    if mime.startswith("image"):
        return True
    return bool(IMAGE_URL_RE.search(url) or "ytimg.com" in url or "tcgplayer" in url
                or "pokebeach.com/news/" in url or "jwwb.nl/" in url)


def rss_image(item) -> str:
    """Best article or product thumbnail from an RSS item."""
    enc = item.find("enclosure")
    if enc is not None:
        url = (enc.attrib.get("url") or "").strip()
        if _looks_like_image(url, enc.attrib.get("type") or ""):
            return html.unescape(url)
    for tag in (MEDIA_THUMB, MEDIA_CONTENT):
        el = item.find(tag)
        if el is not None:
            url = (el.attrib.get("url") or "").strip()
            if _looks_like_image(url, el.attrib.get("type") or el.attrib.get("medium") or ""):
                return html.unescape(url)
    body = _rss_body(item) or ""
    hit = IMG_SRC_RE.search(body)
    if hit and _looks_like_image(hit.group(1)):
        return html.unescape(hit.group(1).strip())
    return ""


def image_from_html(html_text: str) -> str:
    hit = OG_IMAGE_RE.search(html_text or "")
    if not hit:
        return ""
    return html.unescape((hit.group(1) or hit.group(2) or "").strip())


def parse_rss(xml_text: str) -> list[dict]:
    """Return [{title, link, published, category, source, summary}] from an RSS feed."""
    root = ET.fromstring(xml_text)
    out = []
    for item in root.iter("item"):
        pub = _text(item, "pubDate")
        try:
            when = parsedate_to_datetime(pub).astimezone(timezone.utc) if pub else None
        except (TypeError, ValueError):
            when = None
        src_el = item.find("source")
        title = _text(item, "title")
        out.append({
            "title": title,
            "link": _text(item, "link"),
            "published": when.isoformat(timespec="minutes") if when else "",
            "category": _text(item, "category"),
            "source": html.unescape(src_el.text.strip()) if src_el is not None and src_el.text else "",
            "summary": useful_summary(_rss_body(item), title),
            "image": rss_image(item),
        })
    return out


def parse_atom(xml_text: str) -> list[dict]:
    """YouTube channel feeds are Atom, not RSS."""
    root = ET.fromstring(xml_text)
    out = []
    for entry in root.findall("a:entry", ATOM_NS):
        title_el = entry.find("a:title", ATOM_NS)
        link_el = entry.find("a:link", ATOM_NS)
        pub_el = entry.find("a:published", ATOM_NS)
        published = ""
        if pub_el is not None and pub_el.text:
            try:
                published = datetime.fromisoformat(pub_el.text.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="minutes")
            except ValueError:
                published = ""
        title = html.unescape((title_el.text or "").strip()) if title_el is not None else ""
        link = (link_el.attrib.get("href") if link_el is not None else "") or ""
        vid_el = entry.find("yt:videoId", ATOM_NS)
        video_id = youtube_id(link, (vid_el.text or "").strip() if vid_el is not None else "")
        thumb_el = entry.find("media:group/media:thumbnail", ATOM_NS)
        desc_el = entry.find("media:group/media:description", ATOM_NS)
        thumbnail = thumb_el.attrib.get("url", "") if thumb_el is not None else ""
        summary = useful_summary(clean_video_summary(desc_el.text if desc_el is not None else ""), title)
        out.append({
            "title": title,
            "link": link,
            "published": published,
            "category": "",
            "source": "",
            "summary": summary,
            "video_id": video_id,
            "thumbnail": youtube_thumb(video_id, thumbnail),
        })
    return out


def _pg_date(text: str) -> str:
    hit = PG_DATE_RE.search(text or "")
    if not hit:
        return ""
    month = MONTH_NUM.get(hit.group(2).lower()[:3])
    if not month:
        return ""
    try:
        return datetime(int(hit.group(3)), month, int(hit.group(1)), tzinfo=timezone.utc).isoformat(timespec="minutes")
    except ValueError:
        return ""


def parse_pokeguardian(html_text: str) -> list[dict]:
    """Recent PokéGuardian homepage posts, with dates and short leads when present."""
    out, seen = [], set()
    articles = re.findall(r'<article class="jw-news-post[\s\S]*?</article>', html_text or "", re.I)
    for block in articles:
        href_m = re.search(r'href="(/\d+_[^"]+)"', block)
        title_m = re.search(r"<h2[^>]*>\s*<a[^>]*>\s*([^<]+)</a>", block, re.I)
        if not href_m or not title_m:
            continue
        href = href_m.group(1)
        name = html.unescape(" ".join(title_m.group(1).split()))
        if not name or name.lower().startswith("read more") or href in seen:
            continue
        seen.add(href)
        lead_m = re.search(r'jw-news-post__lead[^>]*>\s*<p>(.*?)</p>', block, re.I | re.S)
        date_m = re.search(r'jw-news-date[^>]*>([^<]+)', block, re.I)
        img_m = re.search(r"background-image:\s*url\(([^)]+)\)", block, re.I)
        out.append({
            "title": name,
            "link": "https://www.pokeguardian.com" + href,
            "published": _pg_date(date_m.group(1) if date_m else ""),
            "category": "",
            "source": "PokéGuardian",
            "summary": useful_summary(lead_m.group(1) if lead_m else "", name) or clip_summary(plain_text(lead_m.group(1) if lead_m else "")),
            "image": (img_m.group(1).strip(" '\"") if img_m else ""),
        })
    if out:
        return out
    for href, title in re.findall(r'href="(/\d+_[^"]+)"[^>]*>\s*([^<]+)</a>', html_text or ""):
        name = html.unescape(" ".join(title.split()))
        if not name or name.lower().startswith("read more") or href in seen:
            continue
        seen.add(href)
        out.append({
            "title": name,
            "link": "https://www.pokeguardian.com" + href,
            "published": "",
            "category": "",
            "source": "PokéGuardian",
            "summary": "",
        })
    return out


def parse_serebii(html_text: str) -> list[dict]:
    """Serebii homepage news blocks that mention physical TCG, skipping TCG Pocket."""
    out = []
    blocks = re.findall(
        r'<div class="post">\s*<h2><a href="(/news/[^"]+)"[^>]*>(.*?)</a></h2>\s*'
        r'<p class="info"><span class="date">([^<]+)</span>.*?</p>(.*?)(?=<div class="post">|$)',
        html_text or "", re.S)
    if not blocks:
        blocks = re.findall(
            r'<h2><a href="(/news/[^"]+)"[^>]*>(.*?)</a></h2>\s*'
            r'<p class="info"><span class="date">([^<]+)</span>.*?</p>(.*?)(?=<h2>|$)',
            html_text or "", re.S)
    for href, title, date_text, body in blocks:
        name = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", title).split()))
        if is_noise(name):
            continue
        if not SEREBII_TCG_RE.search(name):
            continue
        if re.search(r"tcg pocket", name, re.I) and not re.search(r"pok[eé]mon tcg(?!\s*pocket)", name, re.I):
            continue
        pocket = bool(re.search(r"tcg pocket|/tcgpocket/", body or "", re.I))
        physical = bool(re.search(r"trading card game|in the tcg department|/card/[a-z0-9]", body or "", re.I))
        if pocket and not physical:
            continue
        published = ""
        dm = re.search(r"(\d{2})-(\d{2})-(\d{4})", date_text or "")
        if dm:
            try:
                published = datetime(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)), tzinfo=timezone.utc).isoformat(timespec="minutes")
            except ValueError:
                published = ""
        link = href if href.startswith("http") else "https://www.serebii.net" + href
        out.append({"title": name, "link": link, "published": published, "category": "",
                    "source": "Serebii", "summary": serebii_summary(body, name)})
    return out


def serebii_summary(body: str, title: str = "") -> str:
    """Keep the TCG paragraph from a Serebii news block, minus the daily boilerplate."""
    text = SEREBII_BOILER_RE.sub(" ", plain_text(body))
    text = re.sub(r"Last Update:.*?(?=In The |$)", " ", text, flags=re.I)
    dept = re.search(r"In The TCG Department\s*(.*?)(?:In The |$)", text, re.I)
    chunk = dept.group(1) if dept else text
    if not dept:
        tcg_bits = [s.strip() for s in re.split(r"(?<=[.!?])\s+", chunk) if SEREBII_TCG_RE.search(s)]
        if tcg_bits:
            chunk = " ".join(tcg_bits)
    return useful_summary(chunk, title) or clip_summary(chunk)


def parse_serebii_month(html_text: str, page_url: str) -> list[dict]:
    """Monthly Serebii news archive: keep physical TCG day headlines, skip Pocket."""
    out = []
    for title, date_text in re.findall(
            r"<h2>(.*?)</h2>\s*(?:<p[^>]*>)?\s*(\d{2}-\d{2}-\d{4})",
            html_text or "", re.S):
        name = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", title).split()))
        if not name or is_noise(name) or re.search(r"tcg pocket", name, re.I):
            continue
        if not SEREBII_TCG_RE.search(name):
            continue
        published = ""
        dm = re.search(r"(\d{2})-(\d{2})-(\d{4})", date_text or "")
        if dm:
            try:
                published = datetime(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)), tzinfo=timezone.utc).isoformat(timespec="minutes")
            except ValueError:
                published = ""
        out.append({"title": name, "link": page_url, "published": published, "category": "",
                    "source": "Serebii", "summary": ""})
    return out


def x_handle_of(title: str, link: str = "", fallback: str = "") -> str:
    blob = f"{title or ''} {link or ''}"
    hit = X_HANDLE_RE.search(blob)
    if hit:
        return hit.group(1) or hit.group(2)
    return fallback


def clean_x_title(title: str) -> str:
    t = (title or "").strip()
    t = re.sub(r"\s+-\s+X\s*$", "", t, flags=re.I)
    t = re.sub(r"\s+-\s+Twitter\s*$", "", t, flags=re.I)
    return t.strip()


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


def keep_investing(title: str) -> bool:
    """Keep r/PokeInvesting posts about prices, sealed holds, and grading; drop pull photos."""
    t = title or ""
    if INVEST_DROP_RE.search(t) and not re.search(r"stash|hold|sealed|price|worth|value|market", t, re.I):
        return False
    return bool(INVEST_KEEP_RE.search(t) or DEAL_RE.search(t) or MARKET_RE.search(t) or SEALED_RE.search(t))


def has_retail_context(title: str) -> bool:
    return bool(store_of(title) or SEALED_RE.search(title or ""))


def classify(title: str, default: str, reddit: bool = False, x_feed: bool = False) -> str:
    if is_noise(title):
        if MARKET_RE.search(title):
            return "market"
        return "news" if default == "deal" else default
    if GUIDE_RE.search(title or "") and not DEAL_RE.search(title or ""):
        return "news"
    if (reddit or x_feed) and (DROP_RE.search(title) or RETAIL_LIVE_RE.search(title or "") or has_retail_context(title)):
        return "deal"
    if reddit and DROP_RE.search(title):
        return "deal"
    if DEAL_RE.search(title) and (has_retail_context(title) or reddit or x_feed):
        return "deal"
    if MARKET_RE.search(title):
        return "market"
    # Deal-feed defaults still need deal language; a store name alone is not a drop.
    if default == "deal":
        return "deal" if (DEAL_RE.search(title or "") or DROP_RE.search(title or "")) and (has_retail_context(title) or x_feed) else "news"
    return default


def _collect_prices(text: str) -> list[float]:
    found = []
    for pattern in (PRICE_RE, WORD_PRICE_RE):
        for m in pattern.finditer(text):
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
    return found


def parse_price(title: str) -> float | None:
    if is_noise(title):
        return None
    found = _collect_prices(title or "")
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
    if item.get("via") in {"Reddit", "X"} and (DROP_RE.search(title) or RETAIL_LIVE_RE.search(title)):
        return True
    return has_retail_context(title)


def collect(cfg: dict, fetch=None) -> tuple[list[dict], list[str]]:
    """Fetch every configured feed. Returns (items, errors)."""
    ncfg = cfg.get("news", {})
    session = requests.Session()
    session.headers["User-Agent"] = UA
    session.headers["Accept-Encoding"] = "gzip, deflate"

    def get(url, timeout=None, pause=None):
        if fetch:
            return fetch(url)
        last_exc = None
        headers = {}
        if "youtube.com/feeds/" in url:
            headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        for attempt in range(3):
            try:
                r = session.get(url, timeout=timeout or feed_timeout, headers=headers or None)
                if r.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                time.sleep(pause if pause is not None else 0.4)
                r.raise_for_status()
                return r.text
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
        if last_exc:
            raise last_exc
        raise requests.RequestException(f"failed to fetch {url}")

    def parse_feed(feed, raw):
        fmt = feed.get("format") or ""
        url = feed.get("url") or ""
        if fmt == "atom" or "feeds/videos.xml" in url:
            return parse_atom(raw)
        if fmt == "pokeguardian" or (url.rstrip("/") == "https://www.pokeguardian.com"):
            return parse_pokeguardian(raw)
        if fmt == "serebii" or "serebii.net/index2" in url:
            return parse_serebii(raw)
        return parse_rss(raw)

    items, errors = [], []
    handle_titles: dict[str, str] = {}
    handle_rows: list[tuple[str, dict]] = []
    feed_timeout = 25
    x_handles = []
    for feed in ncfg.get("feeds", []):
        for handle in feed.get("handles") or []:
            if handle not in x_handles:
                x_handles.append(handle)
    if x_handles and not fetch:
        for handle in x_handles:
            try:
                mapped = parse_rss(get(google_news(f"site:x.com/{handle} when:7d"), pause=GOOGLE_PAUSE))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"X @{handle}: {exc}")
                continue
            for row in mapped:
                handle_titles[clean_x_title(row["title"]).lower()[:90]] = handle
                handle_rows.append((handle, row))
    for feed in ncfg.get("feeds", []):
        feed_timeout = int(feed.get("timeout") or 25)
        google_feed = "google" in feed
        url = feed["url"] if "url" in feed else google_news(feed["google"])
        raw = None
        try:
            raw = get(url, timeout=feed_timeout, pause=GOOGLE_PAUSE if google_feed else 0.4)
            rows = parse_feed(feed, raw)
            if (feed.get("format") == "serebii" or "serebii.net/index2" in url) and not fetch:
                now = datetime.now(timezone.utc)
                cursor = now
                for _ in range(3):
                    month_url = f"https://www.serebii.net/news/{cursor.year}/{cursor.strftime('%B')}.shtml"
                    try:
                        rows.extend(parse_serebii(get(month_url, timeout=feed_timeout)))
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"Serebii {cursor.strftime('%B')}: {exc}")
                    cursor = cursor.replace(day=1) - timedelta(days=1)
        except Exception as exc:  # noqa: BLE001 - one dead feed shouldn't stop the rest
            rows = []
            errors.append(f"{feed['name']}: {exc}")
        if not rows and feed.get("fallback_google"):
            queries = [feed["fallback_google"]]
            if feed.get("name") == "Serebii":
                queries.append('site:serebii.net/news "Pokemon TCG" when:30d')
            for query in queries:
                try:
                    raw = get(google_news(query), pause=GOOGLE_PAUSE)
                    rows = parse_rss(raw)
                    google_feed = True
                    if rows:
                        break
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{feed['name']} fallback: {exc}")
            if not rows and errors and str(errors[-1]).startswith(f"{feed['name']} fallback"):
                continue
        elif not rows and errors and errors[-1].startswith(feed["name"]):
            continue
        reddit = (
            "PKMNTCGDeals" in str(feed.get("google", ""))
            or (feed.get("via") == "Reddit" and feed.get("kind") == "deal")
        )
        x_feed = feed.get("via") == "X"
        via = feed.get("via") or feed["name"]
        for r in rows:
            title, source = r["title"], r["source"] or feed["name"]
            if google_feed and " - " in title:  # Google News appends " - Outlet"
                title, _, tail = title.rpartition(" - ")
                source = r["source"] or tail
            if x_feed:
                title = clean_x_title(title)
                handle = x_handle_of(title, r.get("link") or "", handle_titles.get(title.lower()[:90], ""))
                source = f"X · @{handle}" if handle else "X"
            if feed.get("source_badge"):
                source = feed["source_badge"]
            if feed.get("category") and r["category"] != feed["category"]:
                continue
            needs_pokemon = (feed.get("pokemon_only") or google_feed) and not feed.get("assume_pokemon")
            if needs_pokemon and not POKEMON_RE.search(title):
                continue
            if not title or not r["link"]:
                continue
            if is_noise(title):
                continue
            if feed.get("source_badge") == "r/PokeInvesting" and not keep_investing(title):
                continue
            if feed.get("name") == "Serebii" and not SEREBII_TCG_RE.search(title):
                continue
            item = {"title": title, "link": r["link"], "source": source, "published": r["published"],
                    "kind": classify(title, feed.get("kind", "news"), reddit=reddit, x_feed=x_feed), "via": via,
                    "store": store_of(title), "key": key_of(title)}
            attach_media(item, r)
            if x_feed:
                item["handle"] = x_handle_of(title, r.get("link") or "", handle_titles.get(title.lower()[:90], ""))
            items.append(enrich_item(item, cfg))
    # Handle lookups already paid the request cost; keep those posts so every account can appear.
    for handle, row in handle_rows:
        title = clean_x_title(row.get("title") or "")
        if not title or not row.get("link") or is_noise(title):
            continue
        item = {"title": title, "link": row["link"], "source": f"X · @{handle}",
                "published": row.get("published") or "", "kind": classify(title, "deal", x_feed=True),
                "via": "X", "store": store_of(title), "key": key_of(title), "handle": handle}
        attach_media(item, row)
        items.append(enrich_item(item, cfg))
    fill_summaries(items, fetch=fetch)
    for item in items:
        item["summary"] = takeaway(item)
    return items, errors


def attach_media(item: dict, row: dict | None = None) -> dict:
    """Copy snippet, thumbnail and video id onto a feed item."""
    row = row or {}
    raw = row.get("summary") or item.get("summary") or ""
    if item.get("via") == "YouTube" or row.get("video_id"):
        raw = clean_video_summary(raw)
    item["summary"] = useful_summary(raw, item.get("title") or "")
    image = row.get("image") or item.get("image") or row.get("thumbnail") or ""
    if image:
        item["image"] = image
    video_id = youtube_id(item.get("link") or "", row.get("video_id") or item.get("video_id") or "")
    if video_id or item.get("via") == "YouTube":
        item["video_id"] = video_id
        item["thumbnail"] = youtube_thumb(video_id, row.get("thumbnail") or item.get("thumbnail") or "")
    return item


def fill_summaries(items: list[dict], fetch=None, limit: int = 36) -> None:
    """Fetch a few article pages when the feed only gave a headline or a tiny lead."""
    session = None
    if fetch is None:
        session = requests.Session()
        session.headers["User-Agent"] = UA
        session.headers["Accept-Encoding"] = "gzip, deflate"

    def get(url):
        if fetch:
            return fetch(url)
        r = session.get(url, timeout=20)
        time.sleep(0.35)
        r.raise_for_status()
        return r.text

    fetched = 0
    for item in items:
        attach_media(item)
        link = item.get("link") or ""
        summary = item.get("summary") or ""
        thin = not readable_takeaway(useful_summary(summary, item.get("title") or ""), item.get("title") or "")
        skip_fetch = item.get("via") == "YouTube" or "youtube.com/" in link or "youtu.be/" in link
        needs_summary = thin and link.startswith("http") and not skip_fetch
        needs_image = (not item.get("image") and not item.get("thumbnail")
                       and any(host in link for host in ("pokebeach.com/", "pokeguardian.com/", "serebii.net/")))
        if (not needs_summary and not needs_image) or fetched >= limit:
            continue
        try:
            page = get(link)
        except Exception:  # noqa: BLE001 - keep the headline if the article is blocked
            continue
        fetched += 1
        better = summary_from_html(page, item.get("title") or "")
        if len(better) > len(summary):
            item["summary"] = better
        if not item.get("image"):
            found = image_from_html(page)
            if found and _looks_like_image(found):
                item["image"] = found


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

    take(lambda i: i.get("via") == "Reddit" and i.get("source") != "r/PokeInvesting", RESERVE["reddit"])
    take(lambda i: i.get("source") == "r/PokeInvesting", RESERVE["pokeinvesting"])
    take(lambda i: i.get("via") == "X", RESERVE["x"])
    # Keep at least one recent post from every tracked X account, even if quieter.
    for handle in X_HANDLES:
        if any(i.get("via") == "X" and (i.get("handle") == handle or f"@{handle}" in (i.get("source") or ""))
               for i in picked):
            continue
        for it in items:
            if it["key"] in seen or it.get("via") != "X":
                continue
            if it.get("handle") == handle or f"@{handle}" in (it.get("source") or ""):
                picked.append(it)
                seen.add(it["key"])
                break
    take(lambda i: i.get("via") == "YouTube", RESERVE["youtube"])
    take(lambda i: i.get("via") == "Serebii" or i.get("source") == "Serebii", RESERVE["serebii"])
    take(lambda i: i.get("via") == "PokéGuardian" or i.get("source") == "PokéGuardian", RESERVE["pokeguardian"])
    take(lambda i: i.get("via") == "PokéBeach" or i.get("source") == "PokéBeach", RESERVE["pokebeach"])
    take(lambda i: i.get("kind") == "deal", RESERVE["deal"])
    take(lambda i: i.get("kind") == "market", RESERVE["market"])
    take(lambda i: i.get("kind") == "news", RESERVE["news"])
    for it in items:
        if len(picked) >= MAX_ITEMS:
            break
        if it["key"] in seen:
            continue
        if it.get("source") == "r/PokeInvesting" and sum(1 for p in picked if p.get("source") == "r/PokeInvesting") >= RESERVE["pokeinvesting"]:
            continue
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
        if old:
            if len(old.get("summary") or "") > len(it.get("summary") or ""):
                it["summary"] = old["summary"]
            for field in ("video_id", "thumbnail", "image", "handle"):
                if not it.get(field) and old.get(field):
                    it[field] = old[field]
        attach_media(it)
        it["summary"] = takeaway(it)
        if not old:
            new.append(it)
        kept.append(it)
    for p in previous:
        if not _is_dup(p, kept):
            p = dict(p)
            p["summary"] = takeaway(p)
            kept.append(p)
    cutoff = now - timedelta(days=KEEP_DAYS)
    serebii_cutoff = now - timedelta(days=SEREBII_KEEP_DAYS)
    kept = [i for i in kept if not is_noise(i.get("title", ""))
            and (i.get("source") != "r/PokeInvesting" or keep_investing(i.get("title", "")))
            and _when(i) >= (serebii_cutoff if (i.get("via") == "Serebii" or i.get("source") == "Serebii") else cutoff)]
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
    data = calendar_mod.build(news_items=items, previous=previous, now=now, cfg=cfg)
    calendar_mod.write_files(data, path.parent)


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
    refreshed = []
    for it in items:
        reddit = it.get("via") == "Reddit" and it.get("source") != "r/PokeInvesting"
        x_feed = it.get("via") == "X"
        if it.get("via") not in {"YouTube"}:
            it["kind"] = classify(it.get("title", ""), it.get("kind") or "news", reddit=reddit, x_feed=x_feed)
        attach_media(it)
        it["summary"] = takeaway(it)
        refreshed.append(enrich_item(it, cfg))
    items = [i for i in refreshed
             if i.get("source") != "TCGplayer Infinite" or POKEMON_RE.search(i.get("title") or "")]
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
    try:
        from . import intel
        intel.write(intel.build())
        print("Wrote docs/data/intel.json")
    except Exception as exc:  # noqa: BLE001 - keep yesterday's intel if a source blocks
        print(f"intel.json not updated: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
