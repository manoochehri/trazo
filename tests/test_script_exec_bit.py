"""Scripts that run directly must keep their executable bit in git (issue #390).

A file mode is part of the git tree. A script committed as 100644 is unrunnable on a clone
(`permission denied`) even when its shebang is correct, which is what the owner hit on
scripts/*.sh. The checks read the git index, so they test what is committed, not the local disk.

  - every tracked file under scripts/ that starts with a shebang is mode 100755;
  - every tracked file under scripts/ that the Makefile, a workflow or another script runs as a
    command (a line that starts with its path, with no interpreter in front) is mode 100755.

A file run through an interpreter (`python3 scripts/x.py`) does not need the bit, so it is not
required to have it. The parser is line based: a continuation line of a shell file list that
starts with a script path also counts as a command. For the scripts that matters to, that is
harmless, because the owner runs them directly too (AGENTS.md, CLAUDE.md).
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXECUTABLE_MODE = "100755"
# Leading tokens that can sit in front of a command on the same line: YAML `run:`, list dashes,
# shell chaining and grouping, and `then`/`do`/`exec`. An interpreter word is not in this list,
# so `python3 scripts/x.py` is not a direct command.
LEADING = re.compile(r"^(?:run:|- |&&|\|\||\||;|\$\(|then |do |exec )\s*")
COMMAND = re.compile(r"^(?:\./)?(scripts/[\w./-]+)")


def tracked_modes() -> dict[str, str]:
    listing = subprocess.run(  # noqa: S603 - fixed git argv, run in this repository
        ["git", "ls-files", "-s", "--", "scripts"],  # noqa: S607 - git from PATH, as other tests do
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    modes: dict[str, str] = {}
    for line in listing.splitlines():
        meta, path = line.split("\t", 1)
        modes[path] = meta.split()[0]
    return modes


def has_shebang(path: Path) -> bool:
    return path.is_file() and path.read_bytes()[:2] == b"#!"


def command_paths(text: str) -> set[str]:
    """Return the scripts/ paths a block of text runs as a command (not through an interpreter)."""
    found: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        while True:
            rest = LEADING.sub("", line, count=1)
            if rest == line:
                break
            line = rest
        match = COMMAND.match(line)
        if match:
            found.add(match.group(1))
    return found


def test_command_parser_reads_direct_invocations_only():
    sample = (
        'run: scripts/ci_green.sh "$SHA"\n'
        "  scripts/release.sh\n"
        "\tscripts/changelog.sh $(if $(VERSION),--version $(VERSION),)\n"
        "  python3 scripts/audit_merges.py\n"
        "  uv run python scripts/docs_check.py --wrapup\n"
        "  bash scripts/install.sh\n"
        "# scripts/commented_out.sh\n"
    )
    assert command_paths(sample) == {
        "scripts/ci_green.sh",
        "scripts/release.sh",
        "scripts/changelog.sh",
    }


def test_shebang_scripts_are_committed_executable():
    modes = tracked_modes()
    shebang = sorted(p for p in modes if has_shebang(ROOT / p))
    assert "scripts/install.sh" in shebang, "parser found no shebang scripts; the check is vacuous"
    not_executable = [p for p in shebang if modes[p] != EXECUTABLE_MODE]
    assert not not_executable, (
        "these scripts start with a shebang but are committed without the executable bit "
        f"(git mode is not {EXECUTABLE_MODE}), so a clone gets 'permission denied': "
        + ", ".join(not_executable)
        + ". Fix with `git update-index --chmod=+x FILE`."
    )


def test_scripts_run_as_commands_are_committed_executable():
    modes = tracked_modes()
    sources = [ROOT / "Makefile", *sorted((ROOT / ".github" / "workflows").glob("*.yml"))]
    sources += [ROOT / p for p in modes]
    run_by: dict[str, str] = {}
    for source in sources:
        if not source.is_file():
            continue
        text = source.read_text(encoding="utf-8", errors="replace")
        for path in command_paths(text):
            if path in modes:
                run_by.setdefault(path, str(source.relative_to(ROOT)))
    assert "scripts/release.sh" in run_by, "parser found no direct invocation; the check is vacuous"
    not_executable = {
        path: source for path, source in sorted(run_by.items()) if modes[path] != EXECUTABLE_MODE
    }
    assert not not_executable, (
        "these scripts are run as commands but are committed without the executable bit "
        f"(git mode is not {EXECUTABLE_MODE}): "
        + "; ".join(f"{path} (run from {source})" for path, source in not_executable.items())
        + ". Fix with `git update-index --chmod=+x FILE`."
    )
