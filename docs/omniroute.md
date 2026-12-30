# 🤖 Models in Pivotal: OmniRoute, fallback lists and free tiers

> 🧭 [Pivotal](../README.md) · [🚀 Guide](guide.md) · [📖 Reference](spec.md) · **🤖 Models** · [📛 Models you can name](models.md) ·
> [🔐 Security](security.md) ·
> [🧩 Templates](https://github.com/0xctx/awesome-pivotal#templates)

**In one minute:** name a model as `"provider/model"` (`groq/openai/gpt-oss-20b`), or group several under a
name in `[models]` and use the name. A list tries its models in order and moves on when one fails or is out of
quota. Each provider needs one secret, named after it (`groq/...` → `GROQ_API_KEY`). One provider is enough to
start. For agents, start with Cloudflare Workers AI, not Groq ([why](#-free-tiers)).

```toml
model = "coder"      # builds; the default for every job
review = "checker"   # reviews each agent change
[models]
coder = ["cloudflare-ai/@cf/zai-org/glm-4.7-flash", "gemini/gemini-3.8-flash"]
checker = ["gemini/gemini-3.8-flash", "cloudflare-ai/@cf/google/gemma-4-26b-a4b-it"]
```

## 🧭 What OmniRoute is

OmniRoute is an MIT-licensed AI gateway: one OpenAI-compatible `/v1` endpoint in front of many providers, with
fallback combos (its name for a list of models), cooldowns and quota tracking (github.com/diegosouzapw/OmniRoute, shown as cheaper-inference/OmniRoute,
README and LICENSE read 2026-12-10). Pivotal starts it fresh in each run that needs a model and keeps no OmniRoute
state between runs.

## 🔧 How a run uses it

1. Start the pinned image (`data/pins.json`: `cheaperinference/omniroute` 3.8.56 by digest) on a network that only
   the gate shares. It gets the key of each provider your models name, as an environment variable, with
   `OMNIROUTE_PROVIDER_ENV_KEYS=true`: "every API-key provider also accepts its canonical `{CANONICAL_ID}_API_KEY`
   variable … The id is uppercased and non-alphanumerics become underscores. Aliases are not names"
   (docs/reference/ENVIRONMENT.md in the pinned image, read 2026-12-12). So write the provider's canonical id in
   model names (`gemini/...`, not an alias).
2. Boot secrets (`JWT_SECRET`, `API_KEY_SECRET`, `INITIAL_PASSWORD`, `STORAGE_ENCRYPTION_KEY`) are random per run.
   OmniRoute refuses a `JWT_SECRET` under 32 characters.
3. Each `[models]` list becomes an OmniRoute combo of the same name, created through `/api/auth/login` and
   `POST /api/combos`. Its strategy is `priority` (the first model first, the next when one fails or is limited)
   unless the list says `strategy = "round-robin"`.
4. The emergency fallback is off (`OMNIROUTE_EMERGENCY_FALLBACK=false`). On by default, it "reroutes failed requests to
   the free `nvidia`/... model" (ENVIRONMENT.md, 3.8.56), a model your repo did not choose.
5. The gate forwards a model call only when it names a model `pivotal.toml` declares: a `[models]` list name, a
   model in one, or a `provider/model` a job names (and a model picked when a run is started by hand). Keyless
   providers OmniRoute enables by itself, its `auto/` combos and any other model are refused with HTTP 403.
6. Tool output is compressed with RTK. The gate drops every `x-omniroute-*` header a box sends (they pin an account,
   skip caches or change compression) and adds `x-omniroute-compression: engine:rtk`. RTK "is OmniRoute's
   command-aware compression engine for terminal and tool output" (docs/compression/RTK_COMPRESSION.md, 3.8.56): it
   keeps a test run's failures and folds the repeated lines. It changes tool results only, never your goal, the
   rules or a diff the reviewer reads. A long, repetitive test log shrinks to a fraction; output with nothing
   repeated stays as it is. Caveman, which rewrites prose, stays off, so the rules keep their exact wording.

### ⚖️ Fallback or take turns

| In `[models]` | Strategy | What happens | Good for |
|---|---|---|---|
| `coder = ["cloudflare-ai/...", "gemini/..."]` | `priority` | the first model answers until it fails or hits a limit, then the next | agents: one model keeps the whole conversation while it can |
| `spread = { models = ["groq/...", "gemini/..."], strategy = "round-robin" }` | `round-robin` | the models take turns, 3 successful calls each (OmniRoute's default sticky batch, routing/AUTO-COMBO.md, 3.8.56) | scripts that make many separate calls: each provider's free limit drains more slowly |

The router is new every run, so the turns start again at the first model each run: round-robin spreads the calls
of one run, not calls across runs.

One key per provider means OmniRoute never rotates keys within a provider.

## ❓ Your questions, answered

- **Is "coder" an OmniRoute setting?** No. It is a name you choose in `[models]`; Pivotal creates an OmniRoute
  combo with that name at the start of each run. Rename it to anything (lowercase letters, digits, dashes) and use the
  new name in `model =`, `review =` or a job's `model`. Avoid `auto`: OmniRoute reserves `auto` and `auto/...` for its
  own routing.
- **More than a builder and a checker?** Yes. Every job may set its own `model` (and agent jobs their own `review`).
  A script with `net = "models"` may call any model by name in each request: `$PIVOTAL_MODEL` is only its default.
  Define up to 20 lists.
- **Other strategies?** Pivotal offers `priority` and `round-robin`. The pinned image's API also accepts
  `fill-first`, `weighted`, `random`, `strict-random`, `least-used` and `p2c` for a combo (docs/openapi.yaml in the
  image, read 2026-12-12). They balance load or score past calls, which a fresh router per run does not have, so
  `pivotal.toml` refuses them. OmniRoute also offers `auto/coding` and other
  `auto/...` models that pick a model for you (docs/routing/AUTO-COMBO.md in the image); the templates name models
  explicitly, so you always know which one answered.

OmniRoute starts in a few seconds. When a call fails, its message names the providers it skipped for lack of a key.

## 🧹 What stays between runs

Nothing. Refreshed OAuth tokens, quota counters and circuit-breaker state are lost when the run ends. Pivotal keeps
its own record of runs that waited on a limit, and retries them. Subscription logins (ChatGPT, Antigravity, Claude and
others) through OmniRoute are not used. OmniRoute's own caution table says Antigravity's terms bar proxies for OAuth
access and Kiro's FAQ bars tools of this kind (FREE_TIERS.md, read 2026-12-10). Your Claude plan works through the
official Claude Code CLI with `agent = "claude"` instead, and Claude models reach OmniRoute with an Anthropic API
key as `anthropic/<model>`: see [🟠 Use Claude](guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute).

## 💸 Free tiers

Per-provider limits change. Read each provider's own limits page. Running free tiers from datacenter runners is allowed or not by
each provider's terms: read them for the providers you use.

What each provider gives free, from its own pages (read 2026-12-29). Numbers change: check the page before you rely
on one.

| Provider (secret) | Free limits | Worth knowing | Source |
|---|---|---|---|
| Google Gemini (`GEMINI_API_KEY`) | per project, shown in Google AI Studio | `gemini-3.8-flash` is free. On the free tier, prompts are "Used to improve our products: Yes" (paid: No), so do not send private text | [pricing](https://aistudio.google.com/docs/pricing), [rate limits](https://aistudio.google.com/docs/rate-limits) |
| Groq (`GROQ_API_KEY`) | per model, per minute and per day, on the console's limits page | a request over the per-minute token limit fails with HTTP 413 (below) | [rate limits](https://console.groq.com/docs/rate-limits) |
| Cloudflare Workers AI (`CLOUDFLARE_AI_API_KEY`, `CLOUDFLARE_ACCOUNT_ID`) | 10,000 Neurons a day, reset 00:00 UTC | `@cf/zai-org/glm-4.7-flash` costs 5,500 Neurons per million tokens in and 36,400 out, so an agent call of 9,000 tokens in and 500 out costs about 68, and a day holds about 147 of them (our arithmetic) | [pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/) |
| OpenRouter (`OPENROUTER_API_KEY`) | `:free` models: 20 a minute; 50 a day, or 1,000 a day once you have bought at least 10 credits | OmniRoute lists only `openrouter/auto`, which picks a model for you, and no `:free` name | [limits](https://openrouter.ai/docs/api-reference/limits) |
| Z.ai (`ZAI_API_KEY`) | GLM-4.7-Flash and GLM-4.5-Flash priced free; no rate limit stated | OmniRoute marks them as training on prompts | [pricing](https://docs.z.ai/guides/overview/pricing) |
| Mistral | none: free mode has no API access, and API calls answer HTTP 402 | not a free route | [tiers](https://docs.mistral.ai/deployment/ai-studio/tier) |
| GitHub Models | none: "As of July 30, 2026, GitHub Models has been fully retired" | there is no keyless model route from Actions | [GitHub docs](https://docs.github.com/en/github-models) |

A per-minute token limit caps a single request too, and Groq's free limits are small for an agent's long requests,
so the templates build with Cloudflare's GLM-4.7-Flash, then Gemini, and review with Gemini, then Gemma 4 on
Cloudflare. Groq serves scripts. A 413 stops an agent run at once with that advice; a 429, 503 or 529 makes it wait
and retry.

### Cloudflare Workers AI, free every day

Free up to 10,000 Neurons a day on the Workers Free plan; past that, calls fail until 00:00 UTC (developers.cloudflare.com/workers-ai/platform/pricing/, read
2026-12-13). Some models need a paid plan (same page). In Pivotal it takes two secrets:

1. On the Cloudflare dashboard, **Workers AI** > **Use REST API** > **Create a Workers AI API Token** > **Create API
   Token**, and copy it (developers.cloudflare.com/workers-ai/get-started/rest-api/, read 2026-12-13). Save it as the secret `CLOUDFLARE_AI_API_KEY`.
2. On the same page, copy the **Account ID** into the secret `CLOUDFLARE_ACCOUNT_ID` (the same secret a
   [Cloudflare site deploy](guide.md#5--publish-a-website) uses).
3. Name a model from [the list](models.md), such as
   `cloudflare-ai/@cf/zai-org/glm-4.7-flash`, alone or in a list.

The inbox's **Set up** names `CLOUDFLARE_ACCOUNT_ID` when the token is there without it. OmniRoute reads both
(PROVIDER_REFERENCE.md: "Requires API Token AND Account ID").

### No-key providers

None of OmniRoute's no-key text providers is usable from a runner: in its PROVIDER_REFERENCE.md (3.8.56) most need a
local CLI login, and DuckDuckGo's terms forbid automated use (FREE_TIERS.md marks it "avoid"). A free key from Groq, Gemini or Cloudflare is the free route.

## 📛 Model names

`provider/model`, as OmniRoute lists them: for example `groq/openai/gpt-oss-20b`, `groq/openai/gpt-oss-120b`,
`gemini/gemini-3.8-flash`. **[📛 Models you can name](models.md)** lists the free providers' models, with the secret
each needs, and links the catalog of the OmniRoute version Pivotal runs. Use the provider's own id before the slash (`aimlapi/...`,
not its short alias `aiml/...`), because the secret is named after it. In a list, a wrong name is skipped for the next
model. Alone, it fails the job, and the **🧭 Pivotal inbox** issue says to check the key and the model name.

---

➡️ **Next:** [🚀 add a key and run an agent](guide.md#3--add-a-model-key-and-run-an-agent) ·
[🕹️ let issues pick the model](https://github.com/0xctx/pivotal-arcade) · [🔐 how keys stay safe](security.md)
