"""Which skills an agent standingly requires: the one interpreter for the stored column.

Run directly: `python3 tests/test_agent_requiring.py`
"""

import unittest

import support
from rundesk.agents import directory, records, requiring
from rundesk.core import paths


class DecodingWhatIsStored(unittest.TestCase):
    """`NULL` means none; a JSON array is the exact set; anything else fails closed."""

    def test_null_means_nothing_is_standingly_required(self):
        self.assertEqual((), requiring.decoded(None))

    def test_an_array_is_the_exact_ordered_set(self):
        self.assertEqual(("writing-skills", "managing-github"),
                         requiring.decoded('["writing-skills", "managing-github"]'))

    def test_not_json_fails_closed_rather_than_answering_nothing(self):
        with self.assertRaises(requiring.Refused):
            requiring.decoded("not json at all")

    def test_a_json_object_is_not_the_closed_shape(self):
        with self.assertRaises(requiring.Refused):
            requiring.decoded('{"writing-skills": true}')

    def test_a_blank_entry_fails_closed(self):
        with self.assertRaises(requiring.Refused):
            requiring.decoded('["writing-skills", ""]')

    def test_a_non_string_entry_fails_closed(self):
        with self.assertRaises(requiring.Refused):
            requiring.decoded('["writing-skills", 7]')

    def test_a_repeated_name_fails_closed(self):
        with self.assertRaises(requiring.Refused):
            requiring.decoded('["writing-skills", "writing-skills"]')


class EncodingAndCombining(unittest.TestCase):

    def test_encoded_round_trips_through_decoded(self):
        names = ("writing-skills", "managing-github")
        self.assertEqual(names, requiring.decoded(requiring.encoded(names)))

    def test_encoded_of_nothing_is_an_empty_array_never_null(self):
        """`decoded(None)` reads `NULL` as nothing required, but `encoded` never produces `NULL`
        itself — a caller storing nothing writes `"[]"`, the column's own untouched default is the
        only source of `NULL`."""
        self.assertEqual("[]", requiring.encoded(()))
        self.assertIsNotNone(requiring.encoded(()))

    def test_shown_names_none_for_an_empty_set(self):
        self.assertEqual("none", requiring.shown(()))

    def test_shown_joins_the_ordered_set(self):
        self.assertEqual("a, b", requiring.shown(("a", "b")))

    def test_added_deduplicates_in_first_seen_order(self):
        self.assertEqual(("a", "b", "c"), requiring.added(("a", "b"), ("b", "c")))

    def test_added_refuses_a_blank_name(self):
        with self.assertRaises(requiring.Refused):
            requiring.added((), ("",))

    def test_removed_takes_out_only_the_named_entries(self):
        self.assertEqual(("a", "c"), requiring.removed(("a", "b", "c"), ("b",)))

    def test_removed_of_a_name_not_present_changes_nothing(self):
        self.assertEqual(("a", "b"), requiring.removed(("a", "b"), ("z",)))

    def test_union_is_first_seen_order_across_every_source(self):
        self.assertEqual(("a", "b", "c"), requiring.union(("a",), ("b", "a"), ("c",)))

    def test_union_of_nothing_is_empty(self):
        self.assertEqual((), requiring.union((), ()))


class ReadingAnAgentsOwnStandingList(support.Isolated):

    def setUp(self):
        super().setUp()
        paths.agents().mkdir(parents=True, exist_ok=True)
        directory.made("cole", "a-stand-in")

    def test_a_fresh_agent_standingly_requires_nothing(self):
        self.assertEqual((), requiring.required_of("cole"))

    def test_required_of_reads_back_what_was_stated(self):
        records.stated(directory.records("cole"), {
            "required_skill_names": requiring.encoded(("writing-skills",))})
        self.assertEqual(("writing-skills",), requiring.required_of("cole"))


if __name__ == "__main__":
    unittest.main()
