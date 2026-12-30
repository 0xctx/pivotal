---
name: audit
description: Triage Slither findings in a Foundry repo, prove real ones with a failing PoC test, and fix contracts so the PoC passes.
---

# Audit

The repo: Solidity in `contracts/`, Foundry tests in `test/`, settings in `foundry.toml` (Base's EVM rules,
`hardfork = "base:Denim"`). `audit/findings.json` is written by the scan job; never edit it.

## A note: `audit/notes/<id>.md`

```
---
id: S-reentrancy-eth-f8d39f47
verdict: real
severity: high
poc: test/poc/S-reentrancy-eth-f8d39f47.t.sol
---
Why, in plain words: what an attacker does, what they get, and the line that allows it.
```

- `id` is a finding's id from `audit/findings.json`, or `M-<a-few-words>` for a flaw you found yourself; then add
  `file: contracts/<file>.sol` and `lines: <first>-<last>`.
- `verdict` is `real` or `false-positive`. `severity` is `critical`, `high`, `medium`, `low` or `info`.
- A false positive has no `poc` line. The reason is 20 to 2,000 characters.

## A PoC: `test/poc/<id>.t.sol`

- It imports what it attacks from `../../contracts/`, deploys its own copies, and needs no address on any chain.
- Each test states what should be true and fails with a message that starts with `exploited:` while the flaw is
  there: `require(address(vault).balance >= 5 ether, "exploited: the vault was drained");`.
- Fund every account the test uses (`vm.deal`) before the attack, so the only way it fails is the exploit.
- No cheatcode that leaves the EVM: no `ffi`, no environment, no files, no forks, no RPC URLs.
- `test/poc/S-reentrancy-eth-f8d39f47.t.sol` is a worked example.

## A fix

Change only `contracts/`. Keep every function's name and arguments, so the PoC still compiles; after the fix it
passes. Prefer the smallest change: checks, then effects, then the external call; an owner check; checked math.
