"""One radar run: check every store, alert on new MSRP restocks, save state.

Run locally:  python -m radar.main            (uses env vars for keys)
Dry run:      python -m radar.main --dry-run  (prints alerts, sends nothing)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import yaml

from . import bestbuy, history, market, notify, walmart
from .models import StoreResult

ROOT = Path(__file__).resolve().parent.parent
FAIL_ALERT_AFTER = 12  # consecutive failed runs (about an hour at 5-minute checks)


def load_state(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def run(cfg: dict, state: dict | None, env: dict, dry_run: bool = False,
        results: list[StoreResult] | None = None, market_index: dict | None = None,
        now_utc: datetime | None = None, history_dir: Path | None = None
        ) -> tuple[dict, list[tuple[str, str, str]], list[str]]:
    """Return (new_state, messages_to_send, log_lines). `results` can be injected for tests."""
    log: list[str] = []
    if results is None:
        results = [
            bestbuy.check(cfg, env.get("BESTBUY_API_KEY")),
            walmart.check(cfg, {
                "consumer_id": env.get("WALMART_CONSUMER_ID"),
                "key_version": env.get("WALMART_KEY_VERSION"),
                "private_key": env.get("WALMART_PRIVATE_KEY"),
            }),
        ]

    state = state or {}
    first_run = not state.get("initialized")
    any_store_ran = any(r.ok and not r.skipped for r in results)
    prev_in_stock: dict = state.get("in_stock", {})
    ever: dict = state.get("ever_alerted", {})
    failures: dict = state.get("failures", {})
    now_dt = now_utc or datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")

    new_in_stock: dict = {}
    new_offers = []
    messages: list[tuple[str, str, str]] = []
    realert = cfg.get("alerts", {}).get("realert_after_restock", True)

    for r in results:
        if r.skipped:
            log.append(f"{r.store}: skipped ({r.error})")
            continue
        if not r.ok:
            # Keep what we knew, so a flaky run doesn't trigger repeat alerts later.
            for k, v in prev_in_stock.items():
                if k.startswith(f"{r.store}|"):
                    new_in_stock[k] = v
            failures[r.store] = failures.get(r.store, 0) + 1
            log.append(f"{r.store}: FAILED ({r.error}), {failures[r.store]} in a row")
            if failures[r.store] == FAIL_ALERT_AFTER:
                messages.append((f"Radar problem: {r.store}",
                                 f"{r.store} checks have failed for about an hour: {r.error}", ""))
            continue
        if failures.get(r.store, 0) >= FAIL_ALERT_AFTER:
            messages.append((f"Radar back: {r.store}", f"{r.store} checks are working again.", ""))
        failures[r.store] = 0
        log.append(f"{r.store}: {len(r.offers)} offers at or under MSRP")
        for o in r.offers:
            new_in_stock[o.key] = prev_in_stock.get(o.key, now)
            is_new = o.key not in prev_in_stock and (realert or o.key not in ever)
            if is_new:
                new_offers.append(o)
                ever[o.key] = now

    trends = history.Trends(history_dir, now_dt.date()) if history_dir else None
    if market_index and market_index.get("products"):
        for o in new_offers:
            m = market.lookup(market_index, o.name, cfg)
            if m:
                o.market_note = market.describe(m, o.price, trends)

    if first_run and not any_store_ran:
        log.append("No store checked successfully yet; the 'Radar is live' alert waits until one does.")
        messages = [m for m in messages if m[0].startswith("Radar problem")]
    elif first_run:
        if new_offers:
            body = "\n\n".join(notify.describe(o) for o in new_offers[:15])
            more = f"\n\n...and {len(new_offers) - 15} more." if len(new_offers) > 15 else ""
            messages.append((f"Radar is live: {len(new_offers)} items at MSRP right now", body + more, ""))
        else:
            messages.append(("Radar is live", "Nothing in stock at MSRP right now. You'll get a ping when that changes.", ""))
    else:
        messages.extend(notify.build_messages(new_offers))

    # Once a day: MSRP vs market comparison
    mcfg = cfg.get("market", {})
    last_digest = state.get("last_digest", "")
    et = now_dt.astimezone(ZoneInfo("America/New_York"))
    if (mcfg.get("enabled") and mcfg.get("daily_digest") and market_index
            and et.hour >= int(mcfg.get("digest_hour_et", 9)) and last_digest != et.date().isoformat()):
        text = market.digest(market_index, cfg, int(mcfg.get("digest_months", 12)),
                             int(mcfg.get("digest_top", 10)), now_dt, trends)
        if text:
            messages.append(("Daily Pokemon market check", text, ""))
            last_digest = et.date().isoformat()

    if len(ever) > 3000:  # keep the history file small: drop the oldest entries
        ever = dict(sorted(ever.items(), key=lambda kv: kv[1])[-2000:])
    new_state = {"in_stock": new_in_stock, "ever_alerted": ever, "failures": failures,
                 "initialized": bool(state.get("initialized") or any_store_ran), "last_run": now,
                 "last_digest": last_digest}
    return new_state, messages, log


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--state", default=str(ROOT / "state" / "state.json"))
    args = ap.parse_args()

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    state_path = Path(args.state)
    env = dict(os.environ)

    market_index = None
    if cfg.get("market", {}).get("enabled"):
        market_index = market.refresh(state_path.parent / "market.json",
                                      float(cfg["market"].get("sets_lookback_years", 2.5)))
        print(f"Market data: {len(market_index.get('products', []))} sealed products "
              f"(TCGplayer via TCGCSV, updated {market_index.get('source_updated', '?')})"
              + (f" ERROR: {market_index['error']}" if market_index.get("error") else ""))

    new_state, messages, log = run(cfg, load_state(state_path), env, args.dry_run,
                                   market_index=market_index, history_dir=ROOT / "history" / "sealed")
    for line in log:
        print(line)

    for title, body, click in messages:
        print(f"\n--- ALERT: {title}\n{body}")
        if args.dry_run:
            continue
        actions = [("view", "Open product", click)] if click else None
        errs = notify.send(title, body, click, env.get("NTFY_TOPIC"),
                           env.get("NTFY_SERVER") or "https://ntfy.sh", env.get("DISCORD_WEBHOOK_URL"),
                           priority="high", actions=actions)
        for e in errs:
            print(f"alert send error: {e}", file=sys.stderr)
    if messages and not (env.get("NTFY_TOPIC") or env.get("DISCORD_WEBHOOK_URL")):
        print("No NTFY_TOPIC or DISCORD_WEBHOOK_URL secret set, so alerts only appear in this log.")

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(new_state, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
