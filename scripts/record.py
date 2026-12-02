"""Turn one run's report into a record, and rebuild the index.

The report is the JSON file Palomar's public pipeline writes at the end of a run. It was produced
on a machine that built the checked repository's code, so everything in it is treated as data from
a stranger: each field is checked for its form before it is copied, and nothing from it is ever
run, used as a command, or trusted for where a file is written.

A record is written only when all of these hold:
  - the report says the run passed, with no errors;
  - it is about the repository and commit that were asked for;
  - it was produced by this repository's own run, at the pinned pipeline commit and profile;
  - every paper named for the record is one the checked repository itself says it formalizes.

    python3 -I scripts/record.py --report R --repository owner/name --commit SHA \
        --arxiv-ids 2611.24958 --run-repository owner/name --run-url URL --pipeline-commit SHA \
        --authorization maintainer [--request-url URL] [--request-id ID] [--root .]
    python3 -I scripts/record.py --rebuild-index [--root .]
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import sys
import unicodedata

SCHEMA_VERSION = 1
KIND = "mechanically-checked"
PROFILE = "palomar-standard-v1"
PIPELINE = "PalomarRegistry/PalomarSubmission"
MAX_REPORT_BYTES = 4 * 1024 * 1024
MAX_NAMES = 2000

REPOSITORY_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# Digits are written [0-9] throughout: in Python, \d also matches digits of other scripts.
ARXIV_ID_RE = re.compile(r"^[0-9]{4}\.[0-9]{4,5}$")
ARXIV_IN_TEXT_RE = re.compile(r"(?i)(?:\barxiv[:/][ \t]*|arxiv\.org/(?:abs|pdf)/)([0-9]{4}\.[0-9]{4,5})(?:v[0-9]+)?(?![0-9])")
LEAN_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}\.lean$")
# A Lean declaration name: letters of any script, digits, and the few marks names use.
# A prime is common (`lemma'`). No spaces, nothing a page could read as markup, and (checked in
# is_lean_name) no control, formatting, private-use or unassigned character: those are invisible
# or reorder what is shown, so a name could read as another. A reader of the index must still
# escape names before showing them.
LEAN_NAME_RE = re.compile(r"^[^\s<>\"`&\\\x00-\x1f\x7f]{1,300}$")
HIDDEN_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn"}
TOOLCHAIN_RE = re.compile(r"^leanprover/lean4:v[0-9A-Za-z.+-]{1,60}$")
TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
RUN_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100})/actions/runs/[0-9]{1,20}$")
ISSUE_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100})/issues/[0-9]{1,9}$")
REQUEST_ID_RE = re.compile(r"^[0-9a-z]{12}$")
# The relationships under which a repository says a source's results are what it proves.
VERIFYING_RELATIONSHIPS = {"formalizes", "independently-proves"}


class Rejected(Exception):
    """The report does not support a record. The message says which check failed."""


def is_repository(text) -> bool:
    """owner/name as GitHub writes one. A name of `.` or `..`, or one ending in `.git`, is refused:
    a record's place on disk is built from this."""
    if not isinstance(text, str) or not REPOSITORY_RE.fullmatch(text):
        return False
    name = text.split("/", 1)[1]
    return name not in (".", "..") and not name.lower().endswith(".git")


def is_lean_path(text) -> bool:
    """A relative path to a Lean file with no empty, `.` or `..` step."""
    return isinstance(text, str) and bool(LEAN_PATH_RE.fullmatch(text)) and all(
        step not in ("", ".", "..") for step in text.split("/"))


def is_lean_name(text) -> bool:
    return isinstance(text, str) and bool(LEAN_NAME_RE.fullmatch(text)) and not any(
        unicodedata.category(ch) in HIDDEN_CATEGORIES for ch in text)


def is_time(text) -> bool:
    """A real moment written as 2026-12-02T18:42:18Z, in ASCII digits."""
    if not isinstance(text, str) or not TIME_RE.fullmatch(text):
        return False
    try:
        datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def read_report(path: pathlib.Path) -> tuple[dict, str]:
    """The report and its SHA-256. A link, a directory or an oversized file is refused unread."""
    if path.is_symlink() or not path.is_file():
        raise Rejected("the report is not a regular file")
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise Rejected("the report is larger than 4 MiB")
    raw = path.read_bytes()
    try:
        report = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Rejected("the report is not JSON") from None
    if not isinstance(report, dict):
        raise Rejected("the report is not a JSON object")
    return report, hashlib.sha256(raw).hexdigest()


def _names(value, what: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_NAMES:
        raise Rejected(f"{what} is not a list of names")
    for name in value:
        if not is_lean_name(name):
            raise Rejected(f"{what} holds something that is not a declaration name")
    return list(value)


def papers_formalized(report: dict) -> set[str]:
    """The arXiv identifiers the checked repository says it formalizes, from its own metadata."""
    found: set[str] = set()
    sources = (report.get("provenance") or {}).get("mathematical_sources") if isinstance(report.get("provenance"), dict) else None
    for source in sources if isinstance(sources, list) else []:
        if not isinstance(source, dict) or source.get("relationship") not in VERIFYING_RELATIONSHIPS:
            continue
        for field in ("identifier", "location"):
            text = source.get(field)
            if isinstance(text, str):
                found.update(ARXIV_IN_TEXT_RE.findall(text[:500]))
    return found


def make_record(report: dict, report_sha256: str, *, repository: str, commit: str, arxiv_ids: list[str],
                run_repository: str, run_url: str, pipeline_commit: str, authorization: str,
                request_url: str = "", request_id: str = "") -> dict:
    if not is_repository(repository) or not COMMIT_RE.fullmatch(commit):
        raise Rejected("the request's repository or commit is not in the expected form")
    if not is_repository(run_repository) or not COMMIT_RE.fullmatch(pipeline_commit):
        raise Rejected("the run's repository or pipeline commit is not in the expected form")
    matched = RUN_URL_RE.fullmatch(run_url)
    if not matched or matched.group(1) != run_repository:
        raise Rejected("the run's address is not a run of this repository")
    if authorization not in ("maintainer", "approved"):
        raise Rejected("authorization must be 'maintainer' or 'approved'")
    # An owner's request always carries the issue in which they asked; a maintainer's own never does.
    if bool(request_url) != (authorization == "approved"):
        raise Rejected("a request link goes with 'approved', and only with it")
    if request_url:
        issue = ISSUE_URL_RE.fullmatch(request_url)
        if not issue or issue.group(1).lower() != run_repository.lower():
            raise Rejected("the request link is not an issue in this repository")
    if request_id and not REQUEST_ID_RE.fullmatch(request_id):
        raise Rejected("the request's id is not in the expected form")
    if not arxiv_ids or len(arxiv_ids) != len(set(arxiv_ids)) or not all(ARXIV_ID_RE.fullmatch(i) for i in arxiv_ids):
        raise Rejected("the papers are not distinct arXiv identifiers")

    if report.get("schema_version") != 2:
        raise Rejected("the report is not schema version 2")
    if report.get("status") != "pass" or report.get("errors") not in ([], None):
        raise Rejected(f"the run did not pass (status {str(report.get('status'))[:40]!r})")
    # A report can say "pass" for an early stage. Only the whole check, run to its end, counts.
    if report.get("stage") != "complete":
        raise Rejected("the run did not reach the end of the check")
    if request_id:
        submission = report.get("submission") if isinstance(report.get("submission"), dict) else {}
        if submission.get("submission_id") != request_id:
            raise Rejected("the report answers a different request")
    source = report.get("source") if isinstance(report.get("source"), dict) else {}
    if str(source.get("repository", "")).lower() != repository.lower() or source.get("commit") != commit:
        raise Rejected("the report is about a different repository or commit")
    if report.get("run_repository") != run_repository or report.get("workflow_url") != run_url:
        raise Rejected("the report was not produced by this run")
    if report.get("pipeline_commit") != pipeline_commit:
        raise Rejected("the report was produced at a different pipeline commit")
    profile = report.get("verification_profile") if isinstance(report.get("verification_profile"), dict) else {}
    if report.get("execution_profile") != PROFILE or profile.get("id") != PROFILE:
        raise Rejected("the report was produced under a different profile")

    challenge = report.get("challenge") if isinstance(report.get("challenge"), dict) else {}
    path, digest = challenge.get("path"), challenge.get("sha256")
    if not is_lean_path(path):
        raise Rejected("the statement file's path is not a plain path to a Lean file")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        raise Rejected("the statement file has no SHA-256")
    comparator = report.get("comparator") if isinstance(report.get("comparator"), dict) else {}
    theorem_names = _names(comparator.get("theorem_names"), "theorem_names")
    if not theorem_names:
        raise Rejected("no theorem was compared")
    definition_names = _names(comparator.get("definition_names", []), "definition_names")
    toolchain, checked_at = report.get("lean_toolchain"), report.get("checked_at")
    if not isinstance(toolchain, str) or not TOOLCHAIN_RE.fullmatch(toolchain):
        raise Rejected("the Lean toolchain is not in the expected form")
    if not is_time(checked_at):
        raise Rejected("the time of the check is not in the expected form")

    said = papers_formalized(report)
    missing = [i for i in arxiv_ids if i not in said]
    if missing:
        raise Rejected("the repository does not say it formalizes: " + ", ".join(missing))

    record = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "subject": {
            "repository": repository,
            "commit": commit,
            "challenge_path": path,
            "challenge_sha256": digest,
            "arxiv_ids": sorted(arxiv_ids),
        },
        "theorem_names": theorem_names,
        "definition_names": definition_names,
        "checked_at": checked_at,
        "by": run_repository,
        "evidence": {
            "run_url": run_url,
            "pipeline": PIPELINE,
            "pipeline_commit": pipeline_commit,
            "profile": PROFILE,
            "lean_toolchain": toolchain,
            "report_sha256": report_sha256,
        },
        "authorization": authorization,
    }
    if request_url:
        record["request_url"] = request_url
    return record


def record_path(root: pathlib.Path, record: dict) -> pathlib.Path:
    """Where a record is kept. Built from values already checked for their form, in lower case."""
    owner, name = record["subject"]["repository"].lower().split("/")
    return root / "records" / owner / name / f"{record['subject']['commit']}.json"


def write_json(path: pathlib.Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def rebuild_index(root: pathlib.Path, by: str = "") -> dict:
    """index.json: every record in records/, newest first. Rebuilt whole, never edited."""
    records = []
    for path in sorted((root / "records").glob("*/*/*.json")):
        if path.is_symlink():
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(record, dict) and record.get("schema_version") == SCHEMA_VERSION:
            records.append(record)
    records.sort(key=lambda r: (r.get("checked_at", ""), r["subject"]["repository"].lower(), r["subject"]["commit"]), reverse=True)
    index = {"schema_version": SCHEMA_VERSION, "records": records}
    if by:
        index["by"] = by
    write_json(root / "index.json", index)
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=".", help="this repository's checkout")
    parser.add_argument("--rebuild-index", action="store_true")
    for name in ("report", "repository", "commit", "arxiv-ids", "run-repository", "run-url", "pipeline-commit",
                 "authorization", "request-url", "request-id"):
        parser.add_argument(f"--{name}", default="")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root)
    if args.rebuild_index:
        index = rebuild_index(root, args.run_repository or os.environ.get("GITHUB_REPOSITORY", ""))
        print(f"index.json: {len(index['records'])} records")
        return 0
    try:
        report, digest = read_report(pathlib.Path(args.report))
        record = make_record(
            report, digest, repository=args.repository, commit=args.commit,
            arxiv_ids=[i for i in args.arxiv_ids.split(",") if i], run_repository=args.run_repository,
            run_url=args.run_url, pipeline_commit=args.pipeline_commit, authorization=args.authorization,
            request_url=args.request_url, request_id=args.request_id)
    except Rejected as rejected:
        print(f"::error::No record written: {rejected}")
        return 1
    path = record_path(root, record)
    write_json(path, record)
    index = rebuild_index(root, args.run_repository)
    print(f"wrote {path.relative_to(root)}; index.json: {len(index['records'])} records")
    return 0


if __name__ == "__main__":
    sys.exit(main())
