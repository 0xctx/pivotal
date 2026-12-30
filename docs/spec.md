# 📖 pivotal.toml reference: every key, every rule

> 🧭 [Pivotal](https://github.com/0xctx/pivotal) · [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md)
> · **📖 Reference** · [🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md)
> · [🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md)
> · [🧩 Templates](https://github.com/0xctx/awesome-pivotal#templates)

The complete reference for `pivotal.toml`, the one file that tells Pivotal what to run on GitHub Actions. It is
generated from the engine's own schema (`pivotal/spec.py`, by `tools/gendocs.py`), so it always matches what the
engine checks. Every repo gets a copy as `PIVOTAL.md`, so people and AI agents editing `pivotal.toml` read the same
rules.

**On this page:** [The file](#-the-file) · [Job keys](#-job-keys) · [Rules the engine enforces](#-rules-the-engine-enforces)

## 📄 The file

```toml
version = 1
model = "coder"      # default model for every job: "provider/model", or a name from [models]
review = "checker"   # default model that checks each agent change

[models]             # your names for lists of models; each list is tried in order
coder = ["cloudflare-ai/@cf/zai-org/glm-4.7-flash", "gemini/gemini-3.8-flash"]
checker = ["gemini/gemini-3.8-flash"]
spread = { models = ["groq/openai/gpt-oss-20b", "gemini/gemini-3.8-flash"], strategy = "round-robin" }  # take turns

[store]                                 # optional: files kept outside git
kaggle = "your-kaggle-username/my-store" # a private Kaggle dataset, created on first write

[gpu]                                   # optional: your own GPU model, named gpu/<model> in a list (docs/gpu.md)
model = "gpt-oss-20b"                   # one of data/gpu-models.json
hosts = ["modal"]                       # tried in order, each with its [gpu.<host>] table

[gpu.modal]
workspace = "your-modal-workspace"

[jobs.pull]                             # the job's name: lowercase letters, digits and dashes
run = "python3 scripts/pull.py"         # a script job ...
# agent = "omp"                         # ... or an agent job
```

A job runs when its trigger fires (`every`, `after`, `changes`, `issue`, or a queue with due items), or by hand:
Actions > pivotal > Run workflow, with the job's name. Unknown keys, bad values and unsafe paths refuse the whole
file, and the run's summary names the key and the fix.

There are two kinds of job:

- 🛠️ **Script jobs** (`run = "..."`) run your command in a container: fetch data, build a site, call a model, post.
- 🤖 **Agent jobs** (`agent = "omp"` or `"claude"`) give an AI coding agent a goal or an issue, check its change
  with your `verify` command and a second model, and open a pull request.

## 🔑 Job keys

The last column links to a template that uses the key, so you can see it working.

| Key | Jobs | Default | What it does | See it in |
|---|---|---|---|---|
| `run` | script |  | Shell command run in the box from the repo root. Makes the job a script job. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `agent` | agent |  | omp or claude. Makes the job an agent job. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `every` | script and agent |  | The shortest gap between runs, at least 1h: 6h, 1d. Runs start on a scheduled tick, which GitHub can start hours late (docs/guide.md#schedule). | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `after` | script and agent | `[]` | Run after this job finishes ok, or after any of a list of jobs: "scan" or ["scan", "deploy"]. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml), [charts](https://github.com/0xctx/pivotal-charts/blob/main/pivotal.toml) |
| `changes` | script and agent | `[]` | Run when a push to the default branch (a pull request you merge too) changes a file under these paths. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml) |
| `issue` | agent |  | Run when a writer adds this label to an issue, or comments /pivotal <job> on any issue. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml), [charts](https://github.com/0xctx/pivotal-charts/blob/main/pivotal.toml) |
| `goal` | agent |  | File holding the standing goal for scheduled or manual runs (instead of an issue). | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `image` | script and agent | pinned python image | Container image for the box and verify, pinned by digest. It needs sh; the run command replaces its entrypoint. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml), [audit](https://github.com/0xctx/pivotal-audit/blob/main/pivotal.toml) |
| `timeout` | script and agent | `30` | Minutes before the box is stopped. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml), [issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml) |
| `net` | script | `none` | Script network: none, models (only the models, at $PIVOTAL_GATE), or internet. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `secrets` | script | `[]` | Secret names the script box gets as environment variables. Never one of Pivotal's own: PIVOTAL_WEBHOOK, the Modal tokens or the GPU endpoint secrets. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml), [audit](https://github.com/0xctx/pivotal-audit/blob/main/pivotal.toml) |
| `writes` | script and agent | `[]` | Paths the job may change. Others are ignored (scripts) or refused (agents). | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `to` | script | `main` | Where script changes go: commit to the default branch, or a PR. | [charts](https://github.com/0xctx/pivotal-charts/blob/main/pivotal.toml), [gpu](https://github.com/0xctx/pivotal-gpu/blob/main/pivotal.toml) |
| `pages` | script |  | Folder the script builds; published to GitHub Pages when the run is ok. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml) |
| `cloudflare` | script |  | Publish the pages folder to Cloudflare Workers instead: {name, domain (optional), spa (optional: true serves index.html for every unknown path, for a single-page app)}. Needs the secrets CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID. |  |
| `emits` | script |  | Queue the script adds items to (it writes out/items.jsonl). | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml) |
| `takes` | script |  | Queue the script works through (in/items.jsonl in, out/results.jsonl back). | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml) |
| `batch` | script | `10` | Items per box. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml) |
| `parallel` | script | `1` | Boxes at once. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml) |
| `attempts` | script | `3` | Tries per item before it is dead. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml) |
| `model` | script and agent | top-level value | Model: provider/model or a [models] name. Builds (agent jobs) or is $PIVOTAL_MODEL (scripts). | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml), [gpu](https://github.com/0xctx/pivotal-gpu/blob/main/pivotal.toml) |
| `review` | agent | top-level value | Model that checks each agent change, in a fresh session. The builder's own model works too. |  |
| `reviewer` | agent | `omniroute` | Who runs the review: omniroute (review is a provider/model or a [models] name) or claude (Claude Code; review is a Claude model name). |  |
| `verify` | agent |  | Command that must pass in a box with no network and no secrets. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml) |
| `rounds` | agent | `2` | Build, verify and review rounds before giving up (and plan rounds, with plan). | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml), [issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml) |
| `plan` | agent | `false` | Plan first: the agent writes a plan and the reviewer approves it before any code. The build follows the plan, and the pull request shows it. | [issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml) |
| `tickets` | agent |  | Plan, then split the work into up to this many tickets: issues built in parallel, each verified and reviewed, landed one at a time on one pull request. Issue jobs only. | [issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml) |
| `cross` | agent | `false` | Refuse the spec unless the reviewer's models come from another maker than the builder's (say Google reviewing OpenAI). | [issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml) |
| `skills` | agent | `[]` | Skills the agent loads: repo folders holding a SKILL.md, or github:owner/repo/path@<commit>. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml), [bluesky](https://github.com/0xctx/pivotal-bluesky/blob/main/pivotal.toml), [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml) |
| `mcp` | agent | `[]` | MCP servers the agent loads: {url} through the gate (with secret or headers naming repo secrets), {npm} or {pip} installed for it, or {command}. | [starter](https://github.com/0xctx/pivotal-starter/blob/main/pivotal.toml) |
| `store` | script and agent |  | Mount the Kaggle store at /store: read, or write (script jobs). Needs [store] at the top. | [youtube](https://github.com/0xctx/pivotal-youtube/blob/main/pivotal.toml), [brain](https://github.com/0xctx/pivotal-brain/blob/main/pivotal.toml) |
| `choose` | agent | `[]` | [models] names an issue may pick in a "Model" field of its issue form (for issue jobs). | [arcade](https://github.com/0xctx/pivotal-arcade/blob/main/pivotal.toml) |
| `upstream` | agent | `false` | For a repo that is a fork: put each fix alone on a branch that starts at the original project's own commit, with a link to open it there. Issue jobs only; you send it, Pivotal never does. |  |
| `auto` | agent |  | Opt-in auto-merge for text files under these paths (see docs/security.md). | [awesome-pivotal](https://github.com/0xctx/awesome-pivotal/blob/main/pivotal.toml), [brain](https://github.com/0xctx/pivotal-brain/blob/main/pivotal.toml) |

## 🧱 Rules the engine enforces

- The job name `doctor` is the built-in setup check: it lists what each job still needs in the 🧭 Pivotal inbox issue.
- Protected paths: `pivotal.toml`, `.github/**`, `**/CODEOWNERS`, `**/AGENTS.md`, `**/CLAUDE.md`, `**/.gitattributes`, `.gitmodules`. No job writes them. An agent job may propose a change to them in a pull request,
  which a person merges. Changes under `.github/` cannot be pushed by the workflow token, so they are refused.
- A script job's `writes` may not cover a protected path; a script commits straight to the default branch.
- Agent jobs always open a pull request. Auto-merge needs `auto`, and then all of these: every changed file is under
  `auto.paths` with one of the extensions `.md`, `.markdown`, `.txt`, `.csv`, `.tsv`, `.rst`, none is deleted, protected, executable, a symlink or a submodule; the
  change is within `max_lines` and `max_files`, and with `add_only = true` changes or removes no line; verify passed and
  the reviewer, who saw the whole change and task, answered READY; whoever wrote the task can write to the repo; the job
  used no decoy key in the last 7 days; fewer than `per_day` auto-merges in the last 24 hours; the repository variable
  `PIVOTAL_PAUSE` is not `1`. The merge names the exact commit it checked. Any model may review, the builder's own
  included: the reviewer is a fresh session that sees only the task, the diff and the test result.
- Models: a model is `"provider/model"` as OmniRoute names it, or a name from `[models]`. Each provider's key is a
  secret named after the provider: uppercased, other characters as underscores, then `_API_KEY` (`groq/...` →
  `GROQ_API_KEY`, `jina-ai/...` → `JINA_AI_API_KEY`). A name the workflow does not list needs
  [one more line in it](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-a-secret-with-a-name-of-your-own).
  The engine hands OmniRoute only the keys of providers your models name.
  A list moves to its next model when one fails or hits a limit, and skips providers with no key.
- Script boxes: `net = "none"` has no network; `"models"` reaches only the models (`$PIVOTAL_GATE/v1`, an
  OpenAI-style API; send `"model": "$PIVOTAL_MODEL"` or any provider/model or `[models]` name); `"internet"` has the
  internet. A script gets only the secrets it names, plus `$PIVOTAL_REPO` (owner/name) and `$PIVOTAL_JOB`.
- Queues: a script with `emits` writes one JSON object per line to `$PIVOTAL_OUT/items.jsonl`:
  `{"id": "...", "data": {"title": "..."}}`. A script with `takes` reads `$PIVOTAL_ITEMS` and writes one line per
  item to `$PIVOTAL_OUT/results.jsonl`: `{"id": "...", "ok": true}`, or `"ok": false, "error": "..."`, or
  `"permanent": true` for an item that can never work, or `"wait": true` when a service limit stopped it (it is
  tried again later and no attempt is counted). Failed items wait (30 minutes, doubling, at most 6 hours) and
  are dead after `attempts`. The 🧭 Pivotal inbox issue lists dead items; run the job by hand to try them again.
  A job with `takes` writes to the default branch or the store: it cannot set `to = "pr"`.
- A provider limit (HTTP 429, 503 or 529 on the last model call), or a script that exits with code 75, makes a run
  wait and retry on its own; after 7 days of waiting the job is reported as failed.
- The store: a job with `store = "read"` or `"write"` sees the store at `$PIVOTAL_STORE` (`/store`), read-only unless
  it writes. It needs the secret `KAGGLE_API_TOKEN` (or `KAGGLE_USERNAME` and `KAGGLE_KEY`). What a writing leg changes
  is merged with the other legs' changes and published as one new version of the private dataset after the run; if
  two legs change one file, the later leg's version is kept. A leg whose changes were not published fails, and its
  items are tried again. Agents read the store; only script jobs write it.
- Your own GPU (`[gpu]`, [docs/gpu.md](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md)): `gpu/<model>` goes
  only inside a `[models]` list, with another model after it; that model serves while your endpoint is down, queued
  or colder than `wait`. Every host in `hosts` needs its secrets. `[gpu.modal]` adds the job `gpu-deploy`, which you
  run by hand.
- Skills: `skills = ["skills/house-style", "github:owner/repo/path@<40-hex commit>"]`. A remote skill is fetched by
  that exact commit before the agent starts, regular files only. omp lists every skill in its system prompt and reads
  one when the task matches.
- MCP servers, all loaded by the agent at start:
  `{ name = "docs", url = "https://...", secret = "DOCS_TOKEN" }` is reached through the gate, which adds the token as
  `Authorization: Bearer`; `headers = { "X-API-Key" = "SEARCH_KEY" }` instead sends other headers (up to 4, each a
  secret's name, optionally after a prefix: `"Token $NAME"`);
  `{ name = "memory", npm = "@scope/server@1.2.3", args = [...] }` and `{ name = "fetch", pip = "server==1.2.3" }`
  are installed (exact version) by a box with no secrets, then run inside the agent's box;
  `{ name = "local", command = ["python3", "tools/server.py"] }` runs a command from the repo. A server inside the
  box has no network and gets no secret: one that must call an API belongs behind a `url`. omp offers MCP tools as
  commands the agent runs through its bash tool (for example `mcp__memory_read_graph`).

---

➡️ **Next:** [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) to set up a repo step by step ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) for what each rule protects ·
[🧩 Templates](https://github.com/0xctx/awesome-pivotal#templates) to start from a working example.
