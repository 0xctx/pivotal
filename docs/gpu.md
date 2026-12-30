# 🖥 Your own GPU model: open models on Modal or Kaggle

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
| `qwen4-35b-a3b` | Alibaba | 35B MoE, 3B active, plus a 20B n-gram table that stays in system RAM (its card) | apache-2.0 | 28.7 GB | 32.0 GB | 32,768 |
| `laguna-xs-2.1` | Poolside | the XS size of Laguna 2.1 | openmdw-1.1 | 18.2 GB | 20.5 GB | 32,768 |
| `gpt-oss-20b` | OpenAI | 20B, in its native MXFP4 file | apache-2.0 | 12.1 GB | 12.1 GB | 65,536 |
| `gemma-4-26b-a4b` | Google | 26B MoE, 4B active | apache-2.0 | 17.0 GB | 21.2 GB | 32,768 |
| `glm-4.7-flash` | Zhipu | the Flash size of GLM-4.7 | mit | 17.5 GB | 21.4 GB | 32,768 |
| `devstral-small-2-24b` | Mistral | 24B, the Small size of Devstral 2 | see the card | 14.3 GB | 16.8 GB | 32,768 |
| `nemotron-3.5-lightning-30b-a3b` | NVIDIA | 30B MoE, 3B active | see the card | 18.9 GB | 18.9 GB | 32,768 |

Model cards (read 2026-12-18):

- `qwen4-35b-a3b`: [unsloth/Qwen4-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF), revision `3260a77d6f04`
- `laguna-xs-2.1`: [bartowski/Laguna-XS-2.1-GGUF](https://huggingface.co/bartowski/Laguna-XS-2.1-GGUF), revision `8f7579d6ab7d`
- `gpt-oss-20b`: [ggml-org/gpt-oss-20b-GGUF](https://huggingface.co/ggml-org/gpt-oss-20b-GGUF), revision `41e8a94d15d6`
- `gemma-4-26b-a4b`: [unsloth/gemma-4-26B-A4B-it-GGUF](https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF), revision `c099eb48e663`
- `glm-4.7-flash`: [unsloth/GLM-4.7-Flash-GGUF](https://huggingface.co/unsloth/GLM-4.7-Flash-GGUF), revision `0d32489ecb9d`
- `devstral-small-2-24b`: [unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF](https://huggingface.co/unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF), revision `6e458b8add42`
- `nemotron-3.5-lightning-30b-a3b`: [ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF](https://huggingface.co/ggml-org/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF), revision `75d8aba6a80e`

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

