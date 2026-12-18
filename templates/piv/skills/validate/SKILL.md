---
name: validate
description: Prove the change works before you finish, the way the verify box will check it.
---

# Validate

An agent here works in a sealed box and cannot ask questions, so every question becomes a written assumption.

`sh scripts/validate.sh` is the gate: lint (no inline script, no HTML written from data), the tests in `tests/`, the
build into `_site/`, advice on SQL, and the page opened in Chromium with a screenshot. Pivotal runs it again in a
box with no network and no secrets; a pull request opens only when it passes.

- Add or change a test in `tests/` for each behaviour you add, and see it fail before your change.
- Run `sh scripts/validate.sh` before you finish. Where your box has no Chromium, `PIVOTAL_NO_BROWSER=1` skips
  only the screenshot step; the verify box always runs it.
- Never edit `scripts/validate.sh` or the checks it runs to make them pass: fix the code. No job here may write it.
- Finish with a short summary: what you built, how you checked it, and anything you did differently from the plan.
