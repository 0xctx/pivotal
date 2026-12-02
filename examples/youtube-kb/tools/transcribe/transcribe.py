"""Transcribe YouTube videos on free Kaggle GPUs into a knowledge base's raw/ folder. Stdlib only; no model runs here.

    python3 tools/transcribe/transcribe.py push --channels channels.json --channel-id UC... --name kb --work work
        [--ids-file ids.txt] [--new-only --raw raw] [--limit N] [--dry-run]
    python3 tools/transcribe/transcribe.py collect --name kb --raw raw --work work [--create] [--no-dataset]
        [--partial] [--raw-out-of-git --root DIR]

``push`` picks the videos: the ids in --ids-file (one per line), or the channel's feed as it is now. With --new-only it
drops every id already in raw/manifest.json. It writes a new kernel folder ``WORK/kernel-<timestamp>`` (kernel.py, with the
job in it, and kernel-metadata.json) and pushes it as ``<user>/<name>-transcribe``. Each push makes its own folder, so a
recurring run can push into one WORK. The kernel runs on a Kaggle GPU (kernel.py).

``collect`` checks the kernel's status (COMPLETE, or ERROR and CANCEL with --partial), downloads its output into a new
folder, validates every file before any write, renders each video into ``raw/<slug>.md``, merges ``raw/manifest.json``,
and writes a new version of the private Kaggle dataset ``<user>/<name>-raw`` (--create makes it the first time).

The account is KAGGLE_USERNAME and KAGGLE_KEY (or KAGGLE_API_TOKEN for a KGAT_ token), read from the environment. They
go only to the kaggle CLI, never to a file or a message. Raw transcripts stay out of git: pass --raw-out-of-git to add
``/raw/`` to the root's .gitignore.
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # tools/: channels, feed, rawfmt
sys.path.insert(0, str(HERE.parents[1]))  # the example root: okf.py

import channels  # noqa: E402
import feed  # noqa: E402
import okf  # noqa: E402
import rawfmt  # noqa: E402

MODEL = "large-v3-turbo"  # the Whisper model kernel.py loads on the GPU
MAX_IDS = 200
MAX_KERNEL_BYTES = 20 * 1024 * 1024  # one kernel output file
MAX_OUTPUT_BYTES = 1024 * 1024 * 1024  # all of one collect
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
ACCOUNT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
KAGGLE_TIMEOUT = 600
KERNEL_FILES = ("kernel.py", "kernel-metadata.json")
JOB_LINE = 'JOB_B64 = ""  # __JOB__'


class TranscribeError(Exception):
    """A step refused: the message says which and why. Nothing is written after it."""


def account() -> tuple:
    """(username, env) for the kaggle CLI. The key is read here and set only in the child's environment."""
    user = os.environ.get("KAGGLE_USERNAME", "").strip()
    key = os.environ.get("KAGGLE_KEY", "")
    if not ACCOUNT.match(user):
        raise TranscribeError("KAGGLE_USERNAME is not set to a Kaggle login")
    if not 8 <= len(key) <= 300:
        raise TranscribeError("KAGGLE_KEY is not set")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "KAGGLE_USERNAME": user}
    if key.startswith("KGAT_"):
        env["KAGGLE_API_TOKEN"] = key  # measured: an API token given as KAGGLE_KEY reads empty lists (modelsup.py)
    else:
        env["KAGGLE_KEY"] = key
    return user, env, key


def kaggle(args, env, key, *, timeout=KAGGLE_TIMEOUT) -> str:
    """Run the kaggle CLI and return its output. A failure raises with the output redacted of the key."""
    try:
        done = subprocess.run(["kaggle", *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TranscribeError(f"kaggle {args[0]} {args[1] if len(args) > 1 else ''} could not run: {type(exc).__name__}")
    text = (done.stdout + done.stderr).replace(key, "***") if key else done.stdout + done.stderr
    if done.returncode != 0:
        tail = " ".join(text.split())[-300:]
        raise TranscribeError(f"kaggle {' '.join(args[:2])} exited {done.returncode}: {tail}")
    return text


def read_ids(path) -> list:
    """The video ids of an ids file: one per line, blank lines and # comments skipped, each id checked, no repeats."""
    try:
        lines = okf.read_regular(str(path)).splitlines()
    except okf.BundleError as exc:
        raise TranscribeError(f"{path}: {exc}") from exc
    ids = []
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if not okf.YOUTUBE_ID.match(text):
            raise TranscribeError(f"{path}: {text!r} is not a video id")
        if text not in ids:
            ids.append(text)
    if len(ids) > MAX_IDS:
        raise TranscribeError(f"{path}: more than {MAX_IDS} videos in one push; split the list")
    return ids


def select(ids, known, *, new_only: bool, limit: int) -> list:
    """The ids to transcribe: without new_only all of them, with it only the ones not in known; at most limit."""
    chosen = [i for i in ids if not (new_only and i in known)]
    if limit:
        chosen = chosen[:limit]
    return chosen


def job_document(chan, ids) -> dict:
    """The job the kernel reads: the model, the channel's id and name, and the video ids. No secret, no title."""
    return {"schema": 1, "model": MODEL, "channel": {"id": chan.id, "name": chan.name}, "videos": list(ids)}


def encode_job(job: dict) -> str:
    return base64.b64encode(json.dumps(job, sort_keys=True).encode("utf-8")).decode("ascii")


def kernel_metadata(user: str, name: str) -> dict:
    return {
        "id": f"{user}/{name}-transcribe",
        "title": f"{name} transcribe",
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
    }


def write_kernel(folder: Path, user: str, name: str, job: dict) -> None:
    """Write kernel.py (the worker with the job in place of its JOB line) and kernel-metadata.json into folder, which
    must be empty or not exist. The key is in neither file."""
    source = (HERE / "kernel.py").read_text(encoding="utf-8")
    if source.count(JOB_LINE) != 1:
        raise TranscribeError("kernel.py has no single JOB line to fill")
    fresh_dir(folder)
    (folder / "kernel.py").write_text(source.replace(JOB_LINE, f'JOB_B64 = "{encode_job(job)}"'), encoding="utf-8")
    (folder / "kernel-metadata.json").write_text(json.dumps(kernel_metadata(user, name), indent=2) + "\n", encoding="utf-8")


def fresh_dir(path) -> Path:
    target = Path(path)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise TranscribeError(f"{path}: the folder must be new or empty")
    target.mkdir(parents=True, exist_ok=True)
    return target


def push(args) -> int:
    if not NAME.match(args.name):
        raise TranscribeError("--name is lowercase letters, digits and hyphens, up to 41 characters")
    chans = {c.id: c for c in channels.load(args.channels)}
    if args.channel_id not in chans:
        raise TranscribeError(f"{args.channel_id} is not a channel in {args.channels}")
    chan = chans[args.channel_id]
    if chan.kind != "channel":
        raise TranscribeError("only a YouTube channel is transcribed: a podcast feed has audio, not a video id")
    if args.ids_file:
        ids = read_ids(args.ids_file)
    else:
        document = feed.build([chan])
        ids = [e["id"] for e in document["entries"] if e["kind"] == "channel"]
    known = feed.known_ids(Path(args.raw) / "manifest.json") if args.new_only else frozenset()
    chosen = select(ids, known, new_only=args.new_only, limit=args.limit)
    if not chosen:
        print("transcribe: nothing to transcribe (every video is in the manifest, or the list is empty)")
        return 0
    print(f"transcribe: {len(chosen)} video(s) for {chan.name}" + (" not yet in the manifest" if args.new_only else ""))
    if args.dry_run:
        for video in chosen:
            print(video)
        return 0
    user, env, key = account()  # a dry run needs no account; a push does
    folder = fresh_dir(Path(args.work) / f"kernel-{int(time.time())}")  # a new folder per push: the recurring run pushes again
    write_kernel(folder, user, args.name, job_document(chan, chosen))
    out = kaggle(["kernels", "push", "-p", str(folder)], env, key)
    print(f"transcribe: pushed {user}/{args.name}-transcribe; collect it when its status is COMPLETE")
    for line in out.splitlines()[:5]:
        print(f"kaggle: {line[:200]}")
    return 0


KERNEL_STATES = ("COMPLETE", "ERROR", "CANCEL", "RUNNING", "QUEUED")


def kernel_status(kernel: str, env, key) -> str:
    """The one state the kaggle CLI names for the kernel. Text that names none, or more than one, is refused."""
    text = kaggle(["kernels", "status", kernel], env, key, timeout=120)
    found = {word for word in KERNEL_STATES if re.search(rf"\b{word}\b", text)}
    if len(found) != 1:
        raise TranscribeError(f"the kernel status names {len(found)} states: refused")
    return found.pop()


def doc_problems(doc, path: str) -> list:
    """Why one kernel output document (segments/<id>.json) is refused. Empty when it is well formed."""
    problems = []
    if not isinstance(doc, dict) or set(doc) != {"id", "title", "channel", "published", "duration", "segments"}:
        return [f"{path}: an object with exactly the keys id, title, channel, published, duration, segments"]
    if not isinstance(doc["id"], str) or not okf.YOUTUBE_ID.match(doc["id"]):
        problems.append(f"{path}: id is not a video id")
    if path != f"segments/{doc.get('id')}.json":
        problems.append(f"{path}: the file name is not the video's id")
    if not isinstance(doc["title"], str) or not 1 <= len(doc["title"]) <= rawfmt.MAX_TITLE:
        problems.append(f"{path}: title is text of 1 to {rawfmt.MAX_TITLE} characters")
    if not isinstance(doc["channel"], str) or not 1 <= len(doc["channel"]) <= rawfmt.MAX_CHANNEL:
        problems.append(f"{path}: channel is text of 1 to {rawfmt.MAX_CHANNEL} characters")
    if not isinstance(doc["published"], str) or (doc["published"] and not rawfmt.DATE.match(doc["published"])):
        problems.append(f"{path}: published is YYYY-MM-DD or empty")
    duration = doc["duration"]
    if not isinstance(duration, int) or isinstance(duration, bool) or not 1 <= duration <= rawfmt.MAX_SECONDS:
        problems.append(f"{path}: duration is whole seconds, 1 to a day")
    segments = doc["segments"]
    if not isinstance(segments, list) or not 1 <= len(segments) <= rawfmt.MAX_SEGMENTS:
        problems.append(f"{path}: segments is a list of 1 to {rawfmt.MAX_SEGMENTS} items")
        return problems
    for number, item in enumerate(segments):
        start = item.get("start") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        if not isinstance(item, dict) or set(item) != {"start", "text"} or isinstance(start, bool) or not isinstance(
                start, (int, float)) or not 0 <= start <= rawfmt.MAX_SECONDS or not isinstance(text, str) or len(
                text) > rawfmt.MAX_SEGMENT_CHARS:
            problems.append(f"{path}: segment {number} needs start (0 to a day) and text (up to {rawfmt.MAX_SEGMENT_CHARS} characters)")
            break
    return problems


def collect_output(folder: Path) -> list:
    """(name, document) for each segments file under folder. Anything that is not a regular file of the two kinds is refused."""
    found = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        for name in dirnames:
            rel = os.path.relpath(os.path.join(dirpath, name), folder)
            if rel != "segments" or os.path.islink(os.path.join(dirpath, name)):
                raise TranscribeError(f"{rel}: an unexpected folder or link in the kernel output")
        for name in filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(folder).as_posix()
            if not (rel == "status.json" or re.fullmatch(r"segments/[A-Za-z0-9_-]{11}\.json", rel)):
                raise TranscribeError(f"{rel}: an unexpected file in the kernel output")
            if path.is_symlink() or not path.is_file():
                raise TranscribeError(f"{rel}: not a regular file")
            size = path.stat().st_size
            if size > MAX_KERNEL_BYTES:
                raise TranscribeError(f"{rel}: larger than {MAX_KERNEL_BYTES} bytes")
            total += size
            if total > MAX_OUTPUT_BYTES:
                raise TranscribeError("the kernel output is larger than the collect limit")
            if rel == "status.json":
                continue
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise TranscribeError(f"{rel}: not JSON: {type(exc).__name__}") from exc
            problems = doc_problems(doc, rel)
            if problems:
                raise TranscribeError("; ".join(problems))
            found.append((rel, doc))
    return sorted(found)


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def merge_manifest(raw: Path, rows: list) -> None:
    path = raw / "manifest.json"
    current = {}
    if path.exists():
        try:
            current = {item["youtube_id"]: item for item in json.loads(okf.read_regular(str(path)))}
        except (okf.BundleError, ValueError, KeyError, TypeError) as exc:
            raise TranscribeError(f"{path}: not a manifest: {type(exc).__name__}") from exc
    for row in rows:
        current[row["youtube_id"]] = row
    atomic_write(path, json.dumps([current[k] for k in sorted(current)], indent=1, ensure_ascii=False) + "\n")


def collect(args) -> int:
    user, env, key = account()
    if not NAME.match(args.name):
        raise TranscribeError("--name is lowercase letters, digits and hyphens, up to 41 characters")
    kernel_id = f"{user}/{args.name}-transcribe"
    state = kernel_status(kernel_id, env, key)
    accepted = {"COMPLETE"} | ({"ERROR", "CANCEL"} if args.partial else set())
    if state not in accepted:
        raise TranscribeError(f"{kernel_id} is {state}, not COMPLETE: collect when it finishes (or --partial)")
    output = fresh_dir(Path(args.work) / f"output-{int(time.time())}")
    kaggle(["kernels", "output", kernel_id, "-p", str(output), "-q"], env, key)
    documents = collect_output(output)
    if not documents:
        raise TranscribeError("the kernel output has no transcript: nothing to merge")
    raw = Path(args.raw)
    raw.mkdir(parents=True, exist_ok=True)
    rows, pages = [], []
    for _rel, doc in documents:
        slug = (rawfmt.slugify(doc["title"])[:60].rstrip("-") or "video") + "-" + doc["id"].lower()
        text = rawfmt.render(youtube_id=doc["id"], title=doc["title"], channel=doc["channel"], published=doc["published"],
                             duration=doc["duration"], segments=[(int(s["start"]), s["text"]) for s in doc["segments"]])
        pages.append((raw / f"{slug}.md", text))
        rows.append({"youtube_id": doc["id"], "slug": slug, "title": rawfmt.clean(doc["title"], rawfmt.MAX_TITLE),
                     "channel": rawfmt.clean(doc["channel"], rawfmt.MAX_CHANNEL), "published": doc["published"],
                     "duration": doc["duration"], "file": f"{slug}.md"})
    for path, text in pages:
        atomic_write(path, text)
    merge_manifest(raw, rows)
    meta = raw / "dataset-metadata.json"
    if not meta.exists():
        atomic_write(meta, json.dumps({"title": f"{args.name} raw transcripts (private)", "id": f"{user}/{args.name}-raw",
                                       "licenses": [{"name": "other"}]}, indent=2) + "\n")
    print(f"transcribe: {len(documents)} transcript(s) written to {raw} and merged into manifest.json")
    if args.raw_out_of_git:
        ignore_raw(Path(args.root))
    if args.no_dataset:
        return 0
    message = f"collected {date.today().isoformat()}"
    if args.create:
        kaggle(["datasets", "create", "-p", str(raw)], env, key)
        print(f"transcribe: created the private dataset {user}/{args.name}-raw")
    else:
        kaggle(["datasets", "version", "-p", str(raw), "-m", message], env, key)
        print(f"transcribe: a new version of {user}/{args.name}-raw")
    return 0


def ignore_raw(root: Path) -> None:
    """Add the line /raw/ to root/.gitignore when it is not there, so raw transcripts stay out of git."""
    path = root / ".gitignore"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    if "/raw/" in lines:
        return
    lines.append("/raw/")
    atomic_write(path, "\n".join(lines) + "\n")
    print("transcribe: /raw/ added to .gitignore")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Transcribe videos on Kaggle into a knowledge base's raw/ folder.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("push", help="push the transcription kernel for a list of videos")
    p.add_argument("--channels", required=True)
    p.add_argument("--channel-id", required=True)
    p.add_argument("--name", required=True, help="the short name: kernel <user>/<name>-transcribe")
    p.add_argument("--work", required=True, help="a folder for the kernel: a new kernel-<timestamp> folder is made in it")
    p.add_argument("--ids-file", default="")
    p.add_argument("--new-only", action="store_true")
    p.add_argument("--raw", default="raw")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--dry-run", action="store_true")
    c = sub.add_parser("collect", help="merge a finished kernel's output into raw/ and the dataset")
    c.add_argument("--name", required=True)
    c.add_argument("--raw", default="raw")
    c.add_argument("--work", required=True, help="a folder for the download: a new folder is made in it")
    c.add_argument("--create", action="store_true", help="create the private dataset (the first time)")
    c.add_argument("--no-dataset", action="store_true", help="merge locally, do not touch the Kaggle dataset")
    c.add_argument("--partial", action="store_true", help="also collect a kernel that ended in ERROR or CANCEL")
    c.add_argument("--raw-out-of-git", action="store_true")
    c.add_argument("--root", default=".", help="the repository root whose .gitignore gets /raw/")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.command == "push":
            return push(args)
        return collect(args)
    except (TranscribeError, channels.ChannelError, feed.FeedError, rawfmt.RawError) as exc:
        print(f"transcribe: refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
