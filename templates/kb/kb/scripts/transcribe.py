"""Downloads each queued video's audio (yt-dlp) and transcribes it with Groq's Whisper; writes kb/raw/<id>.md.

Installs its pinned tools (kb/requirements.txt, hashes required) into /tmp on each run. A YouTube bot check or a
Groq limit stops the batch and marks the rest "wait" (tried later, no attempt counted).
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from kblib import ROOT, VIDEO_ID, hms, items, out, raw_path, render_frontmatter

GROQ = "https://api.groq.com/openai/v1/audio/transcriptions"
MODEL = "whisper-large-v3-turbo"
CHUNK = 3000  # seconds per upload: mono 16 kHz at 24 kbit/s keeps it near 9 MB, under the 25 MB free-tier limit


def setup() -> Path:
    venv = Path("/tmp/kbtools")
    if not (venv / "bin" / "yt-dlp").exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(venv / "bin" / "pip"), "install", "-q", "--require-hashes", "--no-deps",
                        "-r", str(ROOT / "requirements.txt")], check=True)
    return venv


class Blocked(Exception):
    pass


class Permanent(Exception):
    pass


def download(venv: Path, vid: str, folder: Path) -> Path:
    env = {"PATH": f"{venv / 'bin'}:/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp"}  # no API key for downloaded tools
    r = subprocess.run([str(venv / "bin" / "yt-dlp"), "-q", "--no-playlist", "-f", "worstaudio/bestaudio",
                        "-o", str(folder / f"{vid}.%(ext)s"), f"https://www.youtube.com/watch?v={vid}"],
                       capture_output=True, text=True, env=env, timeout=1800)
    err = r.stderr.lower()
    if r.returncode != 0:
        if "confirm you" in err and "bot" in err or "429" in err:
            raise Blocked(r.stderr[-200:])
        if any(w in err for w in ("private video", "members-only", "video unavailable", "has been removed")):
            raise Permanent(r.stderr[-200:])
        raise RuntimeError(r.stderr[-200:])
    files = [p for p in folder.iterdir() if p.name.startswith(vid)]
    if not files:
        raise RuntimeError("yt-dlp wrote no file")
    return files[0]


def chunks(venv: Path, audio: Path, folder: Path) -> list[Path]:
    ffmpeg = subprocess.run([str(venv / "bin" / "python"), "-c", "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"],
                            capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run([ffmpeg, "-loglevel", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-b:a", "24k",
                    "-f", "segment", "-segment_time", str(CHUNK), str(folder / "part%03d.mp3")], check=True, timeout=1800)
    return sorted(folder.glob("part*.mp3"))


def whisper(path: Path, key: str) -> dict:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (("model", MODEL), ("response_format", "verbose_json"), ("temperature", "0")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                 f"Content-Type: audio/mpeg\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    import urllib.error
    import urllib.request
    req = urllib.request.Request(GROQ, data=b"".join(parts), method="POST", headers={
        "authorization": f"Bearer {key}", "content-type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise Blocked("groq limit") from None
        raise RuntimeError(f"groq HTTP {e.code}") from None


def transcript(segments: list[tuple[float, str]], meta: dict) -> str:
    lines = [f"[{hms(t)}] {' '.join(text.split())}" for t, text in segments if text.strip()]
    return render_frontmatter(meta) + "\n" + "\n".join(lines) + "\n"


def main() -> int:
    key = os.environ.get("GROQ_API_KEY", "")
    todo = items()
    venv = setup()
    for n, it in enumerate(todo):
        vid = it["id"]
        if not VIDEO_ID.fullmatch(vid):
            out("results.jsonl", [{"id": vid, "permanent": True}])
            continue
        if raw_path(vid).exists():
            out("results.jsonl", [{"id": vid, "ok": True}])
            out("items.jsonl", [{"id": vid}])
            continue
        try:
            with tempfile.TemporaryDirectory() as td:
                folder = Path(td)
                audio = download(venv, vid, folder)
                segs = []
                for i, part in enumerate(chunks(venv, audio, folder)):
                    res = whisper(part, key)
                    segs += [(i * CHUNK + s["start"], s["text"]) for s in res.get("segments", [])]
            data = it.get("data") or {}
            meta = {"type": "transcript", "id": vid, "title": data.get("title", vid),
                    "url": f"https://www.youtube.com/watch?v={vid}", "published": data.get("published", ""),
                    "channel": data.get("channel", ""), "transcribed_by": f"groq/{MODEL}",
                    "transcribed_at": time.strftime("%Y-%m-%d")}
            dest = raw_path(vid, write=True)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(transcript(segs, meta))
            out("results.jsonl", [{"id": vid, "ok": True}])
            out("items.jsonl", [{"id": vid}])
        except Blocked as e:
            print(f"{vid}: stopped by a limit ({e}); the rest wait")
            out("results.jsonl", [{"id": x["id"], "wait": True} for x in todo[n:]])
            break
        except Permanent as e:
            out("results.jsonl", [{"id": vid, "permanent": True, "error": str(e)[:200]}])
        except Exception as e:  # one video's failure does not stop the batch
            out("results.jsonl", [{"id": vid, "ok": False, "error": f"{type(e).__name__}: {e}"[:200]}])
    return 0


if __name__ == "__main__":
    sys.exit(main())
