"""Runs inside the Kaggle box (not on the host): pushes the private serve kernel and its private secrets dataset.

  python3 /engine/kgpu.py up /x      reads /x/job.json, writes /x/result.json {"state": "up"|"queued"|"starting"|"error"}

The CLI is installed by hash at /tools. The box holds KAGGLE_API_TOKEN (or KAGGLE_USERNAME and KAGGLE_KEY),
NGROK_AUTHTOKEN and GPU_ENDPOINT_KEY, and nothing of GitHub. The kernel gets the last two only through the private
dataset. It polls the kernel and the keyed endpoint for at most job.json's wait seconds; "queued" past that is
reported, never waited out (Kaggle's queue held a v2 run for about 48 minutes).
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, "/tools")

SECRETS_SLUG = "pivotal-gpu-secrets"
POLL_S = 15


def notebook(source: str) -> str:
    return json.dumps({"cells": [{"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [],
                                  "source": source}], "metadata": {"kernelspec": {"name": "python3",
                                  "display_name": "Python 3", "language": "python"}}, "nbformat": 4, "nbformat_minor": 5})


def answers(url: str, key: str, model: str) -> bool:
    """True when the keyed endpoint serves this model; one still serving another model does not count."""
    req = urllib.request.Request(url.rstrip("/") + "/v1/models", headers={
        "Authorization": f"Bearer {key}", "ngrok-skip-browser-warning": "1", "User-Agent": "pivotal"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status == 200 and model in [x.get("id") for x in json.loads(r.read()).get("data", [])]
    except (OSError, ValueError, AttributeError):
        return False


def is_private(api, dataset: str) -> bool:
    """Whether a dataset that exists is private, from the pinned client's get_dataset (kaggle 2.2.6, kagglesdk
    ApiDataset.is_private)."""
    from kagglesdk.datasets.types.dataset_api_service import ApiGetDatasetRequest
    req = ApiGetDatasetRequest()
    req.owner_slug, req.dataset_slug = dataset.split("/")
    with api.build_kaggle_client() as k:
        return bool(k.datasets.dataset_api_client.get_dataset(req).is_private)


def missing(api, dataset: str, err: Exception) -> bool:
    """Whether the dataset does not exist. Kaggle may answer 403 for one that is not there, so a 403 counts only when the
    account's own list, read with the same key, does not hold it either (kstore.py has the same check)."""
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


def push_dataset(api, folder: Path, dataset: str) -> None:
    (folder / "dataset-metadata.json").write_text(json.dumps(
        {"title": SECRETS_SLUG, "id": dataset, "licenses": [{"name": "CC0-1.0"}]}))
    try:
        api.dataset_status(dataset)
        if not is_private(api, dataset):  # a new version keeps the old visibility: never put the secrets in a public one
            raise PermissionError(f"the dataset {dataset} is public: delete it on Kaggle, and the next run makes it "
                                  "private")
        api.dataset_create_version(str(folder), "pivotal gpu", quiet=True, convert_to_csv=False, dir_mode="skip")
    except Exception as e:  # noqa: BLE001
        if isinstance(e, PermissionError) or not missing(api, dataset, e):
            raise
        api.dataset_create_new(str(folder), public=False, quiet=True, convert_to_csv=False, dir_mode="skip")
    for _ in range(60):
        if str(json.loads(api.dataset_status(dataset, format="json")).get("status", "")).lower() == "ready":
            return
        time.sleep(10)
    raise RuntimeError("the secrets dataset was not ready within 10 minutes")


def up(api, job: dict, work: Path, env, clock=time.monotonic, sleep=time.sleep) -> dict:
    owner, slug = job["kernel"].split("/")
    key = env["GPU_ENDPOINT_KEY"]
    model = job["config"]["alias"]
    if answers(job["url"], key, model):
        return {"state": "up", "pushed": False}
    ds, kd = work / "ds", work / "kernel"
    ds.mkdir(parents=True, exist_ok=True)
    kd.mkdir(parents=True, exist_ok=True)
    try:
        (ds / "secrets.json").write_text(json.dumps({"endpoint_key": key, "ngrok_authtoken": env["NGROK_AUTHTOKEN"],
                                                     "domain": job["url"].split("://", 1)[1].rstrip("/")}))
        (ds / "config.json").write_text(json.dumps(job["config"]))
        push_dataset(api, ds, f"{owner}/{SECRETS_SLUG}")
    finally:
        (ds / "secrets.json").unlink(missing_ok=True)
    (kd / "serve.ipynb").write_text(notebook(job["source"]))
    # The shape v2 pushed and ran live (engine/modelsup.py:465, run 43279525237): GPU T4 x2, internet on, private.
    (kd / "kernel-metadata.json").write_text(json.dumps({
        "id": job["kernel"], "title": slug, "code_file": "serve.ipynb", "language": "python", "kernel_type": "notebook",
        "is_private": True, "enable_gpu": True, "enable_internet": True, "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [f"{owner}/{SECRETS_SLUG}"], "competition_sources": [], "kernel_sources": [],
        "model_sources": []}))
    api.kernels_push(str(kd))
    deadline, status = clock() + job["wait"], ""
    while clock() < deadline:
        status = str(getattr(api.kernels_status(job["kernel"]), "status", "")).lower()
        if any(w in status for w in ("error", "cancel", "complete")):
            return {"state": "error", "status": status[:60], "pushed": True}
        if answers(job["url"], key, model):
            return {"state": "up", "pushed": True}
        sleep(POLL_S)
    return {"state": "queued" if "queued" in status else "starting", "status": status[:60], "pushed": True}


def main(argv: list[str]) -> int:
    work = Path(argv[2])
    result = work / "result.json"
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi
        api = KaggleApi()
        api.authenticate()
        out = up(api, json.loads((work / "job.json").read_text()), work, os.environ)
    except Exception as e:  # noqa: BLE001 - reported to the host, which falls through to the next model
        out = {"state": "error", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    result.write_text(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
