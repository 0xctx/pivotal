# Recipes: deploys, and an app that follows a channel

Pivotal builds the code and lands it. The repo's own workflows deploy what landed. This page gives the rule, the setting that ties a land to a deploy, three recipes, and one worked example: a knowledge base that follows a YouTube channel, with a chat page over it.

**Nothing here has run live.** The Pages recipe is the starter's workflow, and it is [by inspection](WALKTHROUGH.md). The Cloudflare template and the ingest workflow are written, and none of their steps has run on GitHub. Each part says which it is.

## The rule

Pivotal builds the code and lands it. The repo's own workflows deploy it.

A deploy needs secrets, and a deploy secret belongs to the deploy workflow that uses it, never to Pivotal's agent. The caller passes Pivotal's jobs a fixed list of model and Kaggle secrets, and no deploy token is on that list, so a build or review job cannot read one. A deploy workflow reads only its own secrets, runs on the default branch, and asks for only the permissions it uses.

Pivotal never lands a change to `.github/workflows/`. A run that edits a file there is blocked before any branch is made: no pull request is opened for it, and the report says `workflow_change` ([troubleshooting](TROUBLESHOOTING.md#workflow_change)). So the deploy and ingest workflows are set up once, by you, from this page, and the agent changes content only: the site, the `kb/` files and the Worker's code.

## Land, then deploy

A land made by `/pivotal land` pushes with Pivotal's own token, and GitHub starts no workflow for a push made that way. So a deploy does not follow a land by itself.

The setting for that is a repo variable, `PIVOTAL_DEPLOY_WORKFLOWS`. It holds a comma-separated list of workflow file names, at most five, each a plain name ending in `.yml` or `.yaml`, for example `pages.yml,deploy-chat.yml`. An empty or unset variable dispatches nothing. Once the base holds the landed commit, the land job dispatches each named workflow with `workflow_dispatch` on the default branch. GitHub takes a branch or tag for a dispatch's `ref`, never a sha, so the run builds the default branch's tip when it starts, which can be newer than the landed commit. A dispatch that fails does not undo the land; the land comment says so in one line. A name that matches no workflow in the repo is reported, and is not fatal.

A workflow can be dispatched only if it has a `workflow_dispatch:` trigger. The starter's `pages.yml` has one, so it can be named as it is.

**Status:** built on the default branch and tested with fakes; not run live. Whether GitHub starts a workflow for a dispatch made with the land job's own token is not verified. A repo whose caller was written before this setting existed must re-render it first, or the variable does nothing; the [walkthrough](WALKTHROUGH.md) gives the command. Since no land has run with the variable set, you have two ways to deploy:

- merge the pull request yourself. The merge is a push to the default branch, and it starts every workflow with a `push` trigger;
- open the workflow in the Actions tab and choose **Run workflow**.

## 1. A static site on Pages

The starter's `site/` folder is the first example. Its `Pages` workflow, in `starter/.github/workflows/pages.yml`, publishes `site/` when a push to the default branch changes it. It reads no secret and runs no build.

Settings, then Pages, then Source: GitHub Actions. Set it before the first run.

The starter's `pages.yml` has the `workflow_dispatch:` trigger that the land-then-deploy setting needs. Set `PIVOTAL_DEPLOY_WORKFLOWS` to `pages.yml`, and the site updates on each land. Without that, to see a change on the site, merge its pull request.

### The first alternative: Cloudflare Pages

Cloudflare Pages serves the same `site/` folder from Cloudflare's network. Use it when you want the site on Cloudflare rather than on GitHub Pages. Its deploy needs a token, so it runs in its own workflow, and that workflow is the only one that holds the token.

Name these in the repo's settings, exactly:

- `CLOUDFLARE_API_TOKEN`, a secret: an API token that can edit Pages projects on one account.
- `CLOUDFLARE_ACCOUNT_ID`, a variable, not a secret: the account's ID.
- `CLOUDFLARE_PROJECT_NAME`, a variable, not a secret: the name of a Pages project that is not connected to a Git repository, because this workflow does the deploy.

**UNMEASURED: no run was made.** The template below is commented out, so it does not run as written. To use it, save it as `.github/workflows/cloudflare-pages.yml` and remove the leading `# ` from each line. Then it is the repo's workflow, and a person adds it, as [the rule](#the-rule) says.

```yaml
# name: Deploy the site on Cloudflare Pages
#
# on:
#   push:
#     paths:
#       - "site/**"
#       - ".github/workflows/cloudflare-pages.yml"
#   workflow_dispatch:
#
# permissions: {}
#
# concurrency:
#   group: cloudflare-pages
#   cancel-in-progress: false
#
# jobs:
#   deploy:
#     name: Deploy site/ to Cloudflare Pages
#     # Runs only on the default branch, so a branch's code never gets the deploy token.
#     if: github.ref == format('refs/heads/{0}', github.event.repository.default_branch)
#     runs-on: ubuntu-24.04
#     timeout-minutes: 10
#     permissions:
#       contents: read # the checkout only: site/ is read, and nothing is written to the repo
#     steps:
#       - name: Check out
#         uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
#         with:
#           persist-credentials: false
#       - name: Deploy site/
#         uses: cloudflare/wrangler-action@953926a2e2182532811c01a25e53647d93bf07c0 # v4.1.3
#         with:
#           apiToken: ${{ secrets.CLOUDFLARE_API_TOKEN }}
#           accountId: ${{ vars.CLOUDFLARE_ACCOUNT_ID }}
#           command: pages deploy site --project-name=${{ vars.CLOUDFLARE_PROJECT_NAME }}
```

The action's `command` input runs `pages deploy` from `site/`, and the action's inputs are the ones its `action.yml` declares at the pinned commit. Whether the project name and the token are enough for a first deploy is not measured.

## 2. A dynamic app on one host

A static page cannot hold a model key or a database password. An app that answers questions needs a server, and this recipe uses Cloudflare Workers, which runs the app's code at the edge. Fly.io is another host; this page does not show it.

**UNMEASURED: no run was made.** The template below has not deployed anything.

Name these in the repo's settings, exactly:

- `CLOUDFLARE_API_TOKEN`, a secret: an API token that can edit Workers scripts on one account.
- `CHAT_MODEL_KEY`, a secret: the model's API key. The Worker holds it, and the deploy step binds it to the Worker as a secret.
- `CLOUDFLARE_ACCOUNT_ID`, a variable, not a secret: the account's ID.

The repo also needs a `wrangler.toml` at its root, which names the Worker, and the Worker's code. This recipe does not write either. Save the template as `.github/workflows/deploy-chat.yml`:

```yaml
# Deploys the chat Worker. A template: wrangler.toml and the Worker's code are the owner's, and nothing here has run.
name: Deploy the chat

on:
  push:
    paths:
      - "kb/**"
      - "worker/**"
      - "wrangler.toml"
      - ".github/workflows/deploy-chat.yml"
  workflow_dispatch:

# Permissions: none by default. The deploy job needs to read the repo only.
permissions: {}

concurrency:
  group: deploy-chat
  cancel-in-progress: false

jobs:
  deploy:
    name: Deploy to Cloudflare Workers
    # Runs only on the default branch, so a branch's code never gets the deploy secrets.
    if: github.ref == format('refs/heads/{0}', github.event.repository.default_branch)
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    permissions:
      contents: read # the checkout only: the Worker's code is read, and nothing is written to the repo
    steps:
      - name: Check out
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - name: Deploy the Worker
        uses: cloudflare/wrangler-action@953926a2e2182532811c01a25e53647d93bf07c0 # v4.1.3
        with:
          apiToken: ${{ secrets.CLOUDFLARE_API_TOKEN }}
          accountId: ${{ vars.CLOUDFLARE_ACCOUNT_ID }}
          # Bound to the Worker as a secret. The name must match an env variable of this step.
          secrets: |
            CHAT_MODEL_KEY
        env:
          CHAT_MODEL_KEY: ${{ secrets.CHAT_MODEL_KEY }}
```

Two notes. The `preCommands` input of the action can run a step before the deploy, such as one that packs `kb/` into the Worker. This recipe does not write that step. The deploy runs the repo's own code, which is why it runs only on the default branch, after a merge or a land.

## 3. A knowledge base that follows a channel

The idea: when a YouTube channel posts a video, the video goes into a knowledge base, and a chat page answers questions over it. This is the worked example. Pivotal makes each change as a normal reviewed pull request.

The knowledge base's format is OKF, the Open Knowledge Format. It is an open spec for a knowledge base kept as plain Markdown: each concept is a file with YAML frontmatter, the files link to each other with ordinary Markdown links, an optional `index.md` lists a directory, and nothing needs a database. Its current spec is v0.3, at [open-knowledge-format](https://github.com/open-knowledge-format/open-knowledge-format). The `okf/` folder of [knowledge-catalog](https://github.com/GoogleCloudPlatform/knowledge-catalog) is a frozen v0.2 copy, and its README says so. The spec says a v0.1 bundle is consumable by a v0.2 reader.

The layout below is the minimal version of OKF. It uses only Markdown, YAML frontmatter and links:

- the knowledge base is plain Markdown under `kb/`, one file per video, and each file opens with frontmatter whose `type` is `video` (the one key OKF always requires), with the video's URL and date;
- each file holds a summary written from the transcript, with short timestamped quotes and a link back to the video;
- `kb/processed-ids.txt` lists the IDs already written, one per line.

The repo's check command is a plain-Python validator, not a model. It is a lint that checks the links resolve, the frontmatter has its `type`, and no page is an orphan (a page that no other page links to). The owner writes it and gives it to `piv init --check`. Confirm the layout against the spec before you build on it.

### How it runs

1. A scheduled workflow, below, reads the channel's public Atom feed, `https://www.youtube.com/feeds/videos.xml?channel_id=ID`. It needs no API key.
2. It compares the feed's video IDs with `kb/processed-ids.txt`, and with the issues that already carry the video's title, open or closed.
3. For each new video it opens one issue, titled `add video VIDEO_ID to the knowledge base`. The body holds the video's URL and date. It does not hold the video's title: a title is text from outside the repo, and it should not reach a model through an issue.
4. You start Pivotal on the issue. Comment `/pivotal go trusted` as the comment's first line. The issue's author is this workflow's bot, which Pivotal does not accept as an author, so a label on the issue does not start a run. A comment by a writer does.
5. The issue asks for one pull request that adds `kb/VIDEO_ID.md` and appends the ID to `kb/processed-ids.txt`. The transcript comes from a Kaggle Whisper run, not from this workflow, as [Transcripts](#transcripts) below says. Whether a build makes that change is not measured. Whatever it makes, the check and the review see it as a pull request, as they see any change.
6. You read the pull request and merge it. The merge starts the deploy workflow above, which rebuilds the chat over `kb/`.

### Set up, once

- Create `kb/processed-ids.txt`. Before the first run, put in it the IDs of the videos you already have. Otherwise the first run opens an issue for every video in the feed. The workflow opens at most five issues in one run, and the others wait for later runs.
- Set the repo variable `YOUTUBE_CHANNEL_ID` to the channel's ID. It starts with `UC`, and it is not a secret.
- The ingest needs no secret.
- Add the workflow below as `.github/workflows/kb-ingest.yml`. You add it, not the agent: Pivotal never lands a change to `.github/workflows/` (see [the rule](#the-rule)).

### The scheduled ingest

This is the complete workflow. Its one write grant is `issues: write`, on its only job. It reads the feed with no token, and it reads the repo with `contents: read`. The one token it uses is the job's own, passed to the `gh` calls through `env:`, and no secret is printed.

```yaml
# Opens one issue per new video on a YouTube channel. It reads a public feed with no key, and writes issues only.
name: kb-ingest

on:
  schedule:
    - cron: "23 */6 * * *"
  workflow_dispatch:

concurrency:
  group: kb-ingest
  cancel-in-progress: false

permissions: {}

jobs:
  ingest:
    name: Open an issue for each new video
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    permissions:
      contents: read # the checkout, for kb/processed-ids.txt
      issues: write # opens one issue per new video: the only write grant in this file
    steps:
      - name: Check out
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - name: Find the new videos and open their issues
        env:
          GH_TOKEN: ${{ github.token }}
          REPO: ${{ github.repository }}
          CHANNEL_ID: ${{ vars.YOUTUBE_CHANNEL_ID }}
        run: |
          set -euo pipefail
          python3 - <<'PY'
          import json
          import os
          import re
          import subprocess
          import sys
          import urllib.request
          import xml.etree.ElementTree as ET

          CHANNEL = os.environ.get("CHANNEL_ID", "")
          REPO = os.environ.get("REPO", "")
          CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
          VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
          DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
          CAP = 1 << 20  # the largest feed or list file read, in bytes
          MAX_NEW = 5  # issues opened in one run; the rest wait for a later run
          PROCESSED = "kb/processed-ids.txt"
          ATOM = "{http://www.w3.org/2005/Atom}"
          YT = "{http://www.youtube.com/xml/schemas/2015}"


          def refuse(message):
              sys.exit(f"kb-ingest: {message}")


          def gh(*args):
              done = subprocess.run(["gh", *args], capture_output=True, text=True)
              if done.returncode != 0:
                  refuse(f"gh {' '.join(args[:2])} failed: {done.stderr.strip()[:300]}")
              return done.stdout


          if not CHANNEL_ID.fullmatch(CHANNEL):
              refuse("the repo variable YOUTUBE_CHANNEL_ID is not a channel id (UC and 22 more characters)")
          if not REPO:
              refuse("the repository name is empty")

          url = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}"
          with urllib.request.urlopen(url, timeout=30) as reply:
              feed = reply.read(CAP + 1)
          if len(feed) > CAP:
              refuse("the feed is larger than the cap, so nothing is read")
          videos = []
          for entry in ET.fromstring(feed).findall(ATOM + "entry"):
              video = entry.findtext(YT + "videoId") or ""
              day = (entry.findtext(ATOM + "published") or "")[:10]
              if not VIDEO_ID.fullmatch(video) or not DAY.fullmatch(day):
                  refuse("the feed holds an entry whose video id or date is not in the expected form")
              videos.append((video, day))
          if not videos:
              refuse("the feed lists no videos")

          processed = set()
          if os.path.exists(PROCESSED):
              if os.path.getsize(PROCESSED) > CAP:
                  refuse(f"{PROCESSED} is larger than the cap")
              with open(PROCESSED, encoding="utf-8") as handle:
                  for line in handle.read().splitlines():
                      if line.strip():
                          if not VIDEO_ID.fullmatch(line.strip()):
                              refuse(f"{PROCESSED} has a line that is not a video id")
                          processed.add(line.strip())

          new = [(video, day) for video, day in videos if video not in processed]
          opened = 0
          for video, day in new:
              title = f"add video {video} to the knowledge base"
              found = json.loads(gh("issue", "list", "--repo", REPO, "--state", "all",
                                    "--search", f"in:title {video}", "--json", "title"))
              if any(item.get("title") == title for item in found):
                  print(f"{video}: an issue with this title exists, so none is opened")
                  continue
              if opened == MAX_NEW:
                  print(f"{video}: the run has opened {MAX_NEW} issues, so this one waits for a later run")
                  continue
              body = (f"Video: https://www.youtube.com/watch?v={video}\nPublished: {day}\n\n"
                      "Comment `/pivotal go trusted` on this issue to start Pivotal on it. "
                      "This workflow's bot wrote the issue, so a label alone does not start a run.")
              gh("issue", "create", "--repo", REPO, "--title", title, "--body", body)
              opened += 1
              print(f"{video}: opened an issue")
          print(f"kb-ingest: {len(videos)} video(s) in the feed, {len(new)} not in {PROCESSED}, {opened} issue(s) opened")
          PY
```

### Transcripts

A transcript is made by a Kaggle Whisper run, not on the hosted runner. YouTube probably blocks GitHub's datacenter addresses, so a fetch from the ingest is not expected to work there. **UNMEASURED:** no run was made.

Raw transcripts stay private: keep them in a Kaggle private dataset, or out of git. The public pages hold only a summary written from the transcript, short timestamped quotes, and a link back to the video. A page never holds a whole transcript.

### Limits, plainly

- **The feed is recent videos, not the whole channel.** The ingest sees only what the feed lists. Older videos enter the knowledge base only if you add their IDs by hand. **UNMEASURED:** how many entries the feed lists.
- **Transcript retrieval is UNMEASURED.** The route this recipe names is a Kaggle Whisper run, because YouTube probably blocks GitHub's datacenter addresses. This recipe does not claim that a change can fetch a video's transcript or title. Until a run is measured, the file holds the URL and the date, and the summary is written by hand.
- **The chat backend is UNMEASURED.** A static page cannot hold a model key. The chat needs either the Worker in section 2, which holds `CHAT_MODEL_KEY`, or a model endpoint that needs no key, which the page calls directly. Neither has been run.
- **The layout is not checked against the spec.** The OKF layout above is the minimal version, and the owner confirms it.
- **Each issue is a normal Pivotal run.** It has the same check, the same review and the same land step as any other change.

## See also

- [Walkthrough](WALKTHROUGH.md): one idea, from the starter template to a landed change.
- [Quickstart](QUICKSTART.md): the same path, with the commands.
- [Security](SECURITY.md): what the keys can do, and where they stay.
- [The live record](engines.md#live-record): what has run, and what has not.
