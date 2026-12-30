# 🔐 Security: what protects your repo and your keys, and what does not

> 🧭 [Pivotal](../README.md) · [🚀 Guide](guide.md) · [📖 Reference](spec.md) · [🤖 Models](omniroute.md) · **🔐 Security** ·
> [🧩 Templates](https://github.com/0xctx/awesome-pivotal#templates)

Pivotal runs AI agents and your scripts on GitHub Actions next to your secrets. This page lists every rule that keeps
them apart, the test that checks it, and the limits you should know.

**In one minute:** 🧱 code runs in sealed containers · 🔑 agents never hold a key · 🧪 a self-test proves it before
every agent run · ✍️ only one step can write, and it runs no AI · 🙋 only people with write access start anything ·
🧑‍⚖️ an agent's code changes always wait for you.

An agent's only way out, and what its work passes before it reaches you:

```mermaid
flowchart TB
  subgraph box["agent container"]
    a["agent<br/>no key · no internet"]
    h["honeytokens<br/>decoy keys it must never send"]
  end
  a -->|"the only way out"| g["egress gate<br/>allows model calls only,<br/>adds the real key"]
  g --> p["model provider"]
  a --> patch["patch"]
  patch --> s["secret scan<br/>every key the job held:<br/>raw, hex, base64, split"]
  s --> v["your verify command<br/>no network · no secrets"]
  v --> r["review by a second model"]
  r --> pr["pull request<br/>(auto-merge is opt-in,<br/>plain text only)"]
```

**Contents:** [The rules](#-the-rules-each-has-a-test-in-test) · [Skills, MCP servers and the store](#-skills-mcp-servers-and-the-store) ·
[What the static workflow trades](#-what-the-static-workflow-trades) · [Auto-merge](#-auto-merge) ·
[What it does not protect against](#-what-it-does-not-protect-against)

## 📜 The rules (each has a test in `test/`)

1. **Only apply writes.** The plan and run jobs have `contents: read`. Only the apply job holds write permissions
   (contents, pull requests, issues, dispatch), plus Pages for the deploy job. Apply runs engine code only: no repo
   code, no agent, no model. (`test_rules.Workflow`)
2. **Code runs in boxes.** On the runner host, only engine code runs. Scripts, agents and verify run in containers
   with all capabilities dropped, `no-new-privileges` and limits on processes and memory. Git on the host uses its
   own index, no hooks and no fsmonitor, so a box cannot plant code that the host runs.
3. **Agents hold no key.** The agent's box sits on an internal Docker network with no route out. Its only neighbour
   is the gate, which forwards an allowlist of paths (`/v1/chat/completions`, `/v1/messages`, `/v1/responses`,
   `/v1/models`, Anthropic's `/v1/messages`, `/v1/messages/count_tokens` and `/v1/models` for Claude Code, and the
   remote MCP servers you declare). A model call must name a model `pivotal.toml` declares, so an agent cannot
   reach a keyless provider, a router combo or a model you did not choose. The gate strips any
   credential the caller sent and adds the real one. It also drops OmniRoute's `x-omniroute-*` request headers, so a
   box cannot pin an account or change routing, caching or compression. OmniRoute, which holds the provider keys (and `CLOUDFLARE_ACCOUNT_ID`
   when a Workers AI model is used), is not on the box's network. Its admin API stays unreachable: GHSA-hf57-cqmx-p4gr is an unauthenticated remote-code-execution flaw
   in OmniRoute before 3.8.52 (github.com/cheaper-inference/OmniRoute/security/advisories/GHSA-hf57-cqmx-p4gr, read
   2026-12-29), and the pinned version is 3.8.56. (`test_gate`)
4. **Proved on every agent run.** Before the agent starts, a probe box on the same network tries to connect to the
   internet, the router, the host and the cloud metadata address, to resolve public names, and to reach the gate's
   admin paths. It also prints its environment, which is scanned for every secret value the job holds. Any
   success, or a missing report, fails the run closed. (`test_e2e.Isolation` shows the probe catches a leak on an
   open network.)
5. **Untrusted text stays data.** Issue text, model output and script output reach steps only as files or `env:`,
   never inside `${{ }}` in a `run:` line. Free text is never written into YAML. The agent gets an issue as GitHub
   shows it to you: comments and other hidden text are left out, and a picture, diagram or formula is only named, so
   nothing reaches the agent that you could not read before you started it. (`test_rules`, `test_everyday.Shown`)
6. **Who can start things.** Issue labels and `/pivotal` comments start a run only if the person has write, maintain
   or admin permission, read from the API. For a label, the issue's author needs it too. Bots and missing senders
   start nothing, and an API error starts nothing. A `/pivotal` comment checks the commenter only, so a writer can
   hand an outside bug report to the agent on purpose. When the issue's author cannot write, that run never
   auto-merges, and its pull request names the author and says so. Apply asks GitHub about the issue's author
   again before any merge, so a run that waited on a provider limit or was started by hand is held to the same rule. Because the author could edit the issue after
   the comment, the run reads when the title or body last changed, and refuses to start if that was after the
   comment; comment `/pivotal` again to run it on the new text. (`test_plan`, `test_addons_store.Outsider`)
7. **Scans.** Everything a leg (one job's part of a run) produces is scanned for every secret value of 8 characters or
   more in the repo (raw, hex, base64, split by whitespace) before upload. A hit discards the outputs and fails the leg. Reasons are redacted and cut to 200
   characters. The host never follows a link a box made: a published site and a skill are copied as regular files
   only, and apply refuses a write or delete that passes through a link in the repo. The run step reads the secrets
   once and re-runs itself with them on stdin, so its own starting environment holds none.
   (`test_rules.Scan`, `test_review`)
   **Honeytokens.** Every agent box also gets two fake keys, new each run, that look real: an `OPENAI_API_KEY` in its
   environment and a GitHub CLI token in its gh config. Nothing legitimate uses them. The gate refuses any request
   that carries one (in the path, a header or the body), and a leg whose request, output, patch or model text holds
   one fails with "decoy credential used (possible prompt injection)"; that job gets no auto-merge for 7 days.
   (`test_gate`, `test_review.Decoys`, `test_e2e`)
8. **Fail closed.** A missing or malformed result, state file, verdict or verify result is never applied, merged or
   posted. (`test_rules.Meta`, `test_rules.MergePolicy`)
9. **Plans and tickets are data.** A planning agent sees a read-only copy of the repo and writes only to its own
   output folder, which the host reads as bounded regular files: a plan, and tickets that are each a title and a goal.
   The plan and tickets pass the same review and secret scan as a change. Model text posted to an issue or pull
   request cannot @-mention anyone or close an issue with "fixes #12". The data branch keeps only a ticket's number,
   parent issue and state; its text lives in its issue. Tickets land on their own branch through the apply job, with every path checked again, and
   their pull request never merges on its own. (`test_fleet`)
10. **Pins.** Actions by commit SHA, images by digest, omp, Claude Code and Node by sha256, Wrangler and its
    dependencies by version and sha512 (`data/wrangler/package-lock.json`), and the Kaggle CLI and pivotal-youtube's tools by
    version and hash (`data/pins.json`, `data/kaggle-requirements.txt`,
    `templates/kb/kb/requirements.txt`).

## 🔌 Skills, MCP servers and the store

- Skills and MCP servers are fetched or installed before the agent starts; the agent's box still has no route out.
  A remote skill is pinned to a full commit, fetched by the host with git, and only its regular files are kept. npm
  and PyPI servers are installed at an exact version by a box with network and no secrets (npm with
  `--ignore-scripts`), then run read-only inside the agent's box. Their own dependencies are resolved by npm or pip
  at install time, not pinned by hash.
- A server inside the box gets no secret, since the agent could read it. A server that needs a key is a `url`
  server: the gate adds the key on the way out, and the agent never sees it.
- The store is a private Kaggle dataset. The engine gives the key only to its Kaggle box, which runs the official Kaggle
  CLI installed by hash (`data/kaggle-requirements.txt`), and to the run's store and gpu jobs, which cannot write to the
  repo; a script job gets it only when you name it in `secrets`. The host unpacks the store by hand: regular files only, no links, no paths outside it, at most
  4 GB. Store changes are scanned for secrets like every other output. The CLI's default license (CC0-1.0) is set
  on the dataset; it matters only if you make the dataset public. A store job's changes travel from the run job
  to the store job as a separate run artifact kept one day at most, and apply deletes it as soon as the store job
  is done; until then, as with any artifact of a public repo, anyone signed in to GitHub can download it. The
  leg's other outputs (kept 7 days) never hold store files.
- The setup check reads which secrets exist in the run job and passes on only the names a job still lacks; values
  never leave it. Agent and verify boxes see the engine's own code read-only at `/engine`, so a job can run
  `cli.py check`; it holds no key.
- No box gets the optional `PIVOTAL_WEBHOOK` secret; only the apply job uses it. It posts job names, statuses, short redacted
  reasons and pull request links, with @-mentions and Slack controls removed. Anyone who knows an ntfy.sh topic
  name can read it, so pick one nobody could guess.
- A Cloudflare deploy (`cloudflare` on a job) never puts the token near repo code. The job's box builds the site
  without it; the site is scanned for secrets; then the engine writes the Wrangler config itself (static assets
  only, no Worker code) and runs the pinned Wrangler in a fresh box holding only the site folder, read-only, and
  the two Cloudflare secrets. Wrangler is installed with `npm ci` from a lockfile that pins every dependency by
  hash, with install scripts off. Use a token scoped to Workers.

## 🔄 What the static workflow trades

The installed workflow passes your secrets to the engine one by one, by name, because GitHub's `secrets: inherit` works only
within one organization or enterprise
([workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax), read 2026-12-29).
It lists the names Pivotal's jobs and templates use; a secret with any other name stays with GitHub until you add a line
for it ([how](guide.md#-a-secret-with-a-name-of-your-own)). The engine's run step receives the listed secrets and hands each box
only what `pivotal.toml` names. So the runner host holds the listed secrets during a run. The host runs only engine code. A
container escape on the runner would expose them; to pass fewer, delete the lines of `.github/workflows/pivotal.yml` you do not use.

## 🤝 Auto-merge

Off unless a job sets `auto`. Then a pull request merges without you only when all of these hold: every changed file
is under `auto.paths` and is a plain text file (`.md`, `.markdown`, `.txt`, `.csv`, `.tsv`, `.rst`) with mode 100644;
none is protected; the change is within the size limits, and with `add_only = true` it changes or removes no line;
verify passed and the reviewer, who saw the whole change and task, said READY; whoever wrote the task can write to the
repo; the job used no decoy key in the last 7 days; fewer than `per_day` auto-merges in 24 hours; `PIVOTAL_PAUSE` is not `1`. The merge names the exact commit that was checked. When the default branch
changed the same lines while the agent worked, the issue is built again instead.

Which model reviews is your choice, the builder's own model included. The reviewer never shares the builder's
session: it is a separate call (or, with `reviewer = "claude"`, a separate Claude Code box) that sees only the task,
the diff and the test result, never the builder's reasoning. A reviewer from another maker can catch blind spots the
builder's model shares with itself. That is a quality choice; set `cross = true` and the spec requires it.

Why only text files: verify runs code the agent may have written, and that code can exit 0 before any test runs. A
change limited to files that verify never executes cannot fake its own check. An agent's code changes always wait for you.

A script job is your own code, so nothing reviews what it makes: it commits the files its `writes` allows straight to the
default branch, code included. Set `to = "pr"` to read each change first.

## 🚧 What it does not protect against

- A box can spend your model quota through the gate. Use provider spending limits.
- A script job with `net = "internet"` and secrets is your code with your keys; review what it runs and installs.
- A pinned tool can still be hostile at that pin.
- The secret scan does not find a value shorter than 8 characters, or one that is reversed, compressed or written in
  another encoding.
- Model output in a pull request can be wrong or misleading. Read before you merge.
- Remote MCP servers see what the agent sends them. An installed MCP server runs code from npm or PyPI inside the
  agent's box; pick servers you would run on your own machine.
- Kaggle holds your store under Kaggle's terms; read them before you store anything there.

---

➡️ **Next:** [🚀 set up a repo](guide.md) · [📖 every key in pivotal.toml](spec.md) · [🤖 choosing models](omniroute.md)
