from pathlib import Path

import yaml

from radar import bestbuy, main, walmart
from radar.models import Offer, StoreResult
from radar.msrp import check_price, is_pokemon_tcg

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())
bestbuy.PAUSE = 0


class FakeResp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, str(data)

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, params, headers))
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return FakeResp({}, 404)


# ---------- product filter and MSRP ----------

def test_tcg_filter():
    f = CFG["filters"]
    assert is_pokemon_tcg("Pokémon Trading Card Game: Scarlet & Violet Elite Trainer Box", f)
    assert is_pokemon_tcg("Pokemon TCG Booster Bundle", f)
    assert not is_pokemon_tcg("Pokémon Legends Z-A - Nintendo Switch video game", f)
    assert not is_pokemon_tcg("Pokemon Pikachu Plush 12in", f)
    assert not is_pokemon_tcg("Magic: The Gathering Booster Box", f)


def test_msrp_types_and_gouging():
    pc = check_price("Pokemon TCG Mega Evolution Elite Trainer Box", 54.99, CFG)
    assert pc.ok and pc.product_type == "Elite Trainer Box"
    pc = check_price("Pokemon TCG Mega Evolution Elite Trainer Box", 99.99, CFG)
    assert not pc.ok and "over MSRP" in pc.reason
    assert check_price("Pokemon TCG Mini Tin", 9.99, CFG).product_type == "Mini Tin"
    assert check_price("Pokemon TCG Collector Tin", 26.99, CFG).product_type == "Tin"
    assert check_price("Pokemon TCG Ultra Premium Collection", 179.99, CFG).product_type == "Ultra Premium Collection"
    assert check_price("Pokemon TCG 3-Pack Blister", 13.99, CFG).ok
    # "ETB" alone and "tin" inside another word
    assert check_price("Pokemon TCG Surging Sparks ETB", 49.99, CFG).product_type == "Elite Trainer Box"
    assert check_price("Pokemon TCG Destined Rivals Sleeved Booster", 4.49, CFG).product_type == "Single Booster Pack"
    # unknown type: alert under cap, skip over cap
    assert check_price("Pokemon TCG Poster Bundle", 19.99, CFG).ok
    assert not check_price("Pokemon TCG Mystery Thing", 89.99, CFG).ok


# ---------- Best Buy ----------

def bb_routes(products, stores):
    return {
        "/stores.json": FakeResp({"ispuEligible": True, "stores": stores}),
        "/products((": FakeResp({"products": products, "totalPages": 1}),
    }


def test_bestbuy_online_instore_and_filters():
    products = [
        {"sku": 1, "name": "Pokemon TCG Elite Trainer Box", "salePrice": 54.99,
         "onlineAvailability": True, "inStoreAvailability": True, "orderable": "Available", "url": "u1"},
        {"sku": 2, "name": "Pokemon TCG Booster Bundle", "salePrice": 59.99,  # gouged
         "onlineAvailability": True, "inStoreAvailability": False, "url": "u2"},
        {"sku": 3, "name": "Pokemon TCG Booster Bundle", "salePrice": 26.99, "secondaryMarket": True,
         "onlineAvailability": True, "url": "u3"},
        {"sku": 4, "name": "Pokemon Scarlet - Nintendo Switch video game", "salePrice": 59.99,
         "onlineAvailability": True, "url": "u4"},
        {"sku": 5, "name": "Pokemon TCG Booster Bundle", "salePrice": 26.99, "orderable": "PreOrder",
         "onlineAvailability": True, "inStoreAvailability": False, "url": "u5"},
    ]
    stores = [
        {"storeID": 1, "name": "Hamilton", "city": "Hamilton", "distance": 6.2, "lowStock": True},
        {"storeID": 2, "name": "Far Away", "city": "Albany", "distance": 180.0},
    ]
    s = FakeSession(bb_routes(products, stores))
    r = bestbuy.check(CFG, "KEY", session=s)
    assert r.ok, r.error
    got = {(o.sku, o.channel, o.location) for o in r.offers}
    assert got == {("1", "online", ""), ("1", "in-store", "Hamilton (Hamilton, 6 mi)"), ("5", "preorder", "")}
    low = [o for o in r.offers if o.channel == "in-store"][0]
    assert low.low_stock
    # store lookups only for the in-store item; ZIP passed through
    store_calls = [c for c in s.calls if "/stores.json" in c[0]]
    assert len(store_calls) == 1 and store_calls[0][1]["postalCode"] == str(CFG["location"]["zip"])


def test_bestbuy_no_key_is_skipped_and_bad_key_fails():
    assert bestbuy.check(CFG, None).skipped
    s = FakeSession({"/products((": FakeResp({"error": "invalid"}, 403)})
    r = bestbuy.check(CFG, "BAD", session=s)
    assert not r.ok and "API key" in r.error


# ---------- Walmart ----------

def test_walmart_signing_and_filters():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                            serialization.NoEncryption()).decode()
    cfg = yaml.safe_load(yaml.safe_dump(CFG))
    cfg["stores"]["walmart"]["item_ids"] = ["111", "222", "333"]
    items = [
        {"itemId": 111, "name": "Pokemon TCG Elite Trainer Box", "salePrice": 49.97, "stock": "Available",
         "marketplace": False, "productUrl": "w1"},
        {"itemId": 222, "name": "Pokemon TCG Elite Trainer Box", "salePrice": 89.00, "stock": "Available",
         "marketplace": True},
        {"itemId": 333, "name": "Pokemon TCG Booster Bundle", "salePrice": 26.94, "stock": "Not available",
         "marketplace": False},
    ]
    s = FakeSession({"affil/product": FakeResp({"items": items})})
    r = walmart.check(cfg, {"consumer_id": "abc", "key_version": "1", "private_key": pem}, session=s)
    assert r.ok, r.error
    assert [o.sku for o in r.offers] == ["111"]
    h = s.calls[0][2]
    assert h["WM_CONSUMER.ID"] == "abc" and h["WM_SEC.AUTH_SIGNATURE"]
    # verify the signature really is over "consumerId\ntimestamp\nkeyVersion\n"
    import base64
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    msg = f"abc\n{h['WM_CONSUMER.INTIMESTAMP']}\n1\n".encode()
    key.public_key().verify(base64.b64decode(h["WM_SEC.AUTH_SIGNATURE"]), msg,
                            padding.PKCS1v15(), hashes.SHA256())


def test_walmart_skipped_without_setup():
    r = walmart.check(CFG, {"consumer_id": None, "key_version": None, "private_key": None})
    assert r.skipped


# ---------- alert logic ----------

def offer(sku, channel="online", loc=""):
    return Offer(store="Best Buy", sku=sku, name=f"Pokemon TCG ETB {sku}", price=54.99,
                 channel=channel, location=loc, url="u", product_type="Elite Trainer Box", msrp=59.99)


def test_alert_flow():
    # 1st run: one summary alert, not one per item
    st, msgs, _ = main.run(CFG, None, {}, results=[StoreResult("Best Buy", [offer("1"), offer("2")])])
    assert len(msgs) == 1 and msgs[0][0].startswith("Radar is live: 2")
    # same stock: nothing
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [offer("1"), offer("2")])])
    assert msgs == []
    # new item: one alert
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [offer("1"), offer("2"), offer("3", "in-store", "Hamilton")])])
    assert len(msgs) == 1 and "Wild restock nearby!" in msgs[0][0]
    # a failed run keeps memory, so recovery doesn't re-alert
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", ok=False, error="timeout")])
    assert msgs == [] and len(st["in_stock"]) == 3
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [offer("1"), offer("2"), offer("3", "in-store", "Hamilton")])])
    assert msgs == []
    # sells out, then restocks: alerts again
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [offer("2")])])
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [offer("1"), offer("2")])])
    assert len(msgs) == 1 and "ETB 1" in msgs[0][1]


def test_failure_alert_after_an_hour_and_recovery():
    st, _, _ = main.run(CFG, None, {}, results=[StoreResult("Best Buy", [])])
    sent = []
    for _ in range(main.FAIL_ALERT_AFTER + 3):
        st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", ok=False, error="HTTP 500")])
        sent += msgs
    assert len(sent) == 1 and "Radar problem" in sent[0][0]
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [])])
    assert len(msgs) == 1 and "back" in msgs[0][0]


def test_no_store_set_up_yet_sends_nothing():
    st, msgs, log = main.run(CFG, None, {}, results=[StoreResult("Best Buy", skipped=True, error="no key")])
    assert msgs == [] and not st["initialized"]
    # once a key is added, the live alert still comes
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [])])
    assert msgs and msgs[0][0] == "Radar is live"


def test_many_new_offers_combined():
    st, _, _ = main.run(CFG, None, {}, results=[StoreResult("Best Buy", [])])
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [offer(str(i)) for i in range(9)])])
    assert len(msgs) == 1 and msgs[0][0].startswith("9 wild restocks appeared")


# ---------- market values ----------

from datetime import datetime, timezone  # noqa: E402

from radar import market  # noqa: E402

IDX = {"source_updated": "2026-12-18T20:00:00+0000", "products": [
    {"id": 101, "name": "Phantasmal Flames Elite Trainer Box", "set": "Phantasmal Flames", "price": 156.45, "url": "t1", "published": "2025-11-14", "main_set": True},
    {"id": 102, "name": "Phantasmal Flames Pokemon Center Elite Trainer Box (Exclusive)", "set": "Phantasmal Flames", "price": 235.17, "url": "t2", "published": "2025-11-14", "main_set": True},
    {"id": 103, "name": "Phantasmal Flames 3 Pack Blister [Sneasel]", "set": "Phantasmal Flames", "price": 39.08, "url": "t3", "published": "2025-11-14", "main_set": True},
    {"id": 104, "name": "Phantasmal Flames 3 Pack Blister [Weavile]", "set": "Phantasmal Flames", "price": 41.30, "url": "t4", "published": "2025-11-14", "main_set": True},
    {"id": 105, "name": "30th Celebration Mini Tin [Mew]", "set": "30th Celebration", "price": 23.08, "url": "t5", "published": "2026-09-16", "main_set": True},
    {"id": 106, "name": "30th Celebration Mini Tin [Lapras]", "set": "30th Celebration", "price": 21.83, "url": "t6", "published": "2026-09-16", "main_set": True},
    {"id": 107, "name": "30th Celebration Mini Tin [Espeon]", "set": "30th Celebration", "price": 24.20, "url": "t7", "published": "2026-09-16", "main_set": True},
    {"id": 108, "name": "Pokemon 30th Celebration Mini Tin 4-Pack (Sam's Club)", "set": "30th Celebration", "price": 66.75, "url": "t8", "published": "2026-09-16", "main_set": True},
    {"id": 109, "name": "POP Series 1 Pack", "set": "POP Series 1", "price": 178.49, "url": "t9", "published": "2026-12-18", "main_set": False},
]}


def test_market_lookup():
    m = market.lookup(IDX, "Pokémon Trading Card Game: Mega Evolution—Phantasmal Flames Elite Trainer Box", CFG)
    assert m.name == "Phantasmal Flames Elite Trainer Box" and m.price == 156.45
    m = market.lookup(IDX, "Pokemon TCG Phantasmal Flames Pokemon Center Elite Trainer Box", CFG)
    assert m.price == 235.17
    m = market.lookup(IDX, "Pokemon TCG Phantasmal Flames 3-Pack Blister - Weavile", CFG)
    assert m.price == 41.30 and m.versions == 1
    m = market.lookup(IDX, "Pokemon TCG 30th Celebration Mini Tin (Styles May Vary)", CFG)
    assert m.versions == 3 and m.price == 23.08 and m.high == 24.20  # Sam's Club 4-pack excluded
    assert market.lookup(IDX, "Pokemon TCG Surging Sparks Booster Bundle", CFG) is None
    assert "1.9x" in market.describe(market.Match(100, 100, 100, "x", "u", 1), 54.0)


def test_market_digest_and_helpers():
    text = market.digest(IDX, CFG, months=14, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
    assert "Phantasmal Flames Elite Trainer Box" in text and "POP" not in text and "Sam" not in text
    assert "Pokemon Center" not in text
    assert market.set_name("ME02: Phantasmal Flames") == "Phantasmal Flames"
    assert market.is_main_set({"name": "SV: Black Bolt"}) and not market.is_main_set({"name": "POP Series 1"})
    assert market.is_multi("Costco Ascended Heroes Mega ex Box Bundle")
    assert not market.is_multi("Phantasmal Flames 3 Pack Blister [Sneasel]")
    assert not market.is_multi("Phantasmal Flames Booster Bundle")


def test_alerts_carry_market_value_and_digest_once_a_day():
    o = Offer(store="Best Buy", sku="9", name="Pokemon TCG Phantasmal Flames Elite Trainer Box", price=54.99,
              channel="online", url="u", product_type="Elite Trainer Box", msrp=59.99)
    t = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)  # 10 am Eastern
    st, _, _ = main.run(CFG, None, {}, results=[StoreResult("Best Buy", [])], market_index=IDX,
                        now_utc=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc))  # 7 am ET: no digest yet
    assert st["last_digest"] == ""
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [o])], market_index=IDX, now_utc=t)
    titles = [m[0] for m in msgs]
    assert "Daily Pokemon market check" in titles
    alert = [m for m in msgs if m[0].startswith("Wild restock")][0]
    assert "TCGplayer market $156.45, 2.8x this price" in alert[1]
    st, msgs, _ = main.run(CFG, st, {}, results=[StoreResult("Best Buy", [o])], market_index=IDX, now_utc=t)
    assert msgs == []  # digest already sent today, item already alerted


def test_market_refresh_uses_cache(tmp_path):
    p = tmp_path / "market.json"
    import json
    p.write_text(json.dumps({"fetched_at": "2026-12-18T10:00:00+00:00", "products": [{"x": 1}]}))
    idx = market.refresh(p, now=datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc),
                         session=FakeSession({}))
    assert idx["products"] == [{"x": 1}]  # under 20 hours old: no download


# ---------- price history and trends ----------

from radar import history  # noqa: E402


def test_snapshots_and_trends(tmp_path):
    from datetime import date
    folder = tmp_path / "sealed"
    old = {"products": [dict(p, price=p["price"] / 2) for p in IDX["products"]]}
    history.write_snapshot(old, folder, date(2026, 11, 18))          # 30 days back: half price
    history.write_snapshot(IDX, folder, date(2026, 12, 11))          # 7 days back: same price
    path = history.write_snapshot(IDX, folder, date(2026, 12, 18))
    text = path.read_text()
    assert "Phantasmal Flames Elite Trainer Box" in text and "POP Series" not in text and "Sam" not in text
    t = history.Trends(folder, date(2026, 12, 18))
    assert t.label([101], [156.45]) == "flat over 7d, up 100% in 30d"
    # snapshot missing on the exact day: uses one up to 3 days earlier
    t2 = history.Trends(folder, date(2026, 12, 20))
    assert t2.change([101], [156.45], 9) == 0
    # no history at all: no label
    assert history.Trends(tmp_path / "none", date(2026, 12, 18)).label([101], [1.0]) == ""
    # trends flow into alert text and the daily check
    m = market.lookup(IDX, "Pokemon TCG Phantasmal Flames Elite Trainer Box", CFG)
    assert "up 100% in 30d" in market.describe(m, 54.99, t)
    d = market.digest(IDX, CFG, months=14, now=datetime(2026, 12, 18, tzinfo=timezone.utc), trends=t)
    assert "up 100% in 30d" in d


# ---------- chase cards (Rarebox) ----------

from datetime import date  # noqa: E402

from radar import cards  # noqa: E402


def test_cards_build_with_fake_data():
    today = date(2026, 12, 19)
    d0 = cards.epoch_day(today)
    sets = [{"id": "me2", "name": "Phantasmal Flames", "series": "Mega Evolution", "releaseDate": "2025/11/14", "total": 130},
            {"id": "x-30c", "name": "TCGplayer only", "series": "Mega Evolution", "releaseDate": "2026-09-16", "total": 200},
            {"id": "base1", "name": "Base", "series": "Base", "releaseDate": "1999/01/09", "total": 102}]
    catalog = [{"id": "me2-130", "name": "Mega Charizard X ex", "number": "130", "rarity": "Mega Hyper Rare"},
               {"id": "me2-1", "name": "Oddish", "number": "1", "rarity": "Common"}]
    hist = {"cards": {
        "130": {"holofoil": [[d0 - 100, 100.0], [d0 - 30, 150.0], [d0 - 7, 180.0], [d0, 200.0]]},
        "1": {"normal": [[d0 - 100, 20.0], [d0 - 30, 20.0], [d0, 10.0]]},
    }}
    def fetch(url):
        if url.endswith("/sets.json"):
            return sets
        if "/catalog/pokemon/sets/me2.json" in url:
            return catalog
        if url.endswith("/me2.json"):
            return hist
        raise AssertionError(url)
    d = cards.build(today, fetch=fetch)
    assert d["sets"] == ["Phantasmal Flames"]
    top = d["chase"][0]["cards"][0]
    assert top["name"] == "Mega Charizard X ex" and top["price"] == 200.0 and top["chg30"] == 33.3
    assert top["links"]["pokeprice"].endswith("/cards/me2-130")
    assert d["risers"][0]["name"] == "Mega Charizard X ex"
    assert d["fallers"] == []  # Oddish is under $15, so not a mover
    assert d["index"]["points"][-1][1] == round(100 * ((200 / 100) + (10 / 20)) / 2, 1)


# ---------- news feed ----------

from radar import news  # noqa: E402

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Pokémon TCG ETB is back in stock at Walmart: $54.99 - Mashable</title><link>https://n/1</link>
<pubDate>Sat, 19 Dec 2026 01:00:00 GMT</pubDate><source url="https://mashable.com">Mashable</source></item>
<item><title>New headphones preorder - Mashable</title><link>https://n/2</link><pubDate>Sat, 19 Dec 2026 01:00:00 GMT</pubDate></item>
<item><title>Price Trends: Pokémon Cards Climbing in Price - CNN</title><link>https://n/3</link><pubDate>Fri, 18 Dec 2026 01:00:00 GMT</pubDate></item>
</channel></rss>"""

PB = """<?xml version="1.0"?><rss><channel>
<item><title>Mega Lucario Z ex Premium Collection Revealed!</title><link>https://pb/1</link><category>Front Page News</category>
<pubDate>Sat, 19 Dec 2026 02:00:00 +0000</pubDate></item>
<item><title>Best card in standard</title><link>https://pb/2</link><category>Pokemon TCG Discussion</category>
<pubDate>Sat, 19 Dec 2026 02:00:00 +0000</pubDate></item>
</channel></rss>"""


def test_news_collect_merge_and_alerts():
    cfg = {"news": {"feeds": [{"name": "Google News", "google": "pokemon tcg", "kind": "news"},
                              {"name": "PokéBeach", "url": "https://pb", "category": "Front Page News", "kind": "news"},
                              {"name": "Dead", "url": "https://dead"}]}}
    def fetch(url):
        if url.startswith("https://news.google.com"):
            return RSS
        if url == "https://pb":
            return PB
        raise RuntimeError("timeout")
    items, errors = news.collect(cfg, fetch=fetch)
    titles = {i["title"]: i for i in items}
    assert "New headphones preorder" not in titles  # not Pokémon
    deal = titles["Pokémon TCG ETB is back in stock at Walmart: $54.99"]
    assert deal["kind"] == "deal" and deal["source"] == "Mashable" and deal["store"] == "Walmart"
    assert titles["Price Trends: Pokémon Cards Climbing in Price"]["kind"] == "market"
    assert "Mega Lucario Z ex Premium Collection Revealed!" in titles and "Best card in standard" not in titles
    assert errors == ["Dead: timeout"]
    now = datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc)
    kept, new = news.merge([], items, now)
    assert len(new) == 3 and news.alert_items(new, now, first_run=True) == []
    kept2, new2 = news.merge(kept, items, now)
    assert new2 == [] and len(kept2) == 3  # nothing new the second time
    assert [a["title"] for a in news.alert_items(new, now, first_run=False)] == [deal["title"]]


def test_public_page_shows_an_area_not_a_zip():
    """The search ZIP belongs in config.yaml only: the page and its data name an area."""
    import json
    import re

    root = Path(__file__).resolve().parent.parent
    market = json.loads((root / "docs" / "data" / "market.json").read_text(encoding="utf-8"))
    assert "zip" not in market and market["area"]
    page = (root / "docs" / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"near (<[^>]+>)?\d{5}\b", page)
    assert str(CFG["location"]["zip"]) not in page
