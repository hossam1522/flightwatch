# ✈️ FlightWatch

**Watch a route, not a browser tab.** Define the airports, an approximate date window and the price you are willing to pay — FlightWatch checks it on a schedule and messages you when a fare shows up.

Zero dependencies. No scraping. No API key needed to start. Runs for free on GitHub Actions.

[![tests](https://github.com/hossam/flightwatch/actions/workflows/tests.yml/badge.svg)](https://github.com/hossam/flightwatch/actions/workflows/tests.yml)
[![python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)](pyproject.toml)
[![dependencies](https://img.shields.io/badge/runtime%20dependencies-0-brightgreen)](pyproject.toml)
[![license](https://img.shields.io/badge/license-MIT-black)](LICENSE)

---

## Why another fare watcher?

Most of them want a subscription, an account, or your email. This one is a few thousand lines of standard-library Python you can read in an afternoon, run on a cron, and point at any provider you like.

- **No dependencies.** `tomllib`, `sqlite3`, `urllib`, `argparse`. Nothing to `pip install`, nothing to break.
- **No key to get started.** The Ryanair provider calls the same public JSON endpoint their own website uses. Add Travelpayouts (free token) when you want more airlines.
- **It remembers.** Fares and alerts live in SQLite, so you get *"lowest price in 21 days"*, not the same fare six times a day.
- **Runs free.** One GitHub Actions workflow, state cached between runs, alerts over Telegram/ntfy/Discord/webhook.
- **Or run it as a Telegram bot.** `flightwatch bot` gives every user a private chat: create alerts with buttons, `/interval` to choose how often, alerts pushed to the chat. Self-hosted, one process, no web server.
- **Polite by design.** Sequential requests, retries with backoff, a pause between routes, and a cooldown between alerts.
- **Real calendar coverage.** For a known route it asks Ryanair for *every day of the month* (28 fares), not the handful of "best" fares a list endpoint decides to return. "Any day in February under €50" actually sees all 28 days.

## What it looks like

Real output from a run against live Ryanair data:

```
▸ Rome in February
MAD → FCO  (Roma Fiumicino)
🗓 Sun 21 Feb 2027 → Fri 26 Feb 2027 · 5 nights
💸 €44.98 per traveller · within your €45.00 cap
🛫 Ryanair FR5315 · departs 06:25
🔎 https://www.google.com/travel/flights?q=Flights+from+MAD+to+FCO+on+2027-02-21+through+2027-02-26

(dry run: 1 alert(s) not sent)
1 alert · 1 fare checked · 1 watch · 0.6s
```

## How it works

```
config.toml ──▶ providers ──▶ filter (dates, route, budget, trip length)
                                   │
                                   ▼
                        rank by price ──▶ compare with SQLite history
                                   │
                                   ▼
                     new fare or real drop ──▶ Telegram / ntfy / Discord / webhook
```

Details, data model and the alert policy: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quickstart

```bash
git clone https://github.com/hossam/flightwatch
cd flightwatch

pip install -e .                    # or: pipx install .
flightwatch init                    # writes config.toml
$EDITOR config.toml                 # set routes, dates, max price

flightwatch check --dry-run         # see what it finds, send nothing
flightwatch test-notify             # prove your channel works
flightwatch check                   # for real
```

Python 3.11+ is the only requirement — there is nothing else to install. Editable install keeps the checkout live, so `git pull` updates the command. `python -m flightwatch …` works identically once installed.

## Configuration

`config.toml` — two sections: `[defaults]` and one `[[watch]]` per thing you want to track.

```toml
[defaults]
currency = "EUR"
providers = ["ryanair"]
cooldown_hours = 12
drop_percent = 15
max_alerts = 3

[[watch]]
name = "Rome in February"
from = "MAD"
to = ["FCO", "CIA"]
date_from = 2027-02-01
date_to = 2027-02-28
round_trip = true
trip_days = [3, 5]
max_price = 45

# Open-jaw: out to Rome, back from Milan
[[watch]]
name = "Roma y vuelta desde Milán"
from = "MAD"
to = "FCO"
return_from = "MXP"
date_from = 2027-02-01
date_to = 2027-02-28
round_trip = true
trip_days = [3, 6]
max_price = 90

[[watch]]
# Only leave Thursday to Sunday, last week of December
[[watch]]
name = "Praga en Nochevieja"
from = "MAD"
to = "PRG"
date_from = 2026-12-25
date_to = 2026-12-31
depart_weekdays = "jue-dom"
max_price = 90

# A whole country: any Italian airport
[[watch]]
name = "Italia en marzo"
from = "MAD"
to = "IT"
date_from = 2027-03-01
date_to = 2027-03-31
max_price = 60

# Anywhere in Spain to Rome
[[watch]]
name = "Roma desde España"
from = "ES"
to = "FCO"
date_from = 2027-03-01
date_to = 2027-03-31
max_price = 70

[[watch]]
name = "Surprise me from Madrid"   # no `to` = anywhere the provider flies
from = "MAD"
date_from = 2027-03-01
date_to = 2027-03-31
max_price = 25
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | `watch-<n>` | Label used in alerts and history |
| `from` | IATA, list or country | **required** | Departure airport(s); a country (`ES`) expands to its 6 main airports |
| `to` | IATA, list, country, `"ANY"` or omitted | anywhere | Destination(s); a country (`IT`) = any Italian airport |
| `date_from` / `date_to` | `YYYY-MM-DD` | **required** | Outbound departure window |
| `max_price` | number | none | Per-traveller budget; omit for "any price" |
| `round_trip` | bool | `false` | Require a return leg |
| `trip_days` | int or `[min, max]` | none | Nights away; required with `round_trip` |
| `return_from` | IATA | none | Open-jaw: fly back from another airport (needs `round_trip` + `trip_days`) |
| `depart_weekdays` | `"lun-jue"`, `"finde"`, list | any | Only fly out on those days; the return follows `trip_days` |
| `providers` | list | `["ryanair"]` | Fare sources to query |
| `cooldown_hours` | number | `12` | Quiet period between repeat alerts |
| `drop_percent` | number | `15` | Minimum fall (vs last alert) to re-notify |
| `max_alerts` | int | `3` | Cheapest N fares per watch per run |
| `currency` | string | inherited | 3-letter code sent to providers |
| `market` | string | `en-gb` | Provider market, for localized names |
| `adults` | int | `1` | Travellers (Amadeus only; prices are per person) |
| `state` | path | `.state/flightwatch.sqlite3` | SQLite file, relative to the config |

Unknown keys are a hard error, with a suggestion: `maxprice` → *"did you mean 'max_price'?"*. A watcher that silently ignores a typo is worse than one that refuses to start.

## Providers

| Name | Key | Coverage | Status |
|---|---|---|---|
| `ryanair` | none | Live Ryanair fares: **every day of the month** for a known route, cheapest-50 for "anywhere" | Live, exercised in CI fixtures |
| `travelpayouts` | `TRAVELPAYOUTS_TOKEN` | Cached fares, all airlines, also "anywhere" | Free token, 300 req/min, data 2–7 days old |
| `amadeus` | `AMADEUS_CLIENT_ID`, `AMADEUS_CLIENT_SECRET` | Amadeus Self-Service offers | Legacy: signups closed in July 2026, kept for existing keys |

Adding a provider is one file and one registry line — see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#adding-a-provider).

**Getting paid: Partner ID (the old "marker").** Travelpayouts assigns it automatically when you sign up — no creation needed — and shows it in the lower-left corner of the dashboard. Set it as `TRAVELPAYOUTS_MARKER` and every alert link carries it, so a booking within the 30-day cookie window is credited to you:

```bash
export TRAVELPAYOUTS_MARKER=123456
export TRAVELPAYOUTS_SUBID=telegram_bot   # optional: "marker=123456.telegram_bot"
```

The SubID splits statistics by surface (`telegram_bot`, `channel`, `web`), and only letters, digits and `_` are allowed. Without the marker the links work but nobody gets paid.

**What Travelpayouts data is (and isn't).** It is Aviasales' own cache of fares its users found in the last few days (2–7 day TTL), for any airline, plus the agency that found them — the `gate` field (`Kiwi.com`, `Clickavia`, `Tickets`…), which the alert shows as "vía Kiwi.com". It is **not** Skyscanner's or Kiwi's inventory: those are separate metasearch engines with partner-only APIs. "Anywhere" works, but only near-term (roughly the next weeks), because that is all the cache holds; for a future month pick a destination or let Ryanair handle it. Token: `travelpayouts.com` → profile → API token.

## Notifications

Set whichever you want; every configured channel gets the alert, and one failing channel never blocks the others.

| Channel | Environment |
|---|---|
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| ntfy | `NTFY_TOPIC`, optionally `NTFY_SERVER`, `NTFY_TOKEN` |
| Discord | `DISCORD_WEBHOOK_URL` |
| Generic webhook / Slack | `WEBHOOK_URL` (POSTs `{"text": ...}`) |

```bash
export TELEGRAM_BOT_TOKEN=123:abc TELEGRAM_CHAT_ID=42
python -m flightwatch test-notify
```

## Telegram bot

The repo ships a bot that wraps the same engine in a chat. Each user talks to it privately, creates watches with buttons, and gets alerts pushed into the chat — no app, no store, no account.

```bash
# 1. Talk to @BotFather in Telegram → /newbot → copy the token
export TELEGRAM_BOT_TOKEN=123456:AAH…

# 2. Run it (long polling, no public URL needed)
python -m flightwatch bot --data-dir ./bot-data
```

Docker equivalent:

```bash
docker build -t flightwatch:latest .
docker run -d --name flightwatch-bot --restart unless-stopped \
  -e TELEGRAM_BOT_TOKEN=123456:AAH… \
  -v "$PWD/bot-data:/data" flightwatch:latest bot --data-dir /data
```

What a user sees:

```
/new
  ¿Desde qué aeropuerto sales?           → Madrid   (or España; "Mal" → buttons)
  ¿Es Málaga (Costa del Sol) (AGP)?      → [Sí, es esa] [No, busco otra]   ← only when it had to guess
  ¿A dónde vamos?  Salida: Madrid ✅     → Roma   (or Italia, or «Donde sea»)
  ¿Para qué mes?                         → marzo · marzo 2027 · 2027-03 · 03/2027
                                           or the quick months, or 📅 Calendario
  ¿Todo el mes o unos días?              → [Todo el mes] [Primera semana] [Última semana] [Otras fechas]
  ¿Algún día de salida preferido?        → [Cualquier día] [Lun–Jue] [Vie–Lun] [Fin de semana]
  ¿Presupuesto máximo por persona?       → 45
  ¿Ida y vuelta o solo ida?              → [Solo ida] [3-5 noches] [6-8 noches]
  ✅ Alerta guardada — MAD → FCO · mar 2027
```

| Command | What it does |
|---|---|
| `/new` | Create a watch step by step: city, country or half a word — ambiguous input comes back as buttons |
| `/list` | See your watches; pause, search, delete, **edit** (price, dates, departure days) or **share** one |
| `/check` | Run every active watch right now |
| `/status` | Interval, active alerts, which providers are ready, last check, best price seen |
| `/borrar` | Delete your alerts, price history and registration |
| `/stats` | Admin only: users, active alerts and where they came from |
| `/interval 60` | How often that chat is checked (30–1440 min) |
| `/historial [n]` | Prices already seen per watch, or the last 12 fares of watch `n` with their low |
| `/cancel`, `/help` | Stop a half-finished flow, or see the command list |

Design notes that matter when you self-host it:

- **One process, two threads.** Long polling for conversations, a scheduler thread that wakes every minute and checks the chats whose interval elapsed.
- **Per-chat isolation.** Subscriptions live in `bot-data/bot.sqlite3`; fare history and alert dedupe live in `bot-data/chats/<chat_id>.sqlite3`. Two users watching the same route never share alert state, and no watch name leaks into another chat.
- **Alerts in Spanish, CLI in English.** Rendering is localised (`lang="es"` for the bot); the CLI and webhooks stay English by default.
- **Failures don't go silent.** An alert is only marked as announced when a channel accepted it, so a Telegram outage means a retry next cycle, not a lost fare.
- **Quiet hours mute, they never hold.** `QUIET_HOURS=23-8` sends alerts with `disable_notification`, so a 4 a.m. fare is delivered instantly and silently — holding it until morning would cost the deal, and anyone who wants silence can mute the chat in Telegram.
- **"Still looking".** A chat whose alerts have not fired in a week gets one message with the best price seen so far — silence reads as broken.
- **Sharing.** `/list` → 🔗 creates `t.me/<bot>?start=w_<token>`; whoever opens it gets a copy of the watch in their own chat, with no access to yours.
- **Health and watchdogs.** `flightwatch healthcheck` is the Docker `HEALTHCHECK`; if polling and the scheduler both go quiet for `WATCHDOG_STALE_SECONDS` (900 by default), the admin chat gets a message.

## Using this commercially

The code is MIT; the **data** is not yours to resell. Every provider declares a licence, and `FLIGHTWATCH_MODE=commercial` runs only the ones that allow it:

| Provider | Licence | What it means for a paid product |
|---|---|---|
| `travelpayouts` | official — affiliate programme | Allowed. Set `TRAVELPAYOUTS_MARKER` so the deep links carry your partner id and you get paid for the booking. |
| `amadeus` | official — enterprise contract | Fine with a contract; Self-Service signups closed in 2026. |
| `ryanair` | unofficial | A public endpoint of ryanair.com with **no licence for redistribution**. Personal use only: commercial mode skips it and says so. |

```bash
FLIGHTWATCH_MODE=commercial flightwatch providers   # ryanair shows as "blocked"
FLIGHTWATCH_MODE=commercial flightwatch check        # ryanair is skipped, travelpayouts runs
```

If you ever want to charge for this, the honest ladder is:

1. **Travelpayouts affiliate** — free, legal today, monetises through deep links.
2. **Skyscanner Partner API or Kiwi.com affiliate** — require an application and come with display/attribution rules; this is the step that gets you live inventory instead of a cache.
3. **Never scrape Google Flights or Skyscanner HTML.** It breaks weekly, it violates their terms, and it is the first thing a store review or a lawyer looks at.

Two things to plan before charging: price freshness (a cached fare can be gone — say "precio orientativo" and show when it was found) and a privacy policy once you store users.

## Public channel: general deals, not private watches

The bot answers one person; a channel builds an audience. `flightwatch publish` posts a daily digest of the cheapest fares from the airports you pick — general "from Madrid this week: Porto €19" deals, not anybody's watches.

```bash
export CHANNEL_ID=@alabaja_chollos     # create a public channel, add the bot as admin
export CHANNEL_ORIGINS=MAD,AGP,SVQ     # airports to scan
export CHANNEL_SLOTS=9,14,20           # publish up to three times a day
export CHANNEL_TRIP=mixed              # alternate one-way deals and return trips
export TRAVELPAYOUTS_MARKER=806700     # your Partner ID
export TRAVELPAYOUTS_SUBID=canal       # so channel clicks are reported separately

flightwatch publish --dry-run          # print today's digest
flightwatch publish                    # post it
```

Promote with a tracked deep link: `t.me/AlaBajaBot?start=tiktok` stores the source on the user, and `/stats` (only for `ADMIN_CHAT_ID`) shows users per source, so you know which placement actually works.

The bot process publishes on its own once `CHANNEL_ID` exists (no cron needed): one message per slot, alternating one-way deals and return trips when `CHANNEL_TRIP=mixed`, with a rotating shortlist of leisure destinations for the return-trip slot. Every deal carries an attributed link (`marker.subid`), anything posted in the last 7 days is not repeated, and each post ends with "precios vistos hoy, sujetos a disponibilidad".

Two honest notes. **Ryanair pays no commission**, so a Ryanair deal earns nothing directly; its link goes to an Aviasales search carrying your marker and only earns if Aviasales sells that route with another airline. And **a channel without an audience earns nothing**, so treat it as publishing: frequency, tone and real deals matter more than the code.

## Run it for free, every hour

1. Fork the repo.
2. Add secrets under **Settings → Secrets and variables → Actions**: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (or `NTFY_TOPIC`, …).
3. Edit `config.toml`, commit, done. [`.github/workflows/check.yml`](.github/workflows/check.yml) runs every two hours and on demand.

State is carried between runs by `actions/cache`, so dedupe and price history survive. Prefer your own box? One cron line:

```cron
17 */2 * * * cd /srv/flightwatch && python -m flightwatch check >> watch.log 2>&1
```

## The alert policy

Nobody wants a message per price tick, so a fare is only announced when:

* **it is new** — this itinerary has never been announced, **or**
* **it really fell** — at least `drop_percent` below the price you were last told about, and either `cooldown_hours` have passed or the fall is at least twice that threshold (a genuine crash skips the cooldown).

Every run stores what it saw, which is what powers *"new low · previous best €51.20 (Mon 9 Feb)"*.

## CLI

```
flightwatch init                     write a starter config.toml
flightwatch check [-w NAME] [-n] [--json]
flightwatch history [-w NAME] [--lows] [-n 15]
flightwatch providers                what each source needs
flightwatch doctor [--live]          validate config, state and channels
flightwatch test-notify              send a sample alert
flightwatch bot [--data-dir DIR] [--interval 120] [--once]
flightwatch publish [--dry-run] [--origins MAD,AGP] [--per-origin 2]
```

| Exit code | Meaning |
|---|---|
| `0` | Ran fine, nothing to report |
| `1` | Configuration or runtime failure |
| `2` | Alerts were found — handy for `if` in scripts |

`--json` prints a stable machine-readable report (`alerts[]`, `errors[]`, `delivered[]`), which is what the GitHub workflow and any integration should consume.

## Project layout

```
src/flightwatch/
  cli.py            argparse commands, exit codes, human/JSON output
  config.py         TOML → validated immutable Watch objects
  models.py         Watch, Fare, Alert (frozen dataclasses)
  net.py            urllib + retries + gzip + timeouts
  engine.py         fetch → filter → rank → decide → notify → record
  store.py          SQLite: fares, alerts, runs
  notify.py         plain-text rendering (EN/ES), chunking, channel fan-out
  publisher.py      daily channel digest: collect, dedupe, render, post
  providers/        ryanair.py, travelpayouts.py, amadeus.py, base.py
  cache.py          TTL cache shared by every chat (provider answers, 15 min)
  weekdays.py       "lun-jue", "finde", "vie-lun" — ranges that wrap midnight
  corridors.py      classic overland hops (Praga–Viena–Budapest…)
  countries.py      ~30 countries → their airports
  bot/              api.py, app.py, flow.py (steps), draft.py, parsing.py,
                    places.py, calendar.py, storage.py, airports.py
tests/              285 tests, fixtures captured from the real API, fake Telegram server
docs/ARCHITECTURE.md
```

## Footprint

Measured on a 1-vCPU box, one watch, one provider, 46 fares:

```
wall 0.18 s · peak RSS 29 MB · runtime dependencies 0
```

Most of that 29 MB is the CPython interpreter itself. Requests are sequential on purpose: no thread pool, no async runtime, no rate-limit drama.

## Development

```bash
python -m unittest discover -s tests -t . -v   # 285 tests, no dependencies
mypy                                            # types, clean
coverage run -m unittest discover -s tests -t . && coverage report   # 86%
ruff check .                                   # lint
ruff format --check .
```

The suite never touches the network: provider payloads are recorded fixtures, HTTP behaviour is tested with a stubbed `urlopen`, and the engine runs against a fake provider and a temp SQLite file.

## Design notes and non-goals

- **Prices are per traveller**, exactly as providers report them. No currency conversion, no baggage math.
- **Round-trip totals on Ryanair are reconstructed** from the per-day cheapest of each leg (outbound + return inside your trip window). It is the same method its old fare finder used; the booking link opens Google Flights so you confirm the real pair before paying.
- **Travelpayouts' cache is sparse for round trips**: for a route and month it may only know a handful of pairs, so a narrow `trip_days` window can legitimately return nothing. That is the data, not a bug — Ryanair's calendar fills that gap today, and a licensed inventory API is the real fix for a product.
- **It does not book.** Every alert carries a Google Flights deep link so you finish on a site you trust.
- **The Ryanair endpoint is undocumented.** It has been stable for years, but it is not a contract. If it changes, one file changes: `providers/ryanair.py`. Keep the polling interval sane (hours, not seconds) and use it for personal monitoring.
- **No web UI.** A CLI plus cron is the whole product; anything else is someone else's project.
- Alerts are plain text rather than Markdown on purpose — no escaping bugs, and every channel renders it.

## Roadmap

- [ ] More sources (Vueling, easyJet, Kiwi) behind the same `Provider` contract
- [ ] `flightwatch watch` — a foreground loop with a `--interval` flag
- [ ] Optional CSV export of price history
- [ ] Alert when a *route* goes below its all-time low, even outside budget

## License

MIT — see [LICENSE](LICENSE).

*Not affiliated with Ryanair, Travelpayouts or Amadeus. Providers' terms of use are your responsibility; this tool is built for low-frequency personal monitoring.*

Data the bot stores, and how to delete it: [docs/PRIVACY.md](docs/PRIVACY.md).

🇪🇸 [Léeme en español](README.es.md)
