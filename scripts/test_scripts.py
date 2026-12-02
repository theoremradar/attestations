"""Tests for prepare.py and record.py. Offline: GitHub is a stand-in, and the report is made here."""
import copy
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import prepare  # noqa: E402
import record  # noqa: E402

HERE = "example/attestations"
REPO = "Someone/some-proof"
COMMIT = "a" * 40
PIPELINE = "b" * 40
RUN_URL = f"https://github.com/{HERE}/actions/runs/123"


def github(repo=None, compare=None, issue=None):
    """A stand-in for GitHub's API: answers the questions prepare asks."""
    info = {"full_name": REPO, "private": False, "visibility": "public", "fork": False, "archived": False,
            "disabled": False, "default_branch": "main", "owner": {"login": "Someone", "type": "User"}}
    info.update(repo or {})
    opened = {"number": 4, "state": "open", "user": {"login": "Someone"}, "title": "Please check my proof",
              "body": f"The repository is {REPO}, at its newest commit."}
    opened.update(issue or {})
    asked = []

    def ask(path):
        asked.append(path)
        if "/compare/" in path:
            return {"status": compare or "ahead"}
        return opened if "/issues/" in path else info
    ask.asked = asked
    return ask


def inputs(**changes):
    values = {"repository": REPO, "commit": COMMIT, "arxiv_ids": "2611.24958", "relationship": "own",
              "request_url": "", "comparator_config_path": "comparator.json", "allow_fork": "false"}
    values.update(changes)
    return values


def decide(values=None, ask=None, ref="refs/heads/main"):
    return prepare.decide(values or inputs(), HERE, ref, ask or github())


class Prepare(unittest.TestCase):
    def test_a_maintainers_own_repository_is_accepted(self):
        out = decide()
        self.assertEqual(out["repository"], REPO)
        self.assertEqual(out["authorization"], "maintainer")
        self.assertRegex(out["request_id"], r"^[0-9a-f]{12}$")
        self.assertEqual(json.loads(out["options_json"]),
                         {"comparator_config_path": "comparator.json", "authorization_relationship": prepare.OWN})

    def test_the_request_id_does_not_depend_on_letter_case(self):
        self.assertEqual(prepare.request_id("Someone/Some-Proof", COMMIT), prepare.request_id("someone/some-proof", COMMIT))

    def test_the_name_github_uses_is_the_one_passed_on(self):
        out = decide(inputs(repository="someone/SOME-proof"))
        self.assertEqual(out["repository"], REPO)

    def test_an_owners_request_carries_the_exact_sentence_and_the_evidence(self):
        url = f"https://github.com/{HERE}/issues/4"
        ask = github()
        out = decide(inputs(relationship="approved", request_url=url), ask)
        options = json.loads(out["options_json"])
        self.assertEqual(options["authorization_relationship"], prepare.APPROVED)
        self.assertEqual(options["authorization_evidence"], f"Asked for by the repository's owner, @Someone, in {url}")
        self.assertEqual(out["authorization"], "approved")
        self.assertEqual(out["request_url"], url)
        self.assertIn(f"/repos/{HERE}/issues/4", ask.asked)

    def test_the_issue_is_read_and_must_be_the_owners_own_request(self):
        url = f"https://github.com/{HERE}/issues/4"
        asking = inputs(relationship="approved", request_url=url)
        with self.assertRaisesRegex(prepare.Refusal, "not opened by the account that owns"):
            decide(asking, github(issue={"user": {"login": "another"}}))
        with self.assertRaisesRegex(prepare.Refusal, "not an issue"):
            decide(asking, github(issue={"pull_request": {"url": "x"}}))
        with self.assertRaisesRegex(prepare.Refusal, "does not name the repository"):
            decide(asking, github(issue={"body": "Please check my other repository."}))
        with self.assertRaisesRegex(prepare.Refusal, "personal account"):
            decide(asking, github(repo={"owner": {"login": "Someone", "type": "Organization"}}))
        with self.assertRaisesRegex(prepare.Refusal, "closed"):
            decide(asking, github(issue={"state": "closed"}))
        # The owner's name and the repository's are matched whatever their letter case.
        decide(asking, github(issue={"user": {"login": "SOMEONE"}, "body": REPO.upper()}))

    def test_an_issue_about_a_repository_with_a_longer_name_does_not_name_this_one(self):
        url = f"https://github.com/{HERE}/issues/4"
        asking = inputs(relationship="approved", request_url=url)
        for body in (f"Please check {REPO}-v2, not the older one.", f"Please check {REPO}2", f"See other-{REPO}",
                     f"See x.{REPO}", f"Please check {REPO}.github", f"Please check {REPO}_draft"):
            with self.assertRaisesRegex(prepare.Refusal, "does not name the repository", msg=body):
                decide(asking, github(issue={"body": body}))
        for body in (f"Please check {REPO}.", f"https://github.com/{REPO}", f"https://github.com/{REPO}.git",
                     f"({REPO})", f"https://github.com/{REPO}/tree/main, thank you", f"`{REPO}`"):
            decide(asking, github(issue={"body": body}))
        # The title alone can name it.
        decide(asking, github(issue={"title": f"Check {REPO}", "body": None}))

    def test_the_request_link_is_written_one_way(self):
        out = decide(inputs(relationship="approved", request_url=f"https://github.com/{HERE.upper()}/issues/0004"))
        self.assertEqual(out["request_url"], f"https://github.com/{HERE}/issues/4")

    def test_an_owners_request_needs_its_issue_and_the_issue_must_be_here(self):
        with self.assertRaisesRegex(prepare.Refusal, "issue in which the owner asked"):
            decide(inputs(relationship="approved"))
        with self.assertRaisesRegex(prepare.Refusal, "issue in this repository"):
            decide(inputs(relationship="approved", request_url="https://github.com/other/place/issues/7"))
        with self.assertRaisesRegex(prepare.Refusal, "issue in this repository"):
            decide(inputs(relationship="approved", request_url=f"https://github.com/{HERE}/issues/\u0664"))
        with self.assertRaisesRegex(prepare.Refusal, "names no request"):
            decide(inputs(request_url=f"https://github.com/{HERE}/issues/4"))

    def test_a_fork_is_refused_unless_allowed(self):
        with self.assertRaisesRegex(prepare.Refusal, "fork"):
            decide(ask=github({"fork": True}))
        self.assertEqual(decide(inputs(allow_fork="true"), github({"fork": True}))["repository"], REPO)

    def test_a_private_or_archived_repository_is_refused(self):
        for change in ({"private": True}, {"visibility": "internal"}, {"archived": True}, {"disabled": True}):
            with self.assertRaises(prepare.Refusal, msg=change):
                decide(ask=github(change))

    def test_a_commit_off_the_default_branch_is_refused(self):
        for status in ("behind", "diverged", None):
            ask = github(compare=status) if status else (lambda path: {} if "/compare/" in path else github()(path))
            with self.assertRaisesRegex(prepare.Refusal, "default branch"):
                decide(ask=ask)
        ask = github(compare="identical")
        decide(ask=ask)
        self.assertIn(f"/repos/{REPO}/compare/{COMMIT}...main", ask.asked)

    def test_malformed_fields_are_refused_before_github_is_asked(self):
        bad = [inputs(repository="not a repo"), inputs(repository="a/b/c"), inputs(commit="abc"),
               inputs(commit="A" * 40), inputs(arxiv_ids=""), inputs(arxiv_ids="2611.24958v1"),
               inputs(arxiv_ids="math/0601001"), inputs(arxiv_ids=",".join(f"2611.{n:05d}" for n in range(6))),
               inputs(relationship="mine"), inputs(comparator_config_path="../x.json"),
               inputs(comparator_config_path="a b.json"), inputs(comparator_config_path="a/./x.json"),
               inputs(comparator_config_path="a//x.json"),
               # A name that is a step in a path, or that GitHub itself does not allow.
               inputs(repository="Someone/.."), inputs(repository="Someone/."), inputs(repository="Someone/proof.git"),
               # Digits of another script are not digits here.
               inputs(arxiv_ids="\u0662\u0666\u0661\u0661.24958")]
        for values in bad:
            ask = github()
            with self.assertRaises(prepare.Refusal, msg=values):
                decide(values, ask)
            self.assertEqual(ask.asked, [], msg=values)

    def test_github_calling_the_repository_by_an_unsafe_name_is_refused(self):
        with self.assertRaises(prepare.Refusal):
            decide(inputs(repository="Someone/x"), github(repo={"full_name": "Someone/.."}))

    def test_a_run_from_another_branch_is_refused(self):
        with self.assertRaisesRegex(prepare.Refusal, "main branch"):
            decide(ref="refs/heads/experiment")

    def test_several_papers_are_passed_on_once_each(self):
        self.assertEqual(decide(inputs(arxiv_ids="2611.24958, 2610.00001,2611.24958"))["arxiv_ids"], "2611.24958,2610.00001")


def report(**changes):
    made = {
        "schema_version": 2, "status": "pass", "errors": [], "stage": "complete",
        "source": {"repository": REPO, "commit": COMMIT},
        "run_repository": HERE, "workflow_url": RUN_URL, "pipeline_commit": PIPELINE,
        "execution_profile": "palomar-standard-v1", "verification_profile": {"id": "palomar-standard-v1"},
        "challenge": {"path": "Challenge.lean", "sha256": "c" * 64},
        "comparator": {"theorem_names": ["Proof.main", "Proof.sécond'"], "definition_names": []},
        "lean_toolchain": "leanprover/lean4:v4.35.0-rc2", "checked_at": "2026-12-02T18:42:18Z",
        "provenance": {"mathematical_sources": [
            {"identifier": "arXiv:2611.24958v1", "relationship": "formalizes", "authors": [{"name": "A Person"}]},
            {"identifier": "arXiv:2501.00001", "relationship": "background"}]},
        "formalization": {"project_name": "A title the owner chose"},
    }
    for key, value in changes.items():
        made[key] = value
    return made


def make(rep=None, **changes):
    args = dict(repository=REPO, commit=COMMIT, arxiv_ids=["2611.24958"], run_repository=HERE, run_url=RUN_URL,
                pipeline_commit=PIPELINE, authorization="maintainer")
    args.update(changes)
    return record.make_record(rep or report(), "d" * 64, **args)


class Record(unittest.TestCase):
    def test_a_passing_report_becomes_a_record(self):
        made = make()
        self.assertEqual(made["kind"], "mechanically-checked")
        self.assertEqual(made["subject"], {"repository": REPO, "commit": COMMIT, "challenge_path": "Challenge.lean",
                                           "challenge_sha256": "c" * 64, "arxiv_ids": ["2611.24958"]})
        self.assertEqual(made["by"], HERE)
        self.assertEqual(made["evidence"]["run_url"], RUN_URL)
        self.assertEqual(made["evidence"]["report_sha256"], "d" * 64)
        self.assertNotIn("request_url", made)

    def test_the_record_carries_no_names_or_titles_the_repository_declared(self):
        text = json.dumps(make())
        self.assertNotIn("A Person", text)
        self.assertNotIn("A title the owner chose", text)

    def test_a_run_that_did_not_pass_leaves_no_record(self):
        for change in ({"status": "error"}, {"status": "fail"}, {"status": "pending"}, {"errors": ["runner has too little memory"]},
                       {"schema_version": 1}):
            with self.assertRaises(record.Rejected, msg=change):
                make(report(**change))

    def test_a_report_about_something_else_is_refused(self):
        other = [{"source": {"repository": "another/repo", "commit": COMMIT}},
                 {"source": {"repository": REPO, "commit": "e" * 40}},
                 {"run_repository": "another/place"}, {"workflow_url": RUN_URL + "9"},
                 {"pipeline_commit": "f" * 40}, {"execution_profile": "palomar-namespace-16x32-v1"},
                 {"verification_profile": {"id": "other"}}]
        for change in other:
            with self.assertRaises(record.Rejected, msg=change):
                make(report(**change))

    def test_a_repository_name_matches_whatever_its_letter_case(self):
        self.assertEqual(make(report(source={"repository": REPO.lower(), "commit": COMMIT}))["subject"]["repository"], REPO)

    def test_a_paper_the_repository_does_not_say_it_formalizes_is_refused(self):
        with self.assertRaisesRegex(record.Rejected, "2501.00001"):
            make(arxiv_ids=["2501.00001"])        # named only as background
        with self.assertRaisesRegex(record.Rejected, "2401.99999"):
            make(arxiv_ids=["2611.24958", "2401.99999"])

    def test_only_the_papers_asked_for_are_recorded(self):
        rep = report()
        rep["provenance"]["mathematical_sources"] += [
            {"identifier": f"arXiv:2611.{n:05d}", "relationship": "formalizes"} for n in range(25)]
        self.assertEqual(make(rep)["subject"]["arxiv_ids"], ["2611.24958"])

    def test_unsafe_text_in_the_report_is_refused(self):
        unsafe = [{"challenge": {"path": "../../etc/passwd.lean", "sha256": "c" * 64}},
                  {"challenge": {"path": "/abs/Challenge.lean", "sha256": "c" * 64}},
                  {"challenge": {"path": "Challenge.txt", "sha256": "c" * 64}},
                  {"challenge": {"path": "Challenge.lean", "sha256": "xyz"}},
                  {"comparator": {"theorem_names": ["<script>alert(1)</script>"]}},
                  {"comparator": {"theorem_names": ["a name with spaces"]}},
                  {"comparator": {"theorem_names": []}},
                  {"comparator": {"theorem_names": "Proof.main"}},
                  {"lean_toolchain": "leanprover/lean4:v4; rm -rf /"},
                  {"checked_at": "yesterday"},
                  # A moment that never was, and one written in another script's digits.
                  {"checked_at": "9999-99-99T99:99:99Z"},
                  {"checked_at": "2026-12-02T18:42:1\u0668Z"},
                  {"challenge": {"path": "sub/./Challenge.lean", "sha256": "c" * 64}},
                  {"challenge": {"path": "sub//Challenge.lean", "sha256": "c" * 64}},
                  # Characters nobody can see, or that reorder what is shown.
                  {"comparator": {"theorem_names": ["Proof.\u202emain"]}},
                  {"comparator": {"theorem_names": ["Proof.\u200bmain"]}},
                  {"comparator": {"theorem_names": ["Proof.\x9bmain"]}},
                  {"comparator": {"theorem_names": ["Proof.\U000e0041main"]}},
                  {"comparator": {"theorem_names": ["Proof.\ue000main"]}}]
        for change in unsafe:
            with self.assertRaises(record.Rejected, msg=change):
                make(report(**change))

    def test_a_repository_name_that_is_a_step_in_a_path_is_refused(self):
        for name in ("Someone/..", "Someone/.", "Someone/proof.git", "Someone/some-proof\n"):
            with self.assertRaises(record.Rejected, msg=name):
                make(report(source={"repository": name, "commit": COMMIT}), repository=name)

    def test_only_a_check_run_to_its_end_counts(self):
        for stage in ("metadata", "build", "", None):
            with self.assertRaisesRegex(record.Rejected, "end of the check", msg=stage):
                make(report(stage=stage))

    def test_the_report_must_answer_this_request(self):
        mine = report(submission={"submission_id": "552fd3e1d070"})
        self.assertEqual(make(mine, request_id="552fd3e1d070")["subject"]["commit"], COMMIT)
        with self.assertRaisesRegex(record.Rejected, "different request"):
            make(mine, request_id="000000000000")
        with self.assertRaisesRegex(record.Rejected, "different request"):
            make(report(), request_id="552fd3e1d070")
        with self.assertRaises(record.Rejected):
            make(mine, request_id="../x")

    def test_a_request_link_goes_with_an_owners_request_and_only_with_it(self):
        url = f"https://github.com/{HERE}/issues/4"
        with self.assertRaisesRegex(record.Rejected, "only with it"):
            make(request_url=url)
        with self.assertRaisesRegex(record.Rejected, "only with it"):
            make(authorization="approved")

    def test_the_run_and_request_links_must_belong_to_this_repository(self):
        with self.assertRaises(record.Rejected):
            make(run_url="https://github.com/another/place/actions/runs/123")
        with self.assertRaises(record.Rejected):
            make(request_url="https://example.com/issues/1", authorization="approved")
        with self.assertRaises(record.Rejected):
            make(request_url=f"https://github.com/{HERE}/issues/\u0664", authorization="approved")
        with self.assertRaises(record.Rejected):
            make(run_url=f"https://github.com/{HERE}/actions/runs/12\u0663")
        url = f"https://github.com/{HERE}/issues/4"
        self.assertEqual(make(request_url=url, authorization="approved")["request_url"], url)

    def test_reading_refuses_a_link_an_oversized_file_and_non_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            good = tmp / "report.json"
            good.write_text(json.dumps(report()))
            self.assertEqual(record.read_report(good)[0]["status"], "pass")
            link = tmp / "link.json"
            link.symlink_to(good)
            with self.assertRaisesRegex(record.Rejected, "regular file"):
                record.read_report(link)
            big = tmp / "big.json"
            big.write_bytes(b" " * (record.MAX_REPORT_BYTES + 1))
            with self.assertRaisesRegex(record.Rejected, "4 MiB"):
                record.read_report(big)
            for name, content in (("text.json", "not json"), ("list.json", "[1, 2]")):
                (tmp / name).write_text(content)
                with self.assertRaises(record.Rejected):
                    record.read_report(tmp / name)

    def test_the_command_writes_the_record_in_lower_case_and_rebuilds_the_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "r.json").write_text(json.dumps(report()))
            args = ["--root", str(root), "--report", str(root / "r.json"), "--repository", REPO, "--commit", COMMIT,
                    "--arxiv-ids", "2611.24958", "--run-repository", HERE, "--run-url", RUN_URL,
                    "--pipeline-commit", PIPELINE, "--authorization", "maintainer"]
            self.assertEqual(record.main(args), 0)
            path = root / "records" / "someone" / "some-proof" / f"{COMMIT}.json"
            self.assertTrue(path.is_file())
            index = json.loads((root / "index.json").read_text())
            self.assertEqual(index["by"], HERE)
            self.assertEqual([r["subject"]["commit"] for r in index["records"]], [COMMIT])
            # A second, later check of another commit comes first; running again changes nothing.
            later = copy.deepcopy(report(checked_at="2026-12-03T00:00:00Z"))
            later["source"]["commit"] = "9" * 40
            (root / "r2.json").write_text(json.dumps(later))
            args2 = [a if a != COMMIT else "9" * 40 for a in args]
            args2[args2.index(str(root / "r.json"))] = str(root / "r2.json")
            self.assertEqual(record.main(args2), 0)
            before = (root / "index.json").read_text()
            self.assertEqual(record.main(args2), 0)
            self.assertEqual((root / "index.json").read_text(), before)
            self.assertEqual([r["subject"]["commit"] for r in json.loads(before)["records"]], ["9" * 40, COMMIT])

    def test_a_refused_report_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "r.json").write_text(json.dumps(report(status="error")))
            code = record.main(["--root", str(root), "--report", str(root / "r.json"), "--repository", REPO,
                                "--commit", COMMIT, "--arxiv-ids", "2611.24958", "--run-repository", HERE,
                                "--run-url", RUN_URL, "--pipeline-commit", PIPELINE, "--authorization", "maintainer"])
            self.assertEqual(code, 1)
            self.assertFalse((root / "records").exists())
            self.assertFalse((root / "index.json").exists())


if __name__ == "__main__":
    unittest.main()
