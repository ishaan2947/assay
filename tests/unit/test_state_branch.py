"""The branch that holds the permanent record: started once, only ever added to."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "tools" / "state-branch.sh"
ME = ("-c", "user.name=Demo", "-c", "user.email=demo@example.com", "-c", "init.defaultBranch=main")
QUIET = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}


def bash() -> str:
    """On Windows plain "bash" may be a Linux subsystem. Git brings the one that works here."""
    if sys.platform != "win32":
        return "bash"
    around = Path(shutil.which("git") or "").parents
    return str(next(p / "bin" / "bash.exe" for p in around if (p / "bin" / "bash.exe").exists()))


def call(*args: str, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        args, cwd=cwd, check=check, capture_output=True, text=True, env={**os.environ, **QUIET}
    )


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A repository on a server, with the code on main and no record yet."""
    server, work = tmp_path / "server.git", tmp_path / "first"
    call("git", *ME, "init", "--quiet", "--bare", str(server), cwd=tmp_path)
    call("git", *ME, "clone", "--quiet", str(server), str(work), cwd=tmp_path)
    (work / "tools").mkdir()
    shutil.copy(SCRIPT, work / "tools")
    (work / ".gitignore").write_text("/state/\n")
    call("git", "add", "--all", cwd=work)
    call("git", *ME, "commit", "--quiet", "--message", "Code", cwd=work)
    call("git", "push", "--quiet", "origin", "HEAD:main", cwd=work)
    return server


def clone(origin: Path, name: str) -> Path:
    """As shallow as the one GitHub gives a workflow, and knowing of no branch but main."""
    shallow = ("--depth", "1", "--branch", "main")
    call("git", "clone", "--quiet", *shallow, origin.as_uri(), name, cwd=origin.parent)
    return origin.parent / name


def script(work: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return call(bash(), "tools/state-branch.sh", *args, cwd=work, check=check)


def test_the_record_survives_from_one_run_to_the_next(origin: Path) -> None:
    monday = clone(origin, "monday")
    script(monday, "open")
    (monday / "state" / "ledger.jsonl").write_text("one\n")
    assert "saved" in script(monday, "save", "Monday").stdout
    assert "has not changed" in script(monday, "save", "Monday again").stdout

    tuesday = clone(origin, "tuesday")
    script(tuesday, "open")
    assert (tuesday / "state" / "ledger.jsonl").read_text() == "one\n"
    assert "ASSAY's record" in (tuesday / "state" / "README.md").read_text("utf-8")
    (tuesday / "state" / "ledger.jsonl").write_text("one\ntwo\n")
    script(tuesday, "save", "Tuesday")

    # On the server the past is complete, and neither the code nor its history came along.
    log = call("git", "log", "--format=%s %an", "state", "--", cwd=origin).stdout
    assert log.splitlines() == ["Tuesday github-actions[bot]", "Monday github-actions[bot]"]
    files = call("git", "ls-tree", "-r", "--name-only", "state", cwd=origin).stdout
    assert files.split() == ["README.md", "ledger.jsonl"]


def test_two_runs_can_never_overwrite_each_other(origin: Path) -> None:
    first = clone(origin, "one")
    script(first, "open")
    script(first, "save", "Start")
    left, right = clone(origin, "left"), clone(origin, "right")
    for work in (left, right):
        script(work, "open")
        (work / "state" / "ledger.jsonl").write_text(work.name)
    script(left, "save", "Left")
    assert script(right, "save", "Right", check=False).returncode != 0
    after = clone(origin, "after")
    script(after, "open")
    assert (after / "state" / "ledger.jsonl").read_text() == "left"


def test_an_unreachable_server_is_not_mistaken_for_a_fresh_start(origin: Path) -> None:
    work = clone(origin, "work")
    call("git", "remote", "set-url", "origin", str(origin.parent / "gone.git"), cwd=work)
    done = script(work, "open", check=False)
    assert done.returncode != 0
    assert not (work / "state").exists()
