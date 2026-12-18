# 🔬 Pivotal lab: the newest open models on your own GPU, measured weekly

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-lab/generate): your own copy, running in minutes.

**Serve the newest open models on Modal's monthly credits or your Kaggle notebook GPU, measured by your repo itself and refreshed every week: a scout finds
GGUF models on Hugging Face and proposes them by pull request, your own endpoint on Modal or Kaggle serves one, a
bench measures it, and a site shows the catalog, the leaderboard and a playground.**

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🧪 Just want to try a model?

Import [`kaggle/try.ipynb`](kaggle/try.ipynb) into a new Kaggle notebook (**File** > **Import Notebook**), turn on
a T4 GPU accelerator and internet access in the notebook's settings panel, and run all cells. Kaggle may first ask you
to verify your phone before a notebook gets a GPU or the internet. It serves a model from
[`models.json`](models.json) inside the notebook, with no key, no GitHub and no tunnel, and you chat in the last cell.

## 🚀 Start (all in the browser)

1. **Use this template** > **Create a new repository** (public, so Actions and Pages are free). The template holds
   no key. The scout and the bench run on the first hourly tick, then weekly; the bench shows ❌ in the inbox until a
   GPU host is set up (below).
2. **Settings** > **Pages** > **Source**: **GitHub Actions**, then **Actions** > **pivotal** > **Run workflow**, type
   `site` in **Job to run now**. The site goes live at `https://<you>.github.io/<repo>/`.
3. **Settings** > **Actions** > **General** > tick **Allow GitHub Actions to create and approve pull requests**, so
   the scout can open its pull request. Then **Actions** > **pivotal** > **Run workflow**, type `scout` in **Job to
   run now**, so its first pull request does not wait a week.
4. Set up one GPU host, or both, with the click-by-click steps in the GPU guide, and put your own names in `[gpu]`
   in `pivotal.toml`. Delete the host you skip from `hosts`.
   - **Modal** ([steps](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md#%EF%B8%8F-modal-many-short-calls)):
     set a spend limit first, then add `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`, `MODAL_PROXY_KEY` and
     `MODAL_PROXY_SECRET`, set `workspace`, and run the job `gpu-deploy` once.
   - **Kaggle** ([steps](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md#-kaggle-and-ngrok-long-batch-runs-and-long-contexts)):
     add `KAGGLE_API_TOKEN`, `NGROK_AUTHTOKEN` and `GPU_ENDPOINT_KEY`, and set `kernel` and `url` (your free
     ngrok domain, exactly as your ngrok dashboard shows it).
5. Add `GEMINI_API_KEY` ([🆓 free model keys](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)):
   the bench needs it, and Gemini answers when your GPU is down or still starting (those rows are marked fallback).
   Then run the job `bench`.

## 🧭 What runs

| Job | When | Key | What it does |
|---|---|---|---|
| `scout` | weekly | none | Reads Hugging Face's public API for trending GGUF models and the newest from the publishers in `settings.official`. Keeps a model only with GGUF files, a declared licence, a text or image-text task, enough downloads and likes, and a quant whose files fit the budgets in `settings.budget_gb` (Modal L4 19.5 GB, Kaggle 24 GB). Pins revision, files, sizes and sha256. Opens a pull request; `scout/last.md` says what it added and what it skipped and why. |
| `bench` | weekly, or Run workflow | the GPU secrets and `GEMINI_API_KEY` | Four fixed prompts to the served model: a short chat, a tool call, a 16k-token context and a code edit. Writes numbers only to [`bench/results.json`](bench/results.json): seconds, prompt and decode tokens per second, whether the tool call was valid. A row answered by the fallback model is marked and never counts. |
| `site` | after each bench, and when the catalog or site changes | none | The catalog with a filter (all, official, community, uncensored), the leaderboard, and the playground. |
| `gpu-deploy` | Run workflow | `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` | Deploys the Modal app and copies the model files into a Modal Volume, each checked by sha256. |

**Two tiers.** `official` models come from the labs and main quantizers listed in `models.json` > `settings.official`.
`community` is everyone else that passes the checks, including uncensored, abliterated, distilled and merged
variants, labelled by name so the site can filter them. Set `"community": false` to keep only official ones, and add
words to `"deny"` to skip names. Every new model is a pull request you read before you merge: a model is weights you
choose to run.

**Serve another model.** Change `model` under `[gpu]` and the `gpu/` name in `[models]`, then run `gpu-deploy` again
for Modal. The engine checks the entry first: GGUF files with their sha256, at a fixed revision, and only
llama-server flags from a short list.

## ✅ Check it worked

1. **Actions** > **pivotal** > **Run workflow**, type `doctor` in **Job to run now**: the pinned **🧭 Pivotal inbox** issue names any secret
   still missing.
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
Kaggle, `GPU_ENDPOINT_KEY`; on Modal, `MODAL_PROXY_KEY.MODAL_PROXY_SECRET` (the two joined with a dot). They stay in
the tab's memory: nothing is saved, and a reload forgets them. Use a key you can replace, and only on your own
device.

## 🩹 If something does not work

- Open the pinned issue **🧭 Pivotal inbox**: what to set up (each with the link that fixes it), what is failing,
  what waits on you, and what is healthy. To check the setup again, run job `doctor`.
- Every run is under **Actions** > **pivotal**. Open the newest one: its summary lists each job, its status and why.
- **The playground cannot reach your endpoint**: it says so on the page; chat with the model in the notebook instead.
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

## ⚖️ Licences

This repo is MIT. Each model has its own licence, shown in the catalog with a link to its card: read it before you
serve the model.

## 📚 Learn more

[🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) ·
[📖 Every key in pivotal.toml](PIVOTAL.md) ·
[🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) ·
[🧩 More templates](https://github.com/0xctx/awesome-pivotal#templates)

Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal): your GitHub repo, on autopilot. If this template helped, [⭐ star Pivotal](https://github.com/0xctx/pivotal) so others find it. [MIT licensed](LICENSE).
