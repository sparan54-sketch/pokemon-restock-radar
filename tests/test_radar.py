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
    assert len(store_calls) == 1 and store_calls[0][1]["postalCode"] == "08638"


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
    assert len(msgs) == 1 and "In stock nearby" in msgs[0][0]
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
    assert len(msgs) == 1 and msgs[0][0].startswith("9 Pokemon restocks")
