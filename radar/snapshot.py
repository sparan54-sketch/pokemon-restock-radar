"""Save today's sealed-product market prices to history/sealed/. Run once a day.

python -m radar.snapshot
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import history, market

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    years = float(cfg.get("market", {}).get("sets_lookback_years", 2.5))
    index = market.refresh(ROOT / "state" / "market.json", years, force=True)
    if index.get("error") or not index.get("products"):
        print(f"No market data: {index.get('error', 'empty')}")
        return 1
    # Name the file by the date TCGCSV published the data (UTC).
    stamp = index.get("source_updated", "")[:10]
    day = datetime.fromisoformat(stamp).date() if stamp else datetime.now(timezone.utc).date()
    path = history.write_snapshot(index, ROOT / "history" / "sealed", day)
    print(f"Saved {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
