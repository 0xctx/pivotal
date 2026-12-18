"""The bench job: four fixed prompts to the model [gpu] serves, through Pivotal's gate; numbers only, into bench/results.json.

Prompts: a short chat, a tool call, a 16k-token context and a code edit. Each row records the model that answered,
whether it worked, seconds, prompt and decode tokens per second (llama-server's own timings when the answer carries
them), and for the tool call whether the call was valid JSON naming the tool. A row answered by a fallback model is
kept and marked, so the leaderboard never credits the wrong model. No prose is stored (fixed schema).
"""

import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,119}")
TOOL = {"type": "function", "function": {"name": "get_weather", "description": "Weather for a city.",
                                         "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                                                        "required": ["city"]}}}
FILLER = "The quick brown fox jumps over the lazy dog. " * 1400  # about 14k tokens
PROMPTS = {
    "chat": {"messages": [{"role": "user", "content": "In one sentence, what is a GPU?"}], "max_tokens": 64},
    "tool": {"messages": [{"role": "user", "content": "What is the weather in Lisbon? Use the tool."}],
             "tools": [TOOL], "max_tokens": 128},
    "long": {"messages": [{"role": "user", "content": FILLER + "\nHow many times does the word fox appear, roughly?"}],
             "max_tokens": 32},
    "code": {"messages": [{"role": "user", "content": "Rewrite with a list comprehension, code only:\n"
                           "out = []\nfor x in xs:\n    if x > 0:\n        out.append(x * 2)"}], "max_tokens": 96},
}


def num(x) -> float | None:
    return round(float(x), 2) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and x >= 0 else None


def row(name: str, answer: dict | None, seconds: float, wanted: str) -> dict:
    """One fixed-schema row from an answer (None when the call failed). Strings are ids only, never text."""
    if not isinstance(answer, dict):
        return {"prompt": name, "model": None, "ok": False, "fallback": None, "seconds": num(seconds),
                "prompt_tps": None, "decode_tps": None, "tool_valid": None}
    served = answer.get("model") if isinstance(answer.get("model"), str) and ID.fullmatch(answer["model"]) else None
    t = answer.get("timings") if isinstance(answer.get("timings"), dict) else {}
    usage = answer.get("usage") if isinstance(answer.get("usage"), dict) else {}
    decode = num(t.get("predicted_per_second"))
    if decode is None and num(usage.get("completion_tokens")) and seconds > 0:
        decode = num(usage["completion_tokens"] / seconds)
    valid = None
    if name == "tool":
        try:
            call = answer["choices"][0]["message"]["tool_calls"][0]["function"]
            valid = call["name"] == "get_weather" and isinstance(json.loads(call["arguments"]).get("city"), str)
        except (KeyError, IndexError, TypeError, ValueError):
            valid = False
    gpu = served is not None and served.removeprefix("gpu/") == wanted  # the router may keep its provider prefix
    return {"prompt": name, "model": served, "ok": bool(answer.get("choices")), "fallback": not gpu,
            "seconds": num(seconds), "prompt_tps": num(t.get("prompt_per_second")), "decode_tps": decode,
            "tool_valid": valid}


def call(gate: str, model: str, body: dict) -> tuple[dict | None, float]:
    req = urllib.request.Request(f"{gate}/v1/chat/completions", method="POST",
                                 data=json.dumps({"model": model, **body}).encode(),
                                 headers={"content-type": "application/json"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.load(r), time.monotonic() - t0
    except (OSError, ValueError):
        return None, time.monotonic() - t0


def wanted_model() -> str:
    import tomllib
    return tomllib.loads(Path("pivotal.toml").read_text())["gpu"]["model"]


def main() -> int:
    gate, model, want = os.environ["PIVOTAL_GATE"], os.environ["PIVOTAL_MODEL"], wanted_model()
    rows = [row(name, *call(gate, model, body), want) for name, body in PROMPTS.items()]
    path = Path("bench/results.json")
    data = json.loads(path.read_text()) if path.is_file() else {"runs": []}
    data["runs"] = (data["runs"] + [{"date": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()), "gpu": want,
                                     "rows": rows}])[-50:]
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, indent=1) + "\n")
    print(json.dumps(rows))
    return 0 if any(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
