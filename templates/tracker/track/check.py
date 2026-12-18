"""Verify for the tracker agent: sources.toml loads, with every series well formed."""

import sys

from lib import SourceError, load


def main() -> int:
    try:
        series = load()
    except SourceError as e:
        print(f"sources.toml: {e}")
        return 1
    print(f"ok: {len(series)} series")
    return 0


if __name__ == "__main__":
    sys.exit(main())
