"""The constants that more than one engine module used to copy (engine-shared-consts).

Each is defined here once, so the copies cannot drift apart: what git runs with (the PATH, the timeout, the identity, the
patch cap) and the commit SHA shapes. A module that used to define one keeps its own name for it, bound to this object by
import, so every existing reference (and every test that patches the module's name) still works.

trust.py is the exception. It runs alone in the caller's trust job and imports nothing from the engine, so it keeps its
own SHA40 and test_common holds that copy to this one.
"""

import re

# The PATH a job's commands get: the system tools only (git, gh, bash), never a directory a job or a repo can write to.
SAFE_PATH = "/usr/bin:/bin"
# One git call of the build and assemble jobs, in seconds.
GIT_SECONDS = 300
# The author and committer of a commit the engine makes (assemble): name and email.
IDENTITY = ("pivotal", "pivotal@users.noreply.github.com")
# The same identity as `git -c` pairs (buildjob puts it on the command line of each git call).
IDENTITY_ARGS = ("-c", "user.name=pivotal", "-c", "user.email=pivotal@users.noreply.github.com")
# The largest slice patch a job will read or build: 20 MiB.
MAX_PATCH_BYTES = 20 * 1024 * 1024

# 40 lower-case hex digits. The two regexes differ only in the all-zero placeholder, which an unedited caller carries:
#   SHA   refuses it: job.py and review.py (a base, a head or a release the engine acts on).
#   SHA40 accepts it: assemble, hill and ack (a shape check, the zero commit allowed). trust.py keeps its own copy of SHA40.
SHA40_PATTERN = r"[0-9a-f]{40}"
SHA40 = re.compile(SHA40_PATTERN)
SHA = re.compile(r"(?!0{40})" + SHA40_PATTERN)
