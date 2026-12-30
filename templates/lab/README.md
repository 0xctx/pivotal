# 🖥 Run open AI models on a free GPU

**Pick an open model, serve it on your own Modal or Kaggle GPU, measure its speed, and chat with it.** Each week the repo
looks for new models and proposes them to you.

[**➡️ Use this template**](https://github.com/0xctx/pivotal-gpu/generate) · [See the catalog](https://0xctx.github.io/pivotal-gpu/) · [Try one in a notebook](#try-one-in-a-notebook)

[![The catalog: open models, and the GPU files each one needs](.github/picture.png)](https://0xctx.github.io/pivotal-gpu/)

**What free means here.** Modal's Starter plan "includes $30 of compute (GPUs, CPUs, Memory) per month", and its L4 costs
$0.000206 a second, about $0.74 an hour ([modal.com/pricing](https://modal.com/pricing), read 2026-12-29); past the credit
it bills you, so set a spend limit. Kaggle uses your account's own notebook GPU quota, shown in your Kaggle settings.

## Try one in a notebook

No key and no GitHub needed, and mostly waiting: the first run can take 30 to 45 minutes, because it downloads a 12 GB
model and, on an older system, builds the server. Download [`kaggle/try.ipynb`](kaggle/try.ipynb) (the download button
on its GitHub page), open a new Kaggle notebook, choose **File** > **Import Notebook** and upload it. Turn on a T4 GPU accelerator and internet access in the notebook's settings panel, and run all cells. Kaggle may first ask you
to verify your phone before a notebook gets a GPU or the internet. It serves a model from
[`models.json`](models.json) inside the notebook, with no key, no GitHub and no tunnel, and you chat in the last cell.

## Start

1. **Use this template**, keep the copy public, and read on there: its links open your repo. Then **Settings** > **Pages** > **Source**: **GitHub Actions**,
   **Actions** > **pivotal** > **Run workflow**, and type `site`. The catalog goes live at `https://<you>.github.io/<repo>/`.
2. **Settings** > **Actions** > **General**: tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.
   Then run the job `scout`: its first pull request proposes new models.
3. Set up one GPU host, or both. Put your own names in `[gpu]` in [`pivotal.toml`](pivotal.toml), and delete the host you
   skip from `hosts`. Keys and tokens go in **Settings** > **Secrets and variables** > **Actions**.
   - **Modal** ([steps](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md#%EF%B8%8F-modal-many-short-calls)):
     set a spend limit first, then add `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `MODAL_PROXY_KEY` and
     `MODAL_PROXY_SECRET`, set `workspace`, and run the job `gpu-deploy` once.
   - **Kaggle** ([steps](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md#-kaggle-and-ngrok-long-batch-runs-and-long-contexts)):
     add `KAGGLE_API_TOKEN`, `NGROK_AUTHTOKEN` and `GPU_ENDPOINT_KEY`, and set `kernel` and `url` (your free
     ngrok domain from the ngrok dashboard, with `https://` in front).
4. In the same place, add one free model key. Cloudflare Workers AI's
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`) or Gemini's (`GEMINI_API_KEY`) answers when your GPU is off
   ([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)). Then run the job `bench`.

## What it runs

| Job | When | Key | What it does |
|---|---|---|---|
| `scout` | weekly | none | Reads Hugging Face's public API for trending GGUF models and the most downloaded from the publishers in `settings.official`. Keeps a model only with GGUF files, a declared licence, a text or image-text task, enough downloads and likes, and a quant whose files fit the budgets in `settings.budget_gb` (Modal L4 19.5 GB, Kaggle 24 GB). Pins revision, files, sizes and sha256. Opens a pull request; `scout/last.md` says what it added and what it skipped and why. |
| `bench` | weekly, or Run workflow | the GPU secrets and one free model key | Four fixed prompts to the served model: a short chat, a tool call, a 14k-token context and a code edit. Writes numbers only to [`bench/results.json`](bench/results.json): seconds, prompt and decode tokens per second, whether the tool call was valid. A row answered by the fallback model is marked and never counts. |
| `site` | after each bench, and when the catalog or site changes | none | The catalog with a filter (all, official, community, uncensored), the leaderboard, and the playground. |
| `gpu-deploy` | Run workflow | `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` | Deploys the Modal app and copies the model files into a Modal Volume, each checked by sha256. |

**Two tiers.** `official` models come from the labs and main quantizers listed in `models.json` > `settings.official`.
`community` is everyone else that passes the checks, including uncensored, abliterated, distilled and merged
variants, labelled by name so the site can filter them. Set `"community": false` to keep only official ones, and add
words to `"deny"` to skip names. Every new model is a pull request you read before you merge: a model is weights you
choose to run.

**Serve another model.** Change `model` under `[gpu]` and the `gpu/` name in `[models]`, keep in `hosts` only the
hosts [the catalog](models.json) lists for it (some fit one host only), then run `gpu-deploy` again
for Modal. The engine checks the entry first: GGUF files with their sha256, at a fixed revision, and only
llama-server flags from a short list.

## ✅ Check it worked

1. **Actions** > **pivotal** > **Run workflow**, type `doctor` in **Job to run now**: the pinned **🧭 Pivotal inbox** issue names any GPU secret
   still missing. It does not check the free model key from step 4.
2. Run the job `bench`. In the run's summary, **Your GPU endpoint** says `modal: up after a start`, `kaggle: queued
   after 8m` or what is missing; the bench line says which model served. Every note and its fix:
   [🧪 Test it live](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md#-test-it-live-step-by-step).
3. A Kaggle notebook still queued serves a later run: run `bench` again once it is up.
4. When `bench` has a row from your GPU, the site's leaderboard shows it after the `site` job (it runs after each
   bench). Share that page: it is your own measured numbers.
5. Done for the day? Stop the Modal app on [modal.com/apps](https://modal.com/apps) or the Kaggle notebook's
   session; both also stop on their own when idle.

## 🎮 The playground

The site's playground page chats with your endpoint from the browser, streaming. Paste the URL and the key: on
Kaggle, `GPU_ENDPOINT_KEY`; on Modal, `MODAL_PROXY_KEY.MODAL_PROXY_SECRET` (the two joined with a dot). A host may refuse a
request that comes from a web page; if yours does, chat in [the notebook](#try-one-in-a-notebook) instead. The URL and key stay in
the tab's memory: nothing is saved, and a reload forgets them. Use a key you can replace, and only on your own
device.

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
