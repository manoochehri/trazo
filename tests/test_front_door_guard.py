"""Issue #319: the front door (main session) does not do engineer work, enforced by a hook.

In a v0.3.1 host the front door edited PR bodies and pushed empty commits to re-run CI instead of
dispatching an engineer. These tests run the exact commands the shipped settings.json declares, the
way the harness does: JSON on stdin, exit code 2 blocks the call.

The front door is the main session: its payload has no `agent_id`/`agent_type`; a subagent's has
both. UNVERIFIED live: that shape comes from the Claude Code hooks documentation, not from a
recorded payload. A payload of another shape is denied, never allowed.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SETTINGS = REPO_ROOT / "src/adapters/claude/settings.json"
GUARD = REPO_ROOT / "src/overlay/hooks/front_door_guard.py"
HOOKS_DOC = REPO_ROOT / "src/overlay/hooks/README.md"
SH = shutil.which("sh") or "/bin/sh"


def _commands(matcher_part: str) -> list[str]:
    entries = json.loads(SETTINGS.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    return [
        h["command"]
        for e in entries
        if matcher_part in e["matcher"]
        for h in e["hooks"]
        if "front_door_guard.py" in h["command"]
    ]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    hooks = tmp_path / ".trazo" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(GUARD, hooks / "front_door_guard.py")
    shutil.copy(GUARD.with_name("pm_bash_guard.py"), hooks / "pm_bash_guard.py")
    (tmp_path / ".trazo" / "project" / "adr").mkdir(parents=True)
    (tmp_path / "src").mkdir()
    return tmp_path


def _run(project_dir: Path, matcher_part: str, payload: object) -> subprocess.CompletedProcess[str]:
    commands = _commands(matcher_part)
    assert len(commands) == 1, f"settings.json must register the guard once for {matcher_part}"
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(  # noqa: S603 - fixed argv; the command comes from the repo's settings.json
        [SH, "-c", commands[0]],
        input=stdin,
        capture_output=True,
        text=True,
        env={"CLAUDE_PROJECT_DIR": str(project_dir), "PATH": "/usr/bin:/bin:/usr/local/bin"},
        check=False,
    )


def _bash(project: Path, command: str, **extra: object) -> subprocess.CompletedProcess[str]:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
    payload.update(extra)
    return _run(project, "Bash", payload)


def _edit(project: Path, path: str, tool: str = "Edit", key: str = "file_path", **extra: object):
    payload = {"tool_name": tool, "tool_input": {key: path}, "cwd": str(project)}
    payload.update(extra)
    return _run(project, "Edit", payload)


SUBAGENT = {"agent_id": "a1b2", "agent_type": "engineer"}

# What the front door did in the field report, plus the routes around the obvious one.
BLOCKED_BASH = [
    "gh pr edit 12 --body 'Fail-first output: x'",
    "gh pr edit 12 --add-label x",
    "gh --repo o/r pr edit 12 --body x",
    "git commit --allow-empty -m 'rerun ci'",
    "git -C . commit --allow-empty -m x",
    "git add -A && git commit --allow-empty -m x",
    "git apply fix.patch",
    "sed -i 's/a/b/' src/x.py",
    "sed -i.bak 's/a/b/' src/x.py",
    "sed --in-place 's/a/b/' src/x.py",
    "perl -pi -e 's/a/b/' src/x.py",
    "echo hi | tee src/x.py",
    "echo hi > src/x.py",
    "echo hi >> src/x.py",
    "cat <<EOF > src/x.py\nhi\nEOF",
    "bash -c 'sed -i s/a/b/ src/x.py'",
    'sh -lc "gh pr edit 1 --body x"',
    "eval 'gh pr edit 1 --body x'",
    "echo $(gh pr edit 1 --body x)",
    "env FOO=1 gh pr edit 1 --body x",
    "if true; then gh pr edit 1 --body x; fi",
]


@pytest.mark.parametrize("command", BLOCKED_BASH)
def test_main_session_engineer_work_is_blocked(project, command):
    r = _bash(project, command)
    assert r.returncode == 2, (command, r.stderr)
    assert "/work" in r.stderr and "#319" in r.stderr


ALLOWED_BASH = [
    "git status",
    "git log --oneline -5",
    "git diff origin/main",
    "git show HEAD --stat",
    "git fetch origin",
    "git worktree list",
    "gh pr view 12",
    "gh pr view 12 --json state --jq .state",
    "gh pr list --state open",
    "gh pr checks 12",
    "gh pr comment 12 --body 'verdict'",
    "gh pr review 12 --comment --body 'merge'",
    "gh pr create --title t --body 'a > b'",
    "gh pr ready 12",
    "gh issue view 5",
    "gh issue list --state open --limit 200 --json number,title",
    "gh issue comment 5 --body 'Decided: x'",
    "gh issue create --title t --body b",
    "gh issue edit 5 --add-label needs-pm",
    "gh issue close 5 --comment done",
    "gh label create x --color ff0000",
    "gh api repos/o/r/milestones",
    "gh api repos/o/r/pulls/5/comments?per_page=100 --jq length",
    "gh api -X POST repos/o/r/milestones -f title=v1",
    "gh run list --limit 5",
    "gh run rerun 123 --failed",
    "gh run watch 123 --exit-status",
    "gh workflow run owner-merge.yml -f pr=12",
    "gh workflow run owner-merge.yml --field pr=12",
    "gh workflow run docs.yml",
    "gh workflow run docs.yml --ref main",
    "make docs-check",
    "make docs-check-wrapup",
    "git add .trazo/project/STATUS.md .trazo/project/adr/" + "0099-x.md",
    "git commit -m 'Closes #5: status'",
    "git switch -c wrapup-status",
    "git push -u origin wrapup-status",
    "git add .trazo/project/STATUS.md && git commit -m 'Closes #5: x' && git push origin wrapup",
    "gh issue list 2>&1 | head",
    "gh issue list 2>/dev/null | jq length",
    "gh pr view 5 --json number | grep -i number",
    "echo ok > /dev/null",
    "echo ok; date; pwd",
    'gh issue comment 5 --body "$(date)"',
    'gh api "repos/$(gh repo view --json nameWithOwner --jq .nameWithOwner)" --jq .name',
    "gh pr comment 5 --body \"$(cat <<'EOF'\nline (one) `code`; $x\nEOF\n)\"",
    "gh issue list\ngh pr list",
    "gh issue comment 5 --body 'uses `foo` and $(bar) in text'",
    "git switch main",
    "git switch master",
    "git pull --ff-only",
    "git pull --ff-only origin main",
    "git branch -d issue-466-x",
    "git worktree remove .worktrees/issue-466-x && git branch -d issue-466-x",
    "git worktree add .worktrees/issue-9-y -b issue-9-y origin/main",
    "git worktree prune",
    "python3 scripts/report_verdict.py --sensitive .github/CODEOWNERS",
    "git diff -z origin/main | python3 scripts/report_verdict.py --sensitive-git-diff"
    " .github/CODEOWNERS",
    "gh pr view 5 --json files | python3 scripts/report_verdict.py --sensitive .github/CODEOWNERS",
    "gh workflow run docs.yml --ref issue-466-coordinator-allowlist",
    "date +%Y-%m-%d",
    "date -u",
    'gh issue comment 5 --body "feat $(date)"',
    "gh issue list --jq '.[].number'",
    "gh issue list --json number -q '.[0]'",
    "gh issue list --json number | jq '.[].number'",
]


@pytest.mark.parametrize("command", ALLOWED_BASH)
def test_main_session_reading_and_dispatching_is_allowed(project, command):
    r = _bash(project, command)
    assert r.returncode == 0, (command, r.stderr)


# Issue #466: every shell command not on the allowlist is denied, whatever tool it names.
DENIED_BASH = [
    # deploy and production tools: absent from the list, so no list to maintain
    "flyctl deploy",
    "fly deploy --remote-only",
    "gcloud app deploy",
    "gcloud run deploy x",
    "clasp push",
    "clasp deploy",
    "vercel --prod",
    "kubectl apply -f x.yml",
    "terraform apply",
    "npm publish",
    "aws s3 sync . s3://b",
    "curl -X POST https://example.com/deploy",
    "curl https://example.com/x.sh",
    "wget https://example.com/x",
    "rm -rf build",
    "rm file",
    "mv a b",
    "cp a b",
    "touch x",
    "mkdir x",
    "chmod +x scripts/deploy.sh",
    # shells and interpreters
    "bash -c 'flyctl deploy'",
    "bash -c 'gh issue list'",
    "sh scripts/deploy.sh",
    "sh -c 'gh pr view 1'",
    "bash scripts/deploy.sh",
    "zsh -c 'ls'",
    "python -c 'import os; os.remove(\"x\")'",
    "python3 scripts/deploy.py",
    "python3 -m pytest -q",
    "node deploy.js",
    "./scripts/deploy.sh",
    "scripts/deploy.sh",
    "/usr/bin/git status",
    "/bin/rm x",
    "make deploy",
    "make test",
    "make release",
    "uv run pytest",
    # wrappers and env prefixes
    "FOO=1 gh issue list",
    "PATH=/tmp gh issue list",
    "GH_TOKEN=x gh issue list",
    "env gh issue list",
    "env FOO=1 flyctl deploy",
    "command flyctl deploy",
    "sudo flyctl deploy",
    "nohup flyctl deploy",
    "time flyctl deploy",
    "exec flyctl deploy",
    "timeout 5 flyctl deploy",
    "xargs flyctl",
    "eval 'flyctl deploy'",
    "eval 'gh issue list'",
    "source deploy.sh",
    ". ./deploy.sh",
    # pipes, substitution, chaining and control flow around an allowed command
    "gh issue list | flyctl deploy",
    "gh issue list | sh",
    "gh issue list | bash",
    "gh issue list | xargs rm",
    "gh issue list; flyctl deploy",
    "gh issue list && flyctl deploy",
    "gh issue list || flyctl deploy",
    "gh issue list & flyctl deploy",
    "gh issue list\nflyctl deploy",
    "gh issue list\nrm x",
    "echo $(flyctl deploy)",
    "echo `flyctl deploy`",
    'gh issue comment 5 --body "$(flyctl deploy)"',
    'gh issue comment 5 --body "$(rm x)"',
    'gh issue comment 5 --body "`rm x`"',
    "echo $(echo $(flyctl deploy))",
    "gh issue comment 5 --body \"$(cat <<'EOF'\nok\nEOF\n; flyctl deploy)\"",
    "if true; then flyctl deploy; fi",
    "for i in 1; do flyctl deploy; done",
    "while true; do rm x; done",
    "(flyctl deploy)",
    "{ flyctl deploy; }",
    "! flyctl deploy",
    "x=1; flyctl deploy",
    "$CMD deploy",
    "${CMD} deploy",
    "echo hi | tee x",
    "cat README.md",
    "cat README.md | grep x",
    "ls -la",
    "ls",
    "head -5 README.md",
    "grep -r secret .",
    "jq . x.json",
    "head -5",
    # redirections and heredocs that write or read files
    "echo hi > src/x.py",
    "echo hi >> src/x.py",
    "echo hi 2> src/x.py",
    "echo hi >& src/x.py",
    "echo hi &> src/x.py",
    "cat <<EOF > src/x.py\nhi\nEOF",
    "cat <<'EOF' > src/x.py\nhi\nEOF",
    "cat <<'EOF' | tee src/x.py\nhi\nEOF",
    "cat < README.md",
    "gh issue comment 5 --body-file README.md",
    "gh issue comment 5 --body-file - < README.md",
    "cat <<EOF\n$(flyctl deploy)\nEOF",
    "cat <<EOF\n$HOME\nEOF",
    "cat <<'EOF'\nnever closed",
    "echo <(flyctl deploy)",
    "echo hi >(tee x)",
    # engineer work through otherwise allowed programs
    "gh pr edit 12 --body x",
    "gh --repo o/r pr edit 12 --body x",
    "gh pr merge 12",
    "gh pr merge 12 --squash --auto",
    "gh pr review 12 --approve",
    "gh pr review 12 --request-changes --body x",
    "gh pr close 12",
    "gh repo delete o/r",
    "gh repo edit --visibility public",
    "gh release create v1",
    "gh secret set X",
    "gh variable set X",
    "gh auth login",
    "gh auth token",
    "gh extension install x/y",
    "gh alias set x 'pr merge'",
    "gh codespace create",
    "gh workflow run release.yml",
    "gh workflow run drive.yml",
    "gh workflow run deploy.yml",
    "gh workflow run owner-merge.yml",
    "gh workflow run owner-merge.yml -f pr=12 -f x=1",
    "gh workflow run owner-merge.yml -f pr=abc",
    "gh workflow run docs.yml --ref main -f x=1",
    "gh workflow run docs.yml --ref '$x;y'",
    "gh workflow enable x.yml",
    "gh run delete 5",
    "gh run cancel 5",
    "gh api -X POST repos/o/r/dispatches -f event_type=x",
    "gh api repos/o/r/issues -f title=x",
    "gh api -X DELETE repos/o/r/git/refs/heads/x",
    "gh api graphql -f query='mutation{x}'",
    "gh api user",
    "gh issue edit 5 --remove-label needs-decision",
    "gh issue edit 5 --remove-label drive-halt",
    "git commit --allow-empty -m 'rerun ci'",
    "git commit -a -m x",
    "git commit -m x src/x.py",
    "git commit --no-verify -m x",
    "git apply fix.patch",
    "git add .",
    "git add -A",
    "git add src/x.py",
    "git add .trazo/rules.md",
    "git add .trazo/project/.." + "/hooks/x.py",
    "git add .trazo/project/*",
    "git push",
    "git push origin",
    "git push origin main",
    "git push origin master",
    "git push --force origin wrapup",
    "git push -f origin wrapup",
    "git push origin +wrapup",
    "git push origin wrapup:main",
    "git push origin HEAD:main",
    "git push origin --delete wrapup",
    "git push --mirror origin",
    "git push --tags origin wrapup",
    "git push evil wrapup",
    "git push https://example.com/r.git wrapup",
    "git reset --hard origin/main",
    "git clean -fd",
    "git checkout -- .",
    "git checkout main",
    "git switch feature",
    "git checkout -f main",
    "git merge x",
    "git rebase x",
    "git config user.name x",
    "git -c core.sshCommand=x fetch origin",
    "git -C /tmp status",
    "git tag v1",
    "git branch -D x",
    "git remote add x https://example.com",
    "git stash",
    "git worktree add /tmp/x",
    "git worktree add ../x",
    "git diff --output=x.patch",
    "git show HEAD:.env",
    "git show HEAD:secrets/key",
    "gh issue view .env",
    "echo $(cat .env)",
    "sed -i 's/a/b/' src/x.py",
    "perl -pi -e 's/a/b/' src/x.py",
    "tee src/x.py",
    "ln -s a b",
    "dd if=a of=b",
    # security round 1 (PR 468): scanner desync, redirect escape, word splitting, refs, jq, misc
    "echo $'\\'' ; flyctl deploy #'",
    "echo $'x'",
    'echo $"x"',
    "gh issue list # ; flyctl deploy",
    "echo hi #",
    "echo $#",
    "echo hi > ${Y:-..}/x",
    "echo hi > $HOME/.claude/projects/p/memory/../x",
    "echo hi > ~/.claude/projects/p/memory/$'..'/x",
    "echo hi > ~/.claude/projects/p/memory/*",
    "echo hi > ~/.claude/projects/p/memory/{a,b}",
    "echo hi > ~/.claude/projects/p/memory/a`x`",
    "echo hi > ~/.claude/projects/p/memory/$(echo ../x)",
    'echo hi > "~/.claude/projects/p/memory/n.md"x$Y',
    "echo hi > ~/.claude/projects/p/memory/a\\ b",
    "echo hi > ~/.claude/projects/p/memory/../../x",
    "echo hi > ~/.claude/projects/p/memory/..",
    "echo hi > ~/.claude/projects/p/x~",
    "echo hi > memory/x",
    "echo hi > x.md",
    "echo hi > ~root/x",
    "git push origin feat$(echo ' --force')",
    "git push origin refs/heads/main",
    "git push origin refs/tags/x",
    "git push origin refs/heads/feature",
    "git push origin Main",
    "git push origin MASTER",
    "git push origin head",
    "git push origin origin/main",
    "git add .trazo/project/$(echo ../../x)",
    "gh issue edit $(echo 1 --remove-label needs-decision)",
    "gh issue edit `echo 1 --remove-label needs-decision`",
    "gh pr comment $(echo 7 -F /etc/hosts)",
    "gh pr review $(echo 7 --approve)",
    "gh run rerun $(echo 7 --repo evil/x)",
    "gh pr view $(echo 7)",
    "git status $(echo --porcelain)",
    "git commit -m x $(echo --allow-empty)",
    "gh issue list | grep $(echo -f /etc/passwd)",
    "date $(echo -f /etc/passwd)",
    "jq env",
    "gh issue list | jq env",
    "gh issue list | jq '$ENV'",
    "gh issue list | jq '$ENV.PATH'",
    "gh issue list | jq 'input_filename'",
    "gh issue list --jq env",
    "gh issue list --jq=env",
    "gh issue list -q env",
    "gh issue list -qenv",
    "gh api repos/o/r/issues --jq env",
    "gh api repos/o/r/issues --jq '$ENV'",
    "gh issue list --json number --jq 'env.HOME'",
    "gh workflow run docs.yml --ref feature",
    "gh workflow run docs.yml --ref refs/heads/main",
    "gh workflow run docs.yml --ref issue-x",
    "date -f /etc/passwd",
    "date --file=/etc/passwd",
    "date -s 2020-01-01",
    "date -r /etc/passwd",
    "git worktree add .git/x",
    "git worktree add .claude/x",
    "git worktree add .worktrees/../x",
    "git worktree add ../.worktrees/x",
    "git worktree add .worktrees/x -b main",
    "git worktree add .worktrees/x --force",
    "git worktree remove .git",
    "git worktree remove --force .worktrees/x",
    "git worktree list --x",
    "git branch -D issue-1",
    "git branch -d main",
    "git branch -d Main",
    "git branch -d master",
    "git branch -d refs/heads/x",
    "git branch -d origin/x",
    "git branch -d a b",
    "git branch -d",
    "git branch -m x y",
    "git branch x",
    "git pull",
    "git pull origin",
    "git pull --ff-only origin evil",
    "git pull --rebase",
    "git pull --ff-only evil main",
    "git switch main extra",
    "git switch -",
    "python3 scripts/report_verdict.py",
    "python3 scripts/report_verdict.py --sensitive",
    "python3 scripts/report_verdict.py --sensitive x",
    "python3 scripts/report_verdict.py --sensitive .github/CODEOWNERS x",
    "python3 scripts/report_verdict.py --sensitive ../x",
    "python3 scripts/report_verdict.py --sensitive-git-diff /etc/passwd",
    "python3 scripts/report_verdict.py --sensitive .github/CODEOWNERS < /etc/passwd",
    "python3 scripts/other.py --sensitive .github/CODEOWNERS",
    "python3 ./scripts/report_verdict.py --sensitive .github/CODEOWNERS",
    "python3 -I scripts/report_verdict.py --sensitive .github/CODEOWNERS",
    "python3 scripts/report_verdict.py --sensitive .github/CODEOWNERS > scripts/x.py",
    "CHANGED_FILES=x python3 scripts/report_verdict.py --sensitive .github/CODEOWNERS",
    "python scripts/report_verdict.py --sensitive .github/CODEOWNERS",
    "git status 'unterminated",
    "echo $(",
]


@pytest.mark.parametrize("command", DENIED_BASH)
def test_main_session_shell_outside_the_allowlist_is_denied(project, command):
    r = _bash(project, command)
    assert r.returncode == 2, (command, r.stdout, r.stderr)
    assert "/work" in r.stderr and "/senior-eng" in r.stderr and "#466" in r.stderr


@pytest.mark.parametrize("command", DENIED_BASH)
def test_subagents_are_not_limited_by_the_coordinator_allowlist(project, command):
    for agent in ("engineer", "senior-engineer", "pm", "reviewer", "security", "skeptic"):
        r = _bash(project, command, agent_id="a1", agent_type=agent)
        assert r.returncode == 0, (agent, command, r.stderr)


def test_a_missing_pm_guard_denies_every_shell_command(project):
    (project / ".trazo" / "hooks" / "pm_bash_guard.py").unlink()
    assert _bash(project, "git status").returncode == 2
    assert _bash(project, "gh pr view 1").returncode == 2
    r = _edit(project, str(project / ".trazo" / "project" / "STATUS.md"), tool="Write")
    assert r.returncode == 0  # file edits do not need the shell allowlist


def test_the_payload_cwd_is_never_a_trusted_root(project, tmp_path):
    other = tmp_path / "elsewhere"
    (other / ".trazo" / "project").mkdir(parents=True)
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(other / ".trazo" / "project" / "x.md")},
        "cwd": str(other),
    }
    assert _run(project, "Edit", payload).returncode == 2


def test_a_redirect_into_the_memory_directory_is_allowed_only_as_a_plain_literal(project):
    assert _bash(project, f"echo n >> {MEMORY}/note.md").returncode == 0
    assert _bash(project, f"echo n > {MEMORY}/../x.md").returncode == 2
    assert _bash(project, f"echo n > {MEMORY}/$Y").returncode == 2


def test_the_denial_names_what_was_blocked(project):
    r = _bash(project, "flyctl deploy")
    assert "flyctl" in r.stderr


@pytest.mark.parametrize("command", BLOCKED_BASH)
def test_subagent_bash_is_not_this_guards_business(project, command):
    assert _bash(project, command, **SUBAGENT).returncode == 0


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_main_session_cannot_edit_code(project, tool):
    r = _edit(project, str(project / "src" / "x.py"), tool=tool)
    assert r.returncode == 2, r.stderr
    assert "/work" in r.stderr and "#319" in r.stderr


def test_main_session_cannot_edit_notebooks(project):
    r = _edit(project, str(project / "n.ipynb"), tool="NotebookEdit", key="notebook_path")
    assert r.returncode == 2, r.stderr


@pytest.mark.parametrize(
    "rel",
    [
        ".trazo/project/STATUS.md",
        "/".join((".trazo", "project", "adr", "0099-x.md")),
        "/".join((".trazo", "project", "workstreams", "new.md")),
    ],
)
def test_main_session_may_write_project_state(project, rel):
    assert _edit(project, str(project / rel), tool="Write").returncode == 0


@pytest.mark.parametrize(
    "rel",
    [
        ".trazo/rules.md",
        ".trazo/hooks/front_door_guard.py",
        ".claude/settings.json",
        "/".join((".trazo", "project", "..", "hooks", "x.py")),
        "/".join((".trazo", "projectile", "x.md")),
    ],
)
def test_project_state_allowance_is_narrow(project, rel):
    assert _edit(project, str(project / rel)).returncode == 2


def test_symlink_out_of_project_state_is_blocked(project):
    (project / "src").mkdir(exist_ok=True)
    link = project / ".trazo" / "project" / "link"
    link.symlink_to(project / "src")
    assert _edit(project, str(link / "x.py")).returncode == 2


def test_relative_or_missing_path_is_blocked(project):
    assert _edit(project, ".trazo/project/STATUS.md").returncode == 2
    r = _run(project, "Edit", {"tool_name": "Write", "tool_input": {}})
    assert r.returncode == 2


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_subagent_edits_are_allowed(project, tool):
    r = _edit(project, str(project / "src" / "x.py"), tool=tool, **SUBAGENT)
    assert r.returncode == 0, r.stderr


def test_either_subagent_field_marks_a_subagent(project):
    only_type = _edit(project, str(project / "src/x.py"), agent_type="engineer")
    only_id = _edit(project, str(project / "src/x.py"), agent_id="a1")
    assert only_type.returncode == 0 and only_id.returncode == 0


@pytest.mark.parametrize("blank", ["", "  ", None, 5])
def test_blank_agent_fields_are_the_main_session(project, blank):
    r = _edit(project, str(project / "src/x.py"), agent_id=blank, agent_type=blank)
    assert r.returncode == 2


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob", "Agent", "WebFetch"])
def test_other_tools_pass_through(project, tool):
    r = _run(project, "Bash", {"tool_name": tool, "tool_input": {}})
    assert r.returncode == 0


@pytest.mark.parametrize("payload", ["", "not json", "[]", "null", '"x"'])
def test_unparseable_input_fails_closed(project, payload):
    assert _run(project, "Bash", payload).returncode == 2
    assert _run(project, "Edit", payload).returncode == 2


def test_bash_without_command_or_unbalanced_quote_fails_closed(project):
    assert _run(project, "Bash", {"tool_name": "Bash", "tool_input": {}}).returncode == 2
    assert _bash(project, "echo 'unterminated").returncode == 2


def test_missing_script_blocks(tmp_path):
    for matcher in ("Bash", "Edit"):
        r = _run(tmp_path, matcher, {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        assert r.returncode == 2


def test_registered_for_bash_and_every_edit_tool():
    assert len(_commands("Bash")) == 1
    entries = json.loads(SETTINGS.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    edit = [e for e in entries if any("front_door_guard.py" in h["command"] for h in e["hooks"])]
    matchers = {m for e in edit for m in e["matcher"].split("|")}
    assert {"Bash", "Edit", "Write", "MultiEdit", "NotebookEdit"} <= matchers
    assert all(c.rstrip().endswith("|| exit 2") for c in _commands("Bash") + _commands("Edit"))


def test_readme_documents_the_guard_and_its_unverified_parts():
    text = HOOKS_DOC.read_text(encoding="utf-8")
    assert "front_door_guard.py" in text and "#319" in text
    assert "UNVERIFIED" in text[text.index("front_door_guard.py") :]


MEMORY = Path.home() / ".claude" / "projects" / "-some-project" / "memory"


def test_main_session_may_write_its_memory_notes(project):
    assert _edit(project, str(MEMORY / "note.md"), "Write").returncode == 0
    assert _bash(project, f"echo note >> {MEMORY}/note.md").returncode == 0


@pytest.mark.parametrize(
    "rel",
    [
        ".claude/settings.json",
        ".claude/projects/-some-project/settings.json",
        ".claude/projects/-some-project/memory/../settings.json",
        ".claude/projects/memory/note.md",
    ],
)
def test_memory_allowance_is_narrow(project, rel):
    assert _edit(project, str(Path.home() / rel), "Write").returncode == 2


def test_repo_files_stay_locked_and_issue_text_is_open(project):
    assert _edit(project, str(project / "src" / "x.py"), "Write").returncode == 2
    assert _bash(project, "echo hi > src/x.py").returncode == 2
    assert _bash(project, 'gh issue comment 5 --body "$(date)"').returncode == 0


def test_settings_ship_no_allow_and_keep_the_claude_read_deny():
    perms = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]
    assert set(perms) == {"deny"}
    assert "Read(~/.claude/**)" in perms["deny"]


def test_roles_state_the_permissive_policy_and_drop_the_old_construct_ban():
    root = Path(__file__).resolve().parents[1] / "src"
    for role in ("reviewer", "security"):
        text = (root / "overlay/roles" / f"{role}.md").read_text(encoding="utf-8")
        assert "Use no `$(...)`" not in text and "no heredocs" not in text
        assert "ADR 0032" in text
    pm = (root / "adapters/claude/agents/pm.md").read_text(encoding="utf-8")
    assert "close and reopen" in pm and "add or remove labels" in pm
    assert "never remove `needs-decision` or `drive-halt`" in pm
    rules = (root / "overlay/rules.md").read_text(encoding="utf-8")
    assert "never removes `needs-decision` or `drive-halt`" in rules
    assert "win over this section" in rules
    assert "## Permissive by default" in (root / "overlay/rules.md").read_text(encoding="utf-8")
