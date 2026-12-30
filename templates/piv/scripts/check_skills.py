"""Checks what the learn job may change: AGENTS.md stays short, and every skill keeps its name, description and credit."""

import re
import sys
import tomllib
from pathlib import Path

MAX_AGENTS = 60


def problems(root: Path) -> list[str]:
    out = []
    agents = root / "AGENTS.md"
    if not agents.is_file() or agents.read_text(encoding="utf-8").count("\n") > MAX_AGENTS:
        out.append(f"AGENTS.md must exist and stay under {MAX_AGENTS} lines: replace a rule rather than add one")
    for skill in sorted((root / "skills").iterdir()):
        text = (skill / "SKILL.md").read_text(encoding="utf-8") if (skill / "SKILL.md").is_file() else ""
        if not re.match(rf"---\nname: {re.escape(skill.name)}\ndescription: .+\n---\n", text):
            out.append(f"{skill.name}: SKILL.md must open with name: {skill.name} and a description")
    jobs = tomllib.loads((root / "pivotal.toml").read_text(encoding="utf-8")).get("jobs", {})
    for path in sorted({s for job in jobs.values() for s in job.get("skills", []) if s.startswith("skills/")}):
        if not (root / path / "SKILL.md").is_file():
            out.append(f"{path} is gone, and a job in pivotal.toml uses it")
    return out


def main() -> int:
    found = problems(Path("."))
    for why in found:
        print(why)
    print("skills ok" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
