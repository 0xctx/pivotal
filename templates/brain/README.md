# 🧠 A private second brain you fill from your phone

**Open an issue with anything worth remembering. An AI agent files it in a plain Markdown wiki, and `TODAY.md` tells you
each day what is due.** Your notes stay in your own private repo.

[**➡️ Use this template**](https://github.com/0xctx/pivotal-brain/generate) · [Start](#start) · [What stays private](#what-stays-private)

You write one line in the GitHub app: *"Met Sam at the meetup, wants the draft by Friday."* The agent adds a dated fact
and the promise to Sam's page, and [`TODAY.md`](TODAY.md) lists it when it is due. See a made-up example: [its day](example/TODAY.md) and
[its wiki](example/wiki/index.md).

## Start

1. **Use this template**, **make your copy private**, and read on there: its links open your repo. Change the `cron:` line in
   `.github/workflows/pivotal.yml` to `"17 */6 * * *"` (the pencil icon): [why](#a-private-repo-uses-your-minutes).
2. **Settings** > **Secrets and variables** > **Actions**: add Cloudflare Workers AI's free key,
   `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`: it runs every agent here, and Cloudflare "does not use Customer
   Content processed by Workers AI to train AI models" ([its page](https://developers.cloudflare.com/workers-ai/platform/data-usage/),
   read 2026-12-29). Gemini's free tier may use your prompts to improve Google's products ([where to get a key](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)).
3. **Settings** > **Actions** > **General**: tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.
4. Open a [🧠 Capture](../../issues/new?template=capture.yml) issue. The issue gets a comment with the result; look in
   [`wiki/`](wiki/index.md) once it has merged. `TODAY.md` follows daily, or now when you run the job `checkin`.

**Later, if you like:** to keep the text of the links you save and to get the weekly review, add the secret
`KAGGLE_API_TOKEN` ([kaggle.com](https://www.kaggle.com) > **Settings** > **API** > **Generate New Token**) and put your
Kaggle username in the `[store]` line of [`pivotal.toml`](pivotal.toml).

## How it works

| Job | Starts | What it does |
|---|---|---|
| `file` | a Capture issue | files it in `wiki/`; a change that only adds lines merges on its own once [a check](scripts/check_wiki.py) passes; an edit, or a saved link, waits for you |
| `checkin` | daily | rewrites [`TODAY.md`](TODAY.md): due this week, open loops, what changed |
| `snapshot` | every 6 hours, or the tick after when GitHub starts late | saves the text of each new page in `wiki/links.md` to your private Kaggle dataset |
| `review` | weekly | links pages and merges duplicates, always as a pull request |
| `ping` (off until you remove its `#`) | after `checkin` | sends the link to `TODAY.md`, never its content, to your phone |

Facts are dated and added, never edited, and git keeps every version. [`wiki/SCHEMA.md`](wiki/SCHEMA.md) describes the
layout, so any coding agent can read the wiki directly.

## What stays private

- Your notes live in your private repo, and the text of saved pages in a private Kaggle dataset. There is no website.
- The model you choose sees your notes: `file` and `review` can read the whole wiki, and `checkin` sends it the day's
  list. `review` also reads the saved pages ([what each free tier does with prompts](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md#-free-tiers)).
- An ntfy topic is public to anyone who knows its name, so `ping` sends only a link that opens for you alone.

## A private repo uses your minutes

GitHub Free includes $12 of Actions a month for private repos, about 2,000 minutes at $0.006 each
([GitHub docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions), read 2026-12-29). Every
tick runs a short planning job, even when nothing is due:

| `cron:` line | Ticks a month | Fits? |
|---|---|---|
| `"17 * * * *"` (hourly, as shipped) | about 720 | yes, but it uses over a third of your minutes before any real work |
| `"17 */6 * * *"` (every 6 hours) | about 120 | yes, with room for captures |

A Capture issue starts its job at once either way. Watch **Settings** > **Billing and licensing** > **Usage** in your
first week. An [outside timer](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md) is not advised for
private content: its token would sit outside your private repo.

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
