"""Whether a turn may begin, when specific skills are named as a condition of running it.

Two sources can name a required skill and neither is authoritative alone: an agent's own **standing**
declaration (`agents.requiring`, set by `rundesk skills require`/`unrequire`) and one turn's own
**assignment** (threaded from `ask --require-skill` or a delegation row). This module unions the two
distinct names may keep — a name in both is checked once — and asks the one question that matters:
does this agent hold it, ready to run, per `skills.grants` and `skills.doctor`.

**Fails closed and says why.** A name neither source held, or held in trouble, is why a turn never
reaches a brain, and the reason travels far enough to become both the operator-facing refusal and the
durable evidence a refused turn leaves behind.

**Every name is checked against the same grammar a skill's own directory name has to pass**,
`skills.library.skill_trouble`, before anything else is asked of it — not only at the moment somebody
types `require`, `unrequire` or `--require-skill`, but again here, on every admission. A name that
could never legitimately be a skill's directory name is refused on that fact alone, whether it was
typed today or is sitting in a column a release before this one's validation never checked.

**Names, never bodies.** Nothing here reads what a required skill declares — only whether it is
granted and doctor-ready — and the directive it composes names skills, never repeats their content.
That line is `providers.instructions`' own boundary (*"No skill descriptions or bodies"*) and this
module is deliberately not the place that would blur it.

**What "before a brain runs" does and does not cover.** A refusal here happens before `providers.turns`
ever calls the brain that would answer the turn — but the provider's own `--capabilities` probe
(`providers.adapters.capabilities`) already ran earlier in admission, for every turn, required skills
or not; that is existing, unrelated behavior this feature does not touch or claim to prevent. Only the
turn's own conversation with a brain is what a refusal here stops.

May depend on `agents`, `skills`, `core` and `utils`.
"""

from typing import Iterable, NamedTuple, Tuple

from rundesk.skills import doctor, grants, library

#: Where one required name came from. A name may carry both at once.
STANDING = "standing"
ASSIGNMENT = "assignment"

#: What is said about a name this agent does not hold at all — `doctor` has no verdict for a grant
#: that never existed, and a gate that left this blank would report a missing skill as though
#: `doctor` had been asked and had nothing to say.
MISSING = "MISSING"

#: What is said when the agent's own standing declaration cannot be decoded at all. Nothing writes
#: this column except `agents.requiring.encoded`, so reaching this is not an ordinary path — but a
#: gate that could not tell what was required must refuse rather than silently admit as though
#: nothing were, which would turn "cannot verify" into "must not be required" on the one column this
#: whole feature exists to make load-bearing.
UNREADABLE = "UNREADABLE"

#: What is said about a name that fails `skills.library.skill_trouble` — a shape no skill's
#: directory could ever legitimately stand under. Distinct from `MISSING`: a missing name might be
#: granted tomorrow, and an invalid one never could be, whatever an operator does next. Checked here
#: as well as at every command that writes one, because a name that reached the stored column some
#: other way — an older row, a direct edit — must still refuse rather than being asked about as
#: though it had already passed this gate once.
INVALID = "INVALID"


class Named(NamedTuple):
    """One required name, and which source(s) asked for it."""

    name: str
    sources: Tuple[str, ...]


class Check(NamedTuple):
    """One required name, and whether this agent may run a turn that names it."""

    name: str
    sources: Tuple[str, ...]
    held: bool
    verdict: str
    said: str

    @property
    def ready(self) -> bool:
        """Whether this one name is satisfied — held, and not something `doctor` finds trouble in."""
        return self.held and self.verdict == doctor.READY


class Readiness(NamedTuple):
    """Every required name this turn was checked against, and what came of each."""

    checked: Tuple[Check, ...]

    @property
    def ok(self) -> bool:
        """Whether every required name is ready. Vacuously true when nothing was required."""
        return all(one.ready for one in self.checked)

    @property
    def trouble(self) -> Tuple[Check, ...]:
        """Only the names standing in the way, in the order they were checked."""
        return tuple(one for one in self.checked if not one.ready)


def named(standing: Tuple[str, ...], assignment: Tuple[str, ...]) -> Tuple[Named, ...]:
    """Every distinct required name, first-seen order, with which source(s) named it."""
    order = list(dict.fromkeys((*standing, *assignment)))
    return tuple(
        Named(one, tuple(source for source, group in
                         ((STANDING, standing), (ASSIGNMENT, assignment)) if one in group))
        for one in order)


def checked(agent: str, standing: Tuple[str, ...],
            assignment: Tuple[str, ...] = ()) -> Readiness:
    """Whether `agent` holds every required name, ready to run. Never raises for a missing one."""
    out = []
    for one in named(standing, assignment):
        trouble = library.skill_trouble(one.name)
        if trouble:
            # Asked first and short-circuits: a name shaped like this could never resolve to a real
            # grant, so `grants.holding` has nothing useful to say about it either way.
            out.append(Check(one.name, one.sources, False, INVALID, trouble))
            continue
        grant = grants.holding(agent, one.name)
        if grant is None:
            out.append(Check(one.name, one.sources, False, MISSING, "not granted to this agent"))
            continue
        finding = doctor.of(grant)
        out.append(Check(one.name, one.sources, True, finding.verdict, finding.said))
    return Readiness(tuple(out))


def directive(readiness: Readiness) -> str:
    """The bounded, non-optional instruction naming every required skill. Names only — no bodies."""
    return directive_from_names(one.name for one in readiness.checked)


def directive_from_names(names: Iterable[str]) -> str:
    """The same directive `directive` builds, from names alone rather than a fresh `Readiness`.

    Shared so that `providers instructions --turn` can recompose the exact words a past admission
    added to its prompt from that turn's own durable evidence — the ordered list of names in its
    `REQUIRED_SKILLS` turn record — without re-deriving them from today's configuration, which may
    have changed since, or reimplementing this template a second place that could drift from it.
    """
    settled = list(names)
    if not settled:
        return ""
    joined = ", ".join(settled)
    return (
        "## Required Skills\n\n"
        f"This turn does not run without every one of these held and ready: {joined}. Before "
        "acting, load each one through your provider's own skill mechanism — this names which "
        "skills are required, never their contents.")


def summary(readiness: Readiness) -> str:
    """One sentence naming exactly what stood in the way, for an operator to act on."""
    parts = [f"{one.name} ({one.verdict.lower()}"
             + (f": {one.said}" if one.said else "") + ")"
             for one in readiness.trouble]
    return "required skill(s) not ready — " + "; ".join(parts)


def evidence(readiness: Readiness) -> dict:
    """What a turn's durable record keeps: every checked name, its source(s), and its verdict."""
    return {"required_skills": [
        {"name": one.name, "sources": list(one.sources), "held": one.held,
         "verdict": one.verdict, "said": one.said, "ready": one.ready}
        for one in readiness.checked]}
