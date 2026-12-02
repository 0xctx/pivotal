# Changelog

## Unreleased

## v2

Every change since v1.1. Some parts ran live (the Live record in the Engines guide is the only source for that). The v2 engine has not run end to end live, and no green v2 run has been pasted. The browser path has not run end to end live either. A bullet that is not marked as run live is built and tested with fakes, or UNMEASURED.

### Start here: the browser path and the docs

- The docs lead with the browser path. Make a repo from the template `0xctx/pivotal-starter`, run the `kaggle-setup` workflow once per Kaggle account, add the secrets and the repo variables `PIVOTAL_CHECK` and `PIVOTAL_PRESET` once per repo, and file each change as an issue or with the `pivotal` label. The `piv` terminal path follows as an option.
- The README is the first screen and has no table. The Quickstart has the preset table: one row per shipped preset, with the secrets it needs, and UNMEASURED on each entry that no Live-record run measured.
- The guides are the Markdown pages in the docs folder, with the README at the root. The Reference lists every `piv` command and flag.
- The README links the Fleet guide (the fleet repo) and the Agent guide (an outside agent that can run `gh` can run a fleet). Docs and tests only: no agent integration is run live.
- Each proof in the README names its engine version as the Live record gives it, and "not recorded" where the record does not. The README's Status section summarises the Live record.
- The claude call's settings and MCP flags are UNMEASURED: the CLI's help text says that only the listed settings load and that no MCP server from a settings file loads, but no run has shown it. The Engines guide says why the engine does not use claude's restricted mode.
- Two live runs (46707773182 and 46710007405) ended red on provider errors the owner reported: a Gemini 503 "high demand" on `pi:google/gemini-3.6-flash`, and Groq's free-tier limit of 8000 tokens per minute against 10978 requested on `omp:groq/openai/gpt-oss-120b`. The Troubleshooting guide records them as the owner's observation, not measured behaviour.

### Presets and models

- `recommended` ships: Kaggle Qwen (`pi:kaggle/qwen3.6-35b-a3b`, measured, run 43279525237), then Gemini (`pi:google/gemini-3.6-flash`, UNMEASURED: run 46023438268 built with it and opened draft PR 29, but was red at its review). Review: Groq `gpt-oss-120b`, then Gemini twice, all three measured (runs 43562562687, 43646262167 and 43711778363). `piv init` prints one unmeasured line, for the Gemini build. The cross-vendor check passes. No run has used this preset.
- `free-kaggle` is the `piv init` default: Kaggle Qwen builds through pi, and four review entries from vendors other than alibaba (gpt-oss-120b on Groq, Gemini 3.6 Flash, Gemini 3 Flash Preview, and Gemini 3 Flash Preview through OpenRouter). Its Kaggle build and three of the four reviewers are measured in the Live record; the OpenRouter reviewer is not.
- `free-api` (Gemini builds, Groq reviews, two free keys, no Kaggle) is not measured. Both of its live runs were red: run 46023438268 (the review was rate-limited with no second reviewer, draft with why `verdict_missing`) and run 46030394525 (the build failed; its reason is not read). It is not the default.
- `kaggle-haiku` builds on Kaggle Qwen and falls back to Claude Haiku only when the Kaggle entry is skipped. Claude's headless call is UNMEASURED.
- `claude-sub` is optional and paid (your Claude plan), reviewed by omp, and never the `piv init` default. Its claude install is measured; its headless call in a job is UNMEASURED.
- `one-key` (OpenRouter only, no Kaggle) is UNMEASURED: omp as a builder is not called in a job, and no review run on it has happened.
- Six `experimental-*` presets (`experimental-laguna`, `-gemma`, `-bonsai`, `-mellum`, `-lfm`, `-qwen`) each name one Kaggle model that no probe has measured. A preset marked `"experimental": true` may name a model of the catalog's `experimental` list, served split across both T4s (configured; the runtime split is UNMEASURED) with its probe candidate's file and quant, the commit read from Hugging Face metadata (`revision_seen`, read 2026-11-24) pinned in the Kaggle pins file (not confirmed by a live run), and the probe's flags. `piv init`, `piv doctor` and `models-up` print `UNMEASURED:`. Nothing about the build or the model is measured; the three reviewers are free-kaggle's measured entries. Duos are not shipped. Built and tested with fakes.
- Every shipped preset lists the entries that a Live-record run measured, and `piv init` and `piv doctor` print one `unmeasured entry:` line for each other entry.
- The Kaggle catalog lists seven probe candidates (P0, the control, and P1 to P6) and four new open model ids, each UNMEASURED with every number null. The probe runs one candidate per Kaggle session, and no probe has run. The catalog has one record shape for three kinds: `split` (one model across both T4s, the only kind the serve notebook renders), `single` and `duo`. `piv preset check` refuses what is not measured or not a split. The duo serve and the duo probe are built and tested with fakes; no duo is measured and none is served.
- The router knows the vendors of the open model families the Kaggle probe covers (`mellum`, `lfm`, `laguna`, `gemma`, `bonsai`). A fine-tune, merge or quantised derivative takes its base's vendor, so `bonsai` cannot review qwen. Built and tested with fakes.
- Pi and omp may use five more doors, the providers pi supports: `cerebras`, `nvidia`, `mistral`, `together` and `deepseek`, each with its own secret, listed in the door table. A call gets only its own door's secret, and no shipped preset names them. UNMEASURED: no run has called them. Built and tested with fake agents.
- Reviewers fall through on a provider error, whatever its status, and on a reply that does not match the reply format. A chain that ends with no verdict is reported as an agent error, with the provider's message and the held secrets removed. Built and tested with fakes. Rate-limit text and exit code are UNMEASURED for every CLI: no run has printed one.
- A build's pi or omp provider error falls through to the next entry in the same way (`fell_back: A → B (rate-limited)`). Build agents run pi and omp in text mode, so a live build does not produce the JSON stream the engine reads for provider errors: the live path is UNMEASURED.
- A claude build that exits with a usage-limit line falls through to the next build entry. Pivotal does not meter a plan and does not wait for a reset. Built and tested with fakes.
- A claude build may edit the repo and read its task folder; a claude review reads the repo and cannot edit it. Whether this confines file access is UNMEASURED until a live run. The Engines guide lists the flags each job passes.
- A pi or omp review is one model request: the whole review prompt goes in the request, up to 96 KiB. omp is the default worker of the free reviewers and of `one-key`. agy is not supported; no shipped preset names it.
- Each agent's install is checked against its pin before each agent call. A pi install's dependencies come from a locked file, checked before npm runs. pi runs under the node its install recorded; that node path is built and tested with fakes, UNMEASURED on a hosted runner. claude, pi and omp were installed on a hosted runner (measured 2026-11-11 and 2026-11-14).
- Every agent and gate call runs with a fresh private home folder outside the checkout, and a PATH that holds only the folders the job user cannot write. Built and tested with fakes.

### Kaggle serving and accounts

- The Kaggle serve notebook turns the llama.cpp web UI off, after the owner's build (run 46567233104, reported by the owner, not in the Live record) failed at the UI step. A failed setup command now shows the last 200 lines of its output. Fix not run live.
- A prebuilt llama.cpp server is an option: the repo variables `PIVOTAL_KAGGLE_ENGINE_DATASET` and `PIVOTAL_KAGGLE_ENGINE_SHA256` name the Kaggle dataset and its sha256. The notebook uses that file only when its hash matches; otherwise it prints `fell_back:` and builds from the pinned archive. Not run live.
- The kaggle-keep-warm workflow starts or keeps the Kaggle serve session up ahead of a work session, with no build. It is dispatch-only (`gh workflow run kaggle-keep-warm.yml -f model=<kaggle model>`) and runs on models-up's budget. Its guard refuses a dispatch from any branch but the default one; it is a stop for a naive dispatch, not a boundary. The job's token is read-only, and no other step names a GitHub token. Built and tested with fakes, not run live. Whether an early start shortens a later wait, and whether a session stays up across the notebook's idle exit, are UNMEASURED.
- A serve session stays up only while a request decodes tokens; a model-list or health check does not keep it up.
- If the Kaggle session is still queued when models-up's 12-minute wait ends, the run reports `kaggle_why=queued` and says how to recover: check the kernel's status, delete it if it is still queued, then comment `/pivotal go`. Nothing is deleted automatically, and whether a delete clears a queued kernel is UNMEASURED. The Troubleshooting guide has a section, "A stuck queue".
- Up to three Kaggle accounts in slots (`PIVOTAL_KAGGLE_ACCOUNT`, and the `_2` and `_3` secrets). models-up moves to the next slot only on a quota refusal or a refused slot, and never uses a refused slot. `slot_refused`, `accounts_refused` and `keyless_open` make the build and review jobs skip Kaggle. Pooling is built and tested with fakes and is not run live. One shared Kaggle account is still the default.
- `piv kaggle setup` and `rotate` take `--account NAME` (your `KAGGLE_USERNAME`) and `--repo OWNER/NAME`. Each repo a run sets is marked with the repo variable `PIVOTAL_KAGGLE_ACCOUNT`, which holds the name only. `--owner` touches only the repos marked with that account, or only the unmarked ones. Built and tested with fakes, not run live.
- Your personal keys (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `KAGGLE_USERNAME`, `KAGGLE_KEY`) and the Kaggle endpoint pair stay off a repo you do not own. `--allow-personal-keys` and `--allow-shared-kaggle` override that; `piv doctor` reports a personal key on a repo you do not own. Built and tested with fakes.

### Triggers, trust and landing

- A labelled issue is a trusted run only when the labeller and the issue's author both have write access. A label applied by a bot, or with no valid sender, starts nothing. Built and tested with fakes.
- Ordinary comments start nothing and use no runner minutes: only a comment that contains `/pivotal`, or a label that starts with `pivotal`, starts the trust check. Built and tested with fakes.
- If the base moved before a land, the land no longer only stops: it sends a repository dispatch of type `pivotal-regate` and stays red. Only this repo's own token can send it. Live run 44978175094 (engine v1.1) received the dispatch: the run was accepted and ended green with nothing changed.
- The re-gate replays each commit of the sealed stack on the new base and compares each slice's diff with the sealed one. Its gate, the one leased push of the stack branch and the new seal are built and tested with fakes, not run live. No live run has replayed a stack.
- The land job accepts a seal only when its check run sits in the GitHub Actions app's check suite for the sealed commit. Measured on real GitHub (run 43646262167, 2026-11-14): a check run a job creates sits in that suite.
- After a land, the repo's deploy workflows named in the repo variable `PIVOTAL_DEPLOY_WORKFLOWS` (up to five) are started on the default branch. The land job's Actions permission is now write, for this only. A dispatch names a branch, so a deploy run builds the default branch's tip, not the sealed commit. Built and tested with fakes; that GitHub starts a run for a dispatch sent with the job's own token is not verified.
- The incident and event triggers are built, not run on real GitHub.

### Reports and the CLI

- A red build says why: a failed agent run leaves its last output line, redacted and bounded, as `agent_line:` in the job log and in the step summary. The line is withheld when part of a secret could still show. Built and tested with fakes.
- The report and step summary carry a `runner minutes:` line, and `piv digest` has a runner-minutes section. `piv now --json` and `piv digest --json` each print one document, schema 2, with a fixed field list. Built and tested with fakes.
- `piv init` asks in the terminal for each missing key before it writes, reads it hidden, and stores it as a repo secret. Without a terminal it names each missing key and the command to set it. It warns once on a private repo whose preset reaches a free reviewer tier that may train on the code it reviews. With no `--preset`, `piv init` picks `free-kaggle`. Built and tested with fakes, not run live.
- `piv init --no-ci` writes no workflow names, so the red-main trigger is off and the caller is valid. Otherwise `piv init` names the repo's workflows so that the red-main trigger can see them. `--release` pins a release, and `piv upgrade` moves many callers to one release, opening a pull request on a protected default branch. Built and tested with fakes, not run live.
- `piv init --start` and the `PIVOTAL_START` variable are removed; no job read the variable.
- `piv doctor` ends with `ready for prepare` and `ready for land` lines, computed from its own findings, and `piv doctor REPO` compares the caller's pin with the release list. Built and tested with fakes.
- `piv fleet setup OWNER/FLEET_REPO` writes the scheduled fleet workflow into a fleet repo, pinned to the engine's latest release. `piv digest --publish` writes the fleet issue with the workflow's own token. Built and tested with fakes, not run live.
- The door table (each provider's secrets, sign-up page and data-use note) is read by `piv doctor`, `piv init`, `piv demo` and the engine, so they agree on it.
- Each refusal the engine and the `piv` CLI give ends with a next step: a command to run, a setting to check, or a run to start again.
- `piv now` and `piv digest` read up to 50 repos per request. A repo with more than 100 open pull requests, or more than 100 issues in one list, cannot be read in full: the command names the repo and the reason, and exits 1. Built and tested with fakes, not run live.

### Security and integrity

- Jobs that run model output or repo code have no GitHub write permission, and no GitHub token except at their checkout step. That step takes the default read-only token, and the credentials are not left in git's config. The Security guide's permission table says so.
- The untrusted caller grants the Actions read permission that the report and publish jobs need; without it GitHub's rule for called workflows would refuse the call. No write permission is added to any caller job. A static check covers this. Not run on GitHub.
- A build's artifacts are checked before the next job reads them: a result must match its schema, files must be regular and size-capped, names are checked, and a missing or malformed artifact is a failure, never a success.
- A patch is applied with hooks, filters and external diff tools turned off, a fixed author and date, and a clean git setup. Path checks refuse a `..` path, an absolute path, git's own folder and a symlink that leaves the tree.
- A re-gate names the run whose seal it replaces, and publishing checks that old seal with the same check the land job uses before it pushes. Built and tested with fakes; the old seal's verification on a real repository is not verified.
- Each known limit is named in the Security guide: a triager's `pivotal:<line>` label is read after trust has decided, and the claude call's tool, permission, settings and MCP flags are the tier flags listed in the Engines guide.

### Repository and examples

- The repository is MIT licensed, has two short issue templates (bug and feature), and the Security guide names GitHub's private vulnerability reporting.
- The template repo `0xctx/pivotal-starter` holds a README in three phases, the Ask Pivotal issue form (it applies `pivotal`), and the caller file that `piv init` writes. Not run live.
- The YouTube knowledge-base example is not part of the engine: a feed check that opens one issue per new video, a Kaggle transcriber, a build that checks every quote word for word, and a static site for GitHub Pages. Its bundle is a synthetic demo. Built and tested with fixtures and fakes; not run live, and the quality of open models there is UNMEASURED.
- Tests use fake agent CLIs and a fake GitHub CLI, never a real provider or GitHub. Not run on real GitHub.
- A preset reaches its Kaggle model only through a measured catalog entry, or through the `experimental` flag above.
- An outside agent may read `piv now --json` and `piv digest --json` and act on them; the Agent guide says what it may do and what it must never hold. Docs and tests only: no agent integration has been run live.
- The agent-install-probe and agent-measure workflows are manual probes: the first measures an agent's install on a hosted runner with no key, the second runs one measurement cell (`worker:door/model`). Neither holds a secret. Built and tested with fakes; no run of either is in the Live record.
- `piv demo` exists; its GIF is not recorded. Built and tested with fakes, not run live.
