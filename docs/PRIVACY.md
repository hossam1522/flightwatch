# Privacy

FlightWatch stores the minimum needed to answer "is this flight cheap yet?".

| Data | Where | Why | Retention |
|---|---|---|---|
| Telegram chat id, username, first name | `bot-data/bot.sqlite3` (`users`) | To send alerts to the right chat and remember your interval | Until you delete it |
| Your watches (route, month, budget) | `bot-data/bot.sqlite3` (`watches`) | To know what to search for | Until you delete them |
| Fares seen, alerts sent | `bot-data/chats/<chat_id>.sqlite3` | Price history and so the same fare is not announced twice | Until you delete it |
| Message drafts in progress | memory only | To walk through `/new` | Until the bot restarts or `/cancel` |

What it never stores: names, emails, phone numbers, payment details, location. No analytics, no third-party trackers.

**Deleting everything**: `/borrar` in the chat removes your user row, your subscriptions and your price-history database file. `/del N` removes a single watch.

**Third parties**: searches go to Ryanair's public endpoint and/or Travelpayouts (Aviasales) with your route and dates — never with your Telegram identity. Booking links carry an affiliate marker; opening one sets the agency's cookie, not ours.

The operator of a self-hosted instance is responsible for keeping `bot-data/` private, for answering deletion requests, and — if the instance is sold as a service — for a privacy policy and lawful basis under GDPR.
