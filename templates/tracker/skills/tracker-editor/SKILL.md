---
name: tracker-editor
description: How to add a series to this tracker from a request issue. Use it for every request.
---

# Adding a series

The issue asks for a number to be tracked. Add one `[[series]]` table at the end of `track/sources.toml`, following
the format explained at the top of that file, and change nothing else.

- Pick a public JSON API that needs no key, over https. Prefer `github_stars = "owner/repo"` for GitHub stars. For
  prices, CoinGecko's `simple/price` endpoint works without a key.
- `id`: lowercase words joined by dashes, unique in the file. `title`: what a visitor reads, at most 80 characters.
  `unit`: short (stars, USD, models).
- `value` is the dotted path to the number in the API's answer; `count` counts a list (with `where` to filter).
  You cannot fetch the URL from your box, so choose an API whose answer shape you know, and say in your summary
  which path you used and why.
- If the request asks for an alert, add `alert = { above = N }`, `{ below = N }` or `{ change_pct = P }`.
- If the number has no public keyless JSON source, change nothing and say so.

Run `python3 track/check.py` before you finish.
