EXAMPLE: not part of the Pivotal engine; publish it as its own repo

# YouTube knowledge base: a static site from an OKF bundle

This folder turns a bundle of [Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog) pages into a
static site for GitHub Pages: one HTML page per concept, entity and source, tag and channel listings, a sitemap, JSON-LD,
and a small search that runs in the browser. It is an example for a repository that follows YouTube channels and keeps a
knowledge base of what the videos teach. It is not part of the Pivotal engine, and nothing in `engine/` depends on it.

It also has the tools that make a bundle from video transcripts: a feed check that opens an issue for each new video, a
transcriber that runs on free Kaggle GPUs, a build that uses a model, and a measurement of two models on the same videos.

The bundle in `bundle/` is synthetic demo content about bread baking, written for this example. Its names, video ids,
channels and quotes are made up.

**Nothing here has run live.** The transcriber, the feed check, the build and the deploy have not run against Kaggle, GitHub
or a model. Every test uses fakes, and the synthetic fixtures are written for this example. Quality of an open model's
extraction is **UNMEASURED**: nothing here claims that an open model matches any other model.

## What is here

- `bundle/`: the demo bundle. `concepts/`, `entities/` and `sources/` hold the pages, each with YAML frontmatter and
  relative links. `bundle/raw/` holds transcripts, which are never published.
- `check_kb.py`: the check. It reads the bundle and prints every problem it finds: frontmatter, dangling links, index
  coverage, orphan pages, and the publish rules. It exits 1 on any problem.
- `build_site.py`: the generator. It checks the bundle first and refuses to build one that fails. Then it writes the site.
- `okf.py`: the reader that the scripts share: the frontmatter subset, the links, and the refusal of symlinks.
- `assets/`: the stylesheet and the search script: plain JavaScript, with no CDN. It searches the pages and, when the site
  has them, the quote shards (see "Quote shards").
- `channels.example.json`: the channels to follow (see "Channels"). Copy it to `channels.json` and set your channel id.
- `tools/`: the feed check, the transcriber and the build, described below.
- `.github/workflows/deploy.yml`: the Pages workflow. It runs when started by hand or dispatched by another workflow.
- `.github/workflows/feed.yml`: the feed check, on a schedule. It opens issues and writes nothing else.

## Run it

Python 3.11 or later, and nothing to install.

```
python3 check_kb.py
python3 build_site.py --out site --base-url http://localhost:8000/
python3 -m http.server 8000 --directory site
```

`check_kb.py` with no argument checks `bundle/`. `build_site.py` needs the base URL of the site: the `--base-url`
argument, or else the Pages URL of the repository named in `GITHUB_REPOSITORY`, which is `https://OWNER.github.io/REPO/`.
The base URL is never written into the code. A custom domain takes its own `--base-url`.

The output directory must be new or empty, and it must be outside the bundle. The build prints the site's size, and warns
above 500 MB. A site over 1 GB is refused before anything is written.

## What the site publishes

- The root `index.md`, and the `index.md` of each folder, become the home page and the folder pages.
- Each concept, entity and source page becomes one page. The page has a unique `<title>`, a meta description from its
  frontmatter, a canonical URL, Open Graph tags, JSON-LD, breadcrumbs, and related links from the links it has and the
  pages that link to it, and from its tags.
- A source page is a summary with timestamped quotes and a link to its YouTube video. It shows its channel, and its
  JSON-LD is a `VideoObject`. A channel page lists the videos of that channel.
- The site also has tag pages, a channel index, `sitemap.xml`, `robots.txt`, a 404 page, and `search-index.json`, which
  lists every page for the search.
- `raw/` is never read, linked or copied. The only links out of the site go to YouTube videos.

## Quote shards

The site search can also find quotes, if the site has quote shards. They are written at deploy time by
`tools/kb/quote_index.py` from the raw transcripts, into `search/` in the site root, and the site is built without them
otherwise.

- One file per key: `search/<key>.json`, where the key is the first one or two lowercase ASCII letters of a word, such as
  `search/ba.json`. A quote is listed in the file of every key its words name: the first letter and the first two letters
  of each word that starts with a letter. A word that starts with a digit has no key.
- Each file is a JSON list of entries with exactly these keys: `s` the snippet (1 to 300 characters), `t` the time in whole
  seconds, `v` the 11-character YouTube id, `u` the link to the video at that time (`https://www.youtube.com/watch?v=...`
  or `https://youtu.be/...`, nothing else), and `c` the channel name.
- The search takes the first key of the query's first word, fetches that one file when the user types, and shows the
  entries whose snippet has a word starting with each query word. A missing file means page search only.
- The shards are not the transcript. `quote_index.py` takes at most 8 evenly spaced segments of each video, each cut to 300
  characters, and it refuses to write when the total would be over 100 MB. Each snippet is listed in one file for each key
  its words name, so the total depends on the words of the transcripts. **UNMEASURED:** the size of a real bundle's shards.

Check the shards before the site is deployed: `python3 build_site.py --validate-shards site/search` checks every name,
entry, link and key, and exits 1 listing each problem.

## Channels

`channels.json` is a list, one object per channel or podcast feed. Each object has `id`, `name`, `kind` (`channel` or
`podcast-feed`), `glossary` (spellings the model should keep as written) and, for a podcast feed, `feed` (its https
URL). A YouTube channel's feed is derived from its id, `UC` and 22 more characters, so `feed` may be left out.
`tools/channels.py` refuses the whole file with every problem listed. Start from `channels.example.json`: its placeholder id
is refused until you replace it.

A repository may follow many channels and podcasts. Every raw transcript and every source page carries its `channel`.
Concepts and entities are shared across channels, and each cites the videos it comes from.

## The feed check

`tools/feed.py` reads each feed with no key and writes `feed-out/feed.json`: the videos (or episodes) it lists, newest first,
at most 200. It refuses a URL that is not https, a redirect that leaves https, a body over 1 MB, and any DOCTYPE.

`.github/workflows/feed.yml` runs it on a schedule in two jobs. The first reads the feeds and holds no write grant. The second
holds the only write grant, `issues: write`, runs no repository code, checks the file with `jq`, and opens one issue per
new video for each channel that lists it. An issue's title is `add video ID from CHANNEL to the knowledge base`, and its
body holds the link and the date. It holds no video title: a video's title is text from outside the repository. A video
and channel pair already in an issue, open or closed, is skipped, so a video listed by two channels gets two issues. At
most 10 issues open in one run (`CAP` in the workflow), so a first run cannot open hundreds.

**UNMEASURED:** how many entries a feed lists. Podcast episodes get an issue too, but the transcriber does not handle podcast
audio: `tools/transcribe/transcribe.py` refuses a podcast feed.

## Transcripts

Transcripts are made by a Kaggle GPU run, not on a hosted runner. `tools/transcribe/transcribe.py` has two commands.

```
python3 tools/transcribe/transcribe.py push --channels channels.json --channel-id UC... --name kb --work work \
    --ids-file ids.txt --new-only --raw raw
python3 tools/transcribe/transcribe.py collect --name kb --raw raw --work work --create --raw-out-of-git
```

- `push` writes a new folder `WORK/kernel-<timestamp>`, with `kernel.py` (the list of videos in it) and `kernel-metadata.json`,
  and pushes it as a private script kernel `<user>/kb-transcribe` with a GPU. `--new-only` drops every id already in
  `raw/manifest.json`, so a run transcribes only what is missing. `--dry-run` prints the selection and calls nothing. The ids come from `--ids-file`,
  one per line.
- `collect` refuses unless the kernel's status is COMPLETE (or `--partial`, which also takes ERROR or CANCEL). It downloads the output into
  a new folder, checks every file before it writes any (a regular file of the expected name and shape, a size cap), renders
  `raw/<slug>.md` and merges `raw/manifest.json`, and writes a new version of the private Kaggle dataset `<user>/kb-raw`.
  `--create` makes that dataset the first time. `--raw-out-of-git` adds `/raw/` to the repository's `.gitignore`.

The account is `KAGGLE_USERNAME` and `KAGGLE_KEY` (or `KAGGLE_API_TOKEN` for a token that starts with `KGAT_`), read from the
environment. They go only to the `kaggle` CLI and are never printed. The kernel gets no key: Kaggle runs it under the
account's own context. The Kaggle dataset is the build-time store for the raw transcripts. A deployed site never reads it
and never holds a key, except that the deploy workflow below fetches it, in a job that runs no repository code.

**Raw transcripts are not required in git.** A bundle of thousands of videos should keep `raw/` out of git: GitHub advises a repository under 1 GB. Pages sites are limited to 1 GB.

`kernel.py` pins `yt-dlp` 2026.11.23 and `faster-whisper` 1.2.1, the versions on PyPI when this was written, and installs
them in the kernel with pip. It uses the `large-v3-turbo` Whisper model on the GPU. **UNMEASURED** on Kaggle.

### Credit and licence

The transcriber and the build are adapted in shape from the owner's own reference tools: a Kaggle orchestrator with a worker
script, and a build that calls the model in stages. The reference repository has no licence file, so no code was copied from
it. The code here was written afresh, in the same shape, and no content of the reference was used. The synthetic fixtures are
written for this example.

## Build a bundle with a model

`tools/kb/build_kb.py` turns raw transcripts into a bundle. It makes one model call per video, then writes the pages with no
model call, then checks the bundle.

```
python3 tools/kb/build_kb.py --raw raw --out kb-bundle --runner omp:kaggle/qwen3.6-35b-a3b --channels channels.json
```

- `--runner` is `omp` (the default), `pi` or `claude`, with an optional `:MODEL`. The default route is `omp` on the Kaggle
  model `kaggle/qwen3.6-35b-a3b`, the route `docs/MODELS.md` names for the free path. **UNMEASURED** through `omp`: its
  configuration for the Kaggle endpoint is the operator's to write, and this example does not write it. Any other runner name is
  refused before a call is made.
- Each runner is called headless with the prompt on stdin and no tools, and its answer is checked against a JSON schema
  here, whichever runner gave it. Whether `omp` and `pi` read a prompt from stdin, and whether `claude` returns structured output
  this way, is **UNMEASURED**.
- Every quote is checked word for word against the transcript at its timestamp, within 90 seconds. A quote that is not
  verbatim is dropped and counted. A video with no valid quote, or no concept or entity with one, fails, and is recorded.
- The build keeps its state in `--work`. A second run skips the videos that are done and makes no call for them. `--retry-failed`
  tries the failed ones again.
- The check runs after the pages are written, with `check_kb` and the quote check of every source page. A problem is sent to the
  model, one call per page, for up to three rounds. An answer replaces a page only if it is a page of its kind. A bundle that still
  fails is left in place, and the build exits 1.

### Measure two runners

`tools/kb/compare.py` runs the extraction of the first N transcripts with two runners and prints one row each: the quotes given,
how many were verbatim (the validity rate), the concepts and entities with a verbatim quote, the seconds, and the failures.

```
python3 tools/kb/compare.py --raw raw --runner-a omp:kaggle/qwen3.6-35b-a3b --runner-b pi:kaggle/qwen3.6-35b-a3b --videos 5
```

The owner runs the five-video comparison and pastes the table. The rows are for that sample. Open-model quality is
**UNMEASURED**, and no row is a claim of parity with any other model, Sonnet included.

## Publishing it

Copy this folder's contents to the root of a new repository, or publish this folder as one. Then:

1. Set the repository's Pages source to "GitHub Actions".
2. Run the `deploy-knowledge-base` workflow with "Run workflow". Leave `raw_dataset` empty for a site without quote shards, or
   give the Kaggle dataset `owner/name` of the raw transcripts to build the shards too. Or dispatch it from another workflow.

The deploy workflow has three jobs. `fetch-raw` holds the Kaggle key and runs no repository code. It downloads the dataset,
refuses a link or a special file in it, and caps its size at 500 MB. `build` runs this repository's code with no secret, checks
the bundle, builds the site and, when there is a dataset, writes the quote shards. `deploy` holds the Pages write grant. Set the
`KAGGLE_USERNAME` and `KAGGLE_KEY` secrets only if you use a dataset.

The feed check needs no secret. Its issues job asks for `issues: write` on the workflow's own token. A repository whose
default token is read-only must allow that grant for the workflow, or the job's first issue is refused.

Nothing in this example has been run on GitHub, Kaggle or Pages.

## Tests

`test/test_example_kb_site.py` covers the check and the site. `test/test_example_kb_tools.py` covers the tools, with fakes for
the agents, `kaggle` and `gh`, and runs the feed check's shell script against the real `jq`. From the repository root, run
each with `python3 -m unittest discover -s test -p <module>`, for example `-p test_example_kb_tools.py`.
