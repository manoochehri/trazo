"""Deterministic selector of the next unit of work and the role it calls for (#446, part of #443).

pick(state) is a pure function over GitHub state already read into a dict; it makes no network
call. main() reads the state from a JSON file (or gathers it with `gh`) and prints:

    role=<role|none>
    unit=<issue-N|pr-N|milestone-N>
    state_hash=<hex>

Order, first match wins (ADR 0024 halt; architect design on #443):
  0. any open issue labeled drive-halt (or titled Drive halted:) returns nothing
  1. pull request without a trazo/verdict (success or failure) on its head: reviewer
  2. risky pull request without a trazo/security on its head: security. Risky is
     scripts/report_verdict.py classify(), the one classifier; a short or missing listing is risky
  3. issue labeled needs-pm, or the lowest open milestone with no drive-safe open issue: pm
  4. drive-safe issue in the lowest open milestone, priority then age then number: engineer, or
     senior-engineer when labeled tier:senior
  5. issue labeled needs-skeptic: skeptic
  6. issue labeled needs-architect: architect
Skipped everywhere: a unit with a bot marker (scripts/role_marker.py) for that role and the current
state hash, a unit listed in in_flight, draft pull requests, and issues labeled needs-decision or
epic or titled Decide. Anything malformed is skipped, and a malformed whole state returns nothing.

Input state (all keys required unless noted; times are ISO 8601 strings):
  bots         logins whose comments may carry a marker
  codeowners   text of .github/CODEOWNERS
  milestones   [{title, number, due_on|null}] open milestones
  issues       open issues [{number, title, body, state, labels[str], milestone|null, created_at,
               author_association, open_blockers (int), comments [{author, body}]}]
  pulls        open pull requests [{number, head_sha, head_ref, draft, files[str], changed_files,
               statuses [{context, state}] for the head, comments}]
  in_flight    optional list of unit ids a run already holds

Issue text is data. It is never copied to the output: the output is built from integers and
fixed words only.
"""

import hashlib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import report_verdict  # noqa: E402
import role_marker  # noqa: E402

SKIP_LABELS = frozenset({"needs-decision", "epic"})
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
VERDICT = "trazo/verdict"
SECURITY = "trazo/security"
DECIDED = ("success", "failure")
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_SHA = re.compile(r"[0-9a-f]{7,64}")
_PRIORITY = re.compile(r"P[0-9]")
_DRIVE_BRANCH = re.compile(r"issue-([0-9]+)(?:-|$)")


def _num(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _labels(item):
    raw = item.get("labels")
    if not isinstance(raw, list):
        return None
    return frozenset(x for x in raw if isinstance(x, str))


def _digest(parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def issue_hash(issue):
    """State hash of an issue: what a role reacts to (text, labels, milestone), not its comments."""
    return _digest(
        [
            issue.get("title"),
            issue.get("body"),
            sorted(_labels(issue) or ()),
            issue.get("milestone"),
        ]
    )


def milestone_hash(milestone, issues):
    """State hash of a milestone: its number and its open issues with their labels."""
    members = sorted(
        (i["number"], sorted(_labels(i) or ()))
        for i in issues
        if isinstance(i, dict)
        and _num(i.get("number"))
        and i.get("milestone") == milestone.get("title")
        and str(i.get("state", "open")).lower() == "open"
    )
    return _digest([milestone.get("number"), members])


def _issues(state):
    """Well-formed open issues; anything else is dropped."""
    out = []
    for i in state["issues"]:
        if (
            isinstance(i, dict)
            and _num(i.get("number"))
            and isinstance(i.get("title"), str)
            and str(i.get("state", "")).lower() == "open"
            and _labels(i) is not None
            and isinstance(i.get("comments"), list)
        ):
            out.append(i)
    return out


def _halted(state):
    for i in state["issues"]:
        if not isinstance(i, dict) or str(i.get("state", "open")).lower() == "closed":
            continue
        if "drive-halt" in (_labels(i) or ()) or str(i.get("title", "")).startswith(
            "Drive halted:"
        ):
            return True
    return False


def _handled(state):
    """Set of (role, unit, hash) markers posted by a bot anywhere in the state."""
    bots = {b for b in state.get("bots", []) if isinstance(b, str) and b}
    found = set()
    for item in [*state["issues"], *state["pulls"]]:
        if not isinstance(item, dict) or not isinstance(item.get("comments"), list):
            continue
        for c in item["comments"]:
            if isinstance(c, dict) and c.get("author") in bots:
                found.update(role_marker.parse_markers(c.get("body")))
    return found


def _pulls(state):
    out = []
    for p in state["pulls"]:
        if not (
            isinstance(p, dict)
            and _num(p.get("number"))
            and isinstance(p.get("head_sha"), str)
            and _SHA.fullmatch(p["head_sha"].lower())
            and isinstance(p.get("statuses"), list)
            and p.get("draft") is not True
        ):
            continue
        out.append(p)
    return sorted(out, key=lambda p: p["number"])


def _has(pull, context):
    return any(
        isinstance(s, dict) and s.get("context") == context and s.get("state") in DECIDED
        for s in pull["statuses"]
    )


def _risky(pull, codeowners):
    files = pull.get("files")
    if not isinstance(codeowners, str) or not isinstance(files, list):
        return True
    if not all(isinstance(f, str) for f in files):
        return True
    try:
        return report_verdict.classify("\n".join(files), pull.get("changed_files"), codeowners)
    except Exception:
        return True


def _milestone_order(m):
    due = m.get("due_on")
    return (
        (0, due, m["number"])
        if isinstance(due, str) and _TIME.fullmatch(due)
        else (1, "", m["number"])
    )


def _lowest_milestone(state):
    ms = [
        m
        for m in state.get("milestones", [])
        if isinstance(m, dict) and isinstance(m.get("title"), str) and _num(m.get("number"))
    ]
    return min(ms, key=_milestone_order) if ms else None


def _plain_skip(issue):
    """True for an issue no role works on: waiting on the owner, an epic, or a Decide: ask."""
    return bool(SKIP_LABELS & _labels(issue)) or issue["title"].startswith("Decide:")


def _drive_safe(issue, milestone, branches):
    created = issue.get("created_at")
    return (
        issue.get("milestone") == milestone["title"]
        and not _plain_skip(issue)
        and "needs-pm" not in _labels(issue)
        and isinstance(created, str)
        and _TIME.fullmatch(created) is not None
        and issue.get("author_association") in TRUSTED_ASSOCIATIONS
        and type(issue.get("open_blockers")) is int
        and issue["open_blockers"] == 0
        and issue["number"] not in branches
    )


def _rank(issue):
    ranks = sorted(x for x in _labels(issue) if _PRIORITY.fullmatch(x))
    return (ranks[0] if ranks else "P9", issue["created_at"], issue["number"])


def _result(role, kind, number, state_hash):
    return {"role": role, "unit": f"{kind}-{number}", "number": number, "kind": kind,
            "state_hash": state_hash}  # fmt: skip


def pick(state):
    """Return {role, unit, number, kind, state_hash} for the next unit of work, or None."""
    try:
        return _pick(state)
    except Exception:
        return None


def _pick(state):
    if not isinstance(state, dict):
        return None
    if not isinstance(state.get("issues"), list) or not isinstance(state.get("pulls"), list):
        return None
    if _halted(state):
        return None
    handled = _handled(state)
    in_flight = {u for u in state.get("in_flight") or [] if isinstance(u, str)}

    def open_unit(role, kind, number, h):
        unit = f"{kind}-{number}"
        return unit not in in_flight and (role, unit, h) not in handled

    pulls = _pulls(state)
    for p in pulls:
        h = p["head_sha"].lower()
        if not _has(p, VERDICT) and open_unit("reviewer", "pr", p["number"], h):
            return _result("reviewer", "pr", p["number"], h)
    for p in pulls:
        h = p["head_sha"].lower()
        if (
            _has(p, VERDICT)
            and not _has(p, SECURITY)
            and _risky(p, state.get("codeowners"))
            and open_unit("security", "pr", p["number"], h)
        ):
            return _result("security", "pr", p["number"], h)

    issues = [i for i in _issues(state) if not _plain_skip(i)]
    for i in sorted(issues, key=lambda i: i["number"]):
        if "needs-pm" in _labels(i):
            h = issue_hash(i)
            if open_unit("pm", "issue", i["number"], h):
                return _result("pm", "issue", i["number"], h)

    milestone = _lowest_milestone(state)
    ready = []
    if milestone is not None:
        branches = {
            int(m.group(1))
            for p in state["pulls"]
            if isinstance(p, dict) and isinstance(p.get("head_ref"), str)
            for m in [_DRIVE_BRANCH.match(p["head_ref"])]
            if m
        }
        ready = sorted(
            (i for i in _issues(state) if _drive_safe(i, milestone, branches)), key=_rank
        )
        if not ready:
            h = milestone_hash(milestone, _issues(state))
            if open_unit("pm", "milestone", milestone["number"], h):
                return _result("pm", "milestone", milestone["number"], h)
    for i in ready:
        role = "senior-engineer" if "tier:senior" in _labels(i) else "engineer"
        h = issue_hash(i)
        if open_unit(role, "issue", i["number"], h):
            return _result(role, "issue", i["number"], h)

    for label, role in (("needs-skeptic", "skeptic"), ("needs-architect", "architect")):
        for i in sorted(issues, key=lambda i: i["number"]):
            h = issue_hash(i)
            if label in _labels(i) and open_unit(role, "issue", i["number"], h):
                return _result(role, "issue", i["number"], h)
    return None


def _gh(*args):
    out = subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout


def gather(codeowners_path):
    """Read the state with gh. UNVERIFIED against live GitHub: field names follow `gh ... --json`
    help output and https://docs.github.com/en/rest/commits/statuses. Any error raises, and main
    treats that as nothing to do."""
    repo = os.environ["GITHUB_REPOSITORY"]
    bots = [b for b in os.environ.get("ROLE_BOTS", "github-actions[bot]").split(",") if b]
    milestones = [
        {"title": m["title"], "number": m["number"], "due_on": m.get("due_on")}
        for m in json.loads(_gh("api", f"repos/{repo}/milestones?state=open&per_page=100"))
    ]
    issues = []
    for i in json.loads(
        _gh(
            "issue",
            "list",
            "--state",
            "open",
            "--limit",
            "200",
            "--json",
            "number,title,body,labels,milestone,createdAt,comments,state",
        )  # fmt: skip
    ):
        number = i["number"]
        in_milestone = bool(i.get("milestone"))
        row = {
            "number": number,
            "title": i["title"],
            "body": i.get("body") or "",
            "state": i["state"].lower(),
            "labels": [x["name"] for x in i["labels"]],
            "milestone": (i.get("milestone") or {}).get("title"),
            "created_at": i["createdAt"],
            "comments": [
                {"author": (c.get("author") or {}).get("login"), "body": c.get("body", "")}
                for c in i["comments"]
            ],
            "author_association": "",  # unknown is untrusted
            "open_blockers": 1,  # unknown counts as blocked
        }
        if in_milestone:
            try:
                row["author_association"] = _gh(
                    "api", f"repos/{repo}/issues/{number}", "-q", ".author_association"
                ).strip()
                row["open_blockers"] = int(
                    _gh(
                        "issue",
                        "view",
                        str(number),
                        "--json",
                        "blockedBy",
                        "-q",
                        '[.blockedBy.nodes[] | select(.state == "OPEN")] | length',
                    )  # fmt: skip
                )
            except Exception:  # noqa: S110
                pass  # keep the fail-closed value of 1
        issues.append(row)
    pulls = []
    for p in json.loads(
        _gh(
            "pr",
            "list",
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,headRefOid,headRefName,isDraft,changedFiles",
        )  # fmt: skip
    ):
        number = p["number"]
        statuses = json.loads(
            _gh("api", f"repos/{repo}/commits/{p['headRefOid']}/statuses?per_page=100")
        )
        # Paginated, so a large pull request lists every file; a short list is risky anyway.
        files = [
            f["filename"]
            for page in json.loads(
                _gh(
                    "api",
                    "--paginate",
                    "--slurp",
                    f"repos/{repo}/pulls/{number}/files?per_page=100",
                )
            )
            for f in page
        ]
        comments = [
            c
            for page in json.loads(
                _gh(
                    "api",
                    "--paginate",
                    "--slurp",
                    f"repos/{repo}/issues/{number}/comments?per_page=100",
                )
            )
            for c in page
        ]
        pulls.append(
            {
                "number": p["number"],
                "head_sha": p["headRefOid"],
                "head_ref": p["headRefName"],
                "draft": p["isDraft"],
                "files": files,
                "changed_files": p["changedFiles"],
                "statuses": [{"context": s["context"], "state": s["state"]} for s in statuses],
                "comments": [
                    {"author": (c.get("user") or {}).get("login"), "body": c.get("body", "")}
                    for c in comments
                ],
            }
        )
    with open(codeowners_path, encoding="utf-8") as f:
        codeowners = f.read()
    return {
        "bots": bots,
        "codeowners": codeowners,
        "milestones": milestones,
        "issues": issues,
        "pulls": pulls,
        "in_flight": [],
    }


def main(argv):
    try:
        if len(argv) == 3 and argv[1] == "--state":
            with open(argv[2], encoding="utf-8") as f:
                state = json.load(f)
        elif len(argv) == 3 and argv[1] == "--gather":
            state = gather(argv[2])
        else:
            print(__doc__, file=sys.stderr)
            return 2
        result = pick(state)
    except Exception:
        result = None  # fail closed: unreadable state is nothing to do
    if result is None:
        print("role=none")
        return 0
    print(f"role={result['role']}")
    print(f"unit={result['unit']}")
    print(f"state_hash={result['state_hash']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
