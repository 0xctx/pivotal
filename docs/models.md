# 📛 Models you can name

> 🧭 [Pivotal](https://github.com/0xctx/pivotal) · [🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md)
> · [📖 Reference](https://github.com/0xctx/pivotal/blob/main/docs/spec.md)
> · [🤖 Models and keys](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) · **📛 Models you can name**

Write a model in `pivotal.toml` as `"provider/model"` and add the provider's secret under **Settings** > **Secrets and
variables** > **Actions**. The secret is the provider's id in capitals, other characters as underscores, plus
`_API_KEY`: `model = "groq/openai/gpt-oss-120b"` needs `GROQ_API_KEY`.
The workflow passes the keys of Anthropic, Cerebras, Cloudflare, DeepSeek, Gemini, Groq, Mistral, OpenAI, OpenRouter, xAI
and Z.ai by itself; another provider's key needs
[one more line](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-a-secret-with-a-name-of-your-own).

## 🆓 The providers the templates use

| Provider | Secret | Models |
|---|---|---|
| cloudflare-ai | `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID` | `cloudflare-ai/@cf/mistral/mistral-7b-instruct-v0.2-lora`<br>`cloudflare-ai/@cf/qwen/qwen2.5-coder-32b-instruct`<br>`cloudflare-ai/@cf/meta/llama-3.3-70b-instruct-fp8-fast`<br>`cloudflare-ai/@cf/zai-org/glm-4.7-flash`<br>`cloudflare-ai/@cf/google/gemma-4-26b-a4b-it`<br>`cloudflare-ai/@cf/mistralai/mistral-small-3.1-24b-instruct` |
| gemini | `GEMINI_API_KEY` | `gemini/gemini-3.8-flash`<br>`gemini/gemini-4-argon`<br>`gemini/gemini-4-carbon`<br>`gemini/gemini-4-hydrogen`<br>`gemini/gemini-4-neon`<br>`gemini/gemini-3.7-flash`<br>`gemini/gemini-3.1-pro-preview`<br>`gemini/gemini-3.1-flash-lite`<br>`gemini/gemini-3-flash-preview`<br>`gemini/gemini-3.1-flash-tts-preview`<br>`gemini/gemini-2.5-pro`<br>`gemini/gemini-2.5-flash`<br>`gemini/gemini-2.5-flash-lite` |
| groq | `GROQ_API_KEY` | `groq/allam-2-7b`<br>`groq/openai/gpt-oss-120b`<br>`groq/openai/gpt-oss-20b`<br>`groq/qwen/qwen3.8-27b`<br>`groq/openai/gpt-oss-safeguard-20b` |

## 🔎 Every other provider

OmniRoute 3.8.56, the version Pivotal runs, knows 3,310 chat models from 207 providers. Every name is in
[`data/omniroute-models.json`](https://github.com/0xctx/pivotal/blob/main/data/omniroute-models.json): open it and
press Ctrl+F. Use the id before the slash exactly as it is written there, because the secret is named after it: a short
alias such as `aiml/` reads no key. A listed name is one OmniRoute knows; each provider decides which models your key may
use, and a provider that needs a login instead of a key does not work in Pivotal.

In a list, a wrong name is skipped for the next model. Alone, it fails the job, and the 🧭 Pivotal inbox issue says to
check the key and the model name. Claude through your Claude plan does not use these names: see
[🟠 Use Claude](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#9--use-claude-your-plan-an-api-key-or-through-omniroute).
