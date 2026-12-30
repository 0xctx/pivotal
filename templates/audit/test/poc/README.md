# Proofs of concept

One file per real finding, named after it: `<finding id>.t.sol`. Each test states what should be true (say, "the
vault still holds the others' deposits") and runs the attack first. While the flaw is there, the test **fails** with
a message that starts with `exploited:`: that failure is the proof. A test that fails any other way is reported as a
broken PoC, never as a proof. When a fix lands, it passes, and the report shows the finding as fixed. A test that no scan has seen fail is unproven:
commit the PoC before the fix. Name a flaw you found yourself `M-<a-few-words>`.
