"""Upgrades keep the scripts and the workflows that call them in step (#435, #436).

Field report: an upgrade left an old scripts/report_verdict.py next to a new report.yml, and a
documented download landed on a host's own install.sh. Every test uses a temp host repository and
a local bare source with two tags, so nothing touches the network.
"""

# ruff: noqa: S603, S607
import shutil

import pytest

from test_install import INSTALL, git, make_host, make_source, manifest_lines, run

SCRIPT = "scripts/report_verdict.py"
OLD_STUB = "import sys\nprint('state=success')\nsys.exit(0)\n"
MODES = ("--plan-status", "--sensitive-git-diff", "--sensitive")


def old_release(src, tag):
    """v0.1.0 ships a report_verdict.py that predates the modes the workflows call."""
    if tag == "v0.1.0":
        (src / "harness" / SCRIPT).write_text(OLD_STUB)


@pytest.fixture
def source(tmp_path):
    return make_source(tmp_path, tags=("v0.1.0", "v0.2.0"), mutate=old_release)


@pytest.fixture
def host(tmp_path):
    h = make_host(tmp_path)
    git(h, "remote", "add", "origin", "https://github.com/acme/widgets.git")
    return h


def install_old(host, source):
    """The old script cannot serve the new workflows, so installing v0.1.0 fails the self-check."""
    r = run(host, "install", "v0.1.0", source=source, check=False)
    assert r.returncode != 0
    return r


def new_text():
    from test_install import REPO_ROOT

    return (REPO_ROOT / "src" / "harness" / SCRIPT).read_text()


def test_untouched_older_script_is_updated(host, source):
    install_old(host, source)
    assert (host / SCRIPT).read_text() == OLD_STUB
    r = run(host, "upgrade", "v0.2.0", source=source)
    assert (host / SCRIPT).read_text() == new_text()
    assert "ATTENTION" not in r.stderr
    assert "self-check: scripts/report_verdict.py answers every mode" in r.stdout


def test_untouched_older_script_without_a_manifest_entry_is_updated(host, source):
    """A copy placed before the manifest tracked harness files is told apart by the old tag."""
    install_old(host, source)
    m = host / ".trazo" / "INSTALLED"
    m.write_text("".join(ln + "\n" for ln in manifest_lines(host) if not ln.endswith(SCRIPT)))
    r = run(host, "upgrade", "v0.2.0", source=source)
    assert (host / SCRIPT).read_text() == new_text()
    assert "ATTENTION" not in r.stderr


def test_edited_old_script_is_kept_with_the_block_and_a_failing_exit(host, source):
    install_old(host, source)
    (host / SCRIPT).write_text(OLD_STUB + "# host edit\n")
    r = run(host, "upgrade", "v0.2.0", source=source, check=False)
    assert (host / SCRIPT).read_text() == OLD_STUB + "# host edit\n"
    assert r.returncode != 0
    assert "ATTENTION: a script is out of step" in r.stderr
    assert SCRIPT in r.stderr
    assert ".github/workflows/report.yml" in r.stderr
    for mode in MODES:
        assert mode in r.stderr
    assert f"git -C '{source}' show 'v0.2.0:src/harness/{SCRIPT}'" in r.stderr
    assert "--- " in r.stderr and "+++ " in r.stderr  # the diff
    assert "self-check FAILED" in r.stderr


def test_edited_but_capable_script_prints_the_block_and_exits_zero(host, source):
    run(host, "install", "v0.2.0", source=source)
    (host / SCRIPT).write_text(new_text() + "# host edit\n")
    git_fix = run(host, "upgrade", "v0.2.0", source=source, check=False)
    assert git_fix.returncode == 0
    assert "ATTENTION: a script is out of step" in git_fix.stderr
    assert (host / SCRIPT).read_text().endswith("# host edit\n")


def test_new_workflow_with_a_host_owned_old_script_is_detected(host, source):
    (host / "scripts").mkdir()
    (host / SCRIPT).write_text(OLD_STUB)
    r = run(host, "install", "v0.2.0", source=source, check=False)
    assert (host / SCRIPT).read_text() == OLD_STUB
    assert r.returncode != 0
    assert "ATTENTION: a script is out of step" in r.stderr
    assert "--plan-status" in r.stderr
    assert "self-check FAILED" in r.stderr


def test_self_check_is_skipped_when_no_workflow_calls_the_script(host, source):
    r = run(host, "install", "v0.2.0", "--adapter", "codex", source=source)
    assert "self-check" not in r.stdout + r.stderr


def test_self_check_passes_on_a_clean_install(host, source):
    r = run(host, "install", "v0.2.0", source=source)
    assert "self-check: scripts/report_verdict.py answers every mode" in r.stdout
    assert "ATTENTION" not in r.stderr


def test_upgrade_writes_a_bak_when_it_merges_into_a_host_settings_file(host, source):
    (host / ".claude").mkdir()
    original = '{"permissions": {"deny": ["Read(./mine)"]}}\n'
    (host / ".claude" / "settings.json").write_text(original)
    run(host, "install", "v0.2.0", "--adapter", "claude", source=source)
    r = run(host, "upgrade", "v0.2.0", "--adapter", "claude", source=source)
    assert (host / ".claude" / "settings.json.bak").read_text() == original
    assert "backup .claude/settings.json.bak" in r.stdout


def test_a_tracked_install_sh_is_untouched_by_install_upgrade_and_uninstall(host, source, tmp_path):
    own = "#!/bin/sh\necho the host's own installer\n"
    (host / "install.sh").write_text(own)
    git(host, "add", "install.sh")
    git(host, "commit", "-q", "-m", "own installer")
    elsewhere = tmp_path / "dl"
    elsewhere.mkdir()
    shutil.copy(INSTALL, elsewhere / "install.sh")
    import subprocess

    from test_install import GIT_ENV

    def go(*args):
        r = subprocess.run(
            ["bash", str(elsewhere / "install.sh"), *args, "--source", str(source)],
            cwd=host,
            capture_output=True,
            text=True,
            env=GIT_ENV,
        )
        return r

    assert go("install", "v0.2.0").returncode == 0
    assert go("upgrade", "v0.2.0").returncode == 0
    assert (host / "install.sh").read_text() == own
    assert go("uninstall").returncode == 0
    assert (host / "install.sh").read_text() == own
    st = subprocess.run(
        ["git", "status", "--porcelain", "--", "install.sh"],
        cwd=host,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    )
    assert st.stdout == ""


def test_running_as_a_tracked_install_sh_refuses_and_changes_nothing(host, source):
    shutil.copy(INSTALL, host / "install.sh")
    git(host, "add", "install.sh")
    git(host, "commit", "-q", "-m", "tracked")
    before = (host / "install.sh").read_bytes()
    import subprocess

    from test_install import GIT_ENV

    r = subprocess.run(
        ["bash", "install.sh", "install", "v0.1.0", "--source", str(source)],
        cwd=host,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    )
    assert r.returncode != 0
    assert "install.sh is a tracked file of this repository" in r.stderr
    assert "temporary path" in r.stderr
    assert (host / "install.sh").read_bytes() == before
    assert not (host / ".trazo").exists()


def test_an_untracked_installer_run_from_a_temp_path_works(host, source, tmp_path):
    import subprocess

    from test_install import GIT_ENV

    d = tmp_path / "dl"
    d.mkdir()
    shutil.copy(INSTALL, d / "install.sh")
    r = subprocess.run(
        ["bash", str(d / "install.sh"), "install", "v0.2.0", "--source", str(source)],
        cwd=host,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host / ".trazo" / "VERSION").is_file()
