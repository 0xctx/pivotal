"""Rewrites README.md, your GitHub profile, from your public GitHub data: latest work, stars, activity, your "now" line.

The `profile` job runs it every 6 hours and after you merge a change under profile/. It reads public API answers for
the repo's owner with no key (GitHub allows 60 unauthenticated calls an hour per address: docs.github.com, "Rate
limits for the REST API", read 2026-12-12), keeps a summary in data/profile.json for the weekly `now` agent, and
writes README.md from profile/intro.md, profile/now.md and that summary. Text from GitHub is escaped, so it shows as
typed: it cannot add HTML, images or Markdown links to the page, or break the table.
"""

import datetime as dt
import json
import os
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "profile.json"
API = "https://api.github.com"
LOGIN = re.compile(r"[A-Za-z0-9-]{1,39}")
REPO = re.compile(r"[A-Za-z0-9._-]{1,100}")
DAYS, LATEST = 14, 6
BARS = "▁▂▃▄▅▆▇█"
ENGINE = "https://github.com/0xctx/pivotal"
TEMPLATE = "https://github.com/0xctx/pivotal-profile"


def get(path: str):
    req = urllib.request.Request(API + path, headers={"accept": "application/vnd.github+json",
                                                      "user-agent": "pivotal-profile"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read(5_000_000))


def text(value, limit: int) -> str:
    """One line of at most `limit` characters, or "" for anything that is not text."""
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def md(value: str) -> str:
    """Escapes every character Markdown or HTML would act on, so the text shows exactly as typed."""
    return re.sub(r"([\\`*_{}\[\]<>()#+!|~&])", r"\\\1", value)


def summarize(login: str, user: dict, repos: list, events: list, today: dt.date) -> dict:
    """The facts the profile shows, from the API answers. Forks, archived repos and the profile repo are left out."""
    own = [r for r in repos if isinstance(r, dict) and not r.get("fork") and not r.get("archived")
           and REPO.fullmatch(str(r.get("name"))) and r["name"].lower() != login.lower()]
    stars = lambda r: r["stargazers_count"] if isinstance(r.get("stargazers_count"), int) else 0  # noqa: E731
    days, kinds = [0] * DAYS, Counter()
    for e in events:
        try:
            age = (today - dt.date.fromisoformat(str(e.get("created_at"))[:10])).days
        except (AttributeError, ValueError):
            continue
        if 0 <= age < DAYS:
            days[DAYS - 1 - age] += 1
            kinds[e.get("type")] += 1
    latest = sorted(own, key=lambda r: str(r.get("pushed_at") or ""), reverse=True)[:LATEST]
    return {
        "login": login, "name": text(user.get("name"), 60) or login, "bio": text(user.get("bio"), 160),
        "stars": sum(stars(r) for r in own), "repos": len(own),
        "languages": [lang for lang, _ in Counter(text(r.get("language"), 30) for r in own
                                                  if text(r.get("language"), 30)).most_common(4)],
        "latest": [{"name": r["name"], "about": text(r.get("description"), 120), "language": text(r.get("language"), 30),
                    "stars": stars(r)} for r in latest],
        "days": days, "pushes": kinds["PushEvent"], "pull_requests": kinds["PullRequestEvent"],
        "issues": kinds["IssuesEvent"],
    }


def spark(days: list[int]) -> str:
    top = max(days) or 1
    return "".join(BARS[round(n * (len(BARS) - 1) / top)] for n in days)


def setup(open_: bool) -> str:
    """The "make yours" block: open on the template, folded on a profile, where every visitor sees its summary."""
    return f"""<details{" open" if open_ else ""}><summary>🛠️ <b>Make a profile like this in 2 minutes</b></summary>

1. Open [pivotal-profile]({TEMPLATE}) and click **Use this template**. Name the new repo exactly your GitHub username
   and keep it public: GitHub shows that repo's README on your profile.
2. **Actions** > **pivotal** > **Run workflow**, type `profile` in **Job to run now**, then the green **Run workflow**
   button. A minute later your profile is filled in, and it updates itself every 6 hours.
3. Say hello your way in `profile/intro.md`: `{{name}}`, `{{bio}}` and `{{login}}` are filled in for you.
4. Optional, an AI-drafted "now" line every week: add the secret `GEMINI_API_KEY` (free at
   [aistudio.google.com/apikey](https://aistudio.google.com/apikey)) and tick **Settings** > **Actions** > **General** > **Allow
   GitHub Actions to create and approve pull requests**. The `now` agent proposes the line as a pull request, and it
   appears when you merge it.

Something missing? The pinned issue **🧭 Pivotal inbox** lists what to add.
[Guide]({ENGINE}/blob/main/docs/guide.md) · [Every key in pivotal.toml]({ENGINE}/blob/main/docs/spec.md) ·
[⭐ Star Pivotal]({ENGINE}) so others find it.
</details>
"""


def render(data: dict | None, intro: str, now: str, setup_open: bool, today: dt.date | None = None) -> str:
    """README.md. With no data yet (before the first run) it says how to fill itself in."""
    head = "<!-- README.md is written by profile/update.py: edit profile/intro.md and profile/now.md instead. -->\n\n"
    if setup_open:  # not a profile repo (the template itself, or a copy not yet renamed): say what this is
        head += (f"> ⚡ **A GitHub profile README that keeps itself up to date**, free on GitHub Actions with "
                 f"[Pivotal]({ENGINE}): your latest work, stars, activity, and a weekly AI-drafted \"now\" line you "
                 "approve. Below is its owner's profile; make yours in 2 minutes at the bottom.\n\n")
    if data is None:
        return (head + "### 👋 Hi there\n\n⏳ This profile fills itself in on its first run: **Actions** > **pivotal** > "
                "**Run workflow**, type `profile` in **Job to run now**.\n\n" + setup(setup_open))
    hello = intro.replace("{name}", md(data["name"])).replace("{login}", md(data["login"])).replace("{bio}", md(data["bio"]))
    out = [head + re.sub(r"\n{3,}", "\n\n", hello).strip() + "\n"]
    if text(now, 280):
        out.append(f"> 🗒️ **Now:** {md(text(now, 280))}\n")
    if data["latest"]:
        rows = [f"| [**{md(r['name'])}**](https://github.com/{data['login']}/{r['name']}) | "
                f"{md(r['about'])}{' · ' + md(r['language']) if r['language'] else ''} | {r['stars']:,} |"
                for r in data["latest"]]
        out.append("#### 🔨 Latest work\n\n| Repository | What it is | ⭐ |\n|---|---|---|\n" + "\n".join(rows) + "\n")
    did = [f"{n} {one if n == 1 else many}" for n, one, many in (
        (data["pushes"], "push", "pushes"), (data["pull_requests"], "pull request", "pull requests"),
        (data["issues"], "issue", "issues")) if n]
    out.append(f"#### 📈 The last {DAYS} days\n\n`{spark(data['days'])}` **{sum(data['days'])}** public events"
               + (": " + ", ".join(did) if did else "") + "\n")
    langs = "".join(f" · {md(lang)}" for lang in data["languages"])
    out.append(f"**⭐ {data['stars']:,}** stars across **{data['repos']}** repositories{langs}\n")
    when = f"Updated {today.isoformat()} by" if today else "Kept up to date by"
    out.append(f"<sub>⚡ {when} [Pivotal]({ENGINE}), free on GitHub Actions.</sub>\n\n" + setup(setup_open))
    return "\n".join(out)


def read(rel: str) -> str:
    p = ROOT / rel
    return p.read_text(errors="replace") if p.is_file() and not p.is_symlink() else ""


def events_of(login: str, today: dt.date) -> list:
    """Public events, newest first, until the window is covered (the API keeps at most 300)."""
    out = []
    for page in (1, 2, 3):
        batch = get(f"/users/{login}/events/public?per_page=100&page={page}")
        out += [e for e in batch if isinstance(e, dict)]
        oldest = str(out[-1].get("created_at"))[:10] if out else ""
        if len(batch) < 100 or oldest < (today - dt.timedelta(days=DAYS)).isoformat():
            return out
    return out


def main() -> int:
    owner, _, name = os.environ.get("PIVOTAL_REPO", "").partition("/")
    if not LOGIN.fullmatch(owner):
        print("PIVOTAL_REPO is not set; nothing to read")
        return 1
    today = dt.datetime.now(dt.timezone.utc).date()
    user = get(f"/users/{owner}")
    repos = get(f"/users/{owner}/repos?type=owner&sort=pushed&per_page=100")
    data = summarize(owner, user if isinstance(user, dict) else {}, repos if isinstance(repos, list) else [],
                     events_of(owner, today), today)
    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    readme = render(data, read("profile/intro.md"), read("profile/now.md"), name.lower() != owner.lower(), today)
    (ROOT / "README.md").write_text(readme)
    print(f"profile of {owner}: {len(data['latest'])} repos, {data['stars']} stars, {sum(data['days'])} events")
    return 0


if __name__ == "__main__":
    sys.exit(main())
