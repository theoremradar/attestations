# The record format

Version 1. A record says that one mechanical check was run on one commit of one public repository,
and where the evidence is. This page describes the files so that anyone can read them, repeat the
check behind them, or publish records of their own in the same form.

## Files

```
records/<owner>/<name>/<commit>.json    one record; owner and name in lower case
index.json                              every record, newest first, rebuilt whole each time
```

`index.json` is `{"schema_version": 1, "by": "<owner/name of this index>", "records": [...]}`. A
reader needs only this one file.

## A record

```json
{
  "schema_version": 1,
  "kind": "mechanically-checked",
  "subject": {
    "repository": "owner/name",
    "commit": "<40 hexadecimal characters>",
    "challenge_path": "Challenge.lean",
    "challenge_sha256": "<64 hexadecimal characters>",
    "arxiv_ids": ["2611.24958"]
  },
  "theorem_names": ["Namespace.theorem"],
  "definition_names": [],
  "checked_at": "2026-12-02T18:42:18Z",
  "by": "owner/name of the repository whose run made the check",
  "evidence": {
    "run_url": "https://github.com/<by>/actions/runs/<number>",
    "pipeline": "PalomarRegistry/PalomarSubmission",
    "pipeline_commit": "<40 hexadecimal characters>",
    "profile": "palomar-standard-v1",
    "lean_toolchain": "leanprover/lean4:v4.35.0-rc2",
    "report_sha256": "<64 hexadecimal characters>"
  },
  "authorization": "maintainer",
  "request_url": "https://github.com/<by>/issues/<number>"
}
```

| Field | Meaning |
|---|---|
| `kind` | What was established. Version 1 defines one kind, `mechanically-checked`. A reader should ignore kinds it does not know. |
| `subject.repository`, `subject.commit` | Exactly what was checked. A branch can move on; the commit cannot. |
| `subject.challenge_path`, `subject.challenge_sha256` | The file holding the formal statements, and its SHA-256 at that commit. |
| `subject.arxiv_ids` | The papers this record is filed under. Chosen by the maintainer who started the check, and each one is a paper the checked repository's own metadata says it formalizes. Never the whole of what a repository claims. |
| `theorem_names`, `definition_names` | The declarations that were compared, as the repository's comparator file lists them. |
| `by` | The repository whose run made the check. Two indexes can hold records of the same commit by different runners. |
| `evidence.run_url` | The run. Its log and its report are kept by GitHub for a limited time. |
| `evidence.pipeline`, `evidence.pipeline_commit`, `evidence.profile` | The exact checking pipeline and its resource limits. |
| `evidence.report_sha256` | SHA-256 of the pipeline's report file for that run. |
| `authorization` | `maintainer`: the index's maintainer checked their own repository. `approved`: the repository's owner asked for the check. |
| `request_url` | For `approved`, the issue in the index's repository that the owner opened to ask. Always present for `approved`, never otherwise. |

## What `mechanically-checked` means

The pipeline built the repository at that commit inside a sandbox and ran Comparator on it
(`lake comparator`, from the repository's own pinned Lean toolchain). A pass means the proof in the
repository proves the statements in the statement file, uses only the permitted axioms (so no
`sorry` and no axiom of its own), and is accepted when replayed through Lean's kernel.

The name is the pipeline's own: it calls this stage mechanical, and its output the mechanical
report. A record is made from that report and from nothing else.

It does **not** mean that the statements say what the paper says. Nobody reviewed that: not a
person, and not a model. A definition can be written so that a true-looking theorem says very
little. Read the statement file, and the definitions it uses, before relying on a record.

A record is made only from a report of the whole check, run to its end, that answers the request
the run was started with. A report of an earlier stage is refused, whatever it says.

It is also not a registration. The pipeline's authors describe a run outside their own registry
as predictive only.

## Repeating a check

Everything needed is in the record. Call the same workflow, at `evidence.pipeline_commit`, with
`subject.repository` and `subject.commit`; this repository's `.github/workflows/check.yml` shows
how. Then compare the statement file's SHA-256 with `subject.challenge_sha256`.

## Publishing records elsewhere

Anyone may run the same workflow in a repository of their own and publish an `index.json` in this
form, with their repository as `by`. A record is evidence from whoever made it; it gains nothing
from being copied here and loses nothing by being kept elsewhere.

## What a record leaves out, on purpose

The names of people and the titles a checked repository declares about itself. They are that
repository's own claims, and nothing in a check confirms them.
