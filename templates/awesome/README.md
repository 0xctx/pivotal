# Awesome Pivotal: an awesome list that updates itself [![Awesome](https://awesome.re/badge.svg)](https://awesome.re)

> GitHub repos that run themselves: AI agents, scheduled jobs and self-updating websites on free GitHub Actions, built
> with [Pivotal](https://github.com/0xctx/pivotal).

**[Browse the showcase site](https://0xctx.github.io/awesome-pivotal/)** · A daily job adds new repos to this list.
[Make your own list like it](#run-your-own-list).

## Templates

Click **Use this template** on any of them. The first run opens a pinned **🧭 Pivotal inbox** issue that lists what each job still needs, with the link that fixes it.

- [pivotal-starter](https://github.com/0xctx/pivotal-starter) - Scripts on a schedule, a website, and AI agents that turn an issue into a tested pull request.
- [pivotal-charts](https://github.com/0xctx/pivotal-charts) - Chart any public number, with its history in git and RSS alerts; needs no key.
- [pivotal-profile](https://github.com/0xctx/pivotal-profile) - A GitHub profile README that keeps itself up to date; needs no key.
- [pivotal-arcade](https://github.com/0xctx/pivotal-arcade) - Describe a browser game in an issue, an AI builds it, and it goes live with your name on it.
- [pivotal-issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr) - Turn an issue into a spec, a reviewed plan, parallel builds and one tested pull request.
- [pivotal-bluesky](https://github.com/0xctx/pivotal-bluesky) - An AI drafts a Bluesky post each day, and you approve it by merging.
- [pivotal-youtube](https://github.com/0xctx/pivotal-youtube) - A YouTube channel becomes a searchable website with summaries and chat.
- [pivotal-brain](https://github.com/0xctx/pivotal-brain) - A private second brain: save a note from your phone as an issue, and an agent files it in a Markdown wiki.
- [pivotal-audit](https://github.com/0xctx/pivotal-audit) - Find, prove and fix smart contract bugs with Slither, an AI agent and Foundry, then deploy to Base Sepolia.
- [pivotal-gpu](https://github.com/0xctx/pivotal-gpu) - Run open models on your own Modal or Kaggle GPU, measure them, and chat with them in a browser.

## Start here

- [Pivotal](https://github.com/0xctx/pivotal) - The engine: what it does, the guide and the full `pivotal.toml` reference.
- [The guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) - From nothing to a running repo, all in the browser.
- [Security model](https://github.com/0xctx/pivotal/blob/main/docs/security.md) - How agents run with no keys and no internet, and when anything merges on its own.

## Skills for agents

Load any skill folder by commit: `skills = ["github:owner/repo/path@<40-hex commit>"]`.

- [anthropics/skills](https://github.com/anthropics/skills) - Anthropic's public skill folders, each a `SKILL.md` with instructions and resources.

## MCP servers

An agent loads MCP servers from npm or PyPI (installed by Pivotal, pinned by version) or over HTTP through the gate.
The agent's box has no internet, so a server that needs the network must be the HTTP kind.

- [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) - The reference MCP servers and a long list of community ones.

## Recipes

- [Models, fallback and taking turns](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) - Name your own model lists, try them in order or let them take turns, which secret each provider needs.
- [The `pivotal.toml` reference](https://github.com/0xctx/pivotal/blob/main/docs/spec.md) - Every key, generated from the engine itself.
- [Git scraping](https://simonwillison.net/2020/Oct/9/git-scraping/) - The idea behind trackers: commit every reading, and the history is your database.

## Made with Pivotal

Public repos with the topic `made-with-pivotal` and a `pivotal.toml`, most stars first. Updated every day by this
repo's own `discover` job. The tags say what each one uses.

<!-- made-with-pivotal:start -->
No repos yet: be the first. Add the topic `made-with-pivotal` to yours.
<!-- made-with-pivotal:end -->

## Get listed

1. Make your repo public and add a `pivotal.toml`.
2. On your repo's page: About (the gear icon) > Topics > add `made-with-pivotal`.
3. It shows up in [Made with Pivotal](#made-with-pivotal) on the next daily run (GitHub may start it late).

Add the badge to your README:

```markdown
[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
```

To suggest a template, skill, MCP server or recipe for the hand-picked sections, open an issue with the
[Suggest a link](../../issues/new?template=suggest.yml) form. A maintainer starts it with the
comment `/pivotal suggest`; then an agent drafts the entry in a pull request, checked by `awesome/check.py` (format,
https links, no duplicates).

## Run your own list

Made your copy with **Use this template**? Three steps, all in the browser:

1. **Settings** > **Pages** > **Source**: **GitHub Actions**, then **Actions** > **pivotal** > **Run workflow**, type
   `site` in **Job to run now**, then **Run workflow**. **Settings** > **Pages** then shows your list's address.
2. Change `TOPIC` in [`awesome/discover.py`](awesome/discover.py) to your own topic: the daily `discover` job then
   lists the 100 most-starred public repos with it, Pivotal or not. Rename, add or remove any section, and rewrite the
   title and the lines under it: the site takes its name and headings from this README. Keep the two
   `made-with-pivotal` comment lines, because the list goes between them. `awesome/check.py` reads the whole file
   when a suggestion arrives: entries read `- [Name](https://link) - Description.`, with no raw HTML or other comments, and pictures
   (badges) only on the title's own line.
3. For the **Suggest** form (on someone else's issue, start it with the comment `/pivotal suggest`): add a model key (`GEMINI_API_KEY`, or `CLOUDFLARE_AI_API_KEY` and
   `CLOUDFLARE_ACCOUNT_ID`) under **Settings** > **Secrets and variables** > **Actions**, and tick **Settings** >
   **Actions** > **General** > **Allow GitHub Actions to create and approve pull requests**, then **Save**. Your
   own suggestions merge on their own once checked and reviewed, when they only add lines; anyone else's wait for you. The form's words are in
   [`suggest.yml`](.github/ISSUE_TEMPLATE/suggest.yml).

If something does not work, open the pinned **🧭 Pivotal inbox** issue: it names what to fix.

## License

[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/): to the extent possible under law, the authors have
waived all copyright to this list.
