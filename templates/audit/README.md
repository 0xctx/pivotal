# 🛡 Pivotal audit: audit, fix and deploy smart contracts on Base Sepolia

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-audit/generate): your own copy, running in minutes.

**Learn the whole loop on Base's testnet, free and in the browser: Slither finds the flaws, an AI agent proves each
real one with a Foundry test, you fix it, and a deploy you start goes to Base Sepolia only when no proven flaw is
left.** A neon report on GitHub Pages shows every finding and the live contract.

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🚀 Start (all in the browser)

1. **Use this template** > **Create a new repository** (public, so Actions and Pages are free). The template holds
   no key: you add your own to your copy. The first push runs the scan.
2. **Settings** > **Pages** > **Source**: **GitHub Actions**, then **Actions** > **pivotal** > **Run workflow**, type
   `site` in **Job to run now**, to publish the report.
3. For the agents, a model key: **Settings** > **Secrets and variables** > **Actions** > **New repository secret**
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`, or `GEMINI_API_KEY`;
   [🆓 free model keys](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)). Then
   **Settings** > **Actions** > **General** > tick **Allow GitHub Actions to create and approve pull requests**.
   Then run `auditor` once from **Run workflow**, so it triages the first scan.

Then follow the tutorial.

## 🎓 Tutorial: from a broken vault to a contract on Base Sepolia

The demo, [`contracts/Vault.sol`](contracts/Vault.sol), is a small ETH vault with flaws left in on purpose. You
will watch the audit catch one, see the deploy refuse it, fix it, and deploy.

**1. Read the audit.** Open your repo's Pages site (**Settings** > **Pages** shows the address). The
`reentrancy-eth` finding is **High** and its PoC is **exploitable**: the test in
[`test/poc/`](test/poc/S-reentrancy-eth-f8d39f47.t.sol) drained the vault on a fork of Base Sepolia.

**2. Make a deployer key for testnets only.** In your wallet app, add a new account that you use for nothing else,
and export its private key (each wallet's help says where). Never use an account that holds real funds: this key
lives in your repo's secrets and in the deploy job.

**3. Get test ETH.** Send Base Sepolia ETH to that account's address from a faucet. Base lists these
(docs.base.org/base-chain/tools/network-faucets, read 2026-12-17):

| Faucet | What Base's page says |
|---|---|
| [Coinbase Developer Platform](https://portal.cdp.coinbase.com/onchain-tools/faucet) | "0.0001 ETH per claim, up to 1,000 claims per 24 hours" |
| [Chainstack](https://faucet.chainstack.com/) | sign in and pick Base Sepolia; tops up once per network every 24 hours |
| [Alchemy](https://www.alchemy.com/faucets/base-sepolia) | "0.1 ETH once per 24 hours, with no Alchemy account needed"; the wallet needs some ETH and history on Ethereum Mainnet |
| [QuickNode](https://faucet.quicknode.com/base/sepolia) | "one claim per network every 12 hours"; needs "a small mainnet balance" |

A small faucet claim covers a few test deploys; the explorer shows what each one cost.

**4. Add the key.** **Settings** > **Secrets and variables** > **Actions** > **New repository secret**, name
`BASE_SEPOLIA_PRIVATE_KEY`, value the private key (64 hex characters, with or without `0x`).

**5. Try to deploy, and watch it refuse.** **Actions** > **pivotal** > **Run workflow**, type `deploy` in **Job to run now**. The run
stops before sending anything: "S-reentrancy-eth-f8d39f47 is exploitable". The audit is the gate.

**6. Fix the flaw.** Either click **ask for a fix** on the report site (the `fix` agent opens a pull request), or
fix it yourself: open `contracts/Vault.sol`, click the pencil, and in `withdraw` move the line that records the
balance above the line that sends ETH:

```solidity
balanceOf[msg.sender] = balance - amount;   // record first
(bool ok,) = msg.sender.call{value: amount}("");
require(ok, "send failed");
```

Commit it (or merge the agent's pull request). The `scan` job runs on the change, and the report shows the PoC as
**fixed**: the same attack no longer drains the vault.

**7. Deploy.** Run job `deploy` again. It checks that the audit saw this exact code, that nothing is exploitable,
and that the RPC really is Base Sepolia (chain 84532), then deploys and writes
[`deployments/base-sepolia.json`](deployments/): the address, transaction, block and a link to
[Basescan](https://sepolia.basescan.org). It also asks Sourcify to verify the source, which needs no API key
(docs.base.org/base-chain/quickstart/connecting-to-base, read 2026-12-17). The `site` job follows, and the report
shows **Live on Base Sepolia** with the link.

**8. Homework.** The vault still has two flaws Slither does not report: anyone can call `setOwner` and then `sweep`
every deposit, and `move` wraps a balance below zero inside `unchecked`. The `auditor` agent is asked to look for
them; or find them yourself, write a PoC (copy the worked one), fix, and deploy again. Each deploy is a new
contract at a new address; the record keeps the latest. The gate blocks what a PoC has proved, nothing more: it is
a teacher, not a guarantee.

## 🧰 Your own contracts

Replace `contracts/` and `test/` with your Foundry project, and say what to deploy in
[`deploy.toml`](deploy.toml): `contract = "contracts/Token.sol:Token"` and its constructor arguments as text,
`args = ["My Token", "MTK"]`. Everything else stays the same.

## 🔧 How it works

| Job | When | What it does |
|---|---|---|
| 🔎 `scan` | weekly, and on every change to `contracts/`, `test/` or `foundry.toml` | `forge build`, `forge test`, [Slither](https://github.com/crytic/slither), and the PoCs in `test/poc/` on a Base Sepolia fork; writes [`audit/findings.json`](audit/findings.json) and [`audit/report.md`](audit/report.md) |
| 🧠 `auditor` | after each scan | marks every new finding real or false positive, with severity and the reason, in `audit/notes/`; writes a PoC per real finding; looks for flaws Slither missed. Always a pull request you merge |
| 🩹 `fix` | an issue labelled `fix` | patches `contracts/` so the finding's PoC passes. A pull request you merge |
| 🚀 `deploy` | only when you run it | deploys [`deploy.toml`](deploy.toml)'s contract to Base Sepolia, if the audit allows; writes `deployments/base-sepolia.json` |
| 🌐 `site` | after each scan and each deploy | the report on Pages: severity board, the live contract, each finding with its code, triage, PoC status and an "ask for a fix" link |

**A PoC proves a flaw by failing.** Each test in `test/poc/` states what should be true ("the others' deposits
survive") and runs the attack first. While the flaw is there it fails with a message that starts with
`exploited:`, and the report says **exploitable**. After a fix it passes: **fixed**. A test that fails any other
way is **broken**, never counted as proof.

**Why the agents' pull requests are proved by the next scan.** Before an agent's pull request opens, Pivotal runs a
check command on it in a container with no network, so nothing the agent wrote can reach the internet. Solidity
needs a compiler that this template downloads, so that check cannot compile or run the PoCs; it checks the notes and
the PoC files instead ([`scripts/check_audit.py`](scripts/check_audit.py)). When you merge, `scan` runs the PoCs for
real and the report shows the result.

When every finding already has a note and the auditor finds nothing new, it changes nothing, and the inbox lists it
as healthy with "nothing to do".

## ⛓ Base Sepolia

- **The network.** Base Sepolia is Base's testnet: chain id 84532, public RPC `https://sepolia.base.org`, explorer
  [sepolia.basescan.org](https://sepolia.basescan.org). Base says its public endpoints "are free, rate limited, and
  best effort. They are not suitable for production apps" (docs.base.org/base-chain/quickstart/connecting-to-base, read 2026-12-17).
- **Base's rules, locally.** [`foundry.toml`](foundry.toml) sets `hardfork = "base:Denim"`, so `forge test` follows
  Base's EVM. Stock Foundry supports Base from v1.8.4, and the `base:` hardforks from v1.9.0
  (docs.base.org/sdks/base-anvil, read 2026-12-17). The jobs pin Foundry v1.11.0.
- **The fork.** The scan reads Base Sepolia's latest block and runs the PoCs on a fork at that block, which the
  report names. When the RPC does not answer, the PoCs run on a local chain and the report says so.
- **Base's own precompiles** (B20 tokens and the registries) need [base-anvil](https://github.com/base/base-anvil),
  Base's fork of Foundry (docs.base.org/sdks/base-anvil, read 2026-12-17). The demo uses none of them, and this
  template does not install it.

## 🔐 Safety rules

- **Testnet only.** [`scripts/deploy.py`](scripts/deploy.py) asks the RPC for its chain id and sends nothing unless
  it is 84532. No job here goes near a mainnet.
- **A key made for this alone,** with test ETH only. Only the `deploy` box gets it, and only when a person runs the
  job: no schedule, issue or merge starts it. The key reaches `forge` as an argument, never in the environment that
  compiled code could read; every file the job writes is scanned for it before it is committed.
- **The audit gates the deploy.** It refuses an audit older than `contracts/`, any PoC that is exploitable, and any
  broken PoC.
- The scan runs your tests in a sealed container with no secret. `forge` and `solc` are downloaded and checked
  against their sha256 before they run; Slither comes in an image pinned by digest. PoCs stay inside the EVM:
  [`scripts/check_audit.py`](scripts/check_audit.py) refuses `ffi`, environment, file and fork cheatcodes.
- Triage and fixes are pull requests you read; nothing merges on its own.

## 🎯 The demo vault

[`contracts/Vault.sol`](contracts/Vault.sol) is written from scratch and broken on purpose: deploy it only to the
testnet, as the tutorial does. Its three flaws:

1. **Reentrancy** in `withdraw`: it sends ETH before it records the new balance. Slither reports it (High), and
   [the worked PoC](test/poc/S-reentrancy-eth-f8d39f47.t.sol) proves it.
2. **A missing access check** in `setOwner`: anyone becomes the owner, then `sweep` takes every deposit. Slither
   reports only a missing zero check on that line.
3. **Unchecked math** in `move`: in an `unchecked` block, moving more than you hold wraps your balance to a huge
   number. Slither does not report it.

## 🩹 If something does not work

- Open the pinned issue **🧭 Pivotal inbox**: what to set up (each with the link that fixes it), what is failing,
  what waits on you, and what is healthy. To check the setup again, run job `doctor`.
- Every run is under **Actions** > **pivotal**. Open the newest one: its summary lists each job, its status and why.
- **"needs setup: add the secret …"**: add that secret under **Settings** > **Secrets and variables** > **Actions**,
  then run the job again.
- **An agent finished but no pull request appeared**: tick **Settings** > **Actions** > **General** > **Allow GitHub
  Actions to create and approve pull requests**.
- **Hear about it right away**: add the secret `PIVOTAL_WEBHOOK`, an [ntfy](https://ntfy.sh) topic URL for phone
  alerts (free, no account) or a Slack or Discord webhook
  ([how](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-settings-you-will-use)).
- More fixes: [🩹 When things go wrong](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong).

## 🌟 Show it off

Add the topic `made-with-pivotal` to this repo (About, the gear icon, > Topics) and it is listed in
[✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) on its next daily run (GitHub may start it late). Badge for your README:

```markdown
[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
```

## 📚 Learn more

[🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) ·
[📖 Every key in pivotal.toml](PIVOTAL.md) ·
[🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) ·
[🧩 More templates](https://github.com/0xctx/awesome-pivotal#templates)

Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal): your GitHub repo, on autopilot. If this template helped, [⭐ star Pivotal](https://github.com/0xctx/pivotal) so others find it. [MIT licensed](LICENSE).
