"""eBay Browse API: current Buy It Now asking prices for sealed products.

These are asking prices of live listings, not what things sold for. The page labels
them that way and keeps TCGplayer's market price as the main number.

Needs two repo secrets: EBAY_CLIENT_ID (App ID) and EBAY_CLIENT_SECRET (Cert ID).
Without them, enrich() does nothing.
"""
from __future__ import annotations

import base64
import os
import re
import statistics
import time
from urllib.parse import quote_plus

import requests

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
SCOPE = "https://api.ebay.com/oauth/api_scope"
MIN_LISTINGS = 3

# Listings that are not one sealed product of the type searched for.
JUNK = re.compile(
    r"\b(empty|no cards|lots?|case|cases|set of|code cards?|online codes?|digital|proxy|custom|acrylic|"
    r"protector|sleeves only|opened|unsealed|damaged|read description|break|rip|"
    r"japanese|korean|chinese|spanish|french|german|italian|portuguese)\b"
    r"|\b([2-9]|\d{2,})\s?x\b|\bx\s?([2-9]|\d{2,})\b"   # 10x, x2 (x1 is one item)
    r"|\b([2-9]|\d{2,})\s?-?\s?(bundles|boxes|etbs|tins)\b"  # 25-bundles, 10 boxes
    r"|\+|\b(and|&)\s+(booster|elite|etb|first|prismatic|collection|tin|bundle|display)\b",  # mixed lots
    re.I,
)


SIBLINGS = [
    ("ultra", r"\bultra\b"),
    ("super", r"\bsuper\b"),
    ("ultra", r"\bupc\b"),
    ("super", r"\bspc\b"),
    ("stadium", r"\bstadium\b"),
    ("mini", r"\bmini\b"),
    ("costco", r"\bcostco\b"),
    ("sam", r"\bsams club\b|\bsams\b"),
]


def get_token(client_id: str, client_secret: str, session=requests) -> str:
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    resp = session.post(
        TOKEN_URL,
        headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "client_credentials", "scope": SCOPE},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def query_for(row: dict) -> str:
    return f"pokemon {row['set']} {row['type']} sealed"


def listing_url(row: dict) -> str:
    """eBay's own search page for the same listings: Buy It Now, new, US."""
    q = quote_plus(f"pokemon {row['set']} {row['type']}")
    return f"https://www.ebay.com/sch/i.html?_nkw={q}&LH_BIN=1&LH_ItemCondition=1000&LH_PrefLoc=1&_sop=15"


def _total(item: dict):
    try:
        price = float(item["price"]["value"])
    except (KeyError, TypeError, ValueError):
        return None
    ship = 0.0
    opts = item.get("shippingOptions") or []
    if opts:
        try:
            ship = float(opts[0]["shippingCost"]["value"])
        except (KeyError, TypeError, ValueError):
            ship = 0.0
    return round(price + ship, 2)


def _title_fits(title: str, row: dict) -> bool:
    t = title.lower()
    if JUNK.search(t):
        return False
    typ = row["type"].lower()
    plain = t.replace("é", "e").replace("'", "")
    if "pokemon center" in plain and "center" not in typ:
        return False  # Pokémon Center exclusives are a different, pricier product
    # Words that mark a bigger or bundled version of the product (an Ultra Premium Collection is not a
    # Premium Collection, a Costco 5-pack of mini tins is not a mini tin). Skip a word the type itself has.
    for word, pattern in SIBLINGS:
        if word not in typ and re.search(pattern, plain):
            return False
    if "booster box" not in typ and re.search(r"\bdisplay\b", plain):
        return False  # a display is a box of many
    if "pack" not in typ and re.search(r"\b\d+\s?-\s?pack\b|\b[2-9]\s?pack\b(?!s)", plain):
        return False  # "5-Pack Mini Tin", "2 Pack" (but not "6 Packs" inside one bundle)
    if re.search(r"\b\d+\s+mini\s+tins\b|day\s*(&|and|\+)?\s*night|night\s*(&|and|\+)?\s*day", plain):
        return False
    set_words = [w for w in re.findall(r"[a-z0-9]+", row["set"].lower()) if len(w) > 2]
    # "Booster Box (36 packs)": the part in brackets is a note, not words a seller writes.
    type_name = re.sub(r"\(.*?\)", "", row["type"].lower())
    type_words = [w for w in re.findall(r"[a-z0-9]+", type_name) if len(w) > 2 and w not in ("box", "pack")]
    if not all(w in t for w in set_words):
        return False
    if all(w in t for w in type_words):
        return True
    # Sellers often write ETB for Elite Trainer Box.
    return row["type"].lower() == "elite trainer box" and re.search(r"\betb\b", t) is not None


def summarize(items: list[dict], row: dict) -> dict | None:
    totals = sorted(t for it in items if _title_fits(it.get("title", ""), row) for t in [_total(it)] if t)
    if len(totals) < MIN_LISTINGS:
        return None
    return {
        "median": round(statistics.median(totals), 2),
        "low": totals[0],
        "listings": len(totals),
        "url": listing_url(row),
    }


def search(row: dict, token: str, session=requests) -> list[dict]:
    floor = max(1.0, 0.5 * float(row.get("msrp") or 0))
    params = {
        "q": query_for(row),
        "limit": "100",
        "filter": f"buyingOptions:{{FIXED_PRICE}},conditionIds:{{1000}},itemLocationCountry:US,price:[{floor:.2f}],priceCurrency:USD",
    }
    resp = session.get(
        SEARCH_URL,
        params=params,
        headers={"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("itemSummaries", []) or []


def enrich(rows: list[dict], env=os.environ, session=requests, pause: float = 0.2) -> int:
    """Add row["ebay"] = {median, low, listings, url} where enough listings fit. Returns rows filled."""
    cid, secret = env.get("EBAY_CLIENT_ID"), env.get("EBAY_CLIENT_SECRET")
    if not cid or not secret:
        return 0
    token = get_token(cid, secret, session)
    filled = 0
    for row in rows:
        try:
            summary = summarize(search(row, token, session), row)
        except requests.RequestException:
            summary = None
        if summary:
            row["ebay"] = summary
            filled += 1
        if pause:
            time.sleep(pause)
    return filled
