# Awesome Pivotal [![Awesome](https://awesome.re/badge.svg)](https://awesome.re)

> Repos that run themselves. A curated list of templates, live sites, skills and recipes for
> [Pivotal](https://github.com/0xctx/pivotal): one `pivotal.toml` turns a GitHub repo into scheduled jobs, queues,
> AI agents that open pull requests, and websites that rebuild themselves, on free GitHub Actions.

**[Browse the showcase site](https://0xctx.github.io/awesome-pivotal/)** · This list keeps itself up to date: it is a
Pivotal repo too.

## Contents

- [Start here](#start-here)
- [Templates](#templates)
- [Made with Pivotal](#made-with-pivotal)
- [Skills for agents](#skills-for-agents)
- [MCP servers](#mcp-servers)
- [Recipes](#recipes)
- [Get listed](#get-listed)
- [Run your own list](#run-your-own-list)

## Start here

- [Pivotal](https://github.com/0xctx/pivotal) - The engine: what it does, the guide and the full `pivotal.toml` reference.
- [The guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) - From nothing to a running repo, all in the browser.
- [Security model](https://github.com/0xctx/pivotal/blob/main/docs/security.md) - How agents run with no keys and no internet, and when anything merges on its own.

## Templates

Click **Use this template** on any of them. The first run opens a pinned **🧭 Pivotal inbox** issue: each job ✅ or ❌, with the link that fixes each ❌.

- [pivotal-starter](https://github.com/0xctx/pivotal-starter) - Every kind of job in one file: scripts, a scheduled model call, sites, agents, the factory, a database you change by merging, and your Claude plan; three jobs run with no key on the first push.
- [pivotal-arcade](https://github.com/0xctx/pivotal-arcade) - Anyone requests a game in an issue, picks the model, style and twist; an AI builds it and the gallery credits them.
- [pivotal-tracker](https://github.com/0xctx/pivotal-tracker) - Follow any number from a public API on a schedule, charted on a free site, with RSS alerts and a weekly AI note.
- [pivotal-kb](https://github.com/0xctx/pivotal-kb) - A YouTube channel becomes a searchable site with chat; new videos are transcribed and summarized on their own.
- [pivotal-profile](https://github.com/0xctx/pivotal-profile) - Your GitHub profile README keeps itself up to date: latest work, stars, activity, and a weekly AI-drafted line you approve.
- [pivotal-social](https://github.com/0xctx/pivotal-social) - An agent drafts tomorrow's post, you approve by merging, and a script posts it to Bluesky when it is due.
- [pivotal-piv](https://github.com/0xctx/pivotal-piv) - An idea becomes a one-problem PRD, then a reviewed plan, tickets built side by side and one pull request with a screenshot.
- [pivotal-brain](https://github.com/0xctx/pivotal-brain) - A private second brain: capture in an issue, an agent files it in a Markdown wiki, and TODAY.md says what is due.
- [pivotal-audit](https://github.com/0xctx/pivotal-audit) - Audit, fix and deploy Solidity on Base Sepolia, with a tutorial: Slither, AI-written Foundry PoCs, and a deploy the audit gates.
- [pivotal-lab](https://github.com/0xctx/pivotal-lab) - The newest open models on free GPUs (Modal and Kaggle), scouted weekly from Hugging Face, measured by the repo, with a browser playground.
- [pivotal-contrib](https://github.com/0xctx/pivotal-contrib) - AI-prepared fixes for other people's public repos, pushed to your fork; you open the pull request.

## Made with Pivotal

Public repos with the topic `made-with-pivotal` and a `pivotal.toml`, most stars first. Updated every day by this
repo's own `discover` job. The tags say what each one uses.

<!-- made-with-pivotal:start -->
No repos yet: be the first. Add the topic `made-with-pivotal` to yours.
<!-- made-with-pivotal:end -->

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

## Get listed

1. Make your repo public and add a `pivotal.toml`.
2. On your repo's page: About (the gear icon) > Topics > add `made-with-pivotal`.
3. It shows up in [Made with Pivotal](#made-with-pivotal) on the next daily run (GitHub may start it late).

Add the badge to your README:

```markdown
[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
```

To suggest a template, skill, MCP server or recipe for the hand-picked sections, open an issue with the
[Suggest a link](../../issues/new?template=suggest.yml) form. An agent drafts the entry in a pull request, checked by
`awesome/check.py` (format, https links, no duplicates).

## Run your own list

Made your copy with **Use this template**? Three steps, all in the browser:

1. **Settings** > **Pages** > **Source**: **GitHub Actions**, then **Actions** > **pivotal** > **Run workflow**, type
   `site` in **Job to run now**, then **Run workflow**. **Settings** > **Pages** then shows your list's address.
2. Change `TOPIC` in [`awesome/discover.py`](awesome/discover.py) to your own topic, and replace the hand-picked
   sections above with yours. The daily `discover` job lists every public repo with that topic.
3. For the **Suggest** form: add a model key (`GEMINI_API_KEY`, or `CLOUDFLARE_AI_API_KEY` and
   `CLOUDFLARE_ACCOUNT_ID`) under **Settings** > **Secrets and variables** > **Actions**, and tick **Settings** >
   **Actions** > **General** > **Allow GitHub Actions to create and approve pull requests**. Your own suggestions merge
   on their own once checked and reviewed; anyone else's wait for you.

If something does not work, open the pinned **🧭 Pivotal inbox** issue: it names what to fix.

## License

[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/): to the extent possible under law, the authors have
waived all copyright to this list.
