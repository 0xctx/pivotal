"""piv kaggle setup and rotate: every kaggle and gh call goes to a fake, never to a service.

Both fakes log each call, so a test checks what was sent, where, and in what order, not only what came back.
The fake kaggle copies its upload folder into the log, which is how a test sees the dataset and its file modes.
"""

import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

import fakegh
import fakekaggle

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "gh-piv"))

from engine import modelsup  # noqa: E402  (the second package with its own Kaggle environment)
from piv import cli, init, serve  # noqa: E402
from piv.gh import Gh, PivError  # noqa: E402

USER = "ada"
REF = f"{USER}/pivotal-serve-secrets"
URL = "https://pivotal-serve.ngrok-free.app"
TOKEN = "2ngrok-TOKENvalue_1234567890"
REPO = "0xctx/piv-sandbox"
OTHER = "0xctx/piv-web"
KGAT = "KGAT_" + "0123456789abcdef0123456789abcdef"  # a kaggle API token: kaggle honours it only as KAGGLE_API_TOKEN
ACCOUNT_KEY = "kaggle-account-key-fedcba9876543210"  # an account's own key: --account sets it on the repo, never prints it
KEY_SHAPE = re.compile(r"[A-Za-z0-9_-]{43,}")
MISSING = fakegh.fail("kaggle: 404 Not Found: no such dataset\n")
# kaggle 2.2.4 answers 403 for a dataset that does not exist (measured live), so setup asks the account's own listing.
FORBIDDEN_STATUS = fakegh.fail("403 Client Error: Forbidden for url: https://www.kaggle.com/api/v1/datasets/status\n")
LISTING = "ref,title,size\n"
LISTED = LISTING + f"{REF},pivotal-serve-secrets,1\n"
NOT_LISTED = LISTING + "aa0008/other,other,1\n"


def topic_repos(*names: str) -> str:
    return json.dumps([{"nameWithOwner": name} for name in names])


class KaggleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.gh = fakegh.FakeGh(self.root / "bin")
        self.kaggle = fakekaggle.FakeKaggle(self.root / "kbin")
        self.out = io.StringIO()
        self.err = io.StringIO()
        # Your GitHub login, read before any write: the owner of REPO and OTHER, so both are yours unless a test says otherwise.
        self.gh.route("api user", fakegh.ok(json.dumps({"login": "0xctx"})))
        # Every repo is unmarked (the default account) unless a test marks it: a 404 is an unset variable.
        self.gh.route(f"actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}", fakegh.not_found())

    def tearDown(self):
        self._tmp.cleanup()

    def env(self, **overrides: str | None) -> dict[str, str]:
        """The variables piv kaggle reads, plus both fakes. A value of None removes the variable."""
        env = {
            **self.gh.env(),
            **self.kaggle.env(),
            "KAGGLE_USERNAME": USER,
            "NGROK_AUTHTOKEN": TOKEN,
            "PIVOTAL_KAGGLE_URL": URL,
        }
        for name, value in overrides.items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        return env

    def piv(self, *args: str, env: dict[str, str] | None = None) -> int:
        return cli.main(["kaggle", *args], self.env() if env is None else env, self.out, self.err)

    def output(self) -> str:
        return self.out.getvalue() + self.err.getvalue()

    def kinds(self, fake: fakegh.FakeGh) -> list[str]:
        """Each call as its first two words, in order: `secret set`, `datasets create` and so on."""
        return [" ".join(call["args"][:2]) for call in fake.calls()]

    def assert_no_kernel_call(self) -> None:
        """Setup and rotate never push a kernel or start a session."""
        for call in self.kaggle.calls():
            self.assertNotIn("kernels", call["args"], "piv kaggle must not touch a kernel")

    def secret_sets(self) -> dict[str, list[tuple[str, str]]]:
        """Every `gh secret set` as {repo: [(name, value sent on stdin)]}. A value must never be an argument."""
        sets: dict[str, list[tuple[str, str]]] = {}
        for call in self.gh.calls():
            if call["args"][:2] != ["secret", "set"]:
                continue
            for arg in call["args"]:
                self.assertFalse(arg.startswith("--body") or arg == "-b", f"{call['args']} passes a value as a flag")
            repo = call["args"][call["args"].index("--repo") + 1]
            sets.setdefault(repo, []).append((call["args"][2], call["stdin"]))
        return sets

    def uploaded(self, command: str, nth: int = -1) -> dict:
        """The folder kaggle was given for `datasets <command>`, as the fake saw it at the call."""
        calls = [call for call in self.kaggle.calls() if call["args"][:2] == ["datasets", command]]
        self.assertTrue(calls, f"no datasets {command} call")
        folder = calls[nth].get("folder")
        self.assertIsNotNone(folder, f"datasets {command} was given no folder")
        return folder

    def serve_file(self, folder: dict) -> dict:
        return json.loads(folder["files"][serve.SERVE_FILE]["content"])

    def routes_for(self, *, exists: bool, repos: str = "[]") -> None:
        """Answers for a clean run: the dataset's status, the topic's repos, and every write succeeding."""
        self.kaggle.route("datasets status", fakegh.ok("ready\n") if exists else MISSING)
        self.kaggle.route("datasets create", fakegh.ok())
        self.kaggle.route("datasets version", fakegh.ok())
        self.gh.route("repo list", fakegh.ok(repos))
        self.gh.route("secret list", fakegh.ok())
        self.gh.route("secret set", fakegh.ok())


class SetupTest(KaggleTest):
    def test_setup_creates_a_private_dataset_and_sets_the_endpoint_secrets(self):
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", REPO), 0, self.err.getvalue())

        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets create"])
        marker = f"api repos/{REPO}/actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}"
        self.assertEqual(self.kinds(self.gh), ["secret list", marker, "api user", "secret set", "secret set"])  # the marker and your login are read before the first write
        create = self.kaggle.calls()[1]["args"]
        self.assertEqual(create[:2], ["datasets", "create"])
        self.assertIn("-q", create)
        self.assertNotIn("-u", create, "the dataset must be private")
        self.assertNotIn("--public", create)
        self.assertEqual(self.kaggle.calls()[0]["args"], ["datasets", "status", REF])
        self.assertEqual(self.gh.calls()[0]["args"], ["secret", "list", "--repo", REPO])

        folder = self.uploaded("create")
        metadata = json.loads(folder["files"]["dataset-metadata.json"]["content"])
        self.assertEqual(metadata["id"], REF)
        serve_file = self.serve_file(folder)
        self.assertEqual(serve_file["endpoint_url"], URL)
        self.assertEqual(serve_file["ngrok_authtoken"], TOKEN)
        key = serve_file["endpoint_key"]
        self.assertRegex(key, KEY_SHAPE)
        for name, file in folder["files"].items():
            self.assertEqual(file["mode"], "0o600", f"{name} must be 0600 from the start")

        sets = self.secret_sets()
        self.assertEqual(sets, {REPO: [(serve.URL_SECRET, URL), (serve.KEY_SECRET, key)]})

    def test_privacy_is_not_claimed_because_no_kaggle_read_confirms_it(self):
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", REPO), 0)
        text = self.out.getvalue()
        self.assertIn("created without --public; confirm it shows as private in Kaggle before you rely on it", text)
        self.assertNotIn("created, private", text)
        self.assertIn("next: confirm", text)
        # The only reads the real kaggle offers for a dataset are status, files and list: none reports privacy.
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets create"])

    def test_the_key_and_the_ngrok_token_never_reach_the_output_or_an_argument(self):
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", REPO), 0)
        key = self.serve_file(self.uploaded("create"))["endpoint_key"]

        self.assertNotIn(key, self.output())
        self.assertNotIn(TOKEN, self.output())
        self.assertIn(serve.KEY_SECRET, self.output(), "a line names the key")
        for call in self.gh.calls() + self.kaggle.calls():
            self.assertNotIn(key, " ".join(call["args"]))
            self.assertNotIn(TOKEN, " ".join(call["args"]))
        # The ngrok token goes to the dataset only; no repo secret or gh call carries it.
        self.assertNotIn(TOKEN, json.dumps(self.gh.calls()))

    def test_the_upload_folder_is_removed_afterwards(self):
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", REPO), 0)
        self.assertFalse(os.path.exists(self.uploaded("create")["path"]))

    def test_setup_never_pushes_a_kernel_or_reads_a_credential_file(self):
        self.routes_for(exists=False)
        self.piv("setup", REPO)
        self.assert_no_kernel_call()

    def test_an_existing_dataset_is_refused_before_any_write(self):
        self.routes_for(exists=True)
        self.assertEqual(self.piv("setup", REPO), 2)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])
        self.assertEqual(self.kinds(self.gh), [])
        self.assertIn("piv kaggle rotate", self.err.getvalue())

    def test_a_status_failure_other_than_not_found_is_raised_and_nothing_is_written(self):
        self.kaggle.route("datasets status", fakegh.fail("kaggle: 401 Unauthorized\n"))
        self.gh.route("secret set", fakegh.ok())
        self.assertEqual(self.piv("setup", REPO), 1)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])
        self.assertEqual(self.kinds(self.gh), [])

    def test_a_failed_dataset_create_shows_no_kaggle_detail_and_a_rerun_recovers(self):
        self.kaggle.route("datasets status", MISSING)
        self.kaggle.route(
            "datasets create", fakegh.fail("kaggle: boom, the upload failed\n"), fakegh.ok()
        )
        self.gh.route("secret list", fakegh.ok())
        self.gh.route("secret set", fakegh.ok())
        self.assertEqual(self.piv("setup", REPO), 1)
        self.assertIn("kaggle datasets create failed (exit 1)", self.err.getvalue())
        self.assertNotIn("boom", self.err.getvalue())
        self.assertIn("run piv kaggle setup again", self.err.getvalue())
        first = self.secret_sets()[REPO][1][1]

        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertEqual(self.piv("setup", REPO), 0, self.err.getvalue())
        key = self.serve_file(self.uploaded("create"))["endpoint_key"]
        self.assertNotEqual(key, first, "the re-run makes a new key")
        self.assertEqual(self.secret_sets()[REPO][-1], (serve.KEY_SECRET, key), "the secrets match the dataset")

    def test_a_failed_first_secret_creates_no_dataset_and_a_rerun_recovers(self):
        self.kaggle.route("datasets status", MISSING)
        self.kaggle.route("datasets create", fakegh.ok())
        self.gh.route("secret list", fakegh.ok())
        self.gh.route(f"PIVOTAL_KAGGLE_URL --repo {REPO}", fakegh.fail("gh: HTTP 500\n"), fakegh.ok())
        self.gh.route("secret set", fakegh.ok())
        self.assertEqual(self.piv("setup", REPO, OTHER), 1)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"], "the dataset comes last")
        self.assertEqual([name for name, _ in self.secret_sets()[REPO]], [serve.URL_SECRET])
        self.assertNotIn(OTHER, self.secret_sets())
        self.assertIn("run piv kaggle setup again", self.err.getvalue())

        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertEqual(self.piv("setup", REPO, OTHER), 0, self.err.getvalue())
        self.assertEqual(self.kinds(self.kaggle)[-1], "datasets create")
        key = self.serve_file(self.uploaded("create"))["endpoint_key"]
        for repo in (REPO, OTHER):
            self.assertEqual(self.secret_sets()[repo][-1], (serve.KEY_SECRET, key))

    def test_a_failed_later_secret_creates_no_dataset(self):
        self.kaggle.route("datasets status", MISSING)
        self.kaggle.route("datasets create", fakegh.ok())
        self.gh.route("secret list", fakegh.ok())
        self.gh.route(f"PIVOTAL_KAGGLE_KEY --repo {OTHER}", fakegh.fail("gh: HTTP 500\n"))
        self.gh.route("secret set", fakegh.ok())
        self.assertEqual(self.piv("setup", REPO, OTHER), 1)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])
        self.assertEqual(len(self.secret_sets()[REPO]), 2)
        self.assertIn(f"{OTHER} did not get", self.err.getvalue())

    def test_an_unreachable_repo_is_found_before_the_first_write(self):
        self.routes_for(exists=False)
        self.gh.routes.insert(0, {"match": f"secret list --repo {OTHER}", "answers": [fakegh.fail("gh: HTTP 404\n")]})
        self.gh._save()
        self.assertEqual(self.piv("setup", REPO, OTHER), 1)
        self.assertEqual(self.kinds(self.gh), ["secret list", "secret list"])
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])
        self.assertIn(OTHER, self.err.getvalue())

    def test_with_no_repo_named_it_sets_the_secrets_on_every_repo_with_the_pivotal_topic(self):
        self.routes_for(exists=False, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("setup"), 0)
        markers = [f"api repos/{repo}/actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}" for repo in (REPO, OTHER)]
        self.assertEqual(self.kinds(self.gh), ["repo list", "secret list", "secret list", *markers, "api user"] + ["secret set"] * 4)
        repo_list = self.gh.calls()[0]["args"]
        self.assertEqual(repo_list[:4], ["repo", "list", "--topic", init.TOPIC])
        self.assertEqual(set(self.secret_sets()), {REPO, OTHER})

    def test_an_owner_lists_that_owners_repos(self):
        self.routes_for(exists=False, repos=topic_repos(OTHER))
        self.assertEqual(self.piv("setup", "--owner", "0xctx"), 0, self.err.getvalue())
        self.assertEqual(self.gh.calls()[0]["args"][:5], ["repo", "list", "0xctx", "--topic", init.TOPIC])

    def test_with_no_repo_to_set_it_creates_the_dataset_and_says_so(self):
        self.routes_for(exists=False, repos="[]")
        self.assertEqual(self.piv("setup"), 0)
        self.assertEqual(self.kinds(self.gh), ["repo list", "api user"])
        self.assertIn("no repo secrets set", self.out.getvalue())
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets create"])


class ForbiddenStatusSetupTest(KaggleTest):
    """Setup with a 403 on the status read: the account's own listing decides between an existing dataset and an absent one."""

    def forbidden(self, listing: dict) -> None:
        """The status read answers 403 and the listing answers ``listing``; the other routes of routes_for stay behind."""
        self.kaggle.route("datasets status", FORBIDDEN_STATUS, first=True)
        self.kaggle.route("datasets list", listing, first=True)

    def test_a_403_with_the_dataset_listed_means_it_exists_and_nothing_is_written(self):
        self.routes_for(exists=False)
        self.forbidden(fakegh.ok(LISTED))
        self.assertEqual(self.piv("setup", REPO), 2)
        self.assertIn("already exists", self.err.getvalue())
        self.assertIn("piv kaggle rotate", self.err.getvalue())
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets list"])
        self.assertEqual(self.secret_sets(), {}, "no secret is set")
        self.assertEqual(self.kinds(self.gh), [])

    def test_a_403_with_the_dataset_not_listed_is_absent_and_setup_proceeds(self):
        self.routes_for(exists=False)
        self.forbidden(fakegh.ok(NOT_LISTED))
        self.assertEqual(self.piv("setup", REPO), 0, self.err.getvalue())
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets list", "datasets create"])
        key = self.serve_file(self.uploaded("create"))["endpoint_key"]
        self.assertEqual(self.secret_sets(), {REPO: [(serve.URL_SECRET, URL), (serve.KEY_SECRET, key)]})

    def test_a_403_whose_listing_fails_is_an_error_and_nothing_is_written(self):
        self.routes_for(exists=False)
        self.forbidden(fakegh.fail("kaggle: 500 Server Error\n"))
        self.assertEqual(self.piv("setup", REPO), 1)
        self.assertIn("kaggle datasets list failed (exit 1)", self.err.getvalue())
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets list"], "no dataset is created")
        self.assertEqual(self.secret_sets(), {})
        self.assertEqual(self.kinds(self.gh), [])

    def test_a_kgat_key_reaches_kaggle_as_its_api_token_on_every_call_and_never_gh(self):
        self.routes_for(exists=False)
        self.forbidden(fakegh.ok(NOT_LISTED))
        self.assertEqual(self.piv("setup", REPO, env=self.env(KAGGLE_KEY=KGAT)), 0, self.err.getvalue())
        kaggle_calls = list(zip(self.kaggle.calls(), self.kaggle.environments()))
        self.assertEqual([" ".join(call["args"][:2]) for call, _ in kaggle_calls],
                         ["datasets status", "datasets list", "datasets create"])
        for call, environment in kaggle_calls:
            self.assertEqual(environment.get("KAGGLE_API_TOKEN"), KGAT, f"{call['args'][:2]} must carry the API token")
        for environment in self.gh.environments():
            self.assertNotIn("KAGGLE_API_TOKEN", environment, "gh never gets the Kaggle API token")
            self.assertNotIn(KGAT, json.dumps(environment))


class RefusalTest(KaggleTest):
    def test_bad_input_is_refused_before_any_gh_or_kaggle_call(self):
        cases = {
            "no KAGGLE_USERNAME": (self.env(KAGGLE_USERNAME=None), ["setup", REPO]),
            "a KAGGLE_USERNAME with a space": (self.env(KAGGLE_USERNAME="a da"), ["setup", REPO]),
            "no PIVOTAL_KAGGLE_URL": (self.env(PIVOTAL_KAGGLE_URL=None), ["setup", REPO]),
            "a plain http URL": (self.env(PIVOTAL_KAGGLE_URL="http://pivotal-serve.ngrok-free.app"), ["setup", REPO]),
            "a URL with a path": (self.env(PIVOTAL_KAGGLE_URL=URL + "/v1/models"), ["setup", REPO]),
            "a URL with a newline": (self.env(PIVOTAL_KAGGLE_URL=URL + "\nx"), ["setup", REPO]),
            "no NGROK_AUTHTOKEN": (self.env(NGROK_AUTHTOKEN=None), ["setup", REPO]),
            "an ngrok token with a space": (self.env(NGROK_AUTHTOKEN="tok en-SECRETVALUE"), ["setup", REPO]),
            "a short ngrok token": (self.env(NGROK_AUTHTOKEN="SECRETVALUE"), ["rotate", "--only", REPO]),
            "rotate with a named repo and no --only": (self.env(), ["rotate", REPO]),
            "--only with no repo": (self.env(), ["rotate", "--only"]),
            "an owner that is not a name": (self.env(), ["rotate", "--owner", "a b"]),
            "setup with a repo and an owner": (self.env(), ["setup", REPO, "--owner", "0xctx"]),
            "a repo that is not owner/name": (self.env(), ["setup", "nope"]),
            "a repo with a traversal": (self.env(), ["rotate", "a/../b"]),
        }
        for label, (env, args) in cases.items():
            with self.subTest(label):
                self.out, self.err = io.StringIO(), io.StringIO()
                self.assertEqual(self.piv(*args, env=env), 2, self.err.getvalue())
                self.assertEqual(self.gh.calls(), [])
                self.assertEqual(self.kaggle.calls(), [])
                self.assertNotIn("SECRETVALUE", self.err.getvalue())

    def test_no_subcommand_is_a_usage_error(self):
        self.assertEqual(cli.main(["kaggle"], self.env(), self.out, self.err), 2)
        self.assertEqual(self.gh.calls(), [])
        self.assertEqual(self.kaggle.calls(), [])


class RotateTest(KaggleTest):
    def test_rotate_replaces_the_key_in_the_dataset_and_in_every_repo(self):
        self.routes_for(exists=True, repos=topic_repos(REPO))
        self.assertEqual(self.piv("rotate", "--only", REPO), 0, self.err.getvalue())
        self.assertEqual(self.piv("rotate", "--only", REPO), 0, self.err.getvalue())

        first = self.serve_file(self.uploaded("version", nth=0))["endpoint_key"]
        second = self.serve_file(self.uploaded("version", nth=1))["endpoint_key"]
        self.assertNotEqual(first, second, "each rotation makes a new key")
        self.assertRegex(second, KEY_SHAPE)

        version = self.kaggle.calls()[1]["args"]
        self.assertIn("-d", version, "the old versions are deleted, so the old key leaves Kaggle")
        self.assertIn("-q", version)
        self.assertNotIn("-u", version)
        self.assertNotIn("--public", version)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets version"] * 2)
        self.assertEqual(self.serve_file(self.uploaded("version"))["ngrok_authtoken"], TOKEN)

        sets = self.secret_sets()[REPO]
        self.assertEqual(sets, [(serve.URL_SECRET, URL), (serve.KEY_SECRET, first),
                                (serve.URL_SECRET, URL), (serve.KEY_SECRET, second)])
        self.assertNotIn(second, self.output())
        self.assertNotIn(first, self.output())
        self.assertIn("confirm it shows as private in Kaggle", self.out.getvalue())

    def test_rotate_refuses_a_missing_dataset_before_any_write(self):
        self.routes_for(exists=False)
        self.assertEqual(self.piv("rotate"), 2)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])
        self.assertEqual(self.kinds(self.gh), [])
        self.assertIn("piv kaggle setup", self.err.getvalue())

    def test_an_unreachable_repo_is_found_before_the_dataset_is_rewritten(self):
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        self.gh.routes.insert(0, {"match": f"secret list --repo {OTHER}", "answers": [fakegh.fail("gh: HTTP 404\n")]})
        self.gh._save()
        self.assertEqual(self.piv("rotate"), 1)
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"], "no version was written")
        self.assertNotIn("secret set", self.kinds(self.gh))
        self.assertIn(OTHER, self.err.getvalue())

    def test_a_failed_new_version_leaves_the_repos_on_their_key(self):
        self.kaggle.route("datasets status", fakegh.ok("ready\n"))
        self.kaggle.route("datasets version", fakegh.fail("kaggle: upload refused\n"))
        self.gh.route("repo list", fakegh.ok(topic_repos(REPO)))
        self.gh.route("secret list", fakegh.ok())
        self.gh.route("secret set", fakegh.ok())
        self.assertEqual(self.piv("rotate"), 1)
        self.assertNotIn("secret set", self.kinds(self.gh))
        self.assertIn("kaggle datasets version failed (exit 1)", self.err.getvalue())

    def test_the_summary_names_the_updated_the_failed_and_the_repos_left_on_the_old_key(self):
        third = "0xctx/piv-api"
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER, third))
        self.gh.routes.insert(0, {"match": f"PIVOTAL_KAGGLE_URL --repo {OTHER}", "answers": [fakegh.fail("gh: HTTP 403\n")]})
        self.gh._save()
        self.assertEqual(self.piv("rotate", "--only", REPO, OTHER), 1)
        out = self.out.getvalue()
        self.assertIn(f"{REPO}: secrets {serve.URL_SECRET} and {serve.KEY_SECRET} set", out)
        self.assertIn(f"dataset has the new key; these repos still hold the OLD key: {OTHER}", out)
        self.assertNotIn(f"OLD key: {REPO}", out)
        self.assertNotIn(third, out, "a repo that was not named is not listed: the listing is not read for named repos")
        self.assertIn("rotate again", self.err.getvalue())

    def test_a_subset_names_only_the_repo_it_set_and_says_the_others_were_not_changed(self):
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("rotate", "--only", REPO), 0, self.err.getvalue())
        self.assertNotIn(OTHER, self.output(), "the other topic repo is not read, so it is not named")
        self.assertNotIn("OLD key", self.out.getvalue())
        self.assertIn("repos not named were not changed: each keeps the key it holds", self.out.getvalue())
        self.assertIn("dataset and all 1 repo(s) named hold the new key", self.out.getvalue())

    def test_a_full_rotation_says_every_known_repo_holds_the_new_key(self):
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("rotate"), 0, self.err.getvalue())
        self.assertNotIn("OLD key", self.out.getvalue())
        self.assertIn("all 2 repo(s)", self.out.getvalue())

    def test_the_default_listing_says_it_covers_only_the_signed_in_user_and_an_owner_widens_it(self):
        self.routes_for(exists=True, repos=topic_repos(REPO))
        self.assertEqual(self.piv("rotate"), 0)
        self.assertIn("only the repos of the signed-in GitHub user", self.out.getvalue())
        self.assertIn("--owner", self.out.getvalue())

        self.out = io.StringIO()
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--owner", "acme"), 0, self.err.getvalue())
        self.assertNotIn("only the repos of the signed-in", self.out.getvalue())
        lists = [c["args"] for c in self.gh.calls() if c["args"][:2] == ["repo", "list"]]
        self.assertEqual([a[2] for a in lists[-2:]], ["0xctx", "acme"])

    def test_rotate_needs_the_ngrok_token_and_the_url_every_time(self):
        for name in ("NGROK_AUTHTOKEN", "PIVOTAL_KAGGLE_URL"):
            with self.subTest(name):
                self.assertEqual(self.piv("rotate", env=self.env(**{name: None})), 2)
        self.assertEqual(self.kaggle.calls(), [])


class OwnerRuleTest(KaggleTest):
    """The endpoint pair (PIVOTAL_KAGGLE_URL, PIVOTAL_KAGGLE_KEY) goes only on a repo you own, or an owner you name with --mine,
    unless --allow-shared-kaggle: Kaggle's terms are personal, non-commercial use. Your login is read before any write."""

    def someone_else(self) -> None:
        self.gh.route("api user", fakegh.ok(json.dumps({"login": "someone"})), first=True, exact=True)

    def skip_line(self, repo: str, owner: str) -> str:
        return (f'{repo}: secrets {serve.URL_SECRET} and {serve.KEY_SECRET}: not set, {owner} is not you (Kaggle\'s terms are '
                'personal, non-commercial use: "commercial apps and client repos use API keys, not Kaggle"; '
                "pass --allow-shared-kaggle to set them anyway)")

    def pair_on(self, repo: str) -> list[str]:
        return [name for name, _ in self.secret_sets().get(repo, []) if name in (serve.URL_SECRET, serve.KEY_SECRET)]

    def test_setup_sets_the_pair_only_on_a_repo_you_own(self):  # mutant: the pair is written on every target, whoever owns it
        self.routes_for(exists=False)
        self.someone_else()
        self.assertEqual(self.piv("setup", REPO), 0, self.err.getvalue())
        self.assertEqual(self.pair_on(REPO), [], "the pair went on a repo you do not own")
        self.assertIn(self.skip_line(REPO, "0xctx"), self.out.getvalue().splitlines())
        self.assertIn("no repo holds the endpoint pair yet", self.output())
        self.assertEqual(self.kinds(self.kaggle), ["datasets status", "datasets create"], "the dataset is still created")

    def test_mine_names_the_owner_whose_repos_get_the_pair(self):  # mutant: --mine is read but never compared
        self.routes_for(exists=False)
        self.someone_else()
        self.assertEqual(self.piv("setup", REPO, "--mine", "0XCTX"), 0, self.err.getvalue())  # compared without case
        self.assertEqual(self.pair_on(REPO), [serve.URL_SECRET, serve.KEY_SECRET])
        self.assertNotIn("is not you", self.output())

    def test_allow_shared_kaggle_sets_the_pair_on_a_repo_you_do_not_own(self):  # mutant: the flag is ignored
        self.routes_for(exists=False)
        self.someone_else()
        self.assertEqual(self.piv("setup", REPO, "--allow-shared-kaggle"), 0, self.err.getvalue())
        self.assertEqual(self.pair_on(REPO), [serve.URL_SECRET, serve.KEY_SECRET])

    def test_a_failed_login_read_writes_nothing_on_setup(self):  # mutant: the login is read after the writes, or not at all
        self.routes_for(exists=False)
        self.gh.route("api user", fakegh.fail("gh: Server Error (HTTP 500)\n"), first=True, exact=True)
        self.assertEqual(self.piv("setup", REPO), 1, self.err.getvalue())
        self.assertEqual([c for c in self.gh.calls() if c["args"][:2] == ["secret", "set"]], [])
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"], "no dataset was created after a failed login read")

    def test_a_missing_login_refuses_setup_before_any_write(self):  # mutant: a missing login is read as yours
        self.routes_for(exists=False)
        self.gh.route("api user", fakegh.ok('{"login": 7}'), first=True, exact=True)
        self.assertEqual(self.piv("setup", REPO), 1, self.err.getvalue())
        self.assertIn("gh api user gave no login", self.err.getvalue())
        self.assertEqual(self.secret_sets(), {})
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])

    def test_a_failed_login_read_writes_nothing_on_rotate(self):  # mutant: the new version is written before the login is read
        self.routes_for(exists=True, repos=topic_repos(REPO))
        self.gh.route("api user", fakegh.fail("gh: Server Error (HTTP 500)\n"), first=True, exact=True)
        self.assertEqual(self.piv("rotate"), 1, self.err.getvalue())
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"], "the dataset was rewritten after a failed login read")
        self.assertEqual(self.secret_sets(), {})

    def test_rotate_leaves_the_pair_off_a_repo_you_do_not_own_and_names_it_as_still_on_the_old_key(self):  # mutant: rotate writes every target
        self.routes_for(exists=True, repos=topic_repos(REPO))
        self.someone_else()
        self.assertEqual(self.piv("rotate"), 0, self.err.getvalue())
        self.assertEqual(self.pair_on(REPO), [])
        self.assertIn(self.skip_line(REPO, "0xctx"), self.out.getvalue().splitlines())
        self.assertIn(f"these repos still hold the OLD key: {REPO}", self.output())
        self.assertIn("datasets version", self.kinds(self.kaggle))

    def test_rotate_with_a_named_repo_you_do_not_own_names_it_as_still_on_the_old_key(self):  # mutant: a skipped named repo is counted as done, exit 0
        self.routes_for(exists=True, repos=topic_repos(OTHER))
        self.someone_else()
        self.assertEqual(self.piv("rotate", "--only", REPO), 1, self.out.getvalue() + self.err.getvalue())
        self.assertEqual(self.pair_on(REPO), [])
        self.assertIn(f"these repos still hold the OLD key: {REPO}", self.output())
        self.assertIn(f"1 named repo(s) still hold the OLD key: {REPO}. Fix them and rotate again", self.err.getvalue())
        self.assertNotIn("all 0 repo(s)", self.output())

    def test_rotate_with_allow_shared_kaggle_sets_the_pair_on_a_repo_you_do_not_own(self):  # mutant: rotate ignores the flag
        self.routes_for(exists=True, repos=topic_repos(REPO))
        self.someone_else()
        self.assertEqual(self.piv("rotate", "--allow-shared-kaggle"), 0, self.err.getvalue())
        self.assertEqual(self.pair_on(REPO), [serve.URL_SECRET, serve.KEY_SECRET])

    def test_a_mine_that_is_not_an_owner_name_is_refused_before_any_call(self):  # mutant: --mine is not validated
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", REPO, "--mine", "bad owner"), 2, self.err.getvalue())
        self.assertIn("--mine must be a GitHub owner name", self.err.getvalue())
        self.assertEqual(self.gh.calls(), [], "a refused --mine makes no gh call")
        self.assertEqual(self.kaggle.calls(), [], "a refused --mine makes no kaggle call")


class ReadOnlyHelpersTest(KaggleTest):
    def test_the_repo_list_is_one_read(self):
        self.gh.route("repo list", fakegh.ok(topic_repos(REPO)))
        gh = Gh(str(self.gh.path), self.env())
        self.assertEqual(serve.managed_repos(gh), [REPO])
        self.assertEqual(self.kinds(self.gh), ["repo list"])

    def test_the_reachability_check_only_lists_secrets(self):
        self.gh.route("secret list", fakegh.ok())
        gh = Gh(str(self.gh.path), self.env())
        serve._reachable(gh, [REPO, OTHER])
        self.assertEqual(self.kinds(self.gh), ["secret list", "secret list"])

    def test_the_dataset_check_is_one_read(self):
        self.kaggle.route("datasets status", MISSING)
        kaggle = serve.Kaggle(str(self.kaggle.path), self.env())
        self.assertFalse(serve.dataset_exists(kaggle, REF))
        self.assertEqual(self.kinds(self.kaggle), ["datasets status"])

    def test_a_404_not_found_is_absent_and_every_other_status_message_raises(self):
        kaggle = serve.Kaggle(str(self.kaggle.path), self.env())
        for message in ("kaggle: 404\n", "kaggle: Not Found\n", "kaggle: 500 Server Error\n",
                        "kaggle: 401 Unauthorized\n", "kaggle: connection reset\n", "\n"):
            with self.subTest(message):
                self.kaggle.routes.clear()
                self.kaggle.route("datasets status", fakegh.fail(message))
                self.kaggle._save()
                with self.assertRaises(PivError):
                    serve.dataset_exists(kaggle, REF)
        self.kaggle.routes.clear()
        self.kaggle.route("datasets status", fakegh.fail("404 Client Error: Not Found for url: https://x\n"))
        self.kaggle._save()
        self.assertFalse(serve.dataset_exists(kaggle, REF))

    def test_a_403_is_absent_only_when_the_accounts_own_listing_lacks_the_dataset(self):
        # Measured live: kaggle 2.2.4 answers 403 Forbidden, not 404, for a dataset that does not exist.
        kaggle = serve.Kaggle(str(self.kaggle.path), self.env())
        forbidden = fakegh.fail("403 Client Error: Forbidden for url: https://x\n")
        header = "ref,title,size\n"
        cases = (
            (header + "aa0008/other,other,1\n", False),
            (header + f"{REF},pivotal-serve-secrets,1\n", True),
            (header + f"x{REF},x,1\n", False),
        )
        for listing, exists in cases:
            with self.subTest(listing):
                self.kaggle.routes.clear()
                self.kaggle.route("datasets status", forbidden)
                self.kaggle.route("datasets list", fakegh.ok(listing))
                self.kaggle._save()
                self.assertIs(serve.dataset_exists(kaggle, REF), exists)
        self.kaggle.routes.clear()
        self.kaggle.route("datasets status", forbidden)
        self.kaggle.route("datasets list", fakegh.fail("kaggle: 500 Server Error\n"))
        self.kaggle._save()
        with self.assertRaises(PivError):
            serve.dataset_exists(kaggle, REF)

    def test_a_non_403_failure_that_says_forbidden_is_raised_even_with_an_empty_listing(self):
        # The anchor is the status 403, not the word: a 401 Forbidden is not the answer for a missing dataset, so no
        # listing is read to decide it, and an empty listing must not make it absent.
        kaggle = serve.Kaggle(str(self.kaggle.path), self.env())
        for message in ("kaggle: 401 Forbidden\n", "kaggle: 500 Forbidden\n", "kaggle: Forbidden\n"):
            with self.subTest(message):
                self.kaggle.routes.clear()
                self.kaggle.route("datasets status", fakegh.fail(message))
                self.kaggle.route("datasets list", fakegh.ok(""))
                self.kaggle._save()
                with self.assertRaises(PivError):
                    serve.dataset_exists(kaggle, REF)

    def test_a_repo_list_with_a_bad_name_is_refused(self):
        self.gh.route("repo list", fakegh.ok(topic_repos("bad name")))
        gh = Gh(str(self.gh.path), self.env())
        with self.assertRaises(PivError):
            serve.managed_repos(gh)

    def test_a_full_repo_list_is_refused_and_one_short_of_it_is_taken(self):
        limit = serve.REPO_LIMIT
        gh = Gh(str(self.gh.path), self.env())
        self.gh.route("repo list", fakegh.ok(topic_repos(*[f"o/r{n}" for n in range(limit)])))
        with self.assertRaises(PivError):
            serve.managed_repos(gh)
        self.gh.routes.clear()
        self.gh.route("repo list", fakegh.ok(topic_repos(*[f"o/r{n}" for n in range(limit - 1)])))
        self.gh._save()
        self.assertEqual(len(serve.managed_repos(gh)), limit - 1)


class FakeKaggleTest(KaggleTest):
    def test_the_fake_refuses_a_dir_mode_the_real_kaggle_lacks(self):
        import subprocess
        self.kaggle.route("datasets create", fakegh.ok())
        for mode, code in (("skip", 0), ("zip", 0), ("tar", 0), ("gzip", 2)):
            for flag in ("-r", "--dir-mode"):
                with self.subTest(mode=mode, flag=flag):
                    done = subprocess.run([str(self.kaggle.path), "datasets", "create", flag, mode],
                                          capture_output=True, check=False)
                    self.assertEqual(done.returncode, code, done.stderr)


class RepoFlagTest(KaggleTest):
    """--repo OWNER/NAME names one repo: the run writes to that repo and reads no other repo's listing."""

    def test_repo_flag_sets_the_secrets_on_exactly_that_repo_and_lists_no_other(self):  # mutant: --repo expands to the owner's topic repos
        self.routes_for(exists=False, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("setup", "--repo", REPO), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {REPO})
        self.assertNotIn("repo list", self.kinds(self.gh), "a run for one repo reads no topic listing")

    def test_repo_flag_names_the_repo_when_the_listing_would_be_empty(self):  # mutant: the flag is parsed and dropped
        self.routes_for(exists=False, repos="[]")
        self.assertEqual(self.piv("setup", "--repo", REPO), 0, self.err.getvalue())
        self.assertEqual([name for name, _ in self.secret_sets()[REPO]], [serve.URL_SECRET, serve.KEY_SECRET])

    def test_repo_flag_with_owner_refuses_before_any_call(self):  # mutant: the flags are accepted together
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", "--repo", REPO, "--owner", "0xctx"), 2, self.err.getvalue())
        self.assertEqual(self.gh.calls(), [])
        self.assertEqual(self.kaggle.calls(), [])

    def test_repo_flag_that_is_not_owner_name_refuses_before_any_call(self):  # mutant: the flag's value is not checked
        self.routes_for(exists=False)
        self.assertEqual(self.piv("setup", "--repo", "nope"), 2, self.err.getvalue())
        self.assertEqual(self.gh.calls(), [])
        self.assertEqual(self.kaggle.calls(), [])

    def test_rotate_with_repo_flag_and_only_touches_that_repo_alone(self):  # mutant: rotate loops over every topic repo
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("rotate", "--repo", REPO, "--only"), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {REPO})

    def test_rotate_with_repo_flag_and_no_only_is_refused_before_any_write(self):  # mutant: --only is not required for a named repo
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("rotate", "--repo", REPO), 2, self.err.getvalue())
        self.assertEqual(self.kinds(self.kaggle), [])
        self.assertEqual(self.secret_sets(), {})

    def test_rotate_with_named_repo_reads_no_topic_listing_and_names_no_other_repo(self):  # mutant: the owner's listing names the others as on the old key
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        self.assertEqual(self.piv("rotate", "--repo", REPO, "--only"), 0, self.err.getvalue())
        self.assertNotIn("repo list", self.kinds(self.gh), "a run for named repos reads no topic listing")
        self.assertNotIn(OTHER, self.output(), "a repo that was not named is neither set nor listed")
        self.assertNotIn("OLD key", self.out.getvalue())
        self.assertIn("dataset and all 1 repo(s) named hold the new key", self.out.getvalue())

    def test_rotate_with_repo_flag_and_owner_refuses_before_any_call(self):  # mutant: the owner's listing wins over the named repo
        self.routes_for(exists=True, repos=topic_repos(REPO, OTHER))
        for argv in (["rotate", "--repo", REPO, "--owner", "0xctx", "--only"],
                     ["rotate", REPO, "--owner", "0xctx", "--only"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.piv(*argv), 2, self.err.getvalue())
                self.assertEqual(self.gh.calls(), [])
                self.assertEqual(self.kaggle.calls(), [])


class TwoAccountsTest(KaggleTest):
    """Two repos, each on its own Kaggle account: the account is the KAGGLE_USERNAME in the environment of that run.
    Each repo gets only its own account's endpoint pair, and a rotation of one account leaves the other repo untouched."""

    ADA_URL = "https://ada-serve.ngrok-free.app"
    BOB_URL = "https://bob-serve.ngrok-free.app"
    ADA_TOKEN = "adangrok-TOKENvalue_1234567890"
    BOB_TOKEN = "bobngrok-TOKENvalue_1234567890"
    ADA_REF = "ada/pivotal-serve-secrets"
    BOB_REF = "bob/pivotal-serve-secrets"

    def setUp(self):
        super().setUp()
        self.routes_all()

    def routes_all(self) -> None:
        self.kaggle.route(f"datasets status {self.ADA_REF}", MISSING, fakegh.ok("ready\n"))
        self.kaggle.route(f"datasets status {self.BOB_REF}", MISSING, fakegh.ok("ready\n"))
        self.kaggle.route("datasets create", fakegh.ok())
        self.kaggle.route("datasets version", fakegh.ok())
        self.gh.route("repo list", fakegh.ok(topic_repos(REPO, OTHER)))
        self.gh.route("secret list", fakegh.ok())
        self.gh.route("secret set", fakegh.ok())

    def account(self, user: str) -> dict[str, str]:
        if user == "ada":
            return self.env(KAGGLE_USERNAME="ada", PIVOTAL_KAGGLE_URL=self.ADA_URL, NGROK_AUTHTOKEN=self.ADA_TOKEN)
        return self.env(KAGGLE_USERNAME="bob", PIVOTAL_KAGGLE_URL=self.BOB_URL, NGROK_AUTHTOKEN=self.BOB_TOKEN)

    def set_up_both(self) -> tuple[str, str]:
        self.assertEqual(self.piv("setup", "--repo", REPO, env=self.account("ada")), 0, self.err.getvalue())
        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertEqual(self.piv("setup", "--repo", OTHER, env=self.account("bob")), 0, self.err.getvalue())
        ada_key = self.serve_file(self.uploaded("create", nth=0))["endpoint_key"]
        bob_key = self.serve_file(self.uploaded("create", nth=1))["endpoint_key"]
        self.assertNotEqual(ada_key, bob_key)
        return ada_key, bob_key

    def test_each_repo_gets_only_its_own_accounts_endpoint_pair(self):  # mutant: --repo expands to every topic repo: the pair goes to both
        ada_key, bob_key = self.set_up_both()
        self.assertEqual(self.serve_file(self.uploaded("create", nth=0))["endpoint_url"], self.ADA_URL)
        self.assertEqual(self.serve_file(self.uploaded("create", nth=1))["endpoint_url"], self.BOB_URL)
        sets = self.secret_sets()
        self.assertEqual(sets, {REPO: [(serve.URL_SECRET, self.ADA_URL), (serve.KEY_SECRET, ada_key)],
                                OTHER: [(serve.URL_SECRET, self.BOB_URL), (serve.KEY_SECRET, bob_key)]})
        self.assertNotIn(bob_key, [value for _, value in sets[REPO]])
        self.assertNotIn(ada_key, [value for _, value in sets[OTHER]])
        self.assertNotIn(self.ADA_TOKEN, json.dumps(self.gh.calls()))
        self.assertNotIn(self.BOB_TOKEN, json.dumps(self.gh.calls()))

    def test_rotating_one_account_leaves_the_other_repos_secrets_untouched(self):  # mutant: rotate writes every topic repo
        self.set_up_both()
        before_other = list(self.secret_sets()[OTHER])
        calls_before = len(self.kaggle.calls())
        self.assertEqual(self.piv("rotate", "--repo", REPO, "--only", env=self.account("ada")), 0, self.err.getvalue())
        new_kaggle = self.kaggle.calls()[calls_before:]
        self.assertTrue(new_kaggle)
        for call in new_kaggle:
            self.assertFalse(any("bob" in arg for arg in call["args"]), f"the rotation touched bob's account: {call['args']}")
        self.assertEqual(self.secret_sets()[OTHER], before_other, "the other repo's secrets changed")
        self.assertEqual(set(self.secret_sets()), {REPO, OTHER})
        self.assertEqual([name for name, _ in self.secret_sets()[REPO][2:]], [serve.URL_SECRET, serve.KEY_SECRET])

    def test_a_second_setup_for_an_account_that_has_one_is_refused(self):  # mutant: setup ignores the account and finds the other's dataset
        self.set_up_both()
        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertEqual(self.piv("setup", "--repo", OTHER, env=self.account("bob")), 2, self.err.getvalue())
        self.assertIn("bob/pivotal-serve-secrets already exists", self.err.getvalue())


class AccountMarkerTest(KaggleTest):
    """PIVOTAL_KAGGLE_ACCOUNT marks the account a repo's endpoint pair belongs to. Five repos: ada's two, bob's two, and one with
    no mark, which is the default account. A run covers a repo whose mark is its own account, names the repos it leaves out,
    and refuses a repo named on the command line whose mark is another account's. Nothing is read from a value but a name."""

    ONE, TWO, THREE, FOUR, FIVE = (f"0xctx/piv-{name}" for name in ("one", "two", "three", "four", "five"))
    REPOS = (ONE, TWO, THREE, FOUR, FIVE)
    MARKS = {ONE: "ada", TWO: "ada", FOUR: "bob", FIVE: "bob"}  # THREE has no mark
    VAR = init.KAGGLE_ACCOUNT_VARIABLE

    def setUp(self):
        super().setUp()
        self.gh.route("repo list", fakegh.ok(topic_repos(*self.REPOS)))
        self.gh.route("secret list", fakegh.ok())
        self.gh.route("secret set", fakegh.ok())
        self.gh.route("variable set", fakegh.ok())
        for repo in self.REPOS:
            self.mark(repo, self.MARKS.get(repo))

    def mark(self, repo: str, value: str | None) -> None:
        """What the repo's variable reads as: its value, or a 404 when it is unset. Added first, so it answers before the default."""
        answer = fakegh.ok(json.dumps({"name": self.VAR, "value": value})) if value is not None else fakegh.not_found()
        self.gh.route(f"api repos/{repo}/actions/variables/{self.VAR}", answer, first=True)

    def datasets(self, *existing: str) -> None:
        """Kaggle's answers: the named accounts already have their dataset, and the others have none."""
        for user in ("ada", "bob", "carol", "dave"):
            self.kaggle.route(f"datasets status {user}/{serve.DATASET}", fakegh.ok("ready\n") if user in existing else MISSING)
        self.kaggle.route("datasets create", fakegh.ok())
        self.kaggle.route("datasets version", fakegh.ok())

    def env_for(self, user: str) -> dict[str, str]:
        return self.env(KAGGLE_USERNAME=user, PIVOTAL_KAGGLE_URL=f"https://{user}-serve.ngrok-free.app",
                        NGROK_AUTHTOKEN=f"{user}ngrok-TOKENvalue_1234567890", KAGGLE_KEY=ACCOUNT_KEY)

    def marked(self) -> dict[str, str]:
        """Each repo the run wrote its account variable to, with the value sent on stdin."""
        return {call["args"][call["args"].index("--repo") + 1]: call["stdin"]
                for call in self.gh.calls() if call["args"][:2] == ["variable", "set"]}

    def test_owner_wide_for_one_account_leaves_the_other_accounts_repos_untouched(self):  # mutant: the mark is not compared, so bob's repos are written too
        self.datasets("ada")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "ada", env=self.env_for("ada")), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {self.ONE, self.TWO})
        self.assertEqual(set(self.marked()), {self.ONE, self.TWO})
        for repo in (self.THREE, self.FOUR, self.FIVE):
            self.assertNotIn(repo, self.secret_sets(), f"{repo} is not ada's and must keep its secrets")

    def test_the_repos_a_run_leaves_out_are_named_with_their_mark(self):  # mutant: a skipped repo is dropped without a line
        self.datasets("ada")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "ada", env=self.env_for("ada")), 0, self.err.getvalue())
        out = self.out.getvalue()
        self.assertIn(f"{self.THREE}: not set, it has no {self.VAR} (the default account)", out)
        self.assertIn(f"{self.FOUR}: not set, its {self.VAR} is bob, not account ada; run with --account bob to set it", out)
        self.assertIn(f"{self.FIVE}: not set, its {self.VAR} is bob, not account ada", out)

    def test_a_default_run_for_the_owner_touches_only_the_unmarked_repos(self):  # mutant: the default account writes every marked repo
        self.datasets()
        self.assertEqual(self.piv("setup", "--owner", "0xctx", env=self.env_for("carol")), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {self.THREE})
        self.assertEqual(self.marked(), {}, "the default account marks nothing")
        self.assertIn(f"{self.ONE}: not set, its {self.VAR} is ada, not the default account; run with --account ada to set it", self.out.getvalue())

    def test_an_owner_wide_default_setup_names_each_unmarked_repo_it_writes(self):  # mutant: the unmarked repo is written with no line
        self.datasets()
        self.assertEqual(self.piv("setup", "--owner", "0xctx", env=self.env_for("carol")), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {self.THREE})
        lines = self.out.getvalue().splitlines()
        self.assertEqual([line for line in lines if "was unmarked" in line], [f"{self.THREE}: was unmarked, written for the default account"])

    def test_an_owner_wide_default_rotate_names_each_unmarked_repo_it_writes(self):  # mutant: rotate writes the unmarked repo with no line
        self.datasets("carol")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", env=self.env_for("carol")), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {self.THREE})
        self.assertIn(f"{self.THREE}: was unmarked, written for the default account", self.out.getvalue().splitlines())

    def test_a_named_account_run_writes_no_unmarked_line(self):  # mutant: the line is printed for every write, marked or not
        self.datasets("ada")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "ada", env=self.env_for("ada")), 0, self.err.getvalue())
        self.assertNotIn("was unmarked", self.output())

    def test_a_named_repo_that_cannot_take_the_account_is_refused_before_any_write(self):  # mutant: a named repo is written whatever its mark
        self.datasets("ada", "bob", "dave")
        self.mark(self.TWO, "ada,bob,carol")  # a full list: a fourth account has no slot
        self.mark(self.FIVE, "not a name!")  # a value that is not a list of names: nothing is written to it
        cases = (
            (["rotate", self.TWO, "--account", "dave", "--only"], self.env_for("dave")),  # the list is full
            (["setup", self.FIVE, "--account", "carol"], self.env_for("carol")),  # the list is not a list of names
            (["setup", self.FOUR], self.env_for("carol")),  # the default account, on a repo that holds accounts
        )
        for argv, env in cases:
            with self.subTest(argv=argv):
                self.out, self.err = io.StringIO(), io.StringIO()
                gh_before, kaggle_before = len(self.gh.calls()), len(self.kaggle.calls())
                self.assertEqual(self.piv(*argv, env=env), 2, self.err.getvalue())
                self.assertIn("nothing was written", self.err.getvalue())
                new_gh = [call["args"][:2] for call in self.gh.calls()[gh_before:]]
                self.assertNotIn(["secret", "set"], new_gh)
                self.assertNotIn(["variable", "set"], new_gh)
                self.assertNotIn("api user", [" ".join(words) for words in new_gh], "the login is read after the selection")
                new_kaggle = [call["args"][:2] for call in self.kaggle.calls()[kaggle_before:]]
                self.assertNotIn(["datasets", "create"], new_kaggle)
                self.assertNotIn(["datasets", "version"], new_kaggle)
                self.assertEqual(self.secret_sets(), {})

    def test_a_named_repo_that_holds_another_account_gains_this_one_after_it_with_its_own_slot(self):  # mutant: the slot is the first
        self.datasets("ada", "bob")
        self.assertEqual(self.piv("rotate", self.ONE, "--account", "bob", "--only", env=self.env_for("bob")), 0, self.err.getvalue())
        self.assertEqual(self.marked(), {self.ONE: "ada,bob"}, "the list keeps ada first and adds bob after it")
        sets = {c["args"][2]: c["stdin"] for c in self.gh.calls() if c["args"][:2] == ["secret", "set"]}
        self.assertEqual(sets["KAGGLE_USERNAME_2"], "bob")
        self.assertEqual(sets["KAGGLE_KEY_2"], ACCOUNT_KEY)
        self.assertEqual(sets["PIVOTAL_KAGGLE_URL_2"], "https://bob-serve.ngrok-free.app")
        self.assertNotIn("KAGGLE_USERNAME", sets, "ada's slot is not written")
        self.assertNotIn("PIVOTAL_KAGGLE_URL", sets, "ada's slot is not written")

    def test_an_owner_wide_run_writes_its_account_slot_on_each_repo_that_holds_it_and_skips_the_rest(self):  # mutant: the whole list is compared
        self.mark(self.TWO, "ada,bob")  # holds both: bob's run writes bob's slot here, the second one
        self.datasets("ada", "bob")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "bob", env=self.env_for("bob")), 0, self.err.getvalue())
        self.assertEqual(set(self.secret_sets()), {self.TWO, self.FOUR, self.FIVE})
        names = lambda repo: sorted(name for name, _value in self.secret_sets()[repo])  # noqa: E731
        self.assertEqual(names(self.TWO), ["KAGGLE_KEY_2", "KAGGLE_USERNAME_2", "PIVOTAL_KAGGLE_KEY_2", "PIVOTAL_KAGGLE_URL_2"])
        self.assertEqual(names(self.FOUR), ["KAGGLE_KEY", "KAGGLE_USERNAME", "PIVOTAL_KAGGLE_KEY", "PIVOTAL_KAGGLE_URL"])
        self.assertEqual(self.marked()[self.TWO], "ada,bob", "the list is kept, with ada still first")
        for repo in (self.ONE, self.THREE):
            self.assertNotIn(repo, self.secret_sets(), f"{repo} does not hold bob and keeps its secrets")
        self.assertIn(f"{self.ONE}: not set, its {self.VAR} is ada, not account bob", self.out.getvalue())

    def test_a_named_repo_with_no_mark_is_taken_by_the_account_and_marked_after_its_pair(self):  # mutant: the mark is written first, or never
        self.datasets()
        self.assertEqual(self.piv("setup", self.THREE, "--account", "carol", env=self.env_for("carol")), 0, self.err.getvalue())
        self.assertEqual(self.marked(), {self.THREE: "carol"}, "the mark holds the account's name and nothing else")
        order = [call["args"][:2] for call in self.gh.calls() if call["args"][:2] in (["secret", "set"], ["variable", "set"])]
        self.assertEqual(order, [["secret", "set"]] * 4 + [["variable", "set"]])

    def test_an_account_sets_its_login_and_key_with_the_pair_and_the_mark_last(self):  # mutant: the login and key are not written
        self.datasets()
        self.assertEqual(self.piv("setup", self.THREE, "--account", "carol", env=self.env_for("carol")), 0, self.err.getvalue())
        sets = [c for c in self.gh.calls() if c["args"][:2] == ["secret", "set"]]
        self.assertEqual([c["args"][2] for c in sets], [serve.URL_SECRET, serve.KEY_SECRET, "KAGGLE_USERNAME", "KAGGLE_KEY"])
        stdin = {c["args"][2]: c["stdin"] for c in sets}
        self.assertEqual(stdin["KAGGLE_USERNAME"], "carol")
        self.assertEqual(stdin["KAGGLE_KEY"], ACCOUNT_KEY)
        self.assertEqual(self.gh.calls()[-1]["args"][:2], ["variable", "set"])
        self.assertNotIn(ACCOUNT_KEY, self.output(), "the account's key is never printed")

    def test_a_repo_that_is_not_yours_gets_no_account_login_or_key_even_with_allow_shared(self):  # mutant: the account check is skipped
        self.datasets()
        foreign = "someone-else/piv-foreign"
        self.assertEqual(self.piv("setup", foreign, "--account", "carol", "--allow-shared-kaggle", env=self.env_for("carol")), 0,
                         self.err.getvalue())
        self.assertNotIn(foreign, [c["args"][c["args"].index("--repo") + 1] for c in self.gh.calls()
                                   if c["args"][:2] in (["secret", "set"], ["variable", "set"])])
        self.assertIn(f"{foreign}: nothing set for account carol", self.out.getvalue())

    def test_an_account_name_that_is_a_kaggle_token_is_refused_before_any_call(self):  # mutant: only the shape is checked
        self.datasets()
        # The token's own dataset is routed as absent, so a run that took the token as a name would reach gh and write.
        self.kaggle.route(f"datasets status {KGAT}/{serve.DATASET}", MISSING)
        env = dict(self.env_for("ada"), KAGGLE_USERNAME=KGAT)  # the username is the token's own shape; the URL stays valid
        self.assertEqual(self.piv("setup", self.THREE, "--account", KGAT, env=env), 2, self.err.getvalue())
        self.assertEqual(self.gh.calls(), [])
        self.assertEqual(self.kaggle.calls(), [])
        self.assertIn("KGAT_", self.err.getvalue(), "the refusal says why")
        self.assertNotIn(KGAT, self.output(), "the token is never echoed")

    def test_an_account_that_is_not_the_run_username_is_refused_before_any_write(self):  # mutant: the label is not compared with the username
        self.datasets("ada")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "bob", env=self.env_for("ada")), 2, self.err.getvalue())
        self.assertEqual(self.gh.calls(), [])
        self.assertIn("nothing was written", self.err.getvalue())

    def test_a_mark_that_is_a_kaggle_token_is_said_unknown_and_never_shown(self):  # mutant: the token is shown as a name
        self.mark(self.FIVE, KGAT)
        self.datasets("ada")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "ada", env=self.env_for("ada")), 0, self.err.getvalue())
        self.assertIn(f"{self.FIVE}: not set, its {self.VAR} is a value that is not an account name, not account ada", self.out.getvalue())
        self.assertNotIn(KGAT, self.output())

    def test_a_mark_that_is_not_a_name_is_said_unknown_and_never_shown(self):  # mutant: the raw value of the mark is printed
        self.mark(self.FIVE, "not a name!")
        self.datasets("ada")
        self.assertEqual(self.piv("rotate", "--owner", "0xctx", "--account", "ada", env=self.env_for("ada")), 0, self.err.getvalue())
        self.assertIn(f"{self.FIVE}: not set, its {self.VAR} is a value that is not an account name, not account ada", self.out.getvalue())
        self.assertNotIn("not a name!", self.output())

    def test_an_account_name_that_is_not_a_name_is_refused_before_any_call(self):  # mutant: --account is not checked
        self.datasets("ada")
        for bad in ("", "bad name", "a/b", "-lead"):
            with self.subTest(account=bad):
                self.assertEqual(self.piv("setup", "--owner", "0xctx", "--account", bad, env=self.env_for("carol")), 2, self.err.getvalue())
                self.assertEqual(self.gh.calls(), [])
                self.assertEqual(self.kaggle.calls(), [])


class EnvironmentTest(unittest.TestCase):
    def test_the_secret_names_are_the_ones_init_declares(self):
        self.assertIn(serve.URL_SECRET, init.SECRETS)
        self.assertIn(serve.KEY_SECRET, init.SECRETS)
        self.assertIn(serve.KAGGLE_USERNAME, init.SECRETS)
        self.assertIn(serve.KAGGLE_KEY, init.SECRETS)

    def test_kaggle_gets_only_path_home_and_its_own_variables(self):
        env = {
            "PATH": "/usr/bin", "HOME": "/h", "KAGGLE_USERNAME": USER, "KAGGLE_KEY": "k", "KAGGLE_CONFIG_DIR": "/c",
            serve.NGROK_TOKEN: TOKEN, serve.URL_SECRET: URL, serve.KEY_SECRET: "key",
            "CLAUDE_CODE_OAUTH_TOKEN": "c", "GH_TOKEN": "g", "GITHUB_TOKEN": "g", "XAI_API_KEY": "x",
        }
        self.assertEqual(serve.kaggle_environment(env), {
            "PATH": "/usr/bin", "HOME": "/h", "KAGGLE_USERNAME": USER, "KAGGLE_KEY": "k", "KAGGLE_CONFIG_DIR": "/c",
        })

    def test_gh_gets_no_ngrok_token_and_none_of_the_secrets(self):
        env = {"PATH": "/usr/bin", "GH_TOKEN": "g", serve.NGROK_TOKEN: TOKEN, serve.KEY_SECRET: "key",
               "KAGGLE_KEY": "k", "KAGGLE_API_TOKEN": KGAT}
        self.assertEqual(serve.gh_environment(env), {"PATH": "/usr/bin", "GH_TOKEN": "g"})

    def test_a_kgat_key_is_the_api_token_in_both_packages_and_a_legacy_key_is_not(self):
        # The two packages keep separate environments (engine/modelsup.py and gh-piv/piv/serve.py), so this one test
        # builds both for the same key and holds them to the same rule: a KGAT_ key is also KAGGLE_API_TOKEN.
        base = {"PATH": "/usr/bin", "HOME": "/h"}
        for key, passed in ((KGAT, True), ("legacy-account-key", False)):
            with self.subTest(key=key):
                piv_env = serve.kaggle_environment({**base, "KAGGLE_USERNAME": USER, "KAGGLE_KEY": key})
                engine_env = modelsup.Kaggle("kaggle", base, USER, key).env
                self.assertEqual(piv_env.get("KAGGLE_KEY"), key)
                self.assertEqual(engine_env.get("KAGGLE_KEY"), key)
                self.assertEqual("KAGGLE_API_TOKEN" in piv_env, passed)
                self.assertEqual("KAGGLE_API_TOKEN" in engine_env, passed)
                if passed:
                    self.assertEqual(piv_env["KAGGLE_API_TOKEN"], engine_env["KAGGLE_API_TOKEN"])


if __name__ == "__main__":
    unittest.main()
