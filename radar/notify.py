"""Send alerts to the ntfy phone app and/or a Discord channel."""
from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import requests

from .models import Offer

MAX_SINGLE = 5  # more new offers than this in one run are sent as one combined alert


def describe(o: Offer) -> str:
    if o.channel == "in-store":
        where = f"In store: {o.location}" + (" - LOW STOCK" if o.low_stock else "")
    elif o.channel == "preorder":
        where = "Preorder online"
    else:
        where = "Online"
    msrp = f" (MSRP ${o.msrp:.2f})" if o.msrp else " (MSRP not on list, check)"
    market = f"\n{o.market_note}" if o.market_note else ""
    return f"{o.store}: {o.name}\n${o.price:.2f}{msrp}{market}\n{where}\n{o.url}"


def build_messages(offers: list[Offer]) -> list[tuple[str, str, str]]:
    """Return (title, body, click_url) tuples."""
    if not offers:
        return []
    if len(offers) <= MAX_SINGLE:
        out = []
        for o in offers:
            label = {"in-store": "Wild restock nearby!", "preorder": "Preorder unlocked!"}.get(o.channel, "Wild restock online!")
            out.append((f"{label} {o.store}", describe(o), o.url))
        return out
    body = "\n\n".join(describe(o) for o in offers[:25])
    if len(offers) > 25:
        body += f"\n\n...and {len(offers) - 25} more. See the Actions log."
    return [(f"{len(offers)} wild restocks appeared! All at MSRP", body, offers[0].url)]


def _parse_hhmm(value: str) -> time:
    hour, minute = (value or "00:00").split(":")[:2]
    return time(int(hour), int(minute))


def in_quiet_hours(cfg: dict, env: dict, now: datetime | None = None) -> bool:
    """True when optional quiet hours are enabled and `now` falls inside them."""
    q = (cfg.get("alerts") or {}).get("quiet_hours") or {}
    env_on = str(env.get("QUIET_HOURS", "")).strip().lower() in {"1", "true", "yes", "on"}
    if not q.get("enabled") and not env_on:
        return False
    tz = ZoneInfo(env.get("QUIET_HOURS_TZ") or q.get("tz") or "America/New_York")
    start = _parse_hhmm(env.get("QUIET_HOURS_START") or q.get("start") or "22:00")
    end = _parse_hhmm(env.get("QUIET_HOURS_END") or q.get("end") or "07:00")
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(tz).time()
    if start <= end:
        return start <= local < end
    return local >= start or local < end


def group_deal_stories(items: list[dict]) -> list[dict]:
    """Keep one story when several outlets posted the same deal."""
    from .news import similar_title
    grouped: list[dict] = []
    for it in items:
        if any(similar_title(it.get("title", ""), g.get("title", "")) for g in grouped):
            continue
        grouped.append(it)
    return grouped


def send(title: str, body: str, click: str, ntfy_topic: str | None, ntfy_server: str,
         discord_url: str | None, priority: str = "high",
         actions: list[tuple[str, str, str]] | None = None) -> list[str]:
    errors = []
    if ntfy_topic:
        try:
            # Header values must be latin-1; keep the title plain.
            headers = {"Title": title.encode("latin-1", "ignore").decode("latin-1"),
                       "Priority": priority, "Tags": "zap,dart"}
            if click:
                headers["Click"] = click
            if actions:
                headers["Actions"] = "; ".join(f"{kind}, {label}, {url}" for kind, label, url in actions)
            elif click:
                headers["Actions"] = f"view, Open product, {click}"
            r = requests.post(f"{ntfy_server.rstrip('/')}/{ntfy_topic}",
                              data=body.encode("utf-8"), headers=headers, timeout=15)
            if r.status_code >= 300:
                errors.append(f"ntfy HTTP {r.status_code}")
        except requests.RequestException as exc:
            errors.append(f"ntfy: {exc}")
    if discord_url:
        try:
            r = requests.post(discord_url, json={"content": f"**{title}**\n{body}"[:1990]}, timeout=15)
            if r.status_code >= 300:
                errors.append(f"Discord HTTP {r.status_code}")
        except requests.RequestException as exc:
            errors.append(f"Discord: {exc}")
    return errors
