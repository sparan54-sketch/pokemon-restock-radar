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
    r"|\b\d+\s?x\b|\bx\s?\d+\b"                     # 10x, x2
    r"|\b([2-9]|\d{2,})\s?-?\s?(bundles|boxes|etbs|tins)\b"  # 25-bundles, 10 boxes
    r"|\+|\b(and|&)\s+(booster|elite|etb|first|prismatic|collection|tin|bundle|display)\b",  # mixed lots
    re.I,
)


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
    if "pokemon center" in t.replace("é", "e") and "center" not in row["type"].lower():
        return False  # Pokémon Center exclusives are a different, pricier product
    set_words = [w for w in re.findall(r"[a-z0-9]+", row["set"].lower()) if len(w) > 2]
    type_words = [w for w in re.findall(r"[a-z0-9]+", row["type"].lower()) if len(w) > 2 and w not in ("box", "pack")]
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
