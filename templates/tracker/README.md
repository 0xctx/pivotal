# 📈 Chart any number on the internet, free

**Name a public API. Get a live chart, its history in git, and RSS alerts.** No server, no key.

[**➡️ Use this template**](https://github.com/0xctx/pivotal-charts/generate) · [See the live charts](https://0xctx.github.io/pivotal-charts/) · [Add your own number](#add-your-own-number)

[![Live charts drawn from this repo's readings](data/charts.svg)](https://0xctx.github.io/pivotal-charts/)

<sub>This repo redraws the picture on each run.</sub>

## Start

1. **Use this template**, keep the copy public, and read on there: its links open your repo. Actions is
   free for public repos.
2. **Settings** > **Pages** > **Source**: **GitHub Actions**.
3. **Actions** > **pivotal** > **Run workflow**, type `collect` in **Job to run now**, then the green **Run workflow** button.
   A second run starts by itself and publishes your charts at `https://<you>.github.io/<repo>/`.

Each scheduled run adds a reading. GitHub starts them hours apart: this repo's own charts got one about every 6 hours. This is "git scraping": the history of every number is the
repo's own commit history ([Simon Willison's idea](https://simonwillison.net/2020/Oct/9/git-scraping/)).

## Add your own number

Edit [`track/sources.toml`](track/sources.toml) with the pencil icon. Any public JSON API works:

```toml
[[series]]
id = "nextjs-stars"
title = "Next.js stars"
unit = "stars"
github_stars = "vercel/next.js"
alert = { above = 150000 }

[[series]]
id = "ethereum-eur"
title = "Ethereum in EUR"
unit = "EUR"
url = "https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=eur"
value = "ethereum.eur"          # the path to the number: keys joined by dots, list positions as numbers
alert = { change_pct = 5 }
```

`count` counts a list and `sum` adds one up; the top of the file explains both. Delete a series to drop its chart. When
you commit, the job `collect` reads your numbers and the site rebuilds: a chart starts with one reading and grows.

**Or ask for it.** With a model key set, describe the number in [an issue](../../issues/new?template=track.yml) and an
agent adds the series in a pull request. On your own issue the form's label starts it; on someone else's, comment
`/pivotal tracker`. This and the weekly AI note need two things:

1. **Settings** > **Secrets and variables** > **Actions**: add one free model key. Cloudflare Workers AI's
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`) or Gemini's (`GEMINI_API_KEY`) runs every agent here
   ([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)).
2. **Settings** > **Actions** > **General**: tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.

**Alerts** (`above`, `below` or `change_pct`) show at the top of the page and in
`https://<you>.github.io/<repo>/alerts.xml`, a feed any RSS reader can follow. For a reading every hour and prompt
alerts, use [an outside timer](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md).

## What it runs

| Job | Starts | What it does |
|---|---|---|
| `collect` | on each scheduled run | reads each number into `data/series/<id>.csv` and records alerts |
| `site` | after `collect`, and when you change `track/` | builds the page |
| `note` | weekly, with a model key; run it once to see the first | drafts a few lines on the week's numbers, as a pull request |
| `tracker` | an issue with the label `track` | adds the series you asked for, as a pull request |

One source failing does not stop the others: its card shows the error.

## The demo: the AI × Onchain pulse

The shipped charts follow the star race between Claude Code, Codex CLI and Gemini CLI, how many AI models OpenRouter
lists and how many are free, and three onchain totals from [DefiLlama](https://defillama.com), which need no key:

| Chart | Endpoint |
|---|---|
| USD stablecoins in circulation | `stablecoins.llama.fi/stablecoins` |
| Value locked in the five largest chains | `api.llama.fi/v2/chains` |
| 24 h fees of the five top-earning protocols | `api.llama.fi/overview/fees` |

Read each service's terms before you rely on its numbers.

## 🗄 Copy the readings into any PostgreSQL

To query the history with SQL, add your database's connection string as the secret `DATABASE_URL`
([where to find it](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql)) and remove the `#` in front of the `[jobs.warehouse]` lines
in [`pivotal.toml`](pivotal.toml). After each `collect`, the latest readings go into the table
`readings(series, at, value)`, once each.

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
