# 🎬 Turn a YouTube channel into a searchable website

**New videos are transcribed and summarized on their own, every quote is checked against the transcript, and visitors
can search the summaries, topics and quotes.** With their own free Gemini key, they can also ask it questions.

[**➡️ Use this template**](https://github.com/0xctx/pivotal-youtube/generate) · [See the demo site](https://0xctx.github.io/pivotal-youtube/) · [What it runs](#what-it-runs)

[![The demo site: ask a question, search, and browse concepts and videos](.github/picture.png)](https://0xctx.github.io/pivotal-youtube/)

<sub>The demo's one video is made up, to show the pages.</sub>

## Before you start

- YouTube's terms restrict downloading and automated access. You decide whether your use is allowed. YouTube can also
  refuse downloads from GitHub's servers: then the videos wait, each run tries again, and the inbox issue says why.
- You need two free accounts: Groq (it transcribes) and Kaggle (it keeps the raw transcripts private).

## Start

1. **Use this template**, keep the copy public, and read on there: its links open your repo. Then **Settings** > **Pages** > **Source**: **GitHub Actions**,
   **Actions** > **pivotal** > **Run workflow**, and type `site`. The demo goes live at `https://<you>.github.io/<repo>/`.
2. **Settings** > **Secrets and variables** > **Actions**: add `GROQ_API_KEY`
   ([console.groq.com/keys](https://console.groq.com/keys)) and `KAGGLE_API_TOKEN`, and put your
   Kaggle username in `pivotal.toml` ([both below](#-kaggle-your-free-private-storage)).
3. Put your channel's id in [`kb/channels.txt`](kb/channels.txt) (on the channel page: About > Share > Copy channel ID),
   and your site's name and address in [`kb/site.txt`](kb/site.txt).
4. **Actions** > **pivotal** > **Run workflow**, and type `feed`. It looks at each channel's latest
   15 uploads and skips Shorts, then looks again about every 6 hours. List older videos in [`kb/backfill.txt`](kb/backfill.txt).
   Once yours arrive, delete `kb/sources/DEMO0000001.md` and `kb/raw/DEMO0000001.md`.

**Optional, for the weekly concept pages:** add a Cloudflare Workers AI or Gemini key
([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)) and tick **Settings** > **Actions** > **General** >
**Allow GitHub Actions to create and approve pull requests**, then **Save**. With a Gemini key, summaries also take turns between
Groq and Gemini, so each free limit lasts longer.

## 🗃 Kaggle: your free private storage

The transcripts are someone else's words, so they never go in this repo. They go in a private Kaggle dataset that only
your account can read. `feed`, `transcribe`, `extract` and `curate` cannot run without it.

1. Sign up at [kaggle.com](https://www.kaggle.com). Then **Settings** > **API** > **Generate New Token**, and add the
   token as the secret `KAGGLE_API_TOKEN`.
2. In [`pivotal.toml`](pivotal.toml), change the `[store]` line to `kaggle = "<your-username>/kb-store"`.

The first write creates the dataset.

## What it runs

| Job | Starts | What it does |
|---|---|---|
| `feed` | every 6 hours | finds new videos from `kb/channels.txt`, and older ones you list in `kb/backfill.txt` |
| `transcribe` | when videos wait | downloads the audio and transcribes it with Groq Whisper; long videos continue on the next run |
| `extract` | when transcripts wait | writes one page per video: summary, topics, and quotes checked word for word; a long transcript is read in parts |
| `site` | after `extract`, and when you change a page | rebuilds the website |
| `curate` | weekly | an agent grows the concept pages, as a pull request |

- **The chat** uses each visitor's own Gemini key, kept in their tab's memory only. Gemini's free tier may use prompts
  to improve Google's products ([terms](https://ai.google.dev/gemini-api/terms)).
- **Your pages are plain Markdown** in `kb/`, which any coding agent can read: start at [`kb/SCHEMA.md`](kb/SCHEMA.md).

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
