"""Real product, card, and article images plus the Pokémon artwork theme."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from radar import cards, intel, market, news

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())
ROOT = Path(__file__).resolve().parent.parent


def test_digest_rows_include_tcgplayer_product_images():
    idx = {"source_updated": "2026-12-18T20:00:00+0000", "products": [
        {"id": 668496, "name": "Ascended Heroes Elite Trainer Box",
         "set": "Ascended Heroes", "price": 156.45, "url": "https://www.tcgplayer.com/product/668496/etb",
         "published": "2026-01-30", "main_set": True, "group": 2,
         "imageUrl": "https://tcgplayer-cdn.tcgplayer.com/product/668496_200w.jpg"},
    ]}
    rows = market.digest_rows(idx, CFG, months=14, now=datetime(2026, 12, 19, tzinfo=timezone.utc))
    etb = next(r for r in rows if r["type"] == "Elite Trainer Box")
    assert etb["product_id"] == 668496
    assert etb["image"] == "https://tcgplayer-cdn.tcgplayer.com/product/668496_200w.jpg"


def test_digest_rows_build_cdn_image_from_product_id_when_imageurl_missing():
    idx = {"products": [
        {"id": 668541, "name": "Ascended Heroes Booster Bundle",
         "set": "Ascended Heroes", "price": 40.0, "url": "https://www.tcgplayer.com/product/668541/bundle",
         "published": "2026-01-30", "main_set": True, "group": 2},
    ]}
    rows = market.digest_rows(idx, CFG, months=14, now=datetime(2026, 12, 19, tzinfo=timezone.utc))
    bundle = next(r for r in rows if r["type"] == "Booster Bundle")
    assert bundle["image"].endswith("/product/668541_200w.jpg")


def test_cards_build_keeps_rarebox_card_art():
    today = date(2026, 12, 19)
    d0 = cards.epoch_day(today)
    sets = [{"id": "me2", "name": "Phantasmal Flames", "series": "Mega Evolution",
             "releaseDate": "2025/11/14", "total": 130}]
    catalog = [{"id": "me2-130", "name": "Mega Charizard X ex", "number": "130",
                "rarity": "Mega Hyper Rare",
                "image": "https://images.pokemontcg.io/me2/130.png"}]
    hist = {"cards": {"130": {"holofoil": [[d0 - 40, 150.0], [d0, 200.0]]}}}

    def fetch(url):
        if url.endswith("/sets.json"):
            return sets
        if "/catalog/pokemon/sets/me2.json" in url:
            return catalog
        if url.endswith("/me2.json"):
            return hist
        raise AssertionError(url)

    top = cards.build(today, fetch=fetch)["chase"][0]["cards"][0]
    assert top["image"] == "https://images.pokemontcg.io/me2/130.png"


def test_rss_parser_keeps_article_thumbnails():
    xml = """<?xml version="1.0"?><rss><channel>
    <item>
      <title>Phantasmal Flames Booster Bundle restock</title>
      <link>https://example.com/deal</link>
      <pubDate>Sat, 19 Dec 2026 01:00:00 GMT</pubDate>
      <enclosure url="https://cdn.example.com/bundle.jpg" type="image/jpeg"/>
      <description>&lt;img src="https://cdn.example.com/ignored.jpg"&gt; Bundle is back.</description>
    </item>
    </channel></rss>"""
    rows = news.parse_rss(xml)
    assert rows[0]["image"] == "https://cdn.example.com/bundle.jpg"


def test_pricecharting_parser_keeps_card_photos():
    html = """
    <tr id="product-8244604" data-product="8244604">
      <td class="image"><img class="photo" src="https://storage.googleapis.com/images.pricecharting.com/abc123/60.jpg" /></td>
      <td class="title"><a href="/game/pokemon-prismatic-evolutions/umbreon-ex-161">Umbreon ex #161</a></td>
      <td class="price numeric used_price"><span class="js-price">$995.95</span></td>
      <td class="price numeric new_price"><span class="js-price">$3,898.08</span></td>
    </tr>
    """
    cards_found = intel.parse_pricecharting(html, "Prismatic Evolutions")
    assert cards_found[0]["image"] == "https://storage.googleapis.com/images.pricecharting.com/abc123/240.jpg"


def test_intel_attach_images_matches_sealed_and_chase_names():
    data = {
        "restocks": [{"item": "Pokemon TCG: Ascended Heroes Elite Trainer Box", "store": "Amazon", "price": 119.99}],
        "pokedata": [{"name": "Ascended Heroes Booster Bundle", "market": 35.98}],
        "pricecharting": [{"name": "Mega Gengar ex #284", "set": "Ascended Heroes", "ungraded": 584.14}],
        "cardmarket": [{"name": "Ascended Heroes Elite Trainer Box", "trend": 140.0}],
    }
    market_rows = [{
        "set": "Ascended Heroes", "type": "Elite Trainer Box",
        "image": "https://tcgplayer-cdn.tcgplayer.com/product/668496_200w.jpg",
    }, {
        "set": "Ascended Heroes", "type": "Booster Bundle",
        "image": "https://tcgplayer-cdn.tcgplayer.com/product/668541_200w.jpg",
    }]
    card_rows = [{
        "name": "Mega Gengar ex", "number": "284", "set": "Ascended Heroes",
        "image": "https://images.scrydex.com/pokemon/me2pt5-284/small",
    }]
    intel.attach_images(data, market_rows, card_rows)
    assert data["restocks"][0]["image"].endswith("668496_200w.jpg")
    assert data["pokedata"][0]["image"].endswith("668541_200w.jpg")
    assert data["cardmarket"][0]["image"].endswith("668496_200w.jpg")
    assert "me2pt5-284" in data["pricecharting"][0]["image"]


def test_page_shows_real_pokemon_artwork_and_tcg_images():
    html = (ROOT / "docs" / "index.html").read_text()
    for poke_id in ("6", "25", "197", "384", "94", "1000", "52", "251", "133"):
        assert f"official-artwork/{poke_id}.png" in html or f"sprites/pokemon/{poke_id}.png" in html
    assert "raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon" in html
    assert 'loading="lazy"' in html
    assert "tcgplayer-cdn.tcgplayer.com/product/" in html
    assert "assets/pocket.jpg" not in html
    assert "onerror" in html
    for section_id in (
        "feed-sec", "videos-sec", "cal-sec", "intel-sec", "hunt-sec",
        "cardmarket-sec", "gouge-sec", "video-modal", "news", "ceilings",
    ):
        assert f'id="{section_id}"' in html
    assert "youtube-nocookie.com/embed" in html
    assert 'id="refs"' in html
    assert "Where to look" not in html


def test_creature_thumbnails_are_framed_on_the_creature():
    """Every square thumbnail is cut around the creature's box, not a fixed spot near the top (Dec 23, 2026: bodies and faces were cut off).

    box = left, top, right, bottom of the creature in percent of its picture. Butcherdicadoris has none: his public pictures are cropped by hand."""
    import json
    from PIL import Image, ImageChops, ImageStat
    docs = ROOT / "docs"
    for c in json.loads((docs / "data" / "creatures.json").read_text())["creatures"]:
        if c["name"] == "Butcherdicadoris":
            continue
        assert len(c.get("box") or []) == 4, f"{c['name']} has no box"
        im = Image.open(docs / c["image"]).convert("RGB")
        w, h = im.size
        x0, y0, x1, y1 = c["box"][0] * w / 100, c["box"][1] * h / 100, c["box"][2] * w / 100, c["box"][3] * h / 100
        most = min(w, h)
        side = min(most, max((x1 - x0) * 1.16, (y1 - y0) * 1.16, most * .72))
        left = min(max((x0 + x1 - side) / 2, 0), w - side)
        top = min(max((y0 + y1 - side) / 2 if y1 - y0 <= side * .98 else y0 - side * .05, 0), h - side)
        want = im.resize((60, 60), box=(left, top, left + side, top + side))
        got = Image.open(docs / c["tile"]).convert("RGB")
        assert got.size == (400, 400), c["tile"]
        off = sum(ImageStat.Stat(ImageChops.difference(want, got.resize((60, 60)))).mean) / 3
        assert off < 6, f"{c['name']}: thumbnail isn't framed on its box (off by {off:.1f})"
