# ⚡ Pivotal: AI agents and scheduled jobs on free GitHub Actions

**Label an issue and get a tested, reviewed pull request. Run any script on a schedule. Publish sites that rebuild
themselves.** One small file in your repo, no server, nothing to install.

[**➡️ Start with the starter**](https://github.com/0xctx/pivotal-starter) · [See it live](https://0xctx.github.io/pivotal/) · [How it works](#how-it-works)

| <a href="https://0xctx.github.io/pivotal-arcade/"><img src="templates/arcade/games/starhop/cover.svg" width="400" alt="Starhop, a browser game an AI built"></a> | <a href="https://0xctx.github.io/pivotal-charts/"><img src="templates/tracker/data/chart.svg" width="400" alt="A live chart, redrawn on each run"></a> |
|---|---|
| [Games an AI builds from an issue](https://github.com/0xctx/pivotal-arcade) | [Charts of any number, drawn from git](https://github.com/0xctx/pivotal-charts) |

## Quick start, all in the browser

1. Open [**pivotal-starter**](https://github.com/0xctx/pivotal-starter), click **Use this template**, and keep the copy
   public. Three jobs run at once, with no key.
2. Add one free model key under **Settings** > **Secrets and variables** > **Actions**: Cloudflare Workers AI's
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`) or Gemini's (`GEMINI_API_KEY`).
   [Where to get them](docs/guide.md#-which-free-key). With Cloudflare's, one maker's model builds and another's reviews.
3. Under **Settings** > **Actions** > **General**, tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.
4. **Actions** > **pivotal** > **Run workflow**, type `hello-agent` in **Job to run now**, then the green **Run
   workflow** button. An agent builds, a reviewer checks it in a fresh session, and a pull request opens for you to merge.

## Templates

Each is a repo you copy with **Use this template**.

| Template | What you get | Needs |
|---|---|---|
| 🧪 [pivotal-starter](https://github.com/0xctx/pivotal-starter) | scripts, a website and issue-to-pull-request agents in one repo | nothing to start, then a model key |
| 📈 [pivotal-charts](https://github.com/0xctx/pivotal-charts) | a live chart of any public number, with its history in git and RSS alerts | nothing |
| 👋 [pivotal-profile](https://github.com/0xctx/pivotal-profile) | a GitHub profile README that keeps itself up to date | nothing |
| 👾 [pivotal-arcade](https://github.com/0xctx/pivotal-arcade) | browser games an AI builds from an issue, in your own gallery | a model key |
| 🧭 [pivotal-issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr) | a spec, a reviewed plan, parallel builds and one tested pull request | a model key |
| 📣 [pivotal-bluesky](https://github.com/0xctx/pivotal-bluesky) | daily Bluesky posts an AI drafts and you approve by merging | a model key, Bluesky |
| 🎬 [pivotal-youtube](https://github.com/0xctx/pivotal-youtube) | a YouTube channel as a searchable site with summaries and chat | Groq, Kaggle |
| 🧠 [pivotal-brain](https://github.com/0xctx/pivotal-brain) | a private second brain you fill from your phone | a model key, Kaggle |
| 🛡 [pivotal-audit](https://github.com/0xctx/pivotal-audit) | smart contract flaws found, proven and fixed, then a testnet deploy | a model key |
| 🖥 [pivotal-gpu](https://github.com/0xctx/pivotal-gpu) | open models on your own Modal or Kaggle GPU, measured weekly | Modal or Kaggle |

Every key named here has a free tier. [✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) lists the
templates and the repos people build with them.

## How it works

Everything is in `pivotal.toml`, which you edit on GitHub:

```toml
model = "coder"                     # builds
review = "checker"                  # reads every change before you see it

[models]                            # tried in order: the next one takes over when a free limit is reached
coder = ["cloudflare-ai/@cf/zai-org/glm-4.7-flash", "gemini/gemini-3.8-flash"]
checker = ["gemini/gemini-3.8-flash", "cloudflare-ai/@cf/google/gemma-4-26b-a4b-it"]

[jobs.digest]                       # a script, once a day
run = "python3 scripts/digest.py"
every = "1d"
net = "models"                      # it may call AI models, and nothing else
writes = ["digest/**"]              # what it may commit; anything else it changes is dropped

[jobs.factory]                      # an agent: label an issue "pivotal", get a pull request
agent = "omp"                       # an open-source coding agent; "claude" runs Claude Code
issue = "pivotal"
writes = ["src/**", "tests/**"]
verify = "python3 -m unittest discover -s tests"   # must pass before the pull request opens
```

- **Agents hold no keys.** Each runs in a container with no internet. Its one way out is a small proxy that lets
  through model calls and the MCP servers you list, and adds your key on the way. A self-test proves that before every
  run. The engine itself, pinned by commit, receives the repo's secrets and hands each script only those it names.
  ([Security](docs/security.md))
- **No agent's change lands untested.** Your `verify` command must pass, and a reviewer checks the change in a fresh
  session. You merge. Merging without you is opt-in, and only for plain text files. A script you wrote commits straight
  to the paths you list, or opens a pull request if you say so.
- **One inbox.** A pinned issue says what is missing, with the link that fixes it, what failed, and what waits for you.
- **It waits out limits.** When a free limit is reached, the next model takes over, or the job runs again later.
- **Any tool, any model.** A script job runs any container image. Agents use [skills and MCP
  servers](docs/guide.md#6--give-agents-skills-and-mcp-tools). Models come from Cloudflare, Gemini, Groq, OpenAI, Anthropic
  and [many more](docs/models.md), [your Claude plan](docs/guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute)
  or [your own GPU](docs/gpu.md).
- **Bigger work is planned first.** An agent writes a plan, a reviewer approves it, and up to eight parts (you choose) are
  built side by side. ([How](docs/guide.md#-plan-first-tickets-and-a-second-makers-review))
- **Help other projects too.** On your fork of a project, an agent job puts its fix alone on a clean branch, for you to read
  and send yourself. ([How](docs/guide.md#-fix-an-issue-in-someone-elses-project))

This repo runs on itself: a weekly job in its own [`pivotal.toml`](pivotal.toml) looks for new releases of the
agents, Node, the box image and the router, checks their hashes, and opens a pull request.

## Questions

**Is it free?** GitHub Actions is free for public repos on standard runners. For private repos, GitHub Free includes $12
of Actions a month, about 2,000 minutes at $0.006 each
([GitHub docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions), read 2026-12-29). Models run
on your own keys, under each provider's limits.

**Can a stranger start my agents?** No. Issues, labels and `/pivotal` comments work only for people with write access.
You can hand a stranger's issue to an agent yourself, and that pull request never merges on its own.

**Can I use my Claude subscription?** Yes: set `agent = "claude"` and add a token from `claude setup-token`
([how](docs/guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute)). Whether unattended use fits your plan's
terms is for you to check.

**Can my site have its own domain?** Yes, free on Cloudflare: add one line to the job
([how](docs/guide.md#5--publish-a-website)).

**Can I add several keys to get past a free limit?** No. Limits count per account, not per key, and Pivotal does not pool
accounts. Add a second free provider to the list instead.

## Docs

[Guide](docs/guide.md): every step and click ·
[Reference](docs/spec.md): every key in `pivotal.toml` ·
[Models](docs/omniroute.md): lists, free tiers and keys ·
[Your own GPU](docs/gpu.md) ·
[Security](docs/security.md)

Made by [0xctx](https://github.com/0xctx) · [MIT licensed](LICENSE) · If it helped, [⭐ star it](https://github.com/0xctx/pivotal)
so others find it.
