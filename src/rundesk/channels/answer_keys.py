"""A key for answering one message, held in this process's memory and nowhere else.

A channel may hand over, with a message, a credential that is good for answering **that message
only** — Max's asker key reads Max with the asking person's access rather than the agent's own. The
turn that answers the message is given it under the name the channel chose, over any value the
owner keeps under that name, and no other turn ever is.

**Never written down.** Not into the message, the turn's records, a log, the env store or a file: a
credential a person's question carried is not the agent's to keep, and every one of those outlives
the answer. What that costs is stated rather than hidden: a gateway that restarts has lost every key
it held, and a message it recovers is answered as it would have been before keys existed.

**A key past its time is no key.** It is checked when it arrives and again when the turn starts,
because a turn can wait behind another for longer than the key lives.
"""

import collections
import re
import threading
import time
from typing import Any, Optional, Tuple

#: A name a key may stand under in a turn's environment. Rundesk's own names are refused here, and
#: every name rundesk decides for a turn is refused again where the environment is built.
A_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
OURS = "RUNDESK_"

#: The longest value taken. A bearer key is far shorter; this only bounds a stranger's input.
LONGEST = 4096

#: Keys held at once. A key is dropped when its turn ends, so this bounds only keys whose message
#: never reached a turn in this process; the oldest goes first.
HELD_AT_MOST = 256


class AnswerKey:
    """One key: the name it stands under, its value, and the epoch second it stops being good.

    **Its value is never in its `repr`**, so a key that reaches a log line or a traceback by
    accident shows its name and its time and nothing a reader could use.
    """

    __slots__ = ("env", "until", "value")

    def __init__(self, env: str, value: str, until: float) -> None:
        self.env, self.value, self.until = env, value, until

    def __repr__(self) -> str:
        return "AnswerKey(env=%r, until=%r)" % (self.env, self.until)

    def live(self) -> bool:
        return time.time() < self.until


def read(said: Any) -> Optional[AnswerKey]:
    """The key an `arrived` record's `answer_key` carries, or `None` when it carries none a turn can use.

    Absent, malformed and expired are all `None`: each means the turn is given nothing, and the
    agent answers with what it would have had anyway.
    """
    if not isinstance(said, dict):
        return None
    env, value, until = said.get("env"), said.get("value"), said.get("until")
    if not isinstance(env, str) or not A_NAME.fullmatch(env) or env.startswith(OURS):
        return None
    if (not isinstance(value, str) or not value or len(value) > LONGEST
            or any(c in value for c in "\0\r\n")):
        return None
    if isinstance(until, bool) or not isinstance(until, (int, float)):
        return None
    key = AnswerKey(env, value, float(until))
    return key if key.live() else None


_held: "collections.OrderedDict[Tuple[str, int], AnswerKey]" = collections.OrderedDict()
_held_lock = threading.Lock()


def hold(agent: str, message: int, key: AnswerKey) -> None:
    """Keep `key` for the turn that answers `message`, replacing any key held for it."""
    with _held_lock:
        _held.pop((agent, message), None)
        _held[(agent, message)] = key
        while len(_held) > HELD_AT_MOST:
            _held.popitem(last=False)


def held(agent: str, message: int) -> Optional[AnswerKey]:
    """The live key held for `message`, or `None`. An expired one is dropped on the way."""
    with _held_lock:
        key = _held.get((agent, message))
        if key is not None and not key.live():
            del _held[(agent, message)]
            return None
        return key


def drop(agent: str, message: int) -> None:
    """Forget the key held for `message`, once the turn that answered it is over."""
    with _held_lock:
        _held.pop((agent, message), None)
