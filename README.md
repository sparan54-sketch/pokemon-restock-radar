<p align="center"><img src="assets/banner.svg" width="100%" alt="Pokémon Restock Radar banner"></p>

# Pokémon Restock Radar

Phone alerts when Pokémon TCG products are in stock **at MSRP**, online or in stores around central NJ.
It runs free on GitHub every 5 minutes. It only uses official store APIs and never buys anything:
an alert means "go check now."


<img src="assets/divider.svg" width="100%" alt="">

## ⚡ What it does

**Web page:** https://sparan54-sketch.github.io/pokemon-restock-radar/ (today's market check, the
gouge-check price list, and how to get alerts; refreshed daily).

- Checks **Best Buy** online stock, preorders, and in-store pickup stock at stores within 25 miles.
- Checks **Walmart** online stock for the items you list (optional, needs an approved Walmart key).
- Skips anything priced above MSRP (see the list in `config.yaml`) and anything sold by a
  third-party / resale seller.
- Alerts once per restock. If an item sells out and comes back, you get a new alert.
- Adds the **real market value** to every alert: TCGplayer's market price (based on recent
  sales) for that exact product, and how many times the store price it is.
- Sends a **daily market check** around 9 am Eastern: recent sets' sealed products ranked by how far
  TCGplayer market sits above retail, so you know what's worth hunting. This part works even before
  you set up a store key.
- **Live news and deals feed**, checked every hour: PokéBeach front-page news, ICv2, the TCGplayer
  seller blog, Google News searches, PokéGuardian, Serebii, X restock accounts, YouTube (Danny
  Phantump and TwicebakedJake), plus **r/PKMNTCGDeals** and **r/PokeInvesting** through Google News
  RSS (direct Reddit feeds are blocked). Each item stores a short plain-text summary so the takeaway
  is readable on the page. Market videos play in an in-app player. Deal pings require a retailer or
  sealed-product headline, and skip auctions, thefts, Coinbase and TCG Pocket noise. New deal posts
  also ping your phone.
- **Live restocks and market intel** on the page: Restockd Pokémon detections, PokéData sealed
  values, PriceCharting chase-card prices, Cardmarket euro sealed trends, and Discord community
  counts, written to `docs/data/intel.json` by the hourly job.
- **Release and drawing calendar** on the page, rebuilt from JustInBasil, PokeGuardian and the
  deals feed.
- Saves a **daily price snapshot** of sealed products (`history/sealed/`, about 20 KB a day), so
  alerts and the daily check show trends like "up 12% in 30d". A one-time backfill from TCGCSV
  archives can fill the last 30 days: `python -m radar.backfill`.
- Sends one "Radar is live" message on its first successful run, and warns you if a store
  check has been failing for about an hour.


<img src="assets/divider.svg" width="100%" alt="">

## 🎒 Setup (about 15 minutes)

All secrets go in **Settings > Secrets and variables > Actions > New repository secret**.
Never put keys in the code: this repo is public.

### 1. Phone alerts (pick one or both)

What a ping looks like:

> **Wild restock nearby! Best Buy**
> Pokémon TCG Phantasmal Flames Elite Trainer Box
> $54.99 (MSRP $59.99)
> TCGplayer market $156.45, 2.8x this price (up 12% in 30d)
> In store: Hamilton (Hamilton, 6 mi), LOW STOCK

**ntfy (easiest):** install the free **ntfy** app (iPhone or Android), tap **+**, and subscribe
to a topic name only you know (long and random, like `pokeradar-k3x9q2mwv7`). Anyone who knows
the topic name can read it, so don't share it. Add a secret:
- `NTFY_TOPIC` = that topic name

**Discord:** in your server, Channel settings > Integrations > Webhooks > New webhook > Copy URL.
- `DISCORD_WEBHOOK_URL` = that URL

### 2. Best Buy API key (free)

1. Go to developer.bestbuy.com and choose **Get API Key**.
2. **Use an email on your own domain.** Best Buy no longer issues keys to Gmail, Yahoo or other
   free email addresses.
3. Activate it from the email, then add a secret:
- `BESTBUY_API_KEY` = your key

### 3. Turn it on

Open the **Actions** tab. If GitHub asks, tap **I understand my workflows, enable them**.
Open **Restock radar**, tap **Run workflow**. Within a minute you should get "Radar is live."
After that it runs by itself every 5 minutes.

### 4. Walmart (optional)

Walmart's API needs an approved account at walmart.io (Affiliate program). If you get one, add
`WALMART_CONSUMER_ID`, `WALMART_KEY_VERSION`, and `WALMART_PRIVATE_KEY` (the whole PEM key), then
list the products to watch under `walmart: item_ids:` in `config.yaml` (the number at the end of a
walmart.com product link). This part follows Walmart's published request format but hasn't been
run against a live approved key yet, so expect a small fix the first time.


<img src="assets/divider.svg" width="100%" alt="">

## 🔧 Changing settings

Edit `config.yaml` on github.com (open it, tap the pencil, commit):
- `zip` and `radius_miles`: where to look in stores. This repo is public, so use a downtown ZIP near you, not your own.
- `area`: the name the web page shows for it.
- `msrp`: the price ceiling for each product type. **Update it when a new set launches**; prices
  have shifted between sets (ETBs ran $49.99 to $59.99 in 2025-26).
- `searches`: what to search Best Buy for.


<p align="center"><img src="assets/img_0501.jpg" width="420" alt=""></p>

<img src="assets/divider.svg" width="100%" alt="">

## 💰 Where market values come from

TCGplayer's own API is closed to new developers, so the radar uses **TCGCSV** (tcgcsv.com), a free
service that republishes TCGplayer's catalog and market prices once a day. The radar downloads
recent sets once a day (about 120 requests, within TCGCSV's rules) and keeps a local copy.
Market price = TCGplayer's figure from recent completed sales. When a store listing could be
several versions (for example "Mini Tin, styles may vary"), the alert shows the median and range.
Club-store bundles (Costco, Sam's Club) and multi-packs are left out of the comparison.

Card movers, chase cards and the chase card index come from **Rarebox Price History** (CC0 open
data built from TCGplayer prices via TCGCSV), which already has daily history, so those trends work
from day one. Every product and card links out to TCGplayer, eBay sold listings, PriceCharting,
plus one-tap Target, Best Buy, Walmart and Pokémon Center searches when you are hunting. The page is
a phone PWA: add it to the home screen, jump between News, Videos, Calendar, Hunting, Market and
Gouge Check, star a watchlist, and add upcoming drops to Apple Calendar.


<img src="assets/divider.svg" width="100%" alt="">

## 🧭 Honest limits

- **Speed:** GitHub runs every 5 minutes at best, and scheduled runs can start several minutes late.
  Drops that sell out in 2 minutes can still be missed.
- **Stores not covered:** Target, Pokémon Center, GameStop and Costco offer no public stock API and
  block automated checks; this tool doesn't try to get around that. Amazon's product API requires an
  Associates account with recent sales.
- **MSRP list:** it's a guide you maintain. An item that matches no type is alerted only if it's
  under $60 and marked "MSRP not on list, check."
- **Store stock is near real-time, not live:** a store can show stock that's already been grabbed.
- **Market values are daily and approximate:** one day behind at most, and matching a store's
  product name to TCGplayer's can miss. If there's no market line on an alert, no confident match
  was found. "Retail" in the daily check is the MSRP ceiling from `config.yaml`, not each product's
  exact MSRP.


<img src="assets/divider.svg" width="100%" alt="">

## 🗺️ Files

- `radar/` — the checker (`bestbuy.py`, `walmart.py`, `market.py`, `history.py`, `snapshot.py`, `backfill.py`, `site.py`, `calendar.py`, `drops.py`, `cards.py`, `news.py`, `msrp.py`, `notify.py`, `main.py`)
- `config.yaml` — your settings
- `.github/workflows/radar.yml` — the 5-minute schedule
- `.github/workflows/news.yml` — the hourly news and deals feed (`python scripts/fetch_news.py`)
- `.github/workflows/snapshot.yml` — the daily price snapshot (its daily commit also keeps the schedule active)
- `.github/workflows/keepalive.yml` — a monthly backup commit so GitHub never pauses the schedule
- `history/sealed/` — one CSV of sealed-product market prices per day
- `docs/` — the web page (GitHub Pages, branch `main`, folder `/docs`): weekly report and archive (`docs/reports/`), market data (`docs/data/market.json`), card market (`docs/data/cards.json`), news (`docs/data/news.json`), live intel (`docs/data/intel.json`), calendar (`docs/data/calendar.json`, `docs/data/calendar.ics`), PWA files (`manifest.webmanifest`, `sw.js`)
- `tests/` — run `pip install -r requirements.txt pytest && pytest`
