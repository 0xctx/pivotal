Triage the latest scan, following skills/audit/SKILL.md.

1. Read audit/findings.json. For every finding with no note in audit/notes/, read the code it points to and write
   its note: real or false positive, severity, and why. Informational style findings (pragma, low-level call) are
   usually false positives or info; say why in one line.
2. For every real finding, write its PoC in test/poc/<id>.t.sol.
3. Then read every contract in contracts/ yourself for flaws Slither did not report: missing access checks, math in
   `unchecked` blocks, wrong order of effects and calls, unchecked return values. Write an M-... note and a PoC for
   each real one you find.

Never change contracts/, audit/findings.json or anything outside audit/notes/ and test/poc/. You cannot run forge
here: the next scan runs your PoCs on a Base Sepolia fork and the report shows each as exploitable, fixed or broken.
Run `python3 scripts/check_audit.py` before you finish.
