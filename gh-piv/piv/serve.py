"""piv kaggle setup and rotate: the endpoint key of one Kaggle account, given to the repos the run names.

The account is the KAGGLE_USERNAME in the environment of the run: one account per repo is one run per account, with that
account's variables in the environment and --repo naming the repo. ``--account NAME`` names the account, and NAME must be that
KAGGLE_USERNAME: each repo the run sets gets the account's login and key (KAGGLE_USERNAME, KAGGLE_KEY) with the endpoint pair, in the
account's slot, and the repo variable PIVOTAL_KAGGLE_ACCOUNT lists the accounts the repo holds, in slot order, as names only. A run
covers a repo that holds its account (an unmarked repo is the default account): a topic listing or --owner skips every other repo
and names it, and a repo named on the command line gets the account after the ones it holds, when it has room.
The ngrok token and the key sit together in one private Kaggle dataset, ``<account>/pivotal-serve-secrets``,
which the serve notebook reads when it starts. The endpoint URL and the key go to each repo as secrets,
under the names init declares. Neither command pushes a kernel or starts a session: that is models-up's
job, behind the kernel status lock.

Every refusal happens before the first write. The inputs, the repo list, your login and the dataset's state are read
and checked first. The endpoint pair goes only on a repo you own, or an owner you name with --mine, unless
--allow-shared-kaggle: Kaggle's terms are personal, non-commercial use. The key is generated with ``secrets``, goes to
kaggle in a file that is 0600 inside a fresh directory removed afterwards, and goes to gh on stdin. Nothing prints it:
a line names it.
"""

import json
import os
import re
import secrets
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from . import init
from .gh import Gh, GhFailed, PivError

DATASET = "pivotal-serve-secrets"  # the private dataset, <owner>/pivotal-serve-secrets
SERVE_FILE = "serve.json"  # what the serve notebook reads from the dataset: endpoint_url, endpoint_key, ngrok_authtoken
KAGGLE_USERNAME = "KAGGLE_USERNAME"  # the Kaggle account; kaggle's own credentials stay in the environment for it
KAGGLE_KEY = "KAGGLE_KEY"
NGROK_TOKEN = "NGROK_AUTHTOKEN"  # ngrok's own name for its token
URL_SECRET = "PIVOTAL_KAGGLE_URL"  # init's names for the repo secrets
KEY_SECRET = "PIVOTAL_KAGGLE_KEY"
KAGGLE_API_TOKEN = "KAGGLE_API_TOKEN"  # kaggle's name for an API token; an account key given as KAGGLE_KEY is not one
API_TOKEN_PREFIX = init.API_TOKEN_PREFIX  # the start of an API token: kaggle reads it only as KAGGLE_API_TOKEN (measured live)
ACCOUNT_KEY_SHAPE = re.compile(r"[!-~]{8,300}")  # an account's key: printable, no space (kaggle's own key shape)
KEY_BYTES = 32  # secrets.token_urlsafe(32): at least 32 random bytes, 43 characters
REPO_LIMIT = 1000  # gh repo list is asked for this many; a full answer is refused, never cut short

KAGGLE_NAME = init.KAGGLE_NAME  # a Kaggle account name and an account mark have one shape (init.py)
ENDPOINT = re.compile(r"https://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/?")
TOKEN = re.compile(r"[A-Za-z0-9_-]{20,200}")  # an ngrok authtoken: letters, digits, _ and -, never short
# What `kaggle datasets status` prints on stderr for a dataset that does not exist: the HTTP status and
# "Not Found" on its first line. Any other failure is raised, except a 403: that is checked against the listing.
NOT_FOUND = re.compile(r"(?=.*\b404\b)(?=.*not found)", re.IGNORECASE)
FORBIDDEN = re.compile(r"(?=.*\b403\b)(?=.*forbidden)", re.IGNORECASE)  # 403 and Forbidden on the first line
PRIVACY_UNVERIFIED = (
    "created without --public; confirm it shows as private in Kaggle before you rely on it: "
    "no kaggle read reports a dataset's privacy"
)
KAGGLE_PASSED = ("PATH", "HOME")  # and every KAGGLE_*; kaggle gets nothing else
SURFACE = "PIVOTAL_KAGGLE_SURFACE"  # the Kaggle setup workflow sets "actions": a refusal then names its rotate box, not the command
ACTIONS = "actions"


class Kaggle(Gh):
    """The kaggle CLI through the same wrapper as gh: ``PIV_KAGGLE`` names the binary."""

    tool = "kaggle"
    words = 2  # a message names `datasets create`, not the flags after it


@dataclass(frozen=True)
class Request:
    owner: str  # the Kaggle account, so the dataset is <owner>/pivotal-serve-secrets
    url: str  # the endpoint, https://<the ngrok static domain>
    token: str = field(repr=False)  # the ngrok token: it goes to the dataset only, never to a repo or a message
    repos: tuple[str, ...] | None  # the repos named, or None for the repos with the pivotal topic
    owners: tuple[str, ...] = ()  # whose repos the topic listing covers; none means the signed-in user's
    mine: tuple[str, ...] = ()  # owners you also own, as init's --mine: their repos get the endpoint pair
    allow_shared: bool = False  # set the endpoint pair even on a repo you do not own (--allow-shared-kaggle)
    account: str = ""  # --account NAME: the account this run is for; "" is the default account (see _select)
    kaggle_key: str = field(default="", repr=False)  # the account's own key, set with --account only: never shown or logged
    actions: bool = False  # started from the Kaggle setup workflow (SURFACE): refusals name its rotate box


def request(env: Mapping[str, str], repos: list[str], *, owners: list[str] | None = None, only: bool = False,
            rotating: bool = False, mine: list[str] | None = None, allow_shared: bool = False,
            account: str | None = None) -> Request:
    """The checked request. Every refusal is a usage error (exit 2), and none of them calls gh or kaggle."""
    owner = env.get(KAGGLE_USERNAME, "").strip()
    if not KAGGLE_NAME.fullmatch(owner):
        raise PivError(f"{KAGGLE_USERNAME} must be your Kaggle account name, the one in your profile URL", 2)
    url = env.get(URL_SECRET, "").strip()
    if not ENDPOINT.fullmatch(url):
        raise PivError(
            f"{URL_SECRET} must be the https address of your ngrok static domain, "
            "for example https://pivotal-serve.ngrok-free.app",
            2,
        )
    token = env.get(NGROK_TOKEN, "").strip()
    if not TOKEN.fullmatch(token):
        raise PivError(
            f"{NGROK_TOKEN} must be your ngrok authtoken: 20 or more letters, digits, _ or -, one line. "
            "It is never read back from the dataset, so every run needs it",
            2,
        )
    for repo in repos:
        if not init.valid_repo(repo):
            raise PivError("REPO must be owner/name, for example 0xctx/piv-sandbox", 2)
    for name in owners or []:
        if not init.OWNER.fullmatch(name):
            raise PivError("--owner must be a GitHub user or organisation name", 2)
    for name in mine or []:
        if not init.OWNER.fullmatch(name):
            raise PivError("--mine must be a GitHub owner name, for example my-org", 2)
    if rotating and repos and not only:
        raise PivError(
            "rotate with named repos leaves every other repo on the old key: add --only to accept that, "
            "or name none to rotate every repo with the pivotal topic",
            2,
        )
    if only and not repos:
        raise PivError("--only needs the repos to rotate named, for example `piv kaggle rotate 0xctx/piv-sandbox --only`", 2)
    if account is not None and not init.account_name(account):
        raise PivError("--account must be a name of letters, digits, _ or -, not starting with KGAT_, for example `--account work`", 2)
    account_key = ""
    if account:
        # The account's name is the KAGGLE_USERNAME of this run: the repo's secrets and its mark are that account's, so a
        # label that is not the username would name an account the secrets do not hold. Refused before anything is called.
        if account != owner:
            raise PivError(f"--account must be the {KAGGLE_USERNAME} of this run, the account whose key this is: nothing was "
                           "written", 2)
        account_key = env.get(KAGGLE_KEY, "").strip()
        if not ACCOUNT_KEY_SHAPE.fullmatch(account_key):
            raise PivError(f"{KAGGLE_KEY} must be the key of the account named by --account, 8 to 300 characters with no space: "
                           "--account sets it on each repo, so it is never printed", 2)
    named = tuple(dict.fromkeys(repos)) if repos else None
    if named and owners:  # a named run reads no topic listing, so an owner would change nothing: refused for both commands
        raise PivError("--owner lists repos; name repos or give --owner, not both: for example `piv kaggle setup --owner 0xctx`", 2)
    return Request(owner, url.rstrip("/"), token, named, tuple(dict.fromkeys(owners or [])),
                   tuple(dict.fromkeys(mine or [])), allow_shared, account or "", account_key,
                   actions=env.get(SURFACE, "").strip() == ACTIONS)


def gh_environment(env: Mapping[str, str]) -> dict[str, str]:
    """gh's environment: init's secrets removed, and the ngrok token and the Kaggle API token too: gh needs neither."""
    return {key: value for key, value in init.gh_environment(env).items() if key not in (NGROK_TOKEN, KAGGLE_API_TOKEN)}


def kaggle_environment(env: Mapping[str, str]) -> dict[str, str]:
    """kaggle's environment: PATH, HOME and its own KAGGLE_* variables, and nothing else (no GitHub token). An API
    token given as KAGGLE_KEY is also KAGGLE_API_TOKEN, the name kaggle honours (engine/modelsup.py does the same)."""
    kept = {key: value for key, value in env.items() if key in KAGGLE_PASSED or key.startswith("KAGGLE_")}
    if kept.get(KAGGLE_KEY, "").startswith(API_TOKEN_PREFIX):
        kept[KAGGLE_API_TOKEN] = kept[KAGGLE_KEY]
    return kept


def managed_repos(gh: Gh, owners: tuple[str, ...] = ()) -> list[str]:
    """The repos that carry the pivotal topic: the signed-in user's, or each --owner's. Read-only: `gh repo list`."""
    names: list[str] = []
    for owner in owners or ("",):
        names += _topic_repos(gh, owner)
    return list(dict.fromkeys(names))


def _topic_repos(gh: Gh, owner: str) -> list[str]:
    who = [owner] if owner else []
    answer = gh.run("repo", "list", *who, "--topic", init.TOPIC, "--json", "nameWithOwner", "--limit", str(REPO_LIMIT))
    try:
        rows = json.loads(answer)
    except ValueError:
        raise PivError("gh repo list did not answer with JSON") from None
    if not isinstance(rows, list):
        raise PivError("gh repo list did not answer with a list")
    names = []
    for row in rows:
        name = row.get("nameWithOwner") if isinstance(row, dict) else None
        if not isinstance(name, str) or not init.valid_repo(name):
            raise PivError("gh repo list gave a repository name that is not owner/name")
        names.append(name)
    if len(names) >= REPO_LIMIT:
        raise PivError(f"{REPO_LIMIT} or more repos carry the pivotal topic: name the repos to set the secrets on")
    return names


def may_hold_pair(req: Request, login: str, repo: str) -> bool:
    """Whether the endpoint pair may go on this repo: yours (your login or a --mine owner), or --allow-shared-kaggle."""
    return req.allow_shared or not init.foreign(repo.partition("/")[0], login, req.mine)


def may_hold_account(req: Request, login: str, repo: str) -> bool:
    """Whether the account's own login and key may go on this repo: yours (your login or a --mine owner) and no other. Kaggle's
    login and key are personal, so --allow-shared-kaggle, which covers the endpoint pair only, does not cover them."""
    return not init.foreign(repo.partition("/")[0], login, req.mine)


def account_skip_line(repo: str, account: str) -> str:
    """The one line for a repo whose account login and key are not set because it is not yours."""
    owner = repo.partition("/")[0]
    return (f"{repo}: nothing set for account {account}: {owner} is not you, and the account's {KAGGLE_USERNAME} and "
            f"{KAGGLE_KEY} are personal (init refuses them on such a repo too)")


def skip_line(repo: str) -> str:
    """The one line that names a repo the pair is skipped on, and why: Kaggle's terms are personal use."""
    owner = repo.partition("/")[0]
    return (f"{repo}: secrets {URL_SECRET} and {KEY_SECRET}: not set, {owner} is not you "
            f"({init.KAGGLE_TERMS}; pass --allow-shared-kaggle to set them anyway)")


def dataset_exists(kaggle: Gh, ref: str) -> bool:
    """Read-only: `kaggle datasets status`. A failure whose first line says 404 and Not Found means no dataset, and a
    403 means none only when the account's own listing lacks it. Any other failure (a bad credential, a timeout, a
    message not recognised) is raised."""
    try:
        kaggle.run("datasets", "status", ref)
    except GhFailed as err:
        if NOT_FOUND.search(str(err)):
            return False
        if FORBIDDEN.search(str(err)):
            # Measured live (kaggle 2.2.4): a dataset that does not exist answers 403, not 404. A 403 counts as
            # absent only when the account's own listing, a second read, does not show the dataset.
            return _listed(kaggle, ref)
        raise
    return True


def _listed(kaggle: Gh, ref: str) -> bool:
    """True when `kaggle datasets list --mine` names the dataset. A failed listing is raised: absent is never a guess."""
    out = kaggle.run("datasets", "list", "--mine", "--csv", "-s", ref.split("/", 1)[1])
    return any(line.split(",", 1)[0].strip() == ref for line in str(out).splitlines())


def setup(req: Request, gh: Gh, kaggle: Gh, say: Callable[[str], None]) -> None:
    """The repo secrets first, the dataset last. Until the dataset exists nothing is finished, and running
    setup again is the recovery: it makes a new key and sets every secret again."""
    ref = f"{req.owner}/{DATASET}"
    if dataset_exists(kaggle, ref):
        # Setup never replaces a key silently: that is rotate's job, and it says so.
        raise PivError(f"{ref} already exists, so setup ran before. {_replace_hint(req)}", 2)
    repos = _targets(req, gh)
    _reachable(gh, repos)
    repos, left, unmarked, lists = _select(req, gh, repos)  # read-only: a named repo that cannot take the account is refused here
    login = init.login_of(gh)  # read before any write: the pair goes only on a repo you own
    key = secrets.token_urlsafe(KEY_BYTES)
    for line in left:
        say(line)
    if not repos:
        say("no repo secrets set" if left else "no repo secrets set: none was named, and no repo of yours carries the pivotal topic")
    held = []
    for repo in repos:
        if not may_hold_pair(req, login, repo):
            say(skip_line(repo))
            continue
        if req.account and not may_hold_account(req, login, repo):
            say(account_skip_line(repo, req.account))
            continue
        failed = _set_pair(gh, repo, req, key, lists[repo])
        if failed:
            say(f"{repo}: not fully set ({failed})")
            raise PivError(
                f"{repo} did not get the endpoint values, so the dataset was not created. "
                "Nothing is lost: run piv kaggle setup again",
                1,
            )
        say(f"{repo}: secrets {_pair_names(req, lists[repo])} set{_claim(req, lists[repo])}")
        if repo in unmarked:
            say(f"{repo}: was unmarked, written for the default account")
        held.append(repo)
    if repos and not held:
        say("no repo holds the endpoint pair yet: name a repo you own or give --mine OWNER, then run piv kaggle rotate")
    try:
        _publish(kaggle, ref, req, key, create=True)
    except PivError as err:
        raise PivError(f"{err}. The repo secrets are set but unused: run piv kaggle setup again", err.code) from None
    say(f"kaggle dataset {ref}: {PRIVACY_UNVERIFIED}. {NGROK_TOKEN} and {KEY_SECRET} are stored in it, not shown")
    say(f"next: confirm {ref} is private in Kaggle; {URL_SECRET} and {KEY_SECRET} are the secret names models-up reads")


def _replace_hint(req: Request) -> str:
    """What a refused setup says to do next: the Actions tab's rotate box, or the terminal command (the default)."""
    if req.actions:
        return ("Tick the rotate box when you run Kaggle setup again (Actions, then Kaggle setup, then Run workflow) "
                "to replace its key and the repo secrets")
    return "piv kaggle rotate replaces its key and the repo secrets"


def rotate(req: Request, gh: Gh, kaggle: Gh, say: Callable[[str], None]) -> None:
    ref = f"{req.owner}/{DATASET}"
    if not dataset_exists(kaggle, ref):
        raise PivError(f"{ref} does not exist: piv kaggle setup creates it first", 2)
    # Named repos: no topic listing is read, so the summary names only the repos this run was asked to set.
    repos = list(req.repos) if req.repos is not None else managed_repos(gh, req.owners)
    _reachable(gh, repos)  # every target answers before the dataset is rewritten
    repos, left, unmarked, lists = _select(req, gh, repos)  # read-only: a named repo that cannot take the account is refused before the dataset moves
    login = init.login_of(gh)  # read before the dataset is rewritten: a failed read writes nothing
    key = secrets.token_urlsafe(KEY_BYTES)
    _publish(kaggle, ref, req, key, create=False)
    say(f"kaggle dataset {ref}: new version, {PRIVACY_UNVERIFIED}; the old versions are deleted. The new key is not shown")
    for line in left:  # not updated: those repos belong to another account and keep the key they hold
        say(line)
    updated, failed = [], []
    for repo in repos:
        if not may_hold_pair(req, login, repo):
            say(skip_line(repo))  # not updated: the repo keeps whatever key it holds, named below as the old one
            continue
        if req.account and not may_hold_account(req, login, repo):
            say(account_skip_line(repo, req.account))  # not updated: the repo keeps the account it holds
            continue
        problem = _set_pair(gh, repo, req, key, lists[repo])
        if problem:
            say(f"{repo}: not fully set ({problem})")
            failed.append(repo)
        else:
            say(f"{repo}: secrets {_pair_names(req, lists[repo])} set{_claim(req, lists[repo])}")
            if repo in unmarked:
                say(f"{repo}: was unmarked, written for the default account")
            updated.append(repo)
    if req.repos is None and not req.owners:
        say("the topic listing covers only the repos of the signed-in GitHub user: for an organisation's repos, "
            "run rotate again with --owner ORG")
    if req.repos is not None:
        say("repos not named were not changed: each keeps the key it holds")
    # A named repo that was skipped or failed still holds the old key; a repo that was not named is not claimed either way.
    stranded = failed + [repo for repo in repos if repo not in updated and repo not in failed]
    if stranded:
        say(f"dataset has the new key; these repos still hold the OLD key: {', '.join(stranded)}")
    else:
        scope = "named" if req.repos is not None else "known by the pivotal topic"
        if req.account:
            scope += f" for account {req.account}"
        say(f"dataset and all {len(updated)} repo(s) {scope} hold the new key")
    if req.repos is not None and stranded:  # a named repo left on the old key is a failed run; a listed one is named above only
        raise PivError(f"{len(stranded)} named repo(s) still hold the OLD key: {', '.join(stranded)}. Fix them and rotate again", 1)
    if failed:
        raise PivError(f"{len(failed)} repo(s) did not get the new key: {', '.join(failed)}. Fix them and rotate again", 1)


def _targets(req: Request, gh: Gh) -> list[str]:
    """The repos to set the secrets on: the ones named, or the repos with the pivotal topic."""
    return list(req.repos) if req.repos is not None else managed_repos(gh, req.owners)


def _reachable(gh: Gh, repos: list[str]) -> None:
    """Read-only, before the first write: `gh secret list` answers for every target, or none is touched."""
    unreachable = []
    for repo in repos:
        try:
            gh.run("secret", "list", "--repo", repo)
        except PivError:
            unreachable.append(repo)
    if unreachable:
        raise PivError(f"cannot reach the secrets of {', '.join(unreachable)}: nothing was written", 1)


def _publish(kaggle: Gh, ref: str, req: Request, key: str, *, create: bool) -> None:
    """Write the dataset: a new one, or a new version that deletes the old versions, so the old key leaves Kaggle."""
    with tempfile.TemporaryDirectory() as folder:
        _write(folder, "dataset-metadata.json", json.dumps({
            "id": ref,
            "title": "Pivotal serve secrets",
            "licenses": [{"name": "CC0-1.0"}],
        }))
        _write(folder, SERVE_FILE, json.dumps({
            "endpoint_url": req.url,
            "endpoint_key": key,
            "ngrok_authtoken": req.token,
        }))
        # Private by default: no -u. No detail is echoed, since a failure line could repeat the file's content.
        if create:
            kaggle.run("datasets", "create", "-p", folder, "-q", echo_stderr=False)
        else:
            version = ["datasets", "version", "-p", folder, "-m", "Rotate the endpoint key", "-d", "-q"]
            kaggle.run(*version, echo_stderr=False)


def _write(folder: str, name: str, text: str) -> None:
    # Created 0600 from the start, so the file never exists with a wider mode.
    fd = os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


def _slot_suffix(req: Request, names: tuple[str, ...]) -> str:
    """The suffix of the run's account's slot in the repo: the position of --account in the repo's account list (slot 1, with no
    suffix, when the run names no account)."""
    return init.SLOT_SUFFIXES[names.index(req.account)] if req.account else ""


def _pair_names(req: Request, names: tuple[str, ...]) -> str:
    """The two endpoint names a run writes to a repo, with the suffix of its slot: for a success line."""
    suffix = _slot_suffix(req, names)
    return f"{URL_SECRET}{suffix} and {KEY_SECRET}{suffix}"


def _set_secrets(gh: Gh, repo: str, url: str, key: str, suffix: str = "") -> str:
    """The endpoint URL and key for one repo, in the slot ``suffix``. Empty when both are set, else what failed (never a value)."""
    try:
        gh.run("secret", "set", URL_SECRET + suffix, "--repo", repo, stdin=url, echo_stderr=False)
        gh.run("secret", "set", KEY_SECRET + suffix, "--repo", repo, stdin=key, echo_stderr=False)
    except PivError as err:
        return str(err)
    return ""


def _set_pair(gh: Gh, repo: str, req: Request, key: str, names: tuple[str, ...]) -> str:
    """The run's slot in one repo: the endpoint pair, then for a run with --account the account's login and key, and last the
    repo's account list, so a repo never lists an account whose secrets it does not hold. ``names`` is the list after this run.
    Empty when all are set, else what failed (never a value)."""
    suffix = _slot_suffix(req, names)
    failed = _set_secrets(gh, repo, req.url, key, suffix)
    if failed or not req.account:
        return failed
    try:
        gh.run("secret", "set", KAGGLE_USERNAME + suffix, "--repo", repo, stdin=req.owner, echo_stderr=False)
        gh.run("secret", "set", KAGGLE_KEY + suffix, "--repo", repo, stdin=req.kaggle_key, echo_stderr=False)
        gh.run("variable", "set", init.KAGGLE_ACCOUNT_VARIABLE, "--repo", repo, stdin=",".join(names), echo_stderr=False)
    except PivError as err:
        return str(err)
    return ""


def _claim(req: Request, names: tuple[str, ...]) -> str:
    """The suffix of a repo's success line when this run marks it for an account: the list the repo holds after the run."""
    return f"; {init.KAGGLE_ACCOUNT_VARIABLE} is {', '.join(names)}" if req.account else ""


def _select(req: Request, gh: Gh, repos: list[str]) -> tuple[list[str], list[str], list[str], dict[str, tuple[str, ...]]]:
    """The repos this run sets, one line for each repo it leaves out, the repos it sets that carry no mark (an owner-wide default
    run writes them, and the caller names each one it wrote), and each chosen repo's account list after this run. Read-only, and it
    runs before the first write.

    A repo's accounts are its PIVOTAL_KAGGLE_ACCOUNT list, in slot order (init.account_names); an unset variable holds none, which
    is the default account. The run's account is --account (none is the default account):
    - a topic listing (or --owner) covers a repo that holds the run's account, and an unmarked repo for the default account. It
      leaves out every other repo and says so in its line, never writing to it;
    - a repo named on the command line is covered when it holds the account or holds no accounts. For an account it does not
      hold, the account is added after the ones held, when there is room (init.MAX_ACCOUNTS). It is refused, with nothing written,
      when the run is the default account and the repo holds accounts, when the list is full, or when the list is not a list of names.
    The variable is shown only as names; a value that is not a list of names is said to be unknown, never shown."""
    label = f"account {req.account}" if req.account else "the default account"
    chosen, left, clash, unmarked, after = [], [], [], [], {}
    for repo in repos:
        held = init.account_names(init.variable_value(gh, repo, init.KAGGLE_ACCOUNT_VARIABLE) or "")
        shown = ", ".join(held) if held else "a value that is not an account name"
        if req.repos is not None:
            if held is None:
                clash.append(f"{repo} is marked {shown}, not {label}")
            elif not held:
                chosen.append(repo)
                after[repo] = (req.account,) if req.account else ()
            elif req.account and req.account in held:
                chosen.append(repo)
                after[repo] = held
            elif not req.account or len(held) >= init.MAX_ACCOUNTS:
                clash.append(f"{repo} is marked {shown}, not {label}" if not req.account else
                             f"{repo} is marked {shown}, which holds {init.MAX_ACCOUNTS} accounts already: {label} is not one")
            else:
                chosen.append(repo)
                after[repo] = held + (req.account,)
        elif held is not None and req.account and req.account in held:
            chosen.append(repo)
            after[repo] = held
        elif held == () and not req.account:
            chosen.append(repo)
            unmarked.append(repo)
            after[repo] = ()
        elif held == ():
            left.append(f"{repo}: not set, it has no {init.KAGGLE_ACCOUNT_VARIABLE} (the default account), so it is not "
                        f"{label}: name it with --repo {repo} --account {req.account} to mark it")
        else:
            hint = f"; run with --account {' or '.join(held)} to set it" if held else ""
            left.append(f"{repo}: not set, its {init.KAGGLE_ACCOUNT_VARIABLE} is {shown}, not {label}{hint}")
    if clash:
        raise PivError(f"nothing was written: {'; '.join(clash)}. Name that account with --account, "
                       "or leave the repo out", 2)
    return chosen, left, unmarked, after
