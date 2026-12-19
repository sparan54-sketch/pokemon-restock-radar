"""Decide whether a product is Pokémon TCG and whether its price is at or under MSRP."""
from __future__ import annotations

from dataclasses import dataclass


def _norm(text: str) -> str:
    # Pad with spaces so matches like " tin" and " etb" only hit whole words at the start.
    return " " + " ".join((text or "").lower().replace("\u00e9", "e").split()) + " "


def is_pokemon_tcg(name: str, filters: dict) -> bool:
    n = _norm(name)
    if not any(_norm(w).strip() in n for w in filters.get("require", [])):
        return False
    collection = " collection " in n
    for w in filters.get("exclude", []):
        token = _norm(w).strip()
        # Binder Collection and Figure Collection are sealed TCG products, not accessories.
        if collection and token in {"binder", "figure"}:
            continue
        if token in n:
            return False
    return any(_norm(w).strip() in n for w in filters.get("card_words", []))


@dataclass
class PriceCheck:
    product_type: str | None  # None when the name matches no MSRP type
    msrp: float | None
    ok: bool                  # True when the price is acceptable to alert on
    reason: str


def check_price(name: str, price: float | None, cfg: dict) -> PriceCheck:
    if price is None or price <= 0:
        return PriceCheck(None, None, False, "no price")
    n = _norm(name)
    tol = float(cfg.get("tolerance", 0))
    for entry in cfg.get("msrp", []):
        # Keep leading spaces in match words (e.g. " tin") so they act as word starts.
        words = [" " + " ".join(w.lower().replace("\u00e9", "e").split()) if w.startswith(" ")
                 else " ".join(w.lower().replace("\u00e9", "e").split()) for w in entry["match"]]
        if any(w in n for w in words):
            ceiling = float(entry["max"])
            if price <= ceiling + tol:
                return PriceCheck(entry["type"], ceiling, True, "at or under MSRP")
            return PriceCheck(entry["type"], ceiling, False, f"${price:.2f} is over MSRP ${ceiling:.2f}")
    alerts = cfg.get("alerts", {})
    if not alerts.get("alert_on_unknown_type", True):
        return PriceCheck(None, None, False, "type not on MSRP list")
    cap = float(alerts.get("max_price_unknown_type", 60))
    if price <= cap:
        return PriceCheck(None, None, True, "MSRP unknown")
    return PriceCheck(None, None, False, f"type not on MSRP list and over ${cap:.2f}")
