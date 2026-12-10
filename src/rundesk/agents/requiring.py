"""Which skills an agent may not begin a turn without.

The stored policy is a closed shape: ``NULL`` means none are standing required (the compatible
default for every row written before this existed), and a JSON array is the exact ordered set of
names. This module is the one interpreter for that column — decoding, encoding and combining it —
shared by the CLI that declares it and the admission gate that reads it, so a name typed at one end
is the exact name checked at the other.

**Names, never bodies.** A required skill is identified by the name it stands under in the agent's
own `skills/` directory — the same name `skills.grants.holding` is asked about — and nothing here
reads what that skill declares or contains.

May depend on `agents`, `core` and `utils`.
"""

import json
from typing import Any, Iterable, Tuple

from rundesk.agents import directory, records


class Refused(Exception):
    """A required-skill policy cannot be understood or configured as requested."""


def decoded(value: Any) -> Tuple[str, ...]:
    """The exact ordered set of standing required names. Empty for `NULL`; fails closed if malformed."""
    if value is None:
        return ()
    try:
        settled = json.loads(str(value))
    except (TypeError, ValueError) as why:
        raise Refused("this agent's required-skill list cannot be read safely") from why
    if not isinstance(settled, list) or any(not isinstance(one, str) or not one for one in settled):
        raise Refused("this agent's required-skill list cannot be read safely")
    if len(set(settled)) != len(settled):
        raise Refused("this agent's required-skill list cannot be read safely")
    return tuple(settled)


def required_of(agent: str) -> Tuple[str, ...]:
    """The current standing required-skill list for `agent`, read from its own records."""
    return decoded(records.read(directory.records(agent)).get("required_skill_names"))


def encoded(names: Iterable[str]) -> str:
    """The stable SQLite representation of a required-skill list.

    Always a JSON array, `"[]"` for none — this never produces `NULL`. `NULL` is the column's own
    untouched-since-`0015` default, read back as "none required" the same as an explicit `"[]"`
    would be, but it is a fact about a row nothing has ever written to, not a value this function
    hands back. A caller storing "nothing required" writes `encoded(())`, not `None`.
    """
    return json.dumps(list(names), ensure_ascii=False, separators=(",", ":"))


def shown(names: Tuple[str, ...]) -> str:
    """The compact value an owner sees in a listing or a `require`/`unrequire` result."""
    return ", ".join(names) if names else "none"


def added(existing: Tuple[str, ...], names: Iterable[str]) -> Tuple[str, ...]:
    """`existing` plus every new name, deduplicated in first-seen order and validated."""
    settled = tuple(dict.fromkeys((*existing, *names)))
    if any(not one for one in settled):
        raise Refused("a required skill name cannot be blank")
    return settled


def removed(existing: Tuple[str, ...], names: Iterable[str]) -> Tuple[str, ...]:
    """`existing` with every named entry taken out, order otherwise preserved."""
    gone = set(names)
    return tuple(one for one in existing if one not in gone)


def union(*groups: Iterable[str]) -> Tuple[str, ...]:
    """Every distinct name across every source, in first-seen order across the sources in turn."""
    return tuple(dict.fromkeys(name for group in groups for name in group if name))
