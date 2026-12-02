"""GitHub's permission ceiling for a call into a reusable workflow, as one function (caller-permission-ceiling).

GitHub refuses a caller file, before any job runs and whatever a job's ``if:`` says, when a job the caller calls into a
reusable workflow asks for more permission than the calling job grants: "The nested job 'regate' is requesting
'actions: read', but is only allowed 'actions: none'". Nothing else in this repo reads that rule (actionlint and the sandbox
do not), so it is stated here once. test_ceiling.py and the sandbox (test_sandbox.py) both call ``violations``, so a fake
run cannot pass a caller that GitHub would refuse.

The rule, as applied here:

- A grant is one level per scope, none < read < write. ``read-all`` and ``write-all`` are the same level on every scope.
- A nested job's grant is its own ``permissions:`` block, else the called workflow's top-level block. With neither, the
  grant is the repository default, which is the widest, so the job is flagged.
- A calling job's ceiling is its own block, else the caller's top-level block. With neither, the ceiling is the default,
  which nothing can be checked against, so the calling job is flagged.
- A nested grant fits the ceiling when, on every scope, its level is at most the ceiling's. A scope that neither block names
  is at the default of its block (none for a map, read for read-all, write for write-all).

Anything this cannot read is a problem, never a pass: an unknown shorthand or level, a called workflow that was not given,
a call that does not resolve to this repo's workflows, and a nested job that calls a workflow of its own (not followed here).
"""

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gh-piv"))
from piv import init  # noqa: E402

NONE, READ, WRITE = 0, 1, 2
LEVELS = {"none": NONE, "read": READ, "write": WRITE}
NAMES = {level: name for name, level in LEVELS.items()}
ABSENT = object()  # a workflow or job with no permissions key: not the same as `permissions: null`

# ./.github/workflows/<file> (a local call) and <engine>/.github/workflows/<file>@<ref> (a call into the engine).
LOCAL = re.compile(r"\./\.github/workflows/([\w.-]+\.ya?ml)")
REMOTE = re.compile(r"([^\s@]+)/\.github/workflows/([\w.-]+\.ya?ml)@\S+")


class Unreadable(Exception):
    """Something this check cannot read. It is reported as a problem, so the caller fails."""


@dataclass(frozen=True)
class Grant:
    default: int  # the level of every scope that neither the block nor the map names
    levels: dict = field(default_factory=dict)  # scope -> level

    def level(self, scope: str) -> int:
        return self.levels.get(scope, self.default)


def _grant(value, where: str) -> Grant | None:
    """The grant a permissions value gives, or None when the value is absent (the repository default)."""
    if value is ABSENT:
        return None
    if isinstance(value, str):
        if value == "read-all":
            return Grant(READ)
        if value == "write-all":
            return Grant(WRITE)
        raise Unreadable(f"{where} has permissions {value!r}, which is neither read-all nor write-all")
    if not isinstance(value, dict):
        raise Unreadable(f"{where} has permissions that are not a mapping")
    levels = {}
    for scope, level in value.items():
        if not isinstance(level, str) or level not in LEVELS:
            raise Unreadable(f"{where} grants {scope} the level {level!r}")
        levels[scope] = LEVELS[level]
    return Grant(NONE, levels)


def _grant_of(doc: dict, workflow: dict, where: str) -> Grant | None:
    """A job's grant: its own block, else the workflow's top-level block, else None (the repository default)."""
    value = doc["permissions"] if "permissions" in doc else workflow.get("permissions", ABSENT)
    return _grant(value, where)


def _target(uses, engines) -> str:
    """The file name of the workflow a ``uses:`` names, which must be one of this repo's (or one of ``engines``')."""
    if not isinstance(uses, str):
        raise Unreadable(f"uses {uses!r} is not a workflow reference")
    local = LOCAL.fullmatch(uses)
    if local:
        return local.group(1)
    remote = REMOTE.fullmatch(uses)
    if remote and remote.group(1) in engines:
        return remote.group(2)
    raise Unreadable(f"uses {uses} is not a workflow of this repo")


def _excess(nested: Grant, ceiling: Grant) -> list[tuple[str, int, int]]:
    """Each scope the nested grant is above the ceiling on, as (scope, nested level, ceiling level). A ``*`` row stands for
    every scope that neither block names."""
    over = [(scope, nested.level(scope), ceiling.level(scope))
            for scope in sorted(set(nested.levels) | set(ceiling.levels))
            if nested.level(scope) > ceiling.level(scope)]
    if nested.default > ceiling.default:
        over.append(("*", nested.default, ceiling.default))
    return over


def violations(caller: dict, workflows: dict, engines=(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO)) -> list[str]:
    """What GitHub would refuse in ``caller``: each job that calls a reusable workflow, checked against the workflow it calls.

    ``caller`` is a parsed workflow. ``workflows`` maps a file name (``factory.yml``) to the parsed file it names, for every
    workflow the caller may call. ``engines`` are the owners a call may name the engine by (the placeholder in the template,
    the engine repo in a rendered caller). Returns one message per problem; an empty list passes. Never raises for a bad
    file: a problem is a message, so the test that asks is red.
    """
    jobs = caller.get("jobs")
    if not isinstance(jobs, dict):
        return ["cannot check: the caller has no jobs mapping"]
    problems = []
    for job_id, job in jobs.items():
        if not isinstance(job, dict) or "uses" not in job:
            continue
        try:
            name = _target(job["uses"], engines)
            if name not in workflows:
                raise Unreadable(f"{job['uses']} names {name}, which was not given")
            called = workflows[name]
            ceiling = _grant_of(job, caller, f"calling job '{job_id}'")
            if ceiling is None:
                problems.append(f"calling job '{job_id}' has no permissions block, so its ceiling is the repository default")
            nested_jobs = called.get("jobs") if isinstance(called, dict) else None
            if not isinstance(nested_jobs, dict):
                raise Unreadable(f"{name} has no jobs mapping")
            for nested_id, nested in nested_jobs.items():
                if not isinstance(nested, dict):
                    raise Unreadable(f"nested job '{nested_id}' of {name} is not a mapping")
                if "uses" in nested:
                    raise Unreadable(f"nested job '{nested_id}' of {name} calls a workflow, which this check does not follow")
                grant = _grant_of(nested, called, f"nested job '{nested_id}' of {name}")
                if grant is None:
                    problems.append(f"nested job '{nested_id}' of {name} has no permissions block, so it is the repository default")
                    continue
                if ceiling is None:
                    continue
                for scope, asked, allowed in _excess(grant, ceiling):
                    where = "any other scope" if scope == "*" else scope
                    problems.append(
                        f"nested job '{nested_id}' of {name} is requesting '{where}: {NAMES[asked]}', but the calling job "
                        f"'{job_id}' is only allowed '{where}: {NAMES[allowed]}'")
        except Unreadable as error:
            problems.append(f"cannot check calling job '{job_id}': {error}")
    return problems
