"""Builds the Arcade site in _site/: the gallery, a page per game with credit, share and remix, and the pinned engines."""

import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import tarfile
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode

from lib import GAMES, ROOT, games

OUT = ROOT / "_site"
ENGINES = {k: v for k, v in json.loads((ROOT / "arcade" / "engines.json").read_text()).items() if not k.startswith("_")}
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/pivotal-arcade"
GH = f"https://github.com/{REPO}"
ENGINE = "https://github.com/0xctx/pivotal"
TEMPLATE = "0xctx/pivotal-arcade"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'none'; "
       "media-src 'none'; frame-src 'self'; base-uri 'none'; form-action 'none'")
# The game frame: sandboxed with no same origin, so it reaches no page, storage or network. Engines set inline styles
# and make pictures and sounds in memory, so the frame allows those; scripts still come only from this site.
PLAY_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; media-src 'self' data: blob:; connect-src 'none'; frame-src 'none'; "
            "worker-src 'none'; base-uri 'none'; form-action 'none'")
# Ideas on the front page: each opens the request form filled in.
IDEAS = [
    ("🐍 Train snake", "A snake that is a train: pick up passengers at stations, and every passenger makes it longer.",
     "pixel"),
    ("🚪 BBS door", "A BBS door game in 80x25 ANSI text: explore a dungeon one turn at a time, find gold, flee monsters.",
     "ansi"),
    ("🌆 Synthwave racer", "Drive a neon car down an endless 3D highway at sunset, weaving through traffic.",
     "synthwave"),
    ("🐱 Cat pong", "Pong, but the ball is a cat that dodges your paddle when it gets bored.", "pastel"),
    ("👾 Vector defence", "Defend a city from falling glowing wireframe meteors with a turret that aims itself.",
     "vector"),
    ("🎮 Pocket quest", "A tiny Game Boy style adventure: one screen, three keys, a boss at the end.", "gameboy"),
]
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731


def download(url: str) -> bytes:
    """An engine's npm tarball: from the folder ARCADE_ENGINE_CACHE names when it is set (offline builds and tests),
    else from the npm registry, at most 60 MB. The pinned sha256 checks it either way."""
    if not url.startswith("https://registry.npmjs.org/"):
        raise ValueError(f"{url}: engines come only from registry.npmjs.org")
    if os.environ.get("ARCADE_ENGINE_CACHE"):
        return (Path(os.environ["ARCADE_ENGINE_CACHE"]) / url.rsplit("/", 1)[1]).read_bytes()
    with urllib.request.urlopen(url, timeout=120) as r:  # noqa: S310 (https only, checked above)
        data = r.read(60_000_001)
    if len(data) > 60_000_000:
        raise ValueError(f"{url}: larger than 60 MB")
    return data


def engine_files(name: str, get=download) -> dict[str, bytes]:
    """The files the site serves for one engine, each checked against its pinned sha256, plus its license."""
    spec = ENGINES[name]
    with tarfile.open(fileobj=io.BytesIO(get(spec["tarball"])), mode="r:gz") as tar:
        def read(member: str) -> bytes:
            info = tar.getmember(member)
            if not info.isfile() or info.size > 30_000_000:
                raise ValueError(f"{member} is not a file of at most 30 MB")
            return tar.extractfile(info).read()
        out = {}
        for served, (member, sha) in spec["files"].items():
            data = read(member)
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError(f"{name} {spec['version']}: {member} does not match its pinned sha256")
            out[served] = data
        license_path, license_sha = spec["license"]
        out["LICENSE.txt"] = read(license_path)
        if hashlib.sha256(out["LICENSE.txt"]).hexdigest() != license_sha:
            raise ValueError(f"{name} {spec['version']}: {license_path} does not match its pinned sha256")
    if "module" in spec:  # an ES module engine: a two-line loader makes it a global, as the classic ones are
        if not re.fullmatch(r"[A-Z][A-Za-z]{1,20}", spec["global"]):
            raise ValueError(f"{name}: global must be one capitalised word")
        out["boot.js"] = (f'// Loads {spec["name"]} {spec["version"]} and makes it the global {spec["global"]}.\n'
                          f'import * as engine from "./{spec["module"]}";\nself.{spec["global"]} = engine;\n').encode()
    return out


def load_votes() -> dict[str, int]:
    """data/votes.json from the votes job: issue number -> votes. Anything malformed counts as no votes."""
    p = ROOT / "data" / "votes.json"
    try:
        v = json.loads(p.read_text()).get("votes", {}) if p.is_file() and not p.is_symlink() else {}
    except (ValueError, AttributeError):
        return {}
    return {k: n for k, n in v.items() if isinstance(k, str) and k.isdigit() and isinstance(n, int) and n >= 0} \
        if isinstance(v, dict) else {}


def leaderboard(all_games: list, votes: dict[str, int]) -> str:
    """The most-loved games and which model list built the best ones, by votes on their request issues."""
    rated = [(votes.get(str(m["issue"]), 0), s, m) for s, m in all_games if m["issue"]]
    top = sorted((x for x in rated if x[0] > 0), key=lambda x: (-x[0], x[1]))[:5]
    if not rated:
        return (f'<section id="leaderboard" class="how"><h2>&#127942; Leaderboard</h2><p>No requested games yet. '
                f'<a href="{E(request_url())}">Request the first one</a>; every game here can be voted for, and the '
                "leaderboard shows which model builds the best games.</p></section>")
    models: dict[str, list[int]] = {}
    for n, _s, m in rated:
        models.setdefault(m["model"], []).append(n)
    rows = sorted(models.items(), key=lambda kv: (-sum(kv[1]) / len(kv[1]), kv[0]))
    table = "".join(f"<tr><th scope=\"row\">{E(name)}</th><td>{len(ns)}</td><td>{sum(ns)}</td>"
                    f"<td>{sum(ns) / len(ns):.1f}</td></tr>" for name, ns in rows)
    loved = "".join(f'<li><a href="games/{s}/">{E(m["title"])}</a>, {n} vote{"s" if n != 1 else ""}</li>'
                    for n, s, m in top) or "<li>No votes yet: be the first.</li>"
    return f"""<section id="leaderboard" class="how"><h2>&#127942; Leaderboard</h2>
<p>Vote for a game by reacting &#128077; on its request issue (the link on every game). Counted daily.</p>
<h3>Most loved</h3><ol>{loved}</ol>
<h3>Which model builds the best games?</h3>
<table><thead><tr><th scope="col">Model</th><th scope="col">Games</th><th scope="col">Votes</th>
<th scope="col">Votes per game</th></tr></thead><tbody>{table}</tbody></table></section>"""


def request_url(**fields) -> str:
    """The new-game issue form, with fields filled in (GitHub fills a form field from the query key of its id)."""
    return f"{GH}/issues/new?" + urlencode({"template": "new-game.yml", **fields})


def remix_url(slug: str, meta: dict) -> str:
    return request_url(title=f"Remix: {meta['title']}", idea=f"A remix of {meta['title']}: ", remix=slug)


def page(title: str, desc: str, body: str, depth: int, attrs: str = "", extra_js: str = "") -> str:
    up = "../" * depth
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title><meta name="description" content="{E(desc)}">
<meta property="og:title" content="{E(title)}"><meta property="og:description" content="{E(desc)}">
<meta property="og:type" content="website"><meta name="twitter:card" content="summary">
<link rel="stylesheet" href="{up}pivotal.css"><link rel="stylesheet" href="{up}style.css"></head>
<body{attrs}><header class="pv-top"><span class="badge">⚡ runs itself</span><a href="{GH}">source</a></header>{body}
<footer class="pv-foot"><span>made with Pivotal · <a href="{ENGINE}">⭐ 0xctx/pivotal</a></span>
<span>A game with a requester was asked for in a GitHub issue and built by an AI agent.
<a href="https://github.com/{TEMPLATE}/generate">Start your own arcade</a></span></footer>
{extra_js}</body></html>
"""


def credit(meta: dict) -> str:
    if meta["issue"]:
        who = f'<a href="https://github.com/{E(meta["by"])}">@{E(meta["by"])}</a>'
        return f'requested by {who} in <a href="{GH}/issues/{meta["issue"]}">#{meta["issue"]}</a>'
    if meta["by"] != "pivotal":
        return f'by {E(meta["by"])}'
    return "a remix the arcade made" if meta["remix_of"] else "a demo that comes with the template"


def engine_name(meta: dict) -> str:
    return "the kit" if meta["engine"] == "kit" else ENGINES[meta["engine"]]["name"]


def cover(slug: str, meta: dict, up: str = "") -> str:
    """The card's picture: the game's cover.svg, or its title on the style's colours."""
    if (GAMES / slug / "cover.svg").is_file():
        return f'<img class="cover" src="{up}games/{slug}/cover.svg" alt="" width="480" height="270" loading="lazy">'
    return f'<span class="cover blank" aria-hidden="true">{E(meta["title"])}</span>'


def card(slug: str, meta: dict) -> str:
    chips = "".join(f'<span class="chip">{E(v)}</span>' for v in (meta["style"], engine_name(meta), meta["model"]) if v)
    return f"""<article class="card">
<a class="play" href="games/{slug}/">{cover(slug, meta)}<h3>{E(meta["title"])}</h3><p>{E(meta["about"])}</p></a>
<p class="twist">Twist: {E(meta["twist"])}</p>
<p class="meta">{chips}</p>
<p class="by">{credit(meta)}</p>
<p class="acts"><a class="btn" href="games/{slug}/">&#9654; Play</a>
<a class="btn ghost" href="{E(remix_url(slug, meta))}">Remix</a></p>
</article>"""


def play_page(slug: str, meta: dict) -> str:
    """The frame a game runs in: its screen, touch buttons, its engine and the kit, which loads game.js only when
    framed."""
    data = {"slug": slug, "title": meta["title"], "by": meta["by"], "issue": meta["issue"], "style": meta["style"],
            "controls": meta["controls"], "engine": meta["engine"]}
    attrs = "".join(f' data-{k}="{E(v)}"' for k, v in data.items())
    pad = "".join(f'<button type="button" data-key="{k}" aria-label="{k}">{s}</button>'
                  for k, s in (("left", "&#9664;"), ("up", "&#9650;"), ("down", "&#9660;"), ("right", "&#9654;"),
                               ("action", "&#9679;")))
    eng = ""
    if meta["engine"] != "kit":
        spec = ENGINES[meta["engine"]]
        src = f"../../engines/{meta['engine']}/"
        eng = (f'<script type="module" src="{src}boot.js"></script>' if "module" in spec
               else f'<script src="{src}{spec["load"]}"></script>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{PLAY_CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(meta["title"])}</title>
<link rel="stylesheet" href="../../pivotal.css"><link rel="stylesheet" href="../../style.css"></head>
<body class="play"{attrs}><canvas id="screen" width="960" height="540"></canvas><div class="pad">{pad}</div>
<p id="hud" aria-live="polite"></p><p id="banner" hidden><b></b><span></span></p>
<p class="direct-note">This game plays on <a href="./" target="_top">its page</a>.</p>
{eng}<script src="../../kit.js"></script></body></html>
"""


def vote_line(meta: dict) -> str:
    if not meta["issue"]:
        return ""
    return (f'<p class="vote">Like it? <a href="{GH}/issues/{meta["issue"]}">Vote with a &#128077; on '
            f'#{meta["issue"]}</a>: the leaderboard counts every day.</p>')


def game_page(slug: str, meta: dict) -> str:
    remix = remix_url(slug, meta)
    origin = ""
    if meta.get("remix_of"):
        origin = f' A remix of <a href="../{E(meta["remix_of"])}/">{E(meta["remix_of"])}</a>.'
    maker = f'built by the model <b>{E(meta["model"])}</b>'
    who = f"{credit(meta)}, {maker}" if meta["issue"] else maker[0].upper() + maker[1:]
    body = f"""<header><a href="../../">&#8592; Arcade</a></header>
<main><iframe id="frame" class="screen" src="play.html" sandbox="allow-scripts" title="{E(meta["title"])}"></iframe>
<section id="share" class="share" hidden data-title="{E(meta["title"])}">
<p class="share-line"><b id="share-score"></b></p>
<p class="acts"><button type="button" class="btn" id="share-copy">Copy my score</button>
<a class="btn ghost" id="share-x" href="https://x.com/intent/post" target="_blank" rel="noopener">Post on X</a>
<a class="btn ghost" id="share-bsky" href="https://bsky.app/intent/compose" target="_blank" rel="noopener">Post on Bluesky</a>
<a class="btn ghost" href="{E(remix)}">Remix it</a></p></section>
<section class="about"><h1>{E(meta["title"])}</h1><p>{E(meta["about"])}</p>
<p class="by">{who}, in the style <b>{E(meta["style"])}</b> with {E(engine_name(meta))}.
Twist: {E(meta["twist"].rstrip("."))}.{origin}</p>
<p class="controls">&#127918; {E(meta["controls"])}</p>
{vote_line(meta)}
<p class="acts"><a class="btn" href="{E(remix)}">Remix this game</a>
<a class="btn ghost" href="{E(request_url())}">Request your own</a></p></section></main>"""
    asked = f" Asked for by @{meta['by']} and built by an AI." if meta["issue"] else ""
    desc = f"{meta['about']}{asked} Play it, beat the score, then remix it."
    return page(f"{meta['title']} · Arcade", desc, body, 2, ' class="game"', '<script src="../../page.js"></script>')


def ideas() -> str:
    url = lambda label, idea, style: request_url(title="Game: " + label[2:].strip(), idea=f"{idea} Style: {style}.")  # noqa: E731
    links = "".join(f'<a class="idea" href="{E(url(label, idea, style))}">'
                    f'{E(label)}<small>{E(style)}</small></a>' for label, idea, style in IDEAS)
    return f'<section class="ideas" aria-label="Ideas to start from"><h2>Start from an idea</h2>{links}</section>'


def build(get=download) -> int:
    all_games = games()
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "games").mkdir(parents=True)
    here = Path(__file__).resolve().parent
    for name in ("kit.js", "style.css", "page.js"):
        shutil.copyfile(here / name, OUT / name)
    failed = set()
    for name in sorted({m["engine"] for _, m in all_games} - {"kit"}):
        try:
            files = engine_files(name, get)
        except (OSError, HTTPException) as e:  # npm or the network is down: keep the site that is live, try again next run
            print(f"engine {name}: could not download it ({e}); the gallery is not rebuilt this time")
            return 1 if isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code != 429 else 75  # 75: try later
        except (ValueError, KeyError, tarfile.TarError) as e:
            print(f"engine {name}: {e}; its games are left out of this build")
            failed.add(name)
            continue
        (OUT / "engines" / name).mkdir(parents=True)
        for served, data in files.items():
            (OUT / "engines" / name / served).write_bytes(data)
    all_games = [(s, m) for s, m in all_games if m["engine"] not in failed]
    kept = {s for s, _ in all_games}
    all_games = [(s, {**m, "remix_of": m["remix_of"] if m["remix_of"] in kept else ""}) for s, m in all_games]
    for slug, meta in all_games:
        d = OUT / "games" / slug
        d.mkdir()
        for f in ("game.js", "cover.svg"):
            if (GAMES / slug / f).is_file():
                shutil.copyfile(GAMES / slug / f, d / f)
        (d / "index.html").write_text(game_page(slug, meta))
        (d / "play.html").write_text(play_page(slug, meta))
    people = len({m["by"] for _, m in all_games if m["issue"]})
    cards = "\n".join(card(s, m) for s, m in all_games)
    count = f"{len(all_games)} game{'s' if len(all_games) != 1 else ''} so far"
    if people:
        count += f", asked for by {people} {'people' if people != 1 else 'person'}"
    body = f"""<header class="hero"><h1><span aria-hidden="true">&#128377;&#65039;</span> <span class="glow">Arcade</span></h1>
<p class="lead">Describe a game in one GitHub issue. An AI builds it, a person checks it, and it lands here with your
name on it: neon arcade, 8-bit, Game Boy, BBS door, vector, 3D, anything. {count}.</p>
<p class="acts"><a class="btn big" href="{E(request_url())}">Request a game</a>
<a class="btn big ghost" href="#leaderboard">Leaderboard</a>
<a class="btn big ghost" href="#how">How it works</a></p></header>
<main><section class="grid">{cards}</section>
{ideas()}
{leaderboard(all_games, load_votes())}
<section id="how" class="how"><h2>How it works</h2><ol>
<li><b>Ask.</b> Open <a href="{E(request_url())}">the game request form</a>: describe your game, then pick a style
(neon, synthwave, pixel, Game Boy, vector, BBS door, terminal, paper, pastel, minimal, low-poly 3D), an engine (the
kit, Phaser, Kaplay, LittleJS or three.js, or let the AI pick), a model and a twist.</li>
<li><b>Approve.</b> The arcade's owner comments <code>/pivotal game</code> on it. That starts a Pivotal agent on
GitHub Actions, sealed in a container with no keys and no internet.</li>
<li><b>Build and check.</b> The agent writes the game, a test checks it, a second model reviews it, and a pull request
names you. When it is merged, the gallery rebuilds and your game is live.</li>
<li><b>Play, share, remix.</b> Beat a score and share it, or press <b>Remix</b> to ask for your own version of any game.</li>
</ol><p>Same idea, different game: your issue number and login seed the colours and the music, the style picks the
look, and the model you choose writes it its own way.</p></section></main>"""
    desc = f"{len(all_games)} browser games built by AI. Describe yours in a GitHub issue and play it here."
    (OUT / "index.html").write_text(page("Arcade: request a game, an AI builds it", desc, body, 0))
    (OUT / ".nojekyll").write_text("")
    print(f"built {len(all_games)} games")
    return 0


if __name__ == "__main__":
    sys.exit(build())
