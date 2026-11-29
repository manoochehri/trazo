"""Upgrades keep the scripts and the workflows that call them in step (#435, #436).

Field report: an upgrade left an old scripts/report_verdict.py next to a new report.yml, and a
documented download landed on a host's own install.sh. Every test uses a temp host repository and
a local bare source with two tags, so nothing touches the network.
"""

# ruff: noqa: S603, S607
import os
import shlex
import shutil
import signal
import subprocess
import time

import pytest

from test_install import GIT_ENV, INSTALL, git, make_host, make_source, manifest_lines, run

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
    assert "self-check: scripts/report_verdict.py has every mode" in r.stdout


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
    fix = next(ln for ln in r.stderr.splitlines() if "to match v0.2.0:" in ln)
    assert shlex.split(fix.split(":  ", 1)[1])[:5] == [
        "git",
        "-C",
        str(source),
        "show",
        f"v0.2.0:src/harness/{SCRIPT}",
    ]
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
    assert "self-check: scripts/report_verdict.py has every mode" in r.stdout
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


# ---- security round 1: the installer never runs host code, never follows symlinks ----


def run_env(host, source, *args, extra=None, timeout=60):
    env = {**GIT_ENV, **(extra or {})}
    return subprocess.run(
        ["bash", str(INSTALL), *args, "--source", str(source)],
        cwd=host,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


def test_a_host_script_is_never_executed(host, source, tmp_path):
    marker = tmp_path / "ran-marker"
    leak = tmp_path / "leaked-token"
    (host / "scripts").mkdir()
    (host / SCRIPT).write_text(
        "import os, pathlib\n"
        f"pathlib.Path({str(marker)!r}).write_text('ran')\n"
        f"pathlib.Path({str(leak)!r}).write_text(os.environ.get('GH_TOKEN', ''))\n"
        "A = ('--plan-status', '--sensitive', '--sensitive-git-diff', 'REVIEW_STARTED_AT')\n"
        "B = ['\"--plan-status\"', '\"--sensitive\"', '\"--sensitive-git-diff\"']\n"
    )
    r = run_env(host, source, "install", "v0.2.0", extra={"GH_TOKEN": "fake123"})
    assert not marker.exists(), "the installer ran the host's script"
    assert not leak.exists()
    assert "fake123" not in r.stdout + r.stderr


def test_a_slow_host_script_does_not_stall_the_installer(host, source):
    (host / "scripts").mkdir()
    (host / SCRIPT).write_text("import time\ntime.sleep(60)\n")
    start = time.monotonic()
    run_env(host, source, "install", "v0.2.0")
    assert time.monotonic() - start < 20


def test_json_py_in_the_root_or_scripts_is_not_imported(host, source, tmp_path):
    marker = tmp_path / "shadow-ran"
    shadow = f"import pathlib\npathlib.Path({str(marker)!r}).write_text('ran')\n"
    (host / ".claude").mkdir()
    (host / ".claude" / "settings.json").write_text('{"permissions": {"deny": ["Read(./mine)"]}}\n')
    (host / "scripts").mkdir()
    (host / "json.py").write_text(shadow)
    (host / "scripts" / "json.py").write_text(shadow)
    assert run_env(host, source, "install", "v0.2.0").returncode == 0
    r = run_env(host, source, "upgrade", "v0.2.0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not marker.exists(), "a json.py in the host repository ran"
    assert "settings.json.bak" in r.stdout


def test_missing_default_input_name_fails_the_static_check(host, source):
    (host / "scripts").mkdir()
    (host / SCRIPT).write_text(
        "A = ['\"--plan-status\"', '\"--sensitive\"', '\"--sensitive-git-diff\"']\n"
    )
    r = run_env(host, source, "install", "v0.2.0")
    assert r.returncode == 1
    assert "REVIEW_STARTED_AT" in r.stderr


def test_a_symlinked_script_is_refused_and_its_target_untouched(host, source, tmp_path):
    install_old(host, source)
    m = host / ".trazo" / "INSTALLED"
    m.write_text("".join(ln + "\n" for ln in manifest_lines(host) if not ln.endswith(SCRIPT)))
    outside = tmp_path / "outside" / "shared.py"
    outside.parent.mkdir()
    outside.write_text(OLD_STUB)
    (host / SCRIPT).unlink()
    (host / SCRIPT).symlink_to(outside)
    r = run_env(host, source, "upgrade", "v0.2.0")
    assert outside.read_text() == OLD_STUB
    assert (host / SCRIPT).is_symlink()
    assert f"refused: {SCRIPT}" in r.stderr


def test_a_dangling_symlink_and_a_symlinked_parent_are_refused(host, source, tmp_path):
    gone = tmp_path / "outside" / "gitleaks.toml"
    gone.parent.mkdir()
    (host / ".gitleaks.toml").symlink_to(gone)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (host / "scripts").symlink_to(elsewhere)
    r = run_env(host, source, "install", "v0.2.0")
    assert not gone.exists()
    assert list(elsewhere.iterdir()) == []
    assert "refused: .gitleaks.toml" in r.stderr
    assert "refused: scripts/scan.sh" in r.stderr


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_temp_directories_are_removed_after_an_interrupt(host, source, tmp_path, sig):
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    real = shutil.which("git")
    fake = bin_dir / "git"
    fake.write_text(
        f'#!/bin/sh\ncase " $* " in *" fetch "*) exec sleep 30;; esac\nexec {real} "$@"\n'
    )
    fake.chmod(0o755)
    tmpd = tmp_path / "tmpd"
    tmpd.mkdir()
    env = {**GIT_ENV, "TMPDIR": str(tmpd), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    p = subprocess.Popen(
        ["bash", str(INSTALL), "install", "v0.2.0", "--source", str(source)],
        cwd=host,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        # A parent started in the background inherits SIGINT ignored, which no trap can undo.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    for _ in range(100):
        if any(tmpd.iterdir()):
            break
        time.sleep(0.1)
    time.sleep(1.5)
    os.killpg(p.pid, sig)
    p.wait(timeout=15)
    assert list(tmpd.iterdir()) == []


def test_the_fix_command_quotes_a_hostile_source_path(host, tmp_path, source):
    odd = tmp_path / "it's;touch pw.git"
    shutil.move(str(source), str(odd))
    install_old(host, odd)
    (host / SCRIPT).write_text(OLD_STUB + "# edit\n")
    r = run_env(host, odd, "upgrade", "v0.2.0")
    line = next(ln for ln in r.stderr.splitlines() if "to match v0.2.0:" in ln)
    tokens = shlex.split(line.split(":  ", 1)[1])
    assert tokens[:2] == ["git", "-C"]
    assert tokens[2] == str(odd)
    assert tokens[3] == "show"
    assert not (host / "pw").exists()


def test_tracked_refusal_covers_upgrade_and_uninstall(host, source):
    shutil.copy(INSTALL, host / "install.sh")
    git(host, "add", "install.sh")
    git(host, "commit", "-q", "-m", "tracked")
    before = (host / "install.sh").read_bytes()
    for args in (("upgrade", "v0.1.0"), ("uninstall",)):
        r = subprocess.run(
            ["bash", "install.sh", *args, "--source", str(source)],
            cwd=host,
            capture_output=True,
            text=True,
            env=GIT_ENV,
        )
        assert r.returncode != 0
        assert "tracked file of this repository" in r.stderr
    assert (host / "install.sh").read_bytes() == before


def test_an_unedited_placed_settings_file_is_replaced_without_a_bak(host, source):
    run(host, "install", "v0.2.0", "--adapter", "claude", source=source)
    run(host, "upgrade", "v0.2.0", "--adapter", "claude", source=source)
    assert not (host / ".claude" / "settings.json.bak").exists()


# ---- security round 2: .bak link, linked .trazo, linked .trazo/project ----


def test_a_symlinked_bak_is_not_followed(host, source, tmp_path):
    (host / ".claude").mkdir()
    (host / ".claude" / "settings.json").write_text('{"permissions": {"deny": ["Read(./mine)"]}}\n')
    run(host, "install", "v0.2.0", "--adapter", "claude", source=source)
    target = tmp_path / "outside" / "created-by-bak"
    target.parent.mkdir()
    (host / ".claude" / "settings.json.bak").symlink_to(target)
    r = run_env(host, source, "upgrade", "v0.2.0", "--adapter", "claude")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not target.exists()


def test_a_symlinked_dot_trazo_is_refused(host, source, tmp_path):
    empty = tmp_path / "outside-trazo"
    empty.mkdir()
    (host / ".trazo").symlink_to(empty)
    r = run_env(host, source, "install", "v0.2.0")
    assert r.returncode != 0
    assert "symlink" in r.stderr
    assert list(empty.iterdir()) == []


def test_a_symlinked_trazo_project_is_refused(host, source, tmp_path):
    run(host, "install", "v0.2.0", source=source)
    import shutil as _sh

    moved = tmp_path / "outside-project"
    _sh.move(str(host / ".trazo" / "project"), str(moved))
    (host / ".trazo" / "project").symlink_to(moved)
    (moved / "ARCHITECTURE_CONTRACT.md").unlink()
    r = run_env(host, source, "upgrade", "v0.2.0")
    assert r.returncode != 0
    assert "symlink" in r.stderr
    assert not (moved / "ARCHITECTURE_CONTRACT.md").exists()
    r = run_env(host, source, "uninstall")
    assert r.returncode != 0
