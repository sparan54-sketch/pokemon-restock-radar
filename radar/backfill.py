"""Backfill history/sealed/*.csv from TCGCSV daily archives.

python -m radar.backfill              # last 30 days, skip days already saved
python -m radar.backfill --days 30
python -m radar.backfill --force      # rewrite existing CSVs too
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

from . import history, market

ROOT = Path(__file__).resolve().parent.parent
UA = market.UA
ARCHIVE = "https://tcgcsv.com/archive/tcgplayer/prices-{day}.ppmd.7z"
CATEGORY = 3  # Pokémon


def catalog_from_history(folder: Path) -> list[dict]:
    """Fallback catalog built from snapshots already in the repo."""
    seen = {}
    for path in sorted(folder.glob("*.csv")):
        import csv
        with path.open(newline="") as f:
            for row in csv.DictReader(f):
                seen[int(row["id"])] = {
                    "id": int(row["id"]), "name": row["name"], "set": row["set"],
                    "main_set": True, "price": float(row["price"] or 0),
                }
    return list(seen.values())


def load_catalog(years: float = 2.5, session: requests.Session | None = None,
                 now: datetime | None = None) -> list[dict]:
    """Sealed Pokémon products from the live TCGCSV catalog (ids, names, sets)."""
    now = now or datetime.now(timezone.utc)
    s = session or requests.Session()
    s.headers["User-Agent"] = UA
    s.headers["Accept-Encoding"] = "gzip, deflate"

    def get(url):
        r = s.get(url, timeout=30)
        time.sleep(0.15)
        r.raise_for_status()
        return r.json()

    cutoff = (now - timedelta(days=365 * years)).date().isoformat()
    groups = [g for g in get(f"{market.BASE}/groups")["results"] if (g.get("publishedOn") or "") >= cutoff]
    products = []
    for g in groups:
        for p in get(f"{market.BASE}/{g['groupId']}/products")["results"]:
            if not market.is_sealed(p):
                continue
            products.append({
                "id": p["productId"], "name": p["name"], "url": p.get("url", ""),
                "group": g["groupId"], "group_name": g["name"],
                "set": market.set_name(g["name"]), "published": (g.get("publishedOn") or "")[:10],
                "main_set": market.is_main_set(g), "price": 0.0,
            })
    return products


def _extract_prices(archive: Path, day: date) -> dict[int, float]:
    """Read Pokémon group price files from a TCGCSV .7z archive."""
    prices: dict[int, float] = {}
    prefix = f"{day.isoformat()}/{CATEGORY}/"
    tmp = Path(tempfile.mkdtemp(prefix="tcgcsv-"))
    try:
        extracted = False
        try:
            import py7zr
            with py7zr.SevenZipFile(archive, "r") as z:
                targets = [n for n in z.getnames() if n.startswith(prefix) and n.endswith("/prices")]
                if targets:
                    z.extract(path=tmp, targets=targets)
                    extracted = True
        except Exception:
            extracted = False
        if not extracted:
            seven = shutil.which("7z") or shutil.which("7za")
            if not seven:
                raise RuntimeError("Need py7zr or 7z to unpack TCGCSV archives")
            import subprocess
            subprocess.run([seven, "x", f"-o{tmp}", str(archive), f"{prefix}*"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for path in tmp.rglob("prices"):
            if f"/{CATEGORY}/" not in str(path).replace("\\", "/"):
                continue
            try:
                payload = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            for row in payload.get("results", []):
                val = row.get("marketPrice") or row.get("midPrice")
                if val:
                    prices[int(row["productId"])] = float(val)
        return prices
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def download_archive(day: date, session: requests.Session, dest: Path) -> Path | None:
    url = ARCHIVE.format(day=day.isoformat())
    r = session.get(url, timeout=60)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest


def fetch_day_prices(day: date, session: requests.Session | None = None) -> dict[int, float] | None:
    s = session or requests.Session()
    s.headers["User-Agent"] = UA
    s.headers["Accept-Encoding"] = "gzip, deflate"
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / f"prices-{day.isoformat()}.ppmd.7z"
        got = download_archive(day, s, archive)
        if not got:
            return None
        return _extract_prices(archive, day)


def snapshot_from_prices(catalog: list[dict], prices: dict[int, float]) -> dict:
    products = []
    for p in catalog:
        val = prices.get(int(p["id"]))
        if not val:
            continue
        products.append({**p, "price": round(float(val), 2)})
    return {"products": products}


def run(days: int = 30, today: date | None = None, folder: Path | None = None,
        catalog: list[dict] | None = None, fetch_archive=None, existing_ok: bool = True,
        force: bool = False) -> tuple[int, list[str]]:
    """Write missing daily CSVs. Returns (files_written, skipped_day_iso_list)."""
    today = today or datetime.now(timezone.utc).date()
    folder = folder or (ROOT / "history" / "sealed")
    folder.mkdir(parents=True, exist_ok=True)
    catalog = catalog if catalog is not None else load_catalog()
    getter = fetch_archive or fetch_day_prices
    written, skipped = 0, []
    for back in range(days, -1, -1):
        day = today - timedelta(days=back)
        path = folder / f"{day.isoformat()}.csv"
        if path.exists() and existing_ok and not force:
            continue
        prices = getter(day)
        if not prices:
            skipped.append(day.isoformat())
            continue
        history.write_snapshot(snapshot_from_prices(catalog, prices), folder, day)
        written += 1
    return written, skipped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    years = float(cfg.get("market", {}).get("sets_lookback_years", 2.5))
    print("Loading TCGCSV catalog…")
    try:
        catalog = load_catalog(years)
    except Exception as exc:  # noqa: BLE001 - fall back to products already snapshotted
        print(f"Live catalog failed ({exc}); using history/sealed CSVs")
        catalog = catalog_from_history(ROOT / "history" / "sealed")
    print(f"{len(catalog)} sealed products in catalog")
    written, skipped = run(days=args.days, catalog=catalog, existing_ok=not args.force, force=args.force)
    print(f"Wrote {written} snapshot files; skipped {len(skipped)} missing days: {', '.join(skipped) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
