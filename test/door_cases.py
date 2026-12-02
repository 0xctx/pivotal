"""The malformed door tables the engine refuses (engine/route.py load_doors), shared by the two loaders that read engine/doors.json:
test_route's DoorTableTest feeds them to route.load_doors, and test_piv feeds them to gh-piv's init.read_doors. One list, so the
two refusals are held to the same cases.

Not a test module (no test_ prefix). Each value is the file's text (a str, written as it is) or its object (dumped as JSON), and
each is made from the shipped table.
"""

import json


def edited(shipped: dict, change) -> dict:
    """A copy of the shipped table with ``change`` applied to it."""
    data = json.loads(json.dumps(shipped))
    change(data)
    return data


def malformed(shipped: dict) -> dict:
    """Label to file content: every shape the engine's loader refuses."""

    def drop(key):
        return lambda d: d.pop(key)

    def secrets(door, value):
        return lambda d: d["doors"][door].update(secrets=value)

    return {
        "not an object": "[]",
        "not JSON": "{doors",
        "an extra top-level key": edited(shipped, lambda d: d.update(extra={})),
        "no workers": edited(shipped, drop("workers")),
        "no doors": edited(shipped, lambda d: d.update(doors={})),
        "a door name in capitals": edited(shipped, lambda d: d["doors"].update(Groq=d["doors"].pop("groq"))),
        "a door that is not an object": edited(shipped, lambda d: d["doors"].update(groq=3)),
        "a door with no secrets": edited(shipped, lambda d: d["doors"]["groq"].pop("secrets")),
        "a door with an empty secret list": edited(shipped, secrets("groq", [])),
        "a door that names one secret twice": edited(shipped, secrets("groq", ["GROQ_API_KEY", "GROQ_API_KEY"])),
        "a door with a secret that is not a name": edited(shipped, secrets("groq", ["groq_api_key"])),
        "a door with a secret that is not a string": edited(shipped, secrets("groq", [3])),
        "a door with a secret in another door": edited(shipped, secrets("groq", ["GEMINI_API_KEY"])),
        "a door with an unknown key": edited(shipped, lambda d: d["doors"]["groq"].update(bogus=1)),
        "what without page": edited(shipped, lambda d: d["doors"]["groq"].pop("page")),
        "page without what": edited(shipped, lambda d: d["doors"]["groq"].pop("what")),
        "an empty data_use": edited(shipped, lambda d: d["doors"]["google"].update(data_use="")),
        "a worker name in capitals": edited(shipped, lambda d: d["workers"].update(Pi=d["workers"].pop("pi"))),
        "a worker with no doors": edited(shipped, lambda d: d["workers"].update(claude=[])),
        "a worker with a door that is not in doors": edited(shipped, lambda d: d["workers"].update(claude=["nosuchdoor"])),
        "a worker with a door that is not a string": edited(shipped, lambda d: d["workers"].update(claude=[["anthropic"]])),
        "a worker with a door twice": edited(shipped, lambda d: d["workers"].update(claude=["anthropic", "anthropic"])),
        "workers that are a list": edited(shipped, lambda d: d.update(workers=[])),
    }
