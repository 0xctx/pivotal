# Models

To configure an agent or a model, and to test one, see [MODELS.md](MODELS.md).

> **Status: partial.** The Kaggle part is measured (time to healthy for three models, the second-session answer; tok/s is sysop's older figure from 2026-10-06, see below). The install of `claude`, `pi` and `omp` on a GitHub-hosted runner is **measured (hosted) 2026-11-11/2026-11-14** (about 20 s for claude/pi, no run id recorded: UNMEASURED; 2 s download for omp on `ubuntu-24.04`, below); the node that pi now runs under (its recorded node, called as `node <pi>`) is built and tested with fakes, not run live: **UNMEASURED** on a hosted runner; the headless call in a hosted job is **measured for `pi`** (the Kaggle build of run 43279525237, 2026-11-12) and **for `omp`** (run 43562562687, 2026-11-14, and the reviews the Live record shows), and **UNMEASURED for `claude`, `codex` and `grok`**: no run in the Live record has called them, and they need a pushed GitHub repo and provider keys in Actions. Run `spikes/headless_probe.sh <cli> <outdir>` in a job per CLI (`claude`, `codex`, `grok`) to fill those. agy is not supported (below). The Kaggle serve configuration changed on 2026-11-11 to agent-sized values, and candidate A served the live build of run 43279525237 with 2 x 32768 on 2026-11-12; the tok/s of the served configuration is **UNMEASURED** (see Candidates).

## Open models first: what each shipped entry has measured

Omp is the default agent. The free path, `free-kaggle`, builds on the Kaggle-served Qwen through pi and reviews through free reviewer APIs
(Groq, Gemini, and Gemini through OpenRouter, which bills per token). Claude is optional and paid (`claude-sub`, your Claude plan),
and it is never the `piv init` default. agy is not supported.

| Preset | Entry | Worker | What is measured | Data use |
|---|---|---|---|---|
| `free-kaggle` | build `pi:kaggle/qwen3.6-35b-a3b` | pi | the Kaggle endpoint and pi's headless call (run 43279525237) | Kaggle: your own session, none |
| `free-kaggle` | review `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash` | omp | omp's headless call with each model, on a hosted runner (run 43562562687) | Groq: UNCONFIRMED, see the [policy](https://groq.com/privacy-policy/); Gemini free: Google may use it to improve products and human reviewers may read it, READ 2026-11-21 [aistudio terms](https://ai.google.dev/gemini-api/terms) |
| `free-kaggle` | review `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | omp | measured for `omp:google/gemini-3-flash-preview` (READY from it in run 43646262167, after two rate-limited entries); **UNMEASURED** for `omp:openrouter/google/gemini-3-flash-preview`: no job has called it | Gemini free: Google may use it and human reviewers may read it, READ 2026-11-21 [aistudio terms](https://ai.google.dev/gemini-api/terms); OpenRouter: depends on the model, see the [models](https://openrouter.ai/models) |
| `recommended` | build `pi:kaggle/qwen3.6-35b-a3b` | pi | the Kaggle endpoint and pi's headless call (run 43279525237) | Kaggle: your own session |
| `recommended` | build `pi:google/gemini-3.6-flash` | pi | **UNMEASURED**: run 46023438268 (2026-11-27) built with it and opened draft PR 29, but that run was red at its review; the owner's L1 run 46707773182 ended with a Gemini 503 | Gemini free tier: see the [aistudio terms](https://ai.google.dev/gemini-api/terms), read 2026-11-21 |
| `recommended` | review `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview` | omp | as the `free-kaggle` rows above: omp's headless call with each model (run 43562562687); READY from `omp:google/gemini-3.6-flash` (run 43711778363) and from `omp:google/gemini-3-flash-preview` (run 43646262167). Groq was rate-limited in run 43711778363, and in run 46023438268 it was rate-limited (429). A Gemini build is reviewed by Groq alone. | Groq: UNCONFIRMED, see the [policy](https://groq.com/privacy-policy/); Gemini free tier: see the [aistudio terms](https://ai.google.dev/gemini-api/terms), read 2026-11-21 |
| `one-key` | build `omp:openrouter/deepseek/deepseek-v4-flash`; review `omp:openrouter/google/gemini-3-flash-preview` | omp | **UNMEASURED** through omp: omp as a builder (with tools, editing files) and OpenRouter through omp are not called in a job | OpenRouter: depends on the model, see the [models](https://openrouter.ai/models) |
| `claude-sub` | build `claude:anthropic/sonnet`, `claude:anthropic/opus` | claude | the claude install is measured; its headless call in a job is **UNMEASURED** | Claude: your Claude plan, see the [privacy policy](https://www.anthropic.com/legal/privacy) |
| `claude-sub` | review `omp:google/gemini-3.6-flash`, `omp:openrouter/google/gemini-3-flash-preview` | omp | as the `free-kaggle` rows above | Gemini free: Google may use it and human reviewers may read it, READ 2026-11-21 [aistudio terms](https://ai.google.dev/gemini-api/terms); OpenRouter: depends on the model, see the [models](https://openrouter.ai/models) |
| `free-api` | build `pi:google/gemini-3.6-flash` | pi | **UNMEASURED**: the L0 live run of this spec was red (run 46023438268, 2026-11-27): this build succeeded and opened draft PR 29, and the review failed (the row below); a second run, 46030394525 (2026-11-27), failed at its build job, and the reason is unknown | Gemini free: Google may use it to improve products and human reviewers may read it, READ 2026-11-21 [aistudio terms](https://ai.google.dev/gemini-api/terms) |
| `free-api` | review `omp:groq/openai/gpt-oss-120b` | omp | **UNMEASURED**: the same L0 live run (run 46023438268, 2026-11-27) was red at this review: `omp:groq/openai/gpt-oss-120b` was rate-limited (429) with no second reviewer, fell back to `no_route`, and the result was draft with why `verdict_missing` | Groq: UNCONFIRMED, see the [policy](https://groq.com/privacy-policy/) |
| `experimental-laguna` | build `pi:kaggle/laguna-xs-2.1-q4km` (unmeasured: Laguna-XS-2.1 (P5)); reviews as `free-kaggle` | pi, omp | **UNMEASURED**: no probe or serve has run for this model, and its build has not run; the reviewers' marks are `free-kaggle`'s | Kaggle: your own session, none; the reviewers: see the `free-kaggle` rows |
| `experimental-gemma` | build `pi:kaggle/gemma-4-26b-a4b-ud-iq4-xs` (unmeasured: Gemma-4-26B-A4B IQ4_XS (P2)); reviews as `free-kaggle` | pi, omp | **UNMEASURED**: no probe or serve has run for this model, and its build has not run; the reviewers' marks are `free-kaggle`'s | Kaggle: your own session, none; the reviewers: see the `free-kaggle` rows |
| `experimental-bonsai` | build `pi:kaggle/bonsai-2-27b` (unmeasured: Ternary-Bonsai-2-27B Q2_0 (P1)); reviews as `free-kaggle` | pi, omp | **UNMEASURED**: no probe or serve has run for this model, and its build has not run; the reviewers' marks are `free-kaggle`'s | Kaggle: your own session, none; the reviewers: see the `free-kaggle` rows |
| `experimental-mellum` | build `pi:kaggle/mellum-2.1-12b-a2.5b-thinking-q4km` (unmeasured: Mellum2.1-12B-A2.5B-Thinking Q4_K_M (P3)); reviews as `free-kaggle` | pi, omp | **UNMEASURED**: no probe or serve has run for this model, and its build has not run; the reviewers' marks are `free-kaggle`'s | Kaggle: your own session, none; the reviewers: see the `free-kaggle` rows |
| `experimental-lfm` | build `pi:kaggle/lfm2.5-24b-a2b-q4-0` (unmeasured: LFM2.5-24B-A2B Q4_0 (P4)); reviews as `free-kaggle` | pi, omp | **UNMEASURED**: no probe or serve has run for this model, and its build has not run; the reviewers' marks are `free-kaggle`'s | Kaggle: your own session, none; the reviewers: see the `free-kaggle` rows |
| `experimental-qwen` | build `pi:kaggle/qwen3.8-27b-ud-iq4-xs` (unmeasured: Qwen3.8-27B UD-IQ4_XS (P6)); reviews as `free-kaggle` | pi, omp | **UNMEASURED**: no probe or serve has run for this model, and its build has not run; the reviewers' marks are `free-kaggle`'s | Kaggle: your own session, none; the reviewers: see the `free-kaggle` rows |

- **omp's Kaggle endpoint is UNMEASURED.** omp's custom-endpoint configuration for the Kaggle server is not measured, so no shipped preset names `omp:kaggle/...`. The build stays on pi.
- **omp as a builder is UNMEASURED.** The review runs omp with `--no-session --no-tools` (measured, run 43562562687). A build runs with tools, so it edits files, and that call is not measured through omp in a job.
- **agy is not supported.** Its headless call was unreliable on a hosted runner (below). It has no pin, no install, and no shipped preset names it.
- **Experimental presets.** The six `experimental-*` presets name one Kaggle model each that no probe has measured. Their models and builds are UNMEASURED, and their first three reviewers are the ones `free-kaggle` measured; section 7 of [docs/MODELS.md](MODELS.md#7-experimental-presets-models-nobody-has-measured) says what each one names. `piv init`, `piv doctor` and `models-up` print an `UNMEASURED:` line for them.
- **The marks.** Each shipped preset's `measured` list (`presets/*.json`) names only the entries a run in the Live record shows. `piv init` and `piv doctor` print one `unmeasured entry:` line for each other entry of the preset, so an unproven entry is named when you pick the preset. `free-api` marks nothing, because both of its live runs were red.

## Live record

What the runs of this repo have proved on real GitHub, Kaggle and ngrok. Anything not listed here has not run live. The [Quickstart](QUICKSTART.md) carries the short form of the proven line.

**PROVEN LIVE** (free-kaggle preset, `0xctx/piv-sandbox-private`, 2026-11-12 to 2026-11-21):

- `trust`, `ack`, `plan`, `models-up` (a warm Kaggle session, reused) and `build`: run 43279525237, 2026-11-12. `pi:kaggle/qwen3.6-35b-a3b` produced a real patch (a README typo) and the gate was green. No tok/s and no per-run time or cost were recorded.
- `review`: omp through Groq `openai/gpt-oss-120b` and Gemini. Run 43618588907 gave NEEDS FIXES for a bad patch. Run 43646262167 gave READY from `omp:google/gemini-3-flash-preview` after two rate-limited entries. omp's headless call was measured in run 43562562687.
- `assemble`, `gate`, `publish`: run 43646262167 published stack pull request #21, ready, with the `pivotal/gate` check passing.
- Fix round: run 43645474451 produced a draft pull request that passed its gate and review and holds a fix.
- Label to merge: run 43711778363 (issue #24, 2026-11-15) built on Kaggle Qwen, was reviewed READY by `omp:google/gemini-3.6-flash` after `omp:groq/openai/gpt-oss-120b` was rate-limited, and published stack pull request #25 with the `pivotal/gate` check passing. `piv land` then merged it as `89bf581`: the land job verified the seal and the base contained the sealed commit, the issue closed and the README typo was fixed.
- A moved base, the dispatch half (issue #26, 2026-11-21, engine v1.1): run 44977143109 reached ready as pull request #27; after one commit to the sandbox's `main`, `piv land` refused ("Not landed: main is at a7160a88... not at 8b490c07 where it was gated"), pushed nothing and sent a `pivotal-regate` `repository_dispatch` with the repo's own token. GitHub delivered it: run 44978175094 started, trust accepted it, ack and plan ran, every build, review, assemble, gate and publish job was skipped and the run ended green having changed nothing.
- The land job verified the seal: run 43646729868, "seal: run 43646262167 sealed ... pull request #21".

**NOT PROVEN LIVE**

- A cold Kaggle session started inside the 12-minute wait with the cached engine, in about 4 to 6 minutes (no run id recorded: UNMEASURED).
- A cold Kaggle queue delayed an earlier run by about 48 minutes (no run id recorded: UNMEASURED).
- The `free-api` preset's two live runs on `0xctx/piv-sandbox-private` (sandbox, 2026-11-27) both finished red, so no `free-api` entry is measured and `piv init` does not default to it (E-decisions D10).
  - Run 46023438268 (the free-api spec, L0: Gemini builds, Groq reviews): plan succeeded; build succeeded, `pi:google/gemini-3.6-flash` built the change and opened draft PR 29, with no Kaggle wait. The review failed: `omp:groq/openai/gpt-oss-120b` was rate-limited (429) with no second reviewer, fell back to `no_route`, and the result was `draft` with why `verdict_missing`.
  - Run 46030394525 (the spec with Groq, then `omp:openrouter/openai/gpt-oss-120b:free`, as reviewers): the build job failed (result status `failed`, why `build_failed`). The reason is in the `slice-main` artifact's `result.json`, which has not been read, so the reason is unknown.
  - The owner's L1 summaries (piv-l1, not this sandbox; reported by the owner and not re-run here, and not a measured rate). Run 46707773182, built by `pi:google/gemini-3.6-flash`: result `error:1`, and the agent log's one line is a Gemini JSON error, code 503, "This model is currently experiencing high demand", status UNAVAILABLE. Run 46710007405, built by `omp:groq/openai/gpt-oss-120b`: a 413, "Request too large for model openai/gpt-oss-120b ... on tokens per minute (TPM): Limit 8000, Requested 10978" (the owner reads it as a Groq free key's limit). Neither build fell through to its next entry. See [MODELS](MODELS.md#limits).
- A merge after the base moved. Run 43646729868 stopped at "main moved; re-gate not dispatched": land sent no dispatch then. It sends one now (a `repository_dispatch` of type `pivotal-regate`, with the issue, round 0's pin, the issue's stack branch, the sealed sha and the base it was gated on), and trust accepts it; a live run delivered it (run 44978175094, above), but what the run that starts from it should do — replay the stack on the new base — is built and tested with fakes, not run live. Land right after "ready" with no commit to the base in between still ends with a red land job, and no live run has replayed a stack.
- The re-gate's publish (regate-publish-carry): the factory replays the sealed stack on a moved base, gates each replayed head, moves the stack branch by one leased push and seals it. Built and tested with fakes, not run live: the old seal's verification on a real repository, the lease on a real remote, and the seal of a replayed head are unverified.
- The incident and event triggers.
- The self-hosted runner tiers.
- `piv demo`.
- Any review run on the one-key preset: OpenRouter had no credits when it was tried (no run id recorded: UNMEASURED).

**Known limits:**

- Free reviewer tiers rate-limit, and the chain falls through to the next entry.
- Qwen's patches are sometimes rejected by reviewers, and a fix round follows.

## How each number was got

| Label | Meaning |
|---|---|
| **measured (local)** | Run on the build host on 2026-10-27 with `spikes/headless_probe.sh` (no credentials, no network call). Raw output is kept outside the repo in the sysop store's `reports/spikes-raw/`. |
| **measured (sysop serve)** | Time to healthy and the second-session answer: run on 2026-11-01 with sysop's serve module against the operator's Kaggle account. (The tok/s figures are older: sysop's `models.json`, 2026-10-06.) |
| **UNMEASURED** | Not run. Do not fill it from a guess, from another vendor's docs or from a test log. |

`classify_failure` and the presets must not rely on any text or id below until its cell is measured in a hosted job.

## Agent CLIs

### Installed on the build host

| CLI | Vendor | Version (measured local) | Notes |
|---|---|---|---|
| `claude` | anthropic | 2.1.312 (Claude Code) | measured (local) |
| `agy` | google | 1.4.8 | measured (local); not supported (below) |
| `pi` | per model | 1.1.0 | measured (local) |

### Headless flags (measured local, from each `--help`)

These are the flags the installed version names. They are not proven to work in a job.

| CLI | Headless run | Output | Model | Permission and other flags |
|---|---|---|---|---|
| `claude` | `-p, --print` | `--output-format` (only with `--print`) | `--model <model>` | `--permission-mode`, `--dangerously-skip-permissions`, `--allowedTools`, `--max-budget-usd`, `--no-session-persistence`, `--bare` |
| `agy` | `-p, --print` (alias `--prompt`) | `--output-format text\|json\|stream-json` | `--model` | `--mode accept-edits\|auto\|plan`, `--print-timeout`, `--json-schema`, `--disable-slash-commands` |
| `pi` | `-p, --print` | `--mode text\|json\|rpc` | `--model <provider/id>` | `--no-session`, `--no-tools`, `--tools` (allowlist), `--provider` |
| `omp` | `-p, --print` | `--mode text\|json\|rpc` | `--model <provider/id>` | `--no-session`, `--no-tools`, `--thinking LEVEL`, `--session-dir DIR` |

> **Measurement note:** `omp`: `--no-session` and `--no-tools` are measured, run 43562562687. `pi`: `--no-session` and `--no-tools` are from --help, unmeasured. The review job passes both to `pi` and `omp` with the whole review prompt as the last argument, so one review is one model request.

### claude's job flags (the build and review tiers)

The build and review jobs call `claude` with the flags of its tier in front of `-p` (`route.claude_tier_args`). The prompt stays the last argument: a variadic flag takes every value up to the next option, so a prompt placed after one is read as its value (measured local with claude 2.1.331, no credentials: `Read the file ... was read as a value of --tools`, then `Input must be provided`). The probe sends none of these flags; it checks only the declared `-p --model` call.

| Flag | Build | Review | What it gives the call |
|---|---|---|---|
| `--add-dir <task dir>` | yes | no | an additional directory the call may access (the help's words: "Additional directories to allow tool access to"). The build's is `work/task/`, which holds `prompt.md` and nothing else; the agent's HOME, the logs and the engine's files are not in it. Whether it confines file access to that directory is UNMEASURED. The review sends none: its prompt is inline |
| `--permission-mode acceptEdits` | yes | no | one of the permission modes the pinned help lists; the help does not say what it allows. Whether it lets the build edit files in the working directories without a prompt, and refuses edits elsewhere, is UNMEASURED |
| `--tools Read,Edit,Write,Grep,Glob` | yes | no | the built-in tools the call has. No shell (`Bash`), no web tools, no subagents |
| `--tools Read,Grep,Glob` | no | yes | read and search only: the review has no edit tool, so it cannot change the repo |
| `--setting-sources user` | yes | yes | the help's words are that only the listed settings sources load, so no project or local settings file is read: **UNMEASURED** (the help text, not a run); whether a project hook runs under this setting is UNMEASURED |
| `--strict-mcp-config` | yes | yes | the help's words are "Only use MCP servers from --mcp-config, ignoring all other MCP configurations", and the call sends no `--mcp-config`, so it names none: **UNMEASURED** that no MCP server from any settings file loads (the help's words, not a run) |

Not used, and why:

- **No `Bash` for the build.** A shell in the agent would run with the door secret in its environment, and the agent could send it anywhere. The engine runs the repo's check itself after the agent (`run_gate`), with no secret in its environment, so the build is judged without the agent running the check. Giving the build a shell is a trust decision for the owner.
- **No `--allowedTools Edit`.** The help does not say what `--allowedTools Edit` allows; it is not used. Whether `acceptEdits` confines edits to the working directories is UNMEASURED.
- **No `--dangerously-skip-permissions`, no `--bare`.** Neither is needed.
- **No `--restricted`.** The pinned help (2.1.312) says it removes the built-in tools that run code (Bash, PowerShell and the other code-running tools) and WebFetch unless `--tools` names them, and that it also ignores user, project and local settings files. The job already names its tools with `--tools`, and it keeps `--setting-sources user` on purpose. The two flags together were not measured, so the engine does not pass `--restricted`. The code records no other reason for leaving it out. Whether `--restricted` changes the call's tools or settings as its help says is **UNMEASURED**.

Measured: the flags are named by the pinned claude's `claude --help` (2.1.312, the version in `engine/setup/pins.json`, which names `--add-dir`, `--permission-mode`, `--tools`, `--setting-sources` and `--strict-mcp-config`). With claude 2.1.331 locally and no credentials, the job's argv parses and the call stops at `Not logged in` with no model call.

**UNMEASURED live:** no hosted run has made a claude call with these flags. The file confinement by `acceptEdits` and by `--add-dir` is UNMEASURED: the pinned help names both, says `--add-dir` gives tool access to the directories it names, and lists `acceptEdits` only as a permission-mode choice without saying what it allows. What a headless call may read or edit has not been observed. The L1 run is the measurement. The owner reported that run 46714231592 (piv-l1, 2026-12-01; not in the Live record) ended `empty_patch`, and reads the cause as the task-file read being refused before `--add-dir`. That cause is UNMEASURED.

### Exit codes and error texts

Measured local: an unknown flag, run with no credentials.

| CLI | Exit | Error text (first line) |
|---|---|---|
| `claude` | 1 | `error: unknown option '--no-such-flag-spike'` |
| `agy` | 2 | `flags provided but not defined: -no-such-flag-spike`, then the usage block |
| `pi` | 1 | `Error: Unknown option: --no-such-flag-spike` |
| `omp` | 1 | `Error: Unknown option: --no-such-flag-spike` |

Not measured for any CLI:
- exit code and text for a success, an auth failure, a missing key, a bad model id, a timeout and a timeout cap;
- **rate-limit text and exit code**: UNMEASURED for every CLI. `classify_failure` matches the limit lines claude documents (code.claude.com/docs/en/errors, listed under Limits in docs/MODELS.md), and no run has printed one yet.

### Model ids

UNMEASURED for every CLI. Pivotal presets must take their ids from a probe run, never from memory.

**measured (local), 2026-11-11:** `pi --offline --list-models gemini-3.8` lists `google gemini-3.8-flash`. This was a local catalog check, not a live call. `google/gemini-3.8-flash-high` (an agy id the free-kaggle preset used before open models came first; agy is not supported) is not a pi model id; pi's id for that model is UNMEASURED.

### GitHub-hosted job per CLI

Measured for `pi` (run 43279525237) and `omp` (run 43562562687) in a hosted job, per the Live record. **UNMEASURED for `claude`, `codex` and `grok`**: this needs a pushed GitHub repo and provider keys in Actions, and a workflow run in a GitHub-hosted job with the operator's repo and secrets (`CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, the xAI key, `GEMINI_API_KEY`). The probe script is ready: `spikes/headless_probe.sh <cli> <outdir>`, and it records the version, the `--help` text and the unknown-flag exit code.

## Installed on a GitHub-hosted runner (engine/setup)

The build and review jobs install the CLIs their preset names, before the agent step, with the composite action `engine/setup`
(`uses: ./pivotal/engine/setup`, the engine's own checkout at the caller's `engine_sha`). `engine/setup/pins.json` holds the pins,
and `engine/setup/install.py` makes the installs. The step holds no secret: npm and each installed CLI get a bare environment.

| CLI | Install (in `pins.json`) | Pinned version | On a hosted runner |
|---|---|---|---|
| `claude` | npm `@anthropic-ai/claude-code-linux-x64`, the native binary, with `--ignore-scripts` | 2.1.312 | measured (hosted) 2026-11-11: installed in about 20 s on `ubuntu-24.04` (no run id recorded: UNMEASURED) |
| `pi` | npm `@earendil-works/pi-coding-agent`, with `--ignore-scripts`; needs node 22.19.0 or later (`node_min` in `pins.json`; the runner's node satisfied it on `ubuntu-24.04`) | 1.1.0 | measured (hosted) 2026-11-11: installed in about 20 s on `ubuntu-24.04` (no run id recorded: UNMEASURED) |
| `omp` | direct download `https://github.com/can1357/oh-my-pi/releases/download/v18.20.0/omp-linux-x64`, sha256 verified | 18.20.0 | measured (hosted) 2026-11-14: downloaded in about 2 s on `ubuntu-24.04` (run 43562562687) |
| `agy` | none: not supported, so no pin | none | not installed; no shipped preset names it |
| `codex`, `grok` | none | none | UNMEASURED; not installed |

**agy is not supported.** Its headless call was unreliable on a hosted runner. Measured on a hosted runner on 2026-11-11 (`ubuntu-latest`, x86_64, Linux, two runs on a throwaway branch of a sandbox repo, the same workflow each time, the probe script, removed with the open-first-defaults change and kept in git history): `https://antigravity.google/cli/install.sh` was fetched and run once in the probe's scratch `HOME` (not the runner's `~/.local/bin`), installing agy 1.5.6 there. In the first run the script advertised no versioned URL, only an auto-updater service URL (the probe searched advertised URLs and did not search for checksum text), so no pin is possible; the second run gave the same verdict. The headless call (`agy -p` with `GEMINI_API_KEY` and `modelProvider: gemini`, model `gemini-3.8-flash-high`) was not reliable: in the first run neither mode exited within 120 s (plain: exit 124, 19 bytes; under a pseudo-terminal: exit 124, 256 bytes, the output contained the substring `OK`; that run used the probe's substring check). In the second run, with the revised probe (whole-line `OK` match, key withheld from the install script, `script -e`), the plain call exited 0 with the line `OK` (3 bytes) and the pseudo-terminal call again exited 124 (260 bytes, no whole-line `OK`). Verdict `NOT_PINNABLE` in both runs (the parser, removed with the same change): the blocker is the missing pin, and the plain call hung in the first run and answered in the second, and the pseudo-terminal call hung in both, which is not a call to route a review to, so agy stays out of `engine/setup/pins.json`. Not measured: why the call hangs, more than two runs, or a login-based (OAuth) run.

Measured on a hosted runner on 2026-11-14 (`ubuntu-24.04`, x86_64, Linux, run 43562562687): the release asset `omp-linux-x64` from `github.com/can1357/oh-my-pi/releases/download/v18.20.0/` is 287484080 bytes, downloads in 2 s, sha256 `c8694be8c6e6a1f45e3636dd8a8e9eaa78878ad629a89000b403ec5e456d3f89` (equals `SHA256SUMS.txt`); `omp --version` prints `omp/18.20.0`. Headless flags (also from `--help`): `-p/--print`, `--mode text|json|rpc`, `--model PROVIDER/ID` (e.g. `groq/openai/gpt-oss-120b`, `google/gemini-3.6-flash`), `--no-session`, `--no-tools`, `--tools LIST`, `--thinking LEVEL`, `--session-dir DIR`; keys come from the same env vars as pi (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`...). `omp -p --mode json --no-session --no-tools --model groq/openai/gpt-oss-120b 'Reply with the single word OK.'` exited 0 in 3 s with stderr empty; the JSONL events were session, agent_start, turn_start, message_start, message_end, message_start, message_update, message_end, turn_end, agent_end; the last assistant message_end has role assistant, content `[{type:text,text:OK}]`, stopReason stop (same shape as pi). `google/gemini-3.6-flash` gave the same in 10 s. omp keeps its config under `HOME/.omp`.

The claude version is the one in the table above. The `@anthropic-ai/claude-code` wrapper is not installed, because its native
binary is copied in by a postinstall script that `--ignore-scripts` skips; the platform package `claude-code-linux-x64` holds the
binary itself.

pi is pinned with a committed lockfile. `engine/setup/pi/package-lock.json` (generated once on a host with network access)
holds the exact resolved versions of every dependency, and `engine/setup/install.py` runs `npm ci` with that lockfile, so the
install reproduces the same tree every time. Before npm runs, `install.py` checks the lock: it must be JSON, its root pi version must equal `pins.json`'s, and every
package in it must carry a `sha512-` integrity and a `https://registry.npmjs.org/` URL. Any of these failing refuses the install. To regenerate the lock, run:

```sh
mkdir -p /tmp/pi-lock && cd /tmp/pi-lock
cat > package.json <<'EOF'
{"name":"pivotal-pi","private":true,"dependencies":{"@earendil-works/pi-coding-agent":"1.1.0"}}
EOF
npm install --package-lock-only --ignore-scripts --no-audit --no-fund
cp package.json package-lock.json /path/to/pivotal-runner/engine/setup/pi/
```

`npm ci` from our own root applies the lock's resolved versions regardless; the `overrides` entry in pi's `package.json`
(`protobufjs`) is not applied when pi is installed under our prefix, because npm reads `overrides` from the root project only,
and our root (the lock's `package.json`) has none. The install's digest records what was resolved, so a change after install is
caught. The Kaggle CLI has the same accepted risk (no lockfile vendored).

**UNMEASURED: the node install is built and tested with fakes, not run live.** The tests run the install with a fake npm and a fake
node, and no hosted job has run pi under the node the manifest records.

Node is pinned by its own digest, not left to the job's PATH. A node-script worker (pi, a pin with `node_min`) runs as the
`node` its install resolved: `install.py` records that node's real path and the sha256 of its file in the manifest, and the job runs
`node <pi>` by that path. Every manifest entry says its `runner`: `node` for pi, `native` for a binary such as omp or claude, and
`workers.load` refuses an entry whose runner and node key disagree. The node's version was checked against `node_min` at install.
Before each agent call the job re-digests that node file with the rest of the install, so an agent that replaces the node refuses
the next entry (`engine_modified`). The job's PATH does not need node: in a run reported but not in the Live record (run 46460084084) node sat in a directory the
job user owns, which `safe_path` leaves out, and the call died with 127; the call no longer looks `node` up by name.

What the install does not do:

- A worker that cannot be installed (no pin for the runner's platform, a node older than the pin, an npm failure, or a version that
  the CLI does not report as pinned) is a warning, and the job falls through with `fell_back: <entry> → <next> (not installed)`. It
  is never a missing binary (exit 127).
- A worker that a tier names but `pins.json` does not pin refuses the install (exit 1): a new worker is pinned before a preset names it.
- The install is measured on a GitHub-hosted runner (2026-11-11, `ubuntu-24.04`: `claude` and `pi` installed in about 20 s; no run id recorded: UNMEASURED). The sandbox (`test/sandbox.py`) runs the step with a fake npm and a fake node, and no other runner image is measured.

**The install is checked before every agent call.** `install.py` writes `pivotal-workers.json` (the install directory and the
digest of every entry under it). A build or review job reads it once, before any agent starts (`engine/workers.py`, the variable
`PIVOTAL_WORKERS`). Each entry of a chain may run with a different door secret, and the install sits in a directory the agent's own
user can write, so before each agent call the job re-digests the install of that entry's worker. A changed install refuses the job
(`engine_modified`) and the next entry does not run. The digest covers every file, mode and link under the install directory, so
an agent that edits, adds or removes anything there is caught.

A pinned worker runs by its manifest's absolute `bin` path, never by its name through PATH; a node script runs as the recorded
`node` on its absolute path, so its `#!/usr/bin/env node` line is never read. The setup step puts no directory on PATH: it writes no
GITHUB_PATH entry and makes no links. What the engine guarantees: the binary it starts for a pinned worker is the one at the path the
manifest names, and that install's digest (and, for a node script, the node's) is checked before the call. A file the agent planted
in a directory on the job's PATH is not what the engine starts for a pinned worker. A same-named CLI earlier on PATH does not refuse
the install. What the engine does not guarantee:

- Any name that a call's process looks up on the PATH. `safe_path` keeps only the directories the job's user cannot write,
  in their order, and refuses the call when no directory is left; a name the agent plants in a directory it can write is not on
  that PATH at all, so no later call finds it. The engine's own git runs by absolute path with a fixed PATH; its HOME is
  covered under "A fresh HOME per call", below.
- The install's dependencies: pi's ranges and their tree are resolved when the job runs, and the digest records them only after
  (above). Pinning that tree is a separate ticket (pi-lockfile).
- The processes a CLI starts by name. pi runs under the pinned node by its path, but a child that pi's own tools start by a bare name
  (a `node` run from a tool, for example) finds one only on the call's PATH, which is `safe_path`'s: on a hosted runner that holds no
  node. The engine does not put node on that PATH, since a directory the job user owns on it would be a directory the agent can
  shadow a tool in. The node's shared libraries are the runner's too, and are not digested.
- The HOME of the agent's own processes, in the other direction: a call's HOME is fresh and empty (below), so a CLI that would
  read what the runner's user keeps there (a `~/.claude/`, a `~/.gitconfig`, a `~/.npmrc`) does not read it. What a CLI authenticates
  with is the one door secret of its call (claude takes `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`, and an entry with neither is
  red before the CLI starts), never a runner-user login. On a self-hosted runner the same holds: the per-call HOME is the job's, not
  the `pv-runner` login's, and `piv runner add`'s note says so.

**A fresh HOME per call.** Every agent call and every gate call runs with `HOME` set to a directory of its own: a `mkdtemp` under
`WORK_DIR`, mode 0700, outside the repo checkout, removed when the call ends (engine/buildjob.py `call_home`). A CLI that keeps its
config in its HOME (claude writes `~/.claude.json` and `~/.claude/`, pi `~/.pi`, omp `~/.omp`) and a git call that reads `~/.gitconfig`
therefore see an empty directory, and nothing one entry's agent wrote there reaches the next entry, the gate or the next job on the same
runner. Measured on the build host with claude 2.1.330 (local, no credentials): `claude --version` and `claude --help` run with an empty
HOME and create nothing; a headless `claude -p` creates `~/.claude.json`, `~/.claude/plugins/store`, `~/.claude/projects`, `~/.claude/sessions`
and `~/.claude/backups` in that HOME, and an unwritable HOME does not stop it (`Not logged in`). claude's `CLAUDE_CONFIG_DIR` is not in the
measured flag table, so no variable is set: the fresh HOME is what gives claude a config directory of its own. pi's config directory is
named separately, by `PI_CODING_AGENT_DIR` (engine/piagent.py).
The engine's own git runs with `HOME=$WORK_DIR/home` and `GIT_CONFIG_GLOBAL=/dev/null` (buildjob.git_env), so the fresh HOME does not change its config. It still reads an attributes file under that HOME (`$WORK_DIR/home`, then `.config/git/attributes`), and an agent can reach that file through the relative path `$HOME/../home`. This is a known gap, filed as a discovery: `GIT_ATTR_NOSYSTEM=1` is set, but the global attributes file is not redirected.


### Agent output (engine/run.sh)

run.sh resolves `env`, `setsid`, `timeout`, `mktemp` and `bash` once, at the top of the script, with `command -v` against the PATH it was
started with (safe_path's locked directories), and refuses with a usage error if one of them is missing, or if one resolves to a file
the job user owns or can write, or to a directory it can write: a name looked up where it is used could be one an agent planted in a
directory on the PATH. The other external commands run.sh calls (`cat`, `sed`, `rm`, `sleep`) are looked up by name, so for those
the guarantee rests on safe_path's PATH alone; `kill` and `read` are shell builtins. The agent's environment is still the `env -i`
shape (`_job_env`), so no variable outside the passthrough names and the call's own token reaches it.

`engine/run.sh` `agent_run` writes the command's stdout to `--log`. Without `--errlog`, stderr is merged into the log: this is what the build job does. The review job passes `--errlog` and runs the reviewer in JSON mode (`pi -p --mode json --model MODEL PROMPT`, `claude [the review tier's job flags] -p --output-format json --model MODEL PROMPT`; the headless flags above and claude's job flags), so stderr goes to the errlog and the verdict is extracted from the final assistant message in the stdout JSON log (pi: the last `message_end` event whose `message.role` is `assistant`, taking text blocks from `message.content` — `docs/json.md`, `docs/message-types.md` in the pi package; claude: the `result` field of the JSON document). A diagnostics line on stderr therefore does not make the verdict missing. The raw JSON log is capped separately from the extracted review text; a log that is not that structure is a missing verdict (`not_text`). A trailing fence line after the verdict inside the extracted message is not tolerated (`verdict_not_last`): the brief forbids code fences and anything after the verdict line. A reply that fails only on that format (`no_verdict`, `verdict_not_last`, `ambiguous_verdict`, a wrong or missing `Reviewed` or `Covered` line, an empty or non-text message) is a skip: the next entry is tried and the run names the skip in `fell_back` as `bad_format`. A secret in the reply, a write to the tree and an oversized reply are never skipped. When the chain ends, the reason keeps its name and gains the last line of the reply, filtered to plain characters and at most 160 of them, as `no_verdict: TEXT`.

### pi and the Kaggle door

pi reads its provider config from `<agent dir>/models.json` (`docs/models.md` in the pi package). For each pi call the engine
(`engine/piagent.py`) makes a fresh 0700 agent directory with mkdtemp, outside the repo checkout, and removes it when the call ends.
`PI_CODING_AGENT_DIR` points pi at it, for the agent child only. For a `pi:kaggle/<model>` entry the file holds one provider:

- `baseUrl` is `https://<domain>/v1`, the endpoint of `PIVOTAL_KAGGLE_URL`, and `api` is `openai-completions`;
- `apiKey` is the text `$PIVOTAL_KAGGLE_KEY`. pi interpolates it from its own environment, and run.sh gives that environment the one
  secret of the call. The key value is in no file, argv or log, and a test scans the directory, the argv and the log for it;
- `headers` holds `ngrok-skip-browser-warning: 1`, so the free ngrok domain does not serve its browser warning page;
- `models` has the one model, with `contextWindow` set to the per-slot context `kaggle/catalog.json` records for it (`serve.ctx`:
  32768 for `qwen3.6-35b-a3b`, 16384 for the other two candidates, the agent-sized configs in the catalog; `render.py` refuses a per-slot context below 16384). The catalog has no measured context window (its `context` field is null), so the served value is the one used.
  `maxTokens` is half of it: a choice of the engine, not a measurement. A longer prompt than the served context is a failure the
  run sees as an agent error, not a measured limit.

Every agent call (claude and pi alike) gets `DISABLE_AUTOUPDATER=1`, so a CLI does not replace the version the job pinned with a
newer one. Every agent call also gets `PI_SKIP_VERSION_CHECK=1` (no latest-version request to pi.dev) and `PI_TELEMETRY=0` (no
install or update telemetry, and no provider attribution headers, as pi's `docs/environment-variables.md` describes). The gate and
every other command get none of these.

Each pi call's agent directory also holds `settings.json` with `"defaultProjectTrust": "never"`. pi reads that setting from the agent
directory only, and with `never` it skips a repo's `.pi/` resources (extensions, prompts, settings) without asking, as pi's
`docs/security.md` describes. That is not a complete boundary: pi reads the repo's project `sessionDir` before it resolves trust
(`docs/security.md`, "Project trust is not a complete startup boundary"), and the engine does not pin pi's session directory. pi still loads `AGENTS.md` and `CLAUDE.md` from the working directory whatever the trust setting. The
build and review jobs restore the default branch's copies of those files before the agent runs (R15), so the instructions an agent
reads are the default branch's.

## pi's other providers: five doors, UNMEASURED

`pi` and `omp` may name five more doors, one per provider, each with its one secret (`engine/doors.json`). A call on one of them gets that door's secret and no other. No shipped preset names them, and the stranger's run (`factory-untrusted`) is not given them.

| Door | Secret | Workers | Status |
|---|---|---|---|
| `cerebras` | `CEREBRAS_API_KEY` | pi, omp | **UNMEASURED**: no run has called this door |
| `nvidia` | `NVIDIA_API_KEY` (NVIDIA's NIM) | pi, omp | **UNMEASURED**: no run has called this door |
| `mistral` | `MISTRAL_API_KEY` | pi, omp | **UNMEASURED**: no run has called this door |
| `together` | `TOGETHER_API_KEY` | pi, omp | **UNMEASURED**: no run has called this door |
| `deepseek` | `DEEPSEEK_API_KEY` | pi, omp | **UNMEASURED**: no run has called this door |

How the names were read: pi 1.1.0, the version `engine/setup/pins.json` pins, on a local machine on 2026-12-01. `pi auth check --provider <name> --no-refresh --json` with the variable set to a placeholder reports `ready` for each name and its own variable (without that variable it reports `credentials_not_configured`), and an unknown name reports `provider_not_found`. Whether that check contacts a provider is not measured here. It confirms the names pi reads, not that a call through them works. `pi --help` in this version lists these five names under its Environment Variables section.

Not known: whether a call through any of these doors runs, which models each provider serves, and whether any of them has a free tier or what it does with the prompts it is sent. The docs do not state any of these, and the terms of each provider are not read here: **UNMEASURED**.

## Agents and models without a pin: how to measure one

An agent runs only with a measured install: a pin in `engine/setup/pins.json`, and a headless call (`engine/route.py`
`HEADLESS`) that the CLI's own `--help` names. Each agent below is UNMEASURED and fails closed: a preset that
names it fails setup with a warning that names the workflow, and no model is called. `claude`, `pi` and `omp` are the
pinned agents; the rest are listed here.

To measure an agent: run the `agent-install-probe` workflow with its name (the table below), copy the `pins.json entry:`
block it prints into `workers` in `engine/setup/pins.json`, and delete that agent's line under `unavailable`. The workflow
holds no secret, sends no key and makes no model call; it downloads the release from its declared source, checks its
sha256 and its checksum file, runs the CLI's `--version`, `--help` and the no-key smoke of `spikes/headless_probe.sh`.
A model is measured with `spikes/kaggle_probe.py`, one Kaggle session each (the model rows below).

What a pasted pin is enough for: it installs the agent and routes it as a builder, with no other code change. A review-tier
entry needs one more thing, a provider-error classifier in `engine/reviewjob.py` (`_check_agent_error`, and the set
`REVIEW_ERROR_WORKERS` in `engine/route.py`). Only claude, pi and omp have one, so a preset that puts a pinned phi or pi-go in
the review tier is refused at load, because the engine has no provider-error classifier for it. The headless call of a pinned agent is the one
declared in `route.HEADLESS`; for codex and grok that call is UNVERIFIED until the probe checks it against a real `--help`.

| Agent | Model | Status | Command | Expected output |
|---|---|---|---|---|
| `codex` | none: its install and `--help` only, no model call | UNMEASURED: no pin. Its release source is UNVERIFIED (not in the agent-bench notes) | `gh workflow run agent-install-probe.yml -f agent=codex` | `refused:` naming `declared.codex.source` until the owner sets it; then the version, the flags its `--help` names, the smoke lines and a `pins.json entry:` block |
| `grok` | none: its install and `--help` only, no model call | UNMEASURED: no pin. Its release source is UNVERIFIED (not in the agent-bench notes) | `gh workflow run agent-install-probe.yml -f agent=grok` | the same as codex, once the source is declared |
| `phi` | none: its install and `--help` only, no model call | UNMEASURED: no pin. Source `pulseaiclub/phi` (the agent-bench notes, 2026-11-14, not re-read); the asset name is not declared | `gh workflow run agent-install-probe.yml -f agent=phi` | first run: `failed: declared.phi.asset is not set` with the release's asset names; once the pattern is set, the `pins.json entry:` block |
| `pi-go` | none: its install and `--help` only, no model call | UNMEASURED: no pin. Source `dimetron/pi-go` (the agent-bench notes, 2026-11-14, not re-read); the asset name is not declared | `gh workflow run agent-install-probe.yml -f agent=pi-go` | the same as phi |

| Model (probe candidate) | Status | Command | Expected output |
|---|---|---|---|
| `bonsai-2-27b` (P1) | UNMEASURED: no complete result in `kaggle/catalog.json` `probes` | `python3 spikes/kaggle_probe_kernel.py P1 --out kernel-P1 --user NAME`, then `kaggle kernels push -p kernel-P1` | the folder is written (exit 0), or refused with nothing written (exit 2); the kernel prints the result between the markers; `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit |
| `gemma-4-26b-a4b-ud-iq4-xs` (P2) | UNMEASURED: no complete result in `kaggle/catalog.json` `probes` | `python3 spikes/kaggle_probe_kernel.py P2 --out kernel-P2 --user NAME`, then `kaggle kernels push -p kernel-P2` | the folder is written (exit 0), or refused with nothing written (exit 2); the kernel prints the result between the markers; `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit |
| `mellum-2.1-12b-a2.5b-thinking-q4km` (P3) | UNMEASURED: no complete result in `kaggle/catalog.json` `probes` | `python3 spikes/kaggle_probe_kernel.py P3 --out kernel-P3 --user NAME`, then `kaggle kernels push -p kernel-P3` | the folder is written (exit 0), or refused with nothing written (exit 2); the kernel prints the result between the markers; `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit |
| `lfm2.5-24b-a2b-q4-0` (P4) | UNMEASURED: no complete result in `kaggle/catalog.json` `probes` | `python3 spikes/kaggle_probe_kernel.py P4 --out kernel-P4 --user NAME`, then `kaggle kernels push -p kernel-P4` | the folder is written (exit 0), or refused with nothing written (exit 2); the kernel prints the result between the markers; `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit |
| `laguna-xs-2.1-q4km` (P5) | UNMEASURED: no complete result in `kaggle/catalog.json` `probes` | `python3 spikes/kaggle_probe_kernel.py P5 --out kernel-P5 --user NAME`, then `kaggle kernels push -p kernel-P5` | the folder is written (exit 0), or refused with nothing written (exit 2); the kernel prints the result between the markers; `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit |
| `qwen3.8-27b-ud-iq4-xs` (P6) | UNMEASURED: no complete result in `kaggle/catalog.json` `probes` | `python3 spikes/kaggle_probe_kernel.py P6 --out kernel-P6 --user NAME`, then `kaggle kernels push -p kernel-P6` | the folder is written (exit 0), or refused with nothing written (exit 2); the kernel prints the result between the markers; `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit |

The agent rows measure the install and the flags; they make no model call, so a headless call that answers is still
UNMEASURED until a job runs it with a key (`piv preset check`). A declared flag that the CLI's `--help` does not name is
refused by the probe before any pin is printed.

## Kaggle serving (inference only)

The owner's L1 build (run 46567233104, reported by the owner, not in the Live record) failed at the serve build's UI step: the web UI bundle, which the build fetched unpinned. The fix is not run live.

### One Kaggle account per repo or client

A repo runs on the Kaggle account whose name and key are its `KAGGLE_USERNAME` and `KAGGLE_KEY` secrets, and on the endpoint its `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` secrets name. A repo has one account or none. A repo may hold up to three accounts in pool slots (Pooling accounts below); the pool is built and tested with fakes only, and has not run live.

What works today:

- **One account for every repo (the default, and the only path promised to work without extra setup).** Set `KAGGLE_USERNAME`, `KAGGLE_KEY`, `NGROK_AUTHTOKEN` and `PIVOTAL_KAGGLE_URL` in your environment, run `piv init` on each repo and `piv kaggle setup` once. `setup` and `rotate` with no repo named act on every repo of yours with the pivotal topic that has no account mark (below), which is the default account.
- **A named account for each run (`--account NAME`).** `NAME` must be your `KAGGLE_USERNAME`: a run with another name is refused before any call, and so is a name that starts with `KGAT_` (a Kaggle API token). `piv kaggle setup --account NAME` and `rotate --account NAME` set that account's `KAGGLE_USERNAME` and `KAGGLE_KEY` on each repo they set, with the endpoint pair, and mark the repo with the repo variable `PIVOTAL_KAGGLE_ACCOUNT`. The variable holds the account names in slot order (one name here, up to three in the pool below), and nothing else: the names are your Kaggle usernames, which are public profile names, and never a key. An unmarked repo is the default account. A run covers the repos that hold its account. With `--owner` (or no repo named) it covers nothing else: the other repos are skipped and each is named on its own line, and nothing is written to them. A repo named on the command line is also covered when it has no mark yet, and the run marks it. A repo that holds accounts already is covered when `--account` is one of them; otherwise the account is added after the ones it holds, when it has room, and the run is refused, with nothing written, when the list is full, when the run is the default account, or when the variable is not a list of names. A repo set up before the mark existed has no mark: until you mark it, an owner-wide run for the default account still covers it, so an owner with two accounts marks each repo of the second account by naming it. A repo that is not yours gets none of the account's `KAGGLE_USERNAME` and `KAGGLE_KEY`, even with `--allow-shared-kaggle`.
- **One account per repo.** Run each account's steps with that account's values in the environment: `piv init OWNER/REPO` sets `KAGGLE_USERNAME` and `KAGGLE_KEY` on that repo, and the endpoint pair `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` when they are in the environment (repos you own, or owners named with `--mine`). A repo already marked with an account (`PIVOTAL_KAGGLE_ACCOUNT`) keeps its Kaggle names: init writes none of them, for any slot, whatever the environment holds, and prints one line that names the mark. Change that account's secrets with `piv kaggle setup` or `rotate --account NAME`. Then `piv kaggle setup --repo OWNER/REPO` creates that account's private dataset and sets the endpoint pair on that repo only (and skips it on a repo you do not own, as below). `piv kaggle rotate --repo OWNER/REPO --only` replaces that account's key and that repo's pair and changes no other repo's secrets.
- **A repo you do not own.** `piv init`, `setup` and `rotate` skip the Kaggle keys and the endpoint pair there, and say so, unless `--allow-personal-keys` or `--allow-shared-kaggle` is given (docs/SECURITY.md, Secrets). An account's own login and key are personal, so `--allow-shared-kaggle` does not cover them.

The pool (up to three accounts behind one repo) is described in Pooling accounts below.

```bash
# one run per account: that account's values in the environment, then the repo it belongs to
piv kaggle setup --repo OWNER/REPO
piv kaggle rotate --repo OWNER/REPO --only
```

`piv doctor OWNER/REPO` prints a `Kaggle account:` line. It says the repo has its own account when `KAGGLE_USERNAME` and `KAGGLE_KEY` are both set, and that it has none when neither is set (and whether the endpoint is set). It shows presence only: GitHub returns no secret's value, so doctor cannot say which account a repo has, and it never prints the key. Its kernel line checks the `pivotal-serve` kernel of the `KAGGLE_USERNAME` account in your environment, and only for a repo that holds `KAGGLE_USERNAME` itself (a repo without it gets an `[unknown]` kernel line). It names the account only as `KAGGLE_USERNAME`, never by its value. Doctor checks the first slot only.

Limits, which the code does not prevent:

- Nothing checks that a repo's endpoint pair came from the account its `KAGGLE_USERNAME` names. The environment of the run chooses both, so run each account's `setup` and `rotate` with that account's values.
- A run writes the account mark together with that account's login and key, and refuses a `--account` that is not the run's `KAGGLE_USERNAME`. Nothing re-checks the mark later, so a login changed by hand on the repo is not noticed.
- `rotate --repo ... --only` names only the repos it was given: it reads no topic listing, so it cannot say which other repos hold the old key, and it says the repos it did not name were not changed. `--owner` cannot be combined with a named repo, for `setup` or `rotate`.

### Two models on one session (duo: code only, nothing measured)

The notebook can serve two models, one per T4, from one Kaggle session. That path is code and tests only. **No duo is measured**, so nothing renders one and no preset can name one. `kaggle/render.py --duo <id>` renders a duo only from a catalog `duo` record whose status is `measured`, and refuses the rest, including `unmeasured` and `partial`.

When a duo is rendered:

- Two `llama-server` processes run, each with `CUDA_VISIBLE_DEVICES` set to its own GPU (0 and 1), on `127.0.0.1` ports 8081 and 8082.
- The ngrok domain reaches a proxy on port 8080 that checks the endpoint key itself, in constant time, before any backend sees a request. It keeps the keyless `GET /health`, answers `GET /v1/models` only while both models are healthy, and forwards `POST /v1/chat/completions` to the backend that the request's `model` field names. An unknown or absent model is a 404 with a fixed message.
- The 20-minute idle exit and the 11-hour hard exit cover both servers, and both are stopped on either exit. `models-up` needs no change: it reads the proxy's `/v1/models`, so its session is up only when both models answer.

Not measured: whether one model's serve configuration fits one T4 (the catalog's flags were measured across both), the keyless routes of the proxy through ngrok (the check below, at the first live run), and the speed of two models served at once. The owner's first duo probe (L5b) is what would measure them.

### Pooling accounts

A repo may hold up to three Kaggle accounts, in slot order. models-up tries them in that order and moves to the next account only when a slot's push is refused as quota, or the slot is refused for its own configuration. It never guesses, and it never predicts quota: Kaggle's CLI shows no quota number Pivotal can read, so the only signal is a refused push.

**Built and tested with fakes only.** The fall-through, the refusals and the endpoint pair of the chosen slot are covered by `test/test_modelsup.py` (PoolTest) with a fake kaggle and fake endpoints, and by `test/test_kaggle.py` (AccountMarkerTest) for the setup side. No run on Kaggle has used a second account.

The layout. GitHub reads a secret only by a name a workflow writes down, so the slots have fixed names:

| Slot | Its place in `PIVOTAL_KAGGLE_ACCOUNT` | Secrets |
|---|---|---|
| 1 | the first name (or the only one) | `KAGGLE_USERNAME`, `KAGGLE_KEY`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_KEY` |
| 2 | the second name | the same four with `_2`: `KAGGLE_USERNAME_2`, `KAGGLE_KEY_2`, `PIVOTAL_KAGGLE_URL_2`, `PIVOTAL_KAGGLE_KEY_2` |
| 3 | the third name | the same four with `_3` |

The rules, which the code applies:

- **The list.** `PIVOTAL_KAGGLE_ACCOUNT` is up to three account names, comma-separated, in slot order, for example `ada,bob`. A value that is not such a list, or that names an account twice, refuses the account list: models-up writes `kaggle_why=accounts_refused` with no slot, nothing is contacted, and the Kaggle entries are skipped. So does a declared slot whose secrets are malformed (a bad `PIVOTAL_KAGGLE_URL_n` or `KAGGLE_KEY_n`): every declared slot is read before the first is tried. With no list, the default account's malformed secret is still a configuration error with a non-zero exit, as it was.
- **A slot refused for its configuration is never used.** Its `KAGGLE_USERNAME` is not the name the list gives its slot, or its `KAGGLE_KEY` is empty. The refusal is decided before the slot's endpoint is asked, so a live session on that endpoint is neither chosen nor reused, and nothing is pushed to the slot's account. Only the declared name is ever printed, never a login or a key. When no slot answers and the first slot is the refused one, `kaggle_why` is `slot_refused` (unless a quota was seen), so the build and review jobs skip the Kaggle entries and never read the endpoint pair factory.yml hands them, which is slot 1's.
- **Fall-through.** A refused push read as quota (the same word as with one account) moves to the next slot, once: no slot is pushed to twice. A slot refused for its configuration moves on too, and is never used. Any other reason ends the job at that slot, as with one account: a queued or failed kernel, a rejected key, an odd endpoint. When every slot falls through, the reason is `quota` if any slot's push was refused as quota, and the build and review jobs skip the Kaggle entries as they do with one account.
- **The answering slot.** `kaggle_slot` names the slot that answered (1 to 3), or is empty. The build and review jobs take that slot's endpoint pair. With no list, or one name, slot 1 is the only slot and no output changes.
- **Untrusted runs** get slot 1's endpoint pair only (F2b), so an untrusted run reuses slot 1's live session and no other.
- **Setup.** `piv kaggle setup --account NAME --repo OWNER/REPO` on a repo that has room adds `NAME` after its accounts and writes that account's slot. `rotate --account NAME` changes that account's key on each repo that holds it. An owner-wide run only touches the repos that already hold the account: a new account joins a repo by a named run.
- **Your caller.** The slots' secrets are in `templates/caller.yml`, so a repo picks them up on its next `piv upgrade`.

Limits:

- **The names are Kaggle usernames.** A slot's account name must be the username of its `KAGGLE_USERNAME`, so the list holds your Kaggle usernames (public profile names, never keys).
- **Each account is its own account.** Each has its own `pivotal-serve-secrets` dataset and its own `pivotal-serve` kernel, so each needs its own `piv kaggle setup`.
- **Doctor checks the first slot only,** and it names the first account only by `KAGGLE_USERNAME`.
- **Quota is not balanced.** A pool spreads the work over accounts only when a push is refused; it does not avoid a refusal, and an account that is out of quota stays out until its reset.

The pool has not run live, so a repo that needs one account is the tested path: layer 2 or 3 above when several accounts are needed. The steps, in order:

1. **One account for every repo** (the default). Repos carry no mark. Nothing here is needed beyond `piv kaggle setup` once.
2. **One account per repo.** Each repo has its own account's secrets and endpoint pair. For the first repo of an account, with that account's values in the environment: `piv kaggle setup --repo OWNER/REPO --account NAME`. The repo is then marked `NAME`.
3. **A shared account.** Several repos on one account share one dataset, one kernel and one GPU quota, and one key: a new key goes to all of them at once. So a repo joins an account only in a rotation that names every repo of the account, the new one included: `piv kaggle rotate --account NAME --only OWNER/REPO ...`. A repo left out keeps the old key and stops working. After that, `piv kaggle rotate --owner OWNER --account NAME` covers the marked repos. A run with no `--account` is the default account, and `--owner` alone does claim the unmarked repos: it writes the endpoint pair to each one it finds, names each on its own line as `was unmarked, written for the default account`, and marks none. An unmarked repo that belongs to a second account therefore gets the default account's pair until you mark it by naming it.

### kaggle CLI (measured local)

| Command | Measured |
|---|---|
| `kaggle --version` | `Kaggle CLI 2.2.4` (the CLI also printed an outdated-version warning: 2.2.5 is available) |
| `kaggle kernels push -p <folder> [--accelerator ACC] [-t TIMEOUT]` | flags read from `--help` |
| `kaggle kernels status <owner>/<kernel>` | argument read from `--help` |
| bad args | exit 2 with usage text |

### Candidates, time to healthy and tok/s

**Two configurations are behind these figures, and neither is measured for the speed of what the endpoint serves.** The time to healthy figures were taken with sysop's 2 slots of 32768 config (`SERVE_SLOTS` 2, `SERVE_CTX` 32768), for all three models. The tok/s figures were taken with sysop's 8 slots of 4096 throughput benchmark config, which refused any request over 4096 tokens (`exceed_context_size_error`). That batch config is not the one the endpoint serves. pi's own system prompt was measured at about 1600 tokens live on 2026-11-11, from pi's own request, before the task and the files it reads. The endpoint serves 2 slots of 32768 for `qwen3.6-35b-a3b`, the config sysop's time to healthy was taken with and the context its agent jobs ran on that model with the same flags. It serves 2 slots of 16384 for `qwen3.8-27b` and `gemma-4-26b-a4b`: a conservative pick: sysop served both at 2 slots of 32768, and the 2 x 16384 config has no run of its own. **The tok/s of the served configuration is UNMEASURED: no tok/s has been taken with 2 x 32768 or 2 x 16384 in this repo, and the live run of 2026-11-12 showed that 2 x 32768 fits both T4s (run 43279525237), with the tok/s of that session unmeasured.**

Time to healthy was measured on 2026-11-01 with sysop's serve module (`sysop.py serve up <model>`, one model across both T4s, kernel `aa0008/sysop-serve`), once per model, with sysop's 2 slots of 32768 config for all three. `ready_s` is the time `serve up` took to get a healthy endpoint. **tok/s was not measured on 2026-11-01.** It is the figure in sysop's reference `scripts/kaggle/models.json`, which dates it to 2026-10-06 (A and B: "sysop batch 2026-10-06", 8 parallel, 48x256 tokens of code; C: "spike 2, 2026-10-06", 8 parallel, 64x256 tokens). It is not a measurement by `spikes/kaggle_probe.py`: the probe needs the endpoint key in an environment variable, and no key could be had without reading a credential file, which this task forbids. So `tok_s` stays null in `kaggle/catalog.json` and the figure sits in `tok_s_sysop`. Context and VRAM are not reported by `serve up`/`serve list`, so they are UNMEASURED.

| Cand. | Model (catalog id) | Quant | Time to healthy (2 x 32768 config) | tok/s (8 x 4096 batch config, sysop models.json, 2026-10-06, not the probe) | Context, VRAM |
|---|---|---|---|---|---|
| A | `unsloth/Qwen3.6-35B-A3B-GGUF` (`qwen3.6-35b-a3b`, MoE) | UD-Q4_K_M | 221 s | 111.1 | UNMEASURED |
| B | `unsloth/Qwen3.8-27B-GGUF` (`qwen3.8-27b`, dense) | UD-Q4_K_M | 169 s | 26.5 | UNMEASURED |
| C | `google/gemma-4-26B-A4B-it-qat-q4_0-gguf` (`gemma-4-26b-a4b`, MoE) | q4_0 QAT | 138 s | 133.7 | UNMEASURED |
| S | two small models, one per T4 | | UNMEASURED | UNMEASURED | not tested: sysop serve has no two-process mode |

Candidate A (`qwen3.6-35b-a3b`) served the live build of run 43279525237 (2026-11-12) with the 2 x 32768 config; the tok/s of that session was not measured.

The "111-134 tok/s" is sysop's figure (A 111.1, C 133.7) from 2026-10-06; it is recorded with that provenance (`tok_s_source`, `tok_s_measured_on` in the catalog; `measured_on` dates time to healthy only), and is still not a `kaggle_probe.py` result. One run each: the times vary with Kaggle's queue and model download, so treat them as one sample.

GPU quota for a Pivotal run: UNMEASURED. sysop's serve printed its own quota on 2026-11-01; that is not a Live-record run.

### How the probe takes the numbers

`spikes/kaggle_probe.py` has two modes. The default times an endpoint that is already served: it polls `GET /v1/models` for time to healthy, then times one `POST /v1/chat/completions`; tok/s is the reported completion tokens over the whole request time. The key comes from the named env var and is never printed. That mode has measured nothing in this repo: no key could be had without reading a credential file.

The `probe` subcommand measures one probe candidate (`probe_candidates` in `kaggle/catalog.json`) in one Kaggle session. It starts llama-server on 127.0.0.1 with a key it makes itself (in a 0600 file, never in argv, output or the result) and writes **one** JSON result:

- time to healthy, and the largest per-slot context that starts: the ladder 65536, 32768, 16384, 8192 is tried largest first, and each attempt is a full model load;
- VRAM per GPU, the peak of `nvidia-smi` samples while the probe runs (no `nvidia-smi` fails the probe, it is not read as zero);
- tok/s at 1, 2 and 4 concurrent requests, over the wall time of each batch;
- prompt-processing tok/s at prompts of about 8192 and 32768 tokens;
- one `read_file` tool call, judged for its name and its arguments;
- the engine's verdict format: `engine/review.py` `parse`, with the engine's own brief, on a seeded one-line patch;
- the README typo fixed by one `edit` tool call.

The tool and build tests send the chat-with-tools request shape of the `openai-completions` provider that pi uses (see "pi and the Kaggle door"). They approximate a pi build; they are not pi.

Exit codes: **0** complete. **1** a measurement failed: the result is still written, and `failed_step` names the step. **2** refused before any server started (llama-server is not the pinned build, the GGUF is not the catalog's file or size, the run id is malformed): nothing is written.

**The pinned engine.** The probe pins llama.cpp release **b11960** (commit `8642541b…`). That is the commit the serve notebook has always used; its pin said `v0.8.0`, which is a version bump commit, and the tag is now the release. The probe refuses any `llama-server --version` that does not name that build and commit. b11960 is 404 builds after b11556, the minimum the Ternary-Bonsai `Q2_0` card gives. On 2026-11-24 the sha256 in `kaggle/pins.json` matched the bytes of that commit's archive. The architectures the candidates need (`lfm2`, `laguna`, `mellum`, `gemma4`, `qwen3`, `qwen35`) and the `Q2_0` type are in that source. None of this has run on Kaggle.

**The candidates**, in probe order. Sizes are the Hugging Face tree API's, read 2026-11-24. Each stays unmeasured until a complete result with a Kaggle run id is in `probes`.

| Probe | Model (vendor of the base model) | File | Size | Shape |
|---|---|---|---|---|
| P1 | Ternary-Bonsai-2-27B, `Q2_0` (alibaba: a derivative of Qwen3.8) | `Ternary-Bonsai-2-27B-Q2_0.gguf` | 7.63 GB | single |
| P2 | gemma-4-26B-A4B, `UD-IQ4_XS` (google) | `gemma-4-26B-A4B-it-UD-IQ4_XS.gguf` | 13.60 GB | single |
| P3 | Mellum2.1-12B-A2.5B-Thinking, `Q4_K_M` (jetbrains) | `Mellum2.1-12B-A2.5B-Thinking-Q4_K_M.gguf` | 8.07 GB | single |
| P4 | LFM2.5-24B-A2B, `Q4_0` (liquid) | `LFM2.5-24B-A2B-Q4_0.gguf` | 13.58 GB | single |
| P5 | Laguna-XS-2.1, `Q4_K_M` (poolside) | `Laguna-XS-2.1-Q4_K_M.gguf` | 20.27 GB | split |
| P6 | Qwen3.8-27B, `UD-IQ4_XS` (alibaba, for comparison) | `Qwen3.8-27B-UD-IQ4_XS.gguf` | 14.35 GB | split |

**The owner's run (L5): one push per candidate.** The owner's estimate of one GPU-hour per candidate is UNMEASURED.

1. Set the candidate's revision in `kaggle/pins.json` (`model_revisions`). Take it from the Hugging Face page on the day: `https://huggingface.co/api/models/<owner>/<repo>` gives the commit of `main` as `"sha"`, 40 characters, and that is the value. Check the file's size against the catalog's `bytes`. A null revision refuses the generator and the kernel before anything is downloaded.
2. Write the kernel folder: `python3 spikes/kaggle_probe_kernel.py P1 --out kernel-P1 --user NAME` (or set `KAGGLE_USERNAME` and leave out `--user`). It is offline: nothing is pushed.
3. Push it: `kaggle kernels push -p kernel-P1`. The kernel checks the llama.cpp archive's sha256, builds llama-server with CUDA, downloads the GGUF with no token, runs `kaggle_probe.py probe` on it from the probe source it carries, prints the result between the markers `=== PIVOTAL PROBE RESULT BEGIN ===` and `END`, and keeps `result.json` as its output.
4. Copy the JSON between the markers into `result.json`, and run `python3 spikes/kaggle_probe_kernel.py apply result.json`. It validates the result and prints, never writes, the edit to `kaggle/catalog.json`: the candidate becomes `measured` under the result's run id, and the result is appended to `probes`. A failed result, one that does not validate, one from another llama.cpp commit, and a candidate already measured are refused.

The run id in the kernel folder is `pk-<candidate>-<UTC time>-<random>`. It names this push, not Kaggle's run number, which the kernel cannot read; the result carries it, and the catalog records it as `kaggle_run_id`. The kernel's cmake configure passes every `-D` flag the serve notebook's configure passes (a test holds the kernel to the template), plus `-DLLAMA_BUILD_NUMBER` and `-DLLAMA_BUILD_COMMIT`, which an archive build needs for the probe's version check. The serve notebook runs a pinned prebuilt llama-server instead when its engine dataset holds one.

The probe serves and measures inference only: it runs no agent, no git and no test command, and its server is stopped and its process exits when it is done. **UNMEASURED:** whether the pinned llama-server takes the flags the probe passes on Kaggle (`--api-key-file`, `--metrics`, `--jinja`, `-ctk` and `-ctv` `q8_0`, and `-c` for each rung of the ladder); how long a 32768-token prefill takes on a T4; and whether a 65536-token slot starts for any candidate. Also UNMEASURED: whether `kaggle kernels push` takes the machine shape `NvidiaTeslaT4x2` (`MACHINE_SHAPE` in `spikes/kaggle_probe_kernel.py`, not measured); whether the kernel's build, the download and the probe fit Kaggle's disk for the 20 GB P5 file; and whether `llama-server --version` names the build and commit the probe reads for a build made with those two flags.

**The duo (L5b): one push for a pair.** A pair of models, one per T4, is probed in one session. Set both revisions as above, then `python3 spikes/kaggle_probe_kernel.py P1+P2 --out kernel-P1-P2 --user NAME` writes one folder (offline), and `kaggle kernels push -p kernel-P1-P2` runs it. The kernel builds llama-server once, downloads both GGUFs at their own revisions, and measures each model as a single on its own T4 (`CUDA_VISIBLE_DEVICES` 0 and 1, each with its own context ladder). Then both answer at once through one proxy on 127.0.0.1, which must refuse a request without the key and one for a model it does not serve. The proxy and both backends use **one shared key**, never printed and never in argv: the one key file is given to both llama-servers, and the proxy forwards the client's key to the backend, as the serve notebook does. Each backend starts with `--alias` set to its model_id, and every concurrent reply must name its member's model in `model`; a reply from the other backend fails the duo at the step `routing`. `apply result.json` prints the edit that marks P1 and P2 `measured` under the duo's run id and appends the one duo result to `probes`. A duo is complete only when both members are complete and the concurrent and proxy checks pass; a failed duo measures neither member. The same probe runs locally: `python3 spikes/kaggle_probe.py probe --duo P1,P2 --gguf <P1 file> --gguf <P2 file> --llama-server <binary> --run-id <id> --out <result.json>`, which refuses before any server starts, as the single probe does. **Not yet known** until the live run: whether each model fits its T4 with the single-GPU flags, the concurrent tok/s, and the reply shape of `model` (**UNMEASURED** until the first live duo run). `apply` does not write the render's `duo` record, so the render still refuses a duo (section 4.2 of docs/MODELS.md).

### Second concurrent GPU session

**Answered (measured 2026-11-01): a second concurrent GPU kernel is accepted.** While `aa0008/sysop-serve` (serving `gemma-4-26b-a4b`) was `RUNNING`, a second private script kernel `aa0008/spike-second-session` was pushed with `kaggle kernels push -p <dir> -t 120 --accelerator NvidiaTeslaT4`:
1. The push was accepted, exit 0: `Kernel version 1 successfully pushed.`
2. No refusal text was seen.
3. `kaggle kernels status` showed `KernelWorkerStatus.RUNNING` for both kernels at the same time; the second later reached `KernelWorkerStatus.COMPLETE` while the serve kernel was still `RUNNING`.

Limits of this test: the second kernel only slept 60 s and did not check that it was given a GPU (no `nvidia-smi`), so "accepted and ran" is shown, "both held a GPU" is not. It did not test a second model server, or what happens over a longer run or with a higher count. The test kernel was deleted afterwards. The "one fixed kernel per account" rule is therefore a design choice, not a Kaggle limit, as far as one concurrent pair shows.

### Prebuilt llama-server (pinned)

A cold build of `llama-server` took about 29 minutes in a measurement the notebook's code records (no run id recorded: UNMEASURED). Its limit is 3600 seconds. A session that starts from a prebuilt one is up in minutes: UNMEASURED, not run live. The prebuilt file is an optional, pinned input: two repo variables, both or neither.

| Repo variable | Value |
|---|---|
| `PIVOTAL_KAGGLE_ENGINE_DATASET` | `owner/name` of the Kaggle dataset that holds the file, letters, digits, `_` and `-` in each part, one slash |
| `PIVOTAL_KAGGLE_ENGINE_SHA256` | the sha256 of that file, 64 hex digits |

What each run does with them:

- **models-up** attaches the dataset beside `<you>/pivotal-serve-secrets`. Only one of the two set, a malformed value, or the secrets dataset itself, refuses the job before anything is contacted or written: the job fails with `refused:` and the Kaggle entries are skipped, as for a malformed account list.
- **The notebook** searches only that dataset's own mount for a file named `llama-server`: `/kaggle/input/datasets/<owner>/<name>/` in this layout, or `/kaggle/input/<name>/` in the older one. A candidate counts only if it is a regular file whose real path, with every link followed, is inside that mount: a directory link that leads out of it (to the secrets dataset, say) is not searched. The notebook copies each candidate, hashes the copy, and runs only a copy whose hash is the pin. A missing file, a wrong hash, a symlink or a directory of that name, a link out of the mount, and a dataset that is not attached each fall back to the build from the pinned archive, with a line `fell_back: <reason>: building llama-server from the pinned archive`. The build keeps its own pin (`kaggle/pins.json`).
- **The secrets dataset is no longer searched for a binary.** A `llama-server` in `<you>/pivotal-serve-secrets` is ignored, with or without the hash. Earlier versions of this page said to put a harvested engine there; that path is removed.
- **Both variables unset** builds from the pinned archive, as before.
- The notebook prints which engine it used: `engine: prebuilt llama-server from <owner>/<name>, sha256 <hex>`, or `engine: built from the pinned archive`.

The variables are not secrets: anyone who can read the repo can read them, so put only the dataset name and its hash in them.

**Get the pin for a file you already have** (run in an empty folder, `<dir>`; the owner's file is `aa0008/sysop-llama-cuda`, for example):

```sh
kaggle datasets download <owner/name> -f llama-server -p <dir> --unzip && sha256sum <dir>/llama-server
```

Then set both variables on the repo (the first line is the dataset, the second the 64 digits `sha256sum` printed):

```sh
gh variable set PIVOTAL_KAGGLE_ENGINE_DATASET --repo <you>/<repo> --body <owner/name>
gh variable set PIVOTAL_KAGGLE_ENGINE_SHA256 --repo <you>/<repo> --body <sha256>
```

**Build it once and upload it** (when you have no prebuilt file):

1. Leave both variables unset and let a models-up session run. It builds `llama-server` from the pinned archive and copies the binary to the kernel's output, `/kaggle/working/llama-server` (the notebook prints `saved engine to output`). Let the session end: idle after 20 minutes, or at 11 hours.
2. When `kaggle kernels status <you>/pivotal-serve` reads complete, harvest the output into an empty folder: `kaggle kernels output <you>/pivotal-serve -p <dir>`. Check that `<dir>/llama-server` exists. The copy is best effort, so a session that ended early may have none.
3. Make the folder a private dataset: `kaggle datasets init -p <dir>` writes `dataset-metadata.json`; set its `id` to `<you>/<name>` and its `title`, then `kaggle datasets create -p <dir>` (private unless `-u` is given). Keep the folder to the one file.
4. Pin it with the recipe above and set the two variables. The next session attaches the dataset and checks the hash.

Limits, none of them run live: an account that is not the dataset's owner must be able to read the dataset, or its push is refused (`push_failed`); the kernel's output is available only after the kernel ends; and the hash is of the file as the dataset holds it, so re-uploading a different build means setting the new pin.

### Keeping the kernel up ahead of a session (kaggle-keep-warm)

`.github/workflows/kaggle-keep-warm.yml` starts or keeps the `pivotal-serve` kernel up with no build. It runs only on a dispatch, with the model as its required input:

```bash
gh workflow run kaggle-keep-warm.yml -f model=qwen3.6-35b-a3b
```

Give it the model the work session's preset routes: the `kaggle.model` of the preset in `presets/*.json` (`free-kaggle` and `kaggle-haiku` route `qwen3.6-35b-a3b`). An experimental preset's model is warmed with `-f experimental=true` (**UNMEASURED:** no dispatch has run). It runs the models-up rule (engine/modelsup.py) with the same secrets and variables. With no `PIVOTAL_KAGGLE_ACCOUNT` it warms slot 1. With one, it tries the declared slots in order and moves on only for a fall-through reason (`FALL_THROUGH` in engine/modelsup.py: `quota`, `slot_refused`, `no_credentials`, `no_endpoint`); any other reason ends the run at that slot. The first slot that answers is warmed. It runs on a GitHub-hosted runner (`ubuntu-24.04`).

The job's token is read-only (`contents: read`). The checkout step takes it as its default `token` input (the pinned `actions/checkout` v7.0.1 declares that default), and `persist-credentials: false` keeps it out of git config. No other step names a GitHub token.

The guard step refuses a dispatch from any branch but the default one, before any secret is in reach. That guard is a line in each branch's copy of the workflow file. It stops a naive dispatch, and it is not a boundary: a user with write access can push a branch whose copy of the file lacks the guard and dispatch that branch, and that run would hold the Kaggle key (**UNMEASURED:** no run of this workflow has been dispatched from another branch). The job declares no `environment:`, so it names no GitHub Environment whose rules could limit these secrets to the default branch (**UNMEASURED:** no run has been dispatched, and no test reads the repository's settings).

The Kaggle key is in the one step that runs modelsup. The checkout names no `ref:`, so it takes the commit the run was dispatched from (**UNMEASURED:** the `actions/checkout` default, not run here): the default branch, if the guard holds. No agent runs in the job.

What a run does, in models-up's words:

- A session answers: it is reused and nothing is pushed (`live`). The run is green.
- The kernel is idle and nothing answers: the notebook is pushed once and the run waits up to 12 minutes (`WAIT_SECONDS`). The run is green with `started` when this run's push answers within that wait, or with `waited` when another run started the kernel between the two looks and it answers.
- The kernel is queued or running: nothing is pushed, and the run waits as models-up does. It is green with `waited` if the endpoint answers in that wait.
- Any other reason ends the run red, with models-up's `kaggle_why` word in the log, for example `rejected_key`, `failed`, or `queued` when the wait ends. A quota refusal or a fall-through reason moves a declared-list walk to the next slot first. The run is red whenever the endpoint is not warm.

Two pushes can overlap. The check and the push are two calls (engine/modelsup.py), so a keep-warm run and a work session's models-up can both see an idle kernel in the same moment and both push. The concurrency group covers keep-warm runs only, not models-up. With fakes, `RaceTest` in test_modelsup checks one push for two runs that look one after the other, and at most one push per run when two look at once. The notebook exits at once when its ngrok domain is already bound (kaggle/serve.ipynb.tmpl, tested at test/test_notebook.py:737). **UNMEASURED:** whether a second push of a kernel that is queued or running queues, cancels the first, or is refused.

The budget is models-up's: `timeout-minutes` is 38 and the wait is 12 minutes. Neither is a repo variable, and the workflow changes neither.

Limits, none of them measured live (**UNMEASURED**):

- Whether an early start shortens a later models-up wait. The queue figure, a cold queue of about 48 minutes (docs/WALKTHROUGH.md:135), is **UNMEASURED**: no run id is recorded. This run waits 12 minutes, so it does not wait out a queue of that length; a later run may find it queued, running or complete (UNMEASURED).
- Whether a session stays up between runs. The notebook exits after 20 minutes without a request that processes tokens (`kaggle/lifecycle.py`, lines 17 and 26-28); a `GET /v1/models` does not count. Run it shortly before the session it is for.
- Which model a live session serves. A live session is reused whatever it serves: `endpoint_state` (engine/modelsup.py) checks that `/v1/models` lists a model, and does not compare its id.

### Serve notebook: what only a live session can show (models-up)

`kaggle/serve.ipynb.tmpl` ran nowhere; `test/test_notebook.py` runs its code against a fake world. These are the steps `models-up` does before the first real session, and what to do with the answers.

1. **The keyless check.** `llama-server` is exposed through ngrok directly, with `--api-key-file` and no proxy in front (the sysop reference put a proxy there that refused everything but `/health`). The single-model notebook has no proxy; a duo does (see the duo section above). Which routes `llama-server` answers without the key (`/v1/models`, `/props`, `/slots`, `/metrics`, `/v1/chat/completions`) is not known offline. Before the first real session, with the tunnel up and **no key sent**, request each of those routes through the public domain: **each of those five routes must return 401** (`/health` may answer without the key). The list of routes `llama-server` really serves must come from the pinned llama.cpp commit at the first live run (`kaggle/pins.json`); a route not in the five is not checked by anything here. Any other answer means the key does not cover that route: do not use the session, and put a refusing proxy in front.

   **Run it with the models-up job (implemented, OFF by default).** Set the repo variable `PIVOTAL_KEYLESS_CHECK` to `1` for one run. Once the session answers (reused, waited for or started), `engine/modelsup.py` requests `GET /v1/models`, `/props`, `/slots`, `/metrics` and `POST /v1/chat/completions` (an empty `{}` body) **without** an `Authorization` header and requires a 401 from each (`/health` is not requested). These five routes are all that is checked: the job does not enumerate what the server serves, so a green check says nothing about a route that is not named here. **The check is off by default, so `kaggle_ok=true` without it means only that a server answered `/v1/models` with the key and a model list; any server holding the key would pass.** A route that answers anything else, or does not answer, makes the job report `kaggle_ok=false` with `kaggle_why=keyless_open` and prints the route, so the builds skip the session. Its logic is covered by `test/test_modelsup.py` (`KeylessCheckTest`) against a local fake server; **the real answers of `llama-server` through ngrok are not known until a live run.** Unset the variable afterwards: the check costs five requests per run.

   **One session per start window (scope of the models-up acceptance).** `kaggle kernels status` is read, then `kernels push` runs: the two are not atomic and nothing outside Kaggle serialises repos (the caller's concurrency is per issue, and no lock outside Kaggle exists, so none is relied on). The serial case starts exactly one session (**UNMEASURED** live: no run has pushed the same kernel twice): a run that looks after the first push sees the kernel queued or running and waits. Two runs that look in the same moment can both push; that duplicate is bounded by the notebook's bound-domain exit (the second kernel exits when ngrok says the static domain is already online) and is tested only as that bound (`RaceTest`). **Live check needed:** does a second `kernels push` of the same kernel while one is queued or running queue, cancel the first or refuse? It is not known offline. The reason a run's Kaggle entries were skipped (`kaggle_why`) reaches the run comment and step summary as one `kaggle:` line from the fixed vocabulary of `engine/modelsup.py`. A kernel still queued when the wait ends gives `queued`, and that line names the recovery: see docs/TROUBLESHOOTING.md, "A stuck queue".
2. **The pins.** `kaggle/pins.json` holds the versions, llama.cpp commit and sha256, and model revisions that were current on 2026-11-01 (from PyPI, GitHub and Hugging Face). They are not confirmed by a live run: the first run is what confirms (or corrects) them; then set `confirmed_by_live_run`. The llama.cpp pin is a GitHub-generated tarball, whose bytes are not guaranteed to stay the same over time; a stale sha256 fails closed (the notebook refuses to build), and the fix is to re-pin. Only top-level packages are pinned (no constraints or hashes for their dependencies): the transitive risk is accepted.
3. **Flags and timings.** That the pinned llama.cpp accepts `--api-key-file`, `--metrics`, `--flash-attn on`, `-ctk/-ctv q8_0`; a build within the 3600 s limit; the ngrok SDK's text for an already-online domain (`ERR_NGROK_334`); that `close_tunnel` and the SDK print nothing past the redactor (both run inside the same capture, and need a live look).
4. **Idle.** Only a request that decodes tokens (or one running now) keeps the session up (`kaggle/lifecycle.py`, lines 26-28): a `GET /v1/models` or `/health` does not. A client that wants the session kept sends a completion.
5. **The engine.** The notebook runs a prebuilt `llama-server` only from the dataset `PIVOTAL_KAGGLE_ENGINE_DATASET` names, and only when its sha256 is `PIVOTAL_KAGGLE_ENGINE_SHA256`; anything else is a visible `fell_back:` line and the build from the pinned archive. The section "Prebuilt llama-server" above says how to build it once and pin it. **UNMEASURED:** its live behaviour is not known until a run: that a harvested `/kaggle/working/llama-server` is the file `kaggle kernels output` returns, and that the mount path is the one this page gives.
6. **A dead server.** If `llama-server` dies after `READY` the notebook exits as `error` (the kernel fails) and prints the masked log tail; it is not reported as idle.
