"""Synthetic checks of input selection only. No source or recordings are loaded."""
from copy import deepcopy
import unittest

from propose import propose


class Proposals(unittest.TestCase):
    def test_only_recordings_seed_rows_and_only_supplied_integers_set_bounds(self):
        seed = [{'s': 'abc', 'nested': [10]}]
        self.assertEqual(propose([], seed, [3]), [])
        self.assertEqual(propose(seed, seed, []), [])
        self.assertEqual(propose(seed, seed, [False, True, 3.0, '3', None, 2**53]), [])
        self.assertEqual(propose([{'n': 10, 'b': [True, None]}], [], [3]), [])

    def test_real_calls_outside_the_original_cap_and_old_neighbours_are_excluded(self):
        recorded = [{'s': 'a'}, {'s': 'aaa'}]
        original = [{'s': 'a'}, {'s': 'aa'}, {'s': 'bbb'}]
        self.assertEqual(propose(recorded, original, [3, 3, 2]), [{'s': 'aaaa'}])
        self.assertEqual(propose(recorded + [{'s': 'aaaa'}], original, [3]), [])

    def test_parameter_order_literal_order_and_eight_new_rows_per_group(self):
        seed = {'z': 'ab', 'a': ''}
        rows = propose([seed, {'z': 'k', 'a': ''}], [], [5, 5, 1, 3])
        self.assertEqual(rows, [
            {'z': text, 'a': ''} for text in ('abbb', 'abbbb', 'abbbbb', '', 'a', 'abb')
        ] + [{'z': 'ab', 'a': 'xxxx'}, {'z': 'ab', 'a': 'xxxxx'}])

    def test_first_recording_before_second_and_no_mutation_or_shared_outputs(self):
        recorded = [{'v': [[9.5, True]], 'b': False}, {'v': [[12, None]], 'b': False}]
        original = [{'v': [[3, True]], 'b': False}]
        literals = [4, 4]
        before = deepcopy((recorded, original, literals))
        rows = propose(recorded, original, literals)
        self.assertEqual(rows, [
            {'v': [[number, other]], 'b': False}
            for other, values in ((True, [0, 4, 5]), (None, [0, 3, 4, 5])) for number in values
        ])
        rows[0]['v'][0][1] = 'edited'
        self.assertIs(rows[1]['v'][0][1], True)
        self.assertEqual((recorded, original, literals), before)

    def test_nested_order_keys_and_one_leaf_at_a_time(self):
        value = {'z': ['z', 'y'], 'a': [8]}
        rows = propose([{'p': value}], [], [3])
        self.assertEqual(rows[:4], [{'p': {'z': ['z', 'y'], 'a': [n]}} for n in (0, 2, 3, 4)])
        self.assertEqual(rows[4], {'p': {'z': ['zz', 'y'], 'a': [8]}})
        self.assertEqual(rows[7], {'p': {'z': ['z', 'yy'], 'a': [8]}})
        js = propose([{0: value}], [], [3], js=True)
        self.assertEqual(js[0], {0: {'z': ['zz', 'y'], 'a': [8]}})
        self.assertEqual(js[6], {0: {'z': ['z', 'y'], 'a': [0]}})
        self.assertEqual(list(js[6][0]), ['z', 'a'])

    def test_javascript_key_order_is_observable_in_deduplication(self):
        seed = [{0: {'b': 'q', 'a': None}}]
        old = [{0: {'a': None, 'b': 'qq'}}]
        self.assertEqual(propose(seed, old, [1]), [{0: {'b': '', 'a': None}}])
        self.assertEqual(propose(seed, old, [1], js=True),
                         [{0: {'b': '', 'a': None}}, {0: {'b': 'qq', 'a': None}}])

    def test_empty_string_negative_length_and_code_points(self):
        self.assertEqual(propose([{'s': ''}], [], [0, 2]), [{'s': 'x' * n} for n in (1, 2, 3)])
        self.assertEqual(propose([{'s': 'ab'}], [], [-1]), [{'s': ''}])
        self.assertEqual(propose([{'s': 'A😀'}], [], [2]), [{'s': 'A'}, {'s': 'A😀😀'}])
        # Two UTF-16 units would cut the emoji. Four would add only half of it.
        self.assertEqual(propose([{0: 'A😀'}], [], [3], js=True), [])
        self.assertEqual(propose([{0: 'A😀'}], [], [2, 4], js=True), [{0: 'A'}, {0: 'A😀😀'}])
        self.assertEqual(propose([{0: '😀B'}], [], [2, 4], js=True),
                         [{0: '😀'}, {0: '😀BB'}, {0: '😀BBB'}])

    def test_large_lengths_and_numbers_are_bounded_before_allocation(self):
        big = 2**53 - 1
        self.assertEqual(propose([{'s': 'a'}], [], [10**100, big, -big, 4097]),
                         [{'s': 'a' * 4096}])
        rows = propose([{0: '😀' * 100_000}], [], [4096], js=True)
        self.assertEqual(rows, [{0: '😀' * 2048}])
        self.assertEqual(propose([{'a': [8]}], [], [big, -big, 10**100]),
                         [{'a': [n]} for n in (0, big - 1, big, -big, -big + 1)])

    def test_reject_unsafe_seeds_without_masking_later_ordinary_inputs(self):
        loop = []
        loop.append(loop)
        invalid = [float('inf'), float('-inf'), float('nan'), 2**53, (1,), loop,
                   {'bad': object()}, '\ud800', {'\udfff': 'x'}]
        for js, tagged in ((False, [{'__tuple__': [1]}, {'__path__': ['posix', 'a']}]),
                           (True, [{'$date': 10}, {'$undef': 1}, {'$big': '42'}, -0.0])):
            seeds = [{0: ['q', bad]} for bad in invalid + tagged]
            self.assertEqual(propose(seeds + [{0: 'z'}], [], [1], js=js), [{0: ''}, {0: 'zz'}])
        self.assertTrue(propose([{'p': {'___path__': 'a'}}], [], [2]))

    def test_boundary_only_disagreement_can_be_exposed_without_evaluating_code(self):
        # The expected answers are an independent synthetic truth table.
        seed = [{'s': 'a'}]
        prior = {1: (True, True), 2: (True, True), 3: (True, True), 4: (False, False)}
        changed = {**prior, 3: (True, False)}
        rows = propose(seed, seed, [3])
        self.assertEqual([len(row['s']) for row in rows], [2, 3, 4])
        self.assertEqual([row for row in seed + rows if prior[len(row['s'])] != changed[len(row['s'])]],
                         [{'s': 'aaa'}])


if __name__ == '__main__':
    unittest.main()
