# Versioning and releases

`beans` is versioned with [Semantic Versioning](https://semver.org/) and released automatically when a new version reaches `main`. It is published on PyPI as [`beans-ledger`](https://pypi.org/project/beans-ledger/).

## Contents

- [What is versioned](#what-is-versioned)
- [What MAJOR, MINOR and PATCH mean](#what-major-minor-and-patch-mean)
- [The changelog](#the-changelog)
- [Making a change that ships](#making-a-change-that-ships)
- [The version gate in CI](#the-version-gate-in-ci)
- [How a release happens](#how-a-release-happens)
- [Pre-releases](#pre-releases)
- [Fixing a bad release](#fixing-a-bad-release)
- [One-time setup](#one-time-setup)
- [`scripts/release.py` reference](#scriptsreleasepy-reference)

## What is versioned

| Thing | Version lives in | Bumped when |
|---|---|---|
| The `beans` package | `__version__` in `beans/__init__.py` (`pyproject.toml` reads it) | A pull request changes a shipped file: anything under `beans/`, `LICENSE`, or the `[project]`, `[build-system]` or `[tool.setuptools]` tables of `pyproject.toml` |
| Everything else | Not versioned | `README.md`, `CHANGELOG.md`, `docs/`, `tests/`, `scripts/`, CI and the agent skills in `.claude/skills/` ship nothing to PyPI. Editing only those needs no release. |

`beans --version` prints the same string, so the installed package, the PyPI release, the git tag and the changelog always agree.

## What MAJOR, MINOR and PATCH mean

Bump the number for the strongest effect the change has on someone who uses `beans`, or on a script that reads its `--json` output.

| Bump | Meaning | Examples |
|---|---|---|
| **MAJOR** (`2.0.0`) | Something that worked stops working, or works differently without being asked | Removing or renaming a command or flag. Removing or renaming a `--json` field, or changing its meaning. A ledger schema change that older versions cannot read. Raising the minimum Python version. Changing a default that moves reported figures materially. |
| **MINOR** (`1.3.0`) | New capability; existing behavior unchanged | A new command, flag, report or optional extra. An additive `--json` field. |
| **PATCH** (`1.2.1`) | Fixes, with no intended change beyond the fix | A bug fix. A clearer error message. A performance improvement. |

When a fix moves reported figures, for example a back-dated statement that was computed wrongly, it is still a PATCH, but say so plainly in the changelog, in bold: people comparing old and new output need to know the numbers changed and why.

## The changelog

[`CHANGELOG.md`](../CHANGELOG.md) is in [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format:

```markdown
## [Unreleased]

## [1.3.0] - 2027-01-15

### Added

- `beans report close`: the period-end pack in one command.

### Fixed

- `beans analyze` no longer divides by a month that has not started.
```

`scripts/release.py validate` enforces these rules:

- An optional `## [Unreleased]` section comes first. Collect notes there while work is in progress.
- Every version has a section `## [x.y.z] - YYYY-MM-DD`, newest first.
- The newest section matches `__version__`.

Use the standard categories: **Added**, **Changed**, **Deprecated**, **Removed**, **Fixed**, **Security**. Write for people who use `beans`: say what it now does differently, and name the command. Write each bullet on one line. The section becomes the GitHub release notes, and GitHub keeps line breaks there.

## Making a change that ships

In the same pull request as the change:

```sh
python scripts/release.py bump 1.2.2
```

This sets `__version__` and renames `## [Unreleased]` to `## [1.2.2] - <today>`, opening a fresh `[Unreleased]` above it. Check that the section says what changed, and commit both files with the change. Editing the two files by hand works just as well.

Several pull requests can go out as one release only if they merge as one. Every pull request that changes shipped files must raise the version, because merging it releases it.

## The version gate in CI

On every pull request, the **Version and changelog** job in [`ci.yml`](../.github/workflows/ci.yml) runs:

```sh
python scripts/release.py validate                       # __version__ and CHANGELOG.md agree
python scripts/release.py check-versions --base origin/main
```

`check-versions` lists the files the pull request changes. If any is shipped, it requires that:

- `__version__` is greater than the version on the base branch;
- no `v<version>` tag already exists;
- `CHANGELOG.md` has a non-empty section for the new version.

Run it locally before pushing. A pull request that changes only documentation, tests or tooling passes without a bump.

## How a release happens

```text
PR with version bump ──► CI passes ──► merge to main ──► release workflow
                                                          1. plan: is v<version> already tagged?  yes → stop
                                                          2. run the tests, unless the pull request already tested
                                                             exactly these files; build the sdist and wheel, twine check
                                                          3. publish to PyPI (Trusted Publishing)
                                                          4. create the tag v<version> at the merge commit and the
                                                             GitHub release, with the changelog section as notes,
                                                             the distributions and their .sha256 checksums attached
```

- **Tag:** `v<version>`, for example `v1.2.1`, created by the workflow. Never push a version tag by hand: a tag tells the workflow the version is already released, so a hand-pushed tag stops it from ever reaching PyPI.
- **Idempotent:** a version that already has a tag is skipped. Merging an unrelated change, or re-running the workflow, releases nothing new.
- **Order:** PyPI first, then the tag. If the GitHub step fails, the version still has no tag, so re-running the workflow finishes the job. PyPI skips files it already has.
- **By hand:** the workflow can be started from the Actions tab (`workflow_dispatch`), for example after a transient failure. It only publishes from `main`.

To preview what the next merge would release:

```sh
python scripts/release.py plan
python scripts/release.py notes          # the release notes it would use
```

## Pre-releases

A version with a PEP 440 pre-release suffix, such as `1.3.0rc1`, `1.3.0b1` or `1.3.0.dev1`, is published to PyPI as a pre-release (pip installs it only when asked: `pip install --pre beans-ledger` or `beans-ledger==1.3.0rc1`) and as a GitHub **pre-release**. Pre-releases sort before the final version: `1.3.0.dev1 < 1.3.0a1 < 1.3.0b1 < 1.3.0rc1 < 1.3.0 < 1.3.0.post1`. The gate respects that ordering.

Versions use PEP 440 rather than SemVer's `1.3.0-rc.1` spelling because PyPI requires it. `scripts/release.py` accepts `X.Y.Z` with at most one of `aN`, `bN`, `rcN`, `.postN` or `.devN`.

## Fixing a bad release

Releases are immutable. PyPI never accepts the same version twice, and people may have pinned the tag. Do not delete or move tags.

1. Fix forward. Open a pull request with the fix and a new PATCH version, and merge it. The release workflow publishes it.
2. If the bad release is harmful, **yank** it on PyPI (Manage → Releases → Options → Yank) so pip stops choosing it, and edit its GitHub release notes to point to the fix.
3. Explain what was wrong in the new version's changelog section, under **Fixed**.

## One-time setup

These are set outside the repository, and were done for the tag-driven releases that came before; this process keeps the same names.

**PyPI Trusted Publishing.** The `beans-ledger` project on PyPI trusts this repository's GitHub Actions instead of a stored token (Manage → Publishing):

- Owner `rtrimble13`, repository `beans`
- Workflow name `release.yml`
- Environment `pypi`

Renaming the workflow file or the environment breaks publishing until the publisher is updated to match.

**The `pypi` environment** (GitHub → Settings → Environments). Releases now run from `main` rather than from a tag. If the environment has deployment branch or tag rules, they must allow `main`. Optionally add required reviewers so a person approves each publish.

**Recommended:** protect `main` (require a pull request and the *Version and changelog* and *test* checks; disallow force pushes). Actions' default workflow permission of "Read repository contents" is enough: the release jobs ask for what they need.

## `scripts/release.py` reference

Standard library only; runs on Python 3.10+.

| Command | Does |
|---|---|
| `show` | Print the current version. |
| `validate` | Check `__version__` and `CHANGELOG.md` agree and are well formed. |
| `check-versions [--base REF]` | The CI gate (default base `origin/main`). |
| `bump VERSION [--date YYYY-MM-DD]` | Set `__version__` and promote `[Unreleased]`. Commits nothing. |
| `notes [VERSION]` | Print a version's changelog section. |
| `plan [--github-output PATH]` | Say whether the current version still needs releasing. |
| `publish-github [--dry-run] ASSET…` | Create the tag and GitHub release. The workflow runs this; you should not need to. |

Its tests are in `tests/test_release.py`.
