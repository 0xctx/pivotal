# 🎬 Pivotal KB: any YouTube channel becomes a searchable website with chat

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-kb/generate): your own copy, running in minutes.

**New videos are found, transcribed, summarized with quotes checked word for word, and published on their own.**
Visitors search the site and chat with it using their own Gemini key.

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

What you get: one summary page per video in `kb/sources/` (quotes checked word for word against the transcript),
concept pages in `kb/concepts/` and people and things in `kb/entities/` that a weekly agent grows, a front
page at `kb/index.md` (the Open Knowledge Format layout), and a website with search and a chat that answers from your
pages. Raw transcripts stay in a private Kaggle dataset, never in this repo (`kb/raw/` holds only the made-up demo
transcript). Any coding agent can read `kb/` directly;
start at [`kb/SCHEMA.md`](kb/SCHEMA.md).

## 🚧 Before you start

- YouTube's terms restrict downloading and automated access: you decide whether your use is allowed.
- If YouTube refuses a download, the video waits and retries, and the run summary says so.
- GitHub Free publishes Pages only from public repos; Pages from a private repo needs GitHub Pro or above, and the
  site is still public unless an organization on Enterprise Cloud publishes it privately (docs.github.com, "GitHub's plans", read 2026-12-17).
- A free Kaggle account is required: the raw transcripts live in a private Kaggle dataset (step 4).
- The chat uses each visitor's own Gemini key, held in their tab's memory only. Gemini's free tier may use prompts
  to improve Google's products (ai.google.dev/gemini-api/terms).

## 🚀 Start (all in the browser)

1. **Use this template** (top right) to make your copy. Keep it public: Actions minutes are free for public repos.
2. Making your copy pushed its first commit, which already built the demo site from the demo video's page. To
   publish it: **Settings** > **Pages** > **Source**: **GitHub Actions**, then **Actions** > **pivotal** > **Run
   workflow**, type `site` in **Job to run now**, and click the green **Run workflow** button. It goes live at
   `https://<you>.github.io/<repo>/`.
3. **Settings** > **Secrets and variables** > **Actions** > **New repository secret**: `GROQ_API_KEY`, a free key
   from [console.groq.com/keys](https://console.groq.com/keys). It transcribes and summarizes. Add `GEMINI_API_KEY`
   ([aistudio.google.com](https://aistudio.google.com/apikey)) too: the `curate` agent uses it when no Cloudflare key is set, and the
   summaries take turns between the two, so each free limit lasts longer.
4. Required, for the raw transcripts: a free Kaggle token as the secret `KAGGLE_API_TOKEN`, and your Kaggle
   username in the `[store]` line ([🗃 Kaggle: your free private storage](#-kaggle-your-free-private-storage)).
5. Put your channel id in [`kb/channels.txt`](kb/channels.txt) (on the channel page: About > Share > Copy channel
   ID), and your site's name and address in [`kb/site.txt`](kb/site.txt).
6. **Settings** > **Actions** > **General** > **Workflow permissions**: tick **Allow GitHub Actions to create and
   approve pull requests**, so the weekly `curate` agent can propose concept pages.
7. Run job `feed`, or wait: it checks every 6 hours. New videos are transcribed, summarized and published on their
   own.

## 🗃 Kaggle: your free private storage

The raw transcripts are long and they are someone else's words, so they never go in this repo: they go in a private
Kaggle dataset that only your account can read. This step is required: `transcribe` has nowhere to keep its text
without it.

1. Sign up at [kaggle.com](https://www.kaggle.com) (one account per person: never share or rotate accounts).
2. **Settings** > **API** > **Generate New Token**. Add the token as the repo secret `KAGGLE_API_TOKEN`.
3. In [`pivotal.toml`](pivotal.toml), change the `[store]` line to `kaggle = "<your-username>/kb-store"`.

The private dataset is created on the first write; you do not make it by hand. Jobs that read it (`feed`,
`extract`, `curate`) see the files at `$PIVOTAL_STORE`. The dataset and its size are listed under your Kaggle
profile's **Datasets**.

## 🕒 What runs

| Job | When | What it does |
|---|---|---|
| 📡 `feed` | every 6 hours | finds new videos from `kb/channels.txt` (and older ones from `kb/backfill.txt`) and queues them |
| 🎙️ `transcribe` | whenever videos wait | downloads the audio, transcribes it with Groq Whisper, keeps the raw text in your Kaggle store |
| 📝 `extract` | whenever transcripts wait | one model call per video, the models taking turns: summary, topics and quotes checked word for word |
| 🌐 `site` | after `extract`, and when you merge a change to the pages or the site | rebuilds the website |
| 🧠 `curate` | weekly | an agent grows the concept pages, as a pull request you merge |

Each queue retries on its own: a video that fails waits and tries again, up to 4 tries for a transcription and 3 for a summary.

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
