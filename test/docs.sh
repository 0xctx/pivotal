#!/usr/bin/env bash
# The commands the docs name must run, and the docs must still mark what is unmeasured (F9).
# CI runs this as its last step. The headless probe runs `claude --version`, `--help` and an unknown flag when claude is
# on PATH, and reports "not installed" and passes when it is not. No live model call is made.
set -euo pipefail

cd "$(dirname "$0")/.."
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
log="$out/step.log"

# step NAME COMMAND...: run one documented command with its output held back. A failing command prints that output and
# its name, and the run stops with exit 1, so a red run says which step broke.
step() {
  local name=$1
  shift
  if ! "$@" >"$log" 2>&1; then
    cat "$log" >&2
    echo "docs: FAILED at the step \"$name\": $*" >&2
    exit 1
  fi
}

step "headless probe" bash spikes/headless_probe.sh claude "$out"
step "kaggle probe --help" python3 spikes/kaggle_probe.py --help
step "kaggle probe subcommand --help" python3 spikes/kaggle_probe.py probe --help
step "kaggle probe kernel --help" python3 spikes/kaggle_probe_kernel.py --help
step "kaggle probe kernel apply --help" python3 spikes/kaggle_probe_kernel.py apply --help
step "agent install probe --help" python3 -I spikes/agent_install_probe.py --help
step "kaggle/catalog.json is JSON" python3 -m json.tool kaggle/catalog.json
step "docs/engines.md marks UNMEASURED" grep -q 'UNMEASURED' docs/engines.md

# The docs line's checker: links, code fences and spelling of every Markdown file. engine/doccheck.py takes its file
# list from its own helper: the tracked files of a git checkout, or the walk of the tree when there is no checkout, so an
# untracked scratch file in a local worktree is not a doc and does not fail the gate.
step "doccheck of every Markdown file" python3 -I engine/doccheck.py .

# The piv CLI runs, and every subcommand the docs name answers --help. argparse exits before gh is built, so no GitHub
# call is made. The subcommand list is derived from the parser (cli.build_parser()), not hand-kept, so a new subcommand
# cannot be forgotten here; test/test_docs.py runs this same derivation and holds it to the parser both ways.
step "gh piv --help" python3 gh-piv/gh-piv --help
mapfile -t subs < <(python3 -c 'import sys; sys.path.insert(0, "gh-piv"); import argparse; from piv import cli; [print(name) for action in cli.build_parser()._actions if isinstance(action, argparse._SubParsersAction) for name in sorted(action.choices)]')
if [ "${#subs[@]}" -eq 0 ]; then
  echo "docs: could not derive the piv subcommands from cli.build_parser()" >&2
  exit 1
fi
for sub in "${subs[@]}"; do
  step "gh piv $sub --help" python3 gh-piv/gh-piv "$sub" --help
done

echo "docs ok"
