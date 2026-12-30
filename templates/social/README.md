# 📣 Bluesky posts an AI drafts and you approve

**Each day an AI agent drafts tomorrow's post in your voice. Merge the pull request to approve it, and a script posts it
to Bluesky when it is due.** Nothing goes out that you did not merge.

[**➡️ Use this template**](https://github.com/0xctx/pivotal-bluesky/generate) · [Start](#start) · [How it works](#how-it-works)

A draft is a small text file you can edit before you merge, such as `posts/drafts/2026-12-30.md`. The agent follows
[your voice file](skills/posting/SKILL.md), and a check refuses a draft that is too long for Bluesky. An example of one:

> Moved our nightly report to a scheduled GitHub Action today. Forty lines of server setup became six lines of config,
> and the best part is that nobody has to remember which machine it runs on.

## Start

1. **Use this template**, keep the copy public, and read on there: its links open your repo. In
   [`skills/posting/SKILL.md`](skills/posting/SKILL.md) (the pencil icon), fill in who you are, your topics and three
   posts you like. Drafts are public too, in the pull request.
2. **Settings** > **Secrets and variables** > **Actions**: add one free model key. Cloudflare Workers AI's
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`) or Gemini's (`GEMINI_API_KEY`) runs every agent here
   ([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)). Add `BLUESKY_HANDLE` (such as `you.bsky.social`) and
   `BLUESKY_APP_PASSWORD` too: make an app password in Bluesky's settings, never use
   your real one.
3. **Settings** > **Actions** > **General**: tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.
4. **Actions** > **pivotal** > **Run workflow**, and type `draft`. A pull request with tomorrow's post appears. Merge it to approve.

## How it works

| Job | Starts | What it does |
|---|---|---|
| `draft` | daily | an agent writes `posts/drafts/<tomorrow>.md`, [`scripts/check_post.py`](scripts/check_post.py) checks it, and a pull request opens |
| `post` | at most hourly | posts the oldest merged draft that is due, one per run, and records it in `posts/sent/` |

- **Dates are in UTC.** A post goes out on the first run on or after its date. GitHub often starts scheduled runs an
  hour or more late; to post closer to the time, use
  [an outside timer](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md).
- **No post goes out twice.** Each draft has one fixed id on Bluesky, so a run that is repeated finds the post already
  there.
- **One draft waits at a time.** If you do not merge it, the next day's draft replaces it, unless you edited it.
  When runs come late, a day can go without a draft.
- **To see it post today,** merge a `posts/drafts/<today in UTC>.md` of your own, then run the job `post`. This also tests
  your Bluesky password.
- **Skip a day** by closing the pull request. To write a post yourself, add a file to `posts/drafts/`,
  named for its day, like `2026-12-31.md`. One that is too long or named otherwise is skipped, and the inbox names it. Web addresses become links.
- **Feed the drafts with facts** from any command-line tool: see the commented `facts` job in
  [`pivotal.toml`](pivotal.toml).

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
