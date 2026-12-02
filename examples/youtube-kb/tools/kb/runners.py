"""The model call of the knowledge-base build, behind one function: call(). Stdlib only.

A runner is one of three headless CLIs, each called with the prompt on stdin and no tools:

- ``omp``: ``omp -p --mode json --no-session --no-tools --model MODEL``, the default. Its model is ``provider/id``, and
  for the Kaggle endpoint ``kaggle/<model>``; the provider's configuration is the operator's, not written here.
- ``pi``: ``pi -p --mode json --no-session --no-tools --model MODEL``, the same shape.
- ``claude``: ``claude -p --output-format json --json-schema SCHEMA --tools "" --model MODEL``, with the MCP servers,
  setting sources and slash commands left out.

The answer is one JSON object. The prompt asks for it, and it is checked against the schema here whatever the runner
claims, so the schema is enforced by this file for all three. A call that fails, runs past its timeout, prints more than
MAX_OUTPUT bytes, or answers with something other than one valid object raises RunnerError, with a reason the build
writes into its state. The prompt and the answer are never printed.

Measured: nothing here. The three CLIs' flags are from their --help; whether omp and pi read the prompt from stdin in
print mode is UNMEASURED, as is claude's structured output.
"""

import json
import re
import subprocess
from dataclasses import dataclass

RUNNERS = ("omp", "pi", "claude")
DEFAULT_RUNNER = "omp"
DEFAULT_MODEL = {"omp": "kaggle/qwen3.6-35b-a3b", "pi": "kaggle/qwen3.6-35b-a3b", "claude": "sonnet"}
MODEL = re.compile(r"^[A-Za-z0-9._:/+-]{1,100}$")
MAX_OUTPUT = 8 * 1024 * 1024
TIMEOUT_SECONDS = 900
_FENCE = re.compile(r"^```[A-Za-z]*\n(.*)\n```$", re.S)


class RunnerError(Exception):
    """A call that gave no valid answer. reason is a short code the build records; detail is safe to print."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Spec:
    runner: str
    model: str

    def __str__(self) -> str:
        return f"{self.runner}:{self.model}"


def parse_spec(text: str) -> Spec:
    """``omp``, ``omp:MODEL`` or ``pi:MODEL``. An unknown runner is refused before any call is made."""
    name, _sep, model = str(text).partition(":")
    if name not in RUNNERS:
        raise RunnerError("unknown_runner", f"{name!r} is not a runner: use one of {', '.join(RUNNERS)}")
    model = model or DEFAULT_MODEL[name]
    if not MODEL.match(model):
        raise RunnerError("bad_model", "a model id uses letters, digits and . _ : / + - (up to 100 characters)")
    return Spec(name, model)


def argv_for(spec: Spec, schema: dict) -> list:
    if spec.runner in ("omp", "pi"):
        return [spec.runner, "-p", "--mode", "json", "--no-session", "--no-tools", "--model", spec.model]
    return ["claude", "-p", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config",
            "--setting-sources", "", "--disable-slash-commands", "--tools", "", "--model", spec.model,
            "--json-schema", json.dumps(schema, separators=(",", ":"))]


def frame(instructions: str, schema: dict, payload: str) -> str:
    """The whole prompt: the task, the schema the answer must match, and the input. Sent on stdin."""
    return (f"{instructions}\n\nReply with one JSON object that matches this JSON Schema, and nothing before or after it. "
            f"No code fence, no commentary.\n\nJSON Schema:\n{json.dumps(schema, separators=(',', ':'))}\n\n"
            f"Input:\n{payload}\n")


def _last_assistant_text(stdout: str) -> str:
    """The text of the last assistant message in a pi or omp JSON event stream."""
    text = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        message = event.get("message")
        if event.get("type") == "message_end" and isinstance(message, dict) and message.get("role") == "assistant":
            blocks = message.get("content")
            if isinstance(blocks, list):
                text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    if text is None:
        raise RunnerError("no_answer", "the agent printed no assistant message")
    return text


def _claude_answer(stdout: str):
    """The answer of a claude JSON envelope: its structured output when it has one, else its result text."""
    try:
        envelope = json.loads(stdout.strip())
    except ValueError as exc:
        raise RunnerError("no_answer", "claude printed no JSON envelope") from exc
    if not isinstance(envelope, dict) or envelope.get("is_error") or envelope.get("subtype", "success") != "success":
        raise RunnerError("agent_error", "claude reported an error")
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"]
    if not isinstance(envelope.get("result"), str):
        raise RunnerError("no_answer", "claude's envelope has no result text")
    return envelope["result"]


def parse_answer(answer):
    """A JSON object from the answer text: one fence is allowed around it, nothing else."""
    if isinstance(answer, dict):
        return answer
    text = str(answer).strip()
    match = _FENCE.match(text)
    if match:
        text = match.group(1).strip()
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise RunnerError("not_json", "the answer is not one JSON value") from exc
    if not isinstance(value, dict):
        raise RunnerError("not_json", "the answer is not a JSON object")
    return value


def validate(schema: dict, value, path: str = "$") -> list:
    """The problems with value against a JSON Schema subset: type, enum, properties, required, additionalProperties
    (false only), items, minItems, maxItems, minLength, maxLength, minimum, maximum. Empty when it matches."""
    problems = []
    kind = schema.get("type")
    checks = {
        "object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "null": lambda v: v is None,
    }
    if kind is not None and not checks[kind](value):
        return [f"{path}: must be {kind}"]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path}: must be one of {', '.join(map(str, schema['enum']))}")
    if kind == "object":
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{path}: missing {key}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    problems.append(f"{path}: unexpected {key}")
        for key, sub in properties.items():
            if key in value:
                problems.extend(validate(sub, value[key], f"{path}.{key}"))
    if kind == "array":
        if "minItems" in schema and len(value) < schema["minItems"]:
            problems.append(f"{path}: needs at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            problems.append(f"{path}: allows at most {schema['maxItems']} items")
        for index, item in enumerate(value):
            problems.extend(validate(schema.get("items", {}), item, f"{path}[{index}]"))
    if kind == "string":
        if "minLength" in schema and len(value) < schema["minLength"]:
            problems.append(f"{path}: shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            problems.append(f"{path}: longer than {schema['maxLength']} characters")
    if kind in ("integer", "number"):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{path}: above {schema['maximum']}")
    return problems


def call(spec: Spec, prompt: str, schema: dict, *, timeout: float = TIMEOUT_SECONDS) -> dict:
    """One headless call. Returns the answer object, checked against schema. Raises RunnerError otherwise."""
    try:
        done = subprocess.run(argv_for(spec, schema), input=prompt, capture_output=True, text=True, timeout=timeout,
                              check=False)
    except subprocess.TimeoutExpired as exc:
        raise RunnerError("timeout", f"no answer in {int(timeout)} seconds") from exc
    except OSError as exc:
        raise RunnerError("not_installed", f"{spec.runner} could not be run") from exc
    if len(done.stdout) > MAX_OUTPUT:
        raise RunnerError("too_large", f"the output is larger than {MAX_OUTPUT} bytes")
    if done.returncode != 0:
        raise RunnerError(f"exit_{done.returncode}", f"{spec.runner} exited {done.returncode}")
    answer = _claude_answer(done.stdout) if spec.runner == "claude" else _last_assistant_text(done.stdout)
    value = parse_answer(answer)
    problems = validate(schema, value)
    if problems:
        raise RunnerError("bad_answer", "; ".join(problems[:3]))
    return value
