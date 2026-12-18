"""Runs inside the Kaggle box (not on the host): pulls or pushes the store file with the official Kaggle CLI library.

  python3 /engine/kstore.py pull OWNER/SLUG /x      writes /x/pivotal-store.tar.gz, or /x/result.json {"missing": true}
  python3 /engine/kstore.py push OWNER/SLUG /x      publishes /x/pivotal-store.tar.gz as a new private version

The CLI is installed by hash at /tools; the key arrives as KAGGLE_API_TOKEN (or KAGGLE_USERNAME and KAGGLE_KEY).
Every outcome is written to /x/result.json; the host trusts nothing else this script prints.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/tools")

FILE = "pivotal-store.tar.gz"
READY_WAIT_S = 600


def missing(err: Exception) -> bool:
    text = str(err).lower()
    return "404" in text or "not found" in text


def main(argv: list[str]) -> int:
    cmd, dataset, folder = argv[1], argv[2], Path(argv[3])
    result = folder / "result.json"
    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    api.authenticate()
    if cmd == "pull":
        try:
            api.dataset_download_file(dataset, FILE, path=str(folder), force=True, quiet=True, unzip=True)
        except Exception as e:  # noqa: BLE001 - reported to the host, which decides
            result.write_text(json.dumps({"missing": missing(e), "error": str(e)[:300]}))
            return 0
        result.write_text(json.dumps({"ok": (folder / FILE).is_file()}))
        return 0
    if cmd == "push":
        slug = dataset.split("/")[1]
        # CC0-1.0 is the CLI's own default license; the dataset stays private.
        (folder / "dataset-metadata.json").write_text(json.dumps(
            {"title": f"pivotal store {slug}"[:50], "id": dataset, "licenses": [{"name": "CC0-1.0"}]}))
        try:
            api.dataset_status(dataset)
            exists = True
        except Exception as e:  # noqa: BLE001
            if not missing(e):
                result.write_text(json.dumps({"error": str(e)[:300]}))
                return 0
            exists = False
        if exists:
            api.dataset_create_version(str(folder), "pivotal run", quiet=True, convert_to_csv=False, dir_mode="skip",
                                       ignore_patterns=["result.json"])
        else:
            api.dataset_create_new(str(folder), public=False, quiet=True, convert_to_csv=False, dir_mode="skip",
                                   ignore_patterns=["result.json"])
        deadline = time.time() + READY_WAIT_S
        while time.time() < deadline:
            status = json.loads(api.dataset_status(dataset, format="json"))
            if str(status.get("status", "")).lower() == "ready":
                result.write_text(json.dumps({"ok": True, "version": status.get("current_version_number")}))
                return 0
            time.sleep(10)
        result.write_text(json.dumps({"error": "the new version was not ready within 10 minutes"}))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
