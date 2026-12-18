# 🧠 Pivotal brain: a private second brain that files itself

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-brain/generate): your own copy, running in minutes.

**Open an issue from your phone with anything worth remembering. An AI agent files it in a plain Markdown wiki: dated
facts on the right person, project or idea, open loops with due dates, links saved. Once a day `TODAY.md` says
what is due.** The text of pages you save goes to a private Kaggle dataset, never to git.

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database; your private copy runs on your plan's Actions minutes. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🔒 Make your copy private

This template is public so you can see how it works; its wiki is made up. Your notes are not:
**make your copy private** (**Use this template** > **Private**). A private repo runs on your plan's Actions minutes, 2,000 a month on
GitHub Free (docs.github.com, "GitHub Actions billing", read 2026-12-12):

| Tick (the `cron:` line in `.github/workflows/pivotal.yml`) | Ticks a month | Fits 2,000 minutes? |
|---|---|---|
| `"17 * * * *"` (every hour, as shipped) | about 720, each running at least the short planning job | tight, once the jobs' own minutes are added |
| `"17 */6 * * *"` (every 6 hours) | about 120 | yes, with room for captures |

Every tick runs a short planning job even when nothing is due, so watch your account's **Settings** > **Billing and
licensing** > **Usage** in your first week. `snapshot` (every 6 hours) and `checkin` (daily) run on the
scheduled tick, which GitHub may start hours late; a capture issue starts the `file` job at once.

## 🚀 Start (all in the browser)

1. **Use this template** > **Private**, and in your copy change the `cron:` line in
   `.github/workflows/pivotal.yml` to `"17 */6 * * *"` (the pencil icon).
2. **Settings** > **Secrets and variables** > **Actions** > **New repository secret**: a model key
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`, or `GEMINI_API_KEY`;
   [🆓 free model keys](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)), and
   `KAGGLE_API_TOKEN` (kaggle.com > **Settings** > **API** > **Generate New Token**). Put your Kaggle username in the
   `[store]` line of [`pivotal.toml`](pivotal.toml).
3. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests**.
4. Delete the demo pages in `wiki/people`, `wiki/projects` and `wiki/ideas` (or keep them until your own arrive),
   then open a [🧠 Capture](../../issues/new?template=capture.yml) issue. The GitHub app on a phone works.

## 🔧 How it works

| Job | When | What it does |
|---|---|---|
| 🗂 `file` | an issue labelled `capture` | files the capture in `wiki/` ([skill](skills/filing/SKILL.md)); merges on its own when the change is small text under `wiki/` and [`scripts/check_wiki.py`](scripts/check_wiki.py) passes, never a deletion |
| 📦 `snapshot` | every 6 hours | the text of each new page in `wiki/links.md` goes to your private Kaggle store, never to git |
| 🔍 `review` | weekly | links pages, merges duplicates without deleting a fact, closes loops; always a pull request you merge, because it read text from the web |
| 🧭 `checkin` | daily | rewrites [`TODAY.md`](TODAY.md): due this week, open loops, what changed, one model line |
| 📲 `ping` (off until you remove its `#`) | after `checkin` | sends only the link to `TODAY.md` to an ntfy topic, never its content |

The wiki follows the Open Knowledge Format, as the kb template does: [`wiki/SCHEMA.md`](wiki/SCHEMA.md) is the
contract, and any coding agent can read `wiki/` directly. Facts are dated and never edited, so the history of what you
knew is the page itself, and git keeps every version. `log.md` is appended to by rule; the check refuses a line that
is not a dated capture, but nothing stops a merged change from rewriting old lines, so read the diffs the agent opens.

## 🛡 What stays private

- Your notes live in your private repo. The text of saved pages lives in a private Kaggle dataset, never in git.
- There is no website and no homepage: nothing is published.
- Models see what you capture. Gemini's free tier may use prompts to improve Google's products
  ([🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md#-free-tiers)); choose your provider for that.
- An ntfy topic is public by name, so `ping` sends only a link, which opens only for you.

## ⏰ On-time runs

GitHub starts scheduled runs late, often by an hour or more. An outside timer can start the workflow on time
([⏰ On-time runs recipe](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md)), but it is
not advised for private content here: the timer's token and service then sit outside your private repo, and a daily check-in does
not need the minute.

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

## 📚 Learn more

[🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) ·
[📖 Every key in pivotal.toml](PIVOTAL.md) ·
[🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) ·
[🧩 More templates](https://github.com/0xctx/awesome-pivotal#templates)

Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal): your GitHub repo, on autopilot. If this template helped, [⭐ star Pivotal](https://github.com/0xctx/pivotal) so others find it. [MIT licensed](LICENSE).
