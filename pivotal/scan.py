"""Finds any held secret value in outputs (raw, hex, base64 at each alignment, whitespace split) and redacts text (I7).

Trimmed from the first v3's scan. Limits: a value split across files in an order other than sorted path order, or
written in another encoding (escapes, base32, reversed, compressed), is not found.
"""

import base64
import json
import zlib
from pathlib import Path

MIN = 8  # shorter values would match ordinary text


def forms(value: bytes) -> set[bytes]:
    out = set()
    escaped = json.dumps(value.decode(errors="replace"))[1:-1].encode()
    for v in {value, value.strip(), b"".join(value.split()), escaped}:
        if len(v) < MIN:
            continue
        out |= {v, v.hex().encode(), v.hex().upper().encode()}
        for enc in (base64.b64encode, base64.urlsafe_b64encode):
            for align in range(3):
                e = enc(b"\0" * align + v)
                out.add(e[(0, 2, 3)[align]: 4 * ((align + len(v)) // 3)])
    return {f for f in out if len(f) >= MIN}


def needles(secrets: dict[str, str]) -> list[tuple[str, bytes]]:
    return [(name, f) for name, value in secrets.items() if value for f in forms(value.encode())]


def leaks(blobs: dict[str, bytes], secrets: dict[str, str]) -> list[str]:
    """Names of secrets found in any blob, in the blobs joined in path order, or in that join without whitespace."""
    joined = b"".join(blobs[k] for k in sorted(blobs))
    views = [*blobs.values(), joined, b"".join(joined.split()), "".join(sorted(blobs)).encode()]
    found = set()
    for name, n in needles(secrets):
        if name not in found and any(n in v for v in views):
            found.add(name)
    return sorted(found)


def png(data: bytes) -> tuple[bytes, bytes] | None:
    """A PNG rebuilt from only its IHDR, PLTE, IDAT and IEND chunks, each CRC-checked, with nothing after IEND, and its
    inflated pixels (at most 64 MB) for the secret scan. None when it is not a whole, well-formed PNG."""
    sig, i, keep, idat = b"\x89PNG\r\n\x1a\n", 8, [], b""
    while data.startswith(sig) and i + 12 <= len(data):
        n, kind = int.from_bytes(data[i:i + 4], "big"), data[i + 4:i + 8]
        part, i = data[i:i + 12 + n], i + 12 + n
        if i > len(data) or zlib.crc32(part[4:-4]) != int.from_bytes(part[-4:], "big"):
            return None
        if kind in (b"IHDR", b"PLTE", b"IDAT", b"IEND"):
            keep.append(part)
            idat += part[8:-4] if kind == b"IDAT" else b""
        if kind == b"IEND":
            if keep[0][4:8] != b"IHDR":
                return None
            try:
                inflate = zlib.decompressobj()
                pixels = inflate.decompress(idat, 64 << 20)
            except zlib.error:
                return None
            return (sig + b"".join(keep), pixels) if not inflate.unconsumed_tail else None
    return None


def tree(root: Path) -> dict[str, bytes]:
    """Every regular file under root, by relative path."""
    root = Path(root)  # a folder that is not there holds nothing
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()}


def redact(text: str, secrets: dict[str, str], limit: int = 200, lines: bool = False) -> str:
    """The text with every form of every secret removed, cut to limit printable characters: one line, or with lines
    kept (for a plan or a ticket's goal, which are read as Markdown). A text that still holds a secret, split by
    spaces, is dropped whole."""
    data = text.encode("utf-8", "replace")
    for _, n in sorted(needles(secrets), key=lambda x: len(x[1]), reverse=True):
        data = data.replace(n, b"[redacted]")

    def printable(s):
        return "".join(c if c.isprintable() else " " for c in s)
    text = data.decode("utf-8", "replace")
    if leaks({"text": data}, secrets):
        return "[redacted]"[:limit]
    if lines:
        return "\n".join(printable(row).rstrip() for row in text.splitlines()).strip()[:limit]
    return " ".join(printable(text).split())[:limit]
