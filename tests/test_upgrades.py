"""Tests for MSRP grouping, deal filtering, calendar parsing, backfill, and alerts."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

from radar import backfill, calendar, history, market, news, notify
from radar.msrp import check_price, is_pokemon_tcg

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())


# ---------- MSRP grouping ----------

def test_collection_types_are_split_and_ordered():
    cases = [
        ("Pokemon TCG 30th Celebration Binder Collection", "Binder Collection", 31.99),
        ("Pokemon TCG 30th Celebration Poster Collection", "Poster Collection", 18.99),
        ("Pokemon TCG Ascended Heroes Premium Poster Collection Mega Lucario", "Premium Poster Collection", 49.99),
        ("Pokemon TCG 30th Celebration Tech Sticker Collection Lucario", "Tech Sticker Collection", 15.99),
        ("Pokemon TCG 30th Celebration Figure Collection Mew", "Figure Collection", 29.99),
        ("Pokemon TCG Prismatic Evolutions Premium Figure Collection", "Premium Figure Collection", 69.99),
        ("Pokemon TCG 30th Celebration Knock Out Collection", "Knock Out Collection", 9.99),
        ("Pokemon TCG Crown Zenith Pin Collection", "Pin Collection", 14.99),
        ("Pokemon TCG Ascended Heroes First Partners Deluxe Pin Collection", "Deluxe Pin Collection", 24.99),
        ("Pokemon TCG 30th Celebration Battle Deck Espeon ex", "Battle Deck", 19.99),
        ("Pokemon TCG Mega Greninja ex League Battle Deck", "League Battle Deck", 29.99),
        ("Pokemon TCG Unova Heavy Hitters Premium Collection", "Premium Collection", 59.99),
        ("Pokemon TCG Charizard ex Special Collection", "Collection Box", 49.99),
    ]
    for name, ptype, ceiling in cases:
        pc = check_price(name, ceiling, CFG)
        assert pc.product_type == ptype, (name, pc.product_type)
        assert pc.msrp == ceiling
        over = check_price(name, ceiling + 5, CFG)
        assert not over.ok and over.product_type == ptype


def test_generic_collection_does_not_swallow_specific_boxes():
    # A $24.99 poster collection used to match the $49.99 Collection Box ceiling.
    pc = check_price("Pokemon TCG 30th Celebration Poster Collection", 24.99, CFG)
    assert pc.product_type == "Poster Collection"
    assert not pc.ok


def test_binder_and_figure_collections_are_tcg_products():
    f = CFG["filters"]
    assert is_pokemon_tcg("Pokemon TCG 30th Celebration Binder Collection", f)
    assert is_pokemon_tcg("Pokemon TCG 30th Celebration Figure Collection Mew", f)
    assert not is_pokemon_tcg("Pokemon Pikachu Plush 12in", f)


# ---------- international versions and preorder ranking ----------

INTL_IDX = {"source_updated": "2026-12-18T20:00:00+0000", "products": [
    {"id": 1, "name": "30th Celebration ex Tin [Greninja ex]", "set": "30th Celebration",
     "price": 22.00, "url": "u1", "published": "2026-09-16", "main_set": True, "group": 1},
    {"id": 2, "name": "30th Celebration ex Tin [Greninja ex] (International Version)", "set": "30th Celebration",
     "price": 36.02, "url": "u2", "published": "2026-09-16", "main_set": True, "group": 1},
    {"id": 3, "name": "30th Celebration ex Tin [Sylveon ex] (International Version)", "set": "30th Celebration",
     "price": 34.94, "url": "u3", "published": "2026-09-16", "main_set": True, "group": 1},
    {"id": 4, "name": "Ascended Heroes Mini Tin [Cleffa]", "set": "Ascended Heroes",
     "price": 26.38, "url": "u4", "published": "2026-01-30", "main_set": True, "group": 2},
    {"id": 5, "name": "Flowing Fists Sleeved Booster Pack", "set": "Flowing Fists",
     "price": 18.90, "url": "u5", "published": "2027-02-06", "main_set": True, "group": 3},
    {"id": 6, "name": "30th Celebration Battle Deck [Espeon ex]", "set": "30th Celebration",
     "price": 21.71, "url": "u6", "published": "2026-09-16", "main_set": True, "group": 1},
]}


def test_international_versions_excluded_from_us_averages():
    rows = market.digest_rows(INTL_IDX, CFG, months=14, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
    tins = [r for r in rows if r["set"] == "30th Celebration" and r["type"] == "Tin"]
    assert tins and tins[0]["market"] == 22.00 and tins[0]["versions"] == 1
    m = market.lookup(INTL_IDX, "Pokemon TCG 30th Celebration ex Tin (Styles May Vary)", CFG)
    assert m and m.price == 22.00 and m.versions == 1
    decks = [r for r in rows if r["type"] == "Battle Deck"]
    assert decks and decks[0]["msrp"] == 19.99


def test_released_products_rank_ahead_of_preorders():
    rows = market.digest_rows(INTL_IDX, CFG, months=14, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
    assert rows[0]["preorder"] is False
    pre = [i for i, r in enumerate(rows) if r["preorder"]]
    released = [i for i, r in enumerate(rows) if not r["preorder"]]
    assert pre and released and max(released) < min(pre)
    text = market.digest(INTL_IDX, CFG, months=14, now=datetime(2026, 12, 18, tzinfo=timezone.utc), top=3)
    # The first digest line should be a released product, not Flowing Fists.
    first = text.split("Prices as of", 1)[-1].strip().splitlines()[1]
    assert "Flowing Fists" not in first


def test_snapshot_skips_international_versions(tmp_path):
    path = history.write_snapshot(INTL_IDX, tmp_path, date(2026, 12, 18))
    text = path.read_text()
    assert "International Version" not in text
    assert "30th Celebration ex Tin [Greninja ex]" in text


# ---------- news filtering, prices, dedup, reddit ----------

def test_noisy_dollar_headlines_are_not_deals():
    noise = [
        "Pokémon TCG Booster Box Sells for $1.3 Million Without Ever Being Opened",
        "4 Uniquely Rare PSA 10 Pokémon Cards from 1997 Combine for a Towering $126.6k in Recent Auction",
        "Pokémon cards worth at least $9,000 stolen from Pelham comic book store",
        "Coinbase Enters $2.3B Onchain Trading Card Market With Pokémon Packs",
        "Reminder: Pokémon TCG Pocket: Legend of the Silver Ocean Expansion Now Available",
        "It’s Official: Coinbase Enters $2B Digital Pack, Rips Market With Pokémon",
        "Unassuming Pokemon Rare Card Spikes 292% and Crosses $100 Value",
        "Ancient Pokémon TCG booster box sells for $1.375 million",
    ]
    for title in noise:
        assert news.classify(title, "news") != "deal", title
        assert not news.is_alert_deal({"title": title, "kind": news.classify(title, "deal"), "store": news.store_of(title)})


def test_retail_sealed_headlines_stay_deals():
    title = "Pokémon TCG ETB is back in stock at Walmart: $54.99"
    assert news.classify(title, "news") == "deal"
    item = {"title": title, "kind": "deal", "store": "Walmart"}
    assert news.is_alert_deal(item)
    tagged = news.enrich_item({"title": title, "kind": "deal"}, CFG)
    assert tagged["price"] == 54.99
    assert tagged["msrp_tag"] == "at_msrp"
    discount = news.enrich_item({"title": "The Pokémon TCG 30th Celebration Binder Collection is over $10 off at Amazon", "kind": "deal"}, CFG)
    assert discount["price"] is None
    save = news.parse_price("Pokémon TCG Phantasmal Flames Booster Bundles are back under market price at Amazon — save almost $15")
    assert save is None
    assert news.parse_price("The Pokémon TCG 30th Celebration Poster Collection is under $41 on Amazon") == 41.0
    over = news.enrich_item({"title": "The Pokémon TCG 30th Celebration Elite Trainer Box is back in stock at Amazon: Shop for $145", "kind": "deal"}, CFG)
    assert over["price"] == 145
    assert over["msrp_tag"] == "over_msrp"
    unknown = news.enrich_item({"title": "Pokemon cards restock tonight", "kind": "deal"}, CFG)
    assert unknown["msrp_tag"] == "unknown"


def test_reddit_drop_keywords_are_deals_and_tagged():
    cfg = {"news": {"feeds": [{
        "name": "Reddit",
        "url": "https://reddit.example/rss",
        "kind": "deal",
        "via": "Reddit",
        "assume_pokemon": True,
    }]}}
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>WALMART LOTTERY DECEMBER 21ST - Reddit</title><link>https://r/1</link>
    <pubDate>Fri, 18 Dec 2026 21:59:52 GMT</pubDate><source url="https://reddit.com">Reddit</source></item>
    <item><title>Pokemon Center Queue! - Reddit</title><link>https://r/2</link>
    <pubDate>Mon, 14 Dec 2026 17:09:52 GMT</pubDate></item>
    <item><title>SAMSCLUB FIRST DRAWING 30th minitins - Reddit</title><link>https://r/3</link>
    <pubDate>Tue, 15 Dec 2026 23:02:11 GMT</pubDate></item>
    </channel></rss>"""
    items, errors = news.collect(cfg, fetch=lambda url: rss)
    assert errors == []
    assert {i["via"] for i in items} == {"Reddit"}
    assert all(i["kind"] == "deal" for i in items)
    assert all(i.get("key") for i in items)
    assert news.is_alert_deal(items[0])


def test_similar_syndicated_titles_are_deduped():
    a = "Walmart Cuts Pokémon 30th Celebration Box Price to $119"
    b = "Walmart Cuts Pokémon 30th Celebration Box Price to 119 Dollars"
    assert news.similar_title(a, b)
    assert not news.similar_title(a, "Flowing Fists Preorders Now Live on Pokemon Center!")
    now = datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc)
    fresh = [
        {"title": a, "link": "a", "source": "A", "published": now.isoformat(timespec="minutes"),
         "kind": "deal", "via": "Google News", "store": "Walmart", "key": news.key_of(a)},
        {"title": b, "link": "b", "source": "B", "published": now.isoformat(timespec="minutes"),
         "kind": "deal", "via": "Google News", "store": "Walmart", "key": news.key_of(b)},
    ]
    kept, new = news.merge([], fresh, now)
    assert len(kept) == 1 and len(new) == 1


def test_merge_reserves_slots_and_always_sets_key():
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    previous = []
    for i in range(160):
        previous.append({
            "title": f"Old news story {i} about Pokemon TCG collecting",
            "link": f"https://n/{i}", "source": "News", "kind": "news", "via": "Google News",
            "published": (now - timedelta(hours=i % 20)).isoformat(timespec="minutes"),
            "first_seen": now.isoformat(timespec="minutes"),
        })
    fresh = []
    for i in range(30):
        title = f"Walmart restock Pokemon TCG {['Elite Trainer Box','Booster Bundle','Mini Tin','Poster Collection','Binder Collection'][i%5]} {['Phantasmal Flames','Destined Rivals','Ascended Heroes','Pitch Black','30th Celebration','Flowing Fists'][i%6]} wave {i}"
        fresh.append({
            "title": title, "link": f"https://d/{i}", "source": "Reddit", "kind": "deal",
            "via": "Reddit", "store": "Walmart",
            "published": now.isoformat(timespec="minutes"),
            "key": news.key_of(title),
        })
    kept, _ = news.merge(previous, fresh, now)
    assert all(i.get("key") for i in kept)
    assert sum(1 for i in kept if i.get("via") == "Reddit") >= 20
    assert sum(1 for i in kept if i.get("kind") == "deal") >= 20
    assert len(kept) <= news.MAX_ITEMS


# ---------- calendar parsing ----------

JUSTIN = """
<h2>Release Calendar (International)</h2>
<ul class="collapse">
<li>January 1st, 2027 - Prize Pack Series 10</li>
<li>February 6th, 2027 - Flowing Fists</li>
<li>Coming Soon</li>
</ul>
<h2>Release Calendar (Japan)</h2>
<ul class="collapse">
<li>February 19th, 2027 - MEGA x MEGA Parade</li>
</ul>
"""

GUARDIAN = """
<h2 class="jw-heading-100">Japanese Sets</h2>
<h3 class="jw-heading-70"><strong>MEGA Expansion Pack Aura Seeker</strong></h3>
<h3 class="jw-heading-70">November 27, 2026</h3>
<h2 class="jw-heading-100">International Sets</h2>
<h3 class="jw-heading-70"><strong>Mega Evolution - Flowing Fists</strong></h3>
<h3 class="jw-heading-70">February 6, 2027</h3>
"""


def test_calendar_parses_set_pages_and_drawings():
    releases = calendar.parse_justin(JUSTIN) + calendar.parse_guardian(GUARDIAN)
    names = {(r["item"], r["date"], r["region"]) for r in releases}
    assert ("Flowing Fists", "2027-02-06", "international") in names
    assert ("Prize Pack Series 10", "2027-01-01", "international") in names
    assert all(r["region"] != "japan" or "MEGA" in r["item"] for r in releases)
    drawings = calendar.drawings_from_items([
        {"title": "WALMART LOTTERY DECEMBER 21ST", "published": "2026-12-18T21:59+00:00",
         "store": "Walmart", "link": "https://r/l", "kind": "deal", "via": "Reddit"},
        {"title": "Pokemon Center Queue!", "published": "2026-12-14T17:09+00:00",
         "store": "Pokémon Center", "link": "https://r/q", "kind": "deal", "via": "Reddit"},
        {"title": "Random Pokemon TCG news", "published": "2026-12-18T00:00+00:00",
         "store": "", "link": "https://n", "kind": "news"},
    ], today=date(2026, 12, 19))
    assert any(d["item"].startswith("WALMART LOTTERY") and d["date"] == "2026-12-21" for d in drawings)
    # A finished drawing must keep its original year after the date has passed.
    stale = calendar.drawings_from_items([
        {"title": "WALMART LOTTERY DECEMBER 21ST", "published": "2026-12-18T21:59+00:00",
         "store": "Walmart", "link": "https://r/l", "kind": "deal", "via": "Reddit"},
    ], today=date(2026, 12, 27))
    assert stale[0]["date"] == "2026-12-21"
    wrapped = calendar.drawings_from_items([
        {"title": "TARGET LOTTERY JANUARY 5TH", "published": "2026-12-28T18:00+00:00",
         "store": "Target", "link": "https://r/j", "kind": "deal", "via": "Reddit"},
    ], today=date(2026, 12, 28))
    assert wrapped[0]["date"] == "2027-01-05"
    late = calendar.drawings_from_items([
        {"title": "WALMART LOTTERY DECEMBER 28TH", "published": "2027-01-02T18:00+00:00",
         "store": "Walmart", "link": "https://r/d", "kind": "deal", "via": "Reddit"},
    ], today=date(2027, 1, 2))
    assert late[0]["date"] == "2026-12-28"
    assert not news.is_drop_event("'You see their little face drop': The heartbreak of fake Pokemon cards")
    assert not news.is_drop_event(
        "Merry Christmas & Happy Holidays! We'll share any important restocks or drops!")
    built = calendar.build(
        fetch=lambda url: JUSTIN if "justinbasil" in url else GUARDIAN,
        news_items=[],
        previous={"releases": [{"item": "Stale", "date": "2026-12-02", "kind": "release"}], "drawings": []},
        now=datetime(2026, 12, 19, tzinfo=timezone.utc),
    )
    assert built["releases"]
    assert any(r["item"] == "Flowing Fists" for r in built["releases"])
    fallback = calendar.build(
        fetch=lambda url: (_ for _ in ()).throw(RuntimeError("down")),
        news_items=[],
        previous={"updated": "yesterday", "releases": [{"item": "Kept", "date": "2027-02-06", "kind": "release"}],
                  "drawings": []},
        now=datetime(2026, 12, 19, tzinfo=timezone.utc),
    )
    assert fallback["releases"][0]["item"] == "Kept"
    assert fallback.get("fallback") is True


# ---------- backfill helpers ----------

def test_backfill_writes_snapshot_schema_and_skips_missing(tmp_path):
    catalog = [
        {"id": 101, "set": "Phantasmal Flames", "name": "Phantasmal Flames Elite Trainer Box", "main_set": True},
        {"id": 102, "set": "Phantasmal Flames", "name": "Phantasmal Flames Mini Tin (International Version)", "main_set": True},
    ]
    prices = {101: 156.45, 102: 40.0}

    def fetch_archive(day: date):
        if day == date(2026, 12, 17):
            return None  # missing day
        return prices

    written, skipped = backfill.run(
        days=3, today=date(2026, 12, 18), folder=tmp_path, catalog=catalog,
        fetch_archive=fetch_archive, existing_ok=False,
    )
    assert date(2026, 12, 17).isoformat() in skipped
    files = sorted(p.name for p in tmp_path.glob("*.csv"))
    assert "2026-12-18.csv" in files and "2026-12-16.csv" in files
    text = (tmp_path / "2026-12-18.csv").read_text()
    assert text.splitlines()[0] == "id,set,name,price"
    assert "Phantasmal Flames Elite Trainer Box" in text
    assert "International Version" not in text
    assert written >= 2


# ---------- notifications ----------

def test_notify_headers_actions_and_quiet_hours(monkeypatch):
    captured = {}

    class FakeResp:
        status_code = 200

    def fake_post(url, data=None, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers or {}
        captured["data"] = data
        captured["json"] = json
        return FakeResp()

    monkeypatch.setattr(notify.requests, "post", fake_post)
    errs = notify.send("Wild restock online! Best Buy", "body", "https://example.com/p",
                       "topic", "https://ntfy.sh", None, priority="high",
                       actions=[("view", "Open product", "https://example.com/p")])
    assert errs == []
    assert captured["headers"]["Priority"] == "high"
    assert captured["headers"]["Actions"] == "view, Open product, https://example.com/p"
    assert captured["headers"]["Click"] == "https://example.com/p"

    grouped = notify.group_deal_stories([
        {"title": "Walmart Cuts Pokémon 30th Celebration Box Price to $119", "source": "A", "link": "a"},
        {"title": "Walmart Cuts Pokémon 30th Celebration Box Price to 119 Dollars", "source": "B", "link": "b"},
        {"title": "Pokemon Center Queue!", "source": "Reddit", "link": "c"},
    ])
    assert len(grouped) == 2

    cfg = {"alerts": {"quiet_hours": {"enabled": True, "start": "22:00", "end": "07:00",
                                      "tz": "America/New_York"}}}
    night = datetime(2026, 12, 19, 4, 0, tzinfo=timezone.utc)  # 11 pm Eastern
    day = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)   # 11 am Eastern
    assert notify.in_quiet_hours(cfg, {}, night)
    assert not notify.in_quiet_hours(cfg, {}, day)
    assert not notify.in_quiet_hours({"alerts": {}}, {}, night)  # default off
    # env can enable quiet hours even if config leaves them off
    assert notify.in_quiet_hours({"alerts": {}}, {"QUIET_HOURS": "true"}, night)


def test_config_has_reddit_feed_and_specific_msrp_before_generic():
    types = [m["type"] for m in CFG["msrp"]]
    assert types.index("Poster Collection") < types.index("Collection Box")
    assert types.index("Binder Collection") < types.index("Collection Box")
    assert types.index("1-Tab Collection") < types.index("Collection Box")
    assert types.index("3-Tab Collection") < types.index("Collection Box")
    assert types.index("League Battle Deck") < types.index("Battle Deck")
    feeds = CFG["news"]["feeds"]
    reddit = [f for f in feeds if f.get("via") == "Reddit" or "PKMNTCGDeals" in str(f)]
    assert reddit
    blob = json.dumps(reddit)
    assert "site:reddit.com/r/PKMNTCGDeals" in blob
    assert "site:reddit.com/r/PokeInvesting" in blob
