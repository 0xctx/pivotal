# 👾 Describe a game in an issue, an AI builds it

**Ask for a browser game in a GitHub issue. An AI agent builds it, you approve it, and it goes live with your name on it.**

[**➡️ Use this template**](https://github.com/0xctx/pivotal-arcade/generate) · [Play the demos](https://0xctx.github.io/pivotal-arcade/) · [How it stays safe](#how-it-stays-safe)

| <a href="https://0xctx.github.io/pivotal-arcade/games/starhop/"><img src="games/starhop/cover.svg" width="270" alt="Starhop, a neon one-button space game"></a> | <a href="https://0xctx.github.io/pivotal-arcade/games/crypt-door/"><img src="games/crypt-door/cover.svg" width="270" alt="Crypt Door, a text-mode dungeon"></a> | <a href="https://0xctx.github.io/pivotal-arcade/games/hyperlane/"><img src="games/hyperlane/cover.svg" width="270" alt="Hyperlane, a 3D racer"></a> |
|---|---|---|
| **Starhop**: leap between planets with one button | **Crypt Door**: a turn-based crypt in ANSI text | **Hyperlane**: a 3D racer, on three.js |

Claude Opus 5.5 built these three demos. Your copy builds with the free models in [`pivotal.toml`](pivotal.toml), or any
you name there.

## Start your own arcade

1. **Use this template**, keep the copy public, and read on there: its links open your repo. Then **Settings** > **Pages** > **Source**: **GitHub Actions**.
2. **Actions** > **pivotal** > **Run workflow**, and type `gallery`. Your arcade is live at `https://<you>.github.io/<repo>/`.
3. **Settings** > **Secrets and variables** > **Actions**: add one free model key. Cloudflare Workers AI's
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`) or Gemini's (`GEMINI_API_KEY`) runs every agent here
   ([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)). Also in **Settings** > **Actions** > **General**, tick **Allow GitHub Actions to create and approve pull
   requests**, then **Save**.
4. Open [a game request](../../issues/new?template=new-game.yml), then comment **`/pivotal game`** on it. A build can
   take an hour or more; **Actions** shows how far it is. When a free key's daily allowance runs out, the build waits and
   starts again on its own. Merge the pull request to publish the game.
   To play it before you merge, check its branch out and run `python3 arcade/build.py`, then
   `python3 -m http.server -d _site`, and open `http://localhost:8000` (the site gets its
   colours when it is published). The test reads a game's code but does not run it.

## Ask for a game

Anyone can open [the request form](../../issues/new?template=new-game.yml). Describe the game in two or three
sentences, then pick:

- **Style**: neon, synthwave, pixel, gameboy, vector, ansi, terminal, paper, pastel, minimal, lowpoly, or a surprise.
- **Engine**: the built-in kit (tiny, loads at once), Phaser, Kaplay, LittleJS, or three.js for 3D.
- **Model**: `artist` (polished), `speedy` (punchy) or `wild` (surprising). With one key, two of them are the same
  model; the Cloudflare and Gemini keys together give three.
- **Twist**: one rule that makes it yours, such as "gravity flips every 10 seconds".

Example: *"A snake that is a train and picks up passengers at stations. Twist: every 5 passengers the tracks flip."*

The request's number and author seed the colours, music and randomness, so the same idea comes out different each time.
Each game page has a button to share your score and one to remix the game. A 👍 on the request is a vote: the gallery
shows the most-loved games, and which model earns the most votes.

## How it stays safe

- **Only you start builds.** A request runs when someone with write access comments `/pivotal game`. If the requester
  edits the issue before the build starts, it stops and asks you to read it again; a later edit is not used.
- **The agent has no keys and no internet**, and may only change files under `games/`.
- **A game runs in a sandboxed frame** with no access to the page, storage or network. `arcade/check.py` refuses code
  that names them. Engines come from npm at pinned versions, checked by sha256.
- **Every game is reviewed in a fresh session, and you merge it.** Games never merge on their own.

## Change it

| File | What it holds |
|---|---|
| [`pivotal.toml`](pivotal.toml) | the jobs: `game`, `gallery`, `votes` (daily) and `remix` (one remix a week, as a pull request; delete it if you do not want it) |
| [`skills/game-maker/SKILL.md`](skills/game-maker/SKILL.md) | how the agent builds a game in each style and engine |
| `arcade/kit.js` | the kit: styles, touch controls, particles, sound, music, text mode, scores |
| `arcade/engines.json` | the engines, each pinned to a version and sha256 |
| `games/` | one folder per game: `game.json`, `game.js` and `cover.svg` |

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
