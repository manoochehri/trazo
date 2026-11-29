"""The reusable role workflow's job graph, permissions and trust split (issue #447)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / ".github/workflows/role.yml"
TEXT = PATH.read_text(encoding="utf-8")
WF = yaml.safe_load(TEXT)
JOBS = WF["jobs"]
TRIGGERS = WF.get("on") or WF.get(True)
TOKEN = "${{ github.token }}"  # noqa: S105 - the expression text, not a secret
DEFAULT_BRANCH = "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"


def steps(job):
    return JOBS[job]["steps"]


def test_dispatch_and_call_only_with_no_schedule():
    assert set(TRIGGERS) == {"workflow_call", "workflow_dispatch"}
    assert "schedule" not in TRIGGERS and "cron" not in TEXT


def test_job_graph():
    assert set(JOBS) == {"select", "escalate", "agent", "apply", "breaker"}
    assert JOBS["agent"]["needs"] == "select"
    assert set(JOBS["apply"]["needs"]) == {"select", "agent"}
    assert JOBS["escalate"]["needs"] == "select"
    assert set(JOBS["breaker"]["needs"]) == {"select", "agent", "apply"}


def test_kill_switch_default_branch_and_run_mode_gate_every_job():
    assert (
        "vars.ROLE_ENABLED == 'true'" in JOBS["select"]["if"]
        and DEFAULT_BRANCH in JOBS["select"]["if"]
    )
    assert (
        "vars.ROLE_ENABLED == 'true'" in JOBS["breaker"]["if"]
        and DEFAULT_BRANCH in JOBS["breaker"]["if"]
    )
    for name in ("agent", "apply"):
        assert "outputs.mode == 'run'" in JOBS[name]["if"]
    assert "outputs.mode == 'escalate'" in JOBS["escalate"]["if"]


def test_the_agent_has_a_read_only_token_no_shell_and_one_write_directory():
    agent = JOBS["agent"]
    assert not any("write" in v for v in agent["permissions"].values())
    assert "environment" not in agent
    dumped = yaml.safe_dump(agent)
    assert "APP_PRIVATE_KEY" not in dumped and "create-github-app-token" not in dumped
    (action,) = [s for s in agent["steps"] if "claude-code-action" in str(s.get("uses"))]
    args = " ".join(str(action["with"]["claude_args"]).split())
    assert '--allowedTools "Read(./**),Grep(./**),Glob(./**),Write(./role-out/**)"' in args
    for banned in ("Bash", "Edit", "WebFetch", "Task", "Agent"):
        assert banned in args.split("--disallowedTools")[1]
    assert "Bash" not in args.split("--allowedTools")[1]
    assert action["with"]["github_token"] == TOKEN
    assert agent["env"]["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"


def test_agent_secrets_are_the_api_key_only():
    secrets = {
        s
        for st in steps("agent")
        for s in __import__("re").findall(r"secrets\.([A-Z_]+)", yaml.safe_dump(st))
    }
    assert secrets == {"ANTHROPIC_API_KEY"}


def test_only_apply_holds_a_write_token_for_roles_and_only_it_mints_one():
    for name, job in JOBS.items():
        minting = any("create-github-app-token" in str(s.get("uses")) for s in job["steps"])
        assert minting == (name == "apply"), name
    assert JOBS["apply"]["environment"] == "trazo-apps"
    for name in ("select", "agent", "escalate", "breaker"):
        assert "environment" not in JOBS[name]
    assert JOBS["apply"]["permissions"] == {"contents": "read"}
    assert JOBS["select"]["permissions"] == {k: "read" for k in JOBS["select"]["permissions"]}


def test_deterministic_jobs_run_no_llm():
    for name in ("select", "escalate", "apply", "breaker"):
        assert "claude-code-action" not in yaml.safe_dump(JOBS[name])


def test_one_run_in_flight_per_unit_shared_by_agent_and_apply():
    a, b = JOBS["agent"]["concurrency"], JOBS["apply"]["concurrency"]
    assert a == b
    assert (
        a["group"] == "role-${{ needs.select.outputs.unit }}" and a["cancel-in-progress"] is False
    )


def test_apply_takes_role_unit_head_and_sensitive_from_select_never_the_file():
    (step,) = [s for s in steps("apply") if "role_apply.py" in str(s.get("run"))]
    for key in ("ROLE", "APPLIER_UNIT", "HEAD", "SENSITIVE"):
        assert step["env"][key] == f"${{{{ needs.select.outputs.{key.lower()} }}}}"
    run = step["run"]
    assert (
        '--role "$ROLE" --unit "$APPLIER_UNIT"' in run
        and '--head "$HEAD"' in run
        and "--sensitive" in run
    )
    assert "--recheck" in run and "role_guard.py marker" in run


def test_apply_runs_the_default_branch_copy_of_the_scripts():
    checkout = [s for s in steps("apply") if "actions/checkout" in str(s.get("uses"))][0]
    assert checkout["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    assert checkout["with"]["persist-credentials"] is False


def test_agent_collects_with_the_trusted_copy_and_refuses_links():
    text = yaml.safe_dump(JOBS["agent"])
    assert "trusted-scripts" in text and "! -L role-out/intent.json" in text and "--dry-run" in text


def test_trusted_bots_and_own_bots_are_set_explicitly():
    assert WF["env"]["ROLE_TRUSTED_BOTS"] == "${{ vars.ROLE_TRUSTED_BOTS || 'dependabot[bot]' }}"
    assert WF["env"]["ROLE_BOTS"] == "${{ vars.ROLE_BOTS }}"
    gate = [s for s in steps("select") if s.get("id") == "gate"][0]["run"]
    assert 'if [[ -z "$ROLE_BOTS" ]]' in gate and "halted=false" in gate


def test_the_selector_actor_filter_and_caps_run_in_select():
    (prep,) = [s for s in steps("select") if s.get("id") == "prepare"]
    assert "--actor" in prep["run"] and prep["env"]["ACTOR"] == "${{ github.actor }}"
    pick = [s for s in steps("select") if s.get("id") == "pick"][0]["run"]
    assert "role_pick.py --gather .github/CODEOWNERS" in pick


def test_no_secrets_inherit_no_untrusted_text_in_run_blocks():
    assert "secrets: inherit" not in TEXT
    for name, job in JOBS.items():
        for s in job["steps"]:
            run = str(s.get("run", ""))
            assert "${{ inputs." not in run and "github.event.issue" not in run, (
                f"{name}: {s.get('name')}"
            )
            assert "needs.select.outputs" not in run and "steps.pick.outputs" not in run, (
                f"{name}: {s.get('name')}"
            )


def test_liveness_breaker_opens_one_labeled_issue_with_the_default_token():
    (step,) = [s for s in steps("breaker") if "role_guard.py breaker" in str(s.get("run"))]
    assert step["env"]["GH_TOKEN"] == TOKEN
    assert "role-liveness" in step["run"] and "--this-failed" in step["run"]
    assert JOBS["breaker"]["permissions"]["issues"] == "write"


def test_role_workflow_is_not_shipped_to_hosts():
    # Decided on #447: dispatch-only and owner-enabled; the host copy comes with the thin triggers.
    assert not (ROOT / "src/harness/.github/workflows/role.yml").exists()


def test_workflow_call_declares_only_the_api_key_secret():
    call = TRIGGERS["workflow_call"]
    assert set(call["secrets"]) == {"ANTHROPIC_API_KEY"}
    assert call["secrets"]["ANTHROPIC_API_KEY"]["required"] is True


def test_apply_and_agent_recheck_the_kill_switch_and_cancel_is_not_a_failure():
    for name in ("agent", "apply"):
        assert "vars.ROLE_ENABLED == 'true'" in JOBS[name]["if"], name
    breaker = [s for s in steps("breaker") if "THIS_FAILED" in s.get("env", {})][0]
    assert "cancelled" not in breaker["env"]["THIS_FAILED"]


def test_edit_tools_are_all_denied():
    (action,) = [s for s in steps("agent") if "claude-code-action" in str(s.get("uses"))]
    denied = (
        str(action["with"]["claude_args"]).split("--disallowedTools")[1].split("--allowedTools")[0]
    )
    for tool in ("MultiEdit", "NotebookEdit"):
        assert tool in denied


def test_runbook_lists_the_owner_steps():
    text = (ROOT / ".trazo/project/RUNBOOK.md").read_text(encoding="utf-8")
    assert "ROLE_BOTS" in text and "ROLE_ENABLED" in text


def test_escalate_rechecks_the_kill_switch_and_runbook_says_pass_the_key_explicitly():
    assert "vars.ROLE_ENABLED == 'true'" in JOBS["escalate"]["if"]
    text = (ROOT / ".trazo/project/RUNBOOK.md").read_text(encoding="utf-8")
    assert "pass `ANTHROPIC_API_KEY` explicitly" in text


def test_select_is_serialized_per_requested_role_without_cancelling():
    group = JOBS["select"]["concurrency"]
    assert group["cancel-in-progress"] is False
    assert group["group"] == "role-select-${{ inputs.role || 'any' }}"
