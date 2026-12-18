"""Builds the Arcade site in _site/: the gallery, one page per game with credits and remix links, all with a strict CSP."""

import html
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlencode

from lib import GAMES, ROOT, games

OUT = ROOT / "_site"
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/pivotal-arcade"
GH = f"https://github.com/{REPO}"
ENGINE = "https://github.com/0xctx/pivotal"
TEMPLATE = "0xctx/pivotal-arcade"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'none'; "
       "media-src 'none'; frame-src 'self'; base-uri 'none'; form-action 'none'")
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731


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
    return "made by the arcade itself"


def card(slug: str, meta: dict) -> str:
    remix = request_url(title=f"Remix: {meta['title']}", idea=f"A remix of {meta['title']}: ", remix=slug)
    chips = "".join(f'<span class="chip">{E(v)}</span>' for v in (meta["model"], meta["style"]) if v)
    return f"""<article class="card">
<a class="play" href="games/{slug}/"><h3>{E(meta["title"])}</h3><p>{E(meta["about"])}</p></a>
<p class="twist">Twist: {E(meta["twist"])}</p>
<p class="meta">{chips}</p>
<p class="by">{credit(meta)}</p>
<p class="acts"><a class="btn" href="games/{slug}/">&#9654; Play</a> <a class="btn ghost" href="{E(remix)}">Remix</a></p>
</article>"""


def play_page(slug: str, meta: dict) -> str:
    """The frame a game runs in: canvas, touch buttons and the kit, which loads game.js only when framed."""
    data = {"slug": slug, "title": meta["title"], "by": meta["by"], "issue": meta["issue"], "style": meta["style"],
            "controls": meta["controls"]}
    attrs = "".join(f' data-{k}="{E(v)}"' for k, v in data.items())
    pad = "".join(f'<button type="button" data-key="{k}" aria-label="{k}">{s}</button>'
                  for k, s in (("left", "&#9664;"), ("up", "&#9650;"), ("down", "&#9660;"), ("right", "&#9654;"),
                               ("action", "&#9679;")))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(meta["title"])}</title>
<link rel="stylesheet" href="../../pivotal.css"><link rel="stylesheet" href="../../style.css"></head>
<body class="play"{attrs}><canvas id="screen" width="960" height="540"></canvas><div class="pad">{pad}</div>
<p class="direct-note">This game plays on <a href="./" target="_top">its page</a>.</p>
<script src="../../kit.js"></script></body></html>
"""


def vote_line(meta: dict) -> str:
    if not meta["issue"]:
        return ""
    return (f'<p class="vote">Like it? <a href="{GH}/issues/{meta["issue"]}">Vote with a &#128077; on '
            f'#{meta["issue"]}</a>: the leaderboard counts every day.</p>')


def game_page(slug: str, meta: dict) -> str:
    remix = request_url(title=f"Remix: {meta['title']}", idea=f"A remix of {meta['title']}: ", remix=slug)
    origin = ""
    if meta.get("remix_of"):
        origin = f' A remix of <a href="../{E(meta["remix_of"])}/">{E(meta["remix_of"])}</a>.'
    maker = "made by <b>hand</b>" if meta["model"] == "hand-made" else f'built by the model <b>{E(meta["model"])}</b>'
    who = f"{credit(meta)}, {maker}" if meta["issue"] else maker[0].upper() + maker[1:]
    body = f"""<header><a href="../../">&#8592; Arcade</a></header>
<main><iframe id="frame" class="screen" src="play.html" sandbox="allow-scripts" title="{E(meta["title"])}"></iframe>
<section class="about"><h1>{E(meta["title"])}</h1><p>{E(meta["about"])}</p>
<p class="by">{who} in the style <b>{E(meta["style"])}</b>. Twist: {E(meta["twist"])}.{origin}</p>
{vote_line(meta)}
<p class="acts"><a class="btn" href="{E(remix)}">Remix this game</a>
<a class="btn ghost" href="{E(request_url())}">Request your own</a></p></section></main>"""
    asked = f" Asked for by @{meta['by']} and built by an AI." if meta["issue"] else ""
    desc = f"{meta['about']}{asked} Play it, then request your own."
    return page(f"{meta['title']} · Arcade", desc, body, 2, ' class="game"', '<script src="../../focus.js"></script>')


def build() -> int:
    all_games = games()
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "games").mkdir(parents=True)
    here = Path(__file__).resolve().parent
    for name in ("kit.js", "style.css", "focus.js"):
        shutil.copyfile(here / name, OUT / name)
    for slug, meta in all_games:
        d = OUT / "games" / slug
        d.mkdir()
        shutil.copyfile(GAMES / slug / "game.js", d / "game.js")
        (d / "index.html").write_text(game_page(slug, meta))
        (d / "play.html").write_text(play_page(slug, meta))
    people = len({m["by"] for _, m in all_games if m["issue"]})
    cards = "\n".join(card(s, m) for s, m in all_games)
    count = f"{len(all_games)} game{'s' if len(all_games) != 1 else ''} so far"
    if people:
        count += f", asked for by {people} {'people' if people != 1 else 'person'}"
    body = f"""<header class="hero"><h1><span aria-hidden="true">&#128377;&#65039;</span> <span class="glow">Arcade</span></h1>
<p class="lead">Ask for a game in one GitHub issue. An AI builds it, a person checks it, and it lands here, with your
name on it. {count}.</p>
<p class="acts"><a class="btn big" href="{E(request_url())}">Request a game</a>
<a class="btn big ghost" href="#leaderboard">Leaderboard</a>
<a class="btn big ghost" href="#how">How it works</a></p></header>
<main><section class="grid">{cards}</section>
{leaderboard(all_games, load_votes())}
<section id="how" class="how"><h2>How it works</h2><ol>
<li><b>Ask.</b> Open <a href="{E(request_url())}">the game request form</a>: describe your game, pick a model, a
style and a twist. Example: "a snake that is a train and eats passengers", model <i>wild</i>, style <i>pixel</i>,
twist "every 5 points the tracks flip".</li>
<li><b>Approve.</b> The arcade's owner comments <code>/pivotal game</code> on it. That starts a Pivotal agent on
GitHub Actions, sealed in a container with no keys and no internet.</li>
<li><b>Build and check.</b> The agent writes the game, a test checks it, a second model reviews it, and a pull request
names you. When it is merged, the gallery rebuilds and your game is live.</li>
</ol><p>Same idea, different game: your issue number and login seed the colours, the style picks the look, and the
model you choose writes it its own way. Remix any game to make your version.</p></section></main>"""
    desc = f"{len(all_games)} games, each asked for in a GitHub issue and built by AI. Request yours."
    (OUT / "index.html").write_text(page("Arcade: request a game, an AI builds it", desc, body, 0))
    (OUT / ".nojekyll").write_text("")
    print(f"built {len(all_games)} games")
    return 0


if __name__ == "__main__":
    sys.exit(build())
