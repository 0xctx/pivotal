# Pivotal starter

Label an issue and Pivotal opens a pull reqeust for it. A model builds the change, a different model reviews it, your check gates it, and you say "land".

Pivotal's jobs run on GitHub's machines and its default model runs on Kaggle, so nothing runs on your computer. Setup has three phases, and you do them in order: (a) once per Kaggle account, (b) once per repo, (c) for each change. Setup is in the browser, except two cases that need one terminal command: a second repo for the same Kaggle account, and a repo an organisation owns (see the end of (a)).

## (a) Once per Kaggle account

*By inspection, not yet run live.*

The default preset, `free-kaggle`, builds on a Kaggle GPU. You need a Kaggle account and a free ngrok domain. In the browser:

1. Sign in at kaggle.com and note your username (`KAGGLE_USERNAME`). Create an API token from your account settings; that token is `KAGGLE_API_TOKEN`. Kaggle may ask you to confirm your account before notebooks get a GPU and internet access (not checked here).
2. Sign up at ngrok.com. Claim its free static domain and copy the authtoken (`NGROK_AUTHTOKEN`). The domain as an address starts with `https://`, for example `https://pivotal-serve.ngrok-free.app`; that address is `PIVOTAL_KAGGLE_URL`.
3. Make a fine-grained personal access token for this repo only, which the steps below call `PIVOTAL_SETUP_TOKEN`. Give it the repository permissions Secrets and Variables, both Read and write; Metadata: Read comes with them. The run's own token cannot set repository secrets, so the setup needs this one.
4. Settings, then Secrets and variables, then Actions, then the Secrets tab. Add `KAGGLE_USERNAME`, `KAGGLE_API_TOKEN`, `NGROK_AUTHTOKEN`, `PIVOTAL_KAGGLE_URL` and `PIVOTAL_SETUP_TOKEN`, each with its value.
5. Actions, then Kaggle setup, then Run workflow. Leave "rotate" unticked. The run makes the endpoint key itself and never shows it. It creates the private Kaggle dataset `<your username>/pivotal-serve-secrets`, then sets `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` on this repo. Its last line names those two secrets when both are set.
6. Confirm in Kaggle that the dataset shows as private. The run's log says so too: no Kaggle read reports a dataset's privacy.
7. If you do not expect to rotate the key, delete the `PIVOTAL_SETUP_TOKEN` secret and revoke the token in GitHub. Add the token again only to run Kaggle setup with rotate ticked.

The run stops before any write when a value is missing or malformed, when the dataset already exists (run it again with rotate ticked to replace the key), or when you do not own this repo. The endpoint is set only for its owner. Check Kaggle's terms yourself; these docs do not read them.

A second repo for the same Kaggle account cannot use this run. It finds the dataset, and a rotate from it would give this repo the new key and leave the first repo on the old one. Replace the key for every repo that holds it in one terminal command: `gh piv kaggle rotate you/app1 you/app2 --only`. Each repo you leave out keeps the old key, which the endpoint no longer accepts. For a repo an organisation owns, the run refuses; `gh piv kaggle setup --mine my-org my-org/app` from a terminal counts that organisation's repos as yours.

## (b) Once per repo, in the browser

*By inspection, not yet run live.*

This phase needs no terminal. The two endpoint secrets came from (a).

1. Settings, then Actions, then General, then Workflow permissions: tick "Allow GitHub Actions to create and approve pull requests".
2. Settings, then Secrets and variables, then Actions, then the Secrets tab. Add these:
   - `GROQ_API_KEY`: a reviewer, from console.groq.com/keys.
   - `GEMINI_API_KEY`: a reviewer, from aistudio.google.com/apikey. Gemini's free tier may use what it is sent to improve its products, and people may read it. Use a paid key for private code.
   - `OPENROUTER_API_KEY`: the last reviewer, billed per token, from openrouter.ai/keys.
   - `KAGGLE_USERNAME` and `KAGGLE_KEY`: your Kaggle username and the same API token you gave `KAGGLE_API_TOKEN` in (a). Pivotal starts the Kaggle session with them, and reads the token under this name.
   - `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY`: already set by the run in (a). Do not add them again.
3. The same page, the Variables tab. Add these two:
   - `PIVOTAL_CHECK` with the value `test -s README.md`. It is the command that gates each change. Pivotal starts no run without it.
   - `PIVOTAL_PRESET` with the value `free-kaggle`. Pivotal starts no run without it.
   Leave `PIVOTAL_LEVEL` unset: unset means `prepare`.
4. Issues, then Labels, then New label. Create these eight names, spelled exactly: `pivotal`, `pivotal:building`, `pivotal:ready`, `pivotal:landed`, `pivotal:blocked`, `pivotal:build`, `pivotal:incident` and `pivotal:docs`. The colours and descriptions do not matter. Without `pivotal:building`, Pivotal refuses to start a run.
5. Settings, then Pages, then Source: GitHub Actions. Do this before any change reaches the default branch. A failed Pages run on the default branch files an incident.

## (c) For each change

*By inspection, not yet run live.*

1. Issues, then New issue, then Ask Pivotal. Describe one change in your own words. The first one can be: fix the typo in the first paragraph of README.md.
2. Submit. The `pivotal` label starts the run, and Pivotal comments as it goes. Only people with write access or more to this repo can start a run.
3. When the report says the change is ready, a pull request is open. Read it. It has passed your check and a review by another model.
4. Comment `/pivotal land` on the issue to land it. You can also merge the pull request yourself.

The `Check` workflow runs `test -s README.md` on every push, to any branch. A failed run on the default branch files an incident.

To see your site, ask for a change to `site/index.html`, for example: make this page about your bakery. The `Pages` workflow publishes the site/ folder when a change reaches the default branch. Your address is `https://you.github.io/my-app/` with your own owner and repo name. It shows on the run's summary page and on the repo's home page, in the github-pages environment box. A land made by `/pivotal land` pushes with Pivotal's own token, and GitHub starts no workflow for a push made that way. To have a land start the Pages workflow, add the Variables tab's `PIVOTAL_DEPLOY_WORKFLOWS` with the value `pages.yml`: after a land, Pivotal starts that workflow on the default branch and says so in one line on the issue. GitHub's workflow dispatch takes a branch or tag for `ref`, never a sha, so the run builds the default branch's tip when it starts, not the sealed commit. A caller written by an earlier version must be re-rendered first: run `piv init you/my-app --check 'test -s README.md' --update` with the same flags as its first setup. Without that, the variable does nothing and prints nothing. Built and tested with fakes, not run live. Without the variable, merge the pull request yourself to see the site. If a run failed before you set the source in (b), set it, then re-run that run from the Actions tab.

Only GitHub Pages is wired in.

If a run ends red, the report comment gives a reason word, and the reason is explained in [TROUBLESHOOTING](https://github.com/0xctx/pivotal/blob/main/docs/TROUBLESHOOTING.md).

## Before you use it

- Check Kaggle's terms yourself; these docs do not read them.
- Free model tiers rate-limit. A run falls through to the next reviewer, and it can stop.
- Free reviewer tiers may see your code. Use paid keys for private code.

The full guide is the [Quickstart](https://github.com/0xctx/pivotal/blob/main/docs/QUICKSTART.md).
