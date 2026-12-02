"""Build a knowledge-base bundle from raw transcripts, with a model for the extraction and for the fixes. Stdlib only.

    python3 tools/kb/build_kb.py --raw raw --out kb-bundle [--runner omp[:MODEL]] [--work kb-work]
        [--channels channels.json] [--retry-failed] [--limit N] [--date YYYY-MM-DD]

The stages, in order:

1. extract: for each raw transcript not done yet, one call to the runner (up to ATTEMPTS calls) that answers with a JSON
   object: a description, a summary, tags, the concepts and the entities of the video, each with timestamped quotes. Every
   quote is checked word for word against the transcript at its timestamp (quotes.py). A quote that fails is dropped and
   counted. A video with no valid quote, or with no valid concept or entity, fails. Each result is written to
   WORK/extract/<id>.json, and WORK/state.json records done and failed videos, so an interrupted run resumes where it stopped.
   No tool is given to the model.
2. write: the bundle in --out, from the done videos, with no model call. One source page per video (summary, quotes, links
   to its concepts and entities, the video's link); one page per concept and per entity (merged across videos by slug);
   the folder indexes and the root index. The output folder must be new or empty, and it may not be inside raw/.
3. check and fix: check_kb.check, and the quote check of every source page against its raw transcript. Up to FIX_ROUNDS
   rounds: each page with a problem goes to the runner once, with its problems, and its answer replaces the page only when
   it is a page of the same kind. Then the check runs again. A bundle that still fails is left in place and the build exits 1.

Quality of an open model's extraction is UNMEASURED here. tools/kb/compare.py measures the quote-validity rate on a sample.
"""

import argparse
import datetime
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # tools/kb: runners, quotes
sys.path.insert(0, str(HERE.parent))  # tools/: channels, rawfmt
sys.path.insert(0, str(HERE.parents[1]))  # the example root: okf.py, check_kb.py

import channels  # noqa: E402
import check_kb  # noqa: E402
import okf  # noqa: E402
import quotes  # noqa: E402
import rawfmt  # noqa: E402
import runners  # noqa: E402

ATTEMPTS = 2
FIX_ROUNDS = 3
FIX_PAGES_PER_ROUND = 20
MAX_PROMPT_CHARS = 120000
MAX_QUOTES_ON_SOURCE = 12
MAX_FIX_CHARS = 20000
SITE_TITLE = "Knowledge base"
ENTITY_DIR = {"tool": "tools", "person": "people", "organization": "organizations"}
QUOTE_TIME = re.compile(r"^\d{1,2}:[0-5]\d:[0-5]\d$")
PROBLEM = re.compile(r"^([^:\n]+):(\d+): (.*)$")

_QUOTE = {"type": "object", "additionalProperties": False, "required": ["ts", "text"], "properties": {
    "ts": {"type": "string", "maxLength": 8},
    "text": {"type": "string", "minLength": 1, "maxLength": 280}}}
_ITEM = {"type": "object", "additionalProperties": False, "required": ["name", "description", "quotes"], "properties": {
    "name": {"type": "string", "minLength": 1, "maxLength": 80},
    "description": {"type": "string", "minLength": 1, "maxLength": 300},
    "quotes": {"type": "array", "maxItems": 3, "items": _QUOTE}}}
_ENTITY = {"type": "object", "additionalProperties": False,
           "required": ["name", "subtype", "description", "quotes"], "properties": {
               "name": {"type": "string", "minLength": 1, "maxLength": 80},
               "subtype": {"type": "string", "enum": sorted(ENTITY_DIR)},
               "description": {"type": "string", "minLength": 1, "maxLength": 300},
               "quotes": {"type": "array", "maxItems": 3, "items": _QUOTE}}}
EXTRACTION = {"type": "object", "additionalProperties": False,
              "required": ["description", "summary", "tags", "concepts", "entities"], "properties": {
                  "description": {"type": "string", "minLength": 1, "maxLength": 300},
                  "summary": {"type": "string", "minLength": 1, "maxLength": 1000},
                  "tags": {"type": "array", "maxItems": 10, "items": {"type": "string", "minLength": 1, "maxLength": 40}},
                  "concepts": {"type": "array", "maxItems": 12, "items": _ITEM},
                  "entities": {"type": "array", "maxItems": 12, "items": _ENTITY}}}
FIX = {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
    "text": {"type": "string", "minLength": 1, "maxLength": MAX_FIX_CHARS}}}

INSTRUCTIONS = """You read ONE transcript of a YouTube video, for a knowledge base of what the videos teach. The transcript
is given as lines "[H:MM:SS] text", one line per segment.

Return:
- description: one sentence about the video, in your own words.
- summary: two to four sentences about what the video teaches.
- tags: up to 10 lowercase words with hyphens, such as "bread" or "sourdough-starter".
- concepts: up to 12 durable ideas the video explains. Each has a name, a one-sentence description in your own words,
  and up to 3 quotes.
- entities: up to 12 named tools, people or organizations the video uses or discusses. Each has a name, a subtype (tool,
  person or organization), a one-sentence description and up to 3 quotes.

A quote is copied word for word from ONE transcript line: its text is that line's words exactly, and its ts is that
line's timestamp. Do not correct, shorten or reword a quote. Give a quote only when you can copy it exactly; otherwise
give none.

Spell these names as written: {glossary}
Use only what the transcript says. Do not use any tool."""

FIX_INSTRUCTIONS = """You repair ONE page of an Open Knowledge Format knowledge base. The page is given, then the problems
the checker found in it, each with its line number. Change only what those problems need. Keep the frontmatter block
(between the two --- lines) and every link that is not in a problem. A quote line that is not verbatim must be deleted,
not changed: you cannot see the transcript. Return the whole corrected page as its text."""


class ExtractError(Exception):
    """A video that is not extracted: the reason is a short code the state records. The quote counts are the quotes the
    runner gave that reached the check (quotes_total) and how many of them were verbatim (quotes_valid)."""

    def __init__(self, reason: str, detail: str = "", *, quotes_total: int = 0, quotes_valid: int = 0):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.quotes_total = quotes_total
        self.quotes_valid = quotes_valid


def say(message: str) -> None:
    print(f"build_kb: {message}", flush=True)


def ts_seconds(text: str):
    """Whole seconds of a quote's timestamp, or None when it is not H:MM:SS."""
    if not isinstance(text, str) or not QUOTE_TIME.match(text):
        return None
    return rawfmt.seconds_of(text)


def verify(answer: dict, raw: rawfmt.Raw) -> dict:
    """The extraction with every quote checked. Raises ExtractError when no quote or no concept or entity is valid."""
    index = quotes.Index(raw.segments)
    counts = {"total": 0, "valid": 0}

    def keep(items: list) -> list:
        out = []
        for item in items:
            kept = []
            for quote in item["quotes"]:
                counts["total"] += 1
                text = rawfmt.clean(quote["text"], 280)
                seconds = ts_seconds(quote["ts"])
                if seconds is None or quotes.check(text, seconds, index):
                    continue
                counts["valid"] += 1
                kept.append({"seconds": seconds, "text": text})
            if kept:
                out.append({key: value for key, value in item.items() if key != "quotes"} | {"quotes": kept})
        return out

    concepts = keep(answer["concepts"])
    entities = keep(answer["entities"])
    if counts["valid"] == 0:
        raise ExtractError("no_valid_quote", f"0 of {counts['total']} quotes are verbatim at their timestamps",
                           quotes_total=counts["total"], quotes_valid=counts["valid"])
    if not concepts and not entities:
        raise ExtractError("no_item", "no concept or entity has a verbatim quote",
                           quotes_total=counts["total"], quotes_valid=counts["valid"])
    for item in concepts + entities:
        item["name"] = md_plain(item["name"])[:80]
        item["description"] = md_plain(item["description"])[:300]
    tags = [t for t in answer["tags"] if okf.TAG.match(t) and t != "index"][:10]
    return {"description": md_plain(answer["description"])[:300], "summary": md_plain(answer["summary"])[:1000],
            "tags": tags, "concepts": concepts, "entities": entities,
            "quotes_total": counts["total"], "quotes_valid": counts["valid"]}


def extract_one(raw: rawfmt.Raw, spec: runners.Spec, glossary=(), *, timeout: float = runners.TIMEOUT_SECONDS) -> dict:
    """The verified extraction of one video, with the runner and attempt count. Raises ExtractError; nothing is written."""
    if not raw.published:
        raise ExtractError("no_date", "the transcript has no upload date, and a source page needs one")
    if not raw.channel.strip():
        raise ExtractError("no_channel", "the transcript has no channel name")
    payload = "\n".join(f"[{rawfmt.stamp(s.seconds)}] {s.text}" for s in raw.segments)
    if len(payload) > MAX_PROMPT_CHARS:
        raise ExtractError("too_long", f"the transcript is longer than {MAX_PROMPT_CHARS} characters")
    prompt = runners.frame(INSTRUCTIONS.format(glossary=", ".join(glossary) or "none"), EXTRACTION, payload)
    reason, detail, attempts = "no_answer", "", 0
    spent = {"total": 0, "valid": 0}  # the quotes of every attempt that reached the check and failed there
    started = time.monotonic()
    for attempts in range(1, ATTEMPTS + 1):
        try:
            answer = runners.call(spec, prompt, EXTRACTION, timeout=timeout)
            result = verify(answer, raw)
        except runners.RunnerError as exc:
            reason, detail = exc.reason, exc.detail
            continue
        except ExtractError as exc:
            reason, detail = exc.reason, str(exc)
            spent["total"] += exc.quotes_total
            spent["valid"] += exc.quotes_valid
            continue
        return result | {"runner": spec.runner, "model": spec.model, "attempts": attempts,
                         "seconds": round(time.monotonic() - started, 1)}
    raise ExtractError(reason, detail, quotes_total=spent["total"], quotes_valid=spent["valid"])


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"schema": 1, "videos": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SystemExit(f"build_kb: refused: {path} is not JSON; move it aside to start again") from exc
    if not isinstance(state, dict) or not isinstance(state.get("videos"), dict):
        raise SystemExit(f"build_kb: refused: {path} is not a build state")
    return state


def save_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def extract_all(raws: dict, spec: runners.Spec, work: Path, glossary, *, retry_failed: bool, limit: int) -> dict:
    """Extract every raw transcript that is not done. Returns the verified extractions by video id."""
    state_path = work / "state.json"
    state = load_state(state_path)
    extract_dir = work / "extract"
    done = {}
    attempted = 0
    for stem in sorted(raws, key=lambda s: raws[s].youtube_id):
        raw = raws[stem]
        video = raw.youtube_id
        record = state["videos"].get(video, {})
        result_path = extract_dir / f"{video}.json"
        if record.get("status") == "done" and result_path.exists():
            try:
                done[video] = json.loads(result_path.read_text(encoding="utf-8"))
                continue
            except ValueError:
                pass  # an unreadable result is extracted again, and overwritten
        if record.get("status") == "failed" and not retry_failed:
            continue
        if limit and attempted >= limit:
            break
        attempted += 1
        try:
            result = extract_one(raw, spec, glossary)
        except ExtractError as exc:
            state["videos"][video] = {"status": "failed", "reason": exc.reason, "runner": spec.runner, "model": spec.model}
            save_json(state_path, state)
            say(f"{video} failed: {exc.reason}")
            continue
        result["youtube_id"] = video
        save_json(result_path, result)
        done[video] = result
        state["videos"][video] = {"status": "done", "runner": spec.runner, "model": spec.model,
                                  "quotes": [result["quotes_valid"], result["quotes_total"]]}
        save_json(state_path, state)
        say(f"{video} done: {result['quotes_valid']}/{result['quotes_total']} quotes verbatim, "
            f"{len(result['concepts'])} concept(s), {len(result['entities'])} entity(ies), {result['seconds']} s")
    return done


def md_plain(text: str) -> str:
    """Text for a page: only letters, digits, spaces and . , ; : ' ! ? - survive, and every other character becomes a space.
    So no markdown link, heading, code or HTML can come from model text. The quote check reads words, and a space or an
    apostrophe is a word break to it as much as any other punctuation, so a verbatim quote keeps its words."""
    return " ".join(re.sub(r"[^\w\s.,;:'!?-]", " ", rawfmt.clean(text, 2000)).split())


def frontmatter(pairs) -> str:
    """The frontmatter block: text values double-quoted (rawfmt.front), a tag list as a flow list of plain words."""
    lines = ["---"]
    for key, value in pairs:
        if isinstance(value, list):
            lines.append(f"{key}: [{', '.join(value)}]" if value else f"{key}: []")
        else:
            lines.append(f"{key}: {rawfmt.front(value, 300)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def write_bundle(out: Path, extracts: dict, raws: dict, today: str) -> int:
    """Write the bundle from the verified extractions. Returns the number of files written."""
    by_id = {raw.youtube_id: stem for stem, raw in raws.items()}
    used = set()

    def unique(title: str, suffix: str) -> str:
        base = title or "Untitled"
        candidate, number = base, 2
        if candidate in used:
            candidate = f"{base} ({suffix})"
        while candidate in used:
            candidate = f"{base} ({suffix} {number})"
            number += 1
        used.add(candidate)
        return candidate

    sources = []
    for video in sorted(extracts, key=lambda v: by_id.get(v, v)):
        stem = by_id[video]
        raw = raws[stem]
        sources.append({"stem": stem, "video": video, "raw": raw, "ext": extracts[video],
                        "title": unique(md_plain(raw.title)[:120] or stem, "video")})
    concepts, entities = {}, {}
    for source in sources:
        for item in source["ext"]["concepts"]:
            slug = rawfmt.slugify(item["name"])
            if slug:
                entry = concepts.setdefault(slug, {"name": rawfmt.clean(item["name"], 80),
                                                   "description": rawfmt.clean(item["description"], 300), "sources": set()})
                entry["sources"].add(source["stem"])
        for item in source["ext"]["entities"]:
            slug = rawfmt.slugify(item["name"])
            if slug:
                entry = entities.setdefault(slug, {"name": rawfmt.clean(item["name"], 80), "subtype": item["subtype"],
                                                   "description": rawfmt.clean(item["description"], 300), "sources": set()})
                entry["sources"].add(source["stem"])
    for slug in concepts:
        concepts[slug]["title"] = unique(concepts[slug]["name"], "concept")
    for slug in entities:
        entities[slug]["title"] = unique(entities[slug]["name"], "entity")
    concept_link = {slug: f"concepts/{slug}.md" for slug in concepts}
    entity_link = {slug: f"entities/{ENTITY_DIR[e['subtype']]}/{slug}.md" for slug, e in entities.items()}
    by_stem = {source["stem"]: source for source in sources}

    def cited_by(entry: dict, up: str) -> list:
        """The "## Sources" bullets of a concept or entity: one link to each source page that cites it, by title.
        up is the path from the page's folder to the bundle root: "../" for concepts/, "../../" for entities/<kind>/."""
        titled = sorted(((by_stem[s]["title"], s) for s in entry["sources"]))
        return [f"- [{md_plain(title)}]({up}sources/{stem}.md)" for title, stem in titled]

    pages = {}
    for source in sources:
        stem, raw, ext = source["stem"], source["raw"], source["ext"]
        mine_c = sorted((s for s, c in concepts.items() if stem in c["sources"]), key=lambda s: concepts[s]["title"])
        mine_e = sorted((s for s, e in entities.items() if stem in e["sources"]), key=lambda s: entities[s]["title"])
        seen, lines = set(), []
        for item in ext["concepts"] + ext["entities"]:
            for quote in item["quotes"]:
                key = (quote["seconds"], quote["text"])
                if key not in seen:
                    seen.add(key)
                    lines.append((quote["seconds"], quote["text"]))
        lines.sort()
        body = [md_plain(ext["summary"]), "", "## Quotes", ""]
        body += [f'- [{rawfmt.stamp(sec)}] "{md_plain(text)}"' for sec, text in lines[:MAX_QUOTES_ON_SOURCE]]
        if mine_c:
            body += ["", "## Concepts", ""]
            body += [f"- [{md_plain(concepts[s]['title'])}](../{concept_link[s]})" for s in mine_c]
        if mine_e:
            body += ["", "## Entities", ""]
            body += [f"- [{md_plain(entities[s]['title'])}](../{entity_link[s]})" for s in mine_e]
        body += ["", "## Sources", "", f"- [Watch the video on YouTube](https://www.youtube.com/watch?v={raw.youtube_id})"]
        pairs = [("type", "source"), ("title", source["title"]), ("description", ext["description"]),
                 ("youtube_id", raw.youtube_id), ("url", f"https://www.youtube.com/watch?v={raw.youtube_id}"),
                 ("slug", stem), ("published", raw.published), ("duration", rawfmt.duration_text(raw.duration)),
                 ("channel", rawfmt.clean(raw.channel, 80)), ("tags", ext["tags"]), ("created", today), ("updated", today)]
        pages[f"sources/{stem}.md"] = frontmatter(pairs) + "\n" + "\n".join(body) + "\n"
    for slug, c in sorted(concepts.items()):
        pairs = [("type", "concept"), ("title", c["title"]), ("description", c["description"]),
                 ("created", today), ("updated", today)]
        pages[concept_link[slug]] = frontmatter(pairs) + "\n" + "\n".join(
            [md_plain(c["description"]), "", "## Sources", ""] + cited_by(c, "../")) + "\n"
    for slug, e in sorted(entities.items()):
        pairs = [("type", "entity"), ("subtype", e["subtype"]), ("title", e["title"]),
                 ("description", e["description"]), ("created", today), ("updated", today)]
        pages[entity_link[slug]] = frontmatter(pairs) + "\n" + "\n".join(
            [md_plain(e["description"]), "", "## Sources", ""] + cited_by(e, "../../")) + "\n"
    pages["index.md"] = "\n".join([f"# {SITE_TITLE}", "", "- [Concepts](concepts/index.md)",
                                   "- [Entities](entities/index.md)", "- [Sources](sources/index.md)"]) + "\n"
    pages["concepts/index.md"] = "\n".join(["# Concepts", ""] + [
        f"- [{md_plain(c['title'])}]({slug}.md): {md_plain(c['description'])}" for slug, c in sorted(
            concepts.items(), key=lambda kv: kv[1]["title"])] or ["No concepts yet."]) + "\n"
    pages["entities/index.md"] = "\n".join(["# Entities", ""] + [
        f"- [{md_plain(e['title'])}]({entity_link[slug][len('entities/'):]})" for slug, e in sorted(
            entities.items(), key=lambda kv: kv[1]["title"])] or ["No entities yet."]) + "\n"
    pages["sources/index.md"] = "\n".join(["# Sources", ""] + [
        f"- [{md_plain(s['title'])}]({s['stem']}.md)" for s in sorted(sources, key=lambda s: s["title"])] or [
        "No sources yet."]) + "\n"
    for rel, text in pages.items():
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return len(pages)


def quote_problems(bundle: Path, raws: dict) -> list:
    """The quote lines of every source page that are not verbatim in its raw transcript, as "path:line: message"."""
    problems, indexes = [], {}
    try:
        pages = okf.load(str(bundle))
    except okf.BundleError as exc:
        return [str(exc)]  # check_kb.check reports the same unreadable bundle; nothing to quote-check
    for rel in sorted(pages):
        if okf.top_dir(rel) != "sources" or okf.is_reserved(rel):
            continue
        stem = os.path.basename(rel)[: -len(".md")]
        raw = raws.get(stem)
        if raw is None:
            problems.append(f"{rel}:1: no raw transcript {stem}.md to check its quotes against")
            continue
        if stem not in indexes:
            indexes[stem] = quotes.Index(raw.segments)
        for offset, line in enumerate(pages[rel].body.split("\n")):
            match = check_kb.QUOTE.match(line)
            if match is None:
                continue
            seconds = rawfmt.seconds_of(match.group(1))
            verdict = quotes.check(match.group(2), seconds, indexes[stem])
            if verdict:
                problems.append(f"{rel}:{pages[rel].body_line + offset}: quote {verdict}")
    return problems


def bundle_problems(bundle: Path, raws: dict) -> list:
    return check_kb.check(str(bundle)) + quote_problems(bundle, raws)


def fix_round(bundle: Path, problems: list, spec: runners.Spec) -> int:
    """One round: each page with a problem goes to the runner once. Returns the number of pages replaced."""
    by_page = defaultdict(list)
    for problem in problems:
        match = PROBLEM.match(problem)
        if match and (bundle / match.group(1)).is_file() and match.group(1).endswith(".md"):
            by_page[match.group(1)].append(f"line {match.group(2)}: {match.group(3)}")
    changed = 0
    for rel in sorted(by_page)[:FIX_PAGES_PER_ROUND]:
        text = (bundle / rel).read_text(encoding="utf-8")
        payload = f"PAGE {rel}:\n{text}\n\nPROBLEMS:\n" + "\n".join(by_page[rel][:10])
        try:
            answer = runners.call(spec, runners.frame(FIX_INSTRUCTIONS, FIX, payload), FIX)
        except runners.RunnerError as exc:
            say(f"fix of {rel} refused: {exc.reason}")
            continue
        new = answer["text"]
        if "\x00" in new or (not okf.is_reserved(rel) and not new.startswith("---\n")):
            say(f"fix of {rel} refused: the answer is not a page of its kind")
            continue
        (bundle / rel).write_text(new if new.endswith("\n") else new + "\n", encoding="utf-8")
        changed += 1
    return changed


def fresh_out(out: Path, raw: Path) -> None:
    resolved = out.resolve()
    if resolved == raw.resolve() or raw.resolve() in resolved.parents:
        raise SystemExit("build_kb: refused: the output may not be inside raw/")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise SystemExit(f"build_kb: refused: {out} must be new or empty")


def glossary_terms(path) -> tuple:
    if not path:
        return ()
    terms = []
    for chan in channels.load(path):
        terms.extend(chan.glossary)
    return tuple(dict.fromkeys(terms))


def run(args) -> int:
    spec = runners.parse_spec(args.runner)
    raw_dir = Path(args.raw)
    out = Path(args.out)
    fresh_out(out, raw_dir)
    raws = rawfmt.load_dir(raw_dir)
    if not raws:
        raise SystemExit(f"build_kb: refused: no raw transcripts in {raw_dir}")
    glossary = glossary_terms(args.channels)
    work = Path(args.work)
    extracts = extract_all(raws, spec, work, glossary, retry_failed=args.retry_failed, limit=args.limit)
    if not extracts:
        say("no video is done: nothing to write")
        return 1
    today = args.date or datetime.date.today().isoformat()
    written = write_bundle(out, extracts, raws, today)
    say(f"wrote {written} page(s) for {len(extracts)} video(s) to {out}")
    for round_number in range(1, FIX_ROUNDS + 1):
        problems = bundle_problems(out, raws)
        if not problems:
            break
        say(f"check round {round_number}: {len(problems)} problem(s)")
        fix_round(out, problems, spec)
    problems = bundle_problems(out, raws)
    for problem in problems:
        print(problem)
    if problems:
        say(f"{len(problems)} problem(s) remain after {FIX_ROUNDS} fix rounds; the bundle is left in {out}")
        return 1
    say(f"{out} is clean: check_kb and the quote check pass")
    return 0


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Build a knowledge-base bundle from raw transcripts.")
    parser.add_argument("--raw", required=True, help="the raw/ folder of transcripts")
    parser.add_argument("--out", required=True, help="the bundle folder to write: new or empty")
    parser.add_argument("--runner", default=runners.DEFAULT_RUNNER,
                        help="omp (default), pi or claude, with an optional :MODEL")
    parser.add_argument("--work", default="kb-work", help="the folder for extractions and the state (resumes)")
    parser.add_argument("--channels", default="", help="channels.json, for the glossary")
    parser.add_argument("--retry-failed", action="store_true", help="try the failed videos again")
    parser.add_argument("--limit", type=int, default=0, help="extract at most this many videos in this run")
    parser.add_argument("--date", default="", help="the created and updated date, YYYY-MM-DD (default: today)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        return run(args)
    except (runners.RunnerError, channels.ChannelError, rawfmt.RawError) as exc:
        print(f"build_kb: refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
