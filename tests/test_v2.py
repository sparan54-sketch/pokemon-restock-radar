"""Tests for tab-collection MSRP, written prices, LIVE drops, noise scrubbing, calendar split, and ICS."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from radar import calendar, market, news
from radar.msrp import check_price

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())


def test_tab_collections_have_their_own_msrp_tier():
    names = [
        "Mega Evolution: Ascended Heroes Collection - Erika (1-Tab)",
        "Mega Evolution: Ascended Heroes Collection - Larry (1-Tab)",
        "Pokemon TCG Ascended Heroes Collection Erika 1 Tab",
    ]
    for name in names:
        pc = check_price(name, 9.99, CFG)
        assert pc.product_type == "1-Tab Collection", (name, pc.product_type)
        assert pc.msrp == 9.99
        over = check_price(name, 25.23, CFG)
        assert not over.ok
    for name in (
        "Mega Evolution: Ascended Heroes Collection - Erika (3-Tab)",
        "Mega Evolution: Ascended Heroes Collection - Larry (3-Tab)",
    ):
        pc = check_price(name, 9.99, CFG)
        assert pc.product_type == "3-Tab Collection"
        assert pc.msrp == 9.99
    box = check_price("Pokemon TCG Charizard ex Special Collection", 49.99, CFG)
    assert box.product_type == "Collection Box" and box.msrp == 49.99
    tech = check_price("Pokemon TCG Ascended Heroes Tech Sticker Collection Charmander", 15.99, CFG)
    assert tech.product_type == "Tech Sticker Collection"


def test_tab_collections_do_not_average_into_collection_box():
    idx = {"source_updated": "2026-12-18T20:00:00+0000", "products": [
        {"id": 1, "name": "Mega Evolution: Ascended Heroes Collection - Erika (1-Tab)",
         "set": "Ascended Heroes", "price": 25.23, "url": "u1", "published": "2026-01-30",
         "main_set": True, "group": 2},
        {"id": 2, "name": "Mega Evolution: Ascended Heroes Collection - Larry (3-Tab)",
         "set": "Ascended Heroes", "price": 26.54, "url": "u2", "published": "2026-01-30",
         "main_set": True, "group": 2},
        {"id": 3, "name": "Charizard ex Special Collection",
         "set": "Ascended Heroes", "price": 72.00, "url": "u3", "published": "2026-01-30",
         "main_set": True, "group": 2},
    ]}
    rows = market.digest_rows(idx, CFG, months=14, now=datetime(2026, 12, 19, tzinfo=timezone.utc))
    types = {r["type"]: r for r in rows if r["set"] == "Ascended Heroes"}
    assert "1-Tab Collection" in types and types["1-Tab Collection"]["msrp"] == 9.99
    assert types["1-Tab Collection"]["near_msrp"] is False
    assert types["1-Tab Collection"]["ratio"] > 2
    assert "3-Tab Collection" in types and types["3-Tab Collection"]["msrp"] == 9.99
    assert "Collection Box" in types and types["Collection Box"]["msrp"] == 49.99
    assert types["Collection Box"]["market"] == 72.00


def test_written_out_dollar_amounts_parse_and_tag():
    assert news.parse_price("Walmart Cuts Pokémon 30th Celebration Box Price to 119 Dollars") == 119.0
    assert news.parse_price("Elite Trainer Box back in stock at Target for 54.99 dollars") == 54.99
    tagged = news.enrich_item(
        {"title": "Walmart Cuts Pokémon 30th Celebration Elite Trainer Box Price to 119 Dollars", "kind": "deal"}, CFG)
    assert tagged["price"] == 119.0
    assert tagged["msrp_tag"] == "over_msrp"


def test_retail_live_posts_are_drops_and_deals():
    titles = [
        "COSTCO ASCENDED TINS BUNDLE LIVE",
        "COSTCO ASCENDED IS LIVE",
        "WALMART LOTTERY LIVE NEEDOH AND POKEMON",
        "TARGET RESTOCK LIVE NOW",
        "SAMS CLUB 30TH DROP LIVE",
    ]
    for title in titles:
        assert news.classify(title, "deal", reddit=True) == "deal", title
        assert news.is_drop_event(title), title
        item = news.enrich_item({"title": title, "kind": "deal", "via": "Reddit"}, CFG)
        assert item["drop"] is True
        assert news.is_alert_deal(item)


def test_noise_is_excluded_from_every_feed_kind():
    noise = [
        "Pokemon TCG Pocket: Best Mega Eelektross ex deck guide",
        "Game On: ‘Pokémon TCG Pocket’ gets new expansion",
        "Coinbase Collect Lets Users Buy Graded Pokémon Cards With USDC",
        "Crooks steal boxes of Pokémon cards in warehouse heist",
        "Pokémon cards worth at least $9,000 stolen from Pelham comic book store",
        "4 Uniquely Rare PSA 10 Pokémon Cards from 1997 Combine for a Towering $126.6k in Recent Auction",
        "Regular Holo Lucario Pokémon Card From 2011 Pulls In an Astounding $45.6K at Auction",
        "Five men accused of stealing valuable Pokémon cards from Nottinghamshire warehouse plead guilty",
    ]
    cfg = {"news": {"feeds": [{
        "name": "Google News", "url": "https://news.example/rss", "kind": "news", "assume_pokemon": True,
    }]}}
    items_xml = "\n".join(
        f"<item><title>{t}</title><link>https://n/{i}</link>"
        f"<pubDate>Fri, 18 Dec 2026 21:59:52 GMT</pubDate></item>"
        for i, t in enumerate(noise)
    )
    rss = f'<?xml version="1.0"?><rss><channel>{items_xml}</channel></rss>'
    items, errors = news.collect(cfg, fetch=lambda url: rss)
    assert errors == []
    assert items == []
    kept, _ = news.merge(
        [{"title": noise[0], "link": "x", "kind": "news", "published": "2026-12-18T12:00+00:00",
          "first_seen": "2026-12-18T12:00+00:00", "key": news.key_of(noise[0])}],
        [],
        datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc),
    )
    assert kept == []
    guide = "Bangkok Pokémon Center Guide (2027): Exclusive Merchandise & Events"
    assert news.classify(guide, "deal") == "news"
    assert not news.is_drop_event("New Pokémon TCG Pocket Expansion Is Now Live With Lugia ex")


ICV2 = """
<p><strong>Valentine's Box</strong><br><i>Release Date:&nbsp;January 15, 2027</i></p>
<p><strong>Pokémon Day 2027 Collection</strong><br><i>Release Date:&nbsp;January 29, 2027</i></p>
<p><strong>Mega Rayquaza ex: Premium Tournament Collection</strong><br><i>Release Date:&nbsp;February 12, 2027</i></p>
"""

JUSTIN = """
<h2>Release Calendar (International)</h2>
<ul class="collapse">
<li>February 6th, 2027 - Flowing Fists</li>
</ul>
<h2>Release Calendar (Japan)</h2>
<ul></ul>
"""


def test_calendar_splits_upcoming_and_past_and_fixes_store():
    drawings = calendar.drawings_from_items([
        {"title": "WALMART LOTTERY DECEMBER 21ST", "published": "2026-12-18T21:59+00:00",
         "store": "Walmart", "link": "https://r/l", "kind": "deal", "via": "Reddit"},
        {"title": "MASSIVE POKEMON DRAWING BEFORE CHRISTMAS", "published": "2026-12-16T12:00+00:00",
         "store": "", "link": "https://r/m", "kind": "deal", "via": "Reddit"},
        {"title": "Pokemon Center Queue!", "published": "2026-12-14T17:09+00:00",
         "store": "Pokémon Center", "link": "https://r/q", "kind": "deal", "via": "Reddit"},
        {"title": "COSTCO ASCENDED TINS BUNDLE LIVE", "published": "2026-12-17T23:23+00:00",
         "store": "", "link": "https://r/c", "kind": "deal", "via": "Reddit"},
    ], today=date(2026, 12, 19))
    by_title = {d["item"]: d for d in drawings}
    assert by_title["MASSIVE POKEMON DRAWING BEFORE CHRISTMAS"]["where"] == "Multiple / TBD"
    assert by_title["COSTCO ASCENDED TINS BUNDLE LIVE"]["where"] == "Costco"
    upcoming, past = calendar.split_upcoming_past(drawings, date(2026, 12, 19))
    assert any(d["item"].startswith("WALMART LOTTERY") for d in upcoming)
    assert all(d["date"] >= "2026-12-19" for d in upcoming)
    assert any(d["date"] < "2026-12-19" for d in past)
    assert all(d["where"] != "Reddit" for d in drawings)

    built = calendar.build(
        fetch=lambda url: ICV2 if "icv2.com" in url else JUSTIN,
        news_items=[
            {"title": "Pokemon Center Queue!", "published": "2026-12-14T17:09+00:00",
             "store": "", "link": "https://r/q", "kind": "deal", "via": "Reddit"},
            {"title": "WALMART LOTTERY DECEMBER 21ST", "published": "2026-12-18T21:59+00:00",
             "store": "Walmart", "link": "https://r/l", "kind": "deal", "via": "Reddit"},
        ],
        previous={},
        now=datetime(2026, 12, 19, tzinfo=timezone.utc),
        cfg={"calendar": {"icv2": ["https://icv2.com/calendar"]}},
        include_local=True,
    )
    names = {r["item"] for r in built["releases"]}
    assert "Valentine's Box" in names
    assert "Pokémon Day 2027 Collection" in names
    assert "Mega Rayquaza ex: Premium Tournament Collection" in names
    assert "Flowing Fists" in names
    assert all(r["date"] >= "2026-12-19" for r in built["releases"])
    assert all(d["date"] >= "2026-12-19" for d in built["drawings"])
    assert any(p["item"] == "Pokemon Center Queue!" for p in built["past"])
    assert all(p.get("where") != "Reddit" for p in built["past"] + built["drawings"])


def test_ics_generation_is_iphone_friendly():
    data = {
        "releases": [{"item": "Valentine's Box", "date": "2027-01-15", "kind": "release",
                      "where": "Retail", "source": "ICv2"}],
        "drawings": [{"item": "WALMART LOTTERY DECEMBER 21ST", "date": "2026-12-21", "kind": "drawing",
                      "where": "Walmart", "source": "Reddit", "url": "https://r/l"}],
        "past": [{"item": "Old drop", "date": "2026-12-14", "kind": "drawing"}],
    }
    ics = calendar.to_ics(data, now=datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc))
    assert ics.startswith("BEGIN:VCALENDAR")
    assert "VERSION:2.0" in ics
    assert "BEGIN:VEVENT" in ics
    assert "DTSTART;VALUE=DATE:20270115" in ics
    assert "DTEND;VALUE=DATE:20270116" in ics
    assert "SUMMARY:Valentine's Box" in ics
    assert "SUMMARY:WALMART LOTTERY DECEMBER 21ST" in ics
    assert "Old drop" not in ics
    assert ics.strip().endswith("END:VCALENDAR")
    assert "\r\n" in ics


def test_store_search_links_are_built_from_set_and_type():
    links = market.compare_links("Ascended Heroes", "Elite Trainer Box", 24541)
    assert "target.com" in links["target"] and "Ascended" in links["target"]
    assert "bestbuy.com" in links["bestbuy"]
    assert "walmart.com" in links["walmart"] and "retailer_type" in links["walmart"]
    assert "pokemoncenter.com/search/" in links["pokemoncenter"]
    q = market.store_query("30th Celebration", "Booster Box (36 packs)")
    assert q == "pokemon 30th Celebration Booster Box"
    assert "pokedata.io/set/" in links["pokedata"]
    assert links["point130"] == "https://130point.com/"


ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Danny Phantump</title>
  <entry>
    <title>Pokemon Card Allocations are CHANGING...AGAIN!</title>
    <link href="https://www.youtube.com/watch?v=mFYq__N1eFM"/>
    <published>2026-12-18T20:30:35+00:00</published>
  </entry>
</feed>
"""

PG_HTML = """
<h2><a href="/3495264_play-pokemon-prize-pack-series-ten-revealed">Play! Pokémon Prize Pack Series Ten Revealed</a></h2>
<h2><a href="/3495264_play-pokemon-prize-pack-series-ten-revealed">Read more &raquo;</a></h2>
"""

SEREBII_HTML = """
<div class="post">
<h2><a href="/news/2026/16-December-2026.shtml">Wednesday: Pokémon TCG - Surging Sparks reprint</a></h2>
<p class="info"><span class="date">16-12-2026 01:00 GMT / 20:00 EST</span> by Serebii.</p>
<p>New Pokémon TCG reprint details.</p>
</div>
<div class="post">
<h2><a href="/news/2026/15-December-2026.shtml">Tuesday: Pokémon GO raid day</a></h2>
<p class="info"><span class="date">15-12-2026 01:00 GMT</span> by Serebii.</p>
<p>GO only.</p>
</div>
"""

X_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Costco queue dropping soon for Ascended Heroes Mini Tins - X</title>
<link>https://news.google.com/rss/articles/abc</link>
<pubDate>Thu, 17 Dec 2026 02:26:04 GMT</pubDate><source url="https://x.com">X</source></item>
</channel></rss>"""


def test_live_source_parsers_and_x_badges():
    yt = news.parse_atom(ATOM)
    assert yt[0]["title"].startswith("Pokemon Card Allocations")
    assert "youtube.com/watch" in yt[0]["link"]
    pg = news.parse_pokeguardian(PG_HTML)
    assert pg[0]["title"].startswith("Play! Pokémon Prize Pack")
    assert news.parse_pokeguardian(PG_HTML)[0]["link"].startswith("https://www.pokeguardian.com/")
    sb = news.parse_serebii(SEREBII_HTML)
    assert len(sb) == 1 and "Surging Sparks" in sb[0]["title"]
    month = news.parse_serebii_month(
        "<h2>Thursday: Pokémon TCG - Flowing Fists + Pokémon Masters EX</h2><p>19-11-2026 06:00 GMT</p>"
        "<h2>Sunday: Pokémon TCG Pocket - Community Week</h2><p>06-12-2026 06:00 GMT</p>",
        "https://www.serebii.net/news/2026/November.shtml")
    assert len(month) == 1 and "Flowing Fists" in month[0]["title"]
    assert news.clean_x_title("Walmart drop live - X") == "Walmart drop live"
    assert news.x_handle_of("hello", "https://x.com/PokemonRestocks/status/1") == "PokemonRestocks"

    cfg = {"news": {"feeds": [
        {"name": "X", "google": "site:x.com/PokemonRestocks when:7d", "kind": "deal",
         "via": "X", "assume_pokemon": True},
        {"name": "YouTube", "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCcWWKSAKzPkwGCr7B7QJ1hA",
         "format": "atom", "kind": "market", "via": "YouTube",
         "source_badge": "YouTube · Danny Phantump", "assume_pokemon": True},
        {"name": "PokéGuardian", "url": "https://www.pokeguardian.com", "format": "pokeguardian",
         "kind": "news", "source_badge": "PokéGuardian", "assume_pokemon": True},
        {"name": "Serebii", "url": "https://www.serebii.net/index2.shtml", "format": "serebii",
         "kind": "news", "source_badge": "Serebii"},
    ]}}

    def fetch(url):
        if "news.google.com" in url:
            return X_RSS
        if "youtube.com" in url:
            return ATOM
        if "pokeguardian.com" in url:
            return PG_HTML
        if "serebii.net" in url:
            return SEREBII_HTML
        raise RuntimeError(url)

    items, errors = news.collect(cfg, fetch=fetch)
    assert errors == []
    by_via = {}
    for it in items:
        by_via.setdefault(it["via"], []).append(it)
    assert by_via["X"][0]["title"] == "Costco queue dropping soon for Ascended Heroes Mini Tins"
    assert by_via["X"][0]["kind"] == "deal"
    assert by_via["X"][0]["drop"] is True
    assert by_via["YouTube"][0]["source"] == "YouTube · Danny Phantump"
    assert by_via["PokéGuardian"][0]["source"] == "PokéGuardian"
    assert by_via["Serebii"][0]["source"] == "Serebii"


INVEST_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>The Biggest Price Spikes in Pokemon This Week! - Reddit</title>
<link>https://news.google.com/rss/articles/invest1</link>
<pubDate>Thu, 17 Dec 2026 02:26:04 GMT</pubDate><source url="https://reddit.com">Reddit</source></item>
<item><title>Flowing Fists Booster Boxes UNDER msrp - Reddit</title>
<link>https://news.google.com/rss/articles/invest2</link>
<pubDate>Thu, 17 Dec 2026 03:26:04 GMT</pubDate><source url="https://reddit.com">Reddit</source></item>
<item><title>Localized Rip - Reddit</title>
<link>https://news.google.com/rss/articles/invest3</link>
<pubDate>Thu, 17 Dec 2026 04:26:04 GMT</pubDate><source url="https://reddit.com">Reddit</source></item>
</channel></rss>"""


def test_pokeinvesting_feed_stays_market_unless_retail_deal():
    cfg = {"news": {"feeds": [{
        "name": "Reddit",
        "google": "site:reddit.com/r/PokeInvesting when:7d",
        "kind": "market",
        "via": "Reddit",
        "assume_pokemon": True,
        "source_badge": "r/PokeInvesting",
    }]}}
    items, errors = news.collect(cfg, fetch=lambda url: INVEST_RSS)
    assert errors == []
    by_title = {i["title"]: i for i in items}
    spike = by_title["The Biggest Price Spikes in Pokemon This Week!"]
    assert spike["source"] == "r/PokeInvesting"
    assert spike["via"] == "Reddit"
    assert spike["kind"] == "market"
    deal = by_title["Flowing Fists Booster Boxes UNDER msrp"]
    assert deal["kind"] == "deal"
    assert "Localized Rip" not in by_title
    assert news.classify("Need advice on insanely lucky pull!", "market", reddit=False) == "market"
    assert news.classify("WALMART LOTTERY DECEMBER 21ST", "deal", reddit=True) == "deal"
    assert news.keep_investing("Is a 30th anniversary etb worth holding sealed?")
    assert news.keep_investing("The Biggest Price Spikes in Pokemon This Week!")
    assert not news.keep_investing("Hi I'm nobody I'm addicted to Pokemon")
    assert not news.keep_investing("Localized Rip")
    assert not news.keep_investing("Mail Day! What Did You Pick Up This Week?")


def test_icv2_parser_keeps_short_product_names():
    html = """
    <strong>Dont have an account? <a href="https://icv2.com/register">REGISTER</a></strong>
    <strong>Valentine's Box</strong><br><i>Release Date:&nbsp;January 15, 2027</i>
    """
    rows = calendar.parse_icv2(html)
    assert rows == [{"item": "Valentine's Box", "date": "2027-01-15", "kind": "release",
                     "region": "international", "source": "ICv2", "where": "Retail"}]
