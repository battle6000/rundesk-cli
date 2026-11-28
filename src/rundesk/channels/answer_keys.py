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

**A turn holding one takes no word from another message**, and a message holding one joins no turn
already running: either would answer one person's question with another person's access.
"""

import re
import threading
import time
from typing import Any, Dict, Optional, Tuple

#: A name a key may stand under in a turn's environment. Rundesk's own names are refused here, and
#: every name rundesk decides for a turn is refused again where the environment is built.
A_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
OURS = "RUNDESK_"

#: The longest value taken. A bearer key is far shorter; this only bounds a stranger's input.
LONGEST = 1024

#: The longest a key is kept, in seconds, whatever `until` says. **A live key is never evicted** —
#: one dropped while its message waits would hand that message the owner's own value — so what
#: bounds memory is each key's own life: it goes when its turn ends or its time does.
LONGEST_LIFE = 24 * 60 * 60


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
    key = AnswerKey(env, value, min(float(until), time.time() + LONGEST_LIFE))
    return key if key.live() else None


#: Held keys, by `(agent, channel, the platform's id for the message)`. **By the platform's id and
#: not the message's row**, so a key is held before its message is written down: a sweep that finds
#: the message pending finds its key with it, never the message alone.
_held: Dict[Tuple[str, str, str], AnswerKey] = {}
_held_lock = threading.Lock()


def hold(agent: str, kind: str, external_id: str, key: AnswerKey) -> None:
    """Keep `key` for the turn that answers this message, replacing any key held for it."""
    with _held_lock:
        for gone in [at for at, one in _held.items() if not one.live()]:
            del _held[gone]
        _held[(agent, kind, external_id)] = key


def held(agent: str, kind: str, external_id: Optional[str]) -> Optional[AnswerKey]:
    """The live key held for this message, or `None`. An expired one is dropped on the way."""
    if not external_id:
        return None
    with _held_lock:
        key = _held.get((agent, kind, external_id))
        if key is not None and not key.live():
            del _held[(agent, kind, external_id)]
            return None
        return key


def drop(agent: str, kind: str, external_id: Optional[str]) -> None:
    """Forget the key held for this message, once the turn that answered it is over."""
    if not external_id:
        return
    with _held_lock:
        _held.pop((agent, kind, external_id), None)
