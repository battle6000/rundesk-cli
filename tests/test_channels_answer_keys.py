"""A key for answering one message: read, held in memory, and never written down (BL266).

Run directly: `python3 tests/test_channels_answer_keys.py`
"""

import io
import json
import threading
import time
import unittest
from types import SimpleNamespace

import support
from rundesk.agents import directory
from rundesk.channels import answer_keys, arriving, hosting, kept

TOKEN = "41|synthetic-asker-key-for-one-answer"


def a_key(**changes):
    said = {"env": "MAX_TOKEN", "value": TOKEN, "until": time.time() + 3600}
    said.update(changes)
    return said


class ReadingAKey(unittest.TestCase):

    def test_a_live_key_is_read_whole(self):
        key = answer_keys.read(a_key())
        self.assertEqual(("MAX_TOKEN", TOKEN), (key.env, key.value))

    def test_anything_a_turn_could_not_use_is_no_key(self):
        for said in (None, "MAX_TOKEN", {}, a_key(env="RUNDESK_HOME"), a_key(env="max_token"),
                     a_key(env="1KEY"), a_key(env="A" * 65), a_key(value=""), a_key(value=41),
                     a_key(value="two\nlines"), a_key(value="x" * 5000), a_key(until=True),
                     a_key(until="later"), a_key(until=time.time() - 1)):
            with self.subTest(said=said):
                self.assertIsNone(answer_keys.read(said))

    def test_its_value_never_shows_in_its_repr(self):
        self.assertNotIn(TOKEN, repr(answer_keys.read(a_key())))


class HoldingAKey(unittest.TestCase):

    def tearDown(self):
        answer_keys.drop("cole", 1)

    def test_a_key_past_its_time_is_dropped_when_asked_for(self):
        key = answer_keys.read(a_key())
        answer_keys.hold("cole", 1, key)
        self.assertIs(key, answer_keys.held("cole", 1))
        key.until = time.time() - 1
        self.assertIsNone(answer_keys.held("cole", 1))

    def test_dropping_forgets_it_and_no_other_message_sees_it(self):
        answer_keys.hold("cole", 1, answer_keys.read(a_key()))
        self.assertIsNone(answer_keys.held("cole", 2))
        self.assertIsNone(answer_keys.held("ava", 1))
        answer_keys.drop("cole", 1)
        self.assertIsNone(answer_keys.held("cole", 1))

    def test_only_so_many_are_held_and_the_oldest_goes_first(self):
        for message in range(answer_keys.HELD_AT_MOST + 1):
            answer_keys.hold("many", message, answer_keys.read(a_key()))
        self.assertIsNone(answer_keys.held("many", 0))
        self.assertIsNotNone(answer_keys.held("many", answer_keys.HELD_AT_MOST))
        for message in range(answer_keys.HELD_AT_MOST + 1):
            answer_keys.drop("many", message)


class AMessageCarryingAKey(support.Isolated):

    def setUp(self):
        super().setUp()
        self.agent = "cole"
        directory.made(self.agent, "claude")
        self.pipe = io.StringIO()
        self.answered = []
        self.busy = False
        answering = SimpleNamespace(busy=lambda *_args: self.busy,
                                    answer=lambda *args: self.answered.append(args) or True)
        self.one = hosting.Running(
            kind="test", pid=0, talking=SimpleNamespace(stdin=self.pipe), listening=None,
            since=0, mine=True, awaiting={}, posted={}, refused={}, saying=threading.Lock(),
            answering=answering)
        self.where = directory.logs(self.agent)
        self.admitting = kept.Admitting(("m1",), ())

    def receive(self, **changes):
        record = {"say": "arrived", "conversation": "t1", "user": "m1", "text": "what is due?",
                  "external_id": "6.2", "answer_key": a_key()}
        record.update(changes)
        hosting._arrived(self.agent, self.where, self.one, record, self.admitting)

    def message(self):
        conversation = arriving.conversations(self.agent)[0]["id"]
        return arriving.messages(self.agent, conversation)[0]

    def tearDown(self):
        for message in range(1, 4):
            answer_keys.drop(self.agent, message)
        super().tearDown()

    def test_the_key_is_held_for_that_message_and_the_message_is_answered(self):
        self.receive()
        landed = self.answered[0][-1]
        self.assertEqual(TOKEN, answer_keys.held(self.agent, landed.message).value)
        self.assertNotIn(TOKEN, json.dumps(self.message(), default=str))

    def test_the_key_is_never_written_anywhere_under_the_install(self):
        self.receive()
        for at in self.home.rglob("*"):
            if at.is_file():
                self.assertNotIn(TOKEN.encode(), at.read_bytes(), at)
        self.assertNotIn(TOKEN, self.pipe.getvalue())

    def test_a_key_that_is_no_key_is_not_held(self):
        self.receive(answer_key=a_key(env="RUNDESK_HOME"))
        landed = self.answered[0][-1]
        self.assertIsNone(answer_keys.held(self.agent, landed.message))

    def test_a_redelivery_replaces_a_key_still_waiting_but_never_revives_a_dropped_one(self):
        self.receive()
        landed = self.answered[0][-1]
        self.receive(answer_key=a_key(value="the-fresh-key"))
        self.assertEqual("the-fresh-key", answer_keys.held(self.agent, landed.message).value)
        answer_keys.drop(self.agent, landed.message)
        self.receive(answer_key=a_key(value="a-late-key"))
        self.assertIsNone(answer_keys.held(self.agent, landed.message))

    def test_a_keyed_message_in_a_busy_conversation_is_marked_as_one_that_starts(self):
        self.busy = True
        self.receive()
        marks = [json.loads(line) for line in self.pipe.getvalue().splitlines()]
        self.assertIn({"do": "state", "place": "t1", "external_id": "6.2", "state": hosting.SEEN},
                      marks)

    def test_an_unkeyed_message_in_a_busy_conversation_still_joins_unmarked(self):
        self.busy = True
        self.receive(answer_key=None)
        marks = [json.loads(line) for line in self.pipe.getvalue().splitlines()]
        self.assertFalse([one for one in marks if one.get("do") == "state"])


if __name__ == "__main__":
    unittest.main()
