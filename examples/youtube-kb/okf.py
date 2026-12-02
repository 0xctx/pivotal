"""Reads an OKF bundle for check_kb.py and build_site.py: the pages, their frontmatter and their Markdown links. Stdlib only.

A bundle is a directory of Markdown files. A page is a ``.md`` file that opens with a frontmatter block: a line ``---``,
the keys, and a closing ``---``. The keys are read as a small YAML subset: ``key: scalar``, ``key: [a, b]`` and a key
with an indented ``- item`` list under it. Anything else is refused, not guessed at. The reserved files ``index.md`` and
``log.md`` carry no frontmatter. Every symbolic link in the bundle, and every file that is not a regular file, is
refused: a bundle is read, never followed.
"""

import os
import posixpath
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

MAX_PAGE_BYTES = 1024 * 1024
MAX_FRONTMATTER_LINES = 80
MAX_VALUE_CHARS = 2000
PUBLISHED_DIRS = ("concepts", "entities", "sources")  # the folders the site is built from
RAW_DIR = "raw"  # immutable transcripts: read by the check, never published
PAGE_TYPES = ("concept", "entity", "source")  # the kinds that get a page on the site
RAW_TYPE = "raw-transcript"
RESERVED = ("index.md", "log.md")  # no frontmatter; a directory's listing, and the update log
ENTITY_SUBTYPES = {"tool": "tools", "person": "people", "organization": "organizations"}
TAG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KEY = re.compile(r"^([a-z_][a-z0-9_]*):(?:[ \t]+(.*))?$")
ITEM = re.compile(r"^[ \t]+-[ \t]+(.*)$")
LINK = re.compile(r"\[([^\]\n]*)\]\(\s*<?([^)\s>]*)>?(?:\s+\"[^\"]*\")?\s*\)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")


class BundleError(Exception):
    """A bundle, or one page of it, that cannot be read: a symlink, a non-regular file, bad UTF-8, bad frontmatter."""


@dataclass
class Page:
    rel: str  # the posix path under the bundle root, e.g. "concepts/autolyse.md"
    meta: dict  # the frontmatter, {} for a reserved file with none
    body: str
    body_line: int  # the line number (1-based) of the first body line in the file
    links: list = field(default_factory=list)  # (line, text, target) for each Markdown link in the body

    @property
    def kind(self) -> str:
        value = self.meta.get("type")
        return value if isinstance(value, str) else ""


def top_dir(rel: str) -> str:
    """The first folder of a bundle path, or "" for a file in the root."""
    return rel.split("/", 1)[0] if "/" in rel else ""


def is_reserved(rel: str) -> bool:
    return posixpath.basename(rel) in RESERVED


def slug(text: str) -> str:
    """A lowercase ASCII slug of text: its letters and digits joined by '-', at most 60 characters. "" when it has none."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return "-".join(re.findall(r"[a-z0-9]+", ascii_text))[:60].rstrip("-")


def read_regular(path: str) -> str:
    """The text of one regular file. A symlink, a FIFO, a directory or a file over MAX_PAGE_BYTES raises BundleError."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise BundleError(f"cannot open: {exc.strerror}") from exc
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise BundleError("not a regular file")
        data = handle.read(MAX_PAGE_BYTES + 1)
    if len(data) > MAX_PAGE_BYTES:
        raise BundleError(f"larger than {MAX_PAGE_BYTES} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BundleError("not UTF-8") from exc


def markdown_paths(root: str) -> list[str]:
    """Every ``.md`` file under root, as sorted posix paths relative to root. Dot folders are skipped.

    A symlink anywhere in the walk (a file or a folder) raises BundleError: the bundle is refused, not followed.
    """
    found = []
    for directory, dirs, files in os.walk(root, followlinks=False):
        here = os.path.relpath(directory, root)
        for name in sorted(dirs + files):
            rel = name if here == "." else posixpath.join(here.replace(os.sep, "/"), name)
            if os.path.islink(os.path.join(directory, name)):
                raise BundleError(f"{rel}: a symbolic link is refused")
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if name.endswith(".md"):
                found.append(name if here == "." else posixpath.join(here.replace(os.sep, "/"), name))
    return sorted(found)


def scalar(text: str, rel: str) -> str:
    """One frontmatter value as a string: "double", 'single', or bare. A bare value keeps its text as written."""
    if len(text) > MAX_VALUE_CHARS:
        raise BundleError(f"{rel}: a frontmatter value is longer than {MAX_VALUE_CHARS} characters")
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('\\"', '"')
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    return text


def value_of(text: str, rel: str):
    """A frontmatter value: a flow list ``[a, "b"]`` becomes a list of strings, anything else a string."""
    text = text.strip()
    if text.startswith("["):
        if not text.endswith("]"):
            raise BundleError(f"{rel}: a flow list is not closed")
        inner = text[1:-1]
        items = re.findall(r"\"[^\"]*\"|'[^']*'|[^,]+", inner)
        return [scalar(item.strip(), rel) for item in items if item.strip()]
    return scalar(text, rel)


def parse_meta(lines: list[str], first: int, rel: str) -> dict:
    """The frontmatter's key/value lines, with ``first`` the file line number of lines[0]."""
    meta: dict = {}
    block = None  # the key whose indented "- item" lines are being read
    for offset, raw in enumerate(lines):
        number = first + offset
        if not raw.strip():
            continue
        item = ITEM.match(raw)
        if item is not None and block is not None:
            meta[block].append(scalar(item.group(1).strip(), rel))
            continue
        match = KEY.match(raw)
        if match is None:
            raise BundleError(f"{rel}:{number}: unsupported frontmatter line")
        key, value = match.group(1), (match.group(2) or "")
        if key in meta:
            raise BundleError(f"{rel}:{number}: the key {key!r} is given twice")
        if value.strip() == "":
            meta[key] = []
            block = key
        else:
            meta[key] = value_of(value, rel)
            block = None
    return meta


def split_frontmatter(text: str, rel: str) -> tuple[dict, str, int]:
    """(frontmatter, body, first body line). A file with no opening ``---`` line has an empty frontmatter."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        return {}, text, 1
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise BundleError(f"{rel}: the frontmatter is never closed") from exc
    if end - 1 > MAX_FRONTMATTER_LINES:
        raise BundleError(f"{rel}: the frontmatter is longer than {MAX_FRONTMATTER_LINES} lines")
    meta = parse_meta(lines[1:end], 2, rel)
    return meta, "\n".join(lines[end + 1:]), end + 2


def markdown_links(body: str, first: int) -> list[tuple[int, str, str]]:
    """(line, text, target) for each inline link in the body, skipping fenced code and code spans."""
    links = []
    fence = None  # the fence that opened a code block: its character and length
    for number, line in enumerate(body.split("\n"), first):
        match = FENCE.match(line)
        if fence is not None:
            closing = re.fullmatch(r" {0,3}(`{3,}|~{3,})\s*", line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= fence[1]:
                fence = None
            continue
        if match is not None:
            fence = (match.group(1)[0], len(match.group(1)))
            continue
        prose = INLINE_CODE.sub(" ", line)
        for link in LINK.finditer(prose):
            links.append((number, link.group(1), link.group(2)))
    return links


def section_lines(body: str, first: int, title: str) -> set[int]:
    """The line numbers under the ``## title`` heading, up to the next heading of level 1 or 2 (empty when absent)."""
    found: set[int] = set()
    inside = False
    fence = None
    for number, line in enumerate(body.split("\n"), first):
        match = FENCE.match(line)
        if fence is not None:
            closing = re.fullmatch(r" {0,3}(`{3,}|~{3,})\s*", line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= fence[1]:
                fence = None
            if inside:
                found.add(number)
            continue
        if match is not None:
            fence = (match.group(1)[0], len(match.group(1)))
            if inside:
                found.add(number)
            continue
        heading = HEADING.match(line)
        if heading is not None and len(heading.group(1)) <= 2:
            inside = heading.group(1) == "##" and heading.group(2).strip() == title
            continue
        if inside:
            found.add(number)
    return found


def has_scheme(target: str) -> bool:
    """True when a link target starts with a URL scheme. A target urlsplit cannot read counts as one: it is refused."""
    try:
        return bool(urlsplit(target).scheme)
    except ValueError:
        return True


def classify(rel: str, target: str) -> tuple[str, str]:
    """What a link target is, seen from the page rel: ("skip", ""), ("external", target), ("escape", target) or
    ("local", bundle path). A bare ``#fragment`` is skipped; an absolute path or one that climbs out is "escape"."""
    if not target or target.startswith("#"):
        return "skip", ""
    if target.startswith("//") or has_scheme(target):
        return "external", target
    local = re.split(r"[#?]", target, maxsplit=1)[0]
    if not local:
        return "skip", ""
    if local.startswith("/"):
        return "escape", target
    path = posixpath.normpath(posixpath.join(posixpath.dirname(rel), local))
    if path == ".." or path.startswith("../"):
        return "escape", target
    return "local", path


def youtube_video_id(url: str) -> str | None:
    """The video id of an https YouTube watch or youtu.be link, or None for any other URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.netloc.lower() != host:
        return None  # no credentials, no port
    if host in ("www.youtube.com", "youtube.com"):
        if parts.path != "/watch":
            return None
        video = parse_qs(parts.query).get("v", [""])[0]
    elif host == "youtu.be":
        video = parts.path.lstrip("/")
    else:
        return None
    return video if YOUTUBE_ID.match(video) else None


def load(root: str) -> dict[str, Page]:
    """Every ``.md`` page of the bundle, by its posix path. Raises BundleError when any file cannot be read."""
    root = os.fspath(root)
    if not os.path.isdir(root):
        raise BundleError(f"{root}: not a directory")
    pages: dict[str, Page] = {}
    for rel in markdown_paths(root):
        text = read_regular(os.path.join(root, rel))
        if is_reserved(rel) and not text.startswith("---\n"):
            meta, body, first = {}, text, 1
        else:
            meta, body, first = split_frontmatter(text, rel)
        pages[rel] = Page(rel, meta, body, first, markdown_links(body, first))
    return pages
