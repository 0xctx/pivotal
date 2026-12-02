# Concepts: the eight nouns

This page names the eight nouns a beginner meets first. Each is two sentences; the level ladder is a table; one text diagram shows the whole flow; and the last section says what Pivotal never does.

## The eight nouns

### Repo

A project Pivotal manages. It carries the `pivotal` topic, one caller workflow file (`.github/workflows/pivotal.yml`), and the variables and secrets its preset needs.

### Issue

One unit of work: a label (`pivotal`), a `piv do` command, or a red `main` CI run. The issue's text is the brief the model builds from.

### Run

One pipeline execution: build → review → assemble → gate → publish → report. It posts one comment at the start and one at the end.

### Level

How much happens without you: `watch` · `ask` · `prepare` · `land`. The default is `prepare`. Set it with `piv level REPO LEVEL` or the variable `PIVOTAL_LEVEL`.

| Level | What starts | What the pipeline does | What you do |
|-------|-------------|------------------------|-------------|
| `watch` | label or comment | posts the waiting comment, does nothing else | nothing |
| `ask` | label or comment | posts the waiting comment, does nothing else | nothing |
| `prepare` | label or comment | builds, reviews, gates, opens a draft PR | comment `/pivotal land` to land |
| `land` | label or comment | builds, reviews, gates, opens a ready PR, lands it | nothing |

### Preset

Which models, per role, in fall-through order. A preset has a `build` tier and a `review` tier; each tier is an ordered chain of entries like `pi:kaggle/qwen3.6-35b-a3b`. The first entry with its secret set runs; the rest are visible `fell_back:` lines. Shipped presets: `free-kaggle`, `free-api`, `one-key`, `claude-sub`, `kaggle-haiku`, `recommended`.

### Seal

Proof a commit passed the gate and the review. The seal is a check run named `pivotal/gate` on the commit, created by the `publish` job. The land job verifies it before any fast-forward or merge.

### Report

What a run did: who built it, who reviewed it, what fell back, what it cost (runner minutes, Kaggle minutes). It is the final issue comment and the PR body.

### Fleet

Every repo with the `pivotal` topic under one owner or org. The fleet view is a pinned issue named "Pivotal fleet" in a private fleet repo, rewritten every 3 hours by `piv digest --publish`.

## The level ladder

```
watch  ── nothing runs, only the waiting comment
ask    ── nothing runs, only the waiting comment
prepare ── build, review, gate, draft PR (you land)
land   ── build, review, gate, ready PR, auto-land
```

## Text diagram

```
your phone / laptop ──── piv · /pivotal comments · GitHub app
       │                         │
       ▼                         ▼
fleet repo (private)         every managed repo: caller pinned to engine SHA
  fleet.yml every 3h ──reads──► issues · PRs · runs · check runs (GraphQL ×50)
  pinned issue "Pivotal fleet"   │ label / piv do
  (one fleet repo per owner)     ▼
                         trust → ack → plan → models-up → build → review → assemble → gate → publish → report
                                                      │ Kaggle · Groq · Gemini (fall through)
                         land ── base moved? → pivotal-regate → replay → exact-diff check → gate → re-seal
```

## What Pivotal never does

- Runs a server, daemon, database, dashboard or hosted page.
- Deploys your code: each repo's own CI and host do that.
- Manages secrets for you: repo secrets stay in the repo.
- Acts on Dependabot PRs: they are the repo's own concern.
- Posts, chats or runs a personal agent inside Pivotal.
- Uses AI in the control plane: the digest, the fleet issue and the re-gate decision are code.
- Builds agy: it is cut.