from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Offer:
    """One product available through one channel (online, or one physical store)."""
    store: str            # "Best Buy", "Walmart"
    sku: str
    name: str
    price: float
    channel: str          # "online", "preorder", or "in-store"
    url: str = ""
    location: str = ""    # store name and distance for in-store offers
    low_stock: bool = False
    product_type: str | None = None
    msrp: float | None = None
    market_note: str = ""    # filled in from TCGplayer market data when a match is found

    @property
    def key(self) -> str:
        return f"{self.store}|{self.sku}|{self.channel}|{self.location}"


@dataclass
class StoreResult:
    store: str
    offers: list[Offer] = field(default_factory=list)
    ok: bool = True
    error: str = ""
    skipped: bool = False   # store not set up (no key): not an error
