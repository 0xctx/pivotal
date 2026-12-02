# Models: agents, presets and Kaggle models

This guide is for an owner who wants to change the agent or the model Pivotal uses, and to test the change without reading the code. It covers the agents that run on GitHub-hosted runners, how a preset names them, how to write your own preset, how to add and test an open model on Kaggle, and a test matrix.

What has run live is in [the Live record](engines.md#live-record), which is the source of truth. An item this guide calls measured is in that record. An item it calls **UNMEASURED** has not run. Nothing here was guessed from a vendor's documentation or from a test log.

Every command in this guide is checked by `test/test_docs.py`: the offline ones run there and print what the guide shows, and the live ones must parse with the real `piv` parser. A command that calls a provider or a Kaggle endpoint is marked **live**. Running one spends a call against your key or your quota.

## 1. The agents

The engine installs three agent CLIs on a GitHub-hosted runner. Each is pinned in `engine/setup/pins.json`. Four more are listed there under `unavailable`, each with the reason it has no pin, and one is refused outright.

| Agent | Vendor | Role in a shipped preset | Keys (the door's secret) | Installed on a hosted runner | Headless call in a hosted job |
|---|---|---|---|---|---|
| `claude` | anthropic | build (`claude-sub`) | `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` | measured 2026-11-11, pinned at 2.1.312 | **UNMEASURED** |
| `pi` | the vendor of the model it is given | build (`free-kaggle`, `free-api`) | `PIVOTAL_KAGGLE_KEY` for `kaggle/`, `GEMINI_API_KEY` for `google/`; for the five other doors, their own secret ([the door table](#the-entry)) | measured 2026-11-11, pinned at 1.1.0 | measured through the Kaggle door (run 43279525237); through Google **UNMEASURED**; through the five other doors **UNMEASURED** |
| `omp` | the vendor of the model it is given | review (every shipped preset); build (`one-key`) | `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` or `PIVOTAL_KAGGLE_KEY`; for the five other doors, their own secret ([the door table](#the-entry)) | measured 2026-11-14, pinned at 18.20.0 | measured as a reviewer for `groq/openai/gpt-oss-120b` and `google/gemini-3.6-flash` (run 43562562687); as a builder **UNMEASURED**; on the five other doors **UNMEASURED** |

The install measurements are the hosted installs in [Installed on a GitHub-hosted runner](engines.md#installed-on-a-github-hosted-runner-enginesetup). The headless flags for all three are `-p` and `--model`, read from each CLI's `--help` (the [headless flags table](engines.md#headless-flags-measured-local-from-each---help)).

### Not installed by the engine

| Agent | Status | Why |
|---|---|---|
| `agy` | refused | It has no headless path on a hosted runner. On 2026-11-11 its install script advertised no versioned download, so no pin is possible. `engine/route.py` does not know the name (`unknown worker 'agy'`), and `engine/setup/install.py` refuses any worker that `pins.json` does not list. No preset names it. |
| `codex` | unavailable | `pins.json` lists it under `unavailable`, with the reason "no pin: run the agent-install-probe workflow with agent codex, then paste its pin under workers and delete this line". The install prints `::warning::setup: codex not installed:` with that reason, and a chain that names it skips the entry with `not installed`. `piv preset check` refuses it with `unmeasured (T0 has not measured the codex CLI's flags: docs/engines.md)`. |
| `grok` | unavailable | The same as `codex`, with `grok` in place of `codex`. |
| `phi` | unavailable | The same as `codex`, with its own reason. [Candidate agents](#candidate-agents-phi-and-pi-go) says what it is. |
| `pi-go` | unavailable | The same as `codex`, with its own reason. [Candidate agents](#candidate-agents-phi-and-pi-go) says what it is. |

`engine/route.py` accepts `codex`, `grok`, `phi` and `pi-go` in a preset, so `--check` passes a preset that names them where the vendor rule allows. The install and the run do not: the entry is skipped and the chain goes on. `piv preset check` refuses each of them before any call.

### Measuring codex or grok, and adding it

The steps below are the owner's work, in this order. Step 1 is what the [agent-install-probe workflow](#the-agent-install-probe-workflow) does on a hosted runner, with no key. Step 2 needs a key and a real call, and nothing in the repo makes it:

1. Measure the install, with no credentials: `gh workflow run agent-install-probe.yml -f agent=codex`, then read its run. On a machine with the CLI on PATH, `bash spikes/headless_probe.sh codex <outdir>` does the local smoke instead: it writes the version, the `--help` text and the exit code of an unknown flag into `<outdir>`. Neither makes a model call, so neither shows the headless flags work.
2. Make one headless call in a GitHub-hosted job with a real key. The call must use the shape the engine sends: `<worker> -p --model <id> <prompt>` for codex and grok (`worker_argv` in `engine/route.py`, which reads `HEADLESS`).
3. Check the worker's entries: its doors in the `workers` table of `engine/doors.json` (read as `WORKER_DOORS`), and in `engine/route.py` its headless call in `HEADLESS` and its vendor in `WORKER_VENDOR`. All three are set for codex and grok today, as declared and not measured. `MEASURED_WORKERS` is read from `pins.json`, so step 4 is what measures a worker.
4. Move it from `unavailable` to `workers` in `engine/setup/pins.json`, with the same fields as the others: `npm` or `url`, `version`, `bin`, `platform`, and `sha256` for a URL install. The probe prints this entry, and `engine/setup/install.py` installs from it.
5. Give the review job a way to read its output. `engine/reviewjob.py` has one branch for pi and omp, and one for claude, that reads the verdict from the JSON reply. A new worker needs its own branch before a review can use it.
6. Record the probe and the hosted call as a row in [docs/engines.md](engines.md), and only then name the worker in a preset.

### The agent-install-probe workflow

The workflow is landed: `.github/workflows/agent-install-probe.yml`, a manual `workflow_dispatch` with one input, `agent`, which is one of `codex`, `grok`, `phi` or `pi-go`. It checks out this repository at the dispatched commit and runs `spikes/agent_install_probe.py` on a GitHub-hosted runner. It holds no secret, sends no provider key, and has only `contents: read`. It installs nothing on the host.

```bash
gh workflow run agent-install-probe.yml -f agent=phi
```

The probe takes the agent's source and asset pattern from `declared` in `engine/setup/pins.json`. It runs these steps in order, and a step that fails stops the run and names itself:

1. The latest release of the declared source, and exactly one asset that matches the declared `asset` pattern.
2. The download, its sha256, and the release's checksum file when it names the asset. The checksum file must name the same digest.
3. The CLI: the asset itself, or the one member the declared `archive` names.
4. The CLI's `--version` and `--help`.
5. The headless call from `HEADLESS` in `engine/route.py`. Each flag and subcommand it names must appear in the CLI's own `--help`.
6. The smoke of `spikes/headless_probe.sh`, run with no key and a scratch home directory. Only the downloaded CLI is executed.

When all six pass, the run prints a `pins.json entry:` block and writes its record to `result.json`. Paste the entry under `workers` and delete the agent's line under `unavailable`. The exit codes are 0 for a printed pin, 1 for a failed step, and 2 for a refusal before any download.

Today the workflow cannot measure any of the four, because the declared sources are not all set:

- `codex` and `grok` have source `UNVERIFIED`, so the run is refused before any download: `refused: codex: its official release source is UNVERIFIED in engine/setup/pins.json`. The owner sets `declared.codex.source` first.
- `phi` and `pi-go` have a source but no `asset` pattern, so the run lists the release's assets and stops: `failed: declared.phi.asset is not set`. The owner sets the pattern for the Linux build and runs it again.

The workflow does not make the headless call with a key. Step 2 of [Measuring codex or grok, and adding it](#measuring-codex-or-grok-and-adding-it) is still the owner's. Nothing has run live.

### Measuring: one cell per dispatch

A measurement cell is one agent, one model and one endpoint, run on a fixed tiny task. The workflow is `agent-measure.yml`, a manual `workflow_dispatch` with one input, `spec`, which is a route entry (`worker:door/model`). It runs `spikes/agent_measure_cell.py` on a GitHub-hosted runner, in two steps:

1. `install` holds no secret. It installs the spec's pinned CLI into the runner's temporary directory, with the same installer the build job uses.
2. `measure` gets the door secrets as environment variables and keeps only the one the spec's door needs. It runs the agent the way the build job runs it: the pinned binary by its path, a fresh home directory, the safe `PATH`, and at most that one secret.

The task runs in a throwaway git repository that holds one file, `seed.txt`, with the line `alpha`. The agent must create a file named hello.txt in a new directory named measure, holding the line `hello from the cell`. It must change the line `alpha` to `beta`, and touch nothing else. The cell then takes the agent's edits as a patch, applies it to a fresh copy of the base, and checks that copy. The cell changes no preset and no pin.

The cells run in this fixed order, one dispatch each. The first is the control: pi on the Kaggle endpoint.

```bash
gh workflow run agent-measure.yml -f spec=pi:kaggle/qwen3.6-35b-a3b
gh workflow run agent-measure.yml -f spec=omp:kaggle/qwen3.6-35b-a3b
gh workflow run agent-measure.yml -f spec=omp:google/gemini-3.6-flash
```

Then the four probes. Each needs its agent pinned first (the table above), and the model id is the owner's to choose from the agent's own `--help` or its provider's documentation. No model id for these four is measured. The doors are the ones `WORKER_DOORS` in `engine/route.py` allows: `pi-go` takes `openai` or `openrouter`, `codex` takes `openai`, `grok` takes `xai`, and `phi` takes `anthropic`, `openai` or `google`.

```bash
gh workflow run agent-measure.yml -f spec=pi-go:<door>/<model id>
gh workflow run agent-measure.yml -f spec=codex:openai/<model id>
gh workflow run agent-measure.yml -f spec=grok:xai/<model id>
gh workflow run agent-measure.yml -f spec=phi:<door>/<model id>
```

A cell whose agent has no pin is refused before any call. Its install step prints a warning that names the agent, and its measure step stops with `refused:` and exit 2. That is the result for `pi-go`, `codex`, `grok` and `phi`, which have no pin. An agent that is not in `engine/route.py` is refused the same way, with `unknown worker`.

**What a cell prints.** The measure step prints one result line, and a second line that names the provider-config layout it wrote:

```text
agent-measure: agent=<worker> model=<model> endpoint=<door> seconds=<s> applied=<yes|no> check=<yes|no> exit=<word>
layout: <layout>
```

- `seconds` is the wall time of the agent call only, with two decimals.
- `applied` is `yes` when the agent's edits, as a patch against the base, apply to a fresh copy of the base. `no` means there is no patch, the patch is over 20 MiB, or it does not apply.
- `check` is `yes` when that copy then holds exactly the two files, both regular files, with the expected content.
- `exit` is `ok` (the agent exited 0), `timeout` (killed when the cell's cap ends), `error:N` (the agent exited with status N), `endpoint_down` or `rejected_token` (the Kaggle endpoint did not answer up, or refused the key, and no agent was started).
- The cell exits 0 only when `exit=ok`, `applied=yes` and `check=yes`. A measured cell that does not pass exits 1 and still prints its line. A refused cell exits 2 and prints no result line.

The agent's output is never printed. It is kept in the cell's `agent.log` on the runner, which no step uploads.

**How a result gets recorded.** A worker never writes a live result. The owner copies the result line and the `layout:` line from the run's log and pastes them to the coordinator. The coordinator adds them to the Live record in [docs/engines.md](engines.md#live-record). Nothing in this repository records a cell on its own.

**What is UNMEASURED for the cells.** The cells measure these, and nothing has run.

- omp's custom-endpoint layout. The cell writes the same provider document pi reads, as a `models.yml` under `HOME/.omp/agent`. That path comes from the public omp documentation, and another guide names `HOME/.oh-omp/agent` instead. The first `omp:kaggle` run decides which layout omp reads, and the `layout:` line names the one the cell wrote. The provider key is named as `$PIVOTAL_KAGGLE_KEY`; whether omp reads that name from its environment is also UNMEASURED.
- pi's `PATH`. pi's `#!/usr/bin/env node` finds node on the agent's `PATH`, which the build job takes from its safe `PATH`. The cell takes the same function, so it follows that path, and it is UNMEASURED on a runner.
- Every cell's result. No cell has run on GitHub: the Live record names none.

### Candidate agents: phi and pi-go

Two more Go agents are candidates. Both are listed in `engine/setup/pins.json` under `unavailable`, with the reason "no pin", and `engine/route.py` knows them: `WORKER_DOORS` gives `phi` the `anthropic`, `openai` and `google` doors, and `pi-go` the `openai` and `openrouter` doors. Neither is installed, pinned or measured. `pi-go` is a different project from `pi` above, and the two are not interchangeable in a preset.

The facts below are claims read from each project's repository on 2026-11-14, as the project's notes record them. They are not measured, and they are not in the Live record. Every one of them is **UNMEASURED** until a hosted run shows it.

| Agent | Repository (as the notes name it) | Language, licence | Status | Headless mode, as the repository states it |
|---|---|---|---|---|
| `phi` | `pulseaiclub/phi` | Go, MIT | **UNMEASURED**, not installed | `phi run -p PROMPT --jsonl --timeout --tools LIST`; exit codes 0, 1 and 3; any OpenAI-compatible endpoint through `base_url` or `PHI_BASE_URL` |
| `pi-go` | `dimetron/pi-go` | Go, MIT | **UNMEASURED**, not installed | print, JSON and RPC output modes; the provider is chosen by the model name's prefix |

Both publish release tarballs with checksums, so each would install from an archive: its pin carries `url`, `sha256`, `archive` and `member`, as the probe prints it. Neither install is measured.

To add either one, follow the six steps in [Measuring codex or grok, and adding it](#measuring-codex-or-grok-and-adding-it), with these differences:

1. **Probe it first**: `gh workflow run agent-install-probe.yml -f agent=phi`, or the same with `pi-go`. It stops at the missing asset pattern until the owner sets it in `declared` (see [the workflow](#the-agent-install-probe-workflow)). Locally, `bash spikes/headless_probe.sh phi <outdir>` makes no model call; without the CLI on PATH it prints `not installed`.
2. **Pin the install from the release, not from this guide.** The workflow reads the version, the URL and the `sha256` from the release and its checksum file, when it runs. The owner sets only the source and the asset pattern, from the release page. Do not copy a version or a checksum out of a guide, this one included.
3. **The call shape is declared, not measured.** `HEADLESS` in `engine/route.py` gives phi `run -p PROMPT` and pi-go `--print PROMPT`, each with `--model`, and `worker_argv` sends that shape. The `--model` flag for both, and the `--print` spelling, are UNVERIFIED. The workflow checks each flag and subcommand against the CLI's `--help`, and a flag the help does not name stops the pin. Read the real flags from the probe's `--help`, and do not assume them.
4. **Give the review its own reader.** `engine/reviewjob.py` reads the verdict from pi and omp output and from claude's JSON. A pinned phi or pi-go is refused in the review tier, because the engine has no provider-error classifier for it: `REVIEW_ERROR_WORKERS` in `engine/route.py` lists only claude, pi and omp. The phi JSONL stream and the `pi-go` output each need their own branch before a review can use them.
5. **Choose the doors in `engine/doors.json`.** A worker may use only the doors its `workers` entry lists (`WORKER_DOORS` in `engine/route.py`). The notes say phi reaches any OpenAI-compatible endpoint as well; `WORKER_DOORS` does not allow that. Changing the doors is a decision, not made here.
6. **Record the probe and one hosted call** in [docs/engines.md](engines.md), and only then name the worker in a preset.

## 2. Choose a preset

The engine reads one preset per repo, from the repo variable `PIVOTAL_PRESET`. `piv init` sets it with `--preset NAME` and defaults to `free-kaggle`. To change it:

```bash
piv preset you/my-app one-key
```

The command prints a warning for each secret the repo lacks, and sets the variable anyway. A missing key shows at the run: a build goes red, and a review falls through with a line in the report.

### The shipped presets

Each row is a file in `presets/`. Its entries are the strings in that file, in order.

| Preset | Build | Review, in order | Keys | Status |
|---|---|---|---|---|
| `free-kaggle` (default) | `pi:kaggle/qwen3.6-35b-a3b` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | Measured in the Live record: the build (run 43279525237), and the reviewers `omp:groq/openai/gpt-oss-120b` (run 43562562687), `omp:google/gemini-3.6-flash` (run 43562562687; READY from it in run 43711778363) and `omp:google/gemini-3-flash-preview` (READY from it in run 43646262167). **UNMEASURED**: `omp:openrouter/google/gemini-3-flash-preview`, which no job has called. |
| `recommended` | `pi:kaggle/qwen3.6-35b-a3b`, then `pi:google/gemini-3.6-flash` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY` | Measured in the Live record: the Kaggle build (run 43279525237) and the three reviewers (`omp:groq/openai/gpt-oss-120b` in run 43562562687; `omp:google/gemini-3.6-flash` in run 43562562687, READY from it in run 43711778363; `omp:google/gemini-3-flash-preview`, READY from it in run 43646262167). **UNMEASURED**: the Gemini build, `pi:google/gemini-3.6-flash`. Run 46023438268 built with it, but that run was red at its review, and the owner's L1 run 46707773182 ended in a Gemini 503. |
| `one-key` | `omp:openrouter/deepseek/deepseek-v4-flash` | `omp:openrouter/google/gemini-3-flash-preview` | `OPENROUTER_API_KEY` | **UNMEASURED**: omp as a builder has not run in a hosted job, and the OpenRouter review had no credits when it was tried (no run id recorded: UNMEASURED). |
| `claude-sub` | `claude:anthropic/sonnet`, `claude:anthropic/opus` | `omp:google/gemini-3.6-flash`, `omp:openrouter/google/gemini-3-flash-preview` | `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | claude's headless call is **UNMEASURED**. The reviewers are the same as in `free-kaggle`. |
| `free-api` | `pi:google/gemini-3.6-flash` | `omp:groq/openai/gpt-oss-120b` | `GEMINI_API_KEY`, `GROQ_API_KEY` | **UNMEASURED**: both live runs were red (runs 46023438268 and 46030394525). |
| `kaggle-haiku` | `pi:kaggle/qwen3.6-35b-a3b`, then `claude:anthropic/haiku` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, and `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` | **UNMEASURED**: Haiku's headless call has not run in a hosted job (as for `claude-sub`), and the fall to Haiku has not run live. The Kaggle entry and the reviewers are as in `free-kaggle`. |
| `experimental-laguna` (experimental) | `pi:kaggle/laguna-xs-2.1-q4km` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **UNMEASURED**: Poolside's Laguna-XS-2.1. Its build and its serve configuration have not run; the reviewers are `free-kaggle`'s. Section 7. |
| `experimental-gemma` (experimental) | `pi:kaggle/gemma-4-26b-a4b-ud-iq4-xs` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **UNMEASURED**: Gemma-4-26B-A4B, Unsloth Dynamic IQ4_XS. Its build and its serve configuration have not run; the reviewers are `free-kaggle`'s. Section 7. |
| `experimental-bonsai` (experimental) | `pi:kaggle/bonsai-2-27b` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **UNMEASURED**: Ternary-Bonsai-2-27B, Q2_0. Its build and its serve configuration have not run; the reviewers are `free-kaggle`'s. Section 7. |
| `experimental-mellum` (experimental) | `pi:kaggle/mellum-2.1-12b-a2.5b-thinking-q4km` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **UNMEASURED**: Mellum2.1-12B-A2.5B-Thinking, Q4_K_M. Its build and its serve configuration have not run; the reviewers are `free-kaggle`'s. Section 7. |
| `experimental-lfm` (experimental) | `pi:kaggle/lfm2.5-24b-a2b-q4-0` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **UNMEASURED**: LFM2.5-24B-A2B, Q4_0. Its build and its serve configuration have not run; the reviewers are `free-kaggle`'s. Section 7. |
| `experimental-qwen` (experimental) | `pi:kaggle/qwen3.8-27b-ud-iq4-xs` | `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, `omp:openrouter/google/gemini-3-flash-preview` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | **UNMEASURED**: Qwen3.8-27B, Unsloth Dynamic IQ4_XS. Its build and its serve configuration have not run; the reviewers are `free-kaggle`'s. Section 7. |

The measured marks per entry, with their run ids, are in [docs/engines.md](engines.md#open-models-first-what-each-shipped-entry-has-measured). The six `experimental-*` presets name UNMEASURED models and builds, and their first three reviewers are measured in `free-kaggle`'s runs. Section 7 says what each one names and how the render serves it.

### The fallback order

Each tier is walked in order, and the engine runs the first entry it can. An entry is skipped, with a reason, when its secret is not set (`missing secret`), its CLI is not installed (`not installed`), its Kaggle endpoint is down (`endpoint down`) or refused a push (`quota`), or its agent hit a provider limit (`rate-limited`, see Limits below). Each skip prints one line:

```text
fell_back: <skipped entry> → <next entry> (<reason>)
```

Three rules decide the order and the falls:

1. **The same model through another door comes before a different model.** Entries are grouped by model, the group takes the place of its first entry, and the doors keep their listed order inside it. Run this offline, with no keys set:

   ```bash
   PIVOTAL_PRESET_JSON='{"name":"x","tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["omp:groq/openai/gpt-oss-120b","omp:google/gemini-3.6-flash","omp:openrouter/openai/gpt-oss-120b"]}}' python3 -m engine.route --tier review
   ```

   ```text
   fell_back: omp:groq/openai/gpt-oss-120b → omp:openrouter/openai/gpt-oss-120b (missing secret)
   fell_back: omp:openrouter/openai/gpt-oss-120b → omp:google/gemini-3.6-flash (missing secret)
   fell_back: omp:google/gemini-3.6-flash → no_route (missing secret)
   failed: no_route
   ```

   The OpenRouter gpt-oss entry runs before Gemini, because it is the same model as the Groq entry.

2. **The build tier does not fall through on a missing key.** When the first build entry has no secret, the run is red, and no other entry is tried. That is on purpose: a preset that names a key you do not have is misconfigured, and must not degrade quietly. Offline, with no keys set:

   ```bash
   python3 -m engine.route presets/free-kaggle.json --tier build
   ```

   ```text
   red: first entry pi:kaggle/qwen3.6-35b-a3b has no secret: set PIVOTAL_KAGGLE_KEY
   ```

3. **A provider refusal hands over to the next entry, in build and in review.** The review job reads the agent's JSON log: a provider error there, such as a 429 or another 4xx or 5xx status, skips the reviewer. The build job reads the agent's own output: when a build agent exits non-zero and its final non-blank line is one of the limit lines below, the entry is skipped and the next one builds. A limit line anywhere else, such as in a quotation, a fenced block or a reply that exits 0, is an ordinary failure. Any other failure of a build agent still ends the build.

Two cases end the build instead of moving on. A limit on the **heal** agent (the second run, after a red gate) does not fall through, because the heal repairs the first entry's own work: the build ends `failed: no_route`, and the trail's last line is `fell_back: <entry> → no_route (rate-limited)`. And the chain runs at most three agent calls (`MAX_ENTRY_TRIES`): when the third one hits a limit, the trail ends with its `→ no_route` line, and the entries after it are not tried.

### Limits

Pivotal does not meter a plan. It does not count your usage or know when a limit resets. It reacts to the provider's refusal: an agent that fails with one of the limit lines Claude documents, such as `You've hit your session limit`, `You've hit your weekly limit` or `API Error: Request rejected (429)` ([the error reference](https://code.claude.com/docs/en/errors) lists them), is skipped as `rate-limited`, and the next entry runs. The line must be the agent's last non-blank line and the agent must exit non-zero. No run waits or retries until a limit resets, and a skip lasts for that run only. These lines are quoted from the documentation and are **UNMEASURED** live: no run of this repo has printed one yet. A bare `429` in an agent's output is not one of them.

**Free tiers: the owner's L1 summaries, not measured rates.** The owner reads a 413 from Groq as the free key's limit of 8000 tokens per minute: run 46710007405 built with `omp:groq/openai/gpt-oss-120b`, its request was 10978 tokens, and Groq refused it with `Request too large for model openai/gpt-oss-120b ... on tokens per minute (TPM): Limit 8000, Requested 10978`. The owner's reading is that a free Groq key cannot build with omp at that request size. Run 46707773182 built with `pi:google/gemini-3.6-flash` and ended with a Gemini 503, `This model is currently experiencing high demand` (status UNAVAILABLE). The owner reads that 503 as transient. Neither run measures a rate: how often Groq refuses for tokens per minute, and how often Gemini answers 503, are **UNMEASURED**.

**Structured provider errors from pi and omp.** A review skips a reviewer whose pi or omp JSON stream ends with a structured provider error: the last assistant message has `stopReason` `error` and a status code. The build job reads the same error with the same reader and skips the entry: a 429, or a 413 whose message names a tokens-per-minute limit, as `rate-limited`, and a 5xx as `endpoint down`. Anything else is an ordinary failure, and the entry is not skipped: a 413 without that line, another 4xx, an error with no status code, or the same text inside a fenced block or a test log. An exit 0 run whose stream ends in such an error also ends the build as `error:1`, with no skip and no commit. A heal run is read the same way, and a limit on the heal ends the build as `no_route`. Build agents run pi and omp in text mode (`-p` without `--mode json`), so no build's stdout has such a stream yet, and this path does not run in a live build. The shape of that stream (`stopReason`, `errorMessage`) is what the reader expects and has not been checked against a live run: **UNMEASURED**.

### The vendor rule

A reviewer must be from a different vendor than the builder. Two checks enforce it:

- **Before a run**, `cross_vendor_problems` requires that every build entry has at least one review entry from another vendor. An entry whose vendor is unknown fails, because no reviewer can be shown to differ.
- **At review time**, the review tier drops every entry from the builder's vendor (`review_chain`), because the builder's own change is what gets reviewed.

A vendor is decided this way:

- `claude` is `anthropic`, always.
- `codex` is `openai`, and `grok` is `xai`.
- `pi` and `omp` take the vendor from the model id. A model id `vendor/model` takes `vendor` when `vendor` is a known one (`openai/gpt-oss-120b` is `openai`, `google/gemini-3.6-flash` is `google`; `meta` and `mistral` are known too). Otherwise the name's prefix decides: `qwen...` is `alibaba`, `gemma...` is `google`, `deepseek...` is `deepseek`, `llama...` and `meta-llama/...` are `meta`, and `mistral...`, `magistral...`, `codestral...`, `devstral...` and `ministral...` are `mistral`. A model that matches none of these has no vendor, so it cannot build or review. That is the fail-closed rule.
- A derivative takes its base model's vendor. A ternary build of Qwen is `alibaba`, so it cannot review a Qwen builder's work. An id that names its base, `distill-llama` or `distill-qwen`, takes that base's vendor (`meta` or `alibaba`) whatever its publisher head: `deepseek-ai/DeepSeek-R1-Distill-Llama-70B` is `meta`.

A preset that breaks the rule fails `--check`:

```bash
PIVOTAL_PRESET_JSON='{"name":"x","tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["omp:openrouter/qwen/qwen3.6-35b-a3b"]}}' python3 -m engine.route --check
```

```text
failed: no review entry outside alibaba for pi:kaggle/qwen3.6-35b-a3b
```

The review tier also drops the builder's vendor when you name one. Offline, with a Groq key set, the three Google entries of `free-kaggle` are dropped for a builder from google, and only the Groq entry is left:

```bash
python3 -m engine.route presets/free-kaggle.json --tier review --builder "omp:google/gemini-3.6-flash"
```

```text
ok: omp:groq/openai/gpt-oss-120b
```

### Check a preset before a run

There are three checks, and they answer different questions.

1. **Offline, the rules.** `python3 -m engine.route presets/free-kaggle.json --check` runs the cross-vendor rule. `python3 -m engine.route presets/free-kaggle.json --tier build` (or `--tier review`) routes the tier with the keys in your environment and prints each fall-through. It prints the secret names only, never a value. For your own preset, put its file in place of `presets/free-kaggle.json`, or set `PIVOTAL_PRESET_JSON` as section 3 shows. Run it from the repo root.
2. **Live, each entry.** `piv preset check NAME` runs the static checks on `presets/<name>.json`, then makes **one provider call per entry** with the one word `ok`. It uses your keys and spends a little of each quota. An answer is "exit 0 with output". The check cannot tell a real answer from an error body that exits 0, so `ok` means the call ran, not that the model is authenticated. An entry whose key is not set makes no call. With no keys set at all, the output is this:

   ```bash
   piv preset check free-kaggle
   ```

   ```text
   failed: pi:kaggle/qwen3.6-35b-a3b: missing secret (set PIVOTAL_KAGGLE_KEY)
   failed: omp:groq/openai/gpt-oss-120b: missing secret (set GROQ_API_KEY)
   failed: omp:google/gemini-3.6-flash: missing secret (set GEMINI_API_KEY)
   failed: omp:google/gemini-3-flash-preview: missing secret (set GEMINI_API_KEY)
   failed: omp:openrouter/google/gemini-3-flash-preview: missing secret (set OPENROUTER_API_KEY)
   failed: preset free-kaggle: 5 entries did not pass
   ```

   `piv preset check` reads `presets/` only. A preset in `PIVOTAL_PRESET_JSON` is checked with the first command.
3. **At the run.** `piv do you/my-app "fix the README typo"` is the only check that runs a build and a review. It is live. Read its report comment for the entries that ran and the fall-throughs.

## 3. Write your own preset

A custom preset is one JSON object in the repo variable `PIVOTAL_PRESET_JSON`. Set the variable and name the preset:

```bash
gh variable set PIVOTAL_PRESET_JSON --repo you/my-app < my-mix.json
piv preset you/my-app my-mix
```

The JSON's `name` must equal the name you set. If it does not, the engine reads `presets/<name>.json` instead, and fails when that file is not there. [docs/EXAMPLES.md](EXAMPLES.md#4-your-own-preset) shows the same flow.

### The schema

The engine refuses any key that is not in this table (`PRESET_KEYS` in `engine/route.py`).

| Key | Required | What it holds |
|---|---|---|
| `name` | yes | The preset's name. It must equal the name in `PIVOTAL_PRESET`. |
| `tiers` | yes | An object with `build` and `review`. Each is a non-empty list of entry strings. |
| `kaggle` | when a `kaggle` entry is used | `{"model": "<catalog model id>"}`. Every `kaggle` entry must name this model. |
| `summary` | no | One line for people. |
| `measured` | no | A list of entries that appear in a tier. It is read by `piv preset check` on shipped presets, and it changes nothing at run time. |
| `lines` | no | A repo's custom build lines. Only `PIVOTAL_PRESET_JSON` may carry them: a file in `presets/` is refused if it does. |

### The entry

An entry is `worker:door/model`, with an optional `@effort`:

```text
claude:anthropic/sonnet
pi:kaggle/qwen3.6-35b-a3b
omp:groq/openai/gpt-oss-120b@high
```

- **The worker** is the CLI: `claude`, `pi` or `omp` are installed. `codex`, `grok`, `phi` and `pi-go` parse, but are not installed. `agy` is refused.
- **The door** is where the call goes, and the secret it needs. A worker may use only the doors `WORKER_DOORS` gives it. `claude` uses `anthropic`, `codex` uses `openai`, `grok` uses `xai`, `phi` uses `anthropic`, `openai` and `google`, and `pi-go` uses `openai` and `openrouter`. `pi` and `omp` may use any door in the table below. The last five doors are pi's other providers. Their names are the ones pi 1.1.0's own help lists under Environment Variables, and the names were checked with a local `pi auth check`; whether that check contacts a provider is not measured. Their live routing is **UNMEASURED**: no run has called one. No shipped preset names them.

  | Door | Secret (any one of the names in the row) |
  |---|---|
  | `anthropic` | `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` |
  | `openai` | `OPENAI_API_KEY` |
  | `xai` | `XAI_API_KEY` |
  | `google` | `GEMINI_API_KEY` |
  | `openrouter` | `OPENROUTER_API_KEY` |
  | `groq` | `GROQ_API_KEY` |
  | `kaggle` | `PIVOTAL_KAGGLE_KEY` (and the endpoint in `PIVOTAL_KAGGLE_URL`) |
  | `cerebras` | `CEREBRAS_API_KEY`. **UNMEASURED**: no run has called this door. |
  | `nvidia` | `NVIDIA_API_KEY` (NVIDIA's NIM). **UNMEASURED**: no run has called this door. |
  | `mistral` | `MISTRAL_API_KEY`. **UNMEASURED**: no run has called this door. |
  | `together` | `TOGETHER_API_KEY`. **UNMEASURED**: no run has called this door. |
  | `deepseek` | `DEEPSEEK_API_KEY`. **UNMEASURED**: no run has called this door. |

- **The model** is what the CLI is given. For `pi` and `omp` the door comes first, so `--model groq/openai/gpt-oss-120b`. For `claude` it is the alias, so `--model sonnet`. The model may use letters, digits and `. _ : / + -`, up to 100 characters.
- **The effort** after `@` is parsed and then not sent. No effort flag is measured for these CLIs, so `@high` changes nothing.

### A worked example per agent

Each example is a preset, with the offline check that proves its rules. Put the JSON in place of the one in the command to test your own.

**`claude` builds, Gemini reviews** (the `claude` row in section 1):

```bash
PIVOTAL_PRESET_JSON='{"name":"my-claude","tiers":{"build":["claude:anthropic/sonnet"],"review":["omp:google/gemini-3.6-flash"]}}' python3 -m engine.route --check
```

```text
ok: every build entry has a review entry from another vendor
```

**`pi` on the Kaggle door, `omp` reviews through Groq** (the measured Kaggle door):

```bash
PIVOTAL_PRESET_JSON='{"name":"my-kaggle","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["omp:groq/openai/gpt-oss-120b"]}}' python3 -m engine.route --check
```

```text
ok: every build entry has a review entry from another vendor
```

**`pi` through Google, `omp` reviews through OpenRouter** (the Google door is **UNMEASURED** for pi):

```bash
PIVOTAL_PRESET_JSON='{"name":"my-google","tiers":{"build":["pi:google/gemini-3.6-flash"],"review":["omp:openrouter/deepseek/deepseek-v4-flash"]}}' python3 -m engine.route --check
```

```text
ok: every build entry has a review entry from another vendor
```

**`omp` on the Kaggle door** (**UNMEASURED**: no job has called omp on the endpoint):

```bash
PIVOTAL_PRESET_JSON='{"name":"my-omp-kaggle","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["omp:kaggle/qwen3.6-35b-a3b"],"review":["omp:groq/openai/gpt-oss-120b"]}}' python3 -m engine.route --check
```

```text
ok: every build entry has a review entry from another vendor
```

**`codex`** (unavailable): `--check` passes a `codex` entry, as shown in section 1, and the run skips it with `not installed`. Do not ship one until section 1's steps are done.

```bash
PIVOTAL_PRESET_JSON='{"name":"my-codex","tiers":{"build":["codex:openai/gpt-5"],"review":["omp:google/gemini-3.6-flash"]}}' python3 -m engine.route --check
```

```text
ok: every build entry has a review entry from another vendor
```

**Refusals the check makes**, each with the message it prints:

```bash
PIVOTAL_PRESET_JSON='{"name":"x","tiers":{"build":["agy:google/gemini-3.8-flash"],"review":["omp:groq/openai/gpt-oss-120b"]}}' python3 -m engine.route --check
```

```text
failed: bad preset: unknown worker 'agy' in 'agy:google/gemini-3.8-flash'
```

```bash
PIVOTAL_PRESET_JSON='{"name":"x","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/gemma-4-26b-a4b"],"review":["omp:groq/openai/gpt-oss-120b"]}}' python3 -m engine.route --check
```

```text
failed: bad preset: pi:kaggle/gemma-4-26b-a4b is not the preset's kaggle.model 'qwen3.6-35b-a3b'
```

To use one, set it on the repo as section 3 shows, then run `piv do` on an issue. That run is the live check.

## 4. Kaggle models

The `kaggle` door serves one open model, on the two T4 GPUs of one Kaggle session, through an ngrok domain. The catalog says which models exist and what was measured. The serve notebook is rendered from it. Nothing here runs a model; the code that does is in `kaggle/` and `spikes/`.

### 4.1 The catalog

`kaggle/catalog.json` holds these sections. The section a candidate sits in is its shape.

| Section | What it holds | Can a preset name it? |
|---|---|---|
| `single_model_both_t4` | **split**: one model across both T4s. The served shape. | Yes, if its status is `partial` or `measured`. |
| `single_model_one_t4` | **single**: one model on one T4. Empty today. | No. The render refuses a single shape. |
| `two_small_models` | **duo**: two models, one per T4, behind a proxy. Candidate S, unmeasured. | No. No duo can be served. |
| `open_candidates` | Candidates D to G: ids only. Nothing was run, and no serve configuration exists. | No. |
| `probe_candidates` | Candidates P0 (the control) and P1 to P6, the probe order for the owner's runs. Unmeasured. | No, until a probe result exists and the model is in a served list. |
| `probes` | The probe results. Empty today. | No. A result backs a `measured` status; it is not a model. |

The served candidates today:

| Candidate | catalog id | Status | Served as |
|---|---|---|---|
| A | `qwen3.6-35b-a3b` | `partial` | 2 slots of 32768 tokens each |
| B | `qwen3.8-27b` | `partial` | 2 slots of 16384 tokens each |
| C | `gemma-4-26b-a4b` | `partial` | 2 slots of 16384 tokens each |

The probe candidates, as the catalog holds them:

| Probe | catalog id | Shape |
|---|---|---|
| P0 | `qwen3.6-35b-a3b` | split |
| P1 | `bonsai-2-27b` | single |
| P2 | `gemma-4-26b-a4b-ud-iq4-xs` | single |
| P3 | `mellum-2.1-12b-a2.5b-thinking-q4km` | single |
| P4 | `lfm2.5-24b-a2b-q4-0` | single |
| P5 | `laguna-xs-2.1-q4km` | split |
| P6 | `qwen3.8-27b-ud-iq4-xs` | split |

Every candidate is `unmeasured` except A, B and C, which are `partial`. The render reads the three served lists, and the `probes` list when a candidate is `measured`. The probe candidates are read by the probe.

### 4.2 The three shapes

- **split** (one model across both T4s) renders. It is the one shape the notebook serves.
- **single** (one model on one T4) is refused:

  ```text
  render: <id> has shape single: the serve notebook renders split candidates only (one model across both T4s)
  ```

- **duo** (two models, one per T4) is code only. Nothing is measured, and no preset can name one: a duo's model id is refused the same way, with `(a duo waits for kaggle-duo-serve)`. A duo renders only from a measured record in a `duo` list, which the catalog does not have yet. Asked for one, the render says:

  ```bash
  python3 kaggle/render.py --duo my-duo
  ```

  ```text
  render: my-duo is not in the catalog's duo records
  ```

### 4.3 How a preset names a Kaggle model

- A preset names one `kaggle.model`, and every `kaggle` entry must use it. A second model is refused (the message is in section 3).
- The id is lowercase letters, digits, `.`, `_` and `-`, up to 64 characters.
- `models-up` runs one Kaggle session for every repo that needs it, and pushes the notebook that `kaggle/render.py` renders for that model.

### 4.4 What MEASURED means before a preset may name a model

Two different things are called measured, and the code treats them differently.

- **The probe's MEASURED.** A candidate's status is `measured` only when a complete probe result for it exists, carries its Kaggle run id, and was made with the llama.cpp commit that `kaggle/pins.json` pins (`measured_problems` in `kaggle/probes.py`). Every field of the status must be filled: quant, context, VRAM, tok/s, time to healthy, the date and the vendor. A field is not filled from a guess.
- **What a preset may name.** The render takes the model from a served list, and it accepts `partial` and `measured`. It refuses `unmeasured` (`test/test_presets.py` holds the shipped presets to this). So **a preset can name a `partial` model today**. `free-kaggle` names candidate A, which is `partial`: its time to healthy was measured, its speed was not.

If you want the probe's MEASURED to be required before a preset may name a model, that is a change in `kaggle/render.py` (`spec_for`), not in this guide. This guide does not claim the stronger rule, because the code does not enforce it.

**The one exception: an experimental preset.** A preset with `"experimental": true` may name one model of the catalog's `experimental` list, which is unmeasured (section 7). The render takes that model's file and quant from its probe candidate, its revision from `kaggle/pins.json` (the commit read from Hugging Face metadata, `revision_seen`, not confirmed by a live run), and serves it with the probe's flags. Every other preset is refused for an unmeasured model, and so is an experimental preset for any model that is not on the experimental list. A preset's flag is read from its file, and the flag is the only thing that admits the model.

### 4.5 The render check

`kaggle/render.py` renders the serve notebook for one catalog model. It is the same notebook `models-up` pushes, so rendering is the check before a live run:

```bash
python3 kaggle/render.py --model qwen3.6-35b-a3b > serve.ipynb
```

It writes the notebook and exits 0. It refuses, with exit 2 and one line on stderr, when the model is not a served candidate:

```bash
python3 kaggle/render.py --model mellum-2.1-12b-a2.5b-thinking
```

```text
render: mellum-2.1-12b-a2.5b-thinking is not in the catalog's candidates (gemma-4-26b-a4b, qwen3.6-35b-a3b, qwen3.8-27b)
```

That list is the served set. A probe candidate and an open candidate are refused by the same line. A null pin refuses the render as well: the message names it, for example `pin model_revisions.<id> is null in kaggle/pins.json`. The shipped `kaggle/pins.json` has the revisions of the three served models, and the commits read from Hugging Face metadata for P1 to P6 (`revision_seen`), which no live run has confirmed.

### 4.6 Add and test a new open model

This is the walkthrough for a model that is not in the served set. You need, from the owner: the catalog id for the model, the Hugging Face repo and the GGUF file, the file's byte size, and the commit sha of the revision you will pin. Use only the id you were given. The steps are in order, and each names its check.

**Step 1: the probe candidate.** Add an object at the end of `probe_candidates` in `kaggle/catalog.json`. Use the next name (P7) and the next `order`:

```json
{
  "candidate": "P7",
  "order": 7,
  "model_id": "<catalog id from the owner>",
  "family": "<architecture and size, as the model card states them>",
  "vendor": "<vendor of the base model>",
  "vendor_source": "<where the vendor comes from>",
  "model": "<owner>/<repo>/<file>.gguf",
  "quant": "<quant, from the file name>",
  "bytes": 0,
  "shape": "<single or split>",
  "licence": "<licence, from the model card>",
  "status": "unmeasured",
  "kaggle_run_id": null,
  "revision_seen": {"repo": "<owner>/<repo>", "sha": "<40-character commit sha>", "read": "<date and where you read it>"},
  "notes": "<what the probe should watch>"
}
```

A derivative takes its base model's vendor, so a quantised build of a Qwen model is `alibaba`. `test/test_catalog.py` pins the seven candidates by name, order, file and size. Adding P7 changes that module's expected values, so update them there in the same change.

**Step 2: the pin.** In `kaggle/pins.json`, add the id to `model_revisions` with the 40-character commit sha of the revision. Take it from the Hugging Face page on the day: `https://huggingface.co/api/models/<owner>/<repo>` gives the commit of `main` as its `sha` field. A null value refuses the kernel generator and the kernel before any download (docs/engines.md, the owner's run). The keys of `model_revisions` must equal the served ids and the probe ids, and `test/test_catalog.py` checks that.

**Step 3: the llama.cpp build.** Nothing is built here. The kernel builds llama-server on Kaggle from the archive of the commit `kaggle/pins.json` pins, after it checks the archive's sha256. It passes the pin's build number and commit to cmake, because an archive has no `.git` and llama.cpp would otherwise name no build: the probe refuses a llama-server that does not name the pinned build and commit.

**Step 4: the file.** Nothing is downloaded here. The kernel downloads the GGUF at the pinned revision, with no token, and refuses a file whose size is not the catalog's `bytes`.

**Step 5: the kernel, one push per candidate.** Write the kernel folder offline with your Kaggle username (`--user NAME`, or set `KAGGLE_USERNAME` and leave the flag out):

```bash
python3 spikes/kaggle_probe_kernel.py P7 --out kernel-P7 --user NAME
```

It writes `kernel-metadata.json` and `probe.py`, and nothing else. Push the folder, which runs one private script kernel on two T4s with internet on:

```bash
kaggle kernels push -p kernel-P7
```

The kernel prints the result between two marker lines, `=== PIVOTAL PROBE RESULT BEGIN ===` and `=== PIVOTAL PROBE RESULT END ===`, and keeps the JSON as its output file, `result.json`. Copy the JSON between the markers into a file, then:

```bash
python3 spikes/kaggle_probe_kernel.py apply result.json
```

`apply` validates the result with `kaggle/probes.py` and prints the edit to `kaggle/catalog.json` as a diff. It writes nothing: apply the diff with `git apply`, or by hand. The diff sets the candidate to `measured` under the result's run id and appends the result to `probes`.

The outcomes, from the three commands:

```text
kernel folder kernel-P7 written for P7 (run id pk-p7-...); nothing was pushed or run.
```

```text
refused: model_revisions.bonsai-2-27b is null in kaggle/pins.json: set it from the Hugging Face page (docs/engines.md, the owner's run) before you generate the kernel
```

Exit 2 for every refusal, and nothing is written. A refused `apply` names the reason in the same way:

```text
refused: the result file is not there
```

The run id is `pk-<candidate>-<UTC time>-<random>`, written into the kernel folder. It names this push, not Kaggle's run number, which the kernel cannot read: the result carries it, and the catalog records it as `kaggle_run_id`. A result from another llama.cpp commit, a result that is `failed`, and a candidate already measured are each refused by `apply`.

A complete result holds the time to healthy, the largest per-slot context that started, the VRAM each GPU peaked at, tok/s at 1, 2 and 4 concurrent requests, prompt tok/s at about 8192 and 32768 prompt tokens, one tool call, the engine's verdict format and a README edit. The probe writes no cost. [docs/engines.md](engines.md#how-the-probe-takes-the-numbers) has the owner's estimate of the GPU time one candidate takes.

**Step 6: the result.** Put the whole `result.json` in the `probes` list of `kaggle/catalog.json`. Then set P7's `status` to `measured` and its `kaggle_run_id` to the run id the result carries. `kaggle/probes.py` refuses `measured` without a complete result that has that run id and the pinned commit. Record the run in the Live record of [docs/engines.md](engines.md#live-record).

**Step 7: the served entry.** A probe candidate is not a served model. Add an entry to `single_model_both_t4` with `"shape": "split"`, the same `model` file, the catalog id, `vendor`, `family`, `status`, and a `serve` object:

```json
{
  "candidate": "<letter>",
  "shape": "split",
  "family": "<architecture and size>",
  "status": "<partial or measured>",
  "vendor": "<vendor>",
  "vendor_source": "<where the vendor comes from>",
  "model": "<owner>/<repo>/<file>.gguf",
  "quant": "<quant>",
  "context": null,
  "vram_gb": null,
  "tok_s": null,
  "time_to_healthy_s": null,
  "measured_on": "<YYYY-MM-DD>",
  "sysop_model_id": "<model id>",
  "notes": "<what was measured, and with which configuration>",
  "serve": {
    "slots": 2,
    "ctx": 32768,
    "flags": ["-ngl", "99", "--split-mode", "layer", "--flash-attn", "on", "-ctk", "q8_0", "-ctv", "q8_0"],
    "source": "<where these flags were measured>"
  }
}
```

Every `null` the status needs must be filled before the render passes. The rules `kaggle/render.py` applies to this entry:

- `serve.ctx` must be at least 16384 tokens per slot. Below that, the render refuses: the first agent request is about 1600 tokens of system prompt before the task (read from a 2026-11-11 live request; no Live-record run id).
- `serve.flags` may not set `-m`, `--host`, `--port`, `--parallel`, `-c`, `--api-key-file`, `--metrics`, `--jinja` and the other flags the notebook sets itself.
- `partial` needs `model`, `sysop_model_id`, `time_to_healthy_s`, `measured_on` and `vendor`. `measured` needs those and also `quant`, `context`, `vram_gb` and `tok_s`.
- `context`, when set, must equal `serve.ctx` times `serve.slots`.

**Step 8: the render check.** The model is now served, so the render must pass:

```bash
python3 kaggle/render.py --model qwen3.6-35b-a3b > serve.ipynb
```

It exits 0 and writes the notebook. Use the id of your own model in place of `qwen3.6-35b-a3b`. If it exits 2 with a line that names a null pin or a bad field, fix that field and render again.

**Step 9: a preset.** Name the model in a custom preset, with every Kaggle entry using the same id. The example below uses a served id, so it runs as written; put your own id in its place for your model:

```bash
PIVOTAL_PRESET_JSON='{"name":"my-new-model","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["omp:groq/openai/gpt-oss-120b"]}}' python3 -m engine.route --check
```

```text
ok: every build entry has a review entry from another vendor
```

Then set it on the repo and file a run on an issue you do not mind spending on. This is **live**: it starts the Kaggle session and spends your quota.

```bash
piv preset you/my-app my-new-model
piv do you/my-app "fix the README typo"
```

### 4.7 The seven candidates, in probe order

P0 is the control: the model `qwen3.6-35b-a3b`, which is today's served default (candidate A in section 4.1). It is probed like the rest, so the comparison in section 4.9 is on one footing. Six open models are the candidates for the two T4s, P1 to P6. The catalog holds them as probe candidates. Four of them are also open candidates: Mellum is D, LFM2.5 is E, Laguna is F and Bonsai is G. Gemma (P2) and Qwen3.8 (P6) are probe candidates only. Every value in the table is read from `kaggle/catalog.json`, and each candidate is **UNMEASURED**: its status is `unmeasured` and its `kaggle_run_id` is null, until a complete probe result for it is in the catalog's `probes`.

| Probe | catalog id | Vendor | File (Hugging Face repo and file) | Bytes | Shape | Licence | Status |
|---|---|---|---|---|---|---|---|
| P0 | `qwen3.6-35b-a3b` | alibaba | unsloth/Qwen3.6-35B-A3B-GGUF/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf | 22,134,528,992 | split | apache-2.0 | `unmeasured` |
| P1 | `bonsai-2-27b` | alibaba | prism-ml/Ternary-Bonsai-2-27B-gguf/Ternary-Bonsai-2-27B-Q2_0.gguf | 7,626,008,928 | single | apache-2.0 | `unmeasured` |
| P2 | `gemma-4-26b-a4b-ud-iq4-xs` | google | unsloth/gemma-4-26B-A4B-it-GGUF/gemma-4-26B-A4B-it-UD-IQ4_XS.gguf | 13,597,177,568 | single | apache-2.0 | `unmeasured` |
| P3 | `mellum-2.1-12b-a2.5b-thinking-q4km` | jetbrains | JetBrains/Mellum2.1-12B-A2.5B-Thinking-GGUF/Mellum2.1-12B-A2.5B-Thinking-Q4_K_M.gguf | 8,071,295,264 | single | apache-2.0 | `unmeasured` |
| P4 | `lfm2.5-24b-a2b-q4-0` | liquid | LiquidAI/LFM2.5-24B-A2B-GGUF/LFM2.5-24B-A2B-Q4_0.gguf | 13,578,190,912 | single | other (LFM Open License 1.0, custom: read it before any commercial use) | `unmeasured` |
| P5 | `laguna-xs-2.1-q4km` | poolside | poolside/Laguna-XS-2.1-GGUF/Laguna-XS-2.1-Q4_K_M.gguf | 20,274,300,032 | split | openmdw-1.1 | `unmeasured` |
| P6 | `qwen3.8-27b-ud-iq4-xs` | alibaba | unsloth/Qwen3.8-27B-GGUF/Qwen3.8-27B-UD-IQ4_XS.gguf | 14,352,911,264 | split | apache-2.0 | `unmeasured` |

The bytes are the catalog's `bytes` field, the size of the file the probe refuses if it differs. The probe order is the table's order, which is the catalog's `order`: P0 first, then P1 to P6, one Kaggle session each. A **duo probe** comes after them, for a pair (Bonsai and gemma, P1+P2, is the first). It is built and has not run: `kaggle_probe_kernel.py P1+P2` writes one session with one model per T4 behind one key-checked proxy, and the owner's run is the L5b step in `docs/engines.md`. The render still refuses a duo until a measured `duo` record exists (section 4.2).

The catalog's notes on each candidate, for the probe:

- **P0, the control.** Candidate A's own file, `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf`. The probe picks its own per-slot context from its ladder, so its result is not the served 2 x 32768 config of section 4.1. Its revision is the one `kaggle/pins.json` already holds for `qwen3.6-35b-a3b`.
- **P1, Bonsai.** A ternary 2-bit build of Qwen3.8-27B. Its model card says it needs llama.cpp b11556 or later for `Q2_0` (not checked here); the pinned build b11960 is later. The vendor is alibaba because it is a quantised derivative (the vendor rule in section 2). The model card's quality claim is the vendor's, not ours.
- **P2, gemma.** 13.6 GB on a 16 GB T4 may leave little room for the KV cache (**UNMEASURED**: the probe has not run), so the probe finds the largest context that starts. This is not the served candidate C, which is Google's QAT file.
- **P3, Mellum.** The architecture is named in b11960. Its thinking output makes the verdict-format test the one that matters most.
- **P4, LFM2.5.** The architectures `lfm2` and `lfm2moe` are in b11960. It is tight on one T4 at Q4_0 (UNMEASURED: the probe has not run). Read its licence before any commercial use.
- **P5, Laguna.** Its serve is configured split across both T4s (the runtime split is UNMEASURED). Its size is 33B total, with the active count unconfirmed, and its training for agentic software engineering is a vendor claim.
- **P6, Qwen3.8 at IQ4_XS.** The catalog calls it dense; whether it is slower than the others is **UNMEASURED**. It is split here to compare with P1. The served candidate B pins an older revision of the same repo, so the revision here is not the served one.

Each `revision_seen` sha in the catalog is what Hugging Face showed: on 2026-11-24 for P1 to P6, and on 2026-11-30 for P0. `kaggle/pins.json` holds each one as that candidate's `model_revisions` pin, so the probe runs at the commit read from Hugging Face metadata (`revision_seen`, read 2026-11-24); P0's is the pin already held for `qwen3.6-35b-a3b`. No live run has confirmed these commits, and the live probe confirms each one (the steps for a pin are in section 4.6).

The duo pairings are two candidates on one T4 each, one building and one reviewing. Each pairing has two vendors, so the vendor rule holds in both directions:

| Pairing | Builds (one T4) | Reviews (one T4) | Vendors | Status |
|---|---|---|---|---|
| Bonsai and gemma | P1, `bonsai-2-27b` | P2, `gemma-4-26b-a4b-ud-iq4-xs` | alibaba and google | **UNMEASURED**; no duo is served |
| Mellum and LFM2.5 | P3, `mellum-2.1-12b-a2.5b-thinking-q4km` | P4, `lfm2.5-24b-a2b-q4-0` | jetbrains and liquid | **UNMEASURED**; no duo is served. Either order is possible. |

A duo cannot be written as a preset today. A preset names one `kaggle.model`, and every `kaggle` entry must name it (section 3). Two models on two T4s need a duo serve: the code exists (kaggle-duo-serve) and the catalog's candidate S is unmeasured, so the render serves a duo only from a measured `duo` record, and none exists (section 4.2).

### 4.8 Newer models

> The candidates in section 4.7 are the list. A model that is not in the catalog is named by its owner: the catalog id, the Hugging Face repo and file, the byte size and the revision, then the steps in section 4.6.

### 4.9 Free model comparison

`spikes/probe_table.py` lays the probe results out side by side: one row per result file, in the order the files are given, with what the probe measured and a last column that says whether the candidate meets the agent bar. It reads the result files, `kaggle/catalog.json` and `kaggle/pins.json` only. Nothing is contacted and nothing is run.

```bash
python3 spikes/probe_table.py result.json
```

Give it one or more result files: the JSON between the kernel's markers, or a bare result from `spikes/kaggle_probe.py probe --out`. A file that does not validate, names a candidate the catalog does not hold, or carries a Kaggle run id of the wrong shape stops the whole table: the reason goes to stderr as `refused: ...` with exit 2, and no table is printed. A file that is not there is refused the same way, with `refused: the result file is not there`.

The columns, in order: candidate, model, vendor (from the catalog), shape, status, largest per-slot context, time to healthy, tok/s at 1, 2 and 4 concurrent requests, prompt tok/s at 8k and 32k, tool call ok, verdict format ok, README typo edit ok, Kaggle run id, and meets the agent bar. A result that failed partway is a row too: its status names the step that failed, and its measurement cells are dashes, so a failed step is never shown as a number. The table sorts nothing: rows keep the order of the files, and no score is computed.

**Meets the agent bar** is yes only when the tool call, the verdict format and the README typo edit all passed and the largest per-slot context is at least 16384 tokens. The bar is a floor, not a ranking: it says a candidate can run an agent job at all, not which candidate is best.

No result has been pasted into this guide, so this section holds no measured number. Its rows come only from the Live record. The rows are filled only from the Live record in [docs/engines.md](engines.md#live-record), after the owner pastes the results there or sends the `result.json` files (section 5).

## 5. Test matrix

Each row is one agent, model and role, with one command, the result it should give, and where the result goes. The commands are real, and every one parses or runs under the docs gate. A row marked **live** spends a provider call or a Kaggle session.

The results go to the Live record of [docs/engines.md](engines.md#live-record) through the maintainer: send the run link or the `result.json` and the maintainer writes the row. A local check goes nowhere.

| Agent, model, role | Command | Expected result | Where the result goes |
|---|---|---|---|
| `pi`, `kaggle/qwen3.6-35b-a3b`, build (`free-kaggle`) | **live** `piv preset check free-kaggle` | the line `ok: pi:kaggle/qwen3.6-35b-a3b answered` | the free-kaggle build row |
| `omp`, `groq/openai/gpt-oss-120b`, review (`free-kaggle`) | **live** `piv preset check free-kaggle` | the line `ok: omp:groq/openai/gpt-oss-120b answered` | the free-kaggle review row |
| `omp`, `google/gemini-3.6-flash`, review (`free-kaggle`, `claude-sub`) | **live** `piv preset check free-kaggle` | the line `ok: omp:google/gemini-3.6-flash answered` | the review row for this model |
| `omp`, `google/gemini-3-flash-preview`, review (`free-kaggle`) | **live** `piv preset check free-kaggle` | the line `ok: omp:google/gemini-3-flash-preview answered` | the free-kaggle review row in section 2 |
| `omp`, `openrouter/google/gemini-3-flash-preview`, review (`one-key`, `free-kaggle`, `claude-sub`) | **live** `piv preset check one-key` | the line `ok: omp:openrouter/google/gemini-3-flash-preview answered` | the one-key review row |
| `omp`, `openrouter/deepseek/deepseek-v4-flash`, build (`one-key`) | **live** `piv do you/my-app "fix the README typo"` | a run that ends `ready for you`, `draft` or `failed`, with its report comment naming the build entry and any fall-through | the one-key build row, as a full run, whichever way it ended |
| `claude`, `sonnet`, build (`claude-sub`) | **live** `piv preset check claude-sub` | the line `ok: claude:anthropic/sonnet answered` | the claude-sub build row |
| `pi`, `google/gemini-3.6-flash`, build (`free-api`) | **live** `piv preset check free-api` | the line `ok: pi:google/gemini-3.6-flash answered` | the free-api build row |
| `omp`, `groq/openai/gpt-oss-120b`, review (`free-api`) | **live** `piv preset check free-api` | the line `ok: omp:groq/openai/gpt-oss-120b answered` | the free-api review row |
| every shipped preset, the rules | `python3 -m engine.route presets/free-api.json --check` (repeat for each preset) | `ok: every build entry has a review entry from another vendor`, exit 0 | nowhere: a local check |
| Kaggle, `qwen3.6-35b-a3b` (served), build | `python3 kaggle/render.py --model qwen3.6-35b-a3b > serve.ipynb` | exit 0, and the notebook written | nowhere: models-up pushes this notebook on a run |
| Kaggle, `P0` (`qwen3.6-35b-a3b`, the control), probe | **live** `python3 spikes/kaggle_probe_kernel.py P0 --out kernel-P0 --user NAME`, then `kaggle kernels push -p kernel-P0` | `kernel: probe P0 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| Kaggle, `P1` (`bonsai-2-27b`), probe | **live** `python3 spikes/kaggle_probe_kernel.py P1 --out kernel-P1 --user NAME`, then `kaggle kernels push -p kernel-P1` | `kernel: probe P1 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| Kaggle, `P2` (`gemma-4-26b-a4b-ud-iq4-xs`), probe | **live** `python3 spikes/kaggle_probe_kernel.py P2 --out kernel-P2 --user NAME`, then `kaggle kernels push -p kernel-P2` | `kernel: probe P2 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| Kaggle, `P3` (`mellum-2.1-12b-a2.5b-thinking-q4km`), probe | **live** `python3 spikes/kaggle_probe_kernel.py P3 --out kernel-P3 --user NAME`, then `kaggle kernels push -p kernel-P3` | `kernel: probe P3 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| Kaggle, `P4` (`lfm2.5-24b-a2b-q4-0`), probe | **live** `python3 spikes/kaggle_probe_kernel.py P4 --out kernel-P4 --user NAME`, then `kaggle kernels push -p kernel-P4` | `kernel: probe P4 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| Kaggle, `P5` (`laguna-xs-2.1-q4km`), probe | **live** `python3 spikes/kaggle_probe_kernel.py P5 --out kernel-P5 --user NAME`, then `kaggle kernels push -p kernel-P5` | `kernel: probe P5 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| Kaggle, `P6` (`qwen3.8-27b-ud-iq4-xs`), probe | **live** `python3 spikes/kaggle_probe_kernel.py P6 --out kernel-P6 --user NAME`, then `kaggle kernels push -p kernel-P6` | `kernel: probe P6 exit 0; result.json is the kernel output` in the kernel log, exit 0; then `python3 spikes/kaggle_probe_kernel.py apply result.json` prints the catalog edit | the probe row, and the edit into the catalog |
| phi, `pulseaiclub/phi`, not installed (section 1) | `bash spikes/headless_probe.sh phi <outdir>` | with `phi` on PATH: `phi binary=<path>`, and `<outdir>` holds its version, `--help` text and unknown-flag output. Without it: `phi: not installed`, exit 0 | the phi row in docs/engines.md, after the probe and one hosted call |

A `piv preset check` row needs the keys of every entry in that preset, or its missing ones fail with `missing secret`. A live row that fails on a missing secret has not tested the model.

## 6. What is UNMEASURED today

Each item is a real gap in the record, not a guess. The last column is the one command that measures it.

| Item | Why it is UNMEASURED | The one-line way to measure it |
|---|---|---|
| omp as a builder (`one-key`) | omp has run only as a reviewer in a hosted job. A build changes files. | **live** `piv preset you/my-app one-key`, then `piv do you/my-app "fix the README typo"` |
| omp on the Kaggle door | no job has called omp on the endpoint | **live** set a custom preset with `omp:kaggle/qwen3.6-35b-a3b` (section 3), then `piv do` |
| claude's headless call in a hosted job | the install is measured; the call is not, and neither are the job flags that give a build and a review their task file, edits and tools (docs/engines.md, claude's job flags). The owner reported an L1 build (piv-l1, 2026-12-01; not in the Live record) that ended `empty_patch`; its cause is UNMEASURED | **live** `piv preset check claude-sub`, then `piv do` for a build and a review |
| pi through Google (`free-api`) | both live runs were red | **live** `piv preset check free-api`, then `piv do` |
| one-key review through OpenRouter | no OpenRouter credits when it was tried (no run id recorded: UNMEASURED) | **live** `piv preset check one-key` |
| the served speed of candidates A, B and C | the tok/s figures are sysop's from 2026-10-06, not from this repo's probe | the probe of P0 measures A's file under the probe's own config, not the served one (section 4.7); B and C have no probe candidate of their own file, so add one (section 4.6), then run the probe |
| a duo of two models on two T4s | code only; the duo probe is built and has not run | the owner's duo run (`P1+P2`, the L5b step in `docs/engines.md`); the render refuses a duo until a measured record exists |
| the seven candidates, P0 to P6 (section 4.7) | none is measured; the revisions of P1 to P6 are pinned at the commits read from Hugging Face metadata (`revision_seen`), not confirmed by a live run; P0's is the pin already held for `qwen3.6-35b-a3b` | one live probe each: the `P0` to `P6` rows of section 5 |
| codex and grok | not measured (section 1) | the steps in section 1 |
| phi and pi-go (section 1, candidate agents) | not installed, no pin in `workers`, no hosted call | the agent-install-probe workflow once its asset pattern is set, then the steps in section 1, candidate agents |
| the effort after `@` | parsed, never sent: no effort flag is measured | none: it is not sent, so there is nothing to measure |
| pi and omp on the five doors `cerebras`, `nvidia`, `mistral`, `together` and `deepseek` | no run has called any of them: the door names and env names are pi's, read locally, and the models each serves are not checked | Not measured by any run. To try one, write a custom preset with a `pi:<door>/<model>` entry (section 3), put it in `PIVOTAL_PRESET_JSON` and name it in `PIVOTAL_PRESET`. Set the door's secret under Settings, Secrets and variables, Actions. The caller must also pass that secret: a repo set up before these doors existed gets the secret lines on its next [`piv upgrade`](REFERENCE.md#piv-upgrade). No model id is measured here: use the id the provider's own list gives |
| the six experimental models (section 7) | no probe has run and no serve has run for any of them; the context and the revision are not confirmed | **live** set `PIVOTAL_PRESET` to `experimental-bonsai` (or another `experimental-*` name) in Settings, then run one task and read the Kaggle output |

## 7. Experimental presets: models nobody has measured

Six presets name a Kaggle model that no probe has measured. The models and their builds are **UNMEASURED**. Statements about the code are read from the code. Statements about a model are attributed to the catalog or to the model's card, and are not checked here unless they say so. No run of these presets is recorded in this repo. They are there to try the models.

A preset is chosen by setting the repo variable `PIVOTAL_PRESET` to its name in Settings, and adding the secrets it lists there (the Kaggle endpoint, as for `free-kaggle`, and `GROQ_API_KEY`, `GEMINI_API_KEY` and `OPENROUTER_API_KEY`).

| Preset | Kaggle model (probe) | File and quant (from the probe candidate) | What the catalog notes say |
|---|---|---|---|
| `experimental-laguna` | `laguna-xs-2.1-q4km` (P5) | `poolside/Laguna-XS-2.1-GGUF`, Q4_K_M | Poolside's own description is agentic software engineering: a vendor claim, UNMEASURED here. |
| `experimental-gemma` | `gemma-4-26b-a4b-ud-iq4-xs` (P2) | `unsloth/gemma-4-26B-A4B-it-GGUF`, UD-IQ4_XS | Not google's QAT file, which is candidate C (`partial`). |
| `experimental-bonsai` | `bonsai-2-27b` (P1) | `prism-ml/Ternary-Bonsai-2-27B-gguf`, Q2_0 | The model card says Q2_0 needs llama.cpp b11556 or later (not checked here); this repo's pin is b11960. The card's quality claim is the vendor's, not ours. |
| `experimental-mellum` | `mellum-2.1-12b-a2.5b-thinking-q4km` (P3) | `JetBrains/Mellum2.1-12B-A2.5B-Thinking-GGUF`, Q4_K_M | The name says thinking output, so the verdict-format test matters most: UNMEASURED. |
| `experimental-lfm` | `lfm2.5-24b-a2b-q4-0` (P4) | `LiquidAI/LFM2.5-24B-A2B-GGUF`, Q4_0 | Licence as the catalog notes give it: LFM Open License 1.0 (custom), not checked here. Read it before any commercial use. |
| `experimental-qwen` | `qwen3.8-27b-ud-iq4-xs` (P6) | `unsloth/Qwen3.8-27B-GGUF`, UD-IQ4_XS | The notes call it dense; its speed is UNMEASURED. It is the comparison for `experimental-bonsai`, which its card says is the same family (not checked here). |

Each one is a single build on its model through `pi`. Its reviewers are `free-kaggle`'s four, in its order: `omp:groq/openai/gpt-oss-120b`, `omp:google/gemini-3.6-flash`, `omp:google/gemini-3-flash-preview`, then `omp:openrouter/google/gemini-3-flash-preview`. The first three are measured in `free-kaggle`'s runs; the OpenRouter one is not. The build is **UNMEASURED**.

What the render does for these models, from the code:

- **Served across both T4s.** One `llama-server` runs with `--split-mode layer` across both GPUs, as every Kaggle model here is. P1 to P4 are probed on one T4 (their probe shape is `single`); the serve runs both. What that difference does to a result is UNMEASURED.
- **The probe's flags.** The llama-server flags `spikes/kaggle_probe.py` passes to every candidate, which the render serves unchanged: `-ngl 99 --split-mode layer --flash-attn on -ctk q8_0 -ctv q8_0`. No probe has run, so their effect is not measured.
- **The probe's file and revision.** The GGUF is the probe candidate's file. `kaggle/pins.json` pins it at the commit read from Hugging Face metadata (`revision_seen`, read 2026-11-24). No live run has confirmed that commit.
- **The context is a pick.** Two slots of 16384 tokens each: the floor `render.py` allows for an agent (`MIN_AGENT_CTX`). The owner accepted it; it has no run of its own. The probe picks its own context from a ladder and has not run, so the served context is **UNMEASURED**.
- **Where it says so.** `piv init` and `piv doctor` print `UNMEASURED: this preset is experimental and serves <model> ...`, and `models-up` prints `models-up: UNMEASURED: ...` before it tries a session.
- **A preset without the flag is refused.** `piv preset check` and `models-up` name the model and refuse it, with the same rule as any other unmeasured candidate.

**Not served.**

- Bonsai's `PTQ1_0` file: **not served**. The catalog notes say it needs a llama.cpp fork (not checked here), and this repo's pin is the upstream build.

## Related

- [docs/engines.md](engines.md): the Live record, the install measurements and the candidates. The source of truth.
- [docs/QUICKSTART.md](QUICKSTART.md): the first run, with the free preset.
- [docs/ARCHITECTURE.md](ARCHITECTURE.md#add-a-preset): the short form of "add a preset" and "add an agent".
- [docs/EXAMPLES.md](EXAMPLES.md#4-your-own-preset): your own preset, with a Claude reviewer.
- [docs/SECURITY.md](SECURITY.md#secrets): which secrets go on which repo.
