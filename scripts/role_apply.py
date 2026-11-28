"""Apply a role's intent file to GitHub, and nothing the role allowlist does not list (issue #445).

Design: the architect comment on #443 (Roles run through the drive). A role (an LLM with no write
token) writes an intent file; this script, run by a job with no LLM, validates the WHOLE file
against that role's allowlist schema and applies it only if every operation passes. Any error
refuses the file and applies nothing (fail closed). The unit (issue or pull request), the role, the
head commit and the sensitivity flag come from the trusted caller on the command line, never from
the file.

Usage:
  role_apply.py --role ROLE --unit issue:N|pr:N --repo OWNER/NAME --intent FILE
                [--head SHA] [--sensitive] [--dry-run]
Exit 0 applied (or valid on --dry-run), 1 refused or failed, 2 usage. Refusal messages name the
operation index and a fixed reason; they never echo the file's text.

Intent file (JSON object):
  {"version": 1, "role": "pm", "unit": {"kind": "issue", "number": 445},
   "operations": [{"op": "comment", "unit": {...}, "body": "..."}, ...]}
Operations: comment, label_add, label_remove, review, status, issue_create, milestone_create,
milestone_edit. Each unit-targeted operation carries a unit that must equal the run's unit.

The schemas below are data. To change what a role may do, change ROLES, not the code.
"""

import argparse
import json
import re
import subprocess
import sys
import unicodedata

VERSION = 1
MAX_FILE_BYTES = 200_000
MAX_OPS = 20
MAX_BODY = 20_000
MAX_TITLE = 100
MAX_DESC = 2_000
MAX_LABELS = 10
MAX_STATUS_DESC = 140

# Operation field specs: name -> (kind, required). Kinds are checked in _check_field.
OP_FIELDS = {
    "comment": {"unit": ("unit", True), "body": ("body", True)},
    "label_add": {"unit": ("unit", True), "labels": ("labels", True)},
    "label_remove": {"unit": ("unit", True), "labels": ("labels", True)},
    "review": {"unit": ("unit", True), "body": ("body", True)},
    "status": {
        "unit": ("unit", True),
        "context": ("context", True),
        "state": ("state", True),
        "description": ("status_desc", True),
    },
    "issue_create": {
        "title": ("title", True),
        "body": ("body", True),
        "labels": ("labels", False),
    },
    "milestone_create": {"title": ("title", True), "description": ("desc", False)},
    "milestone_edit": {
        "number": ("int", True),
        "title": ("title", False),
        "description": ("desc", False),
    },
}
# Operations that act on the run's unit and so must name it.
UNIT_OPS = {"comment", "label_add", "label_remove", "review", "status"}
STATES = ("success", "failure", "pending")

# Denied for every role, whatever its schema says. Named so the refusal reads clearly; an operation
# outside OP_FIELDS is refused anyway (unknown), and so is any role schema that lists a denied one.
HARD_DENIED_OPS = frozenset(
    {
        "merge", "auto_merge", "tag", "release", "settings", "secret", "variable", "ruleset",
        "codeowners", "file", "commit", "push", "branch", "workflow", "dispatch", "label_create",
        "label_delete", "issue_close", "pr_close", "milestone_close", "milestone_delete",
        "collaborator", "webhook", "app", "environment",
    }
)  # fmt: skip
# A field that points outside this repository, or at another unit, is denied by name.
OUTSIDE_FIELDS = frozenset({"repo", "repository", "owner", "url", "target", "sha", "head", "path"})
# Never removed by any role: only the owner clears these. Never added: the workflow owns drive-halt.
# Compared case-insensitively (GitHub treats label names that way), both sides casefolded.
NEVER_REMOVE = frozenset({"needs-decision", "drive-halt", "auto-cleared"})
NEVER_ADD = frozenset({"drive-halt", "auto-cleared"})
# No role touches these: tier labels are the Coordinator's call.
NEVER_TOUCH_PREFIXES = ("tier:",)

ROLES = {
    "pm": {
        "label": "pm",
        "emoji": "🧭",
        "units": ("issue", "pr"),
        "ops": {
            "comment": {},
            "label_add": {},
            "label_remove": {},
            "issue_create": {},
            "milestone_create": {},
            "milestone_edit": {},
        },
        # None means any existing label outside the never-lists; a tuple lists the only names.
        "labels_add": None,
        "labels_remove": None,
    },
    "engineer": {
        "label": "eng",
        "emoji": "🛠️",
        "units": ("issue",),
        "ops": {"comment": {}, "label_add": {}},
        "labels_add": ("needs-pm",),
    },
    "reviewer": {
        "label": "reviewer",
        "emoji": "🔎",
        "units": ("pr",),
        "ops": {
            "comment": {},
            "review": {"first_line": ("merge", "merge after fixes", "don't merge")},
            "status": {"context": "trazo/verdict"},
        },
    },
    "security": {
        "label": "security",
        "emoji": "🛡️",
        "units": ("pr", "issue"),
        "ops": {
            "comment": {},
            "review": {"first_line": ("pass", "fail")},
            "status": {"context": "trazo/security"},
            "issue_create": {},
        },
    },
    "skeptic": {
        "label": "skeptic",
        "emoji": "🧪",
        "units": ("issue", "pr"),
        "ops": {
            "comment": {"first_line": ("holds", "holds with caveats", "does not hold")},
        },
    },
    "architect": {
        "label": "architect",
        "emoji": "🏛️",
        "units": ("issue", "pr"),
        "ops": {"comment": {}, "issue_create": {}, "label_add": {}},
        "labels_add": ("needs-pm", "needs-skeptic", "enhancement"),
    },
}

# Text rules -----------------------------------------------------------------------------------

_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 :_.-]{0,49}")
_MENTION = re.compile(r"[@＠﹫][A-Za-z0-9_-]")
_ENTITY = re.compile(r"&(#|commat;|colon;|num;)", re.I)
_URL = re.compile(r"""(?i)\b[a-z][a-z0-9+.-]*://[^\s)\]>"'`]*""")
_BAD_SCHEME = re.compile(r"(?i)\b(javascript|data|vbscript|file|mailto|ftp):")
_CROSS_REF = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[0-9]+")
_CLOSING = re.compile(
    r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b[:\s]+\S*(#[0-9]+|/(issues|pull)/[0-9]+)"
)
# A reference definition can sit in a quote or list item, and needs no space after the colon, so
# any "]:" is refused rather than trying to parse CommonMark.
_REF_DEF = re.compile(r"\]:")
_DOTDOT = re.compile(r"(?i)(^|[/\\])(\.|%2e){2}([/?#]|$)")
_LINK_TARGET = re.compile(r"\]\(\s*([^)\s]*)")
_TAG = re.compile(r"<(/?)([A-Za-z]*)([^>]*)>?")
_ALLOWED_TAGS = frozenset({"details", "summary"})


def _allowed_urls(repo):
    return re.compile(r"(?i)https://github\.com/" + re.escape(repo) + r"(?:[/#?][^\s)\]>\"'`]*)?")


def text_problem(value, repo, *, multiline, low, high):
    """Return a fixed reason string if value is not safe text, else None."""
    if not isinstance(value, str):
        return "not a string"
    if not low <= len(value) <= high:
        return "length out of range"
    if value != value.strip():
        return "leading or trailing whitespace"
    for ch in value:
        cat = unicodedata.category(ch)
        if ch in "\n\t" and multiline:
            continue
        if cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            return "control or invisible character"
    norm = unicodedata.normalize("NFKC", value)
    for form in (value, norm):
        if "::" in form or "##[" in form or "${{" in form:
            return "workflow command or expression syntax"
        if _MENTION.search(form):
            return "mention"
        if _ENTITY.search(form):
            return "character reference"
        if _CROSS_REF.search(form):
            return "reference outside this repository"
        if _CLOSING.search(form):
            return "closing keyword"
        if "![" in form or _REF_DEF.search(form):
            return "embedded image or reference-style link"
        for m in _LINK_TARGET.finditer(form):
            target = m.group(1)
            if _DOTDOT.search(target):
                return "parent path segment in a link"
            if target.startswith("//") or "\\" in target:
                return "protocol-relative or backslash link"
            if re.match(r"(?i)[a-z][a-z0-9+.-]*:", target) and not _allowed_urls(repo).fullmatch(
                target
            ):
                return "link outside this repository"
        if "posted by" in form.lower():
            return "attribution footer"
        if _BAD_SCHEME.search(form):
            return "disallowed link scheme"
        for m in _TAG.finditer(form):
            if m.group(2).lower() not in _ALLOWED_TAGS or m.group(3).strip():
                return "markup"
        if "<" in form and not _TAG.search(form):
            return "markup"
    allowed = _allowed_urls(repo)
    for form in (value, norm):
        for m in _URL.finditer(form):
            if not allowed.fullmatch(m.group(0)) or _DOTDOT.search(m.group(0)):
                return "link outside this repository"
        if re.search(r"(?i)\bwww\.", form):
            return "link outside this repository"
    return None


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 10**9


class Refused(Exception):
    """The file is not applied. The message is fixed text; it never quotes the file."""


def _check_field(kind, value, repo, units):
    """Return a reason string if the field value is bad, else None."""
    if kind == "unit":
        if (
            not isinstance(value, dict)
            or set(value) != {"kind", "number"}
            or value["kind"] not in ("issue", "pr")
            or not _is_int(value["number"])
        ):
            return "malformed unit"
        return None
    if kind == "body":
        return text_problem(value, repo, multiline=True, low=1, high=MAX_BODY)
    if kind == "desc":
        return text_problem(value, repo, multiline=True, low=1, high=MAX_DESC)
    if kind == "title":
        return text_problem(value, repo, multiline=False, low=1, high=MAX_TITLE)
    if kind == "status_desc":
        return text_problem(value, repo, multiline=False, low=1, high=MAX_STATUS_DESC)
    if kind == "int":
        return None if _is_int(value) else "not a positive whole number"
    if kind == "state":
        return None if value in STATES else "state not allowed"
    if kind == "context":
        return None if isinstance(value, str) else "not a string"
    if kind == "labels":
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_LABELS:
            return "labels must be a list of 1 to 10"
        for name in value:
            if not isinstance(name, str) or not _LABEL.fullmatch(name):
                return "malformed label"
        if len({n.casefold() for n in value}) != len(value):
            return "duplicate label"
        return None
    return "unknown field kind"  # pragma: no cover


def validate(intent, role, unit, repo, *, head="", sensitive=False):
    """Return the list of operations if the whole file is valid for this role and unit.

    Raises Refused with a fixed reason otherwise. unit is (kind, number).
    """
    schema = ROLES.get(role)
    if schema is None:
        raise Refused("unknown role")
    for op_name in schema["ops"]:
        if op_name in HARD_DENIED_OPS or op_name not in OP_FIELDS:
            raise Refused("role schema lists a denied operation")
    if unit[0] not in schema["units"]:
        raise Refused("this role may not run on that kind of unit")
    if not isinstance(intent, dict) or set(intent) != {"version", "role", "unit", "operations"}:
        raise Refused("malformed intent file")
    if intent["version"] != VERSION or isinstance(intent["version"], bool):
        raise Refused("unsupported version")
    if intent["role"] != role:
        raise Refused("file role differs from the run role")
    if _check_field("unit", intent["unit"], repo, None) or (
        (intent["unit"]["kind"], intent["unit"]["number"]) != unit
    ):
        raise Refused("file unit differs from the unit this run was started for")
    ops = intent["operations"]
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS:
        raise Refused("operations must be a list of 1 to 20")
    for i, op in enumerate(ops):
        try:
            _validate_op(op, schema, role, unit, repo, head, sensitive)
        except Refused as e:
            raise Refused(f"operation {i}: {e}") from None
    return ops


def _check_labels(name, op, schema):
    """Label rules, all case-insensitive: the never-lists, tier labels, then the role scope."""
    if name not in ("label_add", "label_remove", "issue_create"):
        return
    folded = {n.casefold() for n in op.get("labels", [])}
    if any(n.startswith(NEVER_TOUCH_PREFIXES) for n in folded):
        raise Refused("tier labels are not set by a role")
    if name == "label_remove" and NEVER_REMOVE & folded:
        raise Refused("label may be removed only by the owner")
    if name != "label_remove" and NEVER_ADD & folded:
        raise Refused("label is set only by the workflow")
    key = "labels_remove" if name == "label_remove" else "labels_add"
    scope = schema.get(key, ())  # a role with no entry may touch no label
    if scope is not None and not folded <= {n.casefold() for n in scope}:
        raise Refused("label is outside this role's label scope")


def _validate_op(op, schema, role, unit, repo, head, sensitive):
    if not isinstance(op, dict) or not isinstance(op.get("op"), str):
        raise Refused("malformed operation")
    name = op["op"]
    if name in HARD_DENIED_OPS:
        raise Refused("operation is denied for every role")
    if name not in OP_FIELDS:
        raise Refused("unknown operation")
    if name not in schema["ops"]:
        raise Refused("operation not allowed for this role")
    fields = OP_FIELDS[name]
    for key in op:
        if key in OUTSIDE_FIELDS:
            raise Refused("field points outside the unit or repository")
        if key != "op" and key not in fields:
            raise Refused("unknown field")
    rules = schema["ops"][name]
    for key, (kind, required) in fields.items():
        if key not in op:
            if required:
                raise Refused("missing field")
            continue
        if kind == "context":
            if op[key] != rules["context"]:
                raise Refused("status context not allowed for this role")
            continue
        problem = _check_field(kind, op[key], repo, schema["units"])
        if problem:
            raise Refused(f"{key}: {problem}")
    if name in ("milestone_edit",) and not ({"title", "description"} & set(op)):
        raise Refused("nothing to edit")
    if name in UNIT_OPS and (op["unit"]["kind"], op["unit"]["number"]) != unit:
        raise Refused("unit differs from the unit this run was started for")
    if name in ("review", "status") and unit[0] != "pr":
        raise Refused("only a pull request takes a review or a status")
    _check_labels(name, op, schema)
    if name == "status":
        if not re.fullmatch(r"[0-9a-f]{40}", head or ""):
            raise Refused("no trusted head commit for a status")
        if sensitive and op["state"] == "success":
            raise Refused("a sensitive-path pull request never gets success from a role")
    words = rules.get("first_line")
    if words and op["body"].split("\n", 1)[0] not in words:
        raise Refused("first line is not one of this role's verdict words")


# GitHub client ---------------------------------------------------------------------------------


class GhClient:
    """The real client: the gh CLI against one repository, the token from the environment."""

    def __init__(self, repo):
        self.repo = repo

    def _api(self, method, path, payload):
        out = subprocess.run(  # noqa: S603
            ["gh", "api", "--method", method, f"repos/{self.repo}/{path}", "--input", "-"],  # noqa: S607
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(out.stdout) if out.stdout.strip() else {}

    def comment(self, number, body):
        self._api("POST", f"issues/{number}/comments", {"body": body})

    def known_labels(self):
        path = f"repos/{self.repo}/labels?per_page=100"
        out = subprocess.run(  # noqa: S603
            ["gh", "api", "--paginate", path, "--jq", ".[].name"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        )  # fmt: skip
        return [n for n in out.stdout.split("\n") if n]

    def add_labels(self, number, labels):
        self._api("POST", f"issues/{number}/labels", {"labels": labels})

    def remove_label(self, number, label):
        path = f"repos/{self.repo}/issues/{number}/labels/" + _q(label)
        subprocess.run(  # noqa: S603
            ["gh", "api", "--method", "DELETE", path],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        )  # fmt: skip

    def review(self, number, body):
        self._api("POST", f"pulls/{number}/reviews", {"body": body, "event": "COMMENT"})

    def status(self, sha, context, state, description):
        self._api(
            "POST",
            f"statuses/{sha}",
            {"context": context, "state": state, "description": description},
        )

    def create_issue(self, title, body, labels):
        self._api("POST", "issues", {"title": title, "body": body, "labels": labels})

    def create_milestone(self, title, description):
        self._api("POST", "milestones", {"title": title, "description": description})

    def edit_milestone(self, number, fields):
        self._api("PATCH", f"milestones/{number}", fields)


def _q(label):
    from urllib.parse import quote

    return quote(label, safe="")


def _footer(schema):
    return f"\n\n{schema['emoji']} Posted by {schema['label']} via Claude Code (drive workflow)"


def _existing_labels(ops, client):
    """Return ops with each label replaced by the repository's own spelling; refuse an unknown one.

    A label that does not exist is never created: the issue API would create it on a write.
    """
    if not any(op.get("labels") for op in ops):
        return ops
    try:
        known = {n.casefold(): n for n in client.known_labels() if isinstance(n, str)}
    except Exception:
        raise Refused("could not read the repository's labels") from None
    out = []
    for i, op in enumerate(ops):
        if "labels" in op:
            if any(n.casefold() not in known for n in op["labels"]):
                raise Refused(f"operation {i}: label does not exist")
            op = {**op, "labels": [known[n.casefold()] for n in op["labels"]]}
        out.append(op)
    return out


def apply(intent, role, unit, repo, client, *, head="", sensitive=False):
    """Validate the whole file, then apply it. Returns the number of operations applied.

    Nothing is applied unless every operation is valid. A client error mid-way stops the run and
    raises; what was already applied cannot be rolled back, so the caller reports it.
    """
    ops = validate(intent, role, unit, repo, head=head, sensitive=sensitive)
    ops = _existing_labels(ops, client)
    schema = ROLES[role]
    foot = _footer(schema)
    done = 0
    for op in ops:
        name = op["op"]
        number = unit[1]
        if name == "comment":
            client.comment(number, op["body"] + foot)
        elif name == "label_add":
            client.add_labels(number, op["labels"])
        elif name == "label_remove":
            for label in op["labels"]:
                client.remove_label(number, label)
        elif name == "review":
            client.review(number, op["body"] + foot)
        elif name == "status":
            client.status(head, op["context"], op["state"], op["description"])
        elif name == "issue_create":
            client.create_issue(op["title"], op["body"] + foot, op.get("labels", []))
        elif name == "milestone_create":
            client.create_milestone(op["title"], op.get("description", ""))
        elif name == "milestone_edit":
            fields = {k: op[k] for k in ("title", "description") if k in op}
            client.edit_milestone(op["number"], fields)
        done += 1
    return done


def _load(path):
    with open(path, "rb") as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise Refused("intent file too large")

    def no_dupes(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise Refused("duplicate key")
        return dict(pairs)

    def no_const(_):
        raise Refused("non-finite number")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_dupes, parse_constant=no_const)
    except (ValueError, RecursionError):
        raise Refused("intent file is not valid JSON") from None


def main(argv, client_factory=GhClient):
    p = argparse.ArgumentParser(prog="role_apply.py", add_help=False)
    p.add_argument("--role", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--intent", required=True)
    p.add_argument("--head", default="")
    p.add_argument("--sensitive", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    try:
        a = p.parse_args(argv[1:])
        m = re.fullmatch(r"(issue|pr):([0-9]{1,9})", a.unit)
        if (
            not m
            or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", a.repo)
            or any(part.strip(".") == "" for part in a.repo.split("/"))
        ):
            raise SystemExit(2)
    except SystemExit:
        print(__doc__, file=sys.stderr)
        return 2
    unit = (m.group(1), int(m.group(2)))
    try:
        intent = _load(a.intent)
        if a.dry_run:
            ops = validate(intent, a.role, unit, a.repo, head=a.head, sensitive=a.sensitive)
            print(f"valid: {len(ops)} operations")
            return 0
        n = apply(
            intent, a.role, unit, a.repo, client_factory(a.repo),
            head=a.head, sensitive=a.sensitive,
        )  # fmt: skip
    except Refused as e:
        print(f"refused, nothing applied: {e}")
        return 1
    except OSError:
        print("refused, nothing applied: intent file unreadable")
        return 1
    except Exception:
        print("failed: a GitHub call errored; earlier operations may have applied")
        return 1
    print(f"applied: {n} operations")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
