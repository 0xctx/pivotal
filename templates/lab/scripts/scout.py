"""The scout job: finds new open GGUF models on Hugging Face's keyless API and proposes them in models.json by PR.

Two tiers: official (the labs and the main quantizers in settings.official) and community (everyone else, labelled
uncensored, abliterated, distill, merge or persona by a name match). Both need GGUF files, a declared licence, a text or
image-text model, enough downloads and likes, and a quant whose files fit the host's GPU budget. Each entry is pinned
by revision, file, size and sha256. It writes models.json and scout/last.md (what it added and what it skipped).
The pull request is never merged on its own: a .json change is not a text file to Pivotal's auto-merge.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path

API = "https://huggingface.co/api/models"
WAIT = 75  # tells Pivotal to try again later
TEXT = ("text-generation", "image-text-to-text")
QUANT = re.compile(r"(?:-(\d{5})-of-(\d{5}))?\.gguf$")
# What [gpu] accepts, so a merged proposal always loads: at most 8 files, each a plain path at most one folder deep.
PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}(/[A-Za-z0-9][A-Za-z0-9._-]{0,150})?\.gguf")
MAX_FILES = 8
# What the engine takes as a repo: a proposal it refuses would stop every job once merged.
HF_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
# Files next to a model that are not the model: draft heads, adapters, quantizer data and vision projectors.
HELPER = re.compile(r"(?:^|[-_.])(mmproj|mtp|dspark|dflash|draft|drafter|lora|imatrix)(?=[-_.])")


def get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "pivotal-gpu-scout"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def slug(repo: str) -> str:
    name = re.sub(r"[^a-z0-9.-]+", "-", repo.split("/")[1].lower()).strip("-.")
    return re.sub(r"-gguf$", "", name)[:80] or "model"


def quants(siblings: list[dict], repo: str = "") -> dict[str, list[dict]]:
    """GGUF files grouped by quant (a split model's shards together); helper files left out, unless the model itself is
    named so."""
    out, named = {}, set(HELPER.findall(f"-{repo.split('/')[-1].lower()}-"))
    for s in siblings:
        f = s.get("rfilename", "")
        helper = set(HELPER.findall(f.lower().rsplit("/", 1)[-1])) - named
        if f.endswith(".gguf") and not helper and s.get("lfs", {}).get("sha256"):
            out.setdefault(QUANT.sub("", f), []).append({"path": f, "size": s["size"], "sha256": s["lfs"]["sha256"]})
    return {k: sorted(v, key=lambda x: x["path"]) for k, v in out.items()}


def whole(files: list[dict]) -> bool:
    """Whether the files are one complete quant the engine accepts: every shard there, and none too many."""
    shards = [m.groups() for x in files if (m := QUANT.search(x["path"]))]
    return 0 < len(files) <= MAX_FILES and all(PATH.fullmatch(x["path"]) for x in files) \
        and all(of is None or int(of) == len(files) for _, of in shards)


def fit(groups: dict, budget_gb: float) -> list[dict] | None:
    """The largest quant whose files all fit the budget (they all load onto the GPU)."""
    ok = [v for v in groups.values() if whole(v) and sum(x["size"] for x in v) <= budget_gb * 1e9]
    return max(ok, key=lambda v: sum(x["size"] for x in v)) if ok else None


def labels(repo: str, words: list[str]) -> list[str]:
    return [w for w in words if w in repo.lower()]


def judge(info: dict, s: dict) -> tuple[dict | None, str]:
    """(entry, '') or (None, why it was skipped)."""
    repo = info.get("id", "")
    author = repo.split("/")[0] if "/" in repo else ""
    official = author in s["official"]
    card = info.get("cardData") or {}
    licence = card.get("license") or next((t.split(":", 1)[1] for t in info.get("tags", []) if t.startswith("license:")), "")
    if not author:
        return None, "no publisher"
    if not HF_REPO.fullmatch(repo):
        return None, "a name [gpu] does not accept"
    if any(d.lower() in repo.lower() for d in s["deny"]):
        return None, "denied name"
    if not official and not s["community"]:
        return None, "not an official publisher"
    if not licence:
        return None, "no licence declared"
    if info.get("pipeline_tag") not in TEXT:
        return None, f"not a text model ({info.get('pipeline_tag')})"
    if info.get("downloads", 0) < s["min_downloads"] or info.get("likes", 0) < s["min_likes"]:
        return None, "too few downloads or likes yet"
    if not re.fullmatch(r"[0-9a-f]{40}", info.get("sha", "")):
        return None, "no revision"
    groups = quants(info.get("siblings", []), repo)
    hosts = {}
    for host, flags in (("modal", ["-ctk", "q8_0", "-ctv", "q8_0"]),
                        ("kaggle", ["--split-mode", "layer", "-ctk", "q8_0", "-ctv", "q8_0"])):
        files = fit(groups, s["budget_gb"][host])
        if files:
            hosts[host] = {"files": files, "ctx": 32768, "flags": flags}
    if not hosts:
        return None, "no GGUF quant fits a host's GPU"
    return {"repo": repo, "revision": info["sha"], "maker": author, "about": "", "license": licence,
            "source": f"https://huggingface.co/{repo} (Hugging Face API), read {time.strftime('%Y-%m-%d')}",
            "tier": "official" if official else "community", "labels": labels(repo, s["labels"]), "hosts": hosts}, ""


def ids(answer) -> list[str]:
    """The repo names in a Hugging Face list answer; none when it is not a list."""
    return [m["id"] for m in answer if isinstance(m, dict) and isinstance(m.get("id"), str)] if isinstance(answer, list) else []


def scout(doc: dict, candidates: list[str], read) -> tuple[dict, list[str], list[str]]:
    """Adds up to settings.max_new entries; returns (doc, added lines, skipped lines)."""
    s, models = doc["settings"], doc["models"]
    have = {m["repo"] for m in models.values()}
    added, skipped = [], []
    for repo in dict.fromkeys(candidates):
        if repo in have or len(added) >= s["max_new"]:
            continue
        try:
            entry, why = judge(read(repo), s)
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError) as e:  # no answer, or an odd one
            entry, why = None, f"could not read ({type(e).__name__})"
        if entry is None:
            skipped.append(f"- `{repo}`: {why}")
            continue
        name = slug(repo)
        if name in models:
            name = f"{name}-{slug('x/' + repo.split('/')[0])}"[:80]
        if name in models:
            skipped.append(f"- `{repo}`: the catalog has a `{name}` already")
            continue
        models[name] = entry
        tag = entry["tier"] + (f", {', '.join(entry['labels'])}" if entry["labels"] else "")
        added.append(f"- `{name}` from `{repo}` ({tag}; hosts: {', '.join(entry['hosts'])})")
    return doc, added, skipped


def busy(e: Exception) -> bool:
    """Whether a failed read is worth another try later: no connection, a limit or a server error."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500
    return isinstance(e, (OSError, HTTPException))


def main() -> int:
    path = Path("models.json")
    doc = json.loads(path.read_text())
    failed, asked = [], []

    def read(repo: str):
        asked.append(repo)
        try:
            return get(f"{API}/{repo}?blobs=true")
        except (OSError, HTTPException) as e:
            failed.extend([e] * busy(e))
            raise
    try:
        candidates = ids(get(f"{API}?filter=gguf&sort=trendingScore&direction=-1&limit=40"))
    except (OSError, HTTPException, ValueError) as e:
        print(f"Hugging Face did not answer ({type(e).__name__}: {e})")
        return WAIT if busy(e) or isinstance(e, ValueError) else 1  # half an answer, or an error page instead of one
    for author in doc["settings"]["official"]:
        try:
            candidates += ids(get(f"{API}?author={author}&filter=gguf&sort=downloads&direction=-1&limit=5"))
        except (OSError, HTTPException, ValueError):
            continue
    doc, added, skipped = scout(doc, candidates, read)
    if 2 * len(failed) > len(asked) and not added:
        print(f"Hugging Face did not answer for {len(failed)} of {len(asked)} models ({failed[0]})")
        return WAIT
    path.write_text(json.dumps(doc, indent=1) + "\n")
    Path("scout").mkdir(exist_ok=True)
    Path("scout/last.md").write_text("# Scout\n\nAdded (review each, then merge; to measure one, name it in `[gpu]`: the bench "
                                     "measures what you serve):\n\n"
                                     + ("\n".join(added) or "- nothing new") + "\n\nSkipped:\n\n"
                                     + ("\n".join(skipped[:60]) or "- nothing") + "\n")
    print(f"added {len(added)}, skipped {len(skipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
