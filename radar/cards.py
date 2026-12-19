"""Chase cards, movers and a chase-card index from Rarebox's free price history.

Data: Rarebox Data (catalog) and Rarebox Price History, CC0, built from TCGplayer market
prices via TCGCSV. Files change once a day; we fetch each set's two files once a day.
https://docs.rarebox.io/data/rarebox-data
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests

DATA = "https://raw.githubusercontent.com/novaoc/rarebox-data/main"
HIST = "https://raw.githubusercontent.com/novaoc/rarebox-price-history/main/data/pokemon"
UA = "pokemon-restock-radar/1.2 (github.com/sparan54-sketch/pokemon-restock-radar)"
MAIN_SERIES = {"Mega Evolution", "Scarlet & Violet"}
EPOCH = date(1970, 1, 1)


def epoch_day(d: date) -> int:
    return (d - EPOCH).days


def price_on(series: list, day: int) -> float | None:
    """Last known price on or before `day` (series is [[epochDay, usd], ...] sorted)."""
    best = None
    for d, v in series:
        if d <= day:
            best = v
        else:
            break
    return best


def pct(now: float | None, then: float | None) -> float | None:
    if now is None or not then:
        return None
    return round((now - then) / then * 100, 1)


def links(name: str, number: str, set_name: str, card_id: str) -> dict:
    q = quote_plus(f"{name} {number} {set_name}")
    return {
        "tcgplayer": f"https://www.tcgplayer.com/search/pokemon/product?q={quote_plus(name + ' ' + set_name)}",
        "ebay_sold": f"https://www.ebay.com/sch/i.html?_nkw={q}&LH_Sold=1&LH_Complete=1",
        "pricecharting": f"https://www.pricecharting.com/search-products?type=prices&q={quote_plus(name + ' ' + number)}",
        "pokeprice": f"https://www.pokeprice.gg/cards/{card_id}",
        "pokedata": f"https://www.pokedata.io/set/{quote_plus(set_name)}",
    }


def pick_sets(sets: list, today: date, months: int = 24) -> list:
    cutoff = today - timedelta(days=30 * months)
    out = []
    for s in sets:
        sid = s.get("id", "")
        if sid.startswith("x-") or s.get("series") not in MAIN_SERIES:
            continue
        try:
            rel = datetime.strptime(s.get("releaseDate", "").replace("-", "/"), "%Y/%m/%d").date()
        except ValueError:
            continue
        if cutoff <= rel <= today and int(s.get("total") or 0) >= 60:
            out.append({**s, "_released": rel})
    return sorted(out, key=lambda s: s["_released"], reverse=True)


def build(today: date | None = None, session: requests.Session | None = None, months: int = 24,
          fetch=None) -> dict:
    today = today or datetime.now(timezone.utc).date()
    s = session or requests.Session()
    s.headers["User-Agent"] = UA

    def get(url):
        if fetch:
            return fetch(url)
        r = s.get(url, timeout=60)
        time.sleep(0.2)
        r.raise_for_status()
        return r.json()

    raw_sets = get(f"{DATA}/catalog/pokemon/sets.json")
    raw_sets = raw_sets if isinstance(raw_sets, list) else raw_sets.get("sets", [])
    sets = pick_sets(raw_sets, today, months)
    d0 = epoch_day(today)
    cards = []
    for st in sets:
        try:
            catalog = get(f"{DATA}/catalog/pokemon/sets/{st['id']}.json")
            hist = get(f"{HIST}/{st['id']}.json")
        except Exception:  # noqa: BLE001 - one bad set shouldn't stop the rest
            continue
        catalog = catalog if isinstance(catalog, list) else catalog.get("cards", [])
        by_num = {c.get("number", "").lower().lstrip("0") or "0": c for c in catalog}
        for key, variants in (hist.get("cards") or {}).items():
            best = None
            for variant, series in variants.items():
                if not series:
                    continue
                now = series[-1][1]
                if series[-1][0] < d0 - 10:  # no recent price
                    continue
                if best is None or now > best[1]:
                    best = (variant, now, series)
            if not best:
                continue
            variant, now, series = best
            meta = by_num.get(key.lower().lstrip("0") or "0", {})
            name = meta.get("name") or key
            number = meta.get("number") or key
            card_id = meta.get("id") or f"{st['id']}-{key}"
            cards.append({
                "id": card_id, "name": name, "number": number, "rarity": meta.get("rarity", ""),
                "set": st["name"], "set_id": st["id"], "released": st["_released"].isoformat(),
                "variant": variant, "price": round(now, 2),
                "chg7": pct(now, price_on(series, d0 - 7)),
                "chg30": pct(now, price_on(series, d0 - 30)),
                "image": meta.get("image") or "",
                "links": links(name, number, st["name"], card_id),
                "_series": series,
            })

    # Chase cards: top 5 per set, newest 8 sets
    chase = []
    for st in sets[:8]:
        top = sorted((c for c in cards if c["set_id"] == st["id"]), key=lambda c: c["price"], reverse=True)[:5]
        if top:
            chase.append({"set": st["name"], "released": st["_released"].isoformat(),
                          "cards": [_public(c) for c in top]})

    # Movers: cards worth at least $15 now and $10 a month ago
    eligible = [c for c in cards if c["price"] >= 15 and c["chg30"] is not None
                and price_on(c["_series"], d0 - 30) and price_on(c["_series"], d0 - 30) >= 10]
    risers = sorted(eligible, key=lambda c: c["chg30"], reverse=True)[:10]
    fallers = sorted(eligible, key=lambda c: c["chg30"])[:10]

    # Index: today's 100 most valuable cards that already had a price 90 days ago,
    # valued every day for 90 days (a fixed basket, so new sets don't distort it)
    seasoned = [c for c in cards if price_on(c["_series"], d0 - 90) is not None]
    basket = sorted(seasoned, key=lambda c: c["price"], reverse=True)[:100]
    # Equal-weighted, so a few $3,000 cards can't swing it: each card counts as
    # its own price relative to 90 days ago, and the index starts at 100.
    start = {c["id"]: price_on(c["_series"], d0 - 90) for c in basket}
    points = []
    for back in range(90, -1, -1):
        day = d0 - back
        rel = [price_on(c["_series"], day) / start[c["id"]] for c in basket if start[c["id"]]]
        if rel:
            points.append([(EPOCH + timedelta(days=day)).isoformat(), round(100 * sum(rel) / len(rel), 1)])
    index = {"name": "Chase card index", "basket": len(basket), "points": points,
             "note": "Equal-weighted: today's 100 most valuable cards that had a price 90 days ago; 100 = their value 90 days ago."}
    if len(points) > 30:
        last = points[-1][1]
        index["chg7"] = pct(last, points[-8][1])
        index["chg30"] = pct(last, points[-31][1])

    return {
        "as_of": today.isoformat(),
        "sets": [s["name"] for s in sets],
        "cards_tracked": len(cards),
        "chase": chase,
        "risers": [_public(c) for c in risers if c["chg30"] > 0],
        "fallers": [_public(c) for c in fallers if c["chg30"] < 0],
        "index": index,
        "credit": "Rarebox Price History and TCGCSV (TCGplayer market prices)",
    }


def _public(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith("_")}
