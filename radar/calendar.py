"""Upcoming set releases and retailer drawings for docs/data/calendar.json.

Release dates come from JustInBasil and PokeGuardian. Drawings, lotteries and
queues are pulled from the news/Reddit feed. If a source is down, yesterday's
calendar is kept.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; pokemon-restock-radar/1.3; +https://sparan54-sketch.github.io/pokemon-restock-radar/)"
JUSTIN = "https://www.justinbasil.com/newreleases"
GUARDIAN = "https://www.pokeguardian.com/sets/upcoming-sets"

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})

DATE_TEXT = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})",
    re.I)
JUSTIN_ITEM = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?,\s+(\d{4})\s+-\s+(.+)",
    re.I)
DRAW_RE = re.compile(r"drawing|lotter(?:y|ies)|queue|\bdrop\b", re.I)
DAY_IN_TITLE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?",
    re.I)


def _plain(text: str) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return " ".join(t.replace("\xa0", " ").split())


def _iso(month: str, day: str, year: str) -> str | None:
    m = MONTHS.get(month.lower().rstrip("."))
    if not m:
        return None
    try:
        return date(int(year), m, int(day)).isoformat()
    except ValueError:
        return None


def parse_justin(html_text: str) -> list[dict]:
    """Parse JustInBasil's international (and skip Japan-only) release list."""
    text = html_text or ""
    intl = text
    m = re.search(r"Release Calendar \(International\)(.*?)(?:Release Calendar \(Japan\)|$)", text, re.I | re.S)
    if m:
        intl = m.group(1)
    out = []
    for li in re.findall(r"<li>(.*?)</li>", intl, re.I | re.S):
        line = _plain(li)
        hit = JUSTIN_ITEM.search(line)
        if not hit:
            continue
        iso = _iso(hit.group(1), hit.group(2), hit.group(3))
        name = hit.group(4).strip(" -")
        if iso and name and name.lower() != "coming soon":
            out.append({"item": name, "date": iso, "kind": "release", "region": "international",
                        "source": "JustInBasil", "where": "Retail"})
    return out


def parse_guardian(html_text: str) -> list[dict]:
    """Parse PokeGuardian international set names and dates."""
    text = html_text or ""
    m = re.search(r"International Sets(.*)$", text, re.I | re.S)
    section = m.group(1) if m else text
    heads = [_plain(h) for h in re.findall(r"<h3[^>]*>(.*?)</h3>", section, re.I | re.S)]
    out = []
    i = 0
    while i < len(heads) - 1:
        name, maybe_date = heads[i], heads[i + 1]
        dm = DATE_TEXT.search(maybe_date)
        if name and dm and name.lower() not in {"info", "international sets"}:
            iso = _iso(dm.group(1), dm.group(2), dm.group(3))
            clean = re.sub(r"^mega evolution\s*[-:]\s*", "", name, flags=re.I).strip()
            if iso:
                out.append({"item": clean or name, "date": iso, "kind": "release",
                            "region": "international", "source": "PokeGuardian", "where": "Retail"})
            i += 2
            continue
        i += 1
    return out


def _title_date(title: str, published: str, today: date) -> str | None:
    hit = DAY_IN_TITLE.search(title or "")
    year = today.year
    if published:
        try:
            year = datetime.fromisoformat(published).year
        except ValueError:
            pass
    if hit:
        iso = _iso(hit.group(1), hit.group(2), str(year))
        if iso:
            d = date.fromisoformat(iso)
            if d < today - timedelta(days=2):
                iso = _iso(hit.group(1), hit.group(2), str(year + 1))
            return iso
    if published:
        try:
            return datetime.fromisoformat(published).date().isoformat()
        except ValueError:
            return None
    return today.isoformat()


def drawings_from_items(items: list[dict], today: date | None = None) -> list[dict]:
    today = today or datetime.now(timezone.utc).date()
    out, seen = [], set()
    for it in items:
        title = it.get("title") or ""
        from .news import is_drop_event
        if not is_drop_event(title):
            continue
        when = _title_date(title, it.get("published") or "", today)
        if not when:
            continue
        key = (title.lower()[:80], when)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "item": title, "date": when, "kind": "drawing",
            "where": it.get("store") or ("Reddit" if it.get("via") == "Reddit" else "Retailer"),
            "source": it.get("via") or it.get("source") or "",
            "url": it.get("link") or "",
        })
    out.sort(key=lambda d: d["date"])
    return out


def _merge_releases(rows: list[dict]) -> list[dict]:
    best: dict[tuple, dict] = {}
    for r in rows:
        key = (re.sub(r"[^a-z0-9]+", "", r["item"].lower()), r["date"])
        prev = best.get(key)
        if not prev:
            best[key] = dict(r)
            continue
        sources = {prev.get("source", ""), r.get("source", "")} - {""}
        prev["source"] = " + ".join(sorted(sources))
        if len(r["item"]) < len(prev["item"]):
            prev["item"] = r["item"]
    return sorted(best.values(), key=lambda r: (r["date"], r["item"]))


def _fetch(url: str, session: requests.Session | None = None) -> str:
    s = session or requests.Session()
    s.headers["User-Agent"] = UA
    r = s.get(url, timeout=25)
    r.raise_for_status()
    return r.text


def build(fetch=None, news_items: list[dict] | None = None, previous: dict | None = None,
          now: datetime | None = None, session: requests.Session | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.date()
    previous = previous or {}
    getter = fetch or (lambda url: _fetch(url, session))
    releases, errors = [], []
    for url, parser, label in ((JUSTIN, parse_justin, "JustInBasil"),
                               (GUARDIAN, parse_guardian, "PokeGuardian")):
        try:
            releases.extend(parser(getter(url)))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")
    drawings = drawings_from_items(news_items or [], today)
    if not releases and previous.get("releases"):
        kept = dict(previous)
        kept["fallback"] = True
        kept["errors"] = errors
        kept["updated"] = previous.get("updated") or now.isoformat(timespec="minutes")
        if drawings:
            kept["drawings"] = drawings
        return kept
    upcoming = [r for r in _merge_releases(releases) if r["date"] >= (today - timedelta(days=1)).isoformat()]
    live_drawings = [d for d in drawings if d["date"] >= (today - timedelta(days=7)).isoformat()]
    return {
        "updated": now.isoformat(timespec="minutes"),
        "releases": upcoming,
        "drawings": live_drawings,
        "errors": errors,
        "fallback": False,
        "sources": [JUSTIN, GUARDIAN, "docs/data/news.json"],
    }


def main() -> int:
    news_path = ROOT / "docs" / "data" / "news.json"
    cal_path = ROOT / "docs" / "data" / "calendar.json"
    items = []
    if news_path.exists():
        try:
            items = json.loads(news_path.read_text()).get("items", [])
        except (OSError, json.JSONDecodeError):
            items = []
    previous = {}
    if cal_path.exists():
        try:
            previous = json.loads(cal_path.read_text())
        except (OSError, json.JSONDecodeError):
            previous = {}
    data = build(news_items=items, previous=previous)
    cal_path.parent.mkdir(parents=True, exist_ok=True)
    cal_path.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    print(f"Wrote {cal_path.relative_to(ROOT)}: {len(data.get('releases', []))} releases, "
          f"{len(data.get('drawings', []))} drawings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
