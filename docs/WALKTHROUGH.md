# Walkthrough: one idea, one reviewed pull request

Bring an idea of your own, in your own words, and follow it through Pivotal to a pull request that you read and land. This page is the browser path. Its steps are the starter template's three phases, and the [Quickstart](QUICKSTART.md) gives the same path with its commands. A terminal appears only where a step needs one. Each of those is an aside, collected at the end.

## Where this stands

Read this before you start. Every claim here comes from [the live record](engines.md#live-record).

| Part | Status |
|---|---|
| One issue, from its label to a landed commit | **Proven live**: a typo fix in a README (issue #24, run 43711778363). A Kaggle model built it, a model from another vendor reviewed it, and `piv land` merged it. |
| The browser steps in this page | No change has been started from a browser alone. |
| A bigger idea than a typo | Not measured. Your first idea is the first test of one. |
| How long it takes, and what it costs | **UNMEASURED.** The live record has two timings for the parts that wait, listed in [Watch it](#7-watch-it). |

## 1. Start from the template

The starter is a repo made from the template `0xctx/pivotal-starter`. It holds the caller that starts Pivotal, an issue form named Ask Pivotal, a Check workflow, and a `site/` folder that GitHub Pages publishes.

1. Open the template and choose **Use this template**, then **Create a new repository**.
2. Name the repo. For a first idea, make it private: a private repo uses your Actions minutes. A public repo is free, but strangers can file issues on it.

The rest is three phases, done in order: **(a)** once per Kaggle account, **(b)** once per repo, and **(c)** for each change. All three are in the browser.

## 2. Kaggle, once per account

*By inspection, not yet run live.*

The default preset, `free-kaggle`, builds on a Kaggle GPU. You need:

- a Kaggle account, with its username (`KAGGLE_USERNAME`) and an API token (`KAGGLE_API_TOKEN`);
- an ngrok account with its free static domain. The address is `https://` followed by that domain, and it is `PIVOTAL_KAGGLE_URL`. Its authtoken is `NGROK_AUTHTOKEN`;
- a fine-grained personal access token for this repo only, `PIVOTAL_SETUP_TOKEN`, with the repository permissions Secrets and Variables, both Read and write.

Then, in the browser:

1. Settings, then Secrets and variables, then Actions. Add `KAGGLE_USERNAME`, `KAGGLE_API_TOKEN`, `NGROK_AUTHTOKEN`, `PIVOTAL_KAGGLE_URL` and `PIVOTAL_SETUP_TOKEN`, each with its value.
2. Actions, then Kaggle setup, then Run workflow. Leave "rotate" unticked. The workflow makes the endpoint key itself and never shows it. It creates the private dataset `<your username>/pivotal-serve-secrets`, then sets `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` on this repo.
3. In Kaggle, check that the dataset shows as private. The workflow's log says so too, because no Kaggle read reports a dataset's privacy.
4. Delete the `PIVOTAL_SETUP_TOKEN` secret, and revoke the token in GitHub. Add the token again only to run this setup with rotate ticked.

Kaggle may ask you to confirm your account before a notebook gets a GPU and internet access.

The setup stops before any write when a value is missing or malformed, when the dataset already exists, or when you do not own this repo.

## 3. The repo, once

*By inspection, not yet run live.*

In Settings, then Actions, then General, then Workflow permissions, allow GitHub Actions to create and approve pull requests.

In Settings, then Secrets and variables, then Actions, on the Secrets tab, add:

- `GROQ_API_KEY`: a reviewer, from console.groq.com/keys.
- `GEMINI_API_KEY`: a reviewer, from aistudio.google.com/apikey. Gemini's free tier may use what it is sent to improve Google's products, and people may read it. Use a paid key for private code.
- `OPENROUTER_API_KEY`: the last reviewer, billed per token, from openrouter.ai/keys.
- `KAGGLE_USERNAME` and `KAGGLE_KEY`: your Kaggle username, and the API token from section 2 under this name. `KAGGLE_KEY` is the same token as `KAGGLE_API_TOKEN`.

`PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` were set by section 2. Do not add them again.

On the Variables tab, add:

- `PIVOTAL_CHECK` with the value `test -s README.md`. This is the command that gates each change. Read section 4 before you keep it.
- `PIVOTAL_PRESET` with the value `free-kaggle`.

Leave `PIVOTAL_LEVEL` unset. Unset means `prepare`.

In Issues, then Labels, then New label, create these eight names, spelled exactly: `pivotal`, `pivotal:building`, `pivotal:ready`, `pivotal:landed`, `pivotal:blocked`, `pivotal:build`, `pivotal:incident` and `pivotal:docs`. The colours and descriptions do not matter. Without `pivotal:building`, Pivotal refuses to start a run.

In Settings, then Pages, set Source to GitHub Actions before any change reaches the default branch. A failed Pages run on the default branch files an incident. On a free account, Pages needs a public repo.

## 4. Word the idea

An idea builds well when it has three things. The Ask Pivotal form has one box, and it asks for the first two in its own words: "One change, in your own words. Say how to check it, if you can."

1. **One outcome.** Say one thing that changes. "Add a page that lists our opening hours" is one outcome. "Make the site better" is not.
2. **A small first slice.** Ask for the smallest version that shows the idea working. Keep the rest for the next issue (see [Keep going](#10-keep-going)).
3. **An acceptance line the check can run.** One sentence that says how to know the change is right, in terms a command can test: "the site's page lists each day from Monday to Saturday."

The check is one command for the whole repo, the value of `PIVOTAL_CHECK`. Pivotal runs it on the base before a change is built, and again on the change. The starter's `test -s README.md` only proves that the README is not empty. An acceptance line that the starter's check already passes proves nothing. If you want an idea held to its line, set `PIVOTAL_CHECK` to a command that tests that line. The starter's Check workflow is a separate file that runs `test -s README.md` on pushes, so change it to the same command if you want main held to it too.

If the check already fails on the base, the run ends as a draft with the reason `baseline_red`, and nothing is built.

Limits: the issue title is up to 72 characters, and the body is up to 4,000. A longer request ends with the reason `request_too_large`.

Write the idea yourself. Do not paste text from a web page, an email or a client's message into the issue without reading it first: the model that builds the change holds this repo's keys.

## 5. Six ideas

These are wording examples, one for each kind of change. None of them is measured. The live record has one change, a README typo.

1. **A page.** "Add a page to the site that lists our opening hours, Monday to Saturday." Acceptance line: "the site's page lists each day from Monday to Saturday." The check can be a `grep` for each day on that page. The starter's page is the file `index.html` in its `site` folder.
2. **A documentation section.** "Add a Contributing section to README.md that says how to open a pull request." Acceptance line: "README.md has a heading named Contributing." The check can be a `grep` for that heading.
3. **A small function with a test.** "Add a function that formats a whole-number total as a price with two decimals, so 1000 becomes `10.00`, with a test for it." Acceptance line: "the test for 1000 passes and gives `10.00`." The repo needs a test command for the check.
4. **A bug fix.** "The list page crashes when the list is empty. Show 'No items yet' instead." Acceptance line: "a test with an empty list passes and shows 'No items yet'." The repo needs that test.
5. **A data export.** "Export the orders as CSV, with a header row: id, date, total." Acceptance line: "the first line of the export is `id,date,total`." The check reads the export and compares that line.
6. **A chore.** "Add a .gitignore for a Node project that ignores node_modules and .env." Acceptance line: "`.gitignore` names `node_modules` and `.env`." The check can be a `grep` for each name.

A bigger idea is several issues. Each one is a slice, with its own acceptance line, filed after the one before it has landed.

## 6. File the issue

*By inspection, not yet run live.*

1. In the repo, choose Issues, then New issue, then Ask Pivotal.
2. In "What should change", write the idea with its acceptance line.
3. Submit. The form adds the `pivotal` label, and the label starts a run. Pivotal comments on the issue as it goes. Only people with write access to the repo can start one.
4. If no comment appears, the start did not happen. Go back to section 3: the keys, the two variables and the `pivotal:building` label are what a run needs first. A refused comment leaves no sign at all, so check the setup before you file again.

## 7. Watch it

*By inspection, not yet run live.*

The status is the comments on your issue. The first one is a start line like this:

```text
⚡ run #N started (free-kaggle, trusted) · <link to the run>
```

Then the run goes through its stages:

1. **Plan**: Pivotal runs your check on the base, and turns the issue into one slice, checked against the slice rules.
2. **Build**: a Qwen model on Kaggle changes the repo, and your check runs on the change.
3. **Review**: a model from another vendor answers READY or NEEDS FIXES. The free path asks gpt-oss-120b on Groq first, then Gemini.
4. **Assemble, gate and publish**: the change is checked again on a fresh machine, for that exact commit, and a pull request opens.

The run ends in one of three states. The report comment names the state and gives a reason word:

- **ready for you**: a pull request that is green and reviewed. Go to [Land it](#9-land-it).
- **draft**: a pull request kept back from landing. Read it and its review.
- **failed**: the reason is in the comment. See [When a run is red](#8-when-a-run-is-red).

The status is the comments; the pinned status is the fleet issue, described in [Keep going](#10-keep-going).

**How long: UNMEASURED.** No end-to-end time for a walkthrough is recorded. The live record has two figures for the parts that wait. A cold Kaggle start is noted at about 4 to 6 minutes (no run id recorded: UNMEASURED). A cold Kaggle queue has been reported to take about 48 minutes (no run id recorded, UNMEASURED). A warm Kaggle session is reused. Note your own times as you go.

## 8. When a run is red

The report comment's first line names the state and a reason word, such as `gate_red` or `no_route`. Look the word up in [TROUBLESHOOTING](TROUBLESHOOTING.md), which groups the words by the stage they come from. Three cases come up most often:

- **A draft.** The change is kept back. Read the draft pull request and its review. To try again, comment `/pivotal fix` on the issue. That starts a new round from the issue's own text, not from the draft.
- **A red base** (`baseline_red`). The check already fails on the default branch. Fix the default branch first, then file the idea again.
- **A reviewer with no quota.** Free reviewer tiers rate-limit. The review falls through to the next reviewer, and with none left the run stops and nothing lands. Wait, or add a paid key in section 3.

To stop the runs in flight, comment `/pivotal stop` on the issue.

## 9. Land it

1. Read the pull request. Its check passed, and another model reviewed it.
2. Comment `/pivotal land` on the issue. Pivotal lands only the commit it sealed for that issue. The issue gets a "landed" comment and closes.
3. Or merge the pull request yourself.

If the default branch moved after the seal, Pivotal does not push. Nothing lands, the issue stays ready, and the land job goes red with a comment that says why. Re-gating a moved base is built and tested with fakes, not run live. If the issue says the stack was re-sealed, comment `/pivotal land` again. If it names a refusal, nothing was sealed: comment `/pivotal go` to start a new run from the issue's text.

A land made by `/pivotal land` pushes with Pivotal's own token, and GitHub starts no workflow for a push made that way. So the Pages site updates only when you merge the pull request yourself, unless the repo variable `PIVOTAL_DEPLOY_WORKFLOWS` is set to `pages.yml` (the starter's workflow file). The land job then starts each workflow it names on the default branch, once the base holds the sealed commit, and the land comment says so in one line. GitHub's workflow dispatch takes a branch or tag for `ref`, never a sha, so the run builds the default branch's tip when it starts, not the sealed commit. A start that fails never undoes the land, and a name that is not a workflow of the repo is reported, not fatal. A repo whose caller was written before this release must be re-rendered first, since the caller is what pins `land.yml` and its `actions: write`: run `piv init you/my-app --check 'test -s README.md' --update` with the same flags as its first setup. Without that, the variable does nothing and prints nothing. Built and tested with fakes, not run live. [Recipes](RECIPES.md) has the recipes for an app that is deployed rather than a static site.

## 10. Keep going

Filing the next issue is how the project grows, one slice at a time.

- **Land the last change first.** A run starts from the default branch as it stands when the run starts. An unlanded change is not in the base of the next one.
- **Keep a short list of the next ideas,** one outcome each, in the repo or in your notes.
- **Check the result after each landing.** Open the page or the test the acceptance line named, before you file the next idea.

Where the fleet and agent views show the same facts:

- **Labels.** Pivotal sets `pivotal:building`, `pivotal:ready`, `pivotal:landed` and `pivotal:blocked` on each issue, so the Issues tab shows where each one stands.
- **The fleet issue.** In a private fleet repo, `piv fleet setup you/piv-fleet` writes a workflow that keeps one pinned issue, titled "Pivotal fleet", current. It lists what needs you, what is in flight, and the minutes each repo used. It is the pinned status. Its read token (`PIVOTAL_FLEET_TOKEN`) is read-only; the workflow's own token writes only the issue. See [FLEET.md](FLEET.md).
- **An outside agent.** It can read `piv digest --owner you --json` and act on your answer. See [AGENT.md](AGENT.md).

## Terminal asides

Only the second-repo case is needed. The other two are optional.

| When | Command | Why |
|---|---|---|
| Once, for a second repo with the same Kaggle account | `gh piv kaggle rotate you/app1 you/app2 --only` | It replaces the key on every repo that holds it. A repo you leave out keeps the old key, which the endpoint no longer accepts. |
| Optional: a one-line count in your terminal | `gh extension install 0xctx/gh-piv`, then `piv now --owner you` | It prints the agents working, the issues ready for you, and the landed count for today. |
| Optional: the fleet issue | `piv fleet setup you/piv-fleet` | It writes the workflow that keeps the pinned fleet issue current, in a private fleet repo. |

## See also

- [Recipes](RECIPES.md): deploying what lands, and a knowledge base that follows a YouTube channel.
- [Quickstart](QUICKSTART.md): the same path, with the commands.
- [Examples](EXAMPLES.md): recipes and demos.
- [Troubleshooting](TROUBLESHOOTING.md): every reason word.
- [Security](SECURITY.md): what the keys can do, and where they stay.
