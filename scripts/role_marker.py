"""The idempotency marker a role leaves on a unit of work (issue #446, part of #443).

A marker counts only at the start of a line. `needs-human` is written by the workflow when the
selector reports a unit that hit its daily bound.

A role that has handled a unit in its current state posts a comment, as a bot, that carries one
HTML comment:

    <!-- trazo-role:ROLE:UNIT:STATEHASH -->

ROLE is one of ROLES, UNIT is `issue-N`, `pr-N` or `milestone-N`, STATEHASH is lowercase hex. The
selector (scripts/role_pick.py) skips a unit whose marker for that role and state hash exists; the
applier reuses format_marker to write it. Both sides use only this module, so the format lives once.

Pure functions, no network.
"""

import re

ROLES = (
    "pm",
    "engineer",
    "senior-engineer",
    "reviewer",
    "security",
    "skeptic",
    "architect",
    "needs-human",
)
_UNIT = r"(?:issue|pr|milestone)-[0-9]{1,9}"
_HASH = r"[0-9a-f]{7,64}"
_MARKER = re.compile(
    r"^<!-- trazo-role:(" + "|".join(ROLES) + r"):(" + _UNIT + r"):(" + _HASH + r") -->",
    re.MULTILINE,
)


def format_marker(role, unit, state_hash):
    """Return the marker text, or raise ValueError when any part is not in the allowed format."""
    text = f"<!-- trazo-role:{role}:{unit}:{state_hash} -->"
    if not isinstance(role, str) or not isinstance(unit, str) or not isinstance(state_hash, str):
        raise ValueError("marker parts must be strings")
    if _MARKER.fullmatch(text) is None or "\n" in text:
        raise ValueError("marker part outside the allowed format")
    return text


def parse_markers(body):
    """Return every (role, unit, state_hash) marker found in a comment body; junk gives none."""
    if not isinstance(body, str):
        return []
    return [m.groups() for m in _MARKER.finditer(body)]


def parse_marker(body):
    """Return the first marker in a comment body as (role, unit, state_hash), or None."""
    found = parse_markers(body)
    return found[0] if found else None
