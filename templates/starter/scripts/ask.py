"""Asks $PIVOTAL_MODEL one question through the gate and prints the answer. Standard library only."""

import json
import os
import sys
import urllib.request

question = " ".join(sys.argv[1:]) or "Say hello."
body = {"model": os.environ["PIVOTAL_MODEL"], "messages": [{"role": "user", "content": question}]}
req = urllib.request.Request(f"{os.environ['PIVOTAL_GATE']}/v1/chat/completions", data=json.dumps(body).encode(),
                             headers={"content-type": "application/json"})
with urllib.request.urlopen(req, timeout=120) as r:
    print((json.loads(r.read())["choices"][0]["message"]["content"] or "").strip())
