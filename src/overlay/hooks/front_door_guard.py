#!/usr/bin/env python3
"""PreToolUse hook for the Coordinator: the main session is capability-limited (issues #319, #466).

In a host on v0.3.1 the front door edited pull request bodies and pushed empty commits to re-run
CI instead of dispatching an engineer (#319). A blocklist cannot name a deploy tool it has never
heard of, so since #466 the Coordinator's shell is an ALLOWLIST: anything not listed below is
denied, and the message says to dispatch an engineer (`/work`, or `/senior-eng`). Nothing needs
maintaining when a host adopts a new deploy tool: it is not on the list.

Who is the Coordinator: the main session. A PreToolUse payload from inside a subagent carries a
non-empty `agent_id` and `agent_type`; the main session carries neither. This guard binds only a
call with neither. `/eng` and `/senior-eng` start the pinned engineer subagents (they do not build
in the main session), so no role marker is needed: the subagent's own calls are not the
Coordinator's. The engineer's and PM's limits are their own guards (`engineer_bash_guard.py`,
`pm_bash_guard.py`) and the reviewer's, security's and skeptic's are their role files; this hook
returns at once for every one of them.

What the Coordinator may do in Bash (everything else is denied):

- Read-only `git` (status, log, diff, show, ...) and read-only `gh` (view, list, checks, status,
  `gh api` GET on `repos/<owner>/<repo>/...`), by reusing `pm_bash_guard.py`'s allowlist.
- `gh issue create|comment|edit|close|reopen`, `gh label create|edit` and the milestone `gh api`
  write, by the same module (it never removes `needs-decision` or `drive-halt`).
- `gh pr create|comment|ready`, `gh pr review --comment`, `gh run rerun|watch`,
  `gh workflow run owner-merge.yml -f pr=<n>` and `gh workflow run docs.yml [--ref <branch>]`.
- The `/wrapup` and `/decide` flow for `.trazo/project/` state: `git add` of paths under
  `.trazo/project/`, `git commit` (never `--allow-empty` or `-a`), `git push origin <branch>` of
  a branch other than main or master (no force, no refspec), `git switch -c`, `git worktree`,
  `make docs-check` and `make docs-check-wrapup`.
- `echo`, `printf`, `date`, `pwd`, `cat` with only a heredoc, and stdin-only filters after a pipe
  (head, tail, wc, cut, tr, grep, jq). A redirection may target only /dev/null and the memory
  directory.
- Edit, Write, MultiEdit, NotebookEdit only under `.trazo/project/` and the session's memory
  directory (`~/.claude/projects/<project>/memory/`, ADR 0032). The path is resolved first, so
  `..` and symlinks out of those directories are denied.

Not allowed, by being absent from the list: `bash -c`, `sh script`, `python -c`, `eval`, `env` and
every other wrapper, a leading `VAR=value`, `curl`, `rm`, `flyctl`, `gcloud`, `clasp`, `npm`,
`sed -i`, `tee`, a path-qualified program, a heredoc to a file. A `$(...)` or backtick body must
itself pass. An unquoted newline counts as `;`.

Contract (Claude Code hooks): JSON on stdin; exit 0 allows (permission deny rules still win), exit
2 blocks and stderr is the reason. Any error blocks, including a missing `pm_bash_guard.py`: the
hook fails closed.

UNVERIFIED live: that the main session's payload carries no `agent_id`/`agent_type`, that a forked
skill (`/work`) carries them, and the NotebookEdit input shape (`notebook_path`). The Claude Code
hooks documentation says subagent calls carry both; it was not probed. The failure mode if a
forked skill carries neither is "too strict" (its calls are blocked with a message naming the
cause), never open. The tests pin the contract this hook assumes.

The allowlist is closed on program names, and the scanner refuses any shell construct it does not
model (`$'...'`, `$"..."`, an unquoted `#`, an unquoted `$(...)` in a git or gh argument list, a
redirect target that is not a plain literal path). That is a rule of the parser, not a proof:
shell text is large, and a gap in it can still let a call through. This is a speed bump, not a
security boundary, and an allowed `git push` of a branch someone else filled is outside what it
sees. The CI ratchet and the PR review are the backstop. See the hooks README.
"""

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import pm_bash_guard as pm  # the read-only git/gh and issue-management allowlist
except Exception:  # noqa: BLE001 - a missing sibling must fail closed, not crash with exit 1
    pm = None

REASON = (
    "front door guard: {why}. The Coordinator does not edit code, run tools, commit code, "
    "deploy or touch production; dispatch an engineer: `/work <issue>` (or `/senior-eng <issue>` "
    "for a tier:senior issue). Its shell is an allowlist (read-only git and gh, issue, label and "
    "milestone management, owner-merge dispatch) and it may write only under .trazo/project/ and "
    "its memory directory (issues #319, #379, #466)."
)

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SEPARATORS = {";", "&&", "||", "|", "&", "|&", "(", ")"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>", ">&"}
KNOWN_OPERATORS = REDIRECTS | {"<", "<<", "<<-", "<<<"}
SAFE_TARGETS = {"/dev/null", "/dev/stderr", "/dev/stdout"}
PLAIN_PROGRAMS = {"echo", "printf", "date", "pwd"}
PROTECTED_BRANCHES = {"main", "master", "head"}  # compared lowercased
REF_NAME = re.compile(r"main|issue-[0-9]+(-[A-Za-z0-9._-]+)?")
WORKTREE = re.compile(r"\.worktrees/[A-Za-z0-9][A-Za-z0-9._-]*")
LITERAL_PATH = re.compile(r"~?[A-Za-z0-9_./+@%-]+")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
PROJECT_PATH = re.compile(r"\.trazo/project(/[A-Za-z0-9._-]+)*/?")
HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|([A-Za-z0-9_.-]+))")
SUBST_MARK = "__SUBST__"  # a substitution inside double quotes: one word
UNQ_MARK = "__UNQSUBST__"  # an unquoted substitution: it word-splits, so it is refused in args
HEREDOC_MARK = "HEREDOC"


class Deny(Exception):
    pass


def _roots(payload: dict) -> list[Path]:
    roots = []
    for raw in (os.environ.get("CLAUDE_PROJECT_DIR"),):  # never the payload's cwd (the caller's)
        if isinstance(raw, str) and raw.strip():
            roots.append(Path(raw).resolve())
    return roots


def _in_memory_dir(real: Path) -> bool:
    """The session's memory notes: ~/.claude/projects/<project>/memory/ and below (ADR 0032)."""
    base = Path.home().resolve() / ".claude" / "projects"
    try:
        rel = real.relative_to(base)
    except ValueError:
        return False
    return len(rel.parts) >= 3 and rel.parts[1] == "memory"


def _check_path(payload: dict, tool_input: dict) -> None:
    raw = tool_input.get("file_path", tool_input.get("notebook_path"))
    if not isinstance(raw, str) or not raw.strip():
        raise Deny("the edit names no file_path")
    path = Path(raw)
    if not path.is_absolute():
        raise Deny(f"{raw!r} is not an absolute path")
    real = path.resolve()
    if _in_memory_dir(real):
        return
    for root in _roots(payload):
        allowed = root / ".trazo" / "project"
        if real == allowed or allowed in real.parents:
            return
    raise Deny(f"the main session may not edit {raw!r}")


# ---- shell text: normalise first, then judge program names -------------------------------------


def _scan(text: str, i: int = 0, in_subst: bool = False) -> tuple[str, list[str], int]:
    """Return (normalised text, substitution bodies, end index).

    Normalised text: every `$(...)` and backtick body replaced by a marker word (its own text is
    returned in the list, itself normalised, to be judged as a command), heredoc bodies removed
    (an unquoted heredoc may not expand anything), a file-descriptor prefix such as the `2` of
    `2>&1` dropped, and an unquoted newline turned into `;`.
    """
    out: list[str] = []
    bodies: list[str] = []
    pending: list[tuple[str, bool, bool]] = []  # (delimiter, quoted, strip tabs)
    quote = ""
    depth = 0
    n = len(text)

    def subst(start: int) -> int:
        body, inner, end = _scan(text, start, True)
        bodies.append(body)
        bodies.extend(inner)
        out.append(SUBST_MARK if quote == '"' else UNQ_MARK)
        return end

    def backtick(start: int) -> int:
        j = text.find("`", start + 1)
        if j < 0:
            raise Deny("an unterminated backtick")
        body, inner, _ = _scan(text[start + 1 : j])
        bodies.append(body)
        bodies.extend(inner)
        out.append(SUBST_MARK if quote == '"' else UNQ_MARK)
        return j + 1

    while i < n:
        c = text[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = ""
            i += 1
        elif c == "$" and text[i + 1 : i + 2] in {"'", '"'}:
            raise Deny("`$'...'` and `$\"...\"` are not supported")
        elif quote == '"':
            if c == "\\" and i + 1 < n:
                out.append(text[i : i + 2])
                i += 2
            elif c == "$" and text[i + 1 : i + 2] == "(":
                i = subst(i + 2)
            elif c == "`":
                i = backtick(i)
            else:
                out.append(c)
                if c == '"':
                    quote = ""
                i += 1
        elif c == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
        elif c == "#":
            raise Deny("an unquoted # starts a comment the scanner does not model")
        elif c in "'\"":
            quote = c
            out.append(c)
            i += 1
        elif c == "$" and text[i + 1 : i + 2] == "(":
            i = subst(i + 2)
        elif c == "`":
            i = backtick(i)
        elif c == "(":
            depth += 1
            out.append(c)
            i += 1
        elif c == ")":
            if in_subst and depth == 0:
                return "".join(out), bodies, i + 1
            depth = max(depth - 1, 0)
            out.append(c)
            i += 1
        elif (
            c.isdigit()
            and (i == 0 or text[i - 1] in " \t\n;&|(")
            and re.match(r"[0-9]+[<>]", text[i:])
        ):
            while text[i].isdigit():
                i += 1
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            match = HEREDOC.match(text, i)
            if not match:
                raise Deny("a heredoc delimiter could not be read")
            quoted = match.group(2) is not None or match.group(3) is not None
            delim = next(g for g in match.groups()[1:] if g is not None)
            pending.append((delim, quoted, bool(match.group(1))))
            out.append(f"<< {HEREDOC_MARK}")
            i = match.end()
        elif c == "\n":
            out.append(" ; ")
            i += 1
            for delim, quoted, strip in pending:
                lines = []
                while True:
                    if i >= n:
                        raise Deny("a heredoc is never closed")
                    end = text.find("\n", i)
                    line = text[i:] if end < 0 else text[i:end]
                    i = n if end < 0 else end + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
                    lines.append(line)
                if not quoted and any("$" in ln or "`" in ln for ln in lines):
                    raise Deny("an unquoted heredoc may not expand anything")
            pending = []
        else:
            out.append(c)
            i += 1
    if in_subst:
        raise Deny("an unterminated $(")
    if quote:
        raise Deny("an unterminated quote")
    if pending:
        raise Deny("a heredoc is never closed")
    return "".join(out), bodies, i


def _segments(command: str) -> list[tuple[bool, list[str]]]:
    """(preceded by a pipe, words) for each simple command."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    segments: list[tuple[bool, list[str]]] = [(False, [])]
    for token in lexer:
        if token in SEPARATORS or set(token) <= set(";&|()"):
            segments.append((token in {"|", "|&"}, []))
        elif set(token) <= set(";&|()<>") and token not in KNOWN_OPERATORS:
            raise Deny(f"the shell operator {token!r} is not supported")  # >( and <( and kin
        else:
            segments[-1][1].append(token)
    return [s for s in segments if s[1]]


# ---- per-program rules --------------------------------------------------------------------------


def _flags(args: list[str], valued: set[str], plain: set[str], what: str) -> list[str]:
    """Check flags against two sets; return the positionals. A `--flag=value` is a valued flag."""
    positionals: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if not a.startswith("-") or a == "-":
            positionals.append(a)
            continue
        name, eq, _ = a.partition("=")
        if name in plain and not eq:
            continue
        if name not in valued:
            raise Deny(f"{what} flag {a} is not allowed")
        if not eq:
            if i >= len(args):
                raise Deny(f"{what} flag {name} needs a value")
            i += 1
    return positionals


def _number(words: list[str], what: str) -> None:
    if len(words) != 1 or not re.fullmatch(r"[0-9]+|" + SUBST_MARK, words[0]):
        raise Deny(f"{what} takes one number")


def _check_gh(args: list[str]) -> None:
    if len(args) < 2 or args[0].startswith("-"):
        raise Deny("an unrecognised gh command")
    key, rest = (args[0], args[1]), args[2:]
    if key == ("pr", "create"):
        valued = {"--title", "-t", "--body", "-b", "--base", "-B", "--head", "-H"}
        valued |= {"--milestone", "-m", "--label", "-l", "--assignee", "-a"}
        if _flags(rest, valued, {"--draft", "-d", "--fill"}, "gh pr create"):
            raise Deny("`gh pr create` takes flags only")
    elif key == ("pr", "comment"):
        _number(_flags(rest, {"--body", "-b"}, set(), "gh pr comment"), "gh pr comment")
    elif key == ("pr", "ready"):
        _number(_flags(rest, set(), set(), "gh pr ready"), "gh pr ready")
    elif key == ("pr", "review"):
        if "--comment" not in rest and "-c" not in rest:
            raise Deny("`gh pr review` is allowed only with --comment")
        pos = _flags(rest, {"--body", "-b"}, {"--comment", "-c"}, "gh pr review")
        _number(pos, "gh pr review")
    elif key == ("run", "rerun"):
        _number(_flags(rest, {"--job", "-j"}, {"--failed", "-f"}, "gh run rerun"), "gh run rerun")
    elif key == ("run", "watch"):
        pos = _flags(rest, {"--interval", "-i"}, {"--exit-status"}, "gh run watch")
        _number(pos, "gh run watch")
    elif key == ("workflow", "run"):
        _check_workflow_run(rest)
    elif args[0] == "api":
        _check_gh_api(args)
    else:
        pm.check_gh(args)  # read-only gh, issue/label/milestone management; raises pm.Deny


def _check_workflow_run(rest: list[str]) -> None:
    """Exactly owner-merge.yml with a numeric pr field, or docs.yml with an optional ref."""
    if len(rest) == 3 and rest[0] == "owner-merge.yml" and rest[1] in {"-f", "--field"}:
        if re.fullmatch(r"pr=[0-9]+", rest[2]):
            return
    if rest and rest[0] == "docs.yml":
        tail = rest[1:]
        ref = len(tail) == 2 and tail[0] == "--ref" and REF_NAME.fullmatch(tail[1])
        if not tail or ref:
            return
    raise Deny(
        "`gh workflow run` may dispatch only `owner-merge.yml -f pr=<number>` "
        "or `docs.yml [--ref main|issue-<n>...]`"
    )


def _check_gh_api(args: list[str]) -> None:
    """GET on repos/<o>/<r>/... with a literal query string; writes go to the milestone rule."""
    fixed = []
    for a in args:
        if a.startswith("repos/" + SUBST_MARK):  # repos/$(gh repo view ...): owner/repo
            a = "repos/o/r" + a[len("repos/" + SUBST_MARK) :]
        base, q, query = a.partition("?")
        if q and a.startswith("repos/") and re.fullmatch(r"[A-Za-z0-9_.=&%,:+-]*", query):
            fixed.append(base)
        else:
            fixed.append(a)
    pm.check_gh(fixed)


def _check_worktree(rest: list[str]) -> None:
    if rest in (["list"], ["list", "--porcelain"], ["prune"]):
        return
    if len(rest) >= 2 and rest[0] == "remove" and len(rest) == 2 and WORKTREE.fullmatch(rest[1]):
        return
    if len(rest) >= 2 and rest[0] == "add" and WORKTREE.fullmatch(rest[1]):
        tail = rest[2:]
        if tail and tail[0] == "-b":
            ok = len(tail) in {2, 3} and all(BRANCH.fullmatch(w) for w in tail[1:])
        else:
            ok = len(tail) <= 1 and all(BRANCH.fullmatch(w) for w in tail)
        names = [w.lower() for w in tail if w != "-b"]
        if (
            ok
            and not any(w.startswith("refs/") for w in names)
            and not (tail[:1] == ["-b"] and names[0] in PROTECTED_BRANCHES)
        ):
            return
    raise Deny("`git worktree` allows list, prune, remove and add only under .worktrees/<name>")


def _check_git(args: list[str]) -> None:
    if not args or args[0].startswith("-"):
        raise Deny("`git` needs a plain subcommand (no global flags)")
    sub, rest = args[0], args[1:]
    if sub == "add":
        if not rest:
            raise Deny("`git add` needs paths")
        for word in rest:
            if not PROJECT_PATH.fullmatch(word) or ".." in word.split("/"):
                raise Deny(f"`git add` may name only paths under .trazo/project/, not {word!r}")
    elif sub == "commit":
        plain = {"--amend", "--no-edit", "-s", "--signoff"}
        if _flags(rest, {"--message", "-m"}, plain, "git commit"):
            raise Deny("`git commit` takes no paths")
    elif sub == "push":
        pos = _flags(rest, set(), {"-u", "--set-upstream"}, "git push")
        ok = len(pos) == 2 and pos[0] == "origin" and BRANCH.fullmatch(pos[1])
        if (
            not ok
            or pos[1].lower() in PROTECTED_BRANCHES
            or pos[1].lower().startswith(("refs/", "origin/"))
            or ".." in pos[1]
        ):
            raise Deny("`git push` may push `origin <branch>` only, never main or master")
    elif sub == "branch" and rest[:1] == ["-d"]:
        name = rest[1] if len(rest) == 2 else ""
        if not BRANCH.fullmatch(name) or name.lower() in PROTECTED_BRANCHES or ".." in name:
            raise Deny("`git branch -d <name>` may delete a plain local branch, never main")
        if name.lower().startswith(("refs/", "origin/")):
            raise Deny("`git branch -d` takes a plain local branch name")
    elif sub == "pull":
        if rest not in (["--ff-only"], ["--ff-only", "origin", "main"]):
            raise Deny("`git pull` is allowed only as `git pull --ff-only [origin main]`")
    elif sub == "switch" and rest in (["main"], ["master"]):
        return
    elif sub in {"switch", "checkout"}:
        flag = "-c" if sub == "switch" else "-b"
        ok = len(rest) in {2, 3} and rest[0] == flag and all(BRANCH.fullmatch(w) for w in rest[1:])
        if not ok:
            raise Deny(f"`git {sub}` may only create a branch: `git {sub} {flag} <name>`")
    elif sub == "worktree":
        _check_worktree(rest)
    else:
        pm.check_git(args)  # read-only git; raises pm.Deny


def _check_segment(piped: bool, words: list[str]) -> None:
    head, args = words[0], words[1:]
    if re.search(r"[/\\=$]", head) or head.startswith("-"):
        raise Deny(f"{head!r} is not a plain allowed program name")
    if head == "git":
        _check_git(args)
    elif head == "gh":
        _check_gh(args)
    elif head == "make":
        if args not in (["docs-check"], ["docs-check-wrapup"]):
            raise Deny("`make` may run only `docs-check` and `docs-check-wrapup`")
    elif head == "date":
        if not all(a.startswith("+") or a in {"-u", "--utc"} for a in args):
            raise Deny("`date` takes only a +FORMAT and -u")
    elif head in PLAIN_PROGRAMS:
        return
    elif head == "python3":
        ok = len(args) == 3 and args[0] == "scripts/report_verdict.py"
        ok = ok and args[1] in {"--sensitive", "--sensitive-git-diff"}
        if not (ok and args[2] == ".github/CODEOWNERS"):
            raise Deny(
                "`python3` may run only `scripts/report_verdict.py --sensitive "
                ".github/CODEOWNERS` (or --sensitive-git-diff), the risky-path classifier"
            )
    elif head == "cat":
        if not (len(args) == 2 and args[0] in {"<<", "<<-"} and args[1] == HEREDOC_MARK):
            raise Deny("`cat` may only print a heredoc; read files with the Read tool")
    elif head in pm.FILTERS and piped:
        pm.check_filter(head, args)
    else:
        raise Deny(f"`{head}` is not on the Coordinator's allowlist")


def _check_memory_target(target: str) -> None:
    """A redirect may write only a plain literal path that resolves into the memory directory."""
    plain = LITERAL_PATH.fullmatch(target) and "~" not in target[1:]
    if not plain or SUBST_MARK in target or UNQ_MARK in target or HEREDOC_MARK in target:
        raise Deny(f"a redirection writes {target!r}, which is not a plain memory path")
    if not (target.startswith(("/", "~"))):
        raise Deny(f"a redirection target {target!r} must be an absolute path")
    if not _in_memory_dir(Path(os.path.expanduser(target)).resolve()):
        raise Deny(f"a redirection writes {target!r}")


def _check_normalised(command: str) -> None:
    try:
        segments = _segments(command)
    except ValueError as err:
        raise Deny(f"the command could not be parsed ({err})") from err
    for piped, words in segments:
        kept: list[str] = []
        prev = ""
        i = 0
        while i < len(words):
            word = words[i]
            i += 1
            if word.startswith("<") and word not in {"<<", "<<-"}:
                raise Deny("an input redirection reads a file")
            if word in REDIRECTS:
                target = words[i] if i < len(words) else ""
                i += 1
                digits = word == ">&" and re.fullmatch(r"[0-9-]+", target)
                if target not in SAFE_TARGETS and not digits:
                    _check_memory_target(target)
                continue
            if prev not in pm.TEXT_FLAGS and pm.SECRET_PATH.search(word):
                raise Deny("a secret path is not the Coordinator's to read")
            program = word[4:] if word.startswith("--jq") else word[2:] if word[:2] == "-q" else ""
            if (prev in pm.JQ_FLAGS and pm.JQ_BAD.search(word)) or pm.JQ_BAD.search(program):
                raise Deny("a jq program may not read the environment or files")
            prev = word
            kept.append(word)
        if kept:
            if kept[0] == "jq":
                for arg in kept[1:]:
                    if pm.JQ_BAD.search(arg):
                        raise Deny("a jq program may not read the environment or files")
            if kept[0] not in {"echo", "printf"} and any(UNQ_MARK in w for w in kept):
                raise Deny("an unquoted $(...) word-splits into extra arguments; put it in quotes")
            _check_segment(piped, kept)


def _check_command(command: str) -> None:
    if pm is None:
        raise Deny("pm_bash_guard.py is missing, so the allowlist cannot load")
    text, bodies, _ = _scan(command)
    _check_normalised(text)
    for body in bodies:
        _check_normalised(body)


def check(payload: object) -> None:
    if not isinstance(payload, dict):
        raise Deny("the hook input is not a JSON object")
    for key in ("agent_id", "agent_type"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return  # a subagent: its own guards bind it, not this one
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if tool in EDIT_TOOLS:
        if not isinstance(tool_input, dict):
            raise Deny("the edit carries no tool_input")
        _check_path(payload, tool_input)
    elif tool == "Bash":
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(command, str):
            raise Deny("the Bash call carries no command")
        _check_command(command)


def main() -> int:
    deny = (Deny, pm.Deny) if pm is not None else (Deny,)
    try:
        check(json.load(sys.stdin))
    except deny as why:
        print(REASON.format(why=why), file=sys.stderr)
        return 2
    except Exception as err:  # noqa: BLE001 - fail closed on anything unexpected
        print(
            REASON.format(why=f"hook could not parse the call ({type(err).__name__})"),
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
