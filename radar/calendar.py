"""Upcoming set releases and retailer drawings for docs/data/calendar.json.

Release dates come from JustInBasil, PokeGuardian, ICv2 product calendars, and
the latest weekly report. Drawings, lotteries and queues are pulled from the
news/Reddit feed. If a source is down, yesterday's calendar is kept.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

from . import drops as drops_mod

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; pokemon-restock-radar/1.3; +https://sparan54-sketch.github.io/pokemon-restock-radar/)"
JUSTIN = "https://www.justinbasil.com/newreleases"
GUARDIAN = "https://www.pokeguardian.com/sets/upcoming-sets"
PAST_DAYS = 14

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
ICV2_ITEM = re.compile(
    r"<strong>([^<]{3,80})</strong>\s*<br\s*/?>\s*<i>\s*Release Date:\s*(?:&nbsp;|\s)*"
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2}),\s+(\d{4})\s*</i>",
    re.I)
DRAW_RE = re.compile(r"drawing|lotter(?:y|ies)|queue|\bdrop\b", re.I)
URL_RE = re.compile(r"https?://\S+|t\.co/\S+", re.I)
HASH_RE = re.compile(r"(?:^|\s)#\w+")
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


def parse_icv2(html_text: str) -> list[dict]:
    """Parse ICv2's retailer product calendar (physical releases, not just sets)."""
    out = []
    for hit in ICV2_ITEM.finditer(html_text or ""):
        name = _plain(hit.group(1)).strip(" -:")
        iso = _iso(hit.group(2), hit.group(3), hit.group(4))
        if iso and name and "googletag" not in name.lower() and len(name) <= 80:
            clean = re.sub(r"^mega[- ]evolution\s*[-:]\s*", "", name, flags=re.I).strip()
            out.append({"item": clean or name, "date": iso, "kind": "release",
                        "region": "international", "source": "ICv2", "where": "Retail"})
    return out


def releases_from_reports(folder: Path | None = None) -> list[dict]:
    """Pull upcoming physical drops from the latest weekly report, skipping Japan-only."""
    folder = folder or (ROOT / "docs" / "reports")
    index_path = folder / "index.json"
    if not index_path.exists():
        return []
    try:
        listing = json.loads(index_path.read_text())
        latest = listing[0]["file"] if listing else ""
        report = json.loads((folder / f"{latest}.json").read_text()) if latest else {}
    except (OSError, json.JSONDecodeError, KeyError, IndexError, TypeError):
        return []
    out = []
    for drop in report.get("drops") or []:
        where = str(drop.get("where") or "")
        item = str(drop.get("item") or "").strip()
        when = str(drop.get("date") or "")
        if not item or not when:
            continue
        if "japan" in where.lower() or "japan" in item.lower():
            continue
        row = {"item": item, "date": when, "kind": "release", "region": "international",
               "source": "Weekly report", "where": where or "Retail"}
        for field in ("price", "note", "contents", "image"):
            if drop.get(field):
                row[field] = drop[field]
        out.append(row)
    return out


def _icv2_urls(cfg: dict | None = None) -> list[str]:
    if cfg is None:
        try:
            cfg = yaml.safe_load((ROOT / "config.yaml").read_text()) or {}
        except (OSError, yaml.YAMLError):
            cfg = {}
    urls = (cfg.get("calendar") or {}).get("icv2") or []
    return [u for u in urls if isinstance(u, str) and u.startswith("http")]


def _title_date(title: str, published: str, today: date) -> str | None:
    hit = DAY_IN_TITLE.search(title or "")
    published_day = None
    if published:
        try:
            published_day = datetime.fromisoformat(published).date()
        except ValueError:
            pass
    anchor = published_day or today
    if hit:
        # Month/day titles have no year. Pick the candidate closest to the post
        # date so a finished December drawing does not jump into next year, and
        # a late-December post about January 5 still lands in the new year.
        candidates = []
        for year in (anchor.year - 1, anchor.year, anchor.year + 1):
            iso = _iso(hit.group(1), hit.group(2), str(year))
            if iso:
                candidates.append(date.fromisoformat(iso))
        if candidates:
            return min(candidates, key=lambda d: abs((d - anchor).days)).isoformat()
    if published_day:
        return published_day.isoformat()
    return today.isoformat()


def _drawing_where(item: dict) -> str:
    from .news import store_of
    store = (item.get("store") or store_of(item.get("title") or "") or "").strip()
    if store and store.lower() not in {"reddit", "retailer"}:
        return store
    return "Multiple / TBD"


def clean_event_title(title: str) -> str:
    """Keep the useful drawing facts and drop outbound URLs and hashtags."""
    text = URL_RE.sub(" ", title or "")
    text = HASH_RE.sub(" ", text)
    text = re.sub(r"\bFull draw page:?\b", " ", text, flags=re.I)
    text = re.sub(r"\bDrawing Page:?\b", " ", text, flags=re.I)
    text = re.sub(r"\bSee Order History:?\b", " ", text, flags=re.I)
    text = re.sub(r"\s+:\s+", " ", text)
    return " ".join(text.split()).strip(" -–|:.")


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
        clean = clean_event_title(title) or title
        key = (clean.lower()[:80], when)
        if key in seen:
            continue
        seen.add(key)
        summary = clean_event_title(it.get("summary") or "")
        contents = summary if summary and summary != title and summary != clean else clean
        out.append({
            "item": clean, "date": when, "kind": "drawing",
            "where": _drawing_where(it),
            "source": it.get("via") or it.get("source") or "",
            "url": it.get("link") or "",
            "contents": contents,
            "price": f"${float(it['price']):.2f}" if it.get("price") else "",
            "image": it.get("image") or it.get("thumbnail") or "",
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
        if (not prev.get("where") or prev.get("where") == "Retail") and r.get("where"):
            prev["where"] = r["where"]
        for field in ("price", "contents", "image", "note"):
            if r.get(field) and not prev.get(field):
                prev[field] = r[field]
    return sorted(best.values(), key=lambda r: (r["date"], r["item"]))


def split_upcoming_past(rows: list[dict], today: date, past_days: int = PAST_DAYS) -> tuple[list[dict], list[dict]]:
    upcoming, past = [], []
    cutoff = (today - timedelta(days=past_days)).isoformat()
    today_s = today.isoformat()
    for row in rows:
        when = row.get("date") or ""
        if when >= today_s:
            upcoming.append(row)
        elif when >= cutoff:
            past.append(row)
    upcoming.sort(key=lambda r: (r.get("date") or "", r.get("item") or ""))
    past.sort(key=lambda r: (r.get("date") or "", r.get("item") or ""), reverse=True)
    return upcoming, past


def _ics_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_uid(row: dict) -> str:
    raw = f"{row.get('date', '')}|{row.get('kind', '')}|{row.get('item', '')}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return f"{digest}@pokemon-restock-radar"


def to_ics(data: dict, now: datetime | None = None) -> str:
    """Build an all-day .ics feed of upcoming releases and drawings (iPhone-safe)."""
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    events = list(data.get("releases") or []) + list(data.get("drawings") or [])
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//pokemon-restock-radar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Pokemon Restock Radar",
        "X-WR-TIMEZONE:America/New_York",
    ]
    for row in events:
        when = row.get("date") or ""
        try:
            start = date.fromisoformat(when)
        except ValueError:
            continue
        end = start + timedelta(days=1)
        title = row.get("item") or "Pokemon TCG event"
        where = row.get("where") or ""
        desc_bits = [b for b in (row.get("contents"), row.get("price"), where, row.get("note")) if b]
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{_ics_uid(row)}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{end.strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_escape(title)}",
            f"DESCRIPTION:{_ics_escape(' · '.join(desc_bits))}",
            f"LOCATION:{_ics_escape(where)}",
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def write_files(data: dict, folder: Path | None = None) -> None:
    folder = Path(folder) if folder else (ROOT / "docs" / "data")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "calendar.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
    (folder / "calendar.ics").write_text(to_ics(data))


def _fetch(url: str, session: requests.Session | None = None) -> str:
    s = session or requests.Session()
    s.headers["User-Agent"] = UA
    r = s.get(url, timeout=25)
    r.raise_for_status()
    return r.text


def build(fetch=None, news_items: list[dict] | None = None, previous: dict | None = None,
          now: datetime | None = None, session: requests.Session | None = None,
          cfg: dict | None = None, include_local: bool | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.date()
    previous = previous or {}
    getter = fetch or (lambda url: _fetch(url, session))
    live = fetch is None
    if include_local is None:
        include_local = live
    releases, errors = [], []
    sources = [(JUSTIN, parse_justin, "JustInBasil"), (GUARDIAN, parse_guardian, "PokeGuardian")]
    if live or include_local:
        for url in _icv2_urls(cfg):
            sources.append((url, parse_icv2, "ICv2"))
    for url, parser, label in sources:
        try:
            releases.extend(parser(getter(url)))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")
    if include_local:
        releases.extend(releases_from_reports())
    drawings = drawings_from_items(news_items or [], today)
    if not releases and previous.get("releases"):
        kept = dict(previous)
        kept["fallback"] = True
        kept["errors"] = errors
        kept["updated"] = previous.get("updated") or now.isoformat(timespec="minutes")
        if drawings:
            upcoming_d, past_d = split_upcoming_past(drawings, today)
            kept["drawings"] = upcoming_d
            prev_past = [p for p in (previous.get("past") or []) if p.get("kind") != "drawing"]
            kept["past"] = past_d + prev_past
        return kept
    merged = drops_mod.enrich_all(_merge_releases(releases + drops_mod.extra_events()))
    upcoming_r, past_r = split_upcoming_past(merged, today)
    upcoming_d, past_d = split_upcoming_past(drawings, today)
    source_list = [JUSTIN, GUARDIAN, "docs/data/news.json"]
    if include_local:
        source_list = [JUSTIN, GUARDIAN] + _icv2_urls(cfg) + ["docs/reports", "docs/data/news.json"]
    return {
        "updated": now.isoformat(timespec="minutes"),
        "releases": upcoming_r,
        "drawings": upcoming_d,
        "past": past_r + past_d,
        "errors": errors,
        "fallback": False,
        "sources": source_list,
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
    write_files(data, cal_path.parent)
    print(f"Wrote {cal_path.relative_to(ROOT)}: {len(data.get('releases', []))} releases, "
          f"{len(data.get('drawings', []))} drawings, {len(data.get('past', []))} past")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
