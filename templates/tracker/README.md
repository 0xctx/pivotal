# 📈 Pivotal Tracker: the AI × Onchain pulse, and any number on the internet, charted for free

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-tracker/generate): your own copy, running in minutes.

**Follow any number on the internet. Each scheduled run reads it, commits it to git, and charts it on a free website.**

[**See the charts**](https://0xctx.github.io/pivotal-tracker/) · [**Ask for a chart**](../../issues/new?template=track.yml) · [RSS alerts](https://0xctx.github.io/pivotal-tracker/alerts.xml)

The demo is the **AI × Onchain pulse**. AI: how many AI models OpenRouter lists, and how many of them are free; the
GitHub star race between Claude Code, OpenAI's Codex CLI and Gemini CLI; and Pivotal's own stars. Onchain: the dollar
stablecoin supply, the value locked in the five largest chains, and the 24 h fees of the five top-earning protocols
([⛓ below](#-the-onchain-pulse)). Change `track/sources.toml` and it follows whatever you want. It runs on
[Pivotal](https://github.com/0xctx/pivotal) and GitHub Actions: no server, no database, no key needed for the charts.
This is "git scraping": the history of every number is the repo's own commit history (Simon Willison,
simonwillison.net/2020/Oct/9/git-scraping/).

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🚀 Start (5 minutes, in the browser)

1. **Use this template** (top right). Keep the copy public: Actions minutes are free for public repos.
2. Settings > Pages > Source: **GitHub Actions**.
3. **Actions** > **pivotal** > **Run workflow**, type the job name in **Job to run now**, then the green **Run workflow** button: job `collect`. When it is done, the site job runs on its own and the page is
   live at `https://<you>.github.io/<repo>/`. Point the links at the top of this README to it.
4. That is all. A new reading lands on each scheduled run (GitHub may start them late; see ⏰ On-time runs). Charts draw a line from the second reading on.

Optional: add `GEMINI_API_KEY`, or Cloudflare Workers AI's `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`
(Settings > Secrets and variables > Actions), for the weekly AI note and for the agent that adds charts from issues. Both arrive as pull requests, so also tick Settings > Actions > General > **Allow
GitHub Actions to create and approve pull requests** (the first run makes the label `track`).

## ⛓ The onchain pulse

Three charts from [DefiLlama](https://defillama.com)'s free API, with no key. Each answered 200 with no key on
2026-12-17; read DefiLlama's terms of use before you rely on the numbers.

| Chart | Endpoint | How it reads the number |
|---|---|---|
| USD stablecoins in circulation | `stablecoins.llama.fi/stablecoins` | `sum = "peggedAssets"`, `field = "circulating.peggedUSD"`: the dollar-pegged coins only |
| Value locked in the five largest chains | `api.llama.fi/v2/chains` | `sum = ""`, `field = "tvl"`, `top = 5` |
| 24 h fees of the five top-earning protocols | `api.llama.fi/overview/fees` (with `excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true`, which cut the answer from 34 MB to 7 MB) | `sum = "protocols"`, `field = "total24h"`, `top = 5` |

Read once from those answers on 2026-12-17: about $282 billion, $47 billion and $33 million.

## 🗄 Copy the readings into any PostgreSQL

The charts read the CSV files in `data/series/`. To query the history with SQL as well, copy each new reading into
any PostgreSQL: Supabase, Aiven or your own. If you already use a Supabase project for another Pivotal repo, the same
one works: this job uses only its own table.

1. Get your database's connection string ([where it is on Supabase, Aiven and others](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql)) and add it as the
   secret `DATABASE_URL`.
2. In [`pivotal.toml`](pivotal.toml), remove the `#` in front of the `[jobs.warehouse]` lines.

After each `collect`, [`track/warehouse.sh`](track/warehouse.sh) creates the table `readings(series, at, value)` if
it is missing and adds each series' latest reading once. Values reach SQL only as psql variables, never pasted into
the statement. A rerun adds nothing twice. A free database may pause when idle (the guide's table says each
provider's rule).

## 🔢 Track your own numbers

Edit `track/sources.toml` (pencil icon on GitHub). Any public JSON API works:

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
url = "https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=eur"
value = "ethereum.eur"
alert = { change_pct = 5 }
```

`value` is the path to the number (keys joined by dots, list positions as numbers). `count` counts a list, and
`where` keeps only matching items. When you merge the change, the site rebuilds on its own.

Or let the agent do it: open [Ask for a chart](../../issues/new?template=track.yml) and describe the number. On your
own issue the `track` label starts the agent; on someone else's, comment `/pivotal tracker` to approve it. It opens a
pull request that adds the series; you merge it.

## 🔔 Alerts

Give a series `alert = { above = N }`, `{ below = N }` or `{ change_pct = P }`. Alerts show at the top of the page
and in `alerts.xml`, an RSS feed any reader can follow (Feedly, Inoreader, a Slack or Discord RSS app). No account,
no key.

## ⏰ On-time runs

GitHub starts scheduled runs late, often by an hour or more, so a reading (and its alert) can come late too. For
alerts that need to be prompt, let a free outside timer start the workflow: [⏰ On-time runs recipe](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md).

## 🕒 What runs

| Job | When | What it does |
|---|---|---|
| `collect` | at most hourly (`every = "1h"`) | reads each series, appends to `data/series/<id>.csv`, records alerts and errors |
| `site` | after `collect`, and when you merge a change under `track/` | builds the page and publishes it to Pages |
| `note` | weekly | a model drafts 3 to 6 lines on the week's numbers, as a pull request you merge to publish |
| `tracker` | an issue labeled `track` | an agent adds the series you asked for, as a pull request |

One source failing does not stop the others; its card shows the error. Unauthenticated GitHub API calls are limited
to 60 an hour per address (docs.github.com, "Rate limits for the REST API", read 2026-12-12), and runners may share
addresses, so a star series may skip a reading now and then. CoinGecko's and OpenRouter's public endpoints have
their own limits; read their pages.

## 🩹 If something does not work

- Open the pinned issue **🧭 Pivotal inbox**: what to set up (each with the link that fixes it), what is failing,
  what waits on you, and what is healthy. To check the setup again, run job `doctor`.
- Every run is under **Actions** > **pivotal**. Open the newest one: its summary lists each job, its status and why.
- **"needs setup: add the secret …"**: add that secret under **Settings** > **Secrets and variables** > **Actions**,
  then run the job again.
- **An agent finished but no pull request appeared**: tick **Settings** > **Actions** > **General** > **Allow GitHub
  Actions to create and approve pull requests**.
- **Hear about it right away**: add the secret `PIVOTAL_WEBHOOK`, an [ntfy](https://ntfy.sh) topic URL for phone
  alerts (free, no account) or a Slack or Discord webhook
  ([how](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-settings-you-will-use)).
- More fixes: [🩹 When things go wrong](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong).

## 🌟 Show it off

Add the topic `made-with-pivotal` to this repo (About, the gear icon, > Topics) and it is listed in
[✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) on its next daily run (GitHub may start it late). Badge for your README:

```markdown
[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
```

## 📚 Learn more

[🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) ·
[📖 Every key in pivotal.toml](PIVOTAL.md) ·
[🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) ·
[🧩 More templates](https://github.com/0xctx/awesome-pivotal#templates)

Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal): your GitHub repo, on autopilot. If this template helped, [⭐ star Pivotal](https://github.com/0xctx/pivotal) so others find it. [MIT licensed](LICENSE).
