"""eBay asking prices: token, filtering, summary, fallback to yesterday's values."""
import json
from pathlib import Path

import requests

from radar import ebay, site

ROW = {"set": "Prismatic Evolutions", "type": "Elite Trainer Box", "msrp": 59.99}


def item(title, price, ship=None):
    it = {"title": title, "price": {"value": str(price), "currency": "USD"}}
    if ship is not None:
        it["shippingOptions"] = [{"shippingCost": {"value": str(ship), "currency": "USD"}}]
    return it


ITEMS = [
    item("Pokemon Prismatic Evolutions Elite Trainer Box Sealed", 120, 10),
    item("Pokemon Prismatic Evolutions Elite Trainer Box NEW", 130),
    item("Prismatic Evolutions Elite Trainer Box ETB Factory Sealed", 140, 5),
    item("Prismatic Evolutions Elite Trainer Box EMPTY no cards", 35),
    item("Lot of 2 Prismatic Evolutions Elite Trainer Box", 280),
    item("Prismatic Evolutions Booster Bundle", 70),
    item("Japanese Prismatic Evolutions Elite Trainer Box", 90),
]


class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class FakeSession:
    def __init__(self, items=ITEMS, fail_search=False):
        self.items, self.fail_search, self.calls = items, fail_search, []

    def post(self, url, headers=None, data=None, timeout=None):
        self.calls.append(("post", url, headers, data))
        assert headers["Authorization"].startswith("Basic ")
        assert data["grant_type"] == "client_credentials"
        return FakeResp({"access_token": "tok"})

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("get", url, params, headers))
        if self.fail_search:
            raise requests.ConnectionError("down")
        assert headers["Authorization"] == "Bearer tok"
        return FakeResp({"itemSummaries": self.items})


KEYS = {"EBAY_CLIENT_ID": "id", "EBAY_CLIENT_SECRET": "secret"}


def test_summary_keeps_only_single_sealed_matches_and_adds_shipping():
    s = ebay.summarize(ITEMS, ROW)
    assert s["listings"] == 3
    assert s["low"] == 130.0
    assert s["median"] == 130.0  # 130, 130, 145
    assert "LH_BIN=1" in s["url"] and "LH_ItemCondition=1000" in s["url"]


def test_too_few_listings_gives_nothing():
    assert ebay.summarize(ITEMS[:2], ROW) is None


def test_search_asks_for_new_us_buy_it_now_above_half_store_price():
    sess = FakeSession()
    ebay.search(ROW, "tok", sess)
    params = sess.calls[-1][2]
    assert "buyingOptions:{FIXED_PRICE}" in params["filter"]
    assert "conditionIds:{1000}" in params["filter"]
    assert "itemLocationCountry:US" in params["filter"]
    assert "price:[30.00]" in params["filter"]


def test_enrich_without_keys_does_nothing():
    rows = [dict(ROW)]
    assert ebay.enrich(rows, env={}, session=FakeSession()) == 0
    assert "ebay" not in rows[0]


def test_enrich_with_keys_fills_rows():
    rows = [dict(ROW)]
    assert ebay.enrich(rows, env=KEYS, session=FakeSession(), pause=0) == 1
    assert rows[0]["ebay"]["listings"] == 3


def test_site_keeps_yesterdays_ebay_prices_when_ebay_is_down(tmp_path: Path):
    out = tmp_path / "market.json"
    out.write_text(json.dumps({
        "ebay_as_of": "2026-12-21",
        "rows": [dict(ROW, ebay={"median": 130.0, "low": 120.0, "listings": 9, "url": "u"})],
    }))
    data = {"built_at": "2026-12-22T20:41", "rows": [dict(ROW)]}
    site.add_ebay(data, out, env=KEYS, session=FakeSession(fail_search=True))
    assert data["rows"][0]["ebay"]["median"] == 130.0
    assert data["ebay_as_of"] == "2026-12-21"


def test_site_marks_todays_date_when_ebay_works(tmp_path: Path):
    data = {"built_at": "2026-12-22T20:41", "rows": [dict(ROW)]}
    site.add_ebay(data, tmp_path / "none.json", env=KEYS, session=FakeSession())
    assert data["ebay_as_of"] == "2026-12-22"
    assert data["rows"][0]["ebay"]["url"].startswith("https://www.ebay.com/sch/")


def test_page_shows_ebay_price_as_a_link_and_labels_it_asking():
    html = (Path(__file__).resolve().parent.parent / "docs" / "index.html").read_text()
    assert "function ebayLine" in html and "function ebayCell" in html
    assert 'href="${esc(e.url)}"' in html
    assert "eBay asking" in html
    assert 'colspan="9"' in html


def test_real_title_cases_are_sorted_right():
    bundle = {"set": "Ascended Heroes", "type": "Booster Bundle", "msrp": 29.99}
    etb = {"set": "Delta Reign", "type": "Elite Trainer Box", "msrp": 59.99}
    keep = [
        ("Pokemon TCG Mega Evolution Ascended Heroes Booster Bundle Sealed", bundle),
        ("Pokémon TCG Ascended Heroes Booster Bundle Factory Sealed 6 Booster Packs", bundle),
        ("Pokémon TCG Delta Reign ETB Box English Factory Sealed ME06", etb),
        ("POKEMON ME06 DELTA REIGN ELITE TRAINER BOX NEW SEALED", etb),
    ]
    drop = [
        ("Pokemon TCG Ascended Heroes Booster 25-Bundle Case SEALED ME02.5", bundle),
        ("(LOT OF 10) Pokemon Ascended Heroes Booster Bundle FACTORY SEALED", bundle),
        ("Pokemon TCG Ascended Heroes Booster Bundle X10 New & Sealed", bundle),
        ("Pokémon Ascended Heroes + Prismatic Evolutions Bundle (2- Lot sealed boxes)", bundle),
        ("SEALED CASE! 10x Elite Trainer Box Delta Reign ME06 Pokemon TCG", etb),
        ("Pokemon Delta Reign Elite Trainer Box ETB + Booster Bundle Factory Sealed", etb),
        ("Pokémon TCG Delta Reign Pokémon Center Elite Trainer Box Exclusive Sealed", etb),
        ("Spanish Pokemon TCG: Dominio Delta (Delta Reign) Elite Trainer Box", etb),
    ]
    for title, row in keep:
        assert ebay._title_fits(title, row), title
    for title, row in drop:
        assert not ebay._title_fits(title, row), title


def test_bigger_or_bundled_versions_do_not_count_as_the_product():
    pc = {"set": "30th Celebration", "type": "Premium Collection", "msrp": 59.99}
    upc = {"set": "30th Celebration", "type": "Ultra Premium Collection", "msrp": 179.99}
    mini = {"set": "Ascended Heroes", "type": "Mini Tin", "msrp": 9.99}
    tin = {"set": "Ascended Heroes", "type": "Tin", "msrp": 26.99}
    bb = {"set": "Delta Reign", "type": "Build & Battle", "msrp": 21.99}
    box = {"set": "Pitch Black", "type": "Booster Box (36 packs)", "msrp": 179.64}
    assert ebay._title_fits("Pokemon TCG: 30th Celebration Ditto Premium Collection Sealed", pc)
    assert not ebay._title_fits("Pokemon 30th Celebration Ultra Premium Collection Day Sealed", pc)
    assert not ebay._title_fits("Pokemon 30th Anniversary Celebration UPC Night Sealed Premium Collection", pc)
    assert ebay._title_fits("Pokemon 30th Celebration Ultra Premium Collection Day Sealed", upc)
    assert not ebay._title_fits("Pokemon 30th Celebration Ultra Premium Collection Day + Night SEALED", upc)
    assert not ebay._title_fits("Pokemon 30th Celebration Ultra Premium Collection Day and Night Bundle", upc)
    assert ebay._title_fits("Pokemon ME2.5 Ascended Heroes Mini Tin x1 - Factory Sealed", mini)
    assert not ebay._title_fits("Pokemon TCG Ascended Heroes 5 Pack Mini Tin Collection Costco Factory Sealed", mini)
    assert not ebay._title_fits("Pokemon Ascended Heroes Mini Tin Display Box Sealed - 10 Mini Tins", mini)
    assert not ebay._title_fits("Pokemon Ascended Heroes Mini Tin Sealed", tin)
    assert not ebay._title_fits("Pokemon Delta Reign Build & Battle Stadium Sealed", bb)
    assert ebay._title_fits("Pokemon Pitch Black Booster Box Display 36 Packs Sealed", box)
    assert ebay._title_fits("Pokemon TCG Pitch Black Booster Box Factory Sealed English", box)
