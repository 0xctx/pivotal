"""The example's tools (examples/youtube-kb/tools): the raw format, the channel list, the feed check, the Kaggle transcriber,
the model build, the quote check, the comparison and the quote shards, and the two workflows that run the feed check and the deploy.

Every test runs against fakes in its own temporary folder: fake agent CLIs (test/fakecli.py, and a fake that reads its
prompt from stdin), a fake kaggle, a fake gh that applies --jq with the real jq, and synthetic transcripts written here.
Nothing reads the network, GitHub, Kaggle or a model. The shell scripts of the workflows run with the real jq when it is on
PATH, and skip with a reason when it is not.
"""

import ast
import base64
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "youtube-kb"
TOOLS = EXAMPLE / "tools"
sys.path.insert(0, str(EXAMPLE))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "kb"))
sys.path.insert(0, str(ROOT / "test"))

import build_site  # noqa: E402
import check_kb  # noqa: E402
import okf  # noqa: E402
import channels  # noqa: E402
import feed  # noqa: E402
import quotes  # noqa: E402
import rawfmt  # noqa: E402
import runners  # noqa: E402
import build_kb  # noqa: E402
import compare  # noqa: E402
import quote_index  # noqa: E402
from fakecli import FakeBin  # noqa: E402
from test_caller import parse  # noqa: E402  (the workflow subset parser the caller tests use)


def load_by_path(name: str, path: Path):
    """A module of the example, loaded from its file (transcribe.py sits in a folder named for it)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


transcribe = load_by_path("transcribe_under_test", TOOLS / "transcribe" / "transcribe.py")
kernel = load_by_path("kernel_under_test", TOOLS / "transcribe" / "kernel.py")

CHANNEL_ID = "UC" + "A" * 22
JQ = shutil.which("jq")

SYNTHETIC_AA = "AAAAAAAAAAA"
SYNTHETIC_BB = "BBBBBBBBBBB"
SYNTHETIC_CC = "CCCCCCCCCCC"

TRANSCRIPT_A = [
    (5, "Alpha video opening: flour and water rest together before the salt goes in."),
    (70, "Autolyse is a rest of flour and water that lets the gluten start to form without kneading."),
    (150, "The Dutch oven holds the heat and steam while the loaf bakes."),
    (225, "Keep the dough covered during the rest so it does not dry out at the edges."),
]
TRANSCRIPT_B = [
    (5, "Beta video opening: starter feeds are timed by the room temperature."),
    (50, "Bulk fermentation ends when the dough has grown by about half and feels airy."),
    (120, "A bench scraper lifts the dough cleanly from the counter during shaping."),
]
TRANSCRIPT_C = [
    (5, "Gamma video opening: a short note about scoring the loaf before it bakes."),
    (40, "Score the top with one firm cut so the bread can open in the oven."),
]


def answer_a() -> dict:
    """A valid extraction of TRANSCRIPT_A, with one quote that is not verbatim (it is dropped and counted)."""
    return {
        "description": "A walkthrough of the autolyse rest.",
        "summary": "The video explains a rest of flour and water before the salt. It also covers the Dutch oven.",
        "tags": ["bread", "dough"],
        "concepts": [
            {"name": "Autolyse", "description": "A rest of flour and water before the salt goes in.",
             "quotes": [{"ts": "0:01:10", "text": "Autolyse is a rest of flour and water that lets the gluten start to form without kneading."}]},
            {"name": "Resting the dough", "description": "Covering the dough during the rest.",
             "quotes": [{"ts": "0:03:45", "text": "Keep the dough covered during the rest, so it will not dry out at the edges."}]},
        ],
        "entities": [
            {"name": "Dutch oven", "subtype": "tool", "description": "A covered pot for baking.",
             "quotes": [{"ts": "0:02:30", "text": "The Dutch oven holds the heat and steam while the loaf bakes."}]},
        ],
    }


def answer_b() -> dict:
    return {
        "description": "A note on bulk fermentation.",
        "summary": "The video explains when bulk fermentation ends. It shows a bench scraper.",
        "tags": ["bread"],
        "concepts": [
            {"name": "Bulk fermentation", "description": "The first long rise of the dough.",
             "quotes": [{"ts": "0:00:50", "text": "Bulk fermentation ends when the dough has grown by about half and feels airy."}]},
        ],
        "entities": [
            {"name": "Bench scraper", "subtype": "tool", "description": "A flat blade for lifting dough.",
             "quotes": [{"ts": "0:02:00", "text": "A bench scraper lifts the dough cleanly from the counter during shaping."}]},
        ],
    }


def answer_c() -> dict:
    """Every quote of this one is changed in a word: the video has no valid quote and fails."""
    return {
        "description": "A note on scoring.", "summary": "The video is short.", "tags": [],
        "concepts": [{"name": "Scoring", "description": "Cutting the top of the loaf.",
                      "quotes": [{"ts": "0:00:40", "text": "Score the top with two firm cuts so the bread can open."}]}],
        "entities": [],
    }


def raw_text(video: str, title: str, lines, *, published="2026-03-04", channel="Example Kitchen") -> str:
    return rawfmt.render(youtube_id=video, title=title, channel=channel, published=published, duration=300,
                         segments=lines)


def write_raw(folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "alpha.md").write_text(raw_text(SYNTHETIC_AA, "Alpha walkthrough (synthetic)", TRANSCRIPT_A), encoding="utf-8")
    (folder / "beta.md").write_text(raw_text(SYNTHETIC_BB, "Beta note (synthetic)", TRANSCRIPT_B), encoding="utf-8")
    (folder / "gamma.md").write_text(raw_text(SYNTHETIC_CC, "Gamma note (synthetic)", TRANSCRIPT_C), encoding="utf-8")
    return rawfmt.load_dir(folder)


# A fake agent that reads its prompt from stdin, logs it, and answers with the route whose needle the prompt contains.
_STDIN_FAKE = '''#!__PY__
import json
import sys

data = sys.stdin.read()
with open(__LOG__, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "stdin": data}) + "\\n")
routes = json.loads(__ROUTES__)
for needle, text in routes:
    if needle in data:
        break
else:
    sys.stderr.write("no route for this prompt\\n")
    sys.exit(3)
sys.stdout.write(json.dumps({"type": "message_end", "message": {"role": "assistant", "content": []}}) + "\\n")
sys.stdout.write(json.dumps({"type": "message_end", "message": {"role": "assistant",
                              "content": [{"type": "text", "text": text}]}}) + "\\n")
'''


def stdin_fake(bindir: Path, name: str, log: Path, routes) -> Path:
    bindir.mkdir(parents=True, exist_ok=True)
    path = bindir / name
    path.write_text(_STDIN_FAKE.replace("__PY__", sys.executable).replace("__LOG__", repr(str(log)))
                    .replace("__ROUTES__", repr(json.dumps(routes))), encoding="utf-8")
    path.chmod(0o755)
    return path


def calls(log: Path) -> list:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


_KAGGLE_FAKE = '''#!__PY__
import json
import os
import sys

argv = sys.argv[1:]
with open(__LOG__, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv}) + "\\n")
if argv[:2] == ["kernels", "status"]:
    print(__STATUS__)
    sys.exit(0)
if argv[:2] == ["kernels", "output"]:
    dest = argv[argv.index("-p") + 1]
    for rel, text in json.loads(__FILES__).items():
        path = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    sys.exit(0)
if argv[:2] in (["kernels", "push"], ["datasets", "version"], ["datasets", "create"]):
    print("https://www.kaggle.com/example/done")
    sys.exit(0)
sys.stderr.write("fake kaggle: unexpected " + " ".join(argv[:2]) + "\\n")
sys.exit(4)
'''


def kaggle_fake(bindir: Path, log: Path, *, status="KernelWorkerStatus.COMPLETE", files=None) -> Path:
    bindir.mkdir(parents=True, exist_ok=True)
    path = bindir / "kaggle"
    path.write_text(_KAGGLE_FAKE.replace("__PY__", sys.executable).replace("__LOG__", repr(str(log)))
                    .replace("__STATUS__", repr(status)).replace("__FILES__", repr(json.dumps(files or {}))),
                    encoding="utf-8")
    path.chmod(0o755)
    return path


_GH_FAKE = '''#!__PY__
import json
import subprocess
import sys

FLAGS = __FLAGS__
LOG = __LOG__
KNOWN = __KNOWN__
argv = sys.argv[1:]
with open(LOG, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")
key = " ".join(argv[:2])
if key not in FLAGS:
    sys.stderr.write("fake gh: no such command " + key + "\\n")
    sys.exit(2)
table = FLAGS[key]
i = 2
while i < len(argv):
    token = argv[i]
    i += 1
    if not token.startswith("-") or token == "-":
        continue
    name, equals, _ = token.partition("=")
    if name not in table:
        sys.stderr.write("fake gh: gh " + key + " has no flag " + name + "\\n")
        sys.exit(2)
    if table[name] and not equals:
        i += 1
if key == "issue list":
    raw = json.dumps([{"title": t, "state": "CLOSED"} for t in KNOWN])
    if "--jq" in argv:
        expression = argv[argv.index("--jq") + 1]
        done = subprocess.run(["jq", "-c", expression], input=raw, capture_output=True, text=True, check=False)
        sys.stdout.write(done.stdout)
        sys.exit(done.returncode)
    sys.stdout.write(raw)
    sys.exit(0)
if key == "issue create":
    sys.stdout.write("https://github.com/example/example/issues/1\\n")
    sys.exit(0)
sys.exit(2)
'''


def gh_fake(bindir: Path, log: Path, known) -> Path:
    """A fake gh that takes its flags from REAL_FLAGS (test/fakegh.py, checked against gh's own --help) and applies --jq
    with the real jq."""
    import fakegh

    bindir.mkdir(parents=True, exist_ok=True)
    table = {key: fakegh.REAL_FLAGS[key] for key in ("issue list", "issue create")}
    path = bindir / "gh"
    path.write_text(_GH_FAKE.replace("__PY__", sys.executable).replace("__FLAGS__", repr(table))
                    .replace("__LOG__", repr(str(log))).replace("__KNOWN__", repr(list(known))), encoding="utf-8")
    path.chmod(0o755)
    return path


class RawFormatTest(unittest.TestCase):
    def test_a_render_reads_back_with_its_segments_and_fields(self):
        text = raw_text(SYNTHETIC_AA, 'A "quoted" \\ title', TRANSCRIPT_A)
        raw = rawfmt.parse(text, "alpha.md")
        self.assertEqual(raw.youtube_id, SYNTHETIC_AA)
        self.assertEqual(raw.title, "A 'quoted' / title")  # quotes and backslashes are written as safe characters
        self.assertEqual(raw.channel, "Example Kitchen")
        self.assertEqual(raw.published, "2026-03-04")
        self.assertEqual(len(raw.segments), len(TRANSCRIPT_A))
        self.assertEqual(raw.segments[1].seconds, 70)
        self.assertEqual(raw.segments[1].text, TRANSCRIPT_A[1][1])

    def test_b_a_page_that_is_not_a_raw_transcript_is_refused(self):
        with self.assertRaises(rawfmt.RawError):
            rawfmt.parse("---\ntype: source\n---\n[0:00:01] text\n", "x.md")

    def test_c_a_line_that_is_not_a_segment_is_refused(self):
        text = raw_text(SYNTHETIC_AA, "t", TRANSCRIPT_A) + "a stray line\n"
        with self.assertRaisesRegex(rawfmt.RawError, "not a \\[H:MM:SS\\] segment"):
            rawfmt.parse(text, "x.md")

    def test_d_a_symlink_in_the_raw_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "raw"
            folder.mkdir()
            real = Path(tmp) / "real.md"
            real.write_text(raw_text(SYNTHETIC_AA, "t", TRANSCRIPT_A), encoding="utf-8")
            os.symlink(real, folder / "alpha.md")
            with self.assertRaisesRegex(rawfmt.RawError, "symbolic link"):
                rawfmt.load_dir(folder)

    def test_e_stamps_and_durations(self):
        self.assertEqual(rawfmt.stamp(3725), "1:02:05")
        self.assertEqual(rawfmt.duration_text(125), "02:05")
        self.assertEqual(rawfmt.duration_text(3725), "1:02:05")
        self.assertEqual(rawfmt.seconds_of("1:02:05"), 3725)
        self.assertEqual(rawfmt.seconds_of("02:05"), 125)


class ChannelsTest(unittest.TestCase):
    def entry(self, **changes):
        item = {"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": ["autolyse"]}
        item.update(changes)
        return {key: value for key, value in item.items() if value is not None}

    def test_a_channel_gets_its_feed_from_its_id(self):
        [chan] = channels.parse([self.entry()])
        self.assertEqual(chan.feed, f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}")
        self.assertEqual(chan.glossary, ("autolyse",))

    def test_b_a_feed_that_is_not_the_channels_feed_is_refused(self):
        with self.assertRaisesRegex(channels.ChannelError, "feed must be"):
            channels.parse([self.entry(feed="https://example.com/feed.xml")])

    def test_c_a_placeholder_id_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(channels.ChannelError, "UC and 22 more"):
            channels.parse([self.entry(id="UC_REPLACE_WITH_CHANNEL_ID")])

    def test_d_a_podcast_feed_needs_an_https_feed_and_a_slug(self):
        podcast = {"id": "weekly-show", "name": "Weekly show", "kind": "podcast-feed", "glossary": [],
                   "feed": "https://feeds.example.com/show.xml"}
        self.assertEqual(channels.parse([podcast])[0].kind, "podcast-feed")
        with self.assertRaisesRegex(channels.ChannelError, "https URL"):
            channels.parse([podcast | {"feed": "http://feeds.example.com/show.xml"}])
        with self.assertRaisesRegex(channels.ChannelError, "slug"):
            channels.parse([podcast | {"id": "Weekly Show"}])

    def test_e_every_problem_is_listed_and_a_duplicate_id_is_refused(self):
        with self.assertRaises(channels.ChannelError) as caught:
            channels.parse([self.entry(), self.entry(), self.entry(kind="video")])
        self.assertIn("listed twice", str(caught.exception))
        self.assertIn("kind must be one of", str(caught.exception))

    def test_f_a_glossary_term_with_a_control_character_is_refused(self):
        with self.assertRaisesRegex(channels.ChannelError, "glossary"):
            channels.parse([self.entry(glossary=["bad‮term"])])

    def test_g_a_symlinked_channels_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.json"
            real.write_text(json.dumps([self.entry()]), encoding="utf-8")
            link = Path(tmp) / "channels.json"
            os.symlink(real, link)
            with self.assertRaisesRegex(channels.ChannelError, "symbolic link"):
                channels.load(link)

    def test_h_the_example_template_is_refused_until_its_id_is_replaced(self):
        data = json.loads((EXAMPLE / "channels.example.json").read_text(encoding="utf-8"))
        with self.assertRaises(channels.ChannelError):
            channels.parse(data)


ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
  <author><name>Example Kitchen</name></author>
  <entry><yt:videoId>SYNTHETIC01</yt:videoId><title>Synthetic one</title>
    <published>2026-03-04T10:00:00+00:00</published></entry>
  <entry><yt:videoId>SYNTHETIC02</yt:videoId><title>Synthetic two</title>
    <published>2026-03-06T10:00:00+00:00</published></entry>
  <entry><yt:videoId>bad id</yt:videoId><published>2026-03-07T10:00:00+00:00</published></entry>
</feed>
"""

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Weekly show</title>
  <item><title>Episode one</title><link>https://show.example.com/1</link><guid>ep-1</guid>
    <pubDate>Wed, 04 Mar 2026 09:00:00 GMT</pubDate></item>
  <item><title>Episode two</title><link>https://show.example.com/2 spaced</link><guid>ep-2</guid>
    <pubDate>Thu, 05 Mar 2026 09:00:00 GMT</pubDate></item>
</channel></rss>
"""

OTHER_CHANNEL_ID = "UC" + "B" * 22
ATOM_OTHER = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
  <author><name>Other Kitchen</name></author>
  <entry><yt:videoId>SYNTHETIC03</yt:videoId><title>Synthetic three</title>
    <published>2026-03-05T10:00:00+00:00</published></entry>
</feed>
"""


def two_channel_fetch(url: str) -> bytes:
    """A feed for each of the two channels of the multi-channel tests, chosen by the channel id in its URL."""
    return (ATOM if CHANNEL_ID in url else ATOM_OTHER).encode()


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.chan = channels.parse([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}])[0]
        self.podcast = channels.parse([{"id": "weekly-show", "name": "Weekly show", "kind": "podcast-feed",
                                        "glossary": [], "feed": "https://feeds.example.com/show.xml"}])[0]

    def test_a_atom_entries_are_videos_newest_first_and_a_bad_id_is_skipped(self):
        document = feed.build([self.chan], fetcher=lambda url: ATOM.encode())
        self.assertEqual(document["schema"], 1)
        self.assertEqual([e["id"] for e in document["entries"]], ["SYNTHETIC02", "SYNTHETIC01"])
        self.assertEqual(document["entries"][0]["url"], "https://www.youtube.com/watch?v=SYNTHETIC02")
        self.assertEqual(document["entries"][0]["published"], "2026-03-06")
        self.assertEqual(document["entries"][0]["channel"], "Example Kitchen")

    def test_b_the_title_of_a_video_does_not_reach_the_output(self):
        document = feed.build([self.chan], fetcher=lambda url: ATOM.encode())
        self.assertNotIn("Synthetic one", json.dumps(document))

    def test_c_podcast_episodes_get_stable_11_character_ids_and_only_https_links(self):
        first = feed.build([self.podcast], fetcher=lambda url: RSS.encode())
        second = feed.build([self.podcast], fetcher=lambda url: RSS.encode())
        self.assertEqual(first, second)
        ids = [e["id"] for e in first["entries"]]
        self.assertEqual(len(ids), 1)  # episode two's link has a space, so it is not a usable URL and is dropped
        self.assertEqual(len(ids[0]), 11)
        self.assertEqual(first["entries"][0]["kind"], "podcast-feed")
        self.assertEqual(first["entries"][0]["url"], "https://show.example.com/1")

    def test_d_known_ids_are_left_out_and_the_output_is_capped(self):
        many = "".join(
            f'<entry><yt:videoId>VID{n:08d}</yt:videoId><published>2026-01-{(n % 28) + 1:02d}T00:00:00+00:00</published></entry>'
            for n in range(60))
        xml = ATOM.split("<entry>")[0].replace("</feed>", "") + many + "</feed>"
        document = feed.build([self.chan], fetcher=lambda url: xml.encode(), known=frozenset({"VID00000001"}))
        self.assertEqual(len(document["entries"]), feed.MAX_PER_FEED)
        self.assertNotIn("VID00000001", [e["id"] for e in document["entries"]])

    def test_e_a_doctype_is_refused_before_the_parser_sees_it(self):
        xml = b'<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY x "y">]><feed/>'
        with self.assertRaisesRegex(feed.FeedError, "DOCTYPE"):
            feed.parse_xml(xml)

    def test_f_a_feed_that_is_too_large_is_refused(self):
        with self.assertRaisesRegex(feed.FeedError, "larger"):
            feed.parse_xml(b"<feed>" + b" " * (feed.MAX_FEED_BYTES + 1) + b"</feed>")

    def test_g_a_non_https_feed_is_never_fetched(self):
        with self.assertRaisesRegex(feed.FeedError, "not https"):
            feed.fetch("http://www.youtube.com/feeds/videos.xml?channel_id=x")

    def test_h_a_redirect_to_plain_http_is_refused(self):
        handler = feed._HttpsOnly()
        with self.assertRaisesRegex(feed.FeedError, "not https"):
            handler.redirect_request(mock.Mock(), None, 302, "Found", {}, "http://example.com/feed")

    def test_i_a_feed_of_the_wrong_shape_is_refused(self):
        with self.assertRaisesRegex(feed.FeedError, "not an Atom feed"):
            feed.build([self.chan], fetcher=lambda url: RSS.encode())

    def test_j_known_ids_come_from_a_manifest_and_a_bad_one_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps([{"youtube_id": "SYNTHETIC01"}]), encoding="utf-8")
            self.assertEqual(feed.known_ids(manifest), frozenset({"SYNTHETIC01"}))
            manifest.write_text(json.dumps([{"youtube_id": "not an id"}]), encoding="utf-8")
            with self.assertRaisesRegex(feed.FeedError, "no valid youtube_id"):
                feed.known_ids(manifest)
            self.assertEqual(feed.known_ids(Path(tmp) / "absent.json"), frozenset())

    def test_k_the_output_folder_must_be_new_or_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            (out / "stray.txt").write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(feed.FeedError, "new or empty"):
                feed.write(out, {"schema": 1, "entries": []})

    def test_l_a_video_two_channels_list_is_one_entry_per_channel(self):
        other = channels.parse([{"id": OTHER_CHANNEL_ID, "name": "Other Kitchen", "kind": "channel", "glossary": []}])[0]
        document = feed.build([self.chan, other], fetcher=lambda url: ATOM.encode())
        pairs = sorted((e["id"], e["channel"]) for e in document["entries"])
        self.assertEqual(pairs, [("SYNTHETIC01", "Example Kitchen"), ("SYNTHETIC01", "Other Kitchen"),
                                 ("SYNTHETIC02", "Example Kitchen"), ("SYNTHETIC02", "Other Kitchen")])

    def test_m_two_channels_in_channels_json_give_both_channels_entries_through_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            listing = Path(tmp) / "channels.json"
            listing.write_text(json.dumps([
                {"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []},
                {"id": OTHER_CHANNEL_ID, "name": "Other Kitchen", "kind": "channel", "glossary": []}]), encoding="utf-8")
            out = Path(tmp) / "out"
            with mock.patch.object(feed, "fetch", side_effect=two_channel_fetch) as fetched:
                code = feed.main(["--channels", str(listing), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual([c.args[0] for c in fetched.call_args_list],
                             [channels.feed_url(CHANNEL_ID), channels.feed_url(OTHER_CHANNEL_ID)])
            document = json.loads((out / "feed.json").read_text(encoding="utf-8"))
            self.assertEqual([(e["id"], e["channel"]) for e in document["entries"]],
                             [("SYNTHETIC02", "Example Kitchen"), ("SYNTHETIC03", "Other Kitchen"),
                              ("SYNTHETIC01", "Example Kitchen")])



def run_issues_step(workdir: Path, feed_document, *, known, cap="10"):
    """Run the issues job's run script (from feed.yml) in workdir, with a fake gh and the real jq.
    Returns (the finished process, the gh issue create calls as {"args": [...]})."""
    workflow = parse((EXAMPLE / ".github" / "workflows" / "feed.yml").read_text(encoding="utf-8"))
    script = workflow["jobs"]["issues"]["steps"][-1]["run"]
    (workdir / "feed-in").mkdir(parents=True, exist_ok=True)
    feed_path = workdir / "feed-in" / "feed.json"
    feed_path.write_text(feed_document if isinstance(feed_document, str) else json.dumps(feed_document), encoding="utf-8")
    log = workdir / "gh.log"
    bindir = workdir / "bin"
    gh_fake(bindir, log, known)
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}", "HOME": str(workdir),
           "GH_TOKEN": "x", "REPO": "example/example", "CAP": cap}
    script_path = workdir / "step.sh"
    script_path.write_text(script, encoding="utf-8")
    done = subprocess.run(["bash", str(script_path)], cwd=workdir, env=env, capture_output=True, text=True, check=False)
    creates = [{"args": argv} for argv in calls(log) if argv[:2] == ["issue", "create"]]
    return done, creates


def feed_doc(*entries):
    return {"schema": 1, "entries": list(entries)}


def video(identifier: str, published="2026-03-06", kind="channel", channel="Example Kitchen"):
    return {"kind": kind, "channel": channel, "id": identifier, "published": published,
            "url": f"https://www.youtube.com/watch?v={identifier}"}


def title_of(identifier: str, channel="Example Kitchen", word="video") -> str:
    return f"add {word} {identifier} from {channel} to the knowledge base"


@unittest.skipUnless(JQ, "jq is not on PATH: the feed check's shell script cannot be run here")
class FeedIssuesStepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def titles(self, creates):
        return [c["args"][c["args"].index("--title") + 1] for c in creates]

    def test_a_new_videos_get_one_issue_each_titled_with_the_id_and_the_body_has_the_link(self):
        done, creates = run_issues_step(self.workdir, feed_doc(video("NEWVIDEO001"), video("NEWVIDEO002", "2026-03-05")),
                                        known=[])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(creates), [title_of("NEWVIDEO001"), title_of("NEWVIDEO002")])
        body = creates[0]["args"][creates[0]["args"].index("--body") + 1]
        self.assertIn("https://www.youtube.com/watch?v=NEWVIDEO001", body)

    def test_b_a_video_already_titled_open_or_closed_is_not_opened_again(self):
        known = [title_of("NEWVIDEO001")]
        done, creates = run_issues_step(self.workdir, feed_doc(video("NEWVIDEO001"), video("NEWVIDEO002")), known=known)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(creates), [title_of("NEWVIDEO002")])

    def test_b2_one_video_listed_for_two_channels_gets_one_issue_for_each_channel(self):
        done, creates = run_issues_step(self.workdir, feed_doc(video("NEWVIDEO001"),
                                                               video("NEWVIDEO001", channel="Other Kitchen")), known=[])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(creates), [title_of("NEWVIDEO001"), title_of("NEWVIDEO001", "Other Kitchen")])

    def test_b3_a_video_already_titled_for_one_channel_is_still_opened_for_the_other(self):
        known = [title_of("NEWVIDEO001")]
        done, creates = run_issues_step(self.workdir, feed_doc(video("NEWVIDEO001"),
                                                               video("NEWVIDEO001", channel="Other Kitchen")), known=known)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.titles(creates), [title_of("NEWVIDEO001", "Other Kitchen")])

    def test_c_the_cap_limits_one_run_and_the_rest_wait_for_the_next(self):
        entries = [video(f"VID{n:08d}", f"2026-03-{n + 1:02d}") for n in range(5)]
        done, creates = run_issues_step(self.workdir, feed_doc(*entries), known=[], cap="2")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(creates), 2)

    def test_d_a_podcast_episode_is_titled_as_an_episode(self):
        entry = video("EPISODE0001", kind="podcast-feed")
        done, creates = run_issues_step(self.workdir, feed_doc(entry), known=[])
        self.assertEqual(self.titles(creates), [title_of("EPISODE0001", word="episode")])

    def test_e_a_feed_with_an_id_that_is_not_an_id_is_refused_and_nothing_is_opened(self):
        done, creates = run_issues_step(self.workdir, feed_doc(video("bad id here")), known=[])
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("does not have the schema-1 shape", done.stderr)
        self.assertEqual(creates, [])

    def test_f_a_feed_with_a_url_that_has_a_space_is_refused(self):
        bad = video("NEWVIDEO001") | {"url": "https://example.com/a b"}
        done, creates = run_issues_step(self.workdir, feed_doc(bad), known=[])
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(creates, [])

    def test_g_a_feed_of_the_wrong_schema_or_a_non_json_file_is_refused(self):
        for document in ({"schema": 2, "entries": []}, "not json at all", feed_doc(video("NEWVIDEO001") | {"kind": "x"})):
            with self.subTest(document=str(document)[:40]):
                done, creates = run_issues_step(self.workdir, document, known=[])
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(creates, [])

    def test_h_a_feed_that_is_a_symlink_is_refused(self):
        real = self.workdir / "real.json"
        real.write_text(json.dumps(feed_doc(video("NEWVIDEO001"))), encoding="utf-8")
        (self.workdir / "feed-in").mkdir()
        os.symlink(real, self.workdir / "feed-in" / "feed.json")
        # The symlink is put in place of the feed by hand; the step must refuse it.
        workflow = parse((EXAMPLE / ".github" / "workflows" / "feed.yml").read_text(encoding="utf-8"))
        text = workflow["jobs"]["issues"]["steps"][-1]["run"]
        bindir = self.workdir / "bin"
        gh_fake(bindir, self.workdir / "gh.log", [])
        path = self.workdir / "step.sh"
        path.write_text(text, encoding="utf-8")
        done = subprocess.run(["bash", str(path)], cwd=self.workdir, capture_output=True, text=True, check=False,
                              env={"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "HOME": str(self.workdir),
                                   "GH_TOKEN": "x", "REPO": "example/example", "CAP": "10"})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("not a regular file", done.stderr)


class WorkflowShapeTest(unittest.TestCase):
    def workflow(self, name):
        return parse((EXAMPLE / ".github" / "workflows" / name).read_text(encoding="utf-8"))

    def test_a_the_feed_check_has_two_jobs_and_the_write_grant_is_on_the_one_that_runs_no_repo_code(self):
        doc = self.workflow("feed.yml")
        self.assertEqual(doc["permissions"], {})
        self.assertEqual(doc["jobs"]["feeds"]["permissions"], {"contents": "read"})
        self.assertEqual(doc["jobs"]["issues"]["permissions"], {"issues": "write"})
        self.assertEqual(doc["jobs"]["issues"]["needs"], "feeds")
        runs = [step.get("run", "") for step in doc["jobs"]["issues"]["steps"]]
        self.assertFalse(any("tools/" in run or "python3" in run for run in runs))  # no repo code in the writing job

    def test_b_no_job_checks_out_with_credentials_and_no_run_script_has_an_expression(self):
        for name in ("feed.yml", "deploy.yml"):
            doc = self.workflow(name)
            for job_name, job in doc["jobs"].items():
                for step in job["steps"]:
                    with self.subTest(workflow=name, job=job_name, step=step.get("name", "")):
                        self.assertNotIn("${{", step.get("run", ""))
                        if "checkout" in step.get("uses", ""):
                            self.assertEqual(str(step["with"]["persist-credentials"]).lower(), "false")

    def test_c_every_action_is_pinned_by_a_full_commit_sha(self):
        for name in ("feed.yml", "deploy.yml"):
            text = (EXAMPLE / ".github" / "workflows" / name).read_text(encoding="utf-8")
            for reference in re.findall(r"^\s*(?:- )?uses: (\S+)", text, re.M):
                with self.subTest(reference=reference):
                    self.assertRegex(reference, r"@[0-9a-f]{40}$")

    def test_d_the_kaggle_key_reaches_only_the_job_that_runs_no_repo_code(self):
        doc = self.workflow("deploy.yml")
        holders = []
        for job_name, job in doc["jobs"].items():
            text = json.dumps(job)
            if "secrets.KAGGLE" in text:
                holders.append(job_name)
        self.assertEqual(holders, ["fetch-raw"])
        fetch_steps = doc["jobs"]["fetch-raw"]["steps"]
        self.assertFalse(any("checkout" in step.get("uses", "") for step in fetch_steps))
        self.assertFalse(any("tools/" in step.get("run", "") for step in fetch_steps))

    def test_e_the_deploy_jobs_keep_their_grants_and_the_build_job_gets_no_secret(self):
        doc = self.workflow("deploy.yml")
        self.assertEqual(doc["jobs"]["build"]["permissions"], {"contents": "read", "pages": "read"})
        self.assertEqual(doc["jobs"]["deploy"]["permissions"], {"pages": "write", "id-token": "write"})
        self.assertEqual(doc["jobs"]["fetch-raw"]["permissions"], {"contents": "read"})
        self.assertNotIn("secrets", json.dumps(doc["jobs"]["build"]))

    def test_f_the_raw_dataset_name_is_checked_before_any_download(self):
        doc = self.workflow("deploy.yml")
        download = [s for s in doc["jobs"]["fetch-raw"]["steps"] if "download" in s.get("name", "").lower()][0]
        self.assertIn("RAW_DATASET", download["env"])
        self.assertIn("=~ ^[A-Za-z0-9_-]{1,64}/", download["run"])

    def test_g_the_kaggle_cli_install_pins_six_as_the_repository_pins_it_elsewhere(self):
        doc = self.workflow("deploy.yml")
        install = [s for s in doc["jobs"]["fetch-raw"]["steps"] if "Install the Kaggle CLI" in s.get("name", "")][0]
        self.assertIn("kaggle==2.2.4", install["run"])
        self.assertIn("six==1.17.0", install["run"])


class KbRunnersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_an_unknown_runner_is_refused_before_any_call(self):
        with self.assertRaises(runners.RunnerError) as caught:
            runners.parse_spec("gpt:model")
        self.assertEqual(caught.exception.reason, "unknown_runner")

    def test_b_the_default_is_omp_on_the_kaggle_route(self):
        spec = runners.parse_spec("omp")
        self.assertEqual((spec.runner, spec.model), ("omp", "kaggle/qwen3.6-35b-a3b"))
        self.assertEqual(runners.DEFAULT_RUNNER, "omp")

    def test_c_a_model_with_a_space_is_refused(self):
        with self.assertRaises(runners.RunnerError):
            runners.parse_spec("omp:bad model")

    def test_d_each_runner_gives_its_answer_checked_against_the_schema(self):
        schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
        answer = json.dumps({"n": 3})
        FakeBin(self.root / "a").add_omp_json("omp", text=answer)
        FakeBin(self.root / "b").add_pi_json("pi", text=answer)
        FakeBin(self.root / "c").add_claude_json("claude", text=answer)
        for name, folder in (("omp", "a"), ("pi", "b"), ("claude", "c")):
            with self.subTest(runner=name), mock.patch.dict(os.environ, {"PATH": f"{self.root / folder}{os.pathsep}{os.environ['PATH']}"}):
                self.assertEqual(runners.call(runners.parse_spec(f"{name}:m"), "prompt", schema), {"n": 3})

    def test_e_a_fenced_answer_is_read_and_a_wrong_one_is_refused(self):
        schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
        FakeBin(self.root / "f").add_omp_json("omp", text='```json\n{"n": 4}\n```')
        FakeBin(self.root / "g").add_omp_json("omp", text='{"n": "four"}')
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 'f'}{os.pathsep}{os.environ['PATH']}"}):
            self.assertEqual(runners.call(runners.parse_spec("omp:m"), "p", schema), {"n": 4})
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 'g'}{os.pathsep}{os.environ['PATH']}"}):
            with self.assertRaises(runners.RunnerError) as caught:
                runners.call(runners.parse_spec("omp:m"), "p", schema)
        self.assertEqual(caught.exception.reason, "bad_answer")

    def test_f_the_prompt_goes_on_stdin_with_no_tools_and_the_schema(self):
        log = self.root / "stdin.log"
        stdin_fake(self.root / "s", "omp", log, [["PAYLOAD-MARKER", json.dumps({"ok": True})]])
        schema = {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 's'}{os.pathsep}{os.environ['PATH']}"}):
            self.assertEqual(runners.call(runners.parse_spec("omp:m"), runners.frame("do it", schema, "PAYLOAD-MARKER"),
                                          schema), {"ok": True})
        [call] = calls(log)
        self.assertIn("PAYLOAD-MARKER", call["stdin"])
        self.assertIn('"required":["ok"]', call["stdin"])
        self.assertIn("--no-tools", call["argv"])
        self.assertIn("--mode", call["argv"])

    def test_g_claude_is_called_with_no_tools_and_the_schema_flag(self):
        log = self.root / "claude.log"
        FakeBin(self.root / "c").add_claude_json("claude", text='{"n": 1}', log=log)
        schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 'c'}{os.pathsep}{os.environ['PATH']}"}):
            runners.call(runners.parse_spec("claude:sonnet"), "p", schema)
        [argv] = calls(log)
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn("--json-schema", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")

    def test_h_a_failing_agent_is_refused_with_its_exit_status(self):
        FakeBin(self.root / "x").add_omp_json("omp", text="{}", code=7)
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 'x'}{os.pathsep}{os.environ['PATH']}"}):
            with self.assertRaises(runners.RunnerError) as caught:
                runners.call(runners.parse_spec("omp:m"), "p", {"type": "object"})
        self.assertEqual(caught.exception.reason, "exit_7")

    def test_i_a_missing_agent_and_a_slow_one_are_refused_by_reason(self):
        empty = self.root / "empty"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(empty)}):
            with self.assertRaises(runners.RunnerError) as caught:
                runners.call(runners.parse_spec("omp:m"), "p", {"type": "object"})
        self.assertEqual(caught.exception.reason, "not_installed")
        FakeBin(self.root / "slow").add_omp_json("omp", text="{}", sleep=5)
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 'slow'}{os.pathsep}{os.environ['PATH']}"}):
            with self.assertRaises(runners.RunnerError) as caught:
                runners.call(runners.parse_spec("omp:m"), "p", {"type": "object"}, timeout=0.5)
        self.assertEqual(caught.exception.reason, "timeout")

    def test_j_the_validator_reads_the_keywords_the_build_uses(self):
        schema = {"type": "object", "additionalProperties": False, "required": ["a"],
                  "properties": {"a": {"type": "array", "maxItems": 1, "items": {"type": "string", "maxLength": 3}}}}
        self.assertEqual(runners.validate(schema, {"a": ["abc"]}), [])
        self.assertTrue(runners.validate(schema, {"a": ["abcd"]}))
        self.assertTrue(runners.validate(schema, {"a": ["x", "y"]}))
        self.assertTrue(runners.validate(schema, {"a": [], "b": 1}))
        self.assertTrue(runners.validate(schema, {}))
        self.assertTrue(runners.validate({"type": "object", "properties": {"k": {"enum": ["x"]}}}, {"k": "y"}))


class QuoteCheckTest(unittest.TestCase):
    def index(self):
        return quotes.Index([rawfmt.Segment(s, t) for s, t in TRANSCRIPT_A])

    def test_a_a_verbatim_quote_at_its_timestamp_is_accepted_whatever_the_case_and_punctuation(self):
        self.assertEqual(quotes.check("autolyse IS a rest of flour and water, that lets the gluten start to form", 70,
                                      self.index()), "")

    def test_b_a_changed_word_is_not_verbatim(self):
        self.assertEqual(quotes.check("Autolyse is a rest of flour and water that lets the gluten start to form with kneading.",
                                      70, self.index()), "not verbatim in the transcript")

    def test_c_a_quote_far_from_its_timestamp_is_refused_and_one_at_the_edge_is_not(self):
        text = "The Dutch oven holds the heat and steam while the loaf bakes."
        self.assertEqual(quotes.check(text, 150 + quotes.TOLERANCE_SECONDS, self.index()), "")
        self.assertIn("more than", quotes.check(text, 150 + quotes.TOLERANCE_SECONDS + 1, self.index()))

    def test_d_a_quote_shorter_than_four_words_is_refused(self):
        self.assertEqual(quotes.check("Dutch oven", 150, self.index()), "fewer than 4 words")

    def test_e_a_quote_across_two_segments_is_verbatim_when_its_words_are_in_order(self):
        text = "rest together before the salt goes in. Autolyse is a rest"
        self.assertEqual(quotes.check(text, 5, self.index()), "")

    def test_f_a_quote_that_is_not_in_the_transcript_is_rejected_even_with_common_words(self):
        self.assertEqual(quotes.check("the flour and the water rest together", 5, self.index()), "not verbatim in the transcript")


class BuildKbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raw = self.root / "raw"
        self.raws = write_raw(self.raw)
        self.log = self.root / "omp.log"
        self.routes = [["Alpha video", json.dumps(answer_a())], ["Beta video", json.dumps(answer_b())],
                       ["Gamma video", json.dumps(answer_c())]]
        self.bindir = self.root / "bin"
        stdin_fake(self.bindir, "omp", self.log, self.routes)
        self.patch = mock.patch.dict(os.environ, {"PATH": f"{self.bindir}{os.pathsep}{os.environ['PATH']}"})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def build(self, out, work, *extra):
        argv = ["--raw", str(self.raw), "--out", str(out), "--work", str(work), "--runner", "omp:test-model",
                "--date", "2026-12-01", *extra]
        return build_kb.main(argv)

    def test_a_a_build_writes_a_bundle_that_passes_the_check_and_the_quote_check(self):
        out, work = self.root / "bundle", self.root / "work"
        self.assertEqual(self.build(out, work), 0)
        self.assertEqual(check_kb.check(str(out)), [])
        self.assertEqual(build_kb.quote_problems(out, self.raws), [])
        self.assertTrue((out / "sources" / "alpha.md").is_file())
        self.assertTrue((out / "concepts" / "autolyse.md").is_file())
        self.assertFalse((out / "raw").exists())  # the raw transcripts are never written into the bundle
        build_site.build(str(out), str(self.root / "site"), "https://example-owner.github.io/example-repo/")
        self.assertTrue((self.root / "site" / "concepts" / "autolyse.html").is_file())
        self.assertTrue((self.root / "site" / "index.html").is_file())
        page = (out / "sources" / "alpha.md").read_text(encoding="utf-8")
        self.assertIn('- [0:01:10] "Autolyse is a rest of flour and water that lets the gluten start to form without kneading."', page)
        self.assertNotIn("Keep the dough covered during the rest, so", page)  # the non-verbatim quote is dropped

    def test_b_the_state_counts_the_verbatim_quotes_and_the_failed_video_is_recorded(self):
        out, work = self.root / "bundle", self.root / "work"
        self.build(out, work)
        state = json.loads((work / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["videos"][SYNTHETIC_AA]["status"], "done")
        self.assertEqual(state["videos"][SYNTHETIC_AA]["quotes"], [2, 3])
        self.assertEqual(state["videos"][SYNTHETIC_CC]["status"], "failed")
        self.assertEqual(state["videos"][SYNTHETIC_CC]["reason"], "no_valid_quote")
        self.assertEqual(len(calls(self.log)), 1 + 1 + 2)  # A and B pass on the first call; C fails after two

    def test_c_a_second_run_resumes_and_makes_no_model_call(self):
        work = self.root / "work"
        self.build(self.root / "first", work)
        before = len(calls(self.log))
        self.assertEqual(self.build(self.root / "second", work), 0)
        self.assertEqual(len(calls(self.log)), before)
        self.assertTrue((self.root / "second" / "concepts" / "bulk-fermentation.md").is_file())

    def test_d_retry_failed_calls_the_failed_video_again(self):
        work = self.root / "work"
        self.build(self.root / "first", work)
        before = len(calls(self.log))
        self.build(self.root / "again", work, "--retry-failed")
        self.assertEqual(len(calls(self.log)) - before, 2)

    def test_e_an_unknown_runner_is_refused_before_any_call(self):
        code = build_kb.main(["--raw", str(self.raw), "--out", str(self.root / "b"), "--work", str(self.root / "w"),
                              "--runner", "gpt:x"])
        self.assertEqual(code, 1)
        self.assertEqual(calls(self.log), [])
        self.assertFalse((self.root / "b").exists())

    def test_f_an_output_inside_raw_or_a_full_output_folder_is_refused(self):
        with self.assertRaises(SystemExit):
            build_kb.main(["--raw", str(self.raw), "--out", str(self.raw / "bundle"), "--work", str(self.root / "w")])
        existing = self.root / "full"
        existing.mkdir()
        (existing / "x.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(SystemExit):
            build_kb.main(["--raw", str(self.raw), "--out", str(existing), "--work", str(self.root / "w")])
        self.assertEqual(calls(self.log), [])

    def test_g_the_fix_round_replaces_a_page_with_its_corrected_text_and_the_check_passes(self):
        out, work = self.root / "bundle", self.root / "work"
        self.build(out, work)
        original = (out / "sources" / "alpha.md").read_text(encoding="utf-8")
        broken = original.replace('- [0:01:10] "Autolyse is a rest', '- [0:01:10] "Autolyse is a long rest')
        (out / "sources" / "alpha.md").write_text(broken, encoding="utf-8")
        self.assertTrue(build_kb.bundle_problems(out, self.raws))
        fixed_route = json.dumps({"text": original})
        stdin_fake(self.bindir, "omp", self.log, [["PAGE sources/alpha.md", fixed_route]] + self.routes)
        problems = build_kb.bundle_problems(out, self.raws)
        self.assertEqual(build_kb.fix_round(out, problems, runners.parse_spec("omp:test-model")), 1)
        self.assertEqual(build_kb.bundle_problems(out, self.raws), [])

    def test_h_a_fix_answer_that_is_not_a_page_is_refused_and_the_page_is_kept(self):
        out, work = self.root / "bundle", self.root / "work"
        self.build(out, work)
        original = (out / "sources" / "alpha.md").read_text(encoding="utf-8")
        (out / "sources" / "alpha.md").write_text(original.replace("Autolyse is a rest", "Autolyse is a long rest"), encoding="utf-8")
        stdin_fake(self.bindir, "omp", self.log, [["PAGE sources/alpha.md", json.dumps({"text": "no frontmatter here"})]])
        problems = build_kb.bundle_problems(out, self.raws)
        self.assertEqual(build_kb.fix_round(out, problems, runners.parse_spec("omp:test-model")), 0)
        self.assertIn("long rest", (out / "sources" / "alpha.md").read_text(encoding="utf-8"))

    def test_i_three_fix_rounds_at_most_then_the_build_fails_and_leaves_the_bundle(self):
        real_write = build_kb.write_bundle

        def broken_write(out, extracts, raws, today):
            count = real_write(out, extracts, raws, today)
            (out / "concepts" / "broken.md").write_text("no frontmatter at all\n", encoding="utf-8")
            return count + 1

        stdin_fake(self.bindir, "omp", self.log, [["PAGE concepts/broken.md", json.dumps({"text": "still broken\n"})]] + self.routes)
        with mock.patch.object(build_kb, "write_bundle", side_effect=broken_write):
            code = self.build(self.root / "bundle", self.root / "work")
        self.assertEqual(code, 1)
        fix_calls = [c for c in calls(self.log) if "PAGE concepts/broken.md" in c["stdin"]]
        self.assertEqual(len(fix_calls), build_kb.FIX_ROUNDS)
        self.assertTrue((self.root / "bundle" / "concepts" / "broken.md").is_file())

    def test_h3_an_unreadable_result_is_extracted_again_and_a_corrupt_state_is_refused(self):
        work = self.root / "work"
        self.build(self.root / "first", work)
        (work / "extract" / f"{SYNTHETIC_AA}.json").write_text("{not json", encoding="utf-8")
        before = len(calls(self.log))
        self.assertEqual(self.build(self.root / "second", work), 0)
        self.assertEqual(len(calls(self.log)) - before, 1)  # only the unreadable video is called again
        (work / "state.json").write_text("[1, 2", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.build(self.root / "third", work)

    def test_i2_model_text_with_markdown_or_html_cannot_add_a_link_or_a_tag(self):
        hostile = answer_b()
        hostile["description"] = "Bulk [click here](https://evil.example/x) <script>alert(1)</script> # a heading"
        hostile["summary"] = "Summary [x](../../secret.md) ``` fence ``` ## Sources"
        hostile["concepts"][0]["name"] = "Bulk [evil](https://evil.example) fermentation"
        stdin_fake(self.bindir, "omp", self.log, [["Beta video", json.dumps(hostile)]] + self.routes[:1] + self.routes[2:])
        out = self.root / "hostile"
        self.assertEqual(self.build(out, self.root / "work-hostile"), 0)
        self.assertEqual(check_kb.check(str(out)), [])
        for page in out.rglob("*.md"):
            text = page.read_text(encoding="utf-8")
            with self.subTest(page=str(page.relative_to(out))):
                self.assertNotIn("](https://evil", text)
                self.assertNotIn("](../../secret", text)
                self.assertNotIn("<script>", text)

    def test_j_the_glossary_of_the_channels_file_is_in_the_extraction_prompt(self):
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel",
                                      "glossary": ["Bulk Fermentation"]}]), encoding="utf-8")
        self.build(self.root / "bundle", self.root / "work", "--channels", str(chans))
        self.assertTrue(any("Spell these names as written: Bulk Fermentation" in c["stdin"] for c in calls(self.log)))

    def test_k_the_glossary_of_every_channel_is_read_not_only_the_first(self):
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([
            {"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": ["Alpha Term"]},
            {"id": OTHER_CHANNEL_ID, "name": "Other Kitchen", "kind": "channel", "glossary": ["Beta Term"]}]), encoding="utf-8")
        self.assertEqual(build_kb.glossary_terms(str(chans)), ("Alpha Term", "Beta Term"))
        self.build(self.root / "bundle", self.root / "work", "--channels", str(chans))
        self.assertTrue(any("Spell these names as written: Alpha Term, Beta Term" in c["stdin"] for c in calls(self.log)))


class CompareTest(unittest.TestCase):
    def test_a_two_runners_get_a_row_each_with_the_validity_rate_and_the_unmeasured_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raws = write_raw(root / "raw")
            log = root / "calls.log"
            routes = [["Alpha video", json.dumps(answer_a())], ["Beta video", json.dumps(answer_b())],
                      ["Gamma video", json.dumps(answer_c())]]
            stdin_fake(root / "bin", "omp", log, routes)
            json_out = root / "rows.json"
            with mock.patch.dict(os.environ, {"PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}"}):
                code = compare.main(["--raw", str(root / "raw"), "--runner-a", "omp:one", "--runner-b", "omp:two",
                                     "--videos", "3", "--json", str(json_out)])
            self.assertEqual(code, 0)
            rows = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(rows[0]["runner"], "omp:one")
            # Alpha gives 3 quotes (2 verbatim); Beta 2 (2); Gamma fails both attempts with 1 quote each (0 verbatim).
            self.assertEqual((rows[0]["quotes"], rows[0]["valid"], rows[0]["failed"]), (7, 4, 1))
            self.assertEqual((rows[0]["concepts"], rows[0]["entities"]), (2, 2))
            self.assertEqual(rows[0]["validity"], 57.1)
            self.assertEqual(len(raws), 3)

    def test_a2_the_quotes_of_a_failed_video_count_against_the_validity_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raws = write_raw(root / "raw")
            stdin_fake(root / "bin", "omp", root / "calls.log", [["Gamma video", json.dumps(answer_c())]])
            with mock.patch.dict(os.environ, {"PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}"}):
                row = compare.measure(runners.parse_spec("omp:one"), [raws["gamma"]], ())
            self.assertEqual((row["videos"], row["quotes"], row["valid"], row["failed"]), (1, 2, 0, 1))
            self.assertEqual(row["validity"], 0.0)
            self.assertEqual(row["reasons"], {"no_valid_quote": 1})

    def test_b_a_sample_size_out_of_range_is_refused(self):
        with self.assertRaises(SystemExit):
            compare.main(["--raw", "/nonexistent", "--runner-a", "omp", "--runner-b", "pi", "--videos", "0"])


class QuoteIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raws = write_raw(self.root / "raw")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_the_shards_pass_the_sites_own_validator_and_each_key_holds_its_words(self):
        shards = quote_index.build_shards(self.raws)
        summary = quote_index.write(self.root / "site", shards)
        problems, files, quotes_count = build_site.validate_shards(str(self.root / "site" / "search"))
        self.assertEqual(problems, [])
        self.assertEqual(files, summary["shards"])
        self.assertGreater(quotes_count, 0)

    def test_b_a_transcript_is_never_written_whole_only_a_few_short_snippets(self):
        long_lines = [(i * 10, f"Segment {i} says something about bread number {i} that is quite long indeed.")
                      for i in range(200)]
        long_raw = rawfmt.parse(raw_text(SYNTHETIC_AA, "Long", long_lines), "long.md")
        snippets = quote_index.snippets(long_raw)
        self.assertLessEqual(len(snippets), quote_index.MAX_SNIPPETS_PER_VIDEO)
        for snippet in snippets:
            self.assertLessEqual(len(snippet["s"]), quote_index.SNIPPET_CHARS)
        total = sum(len(s["s"]) for s in snippets)
        self.assertLess(total, sum(len(text) for _, text in long_lines) / 10)

    def test_c_the_shard_total_over_the_cap_is_refused_and_nothing_is_written(self):
        shards = quote_index.build_shards(self.raws)
        with mock.patch.object(quote_index, "MAX_TOTAL_BYTES", 10):
            with self.assertRaisesRegex(quote_index.QuoteIndexError, "over the"):
                quote_index.write(self.root / "site", shards)
        self.assertFalse((self.root / "site" / "search").exists())

    def test_d_a_symlinked_transcript_is_refused_by_the_command(self):
        folder = self.root / "linked"
        folder.mkdir()
        os.symlink(self.root / "raw" / "alpha.md", folder / "alpha.md")
        self.assertEqual(quote_index.main(["--raw", str(folder), "--site", str(self.root / "s")]), 1)

    def test_e_the_command_writes_and_validates_the_shards(self):
        self.assertEqual(quote_index.main(["--raw", str(self.root / "raw"), "--site", str(self.root / "site")]), 0)
        problems, _files, _quotes = build_site.validate_shards(str(self.root / "site" / "search"))
        self.assertEqual(problems, [])

    def test_f_the_entry_urls_are_youtube_links_to_the_video(self):
        for snippet in quote_index.snippets(self.raws["alpha"]):
            self.assertEqual(snippet["u"].split("?")[0], "https://www.youtube.com/watch")
            self.assertEqual(okf.youtube_video_id(snippet["u"]), SYNTHETIC_AA)


class TranscribeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.chans = channels.parse([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}])
        self.chan = self.chans[0]

    def tearDown(self):
        self.tmp.cleanup()

    def environ(self, log, files=None, status="KernelWorkerStatus.COMPLETE"):
        kaggle_fake(self.root / "bin", log, status=status, files=files)
        return mock.patch.dict(os.environ, {"PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                                            "KAGGLE_USERNAME": "example-user", "KAGGLE_KEY": "SYNTHETIC-KEY-0123456789"})

    def test_a_read_ids_takes_one_id_per_line_and_refuses_a_bad_one(self):
        ids = self.root / "ids.txt"
        ids.write_text(f"# comment\n{SYNTHETIC_AA}\n\n{SYNTHETIC_AA}\n{SYNTHETIC_BB}\n", encoding="utf-8")
        self.assertEqual(transcribe.read_ids(ids), [SYNTHETIC_AA, SYNTHETIC_BB])
        ids.write_text("not an id!\n", encoding="utf-8")
        with self.assertRaisesRegex(transcribe.TranscribeError, "not a video id"):
            transcribe.read_ids(ids)

    def test_b_new_only_drops_what_the_manifest_has(self):
        self.assertEqual(transcribe.select([SYNTHETIC_AA, SYNTHETIC_BB], {SYNTHETIC_AA}, new_only=True, limit=0), [SYNTHETIC_BB])
        self.assertEqual(transcribe.select([SYNTHETIC_AA, SYNTHETIC_BB], {SYNTHETIC_AA}, new_only=False, limit=0),
                         [SYNTHETIC_AA, SYNTHETIC_BB])
        self.assertEqual(transcribe.select([SYNTHETIC_AA, SYNTHETIC_BB], set(), new_only=False, limit=1), [SYNTHETIC_AA])

    def test_c_the_kernel_folder_holds_the_job_and_no_key(self):
        folder = self.root / "kernel"
        job = transcribe.job_document(self.chan, [SYNTHETIC_AA])
        transcribe.write_kernel(folder, "example-user", "kb", job)
        source = (folder / "kernel.py").read_text(encoding="utf-8")
        self.assertNotIn("SYNTHETIC-KEY", source)
        self.assertNotIn("__JOB__", source)
        metadata = json.loads((folder / "kernel-metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["id"], "example-user/kb-transcribe")
        self.assertTrue(metadata["is_private"])
        self.assertTrue(metadata["enable_gpu"])
        for name in folder.iterdir():
            self.assertNotIn("SYNTHETIC-KEY", name.read_text(encoding="utf-8"))

    def test_d_push_dry_run_prints_the_selection_and_calls_nothing(self):
        ids = self.root / "ids.txt"
        ids.write_text(f"{SYNTHETIC_AA}\n{SYNTHETIC_BB}\n", encoding="utf-8")
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}]), encoding="utf-8")
        log = self.root / "kaggle.log"
        with self.environ(log):
            code = transcribe.main(["push", "--channels", str(chans), "--channel-id", CHANNEL_ID, "--name", "kb",
                                    "--work", str(self.root / "work"), "--ids-file", str(ids), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(calls(log), [])
        self.assertFalse((self.root / "work").exists())

    def test_d2_new_only_through_the_command_drops_the_ids_already_in_the_manifest(self):
        ids = self.root / "ids.txt"
        ids.write_text(f"{SYNTHETIC_AA}\n{SYNTHETIC_BB}\n", encoding="utf-8")
        raw = self.root / "raw"
        raw.mkdir()
        (raw / "manifest.json").write_text(json.dumps([{"youtube_id": SYNTHETIC_AA}]), encoding="utf-8")
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}]), encoding="utf-8")
        log = self.root / "kaggle.log"
        stdout = io.StringIO()
        with self.environ(log), mock.patch("sys.stdout", stdout):
            code = transcribe.main(["push", "--channels", str(chans), "--channel-id", CHANNEL_ID, "--name", "kb",
                                    "--work", str(self.root / "work"), "--ids-file", str(ids), "--new-only",
                                    "--raw", str(raw), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue().split(), ["transcribe:", "1", "video(s)", "for", "Example", "Kitchen", "not", "yet",
                                                    "in", "the", "manifest", SYNTHETIC_BB])

    def test_d3_without_an_ids_file_the_channel_feed_is_the_list(self):
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}]), encoding="utf-8")
        fed = {"schema": 1, "entries": [
            {"kind": "channel", "channel": "Example Kitchen", "id": SYNTHETIC_AA, "published": "2026-03-06",
             "url": f"https://www.youtube.com/watch?v={SYNTHETIC_AA}"},
            {"kind": "channel", "channel": "Example Kitchen", "id": SYNTHETIC_BB, "published": "2026-03-05",
             "url": f"https://www.youtube.com/watch?v={SYNTHETIC_BB}"}]}
        raw = self.root / "raw"
        raw.mkdir()
        (raw / "manifest.json").write_text(json.dumps([{"youtube_id": SYNTHETIC_BB}]), encoding="utf-8")
        stdout = io.StringIO()
        with mock.patch.object(feed, "build", return_value=fed), mock.patch("sys.stdout", stdout):
            code = transcribe.main(["push", "--channels", str(chans), "--channel-id", CHANNEL_ID, "--name", "kb",
                                    "--work", str(self.root / "work"), "--new-only", "--raw", str(raw), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue().split()[-1], SYNTHETIC_AA)

    def test_e_push_writes_the_kernel_and_pushes_it_without_the_key_on_the_command_line(self):
        ids = self.root / "ids.txt"
        ids.write_text(f"{SYNTHETIC_AA}\n", encoding="utf-8")
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}]), encoding="utf-8")
        log = self.root / "kaggle.log"
        with self.environ(log):
            code = transcribe.main(["push", "--channels", str(chans), "--channel-id", CHANNEL_ID, "--name", "kb",
                                    "--work", str(self.root / "work"), "--ids-file", str(ids)])
        self.assertEqual(code, 0)
        [push] = calls(log)
        self.assertEqual(push["argv"][:2], ["kernels", "push"])
        self.assertNotIn("SYNTHETIC-KEY", json.dumps(push))

    def test_f_push_without_an_account_is_refused(self):
        with mock.patch.dict(os.environ, {"KAGGLE_USERNAME": "", "KAGGLE_KEY": ""}):
            with self.assertRaisesRegex(transcribe.TranscribeError, "KAGGLE_USERNAME"):
                transcribe.account()

    def test_g_a_kernel_output_with_a_symlink_a_fifo_or_a_stray_file_is_refused(self):
        good = {"id": SYNTHETIC_AA, "title": "T", "channel": "C", "published": "2026-03-04", "duration": 60,
                "segments": [{"start": 1.0, "text": "hello there"}]}
        folder = self.root / "out"
        (folder / "segments").mkdir(parents=True)
        (folder / "segments" / f"{SYNTHETIC_AA}.json").write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(len(transcribe.collect_output(folder)), 1)
        os.symlink(folder / "segments" / f"{SYNTHETIC_AA}.json", folder / "segments" / f"{SYNTHETIC_BB}.json")
        with self.assertRaisesRegex(transcribe.TranscribeError, "not a regular file"):
            transcribe.collect_output(folder)
        os.unlink(folder / "segments" / f"{SYNTHETIC_BB}.json")
        os.mkfifo(folder / "segments" / f"{SYNTHETIC_CC}.json")
        with self.assertRaisesRegex(transcribe.TranscribeError, "not a regular file"):
            transcribe.collect_output(folder)
        os.unlink(folder / "segments" / f"{SYNTHETIC_CC}.json")
        (folder / "notes.txt").write_text("stray", encoding="utf-8")
        with self.assertRaisesRegex(transcribe.TranscribeError, "unexpected file"):
            transcribe.collect_output(folder)

    def test_h2_a_kernel_output_file_over_the_size_cap_is_refused(self):
        folder = self.root / "big"
        (folder / "segments").mkdir(parents=True)
        (folder / "segments" / f"{SYNTHETIC_AA}.json").write_text("x" * 64, encoding="utf-8")
        with mock.patch.object(transcribe, "MAX_KERNEL_BYTES", 16):
            with self.assertRaisesRegex(transcribe.TranscribeError, "larger than"):
                transcribe.collect_output(folder)

    def test_h_a_kernel_document_of_the_wrong_shape_is_refused_whole(self):
        base = {"id": SYNTHETIC_AA, "title": "T", "channel": "C", "published": "2026-03-04", "duration": 60,
                "segments": [{"start": 1.0, "text": "hello"}]}
        bad_cases = {
            "dropped field": {k: v for k, v in base.items() if k != "title"},
            "string duration": base | {"duration": "60"},
            "bool duration": base | {"duration": True},
            "bad date": base | {"published": "04/03/2026"},
            "segment text not text": base | {"segments": [{"start": 1.0, "text": 5}]},
            "extra segment key": base | {"segments": [{"start": 1.0, "text": "x", "word": "y"}]},
            "empty segments": base | {"segments": []},
            "file name is not the id": base,
        }
        for label, doc in bad_cases.items():
            with self.subTest(case=label):
                folder = self.root / label.replace(" ", "-")
                (folder / "segments").mkdir(parents=True)
                name = f"{SYNTHETIC_BB}.json" if label == "file name is not the id" else f"{SYNTHETIC_AA}.json"
                (folder / "segments" / name).write_text(json.dumps(doc), encoding="utf-8")
                with self.assertRaises(transcribe.TranscribeError):
                    transcribe.collect_output(folder)

    def test_i_collect_merges_the_transcripts_and_creates_the_dataset_version(self):
        files = {f"segments/{SYNTHETIC_AA}.json": json.dumps({
            "id": SYNTHETIC_AA, "title": "Alpha walkthrough (synthetic)", "channel": "Example Kitchen",
            "published": "2026-03-04", "duration": 300,
            "segments": [{"start": 5.0, "text": "Alpha video opening: flour and water rest."}]}),
            "status.json": json.dumps({"done": 1, "failed": [], "stopped": 0})}
        log = self.root / "kaggle.log"
        raw = self.root / "raw"
        (self.root / "work").mkdir()
        with self.environ(log, files=files):
            code = transcribe.main(["collect", "--name", "kb", "--raw", str(raw), "--work", str(self.root / "work")])
        self.assertEqual(code, 0)
        self.assertTrue((raw / f"alpha-walkthrough-synthetic-{SYNTHETIC_AA.lower()}.md").is_file())
        manifest = json.loads((raw / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest[0]["youtube_id"], SYNTHETIC_AA)
        self.assertTrue((raw / "dataset-metadata.json").is_file())
        commands = [c["argv"][:2] for c in calls(log)]
        self.assertIn(["datasets", "version"], commands)
        self.assertNotIn("SYNTHETIC-KEY", json.dumps(calls(log)))

    def test_j_collect_refuses_a_kernel_that_is_still_running_and_one_that_names_two_states(self):
        with self.environ(self.root / "k1.log", status="KernelWorkerStatus.RUNNING"):
            with self.assertRaisesRegex(transcribe.TranscribeError, "RUNNING, not COMPLETE"):
                transcribe.collect(transcribe.parse_args(["collect", "--name", "kb", "--raw", str(self.root / "r"),
                                                          "--work", str(self.root / "w")]))
        with self.environ(self.root / "k2.log", status="COMPLETE then RUNNING"):
            with self.assertRaisesRegex(transcribe.TranscribeError, "names 2 states"):
                transcribe.collect(transcribe.parse_args(["collect", "--name", "kb", "--raw", str(self.root / "r"),
                                                          "--work", str(self.root / "w")]))

    def test_k_raw_out_of_git_adds_one_line_to_gitignore(self):
        transcribe.ignore_raw(self.root)
        transcribe.ignore_raw(self.root)
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8").splitlines(), ["/raw/"])

    def test_l_the_kernel_loads_a_job_and_refuses_a_bad_one(self):
        good = transcribe.job_document(self.chan, [SYNTHETIC_AA])
        loaded = kernel.load_job(transcribe.encode_job(good))
        self.assertEqual(loaded["videos"], [SYNTHETIC_AA])
        bad = dict(good, videos=["not an id"])
        with self.assertRaises(SystemExit):
            kernel.load_job(base64.b64encode(json.dumps(bad).encode()).decode())
        with self.assertRaises(SystemExit):
            kernel.load_job(base64.b64encode(json.dumps(dict(good, model="other")).encode()).decode())

    def test_m_the_kernel_document_has_the_shape_collect_reads(self):
        info = {"title": "Synthetic title", "upload_date": "20260304", "duration": 300}
        doc = kernel.document(SYNTHETIC_AA, info, "Example Kitchen", [{"start": 1.2345, "text": "hi there"}, {"start": 2, "text": "  "}])
        self.assertEqual(doc["published"], "2026-03-04")
        self.assertEqual(doc["segments"], [{"start": 1.23, "text": "hi there"}])
        self.assertEqual(transcribe.doc_problems(doc, f"segments/{SYNTHETIC_AA}.json"), [])

    def test_n_a_video_with_no_speech_or_no_duration_is_failed_and_no_file_is_written(self):
        # AA has a duration of 0, BB has only blank segments, CC is a transcript. Only CC may be written.
        durations = {SYNTHETIC_AA: 0, SYNTHETIC_BB: 60, SYNTHETIC_CC: 60}

        def fake_fetch(video, scratch):
            return f"{video}.wav", {"title": f"Video {video}", "upload_date": "20260304", "duration": durations[video]}

        def fake_transcribe(model, path):
            if path.startswith(SYNTHETIC_BB):
                return [{"start": 1.0, "text": "   "}]
            return [{"start": 1.0, "text": "Hello there"}]

        job = transcribe.job_document(self.chan, [SYNTHETIC_AA, SYNTHETIC_BB, SYNTHETIC_CC])
        out, scratch = self.root / "out", self.root / "scratch"
        fake_whisper = types.ModuleType("faster_whisper")
        fake_whisper.WhisperModel = lambda *args, **kwargs: object()
        with mock.patch.dict(sys.modules, {"faster_whisper": fake_whisper}), \
                mock.patch.object(kernel, "JOB_B64", transcribe.encode_job(job)), \
                mock.patch.object(kernel, "install"), mock.patch.object(kernel, "OUT", str(out)), \
                mock.patch.object(kernel, "SCRATCH", str(scratch)), \
                mock.patch.object(kernel, "fetch", side_effect=fake_fetch), \
                mock.patch.object(kernel, "transcribe", side_effect=fake_transcribe), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(kernel.main(), 0)
        status = json.loads((out / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["done"], 1)
        self.assertEqual(status["failed"], [{"id": SYNTHETIC_AA, "error": "NoSpeech"},
                                            {"id": SYNTHETIC_BB, "error": "NoSpeech"}])
        self.assertEqual([p.name for p in (out / "segments").iterdir()], [f"{SYNTHETIC_CC}.json"])
        self.assertEqual([name for name, _doc in transcribe.collect_output(out)], [f"segments/{SYNTHETIC_CC}.json"])

    def test_o_two_pushes_into_one_work_folder_each_make_their_own_kernel_folder(self):
        ids = self.root / "ids.txt"
        ids.write_text(f"{SYNTHETIC_AA}\n", encoding="utf-8")
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([{"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []}]),
                         encoding="utf-8")
        log = self.root / "kaggle.log"
        work = self.root / "work"
        with self.environ(log), mock.patch.object(transcribe, "time") as clock:
            clock.time.side_effect = [1000.0, 1001.0]
            codes = [transcribe.main(["push", "--channels", str(chans), "--channel-id", CHANNEL_ID, "--name", "kb",
                                      "--work", str(work), "--ids-file", str(ids)]) for _ in range(2)]
        self.assertEqual(codes, [0, 0])
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["kernel-1000", "kernel-1001"])
        self.assertEqual([c["argv"][:2] for c in calls(log)], [["kernels", "push"], ["kernels", "push"]])

    def test_p_push_selects_the_channel_it_is_given_when_the_channels_file_lists_two(self):
        chans = self.root / "channels.json"
        chans.write_text(json.dumps([
            {"id": CHANNEL_ID, "name": "Example Kitchen", "kind": "channel", "glossary": []},
            {"id": OTHER_CHANNEL_ID, "name": "Other Kitchen", "kind": "channel", "glossary": []}]), encoding="utf-8")
        stdout = io.StringIO()
        with mock.patch.object(feed, "fetch", side_effect=two_channel_fetch), mock.patch("sys.stdout", stdout):
            code = transcribe.main(["push", "--channels", str(chans), "--channel-id", OTHER_CHANNEL_ID, "--name", "kb",
                                    "--work", str(self.root / "work"), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue().split(), ["transcribe:", "1", "video(s)", "for", "Other", "Kitchen", "SYNTHETIC03"])


class ExampleFilesTest(unittest.TestCase):
    def test_a_the_example_has_its_channels_template_and_the_tools(self):
        for rel in ("channels.example.json", "tools/rawfmt.py", "tools/channels.py", "tools/feed.py",
                    "tools/transcribe/transcribe.py", "tools/transcribe/kernel.py", "tools/kb/runners.py",
                    "tools/kb/quotes.py", "tools/kb/build_kb.py", "tools/kb/compare.py", "tools/kb/quote_index.py",
                    ".github/workflows/feed.yml"):
            with self.subTest(path=rel):
                self.assertTrue((EXAMPLE / rel).is_file())

    def test_b_the_tools_import_nothing_outside_the_standard_library(self):
        stdlib = set(sys.stdlib_module_names)
        local = {"okf", "check_kb", "build_site", "rawfmt", "channels", "feed", "runners", "quotes", "build_kb",
                 "compare", "quote_index", "transcribe", "kernel", "kb"}
        for path in sorted(TOOLS.rglob("*.py")):
            if path.name == "kernel.py":
                continue  # the Kaggle worker imports yt_dlp and faster_whisper inside its functions, installed in the kernel
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module.split(".")[0]]
                for name in names:
                    with self.subTest(file=path.name, module=name):
                        self.assertTrue(name in stdlib or name in local, name)

    def test_c_the_kernel_imports_its_packages_only_inside_its_functions(self):
        tree = ast.parse((TOOLS / "transcribe" / "kernel.py").read_text(encoding="utf-8"))
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        for node in top:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
            for name in names:
                self.assertIn(name.split(".")[0], set(sys.stdlib_module_names), name)


if __name__ == "__main__":
    unittest.main()
