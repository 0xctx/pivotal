"""Writes docs/spec.md from the schema in pivotal/spec.py and docs/models.md from data/omniroute-models.json."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pivotal import spec  # noqa: E402

HEAD = """# 📖 pivotal.toml reference: every key, every rule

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
"""

TAIL = """
## 🧱 Rules the engine enforces

- The job name `doctor` is the built-in setup check: it lists what each job still needs in the 🧭 Pivotal inbox issue.
- Protected paths: {protected}. No job writes them. An agent job may propose a change to them in a pull request,
  which a person merges. Changes under `.github/` cannot be pushed by the workflow token, so they are refused.
- A script job's `writes` may not cover a protected path; a script commits straight to the default branch.
- Agent jobs always open a pull request. Auto-merge needs `auto`, and then all of these: every changed file is under
  `auto.paths` with one of the extensions {text_ext}, none is deleted, protected, executable, a symlink or a submodule; the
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
  `{{"id": "...", "data": {{"title": "..."}}}}`. A script with `takes` reads `$PIVOTAL_ITEMS` and writes one line per
  item to `$PIVOTAL_OUT/results.jsonl`: `{{"id": "...", "ok": true}}`, or `"ok": false, "error": "..."`, or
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
  `{{ name = "docs", url = "https://...", secret = "DOCS_TOKEN" }}` is reached through the gate, which adds the token as
  `Authorization: Bearer`; `headers = {{ "X-API-Key" = "SEARCH_KEY" }}` instead sends other headers (up to 4, each a
  secret's name, optionally after a prefix: `"Token $NAME"`);
  `{{ name = "memory", npm = "@scope/server@1.2.3", args = [...] }}` and `{{ name = "fetch", pip = "server==1.2.3" }}`
  are installed (exact version) by a box with no secrets, then run inside the agent's box;
  `{{ name = "local", command = ["python3", "tools/server.py"] }}` runs a command from the repo. A server inside the
  box has no network and gets no secret: one that must call an API belongs behind a `url`. omp offers MCP tools as
  commands the agent runs through its bash tool (for example `mcp__memory_read_graph`).

---

➡️ **Next:** [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) to set up a repo step by step ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) for what each rule protects ·
[🧩 Templates](https://github.com/0xctx/awesome-pivotal#templates) to start from a working example.
"""


def used_in() -> dict[str, list[str]]:
    """Which template repos use each job key, read from the templates' own pivotal.toml files."""
    import tomllib

    from tools.release import TEMPLATES
    out: dict[str, list[str]] = {}
    for folder, repo in TEMPLATES.items():
        doc = tomllib.loads((ROOT / "templates" / folder / "pivotal.toml").read_text())
        for job in doc.get("jobs", {}).values():
            for key in job:
                if repo not in out.setdefault(key, []):
                    out[key].append(repo)
    return out


def spec_md() -> str:
    rows, seen = [], used_in()
    for key, (kinds, _, default, doc) in spec.JOB_KEYS.items():
        shown = str(default).lower() if isinstance(default, bool) else default  # as TOML writes it
        d = "" if default is None else ("top-level value" if default == "top" else
                                        "pinned python image" if default == "box" else f"`{shown}`")
        where = ", ".join(f"[{r.removeprefix('pivotal-')}](https://github.com/0xctx/{r}/blob/main/pivotal.toml)"
                          for r in seen.get(key, [])[:3])
        rows.append(f"| `{key}` | {' and '.join(kinds)} | {d} | {doc} | {where} |")
    return HEAD + "\n".join(rows) + "\n" + TAIL.format(
        protected=", ".join(f"`{p}`" for p in spec.PROTECTED), text_ext=", ".join(f"`{e}`" for e in spec.TEXT_EXT))


MODELS_HEAD = """# 📛 Models you can name

> 🧭 [Pivotal](https://github.com/0xctx/pivotal) · [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md)
> · [📖 Reference](https://github.com/0xctx/pivotal/blob/main/docs/spec.md)
> · [🤖 Models and keys](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) · **📛 Models you can name**

Write a model in `pivotal.toml` as `"provider/model"` and add the provider's secret under **Settings** > **Secrets and
variables** > **Actions**. The secret is the provider's id in capitals, other characters as underscores, plus
`_API_KEY`: `model = "groq/openai/gpt-oss-120b"` needs `GROQ_API_KEY`.
The workflow passes the keys of Anthropic, Cerebras, Cloudflare, DeepSeek, Gemini, Groq, Mistral, OpenAI, OpenRouter, xAI
and Z.ai by itself; another provider's key needs
[one more line](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-a-secret-with-a-name-of-your-own).

## 🆓 The providers the templates use

| Provider | Secret | Models |
|---|---|---|
"""
MODELS_BODY = """
## 🔎 Every other provider

OmniRoute {version}, the version Pivotal runs, knows {total:,} chat models from {n} providers. Every name is in
[`data/omniroute-models.json`](https://github.com/0xctx/pivotal/blob/main/data/omniroute-models.json): open it and
press Ctrl+F. Use the id before the slash exactly as it is written there, because the secret is named after it: a short
alias such as `aiml/` reads no key. A listed name is one OmniRoute knows; each provider decides which models your key may
use, and a provider that needs a login instead of a key does not work in Pivotal.

In a list, a wrong name is skipped for the next model. Alone, it fails the job, and the 🧭 Pivotal inbox issue says to
check the key and the model name. Claude through your Claude plan does not use these names: see
[🟠 Use Claude](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute).
"""


def models_md() -> str:
    data = json.loads((ROOT / "data" / "omniroute-models.json").read_text())
    prov = data["providers"]
    free = ("cloudflare-ai", "gemini", "groq")

    def secrets(p: str) -> str:
        key = spec.key_for(p + "/x")
        return " and ".join(f"`{k}`" for k in (key, *spec.COMPANIONS.get(key, ())))
    rows = [f"| {p} | {secrets(p)} | " + "<br>".join(f"`{m}`" for m in prov[p]) + " |" for p in free]
    return MODELS_HEAD + "\n".join(rows) + "\n" + MODELS_BODY.format(
        version=data["omniroute"], total=sum(map(len, prov.values())), n=len(prov))


GPU_HEAD = """# 🖥 Your own GPU model: open models on Modal or Kaggle

> 🧭 [Pivotal](https://github.com/0xctx/pivotal) · [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md)
> · [📖 Reference](https://github.com/0xctx/pivotal/blob/main/docs/spec.md) · **🖥 Your own GPU**

Pick an open model below, name it once under `[gpu]`, and put `gpu/<model>` first in a model list. Pivotal serves it
with llama.cpp on a Modal L4 or on a Kaggle T4 notebook, and when your endpoint is down, still queued or colder than
`wait`, the next model in the list serves, so a run never stops for it. The run record says which one served.

## 🧠 Pick a model

Each model is pinned by Hugging Face revision, file, size and sha256 in `data/gpu-models.json`, with a quant sized for
each host. The first file loads onto the GPU; Qwen4's second file is its n-gram table, which llama.cpp keeps in
system RAM. Sizes are what each host downloads.

| `gpu.model` | Maker | What it is | Licence | Modal L4 | Kaggle | Context |
|---|---|---|---|---|---|---|
"""

GPU_BODY = """
Two models from different makers let a GPU builder and a GPU reviewer pass `cross = true`, but one repo serves one
model at a time: put the other maker's model on a free API.

## ⚙️ Turn it on

```toml
[models]
coder = ["gpu/gpt-oss-20b", "cloudflare-ai/@cf/zai-org/glm-4.7-flash", "gemini/gemini-3.8-flash"]

[gpu]
model = "gpt-oss-20b"         # any gpu.model from the table
hosts = ["modal", "kaggle"]   # tried in this order; keep only the hosts you set up
wait = "8m"                   # the longest wait for a cold start, 1m to 30m

[gpu.modal]
workspace = "your-modal-workspace"

[gpu.kaggle]
kernel = "your-kaggle-name/pivotal-gpu"
url = "https://your-name.ngrok-free.dev"
```

A list that names `gpu/` must name another model after it. Every host in `hosts` needs its secrets, like a script's
own: until they are set, the jobs that use the list show **needs setup** in the inbox with the missing names.

To serve a model that is not in the table, give your repo its own catalog: `catalog = "models.json"` under `[gpu]`,
with the same shape as the engine's
[`data/gpu-models.json`](https://github.com/0xctx/pivotal/blob/main/data/gpu-models.json).
[pivotal-gpu](https://github.com/0xctx/pivotal-gpu)'s scout fills one each week by pull request. The engine checks
every entry before it serves one: a Hugging Face repo at a 40-character revision, only `.gguf` files with their size
and sha256, a context length, and llama-server flags from a short list (`-ot`, `-ctk`, `-ctv`, `--parallel`,
`--split-mode`, `--n-cpu-moe`, `-b`, `-ub`, each value checked). Anything else refuses the file. Auto-merge never
changes a `.json` file, so a person merges every catalog change.

## ☁️ Modal: many short calls

Every step is in the browser. You need four repo secrets and one run.

1. **Account.** Sign up at [modal.com](https://modal.com). The Starter plan "includes $30 of compute (GPUs, CPUs,
   Memory) per month" ([modal.com/pricing](https://modal.com/pricing), read 2026-12-29). Pivotal runs a GPU function,
   billed per second, so it draws on that.
2. **Spend limit, before anything else.** **Usage & Billing** ([modal.com/settings/usage](https://modal.com/settings/usage))
   holds "a monthly cap on net charges (what you pay out of pocket after credits are applied)"; only Owners and
   Managers set it ([modal.com/docs/guide/budgets](https://modal.com/docs/guide/budgets), read 2026-12-18).
3. **Your workspace name.** It is the part after `/apps/` when you open [modal.com/apps](https://modal.com/apps), and
   the start of every endpoint URL: `https://<source>--<label>.modal.run`, where "If your Workspace has only a single
   Environment, the `source` will just be the Workspace name"
   ([modal.com/docs/guide/webhook-urls](https://modal.com/docs/guide/webhook-urls), read 2026-12-18). With more than
   one environment, put the URL's whole part before `--` in `workspace`.
4. **Deploy token.** Make an API token in Modal's settings and add it to the repo under **Settings** > **Secrets and
   variables** > **Actions** as `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` (the names the client reads,
   [modal.com/docs/sdk/py/latest/config](https://modal.com/docs/sdk/py/latest/config), read 2026-12-18). Only the
   `gpu-deploy` box gets them.
5. **Proxy token.** Make one at [modal.com/settings/proxy-auth-tokens](https://modal.com/settings/proxy-auth-tokens)
   and add it as `MODAL_PROXY_KEY` (the token id, `wk-…`) and `MODAL_PROXY_SECRET` (the secret, `ws-…`). Modal takes
   them "joined with a period (`.`) and passed as a single `Authorization: Bearer` header", which is what the router
   sends; without them the endpoint answers no one
   ([modal.com/docs/guide/webhook-proxy-auth](https://modal.com/docs/guide/webhook-proxy-auth), read 2026-12-18).
6. **`pivotal.toml`.** Uncomment `[gpu]` and `[gpu.modal]`, set `workspace`, keep `hosts = ["modal"]` (or Modal
   first), and put `gpu/<model>` first in a model list. Commit.
7. **Deploy.** **Actions** > **pivotal** > **Run workflow**, type `gpu-deploy` in **Job to run now**, and click
   **Run workflow**. It deploys the Modal app `pivotal-gpu` and copies the model files into the Modal Volume
   `pivotal-gpu-models`, each checked by sha256. Run it again after you change `gpu.model`.

The endpoint is `https://<workspace>--pivotal-gpu.modal.run`. It runs on one L4 and scales to zero after 5 idle
minutes (`scaledown_window = 300`; Modal's default is 60 seconds and it takes 2 seconds to 60 minutes,
[modal.com/docs/guide/cold-start](https://modal.com/docs/guide/cold-start), read 2026-12-18). Prices on
[modal.com/pricing](https://modal.com/pricing) (read 2026-12-18): L4 $0.000206 a second (about $0.74 an hour by our
arithmetic), CPU $0.0000131 a core a second, memory $0.00000222 a GiB a second. To stop it at once: open
[modal.com/apps](https://modal.com/apps) and stop `pivotal-gpu`; an
app "is persisted indefinitely until you stop it via the web UI or the `modal app stop` command"
([modal.com/docs/guide/apps](https://modal.com/docs/guide/apps), read 2026-12-18). Run `gpu-deploy` to bring it back.

## 📓 Kaggle and ngrok: long batch runs and long contexts

Every step is in the browser. You need three repo secrets and your ngrok domain.

1. **Your own Kaggle account**: one per person, never shared, pooled or rotated. Kaggle's GPU quota, session limits
   and any phone check before a notebook may use a GPU or the internet are in your Kaggle settings.
2. **Kaggle token.** Open [kaggle.com/settings/api](https://www.kaggle.com/settings/api), click **Generate New Token**
   under **API**, and add the token as `KAGGLE_API_TOKEN` (the name the Kaggle client reads,
   [Kaggle/kaggle-cli docs/README.md](https://github.com/Kaggle/kaggle-cli/blob/main/docs/README.md), read
   2026-12-18). The legacy `kaggle.json` pair also works, as `KAGGLE_USERNAME` and `KAGGLE_KEY`; prefer
   the token, because a run stops when a file it would publish holds a secret's value, and your user name is one then.
3. **ngrok token.** Sign up free at [ngrok.com](https://ngrok.com), open
   [dashboard.ngrok.com/get-started/your-authtoken](https://dashboard.ngrok.com/get-started/your-authtoken) (the
   page ngrok's [getting-started guide](https://ngrok.com/docs/getting-started/) links, read 2026-12-18), and add the
   token as `NGROK_AUTHTOKEN`.
4. **ngrok domain.** "Every ngrok account, including free accounts, comes with a dev domain, such as
   `your-assigned-name.ngrok-free.dev`"; ngrok picks the name and it stays the same
   ([ngrok.com/docs/universal-gateway/domains](https://ngrok.com/docs/universal-gateway/domains/), read 2026-12-18).
   Copy yours from [dashboard.ngrok.com/domains](https://dashboard.ngrok.com/domains): ngrok documents both
   `.ngrok-free.app` and `.ngrok-free.dev` for free accounts, so use exactly what your dashboard shows.
5. **Endpoint key.** Add `GPU_ENDPOINT_KEY`: 40 or more random letters and digits, from your password manager's
   generator. Only your router and your notebook know it; you do not need to remember it.
6. **`pivotal.toml`.** Uncomment `[gpu]` and `[gpu.kaggle]`, set `kernel = "<your-kaggle-name>/pivotal-gpu"` and
   `url = "https://<your domain>"`, and put `gpu/<model>` first in a model list. Commit. Pivotal creates the private
   notebook and a private dataset `pivotal-gpu-secrets` the first time a run needs them.

When the domain does not answer, the `gpu` job pushes the notebook (private, internet on, the T4 machine shape
`NvidiaTeslaT4` in `pivotal/kgpu.py`) and waits at most `wait`. A notebook still queued then is named in the run
summary, the jobs use the next model, and the notebook may start later and serve the next run. It downloads pinned
llama.cpp (release b13409) and the model files, each checked by sha256. The release's prebuilt server needs glibc
2.38; on an older system the notebook builds it from the pinned source instead, which can take longer than a short
`wait`, so that first start serves a later run. It serves behind
your domain with the endpoint key, and leaves after 20 idle minutes, after 11 hours, or at once when your domain is
already online elsewhere ([ERR_NGROK_334](https://ngrok.com/docs/errors/err_ngrok_334/), read 2026-12-18). Nothing
keeps it alive. The ngrok free plan allows 1 GB of data out and 20,000 HTTP requests a month
([ngrok.com/docs/pricing-limits/free-plan-limits](https://ngrok.com/docs/pricing-limits/free-plan-limits), read
2026-12-18). To stop it at once, open the notebook `pivotal-gpu` under your Kaggle
profile's **Code** and stop its session.

## 🤔 Which host when

| | Modal | Kaggle |
|---|---|---|
| Best for | many short calls in a day | long batch runs, long contexts |
| Pays with | credits, then per second | your Kaggle notebook GPU quota |
| Waits for | a cold start | Kaggle's queue |
| Set up | 4 secrets and one `gpu-deploy` run | 3 secrets and an ngrok domain |

List both, Modal first, and Kaggle serves when Modal does not answer.

## 🧪 Test it live, step by step

1. **Check the setup.** **Actions** > **pivotal** > **Run workflow**, type `doctor` in **Job to run now**.
   The pinned **🧭 Pivotal inbox**
   issue lists every secret a listed host still lacks, by name.
2. **Wake the endpoint.** Run any job whose model list starts with `gpu/` (in the starter: `hello-agent` after you
   point its list at `gpu/`; in pivotal-gpu: `bench`). Open the run: its summary has a section **Your GPU endpoint**.
3. **Read the note** (the list below says what each means). `modal: up` or `kaggle: up after a start` means the
   endpoint passed the check: keyless `/v1/models` and `/v1/chat/completions` refused, and the keyed `/v1/models`
   lists your model.
4. **See who served.** Each job's line in the run summary, and its row in the run record, says
   `gpu/<model> served from <host>`, or why the next model served instead.
5. **Try it by hand.** In [pivotal-gpu](https://github.com/0xctx/pivotal-gpu)'s playground page, paste your endpoint
   URL and key: the page streams an answer straight from your browser, and the key stays in memory only.
6. **Stop it** when you are done: Modal's [apps page](https://modal.com/apps), or the Kaggle notebook's page. Both
   also stop on their own when idle.

What the run summary can say, and what to do:

- `modal: needs setup (MODAL_PROXY_KEY (for gpu on modal), …)`: a secret is missing. Add the named secrets and run
  again.
- `modal: up`, `kaggle: up`: the endpoint was already answering. Nothing to do.
- `modal: up after a start`, `kaggle: up after a start`: the gpu job woke it within `wait`. Nothing to do.
- `modal: cold after 8m`: no answer within `wait`. Run `gpu-deploy` once, check that `pivotal-gpu` is deployed on
  [modal.com/apps](https://modal.com/apps), or raise `wait` (up to `30m`).
- `kaggle: queued after 8m`, `kaggle: starting after 8m`: the notebook waits for a GPU or is still loading. Nothing
  to do: it serves a later run once it is up.
- `kaggle: error after 8m (…)`: the push failed, for the reason in brackets: check the token. With no
  brackets, the notebook itself failed: open its log on Kaggle.
- `started, but …`: the host started, then failed the check; the reason follows, as below.
- `…: not answering (502)` or `(no connection)`: nothing answers at that URL. Check `url` against your ngrok
  dashboard, or `workspace` against your Modal URL.
- `…: /v1/models answers without the key, so it is refused`: something serves your domain without a key. Stop it:
  Pivotal never sends a key to an open endpoint.
- `…: the key did not open /v1/models (401)`: the key differs from the notebook's, or the proxy pair is wrong. Make
  the secret again and run again.
- `…: the key did not open /v1/models (200)`: the endpoint serves another model. On Modal, run `gpu-deploy` again
  after you change `gpu.model`; on Kaggle, stop the old notebook, or wait the 20 idle minutes it takes to leave.

Except for `needs setup`, none of these stops a run: the jobs use the next model in each list. With a secret missing,
the jobs that use the list wait until you add it.

## 🔐 Who holds what

- The `gpu` job (before the others): the Kaggle key, the ngrok token, the endpoint key and the Modal proxy pair. Nothing
  of GitHub but the read-only checkout.
- `gpu-deploy`: `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`, nothing else. It runs the engine's Modal app, not repo code.
- The router: the endpoint key, or the Modal proxy pair, as provider `gpu`'s key. No box ever sees it, and no job
  can ask for these secrets or the Modal tokens in its `secrets`: the spec refuses them.
- The Kaggle notebook: the ngrok token and the endpoint key, through the private dataset (the notebook is pushed
  from the API, so Pivotal does not use Kaggle Secrets). No GitHub credential.
- Before each use, a `/v1/models` and a `/v1/chat/completions` without the key must be refused (401 or 403), or the
  endpoint is not used.
- A GPU model's output is model output like any other: scanned for secrets, checked, and a pull request by default.

"""


def gpu_md() -> str:
    """docs/gpu.md: the setup guide, with the model table from data/gpu-models.json."""
    cat = spec.gpu_catalog()

    def size(h: dict) -> str:
        return f"{sum(f['size'] for f in h['files']) / 1e9:.1f} GB"
    rows = [f"| `{n}` | {m['maker']} | {m['about']} | {m['license'] if m['license'] != 'other' else 'see the card'} | "
            f"{size(m['hosts']['modal'])} | {size(m['hosts']['kaggle'])} | {m['hosts']['kaggle']['ctx']:,} |"
            for n, m in cat.items()]
    cards = "\n".join(f"- `{n}`: [{m['repo']}](https://huggingface.co/{m['repo']}), revision `{m['revision'][:12]}`"
                      for n, m in cat.items())
    return GPU_HEAD + "\n".join(rows) + "\n\nModel cards (read 2026-12-18):\n\n" + cards + "\n" + GPU_BODY


# The landing page's three demos: a picture each repo's own runs keep current, and what its link says.
DEMOS = {"arcade": ("https://0xctx.github.io/pivotal-arcade/games/starhop/cover.svg", "Play"),
         "tracker": ("https://0xctx.github.io/pivotal-charts/chart.svg", "See the charts"),
         "profile": ("https://raw.githubusercontent.com/0xctx/pivotal-profile/main/data/profile.svg", "See one")}


def wall_json() -> str:
    """The landing page's templates: the demos first, then the rest, each with its pitch and its live site if it has one."""
    import json
    import tomllib

    from tools.release import TEMPLATES, pitch
    out = []
    for folder, repo in sorted(TEMPLATES.items(), key=lambda kv: ([*DEMOS, kv[0]].index(kv[0]), kv[0] == "awesome")):
        jobs = tomllib.loads((ROOT / "templates" / folder / "pivotal.toml").read_text()).get("jobs", {})
        site = any(j.get("pages") and not j.get("cloudflare") for j in jobs.values())
        title, line = pitch(folder)
        out.append({"repo": f"0xctx/{repo}", "title": title, "pitch": line,
                    "site": f"https://0xctx.github.io/{repo}/" if site else "",
                    **(dict(zip(("picture", "see"), DEMOS[folder], strict=True)) if folder in DEMOS else {})})
    return json.dumps(out, indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "dashboard" / "wall.json").write_text(wall_json())
    (ROOT / "docs" / "spec.md").write_text(spec_md())
    (ROOT / "docs" / "models.md").write_text(models_md())
    (ROOT / "docs" / "gpu.md").write_text(gpu_md())
    print("wrote docs/spec.md, docs/models.md, docs/gpu.md and dashboard/wall.json")
