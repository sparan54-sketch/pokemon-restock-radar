"""Verified upcoming-drop details shown inline on the radar page.

Calendar parsers only know a name, date, and retailer. This catalog fills in
contents, MSRP, where to buy, and artwork so the page never sends people
elsewhere just to read facts we already have. Unknown products get a plain
"Official contents & MSRP not announced yet" line instead of a pointer.
"""
from __future__ import annotations

import re

UNANNOUNCED = "Official contents & MSRP not announced yet"
POINTER_RE = re.compile(
    r"listed on|calendar says|release calendar|via pikawiz|\bsays\b.+\b(january|february|march|april|may|june|"
    r"july|august|september|october|november|december|\d)|check .+ for|see .+ for",
    re.I,
)
SPRITE = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/{id}.png"

# More specific keys first so "Flowing Fists prerelease" does not match the set.
CATALOG: list[dict] = [
    {
        "keys": ("flowingfistsprerelease", "flowingfistsprereleaseeventsbegin"),
        "item": "Flowing Fists prerelease events begin",
        "where": "Participating Play! Pokémon stores",
        "price": "Build & Battle Box $21.99",
        "contents": (
            "Prerelease events start January 23. Each Build & Battle Box has a 40-card "
            "ready-to-play deck, 4 Flowing Fists booster packs, and 1 of 4 foil promo cards. "
            "Stamped prerelease promos come from attending an event."
        ),
        "note": "Retail launch is Saturday, February 6. The set hits Pokémon TCG Live on February 4.",
        "image": SPRITE.format(id=448),
    },
    {
        "keys": ("prizepackseries10", "prizepackseriesten", "playpokemonprizepackseriesten"),
        "item": "Prize Pack Series 10",
        "where": "Participating Play! Pokémon stores, handed out at League events",
        "price": "Free event prize, not sold at retail",
        "contents": (
            "Each pack has 6 cards, one of them holo, from an 85-card pool covering Mega Evolution "
            "through Pitch Black. Every card has the Play! Pokémon stamp. Revealed cards include "
            "Mega Darkrai ex, Mega Greninja ex, Alakazam, and tournament staples."
        ),
        "note": "Distribution varies by store; busier Leagues get more packs.",
        "image": (
            "https://mcdn.pokemon.com/pokemon-prod/image/upload/c_limit,w_1920/f_auto/v1/live/"
            "pcom-cms/static-assets/cms3/us/img/play-pokemon/tiles/2027/tcg/prize-packs/10/"
            "play-pokemon-169-en.png"
        ),
    },
    {
        "keys": ("valentinesbox", "pokemonvalentinesbox"),
        "item": "Valentine's Box",
        "where": "Stores that sell Pokémon TCG products",
        "price": "$14.99",
        "contents": (
            "20 three-card Collect & Share booster packs (60 cards), 2 sheets of To/From labels, "
            "3 sheets of decorating stickers, and an inner box that becomes a Valentine mailbox. "
            "Packaging art features Pikachu, Jigglypuff, Sylveon, and Luvdisc. The card list is "
            "not announced yet."
        ),
        "note": "Official US launch is January 15. An earlier January 27 listing is outdated.",
        "image": (
            "https://www.pokemon.com/static-assets/content-assets/cms2/img/trading-card-game/"
            "series/incrementals/2027/valentines-box/valentines-box-169-en.png"
        ),
    },
    {
        "keys": ("pokemonday2027collection", "pokemondaycollection"),
        "item": "Pokémon Day 2027 Collection",
        "where": "Stores that sell Pokémon TCG products",
        "price": "$14.99",
        "contents": (
            "1 foil Pikachu promo with a 2027 Pokémon Day stamp, 1 Pokémon coin, 3 Pokémon TCG "
            "booster packs, and a Pokémon TCG Live code card. Pack expansions can vary."
        ),
        "note": "Ships about four weeks before Pokémon Day on February 27.",
        "image": (
            "https://www.pokemon.com/static-assets/content-assets/cms2/img/trading-card-game/"
            "series/incrementals/2027/pokemon-day-2027-collection/pokemon-day-2027-collection-169-en.png"
        ),
    },
    {
        "keys": ("flowingfists", "megaevolutionflowingfists", "megaevolutionflowingfistsset"),
        "item": "Mega Evolution: Flowing Fists",
        "where": "All retailers on the Saturday launch, plus Pokémon Center",
        "price": (
            "ETB $49.99, Booster Bundle $26.94, Booster Box $161.64, Pokémon Center ETB $59.99, "
            "Build & Battle Box $21.99, 3-pack blister $13.99, pack $4.49"
        ),
        "contents": (
            "Seventh Mega Evolution expansion, over 110 cards, headlined by Mega Lucario Z ex, "
            "with Mega Garchomp Z, Mega Absol Z, and Mega Glimmora. ETB: 9 packs, full-art Riolu "
            "promo, 65 sleeves, Energy, dice, coin, and collector box. Pokémon Center ETB: 11 packs "
            "and 2 Riolu promos, one stamped. Bundle: 6 packs. Display: 36 packs."
        ),
        "note": "Official retail date is Saturday, February 6. Some store listings still show Friday, February 5.",
        "image": "https://primary.jwwb.nl/public/h/t/i/temp-zjpebgcobmaxydcmrfwb/me07-169-en-high.jpg",
    },
    {
        "keys": (
            "megarayquazaexpremiumtournamentcollection",
            "megarayquazaexpremiumtournament",
            "megarayquazaex",
        ),
        "item": "Mega Rayquaza ex Premium Tournament Collection",
        "where": "Stores that sell Pokémon TCG products",
        "price": "$49.99",
        "contents": (
            "1 foil Mega Rayquaza ex promo, 3 foil Trainer promos (Zinnia's Trust, Adventure Lantern, "
            "Mega Rayquaza Cap), 2 cards that form Legendary Summit Stadium, 65 Dragon Shield sleeves, "
            "a Dragon Shield deck box, 1 plastic coin, 8 booster packs, and a Pokémon TCG Live code card."
        ),
        "note": "",
        "image": (
            "https://www.pokemon.com/static-assets/content-assets/cms2/img/trading-card-game/"
            "series/incrementals/2026/mega-rayquaza-ex-premium-tournament-collection/"
            "mega-rayquaza-ex-premium-tournament-collection-169-en.png"
        ),
    },
    {
        "keys": ("megaxmegaparade", "megamegaparade"),
        "item": "MEGA x MEGA Parade (Japan only)",
        "where": "Japan only; import if you want it before any English version",
        "price": UNANNOUNCED,
        "contents": (
            "Japan High Class Pack starring Mega Raichu X and Mega Raichu Y. Four Mega Attack Rares "
            "have been shown: Mega Greninja ex, Mega Zygarde ex, Mega Darkrai ex, and Mega Rayquaza ex. "
            "The main set is 165 cards, with secret rares numbered above that. Official box lineup "
            "and English release are not announced yet."
        ),
        "note": "Japan-only import. No English date announced.",
        "image": SPRITE.format(id=26),
    },
    {
        "keys": ("megaattackspecialset",),
        "item": "MEGA Attack Special Set (Japan only)",
        "where": "Japan only",
        "price": UNANNOUNCED,
        "contents": UNANNOUNCED,
        "note": "Japan boxed product. Promo cards and pack count have not been officially published.",
        "image": SPRITE.format(id=384),
    },
    {
        "keys": (
            "pokemonexseriesmagmaheartbeatauroraripplesandlightningimpactjapan",
            "magmaheartbeat",
            "auroraripples",
            "lightningimpact",
            "pokemonexseries",
        ),
        "item": "Pokémon ex★ series: Magma Heartbeat, Aurora Ripples and Lightning Impact (Japan)",
        "where": "Japan; English versions usually follow months later",
        "price": UNANNOUNCED,
        "contents": (
            "First triple launch of the Pokémon ex★ series, starring Entei (Magma Heartbeat), "
            "Suicune (Aurora Ripples), and Raikou (Lightning Impact). Each main set is reported at "
            "66 cards before secret rares. Six 60-card Battle Start Decks (Decidueye, Blaziken, "
            "Dondozo, Dedenne, Alcremie, Lucario) release the same day. The ex★ mechanic itself "
            "has not been explained yet."
        ),
        "note": "Japan launch. English combined-set timing is not announced.",
        "image": SPRITE.format(id=244),
    },
]

EXTRA_EVENTS = [
    {
        "item": "Flowing Fists prerelease events begin",
        "date": "2027-01-23",
        "kind": "release",
        "region": "international",
        "source": "Play! Pokémon",
        "where": "Participating Play! Pokémon stores",
    },
]


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower().replace("★", "").replace("é", "e"))


def lookup(name: str) -> dict | None:
    key = norm(name)
    if not key:
        return None
    best, best_len = None, 0
    for row in CATALOG:
        for token in row["keys"]:
            if key == token or (len(token) >= 10 and token in key):
                if len(token) > best_len:
                    best, best_len = row, len(token)
    return best


def _clean_note(note: str) -> str:
    text = " ".join((note or "").split())
    if not text or POINTER_RE.search(text):
        return ""
    return text


def enrich(row: dict) -> dict:
    """Attach inline product details to a calendar or report drop."""
    out = dict(row)
    hit = lookup(out.get("item") or "")
    if hit:
        if hit.get("where"):
            out["where"] = hit["where"]
        if hit.get("price"):
            out["price"] = hit["price"]
        if hit.get("contents"):
            out["contents"] = hit["contents"]
        if hit.get("image"):
            out["image"] = hit["image"]
        note = hit.get("note") or ""
        existing = _clean_note(out.get("note") or "")
        out["note"] = note or existing
        return out
    out["note"] = _clean_note(out.get("note") or "")
    if not out.get("contents") and not out.get("price"):
        out["contents"] = UNANNOUNCED
        out["price"] = out.get("price") or ""
        if not out["note"]:
            out["note"] = UNANNOUNCED
    return out


def enrich_all(rows: list[dict]) -> list[dict]:
    return [enrich(r) for r in rows]


def extra_events() -> list[dict]:
    return [enrich(dict(row)) for row in EXTRA_EVENTS]


def report_drop(item: str, date: str, **extra) -> dict:
    row = {"item": item, "date": date, "where": extra.get("where") or "Retail",
           "price": extra.get("price") or "", "note": extra.get("note") or ""}
    return enrich(row)
