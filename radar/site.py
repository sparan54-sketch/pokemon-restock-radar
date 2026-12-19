"""Build docs/data/market.json for the GitHub Pages site from the latest market data.

python -m radar.site
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import calendar, cards, history, market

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
        "zip": str(cfg["location"]["zip"]),
        "radius_miles": cfg["location"]["radius_miles"],
        "rows": public,
        "msrp": [{"type": m["type"], "max": m["max"]} for m in cfg.get("msrp", [])],
    }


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
        cal_path.write_text(json.dumps(cal, indent=1, ensure_ascii=False))
        print(f"Wrote calendar.json: {len(cal.get('releases', []))} releases, {len(cal.get('drawings', []))} drawings")
    except Exception as exc:  # noqa: BLE001
        print(f"calendar.json not updated: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
