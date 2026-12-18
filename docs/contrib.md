# 🛠 Fixes for other people's repos: `target = "upstream"`

> 🧭 [Pivotal](https://github.com/0xctx/pivotal) · [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md)
> · [📖 Reference](https://github.com/0xctx/pivotal/blob/main/docs/spec.md) · **🛠 Upstream fixes**

An agent job with `target = "upstream"` works on someone else's public repository instead of yours. You name the
repo and the issue in a form on your own control repo; the agent fixes it on that repo's code; a second model
reviews it (another maker's when you set both keys); and the branch goes to **your own fork**, with a link to open the pull request. Pivotal never opens the
pull request, never comments upstream, and never claims or assigns the upstream issue. You read the diff and click.
[pivotal-contrib](https://github.com/0xctx/pivotal-contrib) is the ready-made control repo.

## ⚙️ The job

```toml
[jobs.contrib]
agent = "omp"
issue = "contrib"        # the label the form adds
target = "upstream"
per_week = 3             # at most this many prepared fixes a week: 1 to 5, default 5
skills = ["skills/contrib"]
writes = ["**"]
```

A target job starts only from its labelled issue or a `/pivotal` comment on it, by someone with write access to your
control repo. It takes no `goal`, `auto`, `plan`, `tickets`, `store`, `after`, `every` or `changes`. `verify` is optional: an
upstream project's tests usually need network to install their dependencies, which the verify box does not have.
Without `verify`, the prepared description says the tests were not run here, and you run them before you open the
pull request.

## 🧭 What happens

1. **The form.** Two plain fields, `Upstream repository` (owner/name) and `Upstream issue number`. A link or
   `owner/repo#42` is refused: GitHub turns those into references that show on the other issue ("By default,
   references generate a backlink", docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/autolinked-references-and-urls,
   read 2026-12-18).
2. **The plan** reads the upstream repo and issue with the workflow's read token. Nothing starts when the issue is
   closed, assigned or a pull request, when the repo is archived or private, or when the week's `per_week` is used.
   It pins the default branch's commit.
3. **The build** checks out that commit, with no credentials. When the project's CONTRIBUTING, AGENTS.md, AI
   policy or code of conduct refuses AI-assisted contributions, or it has an AI policy file at all, the leg stops
   with "this project does not accept AI-assisted contributions" and nothing is prepared. Otherwise the agent reads
   those rules first, then fixes the issue. The reviewer checks the change against the upstream issue.
4. **Apply** pushes the change as one commit to the branch `pivotal/<number>` on your fork, authored by your login
   with GitHub's noreply address and no trailers. Then it comments on your control issue: what changed, the
   reviewer's verdict, whether tests ran, a **Compare and open the pull request** link, and a prepared description
   in a code block that says it is AI-assisted and reviewed by you. Text Pivotal writes outside that block has no
   issue links or `#` numbers. Inside it, `Fixes #<number>` links the upstream issue once you paste it there.

## 🔑 The token: `CONTRIB_TOKEN`

Only the apply job uses it. No box, agent, verify or MCP server ever gets it: `pivotal.toml` cannot name it in a job's `secrets` (the spec refuses it, `pivotal/spec.py` `HELD`). It needs to push to **your own fork**, nothing else:

1. Fork the upstream repo once in the browser, keeping its name.
2. **Settings** > **Developer settings** > **Personal access tokens** > **Fine-grained tokens** > **Generate new
   token**: Resource owner you, Repository access **All repositories** (or only your forks), Permissions
   **Contents: Read and write**. Add it to the control repo as the secret `CONTRIB_TOKEN`.

Why fine-grained: GitHub lists "contribute to public repos where the user is not a member" as a gap of fine-grained
tokens, and says "Only personal access tokens (classic) have write access for public repositories that are not owned
by you" (docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens,
read 2026-12-18). Pivotal never writes to the upstream repo, only to your fork, which you own, so the narrower token
is enough. Pivotal does not create the fork:
GitHub's fork API page does not say which token permission creating one needs
(docs.github.com/en/rest/repos/forks, read 2026-12-18), so you fork once by hand.

## 👀 What is public

- Your fork and the `pivotal/<number>` branch on it.
- Your control issue and Pivotal's comment on it, when the control repo is public. A private control repo hides
  them, but its runs use your account's Actions minutes.
- Nothing on the upstream repo until you open the pull request yourself.

## ⚖️ Be a good neighbour

GitHub's Acceptable Use Policies forbid "automated excessive bulk activity and coordinated inauthentic activity"
(docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies, section 4, read
2026-12-18). The weekly cap, the stop on a project's AI ban, and the pull request you open yourself keep each fix one
person's considered contribution. Say in the pull request that it was AI-assisted, answer the review yourself, and
close it if the maintainers do not want it.
