# Architecture

FlightWatch is a batch job, not a service. One process starts, asks a few providers what they see, compares that with what it saw before, sends at most a few messages, writes the result down, and exits. Everything below follows from that.

## Pipeline

```
             config.toml                       environment (secrets)
                  │                                    │
                  ▼                                    ▼
            ┌──────────┐                        ┌─────────────┐
            │ config.py│                        │  notify.py  │
            └────┬─────┘                        └──────▲──────┘
                 │ Watch objects                       │ rendered text
                 ▼                                     │
   ┌─────────────────────────────┐                     │
   │ engine.run()                │                     │
   │  for each watch:            │                     │
   │    providers.search(watch)  │                     │
   │    filter  (models.Watch)   │                     │
   │    rank by price            │                     │
   │    decide  ◀── store.py ────┼── history & alerts ─┘
   │    record                   │
   └─────────────────────────────┘
```

`engine.run()` is the only orchestrator. It knows nothing about any specific airline: providers are looked up in `providers.PROVIDERS` by the name written in the config.

## Module responsibilities

| Module | Owns | Never does |
|---|---|---|
| `config.py` | TOML parsing, defaults, validation | I/O other than reading the file |
| `models.py` | `Watch`, `Fare`, `Alert`, formatting of money and dates | I/O, time, randomness |
| `net.py` | HTTP with retries, timeouts, gzip | Know what an API means |
| `providers/*` | One source: query → `list[Fare]` | Filter, rank, notify |
| `engine.py` | Filtering, ranking, alert decisions, run bookkeeping | Parse provider payloads |
| `store.py` | SQLite schema and queries | Business rules |
| `notify.py` | Rendering, chunking, channel delivery | Deciding whether to alert |
| `cli.py` | Argparse, exit codes, human/JSON output | Fetching or deciding |

The boundary that matters: **providers are allowed to return junk** (fares outside the window, wrong currency, over budget). `Watch.allows()` is a pure function that decides what counts; the engine filters.

## Data model

```sql
CREATE TABLE fares (        -- every fare that matched a watch, append-only
  id, watch, provider, origin, destination,
  departure, return_date, currency, price, airline, flight_number, seen_at
);

CREATE TABLE alerts (       -- one row per itinerary ever announced
  watch, provider, origin, destination, departure, return_date,
  currency, price, notified_at,
  PRIMARY KEY (watch, provider, origin, destination, departure, return_date)
);

CREATE TABLE runs (         -- audit trail of scheduled runs
  id, started_at, finished_at, fares_seen, alerts_sent, errors
);
```

- `price` is stored as `TEXT` holding a decimal string: no float rounding in money, no schema drift if a provider adds sub-cent precision.
- The alert primary key is the itinerary identity (`price` excluded, `currency` included). "Have I told the user about this flight?" is a primary-key lookup, not a heuristic.
- `fares` is append-only and cheap: a 46-fare run with one watch adds a few dozen rows. Years of hourly checks stay in the low megabytes.
- Empty `return_date` means one-way. SQLite has no `NULL` semantics to fight with in the composite key this way.

## Alert policy

Three inputs: the current price, the last price the user was told about, and the cheap/fair thresholds in the watch (`drop_percent`, `cooldown_hours`).

| Situation | Decision |
|---|---|
| Itinerary never announced | **Alert** (`first`) |
| Announced, price fell ≥ `drop_percent` and cooldown expired | **Alert** (`drop`) |
| Announced, price fell ≥ `2 × drop_percent` inside cooldown | **Alert** (`drop`) — a crash is not noise |
| Announced, price fell less than `drop_percent` | Stay quiet |
| Announced, price rose or stayed | Stay quiet |

Worked example with `drop_percent = 15`, `cooldown_hours = 12`:

```
09:00  €40.00  first time under budget        → alert   (alerts.price = 40.00)
13:00  €39.00  -2.5%                          → quiet
13:00  €30.00  -25%, 4h since last alert      → quiet (inside cooldown, < 30%)
13:00  €20.00  -50%, twice the threshold      → alert   (alerts.price = 20.00)
next day €19.00 -5% vs last alert             → quiet
```

`--dry-run` runs the entire pipeline including ranking, but writes neither alerts nor notifications: a rehearsal must not consume a real alert.

## HTTP behaviour

`net.request()` wraps `urllib` and adds only what an unattended job needs:

- 20 s default timeout, 3 attempts, exponential backoff with jitter.
- Retries on 408/425/429/5xx and transport errors; honours `Retry-After` (capped at 30 s).
- 4xx other than 408/425/429 fails immediately — a bad query will not get better by asking again.
- Sends a non-default `User-Agent` and honest `Accept` headers; handles gzip.
- Everything raises `HttpError(status, url, body)`; providers translate that into `ProviderError` with their own name in the message.

Failures are isolated per provider: one dead source adds a line to `RunResult.errors` and the run continues with the rest.

## Adding a provider

```python
# src/flightwatch/providers/vueling.py
from typing import ClassVar
from ..models import Fare, Watch
from .. import net
from .base import Provider, ProviderError, google_flights_url


class VuelingProvider(Provider):
    name: ClassVar[str] = "vueling"
    summary: ClassVar[str] = "Whatever this source covers."
    env_vars: ClassVar[tuple[str, ...]] = ()      # "needs these variables"
    requires_destination: ClassVar[bool] = True   # set False to support "anywhere"

    def search(self, watch: Watch) -> list[Fare]:
        self._require_destinations(watch)
        try:
            payload = net.get_json("https://…/fares", params={"from": watch.origins[0]})
        except net.HttpError as exc:
            raise ProviderError(f"vueling: {exc}") from exc
        return [
            Fare(
                provider=self.name,
                origin=…, destination=…,
                departure=…, price=…, currency=watch.currency,
                booking_url=google_flights_url(…),
            )
        ]
```

Then register it:

```python
# src/flightwatch/providers/__init__.py
PROVIDERS = {p.name: p for p in (RyanairProvider, TravelpayoutsProvider, AmadeusProvider, VuelingProvider)}
```

Rules for a provider: return fares, do not filter by budget or dates (the engine does that), do not retry on your own, raise `ProviderError` with a readable reason, and never print.

## How Ryanair coverage works

The public API offers two different shapes, and picking the wrong one is why most DIY watchers only ever see a couple of fares per route.

| Query | Use | What it returns |
|---|---|---|
| `oneWayFares/{o}/{d}/cheapestPerDay?outboundMonthOfDate=…` | known route, one way | one fare **per calendar day** of the month |
| `roundTripFares/{o}/{d}/cheapestPerDay?…&durationFrom&durationTo` | known route, return | per-day prices for **each leg**, separately |
| `oneWayFares` / `roundTripFares` (list) | "anywhere" | the cheapest 50 fares over a window |

So a watch with an explicit destination costs one request per month of the window (capped at 6) and sees the whole calendar; a watch for "anywhere" uses the list endpoint, the only one that works without a destination. If the calendar comes back empty for a route, the provider falls back to the list automatically.

Round-trip totals from the calendar are **reconstructed**: for each outbound day, pair the cheapest return whose date is inside `trip_days`. The fares are real, the pair may not be the single cheapest bookable combination Ryanair would assemble — the alert links to Google Flights so the user confirms the actual pair. That trade-off is deliberate: full date coverage beats an exact price nobody can see anyway.

## Travelpayouts: what the cache actually contains

| Query | Endpoint | Returns |
|---|---|---|
| known route, primary | `/aviasales/v3/grouped_prices` | cheapest fare per departure date, `gate` **and an affiliate deep link** |
| known route, fallback | `/v2/prices/month-matrix` | one price per day, `gate`, no link |
| known route, last resort | `/v1/prices/cheap` | the classic cheap list for thin routes |
| "anywhere" | `/v1/city-directions` | cheapest fare to ~30 destinations |
| "anywhere", fallback | `/v2/prices/latest` | last 100 cached fares from that origin (a couple of weeks) |

Both known-route calls take `one_way=true|false`; without it the API answers with one-way rows and a round-trip watch would silently match nothing.

Three rules the provider enforces:

- **Trip style.** A one-way watch only accepts rows without a return date, and a round-trip watch only accepts pairs. Aviasales caches mostly round trips; showing a round-trip total to somebody watching a one-way would be a lie.
- **Requested code wins.** The API answers with the *city* code (`ROM` when you ask for `FCO`). The fare keeps the airport the user asked for, so `Watch.allows()` still matches; the city code is only informational.
- **Near-term only for "anywhere".** Both anywhere endpoints serve upcoming cached fares, so an anywhere watch for a distant month gets nothing from this provider — Ryanair's windowed search covers that case. The provider pre-filters by the watch window to avoid returning noise.

Rate limit is 300 requests/minute per token (`X-Rate-Limit`, `X-Rate-Limit-Reset: 60`); a run with a handful of watches uses one to six.

## Countries as scopes

`to = "IT"` is not expanded into twelve airports: the watch keeps `destinations = ()` plus
`destination_country = "IT"`, providers run their normal "anywhere" search, and `Watch.allows()`
drops fares whose arrival airport is not in `countries.AIRPORT_COUNTRY`. One request instead of
twelve. `from = "ES"` is the opposite case — a search has to start somewhere, so it expands to the
country's main airports (`MAX_COUNTRY_ORIGINS = 6`).

Airports missing from the curated table simply never match a country filter.

## Windows and weekdays

A month is just the default window. `day_from`/`day_to` narrow it ("última semana de diciembre",
`23/12 a 2/1`), and `depart_weekdays` filters the *departure* weekday while `trip_days` keeps deciding
the return, which is what "lunes a jueves" or "viernes a martes" actually means. Typing a number at the
window question is read as "todo el mes + este presupuesto", so nobody answers a question they were not
asked.

## Quiet hours mute, they do not queue

`QUIET_HOURS=23-8` passes `disable_notification` to Telegram: the message is delivered and visible
immediately, just without a sound. Holding alerts until morning was the first implementation and it
was wrong — cheap fares are perishable, and muting a chat is the user's decision, not the bot's.

## The calendar

Telegram has no date picker, so `calendar` step draws one: a seven-column grid of buttons for the
current month, arrows to move, past days disabled and shown as ·n. Two taps (start, end) set the
window; picking backwards just sorts the pair. The callback payload is the ISO date, so a restart
between taps loses only the half-finished selection, not the month.

## Editing a watch

`/list` → ✏️ asks one question (price, dates or departure days) and rebuilds the watch with
`dataclasses.replace`, keeping the id, the price history and the pause state. The wizard is untouched:
edits are a small state machine in the app, not a second configuration path.

## Typing instead of guessing

`resolve_airport(prefix=False)` is exact on purpose: guessing "lond" → LHR silently hides Gatwick
and Luton. When the text is not exact, `search_airports`/`search_countries` rank city, airport name
and code matches, and the flow parks in a `choose` step whose keyboard carries `f:pick:<code>`.
One exact/prefix match is accepted automatically, several become buttons, and a *guess* (fuzzy hit,
curated alias such as Jaén → Granada-Jaén, or an unchecked three-letter code) always asks for a yes/no
in a `confirm_place` step. The next question echoes what was understood ("Salida: Madrid ✅"), so a
silent misreading cannot survive two messages. The options live in the draft's memory only, so they are a short-lived
answer, not state that has to survive a restart.

## Multi-city chains

`route = ["MAD", "FCO", "VCE", "MAD"]` turns one watch into a chain of one-way legs. Each leg is searched
as its own watch (same providers, same cache), whose window starts `leg_stay_days` after the previous
departure; prices are summed into one `Fare` with a `note` listing every leg and date, and the alert shows
the chain instead of `MAD → MAD`.

The greedy choice (cheapest fare per leg) is deliberate: the optimal chain needs a cartesian product of
every fare on every leg, which multiplies requests for a gain a personal watcher will not notice.

## Classic corridors

`corridors.py` holds the overland hops people actually do (Praga–Viena–Budapest, Roma–Florencia–
Venecia, Lisboa–Oporto, Ámsterdam–Bruselas–París…). When a round trip has a fixed destination, the
bot offers the cities that come after it in the corridor as return airports, which turns "open-jaw"
from a config trick into a suggestion. The list is data, not logic: adding a corridor needs no code.

## Open-jaw trips

`return_from` turns a round trip into "out to A, back from B" (Madrid→Rome, Milan→Madrid).

- Ryanair prices each leg separately, so the provider runs two one-way calendars (origin→destination and return_from→origin) and pairs, for every outbound day, the cheapest return that fits `trip_days`.
- Travelpayouts does the same with two `grouped_prices` searches (`one_way=true`), keeping the outbound affiliate link.
- `Fare.return_origin` carries the airport the inbound leaves from; `Watch.allows()` rejects fares whose return leg does not start there, and the alert renders "↩️ vuelta desde MXP".
- The total is the sum of two real fares, not a quoted open-jaw itinerary: the booking link opens the outbound search so the user confirms both legs.

## The Telegram bot

`flightwatch bot` is a second front-end over the same engine — not a fork of it. It adds three modules and reuses everything else.

```
Telegram ──getUpdates──▶ bot/app.py ──▶ bot/flow.py (draft → Watch)
                              │
                              ├──▶ bot/storage.py   users + subscriptions (bot.sqlite3)
                              └──▶ engine.run()     per chat, one Store per chat
                                        │
                                        └──▶ Transport → sendMessage
```

**Threads.** The main thread long-polls `getUpdates` and runs the conversation. A daemon thread wakes every 60 s and calls `run_due_chats()`, which picks the chats whose `last_run_at + interval_minutes` has passed. Nothing else is concurrent, so no locks and no shared SQLite connection: `BotStore` opens one short-lived connection per operation, and each check gets its own `Store` for that chat's file.

**Conversation.** `bot/flow.py` is a pure state machine — `Draft` plus `apply_text()` / `apply_callback()` returning the next draft or an error string. It knows nothing about Telegram, which is why the whole flow (month parsing, price parsing, airport resolution, cancel words) is tested without a token. `bot/app.py` only translates updates into calls on it and renders prompts.

**Storage split.** Two kinds of state, deliberately separate:

| File | Contents |
|---|---|
| `bot-data/bot.sqlite3` | `users` (chat, interval, last_run_at) and `watches` (chat, watch_id, spec JSON, active) |
| `bot-data/chats/<chat_id>.sqlite3` | the engine's `fares` / `alerts` / `runs` tables for that chat |

Splitting per chat means the watch name rendered in an alert is the human name (`MAD → FCO · mar 2027`), and dedupe is naturally scoped: two users watching the same route get their own alerts.

**Polling, not webhooks.** Long polling needs no public URL, no TLS certificate and no reverse proxy — the whole bot is one outbound connection, which is what makes it runnable behind a home router. The cost is one process that stays up; the scheduler lives in that same process.

**Localisation.** `bot/i18n.py` holds the flat `en`/`es` message catalog (`STRINGS`), `resolve_lang()` (anything starting with `es` → Spanish, everything else → English), and `t(lang, key, **kwargs)` which falls back `lang → en → key` and returns the raw template if a placeholder is missing; an import-time check raises `RuntimeError` if the two catalogs ever diverge. `Bot` reads `FLIGHTWATCH_LANG` from its resolved env and threads `self.lang` through `bot/flow.py`, `bot/draft.py`, `bot/calendar.py`, `bot/places.py`, data labels (`countries.country_name`, `weekdays.format_weekdays`, `airports.format_airport`, `Watch.route_label()`), and `engine.run(..., lang=...)` / `notify.render_alert(..., lang=...)`. Input parsers (`parse_month`, `parse_price`, `parse_date_range`, `parse_weekdays`, `country_code`, `search_airports`) deliberately stay bilingual regardless of the UI language so a user on an English UI can still type `"marzo"`, `"lun-jue"`, or `"Málaga"`.

## Testing strategy

250 tests, no network, no fixtures that drift:

| Layer | How it is tested |
|---|---|
| `config` | Valid/invalid TOML documents parsed in memory; error messages asserted |
| `models` | Pure functions: `allows()` matrix, `trip_days`, money formatting |
| `providers` | Parsing real captured payloads (`tests/fixtures/`); queries asserted via patched `net.get_json` |
| `net` | Stubbed `urlopen`: retry counts, `Retry-After`, gzip, non-retryable 4xx, invalid JSON |
| `store` | Real SQLite in a temp dir: upserts, cutoffs, history |
| `engine` | Fake provider + temp state: first alert, dedupe, cooldown, crash, dry run, provider failure |
| `cli` | Exit codes 0/1/2, JSON schema, `init`/`doctor`/`test-notify` behaviour |
| `bot/flow` | Month and price parsing, airport resolution, every conversation step |
| `bot` end-to-end | A fake Telegram server (`tests/fake_telegram.py`) drives real `/new` → `/list` → `/check` flows through the bot object, plus a live polling-loop test |
| `bot/api` | Keyboard/HTML encoding, truncation, offset handling, 429/error mapping |

The three Ryanair fixtures are captured from the live endpoint, which is what keeps the parser honest without making CI depend on the airline.

## Decisions

**Why no async?** A run makes 1–6 requests and takes ~0.2 s. An event loop would add a dependency and rate-limit complexity for no measurable gain. Sequential requests are also the polite thing to do.

**Why SQLite?** Dedupe needs durable state; a cache would lose alert history and re-notify after eviction. SQLite is in the standard library, survives crashes, and the whole database is one file you can delete.

**Why TOML?** `tomllib` ships with Python 3.11+, supports comments, real dates and arrays of tables — exactly this config's shape. JSON has no comments; YAML needs a dependency.

**Why plain-text alerts?** Markdown/HTML escaping across Telegram, Discord, Slack, ntfy and email is a bug farm. Emoji and line breaks are enough structure.

**Why does the workflow treat exit code 2 as success?** Alerts are the normal outcome of a healthy run; a red check every time a cheap flight appears would train the user to ignore CI.

## Known limitations

- Amadeus takes fixed dates, so `amadeus` samples the window (`SAMPLE_DATES = 3`) instead of enumerating days. Budget the free quota accordingly.
- Amadeus closed Self-Service signups in July 2026; the provider still works with existing keys but is no longer a way in for new setups. Travelpayouts is the free path.
- Travelpayouts serves cached prices (2–7 days old) and only upcoming dates for "anywhere"; it complements Ryanair's live windowed calendar, it does not replace it.
- Cached round-trip pairs are sparse (a handful per route and month), so a narrow `trip_days` can yield nothing from Travelpayouts while Ryanair's per-day legs still fill the window.
- **Licensing is a data property, not a code one.** `Provider.license` / `commercial_ok` drive `FLIGHTWATCH_MODE=commercial`, which skips unofficial sources. The code has no opinion about what you are allowed to resell; the providers object declares it and the engine enforces the switch.
- Travelpayouts serves cached prices; fine for watching, not for last-minute decisions.
- No currency conversion: if a provider cannot quote in the watch currency, its fares are dropped.
- The Ryanair endpoint is undocumented. When it changes, only `providers/ryanair.py` needs to change — that is the point of the provider boundary.
- `googleflights_web` scrapes Google's public result page instead of calling an API. It is the widest-coverage
  free source and also the most fragile: the `tfs` protobuf is hand-encoded, the page is parsed from a `ds:1`
  script tag, and a consent cookie is required. Sampling (`GFWEB_SAMPLE_STEP`), a request cap
  (`GFWEB_MAX_REQUESTS`) and a 12 h cache keep it polite; a failed date is skipped, never fatal.
- Ryanair round-trip prices are the sum of the two cheapest legs, not a quoted combination (see above).
- "Anywhere" is capped by Ryanair at 50 fares per window, so an anywhere-watch is a "best of" rather than an exhaustive search.
- The command descriptions shown in Telegram's menu are set in BotFather, not by this code (though `setMyCommands` sends localised descriptions on startup).
