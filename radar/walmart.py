"""Walmart, through the walmart.io Affiliate Product Lookup API.

Needs an approved walmart.io affiliate application (consumer ID, private key, key
version). Only Walmart's own listings count: marketplace sellers are skipped.
Experimental: written to walmart.io's published request format, but not yet run
against a live approved key. Online stock only (the affiliate API has no store stock).
"""
from __future__ import annotations

import base64
import time

import requests

from .models import Offer, StoreResult
from .msrp import check_price, is_pokemon_tcg

URL = "https://developer.api.walmart.com/api-proxy/service/affil/product/v2/items"


def _headers(consumer_id: str, key_version: str, private_key_pem: str) -> dict:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    ts = str(int(time.time() * 1000))
    # walmart.io signs the header values sorted by header name, each followed by a newline.
    to_sign = f"{consumer_id}\n{ts}\n{key_version}\n".encode()
    pem = private_key_pem.replace("\\n", "\n").encode()
    key = serialization.load_pem_private_key(pem, password=None)
    sig = key.sign(to_sign, padding.PKCS1v15(), hashes.SHA256())
    return {
        "WM_CONSUMER.ID": consumer_id,
        "WM_CONSUMER.INTIMESTAMP": ts,
        "WM_SEC.KEY_VERSION": key_version,
        "WM_SEC.AUTH_SIGNATURE": base64.b64encode(sig).decode(),
        "Accept": "application/json",
    }


def check(cfg: dict, creds: dict, session: requests.Session | None = None) -> StoreResult:
    result = StoreResult(store="Walmart")
    wcfg = cfg["stores"].get("walmart", {})
    ids = [str(i).strip() for i in wcfg.get("item_ids", []) if str(i).strip()]
    if not wcfg.get("enabled") or not all(creds.values()) or not ids:
        result.skipped = True
        result.error = "Walmart not set up (needs WALMART_* secrets and item_ids in config.yaml)"
        return result
    session = session or requests.Session()
    try:
        for i in range(0, len(ids), 20):
            batch = ids[i:i + 20]
            resp = session.get(URL, params={"ids": ",".join(batch)}, timeout=20,
                               headers=_headers(creds["consumer_id"], creds["key_version"],
                                                creds["private_key"]))
            if resp.status_code != 200:
                raise RuntimeError(f"Walmart returned HTTP {resp.status_code}")
            for item in resp.json().get("items", []):
                name = item.get("name", "")
                if not is_pokemon_tcg(name, cfg["filters"]):
                    continue
                if item.get("marketplace") is True:
                    continue  # third-party seller
                if str(item.get("stock", "")).lower() not in ("available", "limited supply"):
                    continue
                price = item.get("salePrice")
                pc = check_price(name, price, cfg)
                if not pc.ok:
                    continue
                result.offers.append(Offer(
                    store="Walmart", sku=str(item.get("itemId")), name=name,
                    price=float(price), channel="online",
                    url=item.get("productUrl") or item.get("productTrackingUrl") or
                    f"https://www.walmart.com/ip/{item.get('itemId')}",
                    product_type=pc.product_type, msrp=pc.msrp))
            time.sleep(0.3)
    except Exception as exc:  # noqa: BLE001 - report any failure as a store error
        result.ok = False
        result.error = str(exc)
    return result
