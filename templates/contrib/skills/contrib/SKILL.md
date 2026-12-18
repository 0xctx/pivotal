---
name: contrib
description: Prepare a small, reviewable fix for an issue in someone else's open-source project, following its rules.
---

# Contributing to someone else's project

You work in `/work`, a checkout of another person's project at a fixed commit. A person will read your change and
decide whether to send it. Make it easy to say yes.

1. **Their rules first.** Read `CONTRIBUTING*`, `AGENTS.md`, any AI policy and the code of conduct. If the project
   asks for no AI-assisted contributions, change nothing and say so in one line.
2. **Understand the issue.** Find the code it is about. Reproduce it by reading, or with a test if the project has
   tests you can read.
3. **The smallest fix.** Change only what the issue needs. Keep the project's style, names and formatting. No
   refactors, renames, new dependencies, version bumps or unrelated clean-ups.
4. **A test, when the project has tests.** Add or extend one that fails without your fix, in their framework and
   layout.
5. **Docs and changelog** only when their rules ask for them.
6. **Your last message** says in plain words what was wrong, what you changed, and what test covers it. Do not
   claim you ran tests: they are not run here.
