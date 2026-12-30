"""Tells your phone that TODAY.md changed: it sends only the link, never the content (an ntfy topic is public by name)."""

import os
import sys
import urllib.request

repo, hook = os.environ.get("PIVOTAL_REPO", ""), os.environ.get("BRAIN_WEBHOOK", "")
if not hook.startswith("https://") or not repo:
    sys.exit("BRAIN_WEBHOOK must be an https address, such as https://ntfy.sh/<a long random topic>")
link = f"https://github.com/{repo}/blob/main/TODAY.md"
req = urllib.request.Request(hook, data=b"Your day is ready", method="POST", headers={"Click": link, "Title": "Today"})
urllib.request.urlopen(req, timeout=20).close()
print("sent the link")
