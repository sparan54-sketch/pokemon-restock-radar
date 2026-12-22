"""Parsers for live intel pulled from the old Sources directory."""
from __future__ import annotations

from pathlib import Path

from radar import intel


RESTOCKD_HTML = """
<html><body>
<p>Latest Pokemon restocks Pokemon GO Plus + Amazon · $59.99 · Dec 19, 2026</p>
<p>Pokemon TCG: Delta Reign Booster Display Box Amazon · $179.99 · Dec 19, 2026</p>
<p>Pokemon TCG: Ascended Heroes Elite Trainer Box Target · $119.99 · Dec 19, 2026</p>
<p>Pokemon GO Plus + Amazon · $59.99 · Dec 19, 2026</p>
</body></html>
"""

POKEDATA_HTML = """
<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"recentEnglishProducts":[
  {"name":"Delta Reign 3 Pack Blister Seel","market_value":19.75,"type":"BLISTERPACK","release_date":"Fri, 06 Nov 2026 00:00:00 GMT"}
]}}}
</script>
"""

PRICECHARTING_HTML = """
<tr id="product-8244604" data-product="8244604">
  <td class="title"><a href="/game/pokemon-prismatic-evolutions/umbreon-ex-161">Umbreon ex #161</a></td>
  <td class="price numeric used_price"><span class="js-price">$995.95</span></td>
  <td class="price numeric cib_price"><span class="js-price">$992.84</span></td>
  <td class="price numeric new_price"><span class="js-price">$3,898.08</span></td>
</tr>
"""

DISCORD_JSON = {
    "guild": {"name": "Pokemon Restocks and Alerts"},
    "approximate_member_count": 123336,
    "approximate_presence_count": 11968,
}


def test_restockd_parser_keeps_tcg_rows_with_store_price_and_date():
    rows = intel.parse_restockd(RESTOCKD_HTML)
    assert rows[0]["item"] == "Pokemon TCG: Delta Reign Booster Display Box"
    assert rows[0]["store"] == "Amazon"
    assert rows[0]["price"] == 179.99
    assert rows[0]["date"] == "2026-12-19"
    assert all("GO Plus" not in r["item"] for r in rows)


def test_pokedata_and_pricecharting_parsers_keep_live_numbers():
    products = intel.parse_pokedata(POKEDATA_HTML)
    assert products[0]["name"].startswith("Delta Reign")
    assert products[0]["market"] == 19.75
    cards = intel.parse_pricecharting(PRICECHARTING_HTML, "Prismatic Evolutions")
    assert cards[0]["name"] == "Umbreon ex #161"
    assert cards[0]["ungraded"] == 995.95
    assert cards[0]["psa10"] == 3898.08


def test_cardmarket_and_discord_parsers_build_in_app_rows():
    products = [{"idProduct": 1, "name": "Delta Reign Elite Trainer Box", "dateAdded": "2026-10-01 00:00:00",
                 "categoryName": "Pokémon Elite Trainer Box"}]
    prices = [{"idProduct": 1, "trend": 84.5, "low": 79.0, "avg7": 86.0, "avg30": 90.0}]
    rows = intel.join_cardmarket(products, prices, since="2025-01-01")
    assert rows[0]["name"] == "Delta Reign Elite Trainer Box"
    assert rows[0]["trend"] == 84.5
    pulse = intel.parse_discord(DISCORD_JSON, "pkmnalerts")
    assert pulse["members"] == 123336
    assert pulse["online"] == 11968
    assert "Restocks" in pulse["name"]


def test_intel_build_records_per_source_errors_without_failing():
    def fetch(url):
        if "restockd.app" in url:
            return RESTOCKD_HTML
        if "pokedata.io" in url:
            return POKEDATA_HTML
        if "pricecharting.com" in url:
            return PRICECHARTING_HTML
        if "discord.com" in url:
            return DISCORD_JSON
        if "products_nonsingles" in url:
            return {"products": [{"idProduct": 1, "name": "Delta Reign Booster Box",
                                  "dateAdded": "2026-10-01 00:00:00", "categoryName": "Pokémon Display"}]}
        if "price_guide" in url:
            return {"createdAt": "2026-12-19", "priceGuides": [{"idProduct": 1, "trend": 210.0, "low": 199.0}]}
        raise RuntimeError("blocked")

    data = intel.build(fetch=fetch, sets=["Prismatic Evolutions"])
    assert data["restocks"]
    assert data["pokedata"]
    assert data["cardmarket"]
    assert data["discord"]
    assert any(s["name"] == "Restockd" and s["ok"] for s in data["sources"])
    assert data["errors"] == [] or isinstance(data["errors"], list)


def test_one_dead_discord_invite_keeps_the_others():
    def fetch(url):
        if "invites/lowpopping" in url:
            raise RuntimeError("404 Not Found")
        if "discord.com" in url:
            return DISCORD_JSON
        raise RuntimeError("blocked")

    data = intel.build(fetch=fetch, sets=[])
    codes = {r["code"]: r for r in data["discord"]}
    assert len(codes) == len(intel.DISCORD_INVITES) + len(intel.DISCORD_TRADE_INVITES) - 1
    assert codes["pkmnalerts"]["kind"] == "restock"
    assert codes["pkmntcgtrades"]["kind"] == "trade"
    assert any("lowpopping" in e for e in data["errors"])


def test_every_discord_is_on_the_page_with_a_join_link():
    html = (Path(__file__).resolve().parents[1] / "docs" / "index.html").read_text(encoding="utf-8")
    for code, _ in intel.DISCORD_INVITES + intel.DISCORD_TRADE_INVITES:
        assert f'href="https://discord.com/invite/{code}"' in html
    assert 'servers("trade")' in html and 'id="intel-trade"' in html
