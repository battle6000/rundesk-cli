"""A key for answering one message: read, held in memory, and never written down (BL266).

Run directly: `python3 tests/test_channels_answer_keys.py`
"""

import io
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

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
        answer_keys.drop("cole", "max", "6.2")

    def test_a_key_past_its_time_is_dropped_when_asked_for(self):
        key = answer_keys.read(a_key())
        answer_keys.hold("cole", "max", "6.2", key)
        self.assertIs(key, answer_keys.held("cole", "max", "6.2"))
        key.until = time.time() - 1
        self.assertIsNone(answer_keys.held("cole", "max", "6.2"))

    def test_dropping_forgets_it_and_no_other_message_sees_it(self):
        answer_keys.hold("cole", "max", "6.2", answer_keys.read(a_key()))
        self.assertIsNone(answer_keys.held("cole", "max", "6.3"))
        self.assertIsNone(answer_keys.held("cole", "slack", "6.2"))
        self.assertIsNone(answer_keys.held("ava", "max", "6.2"))
        self.assertIsNone(answer_keys.held("cole", "max", None))
        answer_keys.drop("cole", "max", "6.2")
        self.assertIsNone(answer_keys.held("cole", "max", "6.2"))

    def test_a_live_key_is_never_evicted_however_many_are_waiting(self):
        """Review finding 3: an evicted live key would hand its message the owner's own value."""
        for message in range(1000):
            answer_keys.hold("many", "max", str(message), answer_keys.read(a_key()))
        self.assertTrue(all(answer_keys.held("many", "max", str(message)) is not None
                            for message in range(1000)))
        for message in range(1000):
            answer_keys.drop("many", "max", str(message))

    def test_holding_a_key_clears_the_ones_whose_time_is_up(self):
        old = answer_keys.read(a_key())
        answer_keys.hold("cole", "max", "6.1", old)
        old.until = time.time() - 1
        answer_keys.hold("cole", "max", "6.2", answer_keys.read(a_key()))
        self.assertNotIn(("cole", "max", "6.1"), answer_keys._held)

    def test_a_key_is_kept_no_longer_than_a_day_whatever_it_says(self):
        key = answer_keys.read(a_key(until=time.time() + 10 ** 9))
        self.assertLessEqual(key.until, time.time() + answer_keys.LONGEST_LIFE)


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
        answer_keys.drop(self.agent, "test", "6.2")
        super().tearDown()

    def held(self):
        return answer_keys.held(self.agent, "test", "6.2")

    def test_the_key_is_held_for_that_message_and_the_message_is_answered(self):
        self.receive()
        self.assertEqual(1, len(self.answered))
        self.assertEqual(TOKEN, self.held().value)
        self.assertNotIn(TOKEN, json.dumps(self.message(), default=str))

    def test_the_key_is_held_before_the_message_can_be_found_pending(self):
        """Review finding 2: a sweep finding the message between its write and its key saw none."""
        seen = []
        recorded = arriving.recorded

        def writing(*args, **kwargs):
            seen.append(self.held())
            return recorded(*args, **kwargs)

        with mock.patch.object(arriving, "recorded", side_effect=writing):
            self.receive()
        self.assertEqual(TOKEN, seen[0].value)

    def test_a_stranger_or_a_message_without_an_id_never_has_a_key_held(self):
        self.receive(user="m2")
        self.assertIsNone(self.held())
        self.receive(external_id=None)
        self.assertEqual({}, {at: one for at, one in answer_keys._held.items()
                              if at[0] == self.agent})

    def test_the_key_is_never_written_anywhere_under_the_install(self):
        self.receive()
        for at in self.home.rglob("*"):
            if at.is_file():
                self.assertNotIn(TOKEN.encode(), at.read_bytes(), at)
        self.assertNotIn(TOKEN, self.pipe.getvalue())

    def test_a_key_that_is_no_key_is_not_held(self):
        self.receive(answer_key=a_key(env="RUNDESK_HOME"))
        self.assertIsNone(self.held())

    def test_a_redelivery_replaces_the_key_held_and_starts_no_second_turn(self):
        self.receive()
        self.receive(answer_key=a_key(value="the-fresh-key"))
        self.assertEqual("the-fresh-key", self.held().value)
        self.assertEqual(1, len(self.answered))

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
