"""Live intel from the old Sources directory, stored in docs/data/intel.json.

Each source is fetched on its own. A Cloudflare block or timeout is recorded and
the rest of the job keeps going.

python -m radar.intel
"""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; pokemon-restock-radar/1.4; +https://sparan54-sketch.github.io/pokemon-restock-radar/)"
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
RESTOCK_RE = re.compile(
    r"(Pokemon TCG: [^·]{6,90}?)\s+"
    r"(Amazon|Target|Walmart|Best Buy|Pokemon Center|Sam's Club|Costco|GameStop)\s+·\s+"
    r"\$([0-9]+(?:\.[0-9]{2})?)\s+·\s+"
    r"([A-Z][a-z]{2} \d{1,2}, \d{4})"
)
SEALED_RE = re.compile(
    r"elite trainer|booster box|booster display|booster bundle|ultra[- ]premium|collection box",
    re.I)
DISCORD_INVITES = (
    ("pkmnalerts", "Pokémon Restocks and Alerts"),
    ("pkmntcgdeals", "PKMNTCGDeals Discord"),
    ("pokemonrestocks", "PokePings"),
)
# Servers for buying, selling and trading between collectors: (invite code, what to know before joining).
# Keep the invite in the static list in docs/index.html too.
DISCORD_TRADE_INVITES = (
    ("lowpopping", "The biggest of these."),
    ("pkmntcgtrades", "Reddit's trading group. Tracks each person's completed trades."),
    ("fastbreakcards", "Also has free restock alerts."),
    ("pokemon-card-community-780218725705056257", "Also has a free restock bot."),
    ("pokexchange-tcg-marketplace-1242348592547496046", "Based in the Pacific Northwest. Needs a verified phone."),
)
CM_PRODUCTS = "https://downloads.s3.cardmarket.com/productCatalog/productList/products_nonsingles_6.json"
CM_PRICES = "https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_6.json"


def _plain(text: str) -> str:
    text = html.unescape(re.sub(r"(?is)<script.*?>.*?</script>", " ", text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _money(text: str) -> float | None:
    hit = re.search(r"([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", text or "")
    if not hit:
        return None
    try:
        return float(hit.group(1).replace(",", ""))
    except ValueError:
        return None


def _iso_date(text: str) -> str:
    hit = re.search(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", text or "")
    if not hit:
        return ""
    month = MONTHS.get(hit.group(1).lower())
    if not month:
        return ""
    return f"{int(hit.group(3)):04d}-{month:02d}-{int(hit.group(2)):02d}"


def parse_restockd(html_text: str) -> list[dict]:
    """Public Restockd Pokémon restock rows: product, store, price, date."""
    plain = _plain(html_text)
    out, seen = [], set()
    for item, store, price, date_text in RESTOCK_RE.findall(plain):
        name = " ".join(item.split())
        if re.search(r"\bGO Plus\b", name, re.I):
            continue
        if "TCG" not in name and "Elite Trainer" not in name and "Booster" not in name:
            continue
        key = (name.lower(), store, date_text)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "item": name,
            "store": store,
            "price": float(price),
            "date": _iso_date(date_text),
            "source": "Restockd",
        })
    return out


def parse_pokedata(html_text: str) -> list[dict]:
    """Recent English sealed products and market values from PokéData's public page data."""
    hit = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html_text or "", re.S)
    if not hit:
        return []
    try:
        props = json.loads(hit.group(1)).get("props", {}).get("pageProps", {})
    except json.JSONDecodeError:
        return []
    out = []
    for row in props.get("recentEnglishProducts") or []:
        name = str(row.get("name") or "").strip()
        value = row.get("market_value")
        if not name or value is None:
            continue
        out.append({
            "name": name,
            "market": round(float(value), 2),
            "type": row.get("type") or "",
            "released": str(row.get("release_date") or "")[:16],
            "source": "PokéData",
        })
    return out


def _pc_image(block: str) -> str:
    hit = re.search(r'<img[^>]+class="photo"[^>]+src="([^"]+)"', block or "", re.I)
    if not hit:
        hit = re.search(r'<img[^>]+src="(https://storage\.googleapis\.com/images\.pricecharting\.com/[^"]+)"', block or "", re.I)
    url = hit.group(1) if hit else ""
    return re.sub(r"/60\.jpg$", "/240.jpg", url)


def parse_pricecharting(html_text: str, set_name: str = "") -> list[dict]:
    """Ungraded and PSA 10 prices from a public PriceCharting set page."""
    out = []
    for block in re.findall(r'<tr id="product-\d+"[\s\S]*?</tr>', html_text or ""):
        title = re.search(r'<td class="title"[^>]*>\s*<a[^>]*>(.*?)</a>', block, re.S)
        if not title:
            continue
        name = _plain(title.group(1))
        ungraded = _money(_plain(re.search(r'used_price[\s\S]*?</td>', block).group(0))) if re.search(r'used_price[\s\S]*?</td>', block) else None
        psa10 = _money(_plain(re.search(r'new_price[\s\S]*?</td>', block).group(0))) if re.search(r'new_price[\s\S]*?</td>', block) else None
        if name and ungraded:
            row = {
                "name": name,
                "set": set_name,
                "ungraded": ungraded,
                "psa10": psa10,
                "source": "PriceCharting",
            }
            image = _pc_image(block)
            if image:
                row["image"] = image
            out.append(row)
    out.sort(key=lambda r: r["ungraded"], reverse=True)
    return out[:8]


def _norm(text: str) -> str:
    text = html.unescape(text or "").lower().replace("pokémon", "pokemon")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _type_tokens(ptype: str) -> list[str]:
    clean = _norm(re.sub(r"\(.*?\)", " ", ptype or ""))
    tokens = [clean] if clean else []
    if "booster box" in clean:
        tokens.extend(["booster box", "booster display"])
    if "elite trainer box" in clean:
        tokens.append("elite trainer box")
    if "ultra premium" in clean:
        tokens.extend(["ultra premium collection", "ultra premium"])
    return list(dict.fromkeys(t for t in tokens if t))


def _sealed_image(name: str, market_rows: list[dict]) -> str:
    needle = _norm(name)
    best, score = "", 0
    for row in market_rows:
        image = row.get("image") or ""
        if not image:
            continue
        set_n = _norm(row.get("set") or "")
        if not set_n or set_n not in needle:
            continue
        type_hit = next((tok for tok in _type_tokens(row.get("type") or "") if tok in needle), "")
        if not type_hit:
            continue
        hit = len(set_n) + len(type_hit)
        if hit > score:
            best, score = image, hit
    return best


def _card_image(name: str, set_name: str, card_rows: list[dict]) -> str:
    needle = _norm(name)
    set_n = _norm(set_name)
    num_hit = re.search(r"#\s*([a-z0-9]+)", name or "", re.I)
    number = (num_hit.group(1) if num_hit else "").lower()
    for row in card_rows:
        image = row.get("image") or ""
        if not image:
            continue
        if set_n and _norm(row.get("set") or "") != set_n:
            continue
        row_num = str(row.get("number") or "").lower()
        row_name = _norm(row.get("name") or "")
        if number and row_num == number and (not row_name or row_name in needle or needle in row_name):
            return image
        if row_name and row_name in needle:
            return image
    return ""


def attach_images(data: dict, market_rows: list[dict] | None = None,
                  card_rows: list[dict] | None = None) -> dict:
    """Fill missing intel thumbnails from sealed market rows and chase-card art."""
    market_rows = market_rows or []
    card_rows = card_rows or []
    for row in data.get("restocks") or []:
        row["image"] = row.get("image") or _sealed_image(row.get("item") or "", market_rows)
    for row in data.get("pokedata") or []:
        row["image"] = row.get("image") or _sealed_image(row.get("name") or "", market_rows)
    for row in data.get("cardmarket") or []:
        row["image"] = row.get("image") or _sealed_image(row.get("name") or "", market_rows)
    for row in data.get("pricecharting") or []:
        if row.get("image"):
            continue
        row["image"] = (
            _card_image(row.get("name") or "", row.get("set") or "", card_rows)
            or _sealed_image(f"{row.get('set') or ''} {row.get('name') or ''}", market_rows)
        )
    return data


def _local_rows(path: Path, key: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if key == "cards":
        rows = []
        for block in payload.get("chase") or []:
            rows.extend(block.get("cards") or [])
        rows.extend(payload.get("risers") or [])
        rows.extend(payload.get("fallers") or [])
        return rows
    return payload.get(key) or []


def join_cardmarket(products: list[dict], prices: list[dict], since: str = "2025-01-01") -> list[dict]:
    """Recent sealed Pokémon products with Cardmarket euro trend prices."""
    pmap = {p.get("idProduct"): p for p in prices}
    out = []
    for product in products:
        name = str(product.get("name") or "")
        added = str(product.get("dateAdded") or "")[:10]
        if added and added < since:
            continue
        low_name = name.lower()
        if "case" in low_name or not SEALED_RE.search(name):
            continue
        if "display" in low_name and "booster display" not in low_name and "booster box" not in low_name:
            continue
        row = pmap.get(product.get("idProduct")) or {}
        trend = row.get("trend")
        if not trend:
            continue
        out.append({
            "name": name,
            "trend": round(float(trend), 2),
            "low": None if row.get("low") in (None, "") else round(float(row["low"]), 2),
            "avg7": None if row.get("avg7") in (None, "") else round(float(row["avg7"]), 2),
            "avg30": None if row.get("avg30") in (None, "") else round(float(row["avg30"]), 2),
            "added": added,
            "currency": "EUR",
            "source": "Cardmarket",
        })
    out.sort(key=lambda r: r["trend"], reverse=True)
    return out[:12]


def parse_discord(payload: dict, code: str, kind: str = "restock", note: str = "") -> dict:
    guild = payload.get("guild") or {}
    return {
        "code": code,
        "kind": kind,
        "note": note,
        "name": guild.get("name") or code,
        "members": payload.get("approximate_member_count"),
        "online": payload.get("approximate_presence_count"),
        "source": "Discord",
    }


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    s.headers["Accept-Encoding"] = "gzip, deflate"
    return s


def build(fetch=None, sets: list[str] | None = None) -> dict:
    session = None if fetch else _session()

    def get(url, as_json=False):
        if fetch:
            raw = fetch(url)
            return raw
        r = session.get(url, timeout=40)
        r.raise_for_status()
        return r.json() if as_json else r.text

    errors, sources = [], []
    restocks, pokedata, pricecharting, cardmarket, discord = [], [], [], [], []

    def run(name, fn):
        try:
            value = fn()
            sources.append({"name": name, "ok": True})
            return value
        except Exception as exc:  # noqa: BLE001 - one blocked source must not stop the rest
            errors.append(f"{name}: {exc}")
            sources.append({"name": name, "ok": False, "error": str(exc)})
            return None

    restocks = run("Restockd", lambda: parse_restockd(get("https://restockd.app/brands/pokemon"))) or []
    pokedata = run("PokéData", lambda: parse_pokedata(get("https://www.pokedata.io"))) or []

    set_names = sets
    if set_names is None:
        market_path = ROOT / "docs" / "data" / "market.json"
        set_names = []
        if market_path.exists():
            try:
                rows = json.loads(market_path.read_text()).get("rows") or []
                set_names = list(dict.fromkeys(r.get("set") for r in rows if r.get("set")))[:4]
            except (OSError, json.JSONDecodeError):
                set_names = []
        if not set_names:
            set_names = ["Delta Reign", "Prismatic Evolutions"]

    def load_pricecharting():
        rows = []
        for set_name in set_names:
            url = f"https://www.pricecharting.com/console/pokemon-{_slug(set_name)}"
            rows.extend(parse_pricecharting(get(url), set_name))
        return rows[:16]

    pricecharting = run("PriceCharting", load_pricecharting) or []

    def load_cardmarket():
        products = get(CM_PRODUCTS, as_json=True)
        prices = get(CM_PRICES, as_json=True)
        if isinstance(products, str):
            products = json.loads(products)
        if isinstance(prices, str):
            prices = json.loads(prices)
        return join_cardmarket(products.get("products") or [], prices.get("priceGuides") or [])

    cardmarket = run("Cardmarket", load_cardmarket) or []

    def load_discord():
        rows, dead = [], []
        wanted = [(code, "restock", "") for code, _label in DISCORD_INVITES]
        wanted += [(code, "trade", note) for code, note in DISCORD_TRADE_INVITES]
        for code, kind, note in wanted:
            try:
                payload = get(f"https://discord.com/api/v10/invites/{code}?with_counts=true", as_json=True)
                if isinstance(payload, str):
                    payload = json.loads(payload)
                rows.append(parse_discord(payload, code, kind, note))
            except Exception as exc:  # noqa: BLE001 - an expired invite must not hide the servers that still work
                dead.append(f"{code} ({exc})")
        if not rows:
            raise RuntimeError("no invite answered: " + "; ".join(dead))
        errors.extend(f"Discord invite {d}" for d in dead)
        return rows

    discord = run("Discord", load_discord) or []

    # Record directory sources that cannot be mirrored automatically from CI.
    for name, note in (
        ("TrackaLacker site", "Homepage is Cloudflare-blocked; public Google News hits are stored in news.json"),
        ("130point", "Cloudflare challenge; no public RSS or JSON"),
        ("GemRate", "Cloudflare challenge; pop-report pages are indexed via Google News when available"),
        ("Card Ladder", "Cloudflare challenge; no public feed"),
        ("Collectr", "Marketing site only; portfolio data needs a login"),
        ("Alt", "JavaScript app shell; research pages need a signed-in session"),
        ("SNKRDUNK", "Campaign page has no public price JSON"),
        ("PokeNotify", "Public site is an app download page; live alerts stay in the app"),
        ("Pokémon Center", "Automated fetches are blocked; restocks still arrive through the deals feed"),
        ("Reddit JSON", "Direct Reddit JSON/RSS is blocked; Google News RSS still supplies post titles"),
    ):
        sources.append({"name": name, "ok": False, "note": note})

    data = {
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "restocks": restocks,
        "pokedata": pokedata,
        "pricecharting": pricecharting,
        "cardmarket": cardmarket,
        "discord": discord,
        "sources": sources,
        "errors": errors,
    }
    return attach_images(
        data,
        _local_rows(ROOT / "docs" / "data" / "market.json", "rows"),
        _local_rows(ROOT / "docs" / "data" / "cards.json", "cards"),
    )


def write(data: dict, path: Path | None = None) -> Path:
    path = path or (ROOT / "docs" / "data" / "intel.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    return path


def main() -> int:
    data = build()
    write(data)
    print(f"Wrote docs/data/intel.json: {len(data['restocks'])} restocks, "
          f"{len(data['cardmarket'])} Cardmarket rows, {len(data['pricecharting'])} PriceCharting cards, "
          f"{len(data['errors'])} source errors")
    for err in data["errors"]:
        print(f"intel error: {err}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
