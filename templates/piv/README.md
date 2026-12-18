# 🧭 Pivotal piv: from an idea to a reviewed pull request, one problem at a time

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-piv/generate): your own copy, running in minutes.

**Write an idea in an issue. An AI agent turns it into a one-problem PRD. Merge it, and agents plan the work, build it
in tickets side by side, check each with a script that opens the page in a browser with no network, and land them on
one pull request with a screenshot.** A weekly agent reads how the runs went and proposes one better rule.

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🔁 The loop

| Step | Who | What happens |
|---|---|---|
| 💡 Idea | you | open an issue with the [💡 Idea](../../issues/new?template=idea.yml) form |
| 📄 PRD | `prd` agent | writes `docs/prd/<issue>-….md`: **Who**, **The one problem**, and **Later** for every idea that does not serve it ([skill](skills/one-problem-prd/SKILL.md)) |
| ✅ Approve | you | edit and merge the PRD's pull request, then label the issue `piv` |
| 🗺 Plan | `piv` agent | reads the rules and the PRD ([prime](skills/prime/SKILL.md)), writes a plan ([plan](skills/plan/SKILL.md)); a reviewer from another model maker approves it before any code exists |
| 🧩 Tickets | `piv` agent | the plan becomes up to 4 tickets, each its own issue, built side by side in sealed boxes |
| 🧪 Validate | the verify box | [`scripts/validate.sh`](scripts/validate.sh), with no network and no secrets: lint, tests, build, SQL advice, and the page opened in Chromium with a screenshot ([validate](skills/validate/SKILL.md)) |
| 🔀 Land | you | the tickets land one at a time on one pull request, with a link to the screenshots; you merge the whole |
| 🧠 Learn | `learn` agent | weekly, reads the recent runs and proposes one change to `AGENTS.md` or a skill; only you can merge it ([learn](skills/learn/SKILL.md)) |

No job here may change `scripts/validate.sh`, so nothing weakens its own check, and code never merges without you.

## 🚀 Start (all in the browser)

1. **Use this template** (top right) to make your copy. Keep it public: Actions minutes are free for public repos.
2. **Settings** > **Pages** > **Source**: **GitHub Actions**. Making your copy pushed its first commit, which built
   the guestbook page; run **Actions** > **pivotal** > **Run workflow** with `site` in **Job to run now** to publish it. It shows demo
   notes until you connect a database (below).
3. **Settings** > **Secrets and variables** > **Actions** > **New repository secret**, the builder and the reviewer:
   - `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`: an open model, GLM-4.7-Flash on Cloudflare Workers AI,
     builds ([🆓 free model keys](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key));
   - `GEMINI_API_KEY` ([aistudio.google.com/apikey](https://aistudio.google.com/apikey)): Gemini reviews. Add
     `GROQ_API_KEY` too and GPT-OSS reviews when Gemini is out of quota.
4. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests**.
5. Open a [💡 Idea](../../issues/new?template=idea.yml) issue. When the PRD's pull request arrives, read it, merge it,
   and label the issue `piv`.

## 🔀 Why two makers

The builder is an open model and the reviewer is from another maker: `cross = true` on the `piv` job refuses a
reviewer from the builder's maker, so one model's blind spots are not checked by the same model.

## 🗄 The guestbook and its database

The page in [`site/`](site) is a guestbook: notes are read and written straight from the page to your own
[Supabase](https://supabase.com) project, and shown as text only. The page's policy lets it reach only its own origin
and that one project.

1. On supabase.com, make a project. The Free plan has a "Limit of 2 active projects", and "Free projects are paused
   after 1 week of inactivity" (supabase.com/pricing, read 2026-12-17); the `db-health` job reads the guestbook every
   3 days to keep it awake.
2. **Connect** (top of the page) > **Shared pooler, session mode**: copy the connection string, put your database
   password in it, and add it as the secret `DATABASE_URL` ([any PostgreSQL works](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql) for the migrations; the
   guestbook page itself talks to Supabase). Then remove the `#` in front of the `[jobs.migrate]`
   lines in [`pivotal.toml`](pivotal.toml) and run job `migrate`: it creates the table from
   [`db/migrations/0001_guestbook.sql`](db/migrations/0001_guestbook.sql), with row level security on, a policy to
   read, and a policy to add a note of 1 to 40 and 1 to 280 characters.
3. **Project Settings** > **API**: put the project URL and the **publishable** key in [`site.toml`](site.toml). The
   publishable key is made for web pages; row level security decides what it may do
   (supabase.com/docs/guides/api/api-keys, read 2026-12-17). The build refuses a secret key.

Each later database change is a new file in `db/migrations/`, applied once when you merge it. Pivotal never merges a
`.sql` change on its own, and validate.sh flags drops, truncates, grants to everyone, row level security turned off and
`security definer` functions for you to read twice.

## 🕒 What runs

| Job | When | What it does |
|---|---|---|
| 📄 `prd` | an issue labelled `prd` | writes the PRD as a pull request |
| 🧭 `piv` | an issue labelled `piv` | plan, tickets, validate, review, one pull request |
| 🧠 `learn` | weekly | one proposed change to `AGENTS.md` or a skill, as a pull request |
| 🌐 `site` | the first push, and when `site/` or `site.toml` changes | builds the guestbook page and publishes it to Pages |
| 💓 `db-health` | every 3 days | one read of the guestbook; nothing until `site.toml` names a project |
| 🗄 `migrate` (off until you remove its `#`) | when a merge changes `db/migrations/` | applies each new migration once |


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
