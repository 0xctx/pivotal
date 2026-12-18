# Audit report

Written by the `scan` job from `audit/findings.json`. Triage notes are in [`audit/notes/`](notes/).

- Tests: 2 passed, 0 failed.
- PoCs ran on a Base Sepolia fork at block 73290586.
- Tools: forge 1.11.0, solc 0.8.39, slither 0.11.6.

| Finding | Impact | Where | PoC |
|---|---|---|---|
| `S-reentrancy-eth-f8d39f47` | High | `contracts/Vault.sol` lines 17-23 | exploitable |
| `S-missing-zero-check-977e9ada` | Low | `contracts/Vault.sol` lines 32-32 | none yet |
| `S-low-level-calls-5c41dd57` | Informational | `contracts/Vault.sol` lines 17-23 | none yet |
| `S-low-level-calls-86dac459` | Informational | `contracts/Vault.sol` lines 36-40 | none yet |
| `S-solc-version-4fd5d7d6` | Informational | `contracts/Vault.sol` lines 3-3 | none yet |
