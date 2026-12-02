# Troubleshooting by Reason

When a Pivotal run ends, the report comment's first line names a **reason word** (the `why` field in the RESULT). It looks like:

```
🏁 run #42 failed (gate_red) · built by `pi:kaggle/qwen3.6-35b-a3b`, reviewed by `omp:groq/openai/gpt-oss-120b` · next: open the draft PR, read the gate log, and fix it or close it
```

The word in parentheses (`gate_red` above) is the reason. Look it up in the tables below, grouped by the pipeline stage where it originates.

Each entry gives: what it means (one sentence), the most likely cause, and what to do (a command, a setting, or `/pivotal go`).

Some failures have no reason word, because GitHub refuses the caller file (`.github/workflows/pivotal.yml`) before any job
starts. The run then shows 0 jobs and the message "This run likely failed because of a workflow file issue". A caller that an earlier `piv init --no-ci` wrote with an empty `workflows: []` list is refused by GitHub. `piv upgrade you/my-app` rewrites it with no `workflow_run` trigger. `piv doctor you/my-app` reports a repo with no red-main trigger as a Trigger problem; with `--no-ci` that is the expected state, and the file itself is valid.

---

## Trust (ack)

### ack_failed
The run was refused or broke at its start (the issue may have been edited after trust decided).  
**Likely cause:** the issue title or body changed after the `pivotal` label was added, or the labeller lacked write access.  
**Do:** re-add the `pivotal` label, or comment `/pivotal go trusted` if you have write access.

### cancelled
The run was cancelled (by a user or `piv stop`).  
**Likely cause:** someone cancelled the run in the Actions tab, or ran `piv stop`.  
**Do:** re-run when ready, or comment `/pivotal go` on the issue.

### no_result
The pipeline gave no result (the RESULT output is missing or empty).  
**Likely cause:** the publish job did not write a RESULT, or the workflow failed before publish ran.  
**Do:** read the run log and re-run.

### bad_result
The pipeline's result could not be read (the RESULT is malformed, oversized, or not valid JSON).  
**Likely cause:** the publish job wrote an invalid RESULT, or the RESULT was truncated.  
**Do:** read the run log and re-run.

---

## Plan

### plan_failed
The run could not be planned (the plan job did not finish).  
**Likely cause:** the check command failed on the base, the issue text is malformed, or the preset is invalid.  
**Do:** read the plan job log; fix the check command (`PIVOTAL_CHECK`), the issue text, or the preset.

### request_too_large
The issue's title or body is too long for one slice.  
**Likely cause:** the issue body exceeds 4000 characters or the title exceeds 72 characters.  
**Do:** cut the body to at most 4000 characters (and the title to 72), then run again.

### regate_scored
The issue's line or footer carries a score, and a re-gate cannot replay a hill-climb.  
**Likely cause:** a re-gate dispatch was sent for a scored run, but re-gates only replay the sealed stack.  
**Do:** run `/pivotal go` again (a new run, not a re-gate).

---

## Build

### build_failed
The build job did not finish.  
**Likely cause:** the agent crashed, the check command failed, the agent produced no patch, or the secret scan withheld the summary.  
**Do:** read the build job log and re-run. A failed agent run also leaves `agent_line:` in the job log and in the slice's `summary.md`: the agent's last non-empty output line, redacted and at most 300 characters. The report job's comment does not show it. If a secret's fragments of 12 bytes or more (raw, hex, base64) still appear in the log after redaction (for example one printed across lines), the line is withheld. The summary's `agent log:` section keeps its older full-form check, so it can still show a secret split across lines.

### agent_no_output
The agent printed nothing and changed nothing.  
**Likely cause:** the model endpoint returned an empty response, the prompt was malformed, or the agent CLI exited silently.  
**Do:** check the entry's endpoint (for a Kaggle entry, the models-up job's session) and re-run.

### score_low
The score is below the target.  
**Likely cause:** the change did not meet the score target set on the issue (`piv do --score CMD --target N`, or the score lines of the issue's footer).  
**Do:** raise the score by hand, or re-run with a clearer goal.

### below_best
This round met the target but an earlier round scored higher, so that one stays the draft PR.  
**Likely cause:** a hill-climb run produced a better-scoring round earlier; the current round is kept back.  
**Do:** read the best draft PR, then merge or close it yourself.

### no_route
No model in the preset could run.  
**Likely cause:** all build entries are skipped (missing secrets, rate limits, endpoint down, or not installed).  
**Do:** check the secrets and the preset with `piv doctor`.

### no_secret
The first model of the preset has no secret in this repo.  
**Likely cause:** the required API key for the preset's first build entry is not set as a secret.  
**Do:** set it with `piv init` or fix the preset, and check with `piv doctor`.

### agent_error
The agent failed (non-zero exit or crash).  
**Likely cause:** the agent CLI returned an error, the model rejected the request, or the environment was misconfigured.  
**Do:** read the run log and re-run. Owner's observation, not measured here: L1 run 46707773182 ended with a Gemini 503, `This model is currently experiencing high demand` (status UNAVAILABLE), which the owner reads as transient. How often Gemini answers 503 is **UNMEASURED**. Owner's observation, not measured here: L1 run 46710007405 was refused by Groq with a 413 that names a limit of 8000 tokens per minute against 10978 requested, which the owner reads as a free key's limit. The free-tier rate is **UNMEASURED**. See [MODELS](MODELS.md#limits).

### secret_in_patch
The agent put a secret into its patch and the patch was discarded.  
**Likely cause:** the model output contained a literal API key or token that the secret scan caught.  
**Do:** rotate that secret now.

---

## Review

### review_failed
The review job did not finish.  
**Likely cause:** the reviewer agent crashed, the review format was invalid, or the review job timed out.  
**Do:** read the run log and re-run.

### review_rejected
The reviewer answered NEEDS FIXES on the patch.  
**Likely cause:** the review verdict was `verdict_needs_fixes`; the change did not pass the reviewer's criteria.  
**Do:** open the draft PR and read the review verdict before deciding.

### verdict_missing
The draft PR is open and its review left no verdict.  
**Likely cause:** the review job did not produce a verdict file, or the verdict artifact is missing.  
**Do:** read the draft PR, or re-run for a review.

### verdict_invalid
The draft PR is open and its review verdict could not be read.  
**Likely cause:** the verdict file is malformed, not JSON, or fails schema validation.  
**Do:** read the draft PR, or re-run for a review.

### verdict_stale
The draft PR is open and its review verdict is for another round or base.  
**Likely cause:** the verdict's `round` or `base_sha` does not match the current slice.  
**Do:** read the draft PR, or re-run for a review.

### verdict_wrong_sha
The draft PR is open and its review verdict is for another patch.  
**Likely cause:** the verdict's patch sha256 does not match the slice's patch.  
**Do:** read the draft PR, or re-run for a review.

### verdict_files
The draft PR is open and its review verdict names other files than the patch changes.  
**Likely cause:** the verdict's `files` list differs from the files the slice actually changes.  
**Do:** read the draft PR, or re-run for a review.

### verdict_wrong_builder
The draft PR is open and the review verdict is for a patch of another builder.  
**Likely cause:** the verdict's `built_by` does not match the slice's builder.  
**Do:** read the draft PR, or re-run for a review.

---

## Gate (assemble + gate)

### assemble_failed
The patches could not be assembled.  
**Likely cause:** the assemble job could not read slice artifacts, the land.json is invalid, or the bundle hash mismatched.  
**Do:** read the run log and re-run.

### gate_failed
The gate job did not finish.  
**Likely cause:** the check command failed, the gate job timed out, or the gate artifact was not written.  
**Do:** read the run log and re-run.

### gate_red
The check on the change failed (the gate was red).  
**Likely cause:** the test suite or check command failed on the changed code.  
**Do:** open the draft PR, read the gate log, and fix it or close it.

### gate_none
No check ran on the change (the repo has none or it did not run).  
**Likely cause:** `PIVOTAL_CHECK` is not set, or the check workflow did not trigger for the draft PR.  
**Do:** set `PIVOTAL_CHECK`, or read the draft PR and decide yourself.

### baseline_red
The base branch fails its own check.  
**Likely cause:** the default branch is currently red (a test is failing on main).  
**Do:** fix the base, then re-run.

### already_green
The repo's check passes on the base; the CI run that failed may be a different job and may still be red.  
**Likely cause:** an incident was filed for a red CI run, but the base is now green (the failing job may be unrelated).  
**Do:** read this draft before closing the incident.

### gate_dirty
The check on a replayed head changed the tree or its commit.  
**Likely cause:** the gate job modified files during the check (e.g., a linter that auto-fixes).  
**Do:** read the gate log, then re-run the issue.

### gate_invalid
A gate artifact of the stack is not the gate's own file for its head.  
**Likely cause:** the gate artifact was corrupted, mismatched, or not produced by the gate job for that commit.  
**Do:** re-run the issue.

### gate_missing
A gate artifact of the stack is missing (its gate job did not finish).  
**Likely cause:** the gate job failed or was skipped for one of the stacked slices.  
**Do:** re-run the issue.

### gate_other
A gate artifact names another slice than the one it is for.  
**Likely cause:** the gate artifact's `id` field does not match the slice it was downloaded for.  
**Do:** re-run the issue.

---

## Publish

### publish_failed
The result could not be published.  
**Likely cause:** the publish job crashed, the GitHub API failed, or the RESULT could not be written.  
**Do:** read the run log and re-run.

### conflict
The change conflicts with the base or the stack.  
**Likely cause:** the base branch moved, or another slice in the stack changed the same files.  
**Do:** rebase the draft PR or re-run after merging; if a draft PR is open it is unchecked against the stack.

### workflow_change
The change edits workflow files, which Pivotal never lands.  
**Likely cause:** the agent modified a file under `.github/workflows/`.  
**Do:** review and apply it yourself.

### ready_failed
The pull request holds the fix, but it could not be marked ready for review.  
**Likely cause:** the GitHub API call to mark the PR ready failed (permissions or network).  
**Do:** mark it ready yourself, or re-run publish.

### fix_round
A fix round passed its gate and its review, and the draft PR now holds the fix.  
**Likely cause:** a NEEDS FIXES verdict triggered a fix round dispatch, and the new round passed.  
**Do:** read it, then merge it or mark it ready; a fix round never lands by itself, and a stack conflict that started it is not rechecked.

### stack_differs
The patch applied on the base but makes another change on the stack.  
**Likely cause:** the slice's commit on the stack produces a different diff than on the base (an earlier slice moved code).  
**Do:** the draft PR holds it, read it and rebase it yourself.

### multi_commit
The patch is more than one commit, which the stack does not take.  
**Likely cause:** the agent produced multiple commits; the build job squashes but a candidate may still have several.  
**Do:** the draft PR holds it, read it, then merge or close it yourself.

### max_rounds
The fix rounds ran out.  
**Likely cause:** the hill-climb or fix rounds reached `MAX_ROUNDS` without meeting the target.  
**Do:** open the best draft PR and finish it by hand.

### no_stack
The draft PR is open and nothing has reviewed or checked it.  
**Likely cause:** the slice was a draft from the start (no stack), so no gate or review ran.  
**Do:** read it, then merge or close it yourself.

### pr_closed
The draft PR was closed or merged earlier and is not open.  
**Likely cause:** someone closed or merged the draft PR outside of Pivotal.  
**Do:** reopen it by hand; a new run cannot open another for the same commit.

### branch_stale
A closed PR left its branch `pivotal/issue-<n>/<slice>` at an older commit and Pivotal never forces.  
**Likely cause:** a previous draft PR was closed but its branch was not deleted.  
**Do:** delete that branch, then re-run.

### candidate_only
A candidate outside any stack was found and nothing was published for it (a hand-made land.json).  
**Likely cause:** the assemble job produced only candidates with no draft or stacked slices.  
**Do:** read the run log.

### not_landable
No slice of the stack passed the gate (a check, a review, or the baseline).  
**Likely cause:** every slice failed the gate, review, or baseline check.  
**Do:** nothing was landed; the draft stack PR holds it, read the gate and review artifacts of the run.

### partial_land
Only the first slices of the stack passed the gate and they are on the default branch.  
**Likely cause:** a prefix of the stack passed all checks, but later slices did not.  
**Do:** read the run log and re-run for the rest.

### partial_land_ready
The first slices of the stack are on the default branch and a READY stack PR at the tip holds the slices that did not pass the gate.  
**Likely cause:** the landable prefix was pushed, but the remaining slices need a review or gate pass.  
**Do:** mark it as a draft or close it before anyone merges it, then re-run for the rest.

### partial_stack_ready
The stack PR holds slices that did not pass the gate and is marked ready.  
**Likely cause:** the stack PR was marked ready but contains slices that failed the gate.  
**Do:** mark it as a draft or close it before anyone merges it; whatever passed is on the default branch or in that PR.

### partial_stack
Only the first slices of the stack passed the gate and the stack PR holds just those.  
**Likely cause:** a prefix passed, the rest did not, and the stack PR was created for the passing prefix only.  
**Do:** merge it, then re-run for the rest.

### untrusted_stack
A stranger started this run, so the stack PR is a draft and nothing was landed or sealed.  
**Likely cause:** the issue was labelled by someone without write access, or the author lacks write access.  
**Do:** read it, then merge or close it yourself.

### seal_failed
The change was landed or opened but the `pivotal/gate` check could not be created.  
**Likely cause:** the GitHub API call to create the check run failed (permissions, network, or the commit is not in the app's suite).  
**Do:** read the run log; the land job will not trust it without the seal.

### stack_pr_draft
The stack passed the gate but its PR exists as a draft.  
**Likely cause:** the stack was ready but the PR was created as a draft (e.g., level is `prepare` or `ask`).  
**Do:** mark it ready for review yourself, then merge it.

### pr_differs
A pull request for the branch is already open at another commit than this run's.  
**Likely cause:** a previous run opened a PR for the same branch but a different head commit.  
**Do:** close it, then re-run.

### branch_differs
The branch `pivotal/issue-<n>/<slice or stack>` exists at another commit and Pivotal never forces.  
**Likely cause:** a stale branch from a previous run was not deleted.  
**Do:** delete it or rename it away, then re-run.

### push_rejected
GitHub rejected the push of the branch (it appeared since the check, or a rule blocks it).  
**Likely cause:** branch protection, a merge queue, or a concurrent push moved the branch.  
**Do:** look at the branch and the rules, delete a stale branch, then re-run.

### gh_failed
`gh` could not list or open the pull request.  
**Likely cause:** the token lacks `pull-requests` permission, GitHub is down, or the API rate limit was hit.  
**Do:** check the token's pull-requests permission and that GitHub is up, then re-run.

### ff_unknown
The push to the default branch got no answer and the branch could not be read afterwards.  
**Likely cause:** network failure during the fast-forward push; the push may have succeeded silently.  
**Do:** look at the default branch before anything else, then re-run.

---

## Land (re-gate)

### regate_changed
A slice's diff differs on the new base, so the stack was not sealed.  
**Likely cause:** the replayed slice produces a different patch on the new base.  
**Do:** the regate artifact names the first changed slice; read it, then run the issue again as a new run.

### regate_conflict
The sealed stack conflicts with the new base, so nothing was sealed.  
**Likely cause:** the default branch changed in a way that conflicts with the sealed stack.  
**Do:** resolve the conflict on the default branch, then run the issue again as a new run.

### regate_workflow_change
The replay would change a workflow file, which Pivotal never seals.  
**Likely cause:** the replayed stack includes a change to `.github/workflows/`.  
**Do:** review that change yourself, then merge it or run the issue again.

### regate_internal
The re-gate failed inside the engine before it could decide.  
**Likely cause:** an unexpected error in the regate job (malformed input, missing artifact, code bug).  
**Do:** read the run log and re-run.

### regate_bad_input
The stack or its old base cannot be replayed (the old base is not an ancestor of the new one, or the payload is malformed).  
**Likely cause:** the sealed stack's base is not an ancestor of the current default branch, or the dispatch payload is invalid.  
**Do:** read the run log, then run the issue again as a new run.

### regate_sealed_mismatch
The sealed commit is not the one the stack was sealed at.  
**Likely cause:** the seal on the stack PR points to a different commit than expected.  
**Do:** read the seal on the stack pull request, then run the issue again as a new run.

### regate_drafts
The sealed stack has a slice that never passed its gate, so it cannot be carried onto the new base.  
**Likely cause:** the sealed stack included a draft slice (one that failed its gate).  
**Do:** run the issue again as a new run.

### regate_land_differs
The replayed land.json differs from the sealed one in a field that must not change.  
**Likely cause:** the replay produced a different land.json (e.g., different positions, outcomes, or heads).  
**Do:** read the regate artifact, then run the issue again as a new run.

### regate_sealed_invalid
The sealed land.json or its bundle is not valid, so nothing can be replayed.  
**Likely cause:** the sealed run's artifacts are corrupted or fail validation.  
**Do:** read the run log of the land job that sealed it, then run the issue again as a new run.

### regate_bundle_mismatch
The bundle does not match the sealed land.json, so nothing was sealed.  
**Likely cause:** the bundle's sha256 or size differs from what land.json records.  
**Do:** read the run log, then run the issue again as a new run.

### regate_download_failed
The sealed run's land artifact could not be downloaded, so nothing was replayed.  
**Likely cause:** the artifact expired, was deleted, or the GitHub API failed.  
**Do:** re-run this re-gate.

### regate_failed
The re-gate job did not finish.  
**Likely cause:** the regate job crashed, timed out, or failed to download artifacts.  
**Do:** read the run log and re-run.

### regate_unfinished
The stack replayed unchanged on the new base, but publish has not sealed it, so nothing was sealed or landed.  
**Likely cause:** the re-gate succeeded but the publish job did not run or did not complete.  
**Do:** read the run log.

### regate_seal_invalid
The seal on the sealed commit does not verify, or it names another run.  
**Likely cause:** the `pivotal/gate` check run is missing, was created by another workflow, or names a different run ID.  
**Do:** read the seal on the stack pull request, then run the issue again as a new run.

### regate_issue_mismatch
The re-gate names another issue than the stack it replayed.  
**Likely cause:** the dispatch's issue number does not match the sealed stack's issue.  
**Do:** run the issue again as a new run.

### regate_branch_moved
The stack branch no longer holds the sealed commit, so the replayed stack was not pushed or sealed.  
**Likely cause:** the stack branch was force-pushed or deleted after the seal.  
**Do:** read the stack pull request, then run the issue again as a new run.

---

## A stuck queue

A Kaggle serve kernel that stays queued blocks Kaggle for every run. A run reads a queued kernel as another run's start, so it waits 12 minutes and then skips the Kaggle entries. The run summary shows `kaggle: not ok (queued)`, and `kaggle_why` is `queued`. Every later run does the same until the kernel leaves the queue. Pivotal never cancels or deletes the kernel itself.

**What it means.** The `<you>/pivotal-serve` kernel was still queued when the wait ended, so no model session answered and the Kaggle entries were skipped.  
**Likely cause:** Kaggle's queue is busy, or the kernel is stuck in it. A cold queue has been reported to take about 48 minutes (no run id recorded, UNMEASURED), so a kernel queued only a short time is probably still waiting.  
**Do:**

1. Read the kernel's state: `kaggle kernels status <you>/pivotal-serve`. A kernel that reads RUNNING has started and the job is waiting for its endpoint: leave it.
2. If it still reads QUEUED after a long wait (the reported 48 minutes above, or longer), remove it: `kaggle kernels delete <you>/pivotal-serve`.
3. Read the state again with `kaggle kernels status`. The next run pushes a fresh kernel once the kernel is no longer queued or running. If it still reads QUEUED, the job cannot clear it: the next run waits and skips Kaggle again.
4. Comment `/pivotal go` on the issue to run it again.

**Not measured.** Whether `kaggle kernels delete` clears a kernel that is still queued: the live record does not say. Check step 3 before you assume the queue is clear. Also not measured: what Kaggle answers for a deleted kernel. The job reads a missing kernel as none and pushes. If a run reports `kernel_unreadable` instead, the kernel's status is one the job does not read: check it by hand with `kaggle kernels status`. A run that was waiting on the kernel when you delete it ends `failed`; run the issue again.

The job never deletes a kernel, and it does not retry a push. Any automatic delete waits for a live measurement of the delete.
