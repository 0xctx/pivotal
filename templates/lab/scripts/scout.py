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
import urllib.request
from pathlib import Path

API = "https://huggingface.co/api/models"
TEXT = ("text-generation", "image-text-to-text")
QUANT = re.compile(r"(?:-0000\d-of-0000\d)?\.gguf$")


def get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "pivotal-lab-scout"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def slug(repo: str) -> str:
    name = re.sub(r"[^a-z0-9.-]+", "-", repo.split("/")[1].lower()).strip("-.")
    return re.sub(r"-gguf$", "", name)[:80] or "model"


def quants(siblings: list[dict]) -> dict[str, list[dict]]:
    """GGUF files grouped by quant (a split model's shards together); vision projectors left out."""
    out = {}
    for s in siblings:
        f = s.get("rfilename", "")
        if f.endswith(".gguf") and "mmproj" not in f.lower() and s.get("lfs", {}).get("sha256"):
            out.setdefault(QUANT.sub("", f), []).append({"path": f, "size": s["size"], "sha256": s["lfs"]["sha256"]})
    return {k: sorted(v, key=lambda x: x["path"]) for k, v in out.items()}


def fit(groups: dict, budget_gb: float) -> list[dict] | None:
    """The largest quant whose files all fit the budget (they all load onto the GPU)."""
    ok = [v for v in groups.values() if sum(x["size"] for x in v) <= budget_gb * 1e9]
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
    groups = quants(info.get("siblings", []))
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
        except OSError as e:
            entry, why = None, f"could not read ({type(e).__name__})"
        if entry is None:
            skipped.append(f"- `{repo}`: {why}")
            continue
        name = slug(repo)
        if name in models:
            name = f"{name}-{slug('x/' + repo.split('/')[0])}"[:80]
        models[name] = entry
        tag = entry["tier"] + (f", {', '.join(entry['labels'])}" if entry["labels"] else "")
        added.append(f"- `{name}` from `{repo}` ({tag}; hosts: {', '.join(entry['hosts'])})")
    return doc, added, skipped


def main() -> int:
    path = Path("models.json")
    doc = json.loads(path.read_text())
    trending = get(f"{API}?filter=gguf&sort=trendingScore&direction=-1&limit=40")
    candidates = [m["id"] for m in trending]
    for author in doc["settings"]["official"]:
        try:
            candidates += [m["id"] for m in get(f"{API}?author={author}&filter=gguf&sort=downloads&direction=-1&limit=5")]
        except OSError:
            continue
    doc, added, skipped = scout(doc, candidates, lambda repo: get(f"{API}/{repo}?blobs=true"))
    path.write_text(json.dumps(doc, indent=1) + "\n")
    Path("scout").mkdir(exist_ok=True)
    Path("scout/last.md").write_text("# Scout\n\nAdded (review each, then merge; the bench measures them):\n\n"
                                     + ("\n".join(added) or "- nothing new") + "\n\nSkipped:\n\n"
                                     + ("\n".join(skipped[:60]) or "- nothing") + "\n")
    print(f"added {len(added)}, skipped {len(skipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
