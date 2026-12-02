# Pivotal ⚡

Label an issue. Free open models on Kaggle build it, a model from another vendor reviews it, your tests gate it, and you say "land". No server, no database, nothing to run on your computer.

## Use this template

Start here. [Use this template](https://github.com/0xctx/pivotal-starter) gives you a repo with the caller, an issue form and a check. Setup is in the browser, except two cases that need one terminal command: a second repo for the same Kaggle account, and a repo an organisation owns. The browser path has not run end to end live; its steps are by inspection. [The Quickstart](docs/QUICKSTART.md#the-browser-first-path-no-terminal-step) has the steps, and its table lists every shipped preset with the secrets it needs.

## Free, and the catch

You need a GitHub repo with Actions on. The free path uses a Kaggle GPU for building and free reviewer keys (Groq, Gemini). Open models come first; Claude is optional and paid. There is also a one-key path through OpenRouter, with no Kaggle, which is not run live.

- **Your Kaggle keys stay on your repos.** Pivotal leaves them off a repo you do not own, unless you pass a flag to override that ([Security](docs/SECURITY.md)).
- **Free tiers rate-limit.** A limited review falls through to the next reviewer. With none left, the run stops and nothing lands.
- **Free reviewers may see your code.** Google may use what Gemini's free tier receives to improve its products, and people may read it. Groq's data policy is not confirmed ([the model table](docs/engines.md)).

## Status

Version 2. The v2 engine has not run end to end live: no green v2 run has been pasted. Each proof below names its engine version as the Live record gives it, and "not recorded" where it does not.

Proven live on the free-kaggle preset: run 43279525237 built a change on a Kaggle GPU, run 43646262167 reviewed it with a free reviewer and published a ready pull request with its check passing, and run 43711778363 built a labelled issue, published it, and `piv land` merged it. Engine version: not recorded for these runs. The dispatch half of a land after the base moved ran on engine v1.1 (run 44978175094); the replay that it starts is not run live.

Not run live: landing after the base moved (the stack replay), the incident and event triggers, the self-hosted runners, `piv demo`, a review run on the one-key preset, and the Kaggle account pool. The run ids are in [the live record](docs/engines.md#live-record).

## Try it (terminal, optional)

The same work from a terminal, if you prefer the `piv` CLI. Each line is one command.

```bash
gh extension install 0xctx/gh-piv
piv init you/my-app --check 'npm test'   # once per repo
piv do you/my-app "add CSV export"       # or label any issue `pivotal`
piv land you/my-app                      # or comment /pivotal land
piv now --owner you                      # what is running, ready and landed today
```

## Badge

Paste this into your README, with `OWNER/REPO` replaced by yours:

```markdown
![landed by Pivotal](https://img.shields.io/github/issues-search/OWNER/REPO?query=label%3Apivotal%3Alanded&label=landed%20by%20Pivotal)
```

## Docs

[Walkthrough](docs/WALKTHROUGH.md) · [Recipes](docs/RECIPES.md) · [Quickstart](docs/QUICKSTART.md) · [Models](docs/MODELS.md) · [Concepts](docs/CONCEPTS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Reference](docs/REFERENCE.md) · [Security](docs/SECURITY.md) · [Fleet](docs/FLEET.md) · [Agent](docs/AGENT.md)

An outside agent (a personal assistant or any program that can run `gh`) can run a fleet by reading [docs/AGENT.md](docs/AGENT.md); no agent integration has been run live.
