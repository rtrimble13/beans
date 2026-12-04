#!/usr/bin/env python3
"""release: version, changelog and release tooling for beans.

The version is declared, not tagged. A pull request that changes what beans
ships raises ``__version__`` in ``beans/__init__.py`` and adds a matching
``## [x.y.z] - YYYY-MM-DD`` section to ``CHANGELOG.md``. CI refuses the pull
request otherwise. When it merges, the release workflow finds the version has
no ``v<version>`` tag yet, publishes it to PyPI, and creates the tag and the
GitHub release, with the changelog section as the notes. Nobody tags by hand.

Subcommands:
  show            print the current version
  validate        check __version__ and CHANGELOG.md agree and are well formed
  check-versions  require a version bump and changelog entry if shipped files changed
  bump            set __version__ and turn [Unreleased] into the new version's section
  notes           print the changelog section for a version
  plan            say whether the current version still needs releasing
  publish-github  create the tag and GitHub release for the current version

Run ``python scripts/release.py <subcommand> --help`` for options. Standard
library only. See docs/versioning-and-releases.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import functools
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
INIT_FILE = "beans/__init__.py"
CHANGELOG = "CHANGELOG.md"
PYPI_PROJECT = "beans-ledger"

# What a release ships: the package, its license, and the packaging metadata
# in pyproject.toml. README.md is the PyPI long description; like the
# changelog it is written for people, so editing it alone needs no release.
SHIPPED_PREFIXES = ("beans/",)
SHIPPED_FILES = frozenset({"LICENSE"})
PYPROJECT = "pyproject.toml"
# The pyproject tables that change what gets built. [tool.pytest] and the
# like do not.
PYPROJECT_SHIPPED_KEYS = ("build-system", "project")
PYPROJECT_SHIPPED_TOOLS = ("setuptools",)

# A PEP 440 release number with at most one suffix: the forms PyPI accepts
# that beans uses. 1.2.3, 1.2.3rc1, 1.2.3b2, 1.2.3a1, 1.2.3.post1, 1.2.3.dev1.
VERSION_RE = re.compile(
    r"^(?P<release>(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))"
    r"(?:(?P<pre>a|b|rc)(?P<pre_n>0|[1-9]\d*)"
    r"|\.post(?P<post_n>0|[1-9]\d*)"
    r"|\.dev(?P<dev_n>0|[1-9]\d*))?$"
)
VERSION_LINE_RE = re.compile(r'^(?P<prefix>__version__\s*=\s*")(?P<ver>[^"]*)(?P<suffix>")', re.MULTILINE)
CHANGELOG_HEADING_RE = re.compile(
    r"^## \[(?P<version>[^\]]+)\](?:[ \t]+-[ \t]+(?P<date>\d{4}-\d{2}-\d{2}))?[ \t]*$",
    re.MULTILINE,
)
REF_DEF_RE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*\S+")
UNRELEASED = "Unreleased"


# --------------------------------------------------------------------------- #
# Versions
# --------------------------------------------------------------------------- #

# Where each suffix sorts against the plain release, per PEP 440:
# 1.0.0.dev1 < 1.0.0a1 < 1.0.0b1 < 1.0.0rc1 < 1.0.0 < 1.0.0.post1.
_PHASE = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}


@functools.total_ordering
@dataclass(frozen=True, eq=False)
class Version:
    release: tuple[int, int, int]
    phase: str | None = None
    number: int = 0
    text: str = field(default="", compare=False)

    @classmethod
    def parse(cls, text: str) -> Version:
        match = VERSION_RE.match(text or "")
        if not match:
            raise ValueError(
                f"not a beans version: {text!r} (expected X.Y.Z, optionally with one of "
                "aN, bN, rcN, .postN or .devN, e.g. 1.2.3 or 1.3.0rc1)"
            )
        release = tuple(int(p) for p in match.group("release").split("."))
        if match.group("pre"):
            phase, number = match.group("pre"), int(match.group("pre_n"))
        elif match.group("post_n") is not None:
            phase, number = "post", int(match.group("post_n"))
        elif match.group("dev_n") is not None:
            phase, number = "dev", int(match.group("dev_n"))
        else:
            phase, number = None, 0
        return cls(release, phase, number, text)

    @property
    def is_prerelease(self) -> bool:
        return self.phase in ("dev", "a", "b", "rc")

    @property
    def tag(self) -> str:
        return f"v{self}"

    def _key(self) -> tuple:
        return (self.release, _PHASE[self.phase], self.number)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Version) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __lt__(self, other: Version) -> bool:
        return self._key() < other._key()

    def __str__(self) -> str:
        return self.text or ".".join(str(p) for p in self.release)


# --------------------------------------------------------------------------- #
# Findings
# --------------------------------------------------------------------------- #


@dataclass
class Findings:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def error(self, where: str, message: str, line: int | None = None) -> None:
        self.errors.append(self._format(where, message, line, "error"))

    def warning(self, where: str, message: str, line: int | None = None) -> None:
        self.warnings.append(self._format(where, message, line, "warning"))

    @staticmethod
    def _format(where: str, message: str, line: int | None, level: str) -> str:
        loc = f"{where}:{line}" if line else where
        if os.environ.get("GITHUB_ACTIONS"):
            # Surfaces as an annotation on the pull request's files tab.
            attrs = f"file={where}" + (f",line={line}" if line else "")
            print(f"::{level} {attrs}::{message}")
        return f"{level}: {loc}: {message}"

    def emit(self, stream=None) -> None:
        stream = stream or sys.stdout
        for text in self.errors + self.warnings:
            print(text, file=stream)


# --------------------------------------------------------------------------- #
# The version string
# --------------------------------------------------------------------------- #


def read_version_text(text: str) -> str:
    match = VERSION_LINE_RE.search(text)
    if not match:
        raise ValueError(f"no __version__ assignment in {INIT_FILE}")
    return match.group("ver")


def read_version(root: Path) -> str:
    return read_version_text((root / INIT_FILE).read_text(encoding="utf-8"))


def write_version(root: Path, number: str) -> None:
    path = root / INIT_FILE
    text = path.read_text(encoding="utf-8")
    new_text, count = VERSION_LINE_RE.subn(lambda m: f"{m['prefix']}{number}{m['suffix']}", text)
    if count != 1:
        raise ValueError(f"expected exactly one __version__ assignment in {INIT_FILE}, found {count}")
    path.write_text(new_text, encoding="utf-8")


# --------------------------------------------------------------------------- #
# The changelog
# --------------------------------------------------------------------------- #


def changelog_headings(text: str) -> list[tuple[str, str | None, int]]:
    return [
        (m.group("version"), m.group("date"), text.count("\n", 0, m.start()) + 1)
        for m in CHANGELOG_HEADING_RE.finditer(text)
    ]


def changelog_section(text: str, version: str) -> str | None:
    """The body of the ``## [version]`` section, without trailing link definitions."""
    headings = list(CHANGELOG_HEADING_RE.finditer(text))
    for i, match in enumerate(headings):
        if match.group("version") != version:
            continue
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        lines = text[match.end() : end].strip("\n").split("\n")
        while lines and (not lines[-1].strip() or REF_DEF_RE.match(lines[-1])):
            lines.pop()
        return "\n".join(lines).strip()
    return None


def check_changelog(text: str, version: str | None, findings: Findings) -> None:
    seen_release = False
    released: list[tuple[Version, int]] = []
    for heading, date, line in changelog_headings(text):
        if heading == UNRELEASED:
            if seen_release:
                findings.error(CHANGELOG, "[Unreleased] must come before every version section", line)
            continue
        seen_release = True
        try:
            parsed = Version.parse(heading)
        except ValueError as exc:
            findings.error(CHANGELOG, str(exc), line)
            continue
        if not date:
            findings.error(CHANGELOG, f"section [{heading}] needs a date: '## [{heading}] - YYYY-MM-DD'", line)
        released.append((parsed, line))
    for (newer, _), (older, line) in zip(released, released[1:]):
        if not older < newer:
            findings.error(CHANGELOG, f"versions must be listed newest first ({older} after {newer})", line)
    if not released:
        findings.error(CHANGELOG, "no version sections; add '## [x.y.z] - YYYY-MM-DD'")
        return
    if version and VERSION_RE.match(version):
        latest, line = released[0]
        if latest != Version.parse(version):
            findings.error(
                CHANGELOG,
                f"latest section is [{latest}] but {INIT_FILE} says {version}; "
                f"add '## [{version}] - YYYY-MM-DD' describing the change",
                line,
            )


def promote_unreleased(text: str, version: str, date: str) -> str:
    """Turn ``## [Unreleased]`` into ``## [version] - date`` and open a fresh,
    empty ``[Unreleased]`` above it. Without an [Unreleased] section, insert
    an empty version section above the newest one for the author to fill in."""
    heading = f"## [{version}] - {date}"
    unreleased = re.search(r"^## \[Unreleased\][ \t]*$", text, re.MULTILINE)
    if unreleased:
        return text[: unreleased.start()] + f"## [{UNRELEASED}]\n\n{heading}" + text[unreleased.end() :]
    first = CHANGELOG_HEADING_RE.search(text)
    stub = f"## [{UNRELEASED}]\n\n{heading}\n\n### Changed\n\n- Describe the change.\n\n"
    if first:
        return text[: first.start()] + stub + text[first.start() :]
    return text.rstrip("\n") + "\n\n" + stub.rstrip("\n") + "\n"


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #


def validate(root: Path) -> tuple[str | None, Findings]:
    findings = Findings()
    try:
        version = read_version(root)
    except (OSError, ValueError) as exc:
        findings.error(INIT_FILE, str(exc))
        version = None
    if version is not None:
        try:
            Version.parse(version)
        except ValueError as exc:
            findings.error(INIT_FILE, str(exc))
    log = root / CHANGELOG
    if not log.is_file():
        findings.error(CHANGELOG, "missing; see docs/versioning-and-releases.md")
    else:
        check_changelog(log.read_text(encoding="utf-8"), version, findings)
    return version, findings


# --------------------------------------------------------------------------- #
# The version gate
# --------------------------------------------------------------------------- #


class GitError(RuntimeError):
    pass


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip() or 'failed'}")
    return result.stdout


def changed_files(root: Path, base: str) -> tuple[str, list[str]]:
    merge_base = git(root, "merge-base", base, "HEAD").strip()
    tracked = git(root, "diff", "--name-only", merge_base).split("\n")
    untracked = git(root, "ls-files", "--others", "--exclude-standard").split("\n")
    return merge_base, sorted({f for f in tracked + untracked if f})


def _shipped_pyproject(text: str) -> dict | None:
    try:
        import tomllib
    except ImportError:  # Python 3.10: treat any edit as shipped
        return None
    data = tomllib.loads(text)
    tools = data.get("tool", {})
    return {
        **{k: data.get(k) for k in PYPROJECT_SHIPPED_KEYS},
        **{f"tool.{k}": tools.get(k) for k in PYPROJECT_SHIPPED_TOOLS},
    }


def pyproject_ships(root: Path, merge_base: str) -> bool:
    """Whether a pyproject.toml edit changes what gets built."""
    try:
        before = git(root, "show", f"{merge_base}:{PYPROJECT}")
    except GitError:
        return True
    after = (root / PYPROJECT).read_text(encoding="utf-8")
    try:
        old, new = _shipped_pyproject(before), _shipped_pyproject(after)
    except ValueError:  # unparsable TOML: let the build fail loudly, and gate it
        return True
    return old is None or old != new


def shipped(root: Path, merge_base: str, changed: list[str]) -> list[str]:
    out = []
    for path in changed:
        if path.startswith(SHIPPED_PREFIXES) or path in SHIPPED_FILES:
            out.append(path)
        elif path == PYPROJECT and pyproject_ships(root, merge_base):
            out.append(path)
    return out


def check_versions(root: Path, base: str) -> tuple[list[str], Findings]:
    findings = Findings()
    merge_base, changed = changed_files(root, base)
    files = shipped(root, merge_base, changed)
    if not files:
        return ["no shipped files changed; no release needed"], findings
    report = [f"{len(files)} shipped file(s) changed: {', '.join(files[:5])}" + (" …" if len(files) > 5 else "")]
    try:
        head = Version.parse(read_version(root))
    except ValueError as exc:
        findings.error(INIT_FILE, str(exc))
        return report, findings
    try:
        previous = Version.parse(read_version_text(git(root, "show", f"{merge_base}:{INIT_FILE}")))
    except (GitError, ValueError) as exc:
        findings.warning(INIT_FILE, f"could not read the base version ({exc}); skipping the bump check")
    else:
        if head > previous:
            report.append(f"beans: {previous} -> {head}")
        else:
            findings.error(
                INIT_FILE,
                f"shipped files changed but __version__ is still {head} (base {previous}); "
                "bump it per docs/versioning-and-releases.md",
                1,
            )
            report.append(f"beans: {previous} -> {head} (needs a bump)")
    if head.tag in set(git(root, "tag", "--list").split()):
        findings.error(INIT_FILE, f"{head.tag} is already released; choose a version above it", 1)
    log = root / CHANGELOG
    section = changelog_section(log.read_text(encoding="utf-8"), str(head)) if log.is_file() else None
    if section is None:
        findings.error(CHANGELOG, f"add a '## [{head}] - YYYY-MM-DD' section for this change")
    elif not section:
        findings.error(CHANGELOG, f"section [{head}] is empty; say what changed (it becomes the release notes)")
    return report, findings


# --------------------------------------------------------------------------- #
# Releasing
# --------------------------------------------------------------------------- #


def is_released(root: Path, version: Version) -> bool:
    return version.tag in set(git(root, "tag", "--list").split())


def release_notes(root: Path, version: Version) -> str:
    section = changelog_section((root / CHANGELOG).read_text(encoding="utf-8"), str(version))
    notes = section or "See CHANGELOG.md."
    return notes + (
        f"\n\n---\n\nInstall or upgrade with `pip install --upgrade {PYPI_PROJECT}=={version}`. "
        f"Published on [PyPI](https://pypi.org/project/{PYPI_PROJECT}/{version}/)."
    )


def write_checksums(assets: list[Path]) -> list[Path]:
    out = []
    for asset in assets:
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()
        path = asset.with_name(asset.name + ".sha256")
        path.write_text(f"{digest}  {asset.name}\n", encoding="utf-8")
        out.append(path)
    return out


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def cmd_show(args) -> int:
    print(read_version(args.root))
    return 0


def cmd_validate(args) -> int:
    version, findings = validate(args.root)
    findings.emit()
    if findings.errors:
        return 1
    print(f"beans {version}: {INIT_FILE} and {CHANGELOG} agree")
    return 0


def cmd_check_versions(args) -> int:
    try:
        report, findings = check_versions(args.root, args.base)
    except GitError as exc:
        print(f"error: {exc}\nFetch the base branch with full history (actions/checkout fetch-depth: 0).")
        return 1
    for line in report:
        print(line)
    findings.emit()
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("### Version\n\n" + "\n".join(f"- {line}" for line in report) + "\n")
    return 1 if findings.errors else 0


def cmd_bump(args) -> int:
    try:
        new = Version.parse(args.version.removeprefix("v"))
        current = Version.parse(read_version(args.root))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not new > current:
        print(f"error: {new} is not above the current version {current}", file=sys.stderr)
        return 2
    log = args.root / CHANGELOG
    text = log.read_text(encoding="utf-8")
    if changelog_section(text, str(new)) is None:
        log.write_text(promote_unreleased(text, str(new), args.date), encoding="utf-8")
        print(f"{CHANGELOG}: [{UNRELEASED}] is now [{new}] - {args.date}")
    write_version(args.root, str(new))
    print(f"{INIT_FILE}: {current} -> {new}")
    print("Review the changelog section, then commit it with your change. Merging to main releases it.")
    return 0


def cmd_notes(args) -> int:
    version = args.version or read_version(args.root)
    section = changelog_section((args.root / CHANGELOG).read_text(encoding="utf-8"), version)
    if section is None:
        print(f"no changelog section for {version}", file=sys.stderr)
        return 1
    print(section)
    return 0


def cmd_plan(args) -> int:
    version, findings = validate(args.root)
    if findings.errors:
        findings.emit()
        print("refusing to plan a release with validation errors")
        return 1
    parsed = Version.parse(version)
    pending = not is_released(args.root, parsed)
    if pending:
        kind = "pre-release" if parsed.is_prerelease else "release"
        print(f"would release {parsed.tag} ({kind}) to PyPI and GitHub")
    else:
        print(f"{parsed.tag} is already released; nothing to do")
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write(
                f"release={'true' if pending else 'false'}\n"
                f"version={parsed}\ntag={parsed.tag}\n"
                f"prerelease={'true' if parsed.is_prerelease else 'false'}\n"
            )
    return 0


def cmd_publish_github(args) -> int:
    version, findings = validate(args.root)
    if findings.errors:
        findings.emit()
        print("refusing to release with validation errors")
        return 1
    parsed = Version.parse(version)
    if is_released(args.root, parsed):
        print(f"{parsed.tag} is already released; nothing to do")
        return 0
    assets = [Path(a) for a in args.assets]
    missing = [str(a) for a in assets if not a.is_file()]
    if missing:
        print(f"error: missing asset(s): {', '.join(missing)}", file=sys.stderr)
        return 1
    target = os.environ.get("GITHUB_SHA") or git(args.root, "rev-parse", "HEAD").strip()
    command = ["gh", "release", "create", parsed.tag, "--title", f"beans {parsed.tag}", "--target", target]
    if parsed.is_prerelease:
        command.append("--prerelease")
    notes = release_notes(args.root, parsed)
    if args.dry_run:
        print(f"would release {parsed.tag} from {target[:12]} with {len(assets)} asset(s) and checksums")
        print("  " + " ".join(command))
        print("  notes:\n    " + notes.replace("\n", "\n    "))
        return 0
    checksums = write_checksums(assets)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(notes)
    try:
        subprocess.run(
            [*command, "--notes-file", fh.name, *map(str, assets), *map(str, checksums)],
            check=True,
        )
    finally:
        os.unlink(fh.name)
    print(f"released {parsed.tag}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="release", description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True, metavar="subcommand")

    p = sub.add_parser("show", help="print the current version")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("validate", help="check __version__ and CHANGELOG.md agree")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("check-versions", help="require a bump and changelog entry for shipped changes")
    p.add_argument("--base", default="origin/main", help="branch to compare with (default: origin/main)")
    p.set_defaults(func=cmd_check_versions)

    p = sub.add_parser("bump", help="set __version__ and promote [Unreleased] in CHANGELOG.md")
    p.add_argument("version", help="the new version, e.g. 1.3.0 or 1.3.0rc1 (a leading v is accepted)")
    p.add_argument("--date", default=dt.date.today().isoformat(), help="section date (default: today)")
    p.set_defaults(func=cmd_bump)

    p = sub.add_parser("notes", help="print a version's changelog section")
    p.add_argument("version", nargs="?", help="default: the current version")
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser("plan", help="say whether the current version still needs releasing")
    p.add_argument("--github-output", metavar="PATH", help="also write step outputs to this file")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("publish-github", help="create the tag and GitHub release for the current version")
    p.add_argument("assets", nargs="*", help="files to attach (the built distributions)")
    p.add_argument("--dry-run", action="store_true", help="print what would be released")
    p.set_defaults(func=cmd_publish_github)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
