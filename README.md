# ⚡ Pivotal: your GitHub repo, on autopilot

**Run AI agents, scheduled scripts, job queues and self-updating websites from one small file, `pivotal.toml`, on
free GitHub Actions.** No server, no database, nothing to keep running. Label an issue and get a reviewed pull
request. Your git history is the log.

[🚀 Quick start](#-quick-start-5-minutes-all-in-the-browser) · [🧩 Templates](#-templates-pick-one-and-click-use-this-template) ·
[🔧 How it works](#-how-it-works) · [📚 Docs](#-docs) · [❓ FAQ](#-faq) ·
[🌟 Made with Pivotal](https://github.com/0xctx/awesome-pivotal)

```toml
# pivotal.toml: the only file you write
model = "gemini/gemini-3.8-flash"   # builds (secret GEMINI_API_KEY)
review = "groq/openai/gpt-oss-20b"  # reviews: a second model from another maker (secret GROQ_API_KEY)

[jobs.digest]                       # 🛠️ a script, once a day
run = "python3 scripts/digest.py"
every = "1d"
net = "models"                      # it may call AI models, and nothing else

[jobs.factory]                      # 🤖 an AI agent: label an issue "pivotal", get a reviewed pull request
agent = "omp"                       # an open-source coding agent; "claude" runs Claude Code
issue = "pivotal"
writes = ["src/**", "tests/**"]
verify = "python3 -m unittest"
```

## ⏱ What you get, in 30 seconds

See it live: [🕹️ an AI-built game gallery](https://0xctx.github.io/pivotal-arcade/) ·
[📈 charts of the AI × onchain pulse](https://0xctx.github.io/pivotal-tracker/) ·
[🎬 a YouTube channel as a searchable site](https://0xctx.github.io/pivotal-kb/) ·
[🧭 the live wall of every template](https://0xctx.github.io/pivotal/).

- **Agents that open pull requests.** Label an issue; an agent builds in a sealed container, your tests run, a second
  model reviews (from another maker, when you add two keys), and you get a pull request.
- **Scripts on a schedule.** Scrape, chart, archive, post: any command in any pinned container image.
- **Sites and web apps that rebuild themselves**, free on GitHub Pages or Cloudflare: a README page, a React or
  Vite single-page app, an installable PWA ([how](docs/guide.md#5--publish-a-website)).
- **One inbox issue** that tells you what needs you.

## 🚀 Quick start (5 minutes, all in the browser)

1. Open [**pivotal-starter**](https://github.com/0xctx/pivotal-starter) and click **Use this template**.
2. **Actions** > **pivotal** > **Run workflow**, type `hello` in **Job to run now**. A file appears in your repo: it works, with no key.
3. Add a free model key: **Settings** > **Secrets and variables** > **Actions** > `GEMINI_API_KEY`
   ([aistudio.google.com/apikey](https://aistudio.google.com/apikey)), or [another free one](docs/guide.md#-which-free-key)
   such as Cloudflare Workers AI (Groq serves scripts and reviews, not agents: its free per-minute limit is too small).
4. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests** (in an organization's repo, an owner may first allow it in the organization's settings).
   Run the job `hello-agent`: an agent builds, a reviewer model checks it, a pull request opens.

The [🚀 Guide](docs/guide.md) walks through every step and every click.

## 🧩 Templates: pick one and click "Use this template"

| | Template | What it does | Shows off |
|---|---|---|---|
| 🧪 | [**pivotal-starter**](https://github.com/0xctx/pivotal-starter) | Every kind of job in one file: a script, a scheduled model call, a website from a container, an agent, the issue-to-PR factory with skills and MCP servers, a database you change by merging, your Claude plan | three jobs run with no key on the first push |
| 🕹️ | [**pivotal-arcade**](https://github.com/0xctx/pivotal-arcade) | Anyone requests a game in an issue and picks the model, style and twist; an AI builds it; the gallery credits them | issue forms that steer models, sandboxed AI output, rebuild on merge |
| 📈 | [**pivotal-tracker**](https://github.com/0xctx/pivotal-tracker) | The AI pulse: free models, the coding-agent star race, any number from a public API, charted from git on a schedule | git scraping, chained jobs, RSS alerts, a weekly AI note as a pull request |
| 🎬 | [**pivotal-kb**](https://github.com/0xctx/pivotal-kb) | A YouTube channel becomes a searchable website with chat; new videos are transcribed and summarized on their own | queues, retries, models taking turns, the Kaggle store, Pages |
| 👋 | [**pivotal-profile**](https://github.com/0xctx/pivotal-profile) | Your GitHub profile README, kept up to date by itself: latest work, stars, activity, and a weekly AI-drafted "now" line you approve | works with no key, a script that rewrites a file, an agent's pull request as approval |
| 📣 | [**pivotal-social**](https://github.com/0xctx/pivotal-social) | An agent drafts tomorrow's post; you approve by merging; a script posts it to Bluesky when it is due | agents with skills, approval by merge |
| 🧭 | [**pivotal-piv**](https://github.com/0xctx/pivotal-piv) | An idea in an issue becomes a one-problem PRD, then a plan approved by another maker's model, tickets built side by side, and one pull request with a screenshot of the page | plan and tickets, `cross`, a verify box that opens the page in Chromium with no network, a Supabase guestbook |
| 🛡 | [**pivotal-audit**](https://github.com/0xctx/pivotal-audit) | Audit, fix and deploy Solidity on Base Sepolia, with a step-by-step tutorial: Slither finds, an agent proves each real flaw with a Foundry PoC on a Base Sepolia fork, you fix, and a deploy you start goes out only when no proven flaw is left | a script in a digest-pinned image with sha256-pinned tools, an agent after a script, PoCs as proof, an audit that gates a testnet deploy |
| 🔬 | [**pivotal-lab**](https://github.com/0xctx/pivotal-lab) | The newest open models on free GPUs: a weekly scout proposes GGUF models from Hugging Face by pull request, your own endpoint on Modal or Kaggle serves one, a bench measures it, and a site shows the catalog, the leaderboard and a playground | `gpu/` in a model list, a repo's own checked model catalog, numbers-only results, a key kept in browser memory |
| 🛠 | [**pivotal-contrib**](https://github.com/0xctx/pivotal-contrib) | Name someone's public repo and issue in a form; an agent prepares the fix on that repo's code, a reviewer model checks it, and the branch lands on your fork with a link to open the pull request yourself | `target = "upstream"`, a pinned upstream commit, house rules and AI bans read first, a token only apply holds, nothing posted upstream |
| 🧠 | [**pivotal-brain**](https://github.com/0xctx/pivotal-brain) | A private second brain: capture from your phone in an issue, an agent files dated facts in a Markdown wiki, saved pages go to a private Kaggle dataset, and `TODAY.md` says what is due | small text merges on its own, a weekly review that never does, the Kaggle store, no site at all |
| ✨ | [**awesome-pivotal**](https://github.com/0xctx/awesome-pivotal) | The awesome list of everything made with Pivotal, which finds new repos by itself every day | discovery, a self-editing README, safe auto-merge |

Made something? Add the topic `made-with-pivotal` to your repo and it joins
[awesome-pivotal](https://github.com/0xctx/awesome-pivotal) on its next daily run (GitHub may start it late).

## 🔧 How it works

- 🧭 **One inbox, not a pile of issues.** The first run opens one pinned issue: what to set up (each ❌ with the
  link that fixes it), what is failing, what waits on you, and what is healthy. It is edited in place, and a comment
  (one notification) comes only when something new needs you.
- ✍️ **Describe a job, get a pull request.** In the starter, open a "New automation" issue in plain English; an agent
  writes the job, Pivotal's own checker accepts it, and you merge it.
- 📄 **One file.** Jobs, schedules, queues and models live in `pivotal.toml`
  ([every key](docs/spec.md)). The installed workflow never changes, so an agent can even add new automation by
  proposing a change to `pivotal.toml` in a pull request you merge.
- 🤖 **Models are names.** `model = "coder"` points at a list you write, like
  `coder = ["cloudflare-ai/@cf/zai-org/glm-4.7-flash", "gemini/gemini-3.8-flash"]`: the first is tried first, the next
  when one is out of quota, or with `strategy = "round-robin"` they take turns. One provider key is enough to start, and
  long tool output (test logs, builds) is compressed before it reaches the model, so free limits last longer.
  ([🤖 Models](docs/omniroute.md))
- 🔀 **Two makers by default.** The templates build with an open model (GLM-4.7-Flash on Cloudflare's free daily
  allowance) and review with Gemini, when you set both keys; with one, that maker does both.
- 🔐 **Agents can't leak your keys.** An agent runs in a container with no keys and no internet. Its only way out is
  the gate, a small proxy that lets through model calls only and adds your key on the way out. Before every agent run, a self-test proves the container cannot
  reach anything else. Skills and MCP servers load into the agent without opening that door.
  ([🔐 Security](docs/security.md))
- 🧑‍⚖️ **You stay in charge.** An agent's work must pass your test command (no network, no secrets) and a review by a
  reviewer model in a fresh session before it becomes a pull request. Merging without you is opt-in, and only for plain text files.
- 🗂 **Big work, planned like a team.** With `plan = true` a reviewer approves the agent's plan before any code. With
  `tickets = 4` the plan is cut into tickets, filed as issues, built side by side, each tested and reviewed, and
  landed one at a time on one pull request. With `cross = true` the reviewer must come from another model maker.
  ([how](docs/guide.md#-plan-first-tickets-and-a-second-makers-review))
- 🩹 **It heals itself.** Provider limits make a run wait and retry. Failed items retry with backoff. Anything that
  needs you shows in the inbox issue, and a job moves back to Healthy when it works again. Add the secret
  `PIVOTAL_WEBHOOK` and the news reaches your phone (ntfy), Slack or Discord too. A
  [📊 dashboard](https://0xctx.github.io/pivotal/#dashboard) shows every repo on one page.
- 🔁 **It runs on itself.** This repo has its own [`pivotal.toml`](pivotal.toml): every week its `pins` job looks for
  newer releases of everything Pivotal pins, checks each download against its publisher's hashes, and opens a pull
  request that a person merges after the Docker tests.

## 📚 Docs

| Read this | When you want to |
|---|---|
| [🚀 Guide](docs/guide.md) | set up a repo, add keys, run your first agent, use the factory, fix problems |
| [📖 pivotal.toml reference](docs/spec.md) | look up any key, with a link to a template that uses it |
| [🤖 Models and OmniRoute](docs/omniroute.md) | choose models, understand fallback lists and free tiers |
| [📛 Every model](docs/models.md) | all the `provider/model` names you can use, by provider, with each one's secret |
| [🖥 Your own GPU](docs/gpu.md) | serve an open model on Modal or Kaggle, tried before the free APIs |
| [🛠 Upstream fixes](docs/contrib.md) | an agent prepares a fix for someone else's public repo on your fork; you open the pull request |
| [🔐 Security](docs/security.md) | know exactly what protects your repo and your keys, and what does not |
| [✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) | see what others built, find skills and MCP servers |

## ❓ FAQ

**Is it free?** Public repos run on GitHub's standard runners at no cost; private repos use your plan's included
Actions minutes (2,000 a month on GitHub Free: docs.github.com, "GitHub Actions billing", read 2026-12-12). Models run on your own
keys: Groq, Gemini and Cloudflare Workers AI have free tiers with limits set by each provider
([🆓 free model keys](docs/guide.md#-which-free-key)).

**Do I need a server, a database or a CLI?** No. Everything runs on GitHub Actions, state lives in git, sites go to
GitHub Pages, and every step can be done in the browser.

**Can my site have its own domain?** Yes: add `cloudflare = { name = "my-site", domain = "www.example.com" }` to the
job that builds it, and it goes to Cloudflare Workers, free for static sites and single-page apps, with your
domain. See [☁️ Publish to Cloudflare](docs/guide.md#5--publish-a-website).

**Can I add several keys to get past a free limit?** No: free limits count per account or project, not per key
(Groq's [rate limits](https://console.groq.com/docs/rate-limits) and Gemini's
[rate limits](https://aistudio.google.com/docs/rate-limits) say so, read 2026-12-13), and Pivotal does not pool accounts. Add another free provider to the same model
list instead ([🆓 free model keys](docs/guide.md#-which-free-key)).

**Which AI models can I use?** Any `provider/model` that [OmniRoute](docs/omniroute.md) supports ([📛 the full list](docs/models.md)), in fallback lists
you name yourself. Agents run [omp](https://github.com/can1357/oh-my-pi) or, with `agent = "claude"`, Claude Code.

**Can I use my Claude subscription?** Yes. Set `agent = "claude"` and add the secret `CLAUDE_CODE_OAUTH_TOKEN` (from
`claude setup-token`). Claude Code can build, review (`reviewer = "claude"`), or both, with no OmniRoute. It also
pairs with any OmniRoute model. An Anthropic API key works too:
[all three ways](docs/guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute).

**Can an AI agent leak my API keys or push code on its own?** No: agents hold no key and only open pull requests.
See [🔐 Security](docs/security.md).

**Can strangers trigger my agents?** No. Issues, labels and `/pivotal` comments start a run only for people with write
access. You can hand an outsider's issue to an agent by commenting `/pivotal <job>`; that pull request never merges
on its own.

**Can my agents use skills and MCP servers?** Yes: skills from your repo or pinned by commit from any GitHub repo, and
MCP servers over HTTP (through the gate) or installed from npm or PyPI at an exact version. The
[starter](https://github.com/0xctx/pivotal-starter) shows both.

---

Made with ⚡ by [0xctx](https://github.com/0xctx) · [MIT licensed](LICENSE) · Built something? Add the topic `made-with-pivotal` and show it
off in [✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal).
