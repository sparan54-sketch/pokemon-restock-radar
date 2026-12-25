"""Build docs/data/market.json for the GitHub Pages site from the latest market data.

python -m radar.site
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import calendar, cards, ebay, history, market

ROOT = Path(__file__).resolve().parent.parent


def build(index: dict, cfg: dict, now: datetime) -> dict:
    trends = history.Trends(ROOT / "history" / "sealed", now.date())
    rows = market.digest_rows(index, cfg, int(cfg.get("market", {}).get("digest_months", 12)), now, trends)
    public = []
    for r in rows:
        item = dict(r)
        item.pop("ids", None)
        public.append(item)
    snapshots = sorted(p.stem for p in (ROOT / "history" / "sealed").glob("*.csv"))
    return {
        "prices_as_of": index.get("source_updated", "")[:10],
        "built_at": now.isoformat(timespec="minutes"),
        "snapshot_days": len(snapshots),
        "area": str(cfg["location"].get("area", "")),
        "radius_miles": cfg["location"]["radius_miles"],
        "rows": public,
        "msrp": [{"type": m["type"], "max": m["max"]} for m in cfg.get("msrp", [])],
    }


def add_ebay(data: dict, out: Path, env=None, session=None) -> None:
    """Add eBay asking prices. If eBay can't be reached today, keep yesterday's with their date."""
    import os

    import requests

    env = os.environ if env is None else env
    session = requests if session is None else session
    try:
        filled = ebay.enrich(data["rows"], env=env, session=session)
    except Exception as exc:  # noqa: BLE001 - eBay down or keys wrong: fall back below
        print(f"eBay prices not updated: {exc}")
        filled = 0
    if filled:
        data["ebay_as_of"] = data["built_at"][:10]
        print(f"eBay asking prices for {filled} of {len(data['rows'])} products")
        return
    if not (env.get("EBAY_CLIENT_ID") and env.get("EBAY_CLIENT_SECRET")) or not out.exists():
        return
    try:
        prev = json.loads(out.read_text())
    except ValueError:
        return
    old = {(r["set"], r["type"]): r["ebay"] for r in prev.get("rows", []) if r.get("ebay")}
    for r in data["rows"]:
        if (r["set"], r["type"]) in old:
            r["ebay"] = old[(r["set"], r["type"])]
    if old and prev.get("ebay_as_of"):
        data["ebay_as_of"] = prev["ebay_as_of"]


def main() -> int:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    years = float(cfg.get("market", {}).get("sets_lookback_years", 2.5))
    index = market.refresh(ROOT / "state" / "market.json", years)
    if index.get("products") and "group" not in index["products"][0]:
        index = market.refresh(ROOT / "state" / "market.json", years, force=True)
    if not index.get("products"):
        print(f"No market data: {index.get('error', 'empty')}")
        return 1
    data = build(index, cfg, datetime.now(timezone.utc))
    out = ROOT / "docs" / "data" / "market.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    add_ebay(data, out)
    out.write_text(json.dumps(data, indent=1))
    print(f"Wrote {out.relative_to(ROOT)} with {len(data['rows'])} rows")
    try:
        cdata = cards.build(datetime.now(timezone.utc).date())
        (out.parent / "cards.json").write_text(json.dumps(cdata))
        print(f"Wrote cards.json: {cdata['cards_tracked']} cards across {len(cdata['sets'])} sets")
    except Exception as exc:  # noqa: BLE001 - keep yesterday's cards.json if Rarebox is down
        print(f"cards.json not updated: {exc}")
    try:
        news_path = out.parent / "news.json"
        items = []
        if news_path.exists():
            items = json.loads(news_path.read_text()).get("items", [])
        prev = {}
        cal_path = out.parent / "calendar.json"
        if cal_path.exists():
            prev = json.loads(cal_path.read_text())
        cal = calendar.build(news_items=items, previous=prev)
        calendar.write_files(cal, cal_path.parent)
        print(f"Wrote calendar.json: {len(cal.get('releases', []))} releases, {len(cal.get('drawings', []))} drawings")
    except Exception as exc:  # noqa: BLE001
        print(f"calendar.json not updated: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
