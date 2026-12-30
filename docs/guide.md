# 🚀 Pivotal guide: from nothing to a running repo, in the browser

> 🧭 [Pivotal](../README.md) · **🚀 Guide** · [📖 Reference](spec.md) · [🤖 Models](omniroute.md) · [🖥 GPU](gpu.md) ·
> [🔐 Security](security.md) · [🧩 Templates](https://github.com/0xctx/awesome-pivotal#templates)

This guide takes you from an empty GitHub account to scheduled jobs, AI agents that open pull requests, and a
website that rebuilds itself. Every step happens in the browser, except the one-time token for a Claude plan
([§9](#9--use-claude-your-plan-an-api-key-or-through-omniroute)) and the optional script that updates many repos at once.

**Contents**

1. [🧩 Make a repo](#1--make-a-repo) · ⏱ 1 minute
2. [🟢 First run, no key](#2--first-run-no-key) · ⏱ 2 minutes
3. [🔑 Add a model key and run an agent](#3--add-a-model-key-and-run-an-agent) · ⏱ 5 minutes
4. [🏭 Hand issues to the factory](#4--hand-issues-to-the-factory)
5. [🌐 Publish a website](#5--publish-a-website)
6. [🧠 Give agents skills and MCP tools](#6--give-agents-skills-and-mcp-tools)
7. [📦 Keep big files outside git (the store)](#7--keep-big-files-outside-git-the-store)
8. [📊 Watch everything from one page](#8--watch-everything-from-one-page)
9. [🟠 Use Claude: your plan, an API key, or through OmniRoute](#9--use-claude-your-plan-an-api-key-or-through-omniroute)
10. [🔄 Update Pivotal](#10--update-pivotal)

Then: [⏱ When scheduled jobs run](#-when-scheduled-jobs-run) · [🛑 What Pivotal never does on its own](#-what-pivotal-never-does-on-its-own) ·
[🍳 Recipes](#-recipes) · [🧰 Settings you will use](#-settings-you-will-use) ·
[🗄 Any PostgreSQL](#-any-postgresql) · [🩹 When things go wrong](#-when-things-go-wrong)

## 1. 🧩 Make a repo

Open a template and click **Use this template**:

| Template | Pick it for |
|---|---|
| [🧪 pivotal-starter](https://github.com/0xctx/pivotal-starter) | trying every feature; the best first repo |
| [🕹️ pivotal-arcade](https://github.com/0xctx/pivotal-arcade) | games that anyone requests in an issue and an AI builds |
| [📈 pivotal-charts](https://github.com/0xctx/pivotal-charts) | live charts of any number, with alerts |
| [🎬 pivotal-youtube](https://github.com/0xctx/pivotal-youtube) | a searchable website from a YouTube channel |
| [📣 pivotal-bluesky](https://github.com/0xctx/pivotal-bluesky) | scheduled posts you approve by merging |
| [👋 pivotal-profile](https://github.com/0xctx/pivotal-profile) | a GitHub profile README that keeps itself up to date |
| [✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) | a curated list that keeps itself current |
| [🧭 pivotal-issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr) | an idea in an issue becoming a PRD (a one-page product spec), a reviewed plan and one pull request |
| [🛡 pivotal-audit](https://github.com/0xctx/pivotal-audit) | auditing, fixing and deploying Solidity on Base Sepolia |
| [🧠 pivotal-brain](https://github.com/0xctx/pivotal-brain) | a private second brain you fill from your phone |
| [🔬 pivotal-gpu](https://github.com/0xctx/pivotal-gpu) | open models on Modal or Kaggle GPUs, scouted and measured weekly |

💸 **Cost.** Public repos run on GitHub's standard runners for free. Private repos use your plan's included
compute, $12 a month on GitHub Free: about 2,000 minutes at $0.006 each
([GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions), read 2026-12-29).
The workflow wakes once an hour to check what is due, even when nothing is, and in a private repo those minutes add up. To wake less often,
change the `cron:` line in `.github/workflows/pivotal.yml` to `"17 */6 * * *"` (every 6 hours).

➕ **An existing repo works too.** First add a `pivotal.toml` with one job (**Add file** > **Create new file**, paste,
commit):

```toml
version = 1

[jobs.hello]
run = "mkdir -p status && date -u > status/hello.txt"
changes = ["pivotal.toml", ".github/workflows/pivotal.yml"]
writes = ["status/**"]
```

Then add `.github/workflows/pivotal.yml`, a copy of the
[starter's](https://github.com/0xctx/pivotal-starter/blob/main/.github/workflows/pivotal.yml). Its first run checks the setup
and starts the job.

Add the starter's other jobs one at a time, each with the files it names (in `scripts/`, `site/`, `goals/`, `skills/` or
`tests/`). Before the first job that uses a model, copy the starter's `model` and `review` lines and its `[models]` table
too, above the jobs. [`PIVOTAL.md`](https://github.com/0xctx/pivotal-starter/blob/main/PIVOTAL.md) lists every key.

## 2. 🟢 First run, no key

**Actions** > **pivotal** > **Run workflow**, type `hello` in **Job to run now**, then **Run workflow**. Pivotal
runs the job in a sealed container (a **box**) with only the secrets it names. When it finishes:

- ✅ `status/hello.txt` is on your default branch;
- ✅ a `pivotal-data` branch holds `summary.json` with `hello: ok` (Pivotal's memory of every job);
- 🧭 the first run opens one pinned issue, **🧭 Pivotal inbox**. Under **Set up**, each ❌ names the secret or setting
  a job needs, with a link to the page that fixes it; then come **Failing**, **Waiting on you** (pull requests and
  tickets) and **Healthy**. Each run edits it in place. It comments, which notifies you, only on something new: a job
  starts failing or needs setup again, a pull request or ticket opened, one merged on its own, or a queue item gave up. The setup check runs again whenever
  `pivotal.toml` changes, or when you run job `doctor`.

## 3. 🔑 Add a model key and run an agent

1. **Settings** > **Secrets and variables** > **Actions** > **New repository secret**: a free key from the table below.
   For Cloudflare Workers AI that is two secrets, `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`
   ([where both are](omniroute.md#cloudflare-workers-ai-free-every-day)).
2. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests**, then **Save**. It is off by default in personal accounts, and agent jobs need it to open
   their pull requests (docs.github.com, "Managing GitHub Actions settings for a repository", read 2026-12-12). In an
   organization's repo, if the box is greyed out, an organization owner allows it first under the organization's
   **Settings** > **Actions** > **General**.
3. **Run workflow**, type `hello-agent` in **Job to run now**. The run starts OmniRoute (the model router), the gate (the proxy that is an agent's only way out) and the
   isolation self-test, runs the agent in a sealed container, checks its change with `verify`, has a reviewer model check it, and opens a pull
   request that adds `docs/hello.md`. The run's summary says what happened at each step.

### 🆓 Which free key?

**Start with Cloudflare Workers AI: its one key builds and reviews.** Add Gemini as a second key later, and the reviewer
is then a stronger model from another provider. Groq serves scripts, not agents.

| Provider | Secret(s) | Where to get it | Free part | Model to name |
|---|---|---|---|---|
| ☁️ Cloudflare Workers AI | `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID` | [step by step](omniroute.md#cloudflare-workers-ai-free-every-day) | 10,000 Neurons a day on the Workers Free plan ([pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/), read 2026-12-29) | `cloudflare-ai/@cf/zai-org/glm-4.7-flash` |
| 💎 Google Gemini | `GEMINI_API_KEY` | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | a free tier; prompts on it are "Used to improve our products: Yes", so send no private text ([pricing](https://aistudio.google.com/docs/pricing), read 2026-12-29). Its daily limit is per project and shown only in Google AI Studio ([limits](https://aistudio.google.com/docs/rate-limits), read 2026-12-29) | `gemini/gemini-3.8-flash` |
| ⚡ Groq | `GROQ_API_KEY` | [console.groq.com/keys](https://console.groq.com/keys) | a free tier; limits on [console.groq.com/docs/rate-limits](https://console.groq.com/docs/rate-limits), read 2026-12-13 | `groq/openai/gpt-oss-120b` |

**Why not Groq for agents?** An agent's requests are long and grow each turn, and a request larger than a provider's
per-minute token limit fails with HTTP 413 ([Groq rate limits](https://console.groq.com/docs/rate-limits)). Pivotal
then stops the run at once with that advice, instead of spending its rounds.

**Hitting a limit?** Add another provider to the list, not a second key: limits count per account or project
([Gemini's](https://aistudio.google.com/docs/rate-limits), read 2026-12-29), not per key. A list uses
the providers you have keys for, in order: see [🤖 how model lists work](omniroute.md) and
[📛 models you can name](models.md).

## 4. 🏭 Hand issues to the factory

Open an issue that describes a change and add the label `pivotal` (the first run creates the label), or comment
`/pivotal factory` (the job's name) on any issue. A bare `/pivotal` works on an issue that already has the job's
label. You get a pull request, or a comment saying why not.

🔒 **Who can start it.** Only people with write access. A label works only on an issue written by someone with write
access. To hand an outsider's issue to the agent, comment `/pivotal <job>` on it: the pull request says who wrote the task
and never merges on its own, and if the issue is edited after your comment, the run stops and asks you to comment
again. ([🔐 Why](security.md#-the-rules-each-has-a-test-in-test))

🎛️ **Let the issue choose.** With an [issue form](https://github.com/0xctx/pivotal-arcade/blob/main/.github/ISSUE_TEMPLATE/new-game.yml)
that has a "Model" dropdown and `choose = ["fast", "careful"]` on the job, whoever files the issue picks which of your
model lists builds it. The [🕹️ arcade](https://github.com/0xctx/pivotal-arcade) works this way.

🔁 **Rounds.** Each round the agent builds in its sealed container, every changed path is checked against `writes`,
`verify` runs on a clean copy with no network and no secrets, and a reviewer in a fresh session answers READY or
NEEDS FIXES. Its findings start the next round from the last attempt. `rounds` (1 to 5, default 2) caps the rounds;
`timeout` caps each container. A provider limit pauses the run instead of spending rounds. The spec refuses a job
whose worst case passes the 330 minutes the run job has: each round takes two `timeout`s plus 10 minutes of review,
each plan round one `timeout` plus 10, and setup 15. At the default `timeout = 30` that allows 4 rounds, or 2 with
`plan = true`.

📜 **What the agent knows.** Its prompt starts by asking it to read your repo's `AGENTS.md`, so put the rules your
code follows there. It also gets `/task/history.json`: the repo's last 30 commit subjects, this job's last 20 runs
and the other jobs' last 40, kept to statuses, numbers, ids and times. No reason text or model words from earlier runs reach it.

🖼 **Screenshots from verify.** `verify` may save up to 5 PNG files of at most 2 MB each in the folder named by
`PIVOTAL_EVIDENCE` (for example a browser test's screenshots). Only the image itself is kept: text chunks and
anything after the image end are dropped, and the pixels are scanned for secrets. The pull request says which run
artifact holds them; for work cut into tickets, look in each ticket's own run.

### 🗂 Plan first, tickets, and a second maker's review

Three keys make an agent job work like a small team:

| Key | What happens |
|---|---|
| `plan = true` | Before any code, the agent writes a plan from a read-only copy of the repo, and the reviewer approves it or says what to fix (up to `rounds` times). The build follows the approved plan, the reviewer checks the diff against it, and the pull request shows it. |
| `tickets = 4` | For an issue job: the plan may be cut into 2 to 4 tickets, filed as issues, built side by side on the next run, and landed one at a time on one pull request that ticks each off. Small work gets no tickets and is built at once. |
| `cross = true` | The spec is refused unless the reviewer's models come from another maker than the builder's, every model of each list counted. Pivotal reads the maker from the model id, such as claude, gpt, gemini, llama, qwen, deepseek, mistral, kimi or glm (the full list is `MAKERS` in [`pivotal/spec.py`](../pivotal/spec.py)). An id naming none of them, or two, is refused rather than guessed. |

How tickets land:

- They build from the branch `pivotal/<job>_<issue>_plan1`, each with its own verify and review, and land on it.
- A ticket that no longer applies on top of the ones before it is built again on the new branch, and fails after its
  third clash.
- Planning the issue again (`/pivotal` on it) starts `..._plan2` and closes the old plan's open tickets; what landed
  stays on its branch.

The ticket text lives in its issue, never on the data branch, which keeps only each ticket's number, parent and
state. A ticket's pull request never merges on its own: you read the whole change. Model text posted to GitHub
cannot mention anyone or close an issue: `@` and `#` in it are broken with an invisible space. To build a failed ticket again,
comment `/pivotal <job>` on it. The [pivotal-issue-to-pr's `piv` job](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml)
uses all three.

### 🍴 Fix an issue in someone else's project

Run Pivotal on **your own fork** of the project. An agent job with `upstream = true` builds the fix there and puts it
alone on a branch that starts at the project's own commit, so none of your Pivotal files are in it. You read it, then
send it yourself with one link. Pivotal posts nothing on the project and needs no extra token.

1. **Read the project's CONTRIBUTING file.** Some projects refuse AI-made changes: leave those alone. Then **Fork** the
   project. On your fork open **Settings** > **General** > **Features** and tick **Issues**, then open the **Actions** tab
   and enable workflows
   ([a fork starts with them off](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflows-in-forked-repositories), read 2026-12-29).
2. **Add the key and the setting.** Add [a model key](#3--add-a-model-key-and-run-an-agent) as a secret of the fork, and
   under **Settings** > **Actions** > **General** tick **Allow GitHub Actions to create and approve pull requests**.
3. **Add two files to the fork.** First `pivotal.toml`:

   ```toml
   version = 1
   model = "coder"
   review = "checker"

   [models]
   coder = ["cloudflare-ai/@cf/zai-org/glm-4.7-flash", "gemini/gemini-3.8-flash"]
   checker = ["gemini/gemini-3.8-flash", "cloudflare-ai/@cf/google/gemma-4-26b-a4b-it"]

   [jobs.fix]
   agent = "omp"
   issue = "fix"
   upstream = true
   writes = ["**"]
   verify = "python3 -m unittest"   # the project's own tests; they get no network. None that fit? Use "true"
   ```

   Then `.github/workflows/pivotal.yml`, a copy of the
   [starter's](https://github.com/0xctx/pivotal-starter/blob/main/.github/workflows/pivotal.yml).
4. **Open an issue on your fork**, paste the text of the project's issue, and add the label `fix`. Leave out links to the
   project's issue: GitHub shows a link back on it
   ([docs](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/autolinked-references-and-urls#avoiding-backlinks-to-linked-references), read 2026-12-29).

You get a pull request **on your fork** as a preview: do not merge it. Read every line and run the project's tests. Its
link then opens the pull request form on the project; say there that AI helped. **Untick "Allow edits and access to
secrets by maintainers"**: your fork holds your key, and GitHub warns that this box can reveal it
([docs](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request-from-a-fork), read 2026-12-29).
Keep the branch until the project has decided. Before the next fix, press **Sync fork** so it starts from the project's
newest commit. The agent is told to follow the project's rules and to stop when they refuse AI, but checking that is your job.

## 5. 🌐 Publish a website

Give a script job `pages = "_site"` (the folder it builds), then **Settings** > **Pages** > **Source**: **GitHub
Actions**. The site is published whenever that job runs ok. Add `changes = ["docs/**"]` to rebuild it whenever a
pull request you merge changes those files, or `after = "other-job"` to rebuild after another job. The starter's
`readme-site` job turns your README into a page with pandoc; [📈 pivotal-charts](https://github.com/0xctx/pivotal-charts)
and [🕹️ arcade](https://github.com/0xctx/pivotal-arcade) build full sites. A repo has one GitHub Pages site, so one
job publishes there.

**☁️ Or publish to Cloudflare, free, on your own domain.** Add `cloudflare` to the job, and its site goes to
[Cloudflare Workers](https://developers.cloudflare.com/workers/static-assets/) instead of GitHub Pages:

```toml
[jobs.site]
run = "python3 build.py"
pages = "_site"
cloudflare = { name = "my-site", domain = "www.example.com" }   # domain is optional
```

1. On [dash.cloudflare.com](https://dash.cloudflare.com), **My Profile** > **API Tokens** > **Create Token**, template
   **Edit Cloudflare Workers**. Add it as the repository secret `CLOUDFLARE_API_TOKEN`, and your account id (on the
   Workers overview page) as `CLOUDFLARE_ACCOUNT_ID`.
2. Run the job. The site is live at `https://my-site.<your-subdomain>.workers.dev`; the run summary prints the address.
3. For `domain`, you need "an active Cloudflare zone" for it, and the name must not already have a CNAME record;
   Cloudflare then creates the DNS record and certificate itself
   (developers.cloudflare.com/workers/configuration/routing/custom-domains/, read 2026-12-13). The same deploy
   attaches the domain (`pivotal/cloudflare.py`).

Cloudflare's docs say requests to static assets are free and unlimited, with up to 20,000 files of at most 25 MiB each
on the free plan (developers.cloudflare.com/workers/static-assets/billing-and-limitations/ and
/workers/platform/limits/, read 2026-12-12). Several jobs can each publish their own Worker. Your script never sees
the Cloudflare token: after the site is built and scanned for secrets, the engine uploads it from a separate box that
holds only the site folder, the token and the pinned Wrangler 4.175.0, installed with `npm ci` from a lockfile that pins
every dependency by hash.

**📱 A web app: React, Vue, Svelte, Vite, Astro, or a PWA.** Whatever your build makes is a folder of static files,
and either host serves it free. Build it in the official Node image, pinned by digest:

```toml
[jobs.app]
image = "node@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8"  # node:24-slim, Node 24.24.0
run = "npm ci && npm run build"
net = "internet"          # npm ci downloads your dependencies
pages = "dist"            # the folder your build writes
changes = ["src/**", "public/**", "index.html", "package*.json"]
cloudflare = { name = "my-app", spa = true }
```

- 🧭 **Routes like `/settings/profile`.** With `spa = true`, Cloudflare answers any path that is not a file with your
  `index.html` and a 200, so a refresh or a shared link opens the app on that route
  ([developers.cloudflare.com/workers/static-assets/routing/single-page-application](https://developers.cloudflare.com/workers/static-assets/routing/single-page-application/),
  read 2026-12-18). No Worker code runs: it is a setting on the static assets.
- 🐙 **On GitHub Pages instead**, leave out `cloudflare`, end `run` with `&& cp dist/index.html dist/404.html`, since
  Pages shows `404.html` for a page that does not exist
  ([docs.github.com](https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-custom-404-page-for-your-github-pages-site),
  read 2026-12-18), and set your build's base path to `/<repo>/` (in Vite, `base: "/<repo>/"`), because the site
  lives at `https://<you>.github.io/<repo>/`.
- 📲 **Installable as a PWA.** Both hosts serve HTTPS. Add a web app manifest with `name` or `short_name`, a 192 px
  and a 512 px icon, `start_url` and `display`, and Chromium browsers offer to install it; a service worker is
  optional ([MDN, Making PWAs installable](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Making_PWAs_installable),
  read 2026-12-18). The manifest, icons and `sw.js` are files in `dist`, so they publish with the rest.
- 🎨 **What Pivotal adds.** It publishes the folder as built, leaves out symbolic links, and adds its shared
  `pivotal.css` (replacing a file of that name), so name your own stylesheet something else.
- 🔐 **Keys stay out of the browser.** Everything in `dist` is public. A key your app needs at runtime belongs in a
  service of its own, never in the build.

## 6. 🧠 Give agents skills and MCP tools

In an agent job in `pivotal.toml`:

```toml
skills = ["skills/house-style", "github:owner/repo/skills/review@0123456789abcdef0123456789abcdef01234567"]  # use the real commit
mcp = [
  { name = "docs", url = "https://mcp.example.com/mcp", secret = "DOCS_MCP_TOKEN" },
  { name = "search", url = "https://search.example.com/mcp", headers = { "X-API-Key" = "SEARCH_KEY" } },
  { name = "memory", npm = "@modelcontextprotocol/server-memory@2.2.3" },
  { name = "fetch", pip = "mcp-server-fetch==2026.12.11" },
]
```

- 📝 **Skills** are folders with a `SKILL.md`: instructions the agent reads when a task matches.
- 🔌 **MCP servers** give the agent tools. omp (the default coding agent) loads them at start and offers them as commands it can run.
- 🔑 **A server that needs a key** is a `url` server. Add the key as a repo secret, [pass it on](#-a-secret-with-a-name-of-your-own), and name the secret, never the key:
  `secret = "NAME"` sends `Authorization: Bearer <key>`, and `headers` sends any others an `mcp.json` would set,
  up to 4, each `"NAME"` or a short prefix and `"$NAME"` (`"Token $NAME"`). The gate adds them on the way out,
  replacing any header of that name from the agent, which never sees the key.
- 🌍 A server installed from npm or PyPI runs inside the agent's box with no network and no secret: a key there
  would be readable by the agent. Use the server's remote (`url`) version when it needs one. A server that only signs
  in through a browser (OAuth) cannot run unattended.

The versions above are examples read from npm and PyPI on 2026-12-11. The
[starter's `factory` job](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml) uses both kinds: Context7's
public docs server as a `url` server, and the sequential thinking server from npm. Find more in [✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal#mcp-servers).

### 🔑 A secret with a name of your own

The workflow passes the engine the secrets it lists by name: the common model keys, your GPU's, the store's and the ones the
templates use. For any other name, such as `DOCS_MCP_TOKEN` above or the key of another model provider, open
`.github/workflows/pivotal.yml` and take the `#` off the last lines, with one line for each secret:

```yaml
      MORE_SECRETS: |
        DOCS_MCP_TOKEN=${{ secrets.DOCS_MCP_TOKEN }}
        SEARCH_KEY=${{ secrets.SEARCH_KEY }}
```

Each value must be a single line. When a job lacks such a secret, the 🧭 Pivotal inbox names it and this file.

## 7. 📦 Keep big files outside git (the store)

Add these two lines to `pivotal.toml`, and `store = "write"` (or `"read"`) to the jobs that use it:

```toml
[store]
kaggle = "your-kaggle-username/my-store"
```

 Then on kaggle.com: **Settings** > **API** > **Generate New Token**, and add it as the secret
`KAGGLE_API_TOKEN`. The private dataset is created on the first write. Jobs see the files at `$PIVOTAL_STORE`. The
[🎬 pivotal-youtube](https://github.com/0xctx/pivotal-youtube) template keeps its raw transcripts there; other uses are site sources,
post material or training data you then open in a Kaggle notebook. Your private datasets and their sizes are listed
under your Kaggle profile's **Datasets**.

## 8. 📊 Watch everything from one page

Open the [dashboard](https://0xctx.github.io/pivotal/#dashboard) (this engine repo's Pages site), add `owner/repo` for each repo, and bookmark the
page: the list lives in its address. **Needs you** lists failed jobs, missing secrets, dead items and stalled
schedules, each with a link to the page that fixes it. Everything else is in the repo list.

## 9. 🟠 Use Claude: your plan, an API key, or through OmniRoute

There are three ways to use Claude, and they differ in what pays for it and which agent runs:

| Way | In `pivotal.toml` | Secret | What runs | Pays |
|---|---|---|---|---|
| **A. Claude Code on your Claude plan** | `agent = "claude"`, `model = "claude-sonnet-5-5"` | `CLAUDE_CODE_OAUTH_TOKEN` | the official Claude Code CLI | your Pro or Max plan |
| **B. Claude Code on an API key** | the same | `ANTHROPIC_API_KEY` | the official Claude Code CLI | Anthropic API, per use |
| **C. Claude models through OmniRoute** | `model = "anthropic/claude-sonnet-5-5"`, or that id in a `[models]` list | `ANTHROPIC_API_KEY` | omp, or your scripts | Anthropic API, per use |

**A. Your Claude plan.** On your own computer, with Claude Code installed and logged in, run `claude setup-token`
and copy the token it prints (a "one-year OAuth token", [code.claude.com/docs/en/authentication](https://code.claude.com/docs/en/authentication),
read 2026-12-29). Add it as the repository secret
`CLAUDE_CODE_OAUTH_TOKEN`, then add this job, which uses the
starter's [`goals/hello.md`](https://github.com/0xctx/pivotal-starter/blob/main/goals/hello.md):

```toml
[jobs.claude-hello]
agent = "claude"
model = "claude-haiku-5-5"     # Claude Code builds with Haiku
reviewer = "claude"
review = "claude-sonnet-5-5"   # Claude Code reviews with Sonnet
goal = "goals/hello.md"
writes = ["docs/**"]
verify = "test -s docs/hello.md"
```

This job needs only the Claude secret: OmniRoute does not even start. Model names for Claude Code are Claude names
such as `claude-haiku-5-5`, without a provider prefix.

**Mix builders and reviewers.** `agent` picks who builds and `reviewer` picks who reviews; each side runs on its own:

| Builder | Reviewer | In the job | Secrets |
|---|---|---|---|
| Claude Code (Haiku) | Claude Code (Sonnet) | `agent = "claude"`, `model = "claude-haiku-5-5"`, `reviewer = "claude"`, `review = "claude-sonnet-5-5"` | Claude only |
| Claude Code | a model through OmniRoute | `agent = "claude"`, `model = "claude-haiku-5-5"`, `review = "gemini/gemini-3.8-flash"` | Claude and Gemini |
| omp on a model through OmniRoute | Claude Code | `agent = "omp"`, `model = "gemini/gemini-3.8-flash"`, `reviewer = "claude"`, `review = "claude-sonnet-5-5"` | Gemini and Claude |
| omp on a model through OmniRoute | a model through OmniRoute | `agent = "omp"`, `model = "coder"`, `review = "checker"` | provider keys only |

The Claude Code reviewer runs in its own box with no tool but Read, sees only the task, the diff and the test
result, and its answer is parsed on the runner; anything that is not a clear READY counts as NEEDS FIXES.

The gate adds the token to Claude Code's calls to `api.anthropic.com`. The Claude Code process never holds it, and
OmniRoute never sees it. Whether unattended use fits your plan's terms is for you to check.

**B. An API key.** The same job, with the secret `ANTHROPIC_API_KEY` (from platform.claude.com) instead. If both
secrets are set, the plan token is used.

**C. Claude through OmniRoute.** Any job can name an Anthropic model as `anthropic/<model>`, alone or in a fallback
list such as `coder = ["anthropic/claude-sonnet-5-5", "gemini/gemini-3.8-flash"]`. OmniRoute's provider id for
Anthropic's API is `anthropic` (docs/reference/PROVIDER_REFERENCE.md in the pinned image), so its secret is
`ANTHROPIC_API_KEY`. This uses an API key only.

Good to know:

- 🧑‍⚖️ **Any pairing may auto-merge.** Haiku building and Sonnet reviewing, or even Sonnet reviewing Sonnet, is
  fine: the reviewer starts fresh and sees only the task, the diff and the test result. Auto-merge itself stays off
  unless the job sets `auto`, and then covers only text files ([🤝 Auto-merge](security.md#-auto-merge)).
- 🔌 **Skills and MCP servers** load into Claude Code the same way as into omp.
- 🚫 **What Pivotal does not do:** it never puts your plan's token into OmniRoute to run other agents or scripts on
  your subscription. OmniRoute can hold a Claude Code login and rename other tools' requests so that Anthropic does
  not refuse them as third-party clients (`CLAUDE_DISABLE_TOOL_NAME_CLOAK` in docs/reference/ENVIRONMENT.md of the
  pinned image); Pivotal uses neither. Claude Code itself also runs only on Claude models here: `model` (and
  `review`, with `reviewer = "claude"`) takes a Claude model name.

## 10. 🔄 Update Pivotal

Your repo runs the engine at one exact commit, named twice in `.github/workflows/pivotal.yml`: on the `uses:` line
after `engine.yml@`, and as `engine_ref`. To update, open that file on GitHub (the pencil icon), replace both with
the newest commit id from [the engine's commits](https://github.com/0xctx/pivotal/commits/main), and commit. Both must
be the same commit: when they differ, the run starts nothing and its summary says "set engine_ref to …". Nothing
else changes: `pivotal.toml` keeps working, and an unknown key is refused with a clear message.

**Many repos at once.** With the
[GitHub CLI](https://cli.github.com), this opens one pull request per repo that changes both lines; you review and
merge each:

```sh
NEW=<the engine commit id>
for repo in you/pivotal-starter you/pivotal-charts; do
  dir=$(mktemp -d) && gh repo clone "$repo" "$dir" -- --depth 1 && cd "$dir" || continue
  git switch -c "pivotal-engine-${NEW:0:7}"
  sed -i -E "s/(engine\.yml@)[0-9a-f]{40}/\1$NEW/; s/(engine_ref: )[0-9a-f]{40}/\1$NEW/" .github/workflows/pivotal.yml
  git commit -am "Run Pivotal engine ${NEW:0:7}" && git push -u origin HEAD \
    && gh pr create --fill --body "Updates both engine lines to $NEW."
  cd - >/dev/null
done
```

Pushing a change to `.github/workflows/` needs the `workflow` scope, which "grants the ability to add and update
GitHub Actions workflow files" ([GitHub docs](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps),
read 2026-12-17): run `gh auth refresh -s workflow` once first.

## 🗄 Any PostgreSQL

Supabase, Aiven or your own: every job that talks to a database reads one secret, `DATABASE_URL`, a PostgreSQL
connection string such as `postgresql://user:password@host:5432/postgres`. Any PostgreSQL works if it accepts
connections from GitHub's Actions runners. Only the boxes that list `DATABASE_URL` under `secrets` get it, and every output is scanned for it.

| Where | Where the URL is | The free plan |
|---|---|---|
| [Supabase](https://supabase.com) | **Connect** (top of the project page) > **Shared pooler, session mode**; put your database password in it. That pooler is the IPv4 one (supabase.com/docs/guides/database/connecting-to-postgres, read 2026-12-17) | "Limit of 2 active projects"; "Free projects are paused after 1 week of inactivity" (supabase.com/pricing, read 2026-12-17) |
| [Aiven](https://aiven.io) | the service's **Overview** > **Quick connect**; the string ends in `?sslmode=require` | no credit card, 1 GB disk, `max_connections` 20 and one free service of each type per organization (aiven.io/docs/products/postgresql/concepts/pg-free-tier, read 2026-12-29); powered off after no continued activity, with a notice first (aiven.io/docs/platform/concepts/free-plan, read 2026-12-17) |
| any other PostgreSQL | its connection string, with the password in it | yours to check |

**A database you change by merging.** Copy [`db/migrate.sh`](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/db/migrate.sh)
from pivotal-issue-to-pr into your repo, add this job, and put each change in a new file under `db/migrations/`, such
as `0002_add_column.sql`:

```toml
[jobs.migrate]
run = "sh db/migrate.sh"
image = "postgres@sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8"  # 19.0-alpine
changes = ["db/migrations/**"]
secrets = ["DATABASE_URL"]
net = "internet"
```

When you merge a file, `migrate` runs it once, in one transaction, in name order, and records it in the table
`schema_migrations`. It refuses psql commands (a `\` outside quotes), a file that controls its own transaction, and a file
changed after it ran. Your merge is the review: read the SQL first.

pivotal-charts can also [copy its readings](https://github.com/0xctx/pivotal-charts#-copy-the-readings-into-any-postgresql)
into the same database.

## ⏱ When scheduled jobs run

### Schedule

`every` is the least time between two runs of a job, not a timetable. The workflow asks GitHub for a run once an
hour (`cron: "17 * * * *"`), and each run starts every job whose `every` has passed, less 10 minutes. `every` takes
hours or days, at least `1h`: `6h`, `1d`, `7d`.

GitHub starts scheduled runs late and may drop them: a `schedule` run "can be delayed during periods of high loads"
and "some queued jobs may be dropped" ([GitHub docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), read 2026-12-17). Expect scheduled runs to come hours apart, and the first one hours after you create the repo. A
run you start by hand begins within seconds. When a run starts a job more than 2 hours after it was due, the run's
summary says so.

### On-time runs

When a job must run close to its time, let an outside timer start the workflow: cron-job.org, or a Cloudflare
Worker for many repos (their prices are on their own sites). The [⏰ On-time runs recipe](../recipes/tick/README.md) has the browser steps, the token to
make (it reaches only Actions, on the repos you pick) and what that token could do if it leaked. The hourly `schedule` stays as the backup.

## 🛑 What Pivotal never does on its own

Some steps always wait for a person, whatever `pivotal.toml` says:

- **Merge an agent's code.** Auto-merge takes only text files in a job's `auto` paths, under every condition in
  [🔐 Auto-merge](security.md#-auto-merge). A test that passes does not prove a change is right, so code, scripts,
  executables, links, deletions and SQL from an agent always wait for your review. A script job is your own code: it
  commits what its `writes` allows straight to the default branch, unless you set `to = "pr"`.
- **Change a database.** A migration runs only after you merge its `.sql` file, and SQL never merges on its own.
  The [`migrate` job](#-any-postgresql) runs each file
  once, in one transaction, and refuses psql commands and a file changed after it ran. A dropped table stays
  dropped: read the SQL before you merge.
- **Update the engine or the workflows.** No job writes `pivotal.toml` or `AGENTS.md`; an agent can only propose a
  change to them in a pull request you merge. No job touches `.github/` at all: you edit the workflow yourself
  ([🔄 Update Pivotal](#10--update-pivotal)).
- **Speak for you.** Pivotal posts nowhere by itself; [pivotal-bluesky](https://github.com/0xctx/pivotal-bluesky) posts only drafts you merged. An issue from
  someone without write access becomes an agent's task only when a writer comments `/pivotal`, and that pull request
  never merges on its own.
- **Spend money.** Pivotal has no account or bill of its own. A job spends only through keys you add, within the
  limits you set with each provider.
- **Keep going when told to stop.** The variable `PIVOTAL_PAUSE` = `1` stops a repo, and set on an organization it
  stops every repo that can read it ([🧰 Settings](#-settings-you-will-use)).

## 🍳 Recipes

Copy one into `pivotal.toml`, change the names, commit. Every key is in the [📖 reference](spec.md).

| I want to… | Use | See it working |
|---|---|---|
| ⏰ run a script every day | `run = "..."`, `every = "1d"` | [starter `daily-idea`](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml) |
| 🤖 call a model from a script | `net = "models"`, then POST to `$PIVOTAL_GATE/v1/chat/completions` with `$PIVOTAL_MODEL` | [starter `scripts/ask.py`](https://github.com/0xctx/pivotal-starter/blob/main/scripts/ask.py) |
| 📥 work through hundreds of items with retries | one job with `emits = "videos"`, another with `takes = "videos"` | [pivotal-youtube `feed` and `transcribe`](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml) |
| 🔗 run one job after another, or after any of several | `after = "collect"`, `after = ["scan", "deploy"]` | [pivotal-charts `site`](https://github.com/0xctx/pivotal-charts/blob/main/pivotal.toml) |
| 🔁 rebuild when a pull request is merged | `changes = ["games/**"]` | [arcade `gallery`](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml) |
| 👀 review a script's output before it lands | `to = "pr"` | [pivotal-charts `note`](https://github.com/0xctx/pivotal-charts/blob/main/pivotal.toml) |
| 🐳 use any command-line tool | `image = "name@sha256:..."` | [starter `readme-site`](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml) |
| 🏭 turn issues into pull requests | `agent = "omp"`, `issue = "label"`, `writes`, `verify` | [starter `factory`](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml) |
| 🍴 fix an issue in someone else's project, from my fork | `upstream = true` on an issue job | [the job to copy](#-fix-an-issue-in-someone-elses-project) |
| 🗂 plan big work and split it into tickets | `tickets = 4` (and `cross = true` for a reviewer from another maker) | [issue-to-pr `piv`](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml) |
| 🟠 use my Claude plan | `agent = "claude"` and the secret `CLAUDE_CODE_OAUTH_TOKEN` ([all three Claude options](#9--use-claude-your-plan-an-api-key-or-through-omniroute)) | [the job to copy](#9--use-claude-your-plan-an-api-key-or-through-omniroute) |
| ✍️ describe a job in plain English, get it as a pull request | an agent job that may write `pivotal.toml`, with `verify = "python3 -I /engine/pivotal/cli.py check /work"` | [starter `automate`](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml) |
| 💬 get run news on your phone, in Slack or in Discord | the secret `PIVOTAL_WEBHOOK`: an ntfy topic URL or an incoming-webhook URL | [🧰 Settings](#-settings-you-will-use) |
| 🆓 more free models, on my Cloudflare account | the secrets `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`, a `cloudflare-ai/...` model | [☁️ Workers AI](omniroute.md#cloudflare-workers-ai-free-every-day) |
| ☁️ publish a site on my own domain, free | `pages = "_site"`, `cloudflare = { name = "my-site", domain = "www.example.com" }` | [☁️ how](#5--publish-a-website) |
| ✅ let safe text changes merge themselves | `auto = { paths = ["docs/**"] }` | [awesome `suggest`](https://github.com/0xctx/awesome-pivotal/blob/main/pivotal.toml) |

## 🧰 Settings you will use

| What | Where |
|---|---|
| Switch models for every job | `model = ` and `review = ` at the top of `pivotal.toml` ([🤖 Models](omniroute.md)) |
| Try a model on one run | Run workflow > **Use this model for this run only** |
| ⏸️ Stop a repo | Settings > Secrets and variables > Actions > Variables: `PIVOTAL_PAUSE` = `1` |
| ⏸️ Stop every repo of an organization | the organization's Settings > Secrets and variables > Actions > Variables: `PIVOTAL_PAUSE` = `1`, with repository access *All repositories*. The workflow reads it as `vars.PIVOTAL_PAUSE`, like a repo variable; on GitHub Free, private repos do not get organization variables ([GitHub docs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables), read 2026-12-17) |
| Use your Claude plan | `agent = "claude"` and a `CLAUDE_CODE_OAUTH_TOKEN` secret, from `claude setup-token` ([🟠 Use Claude](#9--use-claude-your-plan-an-api-key-or-through-omniroute)) |
| Publish a site | a script job with `pages = "folder"`; then Settings > Pages > Source: GitHub Actions ([☁️ or Cloudflare](#5--publish-a-website)) |
| 🩺 Check what is missing | Run workflow, type `doctor` in **Job to run now**: updates **Set up** in the **🧭 Pivotal inbox** issue |
| 💬 Run news on your phone, in Slack or in Discord | the secret `PIVOTAL_WEBHOOK`. **ntfy** (free, no account): install the ntfy app, subscribe to a topic name nobody could guess, and use `https://ntfy.sh/<that-topic>`; "the topic is essentially a password" (docs.ntfy.sh/publish, read 2026-12-13). **Slack** or **Discord**: the channel's incoming-webhook URL. It posts what the inbox comments on: a job that starts failing or needs setup again, pull requests and tickets opened, merges, and queue items that gave up, with no @-mentions |
| Let agents open pull requests | Settings > Actions > General > Workflow permissions > Allow GitHub Actions to create and approve pull requests, then Save |

## 🌟 Show it off

Add the topic `made-with-pivotal` to your repo (**About**, the gear icon, > **Topics**), and
[✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) lists it on its next daily run. A badge for your README:

```markdown
[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
```

## 🩹 When things go wrong

Start with the pinned **🧭 Pivotal inbox** issue, or the newest run under **Actions** > **pivotal**: its summary lists
each job, its status and why. To check the setup again, run the job `doctor`.

| You see | What it means | What to do |
|---|---|---|
| ⏳ a run marked *waiting* | a provider limit (HTTP 429, 503 or 529 on the last model call), or a script that exited with code 75 to say "later" | nothing: it retries on a later tick (a scheduled start of the workflow), 30 minutes later at first, doubling up to 6 hours; an item of a queue that said "later" is taken again after 30 minutes each time; after 7 days without progress it counts as failed, and a queue is then tried once a day |
| 🧭 a ❌ in the **Pivotal inbox** issue | a missing secret or setting (**Set up**), or a job whose last run failed (**Failing**, with the reason and the run link) | fix what it says; the next run moves the job to **Healthy** |
| 🔑 "needs setup: add the secret …" | the job names a key the repo does not have | add that secret (the [dashboard](https://0xctx.github.io/pivotal/#dashboard) links straight to the page), then **Run workflow**; left alone, a scheduled job tries again a day later |
| 📥 items that "used up their attempts" in the inbox | a queue item failed `attempts` times, retried with the same backoff | read the error and fix the cause, then run the job by hand: it tries them again |
| 🚫 no pull request from an agent | Actions may not open pull requests. The work is kept on its branch | open it from the link in the inbox or the issue, then tick Settings > Actions > General > Allow GitHub Actions to create and approve pull requests, then Save |
| 🟡 your own checks do not start on Pivotal's pull request | GitHub holds the workflows of a pull request that a workflow opened ([GitHub docs](https://docs.github.com/en/actions/concepts/security/github_token), read 2026-12-29) | press **Approve workflows to run** on the pull request |
| ✋ "a person edited pull request …" | you or someone else committed to Pivotal's open pull request, so it was not overwritten | merge or close it, then run the job again |
| 💤 a schedule stopped | GitHub turns off the schedule of a public repo after 60 days without repository activity ([GitHub docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule), read 2026-12-29), and may delay or skip a run | **Actions** > **pivotal** > **Enable workflow**; the dashboard marks a job stalled a day after it missed two runs |
| 🧵 two runs at once | runs that a label or a comment starts go one at a time per issue, and all other runs share one queue, so two runs never take the same items; up to 100 runs wait in a queue ([GitHub docs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency), read 2026-12-29) | nothing: each starts when the one before it ends |

---

➡️ **Next:** [📖 every key in pivotal.toml](spec.md) · [🤖 choosing models](omniroute.md) ·
[🔐 what keeps your keys safe](security.md) · [✨ templates and repos built with them](https://github.com/0xctx/awesome-pivotal)
