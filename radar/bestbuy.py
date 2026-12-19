"""Best Buy, through its official developer API (developer.bestbuy.com).

Products API finds Pokémon TCG items; the stores.json endpoint gives real-time
in-store pickup availability near a ZIP code.
"""
from __future__ import annotations

import time
import urllib.parse

import requests

from .models import Offer, StoreResult
from .msrp import check_price, is_pokemon_tcg

BASE = "https://api.bestbuy.com/v1"
SHOW = ",".join([
    "sku", "name", "salePrice", "regularPrice", "onlineAvailability",
    "inStoreAvailability", "orderable", "url", "secondaryMarket",
])
PAUSE = 0.3  # seconds between calls, to stay under Best Buy's per-second limit


class BestBuyError(Exception):
    pass


def _get(session: requests.Session, url: str, params: dict) -> dict:
    for attempt in range(3):
        resp = session.get(url, params=params, timeout=20)
        time.sleep(PAUSE)
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code in (429, 500, 502, 503, 504) or (
            resp.status_code == 403 and "per second" in resp.text.lower()
        ):
            time.sleep(1.5 * (attempt + 1))
            continue
        if resp.status_code == 403:
            raise BestBuyError("Best Buy refused the API key (invalid key or daily limit reached)")
        raise BestBuyError(f"Best Buy returned HTTP {resp.status_code}")
    raise BestBuyError("Best Buy kept rate-limiting; will retry next run")


def search_products(session, api_key: str, term: str) -> list[dict]:
    words = [w for w in term.split() if w]
    query = "&".join(f"search={urllib.parse.quote(w)}" for w in words)
    url = f"{BASE}/products(({query}))"
    products, page = [], 1
    while page <= 5:
        data = _get(session, url, {
            "apiKey": api_key, "format": "json", "show": SHOW,
            "pageSize": 100, "page": page,
        })
        products.extend(data.get("products", []))
        if page >= int(data.get("totalPages", 1) or 1):
            break
        page += 1
    return products


def store_availability(session, api_key: str, sku, zip_code: str) -> list[dict]:
    data = _get(session, f"{BASE}/products/{sku}/stores.json",
                {"postalCode": zip_code, "apiKey": api_key})
    return data.get("stores", []) or []


def check(cfg: dict, api_key: str | None, session: requests.Session | None = None) -> StoreResult:
    result = StoreResult(store="Best Buy")
    if not api_key:
        result.skipped = True
        result.error = "BESTBUY_API_KEY secret not set"
        return result
    session = session or requests.Session()
    zip_code = str(cfg["location"]["zip"])
    radius = float(cfg["location"]["radius_miles"])
    try:
        seen: dict[str, dict] = {}
        for term in cfg["stores"]["bestbuy"].get("searches", []):
            for p in search_products(session, api_key, term):
                seen[str(p.get("sku"))] = p

        for sku, p in seen.items():
            name = p.get("name", "")
            if not is_pokemon_tcg(name, cfg["filters"]):
                continue
            if p.get("secondaryMarket"):
                continue  # resale / marketplace listing, not Best Buy's own stock
            price = p.get("salePrice") or p.get("regularPrice")
            pc = check_price(name, price, cfg)
            if not pc.ok:
                continue
            base = dict(store="Best Buy", sku=sku, name=name, price=float(price),
                        url=p.get("url", ""), product_type=pc.product_type, msrp=pc.msrp)

            orderable = str(p.get("orderable", "")).lower()
            if p.get("onlineAvailability"):
                channel = "preorder" if orderable == "preorder" else "online"
                result.offers.append(Offer(channel=channel, **base))

            if p.get("inStoreAvailability"):
                for s in store_availability(session, api_key, sku, zip_code):
                    dist = float(s.get("distance") or 999)
                    if dist > radius:
                        continue
                    where = f"{s.get('name', 'Store')} ({s.get('city', '')}, {dist:.0f} mi)"
                    result.offers.append(Offer(channel="in-store", location=where,
                                               low_stock=bool(s.get("lowStock")), **base))
    except (BestBuyError, requests.RequestException, ValueError) as exc:
        result.ok = False
        result.error = str(exc)
    return result
