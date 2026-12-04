"""Tests for scripts/release.py: the version gate, the changelog rules and the
release plan.

Most tests build a throwaway git repository in tmp_path shaped like beans
(beans/__init__.py, CHANGELOG.md, pyproject.toml), so they do not depend on the
real history. test_repository_is_valid checks the real repository.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("release", ROOT / "scripts" / "release.py")
release = importlib.util.module_from_spec(_SPEC)
sys.modules["release"] = release  # dataclasses resolve annotations through it
_SPEC.loader.exec_module(release)
Version = release.Version

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

CHANGELOG = """# Changelog

## [Unreleased]

## [{version}] - 2026-01-01

### Added

- Something.
"""

PYPROJECT = """[build-system]
requires = ["setuptools>=68"]

[project]
name = "beans-ledger"
dynamic = ["version"]

[tool.setuptools.dynamic]
version = {{ attr = "beans.__version__" }}

[tool.pytest.ini_options]
testpaths = ["{tests}"]
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    write(tmp_path / "beans" / "__init__.py", '"""beans."""\n\n__version__ = "1.0.0"\n')
    write(tmp_path / "beans" / "cli.py", "def main():\n    return 0\n")
    write(tmp_path / "CHANGELOG.md", CHANGELOG.format(version="1.0.0"))
    write(tmp_path / "pyproject.toml", PYPROJECT.format(tests="tests"))
    write(tmp_path / "README.md", "# beans\n")
    write(tmp_path / "docs" / "MANUAL.md", "# Manual\n")
    write(tmp_path / "LICENSE", "MIT\n")
    return tmp_path


def init_git(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "tag.gpgsign", "false")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    git(root, "checkout", "-q", "-b", "feature")


def set_version(root: Path, version: str) -> None:
    release.write_version(root, version)


def add_section(root: Path, version: str, body: str = "### Fixed\n\n- A bug.") -> None:
    log = root / "CHANGELOG.md"
    log.write_text(
        log.read_text().replace("## [Unreleased]\n", f"## [Unreleased]\n\n## [{version}] - 2026-02-01\n\n{body}\n")
    )


def messages(findings) -> str:
    return "\n".join(findings.errors)


# --------------------------------------------------------------------------- #
# Versions
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "lower,higher",
    [
        ("1.0.0", "1.0.1"),
        ("1.0.9", "1.1.0"),
        ("1.9.9", "2.0.0"),
        ("1.2.0", "1.10.0"),
        ("1.0.0.dev1", "1.0.0a1"),
        ("1.0.0a1", "1.0.0a2"),
        ("1.0.0a2", "1.0.0b1"),
        ("1.0.0b1", "1.0.0rc1"),
        ("1.0.0rc1", "1.0.0rc2"),
        ("1.0.0rc2", "1.0.0"),
        ("1.0.0", "1.0.0.post1"),
        ("1.0.0.post1", "1.0.1.dev1"),
    ],
)
def test_pep440_precedence(lower, higher):
    assert Version.parse(lower) < Version.parse(higher)
    assert not Version.parse(higher) < Version.parse(lower)


@pytest.mark.parametrize(
    "bad",
    ["", "1.2", "1", "v1.2.3", "1.2.3.4", "01.2.3", "1.2.3-rc.1", "1.2.3rc", "1.2.3c1", "1.2.3rc1.post1"],
)
def test_invalid_versions(bad):
    with pytest.raises(ValueError):
        Version.parse(bad)


@pytest.mark.parametrize(
    "text,pre",
    [("1.2.3", False), ("1.2.3.post1", False), ("1.2.3rc1", True), ("1.2.3b2", True), ("1.2.3.dev1", True)],
)
def test_prerelease_and_tag(text, pre):
    version = Version.parse(text)
    assert version.is_prerelease is pre
    assert version.tag == f"v{text}"
    assert str(version) == text


# --------------------------------------------------------------------------- #
# The changelog
# --------------------------------------------------------------------------- #


def test_valid_repository(repo):
    version, findings = release.validate(repo)
    assert version == "1.0.0"
    assert not findings.errors


def test_changelog_must_match_version(repo):
    set_version(repo, "1.1.0")
    _, findings = release.validate(repo)
    assert "latest section is [1.0.0] but beans/__init__.py says 1.1.0" in messages(findings)


def test_changelog_order_dates_and_unreleased(repo):
    write(
        repo / "CHANGELOG.md",
        "# Changelog\n\n## [0.9.0] - 2025-01-01\n\n## [Unreleased]\n\n## [1.0.0]\n",
    )
    _, findings = release.validate(repo)
    text = messages(findings)
    assert "[Unreleased] must come before every version section" in text
    assert "section [1.0.0] needs a date" in text
    assert "newest first (1.0.0 after 0.9.0)" in text


def test_missing_changelog(repo):
    (repo / "CHANGELOG.md").unlink()
    _, findings = release.validate(repo)
    assert "CHANGELOG.md: missing" in messages(findings)


def test_changelog_section_extraction():
    text = (
        "# Changelog\n\n## [Unreleased]\n\n## [1.1.0] - 2026-02-01\n\n### Added\n\n- New.\n\n"
        "## [1.0.0] - 2026-01-01\n\n- Old.\n\n[1.0.0]: https://example.com\n"
    )
    assert release.changelog_section(text, "1.1.0") == "### Added\n\n- New."
    assert release.changelog_section(text, "1.0.0") == "- Old."
    assert release.changelog_section(text, "Unreleased") == ""
    assert release.changelog_section(text, "2.0.0") is None


def test_promote_unreleased_keeps_notes_and_reopens():
    text = "# Changelog\n\n## [Unreleased]\n\n### Fixed\n\n- A bug.\n\n## [1.0.0] - 2026-01-01\n\n- Old.\n"
    out = release.promote_unreleased(text, "1.0.1", "2026-02-01")
    assert out.startswith("# Changelog\n\n## [Unreleased]\n\n## [1.0.1] - 2026-02-01\n\n### Fixed\n\n- A bug.\n")
    assert release.changelog_section(out, "1.0.1") == "### Fixed\n\n- A bug."


def test_bump_edits_version_and_changelog(repo, capsys):
    log = repo / "CHANGELOG.md"
    log.write_text(log.read_text().replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n\n- A bug.\n"))
    assert release.main(["--root", str(repo), "bump", "v1.0.1", "--date", "2026-02-01"]) == 0
    assert release.read_version(repo) == "1.0.1"
    _, findings = release.validate(repo)
    assert not findings.errors
    assert release.changelog_section(log.read_text(), "1.0.1") == "### Fixed\n\n- A bug."


def test_bump_refuses_to_go_backwards(repo):
    assert release.main(["--root", str(repo), "bump", "1.0.0"]) == 2
    assert release.main(["--root", str(repo), "bump", "0.9.0"]) == 2
    assert release.read_version(repo) == "1.0.0"


# --------------------------------------------------------------------------- #
# The version gate
# --------------------------------------------------------------------------- #


@needs_git
def test_shipped_change_requires_bump_and_changelog(repo):
    init_git(repo)
    write(repo / "beans" / "cli.py", "def main():\n    return 1\n")
    report, findings = release.check_versions(repo, "main")
    assert "__version__ is still 1.0.0 (base 1.0.0); bump it" in messages(findings)

    set_version(repo, "1.0.1")
    report, findings = release.check_versions(repo, "main")
    assert "add a '## [1.0.1] - YYYY-MM-DD' section" in messages(findings)

    add_section(repo, "1.0.1")
    report, findings = release.check_versions(repo, "main")
    assert not findings.errors
    assert "beans: 1.0.0 -> 1.0.1" in report


@needs_git
def test_empty_changelog_section_is_refused(repo):
    init_git(repo)
    set_version(repo, "1.0.1")
    add_section(repo, "1.0.1", body="")
    _, findings = release.check_versions(repo, "main")
    assert "section [1.0.1] is empty" in messages(findings)


@needs_git
@pytest.mark.parametrize("path", ["README.md", "CHANGELOG.md", "docs/MANUAL.md", "tests/test_x.py"])
def test_human_and_test_files_need_no_release(repo, path):
    init_git(repo)
    write(repo / path, "edited\n")
    report, findings = release.check_versions(repo, "main")
    assert not findings.errors
    assert report == ["no shipped files changed; no release needed"]


@needs_git
def test_new_file_in_package_is_shipped(repo):
    init_git(repo)
    write(repo / "beans" / "new.py", "X = 1\n")  # untracked, not yet committed
    _, findings = release.check_versions(repo, "main")
    assert "bump it" in messages(findings)


@needs_git
def test_pyproject_tool_config_is_not_shipped(repo):
    pytest.importorskip("tomllib")
    init_git(repo)
    write(repo / "pyproject.toml", PYPROJECT.format(tests="tests2"))
    report, findings = release.check_versions(repo, "main")
    assert not findings.errors
    assert report == ["no shipped files changed; no release needed"]


@needs_git
def test_pyproject_metadata_is_shipped(repo):
    init_git(repo)
    write(repo / "pyproject.toml", PYPROJECT.format(tests="tests").replace("beans-ledger", "beans-ledger2"))
    _, findings = release.check_versions(repo, "main")
    assert "bump it" in messages(findings)


@needs_git
def test_version_already_tagged_is_refused(repo):
    init_git(repo)
    git(repo, "tag", "v1.0.1")
    set_version(repo, "1.0.1")
    add_section(repo, "1.0.1")
    _, findings = release.check_versions(repo, "main")
    assert "v1.0.1 is already released" in messages(findings)


@needs_git
def test_base_ahead_of_branch_is_refused(repo):
    # main released 1.1.0 while this branch was open with 1.0.1.
    init_git(repo)
    set_version(repo, "1.0.1")
    add_section(repo, "1.0.1")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fix")
    git(repo, "checkout", "-q", "main")
    set_version(repo, "1.1.0")
    add_section(repo, "1.1.0")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release 1.1.0")
    git(repo, "checkout", "-q", "feature")
    git(repo, "merge", "-q", "-X", "ours", "main", "-m", "merge main")
    _, findings = release.check_versions(repo, "main")
    assert "__version__ is still 1.0.1 (base 1.1.0); bump it" in messages(findings)


# --------------------------------------------------------------------------- #
# Planning and publishing
# --------------------------------------------------------------------------- #


@needs_git
def test_plan_is_idempotent(repo, tmp_path, capsys):
    init_git(repo)
    out = tmp_path / "out.txt"
    assert release.main(["--root", str(repo), "plan", "--github-output", str(out)]) == 0
    assert "release=true\nversion=1.0.0\ntag=v1.0.0\nprerelease=false\n" == out.read_text()

    git(repo, "tag", "v1.0.0")
    out.unlink()
    assert release.main(["--root", str(repo), "plan", "--github-output", str(out)]) == 0
    assert out.read_text().startswith("release=false\n")
    assert "already released" in capsys.readouterr().out


@needs_git
def test_plan_marks_prereleases(repo, tmp_path):
    init_git(repo)
    set_version(repo, "1.1.0rc1")
    add_section(repo, "1.1.0rc1")
    out = tmp_path / "out.txt"
    assert release.main(["--root", str(repo), "plan", "--github-output", str(out)]) == 0
    assert "prerelease=true" in out.read_text()


@needs_git
def test_plan_refuses_invalid_state(repo, capsys):
    init_git(repo)
    set_version(repo, "1.1.0")  # no changelog section
    assert release.main(["--root", str(repo), "plan"]) == 1
    assert "refusing" in capsys.readouterr().out


@needs_git
def test_publish_github_dry_run(repo, capsys):
    init_git(repo)
    wheel = write(repo / "dist" / "beans_ledger-1.0.0-py3-none-any.whl", "wheel")
    argv = ["--root", str(repo), "publish-github", "--dry-run", str(wheel)]
    assert release.main(argv) == 0
    out = capsys.readouterr().out
    assert "would release v1.0.0" in out
    assert "gh release create v1.0.0 --title beans v1.0.0 --target" in out
    assert "- Something." in out
    assert "pip install --upgrade beans-ledger==1.0.0" in out
    assert not list((repo / "dist").glob("*.sha256"))  # a dry run writes nothing


@needs_git
def test_publish_github_skips_a_released_version(repo, capsys, monkeypatch):
    init_git(repo)
    git(repo, "tag", "v1.0.0")
    real_run = subprocess.run

    def no_gh(cmd, *args, **kwargs):
        assert cmd[0] != "gh", "a released version must not be released again"
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(release.subprocess, "run", no_gh)
    assert release.main(["--root", str(repo), "publish-github", "missing.whl"]) == 0
    assert "already released" in capsys.readouterr().out


def test_checksums(tmp_path):
    asset = write(tmp_path / "a.whl", "abc")
    (checksum,) = release.write_checksums([asset])
    assert checksum.read_text() == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  a.whl\n"
    )


# --------------------------------------------------------------------------- #
# The real repository
# --------------------------------------------------------------------------- #


def test_repository_is_valid():
    version, findings = release.validate(ROOT)
    assert not findings.errors, findings.errors
    import beans

    assert beans.__version__ == version
