Read /task/history.json: under `other_jobs`, the status, rounds, verify result and verdict of the recent runs of this
repo's other jobs; under `commits`, its recent commit subjects. It holds no findings and no reasons. Find the one
pattern that cost the most: changes that took every round, a verify that failed again and again, reviews that ended
in NEEDS FIXES. Then read what those jobs built, to see why.

Propose the smallest change that would have prevented it: one rule in AGENTS.md, or one line in a skill under
skills/. Replace a rule rather than add one when you can; AGENTS.md stays under 60 lines. If nothing in the history
points to a change, change nothing and say so.
