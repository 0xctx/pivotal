# AGENTS.md

Pivotal runs a repo's automation from `pivotal.toml` through one static reusable workflow. Map:

- `pivotal/`: the engine, stdlib Python 3.11+. `cli.py` is the only entry the workflow calls (`plan`, `gpu`, `run`, `store`,
  `apply`, `site`, `check`). `spec.py` is the schema, `plan.py` decides legs, `run.py` runs a leg in boxes, `box.py` handles
  Docker, the router, the gate and the probe, `gate.py` is the egress proxy (runs in its own container), `probe.py`
  is the isolation self-test (runs in a box), `agent.py` holds the omp and Claude Code commands and the review
  verdict, `addons.py` fetches skills by commit and installs MCP servers, `store.py` is the Kaggle-backed store (`kstore.py` runs inside the Kaggle box), `endpoint.py` is the repo's own GPU endpoint (`kgpu.py` runs inside the Kaggle box; `gpu/` holds the Kaggle serve kernel and the Modal app, which run on those hosts), `upstream.py` is a `target = "upstream"` job's checks, pinned checkout and push to your fork, `cloudflare.py` publishes a built site to Cloudflare Workers, `doctor.py` is the setup check and renders the inbox issue, `apply.py` is the only writer, `state.py` the data branch, `scan.py` the secret scan, `gh.py` the REST
  client.
- `.github/workflows/engine.yml`: the reusable workflow (plan, gpu, run, store, apply, pages). `ci.yml` and `dashboard.yml` are this
  repo's own.
- `templates/workflow/pivotal.yml`: the caller each repo installs. `templates/{starter,arcade,tracker,kb,social,profile,awesome,piv,brain,audit,lab,contrib}`:
  the template repos.
- `dashboard/`: the static fleet page. `data/pins.json`: every pin the engine installs (images, agents, Node, the
  router, Wrangler, whose lockfile is `data/wrangler/`); the workflows pin their own actions by commit SHA in place.
  `docs/`: user guidance (`spec.md`, `models.md` and `gpu.md` are generated). `data/gpu-models.json`: the GPU model catalog. `recipes/`: optional outside helpers the templates
  link to (`tick/`: an outside timer, with its node test). `site/pivotal.css`: the shared look the run copies into the root of every built
  site and the dashboard workflow copies into the dashboard.
- `tools/check.py` (the gate), `tools/gendocs.py` (writes docs/spec.md, docs/models.md and docs/gpu.md), `tools/omnimodels.py` (reads the pinned OmniRoute's model catalog into data/omniroute-models.json; needs Docker), `tools/release.py` (builds the engine and template repos to publish), `tools/linkcheck.py` (checks links across the released repos). `test/`: unittest suites, `stub_model.py`.

## Check

`python3 tools/check.py` runs unit tests, ruff, node tests, actionlint, zizmor and the release scan. It prints GREEN or
RED. Docker tests run with `PIVOTAL_DOCKER_TESTS=1 PIVOTAL_TEST_AGENT_CACHE=<dir holding omp-<version>/omp>`. Lint tools:
`python3 -m venv .venv && .venv/bin/pip install actionlint-py==1.7.12.25 zizmor==1.31.1 ruff==0.17.6`.

## Invariants

1. Only apply (and the Pages deploy) hold write permissions; apply runs engine code only.
2. Repo code, agents and verify run only in boxes. The runner host runs engine code. Host git uses a private index,
   no hooks and no fsmonitor.
3. An agent box has no key and no route out except the gate. The isolation probe passes before every agent run, or
   the run fails.
4. Untrusted text reaches steps only through files and `env:`, never `${{ }}` inside `run:`.
5. Fail closed on any missing or malformed spec, result, state, verdict or verify result.
6. Issue and comment triggers need write permission from the API (and the issue author's, for labels). Bots start
   nothing.
7. Every output is scanned for every secret value before upload.
8. Auto-merge only under every condition in `apply.may_merge`.
9. Pins: actions by SHA, images by digest, binaries by sha256, packages by version and hash.
10. The data branch holds fixed-schema fields only. Generated pages have `script-src 'self'` and no raw HTML.

## Rules

- Stdlib only in `pivotal/`, `tools/` and tests. Tests use fakes, never a real provider, GitHub or network.
- Docs are polished user guidance: no roadmap, future-tense or test-status lines. Each provider claim carries a source
  with a read date; leave out a claim you cannot source. Generate tables from code (`tools/gendocs.py`).
- Reproduce a bug as a failing test first. Each file's first line states its job.
- Commit messages name the outcome, with no attribution lines.
