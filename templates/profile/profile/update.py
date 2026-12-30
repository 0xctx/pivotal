"""Rewrites README.md, your GitHub profile, from your public GitHub data: latest work, stars, activity, your "now" line.

The `profile` job runs it every 6 hours and after you merge a change under profile/. It reads public API answers for
the repo's owner with no key (GitHub allows 60 unauthenticated calls an hour per address: docs.github.com, "Rate
limits for the REST API", read 2026-12-12), keeps a summary in data/profile.json for the weekly `now` agent, and
writes README.md from profile/intro.md, profile/now.md and that summary. Text from GitHub is escaped, so it shows as
typed: it cannot add HTML, images or Markdown links to the page, or break the table.
"""

import datetime as dt
import html
import http.client
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "profile.json"
API = "https://api.github.com"
LOGIN = re.compile(r"[A-Za-z0-9-]{1,39}")
REPO = re.compile(r"[A-Za-z0-9._-]{1,100}")
DAYS, LATEST = 14, 6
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
    parts = re.split(r"(https?://[^\s()<>]+)", value)  # every second one is an address
    return "".join(re.sub(r"([\\<>|`*])" if n % 2 else r"([\\`*_{}\[\]<>()#+!|~&])", r"\\\1", part)
                   for n, part in enumerate(parts))


def short(value: str, most: int) -> str:
    """At most `most` characters, cut between words."""
    return value if len(value) <= most else value[:most - 1].rsplit(" ", 1)[0] + " …"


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
        "latest": [{"name": r["name"], "about": short(text(r.get("description"), 400), 120),
                    "language": text(r.get("language"), 30), "stars": stars(r)} for r in latest],
        "days": days, "pushes": kinds["PushEvent"], "pull_requests": kinds["PullRequestEvent"],
        "issues": kinds["IssuesEvent"],
    }


def cut(text: str, most: int) -> str:
    """The text in at most `most` columns: a Chinese or Japanese character or an emoji takes two."""
    out, used = "", 0
    for c in text:
        used += 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if used > most:
            break
        out += c
    return out


def picture(data: dict, today: dt.date) -> str:
    """data/profile.svg: the name, stars and repositories, and one bar per day of public activity."""
    top = max(data["days"]) or 1
    bars = "".join(f'<rect class="day" x="{24 + i * 31}" y="{222 - max(2, round(96 * n / top))}" width="22" '
                   f'height="{max(2, round(96 * n / top))}" rx="2" fill="{"#3ef4ff" if n else "#1f2736"}"/>'
                   for i, n in enumerate(data["days"]))
    first = today - dt.timedelta(days=DAYS - 1)
    label = f"{data['name']}: {data['stars']:,} stars, {data['repos']} repositories, {sum(data['days'])} events in {DAYS} days"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 270" role="img" aria-label="{html.escape(label)}" '
            'font-family="ui-monospace,Menlo,Consolas,monospace"><rect x="1" y="1" width="478" height="268" rx="10" '
            f'fill="#0c1018" stroke="#1f2736"/><text x="24" y="44" fill="#e8ecf4" font-size="22" font-weight="700">'
            f'{html.escape(cut(data["name"], 30))}</text><text x="24" y="76" fill="#ffb000" font-size="17">★ {data["stars"]:,} '
            f'<tspan fill="#a3acbd" font-size="14">· {data["repos"]} repositories</tspan></text>'
            f'<text x="24" y="100" fill="#a3acbd" font-size="14">{html.escape(" · ".join(data["languages"])[:50])}</text>{bars}'
            f'<text x="24" y="248" fill="#a3acbd" font-size="13">{first.isoformat()}</text>'
            f'<text x="449" y="248" fill="#a3acbd" font-size="13" text-anchor="end">{sum(data["days"])} events to '
            f'{today.isoformat()}</text></svg>\n')


def setup() -> str:
    """The "make yours" block, on the template and on a copy that is not named after its owner yet."""
    return f"""<a id="make-yours"></a>
<details open><summary>🛠️ <b>Make a profile like this in 2 minutes</b></summary>

1. Open [pivotal-profile]({TEMPLATE}) and click **Use this template**. Name the new repo exactly your GitHub username
   and keep it public: GitHub shows that repo's README on your profile. If you already have that repo, rename it first.
2. The first run fills your profile in within minutes. If it still shows ⏳ or someone else's profile after that, GitHub was
   busy: **Actions** > **pivotal** > **Run workflow**, type `profile` in **Job to run now**,
   then the green **Run workflow** button.
3. Say hello your way in `profile/intro.md`: `{{name}}`, `{{bio}}` and `{{login}}` are filled in for you.
4. Optional, an AI-drafted "now" line every week: add
   [one free model key]({ENGINE}/blob/main/docs/guide.md#-which-free-key), and tick **Settings** > **Actions** >
   **General** > **Allow GitHub Actions to create and approve pull requests**, then **Save**. The `now` agent
   proposes the line as a pull request, and it appears when you merge it. To get the first one now, run the job `now`.

These steps leave the README once the repo carries your username. One line stays at the end, "⚡ Updated … by
Pivotal"; delete it in `profile/update.py` if you like.

Something missing? The pinned issue **🧭 Pivotal inbox** lists what to add.
[Guide]({ENGINE}/blob/main/docs/guide.md) · [Every key in pivotal.toml]({ENGINE}/blob/main/docs/spec.md) ·
[⭐ Star Pivotal]({ENGINE}) so others find it.
</details>
"""


def render(data: dict | None, intro: str, now: str, setup_open: bool, today: dt.date | None = None) -> str:
    """README.md. With no data yet (before the first run) it says how to fill itself in."""
    head = "<!-- README.md is written by profile/update.py: edit profile/intro.md and profile/now.md instead. -->\n\n"
    if setup_open:  # not a profile repo (the template itself, or a copy not yet renamed): say what this is
        owner = " Below is its owner's." if data else ""
        head += ("> 👋 **A GitHub profile README that keeps itself up to date**, free and with no key: your latest work, "
                 f"stars and activity, redrawn every 6 hours.{owner}\n>\n"
                 f"> [**➡️ Use this template**]({TEMPLATE}/generate) · [Make yours in 2 minutes](#make-yours) · "
                 f"[How it works]({ENGINE})\n\n")
    if data is None:
        return (head + "### 👋 Hi there\n\n⏳ This profile fills itself in on its first run: **Actions** > **pivotal** > "
                "**Run workflow**, type `profile` in **Job to run now**.\n\n" + (setup() if setup_open else ""))
    hello = intro.replace("{name}", md(data["name"])).replace("{login}", md(data["login"])).replace("{bio}", md(data["bio"]))
    out = [head + re.sub(r"\n{3,}", "\n\n", hello).strip() + "\n"]
    out.append(f'<img src="data/profile.svg" width="480" alt="{data["stars"]:,} stars across {data["repos"]} repositories, '
               f'and {DAYS} days of activity">\n')
    if text(now, 280):
        out.append(f"> 🗒️ **Now:** {md(text(now, 280))}\n")
    if data["latest"]:
        rows = [f"| [**{md(r['name'])}**](https://github.com/{data['login']}/{r['name']}) | "
                f"{' · '.join(md(x) for x in (r['about'], r['language']) if x)} | {r['stars']:,} |"
                for r in data["latest"]]
        out.append("#### 🔨 Latest work\n\n| Repository | What it is | ⭐ |\n|---|---|---|\n" + "\n".join(rows) + "\n")
    did = [f"{n} {one if n == 1 else many}" for n, one, many in (
        (data["pushes"], "push", "pushes"), (data["pull_requests"], "pull request", "pull requests"),
        (data["issues"], "issue", "issues")) if n]
    out.append(f"**{sum(data['days'])}** public events in the last {DAYS} days" + (": " + ", ".join(did) if did else "") + "\n")
    when = f"Updated {today.isoformat()} by" if today else "Kept up to date by"
    out.append(f"<sub>⚡ {when} [Pivotal]({ENGINE}), free on GitHub Actions · [make one like this]({TEMPLATE})</sub>\n")
    return "\n".join([*out, setup()] if setup_open else out)


def read(rel: str) -> str:
    p = ROOT / rel
    return p.read_text(errors="replace") if p.is_file() and not p.is_symlink() else ""


def copied(before: str, owner: str, now: str) -> str:
    """A "now" line that came with the copied template is someone else's: its text, so it stays hidden, or ""."""
    try:
        old = json.loads(before)
    except ValueError:
        return ""
    if not isinstance(old, dict):
        return ""
    return text(now, 1000) if old.get("login") != owner else text(old.get("not_mine"), 1000)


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


def repos_of(login: str) -> list:
    """The owner's repos, newest push first: up to 500, five calls of the hour's 60."""
    out = []
    for page in range(1, 6):
        batch = get(f"/users/{login}/repos?type=owner&sort=pushed&per_page=100&page={page}")
        out += batch if isinstance(batch, list) else []
        if not isinstance(batch, list) or len(batch) < 100:
            break
    return out


def main() -> int:
    owner, _, name = os.environ.get("PIVOTAL_REPO", "").partition("/")
    if not LOGIN.fullmatch(owner):
        print("PIVOTAL_REPO is not set; nothing to read")
        return 1
    today = dt.datetime.now(dt.timezone.utc).date()
    try:
        user = get(f"/users/{owner}")
        repos = repos_of(owner)
        events = events_of(owner, today)
    except (OSError, ValueError, http.client.HTTPException) as e:  # refused, cut off, or an answer cut in the middle
        if isinstance(e, urllib.error.HTTPError) and e.code not in (403, 429, 500, 502, 503, 504):
            raise
        print(f"the profile stays as it is for now, GitHub is at its hourly limit or busy: {e}")
        return 75  # Pivotal runs this again later
    data = summarize(owner, user if isinstance(user, dict) else {}, repos, events, today)
    now = read("profile/now.md")
    data["not_mine"] = copied(read("data/profile.json"), owner, now)
    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    (DATA.parent / "profile.svg").write_text(picture(data, today))
    now = "" if text(now, 1000) == data["not_mine"] else now
    readme = render(data, read("profile/intro.md"), now, name.lower() != owner.lower(), today)
    (ROOT / "README.md").write_text(readme)
    print(f"profile of {owner}: {len(data['latest'])} repos, {data['stars']} stars, {sum(data['days'])} events")
    return 0


if __name__ == "__main__":
    sys.exit(main())
