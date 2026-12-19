"""Market values for sealed products: TCGplayer market prices via TCGCSV (free, daily).

TCGCSV (tcgcsv.com) republishes TCGplayer's catalog and prices once a day. Its rules:
custom User-Agent, ~100 ms between requests, sync at most once a day, keep a local copy.
We pull only recent Pokémon sets and only sealed products, about 2 requests per set.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .msrp import check_price

BASE = "https://tcgcsv.com/tcgplayer/3"   # 3 = Pokémon
UA = "pokemon-restock-radar/1.1 (github.com/sparan54-sketch/pokemon-restock-radar)"
SKIP_WORDS = ("case", "display", "code card", "art bundle", "set of", "booster box case")
REFRESH_HOURS = 20


def _plain(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    t = t.replace("&", " and ").replace("-", " ")
    return " ".join(re.sub(r"[^a-z0-9\[\] ]", " ", t).split())


def set_name(group_name: str) -> str:
    # "ME02: Phantasmal Flames" -> "Phantasmal Flames"; "SV: Black Bolt" -> "Black Bolt"
    return group_name.split(": ", 1)[1] if ": " in group_name else group_name


def is_main_set(group: dict) -> bool:
    # Main expansions are code-prefixed ("ME02: Phantasmal Flames", "SV: Black Bolt").
    # Promo, POP and "Miscellaneous" groups aren't, and their dates are unreliable.
    return bool(re.match(r"^[A-Z]{2,5}\d{0,3}: ", group.get("name", ""))) and not group.get("isSupplemental")


def is_international(name: str) -> bool:
    """International / overseas versions aren't US retail and skew US averages."""
    n = _plain(name)
    return "international version" in n or "international edition" in n


def is_multi(name: str) -> bool:
    """Club-store bundles and multi-packs (5-pack of mini tins etc.) aren't the retail item."""
    n = _plain(name)
    if "costco" in n or "sams club" in n or "sam s club" in n:
        return True
    if re.search(r"\b\d+ pack\b(?! blister)", n):
        return True
    if " set " in f" {n} ":
        return True
    return "bundle" in n and "booster bundle" not in n


def tcg_image(product_id, image_url: str = "") -> str:
    """TCGplayer CDN thumbnail for a sealed product or card."""
    if image_url:
        return image_url
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return ""
    return f"https://tcgplayer-cdn.tcgplayer.com/product/{pid}_200w.jpg" if pid else ""


def is_sealed(product: dict) -> bool:
    if any(e.get("name") == "Number" for e in product.get("extendedData", []) or []):
        return False  # single cards carry a card number
    n = _plain(product.get("name", ""))
    return not any(w in n for w in SKIP_WORDS)


def refresh(cache_path: Path, years: float = 2.5, session: requests.Session | None = None,
            now: datetime | None = None, force: bool = False) -> dict:
    """Return the cached index, re-downloading at most once every REFRESH_HOURS."""
    now = now or datetime.now(timezone.utc)
    cached = None
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text())
        except (OSError, json.JSONDecodeError):
            cached = None
    if cached and not force:
        age = now - datetime.fromisoformat(cached["fetched_at"])
        if age < timedelta(hours=REFRESH_HOURS):
            return cached

    s = session or requests.Session()
    s.headers["User-Agent"] = UA
    s.headers["Accept-Encoding"] = "gzip, deflate"

    def get(url):
        r = s.get(url, timeout=30)
        time.sleep(0.15)
        r.raise_for_status()
        return r.json()

    try:
        stamp = s.get("https://tcgcsv.com/last-updated.txt", timeout=15).text.strip()
        if cached and cached.get("source_updated") == stamp and not force:
            cached["fetched_at"] = now.isoformat()  # nothing new upstream
            cache_path.write_text(json.dumps(cached))
            return cached
        cutoff = (now - timedelta(days=365 * years)).date().isoformat()
        groups = [g for g in get(f"{BASE}/groups")["results"] if (g.get("publishedOn") or "") >= cutoff]
        products = []
        for g in groups:
            prods = [p for p in get(f"{BASE}/{g['groupId']}/products")["results"] if is_sealed(p)]
            if not prods:
                continue
            prices = {}
            for r in get(f"{BASE}/{g['groupId']}/prices")["results"]:
                val = r.get("marketPrice") or r.get("midPrice")
                if val:
                    prices.setdefault(r["productId"], val)
            for p in prods:
                if p["productId"] in prices:
                    products.append({"id": p["productId"], "name": p["name"], "url": p.get("url", ""),
                                     "group": g["groupId"], "group_name": g["name"],
                                     "set": set_name(g["name"]), "published": (g.get("publishedOn") or "")[:10],
                                     "main_set": is_main_set(g),
                                     "imageUrl": tcg_image(p["productId"], p.get("imageUrl") or ""),
                                     "price": round(float(prices[p["productId"]]), 2)})
        index = {"fetched_at": now.isoformat(), "source_updated": stamp, "products": products}
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(index))
        return index
    except (requests.RequestException, ValueError, KeyError) as exc:
        if cached:
            return cached  # stale is better than nothing
        return {"fetched_at": now.isoformat(), "products": [], "error": str(exc)}


@dataclass
class Match:
    price: float          # market price (the median when several versions match)
    low: float            # low end when several versions match, else == price
    high: float           # high end when several versions match, else == price
    name: str
    url: str
    versions: int
    ids: list = None       # TCGplayer product ids behind this match (for trends)
    prices: list = None


def lookup(index: dict, retail_name: str, cfg: dict) -> Match | None:
    """Find the TCGplayer sealed product that matches a store listing's name."""
    rn = _plain(retail_name)
    products = index.get("products", [])
    # 1. which set? the longest set name found in the listing wins
    sets = sorted({p["set"] for p in products}, key=len, reverse=True)
    the_set = next((s for s in sets if len(_plain(s)) >= 4 and _plain(s) in rn), None)
    if not the_set:
        return None
    rtype = check_price(retail_name, 1.0, cfg).product_type
    if not rtype:
        return None
    pc_retail = "pokemon center" in rn
    intl_retail = is_international(retail_name)
    cands = []
    for p in products:
        if p["set"] != the_set:
            continue
        if check_price(p["name"], 1.0, cfg).product_type != rtype:
            continue
        if ("pokemon center" in _plain(p["name"])) != pc_retail:
            continue
        if is_multi(p["name"]) != is_multi(retail_name):
            continue
        if is_international(p["name"]) != intl_retail:
            continue
        cands.append(p)
    if not cands:
        return None
    # 2. prefer versions whose [variant] words appear in the listing (e.g. [Hydrapple])
    def variant_score(p):
        m = re.search(r"\[(.+?)\]", p["name"])
        if not m:
            return 0
        words = [w for w in _plain(m.group(1)).split() if len(w) > 2]
        return sum(w in rn for w in words) / max(len(words), 1)
    best = max(variant_score(p) for p in cands)
    top = [p for p in cands if variant_score(p) == best]
    if best == 0 and len(top) > 1:
        # can't tell which version: give the range
        prices = sorted(p["price"] for p in top)
        mid = prices[len(prices) // 2] if len(prices) % 2 else (prices[len(prices) // 2 - 1] + prices[len(prices) // 2]) / 2
        return Match(round(mid, 2), prices[0], prices[-1], f"{the_set} {rtype}", top[0]["url"], len(top),
                     [p["id"] for p in top], [p["price"] for p in top])
    p = top[0]
    return Match(p["price"], p["price"], p["price"], p["name"], p["url"], 1, [p["id"]], [p["price"]])


def describe(m: Match, retail_price: float, trends=None) -> str:
    if m.versions > 1:
        val = f"about ${m.price:.2f} (median of {m.versions} versions, ${m.low:.2f}-${m.high:.2f})"
    else:
        val = f"${m.price:.2f}"
    ratio = m.price / retail_price if retail_price else 0
    text = f"TCGplayer market {val}, {ratio:.1f}x this price"
    if trends is not None and m.ids:
        t = trends.label(m.ids, m.prices)
        if t:
            text += f" ({t})"
    return text


def store_query(set_name: str, ptype: str) -> str:
    """Search text for retailer stock checks, built from set + product type."""
    clean_type = re.sub(r"\s*\(.*\)", "", ptype or "").strip()
    return " ".join(p for p in ("pokemon", set_name, clean_type) if p).strip()


def compare_links(set_name: str, ptype: str, group_id=None) -> dict:
    """Where else to check this product's price (search pages, no scraping)."""
    from urllib.parse import quote_plus
    q = quote_plus(f"pokemon {set_name} {ptype}")
    shop = quote_plus(store_query(set_name, ptype))
    out = {
        "ebay_sold": f"https://www.ebay.com/sch/i.html?_nkw={q}&LH_Sold=1&LH_Complete=1",
        "point130": "https://130point.com/",
        "pricecharting": f"https://www.pricecharting.com/search-products?type=prices&q={quote_plus(set_name + ' ' + ptype)}",
        "target": f"https://www.target.com/s?searchTerm={shop}",
        "bestbuy": f"https://www.bestbuy.com/site/searchpage.jsp?st={shop}",
        "walmart": f"https://www.walmart.com/search?q={shop}&facet=retailer_type%3AWalmart",
        "pokemoncenter": f"https://www.pokemoncenter.com/search/{shop}",
        "pokedata": f"https://www.pokedata.io/set/{quote_plus(set_name)}",
    }
    if group_id:
        slug = re.sub(r"[^a-z0-9]+", "-", set_name.lower()).strip("-")
        out["pokemonwizard"] = f"https://www.pokemonwizard.com/sets/{group_id}/{slug}"
    return out


def digest_rows(index: dict, cfg: dict, months: int = 12, now: datetime | None = None,
                trends=None) -> list[dict]:
    """Recent sealed products grouped by set and type, ranked by market value vs MSRP ceiling."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=30 * months)).date().isoformat()
    groups: dict[tuple, list] = {}
    for p in index.get("products", []):
        if p["published"] < cutoff or not p.get("main_set") or is_multi(p["name"]):
            continue
        if is_international(p["name"]):
            continue
        pc = check_price(p["name"], 1.0, cfg)
        if not pc.product_type or not pc.msrp or "pokemon center" in _plain(p["name"]):
            continue
        groups.setdefault((p["set"], pc.product_type, pc.msrp, p["published"]), []).append(p)
    today = now.date().isoformat()
    rows = []
    for (set_, ptype, msrp, published), items in groups.items():
        items.sort(key=lambda p: p["price"])
        prices = [p["price"] for p in items]
        ids = [p["id"] for p in items]
        mid_item = items[len(items) // 2]
        mid = prices[len(prices) // 2]
        ratio = round(mid / msrp, 2)
        row = {"set": set_, "type": ptype, "versions": len(items), "market": mid, "msrp": msrp,
               "links": compare_links(set_, ptype, items[0].get("group")),
               "ratio": ratio, "released": published, "preorder": published > today,
               "url": mid_item.get("url", ""), "chg7": None, "chg30": None, "trend": "",
               "over_pct": round((mid - msrp) / msrp * 100, 1),
               "near_msrp": mid <= msrp * 1.15, "ids": ids,
               "product_id": mid_item.get("id"),
               "image": tcg_image(mid_item.get("id"), mid_item.get("imageUrl") or "")}
        if trends is not None:
            c7, c30 = trends.change(ids, prices, 7), trends.change(ids, prices, 30)
            row["chg7"] = None if c7 is None else round(c7, 1)
            row["chg30"] = None if c30 is None else round(c30, 1)
            row["trend"] = trends.label(ids, prices)
            spark = [v for v in trends.sparkline(ids, 30) if v is not None]
            row["spark"] = spark[-31:]
        rows.append(row)
    # Released, buyable products first; preorders after, each group by markup.
    rows.sort(key=lambda r: (r["preorder"], -r["ratio"]))
    return rows


def digest(index: dict, cfg: dict, months: int = 12, top: int = 10,
           now: datetime | None = None, trends=None) -> str | None:
    """Daily comparison message: recent sealed products ranked by market value vs MSRP."""
    rows = digest_rows(index, cfg, months, now, trends)
    if not rows:
        return None
    released = [r for r in rows if not r["preorder"]]
    preorders = [r for r in rows if r["preorder"]]
    ranked = released + preorders
    lines = []
    for r in ranked[:top]:
        label = f"{r['set']} {r['type']}"
        if r["versions"] > 1:
            label += f" ({r['versions']} versions, median)"
        if r["preorder"]:
            label += f" [preorder, out {r['released']}]"
        lines.append(f"{label}: ${r['market']:.2f} market vs ${r['msrp']:.2f} retail ({r['ratio']:.1f}x)"
                     + (f", {r['trend']}" if r["trend"] else ""))
    if trends is not None and not any(r["trend"] for r in ranked[:top]):
        lines.append("\n(Trends appear once a week of daily price snapshots has built up.)")
    asof = index.get("source_updated", "")[:10]
    return ("Biggest gaps between store price and TCGplayer market (sets from the last "
            f"{months} months; retail = MSRP ceiling from config). Prices as of {asof}:\n\n"
            + "\n".join(lines))
