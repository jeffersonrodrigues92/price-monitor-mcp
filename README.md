# Price Monitor MCP

A local stdio server for checking public spot prices and evaluating observed offers. It keeps a SQLite history in a user-owned directory. It does not scrape stores, schedule jobs, send notifications or place orders.

## Run

Use Python 3.11+ on Unix. Run `python -m pip install .` and `python -m unittest`. Configure the MCP client to launch `price-monitor-mcp` with `PRICE_MONITOR_DIR` set to an absolute, private directory outside the checkout. Use a separate process and directory per user. The directory must have mode `0700`. Keep the database on a local filesystem.

## Tools

| Tool | Input | Effect |
| --- | --- | --- |
| `spot` | A pair such as `ETH-USD` | Fetch a public Coinbase quote over HTTPS. No storage or trading |
| `observe` | Watch ID, sample ID, currency, all-in amount, availability, target and direction | Atomically append an observation and evaluate the threshold |
| `history` | Watch ID and optional limit | Return 1–100 samples, newest first |

Example arguments for `observe` using a fictional item.

```json
{"watch":"blue-small","sample":"run-1","currency":"EUR","amount":"19.90","available":true,"target":"20","direction":"at_most"}
```

Supply decimal strings and a three-letter uppercase currency. Use `at_most` for a ceiling and `at_least` for a floor. Reuse a sample ID only for retries. Use a new watch for a change in currency, target, direction, seller, variant or conditions. IDs accept 1–80 letters, digits, hyphens or underscores.

## Scheduling and delivery

The host checks a source, includes mandatory costs, verifies stock, and submits confirmed observations in chronological order. Skip failed fetches. Only the first matching observation or a transition back into range sets `alert=true`. Identical retries return `duplicate` without another alert. Conflicting retries return `rejected`. Times are UTC receipt times. The database retains records until the operator removes them.

The host is responsible for authentication, delivery receipts, cooldowns and pausing one-shot watches. A recorded observation does not confirm delivery. A `spot` lookup failure returns `unavailable`. Treat it as an unknown price.
