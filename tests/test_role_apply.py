"""Fail-first tests for scripts/role_apply.py (issue #445): a fake GitHub client, no network."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "role_apply.py"
spec = importlib.util.spec_from_file_location("role_apply", SCRIPT)
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)

REPO = "owner/repo"
HEAD = "a" * 40


KNOWN = [
    "needs-eng", "needs-pm", "needs-skeptic", "needs-decision", "drive-halt", "auto-cleared",
    "P0", "P1", "P2", "enhancement", "bug", "x", "tier:senior", "a b",
]  # fmt: skip


class Fake:
    def __init__(self, known=None):
        self.calls = []
        self.known = KNOWN if known is None else known

    def known_labels(self):
        return list(self.known)

    def __getattr__(self, name):
        def rec(*args):
            self.calls.append((name, args))

        return rec


def U(kind="issue", n=5):
    return {"kind": kind, "number": n}


def intent(role, ops, unit=None):
    return {"version": 1, "role": role, "unit": unit or U(), "operations": ops}


def run(role, ops, unit=("issue", 5), **kw):
    c = Fake()
    file = intent(role, ops, {"kind": unit[0], "number": unit[1]})
    n = ra.apply(file, role, unit, REPO, c, **kw)
    return n, c.calls


def refused(role, ops, unit=("issue", 5), **kw):
    c = Fake()
    file = intent(role, ops, {"kind": unit[0], "number": unit[1]})
    with pytest.raises(ra.Refused):
        ra.apply(file, role, unit, REPO, c, **kw)
    assert c.calls == []


COMMENT = {"op": "comment", "unit": U(), "body": "Plan: do the thing. See #12."}
PR = ("pr", 7)
PRU = U("pr", 7)

ALLOWED = {
    "pm": (
        [
            COMMENT,
            {"op": "label_add", "unit": U(), "labels": ["needs-eng", "P1"]},
            {"op": "label_remove", "unit": U(), "labels": ["needs-pm"]},
            {"op": "issue_create", "title": "Next step", "body": "Do it.", "labels": ["P2"]},
            {"op": "milestone_create", "title": "v0.7.0", "description": "Goal."},
            {"op": "milestone_edit", "number": 3, "description": "New goal."},
        ],
        ("issue", 5),
        {},
    ),
    "engineer": (
        [COMMENT, {"op": "label_add", "unit": U(), "labels": ["needs-pm"]}],
        ("issue", 5),
        {},
    ),
    "reviewer": (
        [
            {"op": "review", "unit": PRU, "body": "merge\n\n- fine\n<details>\nx\n</details>"},
            {
                "op": "status",
                "unit": PRU,
                "context": "trazo/verdict",
                "state": "success",
                "description": "ok",
            },
        ],
        PR,
        {"head": HEAD},
    ),  # fmt: skip
    "security": (
        [
            {"op": "review", "unit": PRU, "body": "pass\n\nNo findings."},
            {
                "op": "status",
                "unit": PRU,
                "context": "trazo/security",
                "state": "success",
                "description": "ok",
            },
            {"op": "issue_create", "title": "Finding", "body": "Details."},
        ],
        PR,
        {"head": HEAD},
    ),  # fmt: skip
    "skeptic": (
        [{"op": "comment", "unit": U(), "body": "holds with caveats\n\nSample size 11."}],
        ("issue", 5),
        {},
    ),
    "architect": (
        [
            COMMENT,
            {"op": "issue_create", "title": "Build it", "body": "Spec."},
            {"op": "label_add", "unit": U(), "labels": ["needs-pm"]},
        ],
        ("issue", 5),
        {},
    ),
}


@pytest.mark.parametrize("role", sorted(ALLOWED))
def test_allowed_intent_applies(role):
    ops, unit, kw = ALLOWED[role]
    n, calls = run(role, ops, unit, **kw)
    assert (
        n
        == len(ops)
        == len(calls) - sum(len(o["labels"]) - 1 for o in ops if o["op"] == "label_remove")
    )


def test_footer_is_added_by_applier():
    _, calls = run("pm", [COMMENT])
    assert calls[0][1][1].endswith("🧭 Posted by pm via Claude Code (drive workflow)")


def test_every_role_has_a_schema():
    assert set(ra.ROLES) == {"pm", "engineer", "reviewer", "security", "skeptic", "architect"}
    for schema in ra.ROLES.values():
        assert not set(schema["ops"]) & ra.HARD_DENIED_OPS
        assert set(schema["ops"]) <= set(ra.OP_FIELDS)


@pytest.mark.parametrize("role", sorted(ra.ROLES))
@pytest.mark.parametrize("name", sorted(ra.HARD_DENIED_OPS))
def test_hard_denied_ops_refused_for_every_role(role, name):
    unit = ("pr", 7) if role in ("reviewer", "security") else ("issue", 5)
    refused(role, [{"op": name, "unit": {"kind": unit[0], "number": unit[1]}}], unit)


@pytest.mark.parametrize("role", sorted(ra.ROLES))
def test_unlisted_ops_refused_per_role(role):
    unit = ("pr", 7) if role in ("reviewer", "security") else ("issue", 5)
    u = {"kind": unit[0], "number": unit[1]}
    every = {
        "comment": {"unit": u, "body": "holds"},
        "label_add": {"unit": u, "labels": ["x"]},
        "label_remove": {"unit": u, "labels": ["x"]},
        "review": {"unit": u, "body": "pass"},
        "issue_create": {"title": "t", "body": "b"},
        "milestone_create": {"title": "t"},
        "milestone_edit": {"number": 1, "title": "t"},
    }
    for name, rest in every.items():
        if name not in ra.ROLES[role]["ops"]:
            refused(role, [{"op": name, **rest}], unit)


@pytest.mark.parametrize("label", ["needs-decision", "drive-halt", "auto-cleared"])
@pytest.mark.parametrize("role", ["pm", "engineer"])
def test_protected_labels_cannot_be_removed(role, label):
    refused(role, [{"op": "label_remove", "unit": U(), "labels": [label]}])


@pytest.mark.parametrize("where", ["label_add", "issue_create"])
def test_drive_halt_cannot_be_set(where):
    op = (
        {"op": "label_add", "unit": U(), "labels": ["drive-halt"]}
        if where == "label_add"
        else {"op": "issue_create", "title": "t", "body": "b", "labels": ["drive-halt"]}
    )
    refused("pm", [op])


def test_other_unit_refused():
    refused("pm", [{"op": "comment", "unit": U(n=6), "body": "x"}])
    refused("pm", [{"op": "comment", "unit": U("pr", 5), "body": "x"}])


def test_file_unit_and_role_must_match_run():
    c = Fake()
    with pytest.raises(ra.Refused):
        ra.apply(intent("pm", [COMMENT], U(n=9)), "pm", ("issue", 5), REPO, c)
    with pytest.raises(ra.Refused):
        ra.apply(intent("architect", [COMMENT]), "pm", ("issue", 5), REPO, c)
    assert c.calls == []


@pytest.mark.parametrize("field", ["repo", "owner", "url", "sha", "head", "path", "target"])
def test_fields_pointing_elsewhere_refused(field):
    refused("pm", [{**COMMENT, field: "other/repo"}])


def test_unknown_field_and_missing_field_refused():
    refused("pm", [{**COMMENT, "extra": 1}])
    refused("pm", [{"op": "comment", "unit": U()}])


def test_milestone_edit_with_nothing_to_edit_refused():
    refused("pm", [{"op": "milestone_edit", "number": 3}])


def test_milestone_cannot_be_closed():
    refused("pm", [{"op": "milestone_edit", "number": 3, "state": "closed"}])


def test_reviewer_status_rules():
    st = {
        "op": "status", "unit": PRU, "context": "trazo/verdict",
        "state": "success", "description": "ok",
    }  # fmt: skip
    refused("reviewer", [st], PR)  # no trusted head
    refused("reviewer", [st], PR, head=HEAD, sensitive=True)
    refused("reviewer", [{**st, "context": "trazo/security"}], PR, head=HEAD)
    refused("security", [st], PR, head=HEAD)
    refused("reviewer", [{**st, "state": "merged"}], PR, head=HEAD)
    n, _ = run("reviewer", [{**st, "state": "failure"}], PR, head=HEAD, sensitive=True)
    assert n == 1


def test_status_uses_trusted_head_only():
    _, calls = run("reviewer", [ALLOWED["reviewer"][0][1]], PR, head=HEAD)
    assert calls[0] == ("status", (HEAD, "trazo/verdict", "success", "ok"))


def test_verdict_first_line_enforced():
    refused("reviewer", [{"op": "review", "unit": PRU, "body": "looks good"}], PR)
    refused("skeptic", [{"op": "comment", "unit": U(), "body": "fine"}])
    refused("security", [{"op": "review", "unit": PRU, "body": "merge"}], PR)


def test_review_on_issue_unit_refused():
    refused("security", [{"op": "review", "unit": U(), "body": "pass"}], ("issue", 5))


def test_engineer_unit_kind_and_security_scope():
    refused("engineer", [{"op": "comment", "unit": PRU, "body": "x"}], PR)


GOOD = {"op": "comment", "unit": U(), "body": "ok"}


def F(*ops, **over):
    return {"version": 1, "role": "pm", "unit": U(), "operations": list(ops), **over}


BADU = {"kind": "issue", "number": True}
LABEL_BAD = {"op": "label_add", "unit": U(), "labels": ["a b!"]}
LABEL_NONE = {"op": "label_add", "unit": U(), "labels": []}
TITLE_NL = {"op": "issue_create", "title": "a\nb", "body": "x"}
FILES = [
    None,
    [],
    "x",
    {},
    F(),
    F(GOOD, version=2),
    F(GOOD, version=True),
    F(GOOD, x=1),
    F(*[GOOD] * 21),
    F(operations="x"),
    F(GOOD, "x"),
    F(GOOD, {"op": 3}),
    F(GOOD, {**GOOD, "body": 5}),
    F(GOOD, {**GOOD, "body": ""}),
    F(GOOD, {**GOOD, "body": "x" * 20001}),
    F(GOOD, {**GOOD, "unit": BADU}),
    F(GOOD, LABEL_BAD),
    F(GOOD, LABEL_NONE),
    F(GOOD, TITLE_NL),
]


@pytest.mark.parametrize("i", range(len(FILES)))
def test_malformed_file_applies_nothing(i):
    c = Fake()
    with pytest.raises(ra.Refused):
        ra.apply(copy.deepcopy(FILES[i]), "pm", ("issue", 5), REPO, c)
    assert c.calls == []


def test_one_bad_op_blocks_the_valid_ones_before_it():
    refused("pm", [COMMENT, {"op": "merge", "unit": U()}])


HOSTILE = [
    ("::set-output name=x::y", "workflow"),
    ("::error::boom", "workflow"),
    ("text\n::add-mask::abc", "workflow"),
    ("：：error：：x", "workflow"),  # fullwidth colons fold to :: under NFKC
    ("##[error]x", "workflow"),
    ("${{ secrets.X }}", "expression"),
    ("ping @octocat", "mention"),
    ("ping @org/team", "mention"),
    ("ping ＠octocat", "mention"),
    ("ping &#64;octocat", "reference"),
    ("zero​width", "invisible"),
    ("bidi ‮ text", "invisible"),
    ("nul\x00", "control"),
    ("cr\rlf", "control"),
    ("see https://evil.example/x", "url"),
    ("see http://github.com/owner/repo", "url"),
    ("see https://github.com/owner/other/issues/1", "url"),
    ("see https://github.com/owner/repository", "url"),
    ("see https://github.com.evil.example/owner/repo", "url"),
    ("see www.evil.example", "url"),
    ("[x](javascript:alert(1))", "scheme"),
    ("[x](//evil.example)", "protocol relative"),
    ("![x](https://github.com/owner/repo/a.png)", "image"),
    ("other/repo#12", "cross reference"),
    ("Closes #12", "closing keyword"),
    ("fixes: #12", "closing keyword"),
    ("<script>alert(1)</script>", "html"),
    ("<!-- hidden -->", "html"),
    ("<details onclick=x>", "html attributes"),
    ("🧭 Posted by pm via Claude Code", "forged footer"),
]


@pytest.mark.parametrize("bad,_why", HOSTILE)
@pytest.mark.parametrize("field", ["comment_body", "title", "issue_body", "milestone"])
def test_hostile_text_applies_nothing(bad, _why, field):
    if field == "comment_body":
        op = {"op": "comment", "unit": U(), "body": bad}
    elif field == "title":
        op = {"op": "issue_create", "title": bad, "body": "ok"}
    elif field == "issue_body":
        op = {"op": "issue_create", "title": "ok", "body": bad}
    else:
        op = {"op": "milestone_create", "title": "ok", "description": bad}
    refused("pm", [COMMENT, op])


def test_hostile_status_description_and_review_refused():
    refused(
        "reviewer",
        [{
            "op": "status", "unit": PRU, "context": "trazo/verdict",
            "state": "failure", "description": "::error::x",
        }],
        PR, head=HEAD,
    )  # fmt: skip
    refused("reviewer", [{"op": "review", "unit": PRU, "body": "merge\n@octocat"}], PR)


def test_own_repository_links_and_plain_references_are_fine():
    body = f"See https://github.com/{REPO}/issues/3 and #4, a::b is not a directive? no."
    refused("pm", [{"op": "comment", "unit": U(), "body": body}])  # contains ::
    ok = f"See https://github.com/{REPO}/pull/3 and #4 and `code`."
    n, _ = run("pm", [{"op": "comment", "unit": U(), "body": ok}])
    assert n == 1


# command line ----------------------------------------------------------------------------------


def write(tmp_path, data, raw=None):
    p = tmp_path / "intent.json"
    p.write_text(raw if raw is not None else json.dumps(data))
    return str(p)


def cli(tmp_path, data, extra=(), raw=None, role="pm", unit="issue:5"):
    fake = Fake()
    args = [
        "x",
        "--role",
        role,
        "--unit",
        unit,
        "--repo",
        REPO,
        "--intent",
        write(tmp_path, data, raw),
    ]
    return ra.main(args + list(extra), lambda repo: fake), fake


def test_cli_applies_and_dry_run_applies_nothing(tmp_path, capsys):
    code, fake = cli(tmp_path, intent("pm", [COMMENT]))
    assert code == 0 and len(fake.calls) == 1
    code, fake = cli(tmp_path, intent("pm", [COMMENT]), ["--dry-run"])
    assert code == 0 and fake.calls == []


@pytest.mark.parametrize(
    "raw",
    ["", "not json", "[1,", '{"a":1,"a":2}', "NaN", "[" * 100000, "\xff"],
)
def test_cli_malformed_json_applies_nothing(tmp_path, raw):
    code, fake = cli(tmp_path, None, raw=raw)
    assert code == 1 and fake.calls == []


def test_cli_missing_file_and_bad_args(tmp_path):
    fake = Fake()
    args = [
        "x",
        "--role",
        "pm",
        "--unit",
        "issue:5",
        "--repo",
        REPO,
        "--intent",
        str(tmp_path / "no"),
    ]
    assert ra.main(args, lambda r: fake) == 1
    base = ["x", "--role", "pm", "--intent", "f"]
    assert ra.main([*base, "--unit", "issue5", "--repo", REPO]) == 2
    assert (
        ra.main(["x", "--role", "pm", "--unit", "issue:5", "--repo", "a b", "--intent", "f"]) == 2
    )
    assert ra.main(["x"]) == 2


def test_cli_refusal_never_echoes_file_text(tmp_path, capsys):
    marker = "SECRET-MARKER ::error::"
    cli(tmp_path, intent("pm", [{"op": "comment", "unit": U(), "body": marker}]))
    assert "SECRET-MARKER" not in capsys.readouterr().out


def test_cli_unknown_role_refused(tmp_path):
    code, fake = cli(tmp_path, intent("root", [COMMENT]), role="root")
    assert code == 1 and fake.calls == []


def test_cli_client_error_reports_failure(tmp_path, capsys):
    class Boom(Fake):
        def comment(self, *a):
            raise RuntimeError("token ghs_secret")

    f = write(tmp_path, intent("pm", [COMMENT]))
    args = ["x", "--role", "pm", "--unit", "issue:5", "--repo", REPO, "--intent", f]
    assert ra.main(args, lambda r: Boom()) == 1
    assert "ghs_secret" not in capsys.readouterr().out


# security review of cc92886 --------------------------------------------------------------------


@pytest.mark.parametrize(
    "label", ["Needs-Decision", "NEEDS-DECISION", "DRIVE-HALT", "Drive-Halt", "Auto-Cleared"]
)
def test_label_guards_ignore_case(label):
    refused("pm", [{"op": "label_remove", "unit": U(), "labels": [label]}])
    if "decision" not in label.lower():  # adding needs-decision is how the PM escalates
        refused("pm", [{"op": "label_add", "unit": U(), "labels": [label]}])
        refused("pm", [{"op": "issue_create", "title": "t", "body": "b", "labels": [label]}])


@pytest.mark.parametrize("label", ["tier:senior", "Tier:Senior", "TIER:eng"])
def test_no_role_touches_tier_labels(label):
    refused("pm", [{"op": "label_add", "unit": U(), "labels": [label]}])
    refused("pm", [{"op": "label_remove", "unit": U(), "labels": [label]}])
    refused("pm", [{"op": "issue_create", "title": "t", "body": "b", "labels": [label]}])


def test_pm_may_set_priority_and_remove_ordinary_labels():
    ops = [
        {"op": "label_add", "unit": U(), "labels": ["P0"]},
        {"op": "label_remove", "unit": U(), "labels": ["bug"]},
    ]
    n, _ = run("pm", ops)
    assert n == 2


def test_engineer_label_scope():
    add = lambda *names: {"op": "label_add", "unit": U(), "labels": list(names)}  # noqa: E731
    n, _ = run("engineer", [add("needs-pm")])
    assert n == 1
    n, calls = run("engineer", [add("NEEDS-PM")])
    assert calls[0] == ("add_labels", (5, ["needs-pm"]))  # canonical name, no duplicate label
    for name in ("P1", "needs-eng", "needs-decision", "enhancement"):
        refused("engineer", [add(name)])
    refused("engineer", [add("needs-pm", "P1")])
    refused("engineer", [{"op": "label_remove", "unit": U(), "labels": ["needs-pm"]}])


def test_architect_label_scope():
    add = lambda *names: {"op": "label_add", "unit": U(), "labels": list(names)}  # noqa: E731
    n, _ = run("architect", [add("needs-pm", "needs-skeptic", "enhancement")])
    assert n == 1
    for name in ("P1", "needs-eng", "bug"):
        refused("architect", [add(name)])
    refused("architect", [{"op": "issue_create", "title": "t", "body": "b", "labels": ["P1"]}])
    n, _ = run(
        "architect", [{"op": "issue_create", "title": "t", "body": "b", "labels": ["enhancement"]}]
    )
    assert n == 1  # fmt: skip


@pytest.mark.parametrize("role", ["reviewer", "security", "skeptic"])
def test_review_roles_have_no_label_operations(role):
    unit = ("pr", 7) if role != "skeptic" else ("issue", 5)
    u = {"kind": unit[0], "number": unit[1]}
    refused(role, [{"op": "label_add", "unit": u, "labels": ["needs-pm"]}], unit)
    refused(role, [{"op": "label_remove", "unit": u, "labels": ["needs-pm"]}], unit)


def test_security_issue_create_carries_no_labels():
    op = {"op": "issue_create", "title": "t", "body": "b", "labels": ["bug"]}
    refused("security", [op], PR)
    n, _ = run("security", [{"op": "issue_create", "title": "t", "body": "b"}], PR)
    assert n == 1


def test_unknown_labels_are_never_created():
    c = Fake(known=["needs-pm"])
    ops = [COMMENT, {"op": "label_add", "unit": U(), "labels": ["needs-pm"]}]
    assert ra.apply(intent("pm", ops), "pm", ("issue", 5), REPO, c) == 2
    c = Fake(known=["bug"])
    with pytest.raises(ra.Refused):
        ra.apply(intent("pm", ops), "pm", ("issue", 5), REPO, c)
    assert not [x for x in c.calls if x[0] != "known_labels"]
    c = Fake(known=["bug"])
    op = {"op": "issue_create", "title": "t", "body": "b", "labels": ["P2"]}
    with pytest.raises(ra.Refused):
        ra.apply(intent("pm", [COMMENT, op]), "pm", ("issue", 5), REPO, c)
    assert c.calls == []


def test_label_lookup_failure_applies_nothing():
    class Broken(Fake):
        def known_labels(self):
            raise RuntimeError("boom")

    c = Broken()
    with pytest.raises(ra.Refused):
        ra.apply(intent("pm", [COMMENT, ALLOWED["pm"][0][1]]), "pm", ("issue", 5), REPO, c)
    assert c.calls == []


@pytest.mark.parametrize(
    "bad",
    [
        "[x]( //evil.example)",
        "[x](  \\evil.example)",
        "[x](\\evil.example)",
        "[x](\evil)",
        "[x](\n//evil.example)",
        "[ref]: https://evil.example",
        "[ref]: //evil.example",
        "text\n  [ref]: /relative",
        "> [1]: //evil.com\n\n[x][1]",
        "- [1]: //evil.com\n\n[x][1]",
        "1. [1]: //e\n\n[x][1]",
        "[1]:\\evil",
        f"https://github.com/{REPO}/../../evil",
        f"[x](https://github.com/{REPO}/%2e%2e/%2E%2E/evil)",
        f"[x](https://github.com/{REPO}/issues/..)",
        "[x](docs/../../x)",
        "[x](..)",
        "[x]( javascript:alert(1))",
        "[x](ftp://evil.example)",
    ],
)
def test_link_forms_refused(bad):
    refused("pm", [{"op": "comment", "unit": U(), "body": bad}])


def test_plain_relative_and_own_repo_links_allowed():
    for ok in (
        "[a](docs/a.md)",
        "[a](/docs/a.md)",
        "[a](#frag)",
        f"[a](https://github.com/{REPO}/pull/3)",
    ):
        n, _ = run("pm", [{"op": "comment", "unit": U(), "body": ok}])
        assert n == 1  # fmt: skip


@pytest.mark.parametrize(
    "bad",
    [
        "POSTED BY pm",
        "posted By eng",
        "closes https://github.com/owner/repo/issues/1",
        "Fixes https://github.com/owner/repo/pull/2",
        "resolved: https://github.com/owner/repo/issues/3",
    ],
)
def test_case_and_url_form_lows(bad):
    refused("pm", [{"op": "comment", "unit": U(), "body": bad}])


@pytest.mark.parametrize("repo", ["owner/..", "../repo", "./x", "owner/.", "../..", "a/b/c"])
def test_cli_rejects_dot_segments_in_repo(tmp_path, repo):
    f = write(tmp_path, intent("pm", [COMMENT]))
    args = ["x", "--role", "pm", "--unit", "issue:5", "--repo", repo, "--intent", f]
    assert ra.main(args, lambda r: Fake()) == 2
