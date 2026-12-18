# 📣 Pivotal social: scheduled posts you approve by merging

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-social/generate): your own copy, running in minutes.

**An AI agent drafts tomorrow's post on a daily schedule. You approve it by merging the pull request. A script posts
it to Bluesky on the first run on or after its date** (the draft's file name, in UTC; GitHub may start that run late,
and ⏰ On-time runs below fixes that). Your voice lives in one skill file; every post is in git.

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🚀 Start (all in the browser)

1. **Use this template** (top right) to make your copy. Keep it public: Actions minutes are free for public repos.
2. Edit [`skills/posting/SKILL.md`](skills/posting/SKILL.md) to set your voice (the pencil icon on GitHub), so the
   first draft already sounds like you.
3. **Settings** > **Secrets and variables** > **Actions**: add `GEMINI_API_KEY` (drafting, free at aistudio.google.com/apikey),
   `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD` (an app password, made in Bluesky's settings).
4. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests**. The drafts arrive as pull requests.
5. **Actions** > **pivotal** > **Run workflow**, type the job name in **Job to run now**, then the green **Run workflow** button: job `draft`. A pull request with tomorrow's post appears. Merge it, and the `post` job publishes it
   on its first run on or after the post's date.

## 🔧 How it works

| Job | When | What it does |
|---|---|---|
| ✍️ `draft` | daily | an agent writes `posts/drafts/<tomorrow>.md` with the posting skill; `scripts/check_post.py` checks it; it opens a pull request |
| 📤 `post` | at most hourly (`every = "1h"`) | posts the oldest merged draft that is due to Bluesky, one per run, and records it in `posts/sent/` |

Merging is your approval: nothing is posted that you did not merge. To feed the drafts from a command-line tool in
its own container, see the commented `facts` job in [`pivotal.toml`](pivotal.toml).

## ⏰ On-time runs

GitHub starts scheduled runs late, often by an hour or more, so a post lands when the next `post` run starts, not at
its minute. To post closer to the time, let a free outside timer start the workflow:
[⏰ On-time runs recipe](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md).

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
