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

Only TRUSTED authors are ever picked: author_association OWNER, MEMBER or COLLABORATOR, or a login
in trusted_bots (compared without a [bot] suffix or app/ prefix), for pull requests and issues.
A drive-halt label halts for anyone; a Drive halted: title halts only from a trusted author.
At most max_per_day (default 3) non-engineer picks per unit per UTC day (counted from bot markers,
dated by comment created_at, against state `now`); the next pick returns role needs-human for the
workflow to label needs-decision and mark with a needs-human marker. A marker counts only at the
start of a line and only on a comment of its own unit (a milestone-N marker may sit on any issue).
Extra optional state keys: trusted_bots, now, and per pull request author, author_association,
cross_repository (a branch name from a fork or draft never hides an issue). `files` entries are
strings or {filename, previous_filename}; both names of a rename are classified.

Issue text is data. It is never copied to the output: the output is built from integers and
fixed words only.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime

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


ENGINEERS = frozenset({"engineer", "senior-engineer"})


def _login(value):
    """A login without the [bot] suffix or app/ prefix, so both forms of a bot compare equal."""
    if not isinstance(value, str) or not value:
        return None
    value = value.removeprefix("app/")
    return value.removesuffix("[bot]") or None


def _trusted(item, state):
    if item.get("author_association") in TRUSTED_ASSOCIATIONS:
        return True
    login = _login(item.get("author"))
    bots = {_login(b) for b in state.get("trusted_bots") or [] if isinstance(b, str)}
    return login is not None and login in bots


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
    """Well-formed open issues from trusted authors; anything else is dropped."""
    out = []
    for i in state["issues"]:
        if (
            isinstance(i, dict)
            and _num(i.get("number"))
            and isinstance(i.get("title"), str)
            and str(i.get("state", "")).lower() == "open"
            and _labels(i) is not None
            and isinstance(i.get("comments"), list)
            and _trusted(i, state)
        ):
            out.append(i)
    return out


def _halted(state):
    for i in state["issues"]:
        if not isinstance(i, dict) or str(i.get("state", "open")).lower() == "closed":
            continue
        if "drive-halt" in (_labels(i) or ()):
            return True
        if str(i.get("title", "")).startswith("Drive halted:") and _trusted(i, state):
            return True
    return False


def _handled(state):
    """Markers posted by a bot on a comment of their own unit: a list of (role, unit, hash, day)."""
    bots = {_login(b) for b in state.get("bots", []) if isinstance(b, str)} - {None}
    found = []
    for kind, key in (("issue", "issues"), ("pr", "pulls")):
        for item in state[key]:
            if not isinstance(item, dict) or not isinstance(item.get("comments"), list):
                continue
            number = _num(item.get("number"))
            if number is None:
                continue
            for c in item["comments"]:
                if not isinstance(c, dict) or _login(c.get("author")) not in bots:
                    continue
                created = c.get("created_at")
                day = created[:10] if isinstance(created, str) and _TIME.fullmatch(created) else ""
                for role, unit, h in role_marker.parse_markers(c.get("body")):
                    own = unit == f"{kind}-{number}"
                    if own or (kind == "issue" and unit.startswith("milestone-")):
                        found.append((role, unit, h, day))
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
            and _trusted(p, state)
        ):
            continue
        out.append(p)
    return sorted(out, key=lambda p: p["number"])


def _has(pull, context):
    return any(
        isinstance(s, dict) and s.get("context") == context and s.get("state") in DECIDED
        for s in pull["statuses"]
    )


def _listing_line(entry):
    """One classify() line: `old<TAB>new` for a rename, else the name. None when malformed."""
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict) and isinstance(entry.get("filename"), str):
        prev = entry.get("previous_filename")
        if prev is None or prev == "":
            return entry["filename"]
        if isinstance(prev, str):
            return f"{prev}\t{entry['filename']}"
    return None


def _risky(pull, codeowners):
    files = pull.get("files")
    if not isinstance(codeowners, str) or not isinstance(files, list):
        return True
    lines = [_listing_line(f) for f in files]
    if any(line is None for line in lines):
        return True
    try:
        return report_verdict.classify("\n".join(lines), pull.get("changed_files"), codeowners)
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


def _drive_safe(issue, milestone, branches, state):
    created = issue.get("created_at")
    return (
        issue.get("milestone") == milestone["title"]
        and not _plain_skip(issue)
        and "needs-pm" not in _labels(issue)
        and isinstance(created, str)
        and _TIME.fullmatch(created) is not None
        and _trusted(issue, state)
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


DEFAULT_MAX_PER_DAY = 3


def pick(state, max_per_day=DEFAULT_MAX_PER_DAY):
    """Return {role, unit, number, kind, state_hash} for the next unit of work, or None.

    The role is needs-human when a non-engineer unit has used its max_per_day picks today.
    """
    if type(max_per_day) is not int or max_per_day < 1:
        max_per_day = DEFAULT_MAX_PER_DAY
    try:
        return _pick(state, max_per_day)
    except Exception:
        return None


def _pick(state, max_per_day):
    if not isinstance(state, dict):
        return None
    if not isinstance(state.get("issues"), list) or not isinstance(state.get("pulls"), list):
        return None
    if _halted(state):
        return None
    marks = _handled(state)
    handled = {(r, u, h) for r, u, h, _ in marks}
    in_flight = {u for u in state.get("in_flight") or [] if isinstance(u, str)}
    now = state.get("now")
    today = now[:10] if isinstance(now, str) and _TIME.fullmatch(now) else None

    def offer(role, kind, number, h):
        """The result for this unit and role, or None when it is handled, claimed or reported."""
        unit = f"{kind}-{number}"
        if unit in in_flight or (role, unit, h) in handled:
            return None
        if role not in ENGINEERS:
            used = sum(
                1
                for r, u, _, day in marks
                if u == unit
                and r not in ENGINEERS
                and r != "needs-human"
                and today in (None, day, "")
            )
            if used >= max_per_day:
                if ("needs-human", unit, h) in handled:
                    return None
                return _result("needs-human", kind, number, h)
        return _result(role, kind, number, h)

    pulls = _pulls(state)
    for p in pulls:
        h = p["head_sha"].lower()
        if not _has(p, VERDICT):
            r = offer("reviewer", "pr", p["number"], h)
            if r:
                return r
    for p in pulls:
        h = p["head_sha"].lower()
        if _has(p, VERDICT) and not _has(p, SECURITY) and _risky(p, state.get("codeowners")):
            r = offer("security", "pr", p["number"], h)
            if r:
                return r

    issues = [i for i in _issues(state) if not _plain_skip(i)]
    for i in sorted(issues, key=lambda i: i["number"]):
        if "needs-pm" in _labels(i):
            r = offer("pm", "issue", i["number"], issue_hash(i))
            if r:
                return r

    milestone = _lowest_milestone(state)
    ready = []
    if milestone is not None:
        # Only a same-repository, non-draft branch holds an issue: a fork cannot claim one by name.
        branches = {
            int(m.group(1))
            for p in state["pulls"]
            if isinstance(p, dict)
            and p.get("cross_repository") is False
            and p.get("draft") is not True
            and isinstance(p.get("head_ref"), str)
            for m in [_DRIVE_BRANCH.match(p["head_ref"])]
            if m
        }
        ready = sorted(
            (i for i in _issues(state) if _drive_safe(i, milestone, branches, state)), key=_rank
        )
        if not ready:
            r = offer(
                "pm", "milestone", milestone["number"], milestone_hash(milestone, _issues(state))
            )
            if r:
                return r
    for i in ready:
        role = "senior-engineer" if "tier:senior" in _labels(i) else "engineer"
        r = offer(role, "issue", i["number"], issue_hash(i))
        if r:
            return r

    for label, role in (("needs-skeptic", "skeptic"), ("needs-architect", "architect")):
        for i in sorted(issues, key=lambda i: i["number"]):
            if label in _labels(i):
                r = offer(role, "issue", i["number"], issue_hash(i))
                if r:
                    return r
    return None


def _gh(*args):
    out = subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout


def _pages(*args):
    """Every page of a paginated REST list, flattened (--paginate, so nothing is truncated)."""
    pages = json.loads(_gh("api", "--paginate", "--slurp", *args))
    return [row for page in pages for row in page]


def rest_files(rows):
    """Files of a pull request from the REST listing; a rename keeps both names."""
    out = []
    for f in rows:
        entry = {"filename": f["filename"]}
        if f.get("previous_filename"):
            entry["previous_filename"] = f["previous_filename"]
        out.append(entry)
    return out


def _unit_number(url):
    tail = str(url).rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def gather(codeowners_path):
    """Read the state with gh, paginated REST throughout. `codeowners_path` must be the default
    branch's CODEOWNERS, never a pull request checkout, or a change could narrow its own review.
    Comment authors come from REST (`user.login`, documented with the [bot] suffix:
    https://docs.github.com/en/rest/issues/comments); the selector accepts either form.
    UNVERIFIED against live GitHub beyond one read-only run. Any error raises, and main treats
    that as nothing to do."""
    repo = os.environ["GITHUB_REPOSITORY"]
    bots = [b for b in os.environ.get("ROLE_BOTS", "github-actions[bot]").split(",") if b]
    trusted_bots = [
        b for b in os.environ.get("ROLE_TRUSTED_BOTS", "dependabot[bot]").split(",") if b
    ]
    milestones = [
        {"title": m["title"], "number": m["number"], "due_on": m.get("due_on")}
        for m in _pages(f"repos/{repo}/milestones?state=open&per_page=100")
    ]
    comments = {}
    for c in _pages(f"repos/{repo}/issues/comments?per_page=100"):
        n = _unit_number(c.get("issue_url"))
        if n is not None:
            comments.setdefault(n, []).append(
                {
                    "author": (c.get("user") or {}).get("login"),
                    "body": c.get("body") or "",
                    "created_at": c.get("created_at"),
                }
            )
    issues = []
    for i in _pages(f"repos/{repo}/issues?state=open&per_page=100"):
        if "pull_request" in i:
            continue
        number = i["number"]
        row = {
            "number": number,
            "title": i["title"],
            "body": i.get("body") or "",
            "state": i["state"].lower(),
            "labels": [x["name"] for x in i["labels"]],
            "milestone": (i.get("milestone") or {}).get("title"),
            "created_at": i["created_at"],
            "author": (i.get("user") or {}).get("login"),
            "author_association": i.get("author_association"),
            "comments": comments.get(number, []),
            "open_blockers": 1,  # unknown counts as blocked
        }
        if i.get("milestone") and i.get("author_association") in TRUSTED_ASSOCIATIONS:
            try:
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
    for p in _pages(f"repos/{repo}/pulls?state=open&per_page=100"):
        number = p["number"]
        sha = p["head"]["sha"]
        head_repo = (p["head"].get("repo") or {}).get("full_name") or ""
        statuses = _pages(f"repos/{repo}/commits/{sha}/statuses?per_page=100")
        detail = json.loads(_gh("api", f"repos/{repo}/pulls/{number}"))
        pulls.append(
            {
                "number": number,
                "head_sha": sha,
                "head_ref": p["head"]["ref"],
                "draft": p.get("draft", False),
                "cross_repository": head_repo.lower() != repo.lower(),
                "author": (p.get("user") or {}).get("login"),
                "author_association": p.get("author_association"),
                "files": rest_files(_pages(f"repos/{repo}/pulls/{number}/files?per_page=100")),
                "changed_files": detail["changed_files"],
                "statuses": [{"context": s["context"], "state": s["state"]} for s in statuses],
                "comments": comments.get(number, []),
            }
        )
    with open(codeowners_path, encoding="utf-8") as f:
        codeowners = f.read()
    return {
        "bots": bots,
        "trusted_bots": trusted_bots,
        "now": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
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
        raw = os.environ.get("ROLE_MAX_PER_DAY", "")
        result = pick(state, int(raw) if raw.isdigit() else DEFAULT_MAX_PER_DAY)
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
