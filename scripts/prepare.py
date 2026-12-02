"""Decide whether a requested check may run, and work out what to pass to the pipeline.

Runs before anything is fetched or built. It reads the request (a repository, a commit, the papers
it is said to formalize, and on whose behalf it is asked), asks GitHub two questions about the
repository (and, for an owner's request, reads the issue in which they asked), and either refuses
or prints the values the next job needs.

It refuses when:
  - a field is not in the expected form;
  - the repository is private, archived or disabled, or is a fork (unless a maintainer allowed it);
  - the commit is not on the repository's own default branch. The pipeline fetches a commit by
    its id alone, and a hosting service may serve a commit pushed to a fork through the parent's
    address. Requiring the default branch closes that door;
  - the check is asked for on an owner's behalf and the issue given is not an open issue here,
    opened by the account that owns the repository and naming the repository.

Nothing here runs the repository's code or reads its files.

    python3 -I scripts/prepare.py        (reads INPUT_* and GITHUB_* from the environment)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
# Digits are written [0-9] throughout: in Python, \d also matches digits of other scripts.
ARXIV_ID_RE = re.compile(r"^[0-9]{4}\.[0-9]{4,5}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
CONFIG_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}\.json$")
ISSUE_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100})/issues/([0-9]{1,9})$")
MAX_PAPERS = 5
MAX_ANSWER_BYTES = 32 * 1024 * 1024


def is_repository(text) -> bool:
    """owner/name as GitHub writes one. A name of `.` or `..`, or one ending in `.git`, is refused:
    the first two are steps in a path, and GitHub itself allows none of the three."""
    if not isinstance(text, str) or not REPOSITORY_RE.fullmatch(text):
        return False
    name = text.split("/", 1)[1]
    return name not in (".", "..") and not name.lower().endswith(".git")


def is_plain_path(text, pattern: re.Pattern) -> bool:
    """A relative path with no empty, `.` or `..` step."""
    return isinstance(text, str) and bool(pattern.fullmatch(text)) and all(
        step not in ("", ".", "..") for step in text.split("/"))

# The two sentences the pipeline accepts from an outside caller, word for word.
OWN = "I am a responsible author or maintainer"
APPROVED = "I have approval from a responsible author or maintainer"


def names_repository(text: str, full_name: str) -> bool:
    """Whether the text names this repository and not one whose name merely starts or ends with
    it: `alice/proof-v2` and `bob-alice/proof` do not name `alice/proof`. A web address, a `.git`
    ending and a full stop after the name are all ways of naming it."""
    return bool(re.search(rf"(?<![A-Za-z0-9._-]){re.escape(full_name.lower())}(?:\.git)?(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])",
                          text.lower()))


class Refusal(Exception):
    """The request is not one this repository will run. The message is shown to the maintainer."""


def parse_arxiv_ids(text: str) -> list[str]:
    ids = [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
    if not ids:
        raise Refusal("name at least one arXiv identifier, such as 2611.24958")
    if len(ids) > MAX_PAPERS:
        raise Refusal(f"at most {MAX_PAPERS} papers for one check")
    for arxiv_id in ids:
        if not ARXIV_ID_RE.fullmatch(arxiv_id):
            raise Refusal(f"not an arXiv identifier without a version: {arxiv_id!r}")
    return list(dict.fromkeys(ids))


def request_id(repository: str, commit: str) -> str:
    """Twelve lowercase hex characters naming the run's report. The same request gives the same id."""
    return hashlib.sha256(f"{repository.lower()}@{commit}".encode()).hexdigest()[:12]


def decide(inputs: dict, this_repository: str, ref: str, ask) -> dict:
    """The values for the next jobs, or a Refusal. `ask(path)` returns GitHub's JSON for an API path."""
    if ref != "refs/heads/main":
        raise Refusal("a check is started from the main branch only")
    repository = inputs.get("repository", "").strip()
    commit = inputs.get("commit", "").strip()
    relationship = inputs.get("relationship", "").strip()
    request_url = inputs.get("request_url", "").strip()
    config_path = inputs.get("comparator_config_path", "").strip() or "comparator.json"
    allow_fork = inputs.get("allow_fork", "").strip().lower() == "true"

    if not is_repository(this_repository):
        raise Refusal("this run does not know which repository it is in")
    if not is_repository(repository):
        raise Refusal(f"not a repository in owner/name form: {repository!r}")
    if not COMMIT_RE.fullmatch(commit):
        raise Refusal("the commit must be all 40 lowercase hexadecimal characters")
    if not is_plain_path(config_path, CONFIG_PATH_RE):
        raise Refusal(f"not a comparator file path: {config_path!r}")
    arxiv_ids = parse_arxiv_ids(inputs.get("arxiv_ids", ""))
    if relationship not in ("own", "approved"):
        raise Refusal("relationship must be 'own' or 'approved'")
    issue_number = ""
    if request_url:
        linked = ISSUE_URL_RE.fullmatch(request_url)
        if not linked or linked.group(1).lower() != this_repository.lower():
            raise Refusal("the request link must be an issue in this repository")
        issue_number = str(int(linked.group(2)))
        request_url = f"https://github.com/{this_repository}/issues/{issue_number}"
    if relationship == "own" and request_url:
        raise Refusal("a check of the maintainer's own repository names no request")
    if relationship == "approved" and not request_url:
        raise Refusal("give the issue in which the owner asked for the check")

    info = ask(f"/repos/{repository}")
    if not isinstance(info, dict) or not isinstance(info.get("full_name"), str):
        raise Refusal("GitHub did not describe the repository")
    full_name = info["full_name"]
    if full_name.lower() != repository.lower() or not is_repository(full_name):
        raise Refusal(f"GitHub knows this repository as {full_name!r}; ask for it under that name")
    if info.get("private") or info.get("visibility") not in (None, "public"):
        raise Refusal("the repository is not public")
    if info.get("archived") or info.get("disabled"):
        raise Refusal("the repository is archived or disabled")
    if info.get("fork") and not allow_fork:
        raise Refusal("the repository is a fork; a maintainer has to allow that explicitly")
    branch = info.get("default_branch")
    if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
        raise Refusal("GitHub gave no usable default branch")

    compared = ask(f"/repos/{full_name}/compare/{commit}...{branch}")
    status = compared.get("status") if isinstance(compared, dict) else None
    if status not in ("ahead", "identical"):
        raise Refusal(f"the commit is not on the repository's default branch ({branch})")

    options = {"comparator_config_path": config_path}
    if relationship == "own":
        options["authorization_relationship"] = OWN
    else:
        # The evidence is the issue itself, read from GitHub: opened here, by the account that owns
        # the repository, and naming the repository. Nothing is taken on a maintainer's word.
        owner = info.get("owner") if isinstance(info.get("owner"), dict) else {}
        login = str(owner.get("login", ""))
        if owner.get("type") != "User" or not LOGIN_RE.fullmatch(login):
            raise Refusal("an owner's request is accepted only for a repository owned by a personal account")
        issue = ask(f"/repos/{this_repository}/issues/{issue_number}")
        if not isinstance(issue, dict) or "pull_request" in issue:
            raise Refusal("the request link is not an issue in this repository")
        author = issue.get("user") if isinstance(issue.get("user"), dict) else {}
        if str(author.get("login", "")).lower() != login.lower():
            raise Refusal("the issue was not opened by the account that owns the repository")
        # An owner withdraws a request by closing its issue, so the issue is closed by a maintainer
        # only after the record is written.
        if issue.get("state") != "open":
            raise Refusal("the issue is closed; an owner's request counts while its issue is open")
        if not names_repository(f"{issue.get('title') or ''}\n{issue.get('body') or ''}", full_name):
            raise Refusal("the issue does not name the repository")
        options["authorization_relationship"] = APPROVED
        options["authorization_evidence"] = f"Asked for by the repository's owner, @{login}, in {request_url}"

    return {
        "repository": full_name,
        "commit": commit,
        "arxiv_ids": ",".join(arxiv_ids),
        "request_id": request_id(full_name, commit),
        "request_url": request_url,
        "authorization": "maintainer" if relationship == "own" else "approved",
        "options_json": json.dumps(options, separators=(",", ":"), ensure_ascii=True),
    }


def ask_github(path: str, token: str = "", timeout: int = 30):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "attestations-prepare",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise Refusal("GitHub has no such public repository, commit or issue") from None
        raise Refusal(f"GitHub answered {error.code}; try again") from None
    except (urllib.error.URLError, TimeoutError):
        raise Refusal("GitHub could not be reached; try again") from None
    # A comparison carries the changes between the commit and the branch, which can be large.
    if len(body) > MAX_ANSWER_BYTES:
        raise Refusal("GitHub's answer was too large to read")
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise Refusal("GitHub's answer could not be read; try again") from None


def main() -> int:
    env = os.environ
    inputs = {name[len("INPUT_"):].lower(): value for name, value in env.items() if name.startswith("INPUT_")}
    token = env.get("GH_TOKEN", "")
    try:
        outputs = decide(inputs, env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_REF", ""),
                         lambda path: ask_github(path, token))
    except Refusal as refusal:
        print(f"::error::Refused: {refusal}")
        return 1
    target = env.get("GITHUB_OUTPUT")
    lines = [f"{key}={value}" for key, value in outputs.items()]
    if any("\n" in line or "\r" in line for line in lines):
        print("::error::Refused: a value held a line break")
        return 1
    if target:
        with open(target, "a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
    print("Accepted:", outputs["repository"], "at", outputs["commit"], "for", outputs["arxiv_ids"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
