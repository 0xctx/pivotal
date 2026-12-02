"""The Kaggle worker for transcribe.py: transcribes each video of its job with yt-dlp and faster-whisper.

It runs on a Kaggle GPU as a script kernel. It is not run by this repository's CI, and it holds no secret: Kaggle runs it
under the account's own context, and no key is in the kernel folder. transcribe.py push writes this file with the job in
place of the JOB_B64 line: the base64 of the job's JSON.

Output, in /kaggle/working: segments/<youtube id>.json for each video transcribed, and status.json. A video that fails is
listed in status.json with the error's type name and no file is written for it; the next push picks it up (--new-only).
The run stops with time to spare when the budget is spent, and the videos it did not reach are counted as stopped.

The packages are pinned below and installed with pip inside the kernel. Nothing here is measured yet: UNMEASURED on Kaggle.
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

JOB_B64 = ""  # __JOB__
PINS = {"yt-dlp": "2026.11.23", "faster-whisper": "1.2.1"}
MODEL = "large-v3-turbo"
OUT = "/kaggle/working"
SCRATCH = "/kaggle/temp"  # audio is downloaded here and deleted after each video; it is not an output
TIME_BUDGET_SECONDS = 11 * 3600  # Kaggle's session is 12 hours: stop with time left to write status.json
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def load_job(encoded: str) -> dict:
    """The job from its base64 line. A job that is not the schema-1 shape stops the kernel before any download."""
    job = json.loads(base64.b64decode(encoded.encode("ascii"), validate=True).decode("utf-8"))
    if not isinstance(job, dict) or job.get("schema") != 1 or job.get("model") != MODEL:
        raise SystemExit("kernel: the job is not the schema-1 job for this model")
    channel = job.get("channel")
    if not isinstance(channel, dict) or not isinstance(channel.get("name"), str):
        raise SystemExit("kernel: the job has no channel name")
    videos = job.get("videos")
    if not isinstance(videos, list) or not videos or not all(isinstance(v, str) and VIDEO_ID.match(v) for v in videos):
        raise SystemExit("kernel: the job's videos are not a list of video ids")
    return job


def write_json(path: str, value) -> None:
    """Write a file whole or not at all: a temporary name, then a rename."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def upload_date(info: dict) -> str:
    """YYYY-MM-DD of yt-dlp's YYYYMMDD upload date, or "" when it has none."""
    raw = str(info.get("upload_date") or "")
    if re.fullmatch(r"\d{8}", raw):
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
    return ""


def document(video: str, info: dict, channel: str, segments: list) -> dict:
    """The output document for one video: the shape collect validates (transcribe.py doc_problems)."""
    title = " ".join(str(info.get("title") or video).split())[:200] or video
    return {
        "id": video,
        "title": title,
        "channel": channel,
        "published": upload_date(info),
        "duration": int(info.get("duration") or 0),
        "segments": [{"start": round(float(s["start"]), 2), "text": s["text"][:2000]} for s in segments if s["text"].strip()],
    }


class NoSpeech(Exception):
    """A video with no text to write, or no duration: recorded as failed, and no segments file is written for it."""


def output(video: str, info: dict, channel: str, segments: list) -> dict:
    """The document for one video, or NoSpeech when it has no segment with text or no duration (collect refuses both)."""
    doc = document(video, info, channel, segments)
    if not doc["segments"] or doc["duration"] < 1:
        raise NoSpeech(f"{video} has no speech segments or no duration")
    return doc


def install() -> None:
    """Install the pinned packages into this kernel. A failed install stops the kernel: nothing is written."""
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                    f"yt-dlp=={PINS['yt-dlp']}", f"faster-whisper=={PINS['faster-whisper']}"], check=True)


def fetch(video: str, scratch: str):
    """Download the audio of one video into scratch. Returns (path to the file, yt-dlp's info)."""
    import yt_dlp

    options = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(scratch, "%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video}", download=True)
        return ydl.prepare_filename(info), info


def transcribe(model, path: str) -> list:
    """The segments of one audio file as {start, text} pairs, in order."""
    segments, _info = model.transcribe(path, vad_filter=True, beam_size=5)
    return [{"start": float(s.start), "text": s.text.strip()} for s in segments]


def main() -> int:
    job = load_job(JOB_B64)
    install()
    from faster_whisper import WhisperModel

    model = WhisperModel(MODEL, device="cuda", compute_type="float16")
    channel = job["channel"]["name"]
    os.makedirs(os.path.join(OUT, "segments"), exist_ok=True)
    os.makedirs(SCRATCH, exist_ok=True)
    started = time.monotonic()
    done, failed, stopped = 0, [], 0
    for position, video in enumerate(job["videos"]):
        target = os.path.join(OUT, "segments", f"{video}.json")
        if os.path.exists(target):
            done += 1
            continue
        if time.monotonic() - started > TIME_BUDGET_SECONDS:
            stopped = len(job["videos"]) - position
            break
        scratch = tempfile.mkdtemp(dir=SCRATCH)
        try:
            path, info = fetch(video, scratch)
            write_json(target, output(video, info, channel, transcribe(model, path)))
            done += 1
        except Exception as exc:  # one video's failure is recorded; the rest of the job goes on
            failed.append({"id": video, "error": type(exc).__name__})
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    write_json(os.path.join(OUT, "status.json"), {"done": done, "failed": failed, "stopped": stopped})
    print(f"kernel: {done} done, {len(failed)} failed, {stopped} stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
