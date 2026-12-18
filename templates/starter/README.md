# 🧪 Pivotal starter: every kind of automation, in one file

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-starter/generate): your own copy, running in minutes.

**Try Pivotal in five minutes.** This repo runs scripts, a scheduled AI call, a website built in a container, AI
agents that open pull requests, and an issue-to-PR factory with skills and MCP tools, all from
[`pivotal.toml`](pivotal.toml), on free GitHub Actions.

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🚀 Start (all in the browser)

1. **Use this template** (top right) to make your copy. Keep it public: Actions minutes are free for public repos.
2. Nothing to do: making your copy pushed its first commit, and that started three jobs that need no key. Under
   **Actions** > **pivotal**, the first run commits `status/hello.txt` and `status/stats.md` (this repo's files and
   lines, counted again every day) and builds this README as a web page. To publish that page: **Settings** >
   **Pages** > **Source**: **GitHub Actions**, then **Actions** > **pivotal** > **Run workflow**, type `readme-site`
   in **Job to run now**, and click the green **Run workflow** button. The pinned **🧭 Pivotal inbox** issue shows ❌
   for the jobs that need a key you have not added yet, such as `claude-hello` and `readme-cloudflare`: leave the ones
   you do not use.
3. **Settings** > **Secrets and variables** > **Actions** > **New repository secret**: name `GEMINI_API_KEY`, value a
   free key from [aistudio.google.com/apikey](https://aistudio.google.com/apikey). (Cloudflare Workers AI's
   `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID` work too; add them as well and an open model builds while
   Gemini reviews. `GROQ_API_KEY` serves the scripts and reviews but not the agents: its free per-minute limit is
   too small for an agent's long requests. The model lists in `pivotal.toml` skip providers you have no key for. [🆓 All the free options](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key).)
4. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests**. Agents need it to open their pull requests. (In an organization's repo, an owner may first
   allow it in the organization's **Settings** > **Actions** > **General**.)
5. Run job `hello-agent`. In a few minutes an AI agent opens a pull request that a reviewer model has read: read
   it, and merge it if you like it. That is the whole loop: **goal → change → test → review → pull request**.

## 🧰 The jobs

Run any of them by typing its name in **Run workflow** > **Job to run now**. To change one, edit [`pivotal.toml`](pivotal.toml) right on GitHub
(the pencil icon): every run reads it fresh, and each job there has a comment saying what it does.

| Job | What it shows | Needs |
|---|---|---|
| 👋 `hello` | a script that commits a file; runs on the first push and when `pivotal.toml` changes | nothing |
| 📊 `stats` | a scheduled script with no network ([`scripts/stats.py`](scripts/stats.py)): files and lines by kind, daily and after each merge | nothing |
| 💡 `daily-idea` | a scheduled script calling a model ([`scripts/ask.py`](scripts/ask.py)) | a model key |
| 🤖 `hello-agent` | an agent with a standing goal, verified and reviewed, opening a pull request | a model key, and the pull request setting above |
| 🏭 `factory` | issue to pull request, with a skill ([`skills/house-rules`](skills/house-rules/SKILL.md)), a remote MCP server (Context7 docs) and an installed one (sequential thinking) | as above; label an issue `pivotal`, or comment `/pivotal factory` |
| ✍️ `automate` | describe a new job in plain English ([New automation](../../issues/new?template=automate.yml)); an agent adds it to `pivotal.toml` as a pull request | a model key; open the form, or comment `/pivotal automate` |
| 🟠 `claude-hello` | all Claude, no OmniRoute: Haiku builds and Sonnet reviews, both as Claude Code on your plan ([all Claude options](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute)) | `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or `ANTHROPIC_API_KEY` |
| 🌐 `readme-site` | any tool in its own pinned container (pandoc) publishing this README as a website; reruns when README.md changes | Settings > Pages > Source: GitHub Actions |
| ☁️ `readme-cloudflare` | the same page on Cloudflare Workers, free, with your own domain if you like ([how](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#5--publish-a-website)) | `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` |
| 🗄 `migrate` (off until you remove its `#`) | a database you change by merging: each new file in [`db/migrations/`](db/migrations) runs once ([`db/migrate.sh`](db/migrate.sh)) | `DATABASE_URL` (any PostgreSQL) |

## ✍️ Add a job by describing it

Open [⚡ New automation](../../issues/new?template=automate.yml) and write what should happen, such as *"Every Monday,
list last week's new issues in docs/weekly.md"*. The `automate` agent reads [`PIVOTAL.md`](PIVOTAL.md), writes the job
(and any script it needs), and Pivotal's own checker must accept the new `pivotal.toml` before a second model reviews
it. You read the pull request and merge it; the new job runs from then on.

## 🏭 Try the factory

Open an issue such as *"Add a function `slugify(text)` in `slug.py` with tests"*, then add the label `pivotal` (or
comment `/pivotal factory`). The agent writes the change in a sealed container, `python3 -m unittest discover -s tests` must
pass, a second model reviews it, and a pull request appears. Code changes always wait for you to merge.

## 🗂 Big work, planned into tickets

A change too big for one pull request: [🧭 pivotal-piv](https://github.com/0xctx/pivotal-piv) writes a short PRD from
an issue, has another maker's model approve a plan, cuts it into tickets built side by side, and lands them on one
pull request with a screenshot of the page it built.

## 🗄 A database you change by merging

Any PostgreSQL works: Supabase, Aiven or your own. To change the database by pull request:

1. Get your database's connection string ([where it is on Supabase, Aiven and others](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql)).
2. Add it as the secret `DATABASE_URL`.
3. In [`pivotal.toml`](pivotal.toml), remove the `#` in front of the `[jobs.migrate]` lines.
4. Add a file to [`db/migrations/`](db/migrations) by pull request, such as `0002_add_column.sql`. When you merge
   it, `migrate` runs each file it has not run before, in name order, each in one transaction, and records it in a
   `schema_migrations` table. The first one, [`0001_guestbook.sql`](db/migrations/0001_guestbook.sql), makes a
   table anyone may read, with row level security on.

Your merge is the review: read the SQL before you merge. Pivotal never merges a `.sql` change on its own, and
`migrate.sh` refuses psql commands (lines starting with `\`), a file that controls its own transaction, and a file
changed after it ran. Only the `migrate` box gets the secret.

## ⏰ On-time runs

GitHub starts scheduled runs late, often by an hour or more. When a job must run close to its time, let a free
outside timer start the workflow: [⏰ On-time runs recipe](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md).

## 🖥 Your own GPU model

Run an open model such as gpt-oss-20b, Qwen4-35B-A3B or Gemma 4 on Modal's monthly credits or on your Kaggle
account's notebook GPU ([🖥 GPU guide](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md)), tried before the free APIs. When your GPU is off or still starting, the next model in the list
serves, so nothing waits on it.

1. Pick a host and add its secrets, all in the browser:
   **Modal** `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `MODAL_PROXY_KEY`, `MODAL_PROXY_SECRET` (set a spend limit first), or
   **Kaggle** `KAGGLE_API_TOKEN`, `NGROK_AUTHTOKEN`, `GPU_ENDPOINT_KEY` plus your free ngrok domain. Where each one
   comes from, click by click: the [GPU guide](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md).
2. In `pivotal.toml`, replace the `coder` line with the commented `gpu/` one, uncomment `[gpu]` and the block for your
   host, and fill in your Modal workspace, or your Kaggle name and ngrok domain. Commit.
3. Modal only: **Actions** > **pivotal** > **Run workflow**, type `gpu-deploy` in **Job to run now**.
4. Run job `hello-agent`. The run summary's **Your GPU endpoint** section says `up`, `up after a start`, or why not,
   and each leg says which model served. What each note means:
   [🧪 Test it live](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md#-test-it-live-step-by-step).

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
