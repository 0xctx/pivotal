"""Verify for the game agent: every folder under games/ is a valid game, or this exits 1 naming each problem."""

import sys

from lib import GAMES, problems


def main() -> int:
    found = [p for folder in sorted(GAMES.iterdir()) if folder.is_dir() for p in problems(folder)]
    if not any(GAMES.iterdir()):
        found.append("games/ is empty")
    for p in found:
        print(p)
    print("ok: every game is valid" if not found else f"{len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
