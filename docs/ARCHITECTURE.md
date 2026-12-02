# Architecture: jobs, artifacts, trust, extensions, tests

This page is for contributors. It names every job in `factory.yml` with what it reads, writes, and which permission it holds; the artifacts that flow between jobs; the trust model in five lines; the extension points; and the test layers.

## Factory jobs

The reusable workflow `.github/workflows/factory.yml` has ten jobs. Each job checks out the engine at the caller's pinned `engine_sha` and runs only the engine code for that job. `workflow_call` inputs and `needs` outputs wire them together.

| Job | Reads | Writes | Permission | Token in step | Runs repo code / model output? |
|-----|-------|--------|------------|---------------|-------------------------------|
| ack | issue, label, kind, trusted, preset, level | comment, label `building`, incident issue | issues: write | yes (write) | no |
| plan | issue, base commit, preset, level, kind | `base_sha`, `context_sha`, `baseline`, `matrix`, `round`, `issue_pin`, `plan_why`, `kaggle_needed`, `kaggle_model`, `line`, `reviewer`, `level`, `score`, `target`, `scores` | contents: read, issues: read | yes (read, decide step) | yes: baseline step runs repo's check |
| models-up | plan's `kaggle_model`, `kaggle_ok` | `kaggle_ok`, `kaggle_why` | contents: read | no | no |
| build | slice spec, base commit, preset, line, secrets (per slice) | slice artifact: `result.json`, `slice.patch`, summary | contents: read | no | yes: agent, setup, check |
| review | slice artifact, base commit, preset, line, secrets (per slice) | review artifact: `verdict`, `review.md`, `reviewed_by` | contents: read | no | yes: model |
| assemble | all slice artifacts, all review artifacts, base commit, matrix, baseline, kind | `land` artifact: `land.json`, `pivotal.bundle` (stack) | contents: read | no | no |
| gate | `land` artifact, base commit, check command (per stack slice) | gate artifact: `gate.json` | contents: read | no | yes: repo's check |
| regate | sealed run's `land` artifact, moved base, dispatch payload | `regate` artifact: `regate.json`; on success: `land` artifact (replayed stack) | actions: read, contents: read | yes (read, fetch step only) | no |
| publish | `land` artifact, all gate/review/slice artifacts, kind, trusted, level | pushes base (fast-forward), opens stack/draft PRs, creates `pivotal/gate` seal | actions: read, checks: write, contents: write, pull-requests: write | yes (write) | no |
| report | all job results, run's jobs for minutes | final comment, labels, ntfy, step summary | actions: read, issues: write | yes (read jobs, write comment) | no |

The `land` job is in `.github/workflows/land.yml` (reusable, called by `/pivotal land`):

| Job | Reads | Writes | Permission | Token in step | Runs repo code / model output? |
|-----|-------|--------|------------|---------------|-------------------------------|
| land | PR, seal check run, base commit, artifacts, `PIVOTAL_DEPLOY_WORKFLOWS` | merges PR (API, pinned to sealed commit), updates issue, dispatches the named deploy workflows on the default branch | actions: write, checks: read, contents: write, issues: write, pull-requests: write | yes | no |

## Artifacts

Each artifact is a directory uploaded with `actions/upload-artifact` and downloaded by the next job. The engine validates every artifact before use (size-capped, regular files only, schema-checked). A missing or malformed artifact is a failure, never success (F5).

| Artifact | Producer | Consumer | Contents |
|----------|----------|----------|----------|
| `plan` | `plan` (outputs) | `build`, `review`, `assemble`, `gate`, `publish`, `report`, `regate` | `base_sha`, `context_sha`, `baseline`, `matrix`, `round`, `issue_pin`, `plan_why`, `kaggle_needed`, `kaggle_model`, `line`, `reviewer`, `level`, `score`, `target`, `scores` |
| `slice-<id>` | `build` | `assemble`, `publish` | `result.json` (build_ok, fell_back, secret_scan), `slice.patch` (if ok), summary (redacted) |
| `review-<id>` | `review` | `assemble`, `publish` | `verdict` (READY/NEEDS FIXES/...), `review.md`, `reviewed_by` |
| `land` | `assemble` / `regate` | `gate`, `publish`, `regate` (fetch) | `land.json` (classification, stack, positions, gate_matrix, carried_pin), `pivotal.bundle` (git bundle of stack) |
| `gate-<id>` | `gate` | `publish` | `gate.json` (green, head_unchanged, tree_clean, check_log) |
| `regate-<issue>` | `regate` | `publish` (for record) | `regate.json` (outcome, head, replayed, reason) |
| `seal` | `publish` (check run) | `land` (verifier) | check run `pivotal/gate` on the commit, with the run id and artifacts |

The `land.json` schema (engine/assemble.py, engine/gate.py):

```json
{
  "schema": 2,
  "issue": 123,
  "issue_pin": "sha256...",
  "base_sha": "abc...",
  "kind": "go",
  "round": 0,
  "slices": [
    {"id": "a", "status": "ok", "verdict": "READY", "reviewed_by": "claude:anthropic/sonnet", "head": "def..."}
  ],
  "positions": ["a"],
  "gate_matrix": ["a"],
  "has_stack": true,
  "land_sha256": "sha256-of-land.json"
}
```

The `gate.json` schema (engine/gate.py):

```json
{
  "schema": 1,
  "id": "a",
  "green": true,
  "head_unchanged": true,
  "tree_clean": true,
  "check_log": "..."
}
```

The `verdict` schema (engine/review.py):

```json
{
  "schema": 1,
  "verdict": "READY",
  "reason": "...",
  "findings": [...]
}
```

## Trust model (five lines)

1. The caller's `trust` job decides `trusted` before any secret is passed: a label is trusted only when the labeller **and** the issue author both have write access; a comment is trusted only from a writer; `/pivotal go trusted` lets a writer approve a stranger's issue (the issue text is pinned by SHA-256).
2. The trusted caller job (`factory-trusted`) receives every Pivotal secret it names: sixteen, plus eight for the second and third Kaggle accounts (docs/SECURITY.md); the untrusted caller job (`factory-untrusted`) receives only four free secrets (`GEMINI_API_KEY`, `GROQ_API_KEY`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_URL`).
3. A job that runs model output or repo code (`plan` baseline, `build`, `review`, `gate`) holds **no GitHub write permission** and **no GitHub token** outside its checkout steps, which take the default read-only token with `persist-credentials: false` (F1).
4. Untrusted text (issue body, slice goals, patches, summaries, findings, artifact contents) reaches scripts only through `env:` and files, never inside `${{ }}` in a `run:` step (F2).
5. Fail closed: a missing or malformed plan, verdict, result, gate or seal is never landable (F5).

See [docs/SECURITY.md](SECURITY.md) for the full permission tables, secret flow, landing rules and limits.

## Extension points

### Add a line

A line is a custom build configuration. Create `lines/<name>.json` with `name`, `summary`, `prompt` and `gate`, and optionally `preset` and `request`; a `score` key is refused, because no scorer is wired. The line label `pivotal:<name>` is admitted by `trust.py` only for the three built-in lines (`build`, `incident`, `docs`); a custom line label alone never triggers a run. Add prompts under `engine/prompts/<name>/` if the line needs them. The `plan` job reads `PIVOTAL_PRESET_JSON` (which carries the line's preset) and `engine/lines.py` validates the file.

### Add a preset

Create `presets/<name>.json` with `name`, `summary`, `kaggle` (optional), `tiers` (`build` and `review` arrays of entry specs), and `measured` (list of entry specs T0 measured). Run `piv preset check --all` (or `piv preset check <name>`) to validate: it checks the schema, that every entry's worker/door/model is known, that the cross-vendor rule holds (each build entry has a review entry from a different vendor), and that `measured` entries exist in a tier. A preset not checked is refused at plan.

### Add an agent

An agent is a worker (CLI) that can be routed. To add one:
1. Add the worker's doors to the `workers` table of `engine/doors.json` (read as `WORKER_DOORS`), and the worker to `engine/route.py`: `WORKER_VENDOR`, `MEASURED_WORKERS`, `SPEC` regex.
2. Add a pin to `engine/setup/pins.json` with `npm`/`url`, `version`, `bin`, `platform`, `sha256` (for URL installs), and `node_min` if needed.
3. Run a measured headless probe (`spikes/headless_probe.sh <worker>`) before any shipped preset names it. The probe must print the measured flags (today `-p --model <id>`) and exit 0. An unmeasured worker is refused by the probe and must not be guessed into a shipped preset.

## Test layers

Pivotal's tests are hermetic: no network, no real GitHub, no real model, no live `/proc` sweep.

### Fake CLIs (`test/fakecli.py`)

Writes fake agent CLIs (`claude`, `pi`, `omp`, `agy`, `codex`, `grok`) that tests run as real subprocesses. Each fake accepts the measured flags (`-p --model <id>`), reads the prompt from stdin or a file, and writes a canned response to stdout. The probe (`spikes/headless_probe.sh`) runs the same flags against the real CLI and the fake; both must pass.

### Fake hub (`test/fakehub.py`)

A stateful fake `gh` that implements the API surface the engine uses: `gh api` for issues, PRs, runs, jobs, check runs, check suites, artifacts, variables, secrets, labels, comments; `gh run download`; `gh pr create/view/merge`; `gh workflow run`. It enforces strict flag tables checked against the real `gh <cmd> --help`. A test that uses an unknown flag fails.

### Sandbox (`test/sandbox.py`)

Runs the caller (`templates/caller.yml`) and `factory.yml` job by job against the fake hub. Each scenario (`test/test_sandbox.py`) is a sequence: trigger → trust → ack → plan → models-up → build → review → assemble → gate → publish → report (and `land` / `regate` variants). The sandbox asserts the artifacts each job produces, the outputs it writes, and the final state (landed, draft, refused). The T2 scenarios cover: trusted go, untrusted go, fix round, incident, event, regate, land, stop, level watch/ask.

### Unit tests (`test/test_*.py`)

Each engine module has a test module: `test_route.py`, `test_plan.py`, `test_buildjob.py`, `test_reviewjob.py`, `test_assemble.py`, `test_gatejob.py`, `test_publish.py`, `test_land.py`, `test_trust.py`, `test_ack.py`, `test_report.py`, `test_modelsup.py`, `test_job.py`, `test_lines.py`, `test_where.py`, `test_seal.py`, `test_regate.py`, `test_hill.py`, `test_doccheck.py`, `test_notebook.py`, `test_run_suite.py`, `test_factory.py`. They use the fake CLIs and fake hub, never a real provider.

### Docs gate (`test/test_docs.py`, `test/docs.sh`)

Checks that every documented `piv` command parses, every variable/secret/path named in the docs exists in the code or repo, every link fragment targets a real heading, every timed number is an allowed fact (not a measurement), the proven table matches the live record, the permission tables match the workflows, and `doccheck.py` passes (links, code fences, spelling). This is the F9 gate.