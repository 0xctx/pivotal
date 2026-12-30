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


def missing(api, dataset: str, err: Exception) -> bool:
    """Whether the dataset does not exist. Kaggle may answer 403 for one that is not there, so a 403 counts only when the
    account's own list, read with the same key, does not hold it either (kgpu.py has the same check)."""
    text = str(err).lower()
    if "404" in text or "not found" in text:
        return True
    if "403" not in text:
        return False
    try:
        mine = api.dataset_list(mine=True, search=dataset.split("/")[1]) or []
    except Exception:  # noqa: BLE001 - the key itself is refused: nothing is known
        return False
    return all(str(getattr(d, "ref", "")).lower() != dataset.lower() for d in mine)


def is_private(api, dataset: str) -> bool:
    """Whether a dataset that exists is private (kgpu.py has the same check: each file runs alone in its box)."""
    from kagglesdk.datasets.types.dataset_api_service import ApiGetDatasetRequest
    req = ApiGetDatasetRequest()
    req.owner_slug, req.dataset_slug = dataset.split("/")
    with api.build_kaggle_client() as k:
        return bool(k.datasets.dataset_api_client.get_dataset(req).is_private)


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
            result.write_text(json.dumps({"missing": missing(api, dataset, e), "error": str(e)[:300]}))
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
            if not missing(api, dataset, e):
                result.write_text(json.dumps({"error": str(e)[:300]}))
                return 0
            exists = False
        if exists and not is_private(api, dataset):  # a new version keeps the old visibility
            result.write_text(json.dumps({"error": f"the dataset {dataset} is public: make it private on Kaggle, or name "
                                                   "another in [store]"}))
            return 0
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
