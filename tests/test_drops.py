"""Inline drop details, pointer-copy bans, and news takeaways."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from radar import calendar, drops, news

ROOT = Path(__file__).resolve().parent.parent
POINTER_BITS = (
    "listed on",
    "calendar says",
    "via Pikawiz",
    "Date listed",
    "says January",
    "says Saturday",
)


def test_catalog_enriches_every_known_upcoming_drop():
    names = [
        "Prize Pack Series 10",
        "Valentine's Box",
        "Flowing Fists prerelease events begin",
        "Pokémon Day 2027 Collection",
        "Mega Evolution: Flowing Fists",
        "Flowing Fists",
        "Mega Rayquaza ex Premium Tournament Collection",
        "MEGA x MEGA Parade (Japan only)",
        "MEGA Attack Special Set (Japan only)",
        "Pokémon ex★ series: Magma Heartbeat, Aurora Ripples and Lightning Impact (Japan)",
    ]
    for name in names:
        row = drops.enrich({"item": name, "date": "2027-01-01", "where": "Retail"})
        assert row.get("contents"), name
        assert row.get("price") or row["contents"] == drops.UNANNOUNCED, name
        assert row.get("image"), name
        blob = " ".join(str(row.get(k) or "") for k in ("note", "contents", "where", "price"))
        for bit in POINTER_BITS:
            assert bit.lower() not in blob.lower(), (name, bit)


def test_unknown_drop_says_unannounced_instead_of_pointing_elsewhere():
    row = drops.enrich({
        "item": "Mystery Collection Box",
        "note": "Date listed on Pokémon.com",
    })
    assert row["contents"] == drops.UNANNOUNCED
    assert "listed on" not in (row.get("note") or "").lower()


def test_weekly_report_drops_show_contents_and_prices_inline():
    report = json.loads((ROOT / "docs" / "reports" / "2026-12-18.json").read_text())
    items = [d["item"] for d in report["drops"]]
    for needed in (
        "Valentine's Box",
        "Flowing Fists prerelease events begin",
        "Pokémon Day 2027 Collection",
        "Mega Evolution: Flowing Fists",
        "Mega Rayquaza ex Premium Tournament Collection",
        "MEGA x MEGA Parade (Japan only)",
    ):
        assert needed in items
    blob = json.dumps(report["drops"])
    for bit in POINTER_BITS:
        assert bit not in blob
    for drop in report["drops"]:
        assert drop.get("contents"), drop["item"]
        assert drop.get("price") or drop["contents"] == drops.UNANNOUNCED
        assert drop.get("image"), drop["item"]


def test_calendar_build_attaches_inline_product_details():
    justin = """
    <h2>Release Calendar (International)</h2>
    <ul>
    <li>January 15th, 2027 - Valentine's Box</li>
    <li>February 6th, 2027 - Flowing Fists</li>
    </ul>
    <h2>Release Calendar (Japan)</h2>
    <ul></ul>
    """
    built = calendar.build(
        fetch=lambda url: justin,
        news_items=[],
        previous={},
        now=datetime(2026, 12, 19, tzinfo=timezone.utc),
        include_local=False,
    )
    by_item = {r["item"]: r for r in built["releases"]}
    box = next(r for r in built["releases"] if "Valentine" in r["item"])
    assert "Collect & Share" in box["contents"]
    assert "$14.99" in box["price"]
    fists = next(r for r in built["releases"] if r["item"] == "Flowing Fists")
    assert "Mega Lucario Z" in fists["contents"]
    pre = next(r for r in built["releases"] if "prerelease" in r["item"].lower())
    assert "Build & Battle" in pre["contents"]
    assert "prerelease" in " ".join(by_item).lower() or any(
        "prerelease" in r["item"].lower() for r in built["releases"]
    )


def test_drawing_titles_drop_outbound_urls():
    drawings = calendar.drawings_from_items([
        {"title": "WALMART LOTTERY DECEMBER 21ST Full draw page: https://t.co/abc123 #Pokemon",
         "published": "2026-12-18T21:59+00:00", "store": "Walmart",
         "summary": "30th Celebration Binder Collection $39.97 and Destined Rivals ETB $69.97",
         "price": 39.97, "link": "https://r/l", "kind": "deal", "via": "Reddit"},
    ], today=datetime(2026, 12, 19).date())
    assert drawings
    assert "http" not in drawings[0]["item"]
    assert "t.co" not in drawings[0]["item"]
    assert "Binder Collection" in drawings[0]["contents"]
    assert drawings[0]["price"] == "$39.97"


def test_takeaway_replaces_title_only_summaries():
    item = {
        "title": "Phantasmal Flames Booster Bundles are back under market price at Amazon",
        "summary": "Phantasmal Flames Booster Bundles are back under market price at Amazon",
        "store": "Amazon",
        "kind": "deal",
        "msrp_tag": "unknown",
    }
    text = news.takeaway(item)
    assert text != item["title"]
    assert "Amazon" in text
    assert news.readable_takeaway(text, item["title"])
    assert text.lower() != "deal"


def test_takeaway_never_returns_a_bare_label_or_repeated_headline():
    samples = [
        {"title": "Best Pokémon TCG deal: Delta Reign Booster Bundles are closer to market price just in time for Christmas",
         "summary": "deal", "kind": "deal", "source": "Mashable"},
        {"title": "A dentist is now accepting Pokémon TCG trades to pay for dental procedures",
         "summary": "A dentist is now accepting Pokémon TCG trades to pay for dental procedures",
         "kind": "news", "source": "GoNintendo"},
        {"title": "Pokemon TCG Collectors Are Paying Over $20,000 for One Classic Set, and Prices Are Still Climbing",
         "summary": "$20000.00", "kind": "news", "source": "ComicBook.com"},
        {"title": "Sell or Hold 30th Anniversary Charizard?",
         "summary": "sealed and market discussion", "kind": "market", "source": "r/PokeInvesting"},
        {"title": "The Pokémon TCG 30th Celebration Poster Collection is back under $40 at Amazon",
         "summary": "Amazon · $40.00 · above the store ceiling · deal", "kind": "deal",
         "store": "Amazon", "price": 40.0, "msrp_tag": "over_msrp"},
    ]
    for item in samples:
        text = news.takeaway(item)
        assert news.readable_takeaway(text, item["title"]), (item["title"], text)
        assert text != item["title"]
        assert text.lower() not in {"deal", "news", "market"}


def test_page_shows_drop_details_without_source_cta():
    html = (ROOT / "docs" / "index.html").read_text()
    assert "function dropCard" in html
    assert "d.contents" in html
    assert 'class="source-link"' not in html
    assert ">Source</a>" not in html
    report = (ROOT / "docs" / "reports" / "2026-12-18.json").read_text()
    assert "listed on Pokémon.com" not in report
    assert "via Pikawiz" not in report


def test_everything_from_elsewhere_links_to_its_source():
    """Links were on the page Dec 18, 2026 and dropped by the next morning's rewrite (#7). Joe wants them kept."""
    html = (ROOT / "docs" / "index.html").read_text()
    # headlines open their story, and each row has a button naming where it goes
    assert '<a class="headline" href="${esc(i.link)}"' in html
    assert "openLink(i.link, opener(i.via, i.source))" in html
    # drops, calendar dates and restocks
    assert html.count("${eventLink(d)}") == 2
    assert "restockLink(r)" in html.split('$("intel-restocks")')[1][:400]
    # prices and communities
    for site in ("See it on TCGplayer", "See it on PriceCharting", "See it on Cardmarket", "Join the Discord"):
        assert site in html


def test_header_actions_are_real_links():
    html = (ROOT / "docs" / "index.html").read_text()
    foot = html.split('class="dex-foot"')[1].split("</nav>")[0]
    assert "MSRP scanner online" not in html
    for target in ("gouge-sec", "intel-sec"):
        assert f'href="#{target}"' in foot
        assert f'id="{target}"' in html


def test_failed_pictures_do_not_squish_the_text():
    """When a picture won't load, its row must drop the picture-sized column (Dec 19, 2026: one word per line)."""
    html = (ROOT / "docs" / "index.html").read_text()
    assert "p.classList.remove('has-art','has-thumb');this.remove()" in html


def test_creatures_and_suggestion_box():
    import json
    html = (ROOT / "docs" / "index.html").read_text()
    for token in ('id="poki-sec"', 'href="#poki-sec"', 'id="poki-form"', "data/creatures.json", "rpc/poki_suggest"):
        assert token in html
    creatures = json.loads((ROOT / "docs" / "data" / "creatures.json").read_text())["creatures"]
    assert len(creatures) >= 7
    numbers = [c["no"] for c in creatures]
    assert numbers == sorted(set(numbers), reverse=True)
    for c in creatures:
        assert sum(v for k, v in c["stats"].items() if k != "Total") == c["stats"]["Total"], c["name"]
        for pic in (c["image"], c["tile"]):
            assert (ROOT / "docs" / pic).exists(), pic


def test_suggestion_box_is_a_fold_above_the_creatures():
    """The owner asked for this on Dec 22, 2026: closed by default, above the grid, opened by a #poki-suggest link."""
    html = (ROOT / "docs" / "index.html").read_text()
    assert '<details class="poki-box" id="poki-suggest">' in html
    assert html.index('id="poki-suggest"') < html.index('id="poki-grid"')
    assert '$("poki-suggest").open = true' in html


def test_creatures_sent_from_the_machine():
    """Guests of the creature machine send a finished creature through a #poki-send link (Dec 22, 2026)."""
    html = (ROOT / "docs" / "index.html").read_text()
    for token in ('id="poki-gift"', 'id="poki-gift-x"', '"poki_send_creature"', '"#poki-send="', 'addEventListener("hashchange", openGift)'):
        assert token in html
    assert html.index('id="poki-gift"') < html.index('id="poki-suggest"')
    # what a stranger wrote is only ever set as text
    for part in ("name", "looks", "weird"):
        assert f'$("poki-gift-{part}").innerHTML' not in html


def test_suggestion_box_has_no_name_field():
    """The owner wants names to be random: anyone who wants a certain one writes it in the idea (Dec 22, 2026)."""
    html = (ROOT / "docs" / "index.html").read_text()
    assert 'id="poki-name"' not in html and '$("poki-name")' not in html
    assert "If you want a certain one, put it in your idea." in html
