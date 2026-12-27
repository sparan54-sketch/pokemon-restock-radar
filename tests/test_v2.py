"""Tests for tab-collection MSRP, written prices, LIVE drops, noise scrubbing, calendar split, and ICS."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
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
    assert not news.is_drop_event("'You see their little face drop': The heartbreak of fake Pokemon cards")
    assert not news.is_drop_event(
        "Merry Christmas & Happy Holidays! We'll share any important restocks or drops!")
    assert news.is_drop_event("SAMS CLUB 30TH DROP LIVE")
    assert news.is_drop_event("Pokémon Center drop announced")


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


def test_cap_keeps_a_post_from_every_x_handle():
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    items = []
    for i in range(50):
        title = f"Walmart restock wave {i} Pokemon TCG Elite Trainer Box"
        items.append({
            "title": title, "link": f"https://x/{i}", "source": "X · @PokemonRestocks",
            "kind": "deal", "via": "X", "handle": "PokemonRestocks",
            "published": (now - timedelta(hours=i)).isoformat(timespec="minutes"),
            "key": news.key_of(title),
        })
    intel = {
        "title": "WALMART DRAWING NOW LIVE 30th Celebration Destined Rivals",
        "link": "https://x/intel", "source": "X · @PokemonTCGIntel",
        "kind": "deal", "via": "X", "handle": "PokemonTCGIntel",
        "published": (now - timedelta(days=5)).isoformat(timespec="minutes"),
        "key": news.key_of("WALMART DRAWING NOW LIVE 30th Celebration Destined Rivals"),
    }
    items.append(intel)
    kept = news._cap(items)
    assert any(i.get("handle") == "PokemonTCGIntel" for i in kept)


def test_serebii_items_are_kept_longer_than_the_default_window():
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    previous = [{
        "title": "Thursday: Pokémon TCG - Flowing Fists + Pokémon Masters EX",
        "link": "https://www.serebii.net/news/2026/19-November-2026.shtml",
        "source": "Serebii", "via": "Serebii", "kind": "news",
        "published": "2026-11-19T00:00+00:00",
        "first_seen": "2026-11-19T00:00+00:00",
        "key": news.key_of("Thursday: Pokémon TCG - Flowing Fists + Pokémon Masters EX"),
    }]
    kept, _ = news.merge(previous, [], now)
    assert kept and kept[0]["source"] == "Serebii"


def test_fetch_retries_transient_youtube_errors(monkeypatch):
    calls = {"n": 0}

    class Resp:
        def __init__(self, status, text=""):
            self.status_code = status
            self.text = text
        def raise_for_status(self):
            if self.status_code >= 400:
                raise news.requests.HTTPError(f"{self.status_code} Server Error")

    def fake_get(url, timeout=None, headers=None):
        calls["n"] += 1
        if calls["n"] < 3:
            return Resp(503)
        return Resp(200, ATOM)

    monkeypatch.setattr(news.time, "sleep", lambda *_: None)
    cfg = {"news": {"feeds": [{
        "name": "YouTube",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCcWWKSAKzPkwGCr7B7QJ1hA",
        "format": "atom", "kind": "market", "via": "YouTube",
        "source_badge": "YouTube · Danny Phantump", "assume_pokemon": True,
    }]}}
    session = news.requests.Session()
    monkeypatch.setattr(news.requests, "Session", lambda: session)
    monkeypatch.setattr(session, "get", fake_get)
    items, errors = news.collect(cfg)
    assert errors == []
    assert items and items[0]["via"] == "YouTube"
    assert calls["n"] == 3


def test_icv2_parser_keeps_short_product_names():
    html = """
    <strong>Dont have an account? <a href="https://icv2.com/register">REGISTER</a></strong>
    <strong>Valentine's Box</strong><br><i>Release Date:&nbsp;January 15, 2027</i>
    """
    rows = calendar.parse_icv2(html)
    assert rows == [{"item": "Valentine's Box", "date": "2027-01-15", "kind": "release",
                     "region": "international", "source": "ICv2", "where": "Retail"}]


RSS_WITH_BODY = """<?xml version="1.0"?><rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item>
  <title>Mega Lucario Z ex Premium Collection Revealed!</title>
  <link>https://pb/lucario</link>
  <pubDate>Sat, 19 Dec 2026 02:00:00 +0000</pubDate>
  <description>&lt;p&gt;A new collection hits stores March 6 for $39.99 with eight packs.&lt;/p&gt;</description>
  <content:encoded><![CDATA[<div>A new "Mega Lucario Z ex Premium Collection" will release on March 6th for $39.99! It will include eight booster packs.</div>]]></content:encoded>
</item>
</channel></rss>"""

ATOM_WITH_MEDIA = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <entry>
    <yt:videoId>mFYq__N1eFM</yt:videoId>
    <title>Pokemon Card Allocations are CHANGING...AGAIN!</title>
    <link href="https://www.youtube.com/watch?v=mFYq__N1eFM"/>
    <published>2026-12-18T20:30:35+00:00</published>
    <media:group>
      <media:thumbnail url="https://i.ytimg.com/vi/mFYq__N1eFM/hqdefault.jpg" width="480" height="360"/>
      <media:description>Demand for Pokemon cards changed how allocations work. Flowing Fists may ship in two waves.</media:description>
    </media:group>
  </entry>
</feed>
"""

PG_CARD_HTML = """
<article class="jw-news-post">
  <h2 class="jw-news-post__title">
    <a href="/3495264_play-pokemon-prize-pack-series-ten-revealed">Play! Pokémon Prize Pack Series Ten Revealed</a>
  </h2>
  <p class="jw-news-post__meta"><span class="jw-news-date">17 Dec 2026</span></p>
  <div class="jw-news-post__lead jw-news-post__lead--short"><p>More Mega Evolution!</p></div>
</article>
"""

PG_ARTICLE_HTML = """
<html><body>
<p>Play! Pokemon Prize Pack Series Ten (10) got revealed and it features more 2026 Mega Evolution sets as expected. It will officially be available on January 1, 2027 at participating Play! Pokemon retail locations.</p>
<p>Series 10 features cards from Phantasmal Flames to Pitch Black.</p>
</body></html>
"""

SEREBII_TCG_HTML = """
<div class="post">
<h2><a href="/news/2026/16-December-2026.shtml">Wednesday: Pokémon TCG - Surging Sparks reprint</a></h2>
<p class="info"><span class="date">16-12-2026 01:00 GMT / 20:00 EST</span> by Serebii.</p>
<p>This update will be amended throughout the day so be sure to check back.</p>
<div class="subcat"><h3>In The TCG Department</h3>
<p class="title">Surging Sparks reprint</p>
<p>Surging Sparks booster boxes are being reprinted for January retail. Stores should see extra Elite Trainer Boxes in the same wave.</p>
</div>
</div>
"""


def test_plain_text_strips_html_and_clips_summary():
    raw = "<p>Walmart cut the <b>Destined Rivals</b> ETB to $49.97.&nbsp;That's under market.</p>"
    text = news.plain_text(raw)
    assert "<" not in text and "Destined Rivals" in text
    clipped = news.clip_summary(text + " " + ("extra " * 80), 80)
    assert len(clipped) <= 83
    assert clipped.endswith("…") or len(clipped) <= 80


def test_rss_and_atom_keep_readable_snippets_and_video_fields():
    rss = news.parse_rss(RSS_WITH_BODY)
    assert rss[0]["summary"]
    assert "March 6" in rss[0]["summary"]
    assert "<" not in rss[0]["summary"]
    yt = news.parse_atom(ATOM_WITH_MEDIA)
    assert yt[0]["video_id"] == "mFYq__N1eFM"
    assert "hqdefault.jpg" in yt[0]["thumbnail"]
    assert "allocations" in yt[0]["summary"].lower()
    assert yt[0]["published"].startswith("2026-12-18")


def test_pokeguardian_and_serebii_keep_dates_and_blurbs():
    pg = news.parse_pokeguardian(PG_CARD_HTML)
    assert pg[0]["title"].startswith("Play! Pokémon Prize Pack")
    assert pg[0]["published"].startswith("2026-12-17")
    assert "Mega Evolution" in pg[0]["summary"]
    article = news.summary_from_html(PG_ARTICLE_HTML, "Play! Pokémon Prize Pack Series Ten Revealed")
    assert "January 1, 2027" in article
    sb = news.parse_serebii(SEREBII_TCG_HTML)
    assert sb and "Surging Sparks" in sb[0]["title"]
    assert "Elite Trainer Boxes" in sb[0]["summary"]
    assert "amended throughout the day" not in sb[0]["summary"]


def test_collect_stores_summaries_for_news_deals_and_investing():
    cfg = {"news": {"feeds": [
        {"name": "PokéBeach", "url": "https://pb", "kind": "news", "assume_pokemon": True},
        {"name": "YouTube", "url": "https://www.youtube.com/feeds/videos.xml?channel_id=abc",
         "format": "atom", "kind": "market", "via": "YouTube",
         "source_badge": "YouTube · Danny Phantump", "assume_pokemon": True},
        {"name": "PokéGuardian", "url": "https://www.pokeguardian.com", "format": "pokeguardian",
         "kind": "news", "source_badge": "PokéGuardian", "assume_pokemon": True},
        {"name": "Reddit", "google": "site:reddit.com/r/PokeInvesting when:7d",
         "kind": "market", "via": "Reddit", "assume_pokemon": True, "source_badge": "r/PokeInvesting"},
    ]}}

    invest = """<?xml version="1.0"?><rss><channel>
    <item><title>Is a 30th anniversary etb worth holding sealed? - Reddit</title>
    <link>https://news.google.com/rss/articles/invest1</link>
    <pubDate>Thu, 17 Dec 2026 02:26:04 GMT</pubDate>
    <description>Collectors are asking if sealed 30th Celebration ETBs are worth holding through reprints.</description>
    <source url="https://reddit.com">Reddit</source></item>
    </channel></rss>"""

    def fetch(url):
        if url == "https://pb":
            return RSS_WITH_BODY
        if "youtube.com" in url:
            return ATOM_WITH_MEDIA
        if "pokeguardian.com" in url and "/3495264_" not in url:
            return PG_CARD_HTML
        if "/3495264_" in url:
            return PG_ARTICLE_HTML
        if "news.google.com" in url:
            return invest
        raise RuntimeError(url)

    items, errors = news.collect(cfg, fetch=fetch)
    assert errors == []
    by_title = {i["title"]: i for i in items}
    beach = by_title["Mega Lucario Z ex Premium Collection Revealed!"]
    assert "March 6" in beach["summary"]
    video = by_title["Pokemon Card Allocations are CHANGING...AGAIN!"]
    assert video["video_id"] == "mFYq__N1eFM"
    assert video["thumbnail"]
    assert "allocations" in video["summary"].lower()
    guardian = by_title["Play! Pokémon Prize Pack Series Ten Revealed"]
    assert "January 1, 2027" in guardian["summary"]
    investing = by_title["Is a 30th anniversary etb worth holding sealed?"]
    assert "sealed 30th Celebration" in investing["summary"]


def test_merge_keeps_previous_summary_when_fresh_item_has_none():
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    previous = [{
        "title": "Heroic Charge Tin revealed",
        "link": "https://www.pokeguardian.com/1",
        "source": "PokéGuardian",
        "published": "2026-12-18T00:00+00:00",
        "kind": "news",
        "via": "PokéGuardian",
        "key": news.key_of("Heroic Charge Tin revealed"),
        "summary": "The Heroic Charge Tin includes a promo card and two booster packs.",
        "first_seen": "2026-12-18T00:00+00:00",
    }]
    fresh = [{
        "title": "Heroic Charge Tin revealed",
        "link": "https://www.pokeguardian.com/1",
        "source": "PokéGuardian",
        "published": "2026-12-18T00:00+00:00",
        "kind": "news",
        "via": "PokéGuardian",
        "key": news.key_of("Heroic Charge Tin revealed"),
        "summary": "",
    }]
    kept, new = news.merge(previous, fresh, now)
    assert new == []
    assert "promo card" in kept[0]["summary"]


def test_page_keeps_live_intel_in_app_without_source_directory():
    html = (Path(__file__).resolve().parent.parent / "docs" / "index.html").read_text()
    assert "Sources, intel" not in html
    assert 'href="#look"' not in html
    assert "Where to look" not in html
    assert "Market videos" in html or "Market Videos" in html
    assert "youtube-nocookie.com/embed" in html
    assert "summary" in html
    assert "data-kind=\"videos\"" in html or 'data-kind="videos"' in html
    assert "r/PokeInvesting" in html
    assert "r/PKMNTCGDeals" in html
    assert "intel.json" in html
    assert "Cardmarket" in html
    assert "Restockd" in html
    assert 'id="refs"' in html


def test_page_uses_pokedex_tcg_theme_without_dropping_live_sections():
    html = (Path(__file__).resolve().parent.parent / "docs" / "index.html").read_text()
    for token in ("#DC0A2D", "#FFCB05", "#2A75BB", "#1B3B6F"):
        assert token in html
    assert 'class="pokedex"' in html
    assert 'id="leds"' in html
    assert 'id="icon-pokeball"' in html
    assert 'id="icon-greatball"' in html
    assert 'id="icon-ultraball"' in html
    assert 'id="icon-masterball"' in html
    assert "prefers-reduced-motion" in html
    assert "Master Catch" in html
    assert "Gouge Alert" in html
    for section_id in (
        "feed-sec", "videos-sec", "cal-sec", "intel-sec", "hunt-sec",
        "cardmarket-sec", "gouge-sec", "video-modal", "news", "ceilings",
    ):
        assert f'id="{section_id}"' in html
    assert 'data-kind="deal"' in html
    assert 'data-kind="drop"' in html
    assert 'data-kind="market"' in html
    assert 'data-kind="reddit"' in html
    assert 'data-kind="x"' in html
    assert "youtube-nocookie.com/embed" in html
    assert "intel.json" in html
    assert "calendar.json" in html
