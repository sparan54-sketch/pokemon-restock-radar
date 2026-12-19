"""Daily snapshots of sealed-product market prices, kept in the repo as small CSV files.

One file per day (history/sealed/YYYY-MM-DD.csv, about 30 KB). Trends compare today's
price with the snapshot nearest to 7 or 30 days earlier.
"""
from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

from .market import is_international, is_multi


def write_snapshot(index: dict, folder: Path, day: date) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day.isoformat()}.csv"
    rows = [p for p in index.get("products", [])
            if p.get("main_set") and not is_multi(p["name"]) and not is_international(p["name"])]
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "set", "name", "price"])
        for p in sorted(rows, key=lambda p: (p["set"], p["name"])):
            w.writerow([p["id"], p["set"], p["name"], f"{p['price']:.2f}"])
    return path


def load_day(folder: Path, day: date, search_back: int = 3) -> dict[int, float]:
    """Prices from the snapshot on `day`, or the nearest of the few days before it."""
    for back in range(search_back + 1):
        path = folder / f"{(day - timedelta(days=back)).isoformat()}.csv"
        if path.exists():
            with path.open(newline="") as f:
                return {int(r["id"]): float(r["price"]) for r in csv.DictReader(f) if r.get("price")}
    return {}


class Trends:
    """Looks up how a product's market price moved over 7 and 30 days."""

    def __init__(self, folder: Path, today: date):
        self.folder, self.today = folder, today
        self._cache: dict[int, dict[int, float]] = {}

    def _then(self, days: int) -> dict[int, float]:
        if days not in self._cache:
            self._cache[days] = load_day(self.folder, self.today - timedelta(days=days))
        return self._cache[days]

    def change(self, product_ids: list[int], now_prices: list[float], days: int) -> float | None:
        """Percent change of the median price across these products, or None without history."""
        then = self._then(days)
        pairs = [(now, then[i]) for i, now in zip(product_ids, now_prices) if i in then]
        if not pairs:
            return None
        now_vals = sorted(n for n, _ in pairs)
        old_vals = sorted(o for _, o in pairs)
        now_m, old_m = now_vals[len(now_vals) // 2], old_vals[len(old_vals) // 2]
        if old_m <= 0:
            return None
        return (now_m - old_m) / old_m * 100

    def sparkline(self, product_ids: list[int], days: int = 30) -> list[float | None]:
        """Median market price for these ids on each of the last `days` days, oldest first."""
        out: list[float | None] = []
        for back in range(days, -1, -1):
            prices = load_day(self.folder, self.today - timedelta(days=back), search_back=1)
            vals = sorted(prices[i] for i in product_ids if i in prices)
            if not vals:
                out.append(None)
            else:
                out.append(vals[len(vals) // 2])
        return out

    def label(self, product_ids: list[int], now_prices: list[float]) -> str:
        parts = []
        for days in (7, 30):
            c = self.change(product_ids, now_prices, days)
            if c is not None:
                arrow = "up" if c > 0.5 else "down" if c < -0.5 else "flat"
                parts.append(f"{arrow} {abs(c):.0f}% in {days}d" if arrow != "flat" else f"flat over {days}d")
        return ", ".join(parts)
