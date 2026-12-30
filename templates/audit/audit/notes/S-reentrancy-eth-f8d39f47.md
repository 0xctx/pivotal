---
id: S-reentrancy-eth-f8d39f47
verdict: real
severity: high
poc: test/poc/S-reentrancy-eth-f8d39f47.t.sol
---
withdraw sends the ETH before it records the new balance. A contract that receives the ETH calls withdraw again from
its receive function; each call still sees the old balance, so it takes 1 ETH at a time until the vault is empty,
including everyone else's deposits. This note and its PoC ship with the template as the worked example; the
auditor agent writes the rest.
