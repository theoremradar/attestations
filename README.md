# Attestations

Records of mechanical checks of Lean 4 formalizations, kept as plain files in Git.

Each record says: this commit of this public repository was built on a fresh machine, and its
proof proves the statements recorded beside it. The check is
[Palomar's public pipeline](https://github.com/PalomarRegistry/PalomarSubmission), unchanged and
pinned to one commit, run here rather than in the checked repository, so that the repository's
owner has no hand in the machine that judges it.

**A record is not a review.** It says nothing about whether the formal statements say what the
paper says, and it is not a registration on the Palomar registry. [SPEC.md](SPEC.md) says exactly
what a record means and how to repeat the check behind one.

## What is here

| | |
|---|---|
| `index.json` | Every record, newest first. The one file a reader needs. It starts empty. |
| `records/` | One file per check. |
| `SPEC.md` | The record format, and what a record does and does not say. |
| `.github/workflows/check.yml` | The check: three jobs, described at the top of the file. |
| `scripts/` | The two scripts the check uses, and their tests. |
| `LICENSE`, `LICENSE-RECORDS` | The licences: see the end of this page. |

## What can be checked

A public repository in the form the Palomar registry accepts: a statement file, a comparator
file, `formalization.yaml`, a licence, and a pinned Lean toolchain. The
[palomar-agent-template](https://github.com/theoremradar/palomar-agent-template) produces that
form. The commit must be on the repository's default branch, and a fork is not checked unless a
maintainer allows it.

## How a check is started

A maintainer of this repository starts each run by hand, naming the repository, the commit and
the paper. Nobody else can start one. A check is run on a repository only when its owner asks for
it or when it is a maintainer's own.

An owner asks by opening an issue here, from the account that owns the repository, naming the
repository as `owner/name`. The check reads that issue from GitHub before it runs and refuses if
someone else opened it, if it does not name the repository, or if it is closed; nothing is taken
on a maintainer's word. Closing the issue withdraws the request, so a maintainer closes it only
after the record is written. For now this covers repositories owned by a personal account. One owned by an organization
can be checked only as a maintainer's own.

A record is filed under a paper only when the repository's own metadata says it formalizes that
paper or independently proves its results.

## Running the tests

```bash
python3 -m unittest discover -s scripts -p 'test_*.py'
```

They are offline: nothing is fetched and no repository is checked.

## Licence

The code here (`scripts/` and `.github/`) is under the MIT licence, in `LICENSE`. The records
(`index.json` and everything in `records/`) are dedicated to the public domain under CC0 1.0, in
`LICENSE-RECORDS`: copy them, republish them, build on them, with no need to ask.

Neither covers what a record points to. A checked repository keeps its own licence, and so does
the pipeline that checks it.
